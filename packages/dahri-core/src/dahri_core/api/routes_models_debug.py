"""Loopback local model provisioning and developer debug log routes (/api/v1/models/*, /api/v1/debug/*)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from dahri_core.adapters.local_qwen_inference import LocalQwenInferenceAdapter
from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.config import InferenceOverrides, update_chat_provider
from dahri_core.errors import ValidationDahriError
from dahri_core.models.manager import (
    ConnectionVerifyResult,
    ModelEndpointsResponse,
    ModelOnboardingStatus,
    ModelPullState,
    OllamaConnectionResult,
    OllamaInventory,
    PullCancelResult,
    RuntimeStartResult,
)
from dahri_core.observability.debug_log import DebugLogEntry, DebugLogLevel
from dahri_core.schemas import ModelProfileId, ModelProfileSpec

router = APIRouter(prefix="/api/v1", tags=["models-and-debug"])

AuthState = Annotated[DahriAppState, Depends(require_auth)]


class RuntimeStartRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    runtime: str = "ollama"


class ModelPullRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    additional_models: list[str] = Field(default_factory=list)
    conversation_pack: bool = False


class PullCancelRequest(BaseModel):
    started_at: str = Field(min_length=1, max_length=64)


class ConnectionVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile_id: ModelProfileId | None = None
    capability: Literal["chat", "embed"] = "chat"


class OllamaConnectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str
    chat_model: str
    expected_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    apply: bool = Field(default=False, strict=True)


class ModelEndpointsPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    omlx_base_url: str | None = None
    ollama_base_url: str | None = None


class OllamaInspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(max_length=256)


class DebugLogsResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    level: DebugLogLevel
    log_path: str
    total_in_ring: int
    entries: list[DebugLogEntry] = Field(default_factory=list)


class DebugLevelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: DebugLogLevel


class DebugLevelResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    level: DebugLogLevel


@router.get("/models/status", response_model=ModelOnboardingStatus)
async def get_models_status(state: AuthState) -> ModelOnboardingStatus:
    """Inspect local oMLX/Ollama reachability, exact model readiness, RAM recommendation & pull state."""
    return await state.model_manager.inspect_status(
        state.config,
        active_spec=state.inference.active_profile,
    )


@router.post("/models/runtime/start", response_model=RuntimeStartResult)
async def start_local_runtime(
    state: AuthState,
    body: RuntimeStartRequest | None = None,
) -> RuntimeStartResult:
    """Start local Ollama runtime on loopback with OLLAMA_NO_CLOUD=1."""
    _ = body
    return await state.model_manager.start_ollama_runtime(state.config)


@router.post("/models/pull", response_model=ModelPullState, status_code=202)
async def start_model_pull(
    body: ModelPullRequest,
    state: AuthState,
) -> ModelPullState:
    """Start single-flight streaming model pull via loopback Ollama /api/pull."""
    return await state.model_manager.start_pull(
        state.config,
        model=body.model,
        additional_models=body.additional_models,
        conversation_pack=body.conversation_pack,
    )


@router.post("/models/pull/cancel", response_model=PullCancelResult)
async def cancel_model_pull(state: AuthState, body: PullCancelRequest) -> PullCancelResult:
    """Cancel an active streaming model pull cleanly."""
    return await state.model_manager.cancel_pull(started_at=body.started_at)


@router.post("/models/ollama/inspect")
async def inspect_ollama(body: OllamaInspectRequest, state: AuthState) -> OllamaInventory:
    return await state.model_manager.inspect_ollama(body.base_url)


def probe_factory(state: DahriAppState) -> Callable[[ModelProfileSpec], LocalQwenInferenceAdapter] | None:
    if not isinstance(state.inference, LocalQwenInferenceAdapter):
        return None
    return lambda spec: LocalQwenInferenceAdapter(
        config=state.config,
        spec=spec,
        probe_host=state.platform.probe_host_governor,
        request_timeout_s=30.0,
    )


@router.post("/models/verify", response_model=ConnectionVerifyResult)
async def verify_model_connection(
    state: AuthState,
    body: ConnectionVerifyRequest | None = None,
) -> ConnectionVerifyResult:
    """Check one capability without switching the running profile or reading user data."""
    profile_id = body.profile_id if body is not None else None
    return await state.model_manager.verify_connection(
        state.config,
        profile_id=profile_id,
        capability=body.capability if body else "chat",
        make_probe=probe_factory(state),
        active_spec=state.inference.active_profile,
    )


@router.post("/models/ollama")
async def check_ollama_connection(
    body: OllamaConnectionRequest,
    state: AuthState,
) -> OllamaConnectionResult:
    config = state.config
    spec, result = await state.model_manager.verify_ollama(
        config,
        base_url=body.base_url,
        chat_model=body.chat_model,
        apply=body.apply,
        expected_digest=body.expected_digest,
        make_probe=lambda candidate: LocalQwenInferenceAdapter(
            config=config,
            spec=candidate,
            probe_host=state.platform.probe_host_governor,
            request_timeout_s=30.0,
        ),
    )
    if body.apply and result.verified:
        if state.config is not config:
            raise ValidationDahriError("설정이 바뀌었어요. 다시 확인해 주세요.", param="base_url")
        pair = InferenceOverrides(base_url=spec.base_url, chat_model=spec.chat_model)
        updated = update_chat_provider(config, "ollama", connection=pair)
        state.apply_config(updated)
        result.applied = True
        result.message_ko = "대화에만 이 Ollama 모델을 연결했어요."
        if config.chat_provider != "ollama" or config.chat_ollama != pair:
            state.broadcaster.publish(
                "profile_changed", run_id="profile",
                data={"chat_provider": "ollama", "initial_setup": config.first_chat_setup},
            )
        if config.chat_provider == "local" and not (
            state.model_manager.chat_pull and state.model_manager.chat_pull.active
        ):
            await state.model_manager.optional_chat(config).close()
    return result


@router.patch("/models/endpoints", response_model=ModelEndpointsResponse)
async def patch_model_endpoints(
    body: ModelEndpointsPatchRequest,
    state: AuthState,
) -> ModelEndpointsResponse:
    """Validate and atomically persist loopback oMLX/Ollama endpoints, propagating to live state."""
    previous = state.inference.active_profile
    updated = await state.model_manager.update_endpoints(
        state.config,
        omlx_base_url=body.omlx_base_url,
        ollama_base_url=body.ollama_base_url,
    )
    state.apply_config(updated)
    reconfigure_fn = getattr(state.inference, "reconfigure", None)
    if callable(reconfigure_fn):
        await asyncio.to_thread(reconfigure_fn, updated)
    status = await state.model_manager.inspect_status(
        updated,
        active_spec=state.inference.active_profile,
    )
    if state.inference.active_profile != previous:
        state.broadcaster.publish(
            "profile_changed",
            run_id="models",
            data={
                "active_profile": status.active_profile,
                "omlx_base_url": updated.omlx_base_url,
                "ollama_base_url": updated.ollama_base_url,
                "backend_ready": status.active_overall_ready,
            },
        )
    return ModelEndpointsResponse(
        omlx_base_url=updated.omlx_base_url,
        ollama_base_url=updated.ollama_base_url,
        active_profile=status.active_profile,
        active_overall_ready=status.active_overall_ready,
    )


@router.get("/debug/logs", response_model=DebugLogsResponse)
async def get_debug_logs(
    state: AuthState,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    level: Annotated[str | None, Query()] = None,
    subsystem: Annotated[str | None, Query()] = None,
    since_seq: Annotated[int | None, Query(ge=0)] = None,
) -> DebugLogsResponse:
    """Return recent structured debug activity entries from the in-memory ring buffer."""
    entries, total = state.debug_logger.tail(
        limit=limit,
        level=level,
        subsystem=subsystem,
        since_seq=since_seq,
    )
    return DebugLogsResponse(
        level=state.debug_logger.level,
        log_path=str(state.debug_logger.log_path),
        total_in_ring=total,
        entries=entries,
    )


@router.post("/debug/level", response_model=DebugLevelResponse)
async def set_debug_level(
    body: DebugLevelRequest,
    state: AuthState,
) -> DebugLevelResponse:
    """Update live server debug capture level (DEBUG | INFO | WARNING | ERROR)."""
    updated_level = state.debug_logger.set_level(body.level)
    return DebugLevelResponse(level=updated_level)


__all__: list[str] = [
    "DebugLevelRequest",
    "DebugLevelResponse",
    "DebugLogsResponse",
    "ModelEndpointsPatchRequest",
    "ModelPullRequest",
    "RuntimeStartRequest",
    "router",
]
