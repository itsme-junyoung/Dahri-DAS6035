"""Comprehensive clean-room unit tests for `uninstall.py` and `optimize.py`."""

from __future__ import annotations

import json
import os
import plistlib
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import (
    SUBCODE_APP_RUNNING,
    SUBCODE_SCAN_PARTIAL,
    SUBCODE_SIBLING_BLOCKED,
    SUBCODE_SUDO_HANDOFF_ONLY,
    SUBCODE_TOKEN_INVALID,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.maintenance.handle_guard import ActiveHandleGuard, HandleProbeResult
from dahri_core.maintenance.optimize import (
    NON_SUDO_OPTIMIZE_ACTIONS,
    OPTIMIZE_CATALOG,
    RETIRED_OPTIMIZE_ACTIONS,
    SUDO_OPTIMIZE_ACTIONS,
    execute_system_optimize,
    plan_system_optimize,
)
from dahri_core.maintenance.plans import MaintenancePlanStore
from dahri_core.maintenance.schemas import (
    MaintenanceExecuteRequest,
    OptimizePlanRequest,
    UninstallExecuteRequest,
    UninstallPlanRequest,
)
from dahri_core.maintenance.uninstall import (
    BREW_CASK_TOKEN_RE,
    execute_app_uninstall,
    list_installed_apps,
    plan_app_uninstall,
)
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.steward.contracts import CmdResult, FakeCommandRunner


class _DiskTrashPlatformAdapter(InMemoryFakePlatformAdapter):
    """Fake PlatformAdapter that verifies real `lstat` TOCTOU and moves paths into `trash_dir`."""

    def __init__(self, trash_dir: Path) -> None:
        super().__init__()
        self.trash_dir = trash_dir
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        self.real_trashed: list[tuple[Path, Path]] = []

    def trash_path(
        self,
        path: Path,
        *,
        expected_dev: int,
        expected_ino: int,
        expected_mtime_ns: int,
        allow_directories: bool = False,
        allow_bundles: bool = False,
    ) -> Path:
        st = os.lstat(str(path))
        if (
            int(st.st_dev) != expected_dev
            or int(st.st_ino) != expected_ino
            or int(st.st_mtime_ns) != expected_mtime_ns
        ):
            raise ToctouAnchorDriftError(f"TOCTOU drift before trash on {path.name}")
        if path.is_dir() and not allow_directories:
            raise PolicyDeniedError("Directory trash disabled")
        if path.suffix.lower() == ".app" and not allow_bundles:
            raise PolicyDeniedError("Bundle trash disabled")
        dst = self.trash_dir / path.name
        if dst.exists():
            dst = self.trash_dir / f"{path.stem}-{int(st.st_ino)}{path.suffix}"
        shutil.move(str(path), str(dst))
        self.real_trashed.append((path, dst))
        return dst


def _make_app(
    root: Path,
    app_dir_name: str,
    *,
    bundle_id: str | None = "com.acme.sample",
    display_name: str | None = None,
    version: str = "1.2.3",
    executable: str | None = None,
    mas_receipt: bool = False,
) -> Path:
    app_path = root / app_dir_name
    contents = app_path / "Contents"
    macos_dir = contents / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)
    exec_name = executable or app_path.stem
    exe = macos_dir / exec_name
    exe.write_bytes(b"#!/bin/sh\necho ok\n")
    if bundle_id is not None or display_name is not None:
        plist_data: dict[str, str] = {
            "CFBundleVersion": version,
            "CFBundleShortVersionString": version,
            "CFBundleExecutable": exec_name,
        }
        if bundle_id is not None:
            plist_data["CFBundleIdentifier"] = bundle_id
        if display_name is not None:
            plist_data["CFBundleDisplayName"] = display_name
        (contents / "Info.plist").write_bytes(plistlib.dumps(plist_data))
    if mas_receipt:
        receipt = contents / "_MASReceipt" / "receipt"
        receipt.parent.mkdir(parents=True, exist_ok=True)
        receipt.write_bytes(b"mas-receipt")
    return app_path


def _make_state(tmp_path: Path) -> tuple[SimpleNamespace, Path, Path, _DiskTrashPlatformAdapter]:
    home = (tmp_path / "home").resolve()
    home.mkdir(parents=True, exist_ok=True)
    apps_dir = home / "Applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    cfg = DahriConfig.from_data_dir(tmp_path / "dahri-data")
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = _DiskTrashPlatformAdapter(home / ".Trash")
    plan_store = MaintenancePlanStore(db)
    handle_guard = ActiveHandleGuard()
    state = SimpleNamespace(
        config=cfg,
        db=db,
        platform=platform,
        maintenance_plans=plan_store,
        handle_guard=handle_guard,
    )
    return state, home, apps_dir, platform


# =============================================================================
# UNINSTALL TESTS
# =============================================================================


