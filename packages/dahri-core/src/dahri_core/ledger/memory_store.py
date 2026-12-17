"""SQLite-backed Scoped Episodic Memory (T04) & AI-to-Rule Graduation Engine (T05) implementing P3."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from dahri_core.db.connection import Database
from dahri_core.errors import SUBCODE_NOT_FOUND, PolicyDeniedError, ValidationDahriError
from dahri_core.ledger.graduation import (
    normalize_ext,
    normalize_keyword,
    normalize_nfc,
    normalize_posix_path,
    path_is_within_root,
    render_rule_yaml_preview,
    rule_matches_observation,
    synthesize_rule_candidates,
    validate_raw_rule_payload,
    validate_safe_rename_template,
)
from dahri_core.schemas import (
    ActiveYamlRule,
    ArtifactObservation,
    GraduatedRuleCandidate,
    GraduatedRuleMatch,
    ScopedCorrectionInput,
    ScopedMemory,
)

_SCOPE_PRECEDENCE: dict[str, int] = {
    "file": 0,
    "folder_project": 1,
    "global": 2,
}


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    normalized = raw.replace("Z", "+00:00")
    return datetime.fromisoformat(normalized)


def _row_to_scoped_memory(row: sqlite3.Row) -> ScopedMemory:
    correction = ScopedCorrectionInput.model_validate_json(str(row["correction_json"]))
    created_at = _parse_iso_dt(str(row["created_at"])) or datetime.now(UTC)
    return ScopedMemory(
        memory_id=str(row["memory_id"]),
        scope=row["scope"],
        scope_key=str(row["scope_key"]),
        correction=correction,
        hit_count=int(row["hit_count"]),
        created_at=created_at,
    )


def _row_to_active_rule(row: sqlite3.Row) -> ActiveYamlRule:
    spec = validate_raw_rule_payload(json.loads(str(row["rule_json"])))
    status = row["status"]
    return ActiveYamlRule(
        rule_id=str(row["rule_id"]),
        status=status,
        spec=spec,
        yaml_preview=render_rule_yaml_preview(spec, status=str(status)),
        approved_at=_parse_iso_dt(row["approved_at"]),
    )


def _row_to_candidate(row: sqlite3.Row) -> GraduatedRuleCandidate:
    spec = validate_raw_rule_payload(json.loads(str(row["rule_json"])))
    return GraduatedRuleCandidate(
        rule_id=str(row["rule_id"]),
        support_count=int(row["support_count"]),
        spec=spec,
        yaml_preview=render_rule_yaml_preview(spec, status=str(row["status"])),
        regression_checked=bool(row["regression_checked"]),
        regression_fp_count=int(row["regression_fp_count"]),
    )


class SqliteMemoryRuleEngine:
    """SQLite WAL implementation of P3 MemoryRulePort (Agent D scoped memory + Tier 0 rules)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    # --- Scoped Episodic Memory (T04) ---

    def record_scoped_correction(
        self,
        correction: ScopedCorrectionInput,
        *,
        is_rejection: bool = False,
        expires_at: str | None = None,
    ) -> ScopedMemory:
        """Persist a scoped user correction (or historical rejection) into `episodic_memories`."""
        validate_safe_rename_template(correction.rename_template)
        memory_id = f"mem-{uuid4().hex[:12]}"
        created_iso = _utc_now_iso()

        if correction.scope == "folder_project":
            raw_key = correction.scope_key.strip()
            norm_scope_key = (
                normalize_posix_path(raw_key)
                if ("/" in raw_key or raw_key.startswith("~"))
                else normalize_nfc(raw_key)
            )
        elif correction.scope == "file":
            norm_scope_key = normalize_nfc(correction.scope_key.strip() or correction.file_id)
        else:
            norm_scope_key = normalize_nfc(correction.scope_key.strip() or "global")

        pattern_payload = {
            "file_id": correction.file_id,
            "source_root": normalize_posix_path(correction.source_root)
            if correction.source_root.strip()
            else "",
            "ext": normalize_ext(correction.ext),
            "ocr_keywords": [normalize_nfc(k).strip() for k in correction.ocr_keywords if k.strip()],
            "is_rejection": bool(is_rejection),
        }

        with self._db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO episodic_memories (
                    memory_id, scope, scope_key, pattern_json, correction_json,
                    evidence_note, hit_count, is_active, expires_at, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?, ?)
                """,
                (
                    memory_id,
                    correction.scope,
                    norm_scope_key,
                    json.dumps(pattern_payload, ensure_ascii=False),
                    correction.model_dump_json(),
                    correction.evidence_note,
                    expires_at,
                    created_iso,
                ),
            )

        return ScopedMemory(
            memory_id=memory_id,
            scope=correction.scope,
            scope_key=norm_scope_key,
            correction=correction,
            hit_count=1,
            created_at=_parse_iso_dt(created_iso) or datetime.now(UTC),
        )

    def record_user_correction(self, correction: ScopedCorrectionInput) -> str:
        """P3 MemoryRulePort method: persist correction and return its memory_id."""
        return self.record_scoped_correction(correction, is_rejection=False).memory_id

    def record_rejection(self, correction: ScopedCorrectionInput) -> ScopedMemory:
        """Persist a historical user rejection for T05 rule graduation FP regression checking."""
        return self.record_scoped_correction(correction, is_rejection=True)

    def revoke_memory(self, memory_id: str) -> bool:
        """Soft-revoke an episodic memory so it is excluded from future recall and graduation."""
        with self._db.write_transaction() as conn:
            cur = conn.execute(
                "UPDATE episodic_memories SET is_active = 0 WHERE memory_id = ? AND is_active = 1",
                (memory_id,),
            )
            return cur.rowcount > 0

    def list_active_memories(self) -> list[ScopedMemory]:
        """List active non-expired non-rejection episodic memories with 6-tuple graduation support_progress."""
        now_iso = _utc_now_iso()
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT memory_id, scope, scope_key, pattern_json, correction_json,
                       evidence_note, hit_count, is_active, expires_at, created_at
                FROM episodic_memories
                WHERE is_active = 1
                  AND (expires_at IS NULL OR expires_at > ?)
                ORDER BY created_at DESC, memory_id ASC
                """,
                (now_iso,),
            ).fetchall()

        GroupKey = tuple[
            str,
            Literal["write_tags", "rename", "tag_and_move_rename"],
            str | None,
            str | None,
            tuple[str, ...],
            str | None,
        ]
        parsed_rows: list[tuple[sqlite3.Row, ScopedCorrectionInput, GroupKey]] = []
        distinct_files_by_group: dict[GroupKey, set[str]] = defaultdict(set)

        for row in rows:
            pattern: dict[str, Any] = json.loads(str(row["pattern_json"]))
            if pattern.get("is_rejection"):
                continue
            corr = ScopedCorrectionInput.model_validate_json(str(row["correction_json"]))
            ext_norm = normalize_ext(corr.ext)
            try:
                rename_tpl = validate_safe_rename_template(corr.rename_template)
            except ValidationDahriError:
                rename_tpl = None
            action_op: Literal["write_tags", "rename", "tag_and_move_rename"]
            if corr.target_dest_id is not None:
                action_op = "tag_and_move_rename"
            elif rename_tpl is not None:
                action_op = "rename"
            else:
                action_op = "write_tags"
            subpath = (
                None
                if action_op == "rename"
                else (normalize_nfc(corr.relative_subpath) if corr.relative_subpath else None)
            )
            tags = tuple(sorted({normalize_nfc(t).strip() for t in corr.tags if t.strip()}))
            group_key: GroupKey = (
                ext_norm,
                action_op,
                corr.target_dest_id,
                subpath,
                tags,
                rename_tpl,
            )
            distinct_files_by_group[group_key].add(corr.file_id)
            parsed_rows.append((row, corr, group_key))

        memories: list[ScopedMemory] = []
        for row, corr, group_key in parsed_rows:
            support = max(1, min(3, len(distinct_files_by_group[group_key])))
            created_at = _parse_iso_dt(str(row["created_at"])) or datetime.now(UTC)
            memories.append(
                ScopedMemory(
                    memory_id=str(row["memory_id"]),
                    scope=row["scope"],
                    scope_key=str(row["scope_key"]),
                    correction=corr,
                    hit_count=int(row["hit_count"]),
                    created_at=created_at,
                    support_progress=support,
                )
            )
        return memories

    def recall_memories(
        self,
        obs: ArtifactObservation,
        *,
        limit: int = 5,
    ) -> list[ScopedMemory]:
        """Recall active non-expired episodic memories with strict file > folder_project > global isolation."""
        if limit <= 0:
            return []

        now_iso = _utc_now_iso()
        obs_file_id = obs.anchor.file_id
        obs_path = normalize_posix_path(obs.anchor.path)
        obs_parent_name = normalize_nfc(Path(obs_path).parent.name)
        obs_ext = normalize_ext(obs.ext)
        obs_haystack = normalize_keyword(
            f"{obs.anchor.basename_nfc}\n{obs.ocr_text}\n{obs.vlm_summary}"
        )

        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT memory_id, scope, scope_key, pattern_json, correction_json,
                       evidence_note, hit_count, is_active, expires_at, created_at
                FROM episodic_memories
                WHERE is_active = 1
                  AND (expires_at IS NULL OR expires_at > ?)
                ORDER BY created_at DESC, memory_id ASC
                """,
                (now_iso,),
            ).fetchall()

        matched: list[tuple[int, int, int, str, ScopedMemory]] = []
        for row in rows:
            pattern: dict[str, Any] = json.loads(str(row["pattern_json"]))
            if pattern.get("is_rejection"):
                continue

            scope = str(row["scope"])
            scope_key = str(row["scope_key"])
            pat_file_id = str(pattern.get("file_id", ""))
            pat_ext = normalize_ext(str(pattern.get("ext", "")))
            pat_kws = [normalize_keyword(str(k)) for k in pattern.get("ocr_keywords", []) if str(k).strip()]

            kw_hits = sum(1 for kw in pat_kws if kw in obs_haystack)

            if scope == "file":
                # Strict T04 file-scope isolation: MUST match exact file_id, ZERO cross-file leakage!
                if not obs_file_id:
                    continue
                if scope_key != obs_file_id and pat_file_id != obs_file_id:
                    continue
            elif scope in ("folder_project", "global"):
                if scope == "folder_project":
                    if "/" in scope_key:
                        if not path_is_within_root(obs_path, scope_key):
                            continue
                    elif normalize_nfc(scope_key) != obs_parent_name:
                        continue
                if pat_ext and pat_ext != obs_ext:
                    continue
                if pat_kws and kw_hits == 0:
                    continue
            else:
                continue

            mem = _row_to_scoped_memory(row)
            matched.append(
                (
                    _SCOPE_PRECEDENCE[scope],
                    -kw_hits,
                    -mem.hit_count,
                    str(row["created_at"]),
                    mem,
                )
            )

        matched.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
        return [item[4] for item in matched[:limit]]

    def retrieve_scoped_memories(
        self,
        obs: ArtifactObservation,
        *,
        limit: int = 8,
    ) -> list[ScopedMemory]:
        """P3 MemoryRulePort method delegating to strict 3-tier `recall_memories`."""
        return self.recall_memories(obs, limit=limit)

    # --- Tier 0 Rule Matching & Graduation (T05) ---

    def match_tier0_rule(self, obs: ArtifactObservation) -> GraduatedRuleMatch | None:
        """Evaluate ONLY ACTIVE graduated rules for 0-token DIRECT_RULE routing."""
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT rule_id, rule_json
                FROM graduated_rules
                WHERE status = 'ACTIVE'
                ORDER BY support_count DESC, approved_at DESC, rule_id ASC
                """
            ).fetchall()

        for row in rows:
            try:
                spec = validate_raw_rule_payload(json.loads(str(row["rule_json"])))
            except (ValidationDahriError, ValueError):
                continue
            if rule_matches_observation(spec, obs):
                return GraduatedRuleMatch(rule_id=str(row["rule_id"]), spec=spec)
        return None

    def propose_graduations(self, min_support: int = 3) -> list[GraduatedRuleCandidate]:
        """Synthesize N>=min_support rule candidates, run FP regression check, and persist CANDIDATE rows."""
        now_iso = _utc_now_iso()
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT pattern_json, correction_json
                FROM episodic_memories
                WHERE is_active = 1
                  AND (expires_at IS NULL OR expires_at > ?)
                ORDER BY created_at ASC, memory_id ASC
                """,
                (now_iso,),
            ).fetchall()

        positives: list[ScopedCorrectionInput] = []
        rejections: list[ScopedCorrectionInput] = []
        for row in rows:
            pattern = json.loads(str(row["pattern_json"]))
            corr = ScopedCorrectionInput.model_validate_json(str(row["correction_json"]))
            if pattern.get("is_rejection"):
                rejections.append(corr)
            else:
                positives.append(corr)

        synthesized = synthesize_rule_candidates(positives, rejections, min_support=min_support)
        if not synthesized:
            return self.list_candidates()

        with self._db.write_transaction() as conn:
            for cand in synthesized:
                existing = conn.execute(
                    "SELECT status FROM graduated_rules WHERE rule_id = ?",
                    (cand.rule_id,),
                ).fetchone()
                if existing is None:
                    conn.execute(
                        """
                        INSERT INTO graduated_rules (
                            rule_id, status, support_count, rule_json,
                            regression_checked, regression_fp_count, approved_at, created_at
                        )
                        VALUES (?, 'CANDIDATE', ?, ?, ?, ?, NULL, ?)
                        """,
                        (
                            cand.rule_id,
                            cand.support_count,
                            cand.spec.model_dump_json(),
                            1 if cand.regression_checked else 0,
                            cand.regression_fp_count,
                            now_iso,
                        ),
                    )
                elif str(existing["status"]) == "CANDIDATE":
                    conn.execute(
                        """
                        UPDATE graduated_rules
                        SET support_count = ?,
                            rule_json = ?,
                            regression_checked = ?,
                            regression_fp_count = ?
                        WHERE rule_id = ?
                        """,
                        (
                            cand.support_count,
                            cand.spec.model_dump_json(),
                            1 if cand.regression_checked else 0,
                            cand.regression_fp_count,
                            cand.rule_id,
                        ),
                    )
                # Preserve existing ACTIVE / DISABLED / REJECTED human decisions

        return self.list_candidates()

    def evaluate_graduation_candidates(self) -> list[GraduatedRuleCandidate]:
        """P3 MemoryRulePort method: propose candidates with canonical N >= 3 threshold."""
        return self.propose_graduations(min_support=3)

    def transition_rule_status(
        self,
        rule_id: str,
        action: Literal["approve", "reject", "disable", "enable"],
    ) -> ActiveYamlRule:
        """Transition a graduated rule enforcing valid state transitions and FP==0 promotion gate."""
        with self._db.write_transaction() as conn:
            row = conn.execute(
                """
                SELECT rule_id, status, support_count, rule_json,
                       regression_checked, regression_fp_count, approved_at
                FROM graduated_rules
                WHERE rule_id = ?
                """,
                (rule_id,),
            ).fetchone()
            if row is None:
                raise ValidationDahriError(
                    f"Graduated rule not found: {rule_id!r}",
                    param="rule_id",
                    details={"subcode": SUBCODE_NOT_FOUND},
                )

            current_status = str(row["status"])
            fp_count = int(row["regression_fp_count"])
            reg_checked = bool(row["regression_checked"])
            spec = validate_raw_rule_payload(json.loads(str(row["rule_json"])))

            target_status: Literal["ACTIVE", "DISABLED", "REJECTED"]
            approved_at_iso: str | None = row["approved_at"]

            if action == "approve":
                if current_status != "CANDIDATE":
                    raise ValidationDahriError(
                        f"Cannot approve rule {rule_id!r} from status {current_status!r} (must be CANDIDATE)",
                        param="action",
                    )
                if not reg_checked or fp_count > 0:
                    raise PolicyDeniedError(
                        f"Cannot approve rule {rule_id!r}: historical rejection false-positive regression check failed (checked={reg_checked}, fp={fp_count})",
                        param="rule_id",
                        details={"regression_checked": reg_checked, "regression_fp_count": fp_count},
                    )
                target_status = "ACTIVE"
                approved_at_iso = _utc_now_iso()
            elif action == "reject":
                if current_status != "CANDIDATE":
                    raise ValidationDahriError(
                        f"Cannot reject rule {rule_id!r} from status {current_status!r} (must be CANDIDATE)",
                        param="action",
                    )
                target_status = "REJECTED"
            elif action == "disable":
                if current_status != "ACTIVE":
                    raise ValidationDahriError(
                        f"Cannot disable rule {rule_id!r} from status {current_status!r} (must be ACTIVE)",
                        param="action",
                    )
                target_status = "DISABLED"
            elif action == "enable":
                if current_status != "DISABLED":
                    raise ValidationDahriError(
                        f"Cannot enable rule {rule_id!r} from status {current_status!r} (must be DISABLED)",
                        param="action",
                    )
                if not reg_checked or fp_count > 0:
                    raise PolicyDeniedError(
                        f"Cannot enable rule {rule_id!r}: false-positive regression count is {fp_count}",
                        param="rule_id",
                    )
                target_status = "ACTIVE"
                if approved_at_iso is None:
                    approved_at_iso = _utc_now_iso()
            else:
                raise ValidationDahriError(f"Unsupported rule action: {action!r}", param="action")

            conn.execute(
                """
                UPDATE graduated_rules
                SET status = ?, approved_at = ?
                WHERE rule_id = ?
                """,
                (target_status, approved_at_iso, rule_id),
            )

        return ActiveYamlRule(
            rule_id=rule_id,
            status=target_status,
            spec=spec,
            yaml_preview=render_rule_yaml_preview(spec, status=target_status),
            approved_at=_parse_iso_dt(approved_at_iso),
        )

    def list_rules(
        self,
        *,
        status: Literal["ACTIVE", "DISABLED", "REJECTED"] | None = None,
    ) -> list[ActiveYamlRule]:
        """List non-candidate graduated rules (ACTIVE, DISABLED, REJECTED) for CLI/UI/PolicyBroker."""
        with self._db.read_connection() as conn:
            if status is not None:
                rows = conn.execute(
                    """
                    SELECT rule_id, status, rule_json, approved_at
                    FROM graduated_rules
                    WHERE status = ?
                    ORDER BY approved_at DESC, rule_id ASC
                    """,
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT rule_id, status, rule_json, approved_at
                    FROM graduated_rules
                    WHERE status IN ('ACTIVE', 'DISABLED', 'REJECTED')
                    ORDER BY approved_at DESC, rule_id ASC
                    """
                ).fetchall()
        return [_row_to_active_rule(row) for row in rows]

    def list_candidates(self) -> list[GraduatedRuleCandidate]:
        """List all pending CANDIDATE graduated rules."""
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT rule_id, status, support_count, rule_json,
                       regression_checked, regression_fp_count
                FROM graduated_rules
                WHERE status = 'CANDIDATE'
                ORDER BY support_count DESC, rule_id ASC
                """
            ).fetchall()
        return [_row_to_candidate(row) for row in rows]


__all__ = ["SqliteMemoryRuleEngine"]
