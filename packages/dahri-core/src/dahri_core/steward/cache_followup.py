"""Follow a verified cache move using only complete, scheduled project observations."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import ValidationDahriError
from dahri_core.maintenance.path_validator import canonicalize_firmlink_lexical
from dahri_core.maintenance.plans import AUDIT_SIZE_SQL
from dahri_core.onboarding.sample_seed import SAMPLE_PROMPT_HASH
from dahri_core.schemas import CleanupRunRecord, InsightPayload
from dahri_core.steward.contracts import parse_utc_iso, to_utc_iso
from dahri_core.steward.store import _scrub_undelivered_deliveries

if TYPE_CHECKING:
    from dahri_core.steward.personal_caches import CacheObserver, Record

WINDOW = timedelta(days=7)
PAUSE = timedelta(days=30)
CHURN_WINDOW = timedelta(days=30)
EVENT_TTL = timedelta(days=90)
FAST_REGROW_HOURS = 48.0


class CacheFollowup(BaseModel):
    key: str
    label: str
    before_bytes: int
    current_bytes: int
    cleaned_at: str
    measured_at: str
    deadline: str
    regenerated_at: str | None
    paused_until: str | None
    can_pause: bool
    regrowth_count_30d: int | None = Field(default=None, ge=0)
    churn_score: float = Field(default=0.0, ge=0.0, le=1.0)


@dataclass(frozen=True)
class CapturedCache:
    path: Path
    inode: int
    target: str
    item: str
    size: int


def capture(observer: CacheObserver, config: DahriConfig, paths: Sequence[str],
            now: datetime) -> list[CapturedCache]:
    """Do not probe arbitrary request paths or initiate a new filesystem scan."""
    roots = observer._roots(config)
    result = []
    for row in observer.latest_build(roots, config, now):
        path = roots[row["root"]] / row["rel"]
        if str(path) not in paths or not row.get("target") or row["size"] <= 0:
            continue
        try:
            if (observer.target(path, roots, config) == row["target"]
                    and observer.matches_item(path, row)):
                result.append(CapturedCache(path, path.lstat().st_ino, row["target"],
                                            row["key"], row["size"]))
        except OSError:
            continue
    return result


# Both the ledger and the batch can change after a move (Undo). Never treat a
# restored directory as a recreated cache, including while an undo is in flight.
_VERIFIED = """
    FROM steward_cleanup_runs r
    JOIN action_batches b ON b.batch_id=r.batch_id
    JOIN undo_ledger u ON u.batch_id=b.batch_id
    WHERE r.recipe_id='path_quarantine' AND r.status='succeeded' AND r.finished_at IS NOT NULL
      AND b.status='VERIFIED' AND b.approved_by='user'
      AND u.op_kind='quarantine_move' AND u.entry_kind='directory' AND u.state='VERIFIED'
