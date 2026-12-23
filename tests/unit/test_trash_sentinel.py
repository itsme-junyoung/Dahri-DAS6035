"""Unit tests for ADR-0016 Q5-6 No-FDA Trash Sentinel & Finder Trash remnant cleanup."""

from __future__ import annotations

import asyncio
import contextlib
import os
import plistlib
import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from dahri_core.api.app import _is_dir_readable, _run_fsevents_watcher, create_app
from dahri_core.api.routes_steward import trash_access
from dahri_core.config import DahriConfig, load_config, update_steward_config
from dahri_core.db.connection import Database
from dahri_core.errors import SUBCODE_SIBLING_BLOCKED, PolicyDeniedError, ToctouAnchorDriftError
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.plans import MaintenancePlanStore
from dahri_core.maintenance.schemas import UninstallExecuteRequest, UninstallPlanRequest
from dahri_core.maintenance.uninstall import (
    TRASH_SENTINEL_MIN_BYTES,
    TrashSentinelTracker,
    execute_app_uninstall,
    plan_app_uninstall,
)
from dahri_core.observability.debug_log import DebugActivityLogger
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import FsWatchEvent, InsightActionRequest, StewardConfig
from dahri_core.steward.budget import StewardInsightEvaluator
from dahri_core.steward.contracts import CmdResult, FakeClock, FakeCommandRunner
from dahri_core.steward.personal import PersonalObservations
from dahri_core.steward.service import StewardService
from dahri_core.steward.store import SqliteStewardStore


class _TrashCapturingPlatform(InMemoryFakePlatformAdapter):
    """Fake PlatformAdapter tracking real `lstat` TOCTOU + Finder Trash sink calls."""

    def __init__(self, trash_dir: Path) -> None:
        super().__init__()
        self.trash_dir = trash_dir
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        self.trashed_records: list[tuple[Path, Path]] = []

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
            raise ToctouAnchorDriftError(f"TOCTOU drift on {path}")
        if path.is_dir() and not allow_directories:
            raise PolicyDeniedError("Directory trash disabled")
        if path.suffix.lower() == ".app" and not allow_bundles:
            raise PolicyDeniedError("Bundle trash disabled")
        dst = self.trash_dir / path.name
        if dst.exists():
            dst = self.trash_dir / f"{path.stem}-{int(st.st_ino)}{path.suffix}"
        shutil.move(str(path), str(dst))
        self.trashed_records.append((path, dst))
        return dst


def _make_bundle(
    apps_dir: Path,
    app_name: str,
    *,
    bundle_id: str = "com.acme.sample",
    version: str = "1.0.0",
    display_name: str | None = None,
) -> Path:
    app_path = apps_dir / app_name
    contents = app_path / "Contents"
    macos = contents / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    exe = macos / app_path.stem
    exe.write_bytes(b"#!/bin/sh\necho ok\n")
    exe.chmod(0o755)
    plist_data = {
        "CFBundleIdentifier": bundle_id,
        "CFBundleVersion": version,
        "CFBundleShortVersionString": version,
        "CFBundleExecutable": app_path.stem,
        "CFBundlePackageType": "APPL",
        "CFBundleDisplayName": display_name or app_path.stem,
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist_data))
    return app_path