def test_list_installed_apps_flags_and_homebrew_cask(tmp_path: Path) -> None:
    state, home, apps_dir, _ = _make_state(tmp_path)
    _make_app(apps_dir, "Safari.app", bundle_id="com.apple.Safari", display_name="Safari")
    _make_app(apps_dir, "Obsidian.app", bundle_id="md.obsidian", display_name="Obsidian")
    _make_app(apps_dir, "AdobeReader.app", bundle_id="com.adobe.Reader", display_name="Adobe Reader")
    _make_app(apps_dir, "Raycast.app", bundle_id="com.raycast.macos", display_name="Raycast")
    _make_app(apps_dir, "MASApp.app", bundle_id="com.example.mas", mas_receipt=True)

    cask_info = json.dumps(
        {
            "casks": [
                {"token": "raycast", "artifacts": [{"app": ["Raycast.app"]}]},
            ]
        }
    )

    def _brew_handler(argv, env, timeout_s, max_bytes):
        if argv[1:3] == ("list", "--cask"):
            return CmdResult(0, "raycast\n", "")
        if argv[1:4] == ("info", "--cask", "--json=v2"):
            return CmdResult(0, cask_info, "")
        return CmdResult(1, "", "")

    runner = FakeCommandRunner(handler=_brew_handler)
    inv = list_installed_apps(state, scan_root_overrides=[apps_dir], runner=runner, home_dir=home)
    assert inv.scan_status == "complete"
    by_name = {a.name: a for a in inv.apps}

    assert by_name["Safari"].is_apple_system is True
    assert by_name["Safari"].is_critical_protected is True

    assert by_name["Obsidian"].is_data_protected is True
    assert by_name["Adobe Reader"].official_uninstaller_hint is not None
    assert "Adobe" in by_name["Adobe Reader"].official_uninstaller_hint

    assert by_name["Raycast"].source == "homebrew_cask"
    assert by_name["Raycast"].cask_token == "raycast"
    assert by_name["Raycast"].is_data_protected is True

    assert by_name["MASApp"].source == "mas"


def test_critical_and_non_uninstallable_apple_apps_rejected(tmp_path: Path) -> None:
    state, home, apps_dir, _ = _make_state(tmp_path)
    safari = _make_app(apps_dir, "Safari.app", bundle_id="com.apple.Safari")
    textedit = _make_app(apps_dir, "TextEdit.app", bundle_id="com.apple.TextEdit")
    xcode = _make_app(apps_dir, "Xcode.app", bundle_id="com.apple.dt.Xcode")

    runner = FakeCommandRunner(default_result=CmdResult(1, "", ""))
    with pytest.raises(PolicyDeniedError):
        plan_app_uninstall(
            state,
            UninstallPlanRequest(bundle_path=str(safari)),
            scan_root_overrides=[apps_dir],
            home_dir=home,
            runner=runner,
        )
    with pytest.raises(PolicyDeniedError):
        plan_app_uninstall(
            state,
            UninstallPlanRequest(bundle_path=str(textedit)),
            scan_root_overrides=[apps_dir],
            home_dir=home,
            runner=runner,
        )
    # APPLE_UNINSTALLABLE_APPS allowed when user-installed
    plan = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(xcode)),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    assert plan.app.bundle_id == "com.apple.dt.Xcode"