"""
_TRACKED = """
    SELECT c.*, v.pre_path, v.finished_at, v.pre_inode FROM cache_followups c
    JOIN (SELECT r.id, r.finished_at, b.prompt_hash, u.entry_id, u.pre_path, u.pre_inode
""" + _VERIFIED + """) v ON v.id=c.run_id AND v.entry_id=c.entry_id
"""


def _remove_item(conn: sqlite3.Connection, item: str, size: int) -> None:
    """Keep the other items available, including in an already-open review."""
    ids: set[str] = set()
    rows = conn.execute(
        """SELECT id,payload_json FROM steward_insights WHERE is_synthetic=0 AND kind='personal_suggestion'
           AND status IN ('new','queued','notified','seen')
           AND json_extract(payload_json,'$.personal_topic')='build_cache'
           AND EXISTS (SELECT 1 FROM json_each(payload_json,'$.item_keys') WHERE value=?)""",
        (item,),
    ).fetchall()
    for row in rows:
        payload = InsightPayload.model_validate_json(row["payload_json"])
        remaining = [k for k in payload.item_keys if k != item]
        if not remaining:
            ids.add(row["id"])
            continue
        total = payload.current_bytes
        updated = payload.model_copy(update={
            "item_keys": remaining, "item_count": len(remaining),
            "current_bytes": total - size if total is not None and total >= size else None,
        })
        conn.execute("UPDATE steward_insights SET payload_json=? WHERE id=?",
                     (updated.model_dump_json(), row["id"]))
    conn.executemany(
        """UPDATE steward_insights SET status='dismissed',
           fingerprint=fingerprint || ':retired:' || id WHERE id=?""", [(i,) for i in ids],
    )
    _scrub_undelivered_deliveries(conn, ids)


def record(observer: CacheObserver, config: DahriConfig, run: CleanupRunRecord,
           before: Sequence[CapturedCache]) -> None:
    if not config.steward.enabled or run.status != "succeeded" or not run.batch_id:
        return
    roots = observer._roots(config)
    with observer.db.write_transaction() as conn:
        for cache in before:
            try:
                if observer.target(cache.path, roots, config) != cache.target:
                    continue
                cache.path.lstat()
                continue  # A directory already present here has no proven decrease.
            except FileNotFoundError:
                pass
            except OSError:
                continue
            entry = conn.execute(
                "SELECT u.entry_id, r.finished_at " + _VERIFIED +
                " AND r.id=? AND r.batch_id=? AND u.pre_path=? AND u.pre_inode=?",
                (run.id, run.batch_id, str(cache.path), cache.inode),
            ).fetchone()
            if entry:
                conn.execute(
                    """INSERT INTO cache_followups
                       (run_id,entry_id,target_key,before_bytes,measured_at) VALUES (?,?,?,?,?)
                       ON CONFLICT(target_key) DO UPDATE SET run_id=excluded.run_id,
                       entry_id=excluded.entry_id, before_bytes=excluded.before_bytes,
                       current_bytes=0, measured_at=excluded.measured_at, regenerated_at=NULL
                       WHERE excluded.measured_at > cache_followups.measured_at""",
                    (run.id, entry["entry_id"], cache.target, cache.size, entry["finished_at"]),
                )
                _remove_item(conn, cache.item, cache.size)


def _event_id(run_id: str, entry_id: str, finished_at: str) -> str:
    return hashlib.sha256(f"{run_id}:{entry_id}:{finished_at}".encode()).hexdigest()[:24]


@dataclass(frozen=True)
class CacheEffect:
    moved_at: datetime
    before_bytes: int
    observed_at: datetime
    observed_bytes: int
    regrown: bool


def latest_effects(
    db: Database, now: datetime, targets: Mapping[Path, str]
) -> dict[Path, CacheEffect]:
    """Read the first verified return or a later measurement of the last move per live path."""
    if not targets:
        return {}
    # A newer move may have succeeded without recording its optional follow-up.
    # Never fall back to an older move, even if it still has a matching event.
    with db.read_connection() as conn:
        rows = conn.execute(
            f"""WITH tracked AS ({_TRACKED}
                WHERE c.target_key IN ({','.join('?' for _ in targets)}) AND v.prompt_hash <> ?)
                SELECT t.*, e.id AS event_id, e.before_bytes AS event_before, e.regrown_bytes
                FROM tracked t
                LEFT JOIN cache_followup_events e
                  ON e.target_key=t.target_key AND e.detected_at=t.regenerated_at
                WHERE NOT EXISTS (
                    SELECT 1 FROM steward_cleanup_runs r JOIN undo_ledger u ON u.batch_id=r.batch_id
                    WHERE u.pre_path=t.pre_path AND u.op_kind='quarantine_move'
                      AND r.recipe_id='path_quarantine' AND r.status='succeeded'
                      AND r.finished_at>=t.finished_at AND u.entry_id<>t.entry_id
                )""",
            (*targets.values(), SAMPLE_PROMPT_HASH),
        ).fetchall()

    effects: dict[Path, CacheEffect] = {}
    for row in rows:
        path = Path(row["pre_path"])
        before = row["before_bytes"]
        if targets.get(path) != row["target_key"] or before <= 0:
            continue
        try:
            moved = parse_utc_iso(row["finished_at"])
            measured = parse_utc_iso(row["measured_at"])
            stamp = row["regenerated_at"]
            returned = parse_utc_iso(stamp) if stamp is not None else None
        except ValueError:
            continue
        if not now - CHURN_WINDOW <= moved < measured <= now:
            continue
        if returned is not None:
            if (
                row["event_id"] != _event_id(row["run_id"], row["entry_id"], row["finished_at"])
                or row["event_before"] != before
                or not moved < returned <= min(measured, moved + WINDOW)
                or row["regrown_bytes"] * 10 < before * 9
                or (returned == measured and row["current_bytes"] != row["regrown_bytes"])
            ):
                continue
            effects[path] = CacheEffect(moved, before, returned, row["regrown_bytes"], True)
        elif measured > moved + WINDOW or row["current_bytes"] * 10 < before * 9:
            effects[path] = CacheEffect(moved, before, measured, row["current_bytes"], False)
    return effects


def disconnect(db: Database, observer: CacheObserver, config: DahriConfig) -> None:
    """Forget disconnected targets even if the same folder is later reconnected."""
    roots = observer._roots(config) if config.steward.enabled else {}
    with db.write_transaction() as conn:
        # A rolled-back entry still links older events to the disconnected root.
        for row in conn.execute(
            "SELECT c.target_key, u.pre_path FROM cache_followups c JOIN undo_ledger u ON u.entry_id=c.entry_id"
        ).fetchall():
            if observer.target(Path(row["pre_path"]), roots, config) != row["target_key"]:
                conn.execute("DELETE FROM cache_followup_events WHERE target_key=?", (row["target_key"],))
                conn.execute("DELETE FROM cache_followups WHERE target_key=?", (row["target_key"],))


def observe(observer: CacheObserver, config: DahriConfig, roots: Mapping[str, Path],
            stamp: str, records: list[Record]) -> None:
    """Advance only on a newer complete sample, never on a missing/guarded measurement."""
    now = parse_utc_iso(stamp)
    measured = {r["target"]: r for r in records if r.get("target")}
    with observer.db.write_transaction() as conn:
        rows = conn.execute(
            _TRACKED + " WHERE c.measured_at<? AND (v.finished_at>=? OR c.paused_until>?)",
            (stamp, to_utc_iso(now - PAUSE), stamp),
        ).fetchall()
        for row in rows:
            key = row["target_key"]
            path = Path(row["pre_path"])
            if observer.target(path, roots, config) != key:
                continue
            rec = measured.get(key)
            try:
                current = path.lstat()
            except FileNotFoundError:
                size = 0
            except OSError:
                continue
            else:
                if current.st_ino == row["pre_inode"]:
                    conn.execute("DELETE FROM cache_followups WHERE target_key=?", (key,))
                    continue
                if rec is None or not observer.matches_item(path, rec):
                    continue
                size = rec["size"]
            in_window = now <= parse_utc_iso(row["finished_at"]) + WINDOW
            returned = in_window and size * 10 >= row["before_bytes"] * 9
            first_regrowth = returned and row["regenerated_at"] is None
            conn.execute(
                """UPDATE cache_followups SET current_bytes=?, measured_at=?,
                   regenerated_at=COALESCE(regenerated_at,?) WHERE target_key=?""",
                (size, stamp, stamp if returned else None, key),
            )
            if first_regrowth:
                finished_dt = parse_utc_iso(row["finished_at"])
                hours_to_regrow = max(0.0, (now - finished_dt).total_seconds() / 3600.0)
                event_id = _event_id(row["run_id"], row["entry_id"], row["finished_at"])
                conn.execute(
                    """INSERT OR IGNORE INTO cache_followup_events
                       (id, target_key, subject_id, before_bytes, regrown_bytes, hours_to_regrow, detected_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        event_id,
                        key,
                        f"target:{key[:16]}",
                        int(row["before_bytes"]),
                        int(size),
                        float(hours_to_regrow),
                        stamp,
                    ),
                )
        conn.execute(
            "DELETE FROM cache_followup_events WHERE detected_at < ?",
            (to_utc_iso(now - EVENT_TTL),),
        )


