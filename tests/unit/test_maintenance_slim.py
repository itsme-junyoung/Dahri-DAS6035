"""Unit tests for clean-room Apple Silicon universal app slimming (`maintenance/slim.py`)."""

from __future__ import annotations

import os
import plistlib
import shutil
import struct
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from dahri_core.api.app import DahriAppState, create_app
from dahri_core.config import DahriConfig
from dahri_core.errors import (
    SUBCODE_APP_RUNNING,
    SUBCODE_SLIM_SEAL_PROTECTED,
    SUBCODE_TOKEN_INVALID,
    PolicyDeniedError,
    ToctouAnchorDriftError,
)
from dahri_core.maintenance.schemas import (
    MaintenanceExecuteRequest,
    SlimPlanRequest,
)
from dahri_core.maintenance.slim import (
    CPU_SUBTYPE_ARM64E,
    CPU_TYPE_ARM64,
    CPU_TYPE_X86_64,
    FAT_CIGAM,
    FAT_CIGAM_64,
    FAT_MAGIC,
    FAT_MAGIC_64,
    MH_MAGIC_64,
    execute_app_slim,
    is_thin_arm64_header,
    list_slimmable_apps,
    parse_code_resources_plain_sealed,
    parse_macho_fat_slices,
    plan_app_slim,
)
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.steward.contracts import CmdResult, FakeCommandRunner


class _DiskBackedFakePlatform(InMemoryFakePlatformAdapter):
    """Test double executing real `tmp_path` directory swaps inside `swap_app_bundle`."""

    def __init__(self) -> None:
        super().__init__()
        self.swap_calls: list[tuple[Path, Path, int, int, int]] = []

    def swap_app_bundle(
        self,
        staged_app: Path,
        target_app: Path,
        *,
        expected_dev: int,
        expected_ino: int,
        expected_mtime_ns: int,
    ) -> dict[str, Any]:
        self.swap_calls.append(
            (staged_app, target_app, expected_dev, expected_ino, expected_mtime_ns)
        )
        st = os.lstat(target_app)
        actual_mtime = int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000)))
        if (
            int(st.st_dev) != expected_dev
            or int(st.st_ino) != expected_ino
            or actual_mtime != expected_mtime_ns
        ):
            raise ToctouAnchorDriftError(f"TOCTOU drift in swap_app_bundle for {target_app}")

        backup_path = target_app.parent / f".backup-{target_app.name}"
        if backup_path.exists():
            shutil.rmtree(backup_path)
        os.replace(target_app, backup_path)
        os.replace(staged_app, target_app)
        shutil.rmtree(backup_path, ignore_errors=True)
        trash_dst = f"/Users/fake/.Trash/{target_app.name}"
        self.trashed_paths.append((str(target_app), trash_dst))
        new_st = os.lstat(target_app)
        return {
            "swapped": True,
            "trash_path": trash_dst,
            "target_stat": {
                "dev": int(new_st.st_dev),
                "ino": int(new_st.st_ino),
                "mtime_ns": int(getattr(new_st, "st_mtime_ns", int(new_st.st_mtime * 1_000_000_000))),
                "size_bytes": 0,
                "link_count": int(new_st.st_nlink),
            },
        }


def _make_thin_arm64_bytes(size: int = 128, *, cpusubtype: int = 0) -> bytes:
    header = struct.pack("<III", MH_MAGIC_64, CPU_TYPE_ARM64, cpusubtype)
    return header + (b"A" * max(0, size - len(header)))


