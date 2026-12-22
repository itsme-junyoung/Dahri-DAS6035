"""Frozen Wave 0 seams, protocols, host-CLI security helpers, RecipeNonceStore & fingerprints."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import stat
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from dahri_core.config import DahriConfig
from dahri_core.errors import (
    SUBCODE_RECIPE_BINARY_UNTRUSTED,
    SUBCODE_RECIPE_NONCE_INVALID,
    SUBCODE_RECIPE_PREVIEW_MISMATCH,
    PolicyDeniedError,
    ToctouAnchorDriftError,
)
from dahri_core.observability.debug_log import scrub_sensitive_text
from dahri_core.policy.seatbelt import run_subprocess_killpg
from dahri_core.schemas import (
    CleanupRecipeId,
    CleanupRecipePreview,
    CleanupRecipePreviewRequest,
    CleanupRecipeRunRequest,
    CleanupRunRecord,
    FileAnchorStat,
    InsightActionKind,
    InsightBucket,
    InsightKind,
    InsightPayload,
    InsightSeverity,
    InsightStatus,
    NotificationCategory,
    NotificationDeliveredResponse,
    PendingNotificationItem,
    SampleDetailPayload,
    SampleMethod,
    SampleStatus,
    StewardConfig,
    StewardInsightItem,
    StewardRoutineItem,
    StorageSamplePoint,
)

# --- UTC Timestamp Helpers ---


def to_utc_iso(dt: datetime) -> str:
    """Format any tz-aware datetime into canonical UTC ISO-8601 `YYYY-MM-DDTHH:MM:SS.ffffffZ`."""
    utc_dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_utc_iso(ts: str) -> datetime:
    """Parse canonical UTC ISO-8601 `Z` (or offset-aware) timestamp into UTC datetime."""
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


# --- ID & Local-Timezone Fingerprint Helpers ---


def new_insight_id() -> str:
    """Generate `ins-<12hex>` matching `_BOOTSTRAP_QUERY_VAL_RE` (zero colons)."""
    return f"ins-{secrets.token_hex(6)}"


def new_delivery_id(category: NotificationCategory, now_local: datetime) -> str:
    """Generate `dig-<YYYYMMDD>-<8hex>` for DIGEST or `ntf-<12hex>` for single deliveries."""
    if category == "DIGEST":
        return f"dig-{now_local.strftime('%Y%m%d')}-{secrets.token_hex(4)}"
    return f"ntf-{secrets.token_hex(6)}"


def new_routine_id() -> str:
    return f"rtn-{secrets.token_hex(6)}"


def new_cleanup_run_id() -> str:
    return f"cln-{secrets.token_hex(6)}"


def new_sample_id() -> str:
    return f"smp-{secrets.token_hex(8)}"


def build_insight_fingerprint(
    kind: InsightKind,
    subject_id: str,
    now_local: datetime,
    *,
    is_synthetic: bool = False,
    window: Literal["1h", "24h", "7d", "30d"] | None = None,
    severity: InsightSeverity | None = None,
    routine_id: str | None = None,
    due_date_local: datetime | None = None,
) -> str:
    """Build deterministic local-timezone bucketed fingerprint (Master Plan §1.4 B)."""
    pfx = "syn:" if is_synthetic else ""
    if kind == "growth_spike":
        win = window or "24h"
        if win == "7d":
            iso_year, iso_week, _ = now_local.isocalendar()
            bucket = f"{iso_year}-W{iso_week:02d}"
        else:
            bucket = now_local.strftime("%Y-%m-%d")
        return f"{pfx}growth_spike:{subject_id}:{win}:{bucket}"
    if kind == "volume_pressure":
        sev = severity or "warn"
        return f"{pfx}volume_pressure:{subject_id}:{sev}:{now_local.strftime('%Y-%m-%d')}"
    if kind == "churn_cycle":
        return f"{pfx}churn_cycle:{subject_id}:{now_local.strftime('%Y-%m')}"
    # routine_due
    ref_dt = due_date_local if due_date_local is not None else now_local
    rid = routine_id or subject_id
    return f"{pfx}routine_due:{rid}:{ref_dt.strftime('%Y-%m-%d')}"


# --- Seam 1: Clock ---


@runtime_checkable
class Clock(Protocol):
    """Injected local-timezone clock (convert via `.astimezone(UTC)` for all SQLite I/O)."""

    def now(self) -> datetime: ...


class SystemClock:
    """Production local-timezone wall clock."""

    def now(self) -> datetime:
        return datetime.now().astimezone()


class FakeClock:
    """Deterministic controllable clock for pure detector, budget, and store tests."""

    def __init__(self, initial: datetime | None = None) -> None:
        if initial is None:
            self._now = datetime.now().astimezone()
        elif initial.tzinfo is None:
            self._now = initial.replace(tzinfo=UTC)
        else:
            self._now = initial

    def now(self) -> datetime:
        return self._now

    def set(self, dt: datetime) -> None:
        self._now = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt

    def advance(self, delta: timedelta) -> datetime:
        self._now = self._now + delta
        return self._now


# --- Seam 2: CommandRunner ---


@dataclass(frozen=True)
class CmdResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


@runtime_checkable
class CommandRunner(Protocol):
    """Port for bounded host-CLI execution with process-group kill and byte-capped output."""

    def run(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
        timeout_s: float,
        max_output_bytes: int = 1_048_576,
    ) -> CmdResult: ...


class RealCommandRunner:
    """Production runner delegating to `policy/seatbelt.py:run_subprocess_killpg`."""

    def run(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
        timeout_s: float,
        max_output_bytes: int = 1_048_576,
    ) -> CmdResult:
        rc, stdout, stderr, timed_out = run_subprocess_killpg(
            argv,
            env=env,
            timeout_s=timeout_s,
            max_output_bytes=max_output_bytes,
            raise_on_timeout=False,
        )
        return CmdResult(
            returncode=rc,
            stdout=stdout,
            stderr=stderr,
            timed_out=timed_out,
        )


FakeCommandHandler = Callable[[Sequence[str], Mapping[str, str], float, int], CmdResult]


class FakeCommandRunner:
    """Deterministic test double for `CommandRunner` recording every invocation."""

    def __init__(
        self,
        *,
        responses: Mapping[tuple[str, ...], CmdResult] | None = None,
        handler: FakeCommandHandler | None = None,
        default_result: CmdResult | None = None,
    ) -> None:
        self._responses: dict[tuple[str, ...], CmdResult] = (
            dict(responses) if responses is not None else {}
        )
        self._handler = handler
        self._default = default_result or CmdResult(returncode=0, stdout="", stderr="")
        self.calls: list[tuple[tuple[str, ...], dict[str, str], float, int]] = []

    def register(self, argv: Sequence[str], result: CmdResult) -> None:
        self._responses[tuple(argv)] = result

    def run(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
        timeout_s: float,
        max_output_bytes: int = 1_048_576,
    ) -> CmdResult:
        argv_tuple = tuple(argv)
        self.calls.append((argv_tuple, dict(env), timeout_s, max_output_bytes))
        if self._handler is not None:
            return self._handler(argv_tuple, env, timeout_s, max_output_bytes)
        if argv_tuple in self._responses:
            return self._responses[argv_tuple]
        return self._default


# --- Cross-Wave Domain Dataclasses ---


@dataclass(frozen=True)
class WatchSubjectDef:
    subject_id: str
    label_ko: str
    kind: Literal["volume", "app", "path"]
    path: Path | None
    parent_subject_id: str | None
    recipe_ids: tuple[CleanupRecipeId, ...]
    interval_minutes: int
    growth_scope: str | None = None


@dataclass(frozen=True)
class RawSample:
    id: str
    subject_id: str
    measured_at: str  # UTC ISO-8601 Z
    bytes: int | None
    status: SampleStatus
    method: SampleMethod
    detail: SampleDetailPayload = field(default_factory=SampleDetailPayload)
    growth_scope: str | None = None


@dataclass(frozen=True)
class SubjectPref:
    subject_id: str
    muted: bool = False
    sensitivity_multiplier: float = 1.0


@dataclass(frozen=True)
class ValidatedRecipeCommand:
    recipe_id: CleanupRecipeId
    resolved_argv: tuple[str, ...]
    env: Mapping[str, str]
    timeout_s: float
    canonical_paths: tuple[str, ...] = ()
    preview_anchors: tuple[FileAnchorStat, ...] = ()
    bound_run_argv: tuple[str, ...] = ()


# --- Seam 3: StewardStore Protocol ---


@dataclass(frozen=True)
class CacheRemainder:
    """Bookkeeping for a partially handled build-cache insight. No executable paths."""

    insight_id: str
    original_keys: tuple[str, ...]
    item_keys: tuple[str, ...]
    current_bytes: int


@runtime_checkable
class StewardStore(Protocol):
    """Sole SQL owner over all 6 proactive steward tables."""

    # Samples
    def record_samples(self, samples: Sequence[RawSample]) -> int: ...

    def compact_samples(self, now_utc: datetime) -> dict[str, int]: ...

    def list_raw_samples(
        self,
        subject_id: str,
        since_utc: datetime,
        *,
        synthetic_only: bool = False,
    ) -> list[RawSample]: ...

    def growth_series(
        self, subject_id: str, scope: str, since: datetime, now: datetime
    ) -> list[tuple[str, int]]: ...

    def query_series(
        self,
        subject_id: str,
        since_utc: datetime,
        *,
        include_synthetic: bool = False,
        max_points: int = 96,
    ) -> list[StorageSamplePoint]: ...

    def latest_samples(
        self,
        *,
        include_synthetic: bool = False,
    ) -> dict[str, RawSample]: ...

    # Insights
    def upsert_insight(
        self,
        insight: StewardInsightItem,
        *,
        fingerprint: str | None = None,
        delivery_category: NotificationCategory | None = None,
    ) -> bool: ...

    def list_insights(
        self,
        *,
        bucket: InsightBucket | None = None,
        status: InsightStatus | None = None,
        limit: int = 50,
        include_synthetic: bool = True,
        subject_id: str | None = None,
    ) -> list[StewardInsightItem]: ...

    def personal_labels(self) -> dict[str, str]: ...

    def personal_choices(self, now: datetime) -> tuple[dict[str, int], dict[str, set[str]]]: ...

    def reconcile_personal(
        self, current: Mapping[str, tuple[str, InsightPayload]], *,
        topics: set[str] | None = None, drop_sources: set[str] | None = None,
        now: datetime | None = None, invalid_topics: set[str] | None = None,
    ) -> None: ...

    def get_insight(self, insight_id: str) -> StewardInsightItem | None: ...

    def apply_insight_action(
        self,
        insight_id: str,
        action: InsightActionKind,
        now_utc: datetime,
        *,
        snooze_hours: int = 24,
        interval_days: int | None = None,
        confirmed_snooze: StewardInsightItem | None = None,
    ) -> StewardInsightItem: ...

    def mark_insight_acted(self, insight_id: str, now_utc: datetime) -> bool: ...

    def mark_routine_insights_acted(
        self, routine_id: str, now_utc: datetime
    ) -> list[str]: ...

    def expire_snoozed_insights(self, now_utc: datetime) -> int: ...

    def refresh_active_growth(
        self, subject_id: str, payload: InsightPayload, severity: InsightSeverity, fingerprint: str,
    ) -> None: ...

    def has_active_insight(
        self,
        kind: InsightKind,
        subject_id: str,
        is_synthetic: bool,
        *,
        severity: InsightSeverity | None = None,
    ) -> bool: ...

    def has_recent_dismissed_churn(
        self,
        subject_id: str,
        since_utc: datetime,
        is_synthetic: bool,
    ) -> bool: ...

    def list_queued_insights(
        self,
        *,
        is_synthetic: bool = False,
    ) -> list[StewardInsightItem]: ...

    def count_unread_insights(self) -> int: ...

    def count_active_app_remnants(self) -> int: ...

    def has_synthetic_data(self) -> bool: ...

    # Deliveries & Budget
    def create_pending_delivery(
        self,
        category: NotificationCategory,
        insight_ids: Sequence[str],
        is_synthetic: bool,
        now_utc: datetime,
        *,
        delivery_id: str | None = None,
    ) -> str: ...

    def list_pending_deliveries(
        self, *, local_midnight: datetime | None = None, daily_cap: int | None = None,
        config: StewardConfig | None = None,
    ) -> list[PendingNotificationItem]: ...

    def withdraw_disabled_banners(self, config: StewardConfig) -> None: ...

    def list_undelivered_insight_ids(self) -> set[str]: ...

    def mark_delivery_delivered(
        self,
        delivery_id: str,
        now_utc: datetime,
    ) -> NotificationDeliveredResponse: ...

    def count_deliveries_for_local_day(
        self,
        local_midnight_utc: datetime,
        *,
        is_synthetic: bool = False,
    ) -> int: ...

    def last_delivered_at_for(
        self,
        subject_id: str,
        kind: InsightKind,
        *,
        is_synthetic: bool = False,
    ) -> str | None: ...

    def coalesce_stale_deliveries(
        self,
        cutoff_utc: datetime,
        now_utc: datetime,
    ) -> int: ...

    # Routines, Runs, Prefs & Cleanup
    def list_routines(self) -> list[StewardRoutineItem]: ...

    def get_routine(self, routine_id: str) -> StewardRoutineItem | None: ...

    def upsert_routine(
        self,
        *,
        subject_id: str,
        recipe_id: CleanupRecipeId | None,
        interval_days: int,
        next_due_at: datetime,
        created_from_insight_id: str | None = None,
        enabled: bool = True,
        routine_id: str | None = None,
    ) -> StewardRoutineItem: ...

    def patch_routine(
        self,
        routine_id: str,
        *,
        interval_days: int | None = None,
        enabled: bool | None = None,
        recipe_id: CleanupRecipeId | None = None,
        recipe_id_set: bool = False,
        next_due_at: datetime | None = None,
    ) -> StewardRoutineItem: ...

    def mark_routine_run(
        self,
        routine_id: str,
        *,
        last_run_at: datetime,
        next_due_at: datetime,
        last_result_json: str | dict[str, Any] | None,
    ) -> StewardRoutineItem | None: ...

    def advance_routine_due(
        self,
        routine_id: str,
        *,
        next_due_at: datetime,
    ) -> StewardRoutineItem | None: ...

    def delete_routine(self, routine_id: str) -> list[str]: ...

    def record_cleanup_run(self, run: CleanupRunRecord) -> CleanupRunRecord: ...

    def get_cleanup_run(self, run_id: str) -> CleanupRunRecord | None: ...

    def list_cleanup_runs(self, limit: int = 50) -> list[CleanupRunRecord]: ...

    def update_cleanup_run(
        self,
        run_id: str,
        *,
        cache_remainder: CacheRemainder | None = None,
        **fields: Any,
    ) -> CleanupRunRecord | None: ...

    def reconcile_stale_cleanup_runs(self, now_utc: datetime) -> int: ...

    def get_subject_pref(self, subject_id: str) -> SubjectPref: ...

    def list_subject_prefs(self) -> dict[str, SubjectPref]: ...

    def set_subject_pref(
        self,
        subject_id: str,
        *,
        muted: bool | None = None,
        sensitivity_multiplier: float | None = None,
    ) -> SubjectPref: ...

    def clear_synthetic_data(self) -> int: ...


# --- Seam 4: Wave 1 Parallel Decoupling Ports ---


@runtime_checkable
class SubjectSamplerPort(Protocol):
    """Wave 1A sampler seam owning cadence, LPM 4x backoff, and bounded path/CLI sampling."""

    def list_subjects(self, config: DahriConfig) -> list[WatchSubjectDef]: ...

    def sample_due(
        self,
        config: DahriConfig,
        *,
        now_utc: datetime,
        last_sampled_by_subject: Mapping[str, datetime],
        force: bool = False,
        stop_event: threading.Event | None = None,
        deadline_s: float = 25.0,
    ) -> list[RawSample]: ...

    def sample_subject(
        self,
        subject: WatchSubjectDef,
        *,
        timeout_s: float = 8.0,
        stop_event: threading.Event | None = None,
    ) -> RawSample: ...

    def is_low_power_mode(self) -> bool: ...


@runtime_checkable
class InsightEvaluatorPort(Protocol):
    """Wave 1B pure detector + Interruption Budget delivery owner."""

    def evaluate_after_sample(
        self,
        store: StewardStore,
        subjects: Sequence[WatchSubjectDef],
        config: StewardConfig,
        now_local: datetime,
        *,
        is_synthetic: bool = False,
        bypass_budget: bool = False,
    ) -> list[StewardInsightItem]: ...

    def maintain_deliveries(
        self,
        store: StewardStore,
        config: StewardConfig,
        now_local: datetime,
        *,
        is_synthetic: bool = False,
    ) -> int: ...


@runtime_checkable
class RecipeExecutorPort(Protocol):
    """Wave 1C async recipe preview/run seam accepting raw `recipe_id: str`."""

    async def preview(
        self,
        recipe_id: str,
        req: CleanupRecipePreviewRequest,
    ) -> CleanupRecipePreview: ...

    async def run(
        self,
        recipe_id: str,
        req: CleanupRecipeRunRequest,
        *,
        run_id: str | None = None,
        cache_remainder: CacheRemainder | None = None,
    ) -> CleanupRunRecord: ...


# --- RecipeNonceStore (Bounded 128 entries, 5m monotonic TTL, preview_anchors) ---


def compute_paths_digest(paths: Sequence[str]) -> str:
    """Compute canonical SHA-256 digest over recipe target paths."""
    normalized = sorted(str(Path(p).expanduser()) for p in paths)
    raw = "\n".join(normalized).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class _RecipeNonceEntry:
    recipe_id: str
    preview_hash: str
    paths_digest: str
    preview_anchors: tuple[FileAnchorStat, ...]
    expires_monotonic: float


class RecipeNonceStore:
    """Thread-safe bounded (cap 128) single-use preview nonce store with 5m monotonic TTL."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 300.0,
        max_entries: int = 128,
        monotonic_fn: Callable[[], float] | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._ttl_seconds = float(ttl_seconds)
        self._max_entries = max(1, int(max_entries))
        self._monotonic = monotonic_fn if monotonic_fn is not None else time.monotonic
        self._clock = clock if clock is not None else SystemClock()
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _RecipeNonceEntry] = OrderedDict()

    def _prune_locked(self, now_m: float) -> None:
        expired = [k for k, entry in self._entries.items() if entry.expires_monotonic <= now_m]
        for k in expired:
            self._entries.pop(k, None)

    def mint(
        self,
        *,
        recipe_id: str,
        preview_hash: str,
        paths_digest: str,
        preview_anchors: Sequence[FileAnchorStat] = (),
    ) -> tuple[str, datetime]:
        now_m = self._monotonic()
        expires_at = self._clock.now().astimezone(UTC) + timedelta(seconds=self._ttl_seconds)
        nonce = secrets.token_urlsafe(24)
        entry = _RecipeNonceEntry(
            recipe_id=recipe_id,
            preview_hash=preview_hash,
            paths_digest=paths_digest,
            preview_anchors=tuple(preview_anchors),
            expires_monotonic=now_m + self._ttl_seconds,
        )
        with self._lock:
            self._prune_locked(now_m)
            while len(self._entries) >= self._max_entries:
                self._entries.popitem(last=False)
            self._entries[nonce] = entry
        return nonce, expires_at

    def consume(
        self,
        *,
        nonce: str,
        recipe_id: str,
        preview_hash: str,
        paths_digest: str,
    ) -> tuple[FileAnchorStat, ...]:
        """Atomically validate and consume a preview nonce, returning stored `preview_anchors`."""
        now_m = self._monotonic()
        with self._lock:
            self._prune_locked(now_m)
            entry = self._entries.get(nonce)
            if entry is None or entry.expires_monotonic <= now_m:
                self._entries.pop(nonce, None)
                raise ToctouAnchorDriftError(
                    "Invalid, expired, or already-used recipe preview nonce",
                    param="nonce",
                    details={"subcode": SUBCODE_RECIPE_NONCE_INVALID},
                )
            if (
                entry.recipe_id != recipe_id
                or entry.preview_hash != preview_hash
                or entry.paths_digest != paths_digest
            ):
                raise ToctouAnchorDriftError(
                    "Recipe preview hash, recipe_id, or paths no longer match preview nonce",
                    param="preview_hash",
                    details={"subcode": SUBCODE_RECIPE_PREVIEW_MISMATCH},
                )
            self._entries.pop(nonce, None)
            return entry.preview_anchors

    def __len__(self) -> int:
        with self._lock:
            self._prune_locked(self._monotonic())
            return len(self._entries)


