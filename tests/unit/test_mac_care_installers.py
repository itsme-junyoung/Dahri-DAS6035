"""Installer decisions use temporary files and a simulated macOS command boundary."""

import json
import os
import plistlib
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.care import installer_macos as mac
from dahri_core.care import installers
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import PolicyDeniedError, ToctouAnchorDriftError
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.steward.contracts import CmdResult, FakeCommandRunner

EVENT = b"0083;65667eff;Safari;37ECA272-7798-462F-8DB1-CA8B77A31A76"
TEAM = "A1B2C3D4E5"


def make_app(root: Path, version="4"):
    app = root / "Example.app"
    info = app / "Contents" / "Info.plist"
    info.parent.mkdir(parents=True, exist_ok=True)
    info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "org.example.app", "CFBundleVersion": version,
                                     "CFBundleExecutable": "Example", "CFBundlePackageType": "APPL"}))
    binary = app / "Contents" / "MacOS" / "Example"
    binary.parent.mkdir(exist_ok=True)
    binary.write_bytes(b"fixture")
    binary.chmod(0o700)
    return app


def ok_plist(value):
    return CmdResult(0, plistlib.dumps(value).decode(), "")


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(mac, "APPLICATIONS", home / "Applications")
    monkeypatch.setattr(mac, "VOLUMES", home / "Volumes")
    downloads = home / "Downloads"
    downloads.mkdir()
    (home / ".Trash").mkdir()
    cfg = DahriConfig(data_dir=home / ".dahri", w3_diagnostic_roots=[downloads])
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    policy = PolicyBroker(platform=platform, config=cfg)
    state = SimpleNamespace(config=cfg, db=db, policy=policy, platform=platform)
    app = make_app(home / "Applications")
    dmg = downloads / "Example's — 새 파일 #1 (2).dmg"
    dmg.write_bytes(b"koly" + bytes(508))
    events = {dmg: EVENT, app: EVENT}
    monkeypatch.setattr(mac, "_quarantine", events.get)
    runner = FakeCommandRunner(default_result=CmdResult(1, "", ""))
    monkeypatch.setattr(mac, "_runner", runner)
    mounts = ("/usr/bin/hdiutil", "info", "-plist")
    runner.register(mounts, ok_plist({"images": []}))
    return SimpleNamespace(state=state, home=home, dmg=dmg, app=app, events=events,
                           runner=runner, mounts=mounts)


async def test_ask_only_moves_one_verified_file_and_checks_returned_path(fixture, monkeypatch):
    f = fixture
    proposal, = await installers.discover(f.state)
    assert not proposal.can_auto and f.dmg.name in proposal.reason
    assert f.dmg.name in " ".join(proposal.details)
    assert str(f.home) not in proposal.model_dump_json()
    with pytest.raises(PolicyDeniedError):
        await installers.execute(f.state, proposal, rule_id="auto")
    assert f.dmg.exists()
    dest = f.home / ".Trash" / "Example 2.dmg"

    def move(path, *, expected):
        assert path == f.dmg and path.lstat() == expected
        return path.rename(dest)

    monkeypatch.setattr(f.state.platform, "trash_installer", move)
    f.dmg.with_name("A different installer.pkg").write_bytes(b"xar!sample")
    result = await installers.execute(f.state, proposal)
    assert result.batch_id is None and "휴지통" in result.message
    assert all(call[0] == f.mounts for call in f.runner.calls)
    assert dest.is_file() and f.app.is_dir() and not f.dmg.exists()


@pytest.mark.parametrize("change", ["missing", "different", "malformed", "unreadable", "mounted",
                                    "replaced", "symlink", "app", "incomplete", "scope"])
async def test_event_file_installation_and_mount_state_must_still_match(fixture, change):
    f = fixture
    proposal, = await installers.discover(f.state)
    if change == "missing":
        f.events.clear()
    elif change == "different":
        f.events[f.app] = EVENT[:-1] + b"0"
    elif change == "malformed":
        f.events[f.app] = f.events[f.dmg] = b"0083;123;Safari;not-a-uuid"
    elif change == "unreadable":
        f.runner.register(f.mounts, ok_plist({"images": [{}]}))
    elif change == "mounted":
        f.runner.register(f.mounts, ok_plist({"images": [{"image-path": str(f.dmg)}]}))
    elif change == "replaced":
        f.dmg.rename(f.home / "old")
        f.dmg.write_bytes((f.home / "old").read_bytes())
    elif change == "symlink":
        f.dmg.rename(f.home / "old")
        f.dmg.symlink_to(f.home / "old")
    elif change == "app":
        f.app.rename(f.home / "old.app")
    elif change == "incomplete":
        (f.app / "Contents" / "MacOS" / "Example").rename(f.home / "old")
    else:
        f.state.config = f.state.config.model_copy(update={"w3_diagnostic_roots": []})
    with pytest.raises(ToctouAnchorDriftError):
        await installers.execute(f.state, proposal)
    assert f.dmg.exists() and all(call[0] == f.mounts for call in f.runner.calls)


