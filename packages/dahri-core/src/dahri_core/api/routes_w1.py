"""W1 FastAPI routes: health, SSE events, scan, inbox, decide, question, replan, ledger, undo, traces."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from dahri_core import product_scope
from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.api.path_review import add_path_review
from dahri_core.api.routes_models_debug import probe_factory
from dahri_core.config import (
    DahriConfig,
    InferenceOverrides,
    update_governance_config,
    update_profile_config,
)
from dahri_core.errors import (
    SUBCODE_NOT_FOUND,
    BatchAlreadyCommittingError,
    LocalInferenceUnavailableError,
    PolicyDeniedError,
    ValidationDahriError,
)
from dahri_core.ledger.timeline import quarantine_undo_blocked, query_ledger_timeline
from dahri_core.ledger.wal_ledger import QUARANTINE_UNDO_BLOCKED
from dahri_core.onboarding.sample_seed import SAMPLE_PROMPT_HASH
from dahri_core.orchestrator.loop import IndexedOnlyResult, collect_eligible_scan_paths
from dahri_core.orchestrator.naming import (
    assign_burst_groups,
    classify_screenshot_subtype,
)
from dahri_core.orchestrator.router import CATEGORY_LABELS_KO
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    IMAGE_SCAN_EXTS,
    ActionBatchPlan,
    BatchDecideRequest,
    BatchDecideResponse,
    BatchUndoResult,
    HealthResponse,
    InboxDecideRequest,
    InboxFileMeta,
    InboxQuestionAnswerRequest,
    InboxReplanRequest,
    InferenceBackendKind,
    LedgerEntry,
    LedgerTimelineResponse,
    ModelProfileId,
    ModelProfileSpec,
    OrganizationMode,
    StartupReconciliationReport,
    TraceSpan,
)
from dahri_core.steward import cache_followup
from dahri_core.steward.agent_paths import in_agent_data
from dahri_core.steward.personal_files import allowed_capture_scope
from dahri_core.steward.sampler import walk_path_size
from dahri_core.steward.screenshot_habits import ScreenshotHabits, screenshot_habits
from dahri_core.steward.subjects import build_walk_exclusions
from dahri_core.storage.file_access import PREVIEW_IMAGE_EXTS

router = APIRouter(prefix="/api/v1", tags=["w1"])
AuthState = Annotated[DahriAppState, Depends(require_auth)]

IMAGE_SUBTYPE_EXTS: frozenset[str] = frozenset(ext.lstrip(".").lower() for ext in IMAGE_SCAN_EXTS)
_WS_RE = re.compile(r"\s+")


class ScanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    roots: list[str] = Field(default_factory=list)
    paths: list[str] = Field(default_factory=list)
    organization_mode: OrganizationMode | None = None


class ProfileSelectRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_id: ModelProfileId | Literal["auto"]
    backend: InferenceBackendKind | None = None
    base_url: str | None = None
    chat_model: str | None = None
    expected_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    vlm_model: str | None = None
    embed_model: str | None = None
    num_ctx: Literal[4096, 8192] | None = None
    keep_alive: str | None = None
    reset_overrides: bool = False


def _assert_inside_managed_roots(target: Path, managed_roots: list[Path]) -> Path:
    if in_agent_data(target):
        raise PolicyDeniedError("코딩 도구 데이터는 파일 분류 대상에서 제외해요.", param="roots")
    resolved_target = target.expanduser().resolve()
    resolved_roots = [r.expanduser().resolve() for r in managed_roots if not r.expanduser().is_symlink()]
    if not any(resolved_target.is_relative_to(root) for root in resolved_roots):
        raise PolicyDeniedError(
            f"Requested scan path is outside registered w1_managed_roots: {target}",
            param="roots",
            details={"path": str(target)},
        )
    return resolved_target


def _collect_scan_paths(config: DahriConfig, req: ScanRequest | None) -> list[Path]:
    managed_roots = list(config.w1_managed_roots)
    if req and "paths" in req.model_fields_set and not req.paths and not req.roots:
        raise ValidationDahriError("정리할 파일을 선택해 주세요.", param="paths")
    if req and req.paths:
        if any(Path(p).expanduser().is_symlink() for p in req.paths):
            raise PolicyDeniedError("바로가기는 정리할 수 없어요.", param="paths")
        if any(not allowed_capture_scope(Path(p), config) for p in req.paths):
            raise PolicyDeniedError("스크린샷과 스크린샷 전용 폴더의 정리는 중단했어요.", param="paths")
        return [_assert_inside_managed_roots(Path(p), managed_roots) for p in req.paths]
    roots = (
        [_assert_inside_managed_roots(Path(r), managed_roots) for r in req.roots]
        if (req and req.roots)
        else [r.expanduser().resolve() for r in managed_roots if not r.expanduser().is_symlink()]
    )
    return collect_eligible_scan_paths(
        roots,
        sacred_fences=config.sacred_fences,
        config=config,
    )


@router.get("/health", response_model=HealthResponse)
async def get_health(state: AuthState) -> HealthResponse:
    thermal = state.platform.probe_host_governor()
    status = await state.model_manager.inspect_status(
        state.config, active_spec=state.inference.active_profile, quick=True
    )
    with state.db.read_connection() as conn:
        meta = conn.execute("SELECT vector_enabled FROM db_meta WHERE singleton_id = 1").fetchone()
    vector_enabled = bool(meta and int(meta["vector_enabled"]) == 1)

    telemetry = getattr(state.inference, "last_telemetry", None)
    ttft_ms = getattr(telemetry, "ttft_ms", None) if telemetry else None
    # Setup and downloads still use the default endpoint. Report the user's
    # chosen server here, even when nothing listens on the default port.
    ollama_ok = status.ollama_reachable
    inventory = [*status.omlx_models, *status.ollama_models]
    if status.active_profile == "ollama-custom":
        ollama_ok = any(item.is_active and item.reachable for item in status.profiles)
        if status.active_chat_model_ready and status.active_model not in inventory:
            inventory.append(status.active_model)
    return HealthResponse(
        **status.selection(),
        status="ok" if status.active_chat_model_ready else "degraded",
        configured_profile=state.config.model_profile,
        omlx_ok=status.omlx_reachable,
        ollama_ok=ollama_ok,
        models_loaded=inventory,
        ttft_ms=ttft_ms,
        mole_version=None,
        vector_enabled=vector_enabled,
        thermal_memory=thermal,
        inference_deferred=thermal.defer_inference,
        profile_models={item.profile_id: item.chat_model for item in status.profiles},
        chat_model_ready=status.active_chat_model_ready,
        embed_model_ready=status.active_embed_model_ready,
        missing_models=status.active_missing_models,
        debug_level=state.debug_logger.level,
    )


@router.get("/profiles")
async def get_profiles(state: AuthState) -> dict[str, Any]:
    active = state.inference.active_profile
    status = await state.model_manager.inspect_status(state.config, active_spec=active, quick=True)
    return {
        **status.selection(),
        "configured_profile": state.config.model_profile,
        "backend_ready": status.active_chat_model_ready,
        "active_spec": active.model_dump(mode="json"),
        "profiles": [
            {
                **item.spec.model_dump(mode="json"),
                "backend_ready": item.chat_model_ready,
                "reachable": item.reachable,
            }
            for item in status.profiles
        ],
    }


async def _check_existing_ollama(
    state: DahriAppState, body: ProfileSelectRequest
) -> InferenceOverrides:
    if state.config.selection_source == "environment":
        raise ValidationDahriError("환경변수로 모델이 고정되어 있어요.")
    previous = state.config
    saved = previous.profile_overrides.get("ollama-custom")
    if body.base_url is None and body.chat_model is None and saved:
        base_url, name = saved.base_url, saved.chat_model
    else:
        base_url, name = body.base_url, body.chat_model
        if not body.expected_digest:
            raise ValidationDahriError("서버에서 모델 목록을 먼저 확인해 주세요.")
    if (
        not base_url or not name or body.reset_overrides
        or any(v is not None for v in (body.backend, body.vlm_model, body.embed_model, body.num_ctx, body.keep_alive))
    ):
        raise ValidationDahriError("Ollama 주소와 모델을 선택해 주세요.")
    inventory = await state.model_manager.inspect_ollama(base_url)
    selected = next((m for m in inventory.models if m.name == name), None)
    if not selected or (body.expected_digest and body.expected_digest != selected.digest):
        raise ValidationDahriError("선택한 모델이 바뀌었어요. 모델 목록을 다시 확인해 주세요.")

    override = InferenceOverrides(base_url=inventory.base_url, chat_model=name)
    candidate = previous.model_copy(update={
        "profile_overrides": {**previous.profile_overrides, "ollama-custom": override},
    })
    spec = candidate.profile_registry().get("ollama-custom")
    result = await state.model_manager.verify_connection(
        candidate, active_spec=spec, make_probe=probe_factory(state)
    )
    if not result.verified:
        raise LocalInferenceUnavailableError(
            "이 모델의 로컬 실행 또는 한국어 응답을 확인하지 못했어요. 기존 설정을 그대로 유지할게요."
        )
    # A mutable tag may have been replaced while the model loaded.
    current = await state.model_manager.inspect_ollama(inventory.base_url)
    if not any(m.name == selected.name and m.digest == selected.digest for m in current.models):
        raise ValidationDahriError("응답 확인 중 모델이 바뀌었어요. 모델 목록을 다시 확인해 주세요.")
    if previous is not state.config:
        raise BatchAlreadyCommittingError("확인하는 동안 설정이 바뀌었어요. 다시 확인해 주세요.")
    return override


@router.post("/profiles/select")
async def select_profile(
    body: ProfileSelectRequest,
    state: AuthState,
) -> dict[str, Any]:
    await apply_profile(body, state)
    return await get_profiles(state)


async def apply_profile(
    body: ProfileSelectRequest,
    state: DahriAppState,
    *,
    verified_profile: ModelProfileSpec | None = None,
) -> None:
    if body.base_url is not None and body.profile_id == "auto":
        raise ValidationDahriError("주소를 지정할 프로필을 먼저 선택해 주세요.", param="base_url")
    effective_vlm = body.vlm_model if body.vlm_model is not None else body.chat_model
    override: InferenceOverrides | None = None
    if body.profile_id == "ollama-custom":
        override = await _check_existing_ollama(state, body)
    elif any(
        val is not None
        for val in (
            body.backend,
            body.base_url,
            body.chat_model,
            effective_vlm,
            body.embed_model,
            body.num_ctx,
            body.keep_alive,
        )
    ):
        override = InferenceOverrides(
            backend=body.backend,
            base_url=body.base_url,
            chat_model=body.chat_model,
            vlm_model=effective_vlm,
            embed_model=body.embed_model,
            num_ctx=body.num_ctx,
            keep_alive=body.keep_alive,
        )

    previous = state.inference.active_profile
    previous_chat = state.config.conversation_provider
    new_cfg = await asyncio.to_thread(
        update_profile_config,
        state.config.data_dir,
        profile_id=body.profile_id,
        override=override,
        reset_overrides=body.reset_overrides,
        verified_profile=verified_profile,
    )
    state.apply_config(new_cfg)

    reconfigure_fn = getattr(state.inference, "reconfigure", None)
    if callable(reconfigure_fn):
        active = await asyncio.to_thread(reconfigure_fn, new_cfg)
    else:
        active = state.inference.active_profile

    if active != previous or previous_chat != new_cfg.conversation_provider:
        state.broadcaster.publish(
            "profile_changed",
            run_id="profile",
            data={
                "configured_profile": new_cfg.model_profile,
                "active_profile": active.profile_id,
                "chat_model": active.chat_model,
                "backend": active.backend,
                "num_ctx": active.num_ctx,
            },
        )


@router.get("/events")
async def stream_events(
    state: AuthState,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    max_events: Annotated[int | None, Query(ge=1, le=500)] = None,
) -> StreamingResponse:
    parsed_last: int | None = None
    if last_event_id is not None:
        try:
            parsed_last = int(last_event_id)
        except ValueError:
            parsed_last = None

    return StreamingResponse(
        state.broadcaster.subscribe(last_event_id=parsed_last, max_events=max_events),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _compute_missing_roots(config: DahriConfig, req: ScanRequest | None) -> list[str]:
    candidate_roots = (
        [Path(r).expanduser() for r in req.roots]
        if (req and req.roots)
        else [r.expanduser() for r in config.w1_managed_roots]
    )
    return [str(r) for r in candidate_roots if not r.exists()]


@router.post("/scan/candidates")
def scan_candidates(state: AuthState, body: ScanRequest) -> list[str]:
    """List names in one registered folder without starting observation or inference."""
    if len(body.roots) != 1 or body.paths:
        raise ValidationDahriError("폴더 한 곳을 선택해 주세요.", param="roots")
    root = Path(body.roots[0])
    if root.is_symlink() or root not in {r.expanduser() for r in state.config.w1_managed_roots}:
        raise PolicyDeniedError("등록한 폴더만 선택할 수 있어요.", param="roots")
    if not root.is_dir():
        raise ValidationDahriError("폴더를 찾을 수 없어요.", param="roots")
    return [path.name for path in _collect_scan_paths(state.config, body)]


@router.post("/scan", status_code=202)
async def trigger_scan(
    state: AuthState,
    body: ScanRequest | None = None,
) -> dict[str, Any]:
    config = state.config

    def collect() -> tuple[list[Path], list[str]]:
        paths = _collect_scan_paths(config, body)
        missing = (
            []
            if isinstance(state.platform, InMemoryFakePlatformAdapter)
            else _compute_missing_roots(config, body)
        )
        return paths, missing

    paths, missing_roots = await asyncio.to_thread(collect)
    if config is not state.config:
        raise PolicyDeniedError("설정이 바뀌었습니다. 파일을 다시 찾아 주세요.", param="roots")
    if paths:
        state.broadcaster.publish("step_started", run_id="scan", data={"queued_count": len(paths)})
    result = await state.orchestrator.scan_new_files(
        paths, organization_mode=body.organization_mode if body is not None else None
    )
    if result is None:
        return {
            "run_id": f"RUN-{uuid.uuid4().hex[:8]}",
            "batch_id": None,
            "queued_count": 0,
            "pending_count": len(set(paths)),
            "missing_roots": missing_roots,
        }

    if isinstance(result, IndexedOnlyResult):
        return {**result.model_dump(), "missing_roots": missing_roots}

    for obs in result.observations:
        await asyncio.to_thread(state.index.upsert_observation, obs)
    state.broadcaster.publish(
        "batch_staged",
        run_id=result.run_id,
        data={
            "batch_id": result.batch_id,
            "plan_id": result.plan.plan_id,
            "status": result.status,
            "action_count": len(result.plan.actions),
        },
    )
    return {
        "run_id": result.run_id,
        "batch_id": result.batch_id,
        "plan_id": result.plan.plan_id,
        "status": result.status,
        "queued_count": len(result.observations),
        "pending_count": len(set(paths)) - len(result.observations),
        "missing_roots": missing_roots,
    }


def _trim_safe_excerpt(ocr_text: str, vlm_summary: str, *, contains_pii: bool) -> str:
    if contains_pii:
        return ""
    raw = (ocr_text or vlm_summary or "").strip()
    if not raw:
        return ""
    cleaned = _WS_RE.sub(" ", raw)
    return cleaned[:180]


def _compute_decision_source_ko(
    plan: ActionBatchPlan,
    *,
    is_sandbox: bool,
    plan_span_info: tuple[int, bool] | None,
) -> str:
    if plan.routing_pattern == "DIRECT_RULE" or any(a.rule_match_id for a in plan.actions):
        return "자동 규칙"
    tokens_memory, is_demo_fallback = plan_span_info if plan_span_info is not None else (0, False)
    if is_sandbox and is_demo_fallback:
        return "샘플 체험"
    if tokens_memory > 0:
        return "기억한 방식"
    return "AI 추천"


def _is_ttl_expired(ttl_expires_at: str | None, *, now_utc: datetime) -> bool:
    if not ttl_expires_at:
        return False
    try:
        parsed = datetime.fromisoformat(ttl_expires_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed <= now_utc


class ScreenshotHabitsUpdate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    enabled: bool


@router.get("/screenshot-habits")
def get_screenshot_habits(state: AuthState) -> ScreenshotHabits:
    return screenshot_habits(state.db, state.config)


@router.patch("/screenshot-habits")
async def set_screenshot_habits(body: ScreenshotHabitsUpdate, state: AuthState) -> ScreenshotHabits:
    if not product_scope.SCREENSHOTS:
        raise PolicyDeniedError("스크린샷 추천을 중단했어요.")
    config = await asyncio.to_thread(
        update_governance_config, state.config.data_dir, screenshot_habits_enabled=body.enabled
    )
    state.apply_config(config)
    return await asyncio.to_thread(screenshot_habits, state.db, config)


@router.get("/inbox")
async def get_inbox(
    state: AuthState,
    status: Annotated[str | None, Query()] = None,
) -> list[dict[str, Any]]:
    items = state.orchestrator.list_inbox(status=status)
    if not product_scope.SCREENSHOTS:
        items = [item for item in items if all(
            allowed_capture_scope(Path(action.source_path), state.config) for action in item.plan.actions
        )]
    if not items:
        return []

    # Collect unique file_ids and run_ids across all inbox items (zero N+1, zero stat_identity)
    all_file_ids: list[str] = []
    seen_fids: set[str] = set()
    all_run_ids: list[str] = []
    seen_rids: set[str] = set()

    for item in items:
        if item.run_id not in seen_rids:
            seen_rids.add(item.run_id)
            all_run_ids.append(item.run_id)
        for act in item.plan.actions:
            if act.source_file_id and act.source_file_id not in seen_fids:
                seen_fids.add(act.source_file_id)
                all_file_ids.append(act.source_file_id)
        if item.plan.ambiguity_question and item.plan.ambiguity_question.file_id not in seen_fids:
            q_fid = item.plan.ambiguity_question.file_id
            seen_fids.add(q_fid)
            all_file_ids.append(q_fid)

    files_by_id: dict[str, dict[str, Any]] = {}
    fallback_by_run: dict[str, str] = {}
    plan_span_by_run: dict[str, tuple[int, bool, str | None, OrganizationMode | None]] = {}

    with state.db.read_connection() as conn:
        for chunk_start in range(0, len(all_file_ids), 200):
            chunk = all_file_ids[chunk_start : chunk_start + 200]
            placeholders = ",".join("?" for _ in chunk)
            f_rows = conn.execute(
                f"""
                SELECT file_id, current_path, basename_nfc, ext, size_bytes, mtime_ns,
                       perception_tier, contains_pii, is_dataless, ttl_expires_at,
                       ocr_text, vlm_summary
                FROM files
                WHERE file_id IN ({placeholders}) AND is_purged = 0
                """,
                tuple(chunk),
            ).fetchall()
            for r in f_rows:
                files_by_id[str(r["file_id"])] = dict(r)

        for chunk_start in range(0, len(all_run_ids), 200):
            chunk = all_run_ids[chunk_start : chunk_start + 200]
            placeholders = ",".join("?" for _ in chunk)
            s_rows = conn.execute(
                f"""
                SELECT run_id, tokens_memory, recovery_stage, payload_summary_json
                FROM trace_spans
                WHERE run_id IN ({placeholders}) AND phase = 'PLAN'
                ORDER BY step_index DESC
                """,
                tuple(chunk),
            ).fetchall()
            for r in s_rows:
                rid = str(r["run_id"])
                if rid in plan_span_by_run:
                    continue
                if r["recovery_stage"] == "ESCALATE":
                    fallback_by_run[rid] = "escalated"  # Legacy spans have no reason.
                is_fb = False
                span_plan_id: str | None = None
                span_mode: OrganizationMode | None = None
                raw_p = r["payload_summary_json"]
                if raw_p:
                    try:
                        parsed = json.loads(str(raw_p))
                        if isinstance(parsed, dict):
                            is_fb = bool(parsed.get("demo_fallback"))
                            reason = parsed.get("planner_fallback_reason")
                            if reason in ("unavailable", "invalid_plan", "empty_plan", "escalated"):
                                fallback_by_run[rid] = reason
                            raw_pid = parsed.get("plan_id")
                            if isinstance(raw_pid, str):
                                span_plan_id = raw_pid
                            raw_mode = parsed.get("resolved_organization_mode")
                            if raw_mode in ("tag_in_place", "rename_in_place", "move_and_rename"):
                                span_mode = cast(OrganizationMode, raw_mode)
                    except json.JSONDecodeError:
                        is_fb = False
                plan_span_by_run[rid] = (int(r["tokens_memory"] or 0), is_fb, span_plan_id, span_mode)

    # Compute screenshot burst groups across all inbox image files (60s window in same folder)
    burst_candidates: list[tuple[str, str, int]] = []
    for fid, f_row in files_by_id.items():
        ext_norm = str(f_row["ext"]).lstrip(".").lower()
        if ext_norm in IMAGE_SUBTYPE_EXTS:
            parent_str = str(Path(str(f_row["current_path"])).parent)
            burst_candidates.append((fid, parent_str, int(f_row["mtime_ns"])))
    burst_groups = assign_burst_groups(burst_candidates, window_sec=60)
    now_utc = datetime.now(UTC)

    enriched: list[dict[str, Any]] = []
    for item in items:
        span_rec = plan_span_by_run.get(item.run_id)
        decision_source_ko = _compute_decision_source_ko(
            item.plan,
            is_sandbox=item.is_sandbox,
            plan_span_info=(span_rec[0], span_rec[1]) if span_rec is not None else None,
        )
        reason = fallback_by_run.get(item.run_id)
        if reason and not item.is_sandbox:
            decision_source_ko = "기본 규칙"
        file_previews: dict[str, dict[str, Any]] = {}
        item_fids: list[str] = [a.source_file_id for a in item.plan.actions if a.source_file_id]
        if item.plan.ambiguity_question and item.plan.ambiguity_question.file_id:
            item_fids.append(item.plan.ambiguity_question.file_id)

        for fid in item_fids:
            if fid in file_previews:
                continue
            file_row = files_by_id.get(fid)
            if file_row is None:
                continue
            ext_norm = str(file_row["ext"]).lstrip(".").lower()
            contains_pii = int(file_row["contains_pii"]) == 1
            is_dataless = int(file_row["is_dataless"]) == 1
            is_image = ext_norm in PREVIEW_IMAGE_EXTS
            is_screenshot_ext = ext_norm in IMAGE_SUBTYPE_EXTS
            preview_available = is_image and not is_dataless
            ttl_raw = file_row["ttl_expires_at"]
            ttl_iso = str(ttl_raw) if ttl_raw else None
            subtype_key = (
                classify_screenshot_subtype(
                    str(file_row["basename_nfc"]),
                    str(file_row["ocr_text"] or ""),
                    str(file_row["ext"] or ""),
                    contains_pii=contains_pii,
                )[0]
                if is_screenshot_ext
                else None
            )
            burst_info = burst_groups.get(fid)
            meta = InboxFileMeta(
                file_id=fid,
                basename_nfc=str(file_row["basename_nfc"]),
                ext=ext_norm,
                size_bytes=int(file_row["size_bytes"]),
                perception_tier=int(file_row["perception_tier"]),
                contains_pii=contains_pii,
                is_dataless=is_dataless,
                is_image=is_image,
                preview_available=preview_available,
                preview_url=(
                    f"/api/v1/files/{fid}/preview?size=thumb" if preview_available else None
                ),
                safe_excerpt=_trim_safe_excerpt(
                    str(file_row["ocr_text"] or ""),
                    str(file_row["vlm_summary"] or ""),
                    contains_pii=contains_pii,
                ),
                decision_source_ko="개인정보 보호" if contains_pii and not item.is_sandbox else decision_source_ko,
                ttl_expires_at=ttl_iso,
                ttl_expired=_is_ttl_expired(ttl_iso, now_utc=now_utc),
                screenshot_subtype=subtype_key,
                burst_group_id=burst_info[0] if burst_info is not None else None,
                burst_group_size=burst_info[1] if burst_info is not None else 1,
            )
            file_previews[fid] = meta.model_dump(mode="json")

        resolved_mode = item.resolved_organization_mode
        if (
            span_rec is not None
            and span_rec[3] is not None
            and span_rec[2] == item.plan.plan_id
        ):
            resolved_mode = span_rec[3]

        payload = item.model_dump(mode="json")
        add_path_review(payload, item.plan, state.ledger)
        payload["resolved_organization_mode"] = resolved_mode
        if reason:
            payload["planner_fallback_reason"] = reason
        payload["file_previews"] = file_previews
        enriched.append(payload)

    return enriched


@router.post("/inbox/batch-decide", response_model=BatchDecideResponse)
async def batch_decide_inbox(
    req: BatchDecideRequest,
    state: AuthState,
) -> BatchDecideResponse:
    res = await state.orchestrator.batch_decide_inbox(req)
    if req.decision == "approve" and res.committed_count > 0:
        state.broadcaster.publish(
            "batch_committed",
            run_id="batch-decide",
            data={
                "decision": "approve",
                "committed_count": res.committed_count,
                "skipped_count": len(res.skipped),
            },
        )
    elif req.decision == "reject" and res.processed_count > 0:
        state.broadcaster.publish(
            "step_completed",
            run_id="batch-decide",
            data={
                "decision": "reject",
                "processed_count": res.processed_count,
                "skipped_count": len(res.skipped),
            },
        )
    return res


def _measure_xray_quarantine_sizes(state: DahriAppState, plan_id: str) -> dict[str, int]:
    """Measure recursive directory sizes BEFORE commit for `storage_xray` `quarantine_move` batches."""
    with state.db.read_connection() as conn:
        row = conn.execute(
            "SELECT trigger_kind, prompt_hash, plan_json FROM action_batches WHERE plan_id = ?",
            (plan_id,),
        ).fetchone()
    if row is None:
        return {}
    if str(row["trigger_kind"]) != "storage_xray" or str(row["prompt_hash"]) == SAMPLE_PROMPT_HASH:
        return {}
    try:
        plan = ActionBatchPlan.model_validate_json(str(row["plan_json"]))
    except Exception:
        return {}
    measured: dict[str, int] = {}
    for act in plan.actions:
        if act.op != "quarantine_move":
            continue
        p = Path(act.source_path)
        size_b = 0
        if p.is_dir():
            try:
                sample = walk_path_size(
                    p,
                    timeout_s=5.0,
                    max_entries=100_000,
                    aggregate_only=True,
                    exclusions=build_walk_exclusions(str(p), fences=state.config.sacred_fences),
                    fences=state.config.sacred_fences,
                    platform=state.platform,
                )
                if sample.bytes is not None:
                    size_b = int(sample.bytes)
            except Exception:
                size_b = 0
        elif p.is_file():
            try:
                size_b = int(os.lstat(str(p)).st_size)
            except OSError:
                size_b = int(act.expected_size_bytes)
        else:
            size_b = int(act.expected_size_bytes)
        if size_b > 0:
            measured[str(p)] = size_b
    return measured


def _record_xray_quarantine_churn(
    state: DahriAppState,
    batch_id: str,
    pre_measured: dict[str, int],
    committed_entries: list[dict[str, Any]],
) -> None:
    if not pre_measured:
        return
    now = datetime.now(UTC)
    verified_paths = {
        str(e["pre_path"])
        for e in committed_entries
        if isinstance(e, dict) and e.get("state") == "VERIFIED" and e.get("pre_path")
    }
    rec_by_norm: dict[str, int] = {}
    for path_str, size_b in pre_measured.items():
        if verified_paths and path_str not in verified_paths:
            continue
        if size_b <= 0:
            continue
        rec_by_norm[cache_followup.normalize_cache_path(path_str)] = size_b
        with contextlib.suppress(sqlite3.Error, ValueError, TypeError, OSError):
            cache_followup.record_maintenance_churn_if_regrown(
                state.db,
                path_str,
                size_b,
                now,
                exclude_batch_id=batch_id,
            )
    if rec_by_norm:
        with contextlib.suppress(sqlite3.Error), state.db.write_transaction() as conn:
            conn.execute(
                """
                UPDATE action_batches
                SET approval_proof_json = json_set(
                    COALESCE(approval_proof_json, '{}'),
                    '$.recursive_bytes_by_path',
                    json(?)
                )
                WHERE batch_id = ?
                """,
                (json.dumps(rec_by_norm, ensure_ascii=False), batch_id),
            )


@router.post("/inbox/{plan_id}/decide")
async def decide_inbox_plan(
    plan_id: str,
    req: InboxDecideRequest,
    state: AuthState,
) -> dict[str, Any]:
    pre_measured: dict[str, int] = {}
    if req.decision == "approve":
        pre_measured = await asyncio.to_thread(_measure_xray_quarantine_sizes, state, plan_id)
    outcome = await state.orchestrator.decide_inbox_plan(plan_id, req)
    if (
        req.decision == "approve"
        and outcome.sse_event == "batch_committed"
        and outcome.trigger_kind == "storage_xray"
        and pre_measured
    ):
        batch_id = str(outcome.payload.get("batch_id") or "")
        entries_raw = outcome.payload.get("entries")
        entries_list = entries_raw if isinstance(entries_raw, list) else []
        if batch_id:
            await asyncio.to_thread(
                _record_xray_quarantine_churn, state, batch_id, pre_measured, entries_list
            )
    if outcome.sse_event is not None:
        state.broadcaster.publish(
            outcome.sse_event,
            run_id=outcome.run_id or "",
            data=outcome.sse_data or {},
        )
    return outcome.payload


@router.post("/inbox/{plan_id}/question")
@router.post("/inbox/{plan_id}/answer")
async def answer_inbox_question(
    plan_id: str,
    req: InboxQuestionAnswerRequest,
    state: AuthState,
) -> dict[str, Any]:
    res = await state.orchestrator.answer_question(
        plan_id=plan_id,
        question_id=req.question_id,
        selected_option=req.selected_option,
    )
    state.broadcaster.publish(
        "batch_staged",
        run_id=res.run_id,
        data={"batch_id": res.batch_id, "plan_id": res.plan.plan_id, "status": res.status},
    )
    return {
        "batch_id": res.batch_id,
        "plan_id": res.plan.plan_id,
        "status": res.status,
        "plan": res.plan.model_dump(mode="json"),
        "verdict": res.verdict.model_dump(mode="json"),
    }


@router.post("/inbox/{plan_id}/replan")
async def replan_inbox_plan(
    plan_id: str,
    req: InboxReplanRequest,
    state: AuthState,
) -> dict[str, Any]:
    res = await state.orchestrator.replan_plan(
        plan_id=plan_id,
        reason_note=req.reason_note,
        organization_mode=req.organization_mode,
    )
    state.broadcaster.publish(
        "batch_staged",
        run_id=res.run_id,
        data={"batch_id": res.batch_id, "plan_id": res.plan.plan_id, "status": res.status},
    )
    return {
        "batch_id": res.batch_id,
        "plan_id": res.plan.plan_id,
        "status": res.status,
        "plan": res.plan.model_dump(mode="json"),
        "verdict": res.verdict.model_dump(mode="json"),
    }


def _build_ledger_summary_title(
    entries: list[LedgerEntry],
    plan: ActionBatchPlan | None,
    *,
    is_sandbox: bool,
) -> str:
    prefix = "[샘플] " if is_sandbox else ""
    if entries:
        first_name = Path(entries[0].pre_path).name
        op = entries[0].op_kind
        if op == "write_tags":
            verb = "태그 붙이기"
        elif op == "rename":
            verb = "이름 다듬기"
        elif op == "quarantine_move":
            verb = "안전 비우기"
        else:
            verb = "정리·이동"
        if len(entries) == 1:
            return f"{prefix}{first_name} {verb}"
        return f"{prefix}{first_name} 외 {len(entries) - 1}개 {verb}"
    if plan is not None and plan.actions:
        first_act = plan.actions[0]
        first_name = Path(first_act.source_path).name
        if first_act.destination_root_id is not None:
            dest_label = CATEGORY_LABELS_KO[first_act.destination_root_id].split(" (")[0]
        elif first_act.op == "rename":
            dest_label = "이름 다듬기"
        else:
            dest_label = "태그만 붙이기"
        if len(plan.actions) == 1:
            return f"{prefix}{first_name} · {dest_label}"
        return f"{prefix}{first_name} 외 {len(plan.actions) - 1}개 · {dest_label}"
    if plan is not None and plan.ambiguity_question is not None:
        return f"{prefix}확인 질문 대기"
    return f"{prefix}파일 정리"


@router.get("/ledger/timeline", response_model=LedgerTimelineResponse)
async def get_ledger_timeline(
    state: AuthState,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> LedgerTimelineResponse:
    return await asyncio.to_thread(query_ledger_timeline, state.db, limit=limit, ledger=state.ledger)


@router.get("/ledger")
async def get_ledger(
    state: AuthState,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    batch_state: Annotated[str | None, Query(alias="state")] = None,
    scope: Annotated[Literal["all", "executed"], Query()] = "all",
) -> list[dict[str, Any]]:
    with state.db.read_connection() as conn:
        if batch_state:
            rows = conn.execute(
                "SELECT * FROM action_batches WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (batch_state, limit),
            ).fetchall()
        elif scope == "executed":
            rows = conn.execute(
                """
                SELECT * FROM action_batches
                WHERE status IN ('VERIFIED', 'ROLLED_BACK', 'NEEDS_REVIEW', 'FAILED', 'EXECUTED')
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM action_batches ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()

    entries_by_batch = state.ledger.get_entries_for_batches(
        [str(r["batch_id"]) for r in rows]
    )
    results: list[dict[str, Any]] = []
    for r in rows:
        bid = str(r["batch_id"])
        entries = entries_by_batch.get(bid, [])
        is_sandbox = str(r["prompt_hash"]) == SAMPLE_PROMPT_HASH
        plan_obj: ActionBatchPlan | None = None
        try:
            plan_obj = ActionBatchPlan.model_validate_json(str(r["plan_json"]))
        except Exception:
            plan_obj = None
        purged_at = r["purged_at"] if "purged_at" in set(r.keys()) else None
        status_str = str(r["status"])
        can_undo = status_str in ("VERIFIED", "EXECUTED") and purged_at is None
        undo_block_reason = "복원 대기함을 비워 되돌릴 수 없어요." if purged_at is not None else None
        if quarantine_undo_blocked(r, entries, plan_obj, state.ledger):
            can_undo = False
            undo_block_reason = undo_block_reason or QUARANTINE_UNDO_BLOCKED
        results.append(
            {
                "batch_id": bid,
                "plan_id": str(r["plan_id"]),
                "run_id": str(r["run_id"]),
                "status": status_str,
                "autonomy_tier": str(r["autonomy_tier"]),
                "created_at": str(r["created_at"]),
                "committed_at": r["committed_at"],
                "rolled_back_at": r["rolled_back_at"],
                "purged_at": purged_at,
                "can_undo": can_undo,
                "undo_block_reason": undo_block_reason,
                "summary_title": _build_ledger_summary_title(
                    entries, plan_obj, is_sandbox=is_sandbox
                ),
                "trigger_kind": str(r["trigger_kind"]),
                "approved_by": str(r["approved_by"]),
                "planned_action_count": len(plan_obj.actions) if plan_obj is not None else len(entries),
                "is_sandbox": is_sandbox,
                "entries": [e.model_dump(mode="json") for e in entries],
            }
        )
    return results


