"""Module M5: Native Zero-Mole Storage Diagnostic Engine, Bounded Nested Discovery, APFS Reconciliation, and SQLite Cache."""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import os
import re
import stat
import time
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from dahri_core.config import DahriConfig, SacredFences
from dahri_core.db.connection import Database
from dahri_core.ports.platform import InMemoryFakePlatformAdapter, PlatformAdapter
from dahri_core.schemas import (
    ALL_SCAN_EXTS,
    MoleDryRunPreview,
    MoleScanReport,
    StorageCandidate,
)
from dahri_core.steward.agent_paths import agent_data_roots, in_agent_data, overlaps_agent_data
from dahri_core.steward.xcode_labels import resolve_xcode_entry_label
from dahri_core.storage.exclusions import (
    INSTALLER_EXTENSIONS,
    OPAQUE_BUNDLE_SUFFIXES,
    SF_DATALESS,
    GitGuardCache,
    classify_and_guard_candidate,
    is_protected_cache_path,
    is_reproducible_w3_artifact,
)

if TYPE_CHECKING:
    from dahri_core.observability.debug_log import DebugActivityLogger

_SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        ".trash",
        ".claude",
        ".codex",
        ".ssh",
        ".aws",
        ".gnupg",
        ".kube",
    }
)


def public_storage_snapshot(
    report: MoleScanReport,
    dry_run: MoleDryRunPreview | None,
) -> tuple[MoleScanReport, MoleDryRunPreview | None]:
    """Apply today's privacy boundary to previously persisted W3 diagnostics as well."""
    roots = agent_data_roots()
    candidates = [c for c in report.candidates if not overlaps_agent_data(c.path, roots)]
    if not report.project_cache_checked and any(
        c.category == "build_artifact" and not c.excluded for c in candidates
    ):
        # Cached GET and MCP reads must not walk user folders or start subprocesses.
        candidates = [c for c in candidates if c.category != "build_artifact" or c.excluded]
        dry_run = None
    updates: dict[str, Any] = {
        "diagnostic_roots": [p for p in report.diagnostic_roots if not in_agent_data(p, roots)],
        "configured_roots": [p for p in report.configured_roots if not in_agent_data(p, roots)],
        "warnings_ko": [w for w in report.warnings_ko if not any(str(r) in w for r in roots)],
        "candidates": candidates,
    }
    if len(candidates) != len(report.candidates):
        if report.reclaimable_estimate_bytes is not None:
            updates["reclaimable_estimate_bytes"] = sum(
                c.private_footprint_bytes if c.private_footprint_bytes is not None else c.logical_bytes
                for c in candidates
                if not c.excluded
            )
        updates["expired_ephemeral_count"] = sum(
            c.category == "ephemeral_expired" and not c.excluded for c in candidates
        )
    if dry_run and dry_run.paths:
        paths = [
            p
            for p in dry_run.paths
            if p.startswith("/")
            and not any(str(r) in p for r in roots)
            and not overlaps_agent_data(p.partition("  # ")[0], roots)
        ]
        if paths != dry_run.paths:
            dry_run = dry_run.model_copy(
                update={"paths": paths, "item_count": len(paths), "estimated_bytes": 0}
            )
    return report.model_copy(update=updates), dry_run


def _measure_bounded_dir_size(
    dir_path: Path,
    *,
    sacred_fences: SacredFences | None = None,
    max_entries: int = 2000,
    timeout_s: float = 2.0,
    platform: PlatformAdapter | None = None,
) -> tuple[int, Literal["complete", "partial", "unavailable"]]:
    """Measure bounded directory size using `steward.sampler.walk_path_size` with SF_DATALESS guard."""
    from dahri_core.steward import sampler as steward_sampler

    walked = steward_sampler.walk_path_size(
        dir_path,
        timeout_s=timeout_s,
        max_entries=max_entries,
        fences=sacred_fences,
        aggregate_only=True,
        require_canonical_root=True,
        platform=platform,
    )
    return (max(0, walked.bytes or 0), walked.status)