# --- Host-CLI Security Helpers (Shared across Wave 1A probes & Wave 1C preview/run) ---

VerifiedBinaryName = Literal[
    "docker",
    "brew",
    "xcrun",
    "pmset",
    "pnpm",
    "uv",
    "nix-collect-garbage",
]

_BINARY_ENTRYPOINTS: dict[VerifiedBinaryName, tuple[str, ...]] = {
    "docker": (
        "/usr/local/bin/docker",
        "/opt/homebrew/bin/docker",
        "/Applications/Docker.app/Contents/Resources/bin/docker",
    ),
    "brew": (
        "/opt/homebrew/bin/brew",
        "/usr/local/bin/brew",
    ),
    "xcrun": ("/usr/bin/xcrun",),
    "pmset": ("/usr/bin/pmset",),
    "pnpm": (
        "/opt/homebrew/bin/pnpm",
        "/usr/local/bin/pnpm",
    ),
    "uv": (
        "/opt/homebrew/bin/uv",
        "/usr/local/bin/uv",
    ),
    "nix-collect-garbage": (
        "/nix/var/nix/profiles/default/bin/nix-collect-garbage",
        "/run/current-system/sw/bin/nix-collect-garbage",
        "/opt/homebrew/bin/nix-collect-garbage",
        "/usr/local/bin/nix-collect-garbage",
    ),
}

