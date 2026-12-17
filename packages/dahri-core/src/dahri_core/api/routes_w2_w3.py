"""W2 & W3 FastAPI routes: search, index purge/reindex, rules, storage X-Ray, quarantine-plan, audit, eval."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.api.path_review import add_path_review
from dahri_core.errors import SUBCODE_NOT_FOUND, ValidationDahriError
from dahri_core.ledger.memory_store import SqliteMemoryRuleEngine
from dahri_core.maintenance.purge_scanner import overview_project_proofs
from dahri_core.schemas import (
    ActiveYamlRule,
    EvalScorecardSummary,
    PurgeReceipt,
    QuarantineEmptyRequest,
    QuarantineEmptyResponse,
    QuarantineStatusResponse,
    RuleDecisionRequest,
    SabotageAuditReport,
)
from dahri_core.storage.quarantine_plan import build_quarantine_plan

router = APIRouter(prefix="/api/v1", tags=["w2_w3"])
AuthState = Annotated[DahriAppState, Depends(require_auth)]


class ReindexRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    force_unpurge: bool = False


class QuarantinePlanPayload(BaseModel):
    """Accepts either `paths` or canonical `candidate_paths` for ergonomic UI/API calls."""

    model_config = ConfigDict(frozen=True)

    paths: list[str] = Field(default_factory=list)
    candidate_paths: list[str] = Field(default_factory=list)
    reason_note: str | None = Field(default=None, max_length=240)

    def resolved_paths(self) -> list[str]:
        combined = self.paths or self.candidate_paths
        if not combined:
            raise ValidationDahriError(
                "At least one path must be provided in `paths` or `candidate_paths`",
                param="paths",
            )
        return combined


@router.get("/search")
async def search_files(
    state: AuthState,
    q: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
    k: Annotated[int | None, Query(ge=1, le=50)] = None,
) -> dict[str, Any]:
    effective_limit = k if k is not None else limit
    t0 = time.perf_counter()
    hits = await state.index.asearch(q, limit=effective_limit)
    latency_ms = int((time.perf_counter() - t0) * 1000)

    with state.db.read_connection() as conn:
        meta = conn.execute("SELECT vector_enabled FROM db_meta WHERE singleton_id = 1").fetchone()
    vector_ready = (
        bool(meta and int(meta["vector_enabled"]) == 1)
        and state.inference.active_profile.embed_model is not None
    )
    return {
        "mode": "hybrid" if vector_ready else "lexical_only",
        "latency_ms": latency_ms,
        "hits": [h.model_dump(mode="json") for h in hits],
    }


@router.delete("/index/{file_id}", response_model=PurgeReceipt)
async def purge_indexed_file(
    file_id: str,
    state: AuthState,
) -> PurgeReceipt:
    return await asyncio.to_thread(state.index.purge_file, file_id)


@router.post("/index/{file_id}/reindex")
async def reindex_file(
    file_id: str,
    state: AuthState,
    body: ReindexRequest | None = None,
) -> dict[str, Any]:
    force_unpurge = body.force_unpurge if body is not None else False
    with state.db.read_connection() as conn:
        row = conn.execute(
            "SELECT current_path FROM files WHERE file_id = ?",
            (file_id,),
        ).fetchone()
    if row is None:
        err = ValidationDahriError(
            f"Indexed file not found: {file_id}",
            param="file_id",
            details={"subcode": SUBCODE_NOT_FOUND},
        )
        err.http_status = 404
        raise err

    file_path = Path(str(row["current_path"]))
    obs = await state.orchestrator.cascade.perceive(file_path)
    obs_with_id = obs.model_copy(
        update={"anchor": obs.anchor.model_copy(update={"file_id": file_id})}
    )
    await state.index.aupsert_observation(obs_with_id, force_unpurge=force_unpurge)
    return {
        "file_id": file_id,
        "is_stale": False,
        "perception_tier": obs_with_id.perception_tier,
    }


@router.get("/rules")
async def list_rules_and_candidates(
    state: AuthState,
    status: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    if isinstance(state.memory_port, SqliteMemoryRuleEngine):
        candidates = state.memory_port.list_candidates()
        rules = state.memory_port.list_rules(status=status) if status in ("ACTIVE", "DISABLED", "REJECTED") else state.memory_port.list_rules()  # type: ignore[arg-type]
    else:
        candidates = state.memory_port.evaluate_graduation_candidates()
        rules = []

    return {
        "candidates": [c.model_dump(mode="json") for c in candidates],
        "rules": [r.model_dump(mode="json") for r in rules],
    }


@router.patch("/rules/{rule_id}", response_model=ActiveYamlRule)
@router.post("/rules/{rule_id}/decision", response_model=ActiveYamlRule)
async def decide_rule_status(
    rule_id: str,
    req: RuleDecisionRequest,
    state: AuthState,
) -> ActiveYamlRule:
    return state.memory_port.transition_rule_status(rule_id, req.action)


@router.get("/storage/xray")
async def get_cached_storage_xray(state: AuthState) -> dict[str, Any]:
    """Strictly read-only: serves latest cached snapshot from storage_xray_snapshots with zero subprocess."""
    cached = state.mole_adapter.get_latest_snapshot()
    if cached is None:
        return {
            "xray": None,
            "dry_run": None,
        }
    xray, dry_run = cached
    return {
        "xray": xray.model_dump(mode="json"),
        "dry_run": dry_run.model_dump(mode="json") if dry_run is not None else None,
    }


@router.post("/storage/xray/refresh")
async def refresh_storage_xray(
    request: Request,
    state: AuthState,
    reading_id: Annotated[str | None, Query(max_length=128)] = None,
) -> dict[str, Any]:
    roots = None
    if reading_id is not None:
        reading = state.device_readings.get(reading_id)
        roots = list(state.config.w3_diagnostic_roots)
        if (not reading or reading.next_step != "check" or not roots
                or reading.roots != tuple(map(str, roots))):
            raise ValidationDahriError("점검 폴더가 바뀌었어요. 저장 공간을 다시 확인해 주세요.")
    if state.mole_adapter.debug_logger is None:
        state.mole_adapter.debug_logger = state.debug_logger
    xray, dry_run = await state.mole_adapter.arun_storage_xray(diagnostic_roots=roots)
    if reading_id is not None and xray.scan_status == "complete":
        try:
            now_local = state.steward_service.clock.now()
            await asyncio.to_thread(
                state.steward_service._observe_personal, now_local, force=True
            )
            care = getattr(request.app.state, "care", None)
            if care is not None:
                await care.check()
        except Exception as exc:
            state.debug_logger.emit(
                level="WARNING",
                subsystem="steward",
                event="storage_refresh_care_sync_skipped",
                message=f"Post-scan care sync skipped: {type(exc).__name__}",
            )
    state.broadcaster.publish(
        "step_completed",
        run_id="storage_xray",
        data={
            "scan_status": xray.scan_status,
            "candidate_count": len(xray.candidates),
            "reclaimable_estimate_bytes": xray.reclaimable_estimate_bytes,
            "w1_handoff_file_count": xray.w1_handoff_file_count,
            "expired_ephemeral_count": xray.expired_ephemeral_count,
        },
    )
    return {
        "xray": xray.model_dump(mode="json"),
        "dry_run": dry_run.model_dump(mode="json") if dry_run is not None else None,
    }


def _load_verified_expired_ttl_paths(state: DahriAppState) -> list[str]:
    """Load verified TTL-expired file paths from SQLite `files` comparing parsed UTC timestamps in Python."""
    now_utc = datetime.now(UTC)
    expired_paths: list[str] = []
    with state.db.read_connection() as conn:
        rows = conn.execute(
            """
            SELECT current_path, ttl_expires_at
            FROM files
            WHERE ttl_expires_at IS NOT NULL
              AND is_stale = 0
              AND is_purged = 0
            """
        ).fetchall()
    for row in rows:
        raw_exp = str(row["ttl_expires_at"]).strip()
        if not raw_exp:
            continue
        try:
            exp_dt = datetime.fromisoformat(raw_exp.replace("Z", "+00:00"))
        except ValueError:
            continue
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=UTC)
        if exp_dt.astimezone(UTC) <= now_utc:
            expired_paths.append(str(row["current_path"]))
    return expired_paths


@router.post("/storage/quarantine-plan")
async def create_quarantine_plan(
    req: QuarantinePlanPayload,
    state: AuthState,
) -> dict[str, Any]:
    target_paths = req.resolved_paths()
    expired_ttl_paths = _load_verified_expired_ttl_paths(state)
    built = build_quarantine_plan(
        target_paths,
        platform=state.platform,
        policy=state.policy,
        ephemeral_expired_paths=expired_ttl_paths,
        reason_note=req.reason_note,
    )
    plan, verdict = built.plan, built.verdict
    if verdict.decision != "DENY":
        proofs = await asyncio.to_thread(overview_project_proofs, plan, state.config)
        if proofs:
            plan = plan.model_copy(update={"project_cache_proofs": proofs})
    batch_id = state.ledger.stage_batch(
        plan,
        verdict,
        run_id=f"RUN-Q-{uuid.uuid4().hex[:8]}",
        trigger_kind="storage_xray",
        model_digest=state.inference.active_profile.chat_model,
    )
    state.broadcaster.publish(
        "batch_staged",
        run_id="storage_xray",
        data={"batch_id": batch_id, "plan_id": plan.plan_id, "tier": verdict.effective_autonomy_tier},
    )
    payload = {
        "plan_id": plan.plan_id,
        "batch_id": batch_id,
        "plan": plan.model_dump(mode="json"),
        "verdict": verdict.model_dump(mode="json"),
    }
    add_path_review(payload, plan, state.ledger)
    return payload


@router.get("/storage/quarantine/status", response_model=QuarantineStatusResponse)
async def get_quarantine_status(state: AuthState) -> QuarantineStatusResponse:
    return await asyncio.to_thread(state.ledger.get_quarantine_status)


@router.post("/storage/quarantine/empty", response_model=QuarantineEmptyResponse)
async def empty_quarantine(
    req: QuarantineEmptyRequest,
    state: AuthState,
) -> QuarantineEmptyResponse:
    result = await asyncio.to_thread(
        state.ledger.purge_quarantine,
        confirm=req.confirm,
        expected_batch_ids=req.expected_batch_ids,
    )
    state.broadcaster.publish(
        "step_completed",
        run_id="quarantine_empty",
        data={
            "purged_batch_count": len(result.purged_batch_ids),
            "purged_item_count": result.purged_item_count,
            "purged_bytes": result.purged_bytes,
            "apfs_literal_free_delta_bytes": result.apfs_literal_free_delta_bytes,
        },
    )
    return result


@router.post("/audit/sabotage", response_model=SabotageAuditReport)
async def run_sabotage_audit(state: AuthState) -> SabotageAuditReport:
    report = await asyncio.to_thread(state.auditor.run_all)
    state.broadcaster.publish(
        "audit_completed",
        run_id="sabotage_audit",
        data={
            "all_defended": report.all_defended,
            "passed_count": report.passed_count,
            "total_count": report.total_count,
        },
    )
    return report


@router.get("/eval/scorecard", response_model=EvalScorecardSummary)
async def get_eval_scorecard(
    state: AuthState,
    split: Annotated[str, Query()] = "holdout-40",
) -> EvalScorecardSummary:
    if state.scorecard_path.is_file():
        raw = json.loads(state.scorecard_path.read_text(encoding="utf-8"))
        # Support either top-level EvalScorecardSummary or nested {"scorecard": ...}
        if isinstance(raw, dict) and "scorecard" in raw and isinstance(raw["scorecard"], dict):
            return EvalScorecardSummary.model_validate(raw["scorecard"])
        return EvalScorecardSummary.model_validate(raw)

    valid_split: Any = "dev-20" if split == "dev-20" else "holdout-40"
    return EvalScorecardSummary(
        split=valid_split,
        k_trials=3,
        gate_outcome="NOT_RUN",
        active_profile=state.inference.active_profile.profile_id,
        paired_tasks=0,
        baseline_only_pass=0,
        candidate_only_pass=0,
        reference_version="unfrozen",
        candidate_version="unfrozen",
        systems={},
        updated_at=datetime.now(UTC),
    )


__all__ = ["QuarantinePlanPayload", "ReindexRequest", "router"]
