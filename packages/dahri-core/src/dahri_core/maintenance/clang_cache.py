"""Apple ModuleCache. Approve whole Clang contexts and individual Swift references."""

from __future__ import annotations

import os
import pwd
import re
import stat
import struct
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dahri_core.maintenance import app_caches as stores
from dahri_core.maintenance import clean_now as clean
from dahri_core.maintenance import swift_reference
from dahri_core.maintenance.cache_notes import Notes
from dahri_core.maintenance.handle_guard import HandleProbeResult
from dahri_core.ports.platform import SF_DATALESS
from dahri_core.steward.agent_paths import overlaps_agent_data

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

BUILDERS = (
    "clang",
    "clang++",
    "clangd",
    "clang-scan-deps",
    "swift",
    "swiftc",
    "swift-frontend",
    "swift-build",
    "swift-driver",
    "swift-build-tool",
    "swift-package",
    "swift-test",
    "sourcekit-lsp",
    "xcode",
    "xcodebuild",
    "xcbuildservice",
    "make",
    "ninja",
    "cmake",
)


class Protected(ValueError):
    pass


class Locked(ValueError):
    pass


def _check_locks(names: list[str]) -> None:
    if any(name.lower() == "lock" or ".lock" in name.lower() for name in names):
        raise Locked


@dataclass(frozen=True)
class Context(clean.Entry):
    identity: tuple[int, int, int]


@dataclass(frozen=True)
class SwiftReference(clean.Entry):
    parent: tuple[int, int]
    tools: swift_reference.Toolchain


def _user_cache() -> Path | None:
    # A temporary or redirected HOME must never grant access to the login user's cache.
    if sys.platform != "darwin" or Path.home() != Path(pwd.getpwuid(os.getuid()).pw_dir):
        return None
    result = subprocess.run(
        ["/usr/bin/getconf", "DARWIN_USER_CACHE_DIR"],
        env={},
        timeout=1,
        capture_output=True,
        check=True,
        text=True,
    )
    name = result.stdout.strip()
    if not re.fullmatch(r"/var/folders/[a-z0-9_]{2}/[a-z0-9_]+/C/?", name):
        raise ValueError
    return Path("/private" + name)