_BINARY_CANONICAL_EXACT: dict[VerifiedBinaryName, frozenset[str]] = {
    "docker": frozenset(
        {
            "/Applications/Docker.app/Contents/Resources/bin/docker",
            "/opt/homebrew/bin/docker",
            "/usr/local/bin/docker",
        }
    ),
    "brew": frozenset(
        {
            "/opt/homebrew/bin/brew",
            "/opt/homebrew/Homebrew/bin/brew",
            "/usr/local/bin/brew",
            "/usr/local/Homebrew/bin/brew",
        }
    ),
    "xcrun": frozenset({"/usr/bin/xcrun"}),
    "pmset": frozenset({"/usr/bin/pmset"}),
    "pnpm": frozenset(
        {
            "/opt/homebrew/bin/pnpm",
            "/usr/local/bin/pnpm",
        }
    ),
    "uv": frozenset(
        {
            "/opt/homebrew/bin/uv",
            "/usr/local/bin/uv",
        }
    ),
    "nix-collect-garbage": frozenset(
        {
            "/nix/var/nix/profiles/default/bin/nix-collect-garbage",
            "/run/current-system/sw/bin/nix-collect-garbage",
            "/opt/homebrew/bin/nix-collect-garbage",
            "/usr/local/bin/nix-collect-garbage",
        }
    ),
}

