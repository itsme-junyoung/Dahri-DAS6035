"""Unit tests for clean_catalog, purge_scanner, and installer_scanner (T2 / #160)."""

from __future__ import annotations

import json
import os
import plistlib
import re
import subprocess
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from project_cache_fixtures import age_cache

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig, DeadlineSpec
from dahri_core.db.connection import Database
from dahri_core.errors import (
    CANONICAL_ERROR_CODES,
    SUBCODE_TOKEN_INVALID,
    PolicyDeniedError,
    ToctouAnchorDriftError,
)
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.maintenance.clean_catalog import (
    CLEAN_CATALOG_SPECS,
    execute_clean_caches,
    plan_clean_caches,
)
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.installer_scanner import (
    execute_installer_cleanup,
    is_safe_installer_zip,
    plan_installer_cleanup,
)
from dahri_core.maintenance.plans import MaintenancePlanStore
from dahri_core.maintenance.protection import PROTECTED_SW_DOMAINS
from dahri_core.maintenance.purge_scanner import (
    execute_purge_artifacts,
    plan_purge_artifacts,
)
from dahri_core.maintenance.schemas import (
    CleanPlanRequest,
    InstallerPlanRequest,
    MaintenanceExecuteRequest,
    PurgePlanRequest,
)
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.platform import SF_DATALESS, InMemoryFakePlatformAdapter


class _GuardRunner:
    """Test double matching `ActiveHandleGuard` (`timeout_seconds` + `exit_code`)."""

    def __init__(self, *, lsof_exit: int = 1, lsof_stdout: str = "", ps_exit: int = 0, ps_stdout: str = "launchd\n") -> None:
        self.lsof_exit = lsof_exit
        self.lsof_stdout = lsof_stdout
        self.ps_exit = ps_exit
        self.ps_stdout = ps_stdout

    def run(
        self,
        argv: list[str],
        *,
        timeout_seconds: float = 5.0,
        max_output_bytes: int = 1024,
    ) -> SimpleNamespace:
        del timeout_seconds, max_output_bytes
        if argv and "lsof" in argv[0]:
            return SimpleNamespace(exit_code=self.lsof_exit, stdout=self.lsof_stdout, stderr="")
        return SimpleNamespace(exit_code=self.ps_exit, stdout=self.ps_stdout, stderr="")


def _make_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    runner: _GuardRunner | None = None,
    deadlines: list[DeadlineSpec] | None = None,
    w3_roots: list[Path] | None = None,
) -> SimpleNamespace:
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    cfg = DahriConfig.from_data_dir(home / ".dahri").model_copy(
        update={
            "deadlines": deadlines or [],
            "w3_diagnostic_roots": w3_roots or [],
        }
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)
    plans = MaintenancePlanStore(db)
    cmd_runner = runner or _GuardRunner()
    guard = ActiveHandleGuard(runner=cmd_runner, uid_provider=lambda: 501)  # type: ignore[arg-type]
    return SimpleNamespace(
        config=cfg,
        db=db,
        platform=platform,
        policy=policy,
        ledger=ledger,
        maintenance_plans=plans,
        handle_guard=guard,
        home=home,
    )


def _write_file(path: Path, data: bytes = b"payload-data-for-block-allocation") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _make_old(path: Path, *, days: int = 30) -> None:
    ts = time.time() - (days * 86_400)
    os.utime(path, (ts, ts))


def _git(repo: Path, *args: str, date_iso: str = "2024-01-01T00:00:00Z") -> None:
    subprocess.run(
        [
            "/usr/bin/git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            *args,
        ],
        check=True,
        capture_output=True,
        env={
            "PATH": "/usr/bin:/bin",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_COMMITTER_DATE": date_iso,
            "GIT_AUTHOR_DATE": date_iso,
        },
    )


# ---------------------------------------------------------------------------
# 1. Clean Catalog (35 targets, tiers, covered_by, SW/ML protection, handles, WAL)
# ---------------------------------------------------------------------------


