"""Unit tests for M5 MoleDiagnosticAdapter and W3 exclusions (T25, T26)."""

from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

import pytest
from project_cache_fixtures import age_cache

from dahri_core.config import DahriConfig, DeadlineSpec
from dahri_core.db.connection import Database
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.storage.exclusions import (
    classify_and_guard_candidate,
    detect_restore_recipe,
    is_active_git_repo,
    matches_upcoming_deadline,
)
from dahri_core.storage.mole_adapter import (
    MoleDiagnosticAdapter,
    discover_nested_w3_artifacts_with_status,
)
from dahri_core.storage.quarantine_plan import build_quarantine_plan


def _setup(tmp_path: Path, deadlines: list[DeadlineSpec] | None = None) -> tuple[DahriConfig, Database, InMemoryFakePlatformAdapter]:
    w3_root = tmp_path / "w3_root"
    w3_root.mkdir(parents=True, exist_ok=True)
    cfg = DahriConfig(
        data_dir=tmp_path / "dahri_data",
        w3_diagnostic_roots=[w3_root],
        deadlines=deadlines or [],
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    return cfg, db, platform


def test_t25_apfs_reconciliation_and_sqlite_snapshot_cache(tmp_path: Path) -> None:
    cfg, db, platform = _setup(tmp_path)
    w3_root = cfg.w3_diagnostic_roots[0]

    # Seed two real artifacts on disk and matching APFS private sizes in fake platform
    cache_item = w3_root / "old_pkg_cache"
    cache_item.mkdir()
    (cache_item / "payload.bin").write_bytes(b"x" * 2048)
    platform.seed_file(cache_item, is_directory=True, content=b"x" * 2048)

    dmg_item = w3_root / "OldInstaller.dmg"
    dmg_item.write_bytes(b"d" * 4096)
    platform.seed_file(dmg_item, content=b"d" * 4096)

    adapter = MoleDiagnosticAdapter(platform=platform, db=db, config=cfg)
    report, dry_run = adapter.run_storage_xray([w3_root])

    assert report.scan_status == "complete"
    assert report.mole_version is None
    assert report.isolated_temp_home_used is True
    assert report.trash_whitelist_enforced is True
    # All 4 APFS metrics reconciled
    assert report.literal_free_bytes == 500 * 1024**3
    assert report.important_usage_available_bytes == 540 * 1024**3
    assert report.local_snapshot_names == ["com.apple.TimeMachine.2026-12-07-090000.local"]
    # Uses APFS private_footprint_bytes (2048 + 4096)
    assert report.reclaimable_estimate_bytes == 2048 + 4096
    assert dry_run is not None and dry_run.advisory_only is True and dry_run.item_count == 2

    # Verify SQLite column writes "native" and cached snapshot serves cleanly
    with db.read_connection() as conn:
        row = conn.execute("SELECT mole_version FROM storage_xray_snapshots LIMIT 1").fetchone()
        assert row is not None and row["mole_version"] == "native"

    cached = adapter.get_latest_snapshot()
    assert cached is not None
    cached_report, cached_dry = cached
    assert cached_report.mole_version is None
    assert cached_report.reclaimable_estimate_bytes == 6144
    assert cached_dry is not None and set(cached_dry.paths) == {str(cache_item), str(dmg_item)}


def test_t26_partial_unavailable_and_schema_drift_set_estimate_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dahri_core.steward.sampler import PathWalkResult

    cfg, db, platform = _setup(tmp_path)
    w3_root = cfg.w3_diagnostic_roots[0]

    # 1. Partial walk_path_size (e.g., entry/timeout cap) -> scan_status="partial", estimate MUST be None
    cache_dir = w3_root / "my_cache"
    cache_dir.mkdir()
    monkeypatch.setattr(
        "dahri_core.steward.sampler.walk_path_size",
        lambda *a, **kw: PathWalkResult(bytes=1000, status="partial"),
    )
    adapter_partial = MoleDiagnosticAdapter(platform=platform, db=db, config=cfg)
    rep_partial, _ = adapter_partial.run_storage_xray([w3_root])
    assert rep_partial.scan_status == "partial"
    assert rep_partial.reclaimable_estimate_bytes is None
    assert len(rep_partial.warnings_ko) >= 1
    monkeypatch.undo()

    # 2. Missing / unavailable root -> scan_status="unavailable", APFS metrics still returned, estimate None
    missing_root = tmp_path / "does_not_exist"
    rep_unavail, dry_unavail = MoleDiagnosticAdapter(
        platform=platform, db=db, config=cfg
    ).run_storage_xray([missing_root], include_dry_run=False)
    assert rep_unavail.scan_status == "unavailable"
    assert rep_unavail.reclaimable_estimate_bytes is None
    assert rep_unavail.important_usage_available_bytes == 540 * 1024**3
    assert dry_unavail is None


def test_exclusions_active_git_deadlines_and_lockfile_restore_recipes(tmp_path: Path) -> None:
    # 1. Active Git repo (dirty tree -> excluded)
    repo_dir = tmp_path / "active_repo"
    repo_dir.mkdir()
    subprocess.run(["git", "-C", str(repo_dir), "init"], check=True, capture_output=True)
    (repo_dir / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    nm = repo_dir / "node_modules"
    nm.mkdir()

    git_active, git_reason = is_active_git_repo(nm)
    assert git_active is True
    assert git_reason is not None and "Active Git" in git_reason

    # Lockfile restore recipes
    pnpm_recipe = detect_restore_recipe(nm)
    assert pnpm_recipe is not None and pnpm_recipe.ecosystem == "pnpm"
    assert pnpm_recipe.command == "pnpm install --frozen-lockfile"

    uv_proj = tmp_path / "uv_proj"
    uv_proj.mkdir()
    (uv_proj / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    uv_venv = uv_proj / ".venv"
    uv_venv.mkdir()
    uv_recipe = detect_restore_recipe(uv_venv)
    assert uv_recipe is not None and uv_recipe.ecosystem == "uv" and uv_recipe.command == "uv sync --frozen"

    cargo_proj = tmp_path / "cargo_proj"
    cargo_proj.mkdir()
    (cargo_proj / "Cargo.lock").write_text("version = 3\n", encoding="utf-8")
    cargo_target = cargo_proj / "target"
    cargo_target.mkdir()
    cargo_recipe = detect_restore_recipe(cargo_target)
    assert cargo_recipe is not None and cargo_recipe.ecosystem == "cargo" and cargo_recipe.command == "cargo fetch --locked"

    xcode_recipe = detect_restore_recipe(Path("/Users/test/Library/Developer/Xcode/DerivedData/MyApp"))
    assert xcode_recipe is not None and xcode_recipe.ecosystem == "xcode"

    brew_recipe = detect_restore_recipe(Path("/Users/test/Library/Caches/Homebrew/downloads"))
    assert brew_recipe is not None and brew_recipe.ecosystem == "homebrew"

    # 2. Course deadline within 7 days -> excluded; >7 days -> allowed
    deadlines = [
        DeadlineSpec(course="DAS6035", title="Final Project", due_date="2026-12-12"),
        DeadlineSpec(course="CS9999", title="Future Paper", due_date="2026-12-30"),
    ]
    ref_day = date(2026, 12, 7)

    hit_near, near_reason = matches_upcoming_deadline(
        tmp_path / "DAS6035" / "build", deadlines, window_days=7, today=ref_day
    )
    assert hit_near is True and near_reason is not None and "DAS6035" in near_reason

    hit_far, _ = matches_upcoming_deadline(
        tmp_path / "CS9999" / "build", deadlines, window_days=7, today=ref_day
    )
    assert hit_far is False

    # 3. Full classify_and_guard_candidate integration
    cfg, _, _ = _setup(tmp_path, deadlines=deadlines)
    cand = classify_and_guard_candidate(
        tmp_path / "DAS6035" / "build",
        entry_kind="directory",
        logical_bytes=50_000,
        private_footprint_bytes=40_000,
        deadlines=cfg.deadlines,
        sacred_fences=cfg.sacred_fences,
        today=ref_day,
    )
    assert cand.excluded is True
    assert cand.exclusion_reason is not None and "7d" in cand.exclusion_reason


def test_exclusions_fail_closed_git_monorepo_positive_allowlist_and_12_recipes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dahri_core.storage.exclusions import (
        PERSONAL_PROTECTED_REASON,
        is_reproducible_w3_artifact,
    )

    cfg, _, _ = _setup(tmp_path)

    # 1. Deep monorepo nested node_modules detects ancestor .git AND 0-commit repo fails closed!
    mono = tmp_path / "monorepo"
    mono.mkdir()
    subprocess.run(["git", "-C", str(mono), "init"], check=True, capture_output=True)
    nested_nm = mono / "packages" / "web" / "node_modules"
    nested_nm.mkdir(parents=True)

    active, reason = is_active_git_repo(nested_nm)
    assert active is True
    assert reason is not None and "unverified/timeout" in reason

    # 2. Clean repo with old commit (>14d) -> not active; git timeout -> fails closed!
    old_repo = tmp_path / "old_repo"
    old_repo.mkdir()
    subprocess.run(["git", "-C", str(old_repo), "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(old_repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(old_repo), "config", "user.name", "Test"], check=True)
    (old_repo / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(old_repo), "add", "README.md"], check=True)
    old_env = {
        "GIT_AUTHOR_DATE": "2020-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z",
    }
    import os

    subprocess.run(
        ["git", "-C", str(old_repo), "commit", "-m", "init"],
        check=True,
        capture_output=True,
        env={**os.environ, **old_env},
    )
    old_nm = old_repo / "node_modules"
    old_nm.mkdir()
    active_old, _ = is_active_git_repo(old_nm, active_days=14)
    assert active_old is False

    # Simulate git timeout -> MUST fail closed
    def _raise_timeout(*_a: object, **_kw: object) -> str:
        raise subprocess.TimeoutExpired(cmd="git", timeout=2.0)

    monkeypatch.setattr(subprocess, "check_output", _raise_timeout)
    active_timeout, timeout_reason = is_active_git_repo(old_nm)
    assert active_timeout is True
    assert timeout_reason == "Active Git repository (unverified/timeout)"
    monkeypatch.undo()

    # 3. Positive allowlist: never falsely match suv_receipts / pipeline_data / personal files / unmanifested build
    for p, kind in (
        (tmp_path / "suv_receipts", "directory"),
        (tmp_path / "pipeline_data", "directory"),
        (tmp_path / "Downloads" / "build", "directory"),
        (tmp_path / "Downloads" / "report.csv", "file"),
        (tmp_path / "Downloads" / "photo.png", "file"),
        (tmp_path / "Downloads" / "archive.zip", "file"),
    ):
        assert is_reproducible_w3_artifact(p, kind) is False
        c = classify_and_guard_candidate(
            p,
            entry_kind=kind,
            logical_bytes=1024,
            private_footprint_bytes=1024,
            deadlines=[],
            sacred_fences=cfg.sacred_fences,
        )
        assert c.category == "personal_protected"
        assert c.excluded is True
        assert c.exclusion_reason == PERSONAL_PROTECTED_REASON

    # Manifest-gated generic build/dist/target IS allowed when sibling manifest exists
    manifest_proj = tmp_path / "manifest_proj"
    manifest_proj.mkdir()
    (manifest_proj / "package.json").write_text('{"name":"demo"}\n', encoding="utf-8")
    proj_dist = manifest_proj / "dist"
    proj_dist.mkdir()
    assert is_reproducible_w3_artifact(proj_dist, "directory") is True
    c_dist = classify_and_guard_candidate(
        proj_dist,
        entry_kind="directory",
        logical_bytes=2048,
        private_footprint_bytes=2048,
        deadlines=[],
        sacred_fences=cfg.sacred_fences,
    )
    assert c_dist.category == "build_artifact"
    assert c_dist.excluded is False

    # 4. All 12 RestoreRecipe ecosystems
    recipe_cases = [
        ("r_pnpm", "pnpm-lock.yaml", "node_modules", "pnpm", "pnpm install --frozen-lockfile"),
        ("r_npm", "package-lock.json", "node_modules", "npm", "npm ci"),
        ("r_yarn", "yarn.lock", "node_modules", "yarn", "yarn install --immutable"),
        ("r_bun", "bun.lock", "node_modules", "bun", "bun install --frozen-lockfile"),
        ("r_uv", "uv.lock", ".venv", "uv", "uv sync --frozen"),
        ("r_poetry", "poetry.lock", ".venv", "poetry", "poetry install"),
        ("r_pip", "requirements.txt", ".venv", "pip", "uv venv && uv pip install -r requirements.txt"),
        ("r_cargo", "Cargo.lock", "target", "cargo", "cargo fetch --locked"),
        ("r_swift", "Package.resolved", ".build", "swiftpm", "swift package resolve"),
    ]
    for folder, lockfile, artifact_dir, expected_eco, expected_cmd in recipe_cases:
        d = tmp_path / folder
        d.mkdir()
        (d / lockfile).write_text("# lock\n", encoding="utf-8")
        art = d / artifact_dir
        art.mkdir()
        rec = detect_restore_recipe(art)
        assert rec is not None, folder
        assert rec.ecosystem == expected_eco
        assert rec.command == expected_cmd
    assert detect_restore_recipe(Path("/Users/test/Library/Developer/Xcode/DerivedData/App")).ecosystem == "xcode"  # type: ignore[union-attr]
    assert detect_restore_recipe(Path("/Users/test/Library/Caches/Homebrew/dl")).ecosystem == "homebrew"  # type: ignore[union-attr]
    assert detect_restore_recipe(tmp_path / "Setup.pkg").ecosystem == "dmg"  # type: ignore[union-attr]


def test_nested_w3_discovery_personal_omission_dedup_pruning_and_ttl_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dahri_core.steward.contracts import FakeCommandRunner

    monkeypatch.setattr("dahri_core.maintenance.handle_guard.RealCommandRunner", FakeCommandRunner)
    from datetime import UTC, datetime, timedelta

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    w3_root = tmp_path / "downloads_like"
    w3_root.mkdir()

    cfg = DahriConfig(
        data_dir=tmp_path / "dahri_data_nested",
        w1_managed_roots=[inbox],
        w3_diagnostic_roots=[w3_root],
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()

    # 1. Nested reproducible artifacts (inactive npm node_modules + poetry .venv + installers)
    js_proj = w3_root / "old_js_proj"
    js_proj.mkdir()
    (js_proj / "package-lock.json").write_text("{}\n", encoding="utf-8")
    nm = js_proj / "node_modules"
    (nm / "leftpad").mkdir(parents=True)
    (nm / "leftpad" / "index.js").write_bytes(b"a" * 3000)
    # Nested cache dir inside node_modules (must be pruned, never double-counted)
    nested_sub_cache = nm / "inner_cache"
    nested_sub_cache.mkdir()
    age_cache(nm)
    platform.seed_file(nm, is_directory=True, content=b"n" * 3000)
    platform.seed_file(nested_sub_cache, is_directory=True, content=b"c" * 9999)

    py_proj = w3_root / "old_py_proj"
    py_proj.mkdir()
    (py_proj / "poetry.lock").write_text("# poetry\n", encoding="utf-8")
    venv = py_proj / ".venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_bytes(b"v" * 2000)
    age_cache(venv)
    platform.seed_file(venv, is_directory=True, content=b"v" * 2000)

    dmg = w3_root / "AppInstaller.dmg"
    dmg.write_bytes(b"d" * 5000)
    platform.seed_file(dmg, content=b"d" * 5000)
    pkg = w3_root / "Driver.pkg"
    pkg.write_bytes(b"p" * 1500)
    platform.seed_file(pkg, content=b"p" * 1500)

    # 2. Active Git project with node_modules -> retained as excluded build_artifact
    active_proj = w3_root / "active_git_proj"
    active_proj.mkdir()
    subprocess.run(["git", "-C", str(active_proj), "init"], check=True, capture_output=True)
    active_nm = active_proj / "node_modules"
    active_nm.mkdir()
    (active_nm / "pkg.js").write_bytes(b"g" * 4000)
    platform.seed_file(active_nm, is_directory=True, content=b"g" * 4000)

    # 3. Personal files/folders (MUST NOT appear in W3 candidates; ALL_SCAN_EXTS counted in w1_handoff_file_count)
    (w3_root / "screenshot.png").write_bytes(b"png")
    (w3_root / "notes.md").write_text("# notes\n", encoding="utf-8")
    (w3_root / "budget.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    suv_dir = w3_root / "suv_receipts"
    suv_dir.mkdir()
    (suv_dir / "receipt.pdf").write_bytes(b"%PDF")

    # 4. Expired TTL capture in w1_managed_roots (inbox)
    expired_shot = inbox / "otp_capture.png"
    expired_shot.write_bytes(b"o" * 1200)
    exp_anchor = platform.seed_file(expired_shot, content=b"o" * 1200)
    past_iso = (datetime.now(UTC) - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO files (
                file_id, volume_uuid, inode, sha256_head64k, current_path, basename_nfc, ext, uttype,
                size_bytes, mtime_ns, perception_tier, ttl_expires_at, is_stale, is_purged
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 0, 0)
            """,
            (
                "F-EXP-1",
                exp_anchor.volume_uuid,
                exp_anchor.inode,
                exp_anchor.sha256_head64k,
                str(expired_shot),
                expired_shot.name,
                ".png",
                "public.png",
                1200,
                exp_anchor.mtime_ns,
                past_iso,
            ),
        )

    adapter = MoleDiagnosticAdapter(platform=platform, db=db, config=cfg)
    report, _ = adapter.run_storage_xray([w3_root])

    assert report.scan_status == "complete"
    assert report.w1_handoff_file_count == 4  # screenshot.png, notes.md, budget.csv, suv_receipts/receipt.pdf
    assert report.expired_ephemeral_count == 1
    assert report.configured_roots == [str(w3_root)]

    by_path = {c.path: c for c in report.candidates}
    # Personal files/folders completely omitted
    assert str(w3_root / "budget.csv") not in by_path
    assert str(w3_root / "screenshot.png") not in by_path
    assert str(suv_dir) not in by_path
    # Child inside actionable node_modules pruned before APFS probe & summation
    assert str(nested_sub_cache) not in by_path
    # Reproducible artifacts discovered and deduplicated
    assert str(nm) in by_path and by_path[str(nm)].excluded is False
    assert by_path[str(nm)].restore_recipe is not None and by_path[str(nm)].restore_recipe.ecosystem == "npm"
    assert str(venv) in by_path and by_path[str(venv)].restore_recipe is not None and by_path[str(venv)].restore_recipe.ecosystem == "poetry"
    assert str(dmg) in by_path and by_path[str(dmg)].category == "installer"
    assert str(pkg) in by_path and by_path[str(pkg)].category == "installer"
    assert str(active_nm) in by_path and by_path[str(active_nm)].excluded is True
    assert str(expired_shot) in by_path and by_path[str(expired_shot)].category == "ephemeral_expired"
    # Total reclaimable = nm(3000) + venv(2000) + dmg(5000) + pkg(1500) + expired_shot(1200)
    assert report.reclaimable_estimate_bytes == 3000 + 2000 + 5000 + 1500 + 1200

    # Even with w3_diagnostic_roots == [], expired TTL capture in w1_managed_roots still surfaces!
    empty_report, _ = adapter.run_storage_xray([])
    assert empty_report.expired_ephemeral_count == 1
    assert any(c.path == str(expired_shot) and c.category == "ephemeral_expired" for c in empty_report.candidates)


def test_native_w3_discovery_skips_symlinks_and_xcodeproj_sibling_build_passes_ssot(
    tmp_path: Path,
) -> None:
    import os

    from dahri_core.storage.exclusions import is_reproducible_w3_artifact

    cfg, db, platform = _setup(tmp_path)
    root_a = tmp_path / "diag_a"
    root_a.mkdir()

    # Symlink root is rejected as unavailable by bounded native discovery
    sym = tmp_path / "sym_root"
    os.symlink(str(root_a), str(sym))
    discovered, _handoff, status = discover_nested_w3_artifacts_with_status(
        sym, sacred_fences=cfg.sacred_fences
    )
    assert discovered == [] and status == "unavailable"

    # Regression (a): build/ sibling to MyApp.xcodeproj passes BOTH exclusions SSOT & PolicyBroker.validate_plan
    xcode_proj_dir = root_a / "ios_app"
    xcode_proj_dir.mkdir()
    (xcode_proj_dir / "MyApp.xcodeproj").mkdir()
    build_dir = xcode_proj_dir / "build"
    build_dir.mkdir()
    (build_dir / "app.o").write_bytes(b"o" * 512)
    age_cache(build_dir)

    assert is_reproducible_w3_artifact(build_dir, "directory") is True
    # Also works via InMemoryFakePlatformAdapter entries without touching real disk for the bundle
    fake_plat = InMemoryFakePlatformAdapter()
    fake_root = tmp_path / "fake_diag"
    fake_cfg = cfg.model_copy(update={"w3_diagnostic_roots": [fake_root]})
    fake_plat.seed_file(fake_root / "ios" / "MyApp.xcodeproj" / "project.pbxproj", content=b"{}")
    fake_plat.seed_file(fake_root / "ios" / "build", is_directory=True, content=b"b" * 1024)
    broker = PolicyBroker(platform=fake_plat, config=fake_cfg)
    built = build_quarantine_plan(
        [str(fake_root / "ios" / "build")],
        platform=fake_plat,
        policy=broker,
    )
    assert built.verdict.decision == "REQUIRE_APPROVAL"
    assert built.verdict.effective_autonomy_tier == "L3"

    # Also verify real-disk Xcode sibling build passes PolicyBroker.validate_plan with fake platform
    platform.seed_file(build_dir, is_directory=True, content=b"b" * 512)
    disk_cfg = cfg.model_copy(update={"w3_diagnostic_roots": [root_a]})
    disk_broker = PolicyBroker(platform=platform, config=disk_cfg)
    disk_built = build_quarantine_plan([str(build_dir)], platform=platform, policy=disk_broker)
    assert disk_built.verdict.decision == "REQUIRE_APPROVAL"

    # Native engine completes cleanly
    adapter = MoleDiagnosticAdapter(platform=platform, db=db, config=disk_cfg)
    report, dry_run = adapter.run_storage_xray([root_a], include_dry_run=False)
    assert report.scan_status == "complete"
    assert report.mole_version is None
    assert dry_run is None
    assert any(c.path == str(build_dir) and not c.excluded for c in report.candidates)


def test_discover_fast_dtype_skips_irrelevant_files_without_guard_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dahri_core.storage import mole_adapter

    root = tmp_path / "fast_scan"
    root.mkdir()
    for i in range(20):
        (root / f"source_{i}.py").write_text("print(1)\n", encoding="utf-8")
        (root / f"blob_{i}.bin").write_bytes(b"b" * 16)
    (root / ".git").mkdir()
    (root / "FakeTool.app").mkdir()
    (root / "Installer.dmg").write_bytes(b"d" * 64)
    (root / "doc.pdf").write_bytes(b"%PDF-1.4")

    guard_calls: list[str] = []
    orig_protected = mole_adapter.is_protected_cache_path

    def _spy_protected(path: Path) -> bool:
        guard_calls.append(path.name)
        return orig_protected(path)

    monkeypatch.setattr(mole_adapter, "is_protected_cache_path", _spy_protected)
    cfg, _, _ = _setup(tmp_path)
    discovered, handoff, status = discover_nested_w3_artifacts_with_status(
        root,
        sacred_fences=cfg.sacred_fences,
        measure_sizes=False,
    )
    assert status == "complete"
    assert [p.name for p, _, _ in discovered] == ["Installer.dmg"]
    assert any(p.endswith("doc.pdf") for p in handoff)
    assert set(guard_calls) == {"Installer.dmg", "doc.pdf"}


def test_run_storage_xray_single_pass_prunes_batches_git_and_applies_apfs_statuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from dahri_core.schemas import ApfsStorageMetrics

    cfg, db, _ = _setup(tmp_path)
    w3_root = cfg.w3_diagnostic_roots[0]

    repo = w3_root / "old_repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    (repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")

    p1 = repo / "pkg1"
    p1.mkdir()
    (p1 / "package-lock.json").write_text("{}\n", encoding="utf-8")
    nm1 = p1 / "node_modules"
    nm1.mkdir()
    nested_cache = nm1 / "inner_cache"
    nested_cache.mkdir()
    (nested_cache / "x.bin").write_bytes(b"x" * 1024)

    p2 = repo / "pkg2"
    p2.mkdir()
    (p2 / "package-lock.json").write_text("{}\n", encoding="utf-8")
    nm2 = p2 / "node_modules"
    nm2.mkdir()
    age_cache(nm1)
    age_cache(nm2)

    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    old_env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2020-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z",
    }
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "init"],
        check=True,
        capture_output=True,
        env=old_env,
    )

    probe_calls: list[list[str]] = []

    class _BatchedPlatform(InMemoryFakePlatformAdapter):
        def __init__(self, *, status_override: str = "complete") -> None:
            super().__init__()
            self.status_override = status_override

        def probe_storage_metrics(self, volume_path: Path = Path("/"), candidate_paths=()):  # type: ignore[no-untyped-def]
            probe_calls.append([str(p) for p in candidate_paths])
            return ApfsStorageMetrics(
                literal_free_bytes=1000,
                important_usage_available_bytes=2000,
                local_snapshot_names=[],
                allocated_sizes_by_path={str(nm1): 12_345, str(nm2): 23_456},
                private_sizes_by_path={str(nm1): 10_000, str(nm2): 20_000},
                scan_statuses_by_path={str(nm1): "complete", str(nm2): self.status_override},  # type: ignore[dict-item]
            )

    from dahri_core.steward.contracts import FakeCommandRunner

    monkeypatch.setattr("dahri_core.maintenance.handle_guard.RealCommandRunner", FakeCommandRunner)
    git_calls = 0
    orig_run = subprocess.run

    def _count_git(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal git_calls
        cmd = args[0] if args else kwargs.get("args", [])
        if isinstance(cmd, (list, tuple)) and cmd and "git" in str(cmd[0]):
            git_calls += 1
        return orig_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _count_git)
    adapter = MoleDiagnosticAdapter(platform=_BatchedPlatform(), db=db, config=cfg)
    report, _ = adapter.run_storage_xray([w3_root])

    assert len(probe_calls) == 1
    assert set(probe_calls[0]) == {str(nm1), str(nm2)}
    assert str(nested_cache) not in probe_calls[0]
    assert git_calls <= 4

    by_path = {c.path: c for c in report.candidates}
    assert by_path[str(nm1)].logical_bytes == 12_345
    assert by_path[str(nm1)].private_footprint_bytes == 10_000
    assert report.scan_status == "complete"
    assert report.reclaimable_estimate_bytes == 30_000

    adapter_partial = MoleDiagnosticAdapter(
        platform=_BatchedPlatform(status_override="partial"), db=db, config=cfg
    )
    partial_rep, _ = adapter_partial.run_storage_xray([w3_root])
    assert partial_rep.scan_status == "partial"
    assert partial_rep.reclaimable_estimate_bytes is None
    assert len(partial_rep.warnings_ko) >= 1


def test_run_storage_xray_tcc_child_unavailable_downgrades_to_partial(tmp_path: Path) -> None:
    from dahri_core.schemas import ApfsStorageMetrics

    cfg, db, _ = _setup(tmp_path)
    caches = tmp_path / "Library" / "Caches"
    caches.mkdir(parents=True)
    ok_cache = caches / "Homebrew"
    ok_cache.mkdir()
    tcc1 = caches / "com.apple.HomeKit"
    tcc1.mkdir()
    tcc2 = caches / "com.apple.Safari.SafeBrowsing"
    tcc2.mkdir()

    class _TccPlatform(InMemoryFakePlatformAdapter):
        def probe_storage_metrics(self, volume_path: Path = Path("/"), candidate_paths=()):  # type: ignore[no-untyped-def]
            return ApfsStorageMetrics(
                literal_free_bytes=1000,
                important_usage_available_bytes=2000,
                local_snapshot_names=[],
                allocated_sizes_by_path={str(ok_cache): 4096},
                private_sizes_by_path={str(ok_cache): 4096},
                scan_statuses_by_path={
                    str(ok_cache): "complete",
                    str(tcc1): "unavailable",
                    str(tcc2): "unavailable",
                },
            )

    adapter = MoleDiagnosticAdapter(platform=_TccPlatform(), db=db, config=cfg)
    report, _ = adapter.run_storage_xray([caches])
    assert report.scan_status == "partial"
    assert report.reclaimable_estimate_bytes is None
    assert len(report.warnings_ko) == 1
    assert "TCC" in report.warnings_ko[0]

    by_path = {c.path: c for c in report.candidates}
    assert by_path[str(ok_cache)].excluded is False
    for tcc in (tcc1, tcc2):
        assert by_path[str(tcc)].excluded is True
        assert (
            by_path[str(tcc)].exclusion_reason
            == "macOS 접근 권한(TCC)으로 보호되어 확인할 수 없는 폴더"
        )