@router.post("/ledger/{batch_id}/undo", response_model=BatchUndoResult)
async def undo_ledger_batch(
    batch_id: str,
    state: AuthState,
) -> BatchUndoResult:
    undo_res = await asyncio.to_thread(state.ledger.undo_batch, batch_id)
    state.broadcaster.publish(
        "undo_completed",
        run_id=batch_id,
        data={
            "batch_id": undo_res.batch_id,
            "status": undo_res.status,
            "restored_count": undo_res.restored_count,
            "conflicts": undo_res.conflicts,
        },
    )
    return undo_res


@router.post("/ledger/reconcile", response_model=StartupReconciliationReport)
async def reconcile_ledger(state: AuthState) -> StartupReconciliationReport:
    return await asyncio.to_thread(state.ledger.reconcile_on_startup)


def _row_to_trace_span(row: Any) -> TraceSpan:
    payload: dict[str, Any] = {}
    raw_payload = row["payload_summary_json"]
    if raw_payload:
        try:
            parsed = json.loads(str(raw_payload))
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            payload = {}
    return TraceSpan(
        span_id=str(row["span_id"]),
        run_id=str(row["run_id"]),
        batch_id=str(row["batch_id"]) if row["batch_id"] is not None else None,
        step_index=int(row["step_index"]),
        phase=row["phase"],
        routing_pattern=row["routing_pattern"],
        recovery_stage=row["recovery_stage"],
        tokens_instr=int(row["tokens_instr"]),
        tokens_tools=int(row["tokens_tools"]),
        tokens_retrieve=int(row["tokens_retrieve"]),
        tokens_memory=int(row["tokens_memory"]),
        tokens_history=int(row["tokens_history"]),
        tokens_state=int(row["tokens_state"]),
        prefix_cache_hit_pct=float(row["prefix_cache_hit_pct"]),
        latency_ms=int(row["latency_ms"]),
        vram_mb=int(row["vram_mb"]),
        payload_summary=payload,
        created_at=datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00")),
    )


