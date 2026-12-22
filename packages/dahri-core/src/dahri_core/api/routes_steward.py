"""Authenticated FastAPI routes for storage observations, personal suggestions, and cleanup."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from dahri_core.api.app import DahriAppState, _is_dir_readable, require_auth
from dahri_core.config import update_steward_config
from dahri_core.schemas import (
    CleanupRecipePreview,
    CleanupRecipePreviewRequest,
    CleanupRecipeRunRequest,
    CleanupRunRecord,
    FileRevealRequest,
    FileRevealResponse,
    InsightActionRequest,
    InsightBucket,
    InsightStatus,
    NotificationDeliveredResponse,
    PendingNotificationItem,
    PersonalReviewItem,
    PersonalReviewResponse,
    RoutineCreateRequest,
    RoutineDeleteResponse,
    RoutinePatchRequest,
    SeriesWindow,
    SimulateRequest,
    StewardConfig,
    StewardInsightItem,
    StewardRoutineItem,
    StewardStatusResponse,
    SubjectPrefsPatchRequest,
    SubjectSeriesResponse,
    WatchSubjectSummary,
)
from dahri_core.steward.service import StewardService
from dahri_core.storage.file_access import reveal_file_in_finder

router = APIRouter(prefix="/api/v1/steward", tags=["steward"])
AuthState = Annotated[DahriAppState, Depends(require_auth)]


def get_steward_service(state: AuthState) -> StewardService:
    return state.steward_service


Service = Annotated[StewardService, Depends(get_steward_service)]


@router.get("/status", response_model=StewardStatusResponse)
async def get_steward_status(svc: Service) -> StewardStatusResponse:
    return await asyncio.to_thread(svc.get_status)


@router.get("/subjects", response_model=list[WatchSubjectSummary])
async def list_steward_subjects(svc: Service) -> list[WatchSubjectSummary]:
    return await asyncio.to_thread(svc.list_subjects)


@router.patch("/subjects/{subject_id}/prefs", response_model=WatchSubjectSummary)
async def patch_steward_subject_prefs(
    subject_id: str,
    body: SubjectPrefsPatchRequest,
    svc: Service,
) -> WatchSubjectSummary:
    return await asyncio.to_thread(svc.patch_subject_prefs, subject_id, body)


@router.get("/subjects/{subject_id}/series", response_model=SubjectSeriesResponse)
async def get_steward_subject_series(
    subject_id: str,
    svc: Service,
    window: Annotated[SeriesWindow, Query()] = "7d",
    synthetic_only: bool | None = None,
) -> SubjectSeriesResponse:
    return await asyncio.to_thread(svc.get_subject_series, subject_id, window, synthetic_only)


@router.get("/insights", response_model=list[StewardInsightItem])
async def list_steward_insights(
    svc: Service,
    bucket: Annotated[InsightBucket, Query()] = "active",
    status: Annotated[InsightStatus | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    insight_id: Annotated[str | None, Query(alias="id", max_length=64)] = None,
) -> list[StewardInsightItem]:
    return await asyncio.to_thread(
        lambda: svc.list_insights(bucket=bucket, status=status, limit=limit, insight_id=insight_id)
    )


@router.get("/insights/{insight_id}/review", response_model=PersonalReviewResponse)
async def get_personal_review(insight_id: str, svc: Service) -> PersonalReviewResponse:
    return await asyncio.to_thread(svc.review_personal, insight_id)


class PreparedCleanup(BaseModel):
    insight_id: str
    items: list[PersonalReviewItem]
    preview: CleanupRecipePreview


@router.post("/insights/{insight_id}/prepare", response_model=PreparedCleanup | None)
async def prepare_cleanup(insight_id: str, svc: Service) -> PreparedCleanup | None:
    prepared = await svc.prepare_cleanup(insight_id)
    if prepared is None:
        return None
    target_id, items, preview = prepared
    return PreparedCleanup(insight_id=target_id, items=items, preview=preview)


@router.get(
    "/cleanup-runs",
    response_model=list[CleanupRunRecord],
    response_model_exclude={"__all__": {"output_tail_redacted"}},
)
async def list_cleanup_runs(
    svc: Service,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[CleanupRunRecord]:
    return await asyncio.to_thread(svc.store.list_cleanup_runs, limit)


@router.get("/cleanup-runs/{run_id}", response_model=CleanupRunRecord | None, response_model_exclude={"output_tail_redacted"})
async def get_cleanup_run(run_id: str, svc: Service) -> CleanupRunRecord | None:
    return await asyncio.to_thread(svc.store.get_cleanup_run, run_id)


@router.post("/insights/{insight_id}/reveal/{item_key}", response_model=FileRevealResponse)
async def reveal_personal_file(insight_id: str, item_key: str, state: AuthState) -> FileRevealResponse:
    cfg = state.config
    [row] = await asyncio.to_thread(state.steward_service.personal_selection, insight_id, [item_key])
    if cfg is not state.config or row.file_id is None:
        raise state.steward_service._selection_changed()
    return await reveal_file_in_finder(FileRevealRequest(file_id=row.file_id), state)


@router.post("/insights/{insight_id}/action", response_model=StewardInsightItem)
async def apply_steward_insight_action(
    insight_id: str,
    body: InsightActionRequest,
    svc: Service,
) -> StewardInsightItem:
    return await asyncio.to_thread(svc.apply_insight_action, insight_id, body)


@router.get("/notifications/pending", response_model=list[PendingNotificationItem])
async def list_pending_steward_notifications(svc: Service) -> list[PendingNotificationItem]:
    # Strictly read-only (Master Plan §1.4 C): delivery creation lives in InsightEvaluatorPort ticks.
    return await asyncio.to_thread(svc.list_pending_notifications)


@router.post(
    "/notifications/{notification_id}/delivered",
    response_model=NotificationDeliveredResponse,
)
async def mark_steward_notification_delivered(
    notification_id: str,
    svc: Service,
) -> NotificationDeliveredResponse:
    return await asyncio.to_thread(svc.mark_notification_delivered, notification_id)


@router.get("/routines", response_model=list[StewardRoutineItem])
async def list_steward_routines(svc: Service) -> list[StewardRoutineItem]:
    return await asyncio.to_thread(svc.list_routines)


@router.post("/routines", response_model=StewardRoutineItem, status_code=201)
async def create_steward_routine(
    body: RoutineCreateRequest,
    svc: Service,
) -> StewardRoutineItem:
    return await asyncio.to_thread(svc.create_routine, body)


@router.patch("/routines/{routine_id}", response_model=StewardRoutineItem)
async def patch_steward_routine(
    routine_id: str,
    body: RoutinePatchRequest,
    svc: Service,
) -> StewardRoutineItem:
    return await asyncio.to_thread(svc.patch_routine, routine_id, body)


@router.delete("/routines/{routine_id}", response_model=RoutineDeleteResponse)
async def delete_steward_routine(
    routine_id: str,
    svc: Service,
) -> RoutineDeleteResponse:
    return await asyncio.to_thread(svc.delete_routine, routine_id)


@router.post("/recipes/{recipe_id}/preview", response_model=CleanupRecipePreview)
async def preview_steward_recipe(
    recipe_id: str,
    svc: Service,
    body: CleanupRecipePreviewRequest | None = None,
) -> CleanupRecipePreview:
    return await svc.preview_recipe(recipe_id, body)


@router.post("/recipes/{recipe_id}/run", response_model=CleanupRunRecord)
async def run_steward_recipe(
    recipe_id: str,
    body: CleanupRecipeRunRequest,
    svc: Service,
) -> CleanupRunRecord:
    return await svc.run_recipe(recipe_id, body)


@router.post("/sample-now", response_model=StewardStatusResponse)
async def trigger_steward_sample_now(svc: Service) -> StewardStatusResponse:
    return await svc.sample_now()


@router.post("/simulate", response_model=StewardStatusResponse)
async def simulate_steward(
    body: SimulateRequest,
    svc: Service,
) -> StewardStatusResponse:
    return await svc.simulate(body)


@router.get("/trash-access")
async def trash_access(state: AuthState) -> bool | None:
    """Check the daemon's effective access only after explicit opt-in."""
    cfg = state.config.steward
    if not (cfg.enabled and cfg.trash_sentinel_enabled and cfg.trash_sentinel_watch_trash):
        return None
    readable = await asyncio.to_thread(_is_dir_readable, Path.home() / ".Trash")
    if cfg is not state.config.steward:
        return None
    # A running watcher may have omitted Trash before access was granted.
    # Rebuild its roots only on a real change, without saving preferences again.
    if readable is not None and state.trash_watch_readable is not None and readable != state.trash_watch_readable:
        state.watcher_reload_event.set()
    return readable


@router.get("/settings", response_model=StewardConfig)
async def get_steward_settings(state: AuthState) -> StewardConfig:
    return state.config.steward


@router.put("/settings", response_model=StewardConfig)
async def update_steward_settings(
    body: StewardConfig,
    state: AuthState,
) -> StewardConfig:
    async with state.steward_settings_lock:
        body = state.config.steward.model_copy(update=body.model_dump(exclude_unset=True))
        await asyncio.to_thread(update_steward_config, state.config.data_dir, steward=body)
        # Merge into the live in-memory config (do not clobber DI-injected fields with on-disk defaults).
        topics_changed = state.config.steward.active_banner_topics != body.active_banner_topics
        state.apply_config(state.config.model_copy(update={"steward": body}))
        if topics_changed:
            await asyncio.to_thread(state.steward_service.store.withdraw_disabled_banners, body)
    state.steward_service.log(
        "INFO", "settings_updated", "Steward settings updated", fields=body.model_dump(mode="json")
    )
    return state.config.steward


__all__ = ["get_steward_service", "router"]
