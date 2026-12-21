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

from dahri_core.maintenance import chromium_sparse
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
# Bound memory per snapshot, without charging this store to the next profile.
FIRST_PASS_MEMBERS = 25_000
STORE_MAX_MEMBERS = 350_000
BATCH_SIZE = 2048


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

    @property
    def key(self) -> str:
        # Never materialize a multi-megabyte repr of all members for a grant.
        identity = (
            self.label,
            self.commands,
            self.directory,
            self.category,
            self.identity,
            self.nested,
        )
        digest = hashlib.sha256(os.fsencode(repr(identity)))
        for file in self.files:
            digest.update(os.fsencode(repr(file)))
        return digest.hexdigest()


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


def _profiles(root: Path, app: str, category: str, markers: tuple[str, ...]) -> Iterator[Path]:
    yield root
    if category == "desktop":
        if app != "Codex":
            return
        root = root / "Partitions"
        pattern = r"[A-Za-z0-9_-]{1,128}"
    else:
        pattern = r"Default|Profile [1-9][0-9]*"
    # Directory discovery has its own budget, independent of any store scans.
    with suppress(FileNotFoundError):
        with clean._folder(root, markers) as fd:
            names = Budget(time.monotonic() + 3).names(fd)
        for name in names:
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
# Stream sparse payloads for CRCs. Never persist keys, response bytes or URLs.
SIMPLE_MAGIC = 0xFCFB6D1BA7725C30


