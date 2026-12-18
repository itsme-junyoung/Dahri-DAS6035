"""Authenticated, read-only developer activity."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.steward.developer_activity import (
    DeveloperActivity,
    WorktreeSummary,
    compare_tools,
    inspect_disconnected_ide_workspaces,
    inspect_worktrees,
    review_worktrees,
)
from dahri_core.steward.growth import GrowthSuggestions, growth_by_subject, growth_suggestions
from dahri_core.steward.storage_proposals import StorageProposals, storage_proposals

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


@router.get("/storage-proposals")
def get_storage_proposals(
    state: Annotated[DahriAppState, Depends(require_auth)],
) -> StorageProposals:
    return storage_proposals(state)


@router.get("/storage-proposals/{id}/worktrees")
def get_proposal_worktrees(
    id: str,
    state: Annotated[DahriAppState, Depends(require_auth)],
) -> WorktreeSummary:
    svc = state.steward_service
    config = state.config
    if config.steward.enabled and config is svc.config is state.policy.config:
        now = svc.clock.now()
        subjects = svc.list_subject_defs(refresh=True)
        growth = growth_by_subject(svc.store, subjects, now)
        for subject in subjects:
            item = growth.get(subject.subject_id)
            if item and item.kind == "worktrees" and item.id == id and state.config is config:
                return review_worktrees(state.policy, subject, now)
    raise HTTPException(status_code=404, detail="현재 확인할 수 있는 작업 폴더 제안이 없습니다.")
