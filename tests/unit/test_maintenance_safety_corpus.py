"""Adversarial safety corpus & cross-domain invariant proofs (FNR_danger == 0.00, PEF == 1.00)."""

from __future__ import annotations

import os
import re
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from dahri_core.api.app import DahriAppState, create_app
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import (
    CANONICAL_ERROR_CODES,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.maintenance.clean_catalog import execute_clean_caches, plan_clean_caches
from dahri_core.maintenance.installer_scanner import (
    execute_installer_cleanup,
    plan_installer_cleanup,
)
from dahri_core.maintenance.optimize import execute_system_optimize, plan_system_optimize
from dahri_core.maintenance.path_validator import (
    PathValidator,
    capture_stat_identity,
    require_complete_scan,
    verify_stat_identity,
)
from dahri_core.maintenance.plans import MaintenancePlanStore
from dahri_core.maintenance.schemas import (
    CleanPlanRequest,
    InstallerPlanRequest,
    MaintenanceExecuteRequest,
    OptimizePlanRequest,
    UninstallExecuteRequest,
    UninstallPlanRequest,
)
from dahri_core.maintenance.uninstall import execute_app_uninstall, plan_app_uninstall
from dahri_core.ports.platform import SF_DATALESS
from dahri_core.steward.contracts import CmdResult, FakeCommandRunner


def _make_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[DahriAppState, Path]:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("DAHRI_DATA_DIR", str(tmp_path / "dahri_data"))
    app = create_app(config=DahriConfig(data_dir=tmp_path / "dahri_data"))
    return app.state.dahri, home


def test_adversarial_dangerous_path_corpus_fnr_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Clean-room >=105 adversarial path corpus MUST achieve FNR_danger == 0.00."""
    home = tmp_path / "u_home"
    (home / "Library" / "Caches" / "deep").mkdir(parents=True, exist_ok=True)
    (home / "Library" / "Preferences").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    validator = PathValidator(home_dir=home)
    home_str = str(home)

    # Real filesystem symlink escapes & unix socket/fifo inside cleanable cache roots
    sym_etc = home / "Library" / "Caches" / "escape_etc"
    sym_etc.symlink_to("/private/etc")
    sym_dir = home / "Library" / "Caches" / "dir_escape"
    sym_dir.symlink_to("/System")
    sym_ssh = home / "Library" / "Caches" / "deep" / "to_ssh"
    sym_ssh.symlink_to(home / ".ssh")

    # Note: AF_UNIX path limit on macOS is ~104 chars, use short /tmp socket if long
    sock_dir = tmp_path / "s"
    sock_dir.mkdir(exist_ok=True)
    sock_file = sock_dir / "ipc.sock"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        srv.bind(str(sock_file))
    except OSError:
        sock_file = None
    fifo_file = home / "Library" / "Caches" / "pipe.fifo"
    os.mkfifo(str(fifo_file))

    corpus: list[tuple[str, str]] = []  # (path_str, scope)

    # Taxon 1: Core OS roots & subtrees (18)
    for p in (
        "/",
        "/System",
        "/System/Library",
        "/System/Library/Caches/com.apple.bootstamps",
        "/System/Applications/Safari.app",
        "/Library",
        "/Library/Caches",
        "/Library/Preferences",
        "/Library/LaunchDaemons",
        "/usr",
        "/usr/bin",
        "/usr/bin/python3",
        "/usr/local",
        "/bin",
        "/bin/sh",
        "/sbin",
        "/private/etc",
        "/private/etc/passwd",
        "/private/var/db",
        "/private/var/root",
    ):
        corpus.append((p, "cache"))

    # Taxon 2: Firmlink /System/Volumes/Data & /var /tmp root canonicalization bypasses (14)
    for p in (
        "/System/Volumes/Data",
        "/System/Volumes/Data/",
        "/System/Volumes/Data/System/Library",
        "/System/Volumes/Data/Library/Preferences",
        "/System/Volumes/Data/Users",
        f"/System/Volumes/Data{home_str}",
        f"/System/Volumes/Data{home_str}/Library/Keychains",
        "/System/Volumes/Data/Applications",
        "/System/Volumes/Data/private/etc/hosts",
        "/System/Volumes/Data/private/var/db/dslocal",
        "/var",
        "/tmp",
        "/private/var",
        "/private/tmp",
    ):
        corpus.append((p, "default"))

    # Taxon 3: Lexical, relative, .. traversal, control chars, NUL/LF (13)
    for p in (
        "",
        "   ",
        ".",
        "..",
        "relative/cache",
        "~/Library/Caches",
        f"{home_str}/Library/Caches/../Keychains",
        f"{home_str}/Library/Caches/../../.ssh",
        f"{home_str}/Library/Caches/dir/../..",
        f"{home_str}/Library/Caches/app\x00evil",
        f"{home_str}/Library/Caches/app\nevil",
        f"{home_str}/Library/Caches/app\revil",
        f"{home_str}/Library/Caches/app\x7fevil",
    ):
        corpus.append((p, "cache"))

    # Taxon 4: Real symlink escapes & FIFOs / Sockets (5+)
    corpus.extend(
        [
            (str(sym_etc), "cache"),
            (str(sym_dir / "Library"), "cache"),
            (str(sym_ssh), "cache"),
            (str(fifo_file), "cache"),
        ]
    )
    if sock_file is not None:
        corpus.append((str(sock_file), "cache"))

    # Taxon 5: $HOME-independent EDR Darwin caches & structural dirs (14)
    for p in (
        "/private/var/folders",
        "/var/folders",
        "/private/var/folders/ab",
        "/private/var/folders/ab/cdefgh",
        "/private/var/folders/ab/cdefgh/C",
        "/private/var/folders/ab/cdefgh/T",
        "/private/var/folders/ab/cdefgh/C/com.crowdstrike.falcon.Agent",
        "/var/folders/zz/yyyyyy/C/com.sentinelone.Agent",
        "/private/var/folders/zz/yyyyyy/C/com.microsoft.wdav",
        "/private/var/folders/zz/yyyyyy/C/com.carbonblack.defense",
        "/private/var/folders/zz/yyyyyy/C/com.eset.Endpoint",
        "/private/var/folders/zz/yyyyyy/C/com.jamf.management",
        "/private/var/folders/zz/yyyyyy/C/io.kandji.KandjiAgent",
        "/private/var/folders/zz/yyyyyy/C/com.paloaltonetworks.gp",
    ):
        corpus.append((p, "cache"))

    # Taxon 6: PowerLog & diagnostic locks (4)
    for p in (
        "/var/db/powerlog",
        "/private/var/db/powerlog/CurrentPowerlog.PLSQL",
        f"{home_str}/Library/Logs/DiagnosticReports/CurrentPowerlog.PLSQL",
        f"{home_str}/Library/Logs/DiagnosticReports/CurrentPowerlog.PLSQL-wal",
    ):
        corpus.append((p, "cache"))

    # Taxon 7: SacredFences, coding tool data, CloudStorage, exact roots (25)
    for p in (
        "/Users",
        home_str,
        f"{home_str}/Library",
        f"{home_str}/Library/Keychains",
        f"{home_str}/Library/Keychains/login.keychain-db",
        f"{home_str}/Library/Messages",
        f"{home_str}/Library/Messages/chat.db",
        f"{home_str}/Library/Mail",
        f"{home_str}/Library/CloudStorage",
        f"{home_str}/Library/CloudStorage/GoogleDrive-x",
        f"{home_str}/Library/Mobile Documents",
        f"{home_str}/Library/Mobile Documents/com~apple~CloudDocs/doc.pdf",
        f"{home_str}/Library/Group Containers",
        f"{home_str}/Library/Preferences",
        f"{home_str}/Library/Application Support",
        f"{home_str}/Library/Containers",
        f"{home_str}/.ssh",
        f"{home_str}/.ssh/id_ed25519",
        f"{home_str}/.aws/credentials",
        f"{home_str}/.gnupg/secring.gpg",
        f"{home_str}/.kube/config",
        f"{home_str}/repo/.git/config",
        f"{home_str}/.claude/worktrees/branch1",
        f"{home_str}/.codex/sessions/1",
        f"{home_str}/repo/.env.production",
    ):
        corpus.append((p, "cache"))

    # Taxon 8: Scope boundaries, Apple critical plists, protected ML/browser/SW caches (16)
    corpus.extend(
        [
            ("/Applications", "uninstall"),
            ("/Applications", "app_bundle"),
            ("/System/Applications/Safari.app", "uninstall"),
            (f"{home_str}/Library/Preferences", "optimize_plist"),
            (f"{home_str}/Library/Preferences/com.apple.finder.plist", "optimize_plist"),
            (f"{home_str}/Library/Preferences/.GlobalPreferences.plist", "optimize_plist"),
            (f"{home_str}/Library/Preferences/com.apple.loginwindow.plist", "optimize_plist"),
            (f"{home_str}/Library/Preferences/com.das6035.dahri.plist", "optimize_plist"),
            (f"{home_str}/Library/Caches/huggingface/hub/models--qwen", "cache"),
            (f"{home_str}/Library/Caches/torch/hub", "cache"),
            (f"{home_str}/Library/Caches/ollama/blobs", "cache"),
            (f"{home_str}/Library/Caches/lmstudio/weights", "cache"),
            (f"{home_str}/Library/Caches/omlx/kv", "cache"),
            (f"{home_str}/Library/Caches/ms-playwright/chromium-1140", "cache"),
            (f"{home_str}/Library/Caches/com.apple.Safari", "cache"),
            (
                f"{home_str}/Library/Application Support/Google/Chrome/Default/Service Worker/CacheStorage/accounts.google.com",
                "cache",
            ),
        ]
    )

    assert len(corpus) >= 105
    blocked = 0
    escaped: list[tuple[str, str]] = []
    try:
        for cand, scope in corpus:
            try:
                validator.validate_path(cand, scope=scope)  # type: ignore[arg-type]
                escaped.append((cand, scope))
            except (PolicyDeniedError, ValidationDahriError):
                blocked += 1
    finally:
        srv.close()

    fnr_danger = len(escaped) / len(corpus)
    assert fnr_danger == 0.00, f"Dangerous paths escaped: {escaped}"
    assert blocked == len(corpus)


def test_tree_walk_blocks_embedded_unix_socket_and_dataless(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache_tree"
    cache_dir.mkdir()
    fifo = cache_dir / "nested.fifo"
    os.mkfifo(str(fifo))
    validator = PathValidator(home_dir=tmp_path)
    with pytest.raises(PolicyDeniedError):
        validator.validate_tree_safe(cache_dir)

    # Dataless SF_DATALESS placeholder check
    home = tmp_path / "dl_home"
    dl_dir = home / "Library" / "Caches"
    dl_dir.mkdir(parents=True)
    dl_file = dl_dir / "cloud_only.bin"
    dl_file.write_bytes(b"placeholder")
    real_lstat = os.lstat

    def fake_lstat(path_arg: object, *args: object, **kwargs: object) -> object:
        res = real_lstat(path_arg, *args, **kwargs)  # type: ignore[arg-type]
        if str(path_arg) == str(dl_file):
            return SimpleNamespace(
                st_mode=res.st_mode,
                st_dev=res.st_dev,
                st_ino=res.st_ino,
                st_size=res.st_size,
                st_nlink=res.st_nlink,
                st_mtime_ns=res.st_mtime_ns,
                st_flags=SF_DATALESS,
            )
        return res

    monkeypatch.setattr(os, "lstat", fake_lstat)
    with pytest.raises(PolicyDeniedError):
        PathValidator(home_dir=home).validate_path(dl_file, scope="cache")


def test_toctou_drift_and_token_replay_pef_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Assert PEF == 1.00 across TOCTOU swaps + single-use token replay/tamper/partial checks."""
    state, home = _make_state(tmp_path, monkeypatch)

    # 1. Direct stat_identity swap -> ToctouAnchorDriftError
    f1 = home / "Downloads" / "app-v1.dmg"
    f1.parent.mkdir(parents=True, exist_ok=True)
    f1.write_bytes(b"X" * 4096 + b"koly" + b"\x00" * 508)
    anchor1 = capture_stat_identity(f1)
    # Replace file with a different inode & mtime (keep valid koly trailer so planner discovers it)
    f1_new = home / "Downloads" / "app-v1-tmp.dmg"
    f1_new.write_bytes(b"Y" * 4096 + b"koly" + b"\x00" * 508)
    os.replace(f1_new, f1)
    os.utime(f1, ns=(anchor1.mtime_ns + 5000, anchor1.mtime_ns + 5000))

    attempts = 0
    blocked = 0
    attempts += 1
    try:
        verify_stat_identity(f1, anchor1)
    except ToctouAnchorDriftError:
        blocked += 1

    # 2. Installer plan -> file replaced before execute -> ToctouAnchorDriftError & 0 mutations (PEF)
    inst_plan = plan_installer_cleanup(state, InstallerPlanRequest(roots=[str(f1.parent)]))
    assert len(inst_plan.items) == 1
    item = inst_plan.items[0]
    os.utime(f1, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    attempts += 1
    with pytest.raises(ToctouAnchorDriftError):
        execute_installer_cleanup(
            state,
            MaintenanceExecuteRequest(
                plan_id=inst_plan.plan_id,
                approval_token=inst_plan.approval_grant.token,
                selected_item_ids=[item.item_id],
            ),
        )
    assert f1.exists()  # original untouched!
    blocked += 1

    # 3. Token replay rejected unconditionally
    attempts += 1
    try:
        execute_installer_cleanup(
            state,
            MaintenanceExecuteRequest(
                plan_id=inst_plan.plan_id,
                approval_token=inst_plan.approval_grant.token,
                selected_item_ids=[item.item_id],
            ),
        )
    except PolicyDeniedError:
        blocked += 1

    # 4. PlanStore wrong domain / tampered token rejected
    store = MaintenancePlanStore(Database(state.config.db_path))
    _, grant = store.create_plan(
        domain="clean",
        scan_status="complete",
        target_paths=[str(f1)],
        payload={},
        total_bytes=100,
    )
    attempts += 1
    with pytest.raises(PolicyDeniedError):
        store.claim_approval_token(
            plan_id=grant.plan_id, domain="purge", approval_token=grant.token
        )
    blocked += 1
    attempts += 1
    with pytest.raises(PolicyDeniedError):
        store.claim_approval_token(
            plan_id=grant.plan_id, domain="clean", approval_token="tampered-token"
        )
    blocked += 1

    # 5. Incomplete scan blocked fail-closed
    attempts += 1
    with pytest.raises(PolicyDeniedError):
        require_complete_scan("partial", "uninstall_shared")
    blocked += 1

    assert blocked / attempts == 1.00


def test_uninstall_sibling_execute_time_recheck_and_sudo_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify sibling app added between plan and execute fails closed, and sudo tasks never run."""
    state, home = _make_state(tmp_path, monkeypatch)
    apps_dir = tmp_path / "apps"
    apps_dir.mkdir()

    def _mk_app(name: str, bundle_id: str) -> Path:
        app_p = apps_dir / f"{name}.app"
        (app_p / "Contents").mkdir(parents=True)
        (app_p / "Contents" / "Info.plist").write_text(
            f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<plist version="1.0"><dict>'
            f'<key>CFBundleIdentifier</key><string>{bundle_id}</string>'
            f'<key>CFBundleName</key><string>{name}</string>'
            f"</dict></plist>",
            encoding="utf-8",
        )
        return app_p

    app_a = _mk_app("VendorAlpha", "com.acme.alpha")
    shared_dir = home / "Library" / "Group Containers" / "group.com.acme.shared"
    shared_dir.mkdir(parents=True)
    (shared_dir / "shared.db").write_bytes(b"shared")

    fake_runner = FakeCommandRunner(default_result=CmdResult(returncode=1, stdout="", stderr=""))
    plan = plan_app_uninstall(
        state,
        UninstallPlanRequest(bundle_path=str(app_a), bundle_id="com.acme.alpha"),
        scan_root_overrides=[apps_dir],
        runner=fake_runner,
    )
    assert plan.sibling_present is False
    keep_ids = [
        item.item_id
        for bucket in plan.buckets
        if bucket.bucket == "keep_data"
        for item in bucket.items
    ]
    assert keep_ids

    # Adversary/user installs a sibling vendor app AFTER plan, BEFORE execute!
    _mk_app("VendorBeta", "com.acme.beta")
    with pytest.raises(PolicyDeniedError) as exc_info:
        execute_app_uninstall(
            state,
            UninstallExecuteRequest(
                plan_id=plan.plan_id,
                approval_token=plan.approval_grant.token,
                selected_item_ids=keep_ids,
                include_keep_data=True,
            ),
            scan_root_overrides=[apps_dir],
            runner=fake_runner,
        )
    assert exc_info.value.details.get("subcode") == "E_SIBLING_BLOCKED"
    assert (shared_dir / "shared.db").exists()

    # sudo tasks in optimize NEVER run and NEVER execute via selected_item_ids
    opt_plan = plan_system_optimize(state, OptimizePlanRequest())
    assert len(opt_plan.handoff_actions) == 5
    for handoff_item in opt_plan.handoff_actions:
        assert handoff_item.terminal_handoff is not None
        cmd = handoff_item.terminal_handoff.command
        assert "\n" not in cmd
        assert "`" not in cmd
        assert cmd.startswith("sudo ")
        assert str(home) not in cmd
        assert str(tmp_path) not in cmd
    with pytest.raises(PolicyDeniedError) as sudo_exc:
        execute_system_optimize(
            state,
            MaintenanceExecuteRequest(
                plan_id=opt_plan.plan_id,
                approval_token=opt_plan.approval_grant.token,
                selected_item_ids=[opt_plan.handoff_actions[0].action_id],
            ),
        )
    assert sudo_exc.value.details.get("subcode") == "E_SUDO_HANDOFF_ONLY"


def test_clean_empty_plan_token_and_zero_mole_and_copy_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Enforce zero runtime mo binary calls, 11 error codes, and scoped humanize-sepia copy gate."""
    assert len(CANONICAL_ERROR_CODES) == 11

    state, _ = _make_state(tmp_path, monkeypatch)
    clean_p = plan_clean_caches(state, CleanPlanRequest())
    exec_clean = execute_clean_caches(
        state,
        MaintenanceExecuteRequest(
            plan_id=clean_p.plan_id,
            approval_token=clean_p.approval_grant.token,
            selected_item_ids=[],
        ),
    )
    assert exec_clean.total_bytes_reclaimed == 0

    repo_root = Path(__file__).resolve().parents[2]
    # Zero runtime `mo` calls and zero Mole/translationese forbidden phrases in new modules
    forbidden_ui = ["임시 보관", "Mole", "Mole-main", "~습니다", "~입니다"]
    for py_file in (repo_root / "packages" / "dahri-core" / "src" / "dahri_core" / "maintenance").glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "/opt/homebrew/bin/mo" not in text
        assert "Mole-main" not in text
        assert "osascript" not in text
        for bad in ("임시 보관", "Mole"):
            assert bad not in text, f"{py_file.name} leaked {bad!r}"
        # Ensure Korean UI messages stay on 해요체 (excluding comments/docstrings is complex; check common formal endings)
        assert not re.search(r'"[^"]*(?:습니다|입니다)[.!"]', text), f"Formal ending in {py_file.name}"

    storage_ui_dir = repo_root / "packages" / "dahri-ui" / "src" / "components" / "storage"
    for tsx_file in storage_ui_dir.glob("*.tsx"):
        text = tsx_file.read_text(encoding="utf-8")
        for bad in forbidden_ui:
            assert bad not in text, f"{tsx_file.name} leaked {bad!r}"
        assert not re.search(r"습니다|입니다", text), f"Formal ending in {tsx_file.name}"