def _setup_env(tmp_path: Path, *, lsappinfo_stdout: str = "") -> dict[str, object]:
    home = (tmp_path / "home").resolve()
    home.mkdir(parents=True, exist_ok=True)
    apps_dir = home / "Applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    trash_dir = home / ".Trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    data_dir = tmp_path / "dahri-data"
    cfg = DahriConfig(data_dir=data_dir)
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = _TrashCapturingPlatform(trash_dir)
    dbg = DebugActivityLogger(log_path=cfg.debug_log_path, level="DEBUG")
    store = SqliteStewardStore(db)
    clock = FakeClock(datetime(2026, 12, 15, 12, 0, tzinfo=UTC))

    def _runner_handler(argv, env, timeout_s, max_bytes):
        if argv == ("/usr/bin/lsappinfo", "list"):
            return CmdResult(0, lsappinfo_stdout, "")
        if argv == ("/bin/ps", "-ax", "-o", "comm="):
            return CmdResult(0, "/bin/zsh\n", "")
        if argv == ("/usr/sbin/pkgutil", "--pkgs"):
            return CmdResult(0, "com.apple.pkg.Core\n", "")
        return CmdResult(1, "", "")

    runner = FakeCommandRunner(handler=_runner_handler)
    tracker = TrashSentinelTracker(
        db=db,
        runner=runner,
        scan_root_overrides=[apps_dir],
        home_dir=home,
        debounce_s=0.05,
        team_id_fn=lambda _p: "TEAM123456",
    )
    personal = PersonalObservations(db, platform=platform, runner=runner, trash_sentinel=tracker)
    svc = StewardService(
        config=cfg,
        store=store,
        evaluator=StewardInsightEvaluator(),
        personal=personal,
        clock=clock,
        debug_logger=dbg,
    )
    tracker._log_fn = svc.log
    tracker._on_change = lambda: svc.observe_app_remnants()
    state = SimpleNamespace(
        config=cfg,
        db=db,
        platform=platform,
        maintenance_plans=MaintenancePlanStore(db),
        handle_guard=ActiveHandleGuard(),
        steward_service=svc,
        trash_sentinel=tracker,
    )
    return {
        "home": home,
        "apps_dir": apps_dir,
        "trash_dir": trash_dir,
        "cfg": cfg,
        "db": db,
        "platform": platform,
        "dbg": dbg,
        "store": store,
        "runner": runner,
        "tracker": tracker,
        "svc": svc,
        "state": state,
    }


def test_steward_config_trash_sentinel_defaults_and_toml_roundtrip(tmp_path: Path) -> None:
    cfg = StewardConfig()
    assert cfg.trash_sentinel_enabled is True
    assert cfg.trash_sentinel_watch_trash is False

    data_dir = tmp_path / "data"
    updated = update_steward_config(
        data_dir,
        steward=StewardConfig(trash_sentinel_enabled=False, trash_sentinel_watch_trash=True),
    )
    assert updated.steward.trash_sentinel_enabled is False
    assert updated.steward.trash_sentinel_watch_trash is True

    reloaded = load_config(data_dir)
    assert reloaded.steward.trash_sentinel_enabled is False
    assert reloaded.steward.trash_sentinel_watch_trash is True

    ev = FsWatchEvent(
        path="/Applications/Sample.app",
        kind="removed",
        event_id=42,
        timestamp_ns=123456,
        stream_tag="apps",
    )
    assert ev.stream_tag == "apps"
    assert ev.kind == "removed"


