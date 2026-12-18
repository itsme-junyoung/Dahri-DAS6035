"""Read-only screenshot previews and explicit, selection-bound WAL approvals."""

from __future__ import annotations

import asyncio
import hmac
import json
import secrets
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from dahri_core import product_scope
from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.errors import (
    SUBCODE_NOT_FOUND,
    SUBCODE_PATH_COLLISION,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.ledger.wal_ledger import PreparedEntry, SelectionReservation
from dahri_core.schemas import (
    ActionBatchPlan,
    ApprovalProof,
    BatchCommitResult,
    CanonicalDestId,
    PersonalGroup,
    PersonalReviewItem,
    ProposedAction,
)
from dahri_core.steward.personal import personal_candidate
from dahri_core.steward.personal_files import selection_is_current

router = APIRouter(prefix="/api/v1/steward/insights/{insight_id}/selection", tags=["steward"])
AuthState = Annotated[DahriAppState, Depends(require_auth)]
# A preview grants no durable permission. Restarting the daemon invalidates all tokens.
_PREVIEW_KEY = secrets.token_bytes(32)


class SelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_keys: list[str] = Field(min_length=1, max_length=20)
    displayed_keys: list[str] | None = Field(default=None, min_length=1, max_length=20)
    keep_original_name: bool = False
    destination_root_id: CanonicalDestId | None = None


class SelectionCommitRequest(SelectionRequest):
    batch_id: str = Field(pattern=r"^B-[a-f0-9]{32}$")
    preview_token: str = Field(pattern=r"^[a-f0-9]{64}$")


class SelectionPreviewItem(BaseModel):
    key: str
    file_id: str
    source: str
    target: str
    previous_tags: list[str]
    tags: list[str]


class SelectionPreview(BaseModel):
    batch_id: str
    preview_token: str
    items: list[SelectionPreviewItem]


class SelectionStatus(BaseModel):
    batch_id: str
    status: Literal["COMMITTING", "VERIFIED", "FAILED", "NEEDS_REVIEW", "UNDOING", "ROLLED_BACK"]


def _changed() -> ToctouAnchorDriftError:
    return ToctouAnchorDriftError("선택한 파일이나 이동 조건이 바뀌었어요. 다시 확인해 주세요.")


def eligible_items(state: DahriAppState, insight_id: str) -> list[PersonalReviewItem]:
    """Use the exact same immutable observation keys as the two review surfaces."""
    review = state.steward_service.review_personal(insight_id)
    return [i for i in review.items if i.eligible]


def _token(
    insight_id: str,
    body: SelectionRequest,
    batch_id: str,
    sources: tuple[sqlite3.Row, ...],
    prepared: list[PreparedEntry],
) -> str:
    # Bind all affected source plans, even the actions that will remain pending.
    for entry in prepared:
        target = Path(entry.intended_path)
        source = Path(entry.pre_stat.path)
        if (
            not target.is_absolute()
            or target.resolve() != target
            or source.resolve() != source
            or target.parent == source.parent
            or (body.keep_original_name and target.name != source.name)
        ):
            raise PolicyDeniedError("등록된 이동 폴더를 다시 확인해 주세요.")
        if body.keep_original_name and target.exists():
            raise PolicyDeniedError(
                "같은 이름의 파일이 있어요.", details={"denial_codes": [SUBCODE_PATH_COLLISION]}
            )
    value = [
        insight_id,
        body.item_keys,
        body.displayed_keys,
        body.keep_original_name,
        body.destination_root_id,
        batch_id,
        [dict(row) for row in sources],
        [[p.pre_stat.model_dump(), p.intended_path, p.intended_tags] for p in prepared],
    ]
    return hmac.digest(_PREVIEW_KEY, json.dumps(value, sort_keys=True).encode(), "sha256").hex()


def _review(
    state: DahriAppState, insight_id: str, body: SelectionRequest, batch_id: str
) -> SelectionReservation:
    cfg = state.config
    if len(set(body.item_keys)) != len(body.item_keys):
        raise ValidationDahriError("같은 파일은 한 번만 고를 수 있어요.", param="item_keys")
    insight = state.steward_service.store.get_insight(insight_id)
    if not product_scope.SCREENSHOTS or not insight or insight.payload.personal_topic != "screenshots_pending":
        raise _changed()
    rows = state.steward_service.review_personal(insight_id).items
    available = {i.key: i for i in rows}
    if len(available) != len(rows):
        raise _changed()
    if body.displayed_keys is not None:
        if body.displayed_keys != [item.key for item in rows if item.eligible]:
            raise _changed()
    elif body.keep_original_name:
        raise _changed()
    if any(k not in available or not available[k].eligible for k in body.item_keys):
        raise _changed()
    items = [available[k] for k in body.item_keys]
    plan_ids = sorted({i.plan_id for i in items if i.plan_id})
    with state.db.read_connection() as conn:
        sources = tuple(
            conn.execute(
                "SELECT * FROM action_batches WHERE plan_id IN (SELECT value FROM json_each(?)) ORDER BY plan_id",
                (json.dumps(plan_ids),),
            )
        )
    plans = {
        row["plan_id"]: ActionBatchPlan.model_validate_json(row["plan_json"]) for row in sources
    }
    actions: list[ProposedAction] = []
    for item in items:
        original = plans.get(item.plan_id or "")
        if not original or original.ambiguity_question or not item.file_id:
            raise _changed()
        matches = [a for a in original.actions if a.source_file_id == item.file_id]
        if len(matches) != 1:
            raise _changed()
        action = matches[0]
        if (
            action.action_id != item.action_id
            or action.source_path != item.path
            or action.entry_kind != "file"
            or action.op not in ("move_rename", "tag_and_move_rename")
        ):
            raise _changed()
        if body.keep_original_name:
            action = action.model_copy(update={"new_basename": None, "rule_match_id": None})
        if body.destination_root_id is not None:
            # An explicit root choice never inherits the old proposal's subfolder.
            action = action.model_copy(
                update={
                    "destination_root_id": body.destination_root_id,
                    "relative_subpath": None,
                    "rule_match_id": None,
                }
            )
        actions.append(action)

    plan = ActionBatchPlan(
        plan_id=f"P-{batch_id[2:]}",
        policy_version=state.orchestrator.policy_version,
        routing_pattern="DIRECT_1TURN",
        autonomy_tier_requested="L2",
        actions=actions,
    )
    verdict = state.policy.validate_plan(plan)
    if (
        verdict.decision != "REQUIRE_APPROVAL"
        or verdict.additional_confirmation_required
        or verdict.effective_autonomy_tier != "L2"
        or any(not p.passed for p in verdict.prechecks)
    ):
        if "E_TOCTOU_ANCHOR_DRIFT" in verdict.denial_codes:
            raise _changed()
        raise PolicyDeniedError(
            "이동 조건을 확인할 수 없어요. 파일 검토함에서 확인해 주세요.",
            details={"denial_codes": verdict.denial_codes},
        )
    if cfg is not state.config:
        raise _changed()

    def reserve_review(conn: sqlite3.Connection, prepared: list[PreparedEntry]) -> None:
        if not isinstance(body, SelectionCommitRequest) or cfg is not state.config:
            raise _changed()
        expected = _token(insight_id, body, batch_id, sources, prepared)
        if not hmac.compare_digest(body.preview_token, expected) or not selection_is_current(
            conn, cfg, rows
        ):
            raise _changed()
        current = conn.execute(
            """SELECT payload_json FROM steward_insights WHERE id = ? AND subject_id = ?
               AND kind = 'personal_suggestion' AND is_synthetic = 0 AND status NOT IN ('dismissed', 'acted')""",
            (insight_id, insight.subject_id),
        ).fetchone()
        if (
            not current
            or json.loads(current["payload_json"]).get("item_keys") != insight.payload.item_keys
        ):
            raise _changed()
        remaining = [i for key, i in available.items() if key not in body.item_keys]
        if remaining:
            group = PersonalGroup(
                topic="screenshots_pending",
                subject_id=insight.subject_id,
                label_ko="스크린샷 분류",
                items=remaining,
                current_bytes=sum(i.bytes or 0 for i in remaining),
                days=insight.payload.interval_days,
            )
            candidate = personal_candidate(group, insight.payload.followup_count)
            conn.execute(
                "UPDATE steward_insights SET payload_json = ?, fingerprint = ? WHERE id = ?",
                (candidate.payload.model_dump_json(), candidate.fingerprint, insight_id),
            )

    return SelectionReservation(
        plan=plan,
        verdict=verdict,
        run_id=f"selection:{insight_id}",
        sources=sources,
        reserve_review=reserve_review,
    )


@router.post("/preview")
def preview_selection(
    insight_id: str, body: SelectionRequest, state: AuthState
) -> SelectionPreview:
    batch_id = f"B-{uuid.uuid4().hex}"
    selection = _review(state, insight_id, body, batch_id)
    prepared = state.ledger.prepare_entries(batch_id, selection.plan)
    items = []
    for key, p in zip(body.item_keys, prepared, strict=True):
        if not p.file_id:
            raise _changed()
        items.append(
            SelectionPreviewItem(
                key=key,
                file_id=p.file_id,
                source=p.pre_stat.path,
                target=p.intended_path,
                previous_tags=list(p.pre_stat.finder_tags),
                tags=p.intended_tags,
            )
        )
    return SelectionPreview(
        batch_id=batch_id,
        preview_token=_token(insight_id, body, batch_id, selection.sources, prepared),
        items=items,
    )


@router.post("/commit")
async def commit_selection(
    insight_id: str, body: SelectionCommitRequest, state: AuthState
) -> BatchCommitResult:
    selection = await asyncio.to_thread(_review, state, insight_id, body, body.batch_id)
    proof = ApprovalProof(
        actor="user", approved_at=datetime.now(UTC), plan_id=selection.plan.plan_id
    )
    result = await asyncio.to_thread(
        state.ledger.commit_batch, body.batch_id, proof, selection=selection
    )
    if result.status == "VERIFIED":
        store = state.steward_service.store
        insight = await asyncio.to_thread(store.get_insight, insight_id)
        if insight and set(insight.payload.item_keys) == set(body.item_keys):
            await asyncio.to_thread(store.mark_insight_acted, insight_id, datetime.now(UTC))
    state.broadcaster.publish(
        "batch_committed",
        run_id=selection.run_id,
        data={
            "batch_id": result.batch_id,
            "status": result.status,
            "entry_count": len(result.entries),
        },
    )
    return result


def selection_record(state: DahriAppState, insight_id: str, batch_id: str) -> sqlite3.Row | None:
    # Completed insights no longer have eligible items. The original approval still applies.
    with state.db.read_connection() as conn:
        row: sqlite3.Row | None = conn.execute(
            """SELECT b.status, json_array_length(b.plan_json, '$.actions') AS photo_count
               FROM action_batches b JOIN steward_insights i ON b.run_id = 'selection:' || i.id
               WHERE b.batch_id = ? AND i.id = ? AND b.approved_by = 'user'
                 AND i.kind = 'personal_suggestion' AND i.is_synthetic = 0
                 AND i.payload_json ->> 'personal_topic' = 'screenshots_pending'""",
            (batch_id, insight_id),
        ).fetchone()
        return row


@router.get("/{batch_id}")
def selection_status(insight_id: str, batch_id: str, state: AuthState) -> SelectionStatus:
    row = selection_record(state, insight_id, batch_id)
    if row is None:
        error = ValidationDahriError(
            "이 저장 공간 알림에서 해당 이동 기록을 찾을 수 없어요.",
            param="batch_id",
            details={"subcode": SUBCODE_NOT_FOUND},
        )
        error.http_status = 404
        raise error
    return SelectionStatus(batch_id=batch_id, status=row["status"])