def compute_churn_score(
    events: Sequence[tuple[float, str]],
    now: datetime,
    *,
    fallback_hours_to_regrow: float | None = None,
) -> float:
    """Deterministic churn_score in [0.0, 1.0] combining 30-day regrowth count & <48h velocity."""
    cutoff = now - CHURN_WINDOW
    recent_hours: list[float] = []
    for hours_to_regrow, detected_at in events:
        try:
            detected_dt = parse_utc_iso(detected_at)
        except Exception:
            continue
        if cutoff <= detected_dt <= now:
            recent_hours.append(max(0.0, float(hours_to_regrow)))

    if not recent_hours and fallback_hours_to_regrow is not None:
        recent_hours.append(max(0.0, float(fallback_hours_to_regrow)))

    if not recent_hours:
        return 0.0

    count_30d = len(recent_hours)
    fast_count = sum(1 for h in recent_hours if h < FAST_REGROW_HOURS)
    count_component = min(1.0, count_30d / 3.0)
    velocity_component = fast_count / count_30d
    score = 0.6 * count_component + 0.4 * velocity_component
    return round(min(1.0, max(0.0, score)), 4)


def prune_old_events(db: Database, now: datetime) -> int:
    """Prune `cache_followup_events` rows older than 90 days."""
    cutoff_iso = to_utc_iso(now - EVENT_TTL)
    with db.write_transaction() as conn:
        cur = conn.execute(
            "DELETE FROM cache_followup_events WHERE detected_at < ?",
            (cutoff_iso,),
        )
        return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0


