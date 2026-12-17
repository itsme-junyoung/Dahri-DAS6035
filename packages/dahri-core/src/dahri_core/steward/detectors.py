"""Pure Proactive Storage Steward detectors (Master Plan §1.4 B — frozen formulas).

Every function here is pure: no SQLite, filesystem, subprocess or wall-clock access. Callers
inject samples (already filtered real-only or synthetic-only), subject definitions, subject
preferences and the tz-aware local ``now_local`` taken from an injected ``Clock``.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from dahri_core.schemas import (
    ChildSizeEntry,
    CleanupRecipeId,
    GrowthSource,
    InsightKind,
    InsightPayload,
    InsightSeverity,
    SampleStatus,
    StewardRoutineItem,
    StewardSensitivityPreset,
)
from dahri_core.steward.contracts import (
    RawSample,
    SubjectPref,
    WatchSubjectDef,
    build_insight_fingerprint,
    parse_utc_iso,
    to_utc_iso,
)

GIB = 1024**3

# --- Effective sensitivity ---
PRESET_FACTOR: Mapping[StewardSensitivityPreset, float] = {
    "conservative": 1.0,
    "normal": 0.75,
    "sensitive": 0.50,
}

# --- detect_growth ---
GrowthWindow = Literal["1h", "24h", "7d"]
GROWTH_WINDOWS: tuple[tuple[GrowthWindow, int], ...] = (
    ("1h", 3600),
    ("24h", 86400),
    ("7d", 604800),
)
GROWTH_ABS_THRESHOLD_BYTES: Mapping[GrowthWindow, int] = {
    "1h": 5 * GIB,
    "24h": 5 * GIB,
    "7d": 20 * GIB,
}
GROWTH_PCT_THRESHOLD: Mapping[GrowthWindow, float | None] = {
    "1h": None,
    "24h": 0.20,
    "7d": 0.50,
}
GROWTH_PCT_MIN_BASELINE_BYTES = 1 * GIB
GROWTH_WARN_ABS_BYTES = 20 * GIB
PARENT_CHILD_SUPPRESSION_RATIO = 0.70
SOURCE_ALIGNMENT = timedelta(seconds=60)

# --- detect_volume_pressure ---
VOLUME_SUBJECT_ID = "volume:root"
URGENT_FREE_BYTES = 2 * GIB
LOW_FREE_RATIO = 0.10
PROJECTION_FLOOR_BYTES = 5 * GIB
PROJECTION_WARN_DAYS = 3.0
VOLUME_SLOPE_WINDOW_S = 86400

# --- detect_churn ---
CHURN_LOOKBACK = timedelta(days=30)
CHURN_MIN_DELTA_BYTES = 1 * GIB
CHURN_RISE_RATIO = 0.30
CHURN_DROP_RATIO = 0.70
CHURN_MAX_DROP_LAG = timedelta(hours=6)
CHURN_MIN_CYCLES = 2
CHURN_INTERVAL_SNAPS: tuple[int, ...] = (1, 3, 7, 14, 30)
CHURN_DISMISS_SUPPRESSION = timedelta(days=30)

DOCKER_SUBJECT_ID = "app:docker"
DOCKER_RECLAIM_THRESHOLD_BYTES = 10 * GIB
DOCKER_RECLAIM_MIN_AGE = timedelta(hours=24)
DOCKER_INTERVAL_DAYS = 7

SEVERITY_RANK: Mapping[InsightSeverity, int] = {"info": 0, "warn": 1, "urgent": 2}
_WINDOW_ORDER: Mapping[str, int] = {"1h": 0, "24h": 1, "7d": 2}


@dataclass(frozen=True)
class InsightCandidate:
    """A detector output not yet admitted through active suppression or the Interruption Budget."""

    kind: InsightKind
    subject_id: str
    severity: InsightSeverity
    payload: InsightPayload
    fingerprint: str


@dataclass(frozen=True)
class _Point:
    at: datetime
    sample: RawSample


@dataclass(frozen=True)
class WindowDelta:
    """Guarded growth measurement for one subject in one window."""

    window: GrowthWindow
    baseline: RawSample
    current: RawSample
    delta_bytes: int
    measurement_status: SampleStatus


@dataclass(frozen=True)
class ChurnCycle:
    trough_bytes: int
    peak_at: datetime
    peak_bytes: int
    drop_at: datetime
    drop_bytes: int


def _as_utc(now_local: datetime) -> datetime:
    if now_local.tzinfo is None:
        raise ValueError("now_local must be timezone-aware (inject a Clock)")
    return now_local.astimezone(UTC)


def effective_sensitivity(
    preset: StewardSensitivityPreset, sensitivity_multiplier: float = 1.0
) -> float:
    """`eff = PRESET_FACTOR[preset] * subject_pref.sensitivity_multiplier`."""
    return PRESET_FACTOR[preset] * float(sensitivity_multiplier)


def _to_points(samples: Sequence[RawSample], now_utc: datetime) -> list[_Point]:
    points = [_Point(at=parse_utc_iso(s.measured_at), sample=s) for s in samples]
    points = [p for p in points if p.at <= now_utc]
    points.sort(key=lambda p: (p.at, p.sample.id))
    return points


def _select_baseline_point(
    points: Sequence[_Point], now_utc: datetime, window_s: int
) -> _Point | None:
    """Latest sample in `[now-2w, now-w]`, else earliest in `(now-w, now-0.5w]`."""
    window = timedelta(seconds=window_s)
    lo, hi = now_utc - 2 * window, now_utc - window
    primary = [p for p in points if lo <= p.at <= hi]
    if primary:
        return primary[-1]
    half = now_utc - window / 2
    fallback = [p for p in points if hi < p.at <= half]
    return fallback[0] if fallback else None


def select_baseline(
    samples: Sequence[RawSample], now_local: datetime, window_s: int
) -> RawSample | None:
    point = _select_baseline_point(_to_points(samples, _as_utc(now_local)), _as_utc(now_local), window_s)
    return point.sample if point is not None else None


def _window_delta(
    points: Sequence[_Point], now_utc: datetime, window: GrowthWindow, window_s: int
) -> WindowDelta | None:
    if not points:
        return None
    current_pt = points[-1]
    current = current_pt.sample
    # Partial contamination guard: current unavailable -> skip.
    if current.status == "unavailable" or current.bytes is None:
        return None
    baseline_pt = _select_baseline_point(points, now_utc, window_s)
    if baseline_pt is None or baseline_pt.at >= current_pt.at:
        return None
    baseline = baseline_pt.sample
    # Partial contamination guard: baseline must be complete.
    if (baseline.status != "complete" or baseline.bytes is None
            or baseline.method != current.method or baseline.subject_id != current.subject_id):
        return None
    return WindowDelta(
        window=window,
        baseline=baseline,
        current=current,
        delta_bytes=current.bytes - baseline.bytes,
        measurement_status="partial" if current.status == "partial" else "complete",
    )


def compute_window_delta(
    samples: Sequence[RawSample], now_local: datetime, window: GrowthWindow
) -> WindowDelta | None:
    now_utc = _as_utc(now_local)
    window_s = dict(GROWTH_WINDOWS)[window]
    return _window_delta(_to_points(samples, now_utc), now_utc, window, window_s)


def growth_abs_threshold(window: GrowthWindow, eff: float) -> float:
    return GROWTH_ABS_THRESHOLD_BYTES[window] * eff


def evaluate_growth_window(wd: WindowDelta, eff: float) -> InsightSeverity | None:
    """Return the severity if `wd` crosses the scaled thresholds, else None."""
    delta = wd.delta_bytes
    if delta <= 0:
        return None
    baseline_bytes = wd.baseline.bytes or 0
    abs_thr = growth_abs_threshold(wd.window, eff)
    abs_hit = delta >= abs_thr
    pct_thr = GROWTH_PCT_THRESHOLD[wd.window]
    pct_hit = (
        pct_thr is not None
        and baseline_bytes >= GROWTH_PCT_MIN_BASELINE_BYTES
        and (delta / baseline_bytes) >= pct_thr * eff
    )
    # complete -> partial is a valid lower bound only when the absolute threshold is met.
    triggered = abs_hit if wd.measurement_status == "partial" else (abs_hit or pct_hit)
    if not triggered:
        return None
    if delta >= GROWTH_WARN_ABS_BYTES or delta >= 2 * abs_thr:
        return "warn"
    return "info"


def _descendants_map(subjects: Sequence[WatchSubjectDef]) -> dict[str, set[str]]:
    """Transitive descendants per subject via `parent_subject_id` (cycle-safe)."""
    parent_of = {s.subject_id: s.parent_subject_id for s in subjects}
    result: dict[str, set[str]] = {s.subject_id: set() for s in subjects}
    for sid in parent_of:
        seen: set[str] = {sid}
        parent = parent_of.get(sid)
        while parent is not None and parent not in seen:
            result.setdefault(parent, set()).add(sid)
            seen.add(parent)
            parent = parent_of.get(parent)
    return result


def _pref(prefs: Mapping[str, SubjectPref], subject_id: str) -> SubjectPref:
    return prefs.get(subject_id) or SubjectPref(subject_id=subject_id)


def _growth_children(wd: WindowDelta) -> list[ChildSizeEntry]:
    # Both snapshots keep only their five largest children. Absence is not a zero baseline.
    baseline = {child.path: child.bytes for child in wd.baseline.detail.top_children}
    children = [
        child.model_copy(update={"delta_bytes": child.bytes - baseline[child.path]})
        if child.path in baseline else child.model_copy(update={"delta_bytes": None})
        for child in wd.current.detail.top_children
    ]
    return sorted(children, key=lambda child: (max(0, child.delta_bytes or 0), child.bytes), reverse=True)


def _complete_pair(first: RawSample, last: RawSample, sid: str) -> bool:
    method = "statvfs" if sid == VOLUME_SUBJECT_ID else "docker_df" if sid == DOCKER_SUBJECT_ID else "path_walk"
    return all(
        s.subject_id == sid and s.method == method and s.status == "complete"
        and s.bytes is not None and s.bytes >= 0 and not s.detail.skipped_permission_dirs
        for s in (first, last)
    )


def _volume_sources(
    start: datetime, end: datetime, now_utc: datetime,
    samples_by_subject: Mapping[str, Sequence[RawSample]],
    subjects: Sequence[WatchSubjectDef], prefs: Mapping[str, SubjectPref],
) -> list[GrowthSource]:
    """Compare the nearest readings to both volume endpoints, not each folder's own 1h/24h/7d window."""
    ranked: list[tuple[WatchSubjectDef, int]] = []
    for subject in subjects:
        sid = subject.subject_id
        if (subject.kind != "path" or sid.startswith("path:agent_") or _pref(prefs, sid).muted
                or not subject.label_ko.strip() or "/" in subject.label_ko):
            continue
        points = _to_points(samples_by_subject.get(sid, ()), now_utc)
        if not points:
            continue
        first = min(points, key=lambda p: abs(p.at - start))
        last = min(points, key=lambda p: abs(p.at - end))
        if (first.at >= last.at or abs(first.at - start) > SOURCE_ALIGNMENT
                or abs(last.at - end) > SOURCE_ALIGNMENT
                or not _complete_pair(first.sample, last.sample, sid)):
            continue
        delta = (last.sample.bytes or 0) - (first.sample.bytes or 0)
        if delta > 0:
            ranked.append((subject, delta))

    descendants = _descendants_map(subjects)
    selected: list[WatchSubjectDef] = []
    sources: list[GrowthSource] = []
    for subject, delta in sorted(ranked, key=lambda row: (-row[1], row[0].subject_id)):
        # Configured roots may nest even when both have the volume as their catalog parent.
        if any(
            subject.label_ko == other.label_ko
            or other.subject_id in descendants[subject.subject_id]
            or subject.subject_id in descendants[other.subject_id]
            or (subject.path is not None and other.path is not None
                and (subject.path.is_relative_to(other.path) or other.path.is_relative_to(subject.path)))
            for other in selected
        ):
            continue
        selected.append(subject)
        sources.append(GrowthSource(label_ko=subject.label_ko, delta_bytes=delta))
        if len(sources) == 3:
            break
    return sources