def test_clean_catalog_has_35_targets_tiers_and_docker_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert len(CLEAN_CATALOG_SPECS) == 35
    assert len(CANONICAL_ERROR_CODES) == 11

    state = _make_state(tmp_path, monkeypatch)
    home = state.home

    # Seed representative user/dev/Xcode/Docker caches
    _write_file(home / "Library/Caches/pip/wheels/a.whl")
    _write_file(home / "Library/Caches/go-build/00/obj")
    _write_file(home / ".cargo/registry/cache/index/foo.crate")
    _write_file(home / ".bun/install/cache/pkg.tgz")
    _write_file(home / ".cache/uv/wheels-v4/x.whl")
    _write_file(home / ".npm/_cacache/index-v5/a")
    _write_file(home / "Library/pnpm/store/v3/file")
    _write_file(home / "Library/Caches/CocoaPods/Pods/a")
    _write_file(home / ".gradle/caches/8.0/gc.bin")
    _write_file(home / "Library/Caches/Maven/m.jar")
    _write_file(home / "Library/Logs/DiagnosticReports/app.ips")
    _write_file(home / ".docker/buildx/cache/index.json")

    # Xcode DerivedData (stale vs recent) and Archives (regret_tier=3)
    stale_dd = home / "Library/Developer/Xcode/DerivedData/MyProj-abc"
    _write_file(
        stale_dd / "info.plist",
        plistlib.dumps({"WorkspacePath": "/Users/test/MyProj.xcodeproj"}),
    )
    _write_file(stale_dd / "Build/obj.o")
    _make_old(stale_dd, days=15)

    fresh_dd = home / "Library/Developer/Xcode/DerivedData/FreshProj-xyz"
    _write_file(
        fresh_dd / "info.plist",
        plistlib.dumps({"WorkspacePath": "/Users/test/FreshProj.xcodeproj"}),
    )

    old_archive = home / "Library/Developer/Xcode/Archives/2024-01-01"
    _write_file(old_archive / "App.xcarchive/Info.plist")
    _make_old(old_archive, days=45)

    # Default request: regret_tiers [0, 1, 2], include_docker=False
    plan = plan_clean_caches(state, CleanPlanRequest())
    paths = {it.path for it in plan.items}
    prot_paths = {it.path for it in plan.protected_items}

    assert str(home / "Library/Caches/pip") in paths
    assert str(home / "Library/Caches/go-build") in paths
    assert str(home / ".cargo/registry/cache") in paths
    assert str(home / ".bun/install/cache") in paths
    assert str(home / ".cache/uv/wheels-v4") in paths
    assert str(home / ".npm/_cacache/index-v5") in paths
    assert str(home / "Library/pnpm/store/v3") in paths
    assert str(home / "Library/Caches/CocoaPods") in paths
    assert str(home / ".gradle/caches") in paths
    assert str(home / "Library/Caches/Maven") in paths
    assert str(stale_dd) in paths
    assert any("MyProj" in it.label for it in plan.items if it.path == str(stale_dd))

    # Protected due to grace window, docker flag, and tier 3 exclusion
    assert str(fresh_dd) in prot_paths
    assert str(home / ".docker/buildx/cache") in prot_paths
    assert str(old_archive) in prot_paths

    # Opt-in Docker + tier 3
    plan2 = plan_clean_caches(
        state, CleanPlanRequest(include_regret_tiers=[0, 1, 2, 3], include_docker=True)
    )
    paths2 = {it.path for it in plan2.items}
    assert str(home / ".docker/buildx/cache") in paths2
    assert str(old_archive) in paths2


def test_clean_catalog_covered_by_dedup_and_orphan_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _make_state(tmp_path, monkeypatch)
    home = state.home

    # Homebrew ancestor (~/Library/Caches/Homebrew) + child (~/Library/Caches/Homebrew/downloads)
    dl_file = _write_file(home / "Library/Caches/Homebrew/downloads/pkg.tar.gz", b"x" * 8192)
    cask_file = _write_file(home / "Library/Caches/Homebrew/Cask/app.dmg", b"y" * 8192)
    # Orphan reverse-DNS cache vs installed app
    orphan_dir = home / "Library/Caches/com.deletedvendor.oldapp"
    _write_file(orphan_dir / "cache.bin", b"z" * 4096)
    installed_dir = home / "Library/Caches/com.installed.app"
    _write_file(installed_dir / "cache.bin", b"w" * 4096)

    plan = plan_clean_caches(
        state,
        CleanPlanRequest(),
        installed_bundle_ids=frozenset({"com.installed.app"}),
    )
    by_path = {it.path: it for it in plan.items}

    hb_parent = by_path[str(home / "Library/Caches/Homebrew")]
    hb_dl = by_path[str(dl_file.parent)]
    hb_cask = by_path[str(cask_file.parent)]
    assert hb_dl.covered_by == hb_parent.item_id
    assert hb_cask.covered_by == hb_parent.item_id
    assert hb_dl.net_size_bytes == 0
    assert hb_cask.net_size_bytes == 0
    assert plan.net_reclaimable_bytes < plan.gross_reclaimable_bytes

    assert by_path[str(orphan_dir)].category == "orphan"
    assert by_path[str(installed_dir)].category == "user_cache"

    # Executing both parent + covered child skips redundant child move cleanly
    res = execute_clean_caches(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan.plan_id,
            approval_token=plan.approval_grant.token,
            selected_item_ids=[hb_parent.item_id, hb_dl.item_id],
        ),
    )
    outcomes = {r.item_id: r.outcome for r in res.results}
    assert outcomes[hb_parent.item_id] == "quarantined"
    assert outcomes[hb_dl.item_id] == "skipped"
    assert res.quarantine_batch_id is not None
    assert res.undoable is True


