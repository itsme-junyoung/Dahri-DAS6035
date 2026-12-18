"""Module M4: TransactionalLedger (Two-Tx WAL Split, Quarantine Undo, SIGKILL Reconciliation)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import stat
import threading
import unicodedata
import uuid
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, cast

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import (
    SUBCODE_INBOX_PATH_CHANGED,
    SUBCODE_NOT_FOUND,
    SUBCODE_QUARANTINE_BUSY,
    SUBCODE_QUARANTINE_STALE,
    SUBCODE_UNDO_HASH_MISMATCH,
    SUBCODE_UNDO_PATH_COLLISION,
    BatchAlreadyCommittingError,
    DahriError,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    UndoConflictError,
    ValidationDahriError,
)
from dahri_core.policy.broker import PolicyBroker, resolve_intended_path
from dahri_core.ports.platform import InMemoryFakePlatformAdapter, PlatformAdapter
from dahri_core.schemas import (
    ActionBatchPlan,
    ActiveYamlRule,
    ApprovalProof,
    ArtifactObservation,
    BatchCommitResult,
    BatchUndoResult,
    FileAnchorStat,
    FileOp,
    LedgerEntry,
    MoveRenameOp,
    PolicyVerdict,
    ProposedAction,
    QuarantineEffect,
    QuarantineEmptyResponse,
    QuarantineMoveOp,
    QuarantineStatusResponse,
    RenameOp,
    StartupReconciliationReport,
    TagAndMoveRenameOp,
    WriteTagsOp,
)
from dahri_core.storage.exclusions import SF_DATALESS

EntryState = Literal["PENDING", "EXECUTED", "VERIFIED", "FAILED", "ROLLED_BACK", "NEEDS_REVIEW"]
OpKind = Literal["write_tags", "rename", "move_rename", "tag_and_move_rename", "quarantine_move"]
EntryKind = Literal["file", "directory"]
TriggerKind = Literal["fsevents", "manual", "storage_xray"]

QUARANTINE_RUN_PREFIXES = ("RUN-S-", "RUN-MAINT-PURGE-", "RUN-Q-")
QUARANTINE_UNDO_BLOCKED = "옮긴 항목이나 원래 위치를 확인할 수 없어 되돌릴 수 없어요."


def _quarantine_paths_stable(entry: LedgerEntry) -> bool:
    current = Path(entry.post_path or entry.intended_path)
    original = Path(entry.pre_path)
    try:
        return (
            original.parent.resolve(strict=True) == original.parent
            and original.parent.is_dir()
            and current.resolve() == current
        )
    except (OSError, RuntimeError):
        return False


def path_hash(plan: ActionBatchPlan, paths: Sequence[str | None]) -> str | None:
    """Bind a review to every action and its destination, without echoing paths on approval."""
    if not paths or None in paths:
        return None
    pairs = [(a.action_id, p) for a, p in zip(plan.actions, paths, strict=True)]
    return hashlib.sha256(json.dumps([plan.plan_id, pairs]).encode()).hexdigest()


@dataclass
class PreparedEntry:
    entry_id: str
    seq_in_batch: int
    action: ProposedAction
    file_id: str | None
    pre_stat: FileAnchorStat
    intended_path: str
    intended_tags: list[str]


@dataclass(frozen=True)
class SelectionReservation:
    """A derived plan exists only in memory until Tx1 consumes all its pending sources."""

    plan: ActionBatchPlan
    verdict: PolicyVerdict
    run_id: str
    sources: tuple[sqlite3.Row, ...]
    reserve_review: Callable[[sqlite3.Connection, list[PreparedEntry]], None]

    def accepts(self, proof: ApprovalProof) -> bool:
        return proof.actor == "user"

    def reserve(
        self, conn: sqlite3.Connection, batch_id: str, prepared: list[PreparedEntry]
    ) -> None:
        chosen = {a.source_file_id for a in self.plan.actions}
        for original in self.sources:
            row = conn.execute(
                "SELECT * FROM action_batches WHERE batch_id = ?",
                (original["batch_id"],),
            ).fetchone()
            if row != original or row["status"] not in ("AWAITING_APPROVAL", "AUTO_READY"):
                raise ToctouAnchorDriftError("원래 분류 계획이 바뀌었어요. 다시 확인해 주세요.")

        self.reserve_review(conn, prepared)
        conn.execute(
            """INSERT INTO action_batches (
                   batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status, policy_version,
                   model_digest, prompt_hash, plan_json, verdict_json
               ) VALUES (?, ?, ?, 'manual', ?, 'AWAITING_APPROVAL', ?, 'selection', 'sha256:none', ?, ?)""",
            (
                batch_id,
                self.plan.plan_id,
                self.run_id,
                self.verdict.effective_autonomy_tier,
                self.plan.policy_version,
                self.plan.model_dump_json(),
                self.verdict.model_dump_json(),
            ),
        )
        # Rotate both IDs so even an in-flight whole-plan approve/edit cannot claim a
        # residual. Keep rowid and created_at in place for the per-file pending window.
        conn.execute("PRAGMA defer_foreign_keys = ON")
        for original in self.sources:
            old_id = original["batch_id"]
            data = json.loads(original["plan_json"])
            remaining = [a for a in data["actions"] if a.get("source_file_id") not in chosen]
            new_id = f"B-{uuid.uuid4().hex}" if remaining else batch_id
            conn.execute("UPDATE trace_spans SET batch_id = ? WHERE batch_id = ?", (new_id, old_id))
            if not remaining:
                conn.execute("DELETE FROM action_batches WHERE batch_id = ?", (old_id,))
                continue
            plan_id = f"P-{uuid.uuid4().hex}"
            data.setdefault("review_plan_id", original["plan_id"])
            data.update(plan_id=plan_id, actions=remaining)
            conn.execute(
                """UPDATE action_batches
                   SET batch_id = ?, plan_id = ?, plan_json = ?,
                       verdict_json = json_set(verdict_json, '$.plan_id', ?)
                   WHERE batch_id = ?""",
                (new_id, plan_id, json.dumps(data, ensure_ascii=False), plan_id, old_id),
            )


@dataclass(frozen=True)
class RepeatingMoveReservation(SelectionReservation):
    """Only a running care item and its live opt-in can consume a scheduled selection."""

    rule_id: str
    scope: str
    item_id: str

    def accepts(self, proof: ApprovalProof) -> bool:
        return (
            proof.actor == "auto_l1"
            and proof.rule_id == self.rule_id
            and self.verdict.decision == "ALLOW_AUTO"
            and self.verdict.effective_autonomy_tier == "L1"
            and bool(self.plan.actions)
            and all(
                a.op == "tag_and_move_rename"
                and a.entry_kind == "file"
                and a.rule_match_id
                and a.new_basename in (None, Path(a.source_path).name)
                for a in self.plan.actions
            )
        )

    def reserve(
        self, conn: sqlite3.Connection, batch_id: str, prepared: list[PreparedEntry]
    ) -> None:
        if not conn.execute(
            """SELECT 1 FROM mac_care_rules r JOIN mac_care_items i ON i.rule_id=r.id
               WHERE r.id=? AND r.scope=? AND r.mode='auto' AND r.enabled=1
                 AND i.id=? AND i.status='running' AND i.scope=r.scope AND i.automatic=1""",
            (self.rule_id, self.scope, self.item_id),
        ).fetchone():
            raise ToctouAnchorDriftError("반복 정리 조건이 바뀌었어요. 다시 확인해 주세요.")
        super().reserve(conn, batch_id, prepared)


@dataclass
class _ExecutionOutcome:
    entry_id: str
    state: EntryState
    file_id: str | None = None
    post_path: str | None = None
    post_volume_uuid: str | None = None
    post_inode: int | None = None
    post_size_bytes: int | None = None
    post_mtime_ns: int | None = None
    post_sha256_head64k: str | None = None
    post_tags: list[str] | None = None
    failure_reason: str | None = None


def _norm_casefold_nfc(path: str | Path) -> str:
    return unicodedata.normalize("NFC", str(Path(path).expanduser())).casefold()


def _parse_json_str_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    parsed = json.loads(raw)
    if isinstance(parsed, list):
        return [str(x) for x in parsed]
    return []


@dataclass(frozen=True)
class QuarantineStagingSummary:
    """Shared measurement snapshot for unpurged VERIFIED quarantine batches."""

    batch_ids: list[str]
    batch_count: int
    item_count: int
    staged_bytes: int
    scan_status: Literal["complete", "partial"] = "complete"
    expired_14d_batch_count: int = 0
    expired_14d_bytes: int = 0
    oldest_verified_at: str | None = None


def measure_path_tree_bytes(
    target: Path,
    *,
    platform: PlatformAdapter,
    timeout_s: float = 2.0,
    max_entries: int = 10_000,
) -> tuple[int, Literal["complete", "partial"]]:
    """Measure regular file or directory size with SF_DATALESS, symlink, and bounded walk guards."""
    if isinstance(platform, InMemoryFakePlatformAdapter):
        try:
            st = platform.stat_identity(target)
        except (DahriError, OSError, FileNotFoundError):
            return (0, "complete")
        return (max(0, int(st.size_bytes)), "complete")
    try:
        st_os = os.lstat(target)
    except OSError:
        return (0, "complete")
    if stat.S_ISLNK(st_os.st_mode) or (getattr(st_os, "st_flags", 0) & SF_DATALESS):
        return (0, "complete")
    if stat.S_ISREG(st_os.st_mode):
        return (max(0, int(getattr(st_os, "st_blocks", 0) * 512 or st_os.st_size)), "complete")
    if not stat.S_ISDIR(st_os.st_mode):
        return (0, "complete")

    from dahri_core.steward import sampler as steward_sampler

    target_real = Path(os.path.realpath(str(target)))
    walked = steward_sampler.walk_path_size(
        target_real,
        timeout_s=timeout_s,
        max_entries=max_entries,
        aggregate_only=True,
        require_canonical_root=True,
    )
    walk_status: Literal["complete", "partial"] = (
        "complete" if walked.status == "complete" else "partial"
    )
    return (max(0, walked.bytes or 0), walk_status)


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _list_unpurged_quarantine_batches_with_verified_at(
    conn: sqlite3.Connection,
) -> list[tuple[str, str | None, list[str]]]:
    rows = conn.execute(
        """
        SELECT DISTINCT b.batch_id, COALESCE(b.committed_at, b.created_at) AS verified_at
        FROM action_batches b
        JOIN undo_ledger u ON u.batch_id = b.batch_id
        WHERE b.status = 'VERIFIED'
          AND b.purged_at IS NULL
          AND u.op_kind = 'quarantine_move'
          AND u.state = 'VERIFIED'
        ORDER BY COALESCE(b.committed_at, b.created_at) ASC, b.created_at ASC
        """
    ).fetchall()
    out: list[tuple[str, str | None, list[str]]] = []
    for r in rows:
        bid = str(r["batch_id"])
        verified_at = str(r["verified_at"]) if r["verified_at"] is not None else None
        entry_rows = conn.execute(
            """
            SELECT COALESCE(post_path, intended_path) AS qpath
            FROM undo_ledger
            WHERE batch_id = ?
              AND op_kind = 'quarantine_move'
              AND state = 'VERIFIED'
            ORDER BY seq_in_batch ASC
            """,
            (bid,),
        ).fetchall()
        paths = [str(er["qpath"]) for er in entry_rows if er["qpath"]]
        if paths:
            out.append((bid, verified_at, paths))
    return out


def list_unpurged_quarantine_batches(
    conn: sqlite3.Connection,
) -> list[tuple[str, list[str]]]:
    return [(bid, paths) for bid, _, paths in _list_unpurged_quarantine_batches_with_verified_at(conn)]


def measure_quarantine_staging(
    db: Database,
    platform: PlatformAdapter,
    quarantine_dir: Path,
    *,
    now_utc: datetime | None = None,
) -> QuarantineStagingSummary:
    """Measure unpurged VERIFIED quarantine batches consistently for ledger status and X-Ray."""
    with db.read_connection() as conn:
        batches = _list_unpurged_quarantine_batches_with_verified_at(conn)
    if not batches:
        return QuarantineStagingSummary(
            batch_ids=[],
            batch_count=0,
            item_count=0,
            staged_bytes=0,
            scan_status="complete",
            expired_14d_batch_count=0,
            expired_14d_bytes=0,
            oldest_verified_at=None,
        )
    ref_now = (now_utc if now_utc is not None else datetime.now(UTC)).astimezone(UTC)
    expired_cutoff = ref_now - timedelta(days=14)
    is_fake = isinstance(platform, InMemoryFakePlatformAdapter)
    qroot_exists = not is_fake and quarantine_dir.exists()
    qroot_real = Path(os.path.realpath(str(quarantine_dir))) if qroot_exists else quarantine_dir
    staged_bytes = 0
    item_count = 0
    expired_14d_batch_count = 0
    expired_14d_bytes = 0
    oldest_verified_at: str | None = None
    oldest_verified_dt: datetime | None = None
    scan_status: Literal["complete", "partial"] = "complete"
    for _, verified_at_str, paths in batches:
        verified_dt = _parse_iso_utc(verified_at_str)
        if verified_dt is not None and (oldest_verified_dt is None or verified_dt < oldest_verified_dt):
            oldest_verified_dt = verified_dt
            oldest_verified_at = verified_at_str
        elif oldest_verified_at is None and verified_at_str:
            oldest_verified_at = verified_at_str
        batch_bytes = 0
        for p_str in paths:
            item_count += 1
            p = Path(p_str)
            if not is_fake:
                if not qroot_exists:
                    continue
                try:
                    parent_real = Path(os.path.realpath(str(p.parent)))
                    if parent_real != qroot_real and not parent_real.is_relative_to(qroot_real):
                        continue
                except OSError:
                    continue
            entry_bytes, entry_status = measure_path_tree_bytes(p, platform=platform)
            batch_bytes += entry_bytes
            if entry_status != "complete":
                scan_status = "partial"
        staged_bytes += batch_bytes
        if verified_dt is not None and verified_dt <= expired_cutoff:
            expired_14d_batch_count += 1
            expired_14d_bytes += batch_bytes
    return QuarantineStagingSummary(
        batch_ids=[bid for bid, _, _ in batches],
        batch_count=len(batches),
        item_count=item_count,
        staged_bytes=staged_bytes,
        scan_status=scan_status,
        expired_14d_batch_count=expired_14d_batch_count,
        expired_14d_bytes=expired_14d_bytes,
        oldest_verified_at=oldest_verified_at,
    )


class TransactionalLedger:
    """Two-Transaction WAL commit ledger with crash-safe startup reconciliation and Undo."""

    def __init__(
        self,
        db: Database,
        platform: PlatformAdapter,
        policy: PolicyBroker,
        config: DahriConfig,
        *,
        after_tx1_hook: Callable[[str], None] | None = None,
    ) -> None:
        self.db = db
        self.platform = platform
        self.policy = policy
        self.config = config
        self._after_tx1_hook = after_tx1_hook
        self._quarantine_lock = threading.RLock()
        self._cleanup_gate = threading.Lock()
        self._recipes = 0
        self._instant = False

    @contextlib.contextmanager
    def cleanup_slot(self, *, instant: bool = False) -> Iterator[None]:
        """Keep instant deletion disjoint from concurrent recipes and reversible moves."""
        with self._cleanup_gate:
            if self._instant or (instant and (self._recipes or not self._quarantine_lock.acquire(False))):
                raise BatchAlreadyCommittingError("다른 정리가 진행 중입니다. 잠시 후 다시 시도하세요.")
            if instant:
                self._instant = True
            else:
                self._recipes += 1
        try:
            yield
        finally:
            with self._cleanup_gate:
                if instant:
                    self._instant = False
                    self._quarantine_lock.release()
                else:
                    self._recipes -= 1

    def _safe_stat(self, path: Path | str) -> FileAnchorStat | None:
        try:
            return self.platform.stat_identity(Path(path))
        except (DahriError, OSError, FileNotFoundError):
            return None

    def _sync_file_row(
        self,
        conn: sqlite3.Connection,
        *,
        file_id: str | None,
        current_path: str,
        mtime_ns: int | None,
        tags: list[str] | None,
    ) -> None:
        """Keep `files` table path/basename/mtime/tags in sync after Tx2 commit, undo, or crash reconcile."""
        if not file_id:
            return
        basename_nfc = unicodedata.normalize("NFC", Path(current_path).name)
        if mtime_ns is not None and tags is not None:
            conn.execute(
                """
                UPDATE files
                SET current_path = ?,
                    basename_nfc = ?,
                    mtime_ns = ?,
                    finder_tags_json = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE file_id = ?
                """,
                (
                    current_path,
                    basename_nfc,
                    mtime_ns,
                    json.dumps(tags, ensure_ascii=False),
                    file_id,
                ),
            )
        elif mtime_ns is not None:
            conn.execute(
                """
                UPDATE files
                SET current_path = ?,
                    basename_nfc = ?,
                    mtime_ns = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE file_id = ?
                """,
                (current_path, basename_nfc, mtime_ns, file_id),
            )
        elif tags is not None:
            conn.execute(
                """
                UPDATE files
                SET current_path = ?,
                    basename_nfc = ?,
                    finder_tags_json = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE file_id = ?
                """,
                (current_path, basename_nfc, json.dumps(tags, ensure_ascii=False), file_id),
            )
        else:
            conn.execute(
                """
                UPDATE files
                SET current_path = ?,
                    basename_nfc = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE file_id = ?
                """,
                (current_path, basename_nfc, file_id),
            )

    def _row_to_ledger_entry(self, row: sqlite3.Row) -> LedgerEntry:
        state = cast(EntryState, row["state"])
        can_undo = state == "VERIFIED"
        undo_block_reason: str | None = None
        if not can_undo:
            undo_block_reason = f"Entry state is {state}"
        return LedgerEntry(
            entry_id=str(row["entry_id"]),
            batch_id=str(row["batch_id"]),
            entry_kind=cast(EntryKind, row["entry_kind"]),
            file_id=str(row["file_id"]) if row["file_id"] is not None else None,
            op_kind=cast(OpKind, row["op_kind"]),
            state=state,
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
            post_size_bytes=(
                int(row["post_size_bytes"]) if row["post_size_bytes"] is not None else None
            ),
            post_mtime_ns=int(row["post_mtime_ns"]) if row["post_mtime_ns"] is not None else None,
            post_tags=_parse_json_str_list(row["post_tags_json"]),
            post_sha256_head64k=(
                str(row["post_sha256_head64k"]) if row["post_sha256_head64k"] is not None else None
            ),
            failure_reason=(
                str(row["failure_reason"]) if row["failure_reason"] is not None else None
            ),
            can_undo=can_undo,
            undo_block_reason=undo_block_reason,
        )

    def get_batch_entries(self, batch_id: str) -> list[LedgerEntry]:
        """Read all undo_ledger entries for a batch ordered by seq_in_batch."""
        with self.db.read_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM undo_ledger WHERE batch_id = ? ORDER BY seq_in_batch ASC",
                (batch_id,),
            ).fetchall()
        return [self._row_to_ledger_entry(r) for r in rows]

    def get_entries_for_batches(self, batch_ids: Sequence[str]) -> dict[str, list[LedgerEntry]]:
        """Batch-read undo_ledger entries for multiple batches in one SQL IN query per chunk."""
        unique_ids = list(dict.fromkeys(batch_ids))
        grouped: dict[str, list[LedgerEntry]] = {bid: [] for bid in unique_ids}
        if not unique_ids:
            return grouped
        with self.db.read_connection() as conn:
            for start in range(0, len(unique_ids), 200):
                chunk = unique_ids[start : start + 200]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"""
                    SELECT * FROM undo_ledger
                    WHERE batch_id IN ({placeholders})
                    ORDER BY batch_id ASC, seq_in_batch ASC
                    """,
                    tuple(chunk),
                ).fetchall()
                for row in rows:
                    entry = self._row_to_ledger_entry(row)
                    grouped.setdefault(entry.batch_id, []).append(entry)
        return grouped

    def reject_batch(self, batch_id: str) -> bool:
        """Atomically reject a pending batch via CAS; returns False if already committing/finalized."""
        with self.db.write_transaction() as conn:
            cur = conn.execute(
                """
                UPDATE action_batches
                SET status = 'REJECTED'
                WHERE batch_id = ?
                  AND status IN ('AWAITING_ANSWER', 'AWAITING_APPROVAL', 'AUTO_READY')
                """,
                (batch_id,),
            )
        return cur.rowcount == 1

    def get_batch_status(self, batch_id: str) -> str:
        """Read current status of an action_batches row."""
        with self.db.read_connection() as conn:
            row = conn.execute(
                "SELECT status FROM action_batches WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
        if row is None:
            raise ValidationDahriError(
                f"Batch not found: {batch_id}",
                param="batch_id",
                details={"subcode": SUBCODE_NOT_FOUND},
            )
        return str(row["status"])

    def stage_batch(
        self,
        plan: ActionBatchPlan,
        verdict: PolicyVerdict,
        *,
        batch_id: str | None = None,
        run_id: str = "run-local",
        trigger_kind: TriggerKind = "manual",
        model_digest: str = "local-qwen",
        answer_to_plan_id: str | None = None,
        prompt_hash: str = "sha256:none",
    ) -> str:
        """Stage a validated ActionBatchPlan into action_batches with plan_id UNIQUE constraint."""
        if verdict.decision == "DENY":
            if "E_TOCTOU_ANCHOR_DRIFT" in verdict.denial_codes:
                raise ToctouAnchorDriftError(
                    f"Refusing to stage denied TOCTOU plan {plan.plan_id}",
                    details={"denial_codes": verdict.denial_codes},
                )
            raise PolicyDeniedError(
                f"Refusing to stage policy-denied plan {plan.plan_id}",
                details={"denial_codes": verdict.denial_codes},
            )

        initial_status: str
        if plan.ambiguity_question is not None:
            initial_status = "AWAITING_ANSWER"
        elif verdict.decision == "ALLOW_AUTO":
            initial_status = "AUTO_READY"
        else:
            initial_status = "AWAITING_APPROVAL"

        resolved_batch_id = (
            batch_id
            if batch_id is not None
            else f"B-{datetime.now(UTC).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8]}"
        )
        ambiguity_json = (
            plan.ambiguity_question.model_dump_json()
            if plan.ambiguity_question is not None
            else None
        )

        try:
            with self.db.write_transaction() as conn:
                # Expire the question and stage its replacement in one transaction.
                if answer_to_plan_id is not None:
                    changed = conn.execute(
                        "UPDATE action_batches SET status='REJECTED' "
                        "WHERE plan_id=? AND status='AWAITING_ANSWER'",
                        (answer_to_plan_id,),
                    ).rowcount
                    if not changed:
                        raise ValidationDahriError("이미 처리한 질문이에요.", param="question_id")
                conn.execute(
                    """
                    INSERT INTO action_batches (
                        batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                        policy_version, model_digest, prompt_hash, approved_by,
                        plan_json, verdict_json, ambiguity_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                    """,
                    (
                        resolved_batch_id,
                        plan.plan_id,
                        run_id,
                        trigger_kind,
                        verdict.effective_autonomy_tier,
                        initial_status,
                        plan.policy_version,
                        model_digest,
                        prompt_hash,
                        plan.model_dump_json(),
                        verdict.model_dump_json(),
                        ambiguity_json,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ValidationDahriError(
                f"Duplicate plan_id or batch_id while staging: {plan.plan_id}",
                param="plan_id",
            ) from exc

        return resolved_batch_id

    def mark_staged_batch_failed(self, batch_id: str) -> bool:
        """Mark a still-staged (pre-Tx1) batch FAILED so no orphaned AWAITING_APPROVAL batch lingers.

        Only transitions `AWAITING_APPROVAL` / `AUTO_READY` / `AWAITING_ANSWER`; batches that
        reached Tx1 (`COMMITTING` or later) are owned by commit/reconcile and left untouched.
        """
        with self.db.write_transaction() as conn:
            cur = conn.execute(
                """
                UPDATE action_batches
                SET status = 'FAILED'
                WHERE batch_id = ?
                  AND status IN ('AWAITING_APPROVAL', 'AUTO_READY', 'AWAITING_ANSWER')
                """,
                (batch_id,),
            )
            return cur.rowcount > 0

    def _build_file_op(self, prep: PreparedEntry) -> FileOp:
        action = prep.action
        xattr_val = action.source_file_id or prep.pre_stat.dahri_id_xattr or prep.entry_id
        if action.op == "write_tags":
            return WriteTagsOp(path=prep.pre_stat.path, tags=prep.intended_tags)
        if action.op == "rename":
            return RenameOp(
                src=prep.pre_stat.path,
                dst=prep.intended_path,
                tags=list(action.finder_tags) if action.finder_tags else None,
            )
        if action.op == "move_rename":
            return MoveRenameOp(
                src=prep.pre_stat.path,
                dst=prep.intended_path,
                dahri_id_xattr=xattr_val,
            )
        if action.op == "tag_and_move_rename":
            return TagAndMoveRenameOp(
                src=prep.pre_stat.path,
                dst=prep.intended_path,
                tags=prep.intended_tags,
                dahri_id_xattr=xattr_val,
            )
        if action.op == "quarantine_move":
            return QuarantineMoveOp(
                src=prep.pre_stat.path,
                quarantine_dst=prep.intended_path,
                entry_kind=action.entry_kind,
            )
        raise ValidationDahriError(f"Unsupported op kind: {action.op}", param="op")

    def intended_paths(self, batch_id: str, plan: ActionBatchPlan) -> list[str | None]:
        """Resolve in ledger order without opening or statting any file."""
        paths: list[str | None] = []
        for seq, action in enumerate(plan.actions):
            intended = resolve_intended_path(
                action, self.config, batch_id=batch_id, entry_id=f"{batch_id}-E{seq:03d}"
            )
            paths.append(str(intended) if intended is not None else None)
        return paths

    def prepare_entries(self, batch_id: str, plan: ActionBatchPlan) -> list[PreparedEntry]:
        """Resolve the same paths, tags and live anchors for read-only preview and execution."""
        # Pre-stat sources before Tx1 so Tx1 writes exact pre-anchors and pre-tags
        prepared: list[PreparedEntry] = []
        paths = self.intended_paths(batch_id, plan)
        for seq, action in enumerate(plan.actions):
            entry_id = f"{batch_id}-E{seq:03d}"
            pre_stat = self.platform.stat_identity(Path(action.source_path))
            intended = paths[seq]
            if intended is None:
                raise PolicyDeniedError(f"Could not resolve destination for action {action.action_id}")
            if action.op in ("write_tags", "tag_and_move_rename"):
                intended_tags = list(action.finder_tags)
            elif action.op == "rename":
                intended_tags = (
                    list(action.finder_tags) if action.finder_tags else list(pre_stat.finder_tags)
                )
            else:
                intended_tags = list(pre_stat.finder_tags)
            prepared.append(
                PreparedEntry(
                    entry_id=entry_id,
                    seq_in_batch=seq,
                    action=action,
                    file_id=action.source_file_id,
                    pre_stat=pre_stat,
                    intended_path=intended,
                    intended_tags=intended_tags,
                )
            )
        return prepared

    def commit_batch(
        self,
        batch_id: str,
        approval: ApprovalProof | None = None,
        *,
        active_rules: Sequence[ActiveYamlRule] = (),
        observations: Mapping[str, ArtifactObservation] | Sequence[ArtifactObservation] | None = None,
        pii_paths: Collection[str | Path] = (),
        extra_allowed_quarantine_roots: Collection[str | Path] = (),
        selection: SelectionReservation | None = None,
        reviewed_path_hash: str | None = None,
        require_path_review: bool = False,
        maintenance_scope: str = "default",
    ) -> BatchCommitResult:
        with self._quarantine_lock:
            return self._commit_batch_unlocked(
                batch_id,
                approval,
                active_rules=active_rules,
                observations=observations,
                pii_paths=pii_paths,
                extra_allowed_quarantine_roots=extra_allowed_quarantine_roots,
                selection=selection,
                reviewed_path_hash=reviewed_path_hash,
                require_path_review=require_path_review,
                maintenance_scope=maintenance_scope,
            )

    def _commit_batch_unlocked(
        self,
        batch_id: str,
        approval: ApprovalProof | None = None,
        *,
        active_rules: Sequence[ActiveYamlRule] = (),
        observations: Mapping[str, ArtifactObservation] | Sequence[ArtifactObservation] | None = None,
        pii_paths: Collection[str | Path] = (),
        extra_allowed_quarantine_roots: Collection[str | Path] = (),
        selection: SelectionReservation | None = None,
        reviewed_path_hash: str | None = None,
        require_path_review: bool = False,
        maintenance_scope: str = "default",
    ) -> BatchCommitResult:
        """Execute a staged batch using Two-Transaction WAL split (Tx1 CAS -> OS IPC -> Tx2 verify).

        `extra_allowed_quarantine_roots` is forwarded verbatim into the pre-Tx1
        `PolicyBroker.validate_plan()` re-validation (Proactive Steward `path_quarantine`).
        """
        with self.db.read_connection() as conn:
            if selection is not None:
                current_status = "AWAITING_APPROVAL"
                plan, staged_verdict = selection.plan, selection.verdict
            else:
                row = conn.execute(
                    "SELECT * FROM action_batches WHERE batch_id = ?",
                    (batch_id,),
                ).fetchone()
                if row is None:
                    raise ValidationDahriError(
                        f"Batch not found: {batch_id}",
                        param="batch_id",
                        details={"subcode": SUBCODE_NOT_FOUND},
                    )
                current_status = str(row["status"])
                plan = ActionBatchPlan.model_validate_json(str(row["plan_json"]))
                staged_verdict = PolicyVerdict.model_validate_json(str(row["verdict_json"]))

            # Collect any DB-flagged PII paths for actions in this batch
            db_pii_paths: list[str] = []
            for act in plan.actions:
                if act.source_file_id is not None:
                    f_row = conn.execute(
                        "SELECT contains_pii FROM files WHERE file_id = ?",
                        (act.source_file_id,),
                    ).fetchone()
                    if f_row is not None and int(f_row["contains_pii"]) == 1:
                        db_pii_paths.append(act.source_path)

            # Collect verified TTL-expired file paths (parsed UTC ISO <= now + matching live anchor)
            now_utc = datetime.now(UTC)
            expired_rows = conn.execute(
                """
                SELECT current_path, volume_uuid, inode, ttl_expires_at
                FROM files
                WHERE ttl_expires_at IS NOT NULL
                  AND is_stale = 0
                  AND is_purged = 0
                """
            ).fetchall()
            ephemeral_expired_paths: list[str] = []
            for e_row in expired_rows:
                raw_ttl = str(e_row["ttl_expires_at"]).strip()
                if not raw_ttl:
                    continue
                try:
                    parsed_ttl = datetime.fromisoformat(raw_ttl.replace("Z", "+00:00"))
                    if parsed_ttl.tzinfo is None:
                        parsed_ttl = parsed_ttl.replace(tzinfo=UTC)
                except ValueError:
                    continue
                if parsed_ttl <= now_utc:
                    cand_path = str(e_row["current_path"])
                    live_stat = self._safe_stat(cand_path)
                    if (
                        live_stat is not None
                        and live_stat.volume_uuid == str(e_row["volume_uuid"])
                        and live_stat.inode == int(e_row["inode"])
                    ):
                        ephemeral_expired_paths.append(cand_path)

        # Guard status before re-validation (T11, T24)
        if current_status == "COMMITTING":
            raise BatchAlreadyCommittingError(
                f"Batch {batch_id} is already committing",
                details={"batch_id": batch_id, "status": current_status},
            )
        if current_status == "NEEDS_REVIEW":
            raise PolicyDeniedError(
                f"Batch {batch_id} is locked in NEEDS_REVIEW; manual inspection required before re-execution",
                details={"batch_id": batch_id, "status": current_status},
            )
        if current_status not in ("AWAITING_APPROVAL", "AUTO_READY"):
            raise BatchAlreadyCommittingError(
                f"Batch {batch_id} cannot be committed from status {current_status}",
                details={"batch_id": batch_id, "status": current_status},
            )

        def check_review(paths: Sequence[str | None]) -> None:
            if not reviewed_path_hash or reviewed_path_hash != path_hash(plan, paths):
                raise ToctouAnchorDriftError(
                    "정리할 위치를 다시 확인해 주세요.",
                    details={"subcode": SUBCODE_INBOX_PATH_CHANGED},
                )

        # Only pure tag plans support inbox clients without destination review.
        check_paths = reviewed_path_hash is not None or (
            require_path_review and any(action.op != "write_tags" for action in plan.actions)
        )
        if check_paths:
            check_review(self.intended_paths(batch_id, plan))

        # Preserve staged NO_PII_RISK failure so PII escalation cannot be bypassed at commit
        merged_pii: list[str | Path] = [*pii_paths, *db_pii_paths]
        staged_pii_failed = any(
            pc.check_id == "NO_PII_RISK" and not pc.passed for pc in staged_verdict.prechecks
        )
        if staged_pii_failed:
            merged_pii.extend(act.source_path for act in plan.actions)

        # Re-validate deterministically via PolicyBroker right before Tx1
        fresh_verdict = self.policy.validate_plan(
            plan,
            active_rules=active_rules,
            observations=observations,
            pii_paths=merged_pii,
            ephemeral_expired_paths=ephemeral_expired_paths,
            extra_allowed_quarantine_roots=extra_allowed_quarantine_roots,
            maintenance_scope=maintenance_scope,  # type: ignore[arg-type]
        )
        if fresh_verdict.decision == "DENY":
            if "E_TOCTOU_ANCHOR_DRIFT" in fresh_verdict.denial_codes:
                raise ToctouAnchorDriftError(
                    f"TOCTOU anchor drift detected before committing batch {batch_id}",
                    details={"denial_codes": fresh_verdict.denial_codes},
                )
            raise PolicyDeniedError(
                f"Policy denied batch {batch_id} at commit re-validation",
                details={"denial_codes": fresh_verdict.denial_codes},
            )

        if maintenance_scope == "purge":
            from dahri_core.maintenance.purge_scanner import verify_manual_project_proofs

            verify_manual_project_proofs(plan, self.config)
        elif check_paths or plan.project_cache_proofs:
            # Also reject pre-upgrade inbox approvals without a matching tree proof.
            from dahri_core.maintenance.purge_scanner import overview_project_proofs

            if overview_project_proofs(plan, self.config) != plan.project_cache_proofs:
                raise ToctouAnchorDriftError("점검 후 폴더가 달라졌어요. 다시 확인해 주세요.")

        # Verify ApprovalProof against effective autonomy tier
        effective_proof: ApprovalProof
        if fresh_verdict.effective_autonomy_tier == "L3":
            if (
                approval is None
                or approval.plan_id != plan.plan_id
                or not approval.second_factor_checked
            ):
                raise PolicyDeniedError(
                    f"L3 batch {batch_id} requires ApprovalProof with second_factor_checked=True",
                    details={"effective_autonomy_tier": "L3"},
                )
            effective_proof = approval
        elif fresh_verdict.decision == "REQUIRE_APPROVAL":
            if approval is None or approval.plan_id != plan.plan_id or approval.actor != "user":
                raise PolicyDeniedError(
                    f"Batch {batch_id} requires explicit user ApprovalProof matching plan_id",
                    details={"effective_autonomy_tier": fresh_verdict.effective_autonomy_tier},
                )
            effective_proof = approval
        else:
            if approval is not None:
                if approval.plan_id != plan.plan_id:
                    raise PolicyDeniedError("ApprovalProof plan_id mismatch")
                effective_proof = approval
            else:
                effective_proof = ApprovalProof(
                    actor="auto_l1",
                    approved_at=datetime.now(UTC),
                    plan_id=plan.plan_id,
                )

        prepared = self.prepare_entries(batch_id, plan)
        if check_paths:
            # Guard the exact paths submitted to the platform even if settings changed during validation.
            check_review([entry.intended_path for entry in prepared])

        # --- Tx1: Atomic CAS status -> COMMITTING + write PENDING undo_ledger rows ---
        with self.db.write_transaction() as conn:
            if selection is not None:
                if not selection.accepts(effective_proof) or fresh_verdict != staged_verdict:
                    raise PolicyDeniedError("이동 조건이 달라졌어요. 다시 확인해 주세요.")
                selection.reserve(conn, batch_id, prepared)
            cursor = conn.execute(
                """
                UPDATE action_batches
                SET status = 'COMMITTING',
                    autonomy_tier = ?,
                    approved_by = ?,
                    approval_proof_json = ?,
                    verdict_json = ?,
                    committed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE batch_id = ? AND status IN ('AWAITING_APPROVAL', 'AUTO_READY')
                """,
                (
                    fresh_verdict.effective_autonomy_tier,
                    effective_proof.actor,
                    effective_proof.model_dump_json(),
                    fresh_verdict.model_dump_json(),
                    batch_id,
                ),
            )
            if cursor.rowcount != 1:
                raise BatchAlreadyCommittingError(
                    f"Batch {batch_id} lost atomic CAS (already committing or processed)",
                    details={"batch_id": batch_id},
                )

            for prep in prepared:
                valid_file_id: str | None = None
                if prep.file_id is not None:
                    exists = conn.execute(
                        "SELECT 1 FROM files WHERE file_id = ?",
                        (prep.file_id,),
                    ).fetchone()
                    if exists is not None:
                        valid_file_id = prep.file_id

                conn.execute(
                    """
                    INSERT INTO undo_ledger (
                        entry_id, batch_id, seq_in_batch, entry_kind, file_id, op_kind, state,
                        pre_path, pre_volume_uuid, pre_inode, pre_size_bytes, pre_sha256_head64k,
                        pre_mtime_ns, pre_tags_json, intended_path, intended_tags_json
                    ) VALUES (?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        prep.entry_id,
                        batch_id,
                        prep.seq_in_batch,
                        prep.action.entry_kind,
                        valid_file_id,
                        prep.action.op,
                        prep.pre_stat.path,
                        prep.pre_stat.volume_uuid,
                        prep.pre_stat.inode,
                        prep.pre_stat.size_bytes,
                        prep.pre_stat.sha256_head64k,
                        prep.pre_stat.mtime_ns,
                        json.dumps(prep.pre_stat.finder_tags, ensure_ascii=False),
                        prep.intended_path,
                        json.dumps(prep.intended_tags, ensure_ascii=False),
                    ),
                )

        if self._after_tx1_hook is not None:
            self._after_tx1_hook(batch_id)

        # --- OS IPC Phase (outside SQLite write lock) ---
        outcomes: list[_ExecutionOutcome] = []
        for prep in prepared:
            file_op = self._build_file_op(prep)
            try:
                op_result = self.platform.apply_file_op(file_op, expected_anchor=prep.pre_stat)
                entry_state: EntryState = "VERIFIED"
                failure_reason: str | None = None
                if not op_result.ok:
                    entry_state = (
                        "NEEDS_REVIEW"
                        if op_result.error_code == "E_TAG_WRITE_ROLLBACK_FAILED"
                        else "FAILED"
                    )
                    failure_reason = op_result.error_code or "OP_FAILED"
                elif selection is not None and (
                    op_result.post_path != prep.intended_path
                    or op_result.post_volume_uuid != prep.pre_stat.volume_uuid
                    or op_result.post_inode != prep.pre_stat.inode
                    or op_result.post_size_bytes != prep.pre_stat.size_bytes
                    or op_result.post_sha256_head64k != prep.pre_stat.sha256_head64k
                    or set(op_result.post_tags) != set(prep.intended_tags)
                ):
                    entry_state = "NEEDS_REVIEW"
                    failure_reason = "선택한 경로, 태그 또는 파일과 실제 결과가 다릅니다."
                outcomes.append(
                    _ExecutionOutcome(
                        entry_id=prep.entry_id,
                        state=entry_state,
                        file_id=prep.file_id,
                        post_path=op_result.post_path,
                        post_volume_uuid=op_result.post_volume_uuid,
                        post_inode=op_result.post_inode,
                        post_size_bytes=op_result.post_size_bytes,
                        post_mtime_ns=op_result.post_mtime_ns,
                        post_sha256_head64k=op_result.post_sha256_head64k,
                        post_tags=list(op_result.post_tags),
                        failure_reason=failure_reason,
                    )
                )
            except Exception as exc:
                outcomes.append(
                    _ExecutionOutcome(
                        entry_id=prep.entry_id,
                        state="FAILED",
                        file_id=prep.file_id,
                        failure_reason=f"{type(exc).__name__}: {exc}",
                    )
                )

        # --- Tx2: Record post-anchors and aggregate final batch status ---
        states = [o.state for o in outcomes]
        final_batch_status: Literal["VERIFIED", "FAILED", "NEEDS_REVIEW"]
        if all(s == "VERIFIED" for s in states):
            final_batch_status = "VERIFIED"
        elif any(s == "NEEDS_REVIEW" for s in states) or (
            any(s == "VERIFIED" for s in states) and any(s == "FAILED" for s in states)
        ):
            final_batch_status = "NEEDS_REVIEW"
        else:
            final_batch_status = "FAILED"

        with self.db.write_transaction() as conn:
            for out in outcomes:
                conn.execute(
                    """
                    UPDATE undo_ledger
                    SET state = ?,
                        post_path = ?,
                        post_volume_uuid = ?,
                        post_inode = ?,
                        post_size_bytes = ?,
                        post_sha256_head64k = ?,
                        post_mtime_ns = ?,
                        post_tags_json = ?,
                        failure_reason = ?,
                        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE entry_id = ?
                    """,
                    (
                        out.state,
                        out.post_path,
                        out.post_volume_uuid,
                        out.post_inode,
                        out.post_size_bytes,
                        out.post_sha256_head64k,
                        out.post_mtime_ns,
                        json.dumps(out.post_tags, ensure_ascii=False)
                        if out.post_tags is not None
                        else None,
                        out.failure_reason,
                        out.entry_id,
                    ),
                )
                if out.state == "VERIFIED" and out.post_path is not None:
                    self._sync_file_row(
                        conn,
                        file_id=out.file_id,
                        current_path=out.post_path,
                        mtime_ns=out.post_mtime_ns,
                        tags=out.post_tags,
                    )

            conn.execute(
                "UPDATE action_batches SET status = ? WHERE batch_id = ?",
                (final_batch_status, batch_id),
            )

        return BatchCommitResult(
            batch_id=batch_id,
            status=final_batch_status,
            entries=self.get_batch_entries(batch_id),
        )

    def _undo_destination_occupied(
        self,
        pre_path: Path,
        cur_stat: FileAnchorStat,
    ) -> bool:
        """Return True if pre_path is occupied by a different file (case/NFC aware)."""
        existing = self._safe_stat(pre_path)
        if existing is not None:
            same_inode = (
                existing.inode == cur_stat.inode
                and existing.volume_uuid == cur_stat.volume_uuid
            )
            if not same_inode:
                return True

        if isinstance(self.platform, InMemoryFakePlatformAdapter):
            pre_fold = _norm_casefold_nfc(pre_path)
            for key, entry in self.platform._entries.items():
                if _norm_casefold_nfc(key) == pre_fold and not (
                    entry.inode == cur_stat.inode and entry.volume_uuid == cur_stat.volume_uuid
                ):
                    return True
            return False

        # Real-disk APFS case-insensitive & Unicode NFD/NFC collision check
        parent = pre_path.expanduser().parent
        if parent.exists() and parent.is_dir():
            target_name_fold = _norm_casefold_nfc(pre_path.name)
            try:
                for entry_name in os.listdir(parent):
                    if _norm_casefold_nfc(entry_name) == target_name_fold:
                        cand_stat = self._safe_stat(parent / entry_name)
                        if cand_stat is None:
                            return True
                        if not (
                            cand_stat.inode == cur_stat.inode
                            and cand_stat.volume_uuid == cur_stat.volume_uuid
                        ):
                            return True
            except OSError:
                pass
        return False

    def _quarantine_undo_conflict(self, entry: LedgerEntry, current: FileAnchorStat) -> str | None:
        if (
            current.is_symlink
            or current.volume_uuid != entry.post_volume_uuid
            or current.volume_uuid != entry.pre_volume_uuid
            or current.inode != entry.post_inode
            or current.inode != entry.pre_inode
            or current.size_bytes != entry.post_size_bytes
            or current.mtime_ns != entry.post_mtime_ns
            or current.sha256_head64k != entry.post_sha256_head64k
            or set(current.finder_tags) != set(entry.post_tags)
        ):
            return SUBCODE_UNDO_HASH_MISMATCH
        original = Path(entry.pre_path)
        if isinstance(self.platform, InMemoryFakePlatformAdapter):
            if self._undo_destination_occupied(original, current):
                return SUBCODE_UNDO_PATH_COLLISION
            return None
        try:
            parent = original.parent
            if (
                parent.stat().st_dev != Path(current.path).lstat().st_dev
                or not os.access(parent, os.W_OK | os.X_OK)
            ):
                return SUBCODE_UNDO_HASH_MISMATCH
            try:
                original.lstat()
            except FileNotFoundError:
                if self._undo_destination_occupied(original, current):
                    return SUBCODE_UNDO_PATH_COLLISION
                return None
            return SUBCODE_UNDO_PATH_COLLISION
        except OSError:
            return SUBCODE_UNDO_HASH_MISMATCH

    def can_restore_quarantine(self, entries: Sequence[LedgerEntry], count: int) -> bool:
        """Read-only check. Always repeat at undo time, even after a positive result."""
        return bool(entries) and len(entries) == count and all(
            e.state == "VERIFIED"
            and e.op_kind == "quarantine_move"
            and e.post_path == e.intended_path
            and _quarantine_paths_stable(e)
            and (current := self._safe_stat(e.intended_path)) is not None
            and self._quarantine_undo_conflict(e, current) is None
            for e in entries
        )

    def undo_batch(self, batch_id: str) -> BatchUndoResult:
        with self._quarantine_lock:
            return self._undo_batch_unlocked(batch_id)

    def _undo_batch_unlocked(self, batch_id: str) -> BatchUndoResult:
        """Pre-check ALL VERIFIED entries before mutating disk, then reverse in reverse order."""
        with self.db.write_transaction() as conn:
            batch_row = conn.execute(
                "SELECT status, run_id, purged_at, json_array_length(plan_json, '$.actions') AS n "
                "FROM action_batches WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
            if batch_row is None:
                raise ValidationDahriError(
                    f"Batch not found: {batch_id}",
                    param="batch_id",
                    details={"subcode": SUBCODE_NOT_FOUND},
                )
            status = str(batch_row["status"])
            purged_at = batch_row["purged_at"] if "purged_at" in set(batch_row.keys()) else None
            if purged_at is not None:
                raise UndoConflictError(
                    "복원 대기함을 비워 되돌릴 수 없어요.",
                    details={"batch_id": batch_id, "purged_at": str(purged_at)},
                )
            if status not in ("VERIFIED", "EXECUTED"):
                raise UndoConflictError(
                    f"Batch {batch_id} cannot be undone from status {status}",
                    details={"batch_id": batch_id, "status": status},
                )
            conn.execute(
                "UPDATE action_batches SET status = 'UNDOING' WHERE batch_id = ?",
                (batch_id,),
            )
            rows = conn.execute(
                "SELECT * FROM undo_ledger WHERE batch_id = ? ORDER BY seq_in_batch DESC",
                (batch_id,),
            ).fetchall()
            is_selection = str(batch_row["run_id"]).startswith("selection:")
            is_quarantine_recipe = str(batch_row["run_id"]).startswith(QUARANTINE_RUN_PREFIXES)
            expected_count = int(batch_row["n"] or 0)
            if is_selection and (
                status != "VERIFIED"
                or not rows
                or len(rows) != expected_count
                or any(
                    r["state"] != "VERIFIED" or r["post_path"] != r["intended_path"] for r in rows
                )
            ):
                raise UndoConflictError("선택한 파일 전체의 이동 결과를 확인할 수 없어요.")
            if is_quarantine_recipe and (
                status != "VERIFIED"
                or not rows
                or len(rows) != expected_count
                or any(
                    r["state"] != "VERIFIED"
                    or r["op_kind"] != "quarantine_move"
                    or r["post_path"] != r["intended_path"]
                    for r in rows
                )
            ):
                raise UndoConflictError("복원 대기함으로 옮긴 항목 전체의 결과를 확인할 수 없어요.")

        entries = [self._row_to_ledger_entry(r) for r in rows]
        verified_entries = [e for e in entries if e.state == "VERIFIED"]

        # Phase 1: Full pre-check across ALL VERIFIED entries BEFORE any OS mutation (T13/T14)
        precheck_conflicts: list[str] = []
        precheck_updates: list[tuple[str, EntryState, str | None]] = []
        ready_to_undo: list[tuple[LedgerEntry, str, FileAnchorStat]] = []

        for entry in verified_entries:
            cur_path_str = entry.post_path or entry.intended_path
            if is_quarantine_recipe and not _quarantine_paths_stable(entry):
                msg = f"{SUBCODE_UNDO_HASH_MISMATCH}: 이동한 항목이나 복원 위치가 바뀌었어요."
                precheck_conflicts.append(msg)
                precheck_updates.append((entry.entry_id, "NEEDS_REVIEW", msg))
                continue
            cur_stat = self._safe_stat(cur_path_str)
            if cur_stat is None:
                msg = f"{SUBCODE_UNDO_HASH_MISMATCH}: post-op path missing ({cur_path_str})"
                precheck_conflicts.append(msg)
                precheck_updates.append((entry.entry_id, "NEEDS_REVIEW", msg))
                continue

            # Guard 1: E_UNDO_HASH_MISMATCH (T14) — external inode/content/tag drift after apply
            if is_selection and (
                cur_stat.volume_uuid != entry.post_volume_uuid
                or cur_stat.size_bytes != entry.post_size_bytes
                or cur_stat.mtime_ns != entry.post_mtime_ns
                or Path(cur_path_str).resolve() != Path(cur_path_str)
                or Path(entry.pre_path).resolve() != Path(entry.pre_path)
            ):
                msg = f"{SUBCODE_UNDO_HASH_MISMATCH}: 이동한 파일이나 복원 위치가 바뀌었어요."
                precheck_conflicts.append(msg)
                precheck_updates.append((entry.entry_id, "NEEDS_REVIEW", msg))
                continue
            if is_quarantine_recipe:
                conflict = self._quarantine_undo_conflict(entry, cur_stat)
                if conflict:
                    msg = f"{conflict}: {QUARANTINE_UNDO_BLOCKED}"
                    precheck_conflicts.append(msg)
                    precheck_updates.append((entry.entry_id, "NEEDS_REVIEW", msg))
                else:
                    ready_to_undo.append((entry, cur_path_str, cur_stat))
                continue

            if entry.post_inode is not None and cur_stat.inode != entry.post_inode:
                msg = f"{SUBCODE_UNDO_HASH_MISMATCH}: inode changed at {cur_path_str}"
                precheck_conflicts.append(msg)
                precheck_updates.append((entry.entry_id, "NEEDS_REVIEW", msg))
                continue

            if (
                entry.entry_kind == "file"
                and entry.post_sha256_head64k is not None
                and cur_stat.sha256_head64k != entry.post_sha256_head64k
            ):
                msg = f"{SUBCODE_UNDO_HASH_MISMATCH}: content hash changed at {cur_path_str}"
                precheck_conflicts.append(msg)
                precheck_updates.append((entry.entry_id, "NEEDS_REVIEW", msg))
                continue

            if set(cur_stat.finder_tags) != set(entry.post_tags):
                msg = (
                    f"{SUBCODE_UNDO_HASH_MISMATCH}: post_tags drifted at {cur_path_str} "
                    f"(expected {entry.post_tags}, got {cur_stat.finder_tags})"
                )
                precheck_conflicts.append(msg)
                precheck_updates.append((entry.entry_id, "NEEDS_REVIEW", msg))
                continue

            # Guard 2: E_UNDO_PATH_COLLISION (T13) — never overwrite new file at original pre_path
            if cur_path_str != entry.pre_path and self._undo_destination_occupied(
                Path(entry.pre_path), cur_stat
            ):
                msg = f"{SUBCODE_UNDO_PATH_COLLISION}: original path occupied ({entry.pre_path})"
                precheck_conflicts.append(msg)
                precheck_updates.append((entry.entry_id, "NEEDS_REVIEW", msg))
                continue

            ready_to_undo.append((entry, cur_path_str, cur_stat))

        if precheck_conflicts:
            with self.db.write_transaction() as conn:
                for eid, new_state, reason in precheck_updates:
                    conn.execute(
                        """
                        UPDATE undo_ledger
                        SET state = ?,
                            failure_reason = ?,
                            updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                        WHERE entry_id = ?
                        """,
                        (new_state, reason, eid),
                    )
                conn.execute(
                    "UPDATE action_batches SET status = 'NEEDS_REVIEW' WHERE batch_id = ?",
                    (batch_id,),
                )
            return BatchUndoResult(
                batch_id=batch_id,
                status="NEEDS_REVIEW",
                restored_count=0,
                conflicts=precheck_conflicts,
            )

        # Phase 2: Execute reverse OS ops only after EVERY entry passed pre-check
        restored_count = 0
        conflicts: list[str] = []
        entry_updates: list[
            tuple[str, EntryState, str | None, str | None, str | None, int | None, list[str] | None]
        ] = []

        for entry, cur_path_str, cur_stat in ready_to_undo:
            xattr_val = cur_stat.dahri_id_xattr or entry.file_id or entry.entry_id
            reverse_op: FileOp
            if entry.op_kind == "write_tags":
                reverse_op = WriteTagsOp(path=entry.pre_path, tags=list(entry.pre_tags))
            elif entry.op_kind == "rename":
                reverse_op = RenameOp(
                    src=cur_path_str,
                    dst=entry.pre_path,
                    tags=list(entry.pre_tags),
                )
            elif entry.op_kind == "move_rename":
                reverse_op = MoveRenameOp(
                    src=cur_path_str, dst=entry.pre_path, dahri_id_xattr=xattr_val
                )
            elif entry.op_kind == "tag_and_move_rename":
                reverse_op = TagAndMoveRenameOp(
                    src=cur_path_str,
                    dst=entry.pre_path,
                    tags=list(entry.pre_tags),
                    dahri_id_xattr=xattr_val,
                )
            else:
                reverse_op = QuarantineMoveOp(
                    src=cur_path_str,
                    quarantine_dst=entry.pre_path,
                    entry_kind=entry.entry_kind,
                )

            try:
                if is_quarantine_recipe and not _quarantine_paths_stable(entry):
                    raise UndoConflictError(QUARANTINE_UNDO_BLOCKED)
                res = self.platform.apply_file_op(reverse_op, expected_anchor=cur_stat)
                if res.ok:
                    restore_verified = True
                    if is_quarantine_recipe:
                        restored_stat = self._safe_stat(entry.pre_path)
                        if (
                            restored_stat is None
                            or not _quarantine_paths_stable(entry)
                            or restored_stat.volume_uuid != entry.pre_volume_uuid
                            or restored_stat.volume_uuid != cur_stat.volume_uuid
                            or restored_stat.inode != entry.pre_inode
                            or restored_stat.inode != cur_stat.inode
                        ):
                            restore_verified = False
                    if restore_verified:
                        restored_count += 1
                        entry_updates.append(
                            (
                                entry.entry_id,
                                "ROLLED_BACK",
                                None,
                                entry.file_id,
                                res.post_path,
                                res.post_mtime_ns,
                                list(res.post_tags),
                            )
                        )
                    else:
                        msg = f"E_UNDO_CONFLICT: post-restore verification failed ({entry.pre_path})"
                        conflicts.append(msg)
                        entry_updates.append(
                            (entry.entry_id, "NEEDS_REVIEW", msg, entry.file_id, None, None, None)
                        )
                else:
                    msg = f"E_UNDO_CONFLICT: reverse op failed ({res.error_code})"
                    conflicts.append(msg)
                    entry_updates.append(
                        (entry.entry_id, "NEEDS_REVIEW", msg, entry.file_id, None, None, None)
                    )
            except Exception as exc:
                msg = f"E_UNDO_CONFLICT: {type(exc).__name__}: {exc}"
                conflicts.append(msg)
                entry_updates.append(
                    (entry.entry_id, "NEEDS_REVIEW", msg, entry.file_id, None, None, None)
                )

        if is_quarantine_recipe and restored_count != expected_count and not conflicts:
            conflicts.append(
                f"E_UNDO_CONFLICT: restored count mismatch ({restored_count}/{expected_count})"
            )

        final_status: Literal["ROLLED_BACK", "NEEDS_REVIEW", "VERIFIED"] = (
            "ROLLED_BACK" if not conflicts else "NEEDS_REVIEW"
        )

        with self.db.write_transaction() as conn:
            for (
                eid,
                new_state,
                reason,
                fid,
                restored_path,
                restored_mtime,
                restored_tags,
            ) in entry_updates:
                conn.execute(
                    """
                    UPDATE undo_ledger
                    SET state = ?,
                        failure_reason = ?,
                        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE entry_id = ?
                    """,
                    (new_state, reason, eid),
                )
                if new_state == "ROLLED_BACK" and restored_path is not None:
                    self._sync_file_row(
                        conn,
                        file_id=fid,
                        current_path=restored_path,
                        mtime_ns=restored_mtime,
                        tags=restored_tags,
                    )
            if final_status == "ROLLED_BACK":
                conn.execute(
                    """
                    UPDATE action_batches
                    SET status = 'ROLLED_BACK',
                        rolled_back_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE batch_id = ?
                    """,
                    (batch_id,),
                )
            else:
                conn.execute(
                    "UPDATE action_batches SET status = 'NEEDS_REVIEW' WHERE batch_id = ?",
                    (batch_id,),
                )

        return BatchUndoResult(
            batch_id=batch_id,
            status=final_status,
            restored_count=restored_count,
            conflicts=conflicts,
        )

    def _reconcile_entry(
        self, row: sqlite3.Row
    ) -> tuple[EntryState, FileAnchorStat | None, str | None]:
        """3-case crash recovery truth table (T12) for a PENDING/EXECUTED ledger entry."""
        op_kind = str(row["op_kind"])
        pre_path = str(row["pre_path"])
        intended_path = str(row["intended_path"])
        pre_vol = str(row["pre_volume_uuid"])
        pre_inode = int(row["pre_inode"])
        pre_size = int(row["pre_size_bytes"])
        pre_mtime = int(row["pre_mtime_ns"])
        pre_hash = str(row["pre_sha256_head64k"]) if row["pre_sha256_head64k"] is not None else None
        pre_tags = _parse_json_str_list(row["pre_tags_json"])
        intended_tags = _parse_json_str_list(row["intended_tags_json"])

        def matches_anchor(st: FileAnchorStat, *, check_mtime: bool) -> bool:
            if st.volume_uuid != pre_vol or st.inode != pre_inode or st.size_bytes != pre_size:
                return False
            if check_mtime and st.mtime_ns != pre_mtime:
                return False
            return not (pre_hash is not None and st.sha256_head64k != pre_hash)

        # Same-path tag mutation (write_tags)
        if op_kind == "write_tags" or pre_path == intended_path:
            st = self._safe_stat(pre_path)
            if st is None or not matches_anchor(st, check_mtime=False):
                return ("NEEDS_REVIEW", None, "Ambiguous post-crash state on write_tags path")
            if set(st.finder_tags) == set(intended_tags) and (
                set(intended_tags) != set(pre_tags) or st.mtime_ns != pre_mtime
            ):
                return ("VERIFIED", st, None)
            if set(st.finder_tags) == set(pre_tags) and st.mtime_ns == pre_mtime:
                return ("ROLLED_BACK", None, "Crash before apply; untouched on disk")
            return ("NEEDS_REVIEW", None, "Partial or ambiguous tag state after crash")

        # Move / rename / quarantine (pre_path != intended_path)
        src_stat = self._safe_stat(pre_path)
        dst_stat = self._safe_stat(intended_path)

        # Case 1: Source still untouched at pre_path and destination absent -> ROLLED_BACK (never auto-re-run)
        if src_stat is not None and dst_stat is None and matches_anchor(src_stat, check_mtime=True):
            if op_kind in ("tag_and_move_rename", "rename") and set(src_stat.finder_tags) != set(
                pre_tags
            ):
                return (
                    "NEEDS_REVIEW",
                    None,
                    "Source still at pre_path but Finder tags do not match pre_tags",
                )
            return ("ROLLED_BACK", None, "Crash before OS move; source untouched")

        # Case 2: Target exists at intended_path matching pre_inode & pre_sha256_head64k (and tags if composite)
        if dst_stat is not None and src_stat is None and matches_anchor(dst_stat, check_mtime=False):
            if op_kind in ("tag_and_move_rename", "rename") and set(dst_stat.finder_tags) != set(
                intended_tags
            ):
                return (
                    "NEEDS_REVIEW",
                    dst_stat,
                    "Moved or renamed to destination but expected Finder tags are missing",
                )
            return ("VERIFIED", dst_stat, None)

        # Case 3: Ambiguous (both exist, neither exists, hash/inode mismatch) -> NEEDS_REVIEW
        return ("NEEDS_REVIEW", None, "Ambiguous filesystem state after crash")

    def _reconcile_undoing_entry(
        self, row: sqlite3.Row
    ) -> tuple[EntryState, FileAnchorStat | None, str | None]:
        """Reconcile a VERIFIED entry belonging to a batch interrupted mid-UNDOING."""
        op_kind = str(row["op_kind"])
        pre_path = str(row["pre_path"])
        post_path = str(row["post_path"]) if row["post_path"] is not None else str(row["intended_path"])
        pre_vol = str(row["pre_volume_uuid"])
        pre_inode = int(row["pre_inode"])
        pre_size = int(row["pre_size_bytes"])
        pre_hash = str(row["pre_sha256_head64k"]) if row["pre_sha256_head64k"] is not None else None
        pre_tags = _parse_json_str_list(row["pre_tags_json"])

        post_vol = str(row["post_volume_uuid"]) if row["post_volume_uuid"] is not None else pre_vol
        post_inode = int(row["post_inode"]) if row["post_inode"] is not None else pre_inode
        post_size = int(row["post_size_bytes"]) if row["post_size_bytes"] is not None else pre_size
        post_hash = (
            str(row["post_sha256_head64k"]) if row["post_sha256_head64k"] is not None else pre_hash
        )
        post_tags = _parse_json_str_list(row["post_tags_json"])

        def matches_pre(st: FileAnchorStat) -> bool:
            if st.volume_uuid != pre_vol or st.inode != pre_inode or st.size_bytes != pre_size:
                return False
            return not (pre_hash is not None and st.sha256_head64k != pre_hash)

        def matches_post(st: FileAnchorStat) -> bool:
            if st.volume_uuid != post_vol or st.inode != post_inode or st.size_bytes != post_size:
                return False
            return not (post_hash is not None and st.sha256_head64k != post_hash)

        if op_kind == "write_tags" or pre_path == post_path:
            st = self._safe_stat(pre_path)
            if st is None:
                return ("NEEDS_REVIEW", None, "Interrupted UNDOING: path missing on disk")
            if matches_pre(st) and set(st.finder_tags) == set(pre_tags):
                return ("ROLLED_BACK", st, "Undo completed prior to crash")
            if matches_post(st) and set(st.finder_tags) == set(post_tags):
                return ("VERIFIED", st, "Undo had not started for this entry before crash")
            return ("NEEDS_REVIEW", None, "Interrupted UNDOING: ambiguous tag or anchor state")

        pre_stat = self._safe_stat(pre_path)
        post_stat = self._safe_stat(post_path)

        if pre_stat is not None and post_stat is None and matches_pre(pre_stat):
            if op_kind in ("tag_and_move_rename", "rename") and set(pre_stat.finder_tags) != set(
                pre_tags
            ):
                return (
                    "NEEDS_REVIEW",
                    None,
                    "Interrupted UNDOING: moved/renamed back but pre_tags not restored",
                )
            return ("ROLLED_BACK", pre_stat, "Undo completed prior to crash")

        if post_stat is not None and pre_stat is None and matches_post(post_stat):
            if set(post_stat.finder_tags) != set(post_tags):
                return ("NEEDS_REVIEW", None, "Interrupted UNDOING: post_tags drifted on target")
            return ("VERIFIED", post_stat, "Undo had not started for this entry before crash")

        return ("NEEDS_REVIEW", None, "Interrupted UNDOING: ambiguous filesystem state")

    def reconcile_on_startup(self) -> StartupReconciliationReport:
        """Inspect COMMITTING/UNDOING batches left by SIGKILL and apply crash-recovery truth tables."""
        with self.db.read_connection() as conn:
            batch_rows = conn.execute(
                "SELECT batch_id, status FROM action_batches WHERE status IN ('COMMITTING', 'UNDOING')"
            ).fetchall()

        verified_ids: list[str] = []
        rolled_back_ids: list[str] = []
        needs_review_ids: list[str] = []

        for b_row in batch_rows:
            batch_id = str(b_row["batch_id"])
            batch_status = str(b_row["status"])
            with self.db.read_connection() as conn:
                entry_rows = conn.execute(
                    "SELECT * FROM undo_ledger WHERE batch_id = ? ORDER BY seq_in_batch ASC",
                    (batch_id,),
                ).fetchall()

            reconciled_states: list[EntryState] = []
            updates: list[
                tuple[str, str | None, EntryState, FileAnchorStat | None, str | None, bool]
            ] = []

            if batch_status == "UNDOING":
                for e_row in entry_rows:
                    cur_state = cast(EntryState, e_row["state"])
                    fid = str(e_row["file_id"]) if e_row["file_id"] is not None else None
                    if cur_state == "VERIFIED":
                        new_state, live_stat, reason = self._reconcile_undoing_entry(e_row)
                        reconciled_states.append(new_state)
                        updates.append(
                            (str(e_row["entry_id"]), fid, new_state, live_stat, reason, False)
                        )
                    else:
                        reconciled_states.append(cur_state)

                if reconciled_states and all(s == "ROLLED_BACK" for s in reconciled_states):
                    batch_final = "ROLLED_BACK"
                    rolled_back_ids.append(batch_id)
                else:
                    # Never silently reset an interrupted UNDOING batch back to VERIFIED
                    batch_final = "NEEDS_REVIEW"
                    needs_review_ids.append(batch_id)
            else:
                for e_row in entry_rows:
                    cur_state = cast(EntryState, e_row["state"])
                    fid = str(e_row["file_id"]) if e_row["file_id"] is not None else None
                    if cur_state in ("PENDING", "EXECUTED"):
                        new_state, post_stat, reason = self._reconcile_entry(e_row)
                        reconciled_states.append(new_state)
                        updates.append(
                            (str(e_row["entry_id"]), fid, new_state, post_stat, reason, True)
                        )
                    else:
                        reconciled_states.append(cur_state)

                if reconciled_states and all(s == "VERIFIED" for s in reconciled_states):
                    batch_final = "VERIFIED"
                    verified_ids.append(batch_id)
                elif reconciled_states and all(s == "ROLLED_BACK" for s in reconciled_states):
                    batch_final = "ROLLED_BACK"
                    rolled_back_ids.append(batch_id)
                else:
                    batch_final = "NEEDS_REVIEW"
                    needs_review_ids.append(batch_id)

            with self.db.write_transaction() as conn:
                for eid, fid, st_val, live_stat, reason, update_post_cols in updates:
                    if update_post_cols and live_stat is not None:
                        conn.execute(
                            """
                            UPDATE undo_ledger
                            SET state = ?,
                                post_path = ?,
                                post_volume_uuid = ?,
                                post_inode = ?,
                                post_size_bytes = ?,
                                post_sha256_head64k = ?,
                                post_mtime_ns = ?,
                                post_tags_json = ?,
                                failure_reason = ?,
                                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                            WHERE entry_id = ?
                            """,
                            (
                                st_val,
                                live_stat.path,
                                live_stat.volume_uuid,
                                live_stat.inode,
                                live_stat.size_bytes,
                                live_stat.sha256_head64k,
                                live_stat.mtime_ns,
                                json.dumps(live_stat.finder_tags, ensure_ascii=False),
                                reason,
                                eid,
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE undo_ledger
                            SET state = ?,
                                failure_reason = ?,
                                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                            WHERE entry_id = ?
                            """,
                            (st_val, reason, eid),
                        )
                    if live_stat is not None and st_val in ("VERIFIED", "ROLLED_BACK"):
                        self._sync_file_row(
                            conn,
                            file_id=fid,
                            current_path=live_stat.path,
                            mtime_ns=live_stat.mtime_ns,
                            tags=list(live_stat.finder_tags),
                        )
                if batch_final == "ROLLED_BACK":
                    conn.execute(
                        """
                        UPDATE action_batches
                        SET status = 'ROLLED_BACK',
                            rolled_back_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                        WHERE batch_id = ?
                        """,
                        (batch_id,),
                    )
                else:
                    conn.execute(
                        "UPDATE action_batches SET status = ? WHERE batch_id = ?",
                        (batch_final, batch_id),
                    )

        return StartupReconciliationReport(
            checked_batches=len(batch_rows),
            verified_ids=verified_ids,
            rolled_back_ids=rolled_back_ids,
            needs_review_ids=needs_review_ids,
        )

    def _measure_path_tree_bytes(self, target: Path) -> int:
        return measure_path_tree_bytes(target, platform=self.platform)[0]

    def _safe_remove_quarantine_entry(self, target: Path, qroot_real: Path) -> tuple[int, bool]:
        """Unlink a verified file/directory strictly inside quarantine_dir without following symlinks."""
        if isinstance(self.platform, InMemoryFakePlatformAdapter):
            st = self._safe_stat(target)
            removed = self.platform.remove_file(target)
            return (max(0, int(st.size_bytes)) if (removed and st is not None) else 0, removed)

        try:
            # Verify parent containment before lstat/unlink
            parent_real = Path(os.path.realpath(str(target.parent)))
            if parent_real != qroot_real and not parent_real.is_relative_to(qroot_real):
                return (0, False)
            st_os = os.lstat(target)
        except OSError:
            return (0, False)

        if stat.S_ISLNK(st_os.st_mode):
            return (0, False)

        if not stat.S_ISDIR(st_os.st_mode):
            size_b = max(0, int(getattr(st_os, "st_blocks", 0) * 512 or st_os.st_size))
            try:
                os.unlink(target)
                return (size_b, True)
            except OSError:
                return (0, False)

        target_real = Path(os.path.realpath(str(target)))
        if target_real == qroot_real or not target_real.is_relative_to(qroot_real):
            return (0, False)

        bytes_freed = 0
        # Bottom-up walk using dir_fd + O_NOFOLLOW containment
        for _root, dirs, files, dir_fd in os.fwalk(str(target_real), topdown=False, follow_symlinks=False):
            for fname in files:
                try:
                    fst = os.lstat(fname, dir_fd=dir_fd)
                    if not stat.S_ISLNK(fst.st_mode) and stat.S_ISREG(fst.st_mode):
                        bytes_freed += max(0, int(getattr(fst, "st_blocks", 0) * 512 or fst.st_size))
                    os.unlink(fname, dir_fd=dir_fd)
                except OSError:
                    continue
            for dname in dirs:
                try:
                    dst = os.lstat(dname, dir_fd=dir_fd)
                    if stat.S_ISLNK(dst.st_mode):
                        os.unlink(dname, dir_fd=dir_fd)
                    else:
                        os.rmdir(dname, dir_fd=dir_fd)
                except OSError:
                    continue
        try:
            os.rmdir(target_real)
            return (bytes_freed, True)
        except OSError:
            return (bytes_freed, False)

    def _probe_quarantine_apfs(self) -> tuple[int | None, bool]:
        try:
            probe_root = self.config.quarantine_dir
            metrics = self.platform.probe_storage_metrics(probe_root)
            snaps = metrics.local_snapshot_names or []
            return (metrics.literal_free_bytes, len(snaps) > 0)
        except Exception:
            return (None, False)

    def _list_unpurged_quarantine_batches(
        self, conn: sqlite3.Connection
    ) -> list[tuple[str, list[str]]]:
        return list_unpurged_quarantine_batches(conn)

    def last_quarantine_effect(self) -> QuarantineEffect | None:
        """Read the last observation without touching the filesystem or probing the volume."""
        with self.db.read_connection() as conn:
            row = conn.execute(
                "SELECT payload_json FROM quarantine_effect WHERE singleton_id = 1"
            ).fetchone()
        if row:
            with contextlib.suppress(ValueError):
                return QuarantineEffect.model_validate_json(row["payload_json"])
        return None

    def _quarantine_device(self) -> int | None:
        try:
            return self.config.quarantine_dir.stat().st_dev
        except OSError:
            return None

    def get_quarantine_status(self) -> QuarantineStatusResponse:
        """Report staged reversible quarantine batches, item counts, byte size, and APFS snapshot presence."""
        with self._quarantine_lock:
            summary = measure_quarantine_staging(
                self.db,
                self.platform,
                self.config.quarantine_dir,
            )
            _, local_snaps = self._probe_quarantine_apfs()
            return QuarantineStatusResponse(
                batch_ids=summary.batch_ids,
                batch_count=summary.batch_count,
                item_count=summary.item_count,
                staged_bytes=summary.staged_bytes,
                local_snapshots_present=local_snaps,
                scan_status=summary.scan_status,
                expired_14d_batch_count=summary.expired_14d_batch_count,
                expired_14d_bytes=summary.expired_14d_bytes,
                oldest_verified_at=summary.oldest_verified_at,
                last_effect=self.last_quarantine_effect(),
            )

    def purge_quarantine(
        self,
        *,
        confirm: bool,
        expected_batch_ids: Sequence[str],
    ) -> QuarantineEmptyResponse:
        """Permanently delete verified quarantine batches after Rule-of-Two confirmation."""
        if not confirm:
            raise ValidationDahriError(
                "복원 대기함을 영구 비우려면 확인이 필요해요.",
                param="confirm",
            )
        with self._quarantine_lock:
            with self.db.write_transaction() as conn:
                busy_row = conn.execute(
                    """
                    SELECT b.batch_id
                    FROM action_batches b
                    JOIN undo_ledger u ON u.batch_id = b.batch_id
                    WHERE b.status IN ('COMMITTING', 'UNDOING')
                      AND u.op_kind = 'quarantine_move'
                    LIMIT 1
                    """
                ).fetchone()
                if busy_row is not None:
                    raise BatchAlreadyCommittingError(
                        "복원 대기함 작업이 진행 중이에요. 잠시 후 다시 시도해 주세요.",
                        details={
                            "subcode": SUBCODE_QUARANTINE_BUSY,
                            "batch_id": str(busy_row["batch_id"]),
                        },
                    )
                batches = self._list_unpurged_quarantine_batches(conn)

            current_ids = [bid for bid, _ in batches]

            if not current_ids:
                _, local_snaps = self._probe_quarantine_apfs()
                return QuarantineEmptyResponse(
                    purged_batch_ids=[],
                    purged_item_count=0,
                    purged_bytes=0,
                    apfs_literal_free_delta_bytes=0,
                    local_snapshots_present=local_snaps,
                    message_ko="지금 비울 수 있는 항목이 없어요.",
                )

            if set(expected_batch_ids) != set(current_ids):
                raise UndoConflictError(
                    "복원 대기함 목록이 바뀌었어요. 최신 상태를 확인한 뒤 다시 시도해 주세요.",
                    details={
                        "subcode": SUBCODE_QUARANTINE_STALE,
                        "current_batch_ids": current_ids,
                    },
                )

            qroot = self.config.quarantine_dir
            qroot_real = Path(os.path.realpath(str(qroot))) if qroot.exists() else qroot
            started_at = datetime.now(UTC)
            device = self._quarantine_device()
            pre_free, local_snaps = self._probe_quarantine_apfs()
            purged_bytes = purged_items = 0
            completed: list[str] = []
            review: list[str] = []
            unconfirmed: list[tuple[str, str]] = []
            for bid, paths in batches:
                failed_before = len(unconfirmed)
                for p_str in paths:
                    try:
                        size, removed = self._safe_remove_quarantine_entry(Path(p_str), qroot_real)
                    except OSError:
                        removed, size = False, 0
                    if removed:
                        purged_bytes += size
                        purged_items += 1
                    else:
                        unconfirmed.append((bid, p_str))
                if len(unconfirmed) > failed_before:
                    # A directory may be partially gone. Neither undo nor retry the batch blindly.
                    review.append(bid)
                    continue
                completed.append(bid)
                # Remove now-empty batch directory under quarantine_dir/<batch_id> if present
                if not isinstance(self.platform, InMemoryFakePlatformAdapter) and qroot.exists():
                    batch_dir = qroot_real / bid
                    try:
                        if batch_dir.is_dir() and not batch_dir.is_symlink():
                            # Prune empty entry_id subdirs then batch_dir
                            for sub in list(batch_dir.iterdir()):
                                if sub.is_dir() and not sub.is_symlink():
                                    with contextlib.suppress(OSError):
                                        sub.rmdir()
                            batch_dir.rmdir()
                    except OSError:
                        pass

            post_free, post_snaps = self._probe_quarantine_apfs()
            if device is None or self._quarantine_device() != device:
                pre_free = post_free = None
            effect = QuarantineEffect(
                status="complete" if not review else "partial" if purged_items else "failed",
                started_at=started_at,
                finished_at=datetime.now(UTC),
                purged_item_count=purged_items,
                failed_item_count=len(unconfirmed),
                purged_bytes=purged_bytes,
                before_free_bytes=pre_free,
                after_free_bytes=post_free,
                local_snapshots_present=local_snaps or post_snaps,
            )
            purged_at = effect.finished_at.isoformat().replace("+00:00", "Z")
            with self.db.write_transaction() as conn:
                conn.executemany(
                    "UPDATE action_batches SET purged_at = ? WHERE batch_id = ?",
                    [(purged_at, bid) for bid in completed],
                )
                # Mark individual failures before changing the batch so mac_care_undo
                # can distinguish this transition from a failed restore.
                conn.executemany(
                    """UPDATE undo_ledger SET state='NEEDS_REVIEW',
                           failure_reason='QUARANTINE_DELETE_UNCONFIRMED'
                       WHERE batch_id=? AND COALESCE(post_path, intended_path)=?
                         AND op_kind='quarantine_move' AND state='VERIFIED'""",
                    unconfirmed,
                )
                conn.executemany(
                    """UPDATE mac_care_items SET status='review', updated_at=?,
                           message='복원 대기함 비우기 결과를 작업 기록에서 확인해 주세요.'
                       WHERE batch_id=?""",
                    [(purged_at, bid) for bid in review],
                )
                conn.executemany(
                    "UPDATE action_batches SET status = 'NEEDS_REVIEW' WHERE batch_id = ?",
                    [(bid,) for bid in review],
                )
                conn.execute(
                    "INSERT OR REPLACE INTO quarantine_effect (singleton_id, payload_json) VALUES (1, ?)",
                    (effect.model_dump_json(exclude={"delta_bytes"}),),
                )

            message = {
                "complete": "복원 대기함을 비웠어요.",
                "partial": "일부 항목을 지우지 못했어요. 작업 기록을 확인해 주세요.",
                "failed": "복원 대기함을 비우지 못했어요. 작업 기록을 확인해 주세요.",
            }[effect.status]
            return QuarantineEmptyResponse(
                purged_batch_ids=completed,
                purged_item_count=purged_items,
                purged_bytes=purged_bytes,
                # Preserve the nonnegative legacy field. New clients use effect.delta_bytes.
                apfs_literal_free_delta_bytes=max(0, effect.delta_bytes or 0),
                local_snapshots_present=effect.local_snapshots_present,
                message_ko=message,
                effect=effect,
            )


__all__ = ["TransactionalLedger"]
