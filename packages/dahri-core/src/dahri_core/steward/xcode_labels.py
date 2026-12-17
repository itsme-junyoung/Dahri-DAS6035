"""Read-only, bounded `.plist` label resolution for Xcode Simulator & DerivedData entries."""

from __future__ import annotations

import contextlib
import os
import plistlib
import re
import stat
import unicodedata
from pathlib import Path
from typing import Any
from xml.parsers import expat

from dahri_core.ports.platform import SF_DATALESS

MAX_PLIST_BYTES = 65_536
MAX_LABEL_LEN = 80

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_RUNTIME_PREFIX = "com.apple.CoreSimulator.SimRuntime."
_DERIVED_PROJECT_SUFFIXES = (".xcworkspace", ".xcodeproj")


def _sanitize_label(raw: str) -> str | None:
    cleaned = unicodedata.normalize("NFC", _CONTROL_RE.sub(" ", raw)).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return None
    if len(cleaned) > MAX_LABEL_LEN:
        cleaned = cleaned[: MAX_LABEL_LEN - 1].rstrip() + "…"
    return cleaned


def _safe_load_plist(plist_path: Path) -> dict[str, Any] | None:
    """Open `plist_path` with O_NOFOLLOW, verify regular/non-dataless/<=64KiB, and parse dict."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(plist_path), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        if getattr(st, "st_flags", 0) & SF_DATALESS:
            return None
        if st.st_size <= 0 or st.st_size > MAX_PLIST_BYTES:
            return None
        chunks: list[bytes] = []
        total = 0
        while total <= MAX_PLIST_BYTES:
            chunk = os.read(fd, 8192)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > MAX_PLIST_BYTES:
            return None
        raw_bytes = b"".join(chunks)
    except OSError:
        return None
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)

    try:
        parsed = plistlib.loads(raw_bytes)
    except (
        plistlib.InvalidFileException,
        expat.ExpatError,
        ValueError,
        TypeError,
        RecursionError,
        OSError,
    ):
        return None
    return parsed if isinstance(parsed, dict) else None


def _format_sim_runtime(raw_runtime: object) -> str | None:
    if not isinstance(raw_runtime, str) or not raw_runtime.strip():
        return None
    token = raw_runtime.strip()
    if token.startswith(_RUNTIME_PREFIX):
        token = token[len(_RUNTIME_PREFIX) :]
    # e.g. "iOS-27-2" -> "iOS 27.2", "visionOS-2-1" -> "visionOS 2.1"
    parts = token.split("-")
    if len(parts) >= 2:
        os_name = parts[0]
        ver = ".".join(p for p in parts[1:] if p)
        if os_name and ver:
            return _sanitize_label(f"{os_name} {ver}")
    return _sanitize_label(token.replace("-", " "))


def resolve_simulator_device_label(device_dir: Path) -> str | None:
    """Resolve `CoreSimulator/Devices/<UUID>/device.plist` to e.g. `TheJuso-iPhone16 (iOS 27.2)`."""
    data = _safe_load_plist(device_dir / "device.plist")
    if not data:
        return None
    raw_name = data.get("name")
    if not isinstance(raw_name, str):
        return None
    name = _sanitize_label(raw_name)
    if not name:
        return None
    runtime_label = _format_sim_runtime(data.get("runtime"))
    if runtime_label:
        return _sanitize_label(f"{name} ({runtime_label})")
    return name


def resolve_derived_data_label(project_dir: Path) -> str | None:
    """Resolve `DerivedData/<Project>-<hash>/info.plist` to project basename only (never full path)."""
    data = _safe_load_plist(project_dir / "info.plist")
    if not data:
        return None
    raw_ws = data.get("WorkspacePath")
    if not isinstance(raw_ws, str) or not raw_ws.strip():
        return None
    base = Path(raw_ws.strip()).name
    if not base:
        return None
    lower = base.lower()
    for suffix in _DERIVED_PROJECT_SUFFIXES:
        if lower.endswith(suffix) and len(base) > len(suffix):
            base = base[: -len(suffix)]
            break
    return _sanitize_label(base)


def resolve_xcode_entry_label(entry_path: Path) -> str | None:
    """Resolve human-readable label for a CoreSimulator device dir or DerivedData project dir."""
    try:
        lower_parts = tuple(part.lower() for part in entry_path.parts)
    except Exception:
        return None
    if "coresimulator" in lower_parts and "devices" in lower_parts:
        label = resolve_simulator_device_label(entry_path)
        if label:
            return label
    if "deriveddata" in lower_parts:
        label = resolve_derived_data_label(entry_path)
        if label:
            return label
    # Direct fallback if directory contains device.plist or info.plist (e.g., unit tests in tmp_path)
    label = resolve_simulator_device_label(entry_path)
    if label:
        return label
    return resolve_derived_data_label(entry_path)


__all__ = [
    "MAX_LABEL_LEN",
    "MAX_PLIST_BYTES",
    "resolve_derived_data_label",
    "resolve_simulator_device_label",
    "resolve_xcode_entry_label",
]
