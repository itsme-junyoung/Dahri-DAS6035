"""Loopback FastAPI endpoints for Dahri Clean-Room Maintenance Engine (/api/v1/maintenance/*)."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from dahri_core import product_scope
from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.errors import (
    SUBCODE_QUARANTINE_BUSY,
    BatchAlreadyCommittingError,
    PolicyDeniedError,
)
from dahri_core.maintenance import cache_recheck, clean_now, ollama_update, tool_caches
from dahri_core.maintenance.ai_weights import (
    execute_ai_cow_dedup,
    plan_ai_cow_dedup,
    scan_ai_weights_inventory,
)
from dahri_core.maintenance.clean_catalog import execute_clean_caches, plan_clean_caches
from dahri_core.maintenance.ide_workspaces import (
    execute_ide_workspace_cleanup,
    plan_ide_workspace_cleanup,
)
from dahri_core.maintenance.installer_scanner import (
    execute_installer_cleanup,
    plan_installer_cleanup,
)
from dahri_core.maintenance.optimize import execute_system_optimize, plan_system_optimize
from dahri_core.maintenance.purge_scanner import execute_purge_artifacts, plan_purge_artifacts
from dahri_core.maintenance.schemas import (
    AiWeightCowPlanRequest,
    AiWeightCowPlanResponse,
    AiWeightsInventoryResponse,
    CleanPlanRequest,
    CleanPlanResponse,
    HistoricalOrphanScanResponse,
    IdeWorkspacePlanRequest,
    IdeWorkspacePlanResponse,
    InstallerPlanRequest,
    InstallerPlanResponse,
    MaintenanceAuditListResponse,
    MaintenanceExecuteRequest,
    MaintenanceExecuteResponse,
    OptimizeExecuteResponse,
    OptimizePlanRequest,
    OptimizePlanResponse,
    PurgePlanRequest,
    PurgePlanResponse,
    SlimInventoryResponse,
    SlimPlanRequest,
    SlimPlanResponse,
    SystemStatusSnapshot,
    UninstallExecuteRequest,
    UninstallInventoryResponse,
    UninstallPlanRequest,
    UninstallPlanResponse,
)
from dahri_core.maintenance.slim import execute_app_slim, list_slimmable_apps, plan_app_slim
from dahri_core.maintenance.status_service import _monitor_for_state, collect_system_status
from dahri_core.maintenance.uninstall import (
    execute_app_uninstall,
    list_installed_apps,
    plan_app_uninstall,
    scan_historical_orphans,
)

router = APIRouter(
    prefix="/api/v1/maintenance",
    tags=["maintenance"],
    dependencies=[Depends(require_auth)],
)

StateDep = Annotated[DahriAppState, Depends(require_auth)]


@contextmanager
def _single_flight_domain_lock(state: DahriAppState, domain: str) -> Iterator[None]:
    lock: threading.Lock = state.maintenance_locks.setdefault(domain, threading.Lock())
    if not lock.acquire(blocking=False):
        raise BatchAlreadyCommittingError(
            f"이미 '{domain}' 유지보수 작업을 처리하고 있어요. 잠시 후 다시 시도해 주세요.",
            details={"subcode": SUBCODE_QUARANTINE_BUSY, "domain": domain},
        )
    try:
        yield
    finally:
        lock.release()


async def _run_exclusive[T](state: DahriAppState, domain: str, fn: Callable[[], T]) -> T:
    def _wrapped() -> T:
        with _single_flight_domain_lock(state, domain):
            return fn()

    return await asyncio.to_thread(_wrapped)


@router.get("/status", response_model=SystemStatusSnapshot)
async def get_maintenance_status(
    state: StateDep,
    cached: Annotated[bool, Query()] = False,
) -> SystemStatusSnapshot:
    if cached:
        snap = _monitor_for_state(state).get_cached_snapshot()
        if snap is not None:
            return snap
    return await _run_exclusive(state, "status", lambda: collect_system_status(state))


@router.get("/clean-now/preview")
async def preview_clean_now(
    state: StateDep, app: cache_recheck.CacheApp | None = None
) -> clean_now.CleanNowPreview:
    return await _run_exclusive(state, "clean", lambda: clean_now.preview(state, app=app))


@router.post("/clean-now/recheck")
async def recheck_after_exit(
    state: StateDep, app: cache_recheck.CacheApp, notify: bool = False
) -> cache_recheck.Recheck:
    return await _run_exclusive(state, "clean", lambda: cache_recheck.after_exit(state, app, notify))


@router.post("/clean-now/run")
async def run_clean_now(req: clean_now.CleanNowRun, state: StateDep) -> clean_now.CleanNowResult:
    return await _run_instant(state, lambda: clean_now.run(state, req))


@router.get("/clean-now/ollama")
async def preview_ollama_update(state: StateDep) -> ollama_update.UpdatePreview | None:
    # Independent evidence check. Do not block the cache card while reading an archive.
    async with state.preview_semaphore:
        return await asyncio.to_thread(ollama_update.preview, state)


@router.post("/clean-now/ollama/run")
async def remove_ollama_update(req: clean_now.CleanNowRun, state: StateDep) -> clean_now.CleanNowResult:
    return await _run_instant(state, lambda: ollama_update.run(state, req))


@router.get("/clean-now/tools")
async def preview_tool_caches(state: StateDep) -> tool_caches.ToolPreview:
    return await _run_exclusive(state, "clean", lambda: tool_caches.preview(state))


@router.post("/clean-now/tools/run")
async def run_tool_cache(req: clean_now.CleanNowRun, state: StateDep) -> tool_caches.ToolResult:
    return await _run_instant(state, lambda: tool_caches.run(state, req))


async def _run_instant[T](state: DahriAppState, fn: Callable[[], T]) -> T:
    def execute() -> T:
        with ExitStack() as locks:
            for domain in sorted(state.maintenance_locks):
                if domain != "status":
                    locks.enter_context(_single_flight_domain_lock(state, domain))
            with state.ledger.cleanup_slot(instant=True):
                return fn()

    return await asyncio.to_thread(execute)


@router.post("/clean/plan", response_model=CleanPlanResponse)
async def plan_clean(req: CleanPlanRequest, state: StateDep) -> CleanPlanResponse:
    return await _run_exclusive(state, "clean", lambda: plan_clean_caches(state, req))


@router.post("/clean/execute", response_model=MaintenanceExecuteResponse)
async def execute_clean(
    req: MaintenanceExecuteRequest, state: StateDep
) -> MaintenanceExecuteResponse:
    return await _run_exclusive(state, "clean", lambda: execute_clean_caches(state, req))


@router.post("/purge/plan", response_model=PurgePlanResponse)
async def plan_purge(req: PurgePlanRequest, state: StateDep) -> PurgePlanResponse:
    return await _run_exclusive(state, "purge", lambda: plan_purge_artifacts(state, req))


@router.post("/purge/execute", response_model=MaintenanceExecuteResponse)
async def execute_purge(
    req: MaintenanceExecuteRequest, state: StateDep
) -> MaintenanceExecuteResponse:
    return await _run_exclusive(state, "purge", lambda: execute_purge_artifacts(state, req))


@router.post("/installers/plan", response_model=InstallerPlanResponse)
async def plan_installers(
    req: InstallerPlanRequest, state: StateDep
) -> InstallerPlanResponse:
    return await _run_exclusive(
        state, "installer", lambda: plan_installer_cleanup(state, req)
    )


@router.post("/installers/execute", response_model=MaintenanceExecuteResponse)
async def execute_installers(
    req: MaintenanceExecuteRequest, state: StateDep
) -> MaintenanceExecuteResponse:
    return await _run_exclusive(
        state, "installer", lambda: execute_installer_cleanup(state, req)
    )


@router.get("/uninstall/apps", response_model=UninstallInventoryResponse)
async def list_uninstall_apps(state: StateDep) -> UninstallInventoryResponse:
    return await _run_exclusive(state, "uninstall", lambda: list_installed_apps(state))


@router.get("/uninstall/orphans", response_model=HistoricalOrphanScanResponse)
async def list_uninstall_orphans(state: StateDep) -> HistoricalOrphanScanResponse:
    return await _run_exclusive(state, "uninstall", lambda: scan_historical_orphans(state))


@router.post("/uninstall/plan", response_model=UninstallPlanResponse)
async def plan_uninstall(
    req: UninstallPlanRequest, state: StateDep
) -> UninstallPlanResponse:
    return await _run_exclusive(state, "uninstall", lambda: plan_app_uninstall(state, req))


@router.post("/uninstall/execute", response_model=MaintenanceExecuteResponse)
async def execute_uninstall(
    req: UninstallExecuteRequest, state: StateDep
) -> MaintenanceExecuteResponse:
    return await _run_exclusive(
        state, "uninstall", lambda: execute_app_uninstall(state, req)
    )


@router.post("/ide-workspaces/plan", response_model=IdeWorkspacePlanResponse)
async def plan_ide_workspaces(
    req: IdeWorkspacePlanRequest, state: StateDep
) -> IdeWorkspacePlanResponse:
    return await _run_exclusive(
        state, "uninstall", lambda: plan_ide_workspace_cleanup(state, req)
    )


@router.post("/ide-workspaces/execute", response_model=MaintenanceExecuteResponse)
async def execute_ide_workspaces(
    req: MaintenanceExecuteRequest, state: StateDep
) -> MaintenanceExecuteResponse:
    return await _run_exclusive(
        state, "uninstall", lambda: execute_ide_workspace_cleanup(state, req)
    )


@router.post("/optimize/plan", response_model=OptimizePlanResponse)
async def plan_optimize(req: OptimizePlanRequest, state: StateDep) -> OptimizePlanResponse:
    if not product_scope.SYSTEM_CHANGES:
        raise PolicyDeniedError("시스템 설정 변경을 중단했어요.")
    return await _run_exclusive(state, "optimize", lambda: plan_system_optimize(state, req))


@router.post("/optimize/execute", response_model=OptimizeExecuteResponse)
async def execute_optimize(
    req: MaintenanceExecuteRequest, state: StateDep
) -> OptimizeExecuteResponse:
    if not product_scope.SYSTEM_CHANGES:
        raise PolicyDeniedError("시스템 설정 변경을 중단했어요.")
    return await _run_exclusive(
        state, "optimize", lambda: execute_system_optimize(state, req)
    )


@router.get("/slim/apps", response_model=SlimInventoryResponse)
async def list_slim_apps(state: StateDep) -> SlimInventoryResponse:
    return await _run_exclusive(state, "slim", lambda: list_slimmable_apps(state))


@router.post("/slim/plan", response_model=SlimPlanResponse)
async def plan_slim(req: SlimPlanRequest, state: StateDep) -> SlimPlanResponse:
    return await _run_exclusive(state, "slim", lambda: plan_app_slim(state, req))


@router.post("/slim/execute", response_model=MaintenanceExecuteResponse)
async def execute_slim(
    req: MaintenanceExecuteRequest, state: StateDep
) -> MaintenanceExecuteResponse:
    return await _run_exclusive(state, "slim", lambda: execute_app_slim(state, req))


@router.get("/ai-weights", response_model=AiWeightsInventoryResponse)
async def get_ai_weights(state: StateDep) -> AiWeightsInventoryResponse:
    return await _run_exclusive(
        state, "ai_weights", lambda: scan_ai_weights_inventory(state)
    )


@router.post("/ai-weights/plan", response_model=AiWeightCowPlanResponse)
async def plan_ai_weights_cow(
    req: AiWeightCowPlanRequest, state: StateDep
) -> AiWeightCowPlanResponse:
    return await _run_exclusive(
        state, "ai_weights", lambda: plan_ai_cow_dedup(state, req)
    )


@router.post("/ai-weights/execute", response_model=MaintenanceExecuteResponse)
async def execute_ai_weights_cow(
    req: MaintenanceExecuteRequest, state: StateDep
) -> MaintenanceExecuteResponse:
    return await _run_exclusive(
        state, "ai_weights", lambda: execute_ai_cow_dedup(state, req)
    )


@router.get("/audit", response_model=MaintenanceAuditListResponse)
async def list_maintenance_audit(
    state: StateDep,
    limit: int = Query(default=50, ge=1, le=200),
) -> MaintenanceAuditListResponse:
    def _run() -> MaintenanceAuditListResponse:
        entries, total = state.maintenance_plans.list_audit_entries(limit=limit)
        return MaintenanceAuditListResponse(entries=entries, total_count=total)

    return await asyncio.to_thread(_run)
