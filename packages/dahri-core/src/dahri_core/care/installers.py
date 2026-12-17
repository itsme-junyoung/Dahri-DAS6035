"""Ask about one verified installer at a time. Never mount images or move an app."""

from __future__ import annotations

import asyncio
import hashlib
import os
import plistlib
import stat
import time
from collections.abc import Iterator
from contextlib import suppress
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING
from xml.etree.ElementTree import ParseError
from xml.parsers.expat import ExpatError

from dahri_core.care import installer_macos as mac
from dahri_core.care.types import Proposal, Result, digest
from dahri_core.errors import DahriError, PolicyDeniedError, ToctouAnchorDriftError
from dahri_core.storage.exclusions import SF_DATALESS, classify_and_guard_candidate

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

_UNKNOWN = (OSError, ValueError, TypeError, KeyError, plistlib.InvalidFileException, ParseError, ExpatError)


def _downloads(state: DahriAppState) -> Path | None:
    root = Path.home() / "Downloads"
    if root not in state.config.w3_diagnostic_roots:
        return None
    try:
        if root.resolve(strict=True) != root or not root.is_dir() or (root / ".git").exists():
            return None
        state.policy.validate_diagnostic_root(root, count_children=False)
    except (DahriError, OSError, RuntimeError):
        return None
    return root


def _identity(st: os.stat_result) -> tuple[int, ...]:
    return st.st_dev, st.st_ino, getattr(st, "st_birthtime_ns", 0)


def _anchor(state: DahriAppState, path: Path) -> tuple[os.stat_result, str]:
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size <= 0
            or getattr(st, "st_flags", 0) & SF_DATALESS
            or st.st_dev != path.parent.lstat().st_dev):
        raise ValueError("Unavailable file")
    guard = classify_and_guard_candidate(
        path, entry_kind="file", logical_bytes=st.st_size, private_footprint_bytes=None,
        deadlines=state.config.deadlines, sacred_fences=state.config.sacred_fences,
    )
    if guard.excluded or guard.category != "installer":
        raise ValueError("Protected file")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as file:
        if _identity(os.fstat(file.fileno())) != _identity(st):
            raise ValueError("Replaced file")
        head = file.read(65536)
        if path.suffix.lower() == ".dmg":
            file.seek(-512, os.SEEK_END)
            if file.read(4) != b"koly":
                raise ValueError("Missing disk image trailer")
        elif not head.startswith(b"xar!"):
            raise ValueError("Missing package header")
    return st, digest(str(path), _identity(st), st.st_size, st.st_mtime_ns, st.st_ctime_ns,
                      hashlib.sha256(head).hexdigest())


def _bundle(app: Path) -> tuple[str, str]:
    info = app / "Contents" / "Info.plist"
    if (app.suffix != ".app" or info.resolve(strict=True) != info or not info.is_file()
            or info.stat().st_size > 1_048_576):
        raise ValueError("Invalid application")
    data = plistlib.loads(info.read_bytes())
    identifier, version = data["CFBundleIdentifier"], data["CFBundleVersion"]
    name = data["CFBundleExecutable"]
    if (data["CFBundlePackageType"] != "APPL" or not app.name.isprintable()
            or not all(isinstance(value, str) and value.strip() for value in (identifier, version, name))
            or Path(name).name != name or name == ".."):
        raise ValueError("Incomplete application metadata")
    executable = app / "Contents" / "MacOS" / name
    if (executable.resolve(strict=True) != executable or not executable.is_file()
            or not os.access(executable, os.X_OK)):
        raise ValueError("Missing application executable")
    return identifier, version


def _mounted_app(points: list[Path]) -> str:
    volume, = points
    if volume.parent != mac.VOLUMES or volume.resolve(strict=True) != volume:
        raise ValueError("Unrecognized volume")
    app, = (p for p in volume.iterdir() if p.suffix.lower() in (".app", ".pkg"))
    return digest(_bundle(app)) + ":" + digest(mac.team_id(app))


def _installed_image(path: Path, observed: str | None) -> tuple[Path, str]:
    event = None if observed else mac.download_event(path)
    if not observed and not event:
        raise ValueError("No image evidence")
    identity, _, team = (observed or "").partition(":")
    matches = []
    for root in {mac.APPLICATIONS, Path.home() / "Applications"}:
        if not root.is_dir() or root.resolve() != root:
            continue
        for app in root.iterdir():
            if app.suffix != ".app" or app.is_symlink():
                continue
            try:
                if observed:
                    bundle = _bundle(app)
                    if digest(bundle) != identity or digest(mac.team_id(app)) != team:
                        continue
                else:
                    if mac.download_event(app) != event:
                        continue
                    bundle = _bundle(app)
                matches.append((app, digest(observed or event, bundle)))
            except _UNKNOWN:
                continue
    match, = matches
    return match


