"""P2 InferenceAdapter implementation: LocalQwenInferenceAdapter (alias OllamaLocalAdapter)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from dahri_core.config import DahriConfig, ModelProfileRegistry, validate_loopback_url
from dahri_core.errors import LocalInferenceUnavailableError, ValidationDahriError
from dahri_core.models.optional_chat import OptionalChat
from dahri_core.observability.debug_log import DebugActivityLogger
from dahri_core.policy.seatbelt import build_inference_env, build_inference_sandbox_cmd
from dahri_core.schemas import (
    ActionBatchPlan,
    AssembledContext,
    CanonicalDestId,
    ExtractedFacts,
    HostThermalMemoryState,
    ModelProfileSpec,
)


class _Destinations(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destinations: dict[str, CanonicalDestId | None]


class InferenceTelemetry(BaseModel):
    """Per-call KV cache and latency telemetry returned by sandboxed inference_worker."""

    model_config = ConfigDict(frozen=True)

    backend: str
    model_id: str
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    ttft_ms: int | None = None
    latency_ms: int = 0
    prefix_cache_hit_pct: float = 0.0


class LocalQwenInferenceAdapter:
    """Sandboxed Process 4 local inference adapter supporting oMLX (:8000/v1) and Ollama (:11434)."""

    # Search can run in a separate event loop. Hold the slot in the worker thread
    # through subprocess exit, even if the awaiting coroutine was cancelled.
    _single_request = threading.Lock()

    def __init__(
        self,
        *,
        config: DahriConfig,
        registry: ModelProfileRegistry | None = None,
        pack: OptionalChat | None = None,
        spec: ModelProfileSpec | None = None,
        probe_host: Callable[[], HostThermalMemoryState] | None = None,
        request_timeout_s: float = 60.0,
        debug_logger: DebugActivityLogger | None = None,
    ) -> None:
        self._config = config
        self._config.ensure_data_dirs()
        self._pack = pack
        self._registry = ModelProfileRegistry() if pack else registry or config.profile_registry()
        self._probe_host = probe_host
        self._host_state: HostThermalMemoryState | None = None
        self._active_profile = pack.profile() if pack else spec or self._registry.resolve_profile(
            config_profile=config.model_profile
        )
        self._request_timeout_s = request_timeout_s
        self._debug_logger = debug_logger
        self.last_telemetry: InferenceTelemetry | None = None

    @property
    def active_profile(self) -> ModelProfileSpec:
        return self._active_profile

    def resolve_profile(
        self, host_state: HostThermalMemoryState | None = None
    ) -> ModelProfileSpec:
        # A new load sample must never switch the model behind an open conversation.
        if host_state is not None:
            self._host_state = host_state
        return self._active_profile

    def reconfigure(self, config: DahriConfig) -> ModelProfileSpec:
        """Hot-reload model profile and per-profile overrides without restarting daemon."""
        self._config = config
        if self._pack:
            return self._active_profile
        self._registry = config.profile_registry()
        self._active_profile = self._registry.resolve_profile(
            config_profile=config.model_profile,
        )
        return self._active_profile

    async def _invoke_worker(
        self, payload: dict[str, Any], *, jpeg_bytes: bytes | None = None
    ) -> dict[str, Any]:
        if self._pack:
            config = self._config
            if config.conversation_provider != "local" or not self._pack.installed:
                raise LocalInferenceUnavailableError("설정 → AI 모델에서 Qwen3.5 4B를 준비해 주세요.")
            if not self._pack.running and self._probe_host:
                host = await asyncio.to_thread(self._probe_host)
                if not host.memory_measured or host.memory_pressure != "normal" or host.defer_inference:
                    raise LocalInferenceUnavailableError(
                        "Mac이 바쁩니다.", details={"subcode": "E_HOST_BUSY"}
                    )
            profile = await self._pack.spec()
            if self._config is not config:
                raise LocalInferenceUnavailableError("모델 설정이 바뀌었습니다.")
            self._active_profile = profile
        return await asyncio.to_thread(self._invoke_worker_sync, payload, jpeg_bytes=jpeg_bytes)

    def _invoke_worker_sync(
        self,
        payload: dict[str, Any],
        *,
        jpeg_bytes: bytes | None = None,
    ) -> dict[str, Any]:
        profile = self._active_profile
        with self._single_request if profile.concurrency == 1 else nullcontext():
            host = self._probe_host() if self._probe_host else self._host_state
            if host and host.defer_inference:
                if payload["op"] == "embed":
                    return {"result": []}
                if payload["op"] == "describe_image_1280px":
                    return {"result": ""}
                raise LocalInferenceUnavailableError(
                    "지금 Mac이 바빠서 AI 분석을 잠시 미뤄 둘게요.", details={"subcode": "E_HOST_BUSY"}
                )
            if self._pack and (self._config.conversation_provider != "local" or not self._pack.running):
                raise LocalInferenceUnavailableError("모델을 사용할 수 없습니다.")
            if profile != self._active_profile:
                raise LocalInferenceUnavailableError("모델 설정이 바뀌었어요. 다시 시도해 주세요.")
            return self._run_worker(payload, profile, jpeg_bytes)

    def _run_worker(
        self, payload: dict[str, Any], profile: ModelProfileSpec, jpeg_bytes: bytes | None
    ) -> dict[str, Any]:
        # Only the endpoint used by this operation replaces its existing Seatbelt port.
        embedding = payload["op"] == "embed"
        omlx = not embedding and profile.backend == "openai_compat_local"
        url = validate_loopback_url(
            (profile.embed_base_url or "") if embedding else profile.base_url,
            require_v1_path=omlx,
        )
        sandbox_config = self._config.model_copy(
            update={"omlx_base_url" if omlx else "ollama_base_url": url}
        )
        req_id = uuid.uuid4().hex[:12]
        self._config.ensure_data_dirs()

        with tempfile.TemporaryDirectory(
            dir=self._config.tmp_dir, prefix=f"infer-{req_id}-"
        ) as tmp_dir_str:
            infer_tmp = Path(tmp_dir_str)
            jpeg_file: Path | None = None
            try:
                if jpeg_bytes is not None:
                    jpeg_file = infer_tmp / f"{req_id}.jpg"
                    jpeg_file.write_bytes(jpeg_bytes)
                    payload = {**payload, "jpeg_path": str(jpeg_file.resolve())}

                request_obj = {
                    "req_id": req_id,
                    "timeout_s": self._request_timeout_s,
                    "profile": profile.model_dump(),
                    **payload,
                }
                cmd = build_inference_sandbox_cmd(
                    [sys.executable, "-m", "dahri_core.workers.inference_worker"],
                    config=sandbox_config,
                    infer_tmp_dir=infer_tmp,
                )
                env = build_inference_env(infer_tmp)
                proc = subprocess.run(
                    cmd,
                    cwd=str(infer_tmp),
                    env=env,
                    input=json.dumps(request_obj, ensure_ascii=False) + "\n",
                    capture_output=True,
                    text=True,
                    timeout=self._request_timeout_s + 5.0,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                if self._debug_logger is not None:
                    self._debug_logger.emit(
                        level="ERROR",
                        subsystem="inference",
                        event="worker_timeout",
                        message=f"Inference worker timed out ({payload.get('op', 'unknown')})",
                        fields={
                            "op": str(payload.get("op", "unknown")),
                            "profile": profile.profile_id,
                            "error_type": type(exc).__name__,
                        },
                    )
                raise LocalInferenceUnavailableError(
                    f"Sandboxed local inference timed out after {self._request_timeout_s}s",
                    details={"req_id": req_id},
                ) from exc
            finally:
                if jpeg_file is not None and jpeg_file.exists():
                    jpeg_file.unlink(missing_ok=True)

        if proc.returncode != 0:
            if self._debug_logger is not None:
                self._debug_logger.emit(
                    level="ERROR",
                    subsystem="inference",
                    event="worker_exit_error",
                    message=f"Inference worker exited with rc={proc.returncode}",
                    fields={
                        "op": str(payload.get("op", "unknown")),
                        "profile": profile.profile_id,
                        "returncode": proc.returncode,
                    },
                )
            raise LocalInferenceUnavailableError(
                f"Sandboxed inference worker exited with code {proc.returncode}: {proc.stderr.strip()}",
                details={"req_id": req_id, "returncode": proc.returncode},
            )

        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        if not lines:
            raise LocalInferenceUnavailableError(
                f"Sandboxed inference worker produced empty stdout: {proc.stderr.strip()}",
                details={"req_id": req_id},
            )

        try:
            resp: dict[str, Any] = json.loads(lines[-1])
        except json.JSONDecodeError as exc:
            raise LocalInferenceUnavailableError(
                f"Invalid NDJSON response from inference worker: {exc}",
                details={"req_id": req_id},
            ) from exc

        if not resp.get("ok"):
            if self._debug_logger is not None:
                self._debug_logger.emit(
                    level="ERROR",
                    subsystem="inference",
                    event="worker_error",
                    message=f"Inference worker returned error ({resp.get('error_code', 'unknown')})",
                    fields={
                        "op": str(payload.get("op", "unknown")),
                        "profile": profile.profile_id,
                        "worker_error_code": str(resp.get("error_code") or "unknown"),
                    },
                )
            if payload.get("op") == "plan_batch" and resp.get("error_code") == "E_VALIDATION_ERROR":
                raise ValidationDahriError("Invalid plan JSON", param="plan_batch")
            raise LocalInferenceUnavailableError(
                str(resp.get("error") or "Local inference request failed"),
                details={
                    "req_id": req_id,
                    "worker_error_code": resp.get("error_code"),
                    "profile": profile.profile_id,
                },
            )

        raw_telemetry = resp.get("telemetry")
        if isinstance(raw_telemetry, dict):
            self.last_telemetry = InferenceTelemetry.model_validate(raw_telemetry)
            if self._debug_logger is not None:
                tel = self.last_telemetry
                self._debug_logger.emit(
                    level="INFO",
                    subsystem="inference",
                    event=str(payload.get("op", "inference")),
                    message=(
                        f"{payload.get('op', 'inference')} {tel.model_id} "
                        f"({tel.latency_ms}ms · cache {tel.prefix_cache_hit_pct:.1f}%)"
                    ),
                    duration_ms=float(tel.latency_ms),
                    fields={
                        "backend": tel.backend,
                        "model_id": tel.model_id,
                        "prompt_tokens": tel.prompt_tokens,
                        "cached_tokens": tel.cached_tokens,
                        "completion_tokens": tel.completion_tokens,
                        "prefix_cache_hit_pct": tel.prefix_cache_hit_pct,
                    },
                )

        return resp

    async def converse(
        self,
        message: str,
        *,
        history: list[dict[str, str]],
        proposal_context: str | None = None,
    ) -> str:
        """Send only conversation text over the existing sandbox's stdin."""
        payload: dict[str, Any] = {
            "op": "conversation",
            "message": message,
            "history": history[-8:],
        }
        if proposal_context:
            payload["proposal_context"] = proposal_context[:600]
        try:
            response = await self._invoke_worker(payload)
        except Exception as exc:
            if isinstance(exc, LocalInferenceUnavailableError) and exc.details.get("subcode") == "E_HOST_BUSY":
                raise
            # A model server or subprocess failure can include a copy of the prompt.
            raise LocalInferenceUnavailableError("로컬 모델에서 답변을 받지 못했어요.") from None
        text = response.get("result")
        if not isinstance(text, str) or not text.strip():
            raise LocalInferenceUnavailableError("로컬 모델의 답변이 비어 있어요.")
        return text.strip()[:2000]

    async def extract_untrusted(
        self, wrapped_xml: str, *, keep_alive: str
    ) -> ExtractedFacts:
        resp = await self._invoke_worker(
            {
                "op": "extract_untrusted",
                "wrapped_xml": wrapped_xml,
                "keep_alive": keep_alive,
            },
        )
        try:
            return ExtractedFacts.model_validate(resp["result"])
        except ValidationError as exc:
            raise ValidationDahriError(
                f"ExtractedFacts schema validation failed: {exc}",
                param="extract_untrusted",
            ) from exc

    async def describe_image_1280px(
        self, resized_jpeg: bytes, *, keep_alive: str
    ) -> str:
        if self._active_profile.vlm_model is None:
            return ""
        resp = await self._invoke_worker(
            {
                "op": "describe_image_1280px",
                "keep_alive": keep_alive,
            },
            jpeg_bytes=resized_jpeg,
        )
        return str(resp.get("result") or "")

    async def _request_plan(
        self, assembled_prompt: AssembledContext, keep_alive: str
    ) -> dict[str, Any]:
        return await self._invoke_worker(
            {
                "op": "plan_batch",
                "static_prefix": assembled_prompt.static_prefix,
                "dynamic_suffix": assembled_prompt.dynamic_suffix,
                "keep_alive": keep_alive,
            },
        )

    async def plan_destinations(
        self, prompt: AssembledContext, *, keep_alive: str
    ) -> dict[str, CanonicalDestId | None]:
        resp = await self._request_plan(prompt, keep_alive)
        return _Destinations.model_validate(resp["result"]).destinations

    async def plan_batch(
        self, assembled_prompt: AssembledContext, *, keep_alive: str
    ) -> ActionBatchPlan:
        resp = await self._request_plan(assembled_prompt, keep_alive)
        try:
            return ActionBatchPlan.model_validate(resp["result"])
        except ValidationError as exc:
            raise ValidationDahriError(
                f"ActionBatchPlan schema validation failed: {exc}",
                param="plan_batch",
            ) from exc

    async def embed(
        self, texts: list[str], *, keep_alive: str = "10m"
    ) -> list[list[float]]:
        if not texts or self._active_profile.embed_model is None:
            return []
        resp = await self._invoke_worker(
            {
                "op": "embed",
                "texts": texts,
                "keep_alive": keep_alive,
            },
        )
        raw = resp.get("result")
        if not isinstance(raw, list):
            raise LocalInferenceUnavailableError(
                "Embedding worker returned non-list result",
                details={"profile": self._active_profile.profile_id},
            )
        return [[float(x) for x in vec] for vec in raw]


# Backward-compatible alias per SSOT contract
OllamaLocalAdapter = LocalQwenInferenceAdapter

__all__ = [
    "InferenceTelemetry",
    "LocalQwenInferenceAdapter",
    "OllamaLocalAdapter",
]