def _make_universal_binary(
    *,
    x86_size: int = 256,
    arm64_size: int = 128,
    include_arm64e: bool = False,
    magic: int = FAT_MAGIC,
) -> bytes:
    """Build synthetic Mach-O fat binary with real slice payloads."""
    endian = "<" if magic in (FAT_CIGAM, FAT_CIGAM_64) else ">"
    is_64 = magic in (FAT_MAGIC_64, FAT_CIGAM_64)
    entry_size = 32 if is_64 else 20

    slice_specs: list[tuple[int, int, bytes]] = [
        (CPU_TYPE_X86_64, 3, b"\xcf\xfa\xed\xfe\x07\x00\x00\x01" + (b"X" * (x86_size - 8))),
        (CPU_TYPE_ARM64, 0, _make_thin_arm64_bytes(arm64_size)),
    ]
    if include_arm64e:
        slice_specs.append(
            (CPU_TYPE_ARM64, 0x80000000 | CPU_SUBTYPE_ARM64E, _make_thin_arm64_bytes(arm64_size, cpusubtype=CPU_SUBTYPE_ARM64E))
        )

    header_size = 8 + len(slice_specs) * entry_size
    cur_offset = max(64, header_size)
    # Write canonical big-endian or little-endian magic bytes matching `parse_macho_fat_slices`
    if magic in (FAT_MAGIC, FAT_MAGIC_64):
        buf = bytearray(struct.pack(">II", magic, len(slice_specs)))
    elif magic == FAT_CIGAM:
        buf = bytearray(struct.pack("<II", FAT_MAGIC, len(slice_specs)))
    else:
        buf = bytearray(struct.pack("<II", FAT_MAGIC_64, len(slice_specs)))

    payload = bytearray()
    for cputype, cpusubtype, slice_bytes in slice_specs:
        off = cur_offset + len(payload)
        if is_64:
            buf.extend(struct.pack(f"{endian}IIQQII", cputype, cpusubtype, off, len(slice_bytes), 14, 0))
        else:
            buf.extend(struct.pack(f"{endian}IIIII", cputype, cpusubtype, off, len(slice_bytes), 14))
        payload.extend(slice_bytes)

    if len(buf) < cur_offset:
        buf.extend(b"\x00" * (cur_offset - len(buf)))
    buf.extend(payload)
    return bytes(buf)


def _write_plist(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_XML))


def _create_app_bundle(
    root: Path,
    name: str,
    *,
    bundle_id: str = "com.example.DemoApp",
    executable: str = "DemoApp",
    mas_receipt: bool = False,
    files2_root: dict[str, Any] | None = None,
    include_arm64e: bool = False,
) -> Path:
    app_dir = root / f"{name}.app"
    contents = app_dir / "Contents"
    macos = contents / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    _write_plist(
        contents / "Info.plist",
        {
            "CFBundleIdentifier": bundle_id,
            "CFBundleName": name,
            "CFBundleExecutable": executable,
        },
    )
    main_bin = macos / executable
    main_bin.write_bytes(_make_universal_binary(x86_size=300, arm64_size=140, include_arm64e=include_arm64e))
    os.chmod(main_bin, 0o755)

    if mas_receipt:
        receipt_dir = contents / "_MASReceipt"
        receipt_dir.mkdir(parents=True, exist_ok=True)
        (receipt_dir / "receipt").write_bytes(b"mas-receipt")

    if files2_root is not None:
        _write_plist(
            contents / "_CodeSignature" / "CodeResources",
            {"files": {}, "files2": files2_root, "rules": {}, "rules2": {}},
        )
    return app_dir


def _build_state(tmp_path: Path, platform: InMemoryFakePlatformAdapter | None = None) -> DahriAppState:
    cfg = DahriConfig.from_data_dir(tmp_path / ".dahri")
    cfg.ensure_data_dirs()
    app = create_app(
        config=cfg,
        platform=platform or _DiskBackedFakePlatform(),
        inference=FakeInferenceAdapter(),
        session_token="slim-test-token",
    )
    state: DahriAppState = app.state.dahri
    return state


