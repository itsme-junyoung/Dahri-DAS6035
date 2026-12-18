"""Loopback local model provisioning and developer debug log routes (/api/v1/models/*, /api/v1/debug/*)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.config import update_chat_provider
from dahri_core.errors import BatchAlreadyCommittingError, ValidationDahriError
from dahri_core.models.manager import (
    ModelOnboardingStatus,
    ModelPullState,
    PullCancelResult,
)
from dahri_core.models.optional_chat import CHAT_MODEL
from dahri_core.observability.debug_log import DebugLogEntry, DebugLogLevel

router = APIRouter(prefix="/api/v1", tags=["models-and-debug"])

AuthState = Annotated[DahriAppState, Depends(require_auth)]


class ModelPullRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    additional_models: list[str] = Field(default_factory=list)
    conversation_pack: bool = False


class PullCancelRequest(BaseModel):
    started_at: str = Field(min_length=1, max_length=64)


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
    return state.model_manager.pack_status(state.config)


@router.post("/models/pull", response_model=ModelPullState, status_code=202)
async def start_model_pull(
    body: ModelPullRequest,
    state: AuthState,
) -> ModelPullState:
    """Start single-flight streaming model pull via loopback Ollama /api/pull."""
    if not body.conversation_pack or body.model != CHAT_MODEL or body.additional_models:
        raise ValidationDahriError("따리 전용 Qwen3.5 4B만 다운로드할 수 있습니다.", param="model")
    if state.model_manager.optional_chat(state.config).installed:
        raise BatchAlreadyCommittingError("이미 설치되어 있습니다. 응답을 확인해 주세요.")
    if state.config.conversation_provider == "local":
        # A previous installation's activation cannot authorize a replacement.
        state.apply_config(update_chat_provider(state.config, "off"))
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
    "ModelPullRequest",
    "router",
]
