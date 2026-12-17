"""Domain-layer shared W3 / Proactive Steward quarantine plan builder.

Imported downward by both `api/routes_w2_w3.py` (`POST /storage/quarantine-plan`) and
`steward/recipes.py` (`path_quarantine`) so there is zero `steward -> api` dependency.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from dahri_core.errors import SUBCODE_RECIPE_ANCHOR_DRIFT, PolicyDeniedError, ToctouAnchorDriftError
from dahri_core.maintenance.schemas import MaintenanceScope
from dahri_core.ports.platform import PlatformAdapter
from dahri_core.schemas import ActionBatchPlan, FileAnchorStat, PolicyVerdict, ProposedAction
from dahri_core.steward.agent_paths import overlaps_agent_data

if TYPE_CHECKING:
    from dahri_core.policy.broker import PolicyBroker


@dataclass(frozen=True)
class QuarantinePlanResult:
    """Built L3 `quarantine_move` plan, its PolicyBroker verdict, and the anchors it was bound to."""

    plan: ActionBatchPlan
    verdict: PolicyVerdict
    anchors: tuple[FileAnchorStat, ...]


def infer_entry_kind(anchor: FileAnchorStat) -> Literal["file", "directory"]:
    """Directories carry no head hash; dataless iCloud placeholders are still files."""
    return "directory" if anchor.sha256_head64k is None and not anchor.is_dataless else "file"


def _anchor_key(path: str | Path) -> str:
    return str(Path(path).expanduser())


def build_quarantine_plan(
    paths: Sequence[str],
    *,
    platform: PlatformAdapter,
    policy: PolicyBroker,
    extra_allowed_quarantine_roots: Collection[str | Path] = (),
    ephemeral_expired_paths: Collection[str | Path] = (),
    reason_note: str | None = None,
    preview_anchors: Sequence[FileAnchorStat] | None = None,
    maintenance_scope: MaintenanceScope = "default",
) -> QuarantinePlanResult:
    """Build + validate an L3 `quarantine_move` ActionBatchPlan.

    - Without `preview_anchors` every path is freshly stat'ed (W3 quarantine-plan flow).
    - With `preview_anchors` (Steward `/run`), `ProposedAction.expected_*` is populated from the
      anchors captured at preview time, so any change since preview makes `validate_plan()`
      deny with `E_TOCTOU_ANCHOR_DRIFT`. A path with no matching preview anchor raises
      `ToctouAnchorDriftError(subcode=E_RECIPE_ANCHOR_DRIFT)` immediately.
    """
    anchors_by_path: dict[str, FileAnchorStat] | None = None
    if preview_anchors is not None:
        anchors_by_path = {_anchor_key(a.path): a for a in preview_anchors}

    actions: list[ProposedAction] = []
    bound_anchors: list[FileAnchorStat] = []
    for raw_path in paths:
        p = Path(raw_path).expanduser()
        if overlaps_agent_data(p):
            raise PolicyDeniedError("코딩 도구 데이터가 포함되어 비울 수 없어요.", param="paths")
        if anchors_by_path is not None:
            anchor = anchors_by_path.get(_anchor_key(p))
            if anchor is None:
                raise ToctouAnchorDriftError(
                    f"No preview anchor bound for quarantine target: {p}",
                    param="paths",
                    details={"subcode": SUBCODE_RECIPE_ANCHOR_DRIFT},
                )
        else:
            anchor = platform.stat_identity(p)
        bound_anchors.append(anchor)
        actions.append(
            ProposedAction(
                action_id=f"qact-{uuid.uuid4().hex[:8]}",
                op="quarantine_move",
                entry_kind=infer_entry_kind(anchor),
                source_file_id=None,
                source_path=anchor.path,
                expected_volume_uuid=anchor.volume_uuid,
                expected_inode=anchor.inode,
                expected_sha256_head64k=anchor.sha256_head64k,
                expected_size_bytes=anchor.size_bytes,
                expected_mtime_ns=anchor.mtime_ns,
                destination_root_id=None,
                relative_subpath=None,
                new_basename=None,
                finder_tags=[],
                evidence_summary=(reason_note or f"W3 L3 quarantine candidate: {p.name}")[:240],
            )
        )

    plan = ActionBatchPlan(
        plan_id=f"P-Q-{uuid.uuid4().hex[:8]}",
        policy_version="1.0",
        routing_pattern="DIRECT_1TURN",
        autonomy_tier_requested="L3",
        actions=actions,
    )
    verdict = policy.validate_plan(
        plan,
        ephemeral_expired_paths=ephemeral_expired_paths,
        extra_allowed_quarantine_roots=extra_allowed_quarantine_roots,
        maintenance_scope=maintenance_scope,
    )
    return QuarantinePlanResult(plan=plan, verdict=verdict, anchors=tuple(bound_anchors))


__all__ = ["QuarantinePlanResult", "build_quarantine_plan", "infer_entry_kind"]