def _make_slim_runner(
    *,
    running_comms: list[str] | None = None,
    team_id: str | None = "ABCD123456",
    is_adhoc: bool = False,
    detritus_on_orig: bool = False,
    spctl_rc: int = 0,
    post_spctl_rc: int | None = None,
    post_codesign_ok: bool = True,
    post_team_id: str | None = None,
    on_ditto_cloned: Any = None,
) -> FakeCommandRunner:
    def _handler(
        argv: Sequence[str],
        env: Mapping[str, str],
        timeout_s: float,
        max_output_bytes: int,
    ) -> CmdResult:
        del env, timeout_s, max_output_bytes
        cmd = Path(argv[0]).name
        assert cmd != "lipo", "Xcode CLT lipo must NEVER be called"
        if cmd == "ps":
            return CmdResult(0, "\n".join(running_comms or []), "")
        if cmd == "ditto":
            src, dst = Path(argv[-2]), Path(argv[-1])
            shutil.copytree(src, dst, symlinks=True)
            if on_ditto_cloned is not None:
                on_ditto_cloned(src, dst)
            return CmdResult(0, "", "")
        if cmd == "xattr":
            return CmdResult(0, "", "")
        if cmd == "codesign":
            target = Path(argv[-1])
            is_staged = ".dahri-slim-stage-" in str(target)
            if "-dv" in argv:
                effective_team = post_team_id if (is_staged and post_team_id is not None) else team_id
                lines = ["Authority=Developer ID Application: Example"]
                if is_adhoc:
                    lines = ["Signature=adhoc", "flags=0x2(adhoc)", "TeamIdentifier=not set"]
                elif effective_team:
                    lines.append(f"TeamIdentifier={effective_team}")
                else:
                    lines.append("TeamIdentifier=not set")
                return CmdResult(0, "", "\n".join(lines))
            if "--verify" in argv:
                if is_staged:
                    if detritus_on_orig and not any(Path(c[0][0]).name == "xattr" for c in runner.calls):
                        return CmdResult(1, "", f"{target}: detritus not allowed")
                    return CmdResult(0 if post_codesign_ok else 1, "", "" if post_codesign_ok else "invalid seal")
                if detritus_on_orig:
                    return CmdResult(1, "", f"{target}: detritus not allowed")
                return CmdResult(0, "", "")
        if cmd == "spctl":
            target = Path(argv[-1])
            is_staged = ".dahri-slim-stage-" in str(target)
            rc = post_spctl_rc if (is_staged and post_spctl_rc is not None) else spctl_rc
            stderr = "rejected" if rc == 3 else ""
            return CmdResult(rc, "", stderr)
        return CmdResult(1, "", f"Unexpected command: {argv}")

    runner = FakeCommandRunner(handler=_handler)
    return runner


# --- 1. Pure Python Mach-O Fat Parsing Tests ---


@pytest.mark.parametrize(
    "magic",
    [FAT_MAGIC, FAT_CIGAM, FAT_MAGIC_64, FAT_CIGAM_64],
)
def test_parse_macho_fat_slices_supports_all_four_magics(magic: int) -> None:
    raw = _make_universal_binary(x86_size=240, arm64_size=120, include_arm64e=True, magic=magic)
    slices = parse_macho_fat_slices(raw)
    assert len(slices) == 3
    assert slices[0][0] == CPU_TYPE_X86_64
    assert slices[0][3] == 240
    assert slices[1][0] == CPU_TYPE_ARM64
    assert (slices[1][1] & 0xFF) == 0
    assert slices[1][3] == 120
    assert slices[2][0] == CPU_TYPE_ARM64
    assert (slices[2][1] & 0xFF) == CPU_SUBTYPE_ARM64E


def test_parse_macho_fat_slices_rejects_non_fat_and_java_class() -> None:
    assert parse_macho_fat_slices(b"") == []
    assert parse_macho_fat_slices(_make_thin_arm64_bytes(64)) == []
    # Java .class file starts with 0xCAFEBABE and major version >= 45 in nfat_arch slot
    java_class = struct.pack(">II", FAT_MAGIC, 52) + (b"\x00" * 2048)
    assert parse_macho_fat_slices(java_class) == []


def test_is_thin_arm64_header_rejects_arm64e_and_x86() -> None:
    assert is_thin_arm64_header(_make_thin_arm64_bytes(16, cpusubtype=0)) is True
    assert is_thin_arm64_header(_make_thin_arm64_bytes(16, cpusubtype=CPU_SUBTYPE_ARM64E)) is False
    assert is_thin_arm64_header(struct.pack("<III", MH_MAGIC_64, CPU_TYPE_X86_64, 3)) is False


# --- 2. CodeResources Sealing Parser Tests ---


