"""A separately approved, exact duplicate of an installed Ollama release.

Ollama v0.40.25 app/updater/updater_darwin.go treats *any* staged ZIP as
pending. Only a newer, complete installation of those very bytes can make a
download redundant. backup/ and upgraded indicate unfinished post-upgrade work.
"""

from __future__ import annotations

import hashlib
import os
import plistlib
import re
import stat
import subprocess
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel

from dahri_core.errors import PolicyDeniedError
from dahri_core.maintenance import clean_now as clean
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.ports.platform import SF_DATALESS
from dahri_core.steward.agent_paths import overlaps_agent_data
from dahri_core.storage.exclusions import is_sacred_protected, matches_upcoming_deadline

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

_APP = Path("/Applications/Ollama.app")
ARCHIVE_NAME = "Ollama-darwin.zip"
STAGE_ID = r"[0-9a-f]{64}"
_LABEL = "Ollama 설치 파일"
# No outbound requests from Home. Refresh from the published sizes and SHA-256
# at api.github.com/repos/ollama/ollama/releases/tags/v{version} and check HEAD
# at https://github.com/ollama/ollama/releases/download/v{version}/Ollama-darwin.zip
# before renewing. Unsupported or stale release evidence grants no permission.
_CHECKED = date(2026, 12, 21)
_RELEASES = {
    236667483: ("0.40.22", "5e6a73767627f0acf6df31e3b53382507d334ef070b7ddce8a21ab1c8508f14f"),
    237542370: ("0.40.23", "71f42a24f409284e9ed0e5c6820e61177e63249884bb15a53abacb701a5b4338"),
    238246178: ("0.40.24", "7f807c95fc0cbe77c72addc94354777c87bb7db5490073bd7bb8eef344239e69"),
    238525777: ("0.40.25", "f5aef5fd69ab8da5d075bff558caaae58f663cc10894e7ca1f5ce854aa765c2d"),
}
_UNVERIFIED = (
    OSError,
    ValueError,
    subprocess.SubprocessError,
    zipfile.BadZipFile,
    plistlib.InvalidFileException,
    KeyError,
    EOFError,
    zlib.error,
)


class UpdatePreview(BaseModel):
    token: str
    version: str
    bytes: int


def _only_child(fd: int) -> str:
    with os.scandir(fd) as children:
        item = next(children, None)
        if item is None or next(children, None) is not None:
            raise ValueError
        return item.name


@dataclass(frozen=True)
class _Stage:
    folder: Path
    file: clean.File
    identities: tuple[tuple[int, int], ...]


@contextmanager
def _staged(state: DahriAppState) -> Iterator[tuple[int, _Stage]]:
    # Do not change global Ollama protection. The sole exception is this one
    # fixed leaf under an otherwise empty staging tree, never a client path.
    root = Path.home() / "Library/Caches/ollama"
    cfg = state.config
    markers = cfg.sacred_fences.workspace_marker_files
    if clean._protected(state, root.parent) or overlaps_agent_data(root):
        raise ValueError
    with clean._folder(root, markers) as base, clean._folder(root / "updates", markers) as updates:
        if _only_child(base) != "updates":
            raise ValueError
        name = _only_child(updates)
        if not re.fullmatch(STAGE_ID, name):
            raise ValueError
        folder = root / "updates" / name
        path = folder / ARCHIVE_NAME
        if (
            is_sacred_protected(path, cfg.sacred_fences)
            or path.is_relative_to(cfg.data_dir)
            or matches_upcoming_deadline(path, cfg.deadlines)[0]
        ):
            raise ValueError
        with clean._folder(folder, markers) as fd:
            if _only_child(fd) != ARCHIVE_NAME:
                raise ValueError
            infos = (os.fstat(handle) for handle in (base, updates, fd))
            yield (
                fd,
                _Stage(
                    folder,
                    clean.File.read(fd, ARCHIVE_NAME, recent=True),
                    tuple((info.st_ino, info.st_ctime_ns) for info in infos),
                ),
            )


def _idle(state: DahriAppState) -> None:
    check = state.handle_guard.probe(force=True)
    roots = (str(Path.home() / "Library/Caches/ollama").casefold(), str(_APP).casefold())
    if (
        not check.complete
        or check.state != "direct"
        or any(
            "ollama" in cmd.casefold() or cmd.casefold() == "squirrel"
            for cmd in check.running_commands
        )
        or any(
            p.casefold() == root or p.casefold().startswith(root + "/")
            for p in check.open_paths
            for root in roots
        )
    ):
        raise ValueError


def _verify_signature() -> None:
    requirement = (
        'anchor apple generic and identifier "com.electron.ollama" '
        'and certificate leaf[subject.OU] = "3MU9H2V9Y9"'
    )
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", "--deep", "-R=" + requirement, str(_APP)],
        check=True,
        timeout=8,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={"PATH": "/usr/bin:/bin"},
    )


