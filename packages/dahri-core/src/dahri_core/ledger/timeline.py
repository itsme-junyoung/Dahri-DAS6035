"""Shared chronological timeline query helper across all 4 Dahri execution ledgers."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from dahri_core.db.connection import Database
from dahri_core.ledger.wal_ledger import (
    QUARANTINE_RUN_PREFIXES,
    QUARANTINE_UNDO_BLOCKED,
    TransactionalLedger,
)
from dahri_core.maintenance.clean_now import CleanNowResult
from dahri_core.maintenance.plans import AUDIT_SIZE_SQL
from dahri_core.onboarding.sample_seed import SAMPLE_PROMPT_HASH
from dahri_core.orchestrator.router import CATEGORY_LABELS_KO
from dahri_core.schemas import (
    ActionBatchPlan,
    CleanupRecipeId,
    LedgerEntry,
    LedgerTimelineCategory,
    LedgerTimelineItem,
    LedgerTimelineResponse,
    LedgerTimelineReversibility,
)
from dahri_core.steward.agent_paths import agent_data_roots, in_agent_data, overlaps_agent_data
from dahri_core.steward.contracts import parse_utc_iso, to_utc_iso
from dahri_core.steward.copy_ko import RECIPE_LABELS_KO, format_bytes_ko
from dahri_core.steward.probes import (
    DOCKER_RECLAIM_RECEIPT,
    SIMCTL_RECLAIM_RECEIPT,
    parse_docker_total_reclaimed,
    parse_nix_freed_bytes,
)

_EXECUTED_BATCH_STATUSES: tuple[str, ...] = (
    "VERIFIED",
    "ROLLED_BACK",
    "FAILED",
    "NEEDS_REVIEW",
    "EXECUTED",
)

_COMPLETED_AUDIT_OUTCOMES: tuple[str, ...] = (
    "applied",
    "quarantined",
    "trashed",
    "swapped",
    "handoff",
    "failed",
    "blocked",
)

_OUTCOME_PRIORITY: tuple[str, ...] = (
    "quarantined",
    "trashed",
    "swapped",
    "applied",
    "handoff",
    "failed",
    "blocked",
    "attention",
    "skipped",
    "unchanged",
    "unavailable",
)

_DOMAIN_LABELS_KO: dict[str, str] = {
    "clean": "시스템·앱 캐시 정리",
    "purge": "프로젝트 빌드 캐시 정리",
    "installer": "설치 파일 정리",
    "uninstall": "앱 제거 및 남은 파일 정리",
    "optimize": "시스템 최적화 점검",
    "slim": "앱 용량 줄이기",
}


def _safe_iso(raw: str | None) -> str:
    if not raw:
        return to_utc_iso(datetime.fromtimestamp(0, tz=UTC))
    try:
        return to_utc_iso(parse_utc_iso(str(raw)))
    except Exception:
        return str(raw)


def _parse_json_str_list(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(x) for x in parsed]


def _build_batch_title(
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
        elif first_act.op == "quarantine_move":
            dest_label = "안전 비우기"
        else:
            dest_label = "태그만 붙이기"
        if len(plan.actions) == 1:
            return f"{prefix}{first_name} · {dest_label}"
        return f"{prefix}{first_name} 외 {len(plan.actions) - 1}개 · {dest_label}"
    if plan is not None and plan.ambiguity_question is not None:
        return f"{prefix}확인 질문 대기"
    return f"{prefix}파일 정리"


def _pick_audit_outcome(outcomes_joined: str | None) -> str:
    if not outcomes_joined:
        return "applied"
    found = {part.strip() for part in str(outcomes_joined).split(",") if part.strip()}
    for candidate in _OUTCOME_PRIORITY:
        if candidate in found:
            return candidate
    return next(iter(found), "applied")


def _audit_category(domain: str, action_ids: list[str]) -> LedgerTimelineCategory:
    if domain in ("clean", "purge"):
        return "cache_build"
    if domain == "optimize":
        return "system"
    if domain == "slim":
        if any("cow" in aid or "ai_weight" in aid or "pair-" in aid for aid in action_ids):
            return "dev_tools"
        return "apps"
    if domain == "uninstall" and any("ide_workspace" in aid for aid in action_ids):
        return "dev_tools"
    if domain in ("installer", "uninstall"):
        return "apps"
    return "system"


def _build_audit_title(
    domain: str,
    target_paths: list[str],
    action_ids: list[str],
    outcome: str,
) -> str:
    if domain == "slim" and any("cow" in aid or "pair-" in aid for aid in action_ids):
        base = "중복 AI 모델 하나로 합치기"
    elif domain == "uninstall" and any("ide_workspace" in aid for aid in action_ids):
        base = "연결 끊긴 편집기 작업공간 정리"
    else:
        base = _DOMAIN_LABELS_KO.get(domain, f"{domain} 유지보수")

    if target_paths and domain != "optimize":
        first_name = Path(target_paths[0]).name or target_paths[0]
        if len(target_paths) == 1:
            return f"{base} · {first_name}"
        return f"{base} · {first_name} 외 {len(target_paths) - 1}건"
    if outcome == "handoff":
        return f"{base} (터미널 안내)"
    return base


def _cleanup_receipt(
    *, plan_id: str, executed_at: str, outcome: str, detail: str | None, installer: bool = False,
) -> LedgerTimelineItem:
    source = "Ollama 설치 파일" if installer else "캐시 정리"
    try:
        result = CleanNowResult.model_validate_json(detail or "")
    except ValueError:
        title = f"{source} · 결과 미확인"
        count = 0
        outcome = "attention"
    else:
        count = result.deleted_count
        title = f"{source} · {count}개 삭제"
        if result.skipped_count:
            title += f" · {result.skipped_count}개 건너뜀"
        if result.interrupted_stores:
            title += f" · 중단 {result.interrupted_stores}곳"
        if result.unrestored_files:
            title += f" · 파일 {result.unrestored_files}개 복구 실패"
        if result.unrestored_stores:
            title += f" · 원래 위치로 복구 실패 {result.unrestored_stores}곳"
        delta = result.free_delta_bytes
        change = format_bytes_ko(delta, iec=True)
        if delta is not None and delta > 0:
            change = "+" + change
        title += f" · 삭제량 {format_bytes_ko(result.deleted_bytes, iec=True)} · 여유 공간 변화 {change}"
    timestamp = _safe_iso(executed_at)
    return LedgerTimelineItem(
        id=f"maint:plan:{plan_id}", source="maintenance_audit_log", domain="clean",
        category="cache_build", title_ko=title, status=outcome, outcome=outcome, plan_id=plan_id,
        item_count=count, created_at=timestamp, completed_at=timestamp, sort_timestamp=timestamp,
    )


def latest_cache_attempt(db: Database) -> LedgerTimelineItem | None:
    """Find the Home/menu action before applying any cross-ledger history limit."""
    with db.read_connection() as conn:
        row = conn.execute(
            """
            SELECT plan_id, executed_at, outcome, detail_json
            FROM maintenance_audit_log
            WHERE domain = 'clean' AND action_id = 'clean_now'
            ORDER BY executed_at DESC, rowid DESC LIMIT 1
            """
        ).fetchone()
    if row is None:
        return None
    return _cleanup_receipt(
        plan_id=row["plan_id"], executed_at=row["executed_at"],
        outcome=row["outcome"], detail=row["detail_json"],
    )


def _cleanup_run_reclaimed(row: sqlite3.Row) -> int:
    bytes_before = int(row["bytes_before"]) if row["bytes_before"] is not None else None
    bytes_after = int(row["bytes_after"]) if row["bytes_after"] is not None else None
    recipe_id = str(row["recipe_id"])
    status = str(row["status"])
    output = str(row["output_tail_redacted"] or "")
    reclaimed: int | None = None
    if recipe_id == "simctl_runtime_delete" and status in ("succeeded", "failed"):
        _, marker, saved_bytes = output.rpartition(SIMCTL_RECLAIM_RECEIPT)
        if marker:
            token = saved_bytes.strip().splitlines()[0].strip() if saved_bytes.strip() else ""
            reclaimed = int(token) if token.isascii() and token.isdecimal() else None
    elif status == "succeeded":
        if recipe_id == "path_quarantine":
            reclaimed = 0
        elif recipe_id.startswith("docker_"):
            _, marker, saved_bytes = output.rpartition(DOCKER_RECLAIM_RECEIPT)
            if marker:
                reclaimed = int(saved_bytes) if saved_bytes.isascii() and saved_bytes.isdecimal() else None
            else:
                reclaimed = parse_docker_total_reclaimed(
                    output, builder=recipe_id == "docker_builder_prune"
                )
        elif recipe_id == "nix_collect_garbage":
            reclaimed = parse_nix_freed_bytes(output)
        if reclaimed is None and bytes_before is not None and bytes_after is not None:
            reclaimed = max(0, bytes_before - bytes_after)
    return max(0, int(reclaimed or 0))


def _row_to_ledger_entry(
    row: sqlite3.Row,
    *,
    batch_status: str,
    purged_at: str | None,
) -> LedgerEntry:
    entry_state = str(row["state"])
    can_undo = (
        batch_status in ("VERIFIED", "EXECUTED")
        and entry_state == "VERIFIED"
        and purged_at is None
    )
    undo_block_reason: str | None = None
    if purged_at is not None:
        undo_block_reason = "복원 대기함을 비워 되돌릴 수 없어요."
    elif not can_undo and entry_state == "ROLLED_BACK":
        undo_block_reason = "이미 원래 위치로 되돌렸어요."
    return LedgerEntry(
        entry_id=str(row["entry_id"]),
        batch_id=str(row["batch_id"]),
        entry_kind=cast(Literal["file", "directory"], str(row["entry_kind"])),
        file_id=str(row["file_id"]) if row["file_id"] is not None else None,
        op_kind=cast(
            Literal["write_tags", "rename", "move_rename", "tag_and_move_rename", "quarantine_move"],
            str(row["op_kind"]),
        ),
        state=cast(
            Literal["PENDING", "EXECUTED", "VERIFIED", "FAILED", "ROLLED_BACK", "NEEDS_REVIEW"],
            entry_state,
        ),
        pre_path=str(row["pre_path"]),
        pre_volume_uuid=str(row["pre_volume_uuid"]),
        pre_inode=int(row["pre_inode"]),
        pre_size_bytes=int(row["pre_size_bytes"]),
        pre_mtime_ns=int(row["pre_mtime_ns"]),
        pre_tags=_parse_json_str_list(row["pre_tags_json"]),
        pre_sha256_head64k=(
            str(row["pre_sha256_head64k"]) if row["pre_sha256_head64k"] is not None else None
        ),
        intended_path=str(row["intended_path"]),
        intended_tags=_parse_json_str_list(row["intended_tags_json"]),
        post_path=str(row["post_path"]) if row["post_path"] is not None else None,
        post_volume_uuid=(
            str(row["post_volume_uuid"]) if row["post_volume_uuid"] is not None else None
        ),
        post_inode=int(row["post_inode"]) if row["post_inode"] is not None else None,
        post_size_bytes=int(row["post_size_bytes"]) if row["post_size_bytes"] is not None else None,
        post_mtime_ns=int(row["post_mtime_ns"]) if row["post_mtime_ns"] is not None else None,
        post_tags=_parse_json_str_list(row["post_tags_json"]),
        post_sha256_head64k=(
            str(row["post_sha256_head64k"]) if row["post_sha256_head64k"] is not None else None
        ),
        failure_reason=str(row["failure_reason"]) if row["failure_reason"] is not None else None,
        can_undo=can_undo,
        undo_block_reason=undo_block_reason,
    )


def _is_sensitive_path(path_str: str, roots: tuple[Path, ...]) -> bool:
    return bool(path_str) and (in_agent_data(path_str, roots) or overlaps_agent_data(path_str, roots))


def quarantine_undo_blocked(
    row: sqlite3.Row,
    entries: list[LedgerEntry],
    plan: ActionBatchPlan | None,
    ledger: TransactionalLedger | None,
) -> bool:
    """Expose one decision for the whole batch, including its individual rows."""
    if not str(row["run_id"]).startswith(QUARANTINE_RUN_PREFIXES):
        return False
    if (
        row["status"] == "VERIFIED"
        and row["purged_at"] is None
        and plan is not None
        and ledger is not None
        and ledger.can_restore_quarantine(entries, len(plan.actions))
    ):
        return False
    entries[:] = [
        e.model_copy(update={
            "can_undo": False,
            "undo_block_reason": e.undo_block_reason or QUARANTINE_UNDO_BLOCKED,
        })
        for e in entries
    ]
    return True


def query_ledger_timeline(
    db: Database,
    *,
    limit: int = 50,
    include_sandbox: bool = True,
    completed_only: bool = False,
    redact_agent_paths: bool = False,
    ledger: TransactionalLedger | None = None,
) -> LedgerTimelineResponse:
    """Aggregate chronological execution history across all 4 Dahri tables (read-only)."""
    clamped = max(1, min(int(limit), 200))
    fetch_limit = clamped + 1
    roots = agent_data_roots() if redact_agent_paths else ()
    truncated_sources: list[str] = []

    with db.read_connection() as conn:
        # 1. action_batches (+ undo_ledger entries)
        batch_where_clauses: list[str] = []
        batch_params: list[Any] = []
        if not include_sandbox:
            batch_where_clauses.append("prompt_hash != ?")
            batch_params.append(SAMPLE_PROMPT_HASH)
        if completed_only:
            placeholders = ", ".join("?" for _ in _EXECUTED_BATCH_STATUSES)
            batch_where_clauses.append(f"status IN ({placeholders})")
            batch_params.extend(_EXECUTED_BATCH_STATUSES)
        batch_where = f"WHERE {' AND '.join(batch_where_clauses)}" if batch_where_clauses else ""
        batch_rows = conn.execute(
            f"""
            SELECT batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                   prompt_hash, approved_by, approval_proof_json, plan_json,
                   created_at, committed_at, rolled_back_at, purged_at
            FROM action_batches
            {batch_where}
            ORDER BY COALESCE(rolled_back_at, committed_at, created_at) DESC, rowid DESC
            LIMIT ?
            """,
            (*batch_params, fetch_limit),
        ).fetchall()
        if len(batch_rows) > clamped:
            truncated_sources.append("action_batches")
            batch_rows = batch_rows[:clamped]

        batch_ids = [str(r["batch_id"]) for r in batch_rows]
        entries_by_batch: dict[str, list[LedgerEntry]] = {bid: [] for bid in batch_ids}
        if batch_ids:
            batch_meta_by_id = {
                str(r["batch_id"]): (
                    str(r["status"]),
                    str(r["purged_at"]) if r["purged_at"] is not None else None,
                )
                for r in batch_rows
            }
            id_placeholders = ", ".join("?" for _ in batch_ids)
            entry_rows = conn.execute(
                f"""
                SELECT * FROM undo_ledger
                WHERE batch_id IN ({id_placeholders})
                ORDER BY batch_id ASC, seq_in_batch ASC
                """,
                tuple(batch_ids),
            ).fetchall()
            for er in entry_rows:
                bid = str(er["batch_id"])
                if redact_agent_paths and any(
                    er[col] and _is_sensitive_path(str(er[col]), roots)
                    for col in ("pre_path", "intended_path", "post_path")
                ):
                    continue
                b_status, b_purged = batch_meta_by_id[bid]
                entries_by_batch[bid].append(
                    _row_to_ledger_entry(er, batch_status=b_status, purged_at=b_purged)
                )

        batch_items_by_id: dict[str, LedgerTimelineItem] = {}
        for r in batch_rows:
            bid = str(r["batch_id"])
            entries = entries_by_batch.get(bid, [])
            is_sandbox = str(r["prompt_hash"]) == SAMPLE_PROMPT_HASH
            plan_obj: ActionBatchPlan | None = None
            try:
                plan_obj = ActionBatchPlan.model_validate_json(str(r["plan_json"]))
            except Exception:
                plan_obj = None

            purged_at = str(r["purged_at"]) if r["purged_at"] is not None else None
            status_str = str(r["status"])
            trigger_kind = str(r["trigger_kind"])
            can_undo = status_str in ("VERIFIED", "EXECUTED") and purged_at is None
            undo_block_reason: str | None = None
            if purged_at is not None:
                undo_block_reason = "복원 대기함을 비워 되돌릴 수 없어요."
            elif status_str == "ROLLED_BACK":
                undo_block_reason = "이미 원래 위치로 되돌렸어요."

            if quarantine_undo_blocked(r, entries, plan_obj, ledger):
                can_undo = False
                undo_block_reason = undo_block_reason or QUARANTINE_UNDO_BLOCKED

            # Only quarantine moves record recursive sizes. They do not free disk space.
            bytes_moved: int | None = None
            proof_raw = r["approval_proof_json"]
            if proof_raw and status_str in ("VERIFIED", "EXECUTED"):
                try:
                    proof_obj = json.loads(str(proof_raw))
                    rec_map = proof_obj.get("recursive_bytes_by_path")
                    if isinstance(rec_map, dict):
                        bytes_moved = sum(max(0, int(v)) for v in rec_map.values() if isinstance(v, (int, float)))
                except Exception:
                    pass

            if entries:
                raw_paths = [e.pre_path for e in entries]
            elif plan_obj is not None:
                raw_paths = [a.source_path for a in plan_obj.actions]
            else:
                raw_paths = []
            if redact_agent_paths:
                raw_paths = [p for p in raw_paths if not _is_sensitive_path(p, roots)]

            category: LedgerTimelineCategory = (
                "cache_build" if trigger_kind == "storage_xray" else "files"
            )
            reversibility: LedgerTimelineReversibility = (
                "undoable" if can_undo else "none"
            )
            sort_ts = _safe_iso(
                str(r["rolled_back_at"] or r["committed_at"] or r["created_at"])
            )
            batch_items_by_id[bid] = LedgerTimelineItem(
                id=bid,
                source="action_batches",
                category=category,
                title_ko=_build_batch_title(entries, plan_obj, is_sandbox=is_sandbox),
                status=status_str,
                domain=None,
                batch_id=bid,
                plan_id=str(r["plan_id"]),
                run_id=str(r["run_id"]),
                trigger_kind=trigger_kind,
                autonomy_tier=str(r["autonomy_tier"]),
                approved_by=str(r["approved_by"]),
                reversibility=reversibility,
                can_undo=can_undo,
                undo_block_reason=undo_block_reason,
                purged_at=purged_at,
                bytes_moved=bytes_moved,
                bytes_reclaimed=0,
                item_count=len(entries) if entries else (len(plan_obj.actions) if plan_obj else 0),
                target_paths=raw_paths,
                is_sandbox=is_sandbox,
                created_at=_safe_iso(str(r["created_at"])),
                completed_at=_safe_iso(str(r["committed_at"])) if r["committed_at"] else None,
                rolled_back_at=(
                    _safe_iso(str(r["rolled_back_at"])) if r["rolled_back_at"] else None
                ),
                sort_timestamp=sort_ts,
                entries=entries,
            )

        # 2. maintenance_audit_log pre-grouped in SQL by COALESCE(batch_id, 'plan:' || plan_id)
        audit_where = ""
        audit_params: list[Any] = []
        if completed_only:
            out_ph = ", ".join("?" for _ in _COMPLETED_AUDIT_OUTCOMES)
            # These one-shot actions record a final receipt even when nothing was deleted.
            audit_where = f"""
                WHERE m.outcome IN ({out_ph})
                   OR (m.domain = 'clean' AND m.action_id IN ('clean_now', 'ollama_update', 'tool_cache')
                       AND m.outcome IN ('attention', 'skipped'))
            """
            audit_params.extend(_COMPLETED_AUDIT_OUTCOMES)
        audit_rows = conn.execute(
            f"""
            SELECT
                COALESCE(m.batch_id, 'plan:' || m.plan_id) AS group_key,
                m.plan_id,
                m.domain,
                m.batch_id,
                SUM({AUDIT_SIZE_SQL}) AS total_size,
                GROUP_CONCAT(m.target_path, char(10)) AS target_paths_joined,
                GROUP_CONCAT(m.trash_path, char(10)) AS trash_paths_joined,
                GROUP_CONCAT(DISTINCT m.outcome) AS outcomes_joined,
                GROUP_CONCAT(DISTINCT m.action_id) AS action_ids_joined,
                MAX(m.executed_at) AS executed_at,
                MAX(CASE WHEN m.action_id IN ('clean_now', 'ollama_update') AND json_valid(m.detail_json)
                    THEN m.detail_json END) AS clean_now_result,
                MAX(CASE WHEN m.action_id = 'tool_cache' AND json_valid(m.detail_json)
                    THEN m.detail_json END) AS tool_result,
                COUNT(*) AS item_count,
                CASE WHEN b.batch_id IS NOT NULL THEN 1 ELSE 0 END AS has_action_batch
            FROM maintenance_audit_log m
            LEFT JOIN action_batches b ON b.batch_id = m.batch_id
            {audit_where}
            GROUP BY COALESCE(m.batch_id, 'plan:' || m.plan_id)
            ORDER BY MAX(m.executed_at) DESC, MAX(m.rowid) DESC
            LIMIT ?
            """,
            (*audit_params, fetch_limit),
        ).fetchall()
        if len(audit_rows) > clamped:
            truncated_sources.append("maintenance_audit_log")
            audit_rows = audit_rows[:clamped]

        timeline_items: list[LedgerTimelineItem] = []
        for ar in audit_rows:
            batch_id = str(ar["batch_id"]) if ar["batch_id"] is not None else None
            domain = str(ar["domain"])
            action_ids = [
                a.strip()
                for a in str(ar["action_ids_joined"] or "").split(",")
                if a.strip()
            ]
            target_paths = list(
                dict.fromkeys(
                    p for p in str(ar["target_paths_joined"] or "").split("\n") if p
                )
            )
            trash_paths = list(
                dict.fromkeys(
                    p for p in str(ar["trash_paths_joined"] or "").split("\n") if p
                )
            )
            if redact_agent_paths:
                target_paths = [p for p in target_paths if not _is_sensitive_path(p, roots)]
                trash_paths = [p for p in trash_paths if not _is_sensitive_path(p, roots)]
            size = max(0, int(ar["total_size"] or 0))
            moved_b = size if domain == "purge" else None
            reclaimed_b = 0 if domain == "purge" else size
            outcome = _pick_audit_outcome(ar["outcomes_joined"])
            cat = _audit_category(domain, action_ids)

            if batch_id is not None and int(ar["has_action_batch"]) == 1:
                existing = batch_items_by_id.get(batch_id)
                if existing is not None:
                    update_fields: dict[str, Any] = {
                        "domain": domain,
                        "category": cat,
                        "outcome": outcome,
                        "title_ko": _build_audit_title(domain, target_paths, action_ids, outcome),
                    }
                    if moved_b is not None:
                        update_fields.update(bytes_moved=moved_b, bytes_reclaimed=0)
                    elif reclaimed_b > 0 and existing.status in ("VERIFIED", "EXECUTED"):
                        update_fields["bytes_reclaimed"] = reclaimed_b
                    if target_paths and not existing.target_paths:
                        update_fields["target_paths"] = target_paths
                    batch_items_by_id[batch_id] = existing.model_copy(update=update_fields)
                continue

            if "clean_now" in action_ids or "ollama_update" in action_ids:
                timeline_items.append(
                    _cleanup_receipt(
                        plan_id=ar["plan_id"], executed_at=ar["executed_at"], outcome=outcome,
                        detail=ar["clean_now_result"], installer="ollama_update" in action_ids,
                    )
                )
                continue

            audit_reversibility: LedgerTimelineReversibility = (
                "finder_trash" if outcome in ("trashed", "swapped") else "none"
            )
            exec_iso = _safe_iso(str(ar["executed_at"]))
            title = _build_audit_title(domain, target_paths, action_ids, outcome)
            item_count = int(ar["item_count"] or 0)
            if ar["tool_result"]:
                result = json.loads(ar["tool_result"])
                if result["outcome"] == "unknown":
                    # A command timeout says nothing about whether files were removed.
                    outcome = "attention"
                label = {"completed": "명령 완료", "skipped": "건너뜀", "unknown": "결과 미확인"}
                title = f"{result['tool']} 캐시 정리 · {label[result['outcome']]}"
                if (delta := result["free_delta_bytes"]) is not None:
                    title += f" · 여유 공간 변화 {format_bytes_ko(delta, iec=True)}"
                target_paths = []
            timeline_items.append(
                LedgerTimelineItem(
                    id=f"maint:{ar['group_key']}",
                    source="maintenance_audit_log",
                    category=cat,
                    title_ko=title,
                    status=outcome,
                    domain=domain,
                    batch_id=batch_id,
                    plan_id=str(ar["plan_id"]),
                    outcome=outcome,
                    reversibility=audit_reversibility,
                    can_undo=False,
                    bytes_moved=moved_b,
                    bytes_reclaimed=reclaimed_b,
                    item_count=item_count,
                    target_paths=target_paths,
                    trash_paths=trash_paths,
                    created_at=exec_iso,
                    completed_at=exec_iso,
                    sort_timestamp=exec_iso,
                )
            )

        # 3. steward_cleanup_runs (succeeded / failed, deduplicated on shared batch_id)
        run_rows = conn.execute(
            """
            SELECT r.id, r.recipe_id, r.routine_id, r.preview_hash, r.batch_id,
                   r.started_at, r.finished_at, r.exit_code, r.bytes_before,
                   r.bytes_after, r.output_tail_redacted, r.status,
                   CASE WHEN b.batch_id IS NOT NULL THEN 1 ELSE 0 END AS has_action_batch
            FROM steward_cleanup_runs r
            LEFT JOIN action_batches b ON b.batch_id = r.batch_id
            WHERE r.status IN ('succeeded', 'failed')
            ORDER BY COALESCE(r.finished_at, r.started_at) DESC, r.id DESC
            LIMIT ?
            """,
            (fetch_limit,),
        ).fetchall()
        if len(run_rows) > clamped:
            truncated_sources.append("steward_cleanup_runs")
            run_rows = run_rows[:clamped]

        for rr in run_rows:
            run_id_val = str(rr["id"])
            recipe_id = str(rr["recipe_id"])
            status_val = str(rr["status"])
            batch_id = str(rr["batch_id"]) if rr["batch_id"] is not None else None
            reclaimed_b = _cleanup_run_reclaimed(rr)
            label_ko = RECIPE_LABELS_KO.get(cast(CleanupRecipeId, recipe_id), recipe_id)

            if batch_id is not None and int(rr["has_action_batch"]) == 1:
                existing = batch_items_by_id.get(batch_id)
                if existing is not None:
                    upd: dict[str, Any] = {"recipe_id": recipe_id}
                    if existing.domain is None and recipe_id == "path_quarantine":
                        upd["category"] = "cache_build"
                    if reclaimed_b > 0 and existing.bytes_reclaimed == 0:
                        upd["bytes_reclaimed"] = reclaimed_b
                    batch_items_by_id[batch_id] = existing.model_copy(update=upd)
                continue

            started_iso = _safe_iso(str(rr["started_at"]))
            finished_iso = _safe_iso(str(rr["finished_at"])) if rr["finished_at"] else None
            sort_ts = finished_iso or started_iso
            is_reversible_recipe = recipe_id == "path_quarantine"
            reversibility_run: LedgerTimelineReversibility = (
                "none"
                if status_val != "succeeded"
                else ("undoable" if is_reversible_recipe else "irreversible")
            )
            cat_run: LedgerTimelineCategory = (
                "cache_build" if is_reversible_recipe else "dev_tools"
            )
            timeline_items.append(
                LedgerTimelineItem(
                    id=f"steward:{run_id_val}",
                    source="steward_cleanup_runs",
                    category=cat_run,
                    title_ko=label_ko,
                    status=status_val,
                    batch_id=batch_id,
                    run_id=run_id_val,
                    recipe_id=recipe_id,
                    reversibility=reversibility_run,
                    can_undo=False,
                    bytes_reclaimed=reclaimed_b,
                    item_count=1,
                    created_at=started_iso,
                    completed_at=finished_iso,
                    sort_timestamp=sort_ts,
                )
            )

        # 4. completed mac_care_items (deduplicated on shared batch_id)
        care_statuses = ("done", "restored") if completed_only else ("done", "restored", "review", "skipped")
        care_ph = ", ".join("?" for _ in care_statuses)
        care_rows = conn.execute(
            f"""
            SELECT i.id, i.kind, i.scope, i.payload_json, i.status, i.message,
                   i.batch_id, i.updated_at, i.completed_at, i.completed_message,
                   CASE WHEN b.batch_id IS NOT NULL THEN 1 ELSE 0 END AS has_action_batch
            FROM mac_care_items i
            LEFT JOIN action_batches b ON b.batch_id = i.batch_id
            WHERE i.status IN ({care_ph})
            ORDER BY COALESCE(i.completed_at, i.updated_at) DESC, i.id DESC
            LIMIT ?
            """,
            (*care_statuses, fetch_limit),
        ).fetchall()
        if len(care_rows) > clamped:
            truncated_sources.append("mac_care_items")
            care_rows = care_rows[:clamped]

        for cr in care_rows:
            care_id = str(cr["id"])
            care_kind = str(cr["kind"])
            care_status = str(cr["status"])
            batch_id = str(cr["batch_id"]) if cr["batch_id"] is not None else None
            try:
                pdata = json.loads(str(cr["payload_json"] or "{}"))
            except Exception:
                pdata = {}
            label_ko = str(pdata.get("label") or pdata.get("title") or "내 Mac 관리")
            total_bytes_raw = pdata.get("total_bytes")
            total_bytes_care = max(0, int(total_bytes_raw)) if isinstance(total_bytes_raw, (int, float)) else 0
            # Project cache moves stay on the same disk until the holding area is emptied.
            if care_kind == "project":
                total_bytes_care = 0
            count_raw = pdata.get("count")
            count_care = max(1, int(count_raw)) if isinstance(count_raw, (int, float)) else 1
            cat_care: LedgerTimelineCategory = (
                "cache_build" if care_kind == "project" else "files"
            )

            if batch_id is not None and int(cr["has_action_batch"]) == 1:
                existing = batch_items_by_id.get(batch_id)
                if existing is not None:
                    upd_care: dict[str, Any] = {
                        "care_item_id": care_id,
                        "category": cat_care,
                    }
                    if total_bytes_care > 0 and existing.bytes_reclaimed == 0 and existing.status == "VERIFIED":
                        upd_care["bytes_reclaimed"] = total_bytes_care
                    if label_ko:
                        upd_care["title_ko"] = label_ko
                    batch_items_by_id[batch_id] = existing.model_copy(update=upd_care)
                continue

            completed_ts = _safe_iso(str(cr["completed_at"] or cr["updated_at"]))
            detail_msg = str(cr["completed_message"] or cr["message"] or "").strip() or None
            timeline_items.append(
                LedgerTimelineItem(
                    id=f"care:{care_id}",
                    source="mac_care_items",
                    category=cat_care,
                    title_ko=label_ko,
                    status=care_status,
                    batch_id=batch_id,
                    care_item_id=care_id,
                    reversibility="none",
                    can_undo=False,
                    bytes_reclaimed=total_bytes_care if care_status == "done" else 0,
                    item_count=count_care,
                    created_at=_safe_iso(str(cr["updated_at"])),
                    completed_at=completed_ts,
                    sort_timestamp=completed_ts,
                    detail_ko=detail_msg,
                )
            )

    combined = [*batch_items_by_id.values(), *timeline_items]
    combined.sort(key=lambda item: (item.sort_timestamp, item.id), reverse=True)
    has_more = len(combined) > clamped or bool(truncated_sources)
    return LedgerTimelineResponse(
        items=combined[:clamped],
        limit=clamped,
        has_more=has_more,
        truncated_sources=truncated_sources,
    )


__all__ = ["latest_cache_attempt", "query_ledger_timeline"]
