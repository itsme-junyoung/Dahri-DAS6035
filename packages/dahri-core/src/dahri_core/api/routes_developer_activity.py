"""Authenticated, read-only developer activity."""

from typing import Annotated

from fastapi import APIRouter, Depends

from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.steward.developer_activity import (
    DeveloperActivity,
    compare_tools,
    inspect_disconnected_ide_workspaces,
    inspect_worktrees,
)
from dahri_core.steward.growth import GrowthSuggestions, growth_suggestions

router = APIRouter(prefix="/api/v1/steward", tags=["steward"])


@router.get("/developer-activity")
def get_developer_activity(
    state: Annotated[DahriAppState, Depends(require_auth)], include_git: bool = False
) -> DeveloperActivity:
    svc = state.steward_service
    now = svc.clock.now()
    tools = compare_tools(svc.store, svc.list_subject_defs(), now)
    worktrees, notice = inspect_worktrees(state.policy, now) if include_git else (None, None)
    disconnected_workspaces, ide_notice = inspect_disconnected_ide_workspaces()
    return DeveloperActivity(
        tools=tools,
        worktrees=worktrees,
        git_notice=notice,
        disconnected_workspaces=disconnected_workspaces,
        ide_notice=ide_notice,
    )


@router.get("/growth")
def get_growth(
    state: Annotated[DahriAppState, Depends(require_auth)],
) -> GrowthSuggestions:
    svc = state.steward_service
    config = svc.config
    if not config.steward.enabled:
        return GrowthSuggestions(items=[])
    result = growth_suggestions(svc.store, svc.list_subject_defs(refresh=True), svc.clock.now())
    return result if svc.config is config else GrowthSuggestions(items=[])
