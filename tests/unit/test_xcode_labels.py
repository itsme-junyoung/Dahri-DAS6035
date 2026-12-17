"""Unit tests for bounded, symlink-safe Xcode `.plist` label resolution."""

from __future__ import annotations

import os
import plistlib
from pathlib import Path

from dahri_core.steward.xcode_labels import (
    MAX_LABEL_LEN,
    MAX_PLIST_BYTES,
    resolve_derived_data_label,
    resolve_simulator_device_label,
    resolve_xcode_entry_label,
)


def _write_plist(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(payload))


def test_simulator_device_plist_resolves_name_and_runtime(tmp_path: Path) -> None:
    dev_dir = tmp_path / "Library" / "Developer" / "CoreSimulator" / "Devices" / "EE036134-D151-4D2A-B572-49D82F574942"
    _write_plist(
        dev_dir / "device.plist",
        {
            "name": "TheJuso-iPhone16",
            "runtime": "com.apple.CoreSimulator.SimRuntime.iOS-27-2",
            "deviceType": "com.apple.CoreSimulator.SimDeviceType.iPhone-16",
        },
    )
    assert resolve_simulator_device_label(dev_dir) == "TheJuso-iPhone16 (iOS 27.2)"
    assert resolve_xcode_entry_label(dev_dir) == "TheJuso-iPhone16 (iOS 27.2)"


def test_derived_data_info_plist_resolves_basename_only_without_username(tmp_path: Path) -> None:
    dd_dir = tmp_path / "Library" / "Developer" / "Xcode" / "DerivedData" / "DahriApp-abcdef123456"
    _write_plist(
        dd_dir / "info.plist",
        {
            "WorkspacePath": "/Users/secretuser/Desktop/Projects/DahriApp.xcworkspace",
        },
    )
    label = resolve_derived_data_label(dd_dir)
    assert label == "DahriApp"
    assert "secretuser" not in (label or "")
    assert resolve_xcode_entry_label(dd_dir) == "DahriApp"


def test_symlink_plist_is_rejected_with_none(tmp_path: Path) -> None:
    real_plist = tmp_path / "outside.plist"
    _write_plist(real_plist, {"name": "SneakyDevice", "runtime": "com.apple.CoreSimulator.SimRuntime.iOS-18-0"})
    dev_dir = tmp_path / "CoreSimulator" / "Devices" / "UUID-SYMLINK"
    dev_dir.mkdir(parents=True)
    os.symlink(real_plist, dev_dir / "device.plist")

    assert resolve_simulator_device_label(dev_dir) is None
    assert resolve_xcode_entry_label(dev_dir) is None


def test_oversized_and_malformed_plists_return_none(tmp_path: Path) -> None:
    big_dir = tmp_path / "CoreSimulator" / "Devices" / "UUID-BIG"
    big_dir.mkdir(parents=True)
    (big_dir / "device.plist").write_bytes(b"a" * (MAX_PLIST_BYTES + 128))
    assert resolve_simulator_device_label(big_dir) is None

    bad_dir = tmp_path / "CoreSimulator" / "Devices" / "UUID-BAD"
    bad_dir.mkdir(parents=True)
    (bad_dir / "device.plist").write_bytes(b"<plist><not-valid-xml")
    assert resolve_simulator_device_label(bad_dir) is None


def test_dataless_plist_flag_returns_none(tmp_path: Path, monkeypatch: object) -> None:
    dev_dir = tmp_path / "CoreSimulator" / "Devices" / "UUID-DATALESS"
    _write_plist(dev_dir / "device.plist", {"name": "CloudDevice"})

    real_fstat = os.fstat

    class _FakeStat:
        def __init__(self, orig: os.stat_result) -> None:
            self.st_mode = orig.st_mode
            self.st_size = orig.st_size
            self.st_flags = 0x40000000

    monkeypatch.setattr(os, "fstat", lambda fd: _FakeStat(real_fstat(fd)))  # type: ignore[attr-defined]
    assert resolve_simulator_device_label(dev_dir) is None


def test_control_chars_and_length_cap_sanitized(tmp_path: Path) -> None:
    dev_dir = tmp_path / "CoreSimulator" / "Devices" / "UUID-LONG"
    _write_plist(dev_dir / "device.plist", {"name": "My\n\t" + ("X" * 120)})
    label = resolve_simulator_device_label(dev_dir)
    assert label is not None
    assert "\n" not in label and "\t" not in label
    assert len(label) <= MAX_LABEL_LEN
