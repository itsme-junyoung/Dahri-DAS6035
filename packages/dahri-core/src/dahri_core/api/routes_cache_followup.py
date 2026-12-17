"""Authenticated project cache outcomes and suggestion preferences."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, StrictBool

from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.errors import ValidationDahriError
from dahri_core.steward.cache_followup import CacheFollowup, recent, set_paused

router = APIRouter(prefix="/api/v1/steward", tags=["steward"])
AuthState = Annotated[DahriAppState, Depends(require_auth)]


class CachePauseRequest(BaseModel):
    paused: StrictBool


@router.get("/cache-followups")
def get_cache_followups(state: AuthState) -> list[CacheFollowup]:
    svc = state.steward_service
    if svc.personal is None:
        return []
    return recent(svc.personal.caches, svc.config, svc.clock.now())


@router.post("/cache-followups/{key}")
def pause_cache_followup(key: str, body: CachePauseRequest, state: AuthState) -> CacheFollowup:
    svc = state.steward_service
    if svc.personal is None:
        raise ValidationDahriError("연결된 프로젝트를 다시 확인해 주세요.", param="key")
    return set_paused(svc.personal.caches, svc.config, svc.clock.now(), key, body.paused)