def test_eight_step_remnant_discovery_buckets_and_review_only_rejection(tmp_path: Path) -> None:
    state, home, apps_dir, platform = _make_state(tmp_path)
    app_path = _make_app(
        apps_dir,
        "AcmeWidget.app",
        bundle_id="com.acme.widget",
        display_name="AcmeWidget",
    )
    lib = home / "Library"
    # Step 1: Application Support
    app_sup = lib / "Application Support" / "AcmeWidget"
    app_sup.mkdir(parents=True)
    (app_sup / "state.json").write_text("ok", encoding="utf-8")
    # Step 2: Caches
    cache_dir = lib / "Caches" / "com.acme.widget"
    cache_dir.mkdir(parents=True)
    (cache_dir / "cache.bin").write_bytes(b"12345")
    # Step 3: Containers
    cont_dir = lib / "Containers" / "com.acme.widget"
    cont_dir.mkdir(parents=True)
    (cont_dir / "Data.txt").write_text("x", encoding="utf-8")
    # Step 4: Group Containers -> always holdback in keep_data
    grp_dir = lib / "Group Containers" / "TEAM123.com.acme.widget"
    grp_dir.mkdir(parents=True)
    (grp_dir / "shared.db").write_bytes(b"abc")
    # Step 5: Preferences (own vs preserved com.apple.*)
    prefs_dir = lib / "Preferences"
    prefs_dir.mkdir(parents=True)
    own_plist = prefs_dir / "com.acme.widget.plist"
    own_plist.write_bytes(plistlib.dumps({"ok": True}))
    # Step 6: Saved Application State
    saved_dir = lib / "Saved Application State" / "com.acme.widget.savedState"
    saved_dir.mkdir(parents=True)
    (saved_dir / "windows.plist").write_bytes(b"state")
    # Step 7: LaunchAgents
    la_dir = lib / "LaunchAgents"
    la_dir.mkdir(parents=True)
    la_plist = la_dir / "com.acme.widget.helper.plist"
    la_plist.write_bytes(plistlib.dumps({"Label": "com.acme.widget.helper"}))
    # Holdback VM / lm-studio style folder
    vm_dir = lib / "Application Support" / "UTM"
    vm_dir.mkdir(parents=True)
    # Shell config reference
    (home / ".zshrc").write_text('export PATH="$HOME/AcmeWidget/bin:$PATH"\n', encoding="utf-8")

    # Step 8: pkgutil --pkgs receipt
    def _runner_handler(argv, env, timeout_s, max_bytes):
        if argv == ("/usr/sbin/pkgutil", "--pkgs"):
            return CmdResult(0, "com.apple.pkg.Core\ncom.acme.widget.pkg\n", "")
        if argv == ("/bin/ps", "-ax", "-o", "comm="):
            return CmdResult(0, "/bin/zsh\n", "")
        return CmdResult(1, "", "")

    runner = FakeCommandRunner(handler=_runner_handler)
    plan = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(app_path)),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    assert plan.scan_status == "complete"
    assert plan.sibling_present is False
    by_bucket = {b.bucket: b for b in plan.buckets}

    assert len(by_bucket["own"].items) == 1
    assert by_bucket["own"].items[0].path == str(app_path)

    with_data_paths = {i.path for i in by_bucket["with_data"].items}
    assert str(app_sup) in with_data_paths
    assert str(cache_dir) in with_data_paths
    assert str(cont_dir) in with_data_paths
    assert str(own_plist) in with_data_paths
    assert str(saved_dir) in with_data_paths
    assert str(la_plist) in with_data_paths

    keep_data_paths = {i.path for i in by_bucket["keep_data"].items}
    assert str(grp_dir) in keep_data_paths
    assert all(not i.selected_by_default for i in by_bucket["keep_data"].items)

    review_bucket = by_bucket["review_only_system_files"]
    assert review_bucket.selectable is False
    assert any("com.acme.widget.pkg.plist" in i.path for i in review_bucket.items)

    # Reject selecting review_only_system_files ID
    review_id = review_bucket.items[0].item_id
    with pytest.raises(PolicyDeniedError):
        execute_app_uninstall(
            state,
            UninstallExecuteRequest(
                plan_id=plan.plan_id,
                approval_token=plan.approval_grant.token,
                selected_item_ids=[review_id],
            ),
            scan_root_overrides=[apps_dir],
            home_dir=home,
            runner=runner,
        )

    # Fresh plan to execute `own` + `with_data`
    plan2 = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(app_path)),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    by_bucket2 = {b.bucket: b for b in plan2.buckets}
    selected = [by_bucket2["own"].items[0].item_id] + [i.item_id for i in by_bucket2["with_data"].items]
    exec_res = execute_app_uninstall(
        state,
        UninstallExecuteRequest(
            plan_id=plan2.plan_id,
            approval_token=plan2.approval_grant.token,
            selected_item_ids=selected,
            include_keep_data=False,
        ),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    assert exec_res.undoable is False
    assert not app_path.exists()
    assert not cache_dir.exists()
    assert grp_dir.exists()  # keep_data preserved!
    assert ".zshrc:1" in exec_res.restore_guidance_ko
    assert len(platform.real_trashed) == len(selected)

    # Token cannot be replayed
    with pytest.raises(PolicyDeniedError) as replay_exc:
        execute_app_uninstall(
            state,
            UninstallExecuteRequest(
                plan_id=plan2.plan_id,
                approval_token=plan2.approval_grant.token,
                selected_item_ids=selected,
            ),
            scan_root_overrides=[apps_dir],
            home_dir=home,
            runner=runner,
        )
    assert replay_exc.value.details.get("subcode") == SUBCODE_TOKEN_INVALID


def test_data_protected_and_holdback_items_routed_to_keep_data(tmp_path: Path) -> None:
    state, home, apps_dir, _ = _make_state(tmp_path)
    obsidian = _make_app(apps_dir, "Obsidian.app", bundle_id="md.obsidian", display_name="Obsidian")
    sup = home / "Library" / "Application Support" / "Obsidian"
    sup.mkdir(parents=True)
    (sup / "vault.json").write_text("{}", encoding="utf-8")

    runner = FakeCommandRunner(default_result=CmdResult(1, "", ""))
    plan = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(obsidian)),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    by_bucket = {b.bucket: b for b in plan.buckets}
    assert any(i.path == str(sup) for i in by_bucket["keep_data"].items)
    assert all(i.path != str(sup) for i in by_bucket["with_data"].items)


