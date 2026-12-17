"""Unit & live Process-5 Seatbelt tests for Phase 2-4 Historical Orphan Hunter."""

from __future__ import annotations

import os
import plistlib
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import PolicyDeniedError, ToctouAnchorDriftError
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.plans import MaintenancePlanStore
from dahri_core.maintenance.schemas import UninstallExecuteRequest, UninstallPlanRequest
from dahri_core.maintenance.uninstall import (
    execute_app_uninstall,
    plan_app_uninstall,
    scan_historical_orphans,
)
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.steward.contracts import CmdResult, FakeCommandRunner


class _DiskTrashPlatform(InMemoryFakePlatformAdapter):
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


def _make_app(root: Path, app_dir_name: str, *, bundle_id: str, display_name: str) -> Path:
    app_path = root / app_dir_name
    contents = app_path / "Contents"
    macos_dir = contents / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)
    exec_name = app_path.stem
    (macos_dir / exec_name).write_bytes(b"#!/bin/sh\necho ok\n")
    (contents / "Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleVersion": "1.0.0",
                "CFBundleShortVersionString": "1.0.0",
                "CFBundleExecutable": exec_name,
                "CFBundleIdentifier": bundle_id,
                "CFBundleDisplayName": display_name,
            }
        )
    )
    return app_path


def _make_state(tmp_path: Path) -> tuple[SimpleNamespace, Path, Path, _DiskTrashPlatform]:
    home = (tmp_path / "home").resolve()
    home.mkdir(parents=True, exist_ok=True)
    apps_dir = home / "Applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    cfg = DahriConfig.from_data_dir(tmp_path / "dahri-data")
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = _DiskTrashPlatform(home / ".Trash")
    state = SimpleNamespace(
        config=cfg,
        db=db,
        platform=platform,
        maintenance_plans=MaintenancePlanStore(db),
        handle_guard=ActiveHandleGuard(),
    )
    return state, home, apps_dir, platform


def _age_path(path: Path, days: int, now: datetime) -> None:
    ts = (now - timedelta(days=days)).timestamp()
    if path.is_dir():
        for root, dirs, files in os.walk(path):
            for name in files:
                os.utime(os.path.join(root, name), (ts, ts))
            for name in dirs:
                os.utime(os.path.join(root, name), (ts, ts))
    os.utime(path, (ts, ts))