def discover_nested_w3_artifacts_with_status(
    root: Path,
    *,
    sacred_fences: SacredFences,
    max_depth: int = 4,
    max_entries: int = 8000,
    measure_sizes: bool = True,
    require_complete: bool = False,
) -> tuple[
    list[tuple[Path, Literal["file", "directory"], int]],
    set[str],
    Literal["complete", "partial", "unavailable"],
]:
    """Bounded depth-4 native walker discovering build caches, installers, and W1 handoff files."""
    discovered: list[tuple[Path, Literal["file", "directory"], int]] = []
    w1_handoff_realpaths: set[str] = set()
    walk_status: Literal["complete", "partial", "unavailable"] = "complete"

    expanded_root = root.expanduser()
    protected = agent_data_roots()
    protected_strs = tuple(str(p).rstrip("/") or "/" for p in protected)
    protected_prefixes = tuple((s + "/") if s != "/" else "/" for s in protected_strs)
    relevant_exts = INSTALLER_EXTENSIONS | ALL_SCAN_EXTS
    if in_agent_data(expanded_root, protected) or expanded_root.is_symlink():
        return (discovered, w1_handoff_realpaths, "unavailable")
    if expanded_root != Path(os.path.realpath(expanded_root)):
        if require_complete:
            raise ValueError("W3 discovery scope changed during measurement")
        return (discovered, w1_handoff_realpaths, "unavailable")

    try:
        root_st = os.lstat(expanded_root)
    except OSError:
        if require_complete:
            raise
        return (discovered, w1_handoff_realpaths, "unavailable")

    if not stat.S_ISDIR(root_st.st_mode) or (getattr(root_st, "st_flags", 0) & SF_DATALESS):
        return (discovered, w1_handoff_realpaths, "unavailable")

    # Precompute sacred fence matchers once outside the directory walk loop.
    blocked_prefix_pairs: list[tuple[str, str]] = []
    seen_fence_prefixes: set[str] = set()
    for prefix_raw in sacred_fences.blocked_prefixes:
        for variant in (
            str(Path(prefix_raw).expanduser()),
            os.path.realpath(os.path.expanduser(prefix_raw)),
        ):
            norm_p = variant.rstrip("/") or "/"
            if norm_p not in seen_fence_prefixes:
                seen_fence_prefixes.add(norm_p)
                blocked_prefix_pairs.append((norm_p, "/" if norm_p == "/" else norm_p + "/"))

    single_segments: set[str] = set()
    multi_seg_tuples: list[tuple[str, ...]] = []
    multi_seg_suffixes: list[str] = []
    for seg in sacred_fences.blocked_path_segments:
        seg_parts = tuple(p for p in Path(seg).parts if p not in ("", "/"))
        if len(seg_parts) == 1:
            single_segments.add(seg_parts[0])
        elif len(seg_parts) > 1:
            multi_seg_tuples.append(seg_parts)
            multi_seg_suffixes.append("/" + "/".join(seg_parts))

    root_parts = expanded_root.parts
    if any(part in single_segments for part in root_parts) or any(
        root_parts[i : i + len(seg_t)] == seg_t
        for seg_t in multi_seg_tuples
        for i in range(max(0, len(root_parts) - len(seg_t) + 1))
    ):
        return (discovered, w1_handoff_realpaths, "complete")

    frozen_single_segments = frozenset(single_segments)
    tuple_multi_suffixes = tuple(multi_seg_suffixes)
    secret_re = (
        re.compile(
            "|".join(fnmatch.translate(pat.lower()) for pat in sacred_fences.secret_filename_globs),
            re.DOTALL,
        )
        if sacred_fences.secret_filename_globs
        else None
    )

    visited_count = 0
    stack: list[tuple[Path, int]] = [(expanded_root, 1)]

    while stack and visited_count < max_entries:
        cur_dir, depth = stack.pop()
        if in_agent_data(cur_dir, protected):
            if require_complete:
                raise ValueError("W3 discovery scope changed during measurement")
            walk_status = "partial"
            continue
        try:
            cur_st = os.lstat(cur_dir)
            if getattr(cur_st, "st_flags", 0) & SF_DATALESS:
                walk_status = "partial"
                continue
        except OSError:
            if require_complete:
                raise
            walk_status = "partial"
            continue

        try:
            with os.scandir(cur_dir) as it:
                remaining = max_entries - visited_count
                entries = list(islice(it, remaining + 1))
                if len(entries) > remaining:
                    if require_complete:
                        raise ValueError("W3 discovery reached its entry limit")
                    walk_status = "partial"
                    entries = entries[:remaining]
        except OSError:
            if require_complete:
                raise
            walk_status = "unavailable" if cur_dir == expanded_root else "partial"
            continue

        for entry in entries:
            if visited_count >= max_entries:
                walk_status = "partial"
                break
            visited_count += 1
            try:
                if entry.is_symlink():
                    continue
                name_lower = entry.name.lower()
                if entry.is_file(follow_symlinks=False):
                    _, ext = os.path.splitext(name_lower)
                    if ext not in relevant_exts:
                        continue
                elif entry.is_dir(follow_symlinks=False) and (
                    name_lower in _SKIP_DIR_NAMES or name_lower.endswith(OPAQUE_BUNDLE_SUFFIXES)
                ):
                    continue
                entry_str = entry.path
                if any(
                    entry_str == p_str or entry_str.startswith(p_pref)
                    for p_str, p_pref in zip(protected_strs, protected_prefixes, strict=True)
                ):
                    continue
                if blocked_prefix_pairs and any(
                    entry_str == p_str or entry_str.startswith(p_pref)
                    for p_str, p_pref in blocked_prefix_pairs
                ):
                    continue
                if entry.name in frozen_single_segments or (
                    tuple_multi_suffixes and entry_str.endswith(tuple_multi_suffixes)
                ):
                    continue
                if secret_re is not None and secret_re.match(name_lower) is not None:
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError:
                if require_complete:
                    raise
                walk_status = "partial"
                continue

            if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_flags", 0) & SF_DATALESS):
                continue  # never hydrate dataless iCloud placeholders

            entry_path = Path(entry_str)
            if is_protected_cache_path(entry_path):
                continue

            is_dir = stat.S_ISDIR(st.st_mode)
            is_file = stat.S_ISREG(st.st_mode)

            if is_dir:
                entry_dir_prefix = "/" if entry_str == "/" else entry_str.rstrip("/") + "/"
                if any(
                    p_str == entry_str or p_str.startswith(entry_dir_prefix)
                    for p_str in protected_strs
                ):
                    if depth < max_depth:
                        stack.append((entry_path, depth + 1))
                    continue

            if is_file:
                suffix_lower = entry_path.suffix.lower()
                if suffix_lower in INSTALLER_EXTENSIONS:
                    size_bytes = max(0, int(st.st_size))
                    discovered.append((entry_path, "file", size_bytes))
                elif suffix_lower in ALL_SCAN_EXTS and not entry.name.startswith("."):
                    w1_handoff_realpaths.add(os.path.realpath(str(entry_path)))
                continue

            if not is_dir:
                continue

            if name_lower.endswith(".pkg"):
                if measure_sizes:
                    size_bytes, dir_status = _measure_bounded_dir_size(
                        entry_path, sacred_fences=sacred_fences
                    )
                    if dir_status != "complete":
                        walk_status = "partial"
                else:
                    size_bytes = 0
                discovered.append((entry_path, "directory", size_bytes))
                continue

            if name_lower in _SKIP_DIR_NAMES or name_lower.endswith(OPAQUE_BUNDLE_SUFFIXES):
                continue

            if is_reproducible_w3_artifact(entry_path, "directory"):
                if measure_sizes:
                    size_bytes, dir_status = _measure_bounded_dir_size(
                        entry_path, sacred_fences=sacred_fences
                    )
                    if dir_status != "complete":
                        walk_status = "partial"
                else:
                    size_bytes = 0
                discovered.append((entry_path, "directory", size_bytes))
                # Stop recursing once a reproducible build/cache artifact directory is matched
                continue

            if depth < max_depth:
                stack.append((entry_path, depth + 1))

    if stack:
        if require_complete:
            raise ValueError("W3 discovery reached its entry limit")
        walk_status = "partial"

    return (discovered, w1_handoff_realpaths, walk_status)