def test_parse_code_resources_discovers_root_and_nested_plain_seals(tmp_path: Path) -> None:
    app_dir = _create_app_bundle(
        tmp_path,
        "SealedApp",
        files2_root={
            "Frameworks/CdHash.dylib": {"cdhash": b"cd1", "requirement": "anchor"},
            "Frameworks/PlainRoot.dylib": {"hash2": b"h2"},
            "Helpers/NestedHelper.app/Contents/MacOS/NestedHelper": {"hash": b"h1"},
        },
    )
    # Resources & _CodeSignature files must always be included
    res_bin = app_dir / "Contents" / "Resources" / "helper_tool"
    res_bin.parent.mkdir(parents=True, exist_ok=True)
    res_bin.write_bytes(_make_universal_binary())

    # Nested Frameworks / PlugIns / Helpers / XPCServices CodeResources
    _write_plist(
        app_dir / "Contents" / "Frameworks" / "Sub.framework" / "Versions" / "A" / "_CodeSignature" / "CodeResources",
        {
            "files2": {
                "Libraries/libPlain.dylib": {"hash2": b"subh2"},
                "Libraries/libCdHash.dylib": {"cdhash": b"subcd"},
            }
        },
    )
    _write_plist(
        app_dir / "Contents" / "PlugIns" / "Share.appex" / "Contents" / "_CodeSignature" / "CodeResources",
        {
            "files2": {
                "Frameworks/PluginPlain.dylib": {"hash": b"plh1"},
                "MacOS/Share": {"cdhash": b"plcd"},
            }
        },
    )
    _write_plist(
        app_dir / "Contents" / "XPCServices" / "Svc.xpc" / "Contents" / "_CodeSignature" / "CodeResources",
        {"files2": {"MacOS/SvcPlain": {}}},  # empty dict => plain seal
    )

    plain = parse_code_resources_plain_sealed(app_dir)
    assert "Contents/Frameworks/PlainRoot.dylib" in plain
    assert "Contents/Helpers/NestedHelper.app/Contents/MacOS/NestedHelper" in plain
    assert "Contents/Frameworks/Sub.framework/Versions/A/Libraries/libPlain.dylib" in plain
    assert "Contents/PlugIns/Share.appex/Contents/Frameworks/PluginPlain.dylib" in plain
    assert "Contents/XPCServices/Svc.xpc/Contents/MacOS/SvcPlain" in plain
    assert "Contents/Resources/helper_tool" in plain
    assert "Contents/_CodeSignature/CodeResources" in plain

    assert "Contents/Frameworks/CdHash.dylib" not in plain
    assert "Contents/Frameworks/Sub.framework/Versions/A/Libraries/libCdHash.dylib" not in plain
    assert "Contents/PlugIns/Share.appex/Contents/MacOS/Share" not in plain


# --- 3. Inventory, Exclusion Gates, and Byte Savings Tests ---