async def test_only_single_matching_app_on_already_mounted_image_can_be_remembered(fixture):
    f = fixture
    f.events.clear()
    mount = mac.VOLUMES / "Install"
    source = make_app(mount)
    for app in (source, f.app):
        f.runner.register(("/usr/bin/codesign", "-dv", "--verbose=4", str(app)),
                          CmdResult(0, "", f"TeamIdentifier={TEAM}\n"))
    mounted = {"image-path": str(f.dmg), "system-entities": [{"mount-point": str(mount)}]}
    f.runner.register(f.mounts, ok_plist({"images": [mounted]}))
    assert not await installers.discover(f.state)
    extra = mount / "Other.app"
    extra.mkdir()
    assert not await installers.discover(f.state, scan=True)
    extra.rename(f.home / "Other.app")
    with f.state.db.read_connection() as conn:
        assert not conn.execute("SELECT 1 FROM mac_care_images").fetchall()
    assert not await installers.discover(f.state, scan=True)
    f.runner.register(f.mounts, ok_plist({"images": []}))
    proposal, = await installers.discover(f.state)
    assert proposal.kind == "installer"
    make_app(f.app.parent, version="5")
    assert not await installers.discover(f.state)
    make_app(f.app.parent)
    f.runner.register(("/usr/bin/codesign", "-dv", "--verbose=4", str(f.app)),
                      CmdResult(0, "", "TeamIdentifier=BBBBBBBBBB\n"))
    assert not await installers.discover(f.state)
    f.runner.register(("/usr/bin/codesign", "-dv", "--verbose=4", str(f.app)),
                      CmdResult(0, "", f"TeamIdentifier={TEAM}\n"))
    assert await installers.discover(f.state)
    f.dmg.write_bytes(b"koly" + bytes(508))
    assert not await installers.discover(f.state)
    assert all(call[0] == f.mounts or call[0][0] == "/usr/bin/codesign" for call in f.runner.calls)


async def test_pkg_needs_matching_receipt_and_owned_installed_app(fixture):
    f = fixture
    pkg = f.dmg.with_suffix(".pkg")
    pkg.write_bytes(b"xar!sample")
    f.events.clear()
    package_info = ('<pkg-info identifier="org.example.pkg" version="2">'
                    '<bundle-version><bundle id="org.example.app" CFBundleVersion="4"/>'
                    '</bundle-version></pkg-info>')
    f.runner.register(("/usr/bin/tar", "-xOf", str(pkg), "PackageInfo"),
                      CmdResult(0, package_info, ""))
    receipt_command = ("/usr/sbin/pkgutil", "--pkg-info-plist", "org.example.pkg")
    receipt = {"pkgid": "org.example.pkg", "pkg-version": "2", "volume": "/",
               "install-location": str(f.app.parent)}
    f.runner.register(receipt_command, ok_plist(receipt))
    assert not await installers.discover(f.state)
    f.runner.register(("/usr/sbin/pkgutil", "--files", "org.example.pkg"),
                      CmdResult(0, "Example.app/Contents/Info.plist\n", ""))
    proposal, = await installers.discover(f.state)
    assert pkg.name in proposal.reason and pkg.name in " ".join(proposal.details)
    f.runner.register(receipt_command, ok_plist({**receipt, "pkg-version": "1"}))
    with pytest.raises(ToctouAnchorDriftError):
        await installers.execute(f.state, proposal)
    f.runner.register(receipt_command, ok_plist(receipt))
    make_app(f.app.parent, version="999")
    assert not await installers.discover(f.state)
    assert pkg.is_file()


async def test_remount_immediately_before_trash_is_rejected(fixture, monkeypatch):
    f = fixture
    proposal, = await installers.discover(f.state)
    st = f.dmg.lstat()
    replies = iter([{}, {(st.st_dev, st.st_ino): []}])
    monkeypatch.setattr(mac, "attached_images", lambda: next(replies))
    with pytest.raises(ToctouAnchorDriftError):
        await installers.execute(f.state, proposal)
    assert f.dmg.is_file() and all(call[0] == f.mounts for call in f.runner.calls)


async def test_moving_wrong_file_or_leaving_original_is_not_success(fixture, monkeypatch):
    f = fixture
    proposal, = await installers.discover(f.state)
    wrong = f.home / ".Trash" / "other.dmg"
    wrong.write_bytes(f.dmg.read_bytes())
    monkeypatch.setattr(f.state.platform, "trash_installer", lambda *args, **kwargs: wrong)
    with pytest.raises(ToctouAnchorDriftError):
        await installers.execute(f.state, proposal)


def test_installer_rpc_carries_the_exact_anchor_and_never_retries(fixture, monkeypatch):
    f = fixture
    adapter = MacOSPlatformAdapter(config=f.state.config, helper_bin="/usr/bin/true")
    before = f.dmg.lstat()

    def invoke(method, params, *, retry_on_crash):
        assert not retry_on_crash and method == "trash_installer"
        assert params == {"path": str(f.dmg), "device": before.st_dev, "inode": before.st_ino,
                          "size_bytes": before.st_size, "mtime_ns": before.st_mtime_ns,
                          "ctime_ns": before.st_ctime_ns}
        return {"trash_path": str(f.home / ".Trash" / f.dmg.name)}

    monkeypatch.setattr(adapter, "_call_mutator", invoke)
    assert adapter.trash_installer(f.dmg, expected=before).name == f.dmg.name


@pytest.mark.skipif(not os.getenv("DAHRI_HELPER_BIN"), reason="Requires compiled Swift helper")
def test_swift_installer_rpc_rejects_extract_mode_and_outside_downloads(tmp_path):
    # Only negative requests with an invalid path and a deliberately stale anchor.
    params = {"path": str(tmp_path / "outside.pkg"), "device": 1, "inode": 1,
              "size_bytes": 1, "mtime_ns": 1, "ctime_ns": 1}
    request = {"jsonrpc": "2.0", "id": 1, "method": "trash_installer", "params": params}
    for mode in ("extract", "mutator"):
        reply = subprocess.run(
            [os.environ["DAHRI_HELPER_BIN"], "--mode", mode],
            input=json.dumps(request) + "\n", capture_output=True, text=True,
            timeout=5, check=True,
        )
        assert json.loads(reply.stdout)["error"]["code"] == -32005