_DOCKER_CELLAR_RE = re.compile(r"^/opt/homebrew/Cellar/docker/[^/]+/bin/docker$")
_PNPM_CELLAR_RE = re.compile(r"^/(?:opt/homebrew|usr/local)/Cellar/pnpm/[^/]+/bin/pnpm$")
_UV_CELLAR_RE = re.compile(r"^/(?:opt/homebrew|usr/local)/Cellar/uv/[^/]+/bin/uv$")
_NIX_STORE_GC_RE = re.compile(r"^/nix/store/[^/]+/bin/nix-collect-garbage$")
_NIX_CELLAR_GC_RE = re.compile(
    r"^/(?:opt/homebrew|usr/local)/Cellar/nix/[^/]+/bin/nix-collect-garbage$"
)


def _is_allowed_canonical(name: VerifiedBinaryName, canonical: str) -> bool:
    if canonical in _BINARY_CANONICAL_EXACT[name]:
        return True
    if name == "docker":
        return _DOCKER_CELLAR_RE.fullmatch(canonical) is not None
    if name == "pnpm":
        return _PNPM_CELLAR_RE.fullmatch(canonical) is not None
    if name == "uv":
        return _UV_CELLAR_RE.fullmatch(canonical) is not None
    if name == "nix-collect-garbage":
        return (
            _NIX_STORE_GC_RE.fullmatch(canonical) is not None
            or _NIX_CELLAR_GC_RE.fullmatch(canonical) is not None
        )
    return False


