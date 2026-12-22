"""SqliteStewardStore — sole SQL owner over all 6 Proactive Storage Steward tables."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Literal, cast

from dahri_core import product_scope
from dahri_core.db.connection import Database
from dahri_core.errors import (
    SUBCODE_INSIGHT_ACTION_INVALID,
    SUBCODE_NOT_FOUND,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.schemas import (
    CleanupRecipeId,
    CleanupRunRecord,
    CleanupRunStatus,
    InsightActionKind,
    InsightBucket,
    InsightKind,
    InsightPayload,
    InsightSeverity,
    InsightStatus,
    NotificationCategory,
    NotificationDeliveredResponse,
    PendingNotificationItem,
    SampleDetailPayload,
    SampleMethod,
    SampleStatus,
    StewardConfig,
    StewardInsightItem,
    StewardRoutineItem,
    StorageSamplePoint,
)
from dahri_core.steward.agent_paths import (
    agent_data_roots,
    agent_subject_label,
    in_agent_data,
    legacy_agent_subject,
    overlaps_agent_data,
)
from dahri_core.steward.contracts import (
    CacheRemainder,
    RawSample,
    StewardStore,
    SubjectPref,
    new_delivery_id,
    new_routine_id,
    parse_utc_iso,
    to_utc_iso,
)
from dahri_core.steward.copy_ko import (
    project_insight_item,
    render_digest_copy,
    subject_label_ko,
)
from dahri_core.steward.probes import (
    DOCKER_RECLAIM_RECEIPT,
    SIMCTL_RECLAIM_RECEIPT,
    parse_docker_total_reclaimed,
    parse_nix_freed_bytes,
)

MAX_ROUTINES = 50
_ACTIVE_STATUSES: tuple[InsightStatus, ...] = ("new", "queued", "notified", "seen")
_UNREAD_STATUSES: tuple[InsightStatus, ...] = ("new", "queued", "notified")
_BUCKET_STATUSES: dict[InsightBucket, tuple[InsightStatus, ...]] = {
    "active": _ACTIVE_STATUSES,
    "snoozed": ("snoozed",),
    "history": ("dismissed", "acted"),
}
_CLEANUP_RUN_UPDATABLE_COLS: frozenset[str] = frozenset(
    {
        "routine_id",
        "batch_id",
        "finished_at",
        "exit_code",
        "bytes_before",
        "bytes_after",
        "output_tail_redacted",
        "status",
    }
)


def _not_found(message: str, *, param: str | None = None) -> ValidationDahriError:
    err = ValidationDahriError(message, param=param, details={"subcode": SUBCODE_NOT_FOUND})
    err.http_status = 404
    return err


def _normalize_ts_str(ts: str) -> str:
    return to_utc_iso(parse_utc_iso(ts))


def _row_to_raw_sample(row: sqlite3.Row) -> RawSample:
    raw_detail = str(row["detail_json"] or "{}")
    try:
        detail = SampleDetailPayload.model_validate_json(raw_detail)
    except Exception:
        detail = SampleDetailPayload()
    sid = str(row["subject_id"])
    if detail.top_children:
        roots = agent_data_roots()
        children = [] if sid.startswith("path:agent_") or legacy_agent_subject(sid, roots) else [
            child for child in detail.top_children if not overlaps_agent_data(child.path, roots)
        ]
        detail = detail.model_copy(update={"top_children": children})
    return RawSample(
        id=str(row["id"]),
        subject_id=str(row["subject_id"]),
        measured_at=str(row["measured_at"]),
        bytes=int(row["bytes"]) if row["bytes"] is not None else None,
        status=cast(SampleStatus, str(row["status"])),
        method=cast(SampleMethod, str(row["method"])),
        detail=detail,
    )


def _row_to_insight(row: sqlite3.Row) -> StewardInsightItem:
    raw_payload = str(row["payload_json"] or "{}")
    try:
        payload = InsightPayload.model_validate_json(raw_payload)
    except Exception:
        payload = InsightPayload()
    sid = str(row["subject_id"])
    if sid.startswith("path:") and (payload.top_children or sid.startswith(("path:agent_", "path:user_"))):
        roots = agent_data_roots()
        private = (sid.startswith("path:agent_") or legacy_agent_subject(sid, roots) or
                   bool(payload.top_children and all(in_agent_data(c.path, roots) for c in payload.top_children)))
        if private:
            payload = payload.model_copy(update={
                "subject_label_ko": agent_subject_label(sid) or "코딩 도구 데이터",
                "top_children": [], "recipe_id": None, "routine_id": None,
            })
        else:
            payload = payload.model_copy(update={"top_children": [
                child for child in payload.top_children if not overlaps_agent_data(child.path, roots)
            ]})
    return project_insight_item(
        insight_id=str(row["id"]),
        kind=cast(InsightKind, str(row["kind"])),
        subject_id=str(row["subject_id"]),
        severity=cast(InsightSeverity, str(row["severity"])),
        status=cast(InsightStatus, str(row["status"])),
        created_at=str(row["created_at"]),
        payload=payload,
        notified_at=str(row["notified_at"]) if row["notified_at"] is not None else None,
        snooze_until=str(row["snooze_until"]) if row["snooze_until"] is not None else None,
        is_synthetic=bool(row["is_synthetic"]),
        subject_label_override=payload.subject_label_ko,
    )


def _row_to_routine(row: sqlite3.Row) -> StewardRoutineItem:
    subject_id = str(row["subject_id"])
    raw_recipe = row["recipe_id"]
    recipe_id = cast(CleanupRecipeId, str(raw_recipe)) if raw_recipe is not None else None
    last_reclaimed: int | None = None
    last_status: CleanupRunStatus | None = None
    raw_last = row["last_result_json"]
    if raw_last:
        try:
            parsed = json.loads(str(raw_last))
            if isinstance(parsed, dict):
                if isinstance(parsed.get("reclaimed_bytes"), int):
                    last_reclaimed = int(parsed["reclaimed_bytes"])
                st_val = parsed.get("status")
                if st_val in ("running", "succeeded", "failed", "rejected"):
                    last_status = cast(CleanupRunStatus, st_val)
        except Exception:
            pass
    return StewardRoutineItem(
        id=str(row["id"]),
        subject_id=subject_id,
        subject_label_ko=subject_label_ko(subject_id),
        recipe_id=recipe_id,
        interval_days=int(row["interval_days"]),
        next_due_at=str(row["next_due_at"]),
        created_from_insight_id=(
            str(row["created_from_insight_id"])
            if row["created_from_insight_id"] is not None
            else None
        ),
        enabled=bool(row["enabled"]),
        last_run_at=str(row["last_run_at"]) if row["last_run_at"] is not None else None,
        last_reclaimed_bytes=last_reclaimed,
        last_status=last_status,
    )


def _row_to_cleanup_run(row: sqlite3.Row) -> CleanupRunRecord:
    bytes_before = int(row["bytes_before"]) if row["bytes_before"] is not None else None
    bytes_after = int(row["bytes_after"]) if row["bytes_after"] is not None else None
    reclaimed: int | None = None
    recipe_id = cast(CleanupRecipeId, str(row["recipe_id"]))
    status = cast(CleanupRunStatus, str(row["status"]))
    output = str(row["output_tail_redacted"] or "")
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
                # Older runs may still carry Docker's summary on their last CLI output lines.
                reclaimed = parse_docker_total_reclaimed(output, builder=recipe_id == "docker_builder_prune")
        elif recipe_id == "nix_collect_garbage":
            reclaimed = parse_nix_freed_bytes(output)
        if reclaimed is None and bytes_before is not None and bytes_after is not None:
            reclaimed = max(0, bytes_before - bytes_after)
    return CleanupRunRecord(
        id=str(row["id"]),
        recipe_id=recipe_id,
        routine_id=str(row["routine_id"]) if row["routine_id"] is not None else None,
        preview_hash=str(row["preview_hash"]),
        batch_id=str(row["batch_id"]) if row["batch_id"] is not None else None,
        started_at=str(row["started_at"]),
        finished_at=str(row["finished_at"]) if row["finished_at"] is not None else None,
        exit_code=int(row["exit_code"]) if row["exit_code"] is not None else None,
        bytes_before=bytes_before,
        bytes_after=bytes_after,
        reclaimed_bytes=reclaimed,
        output_tail_redacted=output,
        status=status,
    )


def _downsample_max_preserving(
    points: list[StorageSamplePoint],
    max_points: int,
) -> list[StorageSamplePoint]:
    """Uniform max-preserving downsampler keeping first & last point (`<= max_points`)."""
    cap = max(2, int(max_points))
    if len(points) <= cap:
        return points
    first = points[0]
    last = points[-1]
    middle = points[1:-1]
    buckets = cap - 2
    if buckets <= 0 or not middle:
        return [first, last]
    selected: list[StorageSamplePoint] = [first]
    n = len(middle)
    for i in range(buckets):
        start = (i * n) // buckets
        end = ((i + 1) * n) // buckets
        if end <= start:
            continue
        chunk = middle[start:end]
        peak = max(
            chunk,
            key=lambda p: (p.bytes if p.bytes is not None else -1, p.measured_at),
        )
        selected.append(peak)
    selected.append(last)
    return selected


def _scrub_undelivered_deliveries(
    conn: sqlite3.Connection,
    insight_ids_to_remove: set[str],
) -> None:
    """Remove acted/dismissed insight IDs from undelivered notification rows (delete empty rows)."""
    if not insight_ids_to_remove:
        return
    rows = conn.execute(
        "SELECT id, insight_ids_json FROM steward_notification_deliveries WHERE delivered_at IS NULL"
    ).fetchall()
    for row in rows:
        try:
            ids = json.loads(str(row["insight_ids_json"]))
        except Exception:
            ids = []
        if not isinstance(ids, list):
            continue
        filtered = [str(iid) for iid in ids if str(iid) not in insight_ids_to_remove]
        if len(filtered) == len(ids):
            continue
        if not filtered:
            conn.execute(
                "DELETE FROM steward_notification_deliveries WHERE id = ?",
                (str(row["id"]),),
            )
        else:
            conn.execute(
                "UPDATE steward_notification_deliveries SET insight_ids_json = ? WHERE id = ?",
                (json.dumps(filtered, ensure_ascii=False), str(row["id"])),
            )


def _dismiss_muted_insights(conn: sqlite3.Connection, subject_id: str) -> None:
    rows = conn.execute(
        """UPDATE steward_insights SET status='dismissed', snooze_until=NULL
           WHERE subject_id=? AND is_synthetic=0 AND severity!='urgent' AND kind!='routine_due'
             AND status IN ('new', 'queued', 'notified', 'seen') RETURNING id""",
        (subject_id,),
    ).fetchall()
    _scrub_undelivered_deliveries(conn, {str(row["id"]) for row in rows})


def _resolve_routine_insights(
    conn: sqlite3.Connection, routine_id: str, status: Literal["acted", "dismissed"]
) -> list[str]:
    rows = conn.execute(
        """UPDATE steward_insights SET status=?, snooze_until=NULL
           WHERE kind='routine_due' AND status IN ('new', 'queued', 'notified', 'seen', 'snoozed')
             AND CASE WHEN json_valid(payload_json) THEN json_extract(payload_json, '$.routine_id') END = ?
           RETURNING id""",
        (status, routine_id),
    ).fetchall()
    ids = [str(row["id"]) for row in rows]
    _scrub_undelivered_deliveries(conn, set(ids))
    return ids


def _bump_subject_sensitivity(conn: sqlite3.Connection, subject_id: str) -> float:
    row = conn.execute(
        "SELECT muted, sensitivity_multiplier FROM steward_subject_prefs WHERE subject_id = ?",
        (subject_id,),
    ).fetchone()
    cur_muted = int(row["muted"]) if row is not None else 0
    cur_mult = float(row["sensitivity_multiplier"]) if row is not None else 1.0
    next_mult = min(4.0, round(cur_mult * 1.5, 4))
    conn.execute(
        """
        INSERT INTO steward_subject_prefs(subject_id, muted, sensitivity_multiplier)
        VALUES (?, ?, ?)
        ON CONFLICT(subject_id) DO UPDATE SET sensitivity_multiplier = excluded.sensitivity_multiplier
        """,
        (subject_id, cur_muted, next_mult),
    )
    return next_mult


class SqliteStewardStore:
    """Concrete SQLite WAL implementation of `StewardStore`."""

    def __init__(self, db: Database) -> None:
        self._db = db

    # --- Samples ---

    def record_samples(self, samples: Sequence[RawSample]) -> int:
        if not samples:
            return 0
        with self._db.write_transaction() as conn:
            for sample in samples:
                capped_detail = (
                    sample.detail.model_copy(
                        update={"top_children": list(sample.detail.top_children[:15])}
                    )
                    if len(sample.detail.top_children) > 15
                    else sample.detail
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO storage_samples(
                        id, subject_id, measured_at, bytes, status, method, detail_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sample.id,
                        sample.subject_id,
                        _normalize_ts_str(sample.measured_at),
                        sample.bytes,
                        sample.status,
                        sample.method,
                        json.dumps({**capped_detail.model_dump(mode="json"), "_growth_scope": sample.growth_scope})
                        if sample.growth_scope else capped_detail.model_dump_json(),
                    ),
                )
        return len(samples)

    def compact_samples(self, now_utc: datetime) -> dict[str, int]:
        """Daily real-only compaction: 14d raw, 15-90d hourly peak, >90d chunked delete (5000)."""
        raw_cutoff = to_utc_iso(now_utc - timedelta(days=14))
        retention_cutoff = to_utc_iso(now_utc - timedelta(days=90))

        with self._db.read_connection() as conn:
            subject_ids = [
                str(r[0])
                for r in conn.execute(
                    "SELECT DISTINCT subject_id FROM storage_samples WHERE method != 'synthetic'"
                ).fetchall()
            ]

        deleted_expired = 0
        compacted = 0

        for subject_id in subject_ids:
            # 1. Delete >90d real samples in bounded 5000-row chunks (SQLite 3.53 compatible)
            while True:
                with self._db.write_transaction() as conn:
                    cur = conn.execute(
                        """
                        DELETE FROM storage_samples
                        WHERE id IN (
                            SELECT id FROM storage_samples
                            WHERE subject_id = ?
                              AND method != 'synthetic'
                              AND measured_at < ?
                            LIMIT 5000
                        )
                        """,
                        (subject_id, retention_cutoff),
                    )
                    removed = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
                deleted_expired += removed
                if removed < 5000:
                    break

            # 2. Compact 15-90d real samples keeping peak hourly row
            with self._db.write_transaction() as conn:
                before_changes = conn.total_changes
                conn.execute(
                    """
                    WITH ranked AS (
                        SELECT id,
                               ROW_NUMBER() OVER (
                                   PARTITION BY substr(measured_at, 1, 13)
                                   ORDER BY COALESCE(bytes, -1) DESC, measured_at DESC
                               ) AS rn
                        FROM storage_samples
                        WHERE subject_id = ?
                          AND method != 'synthetic'
                          AND measured_at >= ?
                          AND measured_at < ?
                    )
                    DELETE FROM storage_samples
                    WHERE id IN (SELECT id FROM ranked WHERE rn > 1)
                    """,
                    (subject_id, retention_cutoff, raw_cutoff),
                )
                compacted += conn.total_changes - before_changes

        # 3. Prune delivered notification deliveries and cache_followup_events older than 90d
        deleted_deliveries = 0
        with self._db.write_transaction() as conn:
            cur = conn.execute(
                """
                DELETE FROM steward_notification_deliveries
                WHERE delivered_at IS NOT NULL
                  AND delivered_at < ?
                """,
                (retention_cutoff,),
            )
            if cur.rowcount and cur.rowcount > 0:
                deleted_deliveries = cur.rowcount
            conn.execute(
                "DELETE FROM cache_followup_events WHERE detected_at < ?",
                (retention_cutoff,),
            )

        return {
            "deleted_expired_samples": deleted_expired,
            "compacted_samples": compacted,
            "deleted_deliveries": deleted_deliveries,
        }

    def list_raw_samples(
        self,
        subject_id: str,
        since_utc: datetime,
        *,
        synthetic_only: bool = False,
    ) -> list[RawSample]:
        since_iso = to_utc_iso(since_utc)
        method_clause = "method = 'synthetic'" if synthetic_only else "method != 'synthetic'"
        with self._db.read_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT id, subject_id, measured_at, bytes, status, method, detail_json
                FROM storage_samples
                WHERE subject_id = ?
                  AND {method_clause}
                  AND measured_at >= ?
                ORDER BY measured_at ASC
                """,
                (subject_id, since_iso),
            ).fetchall()
        return [_row_to_raw_sample(r) for r in rows]

    def growth_series(
        self, subject_id: str, scope: str, since: datetime, now: datetime
    ) -> list[tuple[str, int]]:
        """Read aggregate evidence only. A failed latest observation invalidates the pair."""
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT measured_at, method,
                       CASE WHEN json_valid(detail_json)
                            THEN json_extract(detail_json, '$._growth_scope') END AS scope,
                       CASE WHEN status = 'complete' AND bytes >= 0
                                 AND json_valid(detail_json)
                                 AND coalesce(json_extract(detail_json, '$.skipped_permission_dirs'), 0) = 0
                            THEN bytes END AS size
                FROM storage_samples
                WHERE subject_id = ? AND method != 'synthetic' AND measured_at BETWEEN ? AND ?
                ORDER BY measured_at, rowid
                """,
                (subject_id, to_utc_iso(since), to_utc_iso(now)),
            ).fetchall()
        if not rows or rows[-1]["size"] is None:
            return []
        points = []
        for row in reversed(rows):
            if row["scope"] != scope or row["method"] != rows[-1]["method"]:
                break
            if row["size"] is not None:
                points.append((row["measured_at"], row["size"]))
        return points[::-1]

    def query_series(
        self,
        subject_id: str,
        since_utc: datetime,
        *,
        include_synthetic: bool = False,
        max_points: int = 96,
    ) -> list[StorageSamplePoint]:
        since_iso = to_utc_iso(since_utc)
        method_filter = "" if include_synthetic else "AND method != 'synthetic'"
        with self._db.read_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT measured_at, bytes, status, method
                FROM storage_samples
                WHERE subject_id = ?
                  {method_filter}
                  AND measured_at >= ?
                ORDER BY measured_at ASC
                """,
                (subject_id, since_iso),
            ).fetchall()
        points = [
            StorageSamplePoint(
                measured_at=str(r["measured_at"]),
                bytes=int(r["bytes"]) if r["bytes"] is not None else None,
                status=cast(SampleStatus, str(r["status"])),
                method=cast(SampleMethod, str(r["method"])),
            )
            for r in rows
        ]
        return _downsample_max_preserving(points, max_points)

    def latest_samples(
        self,
        *,
        include_synthetic: bool = False,
    ) -> dict[str, RawSample]:
        method_filter = "" if include_synthetic else "WHERE method != 'synthetic'"
        with self._db.read_connection() as conn:
            rows = conn.execute(
                f"""
                WITH ranked AS (
                    SELECT id, subject_id, measured_at, bytes, status, method, detail_json,
                           ROW_NUMBER() OVER (
                               PARTITION BY subject_id
                               ORDER BY measured_at DESC, id DESC
                           ) AS rn
                    FROM storage_samples
                    {method_filter}
                )
                SELECT id, subject_id, measured_at, bytes, status, method, detail_json
                FROM ranked
                WHERE rn = 1
                """
            ).fetchall()
        return {str(r["subject_id"]): _row_to_raw_sample(r) for r in rows}

    # --- Insights ---

    def upsert_insight(
        self,
        insight: StewardInsightItem,
        *,
        fingerprint: str | None = None,
        delivery_category: NotificationCategory | None = None,
    ) -> bool:
        fp = (
            fingerprint
            if fingerprint is not None
            else f"{'syn:' if insight.is_synthetic else ''}{insight.kind}:{insight.subject_id}:{insight.created_at[:10]}"
        )
        created_iso = _normalize_ts_str(insight.created_at)
        snooze_iso = _normalize_ts_str(insight.snooze_until) if insight.snooze_until else None
        notified_iso = _normalize_ts_str(insight.notified_at) if insight.notified_at else None
        with self._db.write_transaction() as conn:
            # A preference or routine may have changed while the sampler was evaluating.
            if insight.kind == "routine_due" and insight.payload.routine_id:
                active = conn.execute(
                    "SELECT 1 FROM steward_routines WHERE id = ? AND enabled = 1",
                    (insight.payload.routine_id,),
                ).fetchone()
                if active is None:
                    return False
            elif not insight.is_synthetic and insight.severity != "urgent" and insight.kind != "routine_due":
                muted = conn.execute(
                    "SELECT 1 FROM steward_subject_prefs WHERE subject_id = ? AND muted = 1",
                    (insight.subject_id,),
                ).fetchone()
                if muted:
                    return False
            cur = conn.execute(
                """
                INSERT INTO steward_insights(
                    id, kind, subject_id, fingerprint, severity, created_at,
                    payload_json, status, snooze_until, notified_at, is_synthetic
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint, is_synthetic) DO NOTHING
                """,
                (
                    insight.id,
                    insight.kind,
                    insight.subject_id,
                    fp,
                    insight.severity,
                    created_iso,
                    insight.payload.model_copy(update={"subject_label_ko": insight.subject_label_ko}).model_dump_json(),
                    insight.status,
                    snooze_iso,
                    notified_iso,
                    1 if insight.is_synthetic else 0,
                ),
            )
            if cur.rowcount != 1:
                return False
            if delivery_category is not None:
                conn.execute(
                    """INSERT INTO steward_notification_deliveries
                       (id, category, insight_ids_json, is_synthetic, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (new_delivery_id(delivery_category, parse_utc_iso(created_iso)),
                     delivery_category, json.dumps([insight.id]), int(insight.is_synthetic), created_iso),
                )
            return True

    def list_insights(
        self,
        *,
        bucket: InsightBucket | None = None,
        status: InsightStatus | None = None,
        limit: int = 50,
        include_synthetic: bool = True,
        subject_id: str | None = None,
    ) -> list[StewardInsightItem]:
        capped = max(1, min(int(limit), 200))
        clauses: list[str] = []
        params: list[Any] = []
        if not include_synthetic:
            clauses.append("is_synthetic = 0")
        if subject_id is not None:
            clauses.append("subject_id = ?")
            params.append(subject_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        elif bucket is not None:
            statuses = _BUCKET_STATUSES[bucket]
            placeholders = ", ".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        active = status in _ACTIVE_STATUSES if status is not None else bucket == "active"
        priority = "is_synthetic ASC, (severity = 'urgent') DESC," if active else ""
        params.append(capped)
        with self._db.read_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT id, kind, subject_id, fingerprint, severity, created_at,
                       payload_json, status, snooze_until, notified_at, is_synthetic
                FROM steward_insights
                {where_sql}
                ORDER BY {priority} created_at DESC, id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [_row_to_insight(r) for r in rows]

    def personal_labels(self) -> dict[str, str]:
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """SELECT subject_id, MAX(json_extract(payload_json, '$.subject_label_ko')) AS label
                   FROM steward_insights WHERE kind='personal_suggestion' GROUP BY subject_id"""
            ).fetchall()
        return {str(row["subject_id"]): str(row["label"]) for row in rows}

    def personal_choices(self, now: datetime) -> tuple[dict[str, int], dict[str, set[str]]]:
        """Counts for due or resumed subjects, plus item keys explicitly completed by the user."""
        followups: dict[str, int] = {}
        completed: dict[str, set[str]] = {}
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """SELECT subject_id, status, payload_json FROM steward_insights
                   WHERE kind='personal_suggestion' AND is_synthetic=0 AND (
                      (status='snoozed' AND snooze_until<=?) OR
                      (status='acted' AND json_extract(payload_json,'$.completed_by_user')=1) OR
                      (status IN ('new','queued','notified','seen') AND
                       json_extract(payload_json,'$.followup_count') IS NOT NULL))""",
                (to_utc_iso(now),),
            )
            for row in rows:
                payload = json.loads(row["payload_json"])
                sid = row["subject_id"]
                if row["status"] == "acted":
                    completed.setdefault(sid, set()).update(payload["item_keys"])
                else:
                    followups[sid] = payload["item_count" if row["status"] == "snoozed" else "followup_count"]
        return followups, completed

    def reconcile_personal(
        self, current: Mapping[str, tuple[str, InsightPayload]], *,
        topics: set[str] | None = None, drop_sources: set[str] | None = None,
        now: datetime | None = None, invalid_topics: set[str] | None = None,
    ) -> None:
        """Retire only automatic recommendations whose observed cohort is no longer current."""
        with self._db.write_transaction() as conn:
            if drop_sources:
                conn.executemany("DELETE FROM personal_cache_samples WHERE source=?", [(s,) for s in drop_sources])
            rows = conn.execute(
                """SELECT id, subject_id, fingerprint, status, snooze_until, payload_json,
                          json_extract(payload_json, '$.personal_topic') AS topic FROM steward_insights
                   WHERE kind='personal_suggestion' AND is_synthetic=0
                   AND status IN ('new','queued','notified','seen','snoozed')"""
            ).fetchall()
            expired: set[str] = set()
            for row in rows:
                if row["topic"] == "memory_pressure" and topics is None:
                    continue
                if topics is not None and row["topic"] not in topics:
                    continue
                source = "docker_build_cache" if ":build_cache:docker:" in row["subject_id"] else row["topic"]
                if invalid_topics and source in invalid_topics:
                    continue
                entry = current.get(str(row["subject_id"]))
                if row["status"] == "snoozed":
                    if row["topic"] == "app_remnants" and entry is None:
                        expired.add(str(row["id"]))
                        continue
                    if now is not None:
                        if row["snooze_until"] and parse_utc_iso(row["snooze_until"]) <= now:
                            expired.add(str(row["id"]))
                        continue
                if entry is not None and entry[0] == row["fingerprint"]:
                    payload_json = entry[1].model_dump_json()
                    if row["payload_json"] != payload_json:
                        conn.execute("UPDATE steward_insights SET payload_json=? WHERE id=?",
                                     (payload_json, row["id"]))
                elif entry is None or row["status"] != "snoozed":
                    expired.add(str(row["id"]))
            if expired:
                conn.executemany(
                    """UPDATE steward_insights SET status='dismissed', snooze_until=NULL,
                       fingerprint=fingerprint || ':retired:' || id,
                       payload_json = CASE
                           WHEN json_valid(payload_json)
                            AND json_extract(payload_json, '$.personal_topic') = 'app_remnants'
                           THEN json_set(payload_json, '$.dismiss_reason', 'reinstalled_or_restored')
                           ELSE payload_json
                       END
                       WHERE id=?""",
                    [(i,) for i in expired],
                )
                _scrub_undelivered_deliveries(conn, expired)

    def get_insight(self, insight_id: str) -> StewardInsightItem | None:
        with self._db.read_connection() as conn:
            row = conn.execute(
                """
                SELECT id, kind, subject_id, fingerprint, severity, created_at,
                       payload_json, status, snooze_until, notified_at, is_synthetic
                FROM steward_insights
                WHERE id = ?
                """,
                (insight_id,),
            ).fetchone()
        return _row_to_insight(row) if row is not None else None

    def apply_insight_action(
        self,
        insight_id: str,
        action: InsightActionKind,
        now_utc: datetime,
        *,
        snooze_hours: int = 24,
        interval_days: int | None = None,
        confirmed_snooze: StewardInsightItem | None = None,
    ) -> StewardInsightItem:
        with self._db.write_transaction() as conn:
            row = conn.execute(
                """
                SELECT id, kind, subject_id, fingerprint, severity, created_at,
                       payload_json, status, snooze_until, notified_at, is_synthetic
                FROM steward_insights
                WHERE id = ?
                """,
                (insight_id,),
            ).fetchone()
            if row is None:
                raise _not_found(f"Insight not found: {insight_id}", param="insight_id")

            kind = cast(InsightKind, str(row["kind"]))
            subject_id = str(row["subject_id"])
            try:
                payload = InsightPayload.model_validate_json(str(row["payload_json"] or "{}"))
            except Exception:
                payload = InsightPayload()

            synthetic = bool(row["is_synthetic"])
            # A partial approval can change the cohort without changing the insight ID.
            if action == "unsnooze" and (
                kind != "personal_suggestion" or synthetic or row["status"] != "snoozed"
                or _row_to_insight(row) != confirmed_snooze
            ):
                raise ToctouAnchorDriftError("보류한 알림이 바뀌었어요. 다시 확인해 주세요.")
            if row["status"] in ("dismissed", "acted") or (action == "snooze" and row["status"] == "snoozed"):
                return _row_to_insight(row)
            if synthetic and action in ("accept_routine", "mute_subject"):
                raise ValidationDahriError(
                    "데모 알림에서는 실제 알림 설정을 바꿀 수 없어요.",
                    param="action", details={"subcode": SUBCODE_INSIGHT_ACTION_INVALID},
                )
            ids_to_scrub: set[str] = {insight_id}

            if action in ("inspect", "unsnooze"):
                if action == "unsnooze" or kind != "personal_suggestion" or row["status"] != "snoozed":
                    conn.execute(
                        "UPDATE steward_insights SET status = 'seen', snooze_until = NULL WHERE id = ?",
                        (insight_id,),
                    )
            elif action == "snooze":
                snooze_until_iso = to_utc_iso(now_utc + timedelta(hours=snooze_hours))
                conn.execute(
                    "UPDATE steward_insights SET status = 'snoozed', snooze_until = ? WHERE id = ?",
                    (snooze_until_iso, insight_id),
                )
                if not synthetic and kind != "personal_suggestion":
                    _bump_subject_sensitivity(conn, subject_id)
            elif action == "complete" and kind == "personal_suggestion" and not synthetic:
                conn.execute(
                    """UPDATE steward_insights SET status='acted', snooze_until=NULL,
                       payload_json=? WHERE id=?""",
                    (payload.model_copy(update={"completed_by_user": True}).model_dump_json(), insight_id),
                )
            elif action == "dismiss":
                if kind == "personal_suggestion" and payload.personal_topic == "app_remnants":
                    conn.execute(
                        """UPDATE steward_insights SET status = 'dismissed', snooze_until = NULL,
                           payload_json = ? WHERE id = ?""",
                        (payload.model_copy(update={"dismiss_reason": "user_dismissed"}).model_dump_json(), insight_id),
                    )
                else:
                    conn.execute(
                        "UPDATE steward_insights SET status = 'dismissed', snooze_until = NULL WHERE id = ?",
                        (insight_id,),
                    )
                if kind == "routine_due" and payload.routine_id:
                    r_row = conn.execute(
                        "SELECT id, interval_days, next_due_at FROM steward_routines WHERE id = ?",
                        (payload.routine_id,),
                    ).fetchone()
                    if r_row is not None:
                        cur_due = parse_utc_iso(str(r_row["next_due_at"]))
                        base_dt = max(now_utc.astimezone(cur_due.tzinfo), cur_due)
                        next_due = to_utc_iso(base_dt + timedelta(days=int(r_row["interval_days"])))
                        conn.execute(
                            "UPDATE steward_routines SET next_due_at = ? WHERE id = ?",
                            (next_due, str(r_row["id"])),
                        )
                elif not synthetic:
                    _bump_subject_sensitivity(conn, subject_id)
            elif action == "decline_routine":
                conn.execute(
                    "UPDATE steward_insights SET status = 'dismissed', snooze_until = NULL WHERE id = ?",
                    (insight_id,),
                )
                if not synthetic:
                    _bump_subject_sensitivity(conn, subject_id)
            elif action == "mute_subject":
                conn.execute(
                    """
                    INSERT INTO steward_subject_prefs(subject_id, muted, sensitivity_multiplier)
                    VALUES (?, 1, 1.0)
                    ON CONFLICT(subject_id) DO UPDATE SET muted = 1
                    """,
                    (subject_id,),
                )
                _dismiss_muted_insights(conn, subject_id)
                conn.execute(
                    "UPDATE steward_insights SET status='dismissed', snooze_until=NULL WHERE id=?",
                    (insight_id,),
                )
            elif action == "accept_routine":
                if kind != "churn_cycle":
                    raise ValidationDahriError(
                        "accept_routine action is only valid for churn_cycle insights",
                        param="action",
                        details={"subcode": SUBCODE_INSIGHT_ACTION_INVALID},
                    )
                chosen_days = interval_days or payload.interval_days or 7
                if not (1 <= chosen_days <= 90):
                    raise ValidationDahriError(
                        "interval_days must be between 1 and 90",
                        param="interval_days",
                    )
                next_due_iso = to_utc_iso(now_utc + timedelta(days=chosen_days))
                recipe_id = payload.recipe_id
                existing_r = conn.execute(
                    """
                    SELECT id FROM steward_routines
                    WHERE subject_id = ? AND COALESCE(recipe_id, '') = COALESCE(?, '')
                    """,
                    (subject_id, recipe_id),
                ).fetchone()
                if existing_r is not None:
                    conn.execute(
                        """
                        UPDATE steward_routines
                        SET interval_days = ?, next_due_at = ?, enabled = 1,
                            created_from_insight_id = COALESCE(created_from_insight_id, ?)
                        WHERE id = ?
                        """,
                        (chosen_days, next_due_iso, insight_id, str(existing_r["id"])),
                    )
                else:
                    cnt = int(
                        conn.execute("SELECT COUNT(*) FROM steward_routines").fetchone()[0]
                    )
                    if cnt >= MAX_ROUTINES:
                        raise ValidationDahriError(
                            f"정리 루틴은 최대 {MAX_ROUTINES}개까지 등록할 수 있어요.",
                            param="routines",
                        )
                    conn.execute(
                        """
                        INSERT INTO steward_routines(
                            id, subject_id, recipe_id, interval_days, next_due_at,
                            created_from_insight_id, enabled
                        ) VALUES (?, ?, ?, ?, ?, ?, 1)
                        """,
                        (
                            new_routine_id(),
                            subject_id,
                            recipe_id,
                            chosen_days,
                            next_due_iso,
                            insight_id,
                        ),
                    )
                conn.execute(
                    "UPDATE steward_insights SET status = 'acted', snooze_until = NULL WHERE id = ?",
                    (insight_id,),
                )
            else:
                raise ValidationDahriError(
                    f"Unsupported insight action: {action!r}",
                    param="action",
                    details={"subcode": SUBCODE_INSIGHT_ACTION_INVALID},
                )

            _scrub_undelivered_deliveries(conn, ids_to_scrub)

            updated = conn.execute(
                """
                SELECT id, kind, subject_id, fingerprint, severity, created_at,
                       payload_json, status, snooze_until, notified_at, is_synthetic
                FROM steward_insights
                WHERE id = ?
                """,
                (insight_id,),
            ).fetchone()
            assert updated is not None
            return _row_to_insight(updated)

    def mark_insight_acted(self, insight_id: str, now_utc: datetime) -> bool:
        _ = now_utc
        with self._db.write_transaction() as conn:
            cur = conn.execute(
                "UPDATE steward_insights SET status = 'acted', snooze_until = NULL WHERE id = ?",
                (insight_id,),
            )
            _scrub_undelivered_deliveries(conn, {insight_id})
            return cur.rowcount > 0

    def mark_routine_insights_acted(
        self, routine_id: str, now_utc: datetime
    ) -> list[str]:
        _ = now_utc
        with self._db.write_transaction() as conn:
            return _resolve_routine_insights(conn, routine_id, "acted")

    def expire_snoozed_insights(self, now_utc: datetime) -> int:
        now_iso = to_utc_iso(now_utc)
        with self._db.write_transaction() as conn:
            cur = conn.execute(
                """
                UPDATE steward_insights
                SET status = 'seen', snooze_until = NULL
                WHERE status = 'snoozed' AND (kind != 'personal_suggestion' OR is_synthetic=1)
                  AND snooze_until IS NOT NULL
                  AND snooze_until <= ?
                """,
                (now_iso,),
            )
            return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0

    def refresh_active_growth(
        self, subject_id: str, payload: InsightPayload, severity: InsightSeverity, fingerprint: str,
    ) -> None:
        """Replace an unexplained comparison once, preserving the report and its delivery state."""
        def has_location(p: InsightPayload) -> bool:
            return (
                p.measurement_status == "complete"
                and p.growth_started_at is not None and p.growth_ended_at is not None
                and p.growth_started_at < p.growth_ended_at
                and (bool(p.growth_sources) or any((c.delta_bytes or 0) > 0 for c in p.top_children))
            )

        if not has_location(payload):
            return
        with self._db.write_transaction() as conn:
            row = conn.execute(
                """SELECT id, created_at, payload_json FROM steward_insights
                   WHERE subject_id=? AND kind='growth_spike' AND is_synthetic=0
                     AND status IN ('new','queued','notified','seen')
                   ORDER BY created_at DESC, id DESC LIMIT 1""",
                (subject_id,),
            ).fetchone()
            if row is None or not payload.growth_ended_at or payload.growth_ended_at <= row["created_at"]:
                return
            try:
                old = InsightPayload.model_validate_json(row["payload_json"])
            except ValueError:
                return
            if has_location(old):
                return
            new = payload.model_copy(update={"subject_label_ko": old.subject_label_ko})
            # A dismissal should suppress this new comparison even across a date/window boundary.
            # A conflicting fingerprint already belongs to another report; leave both untouched.
            conn.execute(
                """UPDATE OR IGNORE steward_insights SET payload_json=?, severity=?, fingerprint=?
                   WHERE id=?""",
                (new.model_dump_json(), severity, fingerprint, row["id"]),
            )

    def has_active_insight(
        self,
        kind: InsightKind,
        subject_id: str,
        is_synthetic: bool,
        *,
        severity: InsightSeverity | None = None,
    ) -> bool:
        params: list[Any] = [kind, subject_id, 1 if is_synthetic else 0]
        sev_clause = ""
        if severity is not None:
            sev_clause = "AND severity = ?"
            params.append(severity)
        with self._db.read_connection() as conn:
            row = conn.execute(
                f"""
                SELECT 1 FROM steward_insights
                WHERE kind = ?
                  AND subject_id = ?
                  AND is_synthetic = ?
                  AND (status IN ('new', 'queued', 'notified', 'seen')
                       OR (kind='personal_suggestion' AND status='snoozed'))
                  {sev_clause}
                LIMIT 1
                """,
                params,
            ).fetchone()
        return row is not None

    def has_recent_dismissed_churn(
        self,
        subject_id: str,
        since_utc: datetime,
        is_synthetic: bool,
    ) -> bool:
        since_iso = to_utc_iso(since_utc)
        with self._db.read_connection() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM steward_insights
                WHERE kind = 'churn_cycle'
                  AND status = 'dismissed'
                  AND subject_id = ?
                  AND is_synthetic = ?
                  AND created_at >= ?
                LIMIT 1
                """,
                (subject_id, 1 if is_synthetic else 0, since_iso),
            ).fetchone()
        return row is not None

    def list_queued_insights(
        self,
        *,
        is_synthetic: bool = False,
    ) -> list[StewardInsightItem]:
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, kind, subject_id, fingerprint, severity, created_at,
                       payload_json, status, snooze_until, notified_at, is_synthetic
                FROM steward_insights
                WHERE status = 'queued'
                  AND is_synthetic = ?
                ORDER BY created_at ASC, id ASC
                """,
                (1 if is_synthetic else 0,),
            ).fetchall()
        return [_row_to_insight(r) for r in rows]

    def count_unread_insights(self) -> int:
        with self._db.read_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM steward_insights "
                "WHERE status IN ('new', 'queued', 'notified') AND is_synthetic = 0"
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def count_active_app_remnants(self) -> int:
        with self._db.read_connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM steward_insights
                WHERE is_synthetic = 0
                  AND json_valid(payload_json)
                  AND json_extract(payload_json, '$.personal_topic') = 'app_remnants'
                  AND status IN ('new', 'queued', 'notified', 'seen')
                """
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def has_synthetic_data(self) -> bool:
        with self._db.read_connection() as conn:
            for sql in (
                "SELECT 1 FROM storage_samples WHERE method = 'synthetic' LIMIT 1",
                "SELECT 1 FROM steward_insights WHERE is_synthetic = 1 LIMIT 1",
                "SELECT 1 FROM steward_notification_deliveries WHERE is_synthetic = 1 LIMIT 1",
            ):
                if conn.execute(sql).fetchone() is not None:
                    return True
        return False

    # --- Deliveries & Budget ---

    def create_pending_delivery(
        self,
        category: NotificationCategory,
        insight_ids: Sequence[str],
        is_synthetic: bool,
        now_utc: datetime,
        *,
        delivery_id: str | None = None,
    ) -> str:
        did = delivery_id or new_delivery_id(category, now_utc)
        created_iso = to_utc_iso(now_utc)
        unique_ids = list(dict.fromkeys(str(iid) for iid in insight_ids))
        with self._db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO steward_notification_deliveries(
                    id, category, insight_ids_json, is_synthetic, created_at, delivered_at
                ) VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (
                    did,
                    category,
                    json.dumps(unique_ids, ensure_ascii=False),
                    1 if is_synthetic else 0,
                    created_iso,
                ),
            )
        return did

    def list_pending_deliveries(
        self, *, local_midnight: datetime | None = None, daily_cap: int | None = None,
        config: StewardConfig | None = None,
    ) -> list[PendingNotificationItem]:
        """Strictly read-only query of pending notification deliveries."""
        with self._db.read_connection() as conn:
            delivery_rows = conn.execute(
                """
                SELECT id, category, insight_ids_json, is_synthetic, created_at
                FROM steward_notification_deliveries
                WHERE delivered_at IS NULL
                ORDER BY created_at ASC, id ASC
                """
            ).fetchall()
            if not delivery_rows:
                return []

            remaining = daily_cap
            if daily_cap is not None and local_midnight is not None:
                sent_today = conn.execute(
                    """SELECT count(*) FROM steward_notification_deliveries
                       WHERE is_synthetic = 0 AND delivered_at >= ?""",
                    (to_utc_iso(local_midnight),),
                ).fetchone()[0]
                remaining = max(0, daily_cap - sent_today)

            all_ids: list[str] = []
            parsed_ids_by_delivery: dict[str, list[str]] = {}
            for drow in delivery_rows:
                did = str(drow["id"])
                try:
                    raw_ids = json.loads(str(drow["insight_ids_json"] or "[]"))
                except Exception:
                    raw_ids = []
                ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) else []
                parsed_ids_by_delivery[did] = ids
                all_ids.extend(ids)

            insights_by_id: dict[str, StewardInsightItem] = {}
            if all_ids:
                unique_ids = list(dict.fromkeys(all_ids))
                placeholders = ", ".join("?" for _ in unique_ids)
                irows = conn.execute(
                    f"""
                    SELECT id, kind, subject_id, fingerprint, severity, created_at,
                           payload_json, status, snooze_until, notified_at, is_synthetic
                    FROM steward_insights
                    WHERE id IN ({placeholders})
                    """,
                    unique_ids,
                ).fetchall()
                for irow in irows:
                    item = _row_to_insight(irow)
                    if config and not config.allows_banner(item.kind, item.payload.personal_topic):
                        continue
                    if not product_scope.paused_topic(item.payload.personal_topic):
                        insights_by_id[item.id] = item

        items: list[PendingNotificationItem] = []
        for drow in delivery_rows:
            did = str(drow["id"])
            category = cast(NotificationCategory, str(drow["category"]))
            is_syn = bool(drow["is_synthetic"])
            created_at = str(drow["created_at"])
            ids = [
                iid for iid in parsed_ids_by_delivery.get(did, [])
                if iid in insights_by_id and insights_by_id[iid].status in ("new", "queued")
            ]
            if not ids:
                continue
            # A Mac may wake after quiet hours started or after the local date changed.
            # Reservations made at enqueue time must also respect the budget at delivery.
            exempt = is_syn or any(insights_by_id[iid].severity == "urgent" for iid in ids)
            if remaining is not None and not exempt:
                if remaining == 0:
                    continue
                remaining -= 1

            if category == "DIGEST":
                title_ko, body_ko = render_digest_copy(max(1, len(ids)))
                items.append(
                    PendingNotificationItem(
                        id=did,
                        insight_id=None,
                        category=category,
                        title_ko=title_ko,
                        body_ko=body_ko,
                        subject_id=None,
                        deep_link_path="/insights",
                        interval_days=None,
                        is_synthetic=is_syn,
                        created_at=created_at,
                    )
                )
            else:
                first_id = ids[0] if ids else None
                insight = insights_by_id.get(first_id) if first_id else None
                if insight is None:
                    continue
                items.append(
                    PendingNotificationItem(
                        id=did,
                        insight_id=insight.id,
                        category=category,
                        title_ko=insight.title_ko,
                        body_ko=insight.body_ko,
                        subject_id=insight.subject_id,
                        deep_link_path=f"/insights?id={insight.id}",
                        interval_days=insight.recommended_interval_days,
                        is_synthetic=is_syn,
                        created_at=created_at,
                    )
                )
        return items

    def withdraw_disabled_banners(self, config: StewardConfig) -> None:
        """Free pending budget slots without changing inbox items or delivered history."""
        with self._db.write_transaction() as conn:
            rows = conn.execute(
                """SELECT i.id, i.kind, json_extract(i.payload_json, '$.personal_topic') AS topic
                   FROM steward_notification_deliveries d, json_each(d.insight_ids_json) link
                   JOIN steward_insights i ON i.id = link.value
                   WHERE d.delivered_at IS NULL"""
            )
            disabled = {r["id"] for r in rows if not config.allows_banner(r["kind"], r["topic"])}
            _scrub_undelivered_deliveries(conn, disabled)
            if "cache" not in config.mac_notification_topics:
                conn.execute(
                    "DELETE FROM steward_notification_deliveries WHERE delivered_at IS NULL AND id GLOB 'cache-*'"
                )

    def list_undelivered_insight_ids(self) -> set[str]:
        result: set[str] = set()
        with self._db.read_connection() as conn:
            rows = conn.execute(
                "SELECT insight_ids_json FROM steward_notification_deliveries WHERE delivered_at IS NULL"
            ).fetchall()
        for row in rows:
            try:
                ids = json.loads(str(row["insight_ids_json"] or "[]"))
            except Exception:
                continue
            if isinstance(ids, list):
                for iid in ids:
                    result.add(str(iid))
        return result

    def mark_delivery_delivered(
        self,
        delivery_id: str,
        now_utc: datetime,
    ) -> NotificationDeliveredResponse:
        now_iso = to_utc_iso(now_utc)
        with self._db.write_transaction() as conn:
            row = conn.execute(
                """
                SELECT id, insight_ids_json, delivered_at
                FROM steward_notification_deliveries
                WHERE id = ?
                """,
                (delivery_id,),
            ).fetchone()
            if row is None:
                raise _not_found(
                    f"Notification delivery not found: {delivery_id}",
                    param="notification_id",
                )
            if row["delivered_at"] is not None:
                return NotificationDeliveredResponse(
                    notification_id=delivery_id,
                    status="already_delivered",
                    marked_insight_ids=[],
                    delivered_at=str(row["delivered_at"]),
                )

            conn.execute(
                "UPDATE steward_notification_deliveries SET delivered_at = ? WHERE id = ?",
                (now_iso, delivery_id),
            )
            try:
                raw_ids = json.loads(str(row["insight_ids_json"] or "[]"))
            except Exception:
                raw_ids = []
            marked: list[str] = []
            if isinstance(raw_ids, list):
                for raw_id in raw_ids:
                    iid = str(raw_id)
                    cur = conn.execute(
                        """
                        UPDATE steward_insights
                        SET status = 'notified', notified_at = ?
                        WHERE id = ? AND status IN ('new', 'queued')
                        """,
                        (now_iso, iid),
                    )
                    if cur.rowcount > 0:
                        marked.append(iid)
            return NotificationDeliveredResponse(
                notification_id=delivery_id,
                status="delivered",
                marked_insight_ids=marked,
                delivered_at=now_iso,
            )

    def count_deliveries_for_local_day(
        self,
        local_midnight_utc: datetime,
        *,
        is_synthetic: bool = False,
    ) -> int:
        midnight_iso = to_utc_iso(local_midnight_utc)
        with self._db.read_connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM steward_notification_deliveries
                WHERE is_synthetic = ?
                  AND (
                    delivered_at >= ?
                    OR (delivered_at IS NULL AND created_at >= ?)
                  )
                """,
                (1 if is_synthetic else 0, midnight_iso, midnight_iso),
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def last_delivered_at_for(
        self,
        subject_id: str,
        kind: InsightKind,
        *,
        is_synthetic: bool = False,
    ) -> str | None:
        syn_flag = 1 if is_synthetic else 0
        with self._db.read_connection() as conn:
            row = conn.execute(
                """
                SELECT MAX(d.delivered_at) AS last_dt
                FROM steward_notification_deliveries AS d
                JOIN json_each(d.insight_ids_json) AS j
                JOIN steward_insights AS i ON i.id = j.value
                WHERE d.delivered_at IS NOT NULL
                  AND d.is_synthetic = ?
                  AND i.is_synthetic = ?
                  AND i.subject_id = ?
                  AND i.kind = ?
                """,
                (syn_flag, syn_flag, subject_id, kind),
            ).fetchone()
        if row is None or row["last_dt"] is None:
            return None
        return str(row["last_dt"])

    def coalesce_stale_deliveries(
        self,
        cutoff_utc: datetime,
        now_utc: datetime,
    ) -> int:
        cutoff_iso = to_utc_iso(cutoff_utc)
        now_iso = to_utc_iso(now_utc)
        total_coalesced = 0
        with self._db.write_transaction() as conn:
            for syn_flag in (0, 1):
                rows = conn.execute(
                    """
                    SELECT id, insight_ids_json
                    FROM steward_notification_deliveries
                    WHERE delivered_at IS NULL
                      AND created_at < ?
                      AND is_synthetic = ?
                    ORDER BY created_at ASC, id ASC
                    """,
                    (cutoff_iso, syn_flag),
                ).fetchall()
                if len(rows) < 2:
                    continue
                merged_ids: list[str] = []
                stale_ids: list[str] = []
                for r in rows:
                    stale_ids.append(str(r["id"]))
                    try:
                        raw = json.loads(str(r["insight_ids_json"] or "[]"))
                    except Exception:
                        raw = []
                    if isinstance(raw, list):
                        for iid in raw:
                            s_iid = str(iid)
                            if s_iid not in merged_ids:
                                merged_ids.append(s_iid)
                placeholders = ", ".join("?" for _ in stale_ids)
                conn.execute(
                    f"DELETE FROM steward_notification_deliveries WHERE id IN ({placeholders})",
                    stale_ids,
                )
                if merged_ids:
                    did = new_delivery_id("DIGEST", now_utc)
                    conn.execute(
                        """
                        INSERT INTO steward_notification_deliveries(
                            id, category, insight_ids_json, is_synthetic, created_at, delivered_at
                        ) VALUES (?, 'DIGEST', ?, ?, ?, NULL)
                        """,
                        (
                            did,
                            json.dumps(merged_ids, ensure_ascii=False),
                            syn_flag,
                            now_iso,
                        ),
                    )
                total_coalesced += len(stale_ids)
        return total_coalesced

    # --- Routines, Runs, Prefs & Cleanup ---

    def list_routines(self) -> list[StewardRoutineItem]:
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, subject_id, recipe_id, interval_days, next_due_at,
                       created_from_insight_id, enabled, last_run_at, last_result_json
                FROM steward_routines
                ORDER BY enabled DESC, next_due_at ASC, id ASC
                """
            ).fetchall()
        return [_row_to_routine(r) for r in rows]

    def get_routine(self, routine_id: str) -> StewardRoutineItem | None:
        with self._db.read_connection() as conn:
            row = conn.execute(
                """
                SELECT id, subject_id, recipe_id, interval_days, next_due_at,
                       created_from_insight_id, enabled, last_run_at, last_result_json
                FROM steward_routines
                WHERE id = ?
                """,
                (routine_id,),
            ).fetchone()
        return _row_to_routine(row) if row is not None else None

    def upsert_routine(
        self,
        *,
        subject_id: str,
        recipe_id: CleanupRecipeId | None,
        interval_days: int,
        next_due_at: datetime,
        created_from_insight_id: str | None = None,
        enabled: bool = True,
        routine_id: str | None = None,
    ) -> StewardRoutineItem:
        if not (1 <= interval_days <= 90):
            raise ValidationDahriError(
                "interval_days must be between 1 and 90",
                param="interval_days",
            )
        next_due_iso = to_utc_iso(next_due_at)
        with self._db.write_transaction() as conn:
            existing = conn.execute(
                """
                SELECT id FROM steward_routines
                WHERE subject_id = ? AND COALESCE(recipe_id, '') = COALESCE(?, '')
                """,
                (subject_id, recipe_id),
            ).fetchone()
            if existing is not None:
                target_id = str(existing["id"])
                conn.execute(
                    """
                    UPDATE steward_routines
                    SET interval_days = ?,
                        next_due_at = ?,
                        enabled = ?,
                        created_from_insight_id = COALESCE(created_from_insight_id, ?)
                    WHERE id = ?
                    """,
                    (
                        interval_days,
                        next_due_iso,
                        1 if enabled else 0,
                        created_from_insight_id,
                        target_id,
                    ),
                )
            else:
                cnt = int(conn.execute("SELECT COUNT(*) FROM steward_routines").fetchone()[0])
                if cnt >= MAX_ROUTINES:
                    raise ValidationDahriError(
                        f"정리 루틴은 최대 {MAX_ROUTINES}개까지 등록할 수 있어요.",
                        param="routines",
                    )
                target_id = routine_id or new_routine_id()
                conn.execute(
                    """
                    INSERT INTO steward_routines(
                        id, subject_id, recipe_id, interval_days, next_due_at,
                        created_from_insight_id, enabled
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        target_id,
                        subject_id,
                        recipe_id,
                        interval_days,
                        next_due_iso,
                        created_from_insight_id,
                        1 if enabled else 0,
                    ),
                )
            row = conn.execute(
                """
                SELECT id, subject_id, recipe_id, interval_days, next_due_at,
                       created_from_insight_id, enabled, last_run_at, last_result_json
                FROM steward_routines
                WHERE id = ?
                """,
                (target_id,),
            ).fetchone()
            assert row is not None
            return _row_to_routine(row)

    def patch_routine(
        self,
        routine_id: str,
        *,
        interval_days: int | None = None,
        enabled: bool | None = None,
        recipe_id: CleanupRecipeId | None = None,
        recipe_id_set: bool = False,
        next_due_at: datetime | None = None,
    ) -> StewardRoutineItem:
        if interval_days is not None and not (1 <= interval_days <= 90):
            raise ValidationDahriError(
                "interval_days must be between 1 and 90",
                param="interval_days",
            )
        try:
            with self._db.write_transaction() as conn:
                existing = conn.execute(
                    "SELECT id FROM steward_routines WHERE id = ?",
                    (routine_id,),
                ).fetchone()
                if existing is None:
                    raise _not_found(f"Routine not found: {routine_id}", param="routine_id")

                updates: list[str] = []
                params: list[Any] = []
                if interval_days is not None:
                    updates.append("interval_days = ?")
                    params.append(interval_days)
                if enabled is not None:
                    updates.append("enabled = ?")
                    params.append(1 if enabled else 0)
                if recipe_id_set or recipe_id is not None:
                    updates.append("recipe_id = ?")
                    params.append(recipe_id)
                if next_due_at is not None:
                    updates.append("next_due_at = ?")
                    params.append(to_utc_iso(next_due_at))

                if updates:
                    params.append(routine_id)
                    conn.execute(
                        f"UPDATE steward_routines SET {', '.join(updates)} WHERE id = ?",
                        params,
                    )

                if enabled is False or next_due_at is not None:
                    _resolve_routine_insights(conn, routine_id, "dismissed")

                row = conn.execute(
                    """
                    SELECT id, subject_id, recipe_id, interval_days, next_due_at,
                           created_from_insight_id, enabled, last_run_at, last_result_json
                    FROM steward_routines
                    WHERE id = ?
                    """,
                    (routine_id,),
                ).fetchone()
                assert row is not None
                return _row_to_routine(row)
        except sqlite3.IntegrityError as exc:
            raise ValidationDahriError(
                "같은 대상과 정리 명령 조합의 루틴이 이미 있어요.",
                param="recipe_id",
            ) from exc

    def mark_routine_run(
        self,
        routine_id: str,
        *,
        last_run_at: datetime,
        next_due_at: datetime,
        last_result_json: str | dict[str, Any] | None,
    ) -> StewardRoutineItem | None:
        result_str: str | None
        if isinstance(last_result_json, dict):
            result_str = json.dumps(last_result_json, ensure_ascii=False)
        else:
            result_str = last_result_json
        with self._db.write_transaction() as conn:
            cur = conn.execute(
                """
                UPDATE steward_routines
                SET last_run_at = ?, next_due_at = ?, last_result_json = ?
                WHERE id = ?
                """,
                (to_utc_iso(last_run_at), to_utc_iso(next_due_at), result_str, routine_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                """
                SELECT id, subject_id, recipe_id, interval_days, next_due_at,
                       created_from_insight_id, enabled, last_run_at, last_result_json
                FROM steward_routines
                WHERE id = ?
                """,
                (routine_id,),
            ).fetchone()
            return _row_to_routine(row) if row is not None else None

    def advance_routine_due(
        self,
        routine_id: str,
        *,
        next_due_at: datetime,
    ) -> StewardRoutineItem | None:
        """Advance `next_due_at` without modifying `last_run_at` (used on `routine_due` dismiss)."""
        with self._db.write_transaction() as conn:
            cur = conn.execute(
                "UPDATE steward_routines SET next_due_at = ? WHERE id = ?",
                (to_utc_iso(next_due_at), routine_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                """
                SELECT id, subject_id, recipe_id, interval_days, next_due_at,
                       created_from_insight_id, enabled, last_run_at, last_result_json
                FROM steward_routines
                WHERE id = ?
                """,
                (routine_id,),
            ).fetchone()
            return _row_to_routine(row) if row is not None else None

    def delete_routine(self, routine_id: str) -> list[str]:
        """Delete routine and cascade-dismiss its active reminders."""
        with self._db.write_transaction() as conn:
            cur = conn.execute("DELETE FROM steward_routines WHERE id = ?", (routine_id,))
            if cur.rowcount == 0:
                raise _not_found(f"Routine not found: {routine_id}", param="routine_id")
            return _resolve_routine_insights(conn, routine_id, "dismissed")

    def record_cleanup_run(self, run: CleanupRunRecord) -> CleanupRunRecord:
        started_iso = _normalize_ts_str(run.started_at)
        finished_iso = _normalize_ts_str(run.finished_at) if run.finished_at else None
        with self._db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO steward_cleanup_runs(
                    id, recipe_id, routine_id, preview_hash, batch_id,
                    started_at, finished_at, exit_code, bytes_before,
                    bytes_after, output_tail_redacted, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.id,
                    run.recipe_id,
                    run.routine_id,
                    run.preview_hash,
                    run.batch_id,
                    started_iso,
                    finished_iso,
                    run.exit_code,
                    run.bytes_before,
                    run.bytes_after,
                    run.output_tail_redacted,
                    run.status,
                ),
            )
        return run.model_copy(update={"started_at": started_iso, "finished_at": finished_iso})

    def get_cleanup_run(self, run_id: str) -> CleanupRunRecord | None:
        with self._db.read_connection() as conn:
            row = conn.execute("SELECT * FROM steward_cleanup_runs WHERE id = ?", (run_id,)).fetchone()
        return _row_to_cleanup_run(row) if row is not None else None

    def list_cleanup_runs(self, limit: int = 50) -> list[CleanupRunRecord]:
        clamped = max(1, min(int(limit), 200))
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, recipe_id, routine_id, preview_hash, batch_id,
                       started_at, finished_at, exit_code, bytes_before,
                       bytes_after, output_tail_redacted, status
                FROM steward_cleanup_runs
                ORDER BY started_at DESC, id DESC
                LIMIT ?
                """,
                (clamped,),
            ).fetchall()
        return [_row_to_cleanup_run(r) for r in rows]

    def update_cleanup_run(
        self,
        run_id: str,
        *,
        cache_remainder: CacheRemainder | None = None,
        **fields: Any,
    ) -> CleanupRunRecord | None:
        updates: list[str] = []
        params: list[Any] = []
        for col, val in fields.items():
            if col not in _CLEANUP_RUN_UPDATABLE_COLS:
                continue
            if col == "finished_at" and isinstance(val, datetime):
                val = to_utc_iso(val)
            elif col == "finished_at" and isinstance(val, str):
                val = _normalize_ts_str(val)
            updates.append(f"{col} = ?")
            params.append(val)
        if not updates:
            return None
        params.append(run_id)
        with self._db.write_transaction() as conn:
            cur = conn.execute(
                f"UPDATE steward_cleanup_runs SET {', '.join(updates)} WHERE id = ?",
                params,
            )
            if cur.rowcount == 0:
                return None
            if cache_remainder is not None and fields.get("status") == "succeeded":
                # Keep the source review usable even when optional follow-up capture fails.
                # Don't overwrite a newer observation that arrived during the move.
                conn.execute(
                    """UPDATE steward_insights SET payload_json=json_set(payload_json,
                           '$.item_keys', json(?), '$.item_count', ?, '$.current_bytes', ?)
                       WHERE id=? AND kind='personal_suggestion' AND is_synthetic=0
                         AND status IN ('new','queued','notified','seen')
                         AND json_extract(payload_json,'$.personal_topic')='build_cache'
                         AND json_extract(payload_json,'$.item_keys')=json(?)""",
                    (json.dumps(cache_remainder.item_keys), len(cache_remainder.item_keys),
                     cache_remainder.current_bytes, cache_remainder.insight_id,
                     json.dumps(cache_remainder.original_keys)),
                )
            row = conn.execute(
                """
                SELECT id, recipe_id, routine_id, preview_hash, batch_id,
                       started_at, finished_at, exit_code, bytes_before,
                       bytes_after, output_tail_redacted, status
                FROM steward_cleanup_runs
                WHERE id = ?
                """,
                (run_id,),
            ).fetchone()
            return _row_to_cleanup_run(row) if row is not None else None

    def reconcile_stale_cleanup_runs(self, now_utc: datetime) -> int:
        now_iso = to_utc_iso(now_utc)
        with self._db.write_transaction() as conn:
            cur = conn.execute(
                """
                UPDATE steward_cleanup_runs
                SET status = 'failed',
                    finished_at = ?,
                    output_tail_redacted = CASE
                        WHEN output_tail_redacted = '' THEN 'daemon_restarted_during_run'
                        ELSE output_tail_redacted || char(10) || 'daemon_restarted_during_run'
                    END
                WHERE status = 'running'
                """,
                (now_iso,),
            )
            return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0

    def get_subject_pref(self, subject_id: str) -> SubjectPref:
        with self._db.read_connection() as conn:
            row = conn.execute(
                "SELECT subject_id, muted, sensitivity_multiplier FROM steward_subject_prefs WHERE subject_id = ?",
                (subject_id,),
            ).fetchone()
        if row is None:
            return SubjectPref(subject_id=subject_id, muted=False, sensitivity_multiplier=1.0)
        return SubjectPref(
            subject_id=str(row["subject_id"]),
            muted=bool(row["muted"]),
            sensitivity_multiplier=float(row["sensitivity_multiplier"]),
        )

    def list_subject_prefs(self) -> dict[str, SubjectPref]:
        with self._db.read_connection() as conn:
            rows = conn.execute(
                "SELECT subject_id, muted, sensitivity_multiplier FROM steward_subject_prefs"
            ).fetchall()
        return {
            str(r["subject_id"]): SubjectPref(
                subject_id=str(r["subject_id"]),
                muted=bool(r["muted"]),
                sensitivity_multiplier=float(r["sensitivity_multiplier"]),
            )
            for r in rows
        }

    def set_subject_pref(
        self,
        subject_id: str,
        *,
        muted: bool | None = None,
        sensitivity_multiplier: float | None = None,
    ) -> SubjectPref:
        with self._db.write_transaction() as conn:
            row = conn.execute(
                "SELECT muted, sensitivity_multiplier FROM steward_subject_prefs WHERE subject_id = ?",
                (subject_id,),
            ).fetchone()
            cur_muted = bool(row["muted"]) if row is not None else False
            cur_mult = float(row["sensitivity_multiplier"]) if row is not None else 1.0
            next_muted = cur_muted if muted is None else bool(muted)
            next_mult = (
                cur_mult
                if sensitivity_multiplier is None
                else max(0.5, min(4.0, float(sensitivity_multiplier)))
            )
            conn.execute(
                """
                INSERT INTO steward_subject_prefs(subject_id, muted, sensitivity_multiplier)
                VALUES (?, ?, ?)
                ON CONFLICT(subject_id) DO UPDATE SET
                    muted = excluded.muted,
                    sensitivity_multiplier = excluded.sensitivity_multiplier
                """,
                (subject_id, 1 if next_muted else 0, next_mult),
            )
            if muted:
                _dismiss_muted_insights(conn, subject_id)
            return SubjectPref(
                subject_id=subject_id,
                muted=next_muted,
                sensitivity_multiplier=next_mult,
            )

    def clear_synthetic_data(self) -> int:
        deleted = 0
        with self._db.write_transaction() as conn:
            for sql in (
                "DELETE FROM storage_samples WHERE method = 'synthetic'",
                "DELETE FROM steward_insights WHERE is_synthetic = 1",
                "DELETE FROM steward_notification_deliveries WHERE is_synthetic = 1",
            ):
                cur = conn.execute(sql)
                if cur.rowcount and cur.rowcount > 0:
                    deleted += cur.rowcount
        return deleted


def _check_protocol_conformance(store: SqliteStewardStore) -> StewardStore:
    return store


__all__ = ["MAX_ROUTINES", "SqliteStewardStore"]