def test_sibling_app_execute_time_recheck_and_partial_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, home, apps_dir, _ = _make_state(tmp_path)
    app1 = _make_app(apps_dir, "Zed.app", bundle_id="dev.zed.Zed", display_name="Zed")
    sup = home / "Library" / "Application Support" / "Zed"
    sup.mkdir(parents=True)
    grp = home / "Library" / "Group Containers" / "group.dev.zed.Zed"
    grp.mkdir(parents=True)

    runner = FakeCommandRunner(default_result=CmdResult(0, "", ""))
    # Plan when no sibling exists yet
    plan = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(app1)),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    assert plan.sibling_present is False
    by_bucket = {b.bucket: b for b in plan.buckets}
    own_id = by_bucket["own"].items[0].item_id

    # Install a sibling AFTER plan, BEFORE execute
    _make_app(apps_dir, "Zed Nightly.app", bundle_id="dev.zed.Zed-Preview", display_name="Zed Nightly")

    with pytest.raises(PolicyDeniedError) as exc_sib:
        execute_app_uninstall(
            state,
            UninstallExecuteRequest(
                plan_id=plan.plan_id,
                approval_token=plan.approval_grant.token,
                selected_item_ids=[own_id],
                include_keep_data=True,
            ),
            scan_root_overrides=[apps_dir],
            home_dir=home,
            runner=runner,
        )
    assert exc_sib.value.details.get("subcode") == SUBCODE_SIBLING_BLOCKED
    assert app1.exists()
    assert grp.exists()

    # Now remove sibling and simulate unreadable scan root at execute time -> SUBCODE_SCAN_PARTIAL
    shutil.rmtree(apps_dir / "Zed Nightly.app")
    plan2 = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(app1)),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    own_id2 = next(b for b in plan2.buckets if b.bucket == "own").items[0].item_id
    unreadable_root = tmp_path / "locked_apps"
    unreadable_root.mkdir()

    real_scandir = os.scandir

    def _partial_scandir(p):
        if Path(p) == unreadable_root:
            raise PermissionError("TCC denied")
        return real_scandir(p)

    monkeypatch.setattr(os, "scandir", _partial_scandir)
    with pytest.raises(PolicyDeniedError) as exc_part:
        execute_app_uninstall(
            state,
            UninstallExecuteRequest(
                plan_id=plan2.plan_id,
                approval_token=plan2.approval_grant.token,
                selected_item_ids=[own_id2],
                include_keep_data=True,
            ),
            scan_root_overrides=[apps_dir, unreadable_root],
            home_dir=home,
            runner=runner,
        )
    assert exc_part.value.details.get("subcode") == SUBCODE_SCAN_PARTIAL