@contextmanager
def _folder(state: DahriAppState, path: Path, device: int | None = None) -> Iterator[int]:
    if clean._protected(state, path) or clean._protected(
        state, Path(str(path).removeprefix("/private"))
    ):
        raise Protected
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW_ANY)
    try:
        info = os.fstat(fd)
        if (
            info.st_uid != os.getuid()
            or (device is not None and info.st_dev != device)
            or info.st_mode & 0o022
            or getattr(info, "st_flags", 0) & SF_DATALESS
        ):
            raise Protected
        for marker in (".git", *state.config.sacred_fences.workspace_marker_files):
            try:
                os.stat(marker, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise Protected
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _root(state: DahriAppState, cache: Path) -> Iterator[int]:
    path = cache / "clang/ModuleCache"
    if overlaps_agent_data(path) or state.config.data_dir.is_relative_to(path):
        raise Protected
    with _folder(state, cache) as base:
        device = os.fstat(base).st_dev
        with _folder(state, cache / "clang", device), _folder(state, path, device) as parent:
            yield parent


_DEVELOPER = Path("/Applications/Xcode.app/Contents/Developer")
_INPUT_ROOTS = {
    _DEVELOPER / "Platforms/MacOSX.platform/Developer/SDKs": 0,
    _DEVELOPER / "Toolchains/XcodeDefault.xctoolchain/usr/lib": 0,
}


@dataclass
class _Bits:
    data: bytes
    pos: int

    def take(self, width: int) -> int:
        start, shift = divmod(self.pos, 8)
        self.pos += width
        if self.pos > len(self.data) * 8:
            raise ValueError
        return (int.from_bytes(self.data[start : start + 5], "little") >> shift) & (
            (1 << width) - 1
        )

    def vbr(self, width: int) -> int:
        more = 1 << (width - 1)
        result = 0
        for shift in range(0, 64, width - 1):
            part = self.take(width)
            result |= (part & (more - 1)) << shift
            if part < more:
                return result
        raise ValueError

    def blob(self) -> Path:
        size = self.vbr(6)
        start = (self.pos + 31) // 32 * 4
        if not 0 < size <= 1024 or start + size > len(self.data):
            raise ValueError
        self.pos = (start + size + 3) // 4 * 32
        name = self.data[start : start + size].decode()
        if "\0" in name or ".." in name.split("/"):
            raise ValueError
        return Path(name)


def _inputs(control: bytes, directory: int) -> Iterator[tuple[Path, int, int]]:
    # Apple Clang 21 MODULE_DIRECTORY followed later by INPUT_FILES. Only
    # accept the known abbreviation definitions for INPUT_FILE and its hash.
    module = _Bits(control, directory * 8)
    if module.take(28) != 0x3504442:
        raise ValueError
    base = module.blob()
    tag = bytes.fromhex("a206902146504890204102c1a0320a081402")
    start = control.index(tag)
    if (
        not base.is_absolute()
        or start * 8 < module.pos + 64
        or start % 4
        or control[start - 8 : start - 4] != b"A\0\0\0"
        or control.count(tag) != 1
    ):
        raise ValueError
    end = start + 4 * int.from_bytes(control[start - 4 : start], "little")
    if end > len(control):
        raise ValueError
    bits = _Bits(control[start:end], len(tag) * 8)
    if bits.take(6) != 5:
        raise ValueError
    first = bits.pos
    offsets = bytearray()
    has_map = False
    while True:
        offset = bits.pos - first
        code = bits.take(4)
        if code == 0:
            break
        if code != 4 or len(offsets) >= 8192 * 8 or bits.vbr(6) != len(offsets) // 8 + 1:
            raise ValueError
        offsets.extend(offset.to_bytes(8, "little"))
        size, modified, flags = bits.vbr(12), bits.vbr(32), bits.take(4)
        length = bits.vbr(16)
        path = bits.blob()
        if (
            flags & 3  # overridden or transient
            or length != len(os.fsencode(path))
            or bits.take(4) != 5
            or bits.take(32)
            or bits.take(32)  # only timestamp-validated inputs
        ):
            raise ValueError
        has_map |= flags == 12 and path.suffix == ".modulemap"
        yield base / path, size, modified
    # Verify all record boundaries against Clang's INPUT_FILE_OFFSETS table.
    if (
        not has_map
        or (bits.pos + 31) // 32 * 4 != len(bits.data)
        or len(control) - end - len(offsets) not in (12, 16)
        or not control.endswith(offsets + bytes(4))
    ):
        raise ValueError


def _proof(path: Path) -> clean.File:
    # System frameworks use SDK and Versions/Current aliases. Confine
    # resolved parents to the same trusted tree, never read source bytes.
    if path.suffix not in (".modulemap", ".h", ".apinotes") and path.name != "SDKSettings.json":
        raise Protected
    for root in _INPUT_ROOTS:
        if path.is_relative_to(root):
            break
    else:
        raise Protected
    parent = Path(os.path.realpath(path.parent, strict=True))
    if not parent.is_relative_to(root):
        raise Protected
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW_ANY)
    try:
        info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
    finally:
        os.close(fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != _INPUT_ROOTS[root]
        or info.st_mode & 0o022
        or not info.st_mode & (stat.S_IRUSR if info.st_uid == os.getuid() else stat.S_IROTH)
        or getattr(info, "st_flags", 0) & SF_DATALESS
    ):
        raise Protected
    return clean.File(
        path.name, info.st_ino, info.st_dev, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    )


