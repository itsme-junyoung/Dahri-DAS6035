"""One user gesture authorizes only the disposable files counted on Home."""

from __future__ import annotations

import ctypes
import gzip
import hashlib
import os
import re
import secrets
import shutil
import stat
import tarfile
import time
import zlib
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, get_args

from pydantic import BaseModel, ConfigDict, Field

from dahri_core.errors import PolicyDeniedError, ValidationDahriError
from dahri_core.maintenance.cache_notes import CacheApp, Exclusion, Notes
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.maintenance.registry_cache import public_pypi
from dahri_core.ports.platform import SF_DATALESS
from dahri_core.steward.agent_paths import overlaps_agent_data
from dahri_core.storage.exclusions import (
    is_protected_cache_path,
    is_sacred_protected,
    matches_upcoming_deadline,
)

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState
    from dahri_core.maintenance import app_caches
    from dahri_core.schemas import SacredFences


class CacheSummary(BaseModel):
    label: str
    count: int
    bytes: int


class CleanNowGroup(CacheSummary):
    category: str = "package"


class CleanNowPreview(BaseModel):
    token: str | None
    groups: list[CleanNowGroup]
    partial: bool
    can_notify_after_exit: bool | None = None
    exclusions: list[Exclusion] = Field(default_factory=list)


class CleanNowRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=256, pattern=r"^[a-zA-Z0-9._-]+$")


class CleanNowResult(BaseModel):
    deleted_groups: list[CacheSummary] = Field(default_factory=list)
    deleted_count: int
    deleted_bytes: int
    skipped_count: int
    free_delta_bytes: int | None
    interrupted_stores: int = 0
    unrestored_stores: int = 0
    unrestored_files: int = 0


@dataclass(frozen=True)
class Source:
    label: str
    folder: str
    pattern: str
    commands: tuple[str, ...]
    headers: tuple[bytes, ...] = (b"\x1f\x8b\x08",)
    pip_pair: bool = False