def test_clean_catalog_protects_sw_domains_ml_caches_and_active_handles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path.resolve()
    active_cache = home / "Library/Caches/com.active.editor"
    _write_file(active_cache / "db.sqlite", b"sqlite-bytes")

    runner = _GuardRunner(
        lsof_exit=0,
        lsof_stdout=f"p123\nn{active_cache / 'db.sqlite'}\n",
    )

    state = _make_state(tmp_path, monkeypatch, runner=runner)

    # Protected ML weights, Playwright browser engine, Apple Safari
    _write_file(home / "Library/Caches/huggingface/hub/weights.bin")
    _write_file(home / "Library/Caches/ollama/blobs/sha256")
    _write_file(home / "Library/Caches/ms-playwright/chromium-123/chrome")
    _write_file(home / "Library/Caches/com.apple.Safari/WebKitCache/data")

    # Browser Service Workers: protected domain in index.txt, unreadable index.txt, and an ordinary origin with possible offline data
    sw_root = home / "Library/Application Support/Google/Chrome/Default/Service Worker/CacheStorage"
    protected_sw = sw_root / "hash_google"
    _write_file(protected_sw / "index.txt", b"https://accounts.google.com/\n")
    _write_file(protected_sw / "cache.bin")

    unreadable_sw = sw_root / "hash_unreadable"
    idx_bad = _write_file(unreadable_sw / "index.txt", b"https://example.com/\n")
    os.chmod(idx_bad, 0o000)

    safe_sw = sw_root / "hash_safe_blog"
    _write_file(safe_sw / "index.txt", b"https://blog.example.org/\n")
    _write_file(safe_sw / "cache.bin")

    try:
        plan = plan_clean_caches(state, CleanPlanRequest())
    finally:
        os.chmod(idx_bad, 0o644)

    eligible_paths = {it.path for it in plan.items}
    protected_paths = {it.path for it in plan.protected_items}

    assert str(safe_sw) in protected_paths and str(safe_sw) not in eligible_paths
    assert str(protected_sw) in protected_paths
    assert str(unreadable_sw) in protected_paths
    assert str(active_cache) in protected_paths
    assert str(home / "Library/Caches/huggingface") in protected_paths
    assert str(home / "Library/Caches/ollama") in protected_paths
    assert str(home / "Library/Caches/ms-playwright") in protected_paths
    assert str(home / "Library/Caches/com.apple.Safari") in protected_paths
    assert len(PROTECTED_SW_DOMAINS) == 18


def test_active_handle_guard_unknown_fail_closed(tmp_path: Path) -> None:
    runner = _GuardRunner(lsof_exit=2, ps_exit=1, ps_stdout="")
    guard = ActiveHandleGuard(runner=runner, uid_provider=lambda: 501)  # type: ignore[arg-type]

    assert guard.probe().state == "unknown"
    container_cache = tmp_path / "Library/Containers/com.example.app/Data/Library/Caches/sub"
    sqlite_cache = tmp_path / "Library/Caches/app/state.sqlite"
    rdns_cache = tmp_path / "Library/Caches/com.vendor.app"

    for p in (container_cache, sqlite_cache, rdns_cache):
        blocked, reason = guard.is_path_active_or_protected(p)
        assert blocked is True
        assert reason is not None


