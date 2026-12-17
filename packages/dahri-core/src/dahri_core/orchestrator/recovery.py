"""5-Stage Dynamic Recovery State Machine (RETRY -> REPAIR -> LOCAL_REPLAN -> GLOBAL_REPLAN -> ESCALATE)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dahri_core.errors import (
    LocalInferenceUnavailableError,
    MacOSTccDeniedError,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.schemas import ActionBatchPlan, ProposedAction

RecoveryStage = Literal[
    "NONE",
    "RETRY",
    "REPAIR",
    "LOCAL_REPLAN",
    "GLOBAL_REPLAN",
    "ESCALATE",
]


class RecoveryStepRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    stage: RecoveryStage
    attempt: int
    reason: str


class RecoveryOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    succeeded: bool
    plan: ActionBatchPlan | None = None
    final_stage: RecoveryStage = "NONE"
    target_status: Literal["READY", "AWAITING_APPROVAL", "NEEDS_REVIEW"] = "READY"
    error_code: str | None = None
    error_message: str | None = None
    history: list[RecoveryStepRecord] = Field(default_factory=list)


PlannerFn = Callable[[str | None], Awaitable[ActionBatchPlan]]
LocalReplanFn = Callable[[str], Awaitable[ActionBatchPlan]]


class DynamicRecoveryController:
    """Bounded 5-stage error recovery state machine (T22, T23)."""

    def __init__(
        self,
        *,
        max_retries: int = 2,
        max_repairs: int = 2,
        max_local_replans: int = 1,
        max_global_replans: int = 1,
        retry_backoff_ms: tuple[int, ...] = (200, 600),
    ) -> None:
        self.max_retries = max_retries
        self.max_repairs = max_repairs
        self.max_local_replans = max_local_replans
        self.max_global_replans = max_global_replans
        self.retry_backoff_ms = retry_backoff_ms

    def enforce_loop_ceiling(
        self,
        *,
        routing_pattern: Literal["DIRECT_RULE", "DIRECT_1TURN", "REACT", "REFLECTION"],
        step_index: int,
        repeated_observations: int,
        tool_calls: int = 0,
        reflection_rounds: int = 0,
    ) -> RecoveryOutcome | None:
        """Enforce hard governance ceilings (T23): REACT<=3, REFLECTION<=1, repeats<2, tools<=6."""
        reason: str | None = None
        if routing_pattern == "REACT" and step_index >= 3:
            reason = "REACT max_steps=3 ceiling reached"
        elif routing_pattern == "REFLECTION" and reflection_rounds >= 1:
            reason = "REFLECTION max_rounds=1 ceiling reached"
        elif repeated_observations >= 2:
            reason = "Repeated identical observation ceiling (2) reached"
        elif tool_calls >= 6:
            reason = "Max tool calls ceiling (6) reached"

        if reason is None:
            return None
        return RecoveryOutcome(
            succeeded=False,
            final_stage="ESCALATE",
            target_status="NEEDS_REVIEW",
            error_code="E_LOOP_CEILING_ESCALATE",
            error_message=reason,
            history=[RecoveryStepRecord(stage="ESCALATE", attempt=1, reason=reason)],
        )

    def build_soft_organize_global_replan(
        self,
        plan: ActionBatchPlan,
        *,
        autonomy_tier: Literal["L1", "L2"] = "L2",
    ) -> ActionBatchPlan:
        """GLOBAL_REPLAN fallback: convert risky moves/renames into Soft-Organize (`write_tags`)."""
        soft_actions: list[ProposedAction] = []
        for act in plan.actions:
            tags = list(act.finder_tags) or ["검토필요"]
            soft_actions.append(
                ProposedAction(
                    action_id=f"{act.action_id}-soft",
                    op="write_tags",
                    entry_kind="file",
                    source_file_id=act.source_file_id,
                    source_path=act.source_path,
                    expected_volume_uuid=act.expected_volume_uuid,
                    expected_inode=act.expected_inode,
                    expected_sha256_head64k=act.expected_sha256_head64k,
                    expected_size_bytes=act.expected_size_bytes,
                    expected_mtime_ns=act.expected_mtime_ns,
                    destination_root_id=None,
                    relative_subpath=None,
                    new_basename=None,
                    finder_tags=tags,
                    evidence_summary=f"[GLOBAL_REPLAN Soft-Organize] {act.evidence_summary}"[:240],
                    rule_match_id=None,
                )
            )
        return ActionBatchPlan(
            plan_id=f"{plan.plan_id}-soft",
            policy_version=plan.policy_version,
            routing_pattern=plan.routing_pattern,
            autonomy_tier_requested=autonomy_tier,
            ambiguity_question=plan.ambiguity_question,
            actions=soft_actions,
        )

    async def run_with_recovery(
        self,
        planner_fn: PlannerFn,
        *,
        local_replan_fn: LocalReplanFn | None = None,
    ) -> RecoveryOutcome:
        """Execute planner_fn with bounded 5-stage recovery (RETRY -> REPAIR -> LOCAL/GLOBAL_REPLAN -> ESCALATE)."""
        history: list[RecoveryStepRecord] = []
        retries = 0
        repairs = 0
        local_replans = 0
        repair_feedback: str | None = None

        while True:
            try:
                plan = await planner_fn(repair_feedback)
                return RecoveryOutcome(
                    succeeded=True,
                    plan=plan,
                    final_stage=history[-1].stage if history else "NONE",
                    target_status="READY",
                    history=history,
                )
            except (PolicyDeniedError, MacOSTccDeniedError, LocalInferenceUnavailableError) as exc:
                # Terminal safety/availability errors escalate immediately (T16, T19, T21)
                history.append(
                    RecoveryStepRecord(stage="ESCALATE", attempt=1, reason=f"{exc.code}: {exc.message}")
                )
                return RecoveryOutcome(
                    succeeded=False,
                    final_stage="ESCALATE",
                    target_status="AWAITING_APPROVAL" if isinstance(exc, MacOSTccDeniedError) else "NEEDS_REVIEW",
                    error_code=exc.code,
                    error_message=exc.message,
                    history=history,
                )
            except ToctouAnchorDriftError as exc:
                if local_replan_fn is not None and local_replans < self.max_local_replans:
                    local_replans += 1
                    history.append(
                        RecoveryStepRecord(
                            stage="LOCAL_REPLAN",
                            attempt=local_replans,
                            reason=f"TOCTOU drift: {exc.message}",
                        )
                    )
                    try:
                        replanned = await local_replan_fn(exc.message)
                        return RecoveryOutcome(
                            succeeded=True,
                            plan=replanned,
                            final_stage="LOCAL_REPLAN",
                            target_status="READY",
                            history=history,
                        )
                    except Exception as inner_exc:
                        history.append(
                            RecoveryStepRecord(
                                stage="ESCALATE",
                                attempt=1,
                                reason=f"LOCAL_REPLAN failed: {inner_exc}",
                            )
                        )
                        return RecoveryOutcome(
                            succeeded=False,
                            final_stage="ESCALATE",
                            target_status="NEEDS_REVIEW",
                            error_code=exc.code,
                            error_message=str(inner_exc),
                            history=history,
                        )
                history.append(
                    RecoveryStepRecord(stage="ESCALATE", attempt=1, reason=f"TOCTOU escalated: {exc.message}")
                )
                return RecoveryOutcome(
                    succeeded=False,
                    final_stage="ESCALATE",
                    target_status="NEEDS_REVIEW",
                    error_code=exc.code,
                    error_message=exc.message,
                    history=history,
                )
            except (json.JSONDecodeError, ValidationError, ValidationDahriError) as exc:
                if repairs < self.max_repairs:
                    repairs += 1
                    concise_err = str(exc).splitlines()[0][:240]
                    repair_feedback = f"Schema/JSON validation failed: {concise_err}. Return strictly valid JSON."
                    history.append(
                        RecoveryStepRecord(stage="REPAIR", attempt=repairs, reason=concise_err)
                    )
                    continue
                history.append(
                    RecoveryStepRecord(stage="ESCALATE", attempt=1, reason="REPAIR limit (2) exhausted")
                )
                return RecoveryOutcome(
                    succeeded=False,
                    final_stage="ESCALATE",
                    target_status="NEEDS_REVIEW",
                    error_code="E_VALIDATION_ERROR",
                    error_message=str(exc),
                    history=history,
                )
            except (TimeoutError, sqlite3.OperationalError) as exc:
                if retries < self.max_retries:
                    retries += 1
                    backoff_ms = (
                        self.retry_backoff_ms[min(retries - 1, len(self.retry_backoff_ms) - 1)]
                        if self.retry_backoff_ms
                        else 0
                    )
                    history.append(
                        RecoveryStepRecord(stage="RETRY", attempt=retries, reason=str(exc))
                    )
                    if backoff_ms > 0:
                        await asyncio.sleep(backoff_ms / 1000.0)
                    continue
                history.append(
                    RecoveryStepRecord(stage="ESCALATE", attempt=1, reason="RETRY limit (2) exhausted")
                )
                return RecoveryOutcome(
                    succeeded=False,
                    final_stage="ESCALATE",
                    target_status="NEEDS_REVIEW",
                    error_code="E_INTERNAL",
                    error_message=str(exc),
                    history=history,
                )


__all__ = [
    "DynamicRecoveryController",
    "LocalReplanFn",
    "PlannerFn",
    "RecoveryOutcome",
    "RecoveryStage",
    "RecoveryStepRecord",
]