def test_list_and_plan_exclude_arm64e_and_plain_sealed_and_compute_exact_savings(tmp_path: Path) -> None:
    apps_root = tmp_path / "Applications"
    apps_root.mkdir()
    app_dir = _create_app_bundle(
        apps_root,
        "MixApp",
        files2_root={
            "Frameworks/CdHash.dylib": {"cdhash": b"cd1"},
            "Frameworks/Plain.dylib": {"hash2": b"h2"},
        },
    )
    # 1. cdhash-sealed universal dylib (slimmable, saves 400 bytes)
    cd_dylib = app_dir / "Contents" / "Frameworks" / "CdHash.dylib"
    cd_dylib.parent.mkdir(parents=True, exist_ok=True)
    cd_dylib.write_bytes(_make_universal_binary(x86_size=400, arm64_size=128))
    # 2. plain-sealed universal dylib (must be excluded)
    plain_dylib = app_dir / "Contents" / "Frameworks" / "Plain.dylib"
    plain_dylib.write_bytes(_make_universal_binary(x86_size=500, arm64_size=128))
    # 3. arm64e universal dylib (must be excluded)
    arm64e_dylib = app_dir / "Contents" / "Frameworks" / "Arm64e.dylib"
    arm64e_dylib.write_bytes(_make_universal_binary(x86_size=600, arm64_size=128, include_arm64e=True))
    # 4. universal binary inside Resources (must be excluded)
    res_tool = app_dir / "Contents" / "Resources" / "ResTool"
    res_tool.parent.mkdir(parents=True, exist_ok=True)
    res_tool.write_bytes(_make_universal_binary(x86_size=700, arm64_size=128))

    state = _build_state(tmp_path)
    runner = _make_slim_runner()

    inv = list_slimmable_apps(
        state,
        app_roots=[apps_root],
        runner=runner,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    assert inv.is_apple_silicon is True
    assert inv.scan_status == "complete"
    assert len(inv.apps) == 1
    summary = inv.apps[0]
    assert summary.eligible is True
    # Only main executable (300) + CdHash.dylib (400) = 700 bytes
    assert summary.estimated_savings_bytes == 700
    assert summary.mach_o_targets == 2
    assert summary.sealed_excluded_targets == 2  # Plain.dylib + Resources/ResTool
    assert summary.arm64e_excluded_targets == 1
    assert summary.team_identifier == "ABCD123456"

    plan = plan_app_slim(
        state,
        SlimPlanRequest(bundle_path=str(app_dir)),
        app_roots=[apps_root],
        runner=runner,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    assert plan.estimated_savings_bytes == 700
    assert set(plan.slim_targets) == {"Contents/MacOS/DemoApp", "Contents/Frameworks/CdHash.dylib"}
    assert set(plan.excluded_sealed_targets) == {"Contents/Frameworks/Plain.dylib", "Contents/Resources/ResTool"}
    assert plan.baseline_codesign_valid is True
    assert plan.baseline_spctl_status == "accepted"
    assert all(Path(c[0][0]).name != "lipo" for c in runner.calls)


def test_gates_reject_non_arm64_mas_apple_rosetta_running_and_arm64e_only(tmp_path: Path) -> None:
    apps_root = tmp_path / "Applications"
    apps_root.mkdir()
    mas_app = _create_app_bundle(apps_root, "MasApp", bundle_id="com.vendor.Mas", mas_receipt=True)
    apple_app = _create_app_bundle(apps_root, "AppleApp", bundle_id="com.apple.TextEdit")
    rosetta_app = _create_app_bundle(apps_root, "RosettaApp", bundle_id="com.vendor.Rosetta")
    running_app = _create_app_bundle(apps_root, "RunningApp", bundle_id="com.vendor.Running")
    arm64e_app = _create_app_bundle(apps_root, "Arm64eApp", bundle_id="com.vendor.Arm64e", include_arm64e=True)
    seal_only_app = _create_app_bundle(
        apps_root,
        "SealOnlyApp",
        bundle_id="com.vendor.SealOnly",
        files2_root={"MacOS/DemoApp": {"hash2": b"seal"}},
    )

    rosetta_plist = tmp_path / "com.apple.LaunchServices.plist"
    _write_plist(rosetta_plist, {"LSArchitecturesForX86_64": {"com.vendor.Rosetta": ["x86_64"]}})

    state = _build_state(tmp_path)
    runner = _make_slim_runner(running_comms=[str(running_app / "Contents" / "MacOS" / "DemoApp")])

    # Non-Apple Silicon host
    intel_inv = list_slimmable_apps(state, app_roots=[apps_root], runner=runner, host_arch="x86_64", home_dir=tmp_path)
    assert intel_inv.is_apple_silicon is False
    assert intel_inv.apps == []
    with pytest.raises(PolicyDeniedError):
        plan_app_slim(state, SlimPlanRequest(bundle_path=str(mas_app)), app_roots=[apps_root], runner=runner, host_arch="x86_64", home_dir=tmp_path)

    inv = list_slimmable_apps(
        state,
        app_roots=[apps_root],
        runner=runner,
        host_arch="arm64",
        home_dir=tmp_path,
        rosetta_plist=rosetta_plist,
    )
    by_name = {a.name: a for a in inv.apps}
    assert all(not a.eligible for a in by_name.values())

    for blocked in (mas_app, apple_app, rosetta_app, arm64e_app):
        with pytest.raises(PolicyDeniedError):
            plan_app_slim(
                state,
                SlimPlanRequest(bundle_path=str(blocked)),
                app_roots=[apps_root],
                runner=runner,
                host_arch="arm64",
                home_dir=tmp_path,
                rosetta_plist=rosetta_plist,
            )

    with pytest.raises(PolicyDeniedError) as run_exc:
        plan_app_slim(
            state,
            SlimPlanRequest(bundle_path=str(running_app)),
            app_roots=[apps_root],
            runner=runner,
            host_arch="arm64",
            home_dir=tmp_path,
            rosetta_plist=rosetta_plist,
        )
    assert run_exc.value.details.get("subcode") == SUBCODE_APP_RUNNING

    with pytest.raises(PolicyDeniedError) as seal_exc:
        plan_app_slim(
            state,
            SlimPlanRequest(bundle_path=str(seal_only_app)),
            app_roots=[apps_root],
            runner=runner,
            host_arch="arm64",
            home_dir=tmp_path,
            rosetta_plist=rosetta_plist,
        )
    assert seal_exc.value.details.get("subcode") == SUBCODE_SLIM_SEAL_PROTECTED


# --- 4. 7-Step Execution, Parity, TOCTOU, Cleanup & Audit Tests ---


def test_execute_app_slim_succeeds_and_preserves_plain_sealed_and_mode(tmp_path: Path) -> None:
    apps_root = tmp_path / "Applications"
    apps_root.mkdir()
    app_dir = _create_app_bundle(
        apps_root,
        "CleanApp",
        files2_root={"Frameworks/Plain.dylib": {"hash2": b"keep"}},
    )
    plain_dylib = app_dir / "Contents" / "Frameworks" / "Plain.dylib"
    plain_dylib.parent.mkdir(parents=True, exist_ok=True)
    plain_bytes = _make_universal_binary(x86_size=220, arm64_size=128)
    plain_dylib.write_bytes(plain_bytes)

    platform = _DiskBackedFakePlatform()
    state = _build_state(tmp_path, platform=platform)
    runner = _make_slim_runner(detritus_on_orig=True)

    plan = plan_app_slim(
        state,
        SlimPlanRequest(bundle_path=str(app_dir)),
        app_roots=[apps_root],
        runner=runner,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    res = execute_app_slim(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan.plan_id,
            approval_token=plan.approval_grant.token,
            selected_item_ids=[],
        ),
        app_roots=[apps_root],
        runner=runner,
        host_arch="arm64",
        home_dir=tmp_path,
    )

    assert res.total_bytes_reclaimed == 300
    assert len(platform.swap_calls) == 1
    assert len(platform.trashed_paths) == 1
    # Main executable was thinned to single arm64 with preserved 0755 mode
    main_bin = app_dir / "Contents" / "MacOS" / "DemoApp"
    assert is_thin_arm64_header(main_bin.read_bytes()) is True
    assert parse_macho_fat_slices(main_bin.read_bytes()) == []
    assert (os.lstat(main_bin).st_mode & 0o777) == 0o755
    # Plain-hash sealed dylib remained untouched
    assert plain_dylib.read_bytes() == plain_bytes
    # xattr was run on clone (staging dir), never original, and staging dir is cleaned up
    xattr_calls = [c[0] for c in runner.calls if Path(c[0][0]).name == "xattr"]
    assert len(xattr_calls) == 2
    assert all(".dahri-slim-stage-" in c[-1] for c in xattr_calls)
    assert list(state.config.tmp_dir.iterdir()) == []
    # Audit log recorded
    entries, total = state.maintenance_plans.list_audit_entries()
    assert total == 1
    assert entries[0].outcome == "swapped"
    assert entries[0].bytes_reclaimed == 300

    # Single-use token replay rejected
    with pytest.raises(PolicyDeniedError) as replay_exc:
        execute_app_slim(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan.plan_id,
                approval_token=plan.approval_grant.token,
                selected_item_ids=[],
            ),
            app_roots=[apps_root],
            runner=runner,
            host_arch="arm64",
            home_dir=tmp_path,
        )
    assert replay_exc.value.details.get("subcode") == SUBCODE_TOKEN_INVALID


def test_execute_spctl_parity_allows_adhoc_baseline_and_rejects_regression(tmp_path: Path) -> None:
    apps_root = tmp_path / "Applications"
    apps_root.mkdir()

    # 1. Baseline ad_hoc -> post ad_hoc allowed
    adhoc_app = _create_app_bundle(apps_root, "AdHocApp", bundle_id="com.vendor.AdHoc")
    plat1 = _DiskBackedFakePlatform()
    state1 = _build_state(tmp_path / "s1", platform=plat1)
    runner_adhoc = _make_slim_runner(team_id=None, is_adhoc=True, spctl_rc=3, post_spctl_rc=3)
    plan1 = plan_app_slim(
        state1,
        SlimPlanRequest(bundle_path=str(adhoc_app)),
        app_roots=[apps_root],
        runner=runner_adhoc,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    assert plan1.baseline_spctl_status == "ad_hoc"
    res1 = execute_app_slim(
        state1,
        MaintenanceExecuteRequest(plan_id=plan1.plan_id, approval_token=plan1.approval_grant.token),
        app_roots=[apps_root],
        runner=runner_adhoc,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    assert res1.total_bytes_reclaimed == 300
    assert len(plat1.swap_calls) == 1

    # 2. Baseline accepted -> post spctl regression (rejected) MUST fail & clean up
    reg_app = _create_app_bundle(apps_root, "RegressApp", bundle_id="com.vendor.Regress")
    plat2 = _DiskBackedFakePlatform()
    state2 = _build_state(tmp_path / "s2", platform=plat2)
    runner_reg = _make_slim_runner(spctl_rc=0, post_spctl_rc=3)
    plan2 = plan_app_slim(
        state2,
        SlimPlanRequest(bundle_path=str(reg_app)),
        app_roots=[apps_root],
        runner=runner_reg,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    assert plan2.baseline_spctl_status == "accepted"
    with pytest.raises(PolicyDeniedError):
        execute_app_slim(
            state2,
            MaintenanceExecuteRequest(plan_id=plan2.plan_id, approval_token=plan2.approval_grant.token),
            app_roots=[apps_root],
            runner=runner_reg,
            host_arch="arm64",
            home_dir=tmp_path,
        )
    assert plat2.swap_calls == []
    assert list(state2.config.tmp_dir.iterdir()) == []
    assert parse_macho_fat_slices((reg_app / "Contents" / "MacOS" / "DemoApp").read_bytes()) != []


def test_execute_rejects_toctou_drift_and_cleans_up_on_verify_failure(tmp_path: Path) -> None:
    apps_root = tmp_path / "Applications"
    apps_root.mkdir()
    app_dir = _create_app_bundle(apps_root, "ToctouApp")
    plat = _DiskBackedFakePlatform()
    state = _build_state(tmp_path, platform=plat)
    runner = _make_slim_runner()

    # Case A: Pre-execution TOCTOU mtime drift
    plan = plan_app_slim(
        state,
        SlimPlanRequest(bundle_path=str(app_dir)),
        app_roots=[apps_root],
        runner=runner,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    st = os.lstat(app_dir)
    os.utime(app_dir, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
    with pytest.raises(ToctouAnchorDriftError):
        execute_app_slim(
            state,
            MaintenanceExecuteRequest(plan_id=plan.plan_id, approval_token=plan.approval_grant.token),
            app_roots=[apps_root],
            runner=runner,
            host_arch="arm64",
            home_dir=tmp_path,
        )
    assert plat.swap_calls == []

    # Case B: Mid-flight TOCTOU drift detected in Step 6 after cloning -> cleans up staging
    def _mutate_during_clone(src: Path, _dst: Path) -> None:
        cur = os.lstat(src)
        os.utime(src, ns=(cur.st_atime_ns, cur.st_mtime_ns + 10_000_000))

    runner_mid_drift = _make_slim_runner(on_ditto_cloned=_mutate_during_clone)
    plan_b = plan_app_slim(
        state,
        SlimPlanRequest(bundle_path=str(app_dir)),
        app_roots=[apps_root],
        runner=runner_mid_drift,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    with pytest.raises(ToctouAnchorDriftError):
        execute_app_slim(
            state,
            MaintenanceExecuteRequest(plan_id=plan_b.plan_id, approval_token=plan_b.approval_grant.token),
            app_roots=[apps_root],
            runner=runner_mid_drift,
            host_arch="arm64",
            home_dir=tmp_path,
        )
    assert plat.swap_calls == []
    assert list(state.config.tmp_dir.iterdir()) == []

    # Case C: Post-slim codesign verification failure cleans up staging dir & logs blocked audit
    runner_bad_sig = _make_slim_runner(post_codesign_ok=False)
    plan_c = plan_app_slim(
        state,
        SlimPlanRequest(bundle_path=str(app_dir)),
        app_roots=[apps_root],
        runner=runner_bad_sig,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    with pytest.raises(PolicyDeniedError):
        execute_app_slim(
            state,
            MaintenanceExecuteRequest(plan_id=plan_c.plan_id, approval_token=plan_c.approval_grant.token),
            app_roots=[apps_root],
            runner=runner_bad_sig,
            host_arch="arm64",
            home_dir=tmp_path,
        )
    assert plat.swap_calls == []
    assert list(state.config.tmp_dir.iterdir()) == []
    entries, _ = state.maintenance_plans.list_audit_entries()
    assert any(e.plan_id == plan_c.plan_id and e.outcome == "blocked" for e in entries)


def test_execute_rejects_explicit_sealed_target_selection(tmp_path: Path) -> None:
    apps_root = tmp_path / "Applications"
    apps_root.mkdir()
    app_dir = _create_app_bundle(
        apps_root,
        "ExplicitSealApp",
        files2_root={"Frameworks/Plain.dylib": {"hash2": b"seal"}},
    )
    plain_dylib = app_dir / "Contents" / "Frameworks" / "Plain.dylib"
    plain_dylib.parent.mkdir(parents=True, exist_ok=True)
    plain_dylib.write_bytes(_make_universal_binary())

    state = _build_state(tmp_path)
    runner = _make_slim_runner()
    plan = plan_app_slim(
        state,
        SlimPlanRequest(bundle_path=str(app_dir)),
        app_roots=[apps_root],
        runner=runner,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    with pytest.raises(PolicyDeniedError) as exc:
        execute_app_slim(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan.plan_id,
                approval_token=plan.approval_grant.token,
                selected_item_ids=["Contents/Frameworks/Plain.dylib"],
            ),
            app_roots=[apps_root],
            runner=runner,
            host_arch="arm64",
            home_dir=tmp_path,
        )
    assert exc.value.details.get("subcode") == SUBCODE_SLIM_SEAL_PROTECTED


def test_execute_rejects_running_midflight_team_mismatch_and_non_writable_parent(
    tmp_path: Path,
) -> None:
    apps_root = tmp_path / "Applications"
    apps_root.mkdir()
    app_dir = _create_app_bundle(apps_root, "GuardApp")
    plat = _DiskBackedFakePlatform()
    state = _build_state(tmp_path, platform=plat)

    # 1. App launches after ditto clone -> Step 6 blocks with SUBCODE_APP_RUNNING
    ps_calls = 0

    def _running_later_handler(
        argv: Sequence[str],
        env: Mapping[str, str],
        timeout_s: float,
        max_output_bytes: int,
    ) -> CmdResult:
        nonlocal ps_calls
        del env, timeout_s, max_output_bytes
        cmd = Path(argv[0]).name
        if cmd == "ps":
            ps_calls += 1
            if ps_calls >= 3:
                return CmdResult(0, str(app_dir / "Contents" / "MacOS" / "DemoApp"), "")
            return CmdResult(0, "", "")
        if cmd == "ditto":
            shutil.copytree(Path(argv[-2]), Path(argv[-1]), symlinks=True)
            return CmdResult(0, "", "")
        if cmd == "codesign":
            if "-dv" in argv:
                return CmdResult(0, "", "TeamIdentifier=ABCD123456")
            return CmdResult(0, "", "")
        if cmd == "spctl":
            return CmdResult(0, "", "")
        return CmdResult(1, "", "")

    runner_run = FakeCommandRunner(handler=_running_later_handler)
    plan_r = plan_app_slim(
        state,
        SlimPlanRequest(bundle_path=str(app_dir)),
        app_roots=[apps_root],
        runner=runner_run,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    with pytest.raises(PolicyDeniedError) as run_exc:
        execute_app_slim(
            state,
            MaintenanceExecuteRequest(plan_id=plan_r.plan_id, approval_token=plan_r.approval_grant.token),
            app_roots=[apps_root],
            runner=runner_run,
            host_arch="arm64",
            home_dir=tmp_path,
        )
    assert run_exc.value.details.get("subcode") == SUBCODE_APP_RUNNING
    assert plat.swap_calls == []
    assert list(state.config.tmp_dir.iterdir()) == []

    # 2. TeamIdentifier mismatch post-slim -> rejected & cleaned up
    runner_team = _make_slim_runner(team_id="ABCD123456", post_team_id="ZZZZ999999")
    plan_t = plan_app_slim(
        state,
        SlimPlanRequest(bundle_path=str(app_dir)),
        app_roots=[apps_root],
        runner=runner_team,
        host_arch="arm64",
        home_dir=tmp_path,
    )
    with pytest.raises(PolicyDeniedError):
        execute_app_slim(
            state,
            MaintenanceExecuteRequest(plan_id=plan_t.plan_id, approval_token=plan_t.approval_grant.token),
            app_roots=[apps_root],
            runner=runner_team,
            host_arch="arm64",
            home_dir=tmp_path,
        )
    assert plat.swap_calls == []
    assert list(state.config.tmp_dir.iterdir()) == []

    # 3. Non-matching UID -> rejected
    with pytest.raises(PolicyDeniedError):
        plan_app_slim(
            state,
            SlimPlanRequest(bundle_path=str(app_dir)),
            app_roots=[apps_root],
            runner=_make_slim_runner(),
            host_arch="arm64",
            home_dir=tmp_path,
            euid=os.geteuid() + 1,
        )


def test_slim_module_korean_copy_and_zero_lipo_invariants() -> None:
    slim_src = (
        Path(__file__).resolve().parents[2]
        / "packages"
        / "dahri-core"
        / "src"
        / "dahri_core"
        / "maintenance"
        / "slim.py"
    ).read_text(encoding="utf-8")
    assert "임시 보관" not in slim_src
    assert "Mole" not in slim_src
    assert "습니다" not in slim_src
    assert "/usr/bin/lipo" not in slim_src