def test_clean_execute_toctou_token_replay_and_cross_volume_trash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _make_state(tmp_path, monkeypatch)
    home = state.home
    cache_a = home / "Library/Caches/com.test.alpha"
    cache_b = home / "Library/Caches/com.test.beta"
    _write_file(cache_a / "a.bin", b"aaaa" * 512)
    _write_file(cache_b / "b.bin", b"bbbb" * 512)

    plan = plan_clean_caches(state, CleanPlanRequest())
    by_path = {it.path: it for it in plan.items}
    item_a = by_path[str(cache_a)]
    item_b = by_path[str(cache_b)]

    # 1. TOCTOU drift rejection (mtime_ns mutated between plan and execute)
    _make_old(cache_a, days=5)
    with pytest.raises(ToctouAnchorDriftError):
        execute_clean_caches(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan.plan_id,
                approval_token=plan.approval_grant.token,
                selected_item_ids=[item_a.item_id],
            ),
        )

    # 2. Single-use token replay rejected even after previous TOCTOU failure
    with pytest.raises(PolicyDeniedError) as replay_exc:
        execute_clean_caches(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan.plan_id,
                approval_token=plan.approval_grant.token,
                selected_item_ids=[item_b.item_id],
            ),
        )
    assert replay_exc.value.details.get("subcode") == SUBCODE_TOKEN_INVALID

    # 3. Fresh plan -> cross-volume fallback uses trash_path with Finder guidance
    plan2 = plan_clean_caches(state, CleanPlanRequest())
    item_b2 = {it.path: it for it in plan2.items}[str(cache_b)]
    monkeypatch.setattr(
        state.policy,
        "quarantine_volume_state",
        lambda _anchor: (True, False, "다른 볼륨이에요."),
    )
    res_cross = execute_clean_caches(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan2.plan_id,
            approval_token=plan2.approval_grant.token,
            selected_item_ids=[item_b2.item_id],
        ),
    )
    assert res_cross.undoable is False
    assert res_cross.quarantine_batch_id is None
    assert res_cross.results[0].outcome == "trashed"
    assert "Finder 휴지통으로 옮겨요" in res_cross.results[0].detail_ko
    assert len(state.platform.trashed_paths) == 1


# ---------------------------------------------------------------------------
# 2. Purge Scanner (CACHEDIR.TAG, SwiftPM, Lean .lake, .NET, PHP, node_modules, guards)
# ---------------------------------------------------------------------------


def test_purge_scanner_ecosystems_and_context_gating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _make_state(tmp_path, monkeypatch)
    ws = state.home / "Projects"
    ws.mkdir()

    # 1. CACHEDIR.TAG (valid Cargo header vs non-target generic tag)
    cargo_custom = ws / "rust-app" / "my_target"
    _write_file(
        cargo_custom / "CACHEDIR.TAG",
        b"Signature: 8a477f597d28d172789f06886806bc55\n# created by cargo\n",
    )
    _write_file(cargo_custom / "debug/bin")

    bogus_tag = ws / "rust-app" / "not_build_cache"
    _write_file(bogus_tag / "CACHEDIR.TAG", b"Signature: 8a477f597d28d172789f06886806bc55\n# custom\n")
    _write_file(bogus_tag / "data.txt")

    # 2. SwiftPM .build scratch decomposition (checkouts present)
    swift_proj = ws / "swift-app"
    _write_file(swift_proj / "Package.swift", b"// swift-tools-version:5.9\n")
    _write_file(swift_proj / ".build/checkouts/Dep/Sources/a.swift")
    _write_file(swift_proj / ".build/out/o.bin")
    _write_file(swift_proj / ".build/arm64-apple-macosx/debug/App")
    _write_file(swift_proj / ".build/index-build/db")

    # 3. Lean 4 .lake/build + lake-manifest.json
    lean_proj = ws / "lean-app"
    _write_file(lean_proj / "lakefile.lean", b"import Lake\n")
    _write_file(
        lean_proj / "lake-manifest.json",
        json.dumps(
            {
                "packagesDir": ".lake/packages",
                "packages": [
                    {"name": "mathlib"},
                    {"name": "../escape"},
                ],
            }
        ).encode(),
    )
    _write_file(lean_proj / ".lake/build/lib/Main.olean")
    _write_file(lean_proj / ".lake/packages/mathlib/.lake/build/lib/Math.olean")

    # 4. .NET bin (valid vs non-.NET script bin)
    dotnet_proj = ws / "dotnet-app"
    _write_file(dotnet_proj / "App.csproj", b"<Project />\n")
    _write_file(dotnet_proj / "bin/Debug/net8.0/App.dll")
    script_proj = ws / "script-app"
    _write_file(script_proj / "bin/run.sh")

    # 5. PHP vendor (valid Composer vs Rails/Go protected vendor)
    php_proj = ws / "php-app"
    _write_file(php_proj / "composer.json", b"{}\n")
    _write_file(php_proj / "vendor/autoload.php")

    go_proj = ws / "go-app"
    _write_file(go_proj / "go.mod", b"module example.com/app\n")
    _write_file(go_proj / "vendor/modules.txt")

    # 6. node_modules lockfile check (valid vs missing lockfile)
    js_ok = ws / "js-ok"
    _write_file(js_ok / "package.json", b'{"name":"ok"}\n')
    _write_file(js_ok / "package-lock.json", b"{}\n")
    marker = _write_file(js_ok / "node_modules/.package-lock.json", b"{}\n")
    pkg_file = _write_file(js_ok / "node_modules/pkg/index.js", b"module.exports={};\n")
    _make_old(pkg_file, days=10)
    _make_old(pkg_file.parent, days=10)
    _make_old(marker, days=9)
    _make_old(js_ok / "node_modules", days=9)

    js_nolock = ws / "js-nolock"
    _write_file(js_nolock / "package.json", b'{"name":"nolock"}\n')
    _write_file(js_nolock / "node_modules/pkg/index.js", b"module.exports={};\n")

    age_cache(ws)
    plan = plan_purge_artifacts(state, PurgePlanRequest(roots=[str(ws)]))
    eligible_paths = {it.path for it in plan.items}
    protected_paths = {it.path for it in plan.protected_items}

    assert plan.scan_status == "complete"
    assert str(cargo_custom) in eligible_paths
    assert str(bogus_tag) not in eligible_paths

    assert str(swift_proj / ".build/out") in eligible_paths
    assert str(swift_proj / ".build/arm64-apple-macosx") in eligible_paths
    assert str(swift_proj / ".build/index-build") in eligible_paths
    assert str(swift_proj / ".build") not in eligible_paths

    assert str(lean_proj / ".lake/build") in eligible_paths
    assert str(lean_proj / ".lake/packages/mathlib/.lake/build") in eligible_paths

    assert str(dotnet_proj / "bin") in eligible_paths
    assert str(script_proj / "bin") in protected_paths

    assert str(php_proj / "vendor") in eligible_paths
    assert str(go_proj / "vendor") in protected_paths

    assert str(js_ok / "node_modules") in eligible_paths
    assert str(js_nolock / "node_modules") in protected_paths