def _member(path: Path) -> str:
    return digest("installer", str(path))


def _candidates(
    state: DahriAppState, *, scan: bool, selected: Proposal | None = None,
) -> Iterator[tuple[Proposal, Path, str]]:
    root = _downloads(state)
    if root is None:
        return
    try:
        # A stored name digest narrows the work. The full proof must still match.
        candidates = (p for p in root.iterdir() if p.suffix.lower() in (".dmg", ".pkg")
                      and not p.name.startswith(".") and p.name.isprintable()
                      and (selected is None or selected.members == [_member(p)]))
        paths = sorted(islice(candidates, 20))
        directory = _identity(root.lstat())
    except OSError:
        return
    deadline = time.monotonic() + 10
    mounted = None
    if any(path.suffix.lower() == ".dmg" for path in paths):
        # An unavailable or incomplete mount table invalidates every DMG offer.
        with suppress(*_UNKNOWN):
            mounted = mac.attached_images()
    for path in paths:
        if time.monotonic() >= deadline:
            break
        ext = path.suffix.lower()
        try:
            st, anchor = _anchor(state, path)
            if ext == ".dmg":
                if mounted is None:
                    continue
                points = mounted.get((st.st_dev, st.st_ino))
                if points is not None:
                    if scan:
                        evidence = _mounted_app(points)
                        if _anchor(state, path)[1] == anchor:
                            with state.db.write_transaction() as conn:
                                conn.execute("INSERT OR REPLACE INTO mac_care_images VALUES (?, ?)",
                                             (anchor, evidence))
                    continue
                with state.db.read_connection() as conn:
                    row = conn.execute("SELECT evidence FROM mac_care_images WHERE anchor=?",
                                       (anchor,)).fetchone()
                app, evidence = _installed_image(path, row[0] if row else None)
                reason = f"앱을 이미 설치했어요. 다운로드 폴더에 ‘{path.name}’ 설치 파일이 남아 있어요."
            else:
                app, identifier, build, pkg_id, version = mac.package_receipt(path)
                if _bundle(app) != (identifier, build):
                    continue
                evidence = digest(identifier, build, pkg_id, version)
                reason = f"패키지 설치 기록과 앱 정보를 대조했어요. 다운로드 폴더에 ‘{path.name}’ 설치 파일이 남아 있어요."
            proposal = Proposal(
                kind="installer", label=f"{ext[1:].upper()} 설치 파일 1개",
                title=f"{app.stem} 설치 파일을 휴지통으로 옮길까요?",
                reason=reason, details=[f"다운로드/{path.name} → 휴지통"],
                members=[_member(path)],
                action="휴지통으로 이동", scope_label=f"다운로드 폴더의 {ext[1:].upper()} 설치 파일을 확인해요.",
                scope=digest("installer", str(root), directory, ext),
                proof=digest(anchor, str(app), _identity(app.lstat()), evidence, "trash"),
            )
            yield proposal, path, anchor
        except _UNKNOWN:
            continue


async def discover(state: DahriAppState, *, scan: bool = False) -> list[Proposal]:
    return await asyncio.to_thread(lambda: [p for p, _, _ in _candidates(state, scan=scan)])


def _move(state: DahriAppState, proposal: Proposal) -> Result:
    for current, path, anchor in _candidates(state, scan=False, selected=proposal):
        if current != proposal:
            continue
        try:
            if _downloads(state) != path.parent:
                break
            before, fresh = _anchor(state, path)
            if fresh != anchor:
                break
            if path.suffix.lower() == ".dmg" and (before.st_dev, before.st_ino) in mac.attached_images():
                break
            destination = state.platform.trash_installer(path, expected=before)
            if destination.parent != Path.home() / ".Trash":
                break
            after = destination.lstat()
            if (not stat.S_ISREG(after.st_mode)
                    or _identity(before) != _identity(after) or before.st_size != after.st_size
                    or before.st_mtime_ns != after.st_mtime_ns):
                break
            try:
                path.lstat()
            except FileNotFoundError:
                return Result(message="설치 파일을 휴지통으로 옮겼어요. Finder에서 복원할 수 있어요.")
        except _UNKNOWN:
            break
    raise ToctouAnchorDriftError("설치 파일의 상태를 확인할 수 없어요. 다운로드 폴더와 휴지통을 확인해 주세요.")


async def execute(state: DahriAppState, proposal: Proposal, *, rule_id: str | None = None) -> Result:
    if rule_id is not None:
        raise PolicyDeniedError("설치 파일을 옮기려면 매번 직접 확인해야 해요.")
    return await asyncio.to_thread(_move, state, proposal)