def test_app_running_and_toctou_and_brew_nozap_validation(tmp_path: Path) -> None:
    state, home, apps_dir, _ = _make_state(tmp_path)
    app_path = _make_app(
        apps_dir,
        "OrbStack.app",
        bundle_id="dev.kdrag0n.MacVirt",
        display_name="OrbStack",
        executable="OrbStack",
    )

    def _brew_running_handler(argv, env, timeout_s, max_bytes):
        if argv[1:3] == ("list", "--cask"):
            return CmdResult(0, "orbstack\n", "")
        if argv[1:4] == ("info", "--cask", "--json=v2"):
            return CmdResult(
                0,
                json.dumps({"casks": [{"token": "orbstack", "artifacts": [{"app": ["OrbStack.app"]}]}]}),
                "",
            )
        if argv == ("/bin/ps", "-ax", "-o", "comm="):
            return CmdResult(0, f"{app_path}/Contents/MacOS/OrbStack\n", "")
        if argv[1:3] == ("uninstall", "--cask"):
            assert "--zap" not in argv
            assert BREW_CASK_TOKEN_RE.fullmatch(argv[3])
            return CmdResult(0, "", "")
        return CmdResult(1, "", "")

    runner_running = FakeCommandRunner(handler=_brew_running_handler)
    plan = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(app_path)),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner_running,
    )
    assert plan.brew_nozap_command == "brew uninstall --cask orbstack"
    assert "--zap" not in (plan.brew_nozap_command or "")
    own_id = next(b for b in plan.buckets if b.bucket == "own").items[0].item_id

    # Running app rejected with SUBCODE_APP_RUNNING
    with pytest.raises(PolicyDeniedError) as exc_run:
        execute_app_uninstall(
            state,
            UninstallExecuteRequest(
                plan_id=plan.plan_id,
                approval_token=plan.approval_grant.token,
                selected_item_ids=[own_id],
                use_brew_nozap=True,
            ),
            scan_root_overrides=[apps_dir],
            home_dir=home,
            runner=runner_running,
        )
    assert exc_run.value.details.get("subcode") == SUBCODE_APP_RUNNING

    # Stopped app executes `brew uninstall --cask orbstack` without `--zap`
    def _brew_stopped_handler(argv, env, timeout_s, max_bytes):
        if argv == ("/bin/ps", "-ax", "-o", "comm="):
            return CmdResult(0, "/bin/zsh\n", "")
        return _brew_running_handler(argv, env, timeout_s, max_bytes)

    runner_stopped = FakeCommandRunner(handler=_brew_stopped_handler)
    plan2 = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(app_path)),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner_stopped,
    )
    own_id2 = next(b for b in plan2.buckets if b.bucket == "own").items[0].item_id
    res = execute_app_uninstall(
        state,
        UninstallExecuteRequest(
            plan_id=plan2.plan_id,
            approval_token=plan2.approval_grant.token,
            selected_item_ids=[own_id2],
            use_brew_nozap=True,
        ),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner_stopped,
    )
    assert res.results[0].outcome == "applied"
    brew_calls = [c[0] for c in runner_stopped.calls if "uninstall" in c[0]]
    assert len(brew_calls) == 1
    assert "--zap" not in brew_calls[0]
    assert brew_calls[0][-2:] == ("--cask", "orbstack")

    # TOCTOU drift check on bundle replacement
    plan3 = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(app_path)),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner_stopped,
    )
    own_id3 = next(b for b in plan3.buckets if b.bucket == "own").items[0].item_id
    os.utime(app_path, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    with pytest.raises(ToctouAnchorDriftError):
        execute_app_uninstall(
            state,
            UninstallExecuteRequest(
                plan_id=plan3.plan_id,
                approval_token=plan3.approval_grant.token,
                selected_item_ids=[own_id3],
            ),
            scan_root_overrides=[apps_dir],
            home_dir=home,
            runner=runner_stopped,
        )


# =============================================================================
# OPTIMIZE TESTS
# =============================================================================


def test_optimize_catalog_19_tasks_and_retired_rejected(tmp_path: Path) -> None:
    state, home, _, _ = _make_state(tmp_path)
    assert len(OPTIMIZE_CATALOG) == 19
    assert len(NON_SUDO_OPTIMIZE_ACTIONS) == 14
    assert len(SUDO_OPTIMIZE_ACTIONS) == 5

    runner = FakeCommandRunner(default_result=CmdResult(0, "", ""))
    plan = plan_system_optimize(state, OptimizePlanRequest(), home_dir=home, runner=runner)
    assert len(plan.executable_actions) == 14
    assert len(plan.handoff_actions) == 5

    # All 5 sudo tasks must have static TerminalHandoff and selectable=False
    for handoff_act in plan.handoff_actions:
        assert handoff_act.requires_sudo is True
        assert handoff_act.selectable is False
        assert handoff_act.selected_by_default is False
        assert handoff_act.terminal_handoff is not None
        assert handoff_act.terminal_handoff.requires_sudo is True
        assert handoff_act.terminal_handoff.command.startswith("sudo ")

    # Retired tasks rejected
    for retired in RETIRED_OPTIMIZE_ACTIONS:
        with pytest.raises(ValidationDahriError):
            plan_system_optimize(
                state,
                OptimizePlanRequest(action_ids=[retired]),
                home_dir=home,
                runner=runner,
            )

    # Sudo handoff task rejected if sent in execute `selected_item_ids`
    for sudo_id in SUDO_OPTIMIZE_ACTIONS:
        p_sudo = plan_system_optimize(state, OptimizePlanRequest(), home_dir=home, runner=runner)
        with pytest.raises(PolicyDeniedError) as exc:
            execute_system_optimize(
                state,
                MaintenanceExecuteRequest(
                    plan_id=p_sudo.plan_id,
                    approval_token=p_sudo.approval_grant.token,
                    selected_item_ids=[sudo_id],
                ),
                home_dir=home,
                runner=runner,
            )
        assert exc.value.details.get("subcode") == SUBCODE_SUDO_HANDOFF_ONLY


def test_plutil_binary_split_repair_keeps_preserved_prefixes(tmp_path: Path) -> None:
    state, home, _, platform = _make_state(tmp_path)
    prefs = home / "Library" / "Preferences"
    prefs.mkdir(parents=True)

    apple_plist = prefs / "com.apple.dock.plist"
    global_plist = prefs / ".GlobalPreferences.plist"
    login_plist = prefs / "loginwindow.plist"
    dahri_plist = prefs / "com.das6035.dahri.plist"
    good1 = prefs / "com.vendor.good1.plist"
    good2 = prefs / "com.vendor.good2.plist"
    corrupt = prefs / "com.vendor.broken.plist"

    for p in (apple_plist, global_plist, login_plist, dahri_plist, good1, good2):
        p.write_bytes(plistlib.dumps({"ok": True}))
    corrupt.write_bytes(b"<<<not a valid plist>>>")

    def _plutil_handler(argv, env, timeout_s, max_bytes):
        if argv[:2] == ("/usr/bin/plutil", "-lint"):
            # Preserved plists must never be sent to plutil
            for arg in argv[2:]:
                name = Path(arg).name
                assert not name.startswith(("com.apple.", ".GlobalPreferences", "loginwindow", "com.das6035.dahri"))
            if str(corrupt) in argv[2:]:
                return CmdResult(1, "", f"{corrupt}: Property List error")
            return CmdResult(0, "", "")
        return CmdResult(0, "", "")

    runner = FakeCommandRunner(handler=_plutil_handler)
    plan = plan_system_optimize(
        state,
        OptimizePlanRequest(action_ids=["broken_preferences_repair"]),
        home_dir=home,
        runner=runner,
    )
    act = plan.executable_actions[0]
    assert act.outcome == "attention"
    assert act.target_paths == [str(corrupt)]

    res = execute_system_optimize(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan.plan_id,
            approval_token=plan.approval_grant.token,
            selected_item_ids=["broken_preferences_repair"],
        ),
        home_dir=home,
        runner=runner,
    )
    assert res.results[0].outcome == "applied"
    assert not corrupt.exists()
    assert good1.exists() and good2.exists()
    assert apple_plist.exists() and global_plist.exists() and login_plist.exists() and dahri_plist.exists()
    assert any(src == corrupt for src, _ in platform.real_trashed)


