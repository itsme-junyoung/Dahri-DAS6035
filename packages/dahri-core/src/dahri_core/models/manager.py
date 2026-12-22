"""Control-Plane loopback local model manager (oMLX & Ollama discovery, start, pull, verify)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field

from dahri_core.config import (
    BUDGET_4096,
    GIB,
    DahriConfig,
    ModelProfileRegistry,
    chat_model_installed,
    detect_host_ram_bytes,
    is_retired_model,
    model_matches_installed,
    update_endpoints_config,
    validate_loopback_url,
)
from dahri_core.errors import (
    BatchAlreadyCommittingError,
    LocalInferenceUnavailableError,
    ValidationDahriError,
)
from dahri_core.models.optional_chat import CHAT_MODEL, OptionalChat
from dahri_core.observability.debug_log import DebugActivityLogger
from dahri_core.schemas import ModelProfileId, ModelProfileSpec, ModelSetupStage
from dahri_core.workers.ollama import is_ollama_cloud_model

if TYPE_CHECKING:
    from dahri_core.adapters.local_qwen_inference import LocalQwenInferenceAdapter
    from dahri_core.api.sse import SseBroadcaster

ModelPullPhase = Literal[
    "starting",
    "manifest",
    "downloading",
    "verifying",
    "finalizing",
    "completed",
    "cancelled",
    "error",
]

_MODEL_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")

PROFILE_DESCRIPTIONS_KO: dict[ModelProfileId, str] = {
    "balanced-qwen-8b-q4": "균형형 · 8B는 직접 선택할 수 있어요.",
    "compact-qwen-4b-q4": "경량 · 16·18 GiB를 포함한 12 GiB 이상 기본값",
    "edge-qwen-2b-q4": "초경량 · 12 GiB 미만, 문자 인식과 키워드 검색 우선",
    "ollama-custom": "직접 연결한 Ollama · 텍스트와 키워드 검색",
}


_OLLAMA_SEARCH_PATHS: tuple[str, ...] = (
    "/opt/homebrew/bin/ollama",
    "/usr/local/bin/ollama",
    "/Applications/Ollama.app/Contents/Resources/ollama",
)

_OMLX_SEARCH_PATHS: tuple[str, ...] = (
    "~/.omlx/bin/omlx",
    "/opt/homebrew/bin/omlx",
    "/usr/local/bin/omlx",
)


def validate_model_tag(model: str) -> str:
    """Validate Ollama model tag against strict allowlist (blocks traversal/shell metachars)."""
    cleaned = model.strip()
    if (
        not cleaned
        or ".." in cleaned
        or not _MODEL_TAG_RE.match(cleaned)
        or is_ollama_cloud_model(cleaned)
        or is_retired_model(cleaned)
    ):
        raise ValidationDahriError(
            f"올바른 모델 이름이 아니에요: {model!r}",
            param="model",
        )
    return cleaned


def recommend_profile_for_ram(
    ram_bytes: int, *, omlx_reachable: bool = False, omlx_models: list[str] | None = None
) -> ModelProfileId:
    """Server inventory no longer affects automatic selection."""
    return ModelProfileRegistry().recommend_profile(ram_bytes).profile_id


def recommendation_reason(ram_bytes: int, profile: ModelProfileId) -> str:
    memory = f"메모리 {ram_bytes / GIB:g} GiB"
    if profile == "edge-qwen-2b-q4":
        return f"{memory} · 글자 읽기(OCR)와 키워드 검색을 우선해요."
    return f"{memory} · 다른 앱과 함께 쓰기 좋게 가벼운 모델을 추천해요."


def _classify_pull_phase(status: str) -> ModelPullPhase:
    low = status.strip().lower()
    if "manifest" in low and "writ" in low:
        return "finalizing"
    if "manifest" in low:
        return "manifest"
    if "verif" in low or "digest" in low:
        return "verifying"
    if low == "success":
        return "finalizing"
    if "pull" in low or "download" in low:
        return "downloading"
    return "downloading"


def _default_binary_locator(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    candidates = _OLLAMA_SEARCH_PATHS if name == "ollama" else _OMLX_SEARCH_PATHS
    for raw in candidates:
        expanded = Path(raw).expanduser()
        if expanded.is_file() and os.access(expanded, os.X_OK):
            return str(expanded)
    return None


def _default_process_spawner(argv: list[str], env: dict[str, str]) -> Any:
    return subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=True,
        close_fds=True,
    )


def _probe_loopback_endpoint(
    url: str,
    *,
    kind: Literal["omlx", "ollama"],
    timeout_sec: float = 1.5,
) -> tuple[bool, list[str], float | None]:
    t0 = time.perf_counter()
    target = f"{url.rstrip('/')}/models" if kind == "omlx" else f"{url.rstrip('/')}/api/tags"
    try:
        with httpx.Client(
            timeout=timeout_sec,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            resp = client.get(target)
            resp.raise_for_status()
            payload = resp.json()
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    except Exception:
        return False, [], None

    models: list[str] = []
    if kind == "omlx":
        data = payload.get("data", []) if isinstance(payload, dict) else []
        if not isinstance(data, list):
            return False, [], None
        for item in data:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                models.append(item["id"])
    else:
        items = payload.get("models") if isinstance(payload, dict) and "error" not in payload else None
        if not isinstance(items, list):
            return False, [], None
        for item in items:
            if isinstance(item, dict) and not item.get("remote_model") and not item.get("remote_host"):
                name = item.get("name") or item.get("model")
                if isinstance(name, str) and not is_ollama_cloud_model(name):
                    models.append(name)
    return True, models, latency_ms


class InstalledOllamaModel(BaseModel):
    name: str
    digest: str
    parameter_size: str | None


class OllamaInventory(BaseModel):
    base_url: str
    version: str
    models: list[InstalledOllamaModel]


class ProfileReadinessItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    # Preserve the spec that was actually inspected without widening /models/status.
    spec: ModelProfileSpec = Field(exclude=True)

    profile_id: ModelProfileId
    backend: str
    base_url: str
    reachable: bool
    chat_model: str
    embed_model: str | None = None
    description_ko: str
    is_active: bool
    is_recommended: bool
    chat_model_ready: bool
    embed_model_ready: bool
    overall_ready: bool
    missing_models: list[str] = Field(default_factory=list)
    can_auto_pull: bool


class ModelPullState(BaseModel):
    model_config = ConfigDict(frozen=True)

    active: bool
    conversation_pack: bool = False
    model: str
    queue: list[str] = Field(default_factory=list)
    model_count: int = 1
    status: str
    phase: ModelPullPhase
    completed_bytes: int = 0
    total_bytes: int = 0
    percent: float = 0.0
    error: str | None = None
    started_at: str
    updated_at: str


class ModelOnboardingStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    configured_profile: str
    active_profile: ModelProfileId
    selection_source: Literal["environment", "saved", "auto"]
    active_model: str
    recommended_profile: ModelProfileId
    recommended_model: str
    recommendation_reason: str
    host_ram_gib: float
    omlx_base_url: str
    ollama_base_url: str
    omlx_reachable: bool
    ollama_reachable: bool
    omlx_latency_ms: float | None = None
    ollama_latency_ms: float | None = None
    omlx_binary_path: str | None = None
    ollama_binary_path: str | None = None
    omlx_models: list[str] = Field(default_factory=list)
    ollama_models: list[str] = Field(default_factory=list)
    active_chat_model_ready: bool
    active_embed_model_ready: bool
    active_overall_ready: bool
    active_missing_models: list[str] = Field(default_factory=list)
    profiles: list[ProfileReadinessItem] = Field(default_factory=list)
    active_pull: ModelPullState | None = None
    install_commands: dict[str, str] = Field(default_factory=dict)

    @property
    def active_spec(self) -> ModelProfileSpec:
        return next(item.spec for item in self.profiles if item.is_active)

    def selection(self) -> dict[str, Any]:
        return self.model_dump(include={
            "active_profile", "active_model", "selection_source",
            "recommended_profile", "recommended_model", "recommendation_reason",
        })


class RuntimeStartResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    runtime: Literal["ollama"] = "ollama"
    started: bool
    already_running: bool
    reachable: bool
    binary_path: str | None = None
    host: str
    message_ko: str


class PullCancelResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    cancelled: bool
    model: str | None = None


class ConnectionVerifyResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    capability: Literal["chat", "embed"]
    verified: bool

    profile_id: ModelProfileId
    backend: str
    base_url: str
    reachable: bool
    chat_model: str
    chat_model_ready: bool
    embed_model: str | None = None
    embed_model_ready: bool
    overall_ready: bool
    missing_models: list[str] = Field(default_factory=list)
    latency_ms: float | None = None
    message_ko: str


def ollama_chat_spec(url: str, tag: str) -> ModelProfileSpec:
    """Conversation-only. Never install this as the active file analysis profile."""
    return ModelProfileSpec(
        profile_id="ollama-custom", backend="ollama_local",
        base_url=validate_loopback_url(url), chat_model=validate_model_tag(tag),
        embed_backend=None, embed_base_url=None, embed_model=None,
        num_ctx=4096, context_budget=BUDGET_4096,
    )


class OllamaConnectionResult(BaseModel):
    base_url: str
    chat_model: str
    verified: bool = False
    applied: bool = False
    parameter_size: str | None = None
    message_ko: str


async def _check_chat(probe: LocalQwenInferenceAdapter) -> bool:
    answer = await probe.converse("‘확인’ 두 글자만 답해 주세요.", history=[])
    return re.fullmatch(r"""[\s"'‘’“”]*확인[\s"'‘’“”.!。]*""", answer) is not None


class ModelEndpointsResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    omlx_base_url: str
    ollama_base_url: str
    active_profile: ModelProfileId
    active_overall_ready: bool


ProbeEndpointFn = Callable[[str], tuple[bool, list[str], float | None]]


class LocalModelManager:
    """Manages local loopback model readiness, Ollama startup, streaming pulls, and endpoint config."""

    def __init__(
        self,
        *,
        broadcaster: SseBroadcaster | None = None,
        debug_logger: DebugActivityLogger | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
        binary_locator: Callable[[str], str | None] | None = None,
        process_spawner: Callable[[list[str], dict[str, str]], Any] | None = None,
        ram_bytes_fn: Callable[[], int] | None = None,
        probe_omlx_fn: ProbeEndpointFn | None = None,
        probe_ollama_fn: ProbeEndpointFn | None = None,
        exclude_port: int = 47821,
        runtime_start_timeout_s: float = 8.0,
    ) -> None:
        self._broadcaster = broadcaster
        self._debug_logger = debug_logger
        self._http_client_factory = http_client_factory or (
            lambda: httpx.AsyncClient(
                timeout=httpx.Timeout(90.0, connect=5.0),
                trust_env=False,
                follow_redirects=False,
            )
        )
        self._binary_locator = binary_locator or _default_binary_locator
        self._process_spawner = process_spawner or _default_process_spawner
        self._ram_bytes_fn = ram_bytes_fn or detect_host_ram_bytes
        self._quick_omlx = probe_omlx_fn or (
            lambda url: _probe_loopback_endpoint(url, kind="omlx", timeout_sec=0.3)
        )
        self._quick_ollama = probe_ollama_fn or (
            lambda url: _probe_loopback_endpoint(url, kind="ollama", timeout_sec=0.3)
        )
        self._probe_omlx_fn = probe_omlx_fn or (
            lambda url: _probe_loopback_endpoint(url, kind="omlx", timeout_sec=1.5)
        )
        self._probe_ollama_fn = probe_ollama_fn or (
            lambda url: _probe_loopback_endpoint(url, kind="ollama", timeout_sec=1.5)
        )
        self._exclude_port = exclude_port
        self._ollama_check_epoch = 0
        self._checked_ollama: tuple[ModelProfileSpec, str] | None = None
        self._runtime_start_timeout_s = runtime_start_timeout_s
        self._pull_lock = asyncio.Lock()
        self._runtime_start_lock = asyncio.Lock()
        self._pull_task: asyncio.Task[None] | None = None
        self._pull_state: ModelPullState | None = None
        self._optional: OptionalChat | None = None

    def optional_chat(self, config: DahriConfig) -> OptionalChat:
        if self._optional is None:
            self._optional = OptionalChat(config)
        return self._optional

    @property
    def chat_pull(self) -> ModelPullState | None:
        return self._pull_state if self._pull_state and self._pull_state.conversation_pack else None

    def chat_setup_stage(self, config: DahriConfig, *, installed: bool) -> ModelSetupStage:
        # The manifest can appear before inventory verification and runner shutdown.
        pull = self.chat_pull
        if pull and pull.phase != "cancelled" and pull.phase != "completed":
            return pull.phase
        if not installed:
            return "off"
        if config.conversation_provider == "local":
            return "enabled"
        if config.chat_provider == "off" and not (pull and pull.phase == "completed"):
            return "off"
        return "installed"

    def acknowledge_chat_install(self) -> None:
        # A later explicit opt-out must not resurrect the installation prompt.
        pull = self.chat_pull
        if pull and not pull.active:
            self._pull_state = None

    def _log(
        self,
        level: Literal["DEBUG", "INFO", "WARNING", "ERROR"],
        event: str,
        message: str,
        *,
        duration_ms: float | None = None,
        fields: dict[str, Any] | None = None,
    ) -> None:
        if self._debug_logger is not None:
            self._debug_logger.emit(
                level=level,
                subsystem="models",
                event=event,
                message=message,
                duration_ms=duration_ms,
                fields=fields,
            )

    def _broadcast_pull_state(self, state: ModelPullState) -> None:
        if self._broadcaster is not None:
            self._broadcaster.publish(
                "model_pull_progress",
                run_id="models",
                data=state.model_dump(mode="json"),
                ephemeral=True,
            )

    def _evaluate_profile(
        self,
        spec: ModelProfileSpec,
        *,
        omlx_models: list[str],
        ollama_models: list[str],
        is_active: bool,
        is_recommended: bool,
        embed_models: list[str] | None = None,
        reachable: bool = False,
    ) -> ProfileReadinessItem:
        chat_ready = chat_model_installed(
            spec, omlx_models if spec.backend == "openai_compat_local" else ollama_models
        )

        if spec.embed_model is None:
            embed_ready = True
        else:
            embed_ready = model_matches_installed(
                spec.embed_model, embed_models if embed_models is not None else ollama_models
            )

        missing: list[str] = []
        if not chat_ready:
            missing.append(spec.chat_model)
        if spec.embed_model is not None and not embed_ready:
            missing.append(spec.embed_model)

        can_auto_pull = (not chat_ready and spec.backend == "ollama_local") or (
            spec.embed_model is not None
            and not embed_ready
            and spec.embed_backend == "ollama_local"
        )

        return ProfileReadinessItem(
            spec=spec,
            profile_id=spec.profile_id,
            backend=spec.backend,
            base_url=spec.base_url,
            reachable=reachable,
            chat_model=spec.chat_model,
            embed_model=spec.embed_model,
            description_ko=PROFILE_DESCRIPTIONS_KO[spec.profile_id],
            is_active=is_active,
            is_recommended=is_recommended,
            chat_model_ready=chat_ready,
            embed_model_ready=embed_ready,
            overall_ready=chat_ready,
            missing_models=missing,
            can_auto_pull=can_auto_pull and spec.profile_id != "ollama-custom",
        )

    def pack_status(self, config: DahriConfig) -> ModelOnboardingStatus:
        """Read the private installation only. Never probe a user-configured server."""
        pack = self.optional_chat(config)
        spec = pack.profile()
        installed = pack.installed
        enabled = installed and config.conversation_provider == "local"
        models = [CHAT_MODEL] if installed else []
        item = self._evaluate_profile(
            spec, omlx_models=[], ollama_models=models, is_active=True,
            is_recommended=True, reachable=pack.running,
        ).model_copy(update={
            "description_ko": "Qwen3.5 4B · 따리 전용",
            "chat_model_ready": enabled,
            "embed_model_ready": False,
            "overall_ready": enabled,
        })
        return ModelOnboardingStatus(
            configured_profile=spec.profile_id if enabled else "auto",
            active_profile=spec.profile_id,
            selection_source="saved" if enabled else "auto",
            active_model=CHAT_MODEL,
            recommended_profile=spec.profile_id,
            recommended_model=CHAT_MODEL,
            recommendation_reason="자유 대화와 파일 분석에 Qwen3.5 4B를 사용합니다.",
            host_ram_gib=round(self._ram_bytes_fn() / GIB, 1),
            omlx_base_url="", ollama_base_url=spec.base_url,
            omlx_reachable=False, ollama_reachable=pack.running,
            ollama_models=models, active_chat_model_ready=enabled,
            active_embed_model_ready=False, active_overall_ready=enabled,
            active_missing_models=item.missing_models, profiles=[item], active_pull=self.chat_pull,
        )

    async def inspect_status(
        self,
        config: DahriConfig,
        *,
        active_spec: ModelProfileSpec | None = None,
        quick: bool = False,
    ) -> ModelOnboardingStatus:
        reg = config.profile_registry()
        # Probe each configured endpoint once, including distinct chat and embedding servers.
        targets = {(True, config.omlx_base_url), (False, config.ollama_base_url)}
        candidates = reg.effective_profiles(omlx_models=[])
        if active_spec:
            candidates.append(active_spec)
        for spec in candidates:
            targets.add((spec.backend == "openai_compat_local", spec.base_url))
            if spec.embed_base_url:
                targets.add((False, spec.embed_base_url))

        async def probe(omlx: bool, url: str) -> tuple[bool, list[str], float | None]:
            try:
                target = validate_loopback_url(
                    url, require_v1_path=omlx, exclude_port=self._exclude_port
                )
            except (ValidationDahriError, ValueError):
                return False, [], None
            if quick:
                fn = self._quick_omlx if omlx else self._quick_ollama
            else:
                fn = self._probe_omlx_fn if omlx else self._probe_ollama_fn
            reachable, models, ms = await asyncio.to_thread(fn, target)
            return reachable, models if reachable else [], ms

        results = await asyncio.gather(*(probe(*key) for key in targets))
        probes = dict(zip(targets, results, strict=True))
        omlx_ok, omlx_models, omlx_ms = probes[True, config.omlx_base_url]
        ollama_ok, ollama_models, ollama_ms = probes[False, config.ollama_base_url]
        ram_bytes = await asyncio.to_thread(self._ram_bytes_fn)
        ram_gib = round(ram_bytes / float(GIB), 1)
        omlx_bin = None if quick else await asyncio.to_thread(self._binary_locator, "omlx")
        ollama_bin = None if quick else await asyncio.to_thread(self._binary_locator, "ollama")

        recommended = reg.recommend_profile(ram_bytes)
        resolved_active = active_spec or (
            recommended
            if config.selection_source == "auto"
            else reg.resolve_profile(config_profile=config.model_profile, omlx_models=omlx_models)
        )
        items = []
        for spec in reg.effective_profiles(omlx_models=omlx_models):
            if spec.profile_id == resolved_active.profile_id:
                spec = resolved_active
            reachable, chat_models, _ = probes[spec.backend == "openai_compat_local", spec.base_url]
            items.append(
                self._evaluate_profile(
                    spec,
                    omlx_models=chat_models if spec.backend == "openai_compat_local" else [],
                    ollama_models=chat_models if spec.backend == "ollama_local" else [],
                    embed_models=probes[False, spec.embed_base_url][1]
                    if spec.embed_base_url
                    else [],
                    is_active=spec.profile_id == resolved_active.profile_id,
                    is_recommended=spec.profile_id == recommended.profile_id,
                    reachable=reachable,
                )
            )
        active_item = next(
            (i for i in items if i.profile_id == resolved_active.profile_id),
            items[0],
        )

        omlx_url = (
            resolved_active.base_url
            if resolved_active.backend == "openai_compat_local"
            else config.omlx_base_url
        )
        install_commands = {
            "brew_ollama": "brew install ollama",
            "ollama_serve": "OLLAMA_NO_CLOUD=1 ollama serve",
        }
        with contextlib.suppress(ValidationDahriError, ValueError):
            local = validate_loopback_url(omlx_url, require_v1_path=True, exclude_port=self._exclude_port)
            install_commands["omlx_serve"] = f"omlx serve --port {urlsplit(local).port}"
        if (
            resolved_active.backend == "ollama_local"
            and resolved_active.base_url == config.ollama_base_url
            and resolved_active.profile_id != "ollama-custom"
        ):
            hint = active_item.missing_models[0] if active_item.missing_models else resolved_active.chat_model
            with contextlib.suppress(ValidationDahriError):
                install_commands["ollama_pull"] = f"ollama pull {validate_model_tag(hint)}"

        return ModelOnboardingStatus(
            configured_profile=config.model_profile or "auto",
            active_profile=resolved_active.profile_id,
            selection_source=config.selection_source,
            active_model=resolved_active.chat_model,
            recommended_profile=recommended.profile_id,
            recommended_model=recommended.chat_model,
            recommendation_reason=recommendation_reason(ram_bytes, recommended.profile_id),
            host_ram_gib=ram_gib,
            omlx_base_url=config.omlx_base_url,
            ollama_base_url=config.ollama_base_url,
            omlx_reachable=omlx_ok,
            ollama_reachable=ollama_ok,
            omlx_latency_ms=omlx_ms,
            ollama_latency_ms=ollama_ms,
            omlx_binary_path=omlx_bin,
            ollama_binary_path=ollama_bin,
            omlx_models=omlx_models,
            ollama_models=ollama_models,
            active_chat_model_ready=active_item.chat_model_ready,
            active_embed_model_ready=active_item.embed_model_ready,
            active_overall_ready=active_item.overall_ready,
            active_missing_models=active_item.missing_models,
            profiles=items,
            active_pull=self._pull_state,
            install_commands=install_commands,
        )

    async def inspect_ollama(self, base_url: str) -> OllamaInventory:
        """Check a candidate server without saving settings, loading weights or sending prompts."""
        url = validate_loopback_url(base_url, exclude_port=self._exclude_port)
        try:
            async with self._http_client_factory() as client:
                version_info = (await client.get(f"{url}/api/version", timeout=3)).raise_for_status().json()
                if not isinstance(version_info, dict) or "error" in version_info:
                    raise ValueError
                version = version_info.get("version")
                if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+[A-Za-z0-9.+-]{0,48}", version):
                    raise ValueError
                inventory = (await client.get(f"{url}/api/tags", timeout=3)).raise_for_status().json()
                if not isinstance(inventory, dict) or "error" in inventory:
                    raise ValueError
                rows = inventory.get("models")
                if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                    raise ValueError
        except (httpx.HTTPError, ValueError):
            raise LocalInferenceUnavailableError(
                "Ollama 버전과 모델 목록을 확인하지 못했어요. 주소와 실행 상태를 확인해 주세요."
            ) from None

        models: list[InstalledOllamaModel] = []
        seen: set[str] = set()
        for row in rows:
            name, details, digest = row.get("name"), row.get("details"), row.get("digest")
            if not isinstance(name, str) or not name:
                continue
            if name in seen:
                raise ValidationDahriError("이름이 같은 모델이 여러 개라서 구분할 수 없어요.")
            seen.add(name)
            if (
                {"remote_model", "remote_host", "error"}.intersection(row)
                or row.get("model", name) != name
                or not isinstance(details, dict) or details.get("format") != "gguf"
                or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)
            ):
                continue
            try:
                if validate_model_tag(name) != name:
                    continue
            except ValidationDahriError:
                continue
            size = details.get("parameter_size")
            if not isinstance(size, str) or not re.fullmatch(r"\d{1,6}(?:\.\d{1,4})?[MBT]", size):
                size = None
            models.append(InstalledOllamaModel(name=name, digest=digest, parameter_size=size))
        return OllamaInventory(base_url=url, version=version, models=models)

    async def start_ollama_runtime(self, config: DahriConfig) -> RuntimeStartResult:
        endpoint = validate_loopback_url(config.ollama_base_url, exclude_port=self._exclude_port)
        host_port = urlsplit(endpoint).netloc
        t0 = time.perf_counter()

        async with self._runtime_start_lock:
            reachable, _, _ = await asyncio.to_thread(self._probe_ollama_fn, endpoint)
            binary = await asyncio.to_thread(self._binary_locator, "ollama")
            if reachable:
                result = RuntimeStartResult(
                    started=False,
                    already_running=True,
                    reachable=True,
                    binary_path=binary,
                    host=host_port,
                    message_ko="로컬 AI 엔진(Ollama)이 이미 실행 중이에요.",
                )
                self._log(
                    "INFO",
                    "runtime_start",
                    "Ollama already running on loopback",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    fields={"host": host_port, "already_running": True},
                )
                return result

            if not binary:
                result = RuntimeStartResult(
                    started=False,
                    already_running=False,
                    reachable=False,
                    binary_path=None,
                    host=host_port,
                    message_ko="로컬 AI 엔진(Ollama)이 아직 설치되지 않았어요. brew install ollama 또는 Ollama 앱을 먼저 설치해 주세요.",
                )
                self._log(
                    "WARNING",
                    "runtime_start_missing_binary",
                    "Ollama binary not found on host",
                    fields={"host": host_port},
                )
                return result

            env = dict(os.environ)
            env["OLLAMA_HOST"] = host_port
            env["OLLAMA_NO_CLOUD"] = "1"
            try:
                await asyncio.to_thread(self._process_spawner, [binary, "serve"], env)
            except Exception as exc:
                self._log(
                    "ERROR",
                    "runtime_start_error",
                    f"Failed to launch Ollama: {type(exc).__name__}",
                    fields={"host": host_port},
                )
                return RuntimeStartResult(
                    started=False,
                    already_running=False,
                    reachable=False,
                    binary_path=binary,
                    host=host_port,
                    message_ko="로컬 AI 엔진을 시작하지 못했어요. 터미널에서 ollama serve로 직접 확인해 주세요.",
                )

            deadline = time.monotonic() + self._runtime_start_timeout_s
            while time.monotonic() < deadline:
                reachable, _, _ = await asyncio.to_thread(self._probe_ollama_fn, endpoint)
                if reachable:
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    self._log(
                        "INFO",
                        "runtime_started",
                        "Local Ollama runtime started and reachable",
                        duration_ms=elapsed_ms,
                        fields={"host": host_port, "binary_path": binary},
                    )
                    return RuntimeStartResult(
                        started=True,
                        already_running=False,
                        reachable=True,
                        binary_path=binary,
                        host=host_port,
                        message_ko="로컬 AI 엔진을 켰어요.",
                    )
                await asyncio.sleep(0.25)

            self._log(
                "WARNING",
                "runtime_start_timeout",
                "Timed out waiting for Ollama loopback readiness",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                fields={"host": host_port},
            )
            return RuntimeStartResult(
                started=True,
                already_running=False,
                reachable=False,
                binary_path=binary,
                host=host_port,
                message_ko="로컬 AI 엔진을 켜는 데 시간이 초과됐어요. 터미널에서 ollama serve로 직접 확인해 주세요.",
            )

    def _is_pull_active(self) -> bool:
        return self._pull_task is not None and not self._pull_task.done()

    async def start_pull(
        self,
        config: DahriConfig,
        *,
        model: str,
        additional_models: list[str] | None = None,
        conversation_pack: bool = False,
    ) -> ModelPullState:
        endpoint = "" if conversation_pack else validate_loopback_url(
            config.ollama_base_url, exclude_port=self._exclude_port
        )
        primary = validate_model_tag(model)
        extras: list[str] = []
        for raw_extra in additional_models or []:
            tag = validate_model_tag(raw_extra)
            if tag != primary and tag not in extras:
                extras.append(tag)
        queue = [primary, *extras]
        if conversation_pack and queue != [CHAT_MODEL]:
            raise ValidationDahriError("지금 설정에서는 추가 대화 모델을 받을 수 없어요.")

        async with self._pull_lock:
            if self._is_pull_active():
                current_model = self._pull_state.model if self._pull_state else "unknown"
                raise BatchAlreadyCommittingError(
                    f"이미 다른 모델({current_model})을 내려받고 있어요.",
                    details={
                        "subcode": "E_MODEL_PULL_IN_PROGRESS",
                        "active_model": current_model,
                    },
                )
            now = datetime.now(UTC).isoformat()
            state = ModelPullState(
                active=True,
                conversation_pack=conversation_pack,
                model=primary,
                queue=queue,
                model_count=len(queue),
                status="따리 대화 엔진 준비 중" if conversation_pack else "pulling manifest",
                phase="starting",
                completed_bytes=0,
                total_bytes=0,
                percent=0.0,
                error=None,
                started_at=now,
                updated_at=now,
            )
            self._pull_state = state
            self._pull_task = asyncio.create_task(
                self._run_pull_queue(endpoint, queue, now, self.optional_chat(config) if conversation_pack else None),
                name=f"dahri-model-pull-{primary}",
            )

        self._log(
            "INFO",
            "pull_start",
            f"모델 내려받기 시작: {', '.join(queue)}",
            fields={"model": primary, "queue": queue},
        )
        self._broadcast_pull_state(state)
        return state

    async def _run_pull_queue(
        self,
        ollama_base_url: str,
        queue: list[str],
        started_at: str,
        pack: OptionalChat | None = None,
    ) -> None:
        t0 = time.perf_counter()
        current_model = queue[0]
        try:
            if pack:
                await pack.install_engine()
                ollama_base_url = await pack.endpoint()
            async with self._http_client_factory() as client:
                for idx, current_model in enumerate(queue):
                    pending = queue[idx:]
                    self._publish_pull(
                        ModelPullState(
                            active=True,
                            conversation_pack=pack is not None,
                            model=current_model,
                            queue=pending,
                            model_count=len(queue),
                            status="pulling manifest",
                            phase="starting",
                            started_at=started_at,
                            updated_at=datetime.now(UTC).isoformat(),
                        )
                    )
                    await self._pull_one(client, ollama_base_url, current_model, gguf=pack is not None)
                    ok, models, _ = await asyncio.to_thread(self._probe_ollama_fn, ollama_base_url)
                    if not ok or not model_matches_installed(current_model, models):
                        raise RuntimeError("설치 목록에서 요청한 모델을 확인하지 못했어요.")
                    if pack:
                        inventory = await self.inspect_ollama(ollama_base_url)
                        if not pack.installed or not any(m.name == current_model for m in inventory.models):
                            raise RuntimeError("로컬 대화 모델의 설치 형식을 확인하지 못했어요.")
                        # No server needs to stay up while the user decides whether to switch.
                        await pack.close()
        except asyncio.CancelledError:
            if pack:
                await pack.close()
            self._finish_pull("cancelled")
            raise
        except Exception as exc:
            if pack:
                await pack.close()
            message = (
                "모델을 내려받는 데 시간이 오래 걸려 멈췄어요."
                if isinstance(exc, httpx.TimeoutException)
                else (str(exc)[:200] or type(exc).__name__)
            )
            if pack and not isinstance(exc, (ValueError, RuntimeError)):
                message = "추가 모델을 받지 못했어요. 연결 상태와 디스크 여유 공간을 확인해 주세요."
            self._finish_pull("error", message)
            self._log(
                "ERROR",
                "pull_error",
                "모델 내려받기 실패",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                fields={"model": current_model, "error_type": type(exc).__name__},
            )
        else:
            self._finish_pull("completed")
            self._log(
                "INFO",
                "pull_complete",
                "모델 설치 확인",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                fields={"models": queue},
            )

    async def _pull_one(self, client: httpx.AsyncClient, endpoint: str, model: str, *, gguf: bool = False) -> None:
        last_emit = 0.0
        success = False
        async with client.stream(
            "POST",
            f"{endpoint}/api/pull",
            json={"name": model, "stream": True, **({"runner": "llamacpp"} if gguf else {})},
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.strip():
                    continue
                frame = json.loads(line)
                if not isinstance(frame, dict):
                    raise ValueError("잘못된 다운로드 응답이에요.")
                if "error" in frame:
                    raise RuntimeError(str(frame["error"])[:200])
                status = frame.get("status")
                if success or not isinstance(status, str) or not status.strip():
                    raise ValueError("다운로드 응답 순서를 확인할 수 없어요.")
                success = status == "success"
                phase = _classify_pull_phase(status)
                completed, total = frame.get("completed", 0), frame.get("total", 0)
                if any(type(n) is not int or n < 0 for n in (completed, total)):
                    raise ValueError("잘못된 전송량이에요.")
                # One Ollama frame describes a layer. It cannot predict queue progress.
                pct = round(min(100.0, completed / total * 100), 1) if total else 0.0
                prev = self._pull_state
                assert prev is not None
                self._pull_state = prev.model_copy(
                    update={
                        "status": status,
                        "phase": phase,
                        "completed_bytes": completed,
                        "total_bytes": total,
                        "percent": pct,
                        "updated_at": datetime.now(UTC).isoformat(),
                    }
                )
                now = time.monotonic()
                if phase != prev.phase or now - last_emit >= 0.25:
                    self._broadcast_pull_state(self._pull_state)
                    last_emit = now
        if not success:
            raise RuntimeError("다운로드 완료 신호를 받지 못했어요.")

    def _publish_pull(self, state: ModelPullState) -> None:
        self._pull_state = state
        self._broadcast_pull_state(state)

    def _finish_pull(
        self,
        phase: Literal["completed", "cancelled", "error"],
        error: str | None = None,
    ) -> None:
        prev = self._pull_state
        if prev is None or not prev.active:
            return
        self._publish_pull(
            prev.model_copy(
                update={
                    "active": False,
                    "queue": [],
                    "phase": phase,
                    "error": error,
                    "status": "success" if phase == "completed" else phase,
                    "percent": 100.0 if phase == "completed" else 0.0,
                    "updated_at": datetime.now(UTC).isoformat(),
                }
            )
        )

    async def cancel_pull(self, *, started_at: str) -> PullCancelResult:
        # The server-issued start timestamp identifies the single in-flight transfer.
        async with self._pull_lock:
            task, state = self._pull_task, self._pull_state
            if task is None or task.done() or state is None or state.started_at != started_at:
                return PullCancelResult(cancelled=False)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                await asyncio.wait_for(task, timeout=2.0)
            # A task cancelled before its first event-loop tick never enters its try block.
            self._finish_pull("cancelled")
            self._log("WARNING", "pull_cancel", "모델 내려받기 취소", fields={"model": state.model})
            return PullCancelResult(cancelled=True, model=state.model)

    async def verify_ollama(
        self,
        config: DahriConfig,
        *,
        base_url: str,
        chat_model: str,
        apply: bool,
        expected_digest: str | None,
        make_probe: Callable[[ModelProfileSpec], LocalQwenInferenceAdapter],
    ) -> tuple[ModelProfileSpec, OllamaConnectionResult]:
        """Only the latest successful test can be applied, once, after another live check."""
        self._ollama_check_epoch += 1
        epoch = self._ollama_check_epoch
        previous, self._checked_ollama = self._checked_ollama, None
        url = validate_loopback_url(base_url, exclude_port=self._exclude_port)
        tag = validate_model_tag(chat_model)
        if not re.fullmatch(r"(?:[\w.-]+/)?[\w.-]+:[\w.-]+", tag):
            raise ValidationDahriError("태그를 포함한 모델 이름을 입력해 주세요.", param="chat_model")

        candidate = ollama_chat_spec(url, tag)
        if apply and config.selection_source == "environment":
            raise ValidationDahriError("실행 환경에서 모델을 고정했어요.", param="chat_model")
        if apply and (not previous or previous[0] != candidate):
            raise ValidationDahriError("이 주소와 모델을 다시 확인해 주세요.", param="base_url")

        result = OllamaConnectionResult(
            base_url=url, chat_model=tag,
            message_ko="서버에서 이 로컬 모델을 찾지 못했어요. 목록을 다시 확인해 주세요.",
        )
        try:
            inventory = await self.inspect_ollama(url)
        except LocalInferenceUnavailableError:
            return candidate, result
        selected = next((m for m in inventory.models if m.name == tag), None)
        if not selected:
            return candidate, result
        if ((expected_digest and expected_digest != selected.digest)
                or (apply and previous != (candidate, selected.digest))):
            raise ValidationDahriError("모델이 바뀌었어요. 목록을 다시 확인해 주세요.")
        result.parameter_size = selected.parameter_size
        result.message_ko = "로컬 모델의 응답을 확인하지 못했어요. 실행 상태를 확인해 주세요."
        try:
            verified = await _check_chat(make_probe(candidate))
        except Exception:
            # Never expose a provider response containing a path or user input.
            return candidate, result
        if not verified:
            return candidate, result
        after = await self.inspect_ollama(url)
        if selected not in after.models or epoch != self._ollama_check_epoch:
            raise ValidationDahriError("응답 확인 중 모델이 바뀌었어요. 다시 확인해 주세요.")
        if not apply:
            self._checked_ollama = (candidate, selected.digest)
        result.verified = True
        result.message_ko = "설치 목록과 대화 응답을 확인했어요."
        return candidate, result

    async def verify_connection(
        self,
        config: DahriConfig,
        *,
        make_probe: Callable[[ModelProfileSpec], LocalQwenInferenceAdapter] | None,
        capability: Literal["chat", "embed"] = "chat",
        profile_id: ModelProfileId | None = None,
        active_spec: ModelProfileSpec | None = None,
    ) -> ConnectionVerifyResult:
        """Test exactly one installed capability with synthetic input and no session history."""
        status = await self.inspect_status(config, active_spec=active_spec, quick=True)
        target = profile_id or status.active_profile
        item = next((i for i in status.profiles if i.profile_id == target), None)
        if item is None:
            raise ValidationDahriError("확인할 모델이 설정되어 있지 않아요.", param="profile_id")
        spec = item.spec
        chat = capability == "chat"
        installed = (
            item.chat_model_ready if chat else bool(spec.embed_model and item.embed_model_ready)
        )
        omlx = chat and spec.backend == "openai_compat_local"
        reachable = item.reachable if chat else status.ollama_reachable
        latency = status.omlx_latency_ms if omlx else status.ollama_latency_ms
        if chat and spec.base_url != (config.omlx_base_url if omlx else config.ollama_base_url):
            latency = None
        label = "대화" if chat else "검색"
        verified = False
        if not reachable:
            msg = f"{label} 엔진에 연결할 수 없어요. 로컬 주소와 실행 상태를 확인해 주세요."
        elif not installed:
            msg = f"{label} 모델 설치를 확인해 주세요."
        else:
            start = time.perf_counter()
            if make_probe is not None:
                try:
                    probe = make_probe(spec)
                    if chat:
                        verified = await _check_chat(probe)
                    else:
                        vectors = await probe.embed(["따리 검색 확인"], keep_alive=spec.keep_alive)
                        verified = (
                            len(vectors) == 1
                            and len(vectors[0]) == 1024
                            and all(math.isfinite(n) for n in vectors[0])
                        )
                except Exception:
                    # Worker errors may include raw provider output. Only expose the outcome.
                    verified = False
            latency = round((time.perf_counter() - start) * 1000, 1)
            msg = (
                f"{label} 모델 응답을 확인했어요 ({round(latency)}ms)."
                if verified
                else f"{label} 모델 응답을 확인하지 못했어요. 잠시 후 다시 시도해 주세요."
            )
        self._log(
            "INFO" if verified else "WARNING",
            "verify_connection",
            msg,
            fields={"profile_id": target, "capability": capability, "verified": verified},
        )
        return ConnectionVerifyResult(
            capability=capability,
            verified=verified,
            profile_id=target,
            backend=spec.backend if chat else spec.embed_backend or "ollama_local",
            base_url=spec.base_url if chat else spec.embed_base_url or config.ollama_base_url,
            reachable=reachable,
            chat_model=spec.chat_model,
            chat_model_ready=item.chat_model_ready,
            embed_model=spec.embed_model,
            embed_model_ready=item.embed_model_ready,
            overall_ready=item.chat_model_ready,
            missing_models=item.missing_models,
            latency_ms=latency,
            message_ko=msg,
        )

    async def update_endpoints(
        self,
        config: DahriConfig,
        *,
        omlx_base_url: str | None = None,
        ollama_base_url: str | None = None,
    ) -> DahriConfig:
        if ollama_base_url is not None and ollama_base_url != config.ollama_base_url:
            endpoint = validate_loopback_url(ollama_base_url, exclude_port=self._exclude_port)
            reachable, _, _ = await asyncio.to_thread(self._probe_ollama_fn, endpoint)
            if not reachable:
                raise LocalInferenceUnavailableError("Ollama 서버에 연결하지 못해 주소를 저장하지 않았어요.")
        async with self._pull_lock:
            if self._is_pull_active():
                raise BatchAlreadyCommittingError(
                    "모델을 내려받는 동안에는 로컬 엔진 주소를 바꿀 수 없어요.",
                    details={"subcode": "E_MODEL_PULL_IN_PROGRESS"},
                )
        updated = await asyncio.to_thread(
            update_endpoints_config,
            config.data_dir,
            omlx_base_url=omlx_base_url,
            ollama_base_url=ollama_base_url,
            exclude_port=self._exclude_port,
        )
        self._log(
            "INFO",
            "endpoints_updated",
            "로컬 모델 엔진 주소를 변경했어요.",
            fields={
                "omlx_base_url": updated.omlx_base_url,
                "ollama_base_url": updated.ollama_base_url,
            },
        )
        return updated

    async def aclose(self) -> None:
        task = self._pull_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, TimeoutError, Exception):
                await asyncio.wait_for(task, timeout=2.0)
        if self._optional:
            await self._optional.close()


__all__ = [
    "ConnectionVerifyResult",
    "LocalModelManager",
    "ModelEndpointsResponse",
    "ModelOnboardingStatus",
    "ModelPullPhase",
    "ModelPullState",
    "ProfileReadinessItem",
    "PullCancelResult",
    "RuntimeStartResult",
    "recommend_profile_for_ram",
    "validate_model_tag",
]
