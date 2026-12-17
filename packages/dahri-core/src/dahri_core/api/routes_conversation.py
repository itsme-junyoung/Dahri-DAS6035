"""Thin FastAPI transport adapter for read-only conversation and model selection."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response

from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.api.routes_care import Service
from dahri_core.api.routes_models_debug import probe_factory
from dahri_core.api.routes_selection import eligible_items, selection_record
from dahri_core.care.service import MacCare
from dahri_core.conversation.engine import (
    ChatStatus,
    ConversationEngine,
    ConversationHit,
    ConversationRequest,
    ConversationResponse,
    ConversationTurn,
    ProviderChoice,
)

router = APIRouter(prefix="/api/v1", tags=["conversation"])
AuthState = Annotated[DahriAppState, Depends(require_auth)]


def _engine(state: DahriAppState, care: MacCare | None = None) -> ConversationEngine:
    return ConversationEngine(
        state,
        care=care,
        probe_factory_fn=probe_factory,
        eligible_items_fn=eligible_items,
        selection_record_fn=selection_record,
    )


@router.get("/conversation/provider")
async def chat_status(state: AuthState) -> ChatStatus:
    """Check system availability without loading weights or reading the user's files."""
    return await _engine(state).status()


@router.post("/conversation/prepare")
async def prepare_chat(state: AuthState) -> dict[str, bool]:
    return await _engine(state).prepare()


@router.post("/conversation/provider")
async def select_chat(state: AuthState, body: ProviderChoice) -> ProviderChoice:
    return await _engine(state).select_provider(body)


@router.post("/conversation")
async def converse(
    body: ConversationRequest,
    state: AuthState,
    response: Response,
    care: Service,
) -> ConversationResponse:
    response.headers["Cache-Control"] = "private, no-store"
    return await _engine(state, care).converse(body)


__all__ = [
    "ChatStatus",
    "ConversationHit",
    "ConversationRequest",
    "ConversationResponse",
    "ConversationTurn",
    "ProviderChoice",
    "router",
]
