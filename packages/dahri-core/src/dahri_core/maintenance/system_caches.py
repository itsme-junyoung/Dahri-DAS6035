"""Classify update downloads separately from help settings and rebuildable indexes."""

from __future__ import annotations

import ctypes
import os
import plistlib
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

from dahri_core.maintenance import clean_now as clean
from dahri_core.maintenance.cache_notes import Notes, Reason, occupied
from dahri_core.maintenance.download_caches import _LimitReached
from dahri_core.maintenance.ollama_update import ARCHIVE_NAME, STAGE_ID
from dahri_core.steward.agent_paths import overlaps_agent_data
from dahri_core.storage.exclusions import is_sacred_protected

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState
    from dahri_core.maintenance.handle_guard import HandleProbeResult

INDEX = "macOS 도움말 색인"
HELP = "macOS 도움말"
SETTINGS = "macOS 도움말 설정"


def _updates(root: Path, markers: tuple[str, ...], notes: Notes, deadline: float) -> None:
    # Even an old ZIP may be pending or required for rollback. A filename and
    # installed version alone do not establish that it can be obtained again.
    try:
        with clean._folder(root, markers) as fd, os.scandir(fd) as downloads:
            for child in downloads:
                if time.monotonic() > deadline:
                    raise TimeoutError
                if not re.fullmatch(STAGE_ID, child.name):
                    continue
                try:
                    with clean._folder(root / child.name, markers) as folder:
                        file = clean.File.read(folder, ARCHIVE_NAME, recent=True)
                        size = (
                            os.stat(file.name, dir_fd=folder, follow_symlinks=False).st_blocks * 512
                        )
                        notes.add("Ollama", "update", size)
                except FileNotFoundError:
                    continue
    except FileNotFoundError:
        pass
    except ValueError:
        notes.add("Ollama", "protected")
    except OSError:
        notes.add("Ollama", "incomplete")


def scan(state: DahriAppState, probe: HandleProbeResult, notes: Notes) -> list[clean.Entry]:
    base = Path.home() / "Library/Caches"
    markers = state.config.sacred_fences.workspace_marker_files
    deadline = time.monotonic() + 1.5
    updates = base / "ollama/updates"
    # Always exclude the staged ZIP here. Only ollama_update can issue its separate grant.
    if is_sacred_protected(updates, state.config.sacred_fences) or overlaps_agent_data(updates):
        notes.add("Ollama", "protected")
    else:
        _updates(updates, markers, notes, deadline)
    root = base / "com.apple.helpd"
    if clean._protected(state, root) or overlaps_agent_data(root):
        notes.add(HELP, "protected")
        return []
    try:
        with clean._folder(root, markers) as fd:
            for name in ("CSHelpIndex.plist", "HSTS.plist", "HelpCache.plist"):
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    notes.add(SETTINGS, "settings", info.st_blocks * 512)
                except FileNotFoundError:
                    continue
        responses = occupied([root / "fsCachedData"], deadline)
        if responses != 0:
            notes.add("macOS 도움말 응답", "protected" if responses else "incomplete", responses)
        amount = occupied([root / "Generated"], deadline)
        if amount is None:
            notes.add(INDEX, "incomplete")
        elif amount:
            if probe.running_commands.intersection(COMMANDS) or any(
                p.startswith(str(root) + "/") for p in probe.open_paths
            ):
                notes.add(INDEX, "busy", amount)
                return []
            reason: Reason = "unverified"
            try:
                with clean._folder(root, markers) as fd:
                    registry = clean.File.read(fd, "CSHelpIndex.plist", recent=True)
                if registry.modified > (time.time() - clean.AGE_SECONDS) * 1e9:
                    notes.add(INDEX, "recent", amount)
                    return []
            except (FileNotFoundError, ValueError):
                notes.add(INDEX, "unverified", amount)
                return []
            try:
                entries, allocated = _retired(state, probe, root, deadline)
                if amount > allocated:
                    notes.add(INDEX, "protected", amount - allocated)
                return entries
            except (
                FileNotFoundError,
                ValueError,
                TypeError,
                IndexError,
                KeyError,
                AttributeError,
                plistlib.InvalidFileException,
                RecursionError,
                OverflowError,
            ):
                pass
            except (_LimitReached, OSError):
                reason = "incomplete"
            notes.add(INDEX, reason, amount)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        notes.add(HELP, "incomplete")
    return []


