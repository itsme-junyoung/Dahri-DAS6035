"""Read-only hints for W1 screenshot moves, counted once per local approval day."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel

from dahri_core import product_scope
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.onboarding.sample_seed import SAMPLE_PROMPT_HASH
from dahri_core.schemas import CanonicalDestId
from dahri_core.steward.agent_paths import agent_data_roots, in_agent_data
from dahri_core.steward.personal_files import _name_matches, allowed_capture_scope


class ScreenshotHint(BaseModel):
    plan_id: str
    action_id: str
    destination_root_id: CanonicalDestId
    approval_dates: list[str]


class ScreenshotHabits(BaseModel):
    enabled: bool
    suggestions: list[ScreenshotHint]


# Match each verified move to the exact approved action by its ledger sequence.
# Use the approval time, not the scan or commit date. SQLite localtime follows macOS.
_HISTORY = """
    SELECT l.pre_path, l.post_path,
           date(b.approval_proof_json ->> 'approved_at', 'localtime') AS day,
           json_extract(b.plan_json,
               '$.actions[' || l.seq_in_batch || '].destination_root_id') AS dest
    FROM action_batches b JOIN undo_ledger l USING (batch_id)
    WHERE b.status = 'VERIFIED' AND b.approved_by = 'user' AND b.rolled_back_at IS NULL
      AND b.prompt_hash != ? AND b.trigger_kind != 'storage_xray'
      AND json_valid(b.approval_proof_json) AND json_valid(b.plan_json)
      AND b.approval_proof_json ->> 'actor' = 'user'
      AND b.approval_proof_json ->> 'plan_id' = b.plan_id
      AND day >= date('now','localtime','-29 days')
      AND julianday(b.approval_proof_json ->> 'approved_at') <= julianday('now')
      AND l.entry_kind = 'file' AND l.state = 'VERIFIED' AND l.post_path = l.intended_path
      AND l.op_kind IN ('move_rename', 'tag_and_move_rename')
      AND json_extract(b.plan_json, '$.actions[' || l.seq_in_batch || '].source_path') = l.pre_path
      AND json_extract(b.plan_json, '$.actions[' || l.seq_in_batch || '].op') = l.op_kind
"""

_PENDING = """
    SELECT b.plan_id, a.value ->> 'action_id' AS action_id, f.current_path
    FROM action_batches b, json_each(b.plan_json, '$.actions') a
    JOIN files f ON f.file_id = a.value ->> 'source_file_id'
    WHERE b.status = 'AWAITING_APPROVAL' AND b.prompt_hash != ? AND b.trigger_kind != 'storage_xray'
      AND b.verdict_json ->> 'decision' = 'REQUIRE_APPROVAL'
      AND a.value ->> 'op' IN ('move_rename', 'tag_and_move_rename')
      AND f.is_stale = 0 AND f.is_purged = 0 AND f.is_dataless = 0 AND f.contains_pii = 0
      AND f.current_path = a.value ->> 'source_path'
      AND f.inode = a.value ->> 'expected_inode' AND f.volume_uuid = a.value ->> 'expected_volume_uuid'
      AND f.size_bytes = a.value ->> 'expected_size_bytes' AND f.mtime_ns = a.value ->> 'expected_mtime_ns'
"""


def screenshot_habits(db: Database, config: DahriConfig) -> ScreenshotHabits:
    result = ScreenshotHabits(enabled=product_scope.SCREENSHOTS and config.screenshot_habits_enabled, suggestions=[])
    if not result.enabled:
        return result

    with db.read_connection() as conn:
        pending = [
            r
            for r in conn.execute(_PENDING, (SAMPLE_PROMPT_HASH,))
            if _name_matches(r["current_path"])
        ]
        if not pending:
            return result
        days: dict[Path, dict[str, set[CanonicalDestId]]] = defaultdict(lambda: defaultdict(set))
        for row in conn.execute(_HISTORY, (SAMPLE_PROMPT_HASH,)):
            source, target = Path(row["pre_path"]), Path(row["post_path"])
            dest = row["dest"]
            if (
                dest in config.canonical_destinations
                and target.is_relative_to(config.canonical_destinations[dest])
                and source.parent != target.parent
                and _name_matches(str(source))
            ):
                days[source.parent][row["day"]].add(dest)

    private = agent_data_roots()
    for row in pending:
        path = Path(row["current_path"])
        choices = days.get(path.parent, {})
        recent = sorted(choices, reverse=True)[:3]
        if len(recent) != 3:
            continue
        destinations = set.union(*(choices[d] for d in recent))
        if (
            len(destinations) != 1
            or not any(path.is_relative_to(root) for root in config.w1_managed_roots)
            or path.is_relative_to(config.sample_inbox_dir)
            or in_agent_data(path, private)
            or not allowed_capture_scope(path, config)
        ):
            continue
        result.suggestions.append(
            ScreenshotHint(
                plan_id=row["plan_id"],
                action_id=row["action_id"],
                destination_root_id=destinations.pop(),
                approval_dates=recent,
            )
        )
    return result