def test_idle_dmg_detach_skips_active_and_detaches_without_force(tmp_path: Path) -> None:
    state, home, _, _ = _make_state(tmp_path)
    hdiutil_plist = plistlib.dumps(
        {
            "images": [
                {
                    "image-path": "/Users/test/Downloads/IdleApp.dmg",
                    "system-entities": [{"mount-point": "/Volumes/IdleApp", "dev-entry": "/dev/disk4"}],
                },
                {
                    "image-path": "/Users/test/Downloads/BusyApp.dmg",
                    "system-entities": [{"mount-point": "/Volumes/BusyApp", "dev-entry": "/dev/disk5"}],
                },
                {
                    "image-path": "/System/Library/CoreSimulator/Volumes/sim.dmg",
                    "system-entities": [{"mount-point": "/Library/Developer/CoreSimulator/Volumes/sim"}],
                },
            ]
        }
    ).decode("utf-8")

    def _dmg_handler(argv, env, timeout_s, max_bytes):
        if argv == ("/usr/bin/hdiutil", "info", "-plist"):
            return CmdResult(0, hdiutil_plist, "")
        if argv[:2] == ("/usr/sbin/lsof", "-nP"):
            return CmdResult(0, "p123\nn/Volumes/BusyApp/open.txt\n", "")
        if argv == ("/bin/ps", "-ax", "-o", "comm="):
            return CmdResult(0, "/bin/zsh\n", "")
        if argv[:2] == ("/usr/bin/hdiutil", "detach"):
            assert "-force" not in argv
            assert argv[2] == "/Volumes/IdleApp"
            return CmdResult(0, "", "")
        return CmdResult(1, "", "")

    runner = FakeCommandRunner(handler=_dmg_handler)
    plan = plan_system_optimize(
        state,
        OptimizePlanRequest(action_ids=["idle_dmg_eject"]),
        home_dir=home,
        runner=runner,
    )
    assert plan.executable_actions[0].outcome == "attention"
    assert plan.executable_actions[0].target_paths == ["/Volumes/IdleApp"]

    res = execute_system_optimize(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan.plan_id,
            approval_token=plan.approval_grant.token,
            selected_item_ids=["idle_dmg_eject"],
        ),
        home_dir=home,
        runner=runner,
    )
    assert res.results[0].outcome == "applied"
    assert res.results[0].affected_paths == ["/Volumes/IdleApp"]