def with_growth_evidence(
    payload: InsightPayload, wd: WindowDelta, *, now_utc: datetime,
    samples_by_subject: Mapping[str, Sequence[RawSample]],
    subjects: Sequence[WatchSubjectDef], prefs: Mapping[str, SubjectPref],
) -> InsightPayload:
    """Use the same evidence rules for new detections and a legacy report's original interval."""
    sid = wd.current.subject_id
    if (payload.measurement_status != "complete" or _pref(prefs, sid).muted
            or not _complete_pair(wd.baseline, wd.current, sid)):
        return payload
    start = parse_utc_iso(wd.baseline.measured_at)
    end = parse_utc_iso(wd.current.measured_at)
    sources = _volume_sources(start, end, now_utc, samples_by_subject, subjects, prefs) if sid == VOLUME_SUBJECT_ID else []
    show_children = sid.startswith("path:") and not sid.startswith("path:agent_")
    return payload.model_copy(update={
        "growth_started_at": to_utc_iso(start),
        "growth_ended_at": to_utc_iso(end),
        "growth_sources": sources,
        "top_children": _growth_children(wd) if show_children else [],
    })


def detect_growth(
    samples_by_subject: Mapping[str, Sequence[RawSample]],
    subjects: Sequence[WatchSubjectDef],
    *,
    now_local: datetime,
    preset: StewardSensitivityPreset = "conservative",
    prefs: Mapping[str, SubjectPref] | None = None,
    is_synthetic: bool = False,
) -> list[InsightCandidate]:
    """`growth_spike` over 1h/24h/7d with guards, scaling, and transitive 70% suppression.

    At most one candidate per subject is returned (highest severity, then shortest window),
    because active suppression admits only one active `growth_spike` per subject anyway.
    """
    now_utc = _as_utc(now_local)
    prefs = prefs or {}
    deltas: dict[str, dict[GrowthWindow, WindowDelta]] = {}
    for subject in subjects:
        points = _to_points(samples_by_subject.get(subject.subject_id, ()), now_utc)
        per_window: dict[GrowthWindow, WindowDelta] = {}
        for window, window_s in GROWTH_WINDOWS:
            wd = _window_delta(points, now_utc, window, window_s)
            if wd is not None and (
                wd.measurement_status == "complete" or not subject.subject_id.startswith("path:agent_")
            ):
                per_window[window] = wd
        deltas[subject.subject_id] = per_window

    descendants = _descendants_map(subjects)
    candidates: list[InsightCandidate] = []
    for subject in subjects:
        sid = subject.subject_id
        pref = _pref(prefs, sid)
        if pref.muted:
            continue
        eff = effective_sensitivity(preset, pref.sensitivity_multiplier)
        best: tuple[WindowDelta, InsightSeverity] | None = None
        for window, _ in GROWTH_WINDOWS:
            wd = deltas[sid].get(window)
            if wd is None:
                continue
            severity = evaluate_growth_window(wd, eff)
            if severity is None:
                continue
            suppressed = any(
                (child_wd := deltas.get(desc, {}).get(window)) is not None
                and child_wd.delta_bytes >= PARENT_CHILD_SUPPRESSION_RATIO * wd.delta_bytes
                for desc in descendants.get(sid, ())
            )
            if suppressed:
                continue
            if best is None or SEVERITY_RANK[severity] > SEVERITY_RANK[best[1]]:
                best = (wd, severity)
        if best is None:
            continue
        wd, severity = best
        baseline_bytes = wd.baseline.bytes or 0
        delta_pct = round(wd.delta_bytes / baseline_bytes * 100.0, 1) if baseline_bytes > 0 else None
        payload = InsightPayload(
            measurement_status=wd.measurement_status,
            window=wd.window,
            baseline_bytes=wd.baseline.bytes,
            current_bytes=wd.current.bytes,
            delta_bytes=wd.delta_bytes,
            delta_pct=delta_pct,
        )
        if not is_synthetic:
            payload = with_growth_evidence(
                payload, wd, now_utc=now_utc, samples_by_subject=samples_by_subject,
                subjects=subjects, prefs=prefs,
            )
        candidates.append(
            InsightCandidate(
                kind="growth_spike",
                subject_id=sid,
                severity=severity,
                payload=payload,
                fingerprint=build_insight_fingerprint(
                    "growth_spike", sid, now_local, is_synthetic=is_synthetic, window=wd.window
                ),
            )
        )
    return candidates


