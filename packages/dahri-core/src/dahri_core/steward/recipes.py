"""정리 명령 (cleanup recipes): confirm-first static recipe executor (Master Plan §1.4 D, ADR-0011 §2.4).

`RecipeExecutor` implements the Wave 0 `RecipeExecutorPort`:

- `preview()` resolves the static read-only preview command through
  `PolicyBroker.validate_recipe_preview()` (same Wave 0 `resolve_verified_binary` /
  `build_clean_cli_env` / `resolve_local_docker_host` helpers as `run()`), estimates reclaimable
  bytes, and mints a single-use `RecipeNonceStore` nonce bound to `(recipe_id, preview_hash,
  paths_digest, preview_anchors)`.
- `run()` serializes per `recipe_id` (`409 E_STEWARD_BUSY`), lets `PolicyBroker.validate_recipe_run()`
  consume the nonce LAST, then executes the vendor CLI outside Seatbelt via `CommandRunner`
  (60s, 1 MiB cap, redacted tail) or commits `path_quarantine` through the WAL ledger as a
  single-step L3 batch that stays 1-click undoable.

All blocking work (`CommandRunner`, `os.scandir`, ledger/SQLite) runs inside `asyncio.to_thread`.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import chain
from pathlib import Path
from typing import Any, TypeVar, cast

from dahri_core.errors import (
    SUBCODE_RECIPE_ANCHOR_DRIFT,
    SUBCODE_RECIPE_UNAVAILABLE,
    SUBCODE_STEWARD_BUSY,
    BatchAlreadyCommittingError,
    DahriError,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.purge_scanner import ProjectCacheChecks
from dahri_core.policy.broker import (
    SCOPED_BUILDER_RECIPES,
    STEWARD_RECIPE_SPECS,
    PolicyBroker,
    recipe_scope_digest,
)
from dahri_core.ports.platform import PlatformAdapter
from dahri_core.schemas import (
    ApprovalProof,
    CleanupRecipeId,
    CleanupRecipePreview,
    CleanupRecipePreviewRequest,
    CleanupRecipeRunRequest,
    CleanupRunRecord,
    CleanupRunStatus,
    FileAnchorStat,
    RecipePreviewPathItem,
)
from dahri_core.steward.contracts import (
    CacheRemainder,
    Clock,
    CmdResult,
    CommandRunner,
    RawSample,
    RecipeNonceStore,
    StewardStore,
    SystemClock,
    ValidatedRecipeCommand,
    compute_paths_digest,
    new_cleanup_run_id,
    redact_command_output,
    to_utc_iso,
)
from dahri_core.steward.copy_ko import render_cleanup_completed_copy, render_recipe_preview_copy
from dahri_core.steward.personal_caches import check_scoped_cache_ids, read_buildkit_records
from dahri_core.steward.probes import (
    DOCKER_RECLAIM_RECEIPT,
    SIMCTL_RECLAIM_RECEIPT,
    parse_docker_human_size,
    parse_docker_total_reclaimed,
    parse_nix_freed_bytes,
)
from dahri_core.steward.routines import record_routine_run
from dahri_core.steward.subjects import build_watch_subjects
from dahri_core.storage.exclusions import BUILD_DIR_NAMES, STEWARD_QUARANTINE_CACHE_ROOTS
from dahri_core.storage.quarantine_plan import build_quarantine_plan

_log = logging.getLogger(__name__)
_T = TypeVar("_T")

MAX_OUTPUT_BYTES = 1_048_576
OUTPUT_TAIL_CHARS = 2000

# Subject re-sampled before/after each vendor recipe for honest `reclaimed_bytes`.
RECIPE_SUBJECTS: Mapping[str, str] = {
    "docker_builder_prune": "app:docker",
    "docker_image_prune_dangling": "app:docker",
    "brew_cleanup": "path:brew_cache",
    "simctl_delete_unavailable": "path:core_simulator",
    "pnpm_store_prune": "path:pnpm_store",
    "uv_cache_prune": "path:uv_cache",
}

_UNAVAILABLE_NOT_INSTALLED_KO = "이 Mac에서 필요한 도구를 찾지 못해 지금은 정리할 수 없어요."
_UNAVAILABLE_PREVIEW_FAILED_KO = {
    "docker": "Docker가 실행 중이 아니라서 미리 볼 수 없어요. Docker Desktop을 켠 뒤 다시 시도해 주세요.",
    "brew": "Homebrew 정리 항목을 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요.",
    "xcrun": "Xcode 시뮬레이터 목록을 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요.",
    "pnpm": "pnpm 스토어 경로를 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요.",
    "uv": "uv 캐시 크기를 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요.",
    "nix-collect-garbage": "Nix 스토어 정리 대상을 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요.",
}
_UNAVAILABLE_NO_ELIGIBLE_KO = "선택한 항목 중 복원 대기함으로 옮길 수 있는 항목이 없어요."
_UNAVAILABLE_NO_CANDIDATES_KO = "최근 측정 결과에 정리할 항목이 없어요. 먼저 다시 측정해 주세요."
_RUN_FAILED_SUMMARY_KO = "정리를 끝내지 못했어요. 정리 기록에서 자세한 내용을 확인해 주세요."
_PATH_NOT_FOUND_KO = "항목을 찾을 수 없어요."
_PATH_DENIED_FALLBACK_KO = "안전 규칙 때문에 옮길 수 없는 항목이에요."

# --- Pure parsers ---

_BREW_FREE_RE = re.compile(r"free approximately\s+([0-9.]+\s*[A-Za-z]+)")
_SIZE_TOKEN_RE = re.compile(r"\b([0-9]+(?:\.[0-9]+)?\s*(?:[TGMK]i?B|B))\b", re.IGNORECASE)
_SIMCTL_UUID_RE = re.compile(
    r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
)
_SIMCTL_PLATFORM_LABELS: Mapping[str, str] = {
    "com.apple.platform.iphonesimulator": "iOS",
    "com.apple.platform.appletvsimulator": "tvOS",
    "com.apple.platform.watchsimulator": "watchOS",
    "com.apple.platform.xrsimulator": "visionOS",
}


def _simctl_platform_label(platform_identifier: str) -> str:
    if platform_identifier in _SIMCTL_PLATFORM_LABELS:
        return _SIMCTL_PLATFORM_LABELS[platform_identifier]
    lower = platform_identifier.lower()
    if "iphone" in lower or "ios" in lower:
        return "iOS"
    if "tv" in lower:
        return "tvOS"
    if "watch" in lower:
        return "watchOS"
    if "xr" in lower or "vision" in lower:
        return "visionOS"
    if "." in platform_identifier:
        return platform_identifier.rsplit(".", 1)[-1]
    return platform_identifier or "Simulator"


def _parse_simctl_runtime_sizes(stdout: str) -> dict[str, int] | None:
    """Parse raw `xcrun simctl runtime list -j` JSON into `{UPPER_UUID: sizeBytes}`."""
    try:
        data = json.loads(stdout or "{}")
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    sizes: dict[str, int] = {}
    for key, raw_entry in data.items():
        if not isinstance(key, str) or _SIMCTL_UUID_RE.fullmatch(key) is None:
            continue
        if not isinstance(raw_entry, dict):
            continue
        raw_size = raw_entry.get("sizeBytes")
        size_bytes = (
            int(raw_size)
            if isinstance(raw_size, int) and not isinstance(raw_size, bool) and raw_size >= 0
            else 0
        )
        sizes[key.upper()] = size_bytes
    return sizes


def parse_simctl_runtimes(stdout: str) -> list[RecipePreviewPathItem]:
    """Parse `xcrun simctl runtime list -j` into eligible (`deletable=True`, not `Booted`) items."""
    try:
        data = json.loads(stdout or "{}")
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    items: list[RecipePreviewPathItem] = []
    for key, raw_entry in data.items():
        if not isinstance(key, str) or _SIMCTL_UUID_RE.fullmatch(key) is None:
            continue
        if not isinstance(raw_entry, dict):
            continue
        ident = raw_entry.get("identifier")
        if (
            isinstance(ident, str)
            and _SIMCTL_UUID_RE.fullmatch(ident) is not None
            and ident.upper() != key.upper()
        ):
            continue
        if raw_entry.get("deletable") is not True:
            continue
        state = str(raw_entry.get("state") or "").strip()
        if state == "Booted":
            continue
        raw_size = raw_entry.get("sizeBytes")
        size_bytes = (
            int(raw_size)
            if isinstance(raw_size, int) and not isinstance(raw_size, bool) and raw_size >= 0
            else 0
        )
        platform_label = _simctl_platform_label(str(raw_entry.get("platformIdentifier") or ""))
        version = str(raw_entry.get("version") or "").strip()
        build = str(raw_entry.get("build") or "").strip()
        subtitle = " ".join(part for part in (platform_label, version) if part)
        if build:
            subtitle = f"{subtitle} ({build})" if subtitle else build
        last_used_raw = raw_entry.get("lastUsedAt")
        last_used_at = (
            str(last_used_raw).strip()
            if isinstance(last_used_raw, str) and last_used_raw.strip()
            else None
        )
        items.append(
            RecipePreviewPathItem(
                path=key.upper(),
                bytes=size_bytes,
                eligible=True,
                subtitle_ko=subtitle or None,
                badge_ko=state or "삭제 가능",
                last_used_at=last_used_at,
            )
        )
    items.sort(key=lambda item: (-item.bytes, item.path))
    return items


def parse_human_size(raw: str) -> int | None:
    try:
        return parse_docker_human_size(raw)
    except (ValueError, OverflowError):
        return None


def estimate_preview_bytes(recipe_id: str, stdout: str) -> int | None:
    """Estimate reclaimable bytes from a successful static preview command's stdout."""
    if recipe_id == "docker_builder_prune":
        for line in stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and str(row.get("Type", "")).lower() == "build cache":
                return parse_human_size(str(row["Reclaimable"])) if "Reclaimable" in row else None
        return None
    if recipe_id == "docker_image_prune_dangling":
        total = 0
        for line in stdout.splitlines():
            if not line.strip():
                continue
            size = parse_human_size(line)
            if size is None:
                return None
            total += size
        return total
    if recipe_id == "brew_cleanup":
        m = _BREW_FREE_RE.search(stdout)
        return parse_human_size(m.group(1)) if m else (None if "Would remove" in stdout else 0)
    if recipe_id == "simctl_delete_unavailable":
        try:
            data = json.loads(stdout or "{}")
        except ValueError:
            return None
        devices = data.get("devices", {}) if isinstance(data, dict) else {}
        total = 0
        count = 0
        for entries in devices.values() if isinstance(devices, dict) else ():
            for dev in entries if isinstance(entries, list) else ():
                if not isinstance(dev, dict):
                    continue
                count += 1
                size = dev.get("dataPathSize")
                if not isinstance(size, int):
                    return None
                total += size
        return total if count else 0
    if recipe_id == "uv_cache_prune":
        for line in reversed(stdout.splitlines()):
            cleaned = line.strip()
            if not cleaned:
                continue
            if cleaned.isdigit():
                return int(cleaned)
            m = _SIZE_TOKEN_RE.search(cleaned)
            if m:
                size = parse_human_size(m.group(1))
                if size is not None:
                    return size
        return None
    if recipe_id == "pnpm_store_prune":
        m = _SIZE_TOKEN_RE.search(stdout)
        if m:
            return parse_human_size(m.group(1))
        lower = stdout.lower()
        if "0 files" in lower or "already clean" in lower or "nothing to remove" in lower:
            return 0
        return None
    if recipe_id == "nix_collect_garbage":
        freed = parse_nix_freed_bytes(stdout)
        if freed is not None:
            return freed
        if "/nix/store/" in stdout:
            return None
        return 0
    return None


