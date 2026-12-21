"""2-phase SQLite plan snapshot store, single-use SHA-256 approval tokens, and audit ledger."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from dahri_core.db.connection import Database
from dahri_core.errors import SUBCODE_TOKEN_INVALID, PolicyDeniedError
from dahri_core.maintenance.schemas import (
    ApprovalTokenGrant,
    MaintenanceAuditEntry,
    MaintenanceDomain,
    ScanStatus,
)

# Older purge records stored the moved size in bytes_reclaimed. Keep their
# regrowth evidence without treating a move as a gain in free space.
AUDIT_SIZE_SQL = """
    CASE WHEN m.domain = 'purge' AND json_valid(m.detail_json)
         THEN COALESCE(json_extract(m.detail_json, '$.bytes_moved'), m.bytes_reclaimed)
         ELSE m.bytes_reclaimed END
"""


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def publish_maintenance_ledger_committed(
    state: Any,
    *,
    domain: str,
    plan_id: str,
    batch_id: str | None = None,
    total_bytes_reclaimed: int = 0,
) -> None:
    """Safely publish `ledger_committed` SSE after maintenance execution (skips test doubles without broadcaster)."""
    broadcaster = getattr(state, "broadcaster", None)
    if broadcaster is None:
        return
    with contextlib.suppress(Exception):
        broadcaster.publish(
            "ledger_committed",
            run_id=batch_id or f"maint-{domain}-{plan_id}",
            data={
                "domain": domain,
                "plan_id": plan_id,
                "batch_id": batch_id,
                "total_bytes_reclaimed": int(total_bytes_reclaimed),
            },
        )


def compute_targets_digest(target_paths: list[str]) -> str:
    canonical = "\n".join(sorted(target_paths))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class MaintenancePlanStore:
    """Persists 2-phase plan snapshots, enforces single-use approval tokens, and logs execution."""

    def __init__(self, db: Database, *, token_ttl_seconds: int = 900) -> None:
        self._db = db
        self._token_ttl_seconds = token_ttl_seconds

    def create_plan(
        self,
        *,
        domain: MaintenanceDomain,
        scan_status: ScanStatus,
        target_paths: list[str],
        payload: dict[str, Any],
        total_bytes: int,
        now: datetime | None = None,
    ) -> tuple[str, ApprovalTokenGrant]:
        issued_at = (now or datetime.now(UTC)).astimezone(UTC)
        expires_at = issued_at + timedelta(seconds=self._token_ttl_seconds)
        plan_id = f"mplan-{domain}-{uuid.uuid4().hex[:12]}"
        raw_token = secrets.token_urlsafe(32)
        token_hash = _hash_token(raw_token)
        digest = compute_targets_digest(target_paths)

        with self._db.write_transaction() as conn:
            # Home previews run on page load. Expired, unclaimed fingerprints
            # have no audit value. Never collect manual plans or ledger history.
            if domain == "clean" and payload.keys() & {"instant_v1", "tool_v1", "ollama_update_v1"}:
                conn.execute(
                    """
                    DELETE FROM maintenance_plans
                    WHERE domain = 'clean' AND consumed_at IS NULL AND expires_at < ?
                      AND batch_id IS NULL AND json_valid(payload_json)
                      AND (json_type(payload_json, '$.instant_v1') = 'array'
                           OR json_type(payload_json, '$.tool_v1') = 'text'
                           OR json_type(payload_json, '$.ollama_update_v1') = 'text')
                      AND NOT EXISTS (SELECT 1 FROM maintenance_audit_log AS audit
                                      WHERE audit.plan_id = maintenance_plans.plan_id)
                    """,
                    (issued_at.isoformat(),),
                )
            conn.execute(
                """
                INSERT INTO maintenance_plans (
                    plan_id, domain, scan_status, targets_digest, payload_json,
                    approval_token_hash, batch_id, created_at, expires_at, consumed_at
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL)
                """,
                (
                    plan_id,
                    domain,
                    scan_status,
                    digest,
                    json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    token_hash,
                    issued_at.isoformat(),
                    expires_at.isoformat(),
                ),
            )

        grant = ApprovalTokenGrant(
            plan_id=plan_id,
            domain=domain,
            token=raw_token,
            targets_digest=digest,
            expires_at=expires_at,
            item_count=len(target_paths),
            total_bytes=total_bytes,
        )
        return plan_id, grant

    def load_plan(self, plan_id: str) -> dict[str, Any] | None:
        with self._db.read_connection() as conn:
            row = conn.execute(
                "SELECT plan_id, domain, scan_status, targets_digest, payload_json, created_at, expires_at, consumed_at, batch_id FROM maintenance_plans WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()
            if row is None:
                return None
            return {
                "plan_id": row[0],
                "domain": row[1],
                "scan_status": row[2],
                "targets_digest": row[3],
                "payload": json.loads(row[4]),
                "created_at": row[5],
                "expires_at": row[6],
                "consumed_at": row[7],
                "batch_id": row[8],
            }

    def claim_approval_token(
        self,
        *,
        plan_id: str,
        domain: MaintenanceDomain,
        approval_token: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Atomically verify SHA-256 token & expiry and stamp `consumed_at` before OS mutations."""
        claim_time = (now or datetime.now(UTC)).astimezone(UTC)
        provided_hash = _hash_token(approval_token)
        with self._db.write_transaction() as conn:
            row = conn.execute(
                """
                SELECT domain, scan_status, targets_digest, payload_json,
                       approval_token_hash, expires_at, consumed_at
                FROM maintenance_plans
                WHERE plan_id = ?
                """,
                (plan_id,),
            ).fetchone()
            if row is None:
                raise PolicyDeniedError(
                    "승인하려는 실행 계획을 찾을 수 없어요. 새로 미리보기를 만들어 주세요.",
                    param="plan_id",
                    details={"subcode": SUBCODE_TOKEN_INVALID},
                )
            stored_domain, scan_status, targets_digest, payload_json, stored_hash, expires_iso, consumed_at = row
            if stored_domain != domain:
                raise PolicyDeniedError(
                    "요청한 작업 종류와 계획이 일치하지 않아요.",
                    param="plan_id",
                    details={"subcode": SUBCODE_TOKEN_INVALID},
                )
            if not hmac.compare_digest(provided_hash, stored_hash):
                raise PolicyDeniedError(
                    "승인 토큰이 올바르지 않아요.",
                    param="approval_token",
                    details={"subcode": SUBCODE_TOKEN_INVALID},
                )
            if consumed_at is not None:
                raise PolicyDeniedError(
                    "이미 사용한 승인 토큰이에요. 새로 미리보기를 실행해 주세요.",
                    param="approval_token",
                    details={"subcode": SUBCODE_TOKEN_INVALID},
                )
            if datetime.fromisoformat(expires_iso) < claim_time:
                raise PolicyDeniedError(
                    "미리보기 승인 유효 시간(15분)이 지났어요. 다시 확인해 주세요.",
                    param="approval_token",
                    details={"subcode": SUBCODE_TOKEN_INVALID},
                )
            cur = conn.execute(
                """
                UPDATE maintenance_plans
                SET consumed_at = ?
                WHERE plan_id = ? AND consumed_at IS NULL
                """,
                (claim_time.isoformat(), plan_id),
            )
            if cur.rowcount != 1:
                raise PolicyDeniedError(
                    "이미 처리 중인 승인 계획이에요.",
                    param="plan_id",
                    details={"subcode": SUBCODE_TOKEN_INVALID},
                )
            return {
                "plan_id": plan_id,
                "domain": stored_domain,
                "scan_status": scan_status,
                "targets_digest": targets_digest,
                "payload": json.loads(payload_json),
            }

    def attach_batch_id(self, *, plan_id: str, batch_id: str) -> None:
        """Attach committed `action_batches.batch_id` AFTER `stage_batch`/`commit_batch` succeeds."""
        with self._db.write_transaction() as conn:
            conn.execute(
                "UPDATE maintenance_plans SET batch_id = ? WHERE plan_id = ?",
                (batch_id, plan_id),
            )

    def record_audit_entry(
        self,
        *,
        plan_id: str,
        domain: MaintenanceDomain,
        action_id: str,
        target_path: str,
        outcome: str,
        bytes_reclaimed: int = 0,
        trash_path: str | None = None,
        batch_id: str | None = None,
        error_code: str | None = None,
        detail: dict[str, Any] | None = None,
        executed_at: datetime | None = None,
    ) -> str:
        audit_id = f"maudit-{uuid.uuid4().hex[:12]}"
        ts = (executed_at or datetime.now(UTC)).astimezone(UTC).isoformat()
        with self._db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO maintenance_audit_log (
                    audit_id, plan_id, domain, action_id, target_path,
                    outcome, bytes_reclaimed, trash_path, batch_id,
                    error_code, detail_json, executed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    audit_id,
                    plan_id,
                    domain,
                    action_id,
                    target_path,
                    outcome,
                    int(bytes_reclaimed),
                    trash_path,
                    batch_id,
                    error_code,
                    json.dumps(detail or {}, ensure_ascii=False, sort_keys=True),
                    ts,
                ),
            )
        return audit_id

    def list_audit_entries(self, *, limit: int = 50) -> tuple[list[MaintenanceAuditEntry], int]:
        safe_limit = max(1, min(int(limit), 200))
        with self._db.read_connection() as conn:
            total_row = conn.execute("SELECT COUNT(*) FROM maintenance_audit_log").fetchone()
            total_count = int(total_row[0]) if total_row else 0
            rows = conn.execute(
                f"""
                SELECT audit_id, plan_id, domain, action_id, target_path, outcome,
                       {AUDIT_SIZE_SQL}, trash_path, batch_id, error_code, executed_at
                FROM maintenance_audit_log m
                ORDER BY executed_at DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        entries = [
            MaintenanceAuditEntry(
                audit_id=r[0],
                plan_id=r[1],
                domain=r[2],
                action_id=r[3],
                target_path=r[4],
                outcome=r[5],
                bytes_reclaimed=0 if r[2] == "purge" else int(r[6]),
                bytes_moved=int(r[6]) if r[2] == "purge" else None,
                trash_path=r[7],
                batch_id=r[8],
                error_code=r[9],
                executed_at=datetime.fromisoformat(r[10]),
            )
            for r in rows
        ]
        return entries, total_count