@pytest.mark.asyncio
async def test_trash_sentinel_suppresses_sparkle_upgrade_and_running_ns_app(tmp_path: Path) -> None:
    env = _setup_env(tmp_path)
    home: Path = env["home"]  # type: ignore[assignment]
    apps_dir: Path = env["apps_dir"]  # type: ignore[assignment]
    tracker: TrashSentinelTracker = env["tracker"]  # type: ignore[assignment]
    svc: StewardService = env["svc"]  # type: ignore[assignment]
    dbg: DebugActivityLogger = env["dbg"]  # type: ignore[assignment]

    app_path = _make_bundle(apps_dir, "SparkleApp.app", bundle_id="com.acme.sparkle", version="1.0.0")
    cache_dir = home / "Library" / "Caches" / "com.acme.sparkle"
    cache_dir.mkdir(parents=True)
    (cache_dir / "big.bin").write_bytes(b"x" * (TRASH_SENTINEL_MIN_BYTES + 1024))

    baseline = tracker.refresh_baseline()
    assert str(app_path) in baseline
    assert baseline[str(app_path)].team_id == "TEAM123456"

    # Simulate Sparkle atomic upgrade: old app removed, then new version reappears before debounce fires
    shutil.rmtree(app_path)
    tracker.enqueue_event(
        FsWatchEvent(
            path=str(app_path),
            kind="renamed",
            event_id=1,
            timestamp_ns=100,
            stream_tag="apps",
        )
    )
    await asyncio.sleep(0.01)
    _make_bundle(apps_dir, "SparkleApp.app", bundle_id="com.acme.sparkle", version="1.1.0")
    tracker.enqueue_event(
        FsWatchEvent(
            path=str(app_path),
            kind="created",
            event_id=2,
            timestamp_ns=200,
            stream_tag="apps",
        )
    )
    await asyncio.sleep(0.08)

    assert svc.list_insights(bucket="active") == []

    # Simulate another copy / running NSRunningApplication (`lsappinfo`) suppression
    app2 = _make_bundle(apps_dir, "ActiveApp.app", bundle_id="com.acme.running", version="1.0.0")
    cache2 = home / "Library" / "Caches" / "com.acme.running"
    cache2.mkdir(parents=True)
    (cache2 / "blob.bin").write_bytes(b"y" * (TRASH_SENTINEL_MIN_BYTES + 1024))
    tracker.refresh_baseline()

    env_running = _setup_env(
        tmp_path / "run_case",
        lsappinfo_stdout=' 1) "ActiveApp" bundleID="com.acme.running"\n',
    )
    r_home: Path = env_running["home"]  # type: ignore[assignment]
    r_apps: Path = env_running["apps_dir"]  # type: ignore[assignment]
    r_tracker: TrashSentinelTracker = env_running["tracker"]  # type: ignore[assignment]
    r_svc: StewardService = env_running["svc"]  # type: ignore[assignment]
    r_dbg: DebugActivityLogger = env_running["dbg"]  # type: ignore[assignment]
    r_app = _make_bundle(r_apps, "ActiveApp.app", bundle_id="com.acme.running", version="1.0.0")
    r_cache = r_home / "Library" / "Caches" / "com.acme.running"
    r_cache.mkdir(parents=True)
    (r_cache / "blob.bin").write_bytes(b"y" * (TRASH_SENTINEL_MIN_BYTES + 1024))
    r_tracker.refresh_baseline()
    shutil.rmtree(r_app)
    res = await r_tracker.handle_fs_event(
        FsWatchEvent(path=str(r_app), kind="removed", event_id=3, timestamp_ns=300, stream_tag="apps")
    )
    assert res is None
    assert r_svc.list_insights(bucket="active") == []

    entries, _ = r_dbg.tail(subsystem="steward")
    suppressed = [e for e in entries if e.event == "trash_sentinel_suppressed"]
    assert suppressed
    assert suppressed[-1].fields["decision"] == "ignored"
    assert suppressed[-1].fields["reason_code"] == "app_running"
    assert "subject_hash" in suppressed[-1].fields
    assert str(r_app) not in suppressed[-1].message
    del app2, dbg


@pytest.mark.asyncio
async def test_trash_sentinel_threshold_dangling_launch_agent_and_put_back_invalidation(
    tmp_path: Path,
) -> None:
    env = _setup_env(tmp_path)
    home: Path = env["home"]  # type: ignore[assignment]
    apps_dir: Path = env["apps_dir"]  # type: ignore[assignment]
    tracker: TrashSentinelTracker = env["tracker"]  # type: ignore[assignment]
    svc: StewardService = env["svc"]  # type: ignore[assignment]

    # Case A: < 10 MiB and no dangling LaunchAgent -> suppressed
    small_app = _make_bundle(apps_dir, "TinyApp.app", bundle_id="com.acme.tiny", version="1.0.0")
    tiny_cache = home / "Library" / "Caches" / "com.acme.tiny"
    tiny_cache.mkdir(parents=True)
    (tiny_cache / "tiny.bin").write_bytes(b"a" * 1024)
    tracker.refresh_baseline()
    shutil.rmtree(small_app)
    assert (
        await tracker.handle_fs_event(
            FsWatchEvent(
                path=str(small_app),
                kind="removed",
                event_id=10,
                timestamp_ns=10,
                stream_tag="apps",
            )
        )
        is None
    )

    # Case B: < 10 MiB WITH dangling LaunchAgent -> surfaced!
    agent_app = _make_bundle(apps_dir, "AgentApp.app", bundle_id="com.acme.agent", version="1.0.0")
    la_dir = home / "Library" / "LaunchAgents"
    la_dir.mkdir(parents=True, exist_ok=True)
    la_plist = la_dir / "com.acme.agent.helper.plist"
    la_plist.write_bytes(
        plistlib.dumps(
            {
                "Label": "com.acme.agent.helper",
                "ProgramArguments": [str(agent_app / "Contents" / "MacOS" / "AgentApp")],
            }
        )
    )
    tracker.refresh_baseline()
    shutil.rmtree(agent_app)
    proposal = await tracker.handle_fs_event(
        FsWatchEvent(
            path=str(agent_app),
            kind="removed",
            event_id=11,
            timestamp_ns=11,
            stream_tag="apps",
        )
    )
    assert proposal is not None
    assert proposal.has_dangling_launch_agent is True

    active = svc.list_insights(bucket="active")
    assert len(active) == 1
    ins = active[0]
    assert ins.kind == "personal_suggestion"
    assert ins.payload.personal_topic == "app_remnants"
    assert ins.payload.has_dangling_launch_agent is True
    assert "삭제 후 남은 파일" in ins.title_ko

    # Case C: Put Back / reinstall -> auto-invalidates to status="dismissed" (reinstalled_or_restored)
    _make_bundle(apps_dir, "AgentApp.app", bundle_id="com.acme.agent", version="1.0.0")
    await tracker.handle_fs_event(
        FsWatchEvent(
            path=str(agent_app),
            kind="created",
            event_id=12,
            timestamp_ns=12,
            stream_tag="apps",
        )
    )
    assert svc.list_insights(bucket="active") == []
    stored = svc.store.get_insight(ins.id)
    assert stored is not None
    assert stored.status == "dismissed"
    assert stored.payload.dismiss_reason == "reinstalled_or_restored"

    # Because it was Put Back (not user-dismissed), deleting it again later CAN re-propose
    shutil.rmtree(agent_app)
    re_proposal = await tracker.handle_fs_event(
        FsWatchEvent(
            path=str(agent_app),
            kind="removed",
            event_id=13,
            timestamp_ns=13,
            stream_tag="apps",
        )
    )
    assert re_proposal is not None
    assert len(svc.list_insights(bucket="active")) == 1


