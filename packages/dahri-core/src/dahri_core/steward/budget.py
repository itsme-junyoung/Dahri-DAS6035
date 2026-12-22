"""Interruption Budget engine & `InsightEvaluatorPort` implementation (Master Plan §1.4 C — frozen).

The decision helpers in this module are pure functions over values. `StewardInsightEvaluator`
orchestrates them strictly through the injected `StewardStore` port and the caller-supplied
tz-aware `now_local` (from an injected `Clock`): it performs no direct SQLite, filesystem,
subprocess, or wall-clock access of its own.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from dahri_core.schemas import (
    InsightKind,
    InsightSeverity,
    NotificationCategory,
    StewardConfig,
    StewardInsightItem,
)
from dahri_core.steward.contracts import (
    InsightEvaluatorPort,
    RawSample,
    StewardStore,
    WatchSubjectDef,
    new_delivery_id,
    new_insight_id,
    parse_utc_iso,
    to_utc_iso,
)
from dahri_core.steward.copy_ko import project_insight_item
from dahri_core.steward.detectors import (
    CHURN_DISMISS_SUPPRESSION,
    CHURN_LOOKBACK,
    URGENT_FREE_BYTES,
    VOLUME_SUBJECT_ID,
    InsightCandidate,
    candidate_sort_key,
    detect_churn,
    detect_growth,
    detect_routine_due,
    detect_volume_pressure,
)

SENSITIVITY_BUMP_FACTOR = 1.5
SENSITIVITY_MAX = 4.0
SENSITIVITY_MIN = 0.5
STALE_DELIVERY_AGE = timedelta(hours=24)

_QUIET_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")

DeliveryDecision = Literal["deliver_exempt", "deliver", "queue"]


# --- Pure decision helpers ---


def parse_quiet_hours(spec: str) -> tuple[int, int]:
    """Parse `HH:MM-HH:MM` into `(start_minute, end_minute)` of the local day."""
    m = _QUIET_RE.fullmatch(spec.strip())
    if m is None:
        raise ValueError(f"quiet_hours must be HH:MM-HH:MM, got {spec!r}")
    h1, m1, h2, m2 = (int(g) for g in m.groups())
    return h1 * 60 + m1, h2 * 60 + m2


def in_quiet_hours(now_local: datetime, spec: str) -> bool:
    """Local-timezone quiet hours with midnight wraparound (`22:00-09:00`); start==end disables."""
    if now_local.tzinfo is None:
        raise ValueError("now_local must be timezone-aware (inject a Clock)")
    start, end = parse_quiet_hours(spec)
    minute = now_local.hour * 60 + now_local.minute
    if start == end:
        return False
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


def local_midnight_utc(now_local: datetime) -> datetime:
    """Start of the local calendar day of `now_local`, expressed in UTC."""
    if now_local.tzinfo is None:
        raise ValueError("now_local must be timezone-aware (inject a Clock)")
    return now_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def in_cooldown(
    last_delivered_at: str | datetime | None, now_local: datetime, cooldown_hours: int
) -> bool:
    """Rolling `(subject_id, kind)` cooldown measured from the latest `delivered_at`."""
    if last_delivered_at is None:
        return False
    last = (
        parse_utc_iso(last_delivered_at)
        if isinstance(last_delivered_at, str)
        else last_delivered_at.astimezone(UTC)
    )
    return now_local.astimezone(UTC) - last < timedelta(hours=cooldown_hours)


def remaining_daily_cap(used_today: int, daily_cap: int) -> int:
    return max(0, int(daily_cap) - int(used_today))


def is_urgent_exempt(severity: InsightSeverity, free_bytes: int | None) -> bool:
    """`urgent` with literal `free_bytes < 2 GiB` is exempt from quiet hours, cooldown & cap."""
    return severity == "urgent" and free_bytes is not None and free_bytes < URGENT_FREE_BYTES


def category_for_kind(kind: InsightKind) -> NotificationCategory:
    if kind == "churn_cycle":
        return "ROUTINE_OFFER"
    if kind == "routine_due":
        return "ROUTINE_DUE"
    return "INSIGHT"


def next_sensitivity_multiplier(current: float) -> float:
    """Snooze/dismiss/decline back-off: `min(4.0, cur * 1.5)` (matches `StewardStore`)."""
    return min(SENSITIVITY_MAX, round(float(current) * SENSITIVITY_BUMP_FACTOR, 4))


def decide_delivery(
    *,
    severity: InsightSeverity,
    free_bytes: int | None,
    quiet: bool,
    cooling_down: bool,
    remaining_cap: int,
    bypass_budget: bool = False,
) -> DeliveryDecision:
    """Sequential per-insight decision against the live remaining daily cap."""
    if bypass_budget or is_urgent_exempt(severity, free_bytes):
        return "deliver_exempt"
    if not quiet and not cooling_down and remaining_cap > 0:
        return "deliver"
    return "queue"


@dataclass(frozen=True)
class FlushPlan:
    category: NotificationCategory
    insight_ids: tuple[str, ...]


def plan_flush(
    eligible: Sequence[StewardInsightItem], *, quiet: bool, remaining_cap: int
) -> FlushPlan | None:
    """Outside quiet hours with cap left: `>= 2` eligible -> 1 DIGEST; `== 1` -> 1 single row."""
    if quiet or remaining_cap <= 0 or not eligible:
        return None
    if len(eligible) >= 2:
        return FlushPlan(category="DIGEST", insight_ids=tuple(i.id for i in eligible))
    only = eligible[0]
    return FlushPlan(category=category_for_kind(only.kind), insight_ids=(only.id,))


# --- InsightEvaluatorPort implementation ---


class StewardInsightEvaluator:
    """Single owner of detection, Interruption Budget delivery creation, flushing & coalescing."""

    def __init__(self, *, stale_delivery_age: timedelta = STALE_DELIVERY_AGE) -> None:
        self._stale_delivery_age = stale_delivery_age

    def collect_candidates(
        self,
        store: StewardStore,
        subjects: Sequence[WatchSubjectDef],
        config: StewardConfig,
        now_local: datetime,
        *,
        is_synthetic: bool = False,
    ) -> list[InsightCandidate]:
        """Run every pure detector over store-provided inputs (no budget side effects)."""
        now_utc = now_local.astimezone(UTC)
        prefs = store.list_subject_prefs()
        samples: dict[str, list[RawSample]] = {
            s.subject_id: store.list_raw_samples(
                s.subject_id, now_utc - CHURN_LOOKBACK, synthetic_only=is_synthetic
            )
            for s in subjects
        }
        candidates: list[InsightCandidate] = list(
            detect_growth(
                samples,
                subjects,
                now_local=now_local,
                preset=config.sensitivity_preset,
                prefs=prefs,
                is_synthetic=is_synthetic,
            )
        )
        if any(s.subject_id == VOLUME_SUBJECT_ID for s in subjects):
            vp_pref = prefs.get(VOLUME_SUBJECT_ID)
            vp = detect_volume_pressure(
                samples.get(VOLUME_SUBJECT_ID, []),
                now_local=now_local,
                muted=bool(vp_pref and vp_pref.muted),
                is_synthetic=is_synthetic,
            )
            if vp is not None:
                candidates.append(vp)

        routines = store.list_routines()
        routine_subjects = {r.subject_id for r in routines if r.enabled}
        for subject in subjects:
            if subject.subject_id.startswith("path:agent_"):
                continue
            pref = prefs.get(subject.subject_id)
            muted = bool(pref and pref.muted)
            has_routine = subject.subject_id in routine_subjects
            dismissed = (
                False
                if muted or has_routine
                else store.has_recent_dismissed_churn(
                    subject.subject_id, now_utc - CHURN_DISMISS_SUPPRESSION, is_synthetic
                )
            )
            churn = detect_churn(
                samples.get(subject.subject_id, []),
                subject,
                now_local=now_local,
                muted=muted,
                has_enabled_routine=has_routine,
                recently_dismissed=dismissed,
                is_synthetic=is_synthetic,
            )
            if churn is not None:
                candidates.append(churn)

        # Routines are real user state; synthetic demo runs never raise routine_due.
        if not is_synthetic:
            candidates.extend(detect_routine_due(routines, now_local=now_local))

        candidates.sort(key=candidate_sort_key)
        return candidates

    def admit_candidates(
        self,
        store: StewardStore,
        candidates: Sequence[InsightCandidate],
        config: StewardConfig,
        now_local: datetime,
        *,
        is_synthetic: bool = False,
        bypass_budget: bool = False,
        subject_labels: Mapping[str, str] | None = None,
    ) -> list[StewardInsightItem]:
        """Active suppression + sequential Interruption Budget admission of `candidates`."""
        _require_aware(now_local)
        now_utc = now_local.astimezone(UTC)
        created_at = to_utc_iso(now_utc)
        labels = subject_labels or {}
        quiet = in_quiet_hours(now_local, config.quiet_hours)
        used = store.count_deliveries_for_local_day(
            local_midnight_utc(now_local), is_synthetic=is_synthetic
        )
        remaining = remaining_daily_cap(used, config.daily_notification_cap)
        # bypass_budget is honoured for synthetic demo data only, so the real budget never breaks.
        bypass = bypass_budget and is_synthetic

        created: list[StewardInsightItem] = []
        for cand in candidates:
            if cand.kind == "volume_pressure" and cand.severity == "urgent":
                # warn -> urgent escalation is allowed; only an active urgent suppresses.
                if store.has_active_insight(
                    "volume_pressure", cand.subject_id, is_synthetic, severity="urgent"
                ):
                    continue
            elif store.has_active_insight(cand.kind, cand.subject_id, is_synthetic):
                if cand.kind == "growth_spike" and not is_synthetic:
                    store.refresh_active_growth(cand.subject_id, cand.payload, cand.severity, cand.fingerprint)
                continue

            cooling = in_cooldown(
                store.last_delivered_at_for(cand.subject_id, cand.kind, is_synthetic=is_synthetic),
                now_local,
                config.cooldown_hours,
            )
            decision = decide_delivery(
                severity=cand.severity,
                free_bytes=cand.payload.free_bytes,
                quiet=quiet,
                cooling_down=cooling,
                remaining_cap=remaining,
                bypass_budget=bypass,
            )
            item = project_insight_item(
                insight_id=new_insight_id(),
                kind=cand.kind,
                subject_id=cand.subject_id,
                severity=cand.severity,
                status="queued" if decision == "queue" else "new",
                created_at=created_at,
                payload=cand.payload,
                is_synthetic=is_synthetic,
                subject_label_override=labels.get(cand.subject_id),
            )
            category = category_for_kind(cand.kind) if decision != "queue" else None
            if not config.allows_banner(item.kind, item.payload.personal_topic):
                category = None  # Keep the finding in the inbox without reserving a banner.
            if not store.upsert_insight(item, fingerprint=cand.fingerprint, delivery_category=category):
                continue
            if category is not None:
                # Every delivery row occupies a daily slot in the store's frozen count;
                # exempt rows are never blocked by the cap but still consume a slot.
                remaining = max(0, remaining - 1)
            created.append(item)
        return created

    def evaluate_after_sample(
        self,
        store: StewardStore,
        subjects: Sequence[WatchSubjectDef],
        config: StewardConfig,
        now_local: datetime,
        *,
        is_synthetic: bool = False,
        bypass_budget: bool = False,
    ) -> list[StewardInsightItem]:
        _require_aware(now_local)
        candidates = self.collect_candidates(
            store, subjects, config, now_local, is_synthetic=is_synthetic
        )
        return self.admit_candidates(
            store,
            candidates,
            config,
            now_local,
            is_synthetic=is_synthetic,
            bypass_budget=bypass_budget,
            subject_labels={s.subject_id: s.label_ko for s in subjects},
        )

    def maintain_deliveries(
        self,
        store: StewardStore,
        config: StewardConfig,
        now_local: datetime,
        *,
        is_synthetic: bool = False,
    ) -> int:
        """Coalesce stale `> 24h` undelivered rows, then flush eligible queued insights.

        Returns the number of delivery rows affected: stale rows merged into a DIGEST plus
        newly created flush rows.
        """
        _require_aware(now_local)
        now_utc = now_local.astimezone(UTC)
        affected = store.coalesce_stale_deliveries(now_utc - self._stale_delivery_age, now_utc)

        if in_quiet_hours(now_local, config.quiet_hours):
            return affected
        used = store.count_deliveries_for_local_day(
            local_midnight_utc(now_local), is_synthetic=is_synthetic
        )
        remaining = remaining_daily_cap(used, config.daily_notification_cap)
        if remaining <= 0:
            return affected

        undelivered = store.list_undelivered_insight_ids()
        eligible = [
            item
            for item in store.list_queued_insights(is_synthetic=is_synthetic)
            if config.allows_banner(item.kind, item.payload.personal_topic)
            and item.id not in undelivered
            and item.is_synthetic == is_synthetic
            and not in_cooldown(
                store.last_delivered_at_for(item.subject_id, item.kind, is_synthetic=is_synthetic),
                now_local,
                config.cooldown_hours,
            )
        ]
        plan = plan_flush(eligible, quiet=False, remaining_cap=remaining)
        if plan is None:
            return affected
        store.create_pending_delivery(
            plan.category,
            list(plan.insight_ids),
            is_synthetic,
            now_utc,
            delivery_id=new_delivery_id(plan.category, now_local),
        )
        return affected + 1


def _require_aware(now_local: datetime) -> None:
    if now_local.tzinfo is None:
        raise ValueError("now_local must be timezone-aware (inject a Clock)")


def _check_port_conformance(evaluator: StewardInsightEvaluator) -> InsightEvaluatorPort:
    return evaluator


__all__ = [
    "SENSITIVITY_MAX",
    "STALE_DELIVERY_AGE",
    "DeliveryDecision",
    "FlushPlan",
    "StewardInsightEvaluator",
    "category_for_kind",
    "decide_delivery",
    "in_cooldown",
    "in_quiet_hours",
    "is_urgent_exempt",
    "local_midnight_utc",
    "next_sensitivity_multiplier",
    "parse_quiet_hours",
    "plan_flush",
    "remaining_daily_cap",
]
