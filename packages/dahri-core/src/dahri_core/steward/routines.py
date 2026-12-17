"""Record confirmed cleanup results and advance reminders across sleep or shutdown."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dahri_core.schemas import CleanupRunRecord
from dahri_core.steward.contracts import StewardStore, parse_utc_iso


def record_routine_run(
    store: StewardStore,
    routine_id: str,
    run: CleanupRunRecord,
    now: datetime,
) -> None:
    """Persist a recipe run against its routine.

    On `succeeded`: advance `next_due_at` sleep-drift-safely, store `last_result_json`, and mark
    the routine's active `routine_due` insights `acted`. On failure: record the result but keep
    `next_due_at` unchanged so the routine stays due.
    """
    routine = store.get_routine(routine_id)
    if routine is None:
        return
    result = {
        "run_id": run.id,
        "status": run.status,
        "reclaimed_bytes": run.reclaimed_bytes,
        "batch_id": run.batch_id,
    }
    now_utc = now.astimezone(UTC)
    if run.status == "succeeded":
        next_due = max(now_utc, parse_utc_iso(routine.next_due_at)) + timedelta(
            days=routine.interval_days
        )
    else:
        next_due = parse_utc_iso(routine.next_due_at)
    store.mark_routine_run(
        routine_id,
        last_run_at=now_utc,
        next_due_at=next_due,
        last_result_json=result,
    )
    if run.status == "succeeded":
        store.mark_routine_insights_acted(routine_id, now_utc)