SOURCES = (
    Source(
        "Homebrew",
        "Library/Caches/Homebrew/downloads",
        r"[0-9a-f]{64}--[A-Za-z0-9_+.@-]+\.bottle(?:\.\d+)?\.tar\.gz",
        ("brew",),
    ),
    *(
        Source(
            "Cargo",
            ".cargo/registry/cache/" + registry,
            r"[A-Za-z0-9_-]+-\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.+-]+)?\.crate",
            ("cargo", "rustc", "rustup"),
        )
        for registry in ("index.crates.io-1949cf8c6b5b557f", "github.com-1ecc6299db9ec823")
    ),
    Source(
        "pip",
        "Library/Caches/pip/http-v2",
        r"[0-9a-f]{56}",
        ("pip", "pip3", "uv"),
        (b"cc=4,",),
        pip_pair=True,
    ),
    *(
        Source(
            "Quick Look",
            "Library/Caches/" + folder,
            r"(?:[a-f0-9]{32}|[a-f0-9]{40}|[a-f0-9]{64})\.(?:png|jpe?g)",
            ("quicklookd", "com.apple.quicklook.thumbnailsagent"),
            (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"),
        )
        for folder in ("Quick Look", "com.apple.QuickLook.thumbnailcache")
    ),
)
AGE_SECONDS = 7 * 86400
MAX_ENTRIES = 25000
MAX_FILES = 2000


@dataclass(frozen=True)
class File:
    name: str
    inode: int
    device: int
    size: int
    modified: int
    changed: int

    @classmethod
    def read(cls, directory: int, name: str, *, recent: bool = False) -> File:
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_size <= 0
            or (not recent and info.st_mtime > time.time() - AGE_SECONDS)
            or getattr(info, "st_flags", 0) & SF_DATALESS
        ):
            raise ValueError
        return cls(name, info.st_ino, info.st_dev, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@dataclass(frozen=True)
class Entry:
    label: str
    commands: tuple[str, ...]
    directory: Path
    files: tuple[File, ...]
    proofs: tuple[tuple[Path, File], ...] = field(default=(), kw_only=True)

    @property
    def key(self) -> str:
        return hashlib.sha256(os.fsencode(repr(self))).hexdigest()


@contextmanager
def _folder(path: Path, markers: tuple[str, ...]) -> Iterator[int]:
    """Never follow a link at any level below the user's physical home."""
    home = Path.home()
    if home.resolve(strict=True) != home:
        raise ValueError
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(home, flags)
    try:
        device = os.fstat(fd).st_dev
        for part in path.relative_to(home).parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if (
                info.st_dev != device
                or info.st_uid != os.getuid()
                or info.st_mode & 0o002
                or getattr(info, "st_flags", 0) & SF_DATALESS
            ):
                raise ValueError
            for marker in (".git", *markers):
                try:
                    os.stat(marker, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                raise ValueError
        yield fd
    finally:
        os.close(fd)


def _complete_archive(handle: int, deadline: float) -> bool:
    # Stream through the gzip trailer to verify checksum and size. Do not extract.
    with (
        os.fdopen(handle, "rb", closefd=False) as stream,
        gzip.GzipFile(fileobj=stream, mode="rb") as decoded,
    ):
        header = decoded.read(512)
        if not header.strip(b"\0"):
            return False
        tarfile.TarInfo.frombuf(header, "utf-8", "surrogateescape")
        total = 512
        tail = b""
        while chunk := decoded.read(1024**2):
            total += len(chunk)
            if time.monotonic() >= deadline or total > 1024**3:
                raise TimeoutError
            tail = (tail + chunk[-1024:])[-1024:]
        return total % 512 == 0 and tail == bytes(1024)


def _matches(fd: int, files: tuple[File, ...], source: Source, deadline: float) -> bool:
    file = files[0]
    handle = os.open(file.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        if os.fstat(handle).st_ino != file.inode:
            return False
        if source.pip_pair:
            body = files[1]
            if file.size > 64 * 1024 or body.size > 4 * 1024**2:
                return False
            metadata = os.read(handle, file.size + 1)
            if len(metadata) != file.size or not metadata.startswith(source.headers):
                return False
            data = os.open(body.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            try:
                if os.fstat(data).st_ino != body.inode:
                    return False
                content = os.read(data, body.size + 1)
                return len(content) == body.size and public_pypi(file.name, metadata, content)
            finally:
                os.close(data)
        if file.name.endswith((".tar.gz", ".crate")):
            try:
                return _complete_archive(handle, deadline)
            except (gzip.BadGzipFile, zlib.error, EOFError, tarfile.HeaderError):
                return False
        return os.read(handle, 8).startswith(source.headers)
    finally:
        os.close(handle)


def _protected(state: DahriAppState, path: Path, *, fences: SacredFences | None = None) -> bool:
    cfg = state.config
    return bool(
        is_sacred_protected(path, fences or cfg.sacred_fences)
        or is_protected_cache_path(path)
        or path.is_relative_to(cfg.data_dir)
        or matches_upcoming_deadline(path, cfg.deadlines)[0]
    )


def _scan(state: DahriAppState, notes: Notes) -> tuple[list[Entry], bool]:
    from dahri_core.maintenance import clang_cache, python_cache, system_caches

    entries: list[Entry] = []
    partial = False
    inspected = 0
    probe = state.handle_guard.probe(force=True)
    if probe.state != "direct" or not probe.complete:
        raise ValidationDahriError(
            "열린 파일을 확인하지 못했어요. 잠시 후 다시 점검해 주세요.",
            details={"subcode": "E_CACHE_OPEN_FILES_INCOMPLETE"},
            retryable=True,
        )
    entries.extend(clang_cache.scan(state, probe, notes))
    entries.extend(python_cache.scan(state, probe, notes))
    entries.extend(system_caches.scan(state, probe, notes))
    deadline = time.monotonic() + 6

    def visit(source: Source, folder: Path, prefix: str = "") -> None:
        nonlocal inspected, partial
        try:
            if _protected(state, folder):
                return
            with (
                _folder(folder, state.config.sacred_fences.workspace_marker_files) as fd,
                os.scandir(fd) as children,
            ):
                for child in children:
                    inspected += 1
                    if (
                        inspected > MAX_ENTRIES
                        or len(entries) >= MAX_FILES
                        or time.monotonic() >= deadline
                    ):
                        raise OverflowError
                    name = child.name
                    if source.pip_pair and len(prefix) < 5:
                        if re.fullmatch("[0-9a-f]", name):
                            visit(source, folder / name, prefix + name)
                        continue
                    if not name.startswith(prefix) or not re.fullmatch(source.pattern, name):
                        continue
                    names = (name, name + ".body") if source.pip_pair else (name,)
                    if any(_protected(state, folder / n) for n in names):
                        notes.add(source.label, "protected")
                        continue
                    if probe.running_commands.intersection(source.commands) or any(
                        str(folder / n) in probe.open_paths for n in names
                    ):
                        notes.add(source.label, "busy")
                        continue
                    try:
                        files = tuple(File.read(fd, n, recent=True) for n in names)
                        if any(f.modified > (time.time() - AGE_SECONDS) * 1e9 for f in files):
                            notes.add(
                                source.label,
                                "recent",
                                sum(
                                    os.stat(n, dir_fd=fd, follow_symlinks=False).st_blocks * 512
                                    for n in names
                                ),
                            )
                            continue
                        if _matches(fd, files, source, deadline):
                            entries.append(Entry(source.label, source.commands, folder, files))
                        else:
                            notes.add(source.label, "format")
                    except (ValueError, FileNotFoundError):
                        notes.add(source.label, "unverified")
                    except OSError:
                        notes.add(source.label, "incomplete")
                        partial = True
        except FileNotFoundError:
            return
        except (ValueError, OSError):
            notes.add(source.label, "incomplete")
            partial = True

    for source in SOURCES:
        root = Path.home() / source.folder
        if overlaps_agent_data(root) or _protected(state, root):
            notes.add(source.label, "protected")
            continue
        try:
            visit(source, root)
        except OverflowError:
            notes.add(source.label, "incomplete")
            return entries, True
    from dahri_core.maintenance.download_caches import scan_downloads

    downloads, incomplete = scan_downloads(
        state, probe, deadline, MAX_ENTRIES - inspected, MAX_FILES - len(entries), notes
    )
    return entries + downloads, partial or incomplete


def _scope_entries(
    state: DahriAppState, app: str | None, notes: Notes | None
) -> tuple[list[Entry], list[app_caches.Store], bool]:
    from dahri_core.maintenance import app_caches

    entries: list[Entry] = []
    partial = False
    if app is None:
        entries, partial = _scan(state, notes or Notes())
    else:
        state.handle_guard.probe(force=True)
    stores, incomplete = app_caches.scan(state, notes, app=app)
    return entries, stores, partial or incomplete or bool(notes and notes.partial)


def preview(state: DahriAppState, *, app: str | None = None) -> CleanNowPreview:
    from dahri_core.maintenance import clang_cache, python_cache

    notes = Notes()
    entries, stores, partial = _scope_entries(state, app, notes)
    categories = {
        "macOS 도움말 색인": "system",
        "Quick Look": "system",
        "zsh": "system",
        "pyenv": "developer",
        "rbenv": "developer",
        "rustup": "developer",
        "Arduino": "developer",
    }
    for store in stores:
        categories[store.label] = store.category
    counts: Counter[str] = Counter()
    sizes: Counter[str] = Counter()
    entries.extend(stores)
    for entry in entries:
        if isinstance(
            entry, (clang_cache.Context, clang_cache.SwiftReference, python_cache.Bytecode)
        ):
            categories[entry.label] = "compiler"
        counts[entry.label] += len(entry.files)
        sizes[entry.label] += sum(f.size for f in entry.files)
    groups = [
        CleanNowGroup(
            label=key, category=categories.get(key, "package"), count=count, bytes=sizes[key]
        )
        for key, count in counts.items()
    ]
    token = None
    if entries:
        # Persist only opaque fingerprints. Never accept client paths or replay stored paths.
        keys = [entry.key for entry in entries]
        plan, grant = state.maintenance_plans.create_plan(
            domain="clean",
            scan_status="partial" if partial else "complete",
            target_paths=keys,
            payload={"instant_v1": keys, "count": counts.total(), "app": app},
            total_bytes=sizes.total(),
        )
        token = f"{plan}.{grant.token}"
    return CleanNowPreview(
        token=token, groups=groups, partial=partial, exclusions=notes.rows,
        can_notify_after_exit=any(row.reason == "busy" and row.label in get_args(CacheApp) for row in notes.rows),
    )


def _free() -> int | None:
    try:
        return shutil.disk_usage(Path.home()).free
    except OSError:
        return None


def _rename_exclusive(fd: int, old: str, new: str) -> None:
    # Darwin renameatx_np(RENAME_EXCL) cannot overwrite an intervening download.
    rename = ctypes.CDLL(None, use_errno=True).renameatx_np
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    if rename(fd, os.fsencode(old), fd, os.fsencode(new), 0x00000004):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


class RestoreFailed(OSError):
    """The claimed file could not be returned to its original name."""


def _delete_verified(fd: int, file: File, *, recent: bool = False) -> None:
    # A writer can replace the public name between lstat and unlink. Claim it first
    # and verify the claimed inode; a replacement must never be unlinked.
    if File.read(fd, file.name, recent=recent) != file:
        raise ValueError
    temporary = ".dahri-clean-" + secrets.token_hex(16)
    _rename_exclusive(fd, file.name, temporary)
    try:
        claimed = File.read(fd, temporary, recent=recent)
        if claimed != replace(file, name=temporary, changed=claimed.changed):
            raise ValueError
        os.unlink(temporary, dir_fd=fd)
    except (OSError, ValueError):
        try:
            _rename_exclusive(fd, temporary, file.name)
        except OSError as exc:
            raise RestoreFailed from exc
        raise


def run(state: DahriAppState, request: CleanNowRun) -> CleanNowResult:
    from dahri_core.maintenance import app_caches

    plan, _, secret = request.token.partition(".")
    claimed = state.maintenance_plans.claim_approval_token(
        plan_id=plan,
        domain="clean",
        approval_token=secret,
    )
    payload = claimed["payload"]
    if "instant_v1" not in payload:
        raise PolicyDeniedError("홈에서 정리할 캐시를 다시 확인해 주세요.")
    allowed = set(payload["instant_v1"])
    from dahri_core.maintenance import clang_cache, python_cache

    entries, stores, _ = _scope_entries(state, payload.get("app"), None)
    counts: Counter[str] = Counter()
    sizes: Counter[str] = Counter()

    def record_deletion(label: str, count: int, size: int) -> None:
        counts[label] += count
        sizes[label] += size

    unrestored_files = 0
    interrupted = unrestored = 0
    # The scan can take seconds. Never rely on the pre-scan open-file list here.
    probe = state.handle_guard.probe(force=True)
    before = _free()
    for entry in entries:
        if entry.key not in allowed:
            continue
        if time.monotonic() - probe.captured_at_monotonic > 1:
            probe = state.handle_guard.probe(force=True)
        if probe.state != "direct" or not probe.complete:
            break
        if isinstance(
            entry, (clang_cache.Context, clang_cache.SwiftReference, python_cache.Bytecode)
        ):
            provider = python_cache if isinstance(entry, python_cache.Bytecode) else clang_cache
            removal = provider.remove(state, entry, probe)
            record_deletion(entry.label, removal.count, removal.size)
            if isinstance(entry, clang_cache.Context):
                interrupted += removal.interrupted
                unrestored += removal.unrestored
            else:
                unrestored_files += int(removal.unrestored)
            continue
        if probe.running_commands.intersection(entry.commands) or any(
            str(entry.directory / f.name) in probe.open_paths
            or _protected(state, entry.directory / f.name)
            for f in entry.files
        ):
            continue
        try:
            # Recheck every retained copy or install record after the last handle probe.
            markers = state.config.sacred_fences.workspace_marker_files
            for path, proof in entry.proofs:
                if str(path) in probe.open_paths or _protected(state, path):
                    raise ValueError
                with _folder(path.parent, markers) as proof_fd:
                    if File.read(proof_fd, path.name) != proof:
                        raise ValueError
            with _folder(entry.directory, markers) as fd:
                if any(File.read(fd, f.name) != f for f in entry.files):
                    continue
                for file in entry.files:
                    _delete_verified(fd, file)
                    record_deletion(entry.label, 1, file.size)
        except RestoreFailed:
            unrestored_files += 1
        except (OSError, ValueError):
            continue
    for store in stores:
        if store.key in allowed:
            if time.monotonic() - probe.captured_at_monotonic > 1:
                probe = state.handle_guard.probe(force=True)
            removal = app_caches.remove(state, store, probe)
            record_deletion(store.label, removal.count, removal.size)
            interrupted += removal.interrupted
            unrestored += removal.unrestored
    after = _free()
    count = counts.total()
    result = CleanNowResult(
        deleted_groups=[
            CacheSummary(label=label, count=n, bytes=sizes[label])
            for label, n in counts.items()
            if n
        ],
        deleted_count=count,
        interrupted_stores=interrupted,
        unrestored_stores=unrestored,
        deleted_bytes=sizes.total(),
        unrestored_files=unrestored_files,
        skipped_count=payload["count"] - count - unrestored_files,
        free_delta_bytes=after - before if before is not None and after is not None else None,
    )
    state.maintenance_plans.record_audit_entry(
        plan_id=plan,
        domain="clean",
        action_id="clean_now",
        target_path="캐시 정리",
        outcome="attention"
        if interrupted or unrestored or unrestored_files
        else "applied"
        if count
        else "skipped",
        detail=result.model_dump(),
    )
    publish_maintenance_ledger_committed(state, domain="clean", plan_id=plan)
    return result