def _bundle(file: clean.File, archive: zipfile.ZipFile | None = None) -> str:
    # The updater installs into a new bundle directory. A separate, older app
    # might still need the same ZIP, even if /Applications/Ollama.app matches.
    for directory in (_APP.parent, Path.home() / "Applications"):
        try:
            with os.scandir(directory) as apps:
                for entry in apps:
                    if (
                        re.fullmatch(r"ollama.*\.app", entry.name, re.I)
                        and Path(entry.path) != _APP
                    ):
                        raise ValueError
        except FileNotFoundError:
            continue
    records: list[tuple[str, int, int, int, int, int]] = []
    remaining = set(archive.namelist()) if archive else set()

    def visit(path: Path) -> None:
        name = path.relative_to(_APP.parent).as_posix()
        info = path.lstat()
        if (
            len(records) >= 512
            or name.count("/") > 12
            or getattr(info, "st_flags", 0) & SF_DATALESS
            or (not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o002)
            or info.st_uid not in (os.getuid(), 0)
        ):
            raise ValueError
        records.append(
            (name, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        )
        if name == "Ollama.app/Contents/MacOS/Ollama" and not info.st_mode & stat.S_IXUSR:
            raise ValueError
        if name in ("Ollama.app", "Ollama.app/Contents/MacOS/Ollama"):
            born = getattr(info, "st_birthtime", 0) * 1e9
            if born <= max(file.modified, file.changed):
                raise ValueError
        if stat.S_ISDIR(info.st_mode):
            if archive:
                remaining.remove(name + "/")
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW_ANY)
            try:
                with os.scandir(fd) as children:
                    for child in children:
                        visit(path / child.name)
            finally:
                os.close(fd)
            return
        if not archive:
            return
        remaining.remove(name)
        member = archive.getinfo(name)
        if stat.S_ISLNK(member.external_attr >> 16):
            if not stat.S_ISLNK(info.st_mode) or os.fsencode(os.readlink(path)) != archive.read(
                member
            ):
                raise ValueError
            return
        if not stat.S_ISREG(info.st_mode) or info.st_size != member.file_size or info.st_nlink != 1:
            raise ValueError
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW_ANY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as actual, archive.open(member) as expected:
            if not os.path.samestat(os.fstat(fd), info):
                raise ValueError
            while chunk := expected.read(1024 * 1024):
                if actual.read(len(chunk)) != chunk:
                    raise ValueError

    visit(_APP)
    if remaining:
        raise ValueError
    return hashlib.sha256(os.fsencode(repr(sorted(records)))).hexdigest()


@contextmanager
def _candidate(state: DahriAppState) -> Iterator[tuple[int, clean.File, str, str]]:
    today = state.steward_service.clock.now().astimezone(UTC).date()
    if not 0 <= (today - _CHECKED).days < 30:
        raise ValueError
    with _staged(state) as (_, staged):
        file = staged.file
        version, digest = _RELEASES[file.size]
    _idle(state)
    with _staged(state) as (fd, current):
        if staged != current:
            raise ValueError
        handle = os.open(ARCHIVE_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(handle, "rb") as stream:
            if (
                os.fstat(handle).st_ino != file.inode
                or hashlib.file_digest(stream, "sha256").hexdigest() != digest
            ):
                raise ValueError
            with zipfile.ZipFile(stream) as archive:
                meta = plistlib.loads(archive.read("Ollama.app/Contents/Info.plist"))
                if (
                    meta["CFBundleIdentifier"] != "com.electron.ollama"
                    or meta["CFBundleExecutable"] != "Ollama"
                    or meta["CFBundleVersion"] != version
                    or meta["CFBundleShortVersionString"] != version
                ):
                    raise ValueError
                stamp = _bundle(file, archive)
    _verify_signature()
    # Re-probe after the expensive byte comparisons, with our descriptors closed.
    if stamp != _bundle(file):
        raise ValueError
    _idle(state)
    with _staged(state) as (fd, current):
        if staged != current:
            raise ValueError
        key = hashlib.sha256(os.fsencode(repr((staged, stamp, digest)))).hexdigest()
        yield fd, file, version, key


def preview(state: DahriAppState) -> UpdatePreview | None:
    try:
        with _candidate(state) as (_, file, version, key):
            size = file.size
    except _UNVERIFIED:
        return None
    plan, grant = state.maintenance_plans.create_plan(
        domain="clean",
        scan_status="complete",
        target_paths=[key],
        payload={"ollama_update_v1": key},
        total_bytes=size,
    )
    return UpdatePreview(token=f"{plan}.{grant.token}", version=version, bytes=size)


def run(state: DahriAppState, req: clean.CleanNowRun) -> clean.CleanNowResult:
    plan, _, secret = req.token.partition(".")
    claimed = state.maintenance_plans.claim_approval_token(
        plan_id=plan, domain="clean", approval_token=secret
    )
    approved = claimed["payload"].get("ollama_update_v1")
    if not approved:
        raise PolicyDeniedError("Ollama 설치 파일을 다시 확인하세요.")
    deleted = unrestored = 0
    delta = None
    try:
        with _candidate(state) as (fd, file, _, key):
            if key != approved:
                raise ValueError
            before = clean._free()
            clean._delete_verified(fd, file, recent=True)
            deleted = file.size
            after = clean._free()
            if before is not None and after is not None:
                delta = after - before
    except clean.RestoreFailed:
        unrestored = 1
    except _UNVERIFIED:
        pass
    result = clean.CleanNowResult(
        deleted_groups=[clean.CacheSummary(label=_LABEL, count=1, bytes=deleted)]
        if deleted
        else [],
        deleted_count=int(bool(deleted)),
        deleted_bytes=deleted,
        skipped_count=int(not (deleted or unrestored)),
        unrestored_files=unrestored,
        free_delta_bytes=delta,
    )
    state.maintenance_plans.record_audit_entry(
        plan_id=plan,
        domain="clean",
        action_id="ollama_update",
        target_path=_LABEL,
        outcome="attention" if unrestored else "applied" if deleted else "skipped",
        detail=result.model_dump(),
    )
    publish_maintenance_ledger_committed(state, domain="clean", plan_id=plan)
    return result