def _summarize_span_ko(span: TraceSpan) -> str:
    p = span.payload_summary
    if span.phase == "OBSERVE":
        cnt = p.get("file_count", 0)
        pii = p.get("pii_count", 0)
        return f"파일 {cnt}개를 확인했어요" + (f" (개인정보 {pii}개 포함)" if pii else "")
    if span.phase == "ROUTE":
        if p.get("has_ambiguity"):
            return "어디에 넣을지 확인이 필요해요"
        return "정리 방식을 골랐어요"
    if span.phase == "EXTRACT":
        cnt = p.get("extracted_count", 0)
        if p.get("demo_fallback"):
            return f"샘플 파일 {cnt}개 내용을 읽었어요"
        inj = p.get("injection_suspected_count", 0)
        return f"파일 {cnt}개 속 글자를 읽었어요" + (f" (위험 문구 {inj}개 차단)" if inj else "")
    if span.phase == "PLAN":
        if p.get("rule_id"):
            return "저장된 자동 규칙을 적용했어요"
        act_cnt = p.get("action_count", 0)
        if p.get("demo_fallback"):
            return f"샘플 태그 정리 {act_cnt}개를 만들었어요"
        return f"정리 방법 {act_cnt}개를 추천했어요"
    if span.phase == "POLICY_VALIDATE":
        return "안전 기준을 확인했어요"
    if span.phase == "RECOVER":
        return "문제가 생겨 다시 시도했어요"
    if span.phase == "EXECUTE":
        return "파일을 정리했어요"
    if span.phase == "VERIFY":
        return "제대로 정리됐는지 확인했어요"
    if span.phase == "LEARN":
        return "수정한 정리 방식을 기억했어요"
    return f"{span.phase} 단계를 마쳤어요"