def detect_volume_pressure(
    samples: Sequence[RawSample],
    *,
    now_local: datetime,
    muted: bool = False,
    is_synthetic: bool = False,
    subject_id: str = VOLUME_SUBJECT_ID,
) -> InsightCandidate | None:
    """`volume_pressure` from literal `detail.free_bytes` / `detail.total_bytes` (un-downsampled)."""
    now_utc = _as_utc(now_local)
    points = _to_points(samples, now_utc)
    if not points:
        return None
    current = points[-1]
    cur = current.sample
    free_now = cur.detail.free_bytes
    if cur.status == "unavailable" or free_now is None:
        return None
    total = cur.detail.total_bytes

    projected: float | None = None
    slope_points = [
        p
        for p in points
        if p.sample.status != "unavailable" and p.sample.detail.free_bytes is not None
    ]
    prev = _select_baseline_point(slope_points, now_utc, VOLUME_SLOPE_WINDOW_S)
    if prev is not None and prev.at < current.at and prev.sample.detail.free_bytes is not None:
        dt_days = (current.at - prev.at).total_seconds() / 86400.0
        slope = (free_now - prev.sample.detail.free_bytes) / dt_days
        if slope < 0:
            projected = max(0.0, (free_now - PROJECTION_FLOOR_BYTES) / abs(slope))

    severity: InsightSeverity | None = None
    if free_now < URGENT_FREE_BYTES:
        severity = "urgent"
    elif (total is not None and total > 0 and free_now / total < LOW_FREE_RATIO) or (
        projected is not None and projected <= PROJECTION_WARN_DAYS
    ):
        severity = "warn"
    if severity is None:
        return None
    # muted = 1 suppresses non-urgent volume_pressure; urgent (<2 GiB) bypasses.
    if muted and severity != "urgent":
        return None
    payload = InsightPayload(
        measurement_status="partial" if cur.status == "partial" else "complete",
        current_bytes=cur.bytes,
        free_bytes=free_now,
        projected_days_to_5gib=round(projected, 2) if projected is not None else None,
    )
    return InsightCandidate(
        kind="volume_pressure",
        subject_id=subject_id,
        severity=severity,
        payload=payload,
        fingerprint=build_insight_fingerprint(
            "volume_pressure", subject_id, now_local, is_synthetic=is_synthetic, severity=severity
        ),
    )


