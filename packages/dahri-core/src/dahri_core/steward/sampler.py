"""Bounded path sampler and `SubjectSamplerPort` implementation (Wave 1A).

- Iterative `os.scandir` summing `st_blocks * 512`, hardlink dedup by `(st_dev, st_ino)`,
  symlinks never followed, same-device only, Containers/Trash/TCC/Sacred Fence zones skipped.
- Budget: 300,000 entries and 8 seconds per subject -> `status="partial"` (budget truncation or
  cooperative `stop_event` only). Child `EPERM`/`EACCES` increments `skipped_permission_dirs`
  while the sample stays `complete`.
- `sample_due` owns per-subject cadence, Low Power Mode 4x backoff and a 25s round-robin cursor.
"""

from __future__ import annotations

import contextvars
import errno
import fnmatch
import logging
import os
import re
import stat
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import islice
from pathlib import Path

from dahri_core.config import DahriConfig
from dahri_core.ports.platform import InMemoryFakePlatformAdapter, PlatformAdapter
from dahri_core.schemas import (
    ChildSizeEntry,
    SacredFences,
    SampleDetailPayload,
    SampleMethod,
    SampleStatus,
)
from dahri_core.steward.agent_paths import agent_data_roots, in_agent_data
from dahri_core.steward.contracts import (
    Clock,
    CommandRunner,
    RawSample,
    RealCommandRunner,
    SystemClock,
    WatchSubjectDef,
    new_sample_id,
    resolve_local_docker_host,
    resolve_verified_binary,
    to_utc_iso,
)
from dahri_core.steward.probes import (
    ApfsImportantUsageCache,
    BinaryResolver,
    DockerHostResolver,
    IcloudPinnedCache,
    LowPowerModeProbe,
    MonotonicFn,
    StatvfsFn,
    StorageMetricsProbe,
    docker_present,
    probe_docker,
    probe_volume_root,
    vm_sparse_disks_present,
)
from dahri_core.steward.subjects import (
    VOLUME_ROOT_ID,
    WORKTREE_PREFIX,
    build_walk_exclusions,
    build_watch_subjects,
    growth_scope,
    is_forbidden_subject_root,
    sacred_blocked_roots,
    worktree_subject_id,
)
from dahri_core.steward.xcode_labels import resolve_xcode_entry_label
from dahri_core.storage.exclusions import SF_DATALESS, is_sacred_protected

logger = logging.getLogger(__name__)

PATH_WALK_MAX_ENTRIES = 300_000
PATH_WALK_TIMEOUT_S = 8.0
SAMPLE_DUE_DEADLINE_S = 25.0
LOW_POWER_INTERVAL_MULTIPLIER = 4
# Ticks fire every 60s and sampling itself takes time; treat a subject as due slightly early
# so a 5-minute cadence does not slip to 6 minutes.
SCHEDULE_SLACK_S = 30.0
# Do not start a subject with less than this much of the 25s sweep budget left; it would only
# produce a near-empty `partial` sample. It is carried over to the next tick via the cursor.
MIN_SUBJECT_BUDGET_S = 1.0
TOP_CHILDREN_MAX = 15
_CHECK_EVERY_ENTRIES = 256
_PERMISSION_ERRNOS = frozenset({errno.EPERM, errno.EACCES})
_SAMPLE_DUE_LOW_POWER: contextvars.ContextVar[bool | None] = contextvars.ContextVar(
    "_SAMPLE_DUE_LOW_POWER", default=None
)


@dataclass(frozen=True)
class PathWalkResult:
    bytes: int | None
    status: SampleStatus
    entries: int = 0
    skipped_permission_dirs: int = 0
    top_children: list[ChildSizeEntry] = field(default_factory=list)
    truncated_reason: str | None = None


@dataclass
class _AgentWalkProgress:
    """In-memory only. Every slice closes its directory descriptors before returning."""

    worktree_id: str | None = None
    home: Path | None = None
    signature: tuple[object, ...] = ()
    stack: list[tuple[str, str | None, int, int, int | None]] = field(default_factory=list)
    seen_links: set[tuple[int, int]] = field(default_factory=set)
    total: int = 0
    skipped: int = 0


