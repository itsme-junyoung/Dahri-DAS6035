"""Read-only macOS evidence for installer proposals."""

from __future__ import annotations

import ctypes
import os
import plistlib
import re
import sys
from pathlib import Path
from uuid import UUID
from xml.etree import ElementTree

from dahri_core.steward.contracts import CommandRunner, RealCommandRunner, build_clean_cli_env

APPLICATIONS = Path("/Applications")
VOLUMES = Path("/Volumes")
_LIMIT = 1_048_576
_runner: CommandRunner = RealCommandRunner()


def _run(*argv: str, stderr: bool = False) -> str:
    result = _runner.run(argv, env=build_clean_cli_env(), timeout_s=5, max_output_bytes=_LIMIT)
    text = result.stderr if stderr else result.stdout
    if result.returncode or result.timed_out or len(text.encode()) >= _LIMIT or "\ufffd" in text:
        raise ValueError("Incomplete macOS evidence")
    return text


def _quarantine(path: Path) -> bytes | None:
    # Darwin getxattr takes two additional arguments (position and XATTR_NOFOLLOW).
    # Avoid launching a separate xattr process for each installed application.
    if sys.platform != "darwin":
        return None
    buf = ctypes.create_string_buffer(1024)
    size = ctypes.CDLL(None).getxattr(os.fsencode(path), b"com.apple.quarantine", buf, len(buf), 0, 1)
    return buf.raw[:size] if size > 0 else None


def download_event(path: Path) -> str | None:
    raw = _quarantine(path) or b""
    match = re.fullmatch(rb"[0-9a-fA-F]+;[0-9a-fA-F]+;[^;]*;([0-9a-fA-F-]{36})", raw)
    if match:
        event = UUID(match[1].decode("ascii"))
        if event.int and str(event) == match[1].decode("ascii").lower():
            return str(event)
    return None


def team_id(app: Path) -> str:
    info = _run("/usr/bin/codesign", "-dv", "--verbose=4", str(app), stderr=True)
    team = re.search(r"^TeamIdentifier=([A-Z0-9]{10})$", info, re.MULTILINE)
    if not team:
        raise ValueError("Missing team identifier")
    return team[1]


def attached_images() -> dict[tuple[int, int], list[Path]]:
    """An attached image without a mounted filesystem is still in use."""
    data = plistlib.loads(_run("/usr/bin/hdiutil", "info", "-plist").encode())
    if not isinstance(data, dict) or not isinstance(data.get("images"), list):
        raise ValueError("Unknown image state")
    mounted: dict[tuple[int, int], list[Path]] = {}
    for image in data["images"]:
        path = Path(image["image-path"])
        if not path.is_absolute():
            raise ValueError("Unknown image path")
        st = path.stat()
        points = [Path(e["mount-point"]) for e in image.get("system-entities", [])
                  if "mount-point" in e]
        mounted.setdefault((st.st_dev, st.st_ino), []).extend(points)
    return mounted


def package_receipt(path: Path) -> tuple[Path, str, str, str, str]:
    """Read only flat package metadata on stdout. Never extract a payload or run a script."""
    xml = _run("/usr/bin/tar", "-xOf", str(path), "PackageInfo")
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ValueError("Unexpected package declaration")
    info = ElementTree.fromstring(xml)
    pkg_id, version = info.attrib["identifier"], info.attrib["version"]
    if info.tag != "pkg-info" or not re.fullmatch(r"[A-Za-z0-9][\w.-]{0,254}", pkg_id) or not version:
        raise ValueError("Invalid package metadata")
    receipt = plistlib.loads(_run("/usr/sbin/pkgutil", "--pkg-info-plist", pkg_id).encode())
    if (receipt["pkgid"] != pkg_id or receipt["pkg-version"] != version
            or receipt["volume"] != "/"):
        raise ValueError("Receipt does not match")
    location = Path("/") / receipt["install-location"]
    files = _run("/usr/sbin/pkgutil", "--files", pkg_id).splitlines()
    app, = {p.parent.parent for name in files if (p := location / name).parts[-2:] == ("Contents", "Info.plist")
            and p.parent.parent.parent == APPLICATIONS and p.parent.parent.suffix == ".app"
            and not Path(name).is_absolute()}
    bundle, = info.findall("bundle-version/bundle") or info.findall("bundle")
    return app, bundle.attrib["id"], bundle.attrib["CFBundleVersion"], pkg_id, version