def test_all_14_non_sudo_optimize_tasks_execute_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, home, apps_dir, _ = _make_state(tmp_path)
    lib = home / "Library"

    # 1. saved_state_cleanup (>30d vs recent)
    saved_dir = lib / "Saved Application State"
    stale_ss = saved_dir / "com.old.app.savedState"
    recent_ss = saved_dir / "com.new.app.savedState"
    stale_ss.mkdir(parents=True)
    recent_ss.mkdir(parents=True)
    (stale_ss / "data.plist").write_bytes(b"old")
    old_ts = (datetime.now(UTC) - timedelta(days=45)).timestamp()
    os.utime(stale_ss, (old_ts, old_ts))

    # 2. cache_refresh
    ql_cache = lib / "Caches" / "com.apple.QuickLook.thumbnailcache"
    ql_cache.mkdir(parents=True)
    (ql_cache / "thumb.db").write_bytes(b"thumb")

    # 3. launch_agents_cleanup (read-only audit)
    la_dir = lib / "LaunchAgents"
    la_dir.mkdir(parents=True)
    (la_dir / "com.missing.agent.plist").write_bytes(
        plistlib.dumps({"Label": "com.missing.agent", "Program": "/nonexistent/binary/agent"})
    )

    # 4. login_items_audit (read-only audit)
    prefs = lib / "Preferences"
    prefs.mkdir(parents=True, exist_ok=True)
    (prefs / "com.apple.loginitems.plist").write_bytes(
        plistlib.dumps({"SessionItems": {"CustomListItems": [{"Path": "/nonexistent/Login.app"}]}})
    )

    # 5. spotlight_orphan_rules_cleanup
    _make_app(apps_dir, "KeepMe.app", bundle_id="com.keep.app")
    (prefs / "com.apple.Spotlight.plist").write_bytes(
        plistlib.dumps(
            {
                "EnabledPreferenceRules": [
                    "System.core",
                    "com.apple.Safari",
                    "Custom.Group",
                    "com.orphan.removed",
                ]
            }
        )
    )

    # 6. shared_file_list_repair
    sfl_dir = lib / "Application Support" / "com.apple.sharedfilelist"
    sfl_dir.mkdir(parents=True)
    bad_sfl = sfl_dir / "com.apple.LSSharedFileList.FavoriteItems.sfl3"
    bad_sfl.write_bytes(b"corrupt")

    # 7. quarantine_cleanup
    qdb = prefs / "com.apple.LaunchServices.QuarantineEventsV2"
    qdb.write_bytes(b"sqlite")

    # 8. sqlite_vacuum (locked vs eligible)
    safari_dir = lib / "Safari"
    safari_dir.mkdir(parents=True)
    hist_db = safari_dir / "History.db"
    hist_db.write_bytes(b"sqlite-db")

    # 9. notification_cleanup (<50MB -> unchanged; test unavailable when missing)
    # 10. coreduet_cleanup (unavailable when missing)
    pass

    def _all_handler(argv, env, timeout_s, max_bytes):
        if argv[:2] == ("/usr/sbin/lsof", "-nP"):
            return CmdResult(1, "", "")
        if argv == ("/bin/ps", "-ax", "-o", "comm="):
            return CmdResult(0, "/bin/zsh\n", "")
        if argv[:2] == ("/usr/bin/qlmanage", "-r"):
            return CmdResult(0, "", "")
        if argv[:3] == ("/usr/bin/defaults", "read", "com.apple.desktopservices"):
            return CmdResult(1, "", "not set")
        if argv[:3] == ("/usr/bin/defaults", "write", "com.apple.desktopservices"):
            return CmdResult(0, "", "")
        if argv[:3] == ("/usr/bin/defaults", "read", "-g"):
            return CmdResult(0, "1\n", "")
        if argv[:3] == ("/usr/bin/defaults", "read", "com.apple.frameworks.diskimages"):
            return CmdResult(1, "", "")
        if argv[:4] == ("/usr/bin/defaults", "write", "com.apple.Spotlight", "EnabledPreferenceRules"):
            return CmdResult(0, "", "")
        if argv[:2] == ("/usr/bin/plutil", "-lint"):
            if str(bad_sfl) in argv[2:]:
                return CmdResult(1, "", "bad sfl")
            return CmdResult(0, "", "")
        if argv[0] == "/usr/bin/sqlite3":
            if "LSQuarantineEvent" in argv[2]:
                return CmdResult(0, "42\n", "")
            if "PRAGMA page_count" in argv[2]:
                return CmdResult(0, "100\n20\nok\n", "")
            if argv[2] == "VACUUM;":
                return CmdResult(0, "", "")
        if argv[:2] == ("/usr/bin/hdiutil", "info"):
            return CmdResult(0, plistlib.dumps({"images": []}).decode("utf-8"), "")
        return CmdResult(0, "", "")

    runner = FakeCommandRunner(handler=_all_handler)
    # Also ensure ActiveHandleGuard does not interfere with real local ps/lsof
    monkeypatch.setattr(
        state.handle_guard,
        "probe",
        lambda force=False: HandleProbeResult(
            state="direct",
            open_paths=frozenset(),
            running_commands=frozenset({"zsh"}),
            captured_at_monotonic=0.0,
        ),
    )

    plan = plan_system_optimize(state, OptimizePlanRequest(), home_dir=home, runner=runner)
    res = execute_system_optimize(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan.plan_id,
            approval_token=plan.approval_grant.token,
            selected_item_ids=list(NON_SUDO_OPTIMIZE_ACTIONS),
        ),
        home_dir=home,
        runner=runner,
    )
    by_id = {r.action_id: r for r in res.results}
    assert len(by_id) == 14
    assert len(res.audit_ids) == 14

    assert by_id["saved_state_cleanup"].outcome == "applied"
    assert not stale_ss.exists() and recent_ss.exists()

    assert by_id["cache_refresh"].outcome == "applied"
    assert by_id["prevent_network_dsstore"].outcome == "applied"
    assert by_id["launch_agents_cleanup"].outcome == "attention"
    assert by_id["login_items_audit"].outcome == "attention"
    assert by_id["legacy_overrides_audit"].outcome == "attention"
    assert by_id["spotlight_orphan_rules_cleanup"].outcome == "applied"
    assert by_id["shared_file_list_repair"].outcome == "applied"
    assert not bad_sfl.exists()
    assert by_id["quarantine_cleanup"].outcome == "applied"
    assert by_id["sqlite_vacuum"].outcome == "applied"
    assert by_id["notification_cleanup"].outcome == "unavailable"
    assert by_id["coreduet_cleanup"].outcome == "unavailable"
    assert by_id["idle_dmg_eject"].outcome == "unchanged"
    assert by_id["broken_preferences_repair"].outcome == "unchanged"

    # Verify SQLite locked -> `skipped` for sqlite_vacuum
    def _locked_handler(argv, env, timeout_s, max_bytes):
        if argv[0] == "/usr/bin/sqlite3" and argv[2] == "VACUUM;":
            return CmdResult(1, "", "Error: database is locked")
        return _all_handler(argv, env, timeout_s, max_bytes)

    runner_locked = FakeCommandRunner(handler=_locked_handler)
    plan_locked = plan_system_optimize(
        state,
        OptimizePlanRequest(action_ids=["sqlite_vacuum"]),
        home_dir=home,
        runner=runner_locked,
    )
    res_locked = execute_system_optimize(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan_locked.plan_id,
            approval_token=plan_locked.approval_grant.token,
            selected_item_ids=["sqlite_vacuum"],
        ),
        home_dir=home,
        runner=runner_locked,
    )
    assert res_locked.results[0].outcome == "skipped"


def test_korean_copy_gate_and_zero_mole_reference_on_owned_modules() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    for rel in (
        "packages/dahri-core/src/dahri_core/maintenance/uninstall.py",
        "packages/dahri-core/src/dahri_core/maintenance/optimize.py",
    ):
        text = (repo_root / rel).read_text(encoding="utf-8")
        assert "임시 보관" not in text
        assert "Mole" not in text
        assert "mole-analysis" not in text
        assert "습니다" not in text


