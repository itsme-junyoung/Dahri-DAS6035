"""Apple Python 3.9 timestamp bytecode. Each source-backed import stands alone."""

from __future__ import annotations

import os
import re
import stat
import struct
import time
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from dahri_core.maintenance import app_caches
from dahri_core.maintenance import clean_now as clean
from dahri_core.maintenance.cache_notes import Notes
from dahri_core.maintenance.handle_guard import HandleProbeResult
from dahri_core.ports.platform import SF_DATALESS
from dahri_core.steward.agent_paths import overlaps_agent_data

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

LABEL = "Apple Python"
CACHE = "Library/Caches/com.apple.python"
FRAMEWORK = Path(
    "/Applications/Xcode.app/Contents/Developer/Library/Frameworks/Python3.framework/Versions/3.9"
)
PYTHON = FRAMEWORK / "bin/python3.9"
STDLIB = FRAMEWORK / "lib/python3.9"


class Bytecode(clean.Entry):
    """An independent source-backed import, with no shared store index."""


class _Format(ValueError):
    """Not a recognized, source-matched CPython module."""


def _site() -> Path:
    return Path.home() / "Library/Python/3.9/lib/python/site-packages"


def _installed(path: Path) -> clean.File:
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != 0
        or info.st_nlink != 1
        or info.st_mode & 0o022
        or getattr(info, "st_flags", 0) & SF_DATALESS
        or path.resolve(strict=True) != path
        or not os.access(path, os.X_OK if path == PYTHON else os.R_OK)
    ):
        raise ValueError
    return clean.File(
        path.name, info.st_ino, info.st_dev, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    )


def _snapshot(state: DahriAppState, open_paths: Iterable[str], fd: int, path: Path) -> clean.Entry:
    match = re.fullmatch(r"([A-Za-z_]\w*)\.cpython-39\.pyc", path.name, re.ASCII)
    if not match:
        raise _Format
    source_dir = Path("/") / path.parent.relative_to(Path.home() / CACHE)
    source = source_dir / (match[1] + ".py")
    if clean._protected(state, path) or clean._protected(state, source):
        raise ValueError
    if not {str(path).casefold(), str(source).casefold()}.isdisjoint(open_paths):
        raise BlockingIOError
    interpreter = _installed(PYTHON)
    if source.is_relative_to(STDLIB):
        original = _installed(source)
    elif source.is_relative_to(_site()):
        with clean._folder(source_dir, state.config.sacred_fences.workspace_marker_files) as parent:
            original = clean.File.read(parent, source.name, recent=True)
            if original.device != os.fstat(parent).st_dev or not os.access(source, os.R_OK):
                raise ValueError
    else:
        raise ValueError
    file = clean.File.read(fd, path.name, recent=True)
    if file.device != os.fstat(fd).st_dev:
        raise ValueError
    if not (0 <= original.modified // 10**9 < 2**32 and 0 < original.size < 2**32):
        raise _Format
    if not 64 < file.size <= 2**20:
        raise _Format
    # Xcode CPython 3.9 uses magic 3425 and a zero flags word for timestamp pycs.
    # Never unmarshal user-controlled data or run code from the cache.
    header = struct.pack("<H2sIII", 3425, b"\r\n", 0, original.modified // 10**9, original.size)
    data = app_caches._read(fd, file, file.size)
    if not data.startswith(header + b"\xe3" + bytes(16)) or os.fsencode(source) not in data:
        raise _Format
    return Bytecode(
        LABEL, (), path.parent, (file,), proofs=((PYTHON, interpreter), (source, original))
    )


def scan(state: DahriAppState, probe: HandleProbeResult, notes: Notes) -> list[clean.Entry]:
    root = Path.home() / CACHE
    markers = state.config.sacred_fences.workspace_marker_files
    opened = {p.casefold() for p in probe.open_paths}
    roots = (STDLIB, STDLIB / "site-packages", _site())
    entries: list[clean.Entry] = []
    budget = app_caches.Budget(time.monotonic() + 2)

    def visit(directory: Path) -> None:
        if clean._protected(state, directory):
            notes.add(LABEL, "protected")
            return
        with clean._folder(directory, markers) as fd:
            for name in budget.names(fd):
                if time.monotonic() >= budget.deadline or len(entries) >= clean.MAX_FILES:
                    raise TimeoutError
                path = directory / name
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if stat.S_ISLNK(info.st_mode):
                        raise ValueError
                    if stat.S_ISDIR(info.st_mode):
                        mirror = Path("/") / path.relative_to(root)
                        if any(base.is_relative_to(mirror) for base in roots) or (
                            any(mirror.is_relative_to(base) for base in roots)
                            and re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII)
                            and len(mirror.parts) < 32
                        ):
                            visit(path)
                        else:
                            notes.add(LABEL, "unsupported")
                    else:
                        entries.append(_snapshot(state, opened, fd, path))
                except TimeoutError:
                    raise
                except BlockingIOError:
                    notes.add(LABEL, "busy")
                except FileNotFoundError:
                    notes.add(LABEL, "unverified")
                except _Format:
                    notes.add(LABEL, "format")
                except ValueError:
                    notes.add(LABEL, "protected")
                except OSError:
                    notes.add(LABEL, "incomplete")

    try:
        if overlaps_agent_data(root):
            notes.add(LABEL, "protected")
        else:
            visit(root)
    except FileNotFoundError:
        pass
    except ValueError:
        notes.add(LABEL, "protected")
    except OSError:
        notes.add(LABEL, "incomplete")
    return entries


def remove(
    state: DahriAppState, entry: clean.Entry, probe: HandleProbeResult
) -> app_caches.Removal:
    result = app_caches.Removal()
    try:
        if probe.state != "direct" or not probe.complete or overlaps_agent_data(entry.directory):
            return result
        with clean._folder(
            entry.directory, state.config.sacred_fences.workspace_marker_files
        ) as fd:
            (file,) = entry.files
            opened = map(str.casefold, probe.open_paths)
            if _snapshot(state, opened, fd, entry.directory / file.name) != entry:
                return result
            clean._delete_verified(fd, file, recent=True)
            result.count = 1
            result.size = file.size
    except clean.RestoreFailed:
        result.unrestored = True
    except (OSError, ValueError):
        pass
    return result