def walk_path_size(
    root: Path | str,
    *,
    timeout_s: float = PATH_WALK_TIMEOUT_S,
    max_entries: int = PATH_WALK_MAX_ENTRIES,
    stop_event: threading.Event | None = None,
    exclusions: Iterable[str] = (),
    fences: SacredFences | None = None,
    require_canonical_root: bool = False,
    aggregate_only: bool = False,
    progress: _AgentWalkProgress | None = None,
    monotonic_fn: MonotonicFn = time.monotonic,
    platform: PlatformAdapter | StorageMetricsProbe | None = None,
    max_workers: int | None = None,
) -> PathWalkResult:
    """Measure on-disk bytes under `root` with a bounded, non-following iterative walk."""
    root_path = os.path.expanduser(str(root))
    root_real = os.path.realpath(root_path)
    if require_canonical_root and root_real != root_path:
        return PathWalkResult(bytes=None, status="unavailable")
    try:
        root_st = os.lstat(root_real)
    except OSError:
        return PathWalkResult(bytes=None, status="unavailable")
    if not stat.S_ISDIR(root_st.st_mode):
        return PathWalkResult(bytes=None, status="unavailable")
    if getattr(root_st, "st_flags", 0) & SF_DATALESS:
        return PathWalkResult(bytes=None, status="unavailable")

    excluded = set(exclusions)
    blocked_suffixes: tuple[str, ...] = ()
    secret_names: re.Pattern[str] | None = None
    if fences is not None:
        if aggregate_only and progress is not None and progress.worktree_id is not None:
            # Check the same inode the directory walk will open, preserving all nested fences.
            if progress.worktree_id != worktree_subject_id(
                Path(root_real), fences, progress.home, observed=root_st
            ):
                return PathWalkResult(bytes=None, status="unavailable")
        elif is_sacred_protected(Path(root_real), fences) is not None:
            return PathWalkResult(bytes=None, status="unavailable")
        excluded.update(sacred_blocked_roots(fences))
        # Every directory is filtered before descent. Component suffixes therefore cover
        # every blocked sequence without reconstructing Path.parts for each file.
        segments = (Path(seg).parts for seg in fences.blocked_path_segments)
        blocked_suffixes = tuple(
            "/" + "/".join(part for part in parts if part != "/") for parts in segments if parts
        )
        if fences.secret_filename_globs:
            secret_names = re.compile(
                "|".join(fnmatch.translate(p.lower()) for p in fences.secret_filename_globs)
            )
    if any(Path(root_real).is_relative_to(prefix) for prefix in excluded):
        return PathWalkResult(bytes=None, status="unavailable")

    scan_fn = getattr(platform, "scan_path_tree", None) if platform is not None else None
    if (
        platform is not None
        and not isinstance(platform, InMemoryFakePlatformAdapter)
        and callable(scan_fn)
        and progress is None
        and stop_event is None
        and monotonic_fn is time.monotonic
    ):
        try:
            scan_res = scan_fn(
                root_real,
                timeout_s=timeout_s,
                max_entries=max_entries,
                exclusions=tuple(sorted(excluded)),
                blocked_suffixes=blocked_suffixes,
                secret_globs=fences.secret_filename_globs if fences is not None else (),
                aggregate_only=aggregate_only,
                require_canonical_root=require_canonical_root,
                max_workers=max_workers,
            )
            top_children = [
                c.model_copy(
                    update={"display_label_ko": resolve_xcode_entry_label(Path(c.path))}
                )
                for c in scan_res.top_children
            ]
            return PathWalkResult(
                bytes=scan_res.allocated_bytes,
                status=scan_res.status,
                entries=scan_res.entries,
                skipped_permission_dirs=scan_res.skipped_permission_dirs,
                top_children=top_children,
                truncated_reason=scan_res.truncated_reason,
            )
        except Exception:
            logger.debug(
                "scan_path_tree failed for %s; falling back to os.scandir",
                root_real,
                exc_info=True,
            )

    root_dev = root_st.st_dev
    deadline = monotonic_fn() + max(0.0, timeout_s)
    state = progress if progress is not None else _AgentWalkProgress()
    signature = (root_real, root_dev, root_st.st_ino, fences, frozenset(excluded))
    if state.signature != signature:
        state.signature = signature
        state.stack = [(root_real, None, root_st.st_ino, 0, None)]
        state.seen_links.clear()
        state.total = int(root_st.st_blocks) * 512
        state.skipped = 0
    total = state.total
    seen_links = state.seen_links
    child_bytes: dict[str, int] = {}
    entries = 0
    skipped = state.skipped
    truncated: str | None = None
    stack = state.stack
    # macOS can reject a redirected component anywhere along the absolute catalog path.
    open_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW_ANY", os.O_NOFOLLOW)

    def _budget_exceeded() -> str | None:
        if stop_event is not None and stop_event.is_set():
            return "stop_event"
        if monotonic_fn() >= deadline:
            return "timeout"
        return None

    while stack and truncated is None:
        truncated = _budget_exceeded()
        if truncated is not None:
            break
        current, top, expected_inode, offset, expected_mtime = stack.pop()
        with ExitStack() as opened:
            try:
                directory = os.open(current, open_flags)
                opened.callback(os.close, directory)
                opened_stat = os.fstat(directory)
                if (opened_stat.st_dev, opened_stat.st_ino) != (root_dev, expected_inode):
                    if current == root_real or offset:
                        return PathWalkResult(bytes=None, status="unavailable")
                    continue
                if expected_mtime is not None and opened_stat.st_mtime_ns != expected_mtime:
                    # Directory order may have changed. Never combine a stale bookmark with new entries.
                    return PathWalkResult(bytes=None, status="unavailable")
                iterator = opened.enter_context(os.scandir(directory))
                if offset:
                    next(islice(iterator, offset, offset), None)
            except OSError as exc:
                if current == root_real or offset:
                    return PathWalkResult(bytes=None, status="unavailable")
                if exc.errno in _PERMISSION_ERRNOS:
                    skipped += 1
                continue
            while True:
                try:
                    entry = next(iterator)
                except StopIteration:
                    break
                except OSError as exc:
                    if exc.errno in _PERMISSION_ERRNOS:
                        skipped += 1
                    break
                entries += 1
                if entries > max_entries:
                    truncated = "max_entries"
                elif entries % _CHECK_EVERY_ENTRIES == 0:
                    truncated = _budget_exceeded()
                if truncated is not None:
                    if progress is not None:
                        stack.append(
                            (
                                current,
                                top,
                                expected_inode,
                                offset,
                                opened_stat.st_mtime_ns if offset else None,
                            )
                        )
                    break
                offset += 1
                entry_path = os.path.join(current, entry.name)
                if (
                    entry_path in excluded
                    or entry_path.endswith(blocked_suffixes)
                    or (secret_names and secret_names.match(entry.name.lower()))
                ):
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    if aggregate_only and exc.errno in _PERMISSION_ERRNOS:
                        skipped += 1
                    continue
                if st.st_dev != root_dev:
                    continue  # never cross mount points
                if getattr(st, "st_flags", 0) & SF_DATALESS:
                    continue  # never hydrate dataless iCloud placeholders
                is_dir = stat.S_ISDIR(st.st_mode)
                if not is_dir and st.st_nlink > 1:
                    key = (st.st_dev, st.st_ino)
                    if key in seen_links:
                        continue
                    seen_links.add(key)
                size = int(st.st_blocks) * 512
                total += size
                child_key = top if top is not None else entry_path
                if not aggregate_only:
                    child_bytes[child_key] = child_bytes.get(child_key, 0) + size
                if is_dir:
                    stack.append(
                        (entry_path, None if aggregate_only else child_key, st.st_ino, 0, None)
                    )

    state.total = total
    state.skipped = skipped
    ranked = sorted(child_bytes.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_CHILDREN_MAX]
    top_children = [
        ChildSizeEntry(
            name=os.path.basename(p),
            path=p,
            bytes=b,
            display_label_ko=resolve_xcode_entry_label(Path(p)),
        )
        for p, b in ranked
    ]
    return PathWalkResult(
        bytes=total,
        status="partial" if truncated is not None or (aggregate_only and skipped) else "complete",
        entries=min(entries, max_entries),
        skipped_permission_dirs=skipped,
        top_children=top_children,
        truncated_reason=truncated,
    )


