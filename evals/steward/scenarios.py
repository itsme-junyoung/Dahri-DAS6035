"""Labelled Proactive Storage Steward eval scenarios (Wave 1B, Master Plan §2.2).

Each scenario seeds a deterministic sample history (KST local time), replays one or more
scheduler ticks through `StewardInsightEvaluator` over a real `SqliteStewardStore`, and labels
the `(kind, subject_id)` insights that a correct steward must (and must only) raise.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dahri_core.schemas import (
    CleanupRecipeId,
    SampleDetailPayload,
    SampleMethod,
    SampleStatus,
    StewardConfig,
)
from dahri_core.steward.contracts import RawSample, WatchSubjectDef, to_utc_iso
from dahri_core.steward.copy_ko import subject_kind_from_id

GIB = 1024**3
KST = timezone(timedelta(hours=9), name="KST")
# Thursday 2026-12-10 14:00 KST (outside default quiet hours 22:00-09:00).
BASE_NOW = datetime(2026, 12, 10, 14, 0, tzinfo=KST)


def _subject(
    subject_id: str,
    label_ko: str,
    parent: str | None,
    recipe_ids: tuple[CleanupRecipeId, ...],
    interval_minutes: int = 30,
) -> WatchSubjectDef:
    kind = subject_kind_from_id(subject_id)
    return WatchSubjectDef(
        subject_id=subject_id,
        label_ko=label_ko,
        kind=kind,
        path=None if kind != "path" else Path("/tmp/dahri-eval") / subject_id.split(":", 1)[1],
        parent_subject_id=parent,
        recipe_ids=recipe_ids,
        interval_minutes=interval_minutes,
    )


CATALOG: Mapping[str, WatchSubjectDef] = {
    s.subject_id: s
    for s in (
        _subject("volume:root", "Mac 저장 공간", None, (), 5),
        _subject("app:docker", "Docker Desktop", "volume:root", ("docker_builder_prune", "docker_image_prune_dangling")),
        _subject("path:xcode_derived_data", "Xcode 빌드 캐시", "volume:root", ("path_quarantine",)),
        _subject("path:core_simulator", "Xcode 시뮬레이터", "volume:root", ("simctl_delete_unavailable",), 60),
        _subject("path:library_caches", "시스템·앱 캐시", "volume:root", ("path_quarantine",), 60),
        _subject("path:brew_cache", "Homebrew 캐시", "path:library_caches", ("brew_cleanup", "path_quarantine")),
        _subject("path:npm_cache", "npm 캐시", "volume:root", ("path_quarantine",)),
        _subject("path:pnpm_store", "pnpm 스토어", "volume:root", ("path_quarantine",)),
        _subject("path:uv_cache", "uv 캐시", "volume:root", ("path_quarantine",)),
        _subject("path:ollama_models", "Ollama 모델", "volume:root", (), 60),
    )
}


@dataclass(frozen=True)
class Tick:
    """One scheduler tick. `actions` run before evaluation (`act:<subject_id>` marks acted)."""

    at: datetime
    actions: tuple[str, ...] = ()


@dataclass(frozen=True)
class RoutineSeed:
    subject_id: str
    recipe_id: CleanupRecipeId | None
    interval_days: int
    next_due_at: datetime
    enabled: bool = True


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    subject_ids: tuple[str, ...]
    samples: tuple[RawSample, ...]
    expected: frozenset[tuple[str, str]]
    ticks: tuple[Tick, ...] = (Tick(BASE_NOW),)
    config: StewardConfig = field(default_factory=StewardConfig)
    prefs: Mapping[str, tuple[bool, float]] = field(default_factory=dict)
    routines: tuple[RoutineSeed, ...] = ()
    pre_delivered_real: int = 0
    is_synthetic: bool = False
    degraded: bool = False
    tags: tuple[str, ...] = ()


# --- Sample generators ---

ValueFn = Callable[[float], int | None]


def _sid(subject_id: str, at: datetime, salt: str) -> str:
    return "smp-" + hashlib.sha256(f"{subject_id}|{to_utc_iso(at)}|{salt}".encode()).hexdigest()[:16]


def series(
    subject_id: str,
    value_at: ValueFn,
    *,
    start_h: float,
    end_h: float = 0.0,
    step_min: int = 30,
    now: datetime = BASE_NOW,
    status_at: Callable[[float], SampleStatus] | None = None,
    detail_at: Callable[[float], SampleDetailPayload] | None = None,
    synthetic: bool = False,
) -> list[RawSample]:
    """Samples from `now + start_h` to `now + end_h` (hours, inclusive) every `step_min`."""
    out: list[RawSample] = []
    step_h = step_min / 60.0
    n = round((end_h - start_h) / step_h)
    method: SampleMethod = "synthetic" if synthetic else (
        "statvfs" if subject_id.startswith("volume:") else "docker_df" if subject_id.startswith("app:") else "path_walk"
    )
    for i in range(n + 1):
        t_h = start_h + i * step_h
        at = now + timedelta(hours=t_h)
        status: SampleStatus = status_at(t_h) if status_at is not None else "complete"
        value = value_at(t_h) if status != "unavailable" else None
        out.append(
            RawSample(
                id=_sid(subject_id, at, "s"),
                subject_id=subject_id,
                measured_at=to_utc_iso(at),
                bytes=value,
                status=status,
                method=method,
                detail=detail_at(t_h) if detail_at is not None else SampleDetailPayload(),
            )
        )
    return out


def flat(level_gib: float) -> ValueFn:
    return lambda _t: int(level_gib * GIB)


def spike(base_gib: float, delta_gib: float, *, start_h: float = -1.0, end_h: float = 0.0) -> ValueFn:
    """Flat `base` until `start_h`, then linear `+delta` reaching full at `end_h` (and after)."""

    def fn(t: float) -> int:
        if t <= start_h:
            return int(base_gib * GIB)
        frac = min(1.0, (t - start_h) / (end_h - start_h))
        return int((base_gib + delta_gib * frac) * GIB)

    return fn


def sawtooth(trough_gib: float, peak_gib: float, *, period_days: float, last_drop_h: float) -> ValueFn:
    """Linear rise trough->peak over `period_days`, instant drop at `last_drop_h - k*period`."""
    period_h = period_days * 24.0

    def fn(t: float) -> int:
        elapsed = (t - last_drop_h) % period_h
        return int((trough_gib + (peak_gib - trough_gib) * elapsed / period_h) * GIB)

    return fn


def volume_series(
    free_at: Callable[[float], float],
    *,
    total_gib: float,
    start_h: float,
    end_h: float = 0.0,
    step_min: int = 30,
    now: datetime = BASE_NOW,
    status_at: Callable[[float], SampleStatus] | None = None,
) -> list[RawSample]:
    def detail(t: float) -> SampleDetailPayload:
        return SampleDetailPayload(free_bytes=int(free_at(t) * GIB), total_bytes=int(total_gib * GIB))

    return series(
        "volume:root",
        lambda t: int((total_gib - free_at(t)) * GIB),
        start_h=start_h,
        end_h=end_h,
        step_min=step_min,
        now=now,
        status_at=status_at,
        detail_at=detail,
    )


def _exp(*pairs: tuple[str, str]) -> frozenset[tuple[str, str]]:
    return frozenset(pairs)


def _at(day_offset: int, hh: int, mm: int = 0) -> datetime:
    base = BASE_NOW.replace(hour=hh, minute=mm)
    return base + timedelta(days=day_offset)


def _hours_from_base(dt: datetime) -> float:
    return (dt - BASE_NOW).total_seconds() / 3600.0


# --- Scenario catalogue ---


def build_scenarios() -> list[Scenario]:
    s: list[Scenario] = []

    # 1. 1h spike on DerivedData (+8 GiB in the last hour).
    s.append(Scenario(
        name="derived-data-1h-spike",
        description="Xcode DerivedData grows +8 GiB within the last hour.",
        subject_ids=("path:xcode_derived_data",),
        samples=tuple(series("path:xcode_derived_data", spike(12, 8), start_h=-48)),
        expected=_exp(("growth_spike", "path:xcode_derived_data")),
        tags=("growth", "1h"),
    ))

    # 2. Steady 7d growth on Homebrew cache (+24 GiB over 7 days).
    s.append(Scenario(
        name="brew-steady-7d-growth",
        description="Homebrew cache grows linearly from 20 to 44 GiB over 7 days (7d window only).",
        subject_ids=("path:brew_cache",),
        samples=tuple(series("path:brew_cache", lambda t: int((44 + 24 * t / 168) * GIB), start_h=-168, step_min=60)),
        expected=_exp(("growth_spike", "path:brew_cache")),
        tags=("growth", "7d"),
    ))

    # 3. 24h percentage growth (+25% on a 4 GiB npm cache).
    s.append(Scenario(
        name="npm-24h-pct-growth",
        description="npm cache grows 4 -> 5 GiB (+25%) over 24h; below 5 GiB absolute.",
        subject_ids=("path:npm_cache",),
        samples=tuple(series("path:npm_cache", lambda t: int((4 + max(0.0, (t + 24) / 24)) * GIB) if t > -24 else 4 * GIB, start_h=-48)),
        expected=_exp(("growth_spike", "path:npm_cache")),
        tags=("growth", "24h", "pct"),
    ))

    # 4. Noise: sub-threshold oscillation.
    s.append(Scenario(
        name="noise-oscillation",
        description="Caches oscillate +-300 MB around steady levels; zero insights.",
        subject_ids=("path:uv_cache", "path:npm_cache"),
        samples=tuple(
            series("path:uv_cache", lambda t: int((6 + 0.3 * ((int(t * 2) % 2) * 2 - 1)) * GIB), start_h=-168, step_min=60)
            + series("path:npm_cache", lambda t: int((3 + 0.25 * ((int(t) % 3) - 1)) * GIB), start_h=-168, step_min=60)
        ),
        expected=_exp(),
        tags=("noise",),
    ))

    # 5. Sub-threshold 1h growth (+3 GiB, conservative preset).
    s.append(Scenario(
        name="derived-data-subthreshold",
        description="DerivedData +3 GiB in 1h with only 2h of history; below 5 GiB threshold.",
        subject_ids=("path:xcode_derived_data",),
        samples=tuple(series("path:xcode_derived_data", spike(20, 3), start_h=-2)),
        expected=_exp(),
        tags=("growth", "negative"),
    ))

    # 6. Partial baseline: never compare against an incomplete walk.
    s.append(Scenario(
        name="partial-baseline-guard",
        description="Baseline samples are partial (timed-out walk); +10 GiB must not alert.",
        subject_ids=("path:core_simulator",),
        samples=tuple(series(
            "path:core_simulator",
            spike(10, 10),
            start_h=-48,
            status_at=lambda t: "partial" if t < -0.25 else "complete",
        )),
        expected=_exp(),
        degraded=True,
        tags=("guard", "partial"),
    ))

    # 7. Unavailable current: stopped Docker daemon.
    s.append(Scenario(
        name="docker-unavailable-current",
        description="Docker daemon stopped (latest sample unavailable, bytes=None); zero insights.",
        subject_ids=("app:docker",),
        samples=tuple(series(
            "app:docker",
            spike(30, 15),
            start_h=-48,
            status_at=lambda t: "unavailable" if t > -0.75 else "complete",
        )),
        expected=_exp(),
        degraded=True,
        tags=("guard", "unavailable"),
    ))

    # 8. complete -> partial with delta >= abs threshold (valid lower bound).
    s.append(Scenario(
        name="partial-current-lower-bound",
        description="Complete baseline, partial current still +9 GiB above: valid lower-bound alert.",
        subject_ids=("path:ollama_models",),
        samples=tuple(series(
            "path:ollama_models",
            spike(30, 9),
            start_h=-48,
            status_at=lambda t: "partial" if t > -0.25 else "complete",
        )),
        expected=_exp(("growth_spike", "path:ollama_models")),
        degraded=True,
        tags=("guard", "partial"),
    ))

    # 9. complete -> partial with pct-only growth (not a valid lower bound).
    s.append(Scenario(
        name="partial-current-pct-only",
        description="Partial current with +30% / +1.2 GiB growth (pct-only) must not alert.",
        subject_ids=("path:npm_cache",),
        samples=tuple(series(
            "path:npm_cache",
            lambda t: int(4 * GIB if t <= -24 else 5.2 * GIB),
            start_h=-48,
            status_at=lambda t: "partial" if t > -0.25 else "complete",
        )),
        expected=_exp(),
        degraded=True,
        tags=("guard", "partial"),
    ))

    # 10. Transitive parent-child suppression (brew explains library_caches and volume:root).
    s.append(Scenario(
        name="parent-child-suppression",
        description="brew_cache +9 GiB explains library_caches +10 GiB and volume used +10 GiB.",
        subject_ids=("volume:root", "path:library_caches", "path:brew_cache"),
        samples=tuple(
            volume_series(lambda t: 200.0 if t <= -1 else 200.0 - 10.0 * min(1.0, t + 1), total_gib=1000, start_h=-48)
            + series("path:library_caches", spike(30, 10), start_h=-48)
            + series("path:brew_cache", spike(5, 9), start_h=-48)
        ),
        expected=_exp(("growth_spike", "path:brew_cache")),
        tags=("growth", "suppression"),
    ))

    # 11. Parent alerts when the child does not explain >= 70%.
    s.append(Scenario(
        name="parent-not-suppressed",
        description="library_caches +10 GiB with brew_cache only +2 GiB: parent alert; volume suppressed.",
        subject_ids=("volume:root", "path:library_caches", "path:brew_cache"),
        samples=tuple(
            volume_series(lambda t: 200.0 if t <= -1 else 200.0 - 10.0 * min(1.0, t + 1), total_gib=1000, start_h=-48)
            + series("path:library_caches", spike(30, 10), start_h=-48)
            + series("path:brew_cache", spike(20, 2), start_h=-48)
        ),
        expected=_exp(("growth_spike", "path:library_caches")),
        tags=("growth", "suppression"),
    ))

    # 12. Urgent volume pressure (< 2 GiB free).
    s.append(Scenario(
        name="volume-urgent",
        description="Only 1.5 GiB free on a 500 GiB volume: urgent volume_pressure.",
        subject_ids=("volume:root",),
        samples=tuple(volume_series(lambda _t: 1.5, total_gib=500, start_h=-48)),
        expected=_exp(("volume_pressure", "volume:root")),
        tags=("volume", "urgent"),
    ))

    # 13. Warn: < 10% free.
    s.append(Scenario(
        name="volume-low-ratio",
        description="40 GiB free of 500 GiB (8%): warn volume_pressure.",
        subject_ids=("volume:root",),
        samples=tuple(volume_series(lambda _t: 40.0, total_gib=500, start_h=-48)),
        expected=_exp(("volume_pressure", "volume:root")),
        tags=("volume", "ratio"),
    ))

    # 14. Warn: projected to fall below 5 GiB within 3 days (24h slope).
    s.append(Scenario(
        name="volume-slope-projection",
        description="Free 16 -> 12 GiB in 24h (100 GiB volume): ~1.75 days to 5 GiB.",
        subject_ids=("volume:root",),
        samples=tuple(volume_series(lambda t: 12.0 - 4.0 * t / 24.0 if t >= -24 else 16.0, total_gib=100, start_h=-48)),
        expected=_exp(("volume_pressure", "volume:root")),
        tags=("volume", "slope"),
    ))

    # 15. Healthy, slowly declining volume.
    s.append(Scenario(
        name="volume-healthy-slow-decline",
        description="60 GiB free of 200 GiB, -1 GiB/day: ~55 days to 5 GiB; zero insights.",
        subject_ids=("volume:root",),
        samples=tuple(volume_series(lambda t: 60.0 - t / 24.0, total_gib=200, start_h=-48)),
        expected=_exp(),
        tags=("volume", "negative"),
    ))

    # 16. Volume probe unavailable.
    s.append(Scenario(
        name="volume-unavailable",
        description="Latest volume sample unavailable after low readings: zero insights.",
        subject_ids=("volume:root",),
        samples=tuple(volume_series(
            lambda _t: 30.0,
            total_gib=500,
            start_h=-48,
            status_at=lambda t: "unavailable" if t > -0.25 else "complete",
        )),
        expected=_exp(),
        degraded=True,
        tags=("volume", "unavailable"),
    ))

    # 17. Muted subject: growth suppressed.
    s.append(Scenario(
        name="muted-growth",
        description="Muted DerivedData +8 GiB spike: sampling continues, no insight.",
        subject_ids=("path:xcode_derived_data",),
        samples=tuple(series("path:xcode_derived_data", spike(12, 8), start_h=-48)),
        expected=_exp(),
        prefs={"path:xcode_derived_data": (True, 1.0)},
        tags=("muted",),
    ))

    # 18. Muted volume: warn suppressed.
    s.append(Scenario(
        name="muted-volume-warn",
        description="Muted volume:root with 8% free: non-urgent warn suppressed.",
        subject_ids=("volume:root",),
        samples=tuple(volume_series(lambda _t: 40.0, total_gib=500, start_h=-48)),
        expected=_exp(),
        prefs={"volume:root": (True, 1.0)},
        tags=("muted", "volume"),
    ))

    # 19. Muted volume: urgent bypasses mute.
    s.append(Scenario(
        name="muted-volume-urgent",
        description="Muted volume:root with 1.5 GiB free: urgent bypasses muted.",
        subject_ids=("volume:root",),
        samples=tuple(volume_series(lambda _t: 1.5, total_gib=500, start_h=-48)),
        expected=_exp(("volume_pressure", "volume:root")),
        prefs={"volume:root": (True, 1.0)},
        tags=("muted", "volume", "urgent"),
    ))

    # 20. Docker weekly churn (4 cycles, 7d interval).
    s.append(Scenario(
        name="docker-weekly-churn",
        description="Docker grows 20 -> 35 GiB weekly then is pruned: churn_cycle every 7 days.",
        subject_ids=("app:docker",),
        samples=tuple(series("app:docker", sawtooth(20, 35, period_days=7, last_drop_h=-12), start_h=-30 * 24 + 1, step_min=60)),
        expected=_exp(("churn_cycle", "app:docker")),
        tags=("churn",),
    ))

    # 21. npm 3-day churn.
    s.append(Scenario(
        name="npm-3day-churn",
        description="npm cache fills 1 -> 4 GiB and is cleared every 3 days: churn_cycle.",
        subject_ids=("path:npm_cache",),
        samples=tuple(series("path:npm_cache", sawtooth(1, 4, period_days=3, last_drop_h=-6), start_h=-30 * 24 + 1, step_min=60)),
        expected=_exp(("churn_cycle", "path:npm_cache")),
        tags=("churn",),
    ))

    # 22. Single cycle only.
    s.append(Scenario(
        name="single-cycle-no-churn",
        description="One fill/clear cycle in 30 days is not a pattern.",
        subject_ids=("path:pnpm_store",),
        samples=tuple(series(
            "path:pnpm_store",
            lambda t: int((2 + 6 * (t + 400) / 200) * GIB) if -400 < t <= -200 else 2 * GIB,
            start_h=-30 * 24 + 1,
            step_min=60,
        )),
        expected=_exp(),
        tags=("churn", "negative"),
    ))

    # 23. Churn suppressed by an existing enabled routine.
    s.append(Scenario(
        name="churn-suppressed-by-routine",
        description="Docker weekly churn but an enabled routine already exists (not yet due).",
        subject_ids=("app:docker",),
        samples=tuple(series("app:docker", sawtooth(20, 35, period_days=7, last_drop_h=-12), start_h=-30 * 24 + 1, step_min=60)),
        expected=_exp(),
        routines=(RoutineSeed("app:docker", "docker_builder_prune", 7, BASE_NOW + timedelta(days=3)),),
        tags=("churn", "routine"),
    ))

    def docker_detail(build_from: float, build_to: float) -> Callable[[float], SampleDetailPayload]:
        def fn(t: float) -> SampleDetailPayload:
            frac = (t + 72) / 72
            build = build_from + (build_to - build_from) * frac
            return SampleDetailPayload(docker_breakdown={
                "images_reclaimable": 3 * GIB,
                "build_cache_reclaimable": int(build * GIB),
                "volumes_reclaimable": 0,
                "containers_bytes": GIB,
            })
        return fn

    # 24. Known-app Docker rule: reclaimable >= 10 GiB and growing.
    s.append(Scenario(
        name="docker-reclaimable-accumulating",
        description="Docker build cache + images reclaimable 8 -> 12 GiB over 3 days.",
        subject_ids=("app:docker",),
        samples=tuple(series("app:docker", lambda t: int((40 + 4 * (t + 72) / 72) * GIB), start_h=-72, step_min=60, detail_at=docker_detail(5, 9))),
        expected=_exp(("churn_cycle", "app:docker")),
        tags=("churn", "docker"),
    ))

    # 25. Known-app Docker rule: >= 10 GiB but flat.
    s.append(Scenario(
        name="docker-reclaimable-flat",
        description="Docker reclaimable steady at 12 GiB for 3 days: not accumulating.",
        subject_ids=("app:docker",),
        samples=tuple(series("app:docker", flat(45), start_h=-72, step_min=60, detail_at=docker_detail(9, 9))),
        expected=_exp(),
        tags=("churn", "docker", "negative"),
    ))

    # 26. Routine due.
    s.append(Scenario(
        name="routine-due",
        description="Enabled Homebrew cleanup routine became due an hour ago.",
        subject_ids=("path:brew_cache",),
        samples=tuple(series("path:brew_cache", flat(4), start_h=-24)),
        expected=_exp(("routine_due", "path:brew_cache")),
        routines=(RoutineSeed("path:brew_cache", "brew_cleanup", 7, BASE_NOW - timedelta(hours=1)),),
        tags=("routine",),
    ))

    # 27. Sensitive preset lowers thresholds.
    s.append(Scenario(
        name="sensitive-preset",
        description="Sensitive preset (x0.5): +3 GiB in 1h crosses 2.5 GiB threshold.",
        subject_ids=("path:xcode_derived_data",),
        samples=tuple(series("path:xcode_derived_data", spike(20, 3), start_h=-2)),
        expected=_exp(("growth_spike", "path:xcode_derived_data")),
        config=StewardConfig(sensitivity_preset="sensitive"),
        tags=("sensitivity",),
    ))

    # 28. Dismissal back-off capped at x4.0.
    s.append(Scenario(
        name="sensitivity-multiplier-cap",
        description="Multiplier 4.0 after repeated dismissals: +8 GiB 1h is below 20 GiB.",
        subject_ids=("path:xcode_derived_data",),
        samples=tuple(series("path:xcode_derived_data", spike(20, 8), start_h=-2)),
        expected=_exp(),
        prefs={"path:xcode_derived_data": (False, 4.0)},
        tags=("sensitivity", "negative"),
    ))

    # 29. 7d window fallback baseline (only 5 days of history).
    s.append(Scenario(
        name="uv-7d-fallback-baseline",
        description="uv cache 2 -> 24 GiB over 5 days of history (fallback baseline).",
        subject_ids=("path:uv_cache",),
        samples=tuple(series("path:uv_cache", lambda t: int((24 + 22 * t / 120) * GIB), start_h=-120, step_min=60)),
        expected=_exp(("growth_spike", "path:uv_cache")),
        tags=("growth", "7d", "fallback"),
    ))

    # --- Interruption Budget scenarios (multi-tick) ---

    quiet_subjects = ("path:xcode_derived_data", "path:npm_cache", "path:uv_cache", "path:core_simulator")
    t_spike = _at(0, 23, 30)
    end_h = _hours_from_base(_at(1, 9, 30))
    sh = _hours_from_base(t_spike)
    s.append(Scenario(
        name="budget-quiet-hours-digest",
        description="4 spikes at 23:30 are queued; 03:00 stays silent; 09:05 flushes 1 DIGEST.",
        subject_ids=quiet_subjects,
        samples=tuple(
            sample
            for sid in quiet_subjects
            for sample in series(sid, spike(20, 8, start_h=sh - 1, end_h=sh), start_h=sh - 48, end_h=end_h)
        ),
        expected=frozenset(("growth_spike", sid) for sid in quiet_subjects),
        ticks=(Tick(t_spike), Tick(_at(1, 3, 0)), Tick(_at(1, 9, 5))),
        tags=("budget", "quiet"),
    ))

    cap_subjects = (
        "path:xcode_derived_data",
        "path:npm_cache",
        "path:uv_cache",
        "path:core_simulator",
        "path:pnpm_store",
    )
    end_h = _hours_from_base(_at(1, 10, 0))
    s.append(Scenario(
        name="budget-daily-cap",
        description="5 spikes at 14:00 with cap 3: 3 singles, 2 queued; next morning 1 DIGEST.",
        subject_ids=cap_subjects,
        samples=tuple(
            sample
            for sid in cap_subjects
            for sample in series(sid, spike(20, 8), start_h=-48, end_h=end_h)
        ),
        expected=frozenset(("growth_spike", sid) for sid in cap_subjects),
        ticks=(Tick(BASE_NOW), Tick(_at(0, 18, 0)), Tick(_at(1, 9, 30))),
        tags=("budget", "cap"),
    ))

    d1 = _at(-1, 20, 0)
    d2 = _at(0, 10, 0)
    h1, h2 = _hours_from_base(d1), _hours_from_base(d2)

    def two_spikes(t: float) -> int:
        level = 12.0 + 8.0 * max(0.0, min(1.0, t - (h1 - 1))) + 8.0 * max(0.0, min(1.0, t - (h2 - 1)))
        return int(level * GIB)

    s.append(Scenario(
        name="budget-cooldown-across-midnight",
        description="Delivered 20:00; acted; new spike next day 10:00 stays queued until 24h cooldown ends.",
        subject_ids=("path:xcode_derived_data",),
        samples=tuple(series("path:xcode_derived_data", two_spikes, start_h=h1 - 48, end_h=_hours_from_base(_at(0, 21, 0)))),
        expected=_exp(("growth_spike", "path:xcode_derived_data")),
        ticks=(
            Tick(d1),
            Tick(d2, actions=("act:path:xcode_derived_data",)),
            Tick(_at(0, 10, 5)),
            Tick(_at(0, 20, 30)),
        ),
        tags=("budget", "cooldown"),
    ))

    t_quiet = _at(0, 23, 0)
    qh = _hours_from_base(t_quiet)
    s.append(Scenario(
        name="budget-urgent-exempt",
        description="Cap exhausted + quiet hours: urgent <2 GiB delivers immediately; spike queued.",
        subject_ids=("volume:root", "path:xcode_derived_data"),
        samples=tuple(
            volume_series(lambda _t: 1.5, total_gib=500, start_h=qh - 48, end_h=qh)
            + series("path:xcode_derived_data", spike(12, 8, start_h=qh - 1, end_h=qh), start_h=qh - 48, end_h=qh)
        ),
        expected=_exp(("volume_pressure", "volume:root"), ("growth_spike", "path:xcode_derived_data")),
        ticks=(Tick(t_quiet),),
        pre_delivered_real=3,
        tags=("budget", "urgent"),
    ))

    s.append(Scenario(
        name="budget-synthetic-isolation",
        description="Real cap exhausted; synthetic demo spike still delivers on its own budget.",
        subject_ids=("path:xcode_derived_data",),
        samples=tuple(series("path:xcode_derived_data", spike(12, 8), start_h=-48, synthetic=True)),
        expected=_exp(("growth_spike", "path:xcode_derived_data")),
        pre_delivered_real=3,
        is_synthetic=True,
        tags=("budget", "synthetic"),
    ))

    return s


SCENARIOS: tuple[Scenario, ...] = tuple(build_scenarios())

__all__ = [
    "BASE_NOW",
    "CATALOG",
    "GIB",
    "KST",
    "SCENARIOS",
    "RoutineSeed",
    "Scenario",
    "Tick",
    "build_scenarios",
    "flat",
    "sawtooth",
    "series",
    "spike",
    "volume_series",
]