def _build_trace_subject_label(
    b_row: Any | None,
    spans: list[TraceSpan],
) -> str:
    if b_row is not None:
        is_sandbox = str(b_row["prompt_hash"]) == SAMPLE_PROMPT_HASH
        prefix = "[샘플] " if is_sandbox else ""
        try:
            plan = ActionBatchPlan.model_validate_json(str(b_row["plan_json"]))
            if plan.actions:
                first_name = Path(plan.actions[0].source_path).name
                if len(plan.actions) == 1:
                    return f"{prefix}{first_name}"
                return f"{prefix}{first_name} 외 {len(plan.actions) - 1}개"
            if plan.ambiguity_question is not None:
                return f"{prefix}확인 질문"
        except Exception:
            pass
    obs_span = next((s for s in spans if s.phase == "OBSERVE"), None)
    if obs_span is not None:
        cnt = obs_span.payload_summary.get("file_count", 0)
        if cnt:
            return f"파일 {cnt}개 찾기"
    return "파일 정리 실행"


def _summarize_trace_run(
    run_id: str,
    spans: list[TraceSpan],
    *,
    active_profile: str,
    b_row: Any | None = None,
) -> dict[str, Any]:
    routing = next((s.routing_pattern for s in spans if s.routing_pattern), None)
    kv_hit = max((s.prefix_cache_hit_pct for s in spans), default=0.0)
    plan_span = next((s for s in spans if s.phase == "PLAN"), spans[-1] if spans else None)
    profile = (
        str(plan_span.payload_summary.get("active_profile", active_profile))
        if plan_span
        else active_profile
    )
    ttft_ms = plan_span.payload_summary.get("ttft_ms") if plan_span else None
    batch_status = str(b_row["status"]) if b_row is not None else None
    batch_id = str(b_row["batch_id"]) if b_row is not None else (
        next((s.batch_id for s in spans if s.batch_id), None)
    )
    trigger_kind = str(b_row["trigger_kind"]) if b_row is not None else None
    earliest_dt = min((s.created_at for s in spans), default=None)

    serialized_spans = [
        {**s.model_dump(mode="json"), "summary_ko": _summarize_span_ko(s)}
        for s in spans
    ]

    return {
        "run_id": run_id,
        "batch_id": batch_id,
        "trigger_kind": trigger_kind,
        "subject_label": _build_trace_subject_label(b_row, spans),
        "created_at": earliest_dt.isoformat() if earliest_dt is not None else None,
        "status": batch_status or "COMPLETED",
        "routing_pattern": routing,
        "active_profile": profile,
        "prefix_cache_hit_pct": kv_hit,
        "ttft_ms": ttft_ms,
        "total_latency_ms": sum(s.latency_ms for s in spans),
        "context_budget": {
            "tokens_instr": plan_span.tokens_instr if plan_span else 0,
            "tokens_tools": plan_span.tokens_tools if plan_span else 0,
            "tokens_retrieve": plan_span.tokens_retrieve if plan_span else 0,
            "tokens_memory": plan_span.tokens_memory if plan_span else 0,
            "tokens_history": plan_span.tokens_history if plan_span else 0,
            "tokens_state": plan_span.tokens_state if plan_span else 0,
        },
        "spans": serialized_spans,
    }


