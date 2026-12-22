"""StewardService — Wave 1D orchestration over Wave 0 Ports (sampler, evaluator, executor, store, clock).

The service owns no SQL, no detector math and no budget logic:

- `StewardStore` (Wave 0) owns every steward table.
- `SubjectSamplerPort` (Wave 1A) owns cadence and probing.
- `InsightEvaluatorPort` (Wave 1B) owns detection AND delivery creation / digest / coalescing.
- `RecipeExecutorPort` (Wave 1C) owns preview / run security.

What lives here: the tick / `sample-now` sweep, synthetic `simulate` scenarios, read-model projection
for the HTTP routes, SSE fan-out, `subsystem="steward"` debug logging, and the `SQLITE_FULL`
(< 128 MiB free) in-memory overlay (Master Plan §1.4 C).
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol, cast, get_args

from dahri_core import product_scope
from dahri_core.config import DahriConfig
from dahri_core.errors import (
    SUBCODE_INSIGHT_ACTION_INVALID,
    SUBCODE_NOT_FOUND,
    SUBCODE_RECIPE_PREVIEW_MISMATCH,
    SUBCODE_RECIPE_UNAVAILABLE,
    SUBCODE_STEWARD_BUSY,
    BatchAlreadyCommittingError,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.schemas import (
    CleanupRecipeId,
    CleanupRecipePreview,
    CleanupRecipePreviewRequest,
    CleanupRecipeRunRequest,
    CleanupRunRecord,
    InsightActionRequest,
    InsightBucket,
    InsightPayload,
    InsightStatus,
    NotificationDeliveredResponse,
    PendingNotificationItem,
    PersonalReviewItem,
    PersonalReviewResponse,
    RoutineCreateRequest,
    RoutineDeleteResponse,
    RoutinePatchRequest,
    SampleDetailPayload,
    SeriesWindow,
    SimulateRequest,
    SimulateScenarioName,
    StewardConfig,
    StewardInsightItem,
    StewardRoutineItem,
    StewardStatusResponse,
    StorageSamplePoint,
    SubjectPrefsPatchRequest,
    SubjectSeriesResponse,
    WatchSubjectSummary,
)
from dahri_core.steward import cache_followup
from dahri_core.steward.budget import StewardInsightEvaluator, in_quiet_hours, local_midnight_utc
from dahri_core.steward.contracts import (
    CacheRemainder,
    Clock,
    InsightEvaluatorPort,
    RawSample,
    RecipeExecutorPort,
    StewardStore,
    SubjectPref,
    SubjectSamplerPort,
    SystemClock,
    WatchSubjectDef,
    new_cleanup_run_id,
    parse_utc_iso,
    to_utc_iso,
)
from dahri_core.steward.copy_ko import (
    BUILTIN_SUBJECT_LABELS_KO,
    project_insight_item,
    subject_kind_from_id,
    subject_label_ko,
)
from dahri_core.steward.detectors import (
    GROWTH_WINDOWS,
    SOURCE_ALIGNMENT,
    VOLUME_SUBJECT_ID,
    compute_window_delta,
    with_growth_evidence,
)
from dahri_core.steward.personal import PersonalObservations, matching_group, pending_candidates
from dahri_core.steward.store import _downsample_max_preserving
from dahri_core.storage.exclusions import classify_and_guard_candidate, is_sacred_protected

GIB = 1024**3
MIB = 1024**2
DISK_FULL_THRESHOLD_BYTES = 128 * MIB
MEM_DISK_FULL_ID = "mem-disk-full"
SERIES_WINDOW_DELTAS: Mapping[SeriesWindow, timedelta] = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
SIMULATE_SCENARIOS: tuple[SimulateScenarioName, ...] = cast(
    tuple[SimulateScenarioName, ...], get_args(SimulateScenarioName)
)
DEMO_SCENARIOS: tuple[SimulateScenarioName, ...] = (
    "docker-weekly",
    "derived-data-spike",
    "volume-pressure",
)
_BUCKET_STATUSES: Mapping[InsightBucket, tuple[InsightStatus, ...]] = {
    "active": ("new", "queued", "notified", "seen"),
    "snoozed": ("snoozed",),
    "history": ("dismissed", "acted"),
}
_UNREAD_STATUSES: frozenset[str] = frozenset({"new", "queued", "notified"})
_SPARKLINE_POINTS = 24
_CACHE_RECIPES = {
    "build_cache": ("path_quarantine", "docker_builder_prune_selected"),
    "cache_inactive": ("docker_builder_prune_stale",),
    "mole_growth": ("path_quarantine",),
}

StewardSseEvent = Literal[
    "steward_insight_created",
    "steward_insight_updated",
    "steward_cleanup_completed",
    "steward_sample_completed",
]


# --- Narrow structural seams for SSE + debug logging (avoids a steward -> api import) ---


class EventPublisher(Protocol):
    def publish(
        self,
        event_type: str,
        *,
        run_id: str = ...,
        data: dict[str, Any] | None = ...,
        ephemeral: bool = ...,
    ) -> Any: ...


class StewardDebugLogger(Protocol):
    def emit(
        self,
        *,
        level: Literal["DEBUG", "INFO", "WARNING", "ERROR"],
        subsystem: str,
        event: str,
        message: str,
        duration_ms: float | None = None,
        fields: dict[str, Any] | None = None,
        emit_sse: bool = True,
    ) -> Any: ...


# --- Synthetic Scenario Catalog (`POST /simulate`, `dahri steward simulate`) ---


def _syn_def(
    subject_id: str,
    *,
    parent: str | None,
    recipes: tuple[CleanupRecipeId, ...],
    interval: int = 30,
) -> WatchSubjectDef:
    return WatchSubjectDef(
        subject_id=subject_id,
        label_ko=BUILTIN_SUBJECT_LABELS_KO.get(subject_id, subject_id),
        kind=subject_kind_from_id(subject_id),
        path=None,  # synthetic subjects never carry host paths
        parent_subject_id=parent,
        recipe_ids=recipes,
        interval_minutes=interval,
    )


SYNTHETIC_SUBJECTS: tuple[WatchSubjectDef, ...] = (
    _syn_def("volume:root", parent=None, recipes=(), interval=5),
    _syn_def(
        "app:docker",
        parent="volume:root",
        recipes=("docker_builder_prune", "docker_image_prune_dangling"),
    ),
    _syn_def("path:xcode_derived_data", parent="volume:root", recipes=("path_quarantine",)),
    _syn_def("path:library_caches", parent="volume:root", recipes=("path_quarantine",), interval=60),
    _syn_def(
        "path:brew_cache",
        parent="path:library_caches",
        recipes=("brew_cleanup", "path_quarantine"),
    ),
    _syn_def("path:npm_cache", parent="volume:root", recipes=("path_quarantine",)),
)
_SYNTHETIC_SUBJECTS_BY_ID: Mapping[str, WatchSubjectDef] = {d.subject_id: d for d in SYNTHETIC_SUBJECTS}


def _syn_sample(
    scenario: str,
    idx: int,
    subject_id: str,
    measured: datetime,
    num_bytes: int,
    detail: SampleDetailPayload | None = None,
) -> RawSample:
    # Deterministic ids: re-running a scenario REPLACES its rows (INSERT OR REPLACE) instead of
    # overlaying a second, time-shifted copy that would look like fake churn to detectors.
    return RawSample(
        id=f"smp-syn-{scenario}-{idx:04d}",
        subject_id=subject_id,
        measured_at=to_utc_iso(measured),
        bytes=int(num_bytes),
        status="complete",
        method="synthetic",
        detail=detail or SampleDetailPayload(),
    )


def build_scenario_samples(scenario: SimulateScenarioName, now_utc: datetime) -> list[RawSample]:
    """Pure generator of synthetic `RawSample` series ending exactly at `now_utc` (Master Plan §1.4 E)."""
    now = now_utc.astimezone(UTC)
    out: list[RawSample] = []
    if scenario == "docker-weekly":
        # 3-week, 7-day churn on app:docker: 6 GiB -> 18 GiB over ~6.75d, dropped within 3h.
        step_h, n = 3, 166
        for i in range(n):
            t = (i * step_h) % 168
            used = 6 * GIB if t >= 165 else int(6 * GIB + 12 * GIB * (t / 162))
            reclaim = max(0, used - 6 * GIB)
            detail = SampleDetailPayload(
                docker_breakdown={
                    "images_reclaimable": reclaim // 5,
                    "build_cache_reclaimable": reclaim - reclaim // 5,
                    "volumes_reclaimable": 0,
                    "containers_bytes": 512 * MIB,
                }
            )
            measured = now - timedelta(hours=step_h * (n - 1 - i))
            out.append(_syn_sample(scenario, i, "app:docker", measured, used, detail))
    elif scenario == "derived-data-spike":
        # 48h flat ~4 GiB, then +8 GiB over the final 6h on Xcode DerivedData.
        n = 54
        for i in range(n):
            used = 4 * GIB + (i % 3) * 10 * MIB if i < 48 else int(4 * GIB + 8 * GIB * (i - 47) / 6)
            measured = now - timedelta(hours=n - 1 - i)
            out.append(_syn_sample(scenario, i, "path:xcode_derived_data", measured, used))
    elif scenario == "volume-pressure":
        # Free space 12 GiB -> 4.5 GiB over 2 days on a 500 GiB volume (bytes = used = total - free).
        total, n = 500 * GIB, 49
        for i in range(n):
            free = int(12 * GIB - (7.5 * GIB) * i / (n - 1))
            detail = SampleDetailPayload(free_bytes=free, total_bytes=total)
            measured = now - timedelta(hours=n - 1 - i)
            out.append(_syn_sample(scenario, i, "volume:root", measured, total - free, detail))
    elif scenario == "steady-growth":
        # +24 GiB linear over 7 days on the Homebrew cache (2h cadence).
        n = 85
        for i in range(n):
            used = int(2 * GIB + 24 * GIB * i / (n - 1))
            measured = now - timedelta(hours=2 * (n - 1 - i))
            out.append(_syn_sample(scenario, i, "path:brew_cache", measured, used))
    elif scenario == "noise":
        # Sub-threshold +/- 60 MiB oscillation around 2 GiB for 3 days: must yield 0 insights.
        n = 73
        for i in range(n):
            used = int(2 * GIB + ((i % 4) - 1.5) * 40 * MIB)
            measured = now - timedelta(hours=n - 1 - i)
            out.append(_syn_sample(scenario, i, "path:npm_cache", measured, used))
    else:  # pragma: no cover - guarded by Literal validation
        raise ValidationDahriError(f"Unknown simulate scenario: {scenario!r}", param="scenario")
    return out


def validate_scenario_name(name: str) -> SimulateScenarioName:
    """Validate a raw CLI/HTTP scenario name, raising 400 `ValidationDahriError` when invalid."""
    if name not in SIMULATE_SCENARIOS:
        raise ValidationDahriError(
            f"알 수 없는 시뮬레이션 시나리오예요: {name!r} (가능한 값: {', '.join(SIMULATE_SCENARIOS)})",
            param="scenario",
            details={"allowed": list(SIMULATE_SCENARIOS)},
        )
    return name


# --- Shared Trend Read-Model (reused by `mcp/server.py:dahri_get_storage_trends`) ---


@dataclass(frozen=True)
class SubjectTrend:
    latest: RawSample | None
    delta_24h_bytes: int | None
    delta_24h_pct: float | None
    delta_7d_bytes: int | None


def compute_subject_trend(
    store: StewardStore,
    subject_id: str,
    now_utc: datetime,
    *,
    synthetic: bool = False,
) -> SubjectTrend:
    """Compute latest sample + 24h/7d byte deltas from strictly real-only OR synthetic-only samples."""
    raw = store.list_raw_samples(subject_id, now_utc - timedelta(days=8), synthetic_only=synthetic)
    if not raw:
        return SubjectTrend(None, None, None, None)
    latest = raw[-1]

    def _delta(window: timedelta) -> tuple[int | None, float | None]:
        if latest.status != "complete" or latest.bytes is None:
            return None, None
        cutoff = now_utc - window
        baseline = next(
            (
                s
                for s in reversed(raw)
                if s.status == "complete" and s.bytes is not None and parse_utc_iso(s.measured_at) <= cutoff
            ),
            None,
        )
        if baseline is None or baseline.bytes is None:
            return None, None
        delta = latest.bytes - baseline.bytes
        pct = round(delta / baseline.bytes * 100.0, 2) if baseline.bytes > 0 else None
        return delta, pct

    d24, p24 = _delta(timedelta(hours=24))
    d7, _ = _delta(timedelta(days=7))
    return SubjectTrend(latest=latest, delta_24h_bytes=d24, delta_24h_pct=p24, delta_7d_bytes=d7)


def series_points(
    store: StewardStore,
    subject_id: str,
    since_utc: datetime,
    *,
    synthetic: bool,
    max_points: int,
) -> list[StorageSamplePoint]:
    """Real-only (`query_series`) or synthetic-only downsampled series — never a mix of both."""
    if not synthetic:
        return store.query_series(subject_id, since_utc, include_synthetic=False, max_points=max_points)
    raw = store.list_raw_samples(subject_id, since_utc, synthetic_only=True)
    points = [
        StorageSamplePoint(measured_at=s.measured_at, bytes=s.bytes, status=s.status, method=s.method)
        for s in raw
    ]
    return _downsample_max_preserving(points, max_points)


# --- SQLITE_FULL In-Memory Overlay ---


@dataclass
class _DiskFullOverlay:
    free_bytes: int | None
    created_at: str
    status: InsightStatus = "new"
    snooze_until: str | None = None
    notified_at: str | None = None
    acked: bool = False

    def insight(self) -> StewardInsightItem:
        return project_insight_item(
            insight_id=MEM_DISK_FULL_ID,
            kind="volume_pressure",
            subject_id="volume:root",
            severity="urgent",
            status=self.status,
            created_at=self.created_at,
            payload=InsightPayload(free_bytes=self.free_bytes),
            notified_at=self.notified_at,
            snooze_until=self.snooze_until,
            is_synthetic=False,
        )

    def pending(self) -> PendingNotificationItem:
        item = self.insight()
        return PendingNotificationItem(
            id=MEM_DISK_FULL_ID,
            insight_id=MEM_DISK_FULL_ID,
            category="INSIGHT",
            title_ko=item.title_ko,
            body_ko=item.body_ko,
            subject_id="volume:root",
            deep_link_path=f"/insights?id={MEM_DISK_FULL_ID}",
            interval_days=None,
            is_synthetic=False,
            created_at=self.created_at,
        )


def _is_sqlite_full(exc: BaseException) -> bool:
    if isinstance(exc, sqlite3.OperationalError | sqlite3.DatabaseError):
        code = getattr(exc, "sqlite_errorcode", None)
        if code == getattr(sqlite3, "SQLITE_FULL", 13):
            return True
        return "full" in str(exc).lower()
    return False


# --- StewardService ---


@dataclass(frozen=True)
class _PreparedScope:
    """Bind both observations and the complete review, excluding read/delivery state."""

    source_id: str
    source_subject: str
    evidence: InsightPayload
    insight_id: str
    target_subject: str
    target: InsightPayload
    items: tuple[PersonalReviewItem, ...]

    def selected(self, keys: Sequence[str]) -> list[PersonalReviewItem]:
        return [item for item in self.items if item.key in keys]

    def remainder(self, keys: Sequence[str]) -> CacheRemainder | None:
        remaining = tuple(key for key in self.target.item_keys if key not in keys)
        if not remaining:
            return None
        return CacheRemainder(
            insight_id=self.insight_id,
            original_keys=tuple(self.target.item_keys),
            item_keys=remaining,
            current_bytes=sum(item.bytes or 0 for item in self.selected(remaining)),
        )


@dataclass(frozen=True)
class _PersonalConfirmation:
    nonce: str
    insight_id: str
    keys: tuple[str, ...]
    expires_at: datetime
    preview_hash: str
    prepared: _PreparedScope | None
    run_id: str | None


class StewardService:
    """Proactive Storage Steward application service wired purely through Wave 0 Ports."""

    def __init__(
        self,
        *,
        config: DahriConfig,
        store: StewardStore,
        sampler: SubjectSamplerPort | None = None,
        evaluator: InsightEvaluatorPort | None = None,
        executor: RecipeExecutorPort | None = None,
        clock: Clock | None = None,
        personal: PersonalObservations | None = None,
        broadcaster: EventPublisher | None = None,
        debug_logger: StewardDebugLogger | None = None,
        lpm_probe: Any | None = None,
        pressure_tick_fn: Callable[[], Any] | None = None,
        has_critical_streak_fn: Callable[[], bool] | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.sampler = sampler
        self.evaluator = evaluator
        self.personal = personal
        self._personal_lock = threading.RLock()
        self._app_remnants_lock = threading.Lock()
        self._last_personal: datetime | None = None
        self._source_revisions: dict[str, int] = {}
        self._personal_confirmations: OrderedDict[str, _PersonalConfirmation] = OrderedDict()
        self._running_insights: set[str] = set()
        self.executor = executor
        self.clock: Clock = clock if clock is not None else SystemClock()
        self.broadcaster = broadcaster
        self.debug_logger = debug_logger
        self.lpm_probe = lpm_probe if lpm_probe is not None else sampler
        self.pressure_tick_fn = pressure_tick_fn
        self.has_critical_streak_fn = has_critical_streak_fn
        self._pressure_tick_counter = 0

        self.scheduler_running = False
        self.last_tick_at: str | None = None
        self.low_power_mode = False
        self._stop_event = threading.Event()
        self._sweep_lock = asyncio.Lock()
        self._overlay_lock = threading.Lock()
        self._overlay: _DiskFullOverlay | None = None
        self._subjects_cache: list[WatchSubjectDef] | None = None
        self._last_compaction_day: date | None = None

    def set_pressure_probe(
        self,
        pressure_tick_fn: Callable[[], Any] | None,
        *,
        has_critical_streak_fn: Callable[[], bool] | None = None,
    ) -> None:
        """Bind or replace background memory-pressure tick callback and streak check."""
        self.pressure_tick_fn = pressure_tick_fn
        self.has_critical_streak_fn = has_critical_streak_fn
        self._pressure_tick_counter = 0

    def _is_low_power_mode(self) -> bool:
        probe = self.lpm_probe if self.lpm_probe is not None else self.sampler
        if probe is None:
            return False
        try:
            return bool(probe.is_low_power_mode())
        except Exception:
            return False

    def _maybe_run_pressure_tick(self, *, scheduled: bool, force: bool) -> None:
        if self.pressure_tick_fn is None:
            return
        lpm_active = self._is_low_power_mode()
        self.low_power_mode = lpm_active
        has_streak = False
        if self.has_critical_streak_fn is not None:
            with contextlib.suppress(Exception):
                has_streak = bool(self.has_critical_streak_fn())
        if scheduled and not force and lpm_active and not has_streak:
            should_run = (self._pressure_tick_counter % 4) == 0
            self._pressure_tick_counter += 1
            if not should_run:
                return
        else:
            self._pressure_tick_counter = 0
        try:
            self.pressure_tick_fn()
        except Exception as exc:
            self.log("WARNING", "pressure_tick_failed", type(exc).__name__)

    # --- lifecycle / config ---

    def apply_config(self, new_cfg: DahriConfig) -> None:
        """Hot-reload hook invoked by `DahriAppState.apply_config`."""
        old = self.config
        with self._personal_lock:
            self.config = new_cfg
            self._subjects_cache = None
            if self.personal is not None:
                topics, sources = self._changed_observation_scopes(old, new_cfg)
                if not new_cfg.steward.enabled or old.sacred_fences != new_cfg.sacred_fences:
                    self._discard_agent_progress()
                if topics:
                    self._last_personal = None
                    for source in sources:
                        self._source_revisions[source] = self._source_revisions.get(source, 0) + 1
                    self._personal_confirmations.clear()
                    self.store.reconcile_personal({}, topics=topics, drop_sources=sources)
                    if "w3" in sources:
                        cache_followup.disconnect(self.personal.db, self.personal.caches, new_cfg)

    @staticmethod
    def _changed_observation_scopes(old: DahriConfig, new: DahriConfig) -> tuple[set[str], set[str]]:
        topics: set[str] = set()
        sources: set[str] = set()
        reset = old.steward.enabled != new.steward.enabled or old.sacred_fences != new.sacred_fences
        if reset or old.w1_managed_roots != new.w1_managed_roots or old.canonical_destinations != new.canonical_destinations:
            topics.update(("screenshots_pending", "screenshots_last_open"))
        if reset or old.w3_diagnostic_roots != new.w3_diagnostic_roots or old.deadlines != new.deadlines:
            topics.update(("build_cache", "mole_growth"))
            sources.update(("mole", "w3"))
        if reset or old.steward.inactive_cache_days != new.steward.inactive_cache_days:
            topics.add("cache_inactive")
            sources.add("docker")
        if reset or old.steward.trash_sentinel_enabled != new.steward.trash_sentinel_enabled:
            topics.add("app_remnants")
        return topics, sources

    @property
    def steward_config(self) -> StewardConfig:
        return self.config.steward

    def mark_scheduler_running(self, running: bool) -> None:
        self.scheduler_running = running
        if running:
            self._stop_event.clear()

    def shutdown(self) -> None:
        """Signal in-flight sampler sweeps (via `stop_event`) to stop promptly."""
        self._stop_event.set()
        self._discard_agent_progress()

    def _discard_agent_progress(self) -> None:
        discard = getattr(self.sampler, "discard_agent_progress", None)
        if callable(discard):
            discard()

    @property
    def is_sweeping(self) -> bool:
        return self._sweep_lock.locked()

    # --- observability ---

    def log(
        self,
        level: Literal["DEBUG", "INFO", "WARNING", "ERROR"],
        event: str,
        message: str,
        *,
        duration_ms: float | None = None,
        fields: dict[str, Any] | None = None,
    ) -> None:
        if self.debug_logger is None:
            return
        with contextlib.suppress(Exception):  # logging must never break the steward
            self.debug_logger.emit(
                level=level,
                subsystem="steward",
                event=event,
                message=message,
                duration_ms=duration_ms,
                fields=fields,
            )

    def _publish(self, event_type: StewardSseEvent, data: dict[str, Any]) -> None:
        if self.broadcaster is None:
            return
        with contextlib.suppress(Exception):  # SSE fan-out must never break the steward
            self.broadcaster.publish(event_type, run_id="steward", data=data)

    def _publish_created(self, insights: Sequence[StewardInsightItem]) -> None:
        for ins in insights:
            self._publish(
                "steward_insight_created",
                {
                    "insight_id": ins.id,
                    "kind": ins.kind,
                    "subject_id": ins.subject_id,
                    "severity": ins.severity,
                    "is_synthetic": ins.is_synthetic,
                },
            )

    # --- time helpers ---

    def _now_local(self) -> datetime:
        now = self.clock.now()
        return now if now.tzinfo is not None else now.replace(tzinfo=UTC)

    def _now_utc(self) -> datetime:
        return self._now_local().astimezone(UTC)

    # --- subjects ---

    def list_subject_defs(self, *, refresh: bool = False) -> list[WatchSubjectDef]:
        if self.sampler is None:
            return []
        if refresh or self._subjects_cache is None:
            self._subjects_cache = list(self.sampler.list_subjects(self.config))
        return list(self._subjects_cache)

    def _subject_def(self, subject_id: str) -> WatchSubjectDef | None:
        return next((d for d in self.list_subject_defs() if d.subject_id == subject_id), None)

    def _synthetic_subject_ids(self) -> list[str]:
        if not self.store.has_synthetic_data():
            return []
        candidates = set(self.store.latest_samples(include_synthetic=True)) | set(_SYNTHETIC_SUBJECTS_BY_ID)
        since = self._now_utc() - timedelta(days=90)
        return [
            sid for sid in sorted(candidates) if self.store.list_raw_samples(sid, since, synthetic_only=True)
        ]

    def _summary(
        self,
        subject_id: str,
        *,
        defn: WatchSubjectDef | None,
        pref: SubjectPref,
        synthetic: bool,
        now_utc: datetime,
    ) -> WatchSubjectSummary:
        trend = compute_subject_trend(self.store, subject_id, now_utc, synthetic=synthetic)
        latest = trend.latest
        spark = series_points(
            self.store,
            subject_id,
            now_utc - timedelta(days=7),
            synthetic=synthetic,
            max_points=_SPARKLINE_POINTS,
        )
        if subject_id.startswith("personal:"):
            label = self.store.personal_labels().get(subject_id, "저장 공간 알림")
        else:
            label = subject_label_ko(subject_id, fallback=defn.label_ko if defn else None)
        return WatchSubjectSummary(
            subject_id=subject_id,
            label_ko=label,
            kind=defn.kind if defn else subject_kind_from_id(subject_id),
            parent_subject_id=defn.parent_subject_id if defn else None,
            path=str(defn.path) if defn is not None and defn.path is not None else None,
            recipe_ids=list(defn.recipe_ids) if defn else [],
            muted=pref.muted,
            sensitivity_multiplier=pref.sensitivity_multiplier,
            latest_bytes=latest.bytes if latest else None,
            latest_status=latest.status if latest else None,
            latest_method=latest.method if latest else None,
            latest_measured_at=latest.measured_at if latest else None,
            delta_24h_bytes=trend.delta_24h_bytes,
            delta_24h_pct=trend.delta_24h_pct,
            delta_7d_bytes=trend.delta_7d_bytes,
            is_synthetic=synthetic,
            sparkline_points=spark,
            latest_detail=latest.detail if latest is not None and not synthetic else None,
        )

    def list_subjects(self) -> list[WatchSubjectSummary]:
        """Real watch subjects (sampler catalog) followed by synthetic demo series (`is_synthetic=True`)."""
        now_utc = self._now_utc()
        prefs = self.store.list_subject_prefs()
        out: list[WatchSubjectSummary] = []
        for defn in self.list_subject_defs():
            pref = prefs.get(defn.subject_id, SubjectPref(subject_id=defn.subject_id))
            out.append(self._summary(defn.subject_id, defn=defn, pref=pref, synthetic=False, now_utc=now_utc))
        for sid, label in self.store.personal_labels().items():
            pref = prefs.get(sid, SubjectPref(subject_id=sid))
            out.append(WatchSubjectSummary(subject_id=sid, label_ko=label, kind="path",
                                           muted=pref.muted, sensitivity_multiplier=pref.sensitivity_multiplier))
        for sid in self._synthetic_subject_ids():
            syn_defn = self._subject_def(sid) or _SYNTHETIC_SUBJECTS_BY_ID.get(sid)
            pref = prefs.get(sid, SubjectPref(subject_id=sid))
            out.append(self._summary(sid, defn=syn_defn, pref=pref, synthetic=True, now_utc=now_utc))
        return out

    def _require_known_subject(self, subject_id: str) -> WatchSubjectDef | None:
        defn = self._subject_def(subject_id)
        if defn is not None:
            return defn
        if subject_id in self.store.latest_samples(include_synthetic=True):
            return _SYNTHETIC_SUBJECTS_BY_ID.get(subject_id)
        if subject_id in self.store.list_subject_prefs() or subject_id in self.store.personal_labels():
            return None
        err = ValidationDahriError(
            f"Watch subject not found: {subject_id}",
            param="subject_id",
            details={"subcode": SUBCODE_NOT_FOUND},
        )
        err.http_status = 404
        raise err

    def patch_subject_prefs(self, subject_id: str, body: SubjectPrefsPatchRequest) -> WatchSubjectSummary:
        defn = self._require_known_subject(subject_id)
        pref = self.store.set_subject_pref(
            subject_id,
            muted=body.muted,
            sensitivity_multiplier=1.0 if body.reset_sensitivity else None,
        )
        self.log(
            "INFO",
            "subject_prefs_updated",
            f"Updated prefs for {subject_id}",
            fields={"subject_id": subject_id, "muted": pref.muted, "multiplier": pref.sensitivity_multiplier},
        )
        has_real = subject_id.startswith("personal:") or subject_id in self.store.latest_samples(include_synthetic=False) or self._subject_def(
            subject_id
        ) is not None
        return self._summary(
            subject_id,
            defn=defn,
            pref=pref,
            synthetic=not has_real,
            now_utc=self._now_utc(),
        )

    def get_subject_series(
        self, subject_id: str, window: SeriesWindow, synthetic_only: bool | None = None
    ) -> SubjectSeriesResponse:
        defn = self._require_known_subject(subject_id)
        now_utc = self._now_utc()
        since = now_utc - SERIES_WINDOW_DELTAS[window]
        synthetic = bool(synthetic_only)
        points = series_points(self.store, subject_id, since, synthetic=synthetic, max_points=96)
        if not points and synthetic_only is None:
            syn_points = series_points(self.store, subject_id, since, synthetic=True, max_points=96)
            if syn_points:
                points, synthetic = syn_points, True
        latest_map = self.store.latest_samples(include_synthetic=synthetic)
        latest = latest_map.get(subject_id)
        top_children = list(latest.detail.top_children) if latest is not None and not synthetic else []
        return SubjectSeriesResponse(
            subject_id=subject_id,
            label_ko=subject_label_ko(subject_id, fallback=defn.label_ko if defn else None),
            window=window,
            points=points,
            top_children=top_children,
            is_synthetic=synthetic,
        )

    def review_personal(
        self, insight_id: str, *, required_recipe: str | None = None, whole_group: bool = False,
    ) -> PersonalReviewResponse:
        item = self.store.get_insight(insight_id)
        if item is None:
            err = ValidationDahriError("이 저장 공간 알림을 찾을 수 없어요.", param="insight_id",
                                       details={"subcode": SUBCODE_NOT_FOUND})
            err.http_status = 404
            raise err
        if item.kind != "personal_suggestion" or item.is_synthetic or self.personal is None:
            return PersonalReviewResponse(items=[], reason_ko="이 저장 공간 알림에서 확인할 실제 항목이 없어요.")
        if not self.steward_config.enabled or item.status in ("dismissed", "acted"):
            return PersonalReviewResponse(items=[], reason_ko="이 저장 공간 알림은 종료됐어요. 현재 알림에서 최신 항목을 확인해 주세요.")
        cfg, now = self.config, self._now_utc()
        missing: set[str] = set()
        groups = self.personal.groups(cfg, now, refresh=False, subject=item, invalid_topics=missing)
        group = matching_group(groups, item)
        if required_recipe is not None:
            topic = "docker_build_cache" if ":build_cache:docker:" in item.subject_id else item.payload.personal_topic
            if (item.status not in _BUCKET_STATUSES["active"] or topic in missing
                    or group is None or group.recipe_id != required_recipe):
                raise self._selection_changed()
        allowed = set(item.payload.item_keys)
        if whole_group and group:
            extra = {row.key for row in group.items} - allowed
            if extra and not extra.issubset(self.store.personal_choices(now)[1].get(item.subject_id, set())):
                raise self._selection_changed()
        rows = [row for row in group.items if row.key in allowed] if group and self.config is cfg else []
        return PersonalReviewResponse(items=rows, reason_ko=None if rows else
                                      "지금 확인할 항목이 없어요. 폴더 연결 상태를 확인하고 다시 측정해 주세요.")

    def personal_selection(self, insight_id: str, keys: Sequence[str], *, recipe: str | None = None) -> list[PersonalReviewItem]:
        if not keys or len(set(keys)) != len(keys):
            raise ValidationDahriError("확인할 항목을 선택해 주세요.", param="item_keys")
        available = {row.key: row for row in self.review_personal(insight_id, required_recipe=recipe).items}
        if any(key not in available for key in keys):
            raise self._selection_changed()
        return [available[key] for key in keys]

    @staticmethod
    def _selection_changed() -> ToctouAnchorDriftError:
        return ToctouAnchorDriftError("선택한 항목이 달라졌어요. 알림에서 대상을 다시 확인해 주세요.",
                                     details={"subcode": SUBCODE_RECIPE_PREVIEW_MISMATCH})

    def _personal_targets(
        self, recipe_id: str, insight_id: str | None, keys: Sequence[str],
    ) -> tuple[list[str], list[str]] | None:
        item = self.store.get_insight(insight_id) if insight_id else None
        if item is None or item.kind != "personal_suggestion":
            if keys:
                raise self._selection_changed()
            return None
        if item.is_synthetic or recipe_id != item.recommended_recipe_id:
            raise self._selection_changed()
        rows = self.personal_selection(item.id, keys, recipe=recipe_id)
        return self._review_targets(recipe_id, rows)

    def _review_targets(
        self, recipe_id: str, rows: Sequence[PersonalReviewItem],
    ) -> tuple[list[str], list[str]]:
        if recipe_id == "path_quarantine" and all(r.path for r in rows):
            return [r.path for r in rows if r.path], []
        if recipe_id in ("docker_builder_prune_stale", "docker_builder_prune_selected") and all(r.cache_id for r in rows):
            return [], [r.cache_id for r in rows if r.cache_id]
        raise self._selection_changed()

    def _cache_scope(
        self, source: StewardInsightItem, target: StewardInsightItem,
    ) -> _PreparedScope | None:
        payload = target.payload
        recipe = target.recommended_recipe_id
        keys = payload.item_keys
        if (target.kind != "personal_suggestion" or target.is_synthetic
                or target.status not in _BUCKET_STATUSES["active"] or payload.measurement_status != "complete"
                or not recipe or recipe not in _CACHE_RECIPES.get(payload.personal_topic or "", ())
                or not keys or not all(keys) or len(set(keys)) != len(keys) or payload.item_count != len(keys)):
            return None
        rows = self.review_personal(target.id, required_recipe=recipe, whole_group=True).items
        if (sorted(row.key for row in rows) != sorted(keys)
                or any((row.bytes or 0) <= 0 or bool(row.path) == bool(row.cache_id) for row in rows)):
            return None
        paths, ids = self._review_targets(recipe, rows)
        if len(set(paths or ids)) != len(keys):
            return None
        if payload.personal_topic == "mole_growth":
            # System/app cache observations also list installers and general caches. Only a complete
            # group of project build directories belongs in this decision.
            for row in rows:
                if not row.path or not Path(row.path).is_dir():
                    return None
                candidate = classify_and_guard_candidate(
                    Path(row.path), entry_kind="directory", logical_bytes=row.bytes or 0,
                    private_footprint_bytes=None, deadlines=self.config.deadlines,
                    sacred_fences=self.config.sacred_fences, today=self._now_local().date(),
                )
                if candidate.excluded or candidate.category != "build_artifact":
                    return None
        return _PreparedScope(source.id, source.subject_id, source.payload, target.id, target.subject_id,
                              payload, tuple(rows))

    def _prepared_scope(self, insight_id: str) -> _PreparedScope | None:
        source = self.store.get_insight(insight_id)
        if (source is None or source.is_synthetic or source.status not in _BUCKET_STATUSES["active"]
                or not self.steward_config.enabled or self.personal is None):
            return None
        if source.kind == "personal_suggestion":
            return self._cache_scope(source, source)
        if source.kind != "growth_spike" or not source.subject_id.startswith("path:"):
            return None
        source = self._with_growth_evidence(source)
        evidence = source.payload
        if (evidence.measurement_status != "complete" or not evidence.growth_started_at
                or not evidence.growth_ended_at or parse_utc_iso(evidence.growth_started_at)
                >= parse_utc_iso(evidence.growth_ended_at)):
            return None
        grown = {row.path for row in evidence.top_children if row.path and (row.delta_bytes or 0) > 0}
        if not grown:
            return None
        # The store caps a page at 200. If truncated we cannot establish uniqueness.
        candidates = self.store.list_insights(bucket="active", include_synthetic=False, limit=200)
        if len(candidates) == 200:
            return None
        match = None
        for item in candidates:
            if item.payload.personal_topic != "build_cache" or item.recommended_recipe_id != "path_quarantine":
                continue
            scope = self._cache_scope(source, item)
            if scope is None:
                continue
            paths = {row.path for row in scope.items}
            if paths.isdisjoint(grown):
                continue
            if match is not None or not paths.issubset(grown):
                return None
            match = scope
        return match

    async def prepare_cleanup(
        self, insight_id: str, *, selected_keys: Sequence[str] | None = None,
        original_nonce: str | None = None,
    ) -> tuple[str, list[PersonalReviewItem], CleanupRecipePreview] | None:
        try:
            scope = await asyncio.to_thread(self._prepared_scope, insight_id)
            if original_nonce is not None:
                # Narrow only the exact review, including recommendations for unchecked items.
                with self._personal_lock:
                    original = self._personal_confirmations.pop(original_nonce, None)
                if (selected_keys is None or original is None or original.insight_id != insight_id
                        or original.expires_at <= self._now_utc() or original.prepared != scope):
                    return None
            if scope is None or not scope.target.recipe_id:
                return None
            keys = scope.target.item_keys
            if selected_keys is not None:
                if scope.target.personal_topic != "build_cache" or scope.target.recipe_id != "path_quarantine":
                    return None
                keys = list(selected_keys)
                if not keys or len(scope.selected(keys)) != len(keys):
                    return None  # Missing, unknown or duplicate key. Never fall back to the full group.
            preview = await self.preview_recipe(
                scope.target.recipe_id,
                CleanupRecipePreviewRequest(insight_id=scope.insight_id, item_keys=keys),
                prepared=scope,
            )
            return scope.insight_id, scope.selected(keys), preview
        except (OSError, ValueError, PolicyDeniedError, ToctouAnchorDriftError, ValidationDahriError):
            return None

    # --- disk-full overlay ---

    @property
    def degraded_disk_full(self) -> bool:
        with self._overlay_lock:
            return self._overlay is not None

    def enter_disk_full_mode(self, free_bytes: int | None) -> None:
        with self._overlay_lock:
            if self._overlay is None:
                self._overlay = _DiskFullOverlay(free_bytes=free_bytes, created_at=to_utc_iso(self._now_utc()))
                created = True
            else:
                if free_bytes is not None:
                    self._overlay.free_bytes = free_bytes
                created = False
        if created:
            self.log(
                "ERROR",
                "disk_full_overlay",
                "Free space below 128 MiB: holding urgent volume_pressure in memory (SQLite untouched)",
                fields={"free_bytes": free_bytes},
            )
            self._publish(
                "steward_insight_created",
                {
                    "insight_id": MEM_DISK_FULL_ID,
                    "kind": "volume_pressure",
                    "subject_id": "volume:root",
                    "severity": "urgent",
                    "is_synthetic": False,
                },
            )

    def exit_disk_full_mode(self) -> None:
        with self._overlay_lock:
            was_active = self._overlay is not None
            self._overlay = None
        if was_active:
            self.log("INFO", "disk_full_recovered", "Free space recovered above 128 MiB; overlay cleared")
            self._publish("steward_insight_updated", {"insight_ids": [MEM_DISK_FULL_ID]})

    def _overlay_snapshot(self) -> _DiskFullOverlay | None:
        with self._overlay_lock:
            ov = self._overlay
            if ov is None:
                return None
            if (
                ov.status == "snoozed"
                and ov.snooze_until is not None
                and self._now_utc() >= parse_utc_iso(ov.snooze_until)
            ):
                ov.status, ov.snooze_until = "seen", None
            return _DiskFullOverlay(**ov.__dict__)

    def _apply_overlay_action(self, req: InsightActionRequest) -> StewardInsightItem:
        now_utc = self._now_utc()
        with self._overlay_lock:
            ov = self._overlay
            if ov is None:
                err = ValidationDahriError(
                    f"Insight not found: {MEM_DISK_FULL_ID}",
                    param="insight_id",
                    details={"subcode": SUBCODE_NOT_FOUND},
                )
                err.http_status = 404
                raise err
            if req.action in ("accept_routine", "decline_routine", "complete", "unsnooze"):
                raise ValidationDahriError(
                    f"{req.action} is not valid for volume_pressure insights",
                    param="action",
                    details={"subcode": SUBCODE_INSIGHT_ACTION_INVALID},
                )
            if req.action == "inspect":
                ov.status, ov.snooze_until = "seen", None
            elif req.action == "snooze":
                ov.status = "snoozed"
                ov.snooze_until = to_utc_iso(now_utc + timedelta(hours=req.snooze_hours or 24))
            else:  # dismiss / mute_subject — in-memory only (SQLite may be full)
                ov.status, ov.snooze_until = "dismissed", None
            ov.acked = True
            item = ov.insight()
        self._publish("steward_insight_updated", {"insight_ids": [MEM_DISK_FULL_ID], "action": req.action})
        return item

    # --- insights ---

    def _attach_sparklines(self, items: list[StewardInsightItem]) -> list[StewardInsightItem]:
        if not items:
            return items
        since = self._now_utc() - timedelta(hours=24)
        cache: dict[tuple[str, bool], list[StorageSamplePoint]] = {}
        out: list[StewardInsightItem] = []
        for item in items:
            if item.sparkline_points:
                out.append(item)
                continue
            key = (item.subject_id, item.is_synthetic)
            if key not in cache:
                cache[key] = series_points(
                    self.store,
                    item.subject_id,
                    since,
                    synthetic=item.is_synthetic,
                    max_points=_SPARKLINE_POINTS,
                )
            out.append(item.model_copy(update={"sparkline_points": cache[key]}))
        return out

    def _with_growth_evidence(
        self, item: StewardInsightItem, *, reconstruct: bool = True,
    ) -> StewardInsightItem:
        """Filter saved evidence and, on detail only, reconstruct the original comparison."""
        if item.kind != "growth_spike" or item.is_synthetic:
            return item
        payload = item.payload
        window = payload.window
        if (reconstruct and item.status in _BUCKET_STATUSES["active"]
                and payload.measurement_status == "complete" and window is not None and window != "30d"
                and not payload.growth_started_at and not payload.growth_ended_at
                and payload.baseline_bytes is not None and payload.current_bytes is not None):
            created = parse_utc_iso(item.created_at)
            since = created - timedelta(seconds=2 * dict(GROWTH_WINDOWS)[window])
            samples = self.store.list_raw_samples(item.subject_id, since)
            wd = compute_window_delta(samples, created, window)
            if (wd is None or wd.measurement_status != "complete" or wd.delta_bytes <= 0
                    or wd.baseline.bytes != payload.baseline_bytes or wd.current.bytes != payload.current_bytes
                    or wd.delta_bytes != payload.delta_bytes):
                return item

            prefs = self.store.list_subject_prefs()
            subjects: list[WatchSubjectDef] = []
            folders: dict[str, list[RawSample]] = {}
            if item.subject_id == VOLUME_SUBJECT_ID:
                subjects = self.list_subject_defs()
                earliest = parse_utc_iso(wd.baseline.measured_at) - SOURCE_ALIGNMENT
                for subject in subjects:
                    sid = subject.subject_id
                    if subject.kind == "path" and not sid.startswith("path:agent_") and not (sid in prefs and prefs[sid].muted):
                        folders[sid] = self.store.list_raw_samples(sid, earliest)
            payload = with_growth_evidence(
                payload, wd, now_utc=created, samples_by_subject=folders, subjects=subjects, prefs=prefs,
            )

        # The store masks private agent data. User-defined fences may have changed since sampling.
        if payload.top_children:
            visible = [
                c for c in payload.top_children
                if is_sacred_protected(Path(c.path), self.config.sacred_fences) is None
            ]
            if len(visible) != len(payload.top_children):
                payload = payload.model_copy(update={"top_children": visible})
        if payload is item.payload:
            return item
        return project_insight_item(
            insight_id=item.id, kind=item.kind, subject_id=item.subject_id, severity=item.severity,
            status=item.status, created_at=item.created_at, payload=payload,
            notified_at=item.notified_at, snooze_until=item.snooze_until,
            subject_label_override=item.subject_label_ko, sparkline_points=item.sparkline_points,
        )

    def list_insights(
        self,
        *,
        bucket: InsightBucket | None = "active",
        status: InsightStatus | None = None,
        limit: int = 50,
        insight_id: str | None = None,
    ) -> list[StewardInsightItem]:
        if insight_id is not None:
            overlay = self._overlay_snapshot()
            if insight_id == MEM_DISK_FULL_ID:
                return [overlay.insight()] if overlay is not None else []
            item = self.store.get_insight(insight_id)
            if item is not None and product_scope.paused_topic(item.payload.personal_topic):
                return []
            return self._attach_sparklines([self._with_growth_evidence(item)]) if item is not None else []
        capped = max(1, min(int(limit), 200))
        items = self.store.list_insights(bucket=bucket, status=status, limit=capped)
        items = [i for i in items if not product_scope.paused_topic(i.payload.personal_topic)]
        ov = self._overlay_snapshot()
        if ov is not None:
            if status is not None:
                matches = ov.status == status
            elif bucket is not None:
                matches = ov.status in _BUCKET_STATUSES[bucket]
            else:
                matches = True
            if matches:
                items = [ov.insight(), *items][:capped]
        return self._attach_sparklines([self._with_growth_evidence(i, reconstruct=False) for i in items])

    def apply_insight_action(self, insight_id: str, req: InsightActionRequest) -> StewardInsightItem:
        if insight_id == MEM_DISK_FULL_ID:
            return self._apply_overlay_action(req)
        with self._personal_lock:
            if insight_id in self._running_insights and req.action != "inspect":
                raise BatchAlreadyCommittingError(
                    "정리를 진행하고 있어요. 결과를 확인한 뒤 다시 시도해 주세요.",
                    details={"subcode": SUBCODE_STEWARD_BUSY},
                )
            confirmed = self._check_unsnooze(insight_id) if req.action == "unsnooze" else None
            item = self.store.apply_insight_action(
                insight_id,
                req.action,
                self._now_utc(),
                snooze_hours=req.snooze_hours or 24,
                interval_days=req.interval_days,
                confirmed_snooze=confirmed,
            )
            if item.status not in _BUCKET_STATUSES["active"]:
                # Resuming a suggestion later must not also revive an old confirmation.
                for nonce, bound in list(self._personal_confirmations.items()):
                    if bound.insight_id == insight_id or (bound.prepared and bound.prepared.source_id == insight_id):
                        del self._personal_confirmations[nonce]
                if (
                    item.kind == "personal_suggestion"
                    and item.payload.personal_topic == "app_remnants"
                    and self.personal is not None
                ):
                    sentinel = getattr(self.personal, "trash_sentinel", None)
                    if sentinel is not None:
                        if req.action in ("dismiss", "complete", "mute_subject"):
                            sentinel.mark_version_dismissed(
                                item.payload.app_bundle_id,
                                item.payload.app_bundle_path or item.subject_id,
                                item.payload.app_version,
                            )
                        sentinel.mark_acted(
                            insight_id=insight_id,
                            bundle_id=item.payload.app_bundle_id,
                        )
        self.log(
            "INFO",
            "insight_action",
            f"{req.action} -> {item.status} ({insight_id})",
            fields={"insight_id": insight_id, "action": req.action, "status": item.status},
        )
        self._publish(
            "steward_insight_updated",
            {"insight_ids": [insight_id], "action": req.action, "status": item.status},
        )
        return self._attach_sparklines([item])[0]

    def _check_unsnooze(self, insight_id: str) -> StewardInsightItem:
        item = self.store.get_insight(insight_id)
        if item is None:
            err = ValidationDahriError(
                "보류한 알림을 찾을 수 없어요.", param="insight_id",
                details={"subcode": SUBCODE_NOT_FOUND},
            )
            err.http_status = 404
            raise err
        if item.kind != "personal_suggestion" or item.is_synthetic or item.status != "snoozed":
            raise ValidationDahriError(
                "보류 중인 알림만 보류를 취소할 수 있어요.",
                param="action", details={"subcode": SUBCODE_INSIGHT_ACTION_INVALID},
            )
        # A partial observation cannot confirm that the original suggestion is still valid.
        cfg = self.config
        missing: set[str] = set()
        if self.personal is not None and cfg.steward.enabled and item.payload.item_keys:
            groups = self.personal.groups(
                cfg, self._now_utc(), refresh=False, subject=item, invalid_topics=missing,
            )
            group = matching_group(groups, item)
            topic = (
                "docker_build_cache" if ":build_cache:docker:" in item.subject_id
                else item.payload.personal_topic
            )
            if (
                group and topic not in missing and cfg is self.config
                and set(item.payload.item_keys) <= {row.key for row in group.items}
            ):
                return item
        raise ToctouAnchorDriftError(
            "기존 항목을 모두 확인할 수 없어 보류를 유지해요. 폴더 연결과 알림을 다시 확인해 주세요.",
            details={"subcode": SUBCODE_RECIPE_PREVIEW_MISMATCH},
        )

    # --- notifications ---

    def list_pending_notifications(self) -> list[PendingNotificationItem]:
        """Strictly read-only: zero SQLite writes, zero delivery creation (Master Plan §1.4 C)."""
        now = self._now_local()
        cfg = self.steward_config
        cap = 0 if in_quiet_hours(now, cfg.quiet_hours) else cfg.daily_notification_cap
        items = self.store.list_pending_deliveries(
            local_midnight=local_midnight_utc(now), daily_cap=cap, config=cfg
        )
        ov = self._overlay_snapshot()
        if "low" in cfg.mac_notification_topics and ov is not None and not ov.acked:
            items = [ov.pending(), *items]
        return items

    def mark_notification_delivered(self, notification_id: str) -> NotificationDeliveredResponse:
        now_utc = self._now_utc()
        if notification_id == MEM_DISK_FULL_ID:
            with self._overlay_lock:
                ov = self._overlay
                if ov is None:
                    err = ValidationDahriError(
                        f"Notification delivery not found: {notification_id}",
                        param="notification_id",
                        details={"subcode": SUBCODE_NOT_FOUND},
                    )
                    err.http_status = 404
                    raise err
                if ov.acked:
                    return NotificationDeliveredResponse(
                        notification_id=notification_id,
                        status="already_delivered",
                        marked_insight_ids=[],
                        delivered_at=ov.notified_at or to_utc_iso(now_utc),
                    )
                ov.acked = True
                ov.notified_at = to_utc_iso(now_utc)
                marked: list[str] = []
                if ov.status in ("new", "queued"):
                    ov.status = "notified"
                    marked = [MEM_DISK_FULL_ID]
                resp = NotificationDeliveredResponse(
                    notification_id=notification_id,
                    status="delivered",
                    marked_insight_ids=marked,
                    delivered_at=ov.notified_at,
                )
        else:
            resp = self.store.mark_delivery_delivered(notification_id, now_utc)
        if resp.status == "delivered":
            self.log(
                "INFO",
                "notification_delivered",
                f"Delivered {notification_id} ({len(resp.marked_insight_ids)} insights)",
                fields={"notification_id": notification_id, "marked": len(resp.marked_insight_ids)},
            )
            if resp.marked_insight_ids:
                self._publish(
                    "steward_insight_updated",
                    {"insight_ids": list(resp.marked_insight_ids), "notification_id": notification_id},
                )
        return resp

    # --- routines ---

    def list_routines(self) -> list[StewardRoutineItem]:
        return self.store.list_routines()

    def create_routine(self, body: RoutineCreateRequest) -> StewardRoutineItem:
        subject_id = body.subject_id.strip()
        if subject_id.startswith(("personal:", "path:agent_")):
            raise ValidationDahriError("이 대상은 알림과 추세에서 확인할 수 있어요.", param="subject_id")
        if not subject_id:
            raise ValidationDahriError("subject_id must not be empty", param="subject_id")
        routine = self.store.upsert_routine(
            subject_id=subject_id,
            recipe_id=body.recipe_id,
            interval_days=body.interval_days,
            next_due_at=self._now_utc() + timedelta(days=body.interval_days),
        )
        self.log(
            "INFO",
            "routine_upserted",
            f"Routine {routine.id} every {routine.interval_days}d for {subject_id}",
            fields={"routine_id": routine.id, "subject_id": subject_id, "recipe_id": body.recipe_id},
        )
        return routine

    def patch_routine(self, routine_id: str, body: RoutinePatchRequest) -> StewardRoutineItem:
        current = self.store.get_routine(routine_id)
        if current is None:
            err = ValidationDahriError(
                f"Routine not found: {routine_id}",
                param="routine_id",
                details={"subcode": SUBCODE_NOT_FOUND},
            )
            err.http_status = 404
            raise err
        next_due: datetime | None = None
        if body.interval_days is not None and body.interval_days != current.interval_days:
            now_utc = self._now_utc()
            base = parse_utc_iso(current.last_run_at) if current.last_run_at else now_utc
            next_due = max(now_utc, base + timedelta(days=body.interval_days))
        elif body.enabled is True and not current.enabled:
            now_utc = self._now_utc()
            if parse_utc_iso(current.next_due_at) <= now_utc:
                next_due = now_utc + timedelta(days=current.interval_days)
        routine = self.store.patch_routine(
            routine_id,
            interval_days=body.interval_days,
            enabled=body.enabled,
            recipe_id=body.recipe_id,
            recipe_id_set="recipe_id" in body.model_fields_set,
            next_due_at=next_due,
        )
        if body.enabled is False or next_due is not None:
            self._publish("steward_insight_updated", {"routine_id": routine_id})
        self.log("INFO", "routine_patched", f"Routine {routine_id} updated", fields={"routine_id": routine_id})
        return routine

    def delete_routine(self, routine_id: str) -> RoutineDeleteResponse:
        dismissed = self.store.delete_routine(routine_id)
        self.log(
            "INFO",
            "routine_deleted",
            f"Routine {routine_id} deleted (cascade-dismissed {len(dismissed)})",
            fields={"routine_id": routine_id, "dismissed": len(dismissed)},
        )
        if dismissed:
            self._publish("steward_insight_updated", {"insight_ids": list(dismissed), "routine_id": routine_id})
        return RoutineDeleteResponse(routine_id=routine_id, deleted=True, dismissed_insight_ids=dismissed)

    # --- recipes ---

    def _require_executor(self) -> RecipeExecutorPort:
        if self.executor is None:
            raise ValidationDahriError(
                "정리 명령 실행기가 아직 준비되지 않았어요.",
                param="recipe_id",
                details={"subcode": SUBCODE_RECIPE_UNAVAILABLE},
            )
        return self.executor

    async def preview_recipe(
        self, recipe_id: str, req: CleanupRecipePreviewRequest | None, *,
        prepared: _PreparedScope | None = None,
    ) -> CleanupRecipePreview:
        executor = self._require_executor()
        request = req or CleanupRecipePreviewRequest()
        if prepared is None:
            targets = await asyncio.to_thread(self._personal_targets, recipe_id, request.insight_id, request.item_keys)
        else:
            targets = self._review_targets(recipe_id, prepared.selected(request.item_keys))
        if targets is not None:
            request = request.model_copy(update={"paths": targets[0], "cache_ids": targets[1], "subject_id": None})
        preview = await executor.preview(recipe_id, request)
        if prepared is not None:
            if (not preview.available or not preview.nonce.strip() or not preview.preview_hash.strip()
                    or preview.recipe_id != recipe_id or parse_utc_iso(preview.nonce_expires_at) <= self._now_utc()):
                raise self._selection_changed()
            if recipe_id == "path_quarantine":
                if (not preview.reversible or any(not p.eligible or p.bytes <= 0 for p in preview.preview_items)
                        or sorted(p.path for p in preview.preview_items) != sorted(request.paths)):
                    raise self._selection_changed()
            elif (preview.reversible or preview.paths
                  or preview.estimated_reclaim_bytes != sum(row.bytes or 0 for row in prepared.items)):
                raise self._selection_changed()
        if targets is not None and preview.available and preview.nonce and request.insight_id:
            if recipe_id == "path_quarantine" and sorted(preview.paths) != sorted(targets[0]):
                raise self._selection_changed()
            handle = secrets.token_urlsafe(32)
            # Allocate at preparation so a lost response can be read without replaying consent.
            run_id = new_cleanup_run_id() if prepared else None
            with self._personal_lock:
                self._personal_confirmations[handle] = _PersonalConfirmation(
                    preview.nonce, request.insight_id, tuple(sorted(request.item_keys)),
                    parse_utc_iso(preview.nonce_expires_at), preview.preview_hash, prepared, run_id,
                )
                if len(self._personal_confirmations) > 128:
                    self._personal_confirmations.popitem(last=False)
            preview = preview.model_copy(update={"nonce": handle, "run_id": run_id})
        self.log(
            "INFO",
            "recipe_preview",
            f"Preview {recipe_id} (available={preview.available})",
            fields={
                "recipe_id": recipe_id,
                "available": preview.available,
                "estimated_reclaim_bytes": preview.estimated_reclaim_bytes,
            },
        )
        return preview

    async def run_recipe(self, recipe_id: str, req: CleanupRecipeRunRequest) -> CleanupRunRecord:
        # Claim both insights atomically with the one-use confirmation. Conflicting
        # decisions cannot slip through during the executor's asynchronous rechecks.
        with self._personal_lock:
            bound = self._personal_confirmations.pop(req.nonce, None)
            prepared = bound.prepared if bound else None
            claimed = {prepared.source_id, prepared.insight_id} if prepared else set()
            if not self._running_insights.isdisjoint(claimed):
                raise self._selection_changed()
            self._running_insights.update(claimed)
        try:
            return await self._run_confirmed_recipe(recipe_id, req, bound)
        finally:
            with self._personal_lock:
                self._running_insights.difference_update(claimed)

    async def _run_confirmed_recipe(
        self, recipe_id: str, req: CleanupRecipeRunRequest, bound: _PersonalConfirmation | None,
    ) -> CleanupRunRecord:
        executor = self._require_executor()
        if bound is not None and (
            bound.insight_id != req.insight_id or bound.keys != tuple(sorted(req.item_keys))
            or bound.preview_hash != req.preview_hash or bound.expires_at <= self._now_utc()
            or req.routine_id is not None
        ):
            raise self._selection_changed()
        prepared = bound.prepared if bound is not None else None
        if prepared is None:
            targets = await asyncio.to_thread(self._personal_targets, recipe_id, req.insight_id, req.item_keys)
        else:
            if recipe_id != prepared.target.recipe_id or req.paths or req.cache_ids:
                raise self._selection_changed()
            targets = self._review_targets(recipe_id, prepared.selected(req.item_keys))
        if targets is not None:
            if bound is None:
                raise self._selection_changed()
            req = req.model_copy(update={"nonce": bound.nonce, "paths": targets[0], "cache_ids": targets[1]})
        before = []
        observer = self.personal
        if recipe_id == "path_quarantine" and observer and self.steward_config.enabled:
            try:
                before = await asyncio.to_thread(
                    cache_followup.capture, observer.caches, self.config, req.paths, self._now_utc()
                )
            except Exception as exc:
                self.log("WARNING", "cache_followup_capture", type(exc).__name__)
        if prepared is not None:
            current = await asyncio.to_thread(self._prepared_scope, prepared.source_id)
            if current != prepared:
                raise self._selection_changed()
        if bound is not None and bound.run_id:
            remaining = prepared.remainder(req.item_keys) if prepared else None
            if remaining:
                record = await executor.run(recipe_id, req, run_id=bound.run_id, cache_remainder=remaining)
            else:
                record = await executor.run(recipe_id, req, run_id=bound.run_id)
        else:
            record = await executor.run(recipe_id, req)
        if record.status == "succeeded" and before and observer:
            try:
                await asyncio.to_thread(cache_followup.record, observer.caches, self.config, record, before)
            except Exception as exc:
                self.log("WARNING", "cache_followup_record", type(exc).__name__)
        self.log(
            "INFO" if record.status == "succeeded" else "WARNING",
            "recipe_run",
            f"Run {recipe_id} -> {record.status}",
            fields={
                "recipe_id": recipe_id,
                "run_id": record.id,
                "status": record.status,
                "reclaimed_bytes": record.reclaimed_bytes,
                "batch_id": record.batch_id,
            },
        )
        self._publish(
            "steward_cleanup_completed",
            {
                "run_id": record.id,
                "recipe_id": record.recipe_id,
                "status": record.status,
                "batch_id": record.batch_id,
                "reclaimed_bytes": record.reclaimed_bytes,
                "routine_id": record.routine_id,
                "insight_id": req.insight_id,
            },
        )
        return record

    # --- status ---

    def get_status(self) -> StewardStatusResponse:
        now_local = self._now_local()
        cfg = self.steward_config
        ov = self._overlay_snapshot()
        unread = self.store.count_unread_insights()
        if ov is not None and ov.status in _UNREAD_STATUSES:
            unread += 1
        routines = self.store.list_routines()
        return StewardStatusResponse(
            enabled=cfg.enabled,
            scheduler_running=self.scheduler_running and cfg.enabled,
            low_power_mode=self.low_power_mode,
            last_tick_at=self.last_tick_at,
            watched_subject_count=len(self.list_subject_defs()),
            unread_insight_count=unread,
            active_routine_count=sum(1 for r in routines if r.enabled),
            notifications_sent_today=self.store.count_deliveries_for_local_day(
                local_midnight_utc(now_local), is_synthetic=False
            ),
            daily_notification_cap=cfg.daily_notification_cap,
            in_quiet_hours=in_quiet_hours(now_local, cfg.quiet_hours),
            has_synthetic_data=self.store.has_synthetic_data(),
            degraded_disk_full=ov is not None,
            app_remnants_count=self.store.count_active_app_remnants(),
        )

    # --- sampling sweep (scheduler tick + sample-now) ---

    def _ingest_real_samples(self, samples: Sequence[RawSample]) -> bool:
        """Record real samples + update disk-full overlay. Returns False when SQLite is full."""
        vol = next(
            (s for s in reversed(samples) if s.subject_id == "volume:root" and s.detail.free_bytes is not None),
            None,
        )
        if vol is not None and vol.detail.free_bytes is not None:
            if vol.detail.free_bytes < DISK_FULL_THRESHOLD_BYTES:
                self.enter_disk_full_mode(vol.detail.free_bytes)
                return False
            self.exit_disk_full_mode()
        try:
            self.store.record_samples(samples)
        except (sqlite3.OperationalError, sqlite3.DatabaseError) as exc:
            if not _is_sqlite_full(exc):
                raise
            self.enter_disk_full_mode(vol.detail.free_bytes if vol is not None else None)
            return False
        return True

    def _observe_personal(
        self,
        now_local: datetime,
        *,
        force: bool,
        topics: set[str] | None = None,
    ) -> list[StewardInsightItem]:
        observer, evaluator, cfg = self.personal, self.evaluator, self.config
        if observer is None or evaluator is None or not cfg.steward.enabled:
            return []
        now = now_local.astimezone(UTC)
        if not force and topics is None and self._last_personal and now - self._last_personal < timedelta(minutes=30):
            return []
        topic_guard = (
            self._app_remnants_lock
            if (topics is None or "app_remnants" in topics)
            else contextlib.nullcontext()
        )
        with topic_guard:
            with self._personal_lock:
                revisions = self._source_revisions.copy()
                if cfg is not self.config:
                    return []
            followups, _ = self.store.personal_choices(now)
            invalid_topics: set[str] = set()
            group_kwargs: dict[str, Any] = {
                "refresh": True,
                "force": force,
                "followup_subjects": set(followups),
                "invalid_topics": invalid_topics,
            }
            if topics is not None:
                group_kwargs["topic_filter"] = topics
            groups = observer.groups(cfg, now, **group_kwargs)
            with self._personal_lock:
                if cfg is not self.config:
                    sources = {s for s, n in self._source_revisions.items() if revisions.get(s, 0) != n}
                    if sources:
                        self.store.reconcile_personal({}, topics=set(), drop_sources=sources)
                    return []
                if self._stop_event.is_set():
                    return []
                # A user may have completed or postponed a suggestion while measuring.
                followups, completed = self.store.personal_choices(now)
                candidates = pending_candidates(
                    groups,
                    followups,
                    completed,
                    invalid_topics,
                    trash_sentinel=getattr(observer, "trash_sentinel", None),
                )
                self.store.reconcile_personal(
                    {c.subject_id: (c.fingerprint, c.payload) for c in candidates},
                    topics=topics,
                    now=now,
                    invalid_topics=invalid_topics,
                )
                if topics is None:
                    self._last_personal = now
                admission = evaluator if isinstance(evaluator, StewardInsightEvaluator) else StewardInsightEvaluator()
                return admission.admit_candidates(self.store, candidates, cfg.steward, now_local)

    def observe_app_remnants(self, now_local: datetime | None = None) -> list[StewardInsightItem]:
        """Run Trash Sentinel `app_remnants` observation through `InsightEvaluatorPort`."""
        if (
            self.personal is None
            or self.evaluator is None
            or not self.config.steward.enabled
            or not self.config.steward.trash_sentinel_enabled
            or self.degraded_disk_full
        ):
            return []
        local_now = now_local or self._now_local()
        created = self._observe_personal(local_now, force=True, topics={"app_remnants"})
        self.evaluator.maintain_deliveries(self.store, self.config.steward, local_now)
        if created:
            self._publish_created(created)
        self._publish("steward_insight_updated", {"topic": "app_remnants", "created_count": len(created)})
        return created

    def _sweep_sync(self, *, force: bool, scheduled: bool) -> dict[str, Any]:
        t0 = time.perf_counter()
        result: dict[str, Any] = {"sample_count": 0, "insight_count": 0, "forced": force}
        if self.sampler is None:
            raise ValidationDahriError("용량 기록기가 아직 연결되지 않았어요.", param="sampler")

        subjects = self.list_subject_defs(refresh=True)
        last_by_subject = {
            sid: parse_utc_iso(s.measured_at) for sid, s in self.store.latest_samples(include_synthetic=False).items()
        }
        samples = self.sampler.sample_due(
            self.config,
            now_utc=self._now_utc(),
            last_sampled_by_subject=last_by_subject,
            force=force,
            stop_event=self._stop_event,
        )
        # Probes timestamp their readings on completion. Evaluate against that same clock.
        now_local = self._now_local()
        now_utc = now_local.astimezone(UTC)
        result["sample_count"] = len(samples)
        writable = self._ingest_real_samples(samples) if samples else True

        if scheduled and not self.degraded_disk_full:
            self.store.expire_snoozed_insights(now_utc)
            if self._last_compaction_day != now_local.date():
                stats = self.store.compact_samples(now_utc)
                self._last_compaction_day = now_local.date()
                self.log("DEBUG", "compaction", "Daily sample compaction finished", fields=dict(stats))

        self._maybe_run_pressure_tick(scheduled=scheduled, force=force)

        created: list[StewardInsightItem] = []
        if writable and not self.degraded_disk_full and self.evaluator is not None:
            if samples:
                created = list(
                    self.evaluator.evaluate_after_sample(self.store, subjects, self.steward_config, now_local)
                )
            created.extend(self._observe_personal(now_local, force=force))
            self.evaluator.maintain_deliveries(self.store, self.steward_config, now_local)
            if self.store.has_synthetic_data():
                self.evaluator.maintain_deliveries(self.store, self.steward_config, now_local, is_synthetic=True)
        result["insight_count"] = len(created)

        self.low_power_mode = self._is_low_power_mode()
        self.last_tick_at = to_utc_iso(now_utc)

        self._publish_created(created)
        self._publish(
            "steward_sample_completed",
            {"sample_count": len(samples), "insight_count": len(created), "forced": force},
        )
        self.log(
            "INFO" if (force or created) else "DEBUG",
            "sample_now" if force else "tick",
            f"Sampled {len(samples)} subjects, {len(created)} new insights",
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            fields={**result, "degraded_disk_full": self.degraded_disk_full},
        )
        return result

    async def sample_now(self) -> StewardStatusResponse:
        """Manual forced sweep; `409 E_STEWARD_BUSY` while another sweep is running."""
        if self._sweep_lock.locked():
            raise BatchAlreadyCommittingError(
                "따리가 이미 저장 공간을 점검하고 있어요. 잠시 뒤 다시 시도해 주세요.",
                details={"subcode": SUBCODE_STEWARD_BUSY},
            )
        async with self._sweep_lock:
            await asyncio.to_thread(self._sweep_sync, force=True, scheduled=False)
        return await asyncio.to_thread(self.get_status)

    async def run_tick(self) -> bool:
        """Only a successful scheduled sweep may start a care check."""
        if not self.steward_config.enabled or self._sweep_lock.locked() or self.sampler is None:
            return False
        async with self._sweep_lock:
            try:
                await asyncio.to_thread(self._sweep_sync, force=False, scheduled=True)
                return True
            except Exception as exc:
                self.log(
                    "ERROR",
                    "tick_failed",
                    f"Steward tick failed: {type(exc).__name__}",
                    fields={"error": str(exc)[:500]},
                )
                return False

    # --- simulate ---

    def _simulate_sync(self, req: SimulateRequest) -> dict[str, Any]:
        if req.scenario is None and not req.demo and not req.clear:
            raise ValidationDahriError(
                "scenario, demo, clear 중 하나는 지정해 주세요.",
                param="scenario",
                details={"allowed": list(SIMULATE_SCENARIOS)},
            )
        now_local = self._now_local()
        now_utc = now_local.astimezone(UTC)
        cleared = self.store.clear_synthetic_data() if req.clear else 0

        scenarios: list[SimulateScenarioName] = list(DEMO_SCENARIOS) if req.demo else []
        if req.scenario is not None and req.scenario not in scenarios:
            scenarios.append(validate_scenario_name(req.scenario))
        bypass = bool(req.bypass_budget or req.demo)

        samples: list[RawSample] = []
        for name in scenarios:
            samples.extend(build_scenario_samples(name, now_utc))
        created: list[StewardInsightItem] = []
        if samples:
            self.store.record_samples(samples)
            if self.evaluator is not None:
                created = list(
                    self.evaluator.evaluate_after_sample(
                        self.store,
                        SYNTHETIC_SUBJECTS,
                        self.steward_config,
                        now_local,
                        is_synthetic=True,
                        bypass_budget=bypass,
                    )
                )
                self.evaluator.maintain_deliveries(self.store, self.steward_config, now_local, is_synthetic=True)
        self._publish_created(created)
        if samples or cleared:
            self._publish(
                "steward_sample_completed",
                {"sample_count": len(samples), "insight_count": len(created), "synthetic": True},
            )
        fields = {
            "scenarios": list(scenarios),
            "sample_count": len(samples),
            "insight_count": len(created),
            "cleared_rows": cleared,
            "bypass_budget": bypass,
            "evaluator_wired": self.evaluator is not None,
        }
        self.log(
            "INFO",
            "simulate",
            f"Simulated {', '.join(scenarios) or 'clear'}: {len(samples)} samples, {len(created)} insights",
            fields=fields,
        )
        return fields

    async def simulate(self, req: SimulateRequest) -> StewardStatusResponse:
        async with self._sweep_lock:
            await asyncio.to_thread(self._simulate_sync, req)
        return await asyncio.to_thread(self.get_status)

    def simulate_blocking(self, req: SimulateRequest) -> tuple[StewardStatusResponse, dict[str, Any]]:
        """Synchronous entrypoint for the offline CLI SQLite fallback."""
        fields = self._simulate_sync(req)
        return self.get_status(), fields


__all__ = [
    "DEMO_SCENARIOS",
    "DISK_FULL_THRESHOLD_BYTES",
    "MEM_DISK_FULL_ID",
    "SIMULATE_SCENARIOS",
    "SYNTHETIC_SUBJECTS",
    "StewardService",
    "SubjectTrend",
    "build_scenario_samples",
    "compute_subject_trend",
    "in_quiet_hours",
    "local_midnight_utc",
    "series_points",
    "validate_scenario_name",
]