def snap_interval_days(median_days: float) -> int:
    """Snap downward to `{1, 3, 7, 14, 30}`, clamping `< 1` to `1`."""
    snapped = CHURN_INTERVAL_SNAPS[0]
    for option in CHURN_INTERVAL_SNAPS:
        if option <= median_days:
            snapped = option
    return snapped


def find_churn_cycles(samples: Sequence[RawSample], *, now_local: datetime) -> list[ChurnCycle]:
    """Detect rise-then-drop cycles over complete samples only (partial/unavailable ignored).

    A cycle is a local peak rising `>= max(1 GiB, 0.30 * prior_peak)` above the preceding
    trough, followed within `<= 6h` by a drop of `>= max(1 GiB, 0.70 * rise)`. `prior_peak`
    is the peak of the previous detected cycle (0 before the first cycle).
    """
    now_utc = _as_utc(now_local)
    since = now_utc - CHURN_LOOKBACK
    points = [
        p
        for p in _to_points(samples, now_utc)
        if p.at >= since and p.sample.status == "complete" and p.sample.bytes is not None
    ]
    if len(points) < 3:
        return []
    cycles: list[ChurnCycle] = []
    first_bytes = points[0].sample.bytes or 0
    trough = first_bytes
    peak, peak_at = first_bytes, points[0].at
    prior_peak = 0
    for p in points[1:]:
        value = p.sample.bytes or 0
        if value > peak:
            peak, peak_at = value, p.at
        rise = peak - trough
        rise_needed = max(CHURN_MIN_DELTA_BYTES, CHURN_RISE_RATIO * prior_peak)
        drop_needed = max(CHURN_MIN_DELTA_BYTES, CHURN_DROP_RATIO * rise)
        if rise >= rise_needed and peak - value >= drop_needed:
            if p.at - peak_at <= CHURN_MAX_DROP_LAG:
                cycles.append(
                    ChurnCycle(
                        trough_bytes=trough,
                        peak_at=peak_at,
                        peak_bytes=peak,
                        drop_at=p.at,
                        drop_bytes=peak - value,
                    )
                )
                prior_peak = peak
            trough = value
            peak, peak_at = value, p.at
        elif value < trough:
            trough = value
            peak, peak_at = value, p.at
    return cycles