def _verify_ancestors_safe(path: Path, *, allow_system_symlink: bool = False) -> None:
    """Walk every ancestor directory up to `/` rejecting world-writable or untrusted uid."""
    allowed_uids = {0, os.getuid()}
    current = path.parent
    visited: set[str] = set()
    while True:
        cur_str = str(current)
        if cur_str in visited:
            break
        visited.add(cur_str)
        try:
            lst = os.lstat(cur_str)
        except OSError as exc:
            raise PolicyDeniedError(
                f"Cannot stat ancestor directory: {cur_str}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            ) from exc

        if lst.st_uid not in allowed_uids:
            raise PolicyDeniedError(
                f"Untrusted owner uid={lst.st_uid} on ancestor directory: {cur_str}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            )

        if stat.S_ISLNK(lst.st_mode):
            if not allow_system_symlink or lst.st_uid != 0:
                raise PolicyDeniedError(
                    f"Symlink ancestor rejected: {cur_str}",
                    details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
                )
            st = os.stat(cur_str)
            if st.st_uid not in allowed_uids or bool(st.st_mode & 0o002):
                raise PolicyDeniedError(
                    f"Untrusted symlink ancestor target: {cur_str}",
                    details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
                )
        else:
            if not stat.S_ISDIR(lst.st_mode) or bool(lst.st_mode & 0o002):
                raise PolicyDeniedError(
                    f"World-writable or non-directory ancestor rejected: {cur_str}",
                    details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
                )

        if current == current.parent:
            break
        current = current.parent


def resolve_verified_binary(name: VerifiedBinaryName) -> Path:
    """Resolve and verify a host binary via static allowlist, 1-hop symlink, ancestor walk & O_NOFOLLOW fstat."""
    if name not in _BINARY_ENTRYPOINTS:
        raise PolicyDeniedError(
            f"Binary not in static allowlist: {name}",
            details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
        )

    allowed_uids = {0, os.getuid()}
    entrypoints = _BINARY_ENTRYPOINTS[name]
    for raw_entry in entrypoints:
        entry = Path(raw_entry)
        try:
            lst = os.lstat(entry)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise PolicyDeniedError(
                f"Failed to lstat binary entrypoint {entry}: {exc}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            ) from exc

        allow_nix_sys_link = name == "nix-collect-garbage"
        _verify_ancestors_safe(entry, allow_system_symlink=allow_nix_sys_link)

        if stat.S_ISLNK(lst.st_mode):
            if lst.st_uid not in allowed_uids:
                raise PolicyDeniedError(
                    f"Untrusted symlink owner on {entry}",
                    details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
                )
            raw_target = os.readlink(entry)
            if os.path.isabs(raw_target):
                canonical_str = os.path.normpath(raw_target)
            else:
                canonical_str = os.path.normpath(os.path.join(str(entry.parent), raw_target))
            try:
                target_lst = os.lstat(canonical_str)
            except OSError as exc:
                raise PolicyDeniedError(
                    f"Broken or unreadable 1-hop symlink target for {entry}: {canonical_str}",
                    details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
                ) from exc
            if stat.S_ISLNK(target_lst.st_mode):
                raise PolicyDeniedError(
                    f"Multi-hop symlink rejected for {entry} -> {canonical_str}",
                    details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
                )
        else:
            canonical_str = str(entry)

        if not _is_allowed_canonical(name, canonical_str):
            raise PolicyDeniedError(
                f"Binary canonical target not allowlisted for {name}: {canonical_str}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            )

        canonical_path = Path(canonical_str)
        _verify_ancestors_safe(canonical_path, allow_system_symlink=allow_nix_sys_link)

        open_flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            open_flags |= os.O_NOFOLLOW
        fd: int | None = None
        try:
            fd = os.open(canonical_str, open_flags)
            fst = os.fstat(fd)
        except OSError as exc:
            raise PolicyDeniedError(
                f"Failed O_NOFOLLOW verification for {canonical_str}: {exc}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            ) from exc
        finally:
            if fd is not None:
                os.close(fd)

        if not stat.S_ISREG(fst.st_mode):
            raise PolicyDeniedError(
                f"Binary is not a regular file: {canonical_str}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            )
        if fst.st_uid not in allowed_uids or bool(fst.st_mode & 0o002):
            raise PolicyDeniedError(
                f"Binary has untrusted owner or world-writable permissions: {canonical_str}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            )
        if not bool(fst.st_mode & 0o111):
            raise PolicyDeniedError(
                f"Binary is not executable: {canonical_str}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            )
        return canonical_path

    raise FileNotFoundError(f"Verified binary not installed for {name!r}")


def resolve_local_docker_host() -> str:
    """Resolve and verify local Docker Unix socket, ignoring inherited DOCKER_HOST."""
    allowed_uids = {0, os.getuid()}
    home = Path.home()
    candidates = (
        home / ".docker" / "run" / "docker.sock",
        home / ".orbstack" / "run" / "docker.sock",
        home / "Library" / "Group Containers" / "HUAQ24HBR6.dev.orbstack" / "docker.sock",
        home / ".colima" / "default" / "docker.sock",
        home / ".colima" / "docker.sock",
        Path("/var/run/docker.sock"),
    )
    for candidate in candidates:
        try:
            os.lstat(candidate)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise PolicyDeniedError(
                f"Failed to inspect local Docker socket {candidate}: {exc}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            ) from exc

        resolved = Path(os.path.realpath(str(candidate)))
        try:
            st = os.lstat(resolved)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise PolicyDeniedError(
                f"Failed to stat resolved Docker socket {resolved}: {exc}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            ) from exc

        _verify_ancestors_safe(resolved, allow_system_symlink=True)
        if not stat.S_ISSOCK(st.st_mode):
            raise PolicyDeniedError(
                f"Docker socket path is not a Unix domain socket: {resolved}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            )
        if st.st_uid not in allowed_uids:
            raise PolicyDeniedError(
                f"Docker socket has untrusted owner uid={st.st_uid}: {resolved}",
                details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
            )
        return f"unix://{resolved}"

    raise FileNotFoundError("No verified local Docker Unix socket found")


def build_clean_cli_env(
    *,
    recipe_kind: Literal["base", "docker", "brew"] = "base",
    docker_host: str | None = None,
) -> dict[str, str]:
    """Build stripped minimal host-CLI environment (Master Plan §1.4 D)."""
    env: dict[str, str] = {
        "HOME": str(Path.home()),
        "USER": os.environ.get("USER", ""),
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        "LC_ALL": "C",
        "LANG": "C",
    }
    if recipe_kind == "docker":
        env["DOCKER_HOST"] = docker_host if docker_host is not None else resolve_local_docker_host()
        env.pop("DOCKER_CONTEXT", None)
    elif recipe_kind == "brew":
        env["HOMEBREW_NO_AUTO_UPDATE"] = "1"
        env["HOMEBREW_NO_ANALYTICS"] = "1"
        env["HOMEBREW_NO_ENV_HINTS"] = "1"
        env["HOMEBREW_API_AUTO_UPDATE_SECS"] = "31536000"
    return env


# --- Output Redaction Helper ---

_ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def redact_command_output(text: str, *, max_chars: int = 2000) -> str:
    """Strip ANSI escapes, scrub sensitive tokens/URLs/RRNs/$HOME, and cap tail to `max_chars`."""
    cleaned = _ANSI_OSC_RE.sub("", text)
    cleaned = _ANSI_CSI_RE.sub("", cleaned)
    scrubbed = scrub_sensitive_text(cleaned)
    if max_chars <= 0:
        return ""
    if len(scrubbed) <= max_chars:
        return scrubbed
    if max_chars == 1:
        return "…"
    return f"…{scrubbed[-(max_chars - 1) :]}"


__all__ = [
    "CacheRemainder",
    "Clock",
    "CmdResult",
    "CommandRunner",
    "FakeClock",
    "FakeCommandHandler",
    "FakeCommandRunner",
    "InsightEvaluatorPort",
    "RawSample",
    "RealCommandRunner",
    "RecipeExecutorPort",
    "RecipeNonceStore",
    "StewardStore",
    "SubjectPref",
    "SubjectSamplerPort",
    "SystemClock",
    "ValidatedRecipeCommand",
    "VerifiedBinaryName",
    "WatchSubjectDef",
    "build_clean_cli_env",
    "build_insight_fingerprint",
    "compute_paths_digest",
    "new_cleanup_run_id",
    "new_delivery_id",
    "new_insight_id",
    "new_routine_id",
    "new_sample_id",
    "parse_utc_iso",
    "redact_command_output",
    "resolve_local_docker_host",
    "resolve_verified_binary",
    "to_utc_iso",
]