def _registered(raw: bytes) -> dict[str, tuple[int, ...]]:
    """Only understand Apple help books with an explicit, newer registered version."""
    data = plistlib.loads(raw, fmt=plistlib.FMT_BINARY)
    if data["$archiver"] != "NSKeyedArchiver":
        raise ValueError
    objects = data["$objects"]
    table = objects[data["$top"]["IndexedBooks"].data]
    versions: dict[str, tuple[int, ...]] = {}
    for key, ref in zip(table["NS.keys"], table["NS.objects"], strict=True):
        name = objects[key.data]
        if objects[objects[ref.data]["bookID"].data] != name:
            raise ValueError
        match = re.fullmatch(BOOK, name)
        if match:
            base = match[1].casefold()
            if base in versions:
                raise ValueError
            versions[base] = tuple(map(int, match[2].split(".")))
    return versions


BOOK = r"(com\.apple\.[A-Za-z0-9.-]+\.help)\*([0-9]{1,5}(?:\.[0-9]{1,5}){0,3})"
RESPONSE = r"[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}"
COMMANDS = ("helpd", "helpviewer", "help viewer")


def _spotlight_index(compressed: bytes) -> bool:
    """Bound expansion and parse as a plist only. Never instantiate archive classes."""
    if compressed[:4] not in (b"bvx2", b"bvxn", b"bvx-") or not compressed.endswith(b"bvx$"):
        return False
    decode = ctypes.CDLL("/usr/lib/libcompression.dylib").compression_decode_buffer
    decode.argtypes = (
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_int,
    )
    decode.restype = ctypes.c_size_t
    out = ctypes.create_string_buffer(4 * 1024 * 1024)
    # COMPRESSION_LZFSE
    n = decode(out, len(out), compressed, len(compressed), None, 0x801)
    if not 0 < n < len(out):
        return False
    archive = plistlib.loads(out.raw[:n], fmt=plistlib.FMT_BINARY)
    if archive["$archiver"] != "NSKeyedArchiver" or "root" not in archive["$top"]:
        return False
    classes = {obj.get("$classname") for obj in archive["$objects"] if isinstance(obj, dict)}
    return {"CSSearchableItem", "CSSearchableItemAttributeSet"} <= classes


def _retired(
    state: DahriAppState, probe: HandleProbeResult, root: Path, deadline: float
) -> tuple[list[clean.Entry], int]:
    from dahri_core.maintenance.download_caches import _Scan

    scan = _Scan(state, probe, deadline, 4096)
    registry = root / "CSHelpIndex.plist"
    versions = _registered(scan.read(registry, 256 * 1024))
    registration = scan.proofs.pop()
    targets: list[tuple[Path, clean.File, str, int]] = []
    for path in scan.paths(root / "Generated", BOOK, r"[a-z]{2}(?:_[A-Z]{2})?\.cshelpindex"):
        base, version = path.parent.name.split("*")
        if versions.get(base.casefold(), ()) <= tuple(map(int, version.split("."))):
            continue
        scan.proofs.clear()
        with scan.opened(path) as (file, stream):
            if file.size > 4 * 1024**2 or not _spotlight_index(stream.read(file.size)):
                continue
            digest = scan.digest(stream, "sha256")
            targets.append((path, file, digest, os.fstat(stream.fileno()).st_blocks * 512))
    if scan.partial:
        raise OSError
    if not targets:
        return [], 0
    wanted = {item.size for _, item, _, _ in targets}
    copies: dict[str, tuple[Path, clean.File]] = {}
    remaining = 64 * 1024**2
    for path in scan.paths(root / "fsCachedData", RESPONSE):
        scan.proofs.clear()
        try:
            with scan.opened(path) as (file, stream):
                if file.size in wanted:
                    remaining -= file.size
                    if remaining < 0:
                        raise TimeoutError
                    copies[scan.digest(stream, "sha256")] = path, file
        except ValueError:
            continue
    if scan.partial:
        raise OSError
    entries = []
    allocated = 0
    for target, item, fingerprint, blocks in targets:
        proof = copies.get(fingerprint)
        if proof and item.inode != proof[1].inode:
            entries.append(
                clean.Entry(INDEX, COMMANDS, target.parent, (item,), proofs=(registration, proof))
            )
            allocated += blocks
    return entries, allocated