@contextmanager
def _opened(fd: int, file: clean.File) -> Iterator[int]:
    handle = os.open(file.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        st = os.fstat(handle)
        if (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink) != (
            file.device,
            file.inode,
            file.size,
            file.modified,
            file.changed,
            1,
        ):
            raise ValueError
        yield handle
    finally:
        os.close(handle)


def _read(fd: int, file: clean.File, length: int, offset: int = 0) -> bytes:
    with _opened(fd, file) as handle:
        data = os.pread(handle, length, offset)
        if len(data) != length:
            raise ValueError
        return data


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


def _entry(fd: int, file: clean.File, http: bool, *, paired: bool = False) -> None:
    key = _entry_key(fd, file, http, file.name[:16])
    if file.size < 48 + len(key):
        raise ValueError
    eof = struct.pack("<Q", 0xF4FA6F45970D41D8)
    if _read(fd, file, 8, file.size - 24) != eof:
        raise ValueError
    # A missing sparse file must not turn an empty-body 206 into an ordinary hit.
    if (
        http
        and file.name.endswith("_0")
        and not paired
        and file.size > 72 + len(key)
        and _read(fd, file, 8, 24 + len(key)) == eof
        and (file.size > 1024**2 or chromium_sparse.requires_sparse(_read(fd, file, file.size)))
    ):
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


def _index(fd: int, file: clean.File, hashes: set[str], sparse: dict[str, int]) -> None:
    if file.size != 48 + len(hashes) * 24:
        raise ValueError
    data = _read(fd, file, file.size)
    header = struct.unpack_from("<II8sIQ", data)
    if header != (file.size - 8, zlib.crc32(data[8:]), b"oy retne", 9, len(hashes)):
        raise ValueError
    # Consume each indexed key once. Sparse payloads are charged to their _0,
    # never separate index rows. Check the packed v9 sizes as well as the CRC.
    total = 0
    for i in range(40, file.size - 8, 24):
        digest = data[i : i + 8][::-1].hex()
        if digest not in hashes:
            raise ValueError
        hashes.remove(digest)
        packed = struct.unpack_from("<Q", data, i + 16)[0]
        if packed >> 38 or packed & 0xFC:
            raise ValueError
        charge = packed & ~255
        if digest in sparse and sparse[digest] != charge:
            raise ValueError
        total += charge
    if hashes or (sparse and total != struct.unpack_from("<Q", data, 28)[0]):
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


def _member_fences(fences: SacredFences, path: Path, names: list[str]) -> SacredFences:
    # The whole directory was checked for overlapping agent/data roots.
    # Every member must be a direct, regular, single-link file. Narrow
    # prefix and segment policies to those that can still match a child,
    # retaining per-file glob, protected cache and deadline checks.
    members = set(names)
    return fences.model_copy(
        update={
            "blocked_prefixes": tuple(
                p for p in fences.blocked_prefixes if Path(p).expanduser().parent == path
            ),
            "blocked_path_segments": tuple(
                s for s in fences.blocked_path_segments if Path(s).name in members
            ),
        }
    )


def _snapshot(
    state: DahriAppState,
    path: Path,
    label: str,
    category: str,
    commands: tuple[str, ...],
    *,
    claimed: Path | None = None,
    extended: bool = True,
) -> Store:
    fences = _scope(state)
    markers = fences.workspace_marker_files + LOCKS
    started = time.monotonic()
    members = STORE_MAX_MEMBERS if extended else min(FIRST_PASS_MEMBERS, STORE_MAX_MEMBERS)
    budget = Budget(started + (9 if extended else 3), remaining=members)
    _validate_path(state, fences, path)
    root = claimed or path
    files: list[clean.File] = []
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
        child_fences = _member_fences(fences, path, names)
        sparse: dict[str, int] = {}
        deadline = started + (min(90, 25 + len(names) / 4500) if extended else 3)
        for i, name in enumerate(names):
            # Renew a short slice only after a complete batch. Cap the total as
            # well, so a slow store cannot stall all other apps indefinitely.
            now = time.monotonic()
            if now >= budget.deadline:
                raise TimeoutError
            if i % BATCH_SIZE == 0:
                budget.deadline = min(deadline, now + (6 if extended else 3))
            if clean._protected(state, path / name, fences=child_fences):
                raise Protected
            file = clean.File.read(fd, name, recent=True)
            if file.device != identity[0]:
                raise ValueError
            if blocks:
                _block(fd, file)
            elif name == "index":
                if file.size != 24 or _read(fd, file, 12) != struct.pack("<QI", SIMPLE_MAGIC, 9):
                    raise ValueError
            elif re.fullmatch(r"[a-f0-9]{16}_[01]", name) and name[:16] in hashes:
                paired = i + 1 < len(names) and names[i + 1] == name[:16] + "_s"
                _entry(fd, file, path.name == "Cache_Data", paired=paired)
            elif path.name == "Cache_Data" and re.fullmatch(r"[a-f0-9]{16}_s", name):
                # In sorted order _0 must immediately precede _s. An extra
                # _1 means an unsupported third stream for this response.
                if not files or files[-1].name != name[:16] + "_0" or files[-1].size > 1024**2:
                    raise ValueError
                dense = _read(fd, files[-1], files[-1].size)
                with _opened(fd, file) as handle:
                    sparse[name[:16]] = chromium_sparse.validate(
                        dense, handle, file.size, budget.deadline
                    )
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
                _index(index_fd, index, hashes, sparse)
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


@dataclass(frozen=True)
class _Candidate:
    owner: str
    path: Path
    label: str
    category: str
    commands: tuple[str, ...]


def scan(
    state: DahriAppState, notes: Notes | None = None, *, app: str | None = None
) -> tuple[list[Store], bool]:
    stores: list[Store] = []
    partial = False
    excluded: dict[tuple[str, Reason], list[Path]] = {}
    probe = None
    fences = _scope(state)
    workspace = fences.workspace_marker_files
    deferred: list[_Candidate] = []

    def inspect(item: _Candidate, reason: Reason | None, *, extended: bool = False) -> None:
        nonlocal partial
        try:
            if extended:
                fresh = state.handle_guard.probe(force=True)
                if not fresh.complete or fresh.state != "direct":
                    raise TimeoutError
                if _owner_busy(fresh, item.commands, item.path, workspace):
                    reason = "busy"
                else:
                    reason = _profile_status(item.path, workspace)
            if reason:
                _validate_path(state, fences, item.path)
                excluded.setdefault((item.owner, reason), []).append(item.path)
                return
            stores.append(
                _snapshot(
                    state, item.path, item.label, item.category, item.commands, extended=extended
                )
            )
        except FileNotFoundError:
            if os.path.lexists(item.path) or extended:
                partial = True
                if notes is not None:
                    notes.add(item.owner, "incomplete")
        except Protected:
            excluded.setdefault((item.owner, "protected"), []).append(item.path)
        except ValueError:
            excluded.setdefault((item.owner, "format"), []).append(item.path)
        except OSError as exc:
            # Yield to all remaining profiles before using the bounded second pass.
            if isinstance(exc, TimeoutError) and not extended:
                deferred.append(item)
                return
            partial = True
            if notes is not None:
                notes.add(item.owner, "incomplete")

    for owner_name, commands, root, category, paths in _roots(Path.home() / "Library"):
        if app is not None and owner_name != app:
            continue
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
            for profile in _profiles(root, owner_name, category, workspace):
                reason = owner or _profile_status(profile, workspace)
                if app and reason in ("busy", "locked"):
                    excluded.setdefault((owner_name, reason), [])
                candidates: tuple[str, ...]
                if category == "browser" and profile == root:
                    candidates = SHADERS if "ShaderCache" in paths else ()
                else:
                    candidates = paths
                for relative in candidates:
                    path = profile / relative
                    kind = "코드" if relative in CODE else "HTTP" if relative == HTTP else "그래픽"
                    item = _Candidate(
                        owner_name,
                        path,
                        f"{owner_name} · {kind}",
                        category if relative == HTTP else "graphics",
                        commands,
                    )
                    inspect(item, reason)
        except FileNotFoundError:
            continue
        except ValueError:
            if notes is not None:
                notes.add(owner_name, "protected")
        except OSError:
            partial = True
            if notes is not None:
                notes.add(owner_name, "incomplete")
    for item in deferred:
        inspect(item, None, extended=True)
    if notes is not None:
        # Keep each optional measurement independent of other apps.
        for (owner_name, reason), roots in sorted(excluded.items(), key=lambda pair: len(pair[1])):
            size = occupied(roots, time.monotonic() + 6, limit=STORE_MAX_MEMBERS)
            if size is None:
                partial = True
                notes.add(owner_name, "incomplete")
            if size != 0 or (app and reason in ("busy", "locked")):
                notes.add(owner_name, reason, size)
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
                    claimed=hidden,
                )
                if current != store:
                    raise ValueError
                del current
                expected = store.identity
                for i in range(0, len(store.files), BATCH_SIZE):
                    # Close our own directory FD before lsof. The app may have
                    # relaunched during validation or a previous batch.
                    probe = state.handle_guard.probe(force=True)
                    if _owner_busy(probe, store.commands, path, markers) or _busy(
                        probe, store.commands, hidden
                    ):
                        raise ValueError
                    with clean._folder(hidden, markers) as fd:
                        if _identity(fd) != expected:
                            raise ValueError
                        for file in store.files[i : i + BATCH_SIZE]:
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
                        expected = _identity(fd)
                        if i + BATCH_SIZE >= len(store.files) and store.nested:
                            _remove_empty(fd, "index-dir", store.nested)
                _remove_empty(parent, hidden.name, store.identity)

    except (OSError, ValueError):
        pass
    return result