@pytest.mark.asyncio
async def test_trash_sentinel_sibling_protection_dismissed_version_and_finder_trash_sink(
    tmp_path: Path,
) -> None:
    env = _setup_env(tmp_path)
    home: Path = env["home"]  # type: ignore[assignment]
    apps_dir: Path = env["apps_dir"]  # type: ignore[assignment]
    tracker: TrashSentinelTracker = env["tracker"]  # type: ignore[assignment]
    svc: StewardService = env["svc"]  # type: ignore[assignment]
    platform: _TrashCapturingPlatform = env["platform"]  # type: ignore[assignment]
    runner: FakeCommandRunner = env["runner"]  # type: ignore[assignment]
    state = env["state"]

    # Install two sibling apps sharing vendor `com.acme`
    ps_app = _make_bundle(apps_dir, "AcmePhoto.app", bundle_id="com.acme.photo", version="1.0.0")
    _make_bundle(apps_dir, "AcmeDraw.app", bundle_id="com.acme.draw", version="1.0.0")

    lib = home / "Library"
    own_cache = lib / "Caches" / "com.acme.photo"
    own_cache.mkdir(parents=True)
    own_blob = own_cache / "cache.bin"
    own_blob.write_bytes(b"z" * (TRASH_SENTINEL_MIN_BYTES + 2048))

    shared_support = lib / "Application Support" / "Acme"
    shared_support.mkdir(parents=True)
    (shared_support / "shared_license.dat").write_bytes(b"shared")

    grp_dir = lib / "Group Containers" / "TEAM123.com.acme.shared"
    grp_dir.mkdir(parents=True)
    (grp_dir / "prefs.db").write_bytes(b"db")

    tracker.refresh_baseline()

    # Remove AcmePhoto.app
    shutil.rmtree(ps_app)
    proposal = await tracker.handle_fs_event(
        FsWatchEvent(
            path=str(ps_app),
            kind="renamed",
            event_id=20,
            timestamp_ns=20,
            stream_tag="apps",
        )
    )
    assert proposal is not None
    assert proposal.sibling_present is True

    [ins] = svc.list_insights(bucket="active")
    assert ins.measurement_status == "partial"
    assert ins.payload.sibling_held_back is True

    # Plan remnant cleanup via uninstall.py -> shared vendor data stays in keep_data, cache in with_data
    plan = plan_app_uninstall(
        state,  # type: ignore[arg-type]
        UninstallPlanRequest(
            bundle_path=str(ps_app),
            bundle_id="com.acme.photo",
            app_name="AcmePhoto",
            insight_id=ins.id,
            remnant_only=True,
        ),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    assert plan.sibling_present is True
    by_bucket = {b.bucket: b for b in plan.buckets}
    assert by_bucket["own"].items == []
    assert any(i.path == str(own_cache) for i in by_bucket["with_data"].items)
    assert any(i.path == str(shared_support) for i in by_bucket["keep_data"].items)
    assert any(i.path == str(grp_dir) for i in by_bucket["keep_data"].items)

    # Attempting to include keep_data while sibling exists fails closed with SUBCODE_SIBLING_BLOCKED
    keep_id = by_bucket["keep_data"].items[0].item_id
    with pytest.raises(PolicyDeniedError) as exc_info:
        execute_app_uninstall(
            state,  # type: ignore[arg-type]
            UninstallExecuteRequest(
                plan_id=plan.plan_id,
                approval_token=plan.approval_grant.token,
                selected_item_ids=[keep_id],
                include_keep_data=True,
            ),
            scan_root_overrides=[apps_dir],
            home_dir=home,
            runner=runner,
        )
    assert exc_info.value.details["subcode"] == SUBCODE_SIBLING_BLOCKED

    # Re-plan and execute only `with_data` -> moves exclusively via PlatformAdapter.trash_path (Finder 휴지통)
    fresh_plan = plan_app_uninstall(
        state,  # type: ignore[arg-type]
        UninstallPlanRequest(
            bundle_path=str(ps_app),
            bundle_id="com.acme.photo",
            app_name="AcmePhoto",
            insight_id=ins.id,
            remnant_only=True,
        ),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    with_data_ids = [i.item_id for b in fresh_plan.buckets if b.bucket == "with_data" for i in b.items]
    exec_res = execute_app_uninstall(
        state,  # type: ignore[arg-type]
        UninstallExecuteRequest(
            plan_id=fresh_plan.plan_id,
            approval_token=fresh_plan.approval_grant.token,
            selected_item_ids=with_data_ids,
            include_keep_data=False,
        ),
        scan_root_overrides=[apps_dir],
        home_dir=home,
        runner=runner,
    )
    assert exec_res.undoable is False
    assert "Finder 휴지통" in exec_res.restore_guidance_ko
    assert not own_cache.exists()
    assert shared_support.exists()
    assert grp_dir.exists()
    assert any(src == own_cache for src, _ in platform.trashed_records)
    assert svc.store.get_insight(ins.id).status == "acted"  # type: ignore[union-attr]

    # Dismissed (bundle_id, version) suppression: v1.0.0 dismissed -> suppressed; v2.0.0 -> surfaced
    v1_app = _make_bundle(apps_dir, "SoloApp.app", bundle_id="com.acme.solo", version="1.0.0")
    solo_cache = lib / "Caches" / "com.acme.solo"
    solo_cache.mkdir(parents=True)
    (solo_cache / "c.bin").write_bytes(b"q" * (TRASH_SENTINEL_MIN_BYTES + 1024))
    tracker.refresh_baseline()
    shutil.rmtree(v1_app)
    assert (
        await tracker.handle_fs_event(
            FsWatchEvent(path=str(v1_app), kind="removed", event_id=21, timestamp_ns=21, stream_tag="apps")
        )
        is not None
    )
    [solo_ins] = svc.list_insights(bucket="active")
    svc.apply_insight_action(solo_ins.id, InsightActionRequest(action="dismiss"))

    # Reinstall and delete same v1.0.0 -> suppressed
    _make_bundle(apps_dir, "SoloApp.app", bundle_id="com.acme.solo", version="1.0.0")
    tracker.refresh_baseline()
    shutil.rmtree(v1_app)
    assert (
        await tracker.handle_fs_event(
            FsWatchEvent(path=str(v1_app), kind="removed", event_id=22, timestamp_ns=22, stream_tag="apps")
        )
        is None
    )

    # Upgrade to v2.0.0 and delete -> surfaced
    _make_bundle(apps_dir, "SoloApp.app", bundle_id="com.acme.solo", version="2.0.0")
    tracker.refresh_baseline()
    shutil.rmtree(v1_app)
    v2_prop = await tracker.handle_fs_event(
        FsWatchEvent(path=str(v1_app), kind="removed", event_id=23, timestamp_ns=23, stream_tag="apps")
    )
    assert v2_prop is not None
    assert v2_prop.version == "2.0.0"


@pytest.mark.asyncio
async def test_fsevents_watcher_routes_apps_stream_and_skips_trash_without_fda(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = (tmp_path / "home").resolve()
    w1_dir = home / "Desktop"
    paused = home / "Paused"
    apps_dir = home / "Applications"
    trash_dir = home / ".Trash"
    for d in (w1_dir, paused, apps_dir, trash_dir):
        d.mkdir(parents=True, exist_ok=True)

    app_bundle = _make_bundle(apps_dir, "WatchedApp.app", bundle_id="com.acme.watched", version="1.0.0")
    cache_dir = home / "Library" / "Caches" / "com.acme.watched"
    cache_dir.mkdir(parents=True)
    (cache_dir / "big.bin").write_bytes(b"w" * (TRASH_SENTINEL_MIN_BYTES + 1024))

    monkeypatch.setenv("HOME", str(home))
    cfg = DahriConfig(
        data_dir=tmp_path / "data",
        w1_managed_roots=[paused, w1_dir],
        w1_screenshot_only_roots=[paused],
        steward=StewardConfig(trash_sentinel_enabled=True, trash_sentinel_watch_trash=True),
    )
    platform = InMemoryFakePlatformAdapter()
    recorded_watch_calls: list[tuple[list[Path], list[Path], list[Path]]] = []
    closed_watches: list[list[Path]] = []
    orig_watch_roots = platform.watch_roots

    async def _wrapped_watch_roots(roots, *, apps_roots=(), trash_roots=()):
        recorded_watch_calls.append((list(roots), list(apps_roots), list(trash_roots)))
        try:
            if trash_roots:
                # An idle native helper remains blocked in readline until quit.
                await asyncio.Event().wait()
            async for ev in orig_watch_roots(roots, apps_roots=apps_roots, trash_roots=trash_roots):
                yield ev
        finally:
            closed_watches.append(list(trash_roots))

    monkeypatch.setattr(platform, "watch_roots", _wrapped_watch_roots)
    # Simulate EPERM on ~/.Trash when FDA is missing
    granted = False

    def probe(path: Path) -> bool:
        assert path == trash_dir
        return granted

    monkeypatch.setattr("dahri_core.api.app._is_dir_readable", probe)
    monkeypatch.setattr("dahri_core.api.routes_steward._is_dir_readable", probe)

    app = create_app(config=cfg, platform=platform)
    state = app.state.dahri
    assert state.trash_sentinel is not None
    state.trash_sentinel._scan_root_overrides = (apps_dir,)
    state.trash_sentinel._home_dir = home
    state.trash_sentinel._debounce_s = 0.02
    state.trash_sentinel.refresh_baseline(resolve_team=False)

    shutil.rmtree(app_bundle)
    platform.push_watch_event(app_bundle, kind="renamed", stream_tag="apps")

    task = asyncio.create_task(
        _run_fsevents_watcher(
            state,
            debounce_s=0.02,
            app_watch_roots_override=[apps_dir],
            trash_watch_root_override=trash_dir,
        )
    )
    try:
        async with asyncio.timeout(5):
            while not state.steward_service.list_insights(bucket="active"):
                await asyncio.sleep(0.02)
        assert await trash_access(state) is False
        assert not state.watcher_reload_event.is_set()
        granted = True
        assert await trash_access(state) is True
        for _ in range(40):
            if recorded_watch_calls and recorded_watch_calls[-1][2] == [trash_dir]:
                break
            await asyncio.sleep(0.02)
        assert recorded_watch_calls[-1] == ([w1_dir], [apps_dir], [trash_dir])
        assert await trash_access(state) is True
        assert not state.watcher_reload_event.is_set()
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    # Quit & Reopen must finish both the old watch and the post-grant watch.
    assert closed_watches == [call[2] for call in recorded_watch_calls]
    # `~/.Trash` was NOT passed to watch_roots because EPERM/no-FDA check failed cleanly
    assert recorded_watch_calls
    assert recorded_watch_calls[0][0] == [w1_dir]
    assert recorded_watch_calls[0][1] == [apps_dir]
    assert recorded_watch_calls[0][2] == []
    # W1 coalescer must NOT receive apps events
    assert state.orchestrator.watch_coalescer.qsize() == 0
    # Trash Sentinel surfaced the insight via StewardService -> InsightEvaluatorPort
    active = state.steward_service.list_insights(bucket="active")
    assert len(active) == 1
    assert active[0].payload.personal_topic == "app_remnants"


def test_trash_probe_distinguishes_missing_folder_and_denied_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _is_dir_readable(tmp_path / "missing") is None
    assert _is_dir_readable(tmp_path) is True

    def deny(path: Path) -> None:
        raise PermissionError

    monkeypatch.setattr("os.scandir", deny)
    assert _is_dir_readable(tmp_path) is False