def _validate_module(
    fd: int,
    file: clean.File,
    path: Path,
    names: set[str],
    proofs: dict[Path, clean.File],
    deadline: float,
) -> None:
    # Apple Clang 21 -gmodules emits a Mach-O object with __CLANG,__clangast.
    # Check the section and its bitstream block lengths, not just the .pcm suffix.
    if not 1024 <= file.size <= 32 * 1024**2:
        raise ValueError
    data = stores._read(fd, file, file.size)
    if data[:16] != struct.pack("<4I", 0xFEEDFACF, 0x0100000C, 0, 1):
        raise ValueError
    section, segment, _, size, start = struct.unpack_from("<16s16sQQI", data, 184)
    if (
        section.rstrip(b"\0") != b"__clangast"
        or segment.rstrip(b"\0") != b"__CLANG"
        or start != 32 + struct.unpack_from("<I", data, 20)[0]
        or start + size > file.size
        or data[start : start + 4] != b"CPCH"
    ):
        raise ValueError
    pos = start + 4
    end = start + size
    control = b""
    # BLOCKINFO, UNHASHED_CONTROL, CONTROL, AST, optional extension.
    for code in (0x801, 0x144D, 0x143D, 0x1421, 0x1049):
        if pos == end and code == 0x1049:
            break
        if pos + 8 > end:
            raise ValueError
        tag, words = struct.unpack_from("<II", data, pos)
        if tag != code or words == 0 or pos + 8 + words * 4 > end:
            raise ValueError
        if code == 0x143D:
            control = data[pos + 8 : pos + 8 + words * 4]
        pos += 8 + words * 4
    module = file.name.split("-")[0].encode()
    if (
        pos != end
        or b"(clang-2100." not in control[:64]
        # The short MODULE_NAME record encodes the blob length at bit 28.
        or len(module) >= 32
        or control[48:56] != struct.pack("<Q", 0x02D03442 | (len(module) << 28))
        or control[56 : 56 + len(module)] != module
        or b"modulemap" not in control
    ):
        raise ValueError
    for source, size, modified in _inputs(control, 56 + (len(module) + 3) // 4 * 4):
        if time.monotonic() >= deadline:
            raise TimeoutError
        if source not in proofs:
            proofs[source] = _proof(source)
        proof = proofs[source]
        if (
            proof.size != size
            or proof.modified // 1_000_000_000 != modified
            or max(proof.modified, proof.changed) > file.modified
        ):
            raise ValueError
    # All imported PCMs must belong to this same approved context.
    references = re.findall(rb"/[A-Za-z0-9_/.-]{1,1024}\.pcm", control)
    if len(references) != control.count(b".pcm"):
        raise ValueError
    for reference in references:
        target = Path(os.fsdecode(reference))
        if target.name not in names or str(target.parent) not in (
            str(path),
            str(path).removeprefix("/private"),
        ):
            raise ValueError


def _snapshot(
    state: DahriAppState, path: Path, fd: int, budget: stores.Budget, *, busy: Notes | None = None
) -> Context | None:
    identity = stores._identity(fd)
    names = budget.names(fd)
    _check_locks(names)
    members = set(names)
    files = []
    proofs: dict[Path, clean.File] = {}
    if not names:
        return None
    allocated = 0
    for name in names:
        if time.monotonic() >= budget.deadline:
            raise TimeoutError
        if clean._protected(state, path / name) or clean._protected(
            state, Path(str(path).removeprefix("/private")) / name
        ):
            raise Protected
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*-[A-Z0-9]{8,13}\.pcm", name):
            raise ValueError
        file = clean.File.read(fd, name, recent=True)
        if file.device != identity[0]:
            raise ValueError
        if busy is not None:
            allocated += os.stat(name, dir_fd=fd, follow_symlinks=False).st_blocks * 512
        else:
            _validate_module(fd, file, path, members, proofs, budget.deadline)
        files.append(file)
    if stores._identity(fd) != identity:
        raise ValueError
    if busy is not None:
        busy.add("Clang", "busy", allocated)
        return None
    return Context("Clang", BUILDERS, path, tuple(files), identity, proofs=tuple(proofs.items()))


def _busy(probe: HandleProbeResult, root: Path) -> bool:
    if any(re.fullmatch(r"clang(?:\+\+)?-[0-9.]+", cmd) for cmd in probe.running_commands):
        return True
    return stores._busy(probe, BUILDERS, root) or stores._busy(
        probe, BUILDERS, Path(str(root).removeprefix("/private"))
    )


def _reference(
    state: DahriAppState,
    fd: int,
    path: Path,
    tools: swift_reference.Toolchain,
    opened: set[str],
) -> SwiftReference:
    if clean._protected(state, path) or clean._protected(
        state, Path(str(path).removeprefix("/private"))
    ):
        raise Protected
    parent = stores._identity(fd)[:2]
    file = clean.File.read(fd, path.name, recent=True)
    if file.device != parent[0] or file.size > 64 * 1024:
        raise ValueError
    proofs = swift_reference.verify(file, stores._read(fd, file, file.size), tools, opened)
    if clean.File.read(fd, path.name, recent=True) != file:
        raise ValueError
    return SwiftReference("Swift", BUILDERS, path.parent, (file,), parent, tools, proofs=proofs)


def _references(
    state: DahriAppState,
    probe: HandleProbeResult,
    root: Path,
    fd: int,
    names: list[str],
    notes: Notes,
    busy: bool,
) -> Iterator[SwiftReference]:
    candidates = []
    for name in names:
        if not name.endswith(".swiftmodule"):
            continue
        if name.startswith("PackageDescription-"):
            notes.add("Swift PackageDescription", "protected")
            continue
        candidates.append(name)
    if not candidates:
        return
    try:
        if busy:
            allocated = sum(
                os.stat(name, dir_fd=fd, follow_symlinks=False).st_blocks * 512
                for name in candidates
            )
            notes.add("Swift", "busy", allocated)
            return
        tools = swift_reference.selected(_DEVELOPER)
    except (ValueError, FileNotFoundError, subprocess.CalledProcessError):
        notes.add("Swift", "unverified")
        return
    except (OSError, subprocess.TimeoutExpired):
        notes.add("Swift", "incomplete")
        return
    opened = {p.casefold() for p in probe.open_paths}
    deadline = time.monotonic() + 2
    for index, name in enumerate(candidates):
        if time.monotonic() >= deadline or index >= clean.MAX_FILES:
            notes.add("Swift", "incomplete")
            return
        try:
            yield _reference(state, fd, root / name, tools, opened)
        except Protected:
            notes.add("Swift", "protected")
        except BlockingIOError:
            notes.add("Swift", "busy")
        except FileNotFoundError:
            notes.add("Swift", "unverified")
        except ValueError:
            notes.add("Swift", "format")
        except OSError:
            notes.add("Swift", "incomplete")


def scan(state: DahriAppState, probe: HandleProbeResult, notes: Notes) -> list[clean.Entry]:
    entries: list[clean.Entry] = []
    budget = stores.Budget(time.monotonic() + 3)
    try:
        cache = _user_cache()
        if cache is None:
            return []
        root = cache / "clang/ModuleCache"
        with _root(state, cache) as parent:
            names = budget.names(parent)
            try:
                _check_locks(names)
            except Locked:
                if any(name.endswith(".swiftmodule") for name in names):
                    notes.add("Swift", "locked")
                raise
            busy = notes if _busy(probe, root) else None
            entries.extend(_references(state, probe, root, parent, names, notes, busy is not None))
            budget.deadline = time.monotonic() + 3
            for name in names:
                if not re.fullmatch(r"[A-Z0-9]{8,13}", name):
                    continue
                path = root / name
                try:
                    with _folder(state, path, os.fstat(parent).st_dev) as fd:
                        context = _snapshot(state, path, fd, budget, busy=busy)
                        if context:
                            entries.append(context)
                except Locked:
                    notes.add("Clang", "locked")
                except Protected:
                    notes.add("Clang", "protected")
                except ValueError:
                    notes.add("Clang", "format")
                except TimeoutError:
                    raise
                except OSError:
                    notes.add("Clang", "incomplete")
    except Locked:
        notes.add("Clang", "locked")
    except Protected:
        notes.add("Clang", "protected")
    except FileNotFoundError:
        pass
    except (KeyError, ValueError, OSError, subprocess.SubprocessError):
        notes.add("Clang", "incomplete")
    return entries


def _remove_reference(
    state: DahriAppState, entry: SwiftReference, probe: HandleProbeResult, cache: Path
) -> stores.Removal:
    result = stores.Removal()
    if entry.directory != cache / "clang/ModuleCache" or _busy(probe, entry.directory):
        return result
    (file,) = entry.files
    tools = swift_reference.selected(_DEVELOPER)
    with _root(state, cache) as fd:
        opened = {p.casefold() for p in probe.open_paths}
        if _reference(state, fd, entry.directory / file.name, tools, opened) != entry:
            return result
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_EXLOCK
        handle = os.open(file.name, flags, dir_fd=fd)
        try:
            _check_locks(stores.Budget(time.monotonic() + 1).names(fd))
            if os.fstat(handle).st_ino == file.inode:
                clean._delete_verified(fd, file, recent=True)
                result.count = 1
                result.size = file.size
        except clean.RestoreFailed:
            result.unrestored = True
        finally:
            os.close(handle)
    return result


def remove(state: DahriAppState, entry: clean.Entry, probe: HandleProbeResult) -> stores.Removal:
    result = stores.Removal()
    path = entry.directory
    try:
        cache = _user_cache()
        if isinstance(entry, SwiftReference) and cache is not None:
            return _remove_reference(state, entry, probe, cache)
        if (
            not isinstance(entry, Context)
            or cache is None
            or path.parent != cache / "clang/ModuleCache"
            or _busy(probe, path.parent)
        ):
            return result
        with _root(state, cache) as parent:
            device = os.fstat(parent).st_dev
            with _folder(state, path, device) as fd:
                if stores._identity(fd) != entry.identity:
                    return result
            with stores.claim_store(parent, path, result) as hidden:
                # Our own parent fd is visible to lsof. Neither child is open here.
                fresh = state.handle_guard.probe(force=True)
                if _busy(fresh, path) or _busy(fresh, hidden):
                    raise ValueError
                budget = stores.Budget(time.monotonic() + 3)
                _check_locks(budget.names(parent))
                with _folder(state, hidden, device) as fd:
                    if _snapshot(state, path, fd, budget) != entry:
                        raise ValueError
                    for file in entry.files:
                        stores._require_absent(parent, path.name)
                        clean._delete_verified(fd, file, recent=True)
                        result.count += 1
                        result.size += file.size
                stores._remove_empty(parent, hidden.name, entry.identity)

    except (KeyError, OSError, ValueError, subprocess.SubprocessError):
        pass
    return result