def discover_nested_w3_artifacts(
    root: Path,
    *,
    sacred_fences: SacredFences,
    max_depth: int = 4,
    max_entries: int = 8000,
    measure_sizes: bool = True,
    require_complete: bool = False,
) -> tuple[list[tuple[Path, Literal["file", "directory"], int]], set[str]]:
    """Bounded depth-4 walker discovering nested build caches, installers, and W1 handoff files."""
    discovered, handoff, _status = discover_nested_w3_artifacts_with_status(
        root,
        sacred_fences=sacred_fences,
        max_depth=max_depth,
        max_entries=max_entries,
        measure_sizes=measure_sizes,
        require_complete=require_complete,
    )
    return (discovered, handoff)


def _parse_utc_iso(raw: str) -> datetime | None:
    text = raw.strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _is_under_canonical(path: Path, root: Path) -> bool:
    try:
        real_p = Path(os.path.realpath(str(path.expanduser())))
        real_r = Path(os.path.realpath(str(root.expanduser())))
        return real_p == real_r or real_p.is_relative_to(real_r)
    except (OSError, ValueError):
        return False


class MoleDiagnosticAdapter:
    """Module M5: Native read-only W3 Storage Engine reconciling bounded discovery, TTL expiry, quarantine state, and APFS metrics."""

    def __init__(
        self,
        *,
        platform: PlatformAdapter,
        db: Database,
        config: DahriConfig,
        debug_logger: DebugActivityLogger | None = None,
    ) -> None:
        self.platform = platform
        self.db = db
        self.config = config
        self.debug_logger = debug_logger
        self._async_lock = asyncio.Lock()

    def _emit_debug(
        self,
        *,
        level: Literal["DEBUG", "INFO", "WARNING", "ERROR"],
        event: str,
        message: str,
        duration_ms: float | None = None,
        fields: dict[str, Any] | None = None,
    ) -> None:
        if self.debug_logger is None:
            return
        with contextlib.suppress(Exception):
            self.debug_logger.emit(
                level=level,
                subsystem="w3",
                event=event,
                message=message,
                duration_ms=duration_ms,
                fields=fields,
            )

    def _worst_status(
        self,
        current: Literal["complete", "partial", "unavailable"],
        incoming: str,
    ) -> Literal["complete", "partial", "unavailable"]:
        order: dict[str, int] = {"complete": 0, "partial": 1, "unavailable": 2}
        norm = incoming if incoming in order else "partial"
        if order[norm] >= order[current]:
            return norm  # type: ignore[return-value]
        return current

    def _load_expired_ttl_candidates(
        self,
        *,
        w3_roots: Sequence[Path],
        now_utc: datetime,
    ) -> list[tuple[Path, Literal["file", "directory"], int]]:
        """Load verified TTL-expired captures from SQLite `files` across w3_diagnostic_roots and w1_managed_roots."""
        allowed_roots: list[Path] = [*w3_roots, *self.config.w1_managed_roots]
        if not allowed_roots:
            return []
        sample_root = self.config.sample_inbox_dir

        with self.db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT current_path, size_bytes, ttl_expires_at
                FROM files
                WHERE ttl_expires_at IS NOT NULL
                  AND is_stale = 0
                  AND is_purged = 0
                """
            ).fetchall()

        expired: list[tuple[Path, Literal["file", "directory"], int]] = []
        is_fake = isinstance(self.platform, InMemoryFakePlatformAdapter)
        for row in rows:
            expires_at = _parse_utc_iso(str(row["ttl_expires_at"]))
            if expires_at is None or expires_at > now_utc:
                continue
            cand_path = Path(str(row["current_path"])).expanduser()
            if _is_under_canonical(cand_path, sample_root):
                continue
            if not any(_is_under_canonical(cand_path, r) for r in allowed_roots):
                continue
            if is_fake and isinstance(self.platform, InMemoryFakePlatformAdapter):
                if str(cand_path) not in self.platform._entries and not cand_path.is_file():
                    continue
            elif not cand_path.is_file() or cand_path.is_symlink():
                continue
            size_bytes = max(0, int(row["size_bytes"]))
            expired.append((cand_path, "file", size_bytes))
        return expired

    def _measure_quarantine_staging(self) -> tuple[int, int]:
        """Return (staged_bytes, batch_count) for unpurged VERIFIED quarantine batches."""
        from dahri_core.ledger.wal_ledger import measure_quarantine_staging

        summary = measure_quarantine_staging(
            self.db,
            self.platform,
            self.config.quarantine_dir,
        )
        return (summary.staged_bytes, summary.batch_count)

    def _persist_snapshot(
        self,
        report: MoleScanReport,
        dry_run: MoleDryRunPreview | None,
    ) -> str:
        snapshot_id = f"xray-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
        with self.db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO storage_xray_snapshots (
                    snapshot_id, mole_version, scan_status, report_json, dry_run_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    "native",
                    report.scan_status,
                    report.model_dump_json(),
                    dry_run.model_dump_json() if dry_run is not None else None,
                ),
            )
        return snapshot_id

    def get_latest_snapshot(self) -> tuple[MoleScanReport, MoleDryRunPreview | None] | None:
        """Serve cached snapshot directly from SQLite with zero subprocess spawn."""
        with self.db.read_connection() as conn:
            row = conn.execute(
                """
                SELECT report_json, dry_run_json
                FROM storage_xray_snapshots
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """
            ).fetchone()
        if row is None:
            return None
        report = MoleScanReport.model_validate_json(str(row["report_json"]))
        dry_raw = row["dry_run_json"]
        dry_run = MoleDryRunPreview.model_validate_json(str(dry_raw)) if dry_raw else None
        return public_storage_snapshot(report, dry_run)

    def run_storage_xray(
        self,
        diagnostic_roots: Sequence[Path] | None = None,
        *,
        include_dry_run: bool = True,
        volume_path: Path = Path("/"),
        today: date | None = None,
        now_utc: datetime | None = None,
    ) -> tuple[MoleScanReport, MoleDryRunPreview | None]:
        """Run native bounded storage scan + TTL expiry, reconcile APFS & quarantine state, guard, and cache."""
        roots = [
            Path(r).expanduser()
            for r in (diagnostic_roots if diagnostic_roots is not None else self.config.w3_diagnostic_roots)
        ]
        private = agent_data_roots()
        roots = [root for root in roots if not in_agent_data(root, private)]
        effective_now = now_utc if now_utc is not None else datetime.now(UTC)
        warnings_ko: list[str] = []
        scan_status: Literal["complete", "partial", "unavailable"] = "complete"

        # Deduplicated map: realpath -> (path, entry_kind, logical_bytes, is_ttl_expired)
        deduped_raw: dict[str, tuple[Path, Literal["file", "directory"], int, bool]] = {}
        w1_handoff_realpaths: set[str] = set()

        def _register_raw(
            cand_path: Path,
            entry_kind: Literal["file", "directory"],
            logical_bytes: int,
            *,
            is_ttl_expired: bool = False,
        ) -> None:
            if overlaps_agent_data(cand_path, private) or is_protected_cache_path(cand_path):
                return
            key = os.path.realpath(str(cand_path.expanduser()))
            existing = deduped_raw.get(key)
            if existing is None:
                deduped_raw[key] = (cand_path, entry_kind, max(0, logical_bytes), is_ttl_expired)
                return
            ex_path, ex_kind, ex_bytes, ex_ttl = existing
            merged_kind: Literal["file", "directory"] = (
                "directory" if (ex_kind == "directory" or entry_kind == "directory") else "file"
            )
            deduped_raw[key] = (
                ex_path,
                merged_kind,
                max(ex_bytes, max(0, logical_bytes)),
                ex_ttl or is_ttl_expired,
            )

        # 1. Native bounded depth-4 path discovery (zero external binaries, defer directory sizing)
        for root in roots:
            t_root = time.perf_counter()
            nested_entries, root_handoff, root_status = discover_nested_w3_artifacts_with_status(
                root,
                sacred_fences=self.config.sacred_fences,
                max_depth=4,
                measure_sizes=False,
            )
            scan_status = self._worst_status(scan_status, root_status)
            if root_status != "complete":
                warnings_ko.append(
                    f"{root} 폴더가 일부만 측정되어 비울 수 있는 예상 용량은 제외했어요 ({root_status})."
                )
            for n_path, n_kind, n_bytes in nested_entries:
                _register_raw(n_path, n_kind, n_bytes)
            w1_handoff_realpaths.update(root_handoff)

            elapsed_ms = (time.perf_counter() - t_root) * 1000.0
            self._emit_debug(
                level="INFO",
                event="xray_root_scanned",
                message=f"W3 native root scanned: {root.name}",
                duration_ms=elapsed_ms,
                fields={
                    "root": str(root),
                    "scan_status": root_status,
                    "nested_discovered": len(nested_entries),
                    "w1_handoff_count": len(root_handoff),
                },
            )

        # 2. Merge SQLite expired TTL rows across w3_diagnostic_roots AND w1_managed_roots
        for ttl_path, ttl_kind, ttl_bytes in self._load_expired_ttl_candidates(
            w3_roots=roots,
            now_utc=effective_now,
        ):
            _register_raw(ttl_path, ttl_kind, ttl_bytes, is_ttl_expired=True)

        # 3. Batch Git checks via per-run GitGuardCache, classify, omit personal_protected, and prune children
        raw_items = list(deduped_raw.values())
        git_cache = GitGuardCache(now_epoch=effective_now.timestamp())
        git_cache.prefetch([cand_path for cand_path, _, _, _ in raw_items])

        pre_candidates: list[StorageCandidate] = []
        for cand_path, entry_kind, logical_bytes, is_ttl_expired in raw_items:
            classified = classify_and_guard_candidate(
                cand_path,
                entry_kind=entry_kind,
                logical_bytes=logical_bytes,
                private_footprint_bytes=None,
                deadlines=self.config.deadlines,
                sacred_fences=self.config.sacred_fences,
                today=today,
                is_ttl_expired=is_ttl_expired,
                git_cache=git_cache,
            )
            if classified.category == "personal_protected":
                if (
                    entry_kind == "file"
                    and cand_path.suffix.lower() in ALL_SCAN_EXTS
                    and not cand_path.name.startswith(".")
                ):
                    w1_handoff_realpaths.add(os.path.realpath(str(cand_path.expanduser())))
                continue

            if classified.excluded:
                self._emit_debug(
                    level="DEBUG",
                    event="artifact_guarded",
                    message=f"Guarded W3 artifact ({classified.category})",
                    fields={
                        "category": classified.category,
                        "entry_kind": classified.entry_kind,
                        "reason": classified.exclusion_reason or "",
                    },
                )
            pre_candidates.append(classified)

        actionable_dir_realpaths: list[Path] = [
            Path(os.path.realpath(c.path))
            for c in pre_candidates
            if c.entry_kind == "directory" and not c.excluded
        ]
        pruned_candidates: list[StorageCandidate] = []
        for cand in pre_candidates:
            real_c = Path(os.path.realpath(cand.path))
            if any(
                real_c != anc and real_c.is_relative_to(anc)
                for anc in actionable_dir_realpaths
            ):
                continue
            pruned_candidates.append(cand)

        # 4. Single batched native APFS + directory measurement pass for all pruned candidates
        candidate_paths = [Path(c.path) for c in pruned_candidates]
        apfs = self.platform.probe_storage_metrics(
            volume_path=volume_path,
            candidate_paths=candidate_paths,
        )

        from dahri_core.maintenance.handle_guard import ActiveHandleGuard
        from dahri_core.maintenance.purge_scanner import ProjectCacheChecks

        project_checks: ProjectCacheChecks | None = None
        candidates: list[StorageCandidate] = []
        tcc_warning_added = False
        for cand in pruned_candidates:
            real_cand_path = os.path.realpath(cand.path)
            alloc = apfs.allocated_sizes_by_path.get(cand.path)
            if alloc is None:
                alloc = apfs.allocated_sizes_by_path.get(real_cand_path)
            priv = apfs.private_sizes_by_path.get(cand.path)
            if priv is None:
                priv = apfs.private_sizes_by_path.get(real_cand_path)
            cand_status: str | None = apfs.scan_statuses_by_path.get(cand.path)
            if cand_status is None:
                cand_status = apfs.scan_statuses_by_path.get(real_cand_path)

            logical_bytes = cand.logical_bytes
            if alloc is not None:
                logical_bytes = max(0, int(alloc))
            elif cand.entry_kind == "directory" and cand_status is None:
                measured_bytes, dir_status = _measure_bounded_dir_size(
                    Path(cand.path),
                    sacred_fences=self.config.sacred_fences,
                    max_entries=300_000,
                    timeout_s=8.0,
                    platform=self.platform,
                )
                logical_bytes = measured_bytes
                cand_status = dir_status

            updates: dict[str, Any] = {
                "logical_bytes": logical_bytes,
                "private_footprint_bytes": priv,
                "display_label_ko": resolve_xcode_entry_label(Path(cand.path)),
            }
            if cand_status == "unavailable":
                # Unreadable TCC child inside a readable root downgrades the report to partial
                # rather than marking the entire root scan unavailable.
                scan_status = self._worst_status(scan_status, "partial")
                if not cand.excluded:
                    updates["excluded"] = True
                    updates["exclusion_reason"] = (
                        "macOS 접근 권한(TCC)으로 보호되어 확인할 수 없는 폴더"
                    )
                if not tcc_warning_added:
                    warnings_ko.append(
                        "macOS 접근 권한(TCC)으로 보호된 일부 폴더는 확인할 수 없어 비울 수 있는 예상 용량은 제외했어요."
                    )
                    tcc_warning_added = True
            elif cand_status is not None:
                scan_status = self._worst_status(scan_status, cand_status)
                if cand_status != "complete":
                    warnings_ko.append(
                        f"{cand.path} 항목이 일부만 측정되어 비울 수 있는 예상 용량은 제외했어요 ({cand_status})."
                    )

            if cand.category == "build_artifact" and not cand.excluded:
                if cand_status != "complete":
                    updates["excluded"] = True
                    updates.setdefault("exclusion_reason", "폴더 크기를 끝까지 확인하지 못했어요.")
                else:
                    if project_checks is None:
                        project_checks = ProjectCacheChecks(
                            self.config, effective_now.timestamp(), ActiveHandleGuard(), git_cache=git_cache,
                        )
                    decision = project_checks.check(Path(cand.path))
                    if decision.reason:
                        updates.update(excluded=True, exclusion_reason=decision.reason)
                    if decision.incomplete:
                        scan_status = self._worst_status(scan_status, "partial")
            candidates.append(cand.model_copy(update=updates))

        # 5. Reclaimable estimate is strictly None when partial or unavailable
        actionable_candidates = [c for c in candidates if not c.excluded]
        reclaimable_estimate: int | None
        if scan_status != "complete":
            reclaimable_estimate = None
        else:
            reclaimable_estimate = sum(
                (c.private_footprint_bytes if c.private_footprint_bytes is not None else c.logical_bytes)
                for c in actionable_candidates
            )

        expired_ephemeral_count = sum(
            1 for c in candidates if c.category == "ephemeral_expired" and not c.excluded
        )
        quarantine_staged_bytes, quarantine_staged_batch_count = self._measure_quarantine_staging()

        dry_run_preview: MoleDryRunPreview | None = None
        if include_dry_run:
            dry_run_preview = MoleDryRunPreview(
                advisory_only=True,
                item_count=len(actionable_candidates),
                estimated_bytes=sum(
                    (c.private_footprint_bytes if c.private_footprint_bytes is not None else c.logical_bytes)
                    for c in actionable_candidates
                ),
                paths=[c.path for c in actionable_candidates],
            )

        from dahri_core.maintenance.status_service import compute_oldest_snapshot_age_hours

        oldest_snap_age = (
            apfs.oldest_snapshot_age_hours
            if apfs.oldest_snapshot_age_hours is not None
            else compute_oldest_snapshot_age_hours(apfs.local_snapshot_names, now=effective_now)
        )

        report = MoleScanReport(
            mole_version=None,
            diagnostic_roots=[str(r) for r in roots],
            scan_status=scan_status,
            isolated_temp_home_used=True,
            trash_whitelist_enforced=True,
            literal_free_bytes=apfs.literal_free_bytes,
            important_usage_available_bytes=apfs.important_usage_available_bytes,
            local_snapshot_names=apfs.local_snapshot_names,
            oldest_snapshot_age_hours=oldest_snap_age,
            measured_at=effective_now,
            reclaimable_estimate_bytes=reclaimable_estimate,
            candidates=candidates,
            project_cache_checked=True,
            warnings_ko=warnings_ko,
            w1_handoff_file_count=len(w1_handoff_realpaths),
            expired_ephemeral_count=expired_ephemeral_count,
            configured_roots=[str(r) for r in self.config.w3_diagnostic_roots],
            quarantine_staged_bytes=quarantine_staged_bytes,
            quarantine_staged_batch_count=quarantine_staged_batch_count,
        )

        report, dry_run_preview = public_storage_snapshot(report, dry_run_preview)
        self._persist_snapshot(report, dry_run_preview)
        return (report, dry_run_preview)

    async def arun_storage_xray(
        self,
        diagnostic_roots: Sequence[Path] | None = None,
        *,
        include_dry_run: bool = True,
        volume_path: Path = Path("/"),
        today: date | None = None,
        now_utc: datetime | None = None,
    ) -> tuple[MoleScanReport, MoleDryRunPreview | None]:
        """Async serialized wrapper for FastAPI / MCP callers."""
        async with self._async_lock:
            return await asyncio.to_thread(
                self.run_storage_xray,
                diagnostic_roots,
                include_dry_run=include_dry_run,
                volume_path=volume_path,
                today=today,
                now_utc=now_utc,
            )


__all__ = [
    "MoleDiagnosticAdapter",
    "discover_nested_w3_artifacts",
    "discover_nested_w3_artifacts_with_status",
    "public_storage_snapshot",
]