def _events_by_key_in_conn(
    conn: sqlite3.Connection, now: datetime, *, keys: Sequence[str] | None = None
) -> dict[str, list[tuple[float, str]]]:
    params = [to_utc_iso(now - CHURN_WINDOW), to_utc_iso(now)]
    query = """SELECT id, target_key, hours_to_regrow, detected_at FROM cache_followup_events
               WHERE detected_at BETWEEN ? AND ? AND before_bytes > 0 AND regrown_bytes * 10 >= before_bytes * 9"""
    if keys is not None:
        if not keys:
            return {}
        query += " AND target_key IN (" + ",".join("?" for _ in keys) + ")"
        params.extend(keys)
    rows = conn.execute(query + " ORDER BY detected_at DESC", params).fetchall()

    # Recheck the exact original move even after a later run replaced its follow-up.
    # The target key survives a cache rebuild, but a restored move no longer counts.
    verified: dict[str, tuple[str, str]] = {}
    project_paths: dict[str, str] = {}
    if any(not row["target_key"].startswith("maint:") for row in rows):
        project_paths = {row["target_key"]: row["pre_path"] for row in conn.execute(_TRACKED)}
        for move in conn.execute(
            "SELECT r.id, u.entry_id, r.finished_at, u.pre_path " + _VERIFIED +
            " AND r.finished_at BETWEEN ? AND ? AND b.prompt_hash <> ?",
            (to_utc_iso(now - CHURN_WINDOW - WINDOW), to_utc_iso(now), SAMPLE_PROMPT_HASH),
        ):
            event_id = _event_id(move["id"], move["entry_id"], move["finished_at"])
            verified[event_id] = move["finished_at"], move["pre_path"]

    grouped: dict[str, list[tuple[float, str]]] = {}
    for row in rows:
        key, stamp = row["target_key"], row["detected_at"]
        hours = float(row["hours_to_regrow"])
        if not key.startswith("maint:"):
            move_info = verified.get(row["id"])
            if not move_info or move_info[1] != project_paths.get(key):
                continue
            hours = (parse_utc_iso(stamp) - parse_utc_iso(move_info[0])).total_seconds() / 3600
        if 0 < hours <= WINDOW.total_seconds() / 3600:
            grouped.setdefault(key, []).append((hours, stamp))
    return grouped


def normalize_cache_path(path: str | Path) -> str:
    """Return canonicalized lowercase path key for cross-domain cache matching."""
    return canonicalize_firmlink_lexical(os.path.normpath(str(path))).lower()


def maint_target_key(path: str | Path) -> str:
    """Deterministic `0014` `cache_followup_events.target_key` for maintenance/X-Ray cleanups."""
    norm = normalize_cache_path(path)
    return f"maint:{hashlib.sha256(norm.encode('utf-8')).hexdigest()}"


def _fallback_label(path: Path, roots: Mapping[str, Path]) -> str:
    root = max((p for p in roots.values() if path.is_relative_to(p)), key=lambda p: len(p.parts), default=None)
    if root is not None:
        return str(path.relative_to(root.parent))
    home = Path.home()
    if path.is_relative_to(home):
        return f"~/{path.relative_to(home)}"
    return path.name or str(path)