def test_purge_scanner_guards_git_deadlines_launchagents_partial_and_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deadline_due = (datetime.now(UTC).date() + timedelta(days=2)).isoformat()
    state = _make_state(
        tmp_path,
        monkeypatch,
        deadlines=[DeadlineSpec(course="DAS6035", title="final", due_date=deadline_due)],
    )
    ws = state.home / "Work"
    ws.mkdir()

    # 1. Active git repo (recent commit) vs old clean git repo
    active_repo = ws / "active_repo"
    active_repo.mkdir()
    _git(active_repo, "init", "-b", "main")
    _write_file(active_repo / "Cargo.toml", b"[package]\nname='a'\n")
    _write_file(active_repo / ".gitignore", b"target/\n")
    _git(active_repo, "add", "Cargo.toml", ".gitignore")
    _git(active_repo, "commit", "-m", "recent", date_iso=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    _write_file(active_repo / "target/debug/bin")

    old_repo = ws / "old_repo"
    old_repo.mkdir()
    _git(old_repo, "init", "-b", "main")
    _write_file(old_repo / "Cargo.toml", b"[package]\nname='old'\n")
    _write_file(old_repo / ".gitignore", b"target/\n")
    _git(old_repo, "add", "Cargo.toml", ".gitignore")
    _git(old_repo, "commit", "-m", "old", date_iso="2024-01-01T00:00:00Z")
    _write_file(old_repo / "target/debug/app", b"x" * 4096)
    age_cache(old_repo / "target")

    # 2. Deadline-protected project
    dl_proj = ws / "DAS6035-project"
    _write_file(dl_proj / "pyproject.toml", b"[project]\nname='x'\n")
    _write_file(dl_proj / ".venv/lib/site.py")

    # 3. LaunchAgent-referenced artifact
    la_proj = ws / "daemon-proj"
    _write_file(la_proj / "pyproject.toml", b"[project]\nname='d'\n")
    _write_file(la_proj / ".venv/bin/python", b"bin")
    _write_file(
        state.home / "Library/LaunchAgents/com.test.worker.plist",
        plistlib.dumps(
            {
                "Label": "com.test.worker",
                "ProgramArguments": [str(la_proj / ".venv/bin/python")],
            }
        ),
    )

    plan = plan_purge_artifacts(state, PurgePlanRequest(roots=[str(ws)]))
    eligible_paths = {it.path for it in plan.items}
    protected_paths = {it.path for it in plan.protected_items}

    assert str(old_repo / "target") in eligible_paths
    assert str(active_repo / "target") in protected_paths
    assert str(dl_proj / ".venv") in protected_paths
    assert str(la_proj / ".venv") in protected_paths

    # Partial scan_status on tight entry cap
    partial_plan = plan_purge_artifacts(state, PurgePlanRequest(roots=[str(ws)]), max_entries=2)
    assert partial_plan.scan_status == "partial"

    # Execute purge on old_repo/target via TransactionalLedger (maintenance_scope="purge")
    target_item = next(it for it in plan.items if it.path == str(old_repo / "target"))
    exec_res = execute_purge_artifacts(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan.plan_id,
            approval_token=plan.approval_grant.token,
            selected_item_ids=[target_item.item_id],
        ),
    )
    assert exec_res.domain == "purge"
    assert exec_res.undoable is True
    assert exec_res.quarantine_batch_id is not None
    assert exec_res.results[0].outcome == "quarantined"
    stored_plan = state.maintenance_plans.load_plan(plan.plan_id)
    assert stored_plan is not None and stored_plan["batch_id"] == exec_res.quarantine_batch_id
    assert state.ledger.undo_batch(exec_res.quarantine_batch_id).status == "ROLLED_BACK"

    # TOCTOU drift before purge execute raises ToctouAnchorDriftError
    toctou_plan = plan_purge_artifacts(state, PurgePlanRequest(roots=[str(ws)]))
    toctou_item = next(it for it in toctou_plan.items if it.path == str(old_repo / "target"))
    _make_old(old_repo / "target", days=1)
    with pytest.raises(ToctouAnchorDriftError):
        execute_purge_artifacts(
            state,
            MaintenanceExecuteRequest(
                plan_id=toctou_plan.plan_id,
                approval_token=toctou_plan.approval_grant.token,
                selected_item_ids=[toctou_item.item_id],
            ),
        )