class SubjectSampler:
    """Concrete `SubjectSamplerPort` (Wave 1A)."""

    def __init__(
        self,
        *,
        runner: CommandRunner | None = None,
        clock: Clock | None = None,
        platform: PlatformAdapter | StorageMetricsProbe | None = None,
        binary_resolver: BinaryResolver = resolve_verified_binary,
        docker_host_resolver: DockerHostResolver = resolve_local_docker_host,
        statvfs_fn: StatvfsFn = os.statvfs,
        monotonic_fn: MonotonicFn = time.monotonic,
        low_power_probe: Callable[[], bool] | None = None,
        path_max_entries: int = PATH_WALK_MAX_ENTRIES,
        home: Path | None = None,
        fences: SacredFences | None = None,
    ) -> None:
        self._runner: CommandRunner = runner if runner is not None else RealCommandRunner()
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._platform = platform
        self._binary_resolver = binary_resolver
        self._docker_host_resolver = docker_host_resolver
        self._statvfs = statvfs_fn
        self._monotonic = monotonic_fn
        self._path_max_entries = path_max_entries
        self._home = home
        self._apfs = ApfsImportantUsageCache(platform, monotonic_fn=monotonic_fn)
        self._measure_icloud = False
        self._icloud = IcloudPinnedCache(home=home, monotonic_fn=monotonic_fn)
        if low_power_probe is None:
            low_power_probe = LowPowerModeProbe(
                self._runner, binary_resolver=binary_resolver, monotonic_fn=monotonic_fn
            ).is_low_power_mode
        self._low_power_probe = low_power_probe
        # Updated from `config.sacred_fences` on every `list_subjects` / `sample_due` call.
        self._fences = fences if fences is not None else SacredFences()
        self._lock = threading.Lock()
        self._cursor: str | None = None
        self._agent_lock = threading.Lock()
        self._agent_measure_lock = threading.Lock()
        self._agent_progress: dict[str, _AgentWalkProgress] = {}
        self._worktrees: dict[str, Path] = {}

    def discard_agent_progress(self) -> None:
        """Release transient walk bookmarks when observation stops or the allowed scope changes."""
        with self._agent_lock:
            self._agent_progress.clear()

    # --- Port: catalog ---

    def list_subjects(self, config: DahriConfig) -> list[WatchSubjectDef]:
        self._measure_icloud = config.steward.measure_icloud
        self._fences = config.sacred_fences
        subjects = build_watch_subjects(
            config,
            docker_present=docker_present(self._binary_resolver),
            vm_disks_present=vm_sparse_disks_present(home=self._home),
            home=self._home,
        )

        self._worktrees = {
            s.subject_id: s.path
            for s in subjects
            if s.subject_id.startswith(WORKTREE_PREFIX) and s.path is not None
        }
        return subjects

    def is_low_power_mode(self) -> bool:
        try:
            return bool(self._low_power_probe())
        except Exception:
            logger.debug("Low Power Mode probe raised; failing open", exc_info=True)
            return False

    @property
    def cursor(self) -> str | None:
        return self._cursor

    # --- Port: single subject ---

    def sample_subject(
        self,
        subject: WatchSubjectDef,
        *,
        timeout_s: float = PATH_WALK_TIMEOUT_S,
        stop_event: threading.Event | None = None,
    ) -> RawSample:
        if subject.kind == "volume":
            outcome = probe_volume_root(
                statvfs_fn=self._statvfs,
                important_usage_available_bytes=self._apfs.get(),
                icloud_pinned=self._icloud.get() if self._measure_icloud else None,
                volume_path=str(subject.path or "/"),
            )
            return self._make_sample(
                subject,
                outcome.bytes,
                "complete" if outcome.bytes is not None else "unavailable",
                "statvfs",
                outcome.detail,
            )
        if subject.kind == "app":
            outcome = probe_docker(
                self._runner,
                timeout_s=timeout_s,
                binary_resolver=self._binary_resolver,
                docker_host_resolver=self._docker_host_resolver,
                home=self._home,
            )
            return self._make_sample(
                subject,
                outcome.bytes,
                "complete" if outcome.bytes is not None else "unavailable",
                "docker_df",
                outcome.detail,
            )
        worktrees = self._worktrees
        worktree = worktrees.get(subject.subject_id)
        if subject.subject_id.startswith(WORKTREE_PREFIX):
            allowed = subject.path == worktree
        else:
            allowed = subject.path is not None and not is_forbidden_subject_root(
                str(subject.path), fences=self._fences, home=self._home
            )
        if subject.path is None or not allowed:
            return self._make_sample(
                subject, None, "unavailable", "path_walk", SampleDetailPayload()
            )
        private_roots = agent_data_roots(self._home)
        aggregate_only = subject.subject_id.startswith("path:agent_")
        if (aggregate_only and worktree is None and subject.path not in private_roots) or (
            not aggregate_only and in_agent_data(subject.path, private_roots)
        ):
            return self._make_sample(
                subject, None, "unavailable", "path_walk", SampleDetailPayload()
            )
        exclusions = list(
            build_walk_exclusions(str(subject.path), fences=self._fences, home=self._home)
        )
        # Ordinary roots may contain a dedicated agent directory. Its own subject samples the total.
        exclusions.extend(
            str(root)
            for root in (*private_roots, *worktrees.values())
            if not subject.path.is_relative_to(root)
        )
        effective_low_power = _SAMPLE_DUE_LOW_POWER.get()
        if (
            effective_low_power is None
            and self._platform is not None
            and not isinstance(self._platform, InMemoryFakePlatformAdapter)
            and callable(getattr(self._platform, "scan_path_tree", None))
        ):
            effective_low_power = self.is_low_power_mode()
        max_workers = 2 if effective_low_power else None

        def measure(progress: _AgentWalkProgress | None = None) -> PathWalkResult:
            assert subject.path is not None
            return walk_path_size(
                subject.path,
                timeout_s=timeout_s,
                max_entries=self._path_max_entries,
                stop_event=stop_event,
                exclusions=exclusions,
                aggregate_only=aggregate_only,
                fences=self._fences,
                require_canonical_root=True,
                monotonic_fn=self._monotonic,
                progress=progress,
                platform=self._platform,
                max_workers=max_workers,
            )

        if aggregate_only:
            with self._agent_measure_lock:
                with self._agent_lock:
                    progress = self._agent_progress.setdefault(
                        subject.subject_id,
                        _AgentWalkProgress(
                            worktree_id=subject.subject_id if worktree else None, home=self._home
                        ),
                    )
                result = measure(progress)
                with self._agent_lock:
                    if self._agent_progress.get(subject.subject_id) is not progress:
                        result = PathWalkResult(bytes=None, status="unavailable")
                    elif result.truncated_reason not in ("timeout", "max_entries"):
                        self._agent_progress.pop(subject.subject_id, None)
        else:
            result = measure()
        detail = SampleDetailPayload(
            top_children=result.top_children,
            skipped_permission_dirs=result.skipped_permission_dirs,
        )
        return self._make_sample(subject, result.bytes, result.status, "path_walk", detail)

    def _make_sample(
        self,
        subject: WatchSubjectDef,
        size: int | None,
        status: SampleStatus,
        method: SampleMethod,
        detail: SampleDetailPayload,
    ) -> RawSample:
        if size is None:
            status = "unavailable"
        scope = subject.growth_scope
        if scope and subject.kind == "path" and status == "complete":
            excluded = (*agent_data_roots(self._home), *self._worktrees.values())
            if growth_scope(subject, self._fences, excluded) != scope:
                scope = None
        return RawSample(
            id=new_sample_id(),
            subject_id=subject.subject_id,
            measured_at=to_utc_iso(self._clock.now()),
            bytes=size,
            status=status,
            method=method,
            detail=detail,
            growth_scope=scope,
        )

    def _safe_sample(
        self,
        subject: WatchSubjectDef,
        *,
        timeout_s: float,
        stop_event: threading.Event | None = None,
    ) -> RawSample:
        """`sample_subject` that degrades any unexpected error into an `unavailable` sample."""
        try:
            return self.sample_subject(subject, timeout_s=timeout_s, stop_event=stop_event)
        except Exception:
            logger.warning("steward sample failed for %s", subject.subject_id, exc_info=True)
            method: SampleMethod = (
                "statvfs"
                if subject.kind == "volume"
                else "docker_df"
                if subject.kind == "app"
                else "path_walk"
            )
            return self._make_sample(subject, None, "unavailable", method, SampleDetailPayload())

    # --- Port: cadence + round-robin ---

    def effective_interval(self, subject: WatchSubjectDef, *, low_power: bool) -> timedelta:
        mult = LOW_POWER_INTERVAL_MULTIPLIER if low_power else 1
        return timedelta(minutes=subject.interval_minutes * mult)

    def due_subjects(
        self,
        subjects: list[WatchSubjectDef],
        *,
        now_utc: datetime,
        last_sampled_by_subject: Mapping[str, datetime],
        force: bool = False,
        low_power: bool = False,
    ) -> list[WatchSubjectDef]:
        if force:
            return list(subjects)
        slack = timedelta(seconds=SCHEDULE_SLACK_S)
        due: list[WatchSubjectDef] = []
        for subject in subjects:
            last = last_sampled_by_subject.get(subject.subject_id)
            if (
                last is None
                or now_utc - last >= self.effective_interval(subject, low_power=low_power) - slack
            ):
                due.append(subject)
        return due

    def sample_due(
        self,
        config: DahriConfig,
        *,
        now_utc: datetime,
        last_sampled_by_subject: Mapping[str, datetime],
        force: bool = False,
        stop_event: threading.Event | None = None,
        deadline_s: float = SAMPLE_DUE_DEADLINE_S,
    ) -> list[RawSample]:
        """Sample due subjects within `deadline_s`, resuming from a round-robin cursor.

        `volume:root` (an instant `statvfs`) always runs first when due; remaining subjects rotate
        from the cursor so a slow subject cannot starve the ones after it across ticks.
        """
        started = self._monotonic()
        subjects = self.list_subjects(config)
        low_power = False if force else self.is_low_power_mode()
        due_ids = {
            s.subject_id
            for s in self.due_subjects(
                subjects,
                now_utc=now_utc,
                last_sampled_by_subject=last_sampled_by_subject,
                force=force,
                low_power=low_power,
            )
        }
        with self._agent_lock:
            present = {subject.subject_id for subject in subjects}
            for obsolete in self._agent_progress.keys() - present:
                self._agent_progress.pop(obsolete)
            due_ids.update(self._agent_progress)
        samples: list[RawSample] = []

        def _remaining() -> float:
            return deadline_s - (self._monotonic() - started)

        def _stopped() -> bool:
            return stop_event is not None and stop_event.is_set()

        volume = next((s for s in subjects if s.subject_id == VOLUME_ROOT_ID), None)
        if volume is not None and volume.subject_id in due_ids and not _stopped():
            samples.append(self._safe_sample(volume, timeout_s=PATH_WALK_TIMEOUT_S))

        rotation = [s for s in subjects if s.subject_id != VOLUME_ROOT_ID]
        if not rotation:
            return samples
        ids = [s.subject_id for s in rotation]
        with self._lock:
            start = ids.index(self._cursor) if self._cursor in ids else 0
        ordered = rotation[start:] + rotation[:start]
        next_cursor: str | None = None
        last_done_index: int | None = None
        token = _SAMPLE_DUE_LOW_POWER.set(low_power)
        try:
            for idx, subject in enumerate(ordered):
                if subject.subject_id not in due_ids:
                    continue
                remaining = _remaining()
                if _stopped() or remaining < MIN_SUBJECT_BUDGET_S:
                    next_cursor = subject.subject_id  # carried over to the next tick
                    break
                sample = self._safe_sample(
                    subject,
                    timeout_s=min(PATH_WALK_TIMEOUT_S, remaining),
                    stop_event=stop_event,
                )
                # A running total over successive slices is not a point on the storage trend.
                with self._agent_lock:
                    still_measuring = subject.subject_id in self._agent_progress
                if not still_measuring:
                    samples.append(sample)
                last_done_index = idx
        finally:
            _SAMPLE_DUE_LOW_POWER.reset(token)
        if next_cursor is None and last_done_index is not None:
            next_cursor = ordered[(last_done_index + 1) % len(ordered)].subject_id
        if next_cursor is not None:
            with self._lock:
                self._cursor = next_cursor
        return samples


__all__ = [
    "LOW_POWER_INTERVAL_MULTIPLIER",
    "MIN_SUBJECT_BUDGET_S",
    "PATH_WALK_MAX_ENTRIES",
    "PATH_WALK_TIMEOUT_S",
    "SAMPLE_DUE_DEADLINE_S",
    "SCHEDULE_SLACK_S",
    "SF_DATALESS",
    "TOP_CHILDREN_MAX",
    "PathWalkResult",
    "SubjectSampler",
    "walk_path_size",
]