@router.get("/traces")
async def get_traces(
    state: AuthState,
    limit: Annotated[int, Query(ge=1, le=100)] = 24,
    run_id: Annotated[str | None, Query()] = None,
) -> list[dict[str, Any]]:
    active_prof = state.inference.active_profile.profile_id
    with state.db.read_connection() as conn:
        if run_id:
            run_ids = [run_id]
        else:
            r_rows = conn.execute(
                """
                SELECT run_id, MAX(created_at) AS latest
                FROM trace_spans
                GROUP BY run_id
                ORDER BY latest DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            run_ids = [str(r["run_id"]) for r in r_rows]

        if not run_ids:
            return []

        placeholders = ",".join("?" for _ in run_ids)
        spans_by_run: dict[str, list[TraceSpan]] = {}
        for sr in conn.execute(
            f"SELECT * FROM trace_spans WHERE run_id IN ({placeholders}) ORDER BY run_id ASC, step_index ASC",
            tuple(run_ids),
        ).fetchall():
            spans_by_run.setdefault(str(sr["run_id"]), []).append(_row_to_trace_span(sr))

        batch_by_run: dict[str, Any] = {}
        for b_row in conn.execute(
            f"""
            SELECT batch_id, run_id, status, trigger_kind, plan_json, prompt_hash
            FROM action_batches
            WHERE run_id IN ({placeholders})
            ORDER BY created_at DESC
            """,
            tuple(run_ids),
        ).fetchall():
            rid = str(b_row["run_id"])
            if rid not in batch_by_run:
                batch_by_run[rid] = b_row

        summaries: list[dict[str, Any]] = []
        for rid in run_ids:
            spans = spans_by_run.get(rid)
            if not spans:
                continue
            summaries.append(
                _summarize_trace_run(
                    rid,
                    spans,
                    active_profile=active_prof,
                    b_row=batch_by_run.get(rid),
                )
            )
    return summaries


@router.get("/traces/{trace_id}")
async def get_trace_detail(
    trace_id: str,
    state: AuthState,
) -> dict[str, Any]:
    with state.db.read_connection() as conn:
        s_rows = conn.execute(
            "SELECT * FROM trace_spans WHERE run_id = ? ORDER BY step_index ASC",
            (trace_id,),
        ).fetchall()
        b_row = conn.execute(
            """
            SELECT batch_id, status, trigger_kind, plan_json, prompt_hash
            FROM action_batches
            WHERE run_id = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (trace_id,),
        ).fetchone()
    if not s_rows:
        err = ValidationDahriError(
            f"Trace run not found: {trace_id}",
            param="trace_id",
            details={"subcode": SUBCODE_NOT_FOUND},
        )
        err.http_status = 404
        raise err
    spans = [_row_to_trace_span(sr) for sr in s_rows]
    return _summarize_trace_run(
        trace_id,
        spans,
        active_profile=state.inference.active_profile.profile_id,
        b_row=b_row,
    )


__all__ = ["ScanRequest", "router"]