def test_uninstall_plan_sibling_and_partial_route_shared_to_keep_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, home, apps_dir, _ = _make_state(tmp_path)
    app1 = _make_app(apps_dir, "SuiteEditor.app", bundle_id="com.suitecorp.editor", display_name="Suite Editor")
    _make_app(apps_dir, "SuiteViewer.app", bundle_id="com.suitecorp.viewer", display_name="Suite Viewer")
    vendor_sup = home / "Library" / "Application Support" / "com.suitecorp"
    vendor_sup.mkdir(parents=True)
    (vendor_sup / "shared.json").write_text("{}", encoding="utf-8")

    runner = FakeCommandRunner(default_result=CmdResult(1, "", ""))
    plan = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(app1)),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    assert plan.sibling_present is True
    by_bucket = {b.bucket: b for b in plan.buckets}
    assert any(i.path == str(vendor_sup) for i in by_bucket["keep_data"].items)
    assert all(i.path != str(vendor_sup) for i in by_bucket["with_data"].items)

    # Also test partial scan at plan time routes Application Support to keep_data
    shutil.rmtree(apps_dir / "SuiteViewer.app")
    app_sup_own = home / "Library" / "Application Support" / "Suite Editor"
    app_sup_own.mkdir(parents=True)
    locked_root = tmp_path / "locked_root"
    locked_root.mkdir()
    real_scandir = os.scandir

    def _partial_scandir(p):
        if Path(p) == locked_root:
            raise PermissionError("denied")
        return real_scandir(p)

    monkeypatch.setattr(os, "scandir", _partial_scandir)
    plan_partial = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(app1)),
        scan_root_overrides=[apps_dir, locked_root],
        home_dir=home,
        runner=runner,
    )
    assert plan_partial.scan_status == "partial"
    by_bucket_p = {b.bucket: b for b in plan_partial.buckets}
    assert any(i.path == str(app_sup_own) for i in by_bucket_p["keep_data"].items)


def test_notification_coreduet_and_spotlight_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, home, _, _ = _make_state(tmp_path)
    notif_db = home / "Library" / "Group Containers" / "group.com.apple.usernoted" / "db2" / "db"
    notif_db.parent.mkdir(parents=True)
    notif_db.write_bytes(b"0")
    os.truncate(notif_db, 51 * 1024 * 1024)

    cd_db = home / "Library" / "Application Support" / "Knowledge" / "knowledgeC.db"
    cd_db.parent.mkdir(parents=True)
    cd_db.write_bytes(b"0")
    os.truncate(cd_db, 60 * 1024 * 1024)
    cd_wal = Path(f"{cd_db}-wal")
    cd_wal.write_bytes(b"0")
    os.truncate(cd_wal, 45 * 1024 * 1024)
    cd_shm = Path(f"{cd_db}-shm")
    cd_shm.write_bytes(b"shm")

    spot_plist = home / "Library" / "Preferences" / "com.apple.Spotlight.plist"
    spot_plist.parent.mkdir(parents=True, exist_ok=True)
    spot_plist.write_bytes(plistlib.dumps({"EnabledPreferenceRules": ["com.orphan.app"]}))

    def _handler(argv, env, timeout_s, max_bytes):
        if argv[:2] == ("/usr/sbin/lsof", "-nP"):
            return CmdResult(1, "", "")
        if argv == ("/bin/ps", "-ax", "-o", "comm="):
            return CmdResult(0, "/bin/zsh\n", "")
        if argv[0] == "/usr/bin/sqlite3":
            return CmdResult(0, "", "")
        if argv[:3] == ("/bin/launchctl", "kill", "SIGTERM"):
            assert "com.apple.notificationcenterui.agent" in argv[3]
            return CmdResult(0, "", "")
        return CmdResult(0, "", "")

    runner = FakeCommandRunner(handler=_handler)
    monkeypatch.setattr(
        state.handle_guard,
        "probe",
        lambda force=False: HandleProbeResult(
            state="direct",
            open_paths=frozenset(),
            running_commands=frozenset({"zsh"}),
            captured_at_monotonic=0.0,
        ),
    )

    plan = plan_system_optimize(
        state,
        OptimizePlanRequest(
            action_ids=["notification_cleanup", "coreduet_cleanup", "spotlight_orphan_rules_cleanup"]
        ),
        home_dir=home,
        runner=runner,
    )
    assert all(a.outcome == "attention" for a in plan.executable_actions)

    res = execute_system_optimize(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan.plan_id,
            approval_token=plan.approval_grant.token,
            selected_item_ids=[
                "notification_cleanup",
                "coreduet_cleanup",
                "spotlight_orphan_rules_cleanup",
            ],
        ),
        home_dir=home,
        runner=runner,
    )
    by_id = {r.action_id: r for r in res.results}
    assert by_id["notification_cleanup"].outcome == "applied"
    assert by_id["coreduet_cleanup"].outcome == "applied"
    # Sidecars must NEVER be directly deleted by coreduet_cleanup
    assert cd_wal.exists() and cd_shm.exists()
    assert by_id["spotlight_orphan_rules_cleanup"].outcome == "applied"
    assert any(c[0][:3] == ("/bin/launchctl", "kill", "SIGTERM") for c in runner.calls)


def test_brew_invalid_token_rejected_and_shared_file_list_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert BREW_CASK_TOKEN_RE.fullmatch("visual-studio-code")
    assert not BREW_CASK_TOKEN_RE.fullmatch("bad token;rm -rf /")

    state, home, _, _ = _make_state(tmp_path)
    sfl_dir = home / "Library" / "Application Support" / "com.apple.sharedfilelist"
    sfl_dir.mkdir(parents=True)
    real_scandir = os.scandir

    def _deny_sfl(p):
        if Path(p) == sfl_dir:
            raise PermissionError("denied")
        return real_scandir(p)

    monkeypatch.setattr(os, "scandir", _deny_sfl)
    runner = FakeCommandRunner(default_result=CmdResult(0, "", ""))
    plan = plan_system_optimize(
        state,
        OptimizePlanRequest(action_ids=["shared_file_list_repair"]),
        home_dir=home,
        runner=runner,
    )
    assert plan.executable_actions[0].outcome == "unavailable"

