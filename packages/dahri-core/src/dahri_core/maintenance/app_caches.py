"""Closed Chromium cache stores. A store is one indivisible preview fingerprint."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import struct
import time
import zlib
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dahri_core.maintenance import clean_now as clean
from dahri_core.maintenance.cache_notes import Notes, Reason, occupied
from dahri_core.maintenance.handle_guard import HandleProbeResult
from dahri_core.steward.agent_paths import overlaps_agent_data

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState
    from dahri_core.schemas import SacredFences


# These are relative to the macOS Library. No profile supplied by a client is used.
BROWSERS = (
    ("Chrome", "Google/Chrome", ("google chrome", "chrome", "googleupdater")),
    ("Arc", "Arc", ("arc",)),
    ("Arc", "Arc/User Data", ("arc",)),
    ("Dia", "Dia/User Data", ("dia",)),
    ("Brave", "BraveSoftware/Brave-Browser", ("brave browser", "brave")),
    ("Vivaldi", "Vivaldi", ("vivaldi",)),
)
DESKTOP = (
    ("Claude", "Claude", ("claude",)),
    ("Cursor", "Cursor", ("cursor",)),
    ("VS Code", "Code", ("code", "visual studio code", "electron")),
)
SHADERS = ("ShaderCache", "GrShaderCache", "GraphiteDawnCache", "GPUPersistentCache")
GRAPHICS = ("GPUCache", "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache", *SHADERS)
CODE = ("Code Cache/js", "Code Cache/wasm")
HTTP = "Cache/Cache_Data"
# Chrome leaves an empty LOCK in Default even after normal shutdown. A LOCK
# inside a store is an unknown member and always rejects that entire store.
LOCKS = ("SingletonLock", "SingletonSocket", "SingletonCookie", ".lock")
MAX_MEMBERS = 25000


@dataclass
class Budget:
    deadline: float
    remaining: int = MAX_MEMBERS

    def names(self, fd: int) -> list[str]:
        names = []
        with os.scandir(fd) as children:
            for child in children:
                self.remaining -= 1
                if self.remaining < 0 or time.monotonic() >= self.deadline:
                    raise TimeoutError
                names.append(child.name)
        return sorted(names)


@dataclass(frozen=True)
class Store(clean.Entry):
    category: str
    identity: tuple[int, int, int]
    nested: tuple[int, int, int] | None


def _identity(fd: int) -> tuple[int, int, int]:
    st = os.fstat(fd)
    return st.st_dev, st.st_ino, st.st_mtime_ns


def _busy(probe: HandleProbeResult, commands: tuple[str, ...], path: Path) -> bool:
    name = str(path).casefold()
    return (
        not probe.complete
        or probe.state != "direct"
        or any(
            cmd.casefold() == token or cmd.casefold().startswith(token + " ")
            for cmd in probe.running_commands
            for token in commands
        )
        or any(
            p.casefold() == name or p.casefold().startswith(name + "/") for p in probe.open_paths
        )
    )


def _owner_busy(
    probe: HandleProbeResult, commands: tuple[str, ...], path: Path, markers: tuple[str, ...]
) -> bool:
    # macOS may keep the profile lock in Application Support and the store in Caches.
    if _busy(probe, commands, path):
        return True
    library = Path.home() / "Library"
    if path.is_relative_to(library / "Caches"):
        relative = path.relative_to(library / "Caches")
        support = library / "Application Support" / relative.parts[0]
        if _busy(probe, commands, support):
            return True
        with (
            suppress(FileNotFoundError),
            clean._folder(library / "Application Support" / relative, markers),
        ):
            pass
    return False


def _roots(library: Path) -> Iterator[tuple[str, tuple[str, ...], Path, str, tuple[str, ...]]]:
    commands: tuple[str, ...]
    for app, name, commands in BROWSERS:
        yield app, commands, library / "Caches" / name, "browser", (*CODE, HTTP)
        paths = GRAPHICS if app == "Dia" else (*CODE, HTTP, *GRAPHICS)
        yield app, commands, library / "Application Support" / name, "browser", paths
    for app, name, commands in DESKTOP:
        yield (
            app,
            commands,
            library / "Application Support" / name,
            "desktop",
            (*CODE, HTTP, *GRAPHICS),
        )
    yield "Codex", ("codex",), library / "Caches/Codex/Default", "desktop", (*CODE, HTTP)


def _profiles(
    root: Path, app: str, category: str, markers: tuple[str, ...], budget: Budget
) -> Iterator[Path]:
    yield root
    if category == "desktop":
        if app != "Codex":
            return
        root = root / "Partitions"
        pattern = r"[A-Za-z0-9_-]{1,128}"
    else:
        pattern = r"Default|Profile [1-9][0-9]*"
    with suppress(FileNotFoundError), clean._folder(root, markers) as fd:
        for name in budget.names(fd):
            if re.fullmatch(pattern, name):
                yield root / name


def _scope(state: DahriAppState) -> SacredFences:
    # The broad *default* fence would also block every approved Electron store.
    # Keep explicit prefixes, including any configured Application Support fence.
    fences = state.config.sacred_fences
    if "blocked_prefixes" in fences.model_fields_set:
        return fences
    prefixes = tuple(p for p in fences.blocked_prefixes if p != "~/Library/Application Support")
    return fences.model_copy(update={"blocked_prefixes": prefixes})


class Protected(ValueError):
    """An explicit fence takes precedence over app state and storage format."""


def _validate_path(state: DahriAppState, fences: SacredFences, path: Path) -> None:
    if (
        clean._protected(state, path, fences=fences)
        or overlaps_agent_data(path)
        or state.config.data_dir.is_relative_to(path)
    ):
        raise Protected


# Chromium net/disk_cache/simple: fake index v9, real index v9, dense entries v5.
# Only read bounded headers, cache keys and footers. Never persist keys or URLs.
SIMPLE_MAGIC = 0xFCFB6D1BA7725C30


def _read(fd: int, file: clean.File, length: int, offset: int = 0) -> bytes:
    handle = os.open(file.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        st = os.fstat(handle)
        if (st.st_dev, st.st_ino) != (file.device, file.inode):
            raise ValueError
        data = os.pread(handle, length, offset)
        if len(data) != length:
            raise ValueError
        return data
    finally:
        os.close(handle)


def _entry_key(fd: int, file: clean.File, http: bool, digest: str) -> bytes:
    magic, version, size = struct.unpack("<QII", _read(fd, file, 16))
    if (magic, version) != (SIMPLE_MAGIC, 5) or not 0 < size <= 65536 or file.size < 24 + size:
        raise ValueError
    key = _read(fd, file, size, 24)
    if hashlib.sha1(key).digest()[:8][::-1].hex() != digest:
        raise ValueError
    if http and not re.fullmatch(rb"[0-9]+/[0-9]+/(?:_dk_[^\r\n]* )?https?://\S+", key):
        raise ValueError
    return key


def _entry(fd: int, file: clean.File, http: bool) -> None:
    key = _entry_key(fd, file, http, file.name[:16])
    if file.size < 48 + len(key):
        raise ValueError
    if _read(fd, file, 8, file.size - 24) != struct.pack("<Q", 0xF4FA6F45970D41D8):
        raise ValueError


def _retired_http(fd: int, file: clean.File, hashes: set[str]) -> None:
    # A POST during an outstanding GET can retire a simple-cache entry before
    # its body arrives. Accept only the two reproduced states, never a fragment.
    match = re.fullmatch(r"todelete_([a-f0-9]{16})_0_1", file.name)
    if not match or match[1] in hashes or file.size > 1024**2:
        raise ValueError
    key = _entry_key(fd, file, True, match[1])
    offset = 24 + len(key)
    if file.size == offset:
        return
    # Body, stream 1 footer, metadata, key SHA-256, stream 0 footer.
    if file.size < offset + 80:
        raise ValueError
    data = _read(fd, file, file.size - offset, offset)
    eof = 0xF4FA6F45970D41D8
    magic, flags, crc, size, pad = struct.unpack_from("<QIIII", data, -24)
    if (magic, flags, pad) != (eof, 3, 0) or not 0 < size <= len(data) - 80:
        raise ValueError
    if data[-56:-24] != hashlib.sha256(key).digest() or zlib.crc32(data[-56 - size : -56]) != crc:
        raise ValueError
    body_crc = zlib.crc32(data[: -80 - size])
    if struct.unpack_from("<QIIII", data, -80 - size) != (eof, 1, body_crc, 0, 0):
        raise ValueError


def _index(fd: int, file: clean.File, hashes: set[str]) -> None:
    if file.size != 48 + len(hashes) * 24:
        raise ValueError
    data = _read(fd, file, file.size)
    header = struct.unpack_from("<II8sIQ", data)
    if header != (file.size - 8, zlib.crc32(data[8:]), b"oy retne", 9, len(hashes)):
        raise ValueError
    if {data[i : i + 8][::-1].hex() for i in range(40, file.size - 8, 24)} != hashes:
        raise ValueError


def _block(fd: int, file: clean.File) -> None:
    # Chromium blockfile v3 with the four standard v2 data files only. External
    # f_* blobs have no identifying header, so exclude such stores in full.
    if file.name == "index":
        if file.size != 262512 or _read(fd, file, 8) != struct.pack("<II", 0xC103CAC3, 0x30000):
            raise ValueError
        return
    n = int(file.name[-1])
    size = (36, 256, 1024, 4096)[n]
    header = struct.unpack("<IIHHI", _read(fd, file, 16))
    if header != (0xC104CAC3, 0x20000, n, 0, size) or file.size < 8192 or (file.size - 8192) % size:
        raise ValueError


def _snapshot(
    state: DahriAppState,
    path: Path,
    label: str,
    category: str,
    commands: tuple[str, ...],
    budget: Budget,
    *,
    claimed: Path | None = None,
) -> Store:
    fences = _scope(state)
    markers = fences.workspace_marker_files + LOCKS
    if time.monotonic() >= budget.deadline:
        raise TimeoutError
    _validate_path(state, fences, path)
    root = claimed or path
    files = []
    nested = None
    with clean._folder(root, markers) as fd:
        identity = _identity(fd)
        names = budget.names(fd)
        blocks = names == ["data_0", "data_1", "data_2", "data_3", "index"]
        if blocks:
            if category != "graphics":
                raise ValueError
        else:
            if "index" not in names or "index-dir" not in names:
                raise ValueError
            names.remove("index-dir")
        hashes = {n[:16] for n in names if re.fullmatch(r"[a-f0-9]{16}_0", n)}
        for name in names:
            if time.monotonic() >= budget.deadline:
                raise TimeoutError
            _validate_path(state, fences, path / name)
            file = clean.File.read(fd, name, recent=True)
            if file.device != identity[0]:
                raise ValueError
            if blocks:
                _block(fd, file)
            elif name == "index":
                if file.size != 24 or _read(fd, file, 12) != struct.pack("<QI", SIMPLE_MAGIC, 9):
                    raise ValueError
            elif re.fullmatch(r"[a-f0-9]{16}_[01]", name) and name[:16] in hashes:
                _entry(fd, file, path.name == "Cache_Data")
            elif path == Path.home() / "Library/Application Support/Claude" / HTTP:
                _retired_http(fd, file, hashes)
            else:
                raise ValueError
            files.append(file)
        if not blocks:
            _validate_path(state, fences, path / "index-dir/the-real-index")
            with clean._folder(root / "index-dir", markers) as index_fd:
                nested = _identity(index_fd)
                if budget.names(index_fd) != ["the-real-index"]:
                    raise ValueError
                index = clean.File.read(index_fd, "the-real-index", recent=True)
                if index.device != identity[0]:
                    raise ValueError
                _index(index_fd, index, hashes)
                files.append(index)
        if _identity(fd) != identity:
            raise ValueError
    return Store(label, commands, path, tuple(files), category, identity, nested)


def _profile_status(profile: Path, workspace: tuple[str, ...]) -> Reason | None:
    # Caches and Application Support share a lock even for non-default profiles.
    library = Path.home() / "Library"
    locations = [profile]
    if profile.is_relative_to(library / "Caches"):
        locations.append(library / "Application Support" / profile.relative_to(library / "Caches"))
    for path in locations:
        try:
            with clean._folder(path, workspace + LOCKS):
                pass
        except FileNotFoundError:
            continue
        except ValueError:
            # Distinguish a lock from a workspace marker or unsafe owner.
            try:
                with clean._folder(path, workspace):
                    return "locked"
            except FileNotFoundError:
                # An ancestor lock can precede a missing mirrored profile.
                return "locked"
            except ValueError:
                return "protected"
    return None


def scan(state: DahriAppState, notes: Notes | None = None) -> tuple[list[Store], bool]:
    stores: list[Store] = []
    budget = Budget(time.monotonic() + 3)
    partial = False
    excluded: dict[tuple[str, Reason], list[Path]] = {}
    probe = None
    fences = _scope(state)
    workspace = fences.workspace_marker_files
    for app, commands, root, category, paths in _roots(Path.home() / "Library"):
        try:
            with clean._folder(root, workspace):
                pass
            if probe is None:
                probe = state.handle_guard.probe()
            owner: Reason | None = None
            if not probe.complete or probe.state != "direct":
                owner = "incomplete"
                partial = True
            elif _owner_busy(probe, commands, root, workspace):
                owner = "busy"
            if owner and notes is None:
                continue
            for profile in _profiles(root, app, category, workspace, budget):
                reason = owner or _profile_status(profile, workspace)
                candidates: tuple[str, ...]
                if category == "browser" and profile == root:
                    candidates = SHADERS if "ShaderCache" in paths else ()
                else:
                    candidates = paths
                for relative in candidates:
                    path = profile / relative
                    kind = "코드" if relative in CODE else "HTTP" if relative == HTTP else "그래픽"
                    try:
                        if reason:
                            _validate_path(state, fences, path)
                            excluded.setdefault((app, reason), []).append(path)
                            continue
                        stores.append(
                            _snapshot(
                                state,
                                path,
                                f"{app} · {kind}",
                                category if relative == HTTP else "graphics",
                                commands,
                                budget,
                            )
                        )
                    except FileNotFoundError:
                        continue
                    except Protected:
                        excluded.setdefault((app, "protected"), []).append(path)
                    except ValueError:
                        excluded.setdefault((app, "format"), []).append(path)
                    except TimeoutError:
                        raise
                    except OSError:
                        partial = True
                        if notes is not None:
                            notes.add(app, "incomplete")
        except FileNotFoundError:
            continue
        except ValueError:
            if notes is not None:
                notes.add(app, "protected")
        except OSError as exc:
            partial = True
            if notes is not None:
                notes.add(app, "incomplete")
            if isinstance(exc, TimeoutError):
                break
    if notes is not None:
        # Keep optional size measurement outside the budget for verifying idle stores.
        deadline = time.monotonic() + 6
        for (app, reason), roots in sorted(excluded.items(), key=lambda pair: len(pair[1])):
            size = occupied(roots, deadline, limit=175000)
            if size is None:
                partial = True
                notes.add(app, "incomplete")
            if size != 0:
                notes.add(app, reason, size)
    return stores, partial


@dataclass
class Removal:
    count: int = 0
    size: int = 0
    interrupted: bool = False
    unrestored: bool = False


def _require_absent(parent: int, name: str) -> None:
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise ValueError


def _remove_empty(parent: int, name: str, identity: tuple[int, int, int]) -> None:
    actual = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if (actual.st_dev, actual.st_ino) != identity[:2]:
        raise ValueError
    os.rmdir(name, dir_fd=parent)


@contextmanager
def claim_store(parent: int, path: Path, result: Removal) -> Iterator[Path]:
    """Temporarily isolate an approved store. Never overwrite a new store on rollback."""
    hidden = path.with_name(".dahri-clean-" + secrets.token_hex(16))
    clean._rename_exclusive(parent, path.name, hidden.name)
    try:
        yield hidden
    except BaseException as exc:
        result.interrupted = result.count > 0
        result.unrestored = isinstance(exc, clean.RestoreFailed)
        try:
            clean._rename_exclusive(parent, hidden.name, path.name)
        except OSError:
            result.unrestored = True
        raise


def remove(state: DahriAppState, store: Store, probe: HandleProbeResult) -> Removal:
    result = Removal()
    path = store.directory
    markers = state.config.sacred_fences.workspace_marker_files + LOCKS
    try:
        if _owner_busy(probe, store.commands, path, markers):
            return result
        with clean._folder(path.parent, markers) as parent:
            with clean._folder(path, markers) as original:
                if _identity(original) != store.identity:
                    return result
            with claim_store(parent, path, result) as hidden:
                probe = state.handle_guard.probe(force=True)
                if _owner_busy(probe, store.commands, path, markers) or _busy(
                    probe, store.commands, hidden
                ):
                    raise ValueError
                # Compare the entire claimed store before touching even the first file.
                current = _snapshot(
                    state,
                    path,
                    store.label,
                    store.category,
                    store.commands,
                    Budget(time.monotonic() + 3),
                    claimed=hidden,
                )
                if current != store:
                    raise ValueError
                with clean._folder(hidden, markers) as fd:
                    if _identity(fd) != store.identity:
                        raise ValueError
                    for file in store.files:
                        _require_absent(parent, path.name)
                        if file.name == "the-real-index":
                            with clean._folder(hidden / "index-dir", markers) as nested_fd:
                                if _identity(nested_fd) != store.nested:
                                    raise ValueError
                                clean._delete_verified(nested_fd, file, recent=True)
                        else:
                            clean._delete_verified(fd, file, recent=True)
                        result.count += 1
                        result.size += file.size
                    if store.nested:
                        _remove_empty(fd, "index-dir", store.nested)
                _remove_empty(parent, hidden.name, store.identity)

    except (OSError, ValueError):
        pass
    return result