def _find_prior_maintenance_cleanup(
    conn: sqlite3.Connection,
    norm_path: str,
    now: datetime,
    *,
    exclude_plan_id: str | None = None,
    exclude_batch_id: str | None = None,
) -> tuple[int, str] | None:
    """Find most recent prior 7-day completed cleanup `(prev_before_bytes, cleaned_at)` for `norm_path`."""
    cutoff_iso = to_utc_iso(now - WINDOW)
    now_iso = to_utc_iso(now)
    best_ts: str | None = None
    best_bytes = 0

    audit_rows = conn.execute(
        f"""
        SELECT m.plan_id, m.batch_id, m.target_path, {AUDIT_SIZE_SQL} AS moved_bytes, m.executed_at
        FROM maintenance_audit_log m
        LEFT JOIN action_batches b ON b.batch_id = m.batch_id
        WHERE m.domain IN ('clean', 'purge')
          AND m.outcome IN ('quarantined', 'trashed')
          AND {AUDIT_SIZE_SQL} > 0
          AND m.executed_at >= ?
          AND m.executed_at <= ?
          AND (m.batch_id IS NULL OR b.status = 'VERIFIED')
        ORDER BY m.executed_at DESC
        """,
        (cutoff_iso, now_iso),
    ).fetchall()
    for row in audit_rows:
        if exclude_plan_id and str(row["plan_id"]) == exclude_plan_id:
            continue
        if exclude_batch_id and row["batch_id"] is not None and str(row["batch_id"]) == exclude_batch_id:
            continue
        if normalize_cache_path(str(row["target_path"])) != norm_path:
            continue
        ts_iso = to_utc_iso(parse_utc_iso(str(row["executed_at"])))
        if best_ts is None or ts_iso > best_ts:
            best_ts = ts_iso
            best_bytes = int(row["moved_bytes"])

    batch_rows = conn.execute(
        """
        SELECT b.batch_id, b.approval_proof_json, b.committed_at, b.created_at,
               u.pre_path, u.entry_kind, u.pre_size_bytes
        FROM action_batches b
        JOIN undo_ledger u ON u.batch_id = b.batch_id
        WHERE b.trigger_kind = 'storage_xray'
          AND b.status = 'VERIFIED'
          AND b.prompt_hash != ?
          AND u.op_kind = 'quarantine_move'
          AND u.state = 'VERIFIED'
          AND COALESCE(b.committed_at, b.created_at) >= ?
          AND COALESCE(b.committed_at, b.created_at) <= ?
        ORDER BY COALESCE(b.committed_at, b.created_at) DESC
        """,
        (SAMPLE_PROMPT_HASH, cutoff_iso, now_iso),
    ).fetchall()
    for row in batch_rows:
        if exclude_batch_id and str(row["batch_id"]) == exclude_batch_id:
            continue
        if normalize_cache_path(str(row["pre_path"])) != norm_path:
            continue
        prev_bytes = 0
        proof_raw = row["approval_proof_json"]
        if proof_raw:
            try:
                proof_obj = json.loads(str(proof_raw))
                rec_map = proof_obj.get("recursive_bytes_by_path")
                if isinstance(rec_map, dict) and norm_path in rec_map:
                    prev_bytes = int(rec_map[norm_path])
            except Exception:
                prev_bytes = 0
        if prev_bytes <= 0 and str(row["entry_kind"]) == "file":
            prev_bytes = int(row["pre_size_bytes"] or 0)
        if prev_bytes <= 0:
            continue
        ts_iso = to_utc_iso(parse_utc_iso(str(row["committed_at"] or row["created_at"])))
        if best_ts is None or ts_iso > best_ts:
            best_ts = ts_iso
            best_bytes = prev_bytes

    if best_ts is None or best_bytes <= 0:
        return None
    return best_bytes, best_ts