def test_scan_historical_orphans_in_process5_seatbelt_enforces_all_guards_and_trashes_via_rule_of_two(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    state, home, apps_dir, platform = _make_state(tmp_path)
    monkeypatch.setenv("HOME", str(home))

    _make_app(apps_dir, "ActiveApp.app", bundle_id="com.acme.active", display_name="ActiveApp")
    sib_app = _make_app(apps_dir, "SiblingApp.app", bundle_id="com.vendor.suite", display_name="SiblingApp")

    lib = home / "Library"
    app_sup = lib / "Application Support"
    caches = lib / "Caches"
    prefs = lib / "Preferences"
    saved = lib / "Saved Application State"
    groups = lib / "Group Containers"
    agents = lib / "LaunchAgents"
    for d in (app_sup, caches, prefs, saved, groups, agents):
        d.mkdir(parents=True, exist_ok=True)

    # A. True historical orphan (>= 30 days inactive, not installed, no pkgutil, no sibling)
    orphan_cache = caches / "com.legacy.goneapp"
    orphan_cache.mkdir()
    (orphan_cache / "blob.bin").write_bytes(b"a" * 4096)
    _age_path(orphan_cache, 45, now)

    orphan_pref = prefs / "com.legacy.goneapp.plist"
    orphan_pref.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.legacy.goneapp"}))
    _age_path(orphan_pref, 45, now)

    # B. Recent (< 30 days) uninstalled remnant -> skipped by 30d inactivity guard
    recent_cache = caches / "com.recent.deleted"
    recent_cache.mkdir()
    (recent_cache / "recent.bin").write_bytes(b"b" * 2048)
    _age_path(recent_cache, 10, now)

    # C. Installed app's own cache (>= 30 days untouched) -> skipped
    active_cache = caches / "com.acme.active"
    active_cache.mkdir()
    (active_cache / "ok.bin").write_bytes(b"c" * 2048)
    _age_path(active_cache, 60, now)

    # D. SYSTEM_CRITICAL_BUNDLES -> skipped
    finder_cache = caches / "com.apple.finder"
    finder_cache.mkdir()
    (finder_cache / "f.bin").write_bytes(b"d" * 1024)
    _age_path(finder_cache, 90, now)

    # E. DATA_PROTECTED_BUNDLES -> protected, never in actionable orphans
    onepass = app_sup / "com.1password.1password"
    onepass.mkdir()
    (onepass / "vault.sqlite").write_bytes(b"e" * 2048)
    _age_path(onepass, 90, now)

    # F. pkgutil --pkgs receipt match -> protected, never in actionable orphans
    pkg_cache = caches / "com.pkgtool.cli"
    pkg_cache.mkdir()
    (pkg_cache / "cli.bin").write_bytes(b"f" * 2048)
    _age_path(pkg_cache, 90, now)

    # G. Team ID sibling_present in Group Containers -> protected, never in actionable orphans
    sib_group = groups / "TEAM123456.com.otherbrand.old"
    sib_group.mkdir()
    (sib_group / "shared.db").write_bytes(b"g" * 2048)
    _age_path(sib_group, 90, now)

    def _runner(argv, env, timeout_s, max_bytes):
        if argv == ("/usr/sbin/pkgutil", "--pkgs"):
            return CmdResult(0, "com.apple.pkg.Core\ncom.pkgtool.cli\n", "")
        if argv == ("/bin/ps", "-ax", "-o", "comm="):
            return CmdResult(0, "/bin/zsh\n", "")
        return CmdResult(1, "", "")

    def _team_id(app_path: Path) -> str | None:
        if app_path.resolve() == sib_app.resolve():
            return "TEAM123456"
        return "OTHER00001"

    res = scan_historical_orphans(
        state,
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=FakeCommandRunner(handler=_runner),
        team_id_fn=_team_id,
        now=now,
        use_sandbox=True,
    )
    assert res.scan_status == "complete"
    assert res.sandbox_profile == "orphan-meta-worker.sbpl"
    assert res.inactivity_days_threshold == 30

    assert len(res.orphans) == 1
    grp = res.orphans[0]
    assert grp.bundle_id == "com.legacy.goneapp"
    assert grp.inactive_days >= 45
    assert {it.path for it in grp.items} == {str(orphan_cache), str(orphan_pref)}

    protected_by_code = {p.reason_code: p for p in res.protected_items}
    assert "data_protected_bundle" in protected_by_code
    assert protected_by_code["data_protected_bundle"].bundle_id == "com.1password.1password"
    assert "pkgutil_receipt_present" in protected_by_code
    assert protected_by_code["pkgutil_receipt_present"].bundle_id == "com.pkgtool.cli"
    assert "sibling_present" in protected_by_code
    assert protected_by_code["sibling_present"].team_id == "TEAM123456"

    # Confirmed cleanup executes via uninstall Rule-of-Two -> Finder 휴지통
    plan = plan_app_uninstall(
        state,
        UninstallPlanRequest(
            bundle_path=grp.inferred_bundle_path,
            bundle_id=grp.bundle_id,
            app_name=grp.app_name,
            remnant_only=True,
        ),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=FakeCommandRunner(handler=_runner),
    )
    with_data = next(b for b in plan.buckets if b.bucket == "with_data")
    assert {i.path for i in with_data.items} == {str(orphan_cache), str(orphan_pref)}

    exec_res = execute_app_uninstall(
        state,
        UninstallExecuteRequest(
            plan_id=plan.plan_id,
            approval_token=plan.approval_grant.token,
            selected_item_ids=[i.item_id for i in with_data.items],
        ),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=FakeCommandRunner(handler=_runner),
    )
    assert exec_res.undoable is False
    assert all(r.outcome == "trashed" for r in exec_res.results)
    assert not orphan_cache.exists()
    assert not orphan_pref.exists()
    assert len(platform.real_trashed) == 2


def test_get_uninstall_orphans_api_endpoint_requires_auth_and_returns_response(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = DahriConfig.from_data_dir(tmp_path / "dahri-api")
    cfg.ensure_data_dirs()
    app = create_app(config=cfg, session_token="secret-tok")

    fake_home = tmp_path / "empty-home"
    (fake_home / "Applications").mkdir(parents=True)
    (fake_home / "Library" / "Caches").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))

    with TestClient(app) as client:
        assert client.get("/api/v1/maintenance/uninstall/orphans").status_code == 401
        client.headers["Authorization"] = "Bearer secret-tok"
        res = client.get("/api/v1/maintenance/uninstall/orphans")
        assert res.status_code == 200
        body = res.json()
        assert body["sandbox_profile"] == "orphan-meta-worker.sbpl"
        assert body["inactivity_days_threshold"] == 30
        assert isinstance(body["orphans"], list)