def compute_reclaimed_bytes(
    recipe_id: str,
    *,
    before: RawSample | None,
    after: RawSample | None,
    output: str = "",
) -> int | None:
    """Honest reclaimed bytes: 0 for quarantine; Docker/Nix authoritative output; else complete->complete delta."""
    if recipe_id == "path_quarantine":
        return 0
    if recipe_id.startswith("docker_"):
        parsed = parse_docker_total_reclaimed(output, builder=recipe_id.startswith("docker_builder_prune"))
        if parsed is not None:
            return parsed
    if recipe_id == "nix_collect_garbage":
        freed = parse_nix_freed_bytes(output)
        if freed is not None:
            return freed
    if (
        before is not None
        and after is not None
        and before.status == "complete"
        and after.status == "complete"
        and before.bytes is not None
        and after.bytes is not None
    ):
        return max(0, before.bytes - after.bytes)
    return None


def _complete_bytes(sample: RawSample | None) -> int | None:
    if sample is None or sample.status != "complete":
        return None
    return sample.bytes


def bounded_tree_bytes(
    path: str,
    *,
    max_entries: int = 200_000,
    deadline_s: float = 3.0,
    tree_hashes: dict[str, str] | None = None,
) -> int | None:
    """Return logical bytes only for a complete, non-following walk."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return None
    if not stat.S_ISDIR(st.st_mode):
        return int(st.st_size)
    total = 0
    entries = 0
    inodes: set[tuple[int, int]] = set()
    deadline = time.monotonic() + deadline_s
    digest = hashlib.sha256() if tree_hashes is not None else None
    if digest is not None:
        digest.update(str((st.st_dev, st.st_ino, st.st_mode, st.st_ctime_ns)).encode())

    def fail_walk(exc: OSError) -> None:
        raise exc

    try:
        for parent, dirs, files, dir_fd in os.fwalk(path, follow_symlinks=False, onerror=fail_walk):
            entries += len(dirs) + len(files)
            if entries > max_entries or time.monotonic() >= deadline:
                return None
            if digest is not None:
                # A nested addition need not touch the selected root's inode or mtime.
                # Bind names and metadata during this walk without reading file contents.
                dirs.sort()
                files.sort()
                digest.update(os.fsencode(parent) + b"\0")
            # fwalk lists directory symlinks in dirs, but never visits them.
            # Bind their own metadata as well as every other directory entry.
            for name in chain(dirs, files) if digest is not None else files:
                if time.monotonic() >= deadline:
                    return None
                item = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                key = (item.st_dev, item.st_ino)
                if digest is not None:
                    digest.update(os.fsencode(name) + b"\0")
                    digest.update(str((key, item.st_mode, item.st_size, item.st_mtime_ns, item.st_ctime_ns)).encode())
                if stat.S_ISREG(item.st_mode) and key not in inodes:
                    total += item.st_size
                    inodes.add(key)
    except OSError:
        return None
    if time.monotonic() >= deadline:
        return None
    if tree_hashes is not None and digest is not None:
        tree_hashes[path] = digest.hexdigest()
    return total


def compute_preview_hash(
    recipe_id: str,
    *,
    command: Sequence[str],
    paths: Sequence[str],
    anchors: Sequence[FileAnchorStat],
    estimated_reclaim_bytes: int | None,
    tree_hashes: Mapping[str, str] | None = None,
) -> str:
    """Deterministic SHA-256 over everything the user confirms in the preview dialog."""
    doc: dict[str, object] = {
        "recipe_id": recipe_id,
        "command": list(command),
        "paths": sorted(paths),
        "anchors": sorted(
            [
                a.path,
                a.volume_uuid,
                a.inode,
                a.size_bytes,
                a.mtime_ns,
                a.sha256_head64k,
            ]
            for a in anchors
        ),
        "estimated_reclaim_bytes": estimated_reclaim_bytes,
    }
    if tree_hashes:
        doc["tree_hashes"] = tree_hashes
    raw = json.dumps(doc, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _is_disk_full(exc: BaseException) -> bool:
    if not isinstance(exc, sqlite3.Error):
        return False
    code = getattr(exc, "sqlite_errorcode", None)
    return code == sqlite3.SQLITE_FULL or "disk is full" in str(exc).lower()


@dataclass(frozen=True)
class _RunOutcome:
    status: CleanupRunStatus
    exit_code: int | None
    bytes_before: int | None
    bytes_after: int | None
    reclaimed_bytes: int | None
    output_tail: str
    batch_id: str | None = None
    summary_ko: str | None = None


class RecipeExecutor:
    """Async confirm-first recipe executor implementing `RecipeExecutorPort`."""

    def __init__(
        self,
        *,
        store: StewardStore,
        policy: PolicyBroker,
        ledger: TransactionalLedger,
        platform: PlatformAdapter,
        runner: CommandRunner,
        clock: Clock | None = None,
        nonce_store: RecipeNonceStore | None = None,
        sample_subject: Callable[[str], RawSample | None] | None = None,
    ) -> None:
        self._store = store
        self._policy = policy
        self._ledger = ledger
        self._platform = platform
        self._runner = runner
        self._clock: Clock = clock if clock is not None else SystemClock()
        self.nonce_store = (
            nonce_store if nonce_store is not None else RecipeNonceStore(clock=self._clock)
        )
        self._sample_subject = sample_subject
        self._locks: dict[str, asyncio.Lock] = {}
        self.degraded_disk_full = False

    # --- helpers ---

    def _safe_store(self, fn: Callable[..., _T], *args: Any, **kwargs: Any) -> _T | None:
        """Run a bookkeeping store write, tolerating `SQLITE_FULL` (cleanup is most needed then)."""
        try:
            return fn(*args, **kwargs)
        except sqlite3.Error as exc:
            if not _is_disk_full(exc):
                raise
            self.degraded_disk_full = True
            _log.warning("steward recipe bookkeeping skipped (SQLITE_FULL): %s", exc)
            return None

    def _lock_for(self, recipe_id: str) -> asyncio.Lock:
        if recipe_id in SCOPED_BUILDER_RECIPES:
            recipe_id = "docker_builder_prune"
        lock = self._locks.get(recipe_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[recipe_id] = lock
        return lock

    async def _measure(self, subject_id: str) -> RawSample | None:
        if self._sample_subject is None:
            return None
        try:
            return await asyncio.to_thread(self._sample_subject, subject_id)
        except Exception as exc:
            _log.warning("steward recipe re-sample failed for %s: %s", subject_id, exc)
            return None

    def _now_iso(self) -> str:
        return to_utc_iso(self._clock.now())

    # --- preview ---

    async def preview(
        self,
        recipe_id: str,
        req: CleanupRecipePreviewRequest,
    ) -> CleanupRecipePreview:
        if recipe_id == "path_quarantine":
            return await self._preview_path_quarantine(req)
        validated = await self._validate_preview(recipe_id, paths=req.paths, cache_ids=req.cache_ids)
        if isinstance(validated, CleanupRecipePreview):
            return validated
        return await self._preview_vendor(validated, cache_ids=req.cache_ids)

    async def _validate_preview(
        self, recipe_id: str, *, paths: Sequence[str], cache_ids: Sequence[str] = ()
    ) -> ValidatedRecipeCommand | CleanupRecipePreview:
        try:
            return await asyncio.to_thread(
                self._policy.validate_recipe_preview, recipe_id, paths=list(paths), cache_ids=cache_ids
            )
        except ValidationDahriError as exc:
            if exc.details.get("subcode") != SUBCODE_RECIPE_UNAVAILABLE:
                raise
            rid = cast(CleanupRecipeId, recipe_id)
            return self._unavailable_preview(rid, _UNAVAILABLE_NOT_INSTALLED_KO)

    def _unavailable_preview(
        self,
        recipe_id: CleanupRecipeId,
        reason_ko: str,
        *,
        command: Sequence[str] = (),
        items: Sequence[RecipePreviewPathItem] = (),
    ) -> CleanupRecipePreview:
        reversible = recipe_id == "path_quarantine"
        label, note, summary = render_recipe_preview_copy(
            recipe_id, estimated_reclaim_bytes=None, reversible=reversible
        )
        return CleanupRecipePreview(
            recipe_id=recipe_id,
            label_ko=label,
            reversible=reversible,
            reversibility_note_ko=note,
            estimated_reclaim_bytes=None,
            preview_summary_ko=summary,
            command_preview=list(command),
            preview_hash=compute_preview_hash(
                recipe_id, command=command, paths=(), anchors=(), estimated_reclaim_bytes=None
            ),
            nonce="",
            nonce_expires_at=self._now_iso(),
            available=False,
            unavailable_reason_ko=reason_ko,
            paths=[],
            preview_items=list(items),
        )

    @staticmethod
    def _run_command_for_preview(validated: ValidatedRecipeCommand) -> tuple[str, ...]:
        if validated.recipe_id == "simctl_runtime_delete":
            return validated.bound_run_argv
        if validated.bound_run_argv:
            return validated.bound_run_argv
        spec = STEWARD_RECIPE_SPECS[validated.recipe_id]
        # The broker adds the same validated selectors to both static argv prefixes.
        return (validated.resolved_argv[0], *spec.run_args,
                *validated.resolved_argv[1 + len(spec.preview_args):])

    def _scoped_cache_bytes(self, validated: ValidatedRecipeCommand, ids: Sequence[str]) -> int | None:
        days = self._policy.config.steward.inactive_cache_days
        try:
            records = read_buildkit_records(self._runner, validated.env)
            now = self._clock.now()
            require_age = validated.recipe_id == "docker_builder_prune_stale"
            eligible = {r.id: r.size for r in records if not require_age or r.is_stale(now, days)}
            if not ids or not set(ids).issubset(eligible):
                return None
            if not check_scoped_cache_ids(self._runner, validated.resolved_argv, validated.env, ids):
                return None
        except (OSError, ValueError, DahriError):
            return None
        return sum(eligible[i] for i in ids)

    async def _preview_vendor(self, validated: ValidatedRecipeCommand, *,
                              cache_ids: Sequence[str] = ()) -> CleanupRecipePreview:
        spec = STEWARD_RECIPE_SPECS[validated.recipe_id]
        assert spec.binary is not None
        command = self._run_command_for_preview(validated)
        preview_items: list[RecipePreviewPathItem] = []
        preview_paths: list[str] = []
        mint_even_if_zero = False
        if validated.recipe_id in SCOPED_BUILDER_RECIPES:
            estimated = await asyncio.to_thread(self._scoped_cache_bytes, validated, cache_ids)
            if estimated is None:
                return self._unavailable_preview(
                    validated.recipe_id, "선택한 캐시의 사용 기록이나 정리 범위를 확인할 수 없어요.", command=command
                )
        else:
            try:
                result = await asyncio.to_thread(
                    self._runner.run,
                    validated.resolved_argv,
                    env=validated.env,
                    timeout_s=validated.timeout_s,
                    max_output_bytes=MAX_OUTPUT_BYTES,
                )
            except OSError:
                return self._unavailable_preview(
                    validated.recipe_id, _UNAVAILABLE_NOT_INSTALLED_KO, command=command
                )
            if result.returncode != 0 or result.timed_out:
                return self._unavailable_preview(
                    validated.recipe_id,
                    _UNAVAILABLE_PREVIEW_FAILED_KO.get(spec.binary, _UNAVAILABLE_NOT_INSTALLED_KO),
                    command=command,
                )
            if validated.recipe_id == "simctl_runtime_delete":
                if _parse_simctl_runtime_sizes(result.stdout) is None:
                    return self._unavailable_preview(
                        validated.recipe_id,
                        _UNAVAILABLE_PREVIEW_FAILED_KO["xcrun"],
                        command=command,
                    )
                preview_items = parse_simctl_runtimes(result.stdout)
                by_id = {item.path: item for item in preview_items}
                if cache_ids:
                    selected = sorted({cid.upper() for cid in cache_ids})
                    if any(cid not in by_id for cid in selected):
                        return self._unavailable_preview(
                            validated.recipe_id,
                            "선택한 시뮬레이터 런타임을 찾을 수 없거나 실행 중이라 삭제할 수 없어요.",
                            command=command,
                            items=preview_items,
                        )
                    estimated = sum(by_id[cid].bytes for cid in selected)
                    preview_paths = selected
                    mint_even_if_zero = True
                else:
                    estimated = sum(item.bytes for item in preview_items)
            else:
                estimated = estimate_preview_bytes(
                    validated.recipe_id,
                    result.stdout
                    + (
                        "\n" + result.stderr
                        if validated.recipe_id in ("brew_cleanup", "nix_collect_garbage")
                        else ""
                    ),
                )
        preview_hash = compute_preview_hash(
            validated.recipe_id,
            command=command,
            paths=(),
            anchors=(),
            estimated_reclaim_bytes=estimated,
        )
        nonce, expires_at = "", self._clock.now()
        should_mint = (
            mint_even_if_zero
            if validated.recipe_id == "simctl_runtime_delete"
            else estimated != 0
        )
        if should_mint:
            nonce, expires_at = self.nonce_store.mint(
                recipe_id=validated.recipe_id,
                preview_hash=preview_hash,
                paths_digest=recipe_scope_digest(command, validated.env),
            )
        label, note, summary = render_recipe_preview_copy(
            validated.recipe_id, estimated_reclaim_bytes=estimated, reversible=False
        )
        return CleanupRecipePreview(
            recipe_id=validated.recipe_id,
            label_ko=label,
            reversible=False,
            reversibility_note_ko=note,
            estimated_reclaim_bytes=estimated,
            preview_summary_ko=summary,
            command_preview=list(command),
            preview_hash=preview_hash,
            nonce=nonce,
            nonce_expires_at=to_utc_iso(expires_at),
            available=True,
            paths=preview_paths,
            preview_items=preview_items,
        )

    def _subject_candidates(self, subject_id: str) -> dict[str, int]:
        sample = self._store.latest_samples().get(subject_id)
        if sample is None:
            return {}
        return {child.path: int(child.bytes) for child in sample.detail.top_children if child.path}

    def _evaluate_quarantine_candidate(
        self, path: str, known_bytes: int | None, tree_hashes: dict[str, str] | None,
    ) -> tuple[RecipePreviewPathItem, FileAnchorStat | None]:
        try:
            self._policy.check_recipe_path_scope([path])
        except PolicyDeniedError:
            return RecipePreviewPathItem(
                path=path, bytes=0, eligible=False, reason_ko=_PATH_DENIED_FALLBACK_KO
            ), None
        try:
            anchor = self._platform.stat_identity(Path(path))
        except (DahriError, OSError):
            return RecipePreviewPathItem(
                path=path,
                bytes=max(0, known_bytes or 0),
                eligible=False,
                reason_ko=_PATH_NOT_FOUND_KO,
            ), None
        if anchor.path != path:
            # Bind the anchor to the canonical request path so run-time lookups stay exact.
            anchor = anchor.model_copy(update={"path": path})
        built = build_quarantine_plan(
            [path],
            platform=self._platform,
            policy=self._policy,
            extra_allowed_quarantine_roots=STEWARD_QUARANTINE_CACHE_ROOTS,
            preview_anchors=[anchor],
            reason_note="따리 정리 명령: 복원 대기함으로 옮기기",
        )
        if built.verdict.decision == "DENY":
            reason = next(
                (pc.detail_ko for pc in built.verdict.prechecks if not pc.passed),
                _PATH_DENIED_FALLBACK_KO,
            )
            return RecipePreviewPathItem(
                path=path, bytes=max(0, known_bytes or 0), eligible=False, reason_ko=reason
            ), None
        size = known_bytes
        if size is None:
            size = bounded_tree_bytes(path, tree_hashes=tree_hashes)
        if size is None and (tree_hashes is not None or anchor.sha256_head64k is None):
            return RecipePreviewPathItem(
                path=path, bytes=0, eligible=False, reason_ko="폴더 크기를 끝까지 확인하지 못했어요."
            ), None
        if size is None:
            size = anchor.size_bytes
        return RecipePreviewPathItem(path=path, bytes=max(0, size), eligible=True), anchor

    def _resolve_quarantine_preview(
        self, req: CleanupRecipePreviewRequest, tree_hashes: dict[str, str] | None,
    ) -> tuple[list[RecipePreviewPathItem], list[str], list[FileAnchorStat], bool]:
        known = self._subject_candidates(req.subject_id) if req.subject_id else {}
        raw_paths = list(req.paths)
        if not raw_paths and req.subject_id:
            raw_paths = list(known.keys())
            if not raw_paths:
                return [], [], [], False
        validated = self._policy.validate_recipe_preview("path_quarantine", paths=raw_paths)
        known_canonical = {os.path.normpath(str(Path(k).expanduser())): v for k, v in known.items()}
        items: list[RecipePreviewPathItem] = []
        eligible: list[str] = []
        anchors: list[FileAnchorStat] = []
        for path in validated.canonical_paths:
            item, anchor = self._evaluate_quarantine_candidate(path, known_canonical.get(path), tree_hashes)
            items.append(item)
            if anchor is not None:
                eligible.append(path)
                anchors.append(anchor)
        return items, eligible, anchors, True

    async def _preview_path_quarantine(
        self, req: CleanupRecipePreviewRequest
    ) -> CleanupRecipePreview:
        tree_hashes: dict[str, str] | None = {} if req.item_keys else None
        items, eligible, anchors, had_candidates = await asyncio.to_thread(
            self._resolve_quarantine_preview, req, tree_hashes
        )
        if not had_candidates:
            return self._unavailable_preview("path_quarantine", _UNAVAILABLE_NO_CANDIDATES_KO)
        if not eligible:
            return self._unavailable_preview(
                "path_quarantine", _UNAVAILABLE_NO_ELIGIBLE_KO, items=items
            )
        preview_hash = compute_preview_hash(
            "path_quarantine",
            command=(),
            paths=eligible,
            anchors=anchors,
            estimated_reclaim_bytes=None,
            tree_hashes=tree_hashes,
        )
        nonce, expires_at = self.nonce_store.mint(
            recipe_id="path_quarantine",
            preview_hash=preview_hash,
            paths_digest=compute_paths_digest(eligible),
            preview_anchors=anchors,
        )
        label, note, summary = render_recipe_preview_copy(
            "path_quarantine", estimated_reclaim_bytes=None, reversible=True
        )
        return CleanupRecipePreview(
            recipe_id="path_quarantine",
            label_ko=label,
            reversible=True,
            reversibility_note_ko=note,
            estimated_reclaim_bytes=None,
            preview_summary_ko=summary,
            command_preview=[],
            preview_hash=preview_hash,
            nonce=nonce,
            nonce_expires_at=to_utc_iso(expires_at),
            available=True,
            paths=eligible,
            preview_items=items,
            path_proofs={
                anchor.path: compute_preview_hash(
                    "path_quarantine", command=(), paths=[anchor.path], anchors=[anchor],
                    estimated_reclaim_bytes=None, tree_hashes={anchor.path: tree_hashes[anchor.path]},
                )
                for anchor in anchors
                if tree_hashes and tree_hashes.get(anchor.path)
            },
        )

    # --- run ---

    async def run(
        self,
        recipe_id: str,
        req: CleanupRecipeRunRequest,
        *,
        run_id: str | None = None,
        cache_remainder: CacheRemainder | None = None,
    ) -> CleanupRunRecord:
        if recipe_id not in STEWARD_RECIPE_SPECS:
            # Let the stateless broker raise `403 E_RECIPE_NOT_ALLOWLISTED` (no lock allocated).
            await asyncio.to_thread(
                self._policy.validate_recipe_run,
                recipe_id,
                preview_hash=req.preview_hash,
                nonce=req.nonce,
                nonce_store=self.nonce_store,
                paths=list(req.paths),
                cache_ids=req.cache_ids,
            )
            raise PolicyDeniedError(f"Cleanup recipe is not allowlisted: {recipe_id!r}")
        lock = self._lock_for(recipe_id)
        if lock.locked():
            raise BatchAlreadyCommittingError(
                f"Cleanup recipe {recipe_id} is already running",
                param="recipe_id",
                details={"subcode": SUBCODE_STEWARD_BUSY},
            )
        async with lock:
            with self._ledger.cleanup_slot():
                # A disconnected HTTP client must not cancel audit bookkeeping or free the
                # lock while the vendor process or WAL transaction is still running.
                task = asyncio.create_task(self._run_locked(
                    cast(CleanupRecipeId, recipe_id), req, run_id or new_cleanup_run_id(), cache_remainder,
                ))
                try:
                    return await asyncio.shield(task)
                except asyncio.CancelledError:
                    await task
                    raise

    def _record_rejected(
        self,
        run_id: str,
        recipe_id: CleanupRecipeId,
        req: CleanupRecipeRunRequest,
        exc: DahriError,
    ) -> None:
        now_iso = self._now_iso()
        with contextlib.suppress(Exception):
            self._safe_store(
                self._store.record_cleanup_run,
                CleanupRunRecord(
                    id=run_id,
                    recipe_id=recipe_id,
                    routine_id=req.routine_id,
                    preview_hash=req.preview_hash,
                    started_at=now_iso,
                    finished_at=now_iso,
                    output_tail_redacted=redact_command_output(
                        f"{exc.code}: {exc.details.get('subcode', '')} {exc.message}",
                        max_chars=OUTPUT_TAIL_CHARS,
                    ),
                    status="rejected",
                ),
            )

    async def _run_locked(
        self,
        recipe_id: CleanupRecipeId,
        req: CleanupRecipeRunRequest,
        run_id: str,
        cache_remainder: CacheRemainder | None,
    ) -> CleanupRunRecord:
        try:
            if recipe_id in SCOPED_BUILDER_RECIPES:
                preview = await asyncio.to_thread(
                    self._policy.validate_recipe_preview, recipe_id, paths=req.paths, cache_ids=req.cache_ids,
                )
                size = await asyncio.to_thread(self._scoped_cache_bytes, preview, req.cache_ids)
                current_hash = compute_preview_hash(recipe_id, command=self._run_command_for_preview(preview),
                                                    paths=(), anchors=(), estimated_reclaim_bytes=size)
                if size is None or current_hash != req.preview_hash:
                    raise ToctouAnchorDriftError(
                        "선택한 캐시의 크기나 사용 기록이 바뀌었어요. 다시 확인해 주세요.",
                        details={"subcode": SUBCODE_RECIPE_ANCHOR_DRIFT},
                    )
            validated = await asyncio.to_thread(
                self._policy.validate_recipe_run,
                recipe_id,
                preview_hash=req.preview_hash,
                nonce=req.nonce,
                nonce_store=self.nonce_store,
                paths=list(req.paths),
                cache_ids=req.cache_ids,
            )
            if recipe_id == "path_quarantine" and req.item_keys:
                tree_hashes: dict[str, str] = {}
                for path in validated.canonical_paths:
                    if await asyncio.to_thread(bounded_tree_bytes, path, tree_hashes=tree_hashes) is None:
                        raise ToctouAnchorDriftError(
                            "캐시 크기를 다시 확인하지 못해 정리를 멈췄어요.",
                            details={"subcode": SUBCODE_RECIPE_ANCHOR_DRIFT},
                        )
                current_hash = compute_preview_hash(
                    recipe_id, command=(), paths=validated.canonical_paths,
                    anchors=validated.preview_anchors, estimated_reclaim_bytes=None, tree_hashes=tree_hashes,
                )
                if current_hash != req.preview_hash:
                    raise ToctouAnchorDriftError(
                        "캐시 내용이 바뀌어 정리를 멈췄어요. 대상을 다시 확인해 주세요.",
                        details={"subcode": SUBCODE_RECIPE_ANCHOR_DRIFT},
                    )
        except (ToctouAnchorDriftError, PolicyDeniedError) as exc:
            await asyncio.to_thread(self._record_rejected, run_id, recipe_id, req, exc)
            raise

        started_at = self._now_iso()
        running = CleanupRunRecord(
            id=run_id,
            recipe_id=recipe_id,
            routine_id=req.routine_id,
            preview_hash=req.preview_hash,
            started_at=started_at,
            status="running",
        )
        await asyncio.to_thread(self._safe_store, self._store.record_cleanup_run, running)

        try:
            if recipe_id == "path_quarantine":
                outcome = await self._run_path_quarantine(validated, run_id)
            else:
                outcome = await self._run_vendor(validated, verify_selection=bool(req.item_keys))
        except BaseException as exc:
            tail = redact_command_output(str(exc), max_chars=OUTPUT_TAIL_CHARS)
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    self._safe_store,
                    self._store.update_cleanup_run,
                    run_id,
                    finished_at=self._now_iso(),
                    output_tail_redacted=tail,
                    status="failed",
                )
            raise

        finished_dt = self._clock.now()
        if outcome.status == "succeeded":
            _, summary = render_cleanup_completed_copy(
                recipe_id,
                reclaimed_bytes=outcome.reclaimed_bytes,
                reversible=recipe_id == "path_quarantine",
            )
        else:
            summary = outcome.summary_ko or _RUN_FAILED_SUMMARY_KO
        record = CleanupRunRecord(
            id=run_id,
            recipe_id=recipe_id,
            routine_id=req.routine_id,
            preview_hash=req.preview_hash,
            batch_id=outcome.batch_id,
            started_at=started_at,
            finished_at=to_utc_iso(finished_dt),
            exit_code=outcome.exit_code,
            bytes_before=outcome.bytes_before,
            bytes_after=outcome.bytes_after,
            reclaimed_bytes=outcome.reclaimed_bytes,
            output_tail_redacted=outcome.output_tail,
            status=outcome.status,
            summary_ko=summary,
        )
        await asyncio.to_thread(self._finalize_run, record, req, finished_dt, cache_remainder)
        return record

    def _finalize_run(
        self,
        record: CleanupRunRecord,
        req: CleanupRecipeRunRequest,
        finished_dt: datetime,
        cache_remainder: CacheRemainder | None,
    ) -> None:
        self._safe_store(
            self._store.update_cleanup_run,
            record.id,
            batch_id=record.batch_id,
            finished_at=record.finished_at,
            exit_code=record.exit_code,
            bytes_before=record.bytes_before,
            bytes_after=record.bytes_after,
            output_tail_redacted=record.output_tail_redacted,
            status=record.status,
            cache_remainder=cache_remainder,
        )
        now_utc = finished_dt.astimezone(UTC)
        if record.status == "succeeded" and req.insight_id and cache_remainder is None:
            self._safe_store(self._store.mark_insight_acted, req.insight_id, now_utc)
        if req.routine_id:
            self._safe_store(record_routine_run, self._store, req.routine_id, record, now_utc)

    def _confirmed_removed(self, validated: ValidatedRecipeCommand) -> bool:
        # Reuse the same binary, engine and exact ID selector. Age and private-only
        # filters would also hide records that were just reused or became shared.
        selector = next((a for a in validated.resolved_argv if a.startswith("id~=")), None)
        if selector is None:
            return False
        spec = STEWARD_RECIPE_SPECS[validated.recipe_id]
        argv = (validated.resolved_argv[0], *spec.preview_args, "--filter", selector)
        try:
            return check_scoped_cache_ids(self._runner, argv, validated.env, ())
        except (OSError, ValueError, DahriError):
            return False

    def _probe_simctl_runtime_sizes(
        self, validated: ValidatedRecipeCommand
    ) -> dict[str, int] | None:
        spec = STEWARD_RECIPE_SPECS["simctl_runtime_delete"]
        list_argv = (validated.resolved_argv[0], *spec.preview_args)
        try:
            res = self._runner.run(
                list_argv,
                env=validated.env,
                timeout_s=spec.preview_timeout_s,
                max_output_bytes=MAX_OUTPUT_BYTES,
            )
        except OSError:
            return None
        if res.returncode != 0 or res.timed_out:
            return None
        return _parse_simctl_runtime_sizes(res.stdout)

    async def _run_simctl_runtime_delete(
        self, validated: ValidatedRecipeCommand
    ) -> _RunOutcome:
        spec = STEWARD_RECIPE_SPECS["simctl_runtime_delete"]
        requested = [arg.upper() for arg in validated.resolved_argv[1 + len(spec.run_args) :]]
        requested_set = set(requested)
        pre_sizes = await asyncio.to_thread(self._probe_simctl_runtime_sizes, validated)
        try:
            result = await asyncio.to_thread(
                self._runner.run,
                validated.resolved_argv,
                env=validated.env,
                timeout_s=validated.timeout_s,
                max_output_bytes=MAX_OUTPUT_BYTES,
            )
        except OSError as exc:
            result = CmdResult(returncode=127, stdout="", stderr=str(exc))
        # Always re-probe after delete (even on non-zero exit) to compute honest removed bytes.
        post_sizes = await asyncio.to_thread(self._probe_simctl_runtime_sizes, validated)

        combined = result.stdout
        if result.stderr:
            combined = f"{combined}\n{result.stderr}" if combined else result.stderr

        removed_uuids: set[str] = set()
        remaining_uuids: set[str] = set()
        deleted_bytes: int | None = None
        if pre_sizes is not None and post_sizes is not None:
            present_pre = set(pre_sizes.keys()) & requested_set
            post_set = set(post_sizes.keys())
            removed_uuids = present_pre - post_set
            remaining_uuids = requested_set & post_set
            deleted_bytes = sum(pre_sizes.get(uid, 0) for uid in removed_uuids)

        cmd_ok = result.returncode == 0 and not result.timed_out
        all_removed = (
            pre_sizes is not None
            and post_sizes is not None
            and requested_set.issubset(set(pre_sizes.keys()))
            and len(remaining_uuids) == 0
        )
        succeeded = cmd_ok or all_removed

        summary_ko: str | None = None
        reclaimed: int | None
        if succeeded:
            reclaimed = deleted_bytes
            if deleted_bytes is not None:
                combined += f"{SIMCTL_RECLAIM_RECEIPT}{deleted_bytes}"
        else:
            reclaimed = deleted_bytes if (deleted_bytes is not None and deleted_bytes > 0) else None
            if deleted_bytes is not None and deleted_bytes > 0:
                combined += f"{SIMCTL_RECLAIM_RECEIPT}{deleted_bytes}"
            if removed_uuids:
                rem_count = (
                    len(remaining_uuids)
                    if post_sizes is not None
                    else max(1, len(requested_set) - len(removed_uuids))
                )
                summary_ko = (
                    f"{len(requested_set)}개 중 {len(removed_uuids)}개 런타임을 삭제했고, "
                    f"{rem_count}개는 사용 중이거나 오류가 생겨 남겼어요."
                )
            else:
                summary_ko = (
                    "시뮬레이터 런타임을 삭제하지 못했어요. 사용 중인 시뮬레이터를 종료한 뒤 다시 시도해 주세요."
                )

        return _RunOutcome(
            status="succeeded" if succeeded else "failed",
            exit_code=result.returncode,
            bytes_before=None,
            bytes_after=None,
            reclaimed_bytes=reclaimed,
            output_tail=redact_command_output(combined, max_chars=OUTPUT_TAIL_CHARS),
            summary_ko=summary_ko,
        )

    async def _run_vendor(
        self, validated: ValidatedRecipeCommand, *, verify_selection: bool,
    ) -> _RunOutcome:
        if validated.recipe_id == "simctl_runtime_delete":
            return await self._run_simctl_runtime_delete(validated)
        subject_id = RECIPE_SUBJECTS.get(validated.recipe_id)
        before = await self._measure(subject_id) if subject_id else None
        try:
            result = await asyncio.to_thread(
                self._runner.run,
                validated.resolved_argv,
                env=validated.env,
                timeout_s=validated.timeout_s,
                max_output_bytes=MAX_OUTPUT_BYTES,
            )
        except OSError as exc:
            result = CmdResult(returncode=127, stdout="", stderr=str(exc))
        after = await self._measure(subject_id) if subject_id else None
        combined = result.stdout
        if result.stderr:
            combined = f"{combined}\n{result.stderr}" if combined else result.stderr
        succeeded = result.returncode == 0 and not result.timed_out
        if succeeded and verify_selection and validated.recipe_id in SCOPED_BUILDER_RECIPES:
            succeeded = await asyncio.to_thread(self._confirmed_removed, validated)
        reclaimed = (
            compute_reclaimed_bytes(
                validated.recipe_id, before=before, after=after, output=combined
            )
            if succeeded
            else None
        )
        if validated.recipe_id in SCOPED_BUILDER_RECIPES:
            # Only report the confirmed scope and the byte receipt; Docker descriptions
            # may contain paths and build commands.
            combined = " ".join(validated.resolved_argv[1:]) + f" (exit {result.returncode})"
        if succeeded and validated.recipe_id.startswith("docker_"):
            combined += DOCKER_RECLAIM_RECEIPT + (
                str(reclaimed) if reclaimed is not None else "unknown"
            )
        return _RunOutcome(
            status="succeeded" if succeeded else "failed",
            exit_code=result.returncode,
            bytes_before=_complete_bytes(before),
            bytes_after=_complete_bytes(after),
            reclaimed_bytes=reclaimed,
            output_tail=redact_command_output(combined, max_chars=OUTPUT_TAIL_CHARS),
        )

    async def _run_path_quarantine(
        self, validated: ValidatedRecipeCommand, run_id: str
    ) -> _RunOutcome:
        outcome = await asyncio.to_thread(self._commit_path_quarantine, validated, run_id)
        if outcome.status == "succeeded" and self._sample_subject is not None:
            try:
                subjects = await asyncio.to_thread(
                    self._quarantine_subjects, validated.canonical_paths
                )
                await asyncio.gather(*(self._measure(subject_id) for subject_id in subjects))
            except OSError as exc:
                _log.warning("Could not resolve a subject after quarantine: %s", exc)
        return outcome

    def _quarantine_subjects(self, paths: Sequence[str]) -> set[str]:
        # Each moved path refreshes its closest catalog root, once per subject.
        roots = sorted(
            (
                (subject.path, subject.subject_id)
                for subject in build_watch_subjects(self._policy.config, docker_present=False)
                if subject.path is not None and "path_quarantine" in subject.recipe_ids
            ),
            key=lambda pair: len(pair[0].parts),
            reverse=True,
        )
        affected = set()
        for path in paths:
            target = Path(os.path.realpath(path))
            for root, subject_id in roots:
                if target.is_relative_to(root):
                    affected.add(subject_id)
                    break
        return affected

    @staticmethod
    def _anchor_drift(exc: ToctouAnchorDriftError) -> ToctouAnchorDriftError:
        details: dict[str, Any] = {"subcode": SUBCODE_RECIPE_ANCHOR_DRIFT}
        if "denial_codes" in exc.details:
            details["denial_codes"] = exc.details["denial_codes"]
        return ToctouAnchorDriftError(
            "선택한 항목이 미리 보기 이후 바뀌어 정리를 멈췄어요. 다시 미리 본 뒤 시도해 주세요.",
            param="paths",
            details=details,
        )

    def _commit_path_quarantine(
        self, validated: ValidatedRecipeCommand, run_id: str
    ) -> _RunOutcome:
        # A process can open the cache or remove its install markers after preview.
        # Never reuse the observation's handle snapshot at the point of approval.
        projects = [Path(p) for p in validated.canonical_paths if Path(p).name.lower() in BUILD_DIR_NAMES]
        if projects:
            checks = ProjectCacheChecks(
                self._policy.config, self._clock.now().timestamp(), ActiveHandleGuard(runner=self._runner),
                force_handles=True,
            )
            for path in projects:
                decision = checks.check(path)
                if decision.reason:
                    raise ToctouAnchorDriftError(decision.reason, param="paths")
        built = build_quarantine_plan(
            validated.canonical_paths,
            platform=self._platform,
            policy=self._policy,
            extra_allowed_quarantine_roots=STEWARD_QUARANTINE_CACHE_ROOTS,
            preview_anchors=validated.preview_anchors,
            reason_note="따리 정리 명령: 복원 대기함으로 옮기기",
        )
        try:
            batch_id = self._ledger.stage_batch(
                built.plan,
                built.verdict,
                run_id=f"RUN-S-{run_id}",
                trigger_kind="storage_xray",
                model_digest="steward-static-recipe",
            )
        except ToctouAnchorDriftError as exc:
            raise self._anchor_drift(exc) from exc

        proof = ApprovalProof(
            actor="user",
            approved_at=self._clock.now().astimezone(UTC),
            plan_id=built.plan.plan_id,
            # The user confirmed this exact preview (nonce + preview_hash + anchors) in the
            # RecipePreviewDialog; that confirmation is the L3 second factor.
            second_factor_checked=True,
        )
        try:
            result = self._ledger.commit_batch(
                batch_id,
                proof,
                extra_allowed_quarantine_roots=STEWARD_QUARANTINE_CACHE_ROOTS,
            )
        except BaseException as exc:
            # Pre-Tx1 failure: never leave an orphaned AWAITING_APPROVAL batch behind.
            with contextlib.suppress(Exception):
                self._ledger.mark_staged_batch_failed(batch_id)
            if isinstance(exc, ToctouAnchorDriftError):
                raise self._anchor_drift(exc) from exc
            raise

        failures = [e.failure_reason for e in result.entries if e.failure_reason]
        return _RunOutcome(
            status="succeeded" if result.status == "VERIFIED" else "failed",
            exit_code=0 if result.status == "VERIFIED" else 1,
            bytes_before=None,
            bytes_after=None,
            reclaimed_bytes=0,
            output_tail=redact_command_output(
                f"batch {batch_id}: {result.status}"
                + (f" ({'; '.join(failures)})" if failures else ""),
                max_chars=OUTPUT_TAIL_CHARS,
            ),
            batch_id=batch_id,
        )


__all__ = [
    "MAX_OUTPUT_BYTES",
    "RECIPE_SUBJECTS",
    "RecipeExecutor",
    "bounded_tree_bytes",
    "compute_preview_hash",
    "compute_reclaimed_bytes",
    "estimate_preview_bytes",
    "parse_docker_total_reclaimed",
    "parse_human_size",
    "parse_simctl_runtimes",
]