def record_maintenance_churn_if_regrown(
    db: Database,
    path: str | Path,
    current_bytes: int,
    now: datetime,
    *,
    exclude_plan_id: str | None = None,
    exclude_batch_id: str | None = None,
) -> bool:
    """Record a `maint:<sha256>` regrowth event in `0014` `cache_followup_events` (pure DB, no walk).

    Must be called with `current_bytes` already measured recursively BEFORE move/trash.
    """
    if current_bytes <= 0:
        return False
    norm_path = normalize_cache_path(path)
    target_key = f"maint:{hashlib.sha256(norm_path.encode('utf-8')).hexdigest()}"
    now_utc = now.astimezone(UTC)
    now_iso = to_utc_iso(now_utc)
    ttl_cutoff = to_utc_iso(now_utc - EVENT_TTL)

    with db.read_connection() as conn:
        prior = _find_prior_maintenance_cleanup(
            conn,
            norm_path,
            now_utc,
            exclude_plan_id=exclude_plan_id,
            exclude_batch_id=exclude_batch_id,
        )
    if prior is None:
        return False
    prev_before_bytes, prev_cleaned_at = prior
    if prev_before_bytes <= 0 or current_bytes * 10 < prev_before_bytes * 9:
        return False

    hours_to_regrow = max(
        0.0,
        (now_utc - parse_utc_iso(prev_cleaned_at)).total_seconds() / 3600.0,
    )
    event_id = hashlib.sha256(
        f"{target_key}:{prev_cleaned_at}:{now_iso}".encode()
    ).hexdigest()[:24]
    subject_id = f"maint:{target_key[6:22]}"

    with db.write_transaction() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO cache_followup_events
               (id, target_key, subject_id, before_bytes, regrown_bytes, hours_to_regrow, detected_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                event_id,
                target_key,
                subject_id,
                int(prev_before_bytes),
                int(current_bytes),
                float(hours_to_regrow),
                now_iso,
            ),
        )
        conn.execute(
            "DELETE FROM cache_followup_events WHERE detected_at < ?",
            (ttl_cutoff,),
        )
        return bool(cur.rowcount and cur.rowcount > 0)