def test_purge_scanner_node_modules_variants_and_handle_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path.resolve() / "JSWork"
    ws.mkdir()

    # pnpm + .modules.yaml (eligible)
    pnpm_proj = ws / "pnpm-proj"
    _write_file(pnpm_proj / "package.json", b'{"name":"p"}\n')
    _write_file(pnpm_proj / "pnpm-lock.yaml", b"lockfileVersion: '9.0'\n")
    pnpm_marker = _write_file(pnpm_proj / "node_modules/.modules.yaml", b"hoistPattern: []\n")
    pnpm_dep = _write_file(pnpm_proj / "node_modules/dep/a.js", b"1")
    _make_old(pnpm_dep, days=10)
    _make_old(pnpm_dep.parent, days=10)
    _make_old(pnpm_marker, days=9)
    _make_old(pnpm_proj / "node_modules", days=9)

    # yarn + post-install edited file (protected)
    yarn_edited = ws / "yarn-edited"
    _write_file(yarn_edited / "package.json", b'{"name":"y"}\n')
    _write_file(yarn_edited / "yarn.lock", b"# yarn\n")
    y_marker = _write_file(yarn_edited / "node_modules/.yarn-integrity", b"{}\n")
    _make_old(y_marker, days=10)
    _write_file(yarn_edited / "node_modules/hand_edited.js", b"// fresh edit")

    # lsof open file inside build dir protects it
    open_proj = ws / "open-proj"
    _write_file(open_proj / "pyproject.toml", b"[project]\nname='o'\n")
    open_file = _write_file(open_proj / ".venv/lib/mod.py", b"x")
    runner = _GuardRunner(lsof_exit=0, lsof_stdout=f"p777\nn{open_file}\n")
    state = _make_state(tmp_path, monkeypatch, runner=runner)

    plan = plan_purge_artifacts(state, PurgePlanRequest(roots=[str(ws)]))
    eligible_paths = {it.path for it in plan.items}
    protected_paths = {it.path for it in plan.protected_items}
    assert str(pnpm_proj / "node_modules") in eligible_paths
    assert str(yarn_edited / "node_modules") in protected_paths
    assert str(open_proj / ".venv") in protected_paths

    # unknown lsof probe fails closed in purge_scanner
    unknown_state = _make_state(tmp_path, monkeypatch, runner=_GuardRunner(lsof_exit=2))
    unknown_plan = plan_purge_artifacts(unknown_state, PurgePlanRequest(roots=[str(ws)]))
    assert not unknown_plan.items
    assert str(pnpm_proj / "node_modules") in {it.path for it in unknown_plan.protected_items}