def _docker_reclaimable(sample: RawSample) -> tuple[int, int] | None:
    breakdown = sample.detail.docker_breakdown
    if breakdown is None:
        return None
    return int(breakdown.get("build_cache_reclaimable", 0)), int(
        breakdown.get("images_reclaimable", 0)
    )


def _default_recipe(subject: WatchSubjectDef) -> CleanupRecipeId | None:
    if subject.subject_id == DOCKER_SUBJECT_ID:
        return "docker_builder_prune"
    return subject.recipe_ids[0] if subject.recipe_ids else None


def detect_churn(
    samples: Sequence[RawSample],
    subject: WatchSubjectDef,
    *,
    now_local: datetime,
    muted: bool = False,
    has_enabled_routine: bool = False,
    recently_dismissed: bool = False,
    is_synthetic: bool = False,
) -> InsightCandidate | None:
    """`churn_cycle` (30d recurring pattern) plus the known-app Docker `>= 10 GiB` rule."""
    if muted or has_enabled_routine or recently_dismissed:
        return None
    sid = subject.subject_id
    fingerprint = build_insight_fingerprint("churn_cycle", sid, now_local, is_synthetic=is_synthetic)
    cycles = find_churn_cycles(samples, now_local=now_local)
    if len(cycles) >= CHURN_MIN_CYCLES:
        drop_times = [c.drop_at for c in cycles]
        intervals = [
            (b - a).total_seconds() / 86400.0 for a, b in zip(drop_times, drop_times[1:], strict=False)
        ]
        median_interval = statistics.median(intervals)
        mean_interval = statistics.fmean(intervals)
        cv = statistics.pstdev(intervals) / mean_interval if mean_interval > 0 else 0.0
        payload = InsightPayload(
            window="30d",
            cycle_count=len(cycles),
            interval_days=snap_interval_days(median_interval),
            interval_cv=round(cv, 3),
            typical_peak_bytes=int(statistics.median(c.peak_bytes for c in cycles)),
            current_bytes=None,
            recipe_id=_default_recipe(subject),
        )
        return InsightCandidate(
            kind="churn_cycle",
            subject_id=sid,
            severity="info",
            payload=payload,
            fingerprint=fingerprint,
        )

    if sid != DOCKER_SUBJECT_ID:
        return None
    now_utc = _as_utc(now_local)
    since = now_utc - CHURN_LOOKBACK
    points = [p for p in _to_points(samples, now_utc) if p.at >= since]
    if not points or points[-1].sample.status != "complete":
        return None
    latest = points[-1]
    latest_reclaim = _docker_reclaimable(latest.sample)
    if latest_reclaim is None:
        return None
    build_cache, images = latest_reclaim
    total_reclaim = build_cache + images
    if total_reclaim < DOCKER_RECLAIM_THRESHOLD_BYTES:
        return None
    older = [
        p
        for p in points
        if p.sample.status == "complete"
        and p.at <= now_utc - DOCKER_RECLAIM_MIN_AGE
        and _docker_reclaimable(p.sample) is not None
    ]
    if not older:
        return None
    earliest = _docker_reclaimable(older[0].sample)
    if earliest is None or not total_reclaim > sum(earliest):
        return None
    recipe: CleanupRecipeId = (
        "docker_image_prune_dangling" if images > build_cache else "docker_builder_prune"
    )
    payload = InsightPayload(
        window="30d",
        interval_days=DOCKER_INTERVAL_DAYS,
        current_bytes=total_reclaim,
        typical_peak_bytes=total_reclaim,
        baseline_bytes=sum(earliest),
        delta_bytes=total_reclaim - sum(earliest),
        recipe_id=recipe,
    )
    return InsightCandidate(
        kind="churn_cycle",
        subject_id=sid,
        severity="info",
        payload=payload,
        fingerprint=fingerprint,
    )