def _maint_path_metadata_in_conn(conn: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """Map `maint:<sha256(norm_path)>` -> `(raw_path, latest_cleaned_at)` across real cleanups."""
    meta: dict[str, tuple[str, str]] = {}

    for row in conn.execute(
        f"""
        SELECT m.target_path, m.executed_at
        FROM maintenance_audit_log m
        LEFT JOIN action_batches b ON b.batch_id = m.batch_id
        WHERE m.domain IN ('clean', 'purge')
          AND m.outcome IN ('quarantined', 'trashed')
          AND {AUDIT_SIZE_SQL} > 0
          AND (m.batch_id IS NULL OR b.status = 'VERIFIED')
        ORDER BY m.executed_at DESC
        """
    ).fetchall():
        raw_p = str(row["target_path"])
        key = maint_target_key(raw_p)
        ts_iso = to_utc_iso(parse_utc_iso(str(row["executed_at"])))
        if key not in meta or ts_iso > meta[key][1]:
            meta[key] = (raw_p, ts_iso)

    for row in conn.execute(
        """
        SELECT u.pre_path, COALESCE(b.committed_at, b.created_at) AS cleaned_at
        FROM action_batches b
        JOIN undo_ledger u ON u.batch_id = b.batch_id
        WHERE b.trigger_kind = 'storage_xray'
          AND b.status = 'VERIFIED'
          AND b.prompt_hash != ?
          AND u.op_kind = 'quarantine_move'
          AND u.state = 'VERIFIED'
        ORDER BY COALESCE(b.committed_at, b.created_at) DESC
        """,
        (SAMPLE_PROMPT_HASH,),
    ).fetchall():
        raw_p = str(row["pre_path"])
        key = maint_target_key(raw_p)
        ts_iso = to_utc_iso(parse_utc_iso(str(row["cleaned_at"])))
        if key not in meta or ts_iso > meta[key][1]:
            meta[key] = (raw_p, ts_iso)

    return meta


def churn_scores_by_path(db: Database, now: datetime) -> dict[str, float]:
    """Return normalized `pre_path` -> `churn_score` (0.0..1.0) for verified & `maint:` regrown caches."""
    now_iso = to_utc_iso(now)
    cutoff_iso = to_utc_iso(now - CHURN_WINDOW)
    with db.read_connection() as conn:
        rows = conn.execute(
            _TRACKED
            + " WHERE (c.regenerated_at IS NOT NULL OR c.paused_until>?) AND (v.finished_at>=? OR c.paused_until>?)",
            (now_iso, cutoff_iso, now_iso),
        ).fetchall()
        events_map = _events_by_key_in_conn(conn, now)
        maint_meta = _maint_path_metadata_in_conn(conn)
    scores: dict[str, float] = {}
    for row in rows:
        raw_path = row["pre_path"]
        if not raw_path:
            continue
        key = str(row["target_key"])
        fallback_h: float | None = None
        if row["regenerated_at"] is not None:
            fallback_h = max(
                0.0,
                (parse_utc_iso(str(row["regenerated_at"])) - parse_utc_iso(str(row["finished_at"]))).total_seconds()
                / 3600.0,
            )
        score = compute_churn_score(events_map.get(key, ()), now, fallback_hours_to_regrow=fallback_h)
        norm = normalize_cache_path(str(raw_path))
        scores[norm] = max(scores.get(norm, 0.0), score)
    for key, evs in events_map.items():
        if not key.startswith("maint:") or not evs:
            continue
        meta_entry = maint_meta.get(key)
        if meta_entry is None:
            continue
        norm = normalize_cache_path(meta_entry[0])
        score = compute_churn_score(evs, now)
        if score > 0.0:
            scores[norm] = max(scores.get(norm, 0.0), score)
    return scores


def paused_keys(db: Database, now: datetime) -> set[str]:
    with db.read_connection() as conn:
        return {row["target_key"] for row in conn.execute(
            _TRACKED + " WHERE c.paused_until>?", (to_utc_iso(now),),
        )}


def is_recurring(verified_returns: int) -> bool:
    return verified_returns >= 2


def regeneration_counts(db: Database, now: datetime) -> dict[str, int]:
    """Only the current verified follow-up can connect past events to a project."""
    now_iso = to_utc_iso(now)
    cutoff_iso = to_utc_iso(now - PAUSE)
    with db.read_connection() as conn:
        keys = [str(row["target_key"]) for row in conn.execute(
            _TRACKED + " WHERE c.regenerated_at BETWEEN ? AND ? AND (v.finished_at>=? OR c.paused_until>?)",
            (cutoff_iso, now_iso, cutoff_iso, now_iso),
        )]
        events = _events_by_key_in_conn(conn, now, keys=keys)
        return {key: len(events.get(key, ())) for key in keys}


def regenerated_paths(db: Database, now: datetime) -> set[str]:
    """Return normalized `pre_path` strings for verified regrown or paused caches."""
    import os

    from dahri_core.maintenance.path_validator import canonicalize_firmlink_lexical

    now_iso = to_utc_iso(now)
    cutoff_iso = to_utc_iso(now - PAUSE)
    with db.read_connection() as conn:
        rows = conn.execute(
            _TRACKED
            + " WHERE (c.regenerated_at IS NOT NULL OR c.paused_until>?) AND (v.finished_at>=? OR c.paused_until>?)",
            (now_iso, cutoff_iso, now_iso),
        ).fetchall()
    return {
        canonicalize_firmlink_lexical(os.path.normpath(str(row["pre_path"]))).lower()
        for row in rows
        if row["pre_path"]
    }


def _result(
    row: sqlite3.Row,
    now: datetime,
    roots: Mapping[str, Path],
    events: Sequence[tuple[float, str]] = (),
) -> CacheFollowup:
    path = Path(row["pre_path"])
    until = row["paused_until"]
    finished = parse_utc_iso(row["finished_at"])
    deadline = finished + WINDOW
    paused = until if until and parse_utc_iso(until) > now else None
    fallback_h: float | None = None
    if row["regenerated_at"] is not None:
        fallback_h = max(0.0, (parse_utc_iso(row["regenerated_at"]) - finished).total_seconds() / 3600.0)
    score = compute_churn_score(events, now, fallback_hours_to_regrow=fallback_h)
    return CacheFollowup(
        key=row["target_key"], label=_fallback_label(path, roots),
        before_bytes=row["before_bytes"], current_bytes=row["current_bytes"],
        cleaned_at=row["finished_at"], measured_at=row["measured_at"],
        deadline=to_utc_iso(deadline), regenerated_at=row["regenerated_at"],
        paused_until=paused, can_pause=bool(row["regenerated_at"] and not paused and now <= finished + PAUSE),
        regrowth_count_30d=len(events), churn_score=score,
    )


def recent(observer: CacheObserver, config: DahriConfig, now: datetime) -> list[CacheFollowup]:
    if not config.steward.enabled:
        return []
    roots = observer._roots(config)
    pause_cutoff = to_utc_iso(now - PAUSE)
    now_iso = to_utc_iso(now)
    with observer.db.read_connection() as conn:
        rows = conn.execute(
            _TRACKED + " WHERE v.finished_at>=? OR c.paused_until>? ORDER BY v.finished_at DESC",
            (pause_cutoff, now_iso),
        ).fetchall()
        events_map = _events_by_key_in_conn(conn, now)
        maint_event_rows = conn.execute(
            """
            SELECT target_key, before_bytes, regrown_bytes, hours_to_regrow, detected_at
            FROM cache_followup_events
            WHERE target_key LIKE 'maint:%' AND detected_at >= ?
            ORDER BY detected_at DESC
            """,
            (pause_cutoff,),
        ).fetchall()
        maint_meta = _maint_path_metadata_in_conn(conn)

    results: list[CacheFollowup] = []
    covered_norms: set[str] = set()
    for row in rows:
        if observer.target(Path(row["pre_path"]), roots, config) != row["target_key"]:
            continue
        covered_norms.add(normalize_cache_path(str(row["pre_path"])))
        results.append(
            _result(row, now, roots, events_map.get(str(row["target_key"]), ()))
        )

    seen_maint_keys: set[str] = set()
    for er in maint_event_rows:
        tkey = str(er["target_key"])
        if tkey in seen_maint_keys:
            continue
        seen_maint_keys.add(tkey)
        meta_entry = maint_meta.get(tkey)
        if meta_entry is None:
            continue
        raw_path, cleaned_at = meta_entry
        norm = normalize_cache_path(raw_path)
        if norm in covered_norms:
            continue
        evs = events_map.get(tkey) or [(float(er["hours_to_regrow"]), str(er["detected_at"]))]
        score = compute_churn_score(evs, now)
        finished_dt = parse_utc_iso(cleaned_at)
        # A maintenance row can refer to a prior cleanup at this path.
        detected = parse_utc_iso(er["detected_at"])
        if not finished_dt < detected <= min(now, finished_dt + WINDOW):
            continue
        if abs((detected - finished_dt).total_seconds() - float(er["hours_to_regrow"]) * 3600) > 0.001:
            continue
        results.append(
            CacheFollowup(
                key=tkey,
                label=_fallback_label(Path(raw_path), roots),
                before_bytes=int(er["before_bytes"]),
                current_bytes=int(er["regrown_bytes"]),
                cleaned_at=cleaned_at,
                measured_at=str(er["detected_at"]),
                deadline=to_utc_iso(finished_dt + WINDOW),
                regenerated_at=str(er["detected_at"]),
                paused_until=None,
                can_pause=False,
                churn_score=score,
            )
        )

    results.sort(key=lambda r: (r.cleaned_at, r.measured_at), reverse=True)
    return results


def set_paused(observer: CacheObserver, config: DahriConfig, now: datetime,
               key: str, paused: bool) -> CacheFollowup:
    roots = observer._roots(config) if config.steward.enabled else {}
    error = ValidationDahriError("대상이 달라졌어요. 다시 조회해 주세요.", param="key")
    with observer.db.write_transaction() as conn:
        sql = _TRACKED + " WHERE c.target_key=?"
        row = conn.execute(sql, (key,)).fetchone()
        if row is None or observer.target(Path(row["pre_path"]), roots, config) != key:
            raise error
        events = _events_by_key_in_conn(conn, now, keys=[key]).get(key, ())
        old = _result(row, now, roots, events)
        if paused and not old.paused_until:
            if not old.can_pause:
                raise error
            path = Path(row["pre_path"])
            for rec in observer.latest_build(roots, config, now):
                if rec.get("target") == key and observer.matches_item(path, rec):
                    _remove_item(conn, rec["key"], rec["size"])
                    break
            else:
                raise error
        until = (old.paused_until or to_utc_iso(now + PAUSE)) if paused else None
        conn.execute("UPDATE cache_followups SET paused_until=? WHERE target_key=?", (until, key))
        updated_row = conn.execute(sql, (key,)).fetchone()
        assert updated_row is not None
        return _result(updated_row, now, roots, events)