# ---------------------------------------------------------------------------
# 3. Installer Scanner (.dmg, .pkg, safe .zip <= 50, st_blocks*512, trash_path)
# ---------------------------------------------------------------------------


def _make_zip(path: Path, entry_names: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name in entry_names:
            zf.writestr(name, b"zip-entry")
    return path


def test_installer_scanner_formats_zip_cap_wildcards_hardlinks_and_trash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _make_state(tmp_path, monkeypatch)
    home = state.home
    downloads = home / "Downloads"
    hb_cache = home / "Library/Caches/Homebrew"

    # Valid .dmg (koly trailer at -512) and invalid .dmg
    valid_dmg = _write_file(downloads / "AppInstaller.dmg", (b"\x00" * 1024) + b"koly" + (b"\x00" * 508))
    _write_file(downloads / "Fake.dmg", b"not-a-dmg" * 80)

    # Valid .pkg (xar! magic) and invalid .pkg
    valid_pkg = _write_file(downloads / "Tool.pkg", b"xar!\x00\x1c\x00\x01" + (b"\x00" * 512))
    _write_file(downloads / "Corrupt.pkg", b"PK\x03\x04")

    # Homebrew prefixed installer
    brew_dmg = _write_file(
        hb_cache / ("a" * 64 + "--BrewApp-1.0.dmg"),
        (b"\x00" * 1024) + b"koly" + (b"\x00" * 508),
    )

    # Safe .zip tests: <= 50 central directory, Info-ZIP wildcards, > 50 entry cap, non-installer zip
    wildcard_zip = _make_zip(downloads / "Tool [*]?.zip", ["Tool.app/Contents/Info.plist"])
    dash_zip = _make_zip(downloads / "-weird[1].zip", ["Sub/Setup.pkg"])
    over50_zip = _make_zip(
        downloads / "ArchiveTooDeep.zip",
        [f"docs/file_{i}.txt" for i in range(52)] + ["Late.app/Contents/Info.plist"],
    )
    plain_zip = _make_zip(downloads / "notes.zip", ["readme.txt", "data.json"])

    # Hardlink installer -> allocated bytes must be 0 when st_nlink > 1
    hl_orig = _write_file(downloads / "Linked.dmg", (b"\x00" * 1024) + b"koly" + (b"\x00" * 508))
    os.link(hl_orig, downloads / "LinkedCopy.dmg")

    assert is_safe_installer_zip(wildcard_zip) is True
    assert is_safe_installer_zip(dash_zip) is True
    assert is_safe_installer_zip(over50_zip) is False
    assert is_safe_installer_zip(plain_zip) is False

    # Unreadable root skips gracefully with scan_status="partial"
    locked_dir = home / "Desktop"
    locked_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(locked_dir, 0o000)
    try:
        plan = plan_installer_cleanup(state, InstallerPlanRequest())
    finally:
        os.chmod(locked_dir, 0o755)

    assert plan.scan_status == "partial"
    by_path = {it.path: it for it in plan.items}

    assert not any(item.selected_by_default for item in plan.items)
    assert str(valid_dmg) in by_path
    assert str(valid_pkg) in by_path
    assert str(brew_dmg) in by_path
    assert by_path[str(brew_dmg)].label == "BrewApp-1.0.dmg"
    assert str(wildcard_zip) in by_path
    assert str(dash_zip) in by_path
    assert str(downloads / "Fake.dmg") not in by_path
    assert str(downloads / "Corrupt.pkg") not in by_path
    assert str(over50_zip) not in by_path
    assert str(plain_zip) not in by_path

    # Hardlinked installer reports 0 allocated freed bytes
    assert by_path[str(hl_orig)].size_bytes == 0
    # Single-link installer reports st_blocks * 512
    st_dmg = os.lstat(valid_dmg)
    assert by_path[str(valid_dmg)].size_bytes == st_dmg.st_blocks * 512

    # Execute via state.platform.trash_path(..., allow_directories=False, allow_bundles=False)
    dmg_item = by_path[str(valid_dmg)]
    exec_res = execute_installer_cleanup(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan.plan_id,
            approval_token=plan.approval_grant.token,
            selected_item_ids=[dmg_item.item_id],
        ),
    )
    assert exec_res.domain == "installer"
    assert exec_res.undoable is False
    assert exec_res.results[0].outcome == "trashed"
    assert state.platform.trashed_paths[-1][0] == str(valid_dmg)

    # TOCTOU drift on installer before execute raises ToctouAnchorDriftError
    plan_toctou = plan_installer_cleanup(state, InstallerPlanRequest(roots=[str(downloads)]))
    pkg_item = {it.path: it for it in plan_toctou.items}[str(valid_pkg)]
    _make_old(valid_pkg, days=3)
    with pytest.raises(ToctouAnchorDriftError):
        execute_installer_cleanup(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan_toctou.plan_id,
                approval_token=plan_toctou.approval_grant.token,
                selected_item_ids=[pkg_item.item_id],
            ),
        )