def detect_routine_due(
    routines: Sequence[StewardRoutineItem],
    *,
    now_local: datetime,
    is_synthetic: bool = False,
) -> list[InsightCandidate]:
    """`routine_due` for enabled routines whose `next_due_at <= now` (bypasses `muted`)."""
    now_utc = _as_utc(now_local)
    tz = now_local.tzinfo
    out: list[InsightCandidate] = []
    for routine in routines:
        if not routine.enabled:
            continue
        due_at = parse_utc_iso(routine.next_due_at)
        if due_at > now_utc:
            continue
        payload = InsightPayload(
            routine_id=routine.id,
            recipe_id=routine.recipe_id,
            interval_days=routine.interval_days,
        )
        out.append(
            InsightCandidate(
                kind="routine_due",
                subject_id=routine.subject_id,
                severity="info",
                payload=payload,
                fingerprint=build_insight_fingerprint(
                    "routine_due",
                    routine.subject_id,
                    now_local,
                    is_synthetic=is_synthetic,
                    routine_id=routine.id,
                    due_date_local=due_at.astimezone(tz),
                ),
            )
        )
    return out


_KIND_ORDER: Mapping[str, int] = {
    "volume_pressure": 0,
    "growth_spike": 1,
    "routine_due": 2,
    "churn_cycle": 3,
}


def candidate_sort_key(candidate: InsightCandidate) -> tuple[int, int, int, str]:
    """Deterministic sequential evaluation order: severity desc, kind, window, subject."""
    return (
        -SEVERITY_RANK[candidate.severity],
        _KIND_ORDER.get(candidate.kind, 9),
        _WINDOW_ORDER.get(candidate.payload.window or "", 9),
        candidate.subject_id,
    )


__all__ = [
    "CHURN_DISMISS_SUPPRESSION",
    "CHURN_LOOKBACK",
    "DOCKER_SUBJECT_ID",
    "GIB",
    "GROWTH_WINDOWS",
    "PRESET_FACTOR",
    "SOURCE_ALIGNMENT",
    "URGENT_FREE_BYTES",
    "VOLUME_SUBJECT_ID",
    "ChurnCycle",
    "InsightCandidate",
    "WindowDelta",
    "candidate_sort_key",
    "compute_window_delta",
    "detect_churn",
    "detect_growth",
    "detect_routine_due",
    "detect_volume_pressure",
    "effective_sensitivity",
    "evaluate_growth_window",
    "find_churn_cycles",
    "growth_abs_threshold",
    "select_baseline",
    "snap_interval_days",
    "with_growth_evidence",
]