def test_installer_skips_sf_dataless_and_copy_invariants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _make_state(tmp_path, monkeypatch)
    downloads = state.home / "Downloads"
    dataless_dmg = _write_file(
        downloads / "CloudOnly.dmg",
        (b"\x00" * 1024) + b"koly" + (b"\x00" * 508),
    )
    real_lstat = os.lstat

    def fake_lstat(p: object, *args: object, **kwargs: object) -> os.stat_result:
        res = real_lstat(p, *args, **kwargs)  # type: ignore[arg-type]
        if str(p) == str(dataless_dmg):
            return SimpleNamespace(  # type: ignore[return-value]
                st_mode=res.st_mode,
                st_dev=res.st_dev,
                st_ino=res.st_ino,
                st_nlink=res.st_nlink,
                st_size=res.st_size,
                st_blocks=res.st_blocks,
                st_mtime=res.st_mtime,
                st_mtime_ns=res.st_mtime_ns,
                st_flags=SF_DATALESS,
            )
        return res

    # Verify copy invariants across all 3 new modules
    maint_dir = Path(__file__).resolve().parents[2] / "packages/dahri-core/src/dahri_core/maintenance"
    for fname in ("clean_catalog.py", "purge_scanner.py", "installer_scanner.py"):
        src = (maint_dir / fname).read_text(encoding="utf-8")
        assert "임시 보관" not in src
        assert "mole" not in src.lower()
        assert "습니다" not in src

    # Verify FastAPI /api/v1/maintenance/{clean,purge,installers} integration + zero `mo`
    # Verify FastAPI /api/v1/maintenance/{clean,purge,installers,audit} integration + zero `mo`
    def _no_mo(cmd: object, *args: object, **kwargs: object) -> object:
        raise AssertionError(f"Forbidden mo call: {cmd!r}")

    orig_run = subprocess.run
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, *a, **kw: _no_mo(cmd)
        if (isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).endswith("/mo"))
        else orig_run(cmd, *a, **kw),  # type: ignore[arg-type]
    )

    with patch("dahri_core.maintenance.path_validator.os.lstat", side_effect=fake_lstat):
        dataless_plan = plan_installer_cleanup(state, InstallerPlanRequest(roots=[str(downloads)]))
        assert not any(it.path == str(dataless_dmg) for it in dataless_plan.items)

    app = create_app(
        config=state.config,
        db=state.db,
        platform=state.platform,
        ledger=state.ledger,
    )
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {app.state.dahri.session_token}"}
    r_clean = client.post("/api/v1/maintenance/clean/plan", json={}, headers=headers)
    assert r_clean.status_code == 200
    r_purge = client.post(
        "/api/v1/maintenance/purge/plan",
        json={"roots": [str(downloads)]},
        headers=headers,
    )
    assert r_purge.status_code == 200
    r_inst = client.post(
        "/api/v1/maintenance/installers/plan",
        json={"roots": [str(downloads)]},
        headers=headers,
    )
    assert r_inst.status_code == 200
    inst_payload = r_inst.json()
    assert any(it["path"] == str(dataless_dmg) for it in inst_payload["items"])
    assert not re.search(r"임시\s*보관|습니다", json.dumps(inst_payload, ensure_ascii=False))

    r_exec = client.post(
        "/api/v1/maintenance/installers/execute",
        json={
            "plan_id": inst_payload["plan_id"],
            "approval_token": inst_payload["approval_grant"]["token"],
            "selected_item_ids": [inst_payload["items"][0]["item_id"]],
        },
        headers=headers,
    )
    assert r_exec.status_code == 200
    assert r_exec.json()["results"][0]["outcome"] == "trashed"

    r_audit = client.get("/api/v1/maintenance/audit", headers=headers)
    assert r_audit.status_code == 200
    assert r_audit.json()["total_count"] >= 1
