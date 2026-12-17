"""Unit tests for T3 Zero-Mole Native Storage Engine, native dahri doctor, SF_DATALESS & Xcode labels."""

from __future__ import annotations

import json
import os
import plistlib
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from dahri_core.cli.main import run_doctor_checks
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import ApprovalProof
from dahri_core.steward.contracts import CmdResult, FakeCommandRunner
from dahri_core.steward.personal_caches import CacheObserver
from dahri_core.steward.sampler import SF_DATALESS, walk_path_size
from dahri_core.storage.exclusions import is_protected_cache_path, is_reproducible_w3_artifact
from dahri_core.storage.mole_adapter import MoleDiagnosticAdapter
from dahri_core.storage.quarantine_plan import build_quarantine_plan


def _forbid_mo_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail immediately if any code tries to execute `/opt/homebrew/bin/mo` or `mo`."""
    orig_run = subprocess.run
    orig_popen = subprocess.Popen
    orig_check_output = subprocess.check_output

    def _is_mo_cmd(cmd: object) -> bool:
        if isinstance(cmd, (list, tuple)) and cmd:
            head = str(cmd[0])
            return head == "mo" or head.endswith("/mo") or any(str(a).endswith("/mo") for a in cmd)
        if isinstance(cmd, str):
            return "/bin/mo" in cmd or cmd.strip().startswith("mo ")
        return False

    def _guarded_run(cmd, *args, **kwargs):  # type: ignore[no-untyped-def]
        if _is_mo_cmd(cmd):
            raise AssertionError(f"Forbidden Mole subprocess call: {cmd!r}")
        return orig_run(cmd, *args, **kwargs)

    def _guarded_popen(cmd, *args, **kwargs):  # type: ignore[no-untyped-def]
        if _is_mo_cmd(cmd):
            raise AssertionError(f"Forbidden Mole Popen call: {cmd!r}")
        return orig_popen(cmd, *args, **kwargs)

    def _guarded_check_output(cmd, *args, **kwargs):  # type: ignore[no-untyped-def]
        if _is_mo_cmd(cmd):
            raise AssertionError(f"Forbidden Mole check_output call: {cmd!r}")
        return orig_check_output(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _guarded_run)
    monkeypatch.setattr(subprocess, "Popen", _guarded_popen)
    monkeypatch.setattr(subprocess, "check_output", _guarded_check_output)


def test_zero_mo_subprocess_across_xray_runner_and_doctor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_mo_subprocess(monkeypatch)

    scan_root = tmp_path / "scan_root"
    scan_root.mkdir()
    (scan_root / "OldInstaller.dmg").write_bytes(b"d" * 4096)
    cache_dir = scan_root / "old_build_cache"
    cache_dir.mkdir()
    (cache_dir / "blob.bin").write_bytes(b"b" * 8192)

    cfg = DahriConfig(data_dir=tmp_path / "data", w3_diagnostic_roots=[scan_root])
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()

    # 1. MoleDiagnosticAdapter runs 100% natively, writes "native" to SQLite, returns mole_version=None
    adapter = MoleDiagnosticAdapter(platform=platform, db=db, config=cfg)
    report, dry_run = adapter.run_storage_xray([scan_root])
    assert report.scan_status == "complete"
    assert report.mole_version is None
    assert dry_run is not None and dry_run.item_count == 2
    with db.read_connection() as conn:
        row = conn.execute("SELECT mole_version FROM storage_xray_snapshots LIMIT 1").fetchone()
        assert row is not None and row["mole_version"] == "native"

    # 3. dahri doctor checks native_storage_engine with zero mo execution
    doctor = run_doctor_checks(cfg, fast=True)
    check_ids = [c.check_id for c in doctor.checks]
    assert "native_storage_engine" in check_ids
    assert "mole_cli" not in check_ids
    native_chk = next(c for c in doctor.checks if c.check_id == "native_storage_engine")
    assert native_chk.status == "pass"
    assert native_chk.detail["engine"] == "native"
    assert native_chk.detail["dataless_guard"] is True


def test_legacy_175_snapshot_deserializes_and_quarantine_staging_counts_populate(
    tmp_path: Path,
) -> None:
    scan_root = tmp_path / "workspace"
    scan_root.mkdir()
    cfg = DahriConfig(data_dir=tmp_path / "data", w3_diagnostic_roots=[scan_root])
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    broker = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=broker, config=cfg)

    # 1. Legacy SQLite row with mole_version="1.75.0" deserializes cleanly
    legacy_report = {
        "mole_version": "1.75.0",
        "diagnostic_roots": [str(scan_root)],
        "scan_status": "complete",
        "isolated_temp_home_used": True,
        "trash_whitelist_enforced": True,
        "literal_free_bytes": 1000,
        "important_usage_available_bytes": 2000,
        "local_snapshot_names": [],
        "measured_at": datetime.now(UTC).isoformat(),
        "reclaimable_estimate_bytes": 0,
        "candidates": [],
    }
    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO storage_xray_snapshots (
                snapshot_id, mole_version, scan_status, report_json, dry_run_json
            ) VALUES ('xray-legacy', '1.75.0', 'complete', ?, NULL)
            """,
            (json.dumps(legacy_report),),
        )
    adapter = MoleDiagnosticAdapter(platform=platform, db=db, config=cfg)
    loaded = adapter.get_latest_snapshot()
    assert loaded is not None
    assert loaded[0].mole_version == "1.75.0"
    assert loaded[0].quarantine_staged_bytes == 0
    assert loaded[0].quarantine_staged_batch_count == 0

    # 2. Stage & commit a quarantine batch -> MoleScanReport reports staged bytes & batch count
    nm = scan_root / "proj" / "node_modules"
    platform.seed_file(nm, content=b"x" * 4096, is_directory=True)
    built = build_quarantine_plan([str(nm)], platform=platform, policy=broker)
    bid = ledger.stage_batch(built.plan, built.verdict, run_id="RUN-Q-1", trigger_kind="storage_xray")
    ledger.commit_batch(
        bid,
        ApprovalProof(
            actor="user",
            approved_at=datetime.now(UTC),
            plan_id=built.plan.plan_id,
            second_factor_checked=True,
        ),
    )

    rep_staged, _ = adapter.run_storage_xray([scan_root], include_dry_run=False)
    assert rep_staged.quarantine_staged_batch_count == 1
    assert rep_staged.quarantine_staged_bytes == 4096

    # After purging quarantine, staged counters return to 0
    ledger.purge_quarantine(confirm=True, expected_batch_ids=[bid])
    rep_after, _ = adapter.run_storage_xray([scan_root], include_dry_run=False)
    assert rep_after.quarantine_staged_batch_count == 0
    assert rep_after.quarantine_staged_bytes == 0


def test_xcode_labels_populated_on_storage_candidates_and_child_size_entries(
    tmp_path: Path,
) -> None:
    # CoreSimulator Devices/<UUID>/device.plist
    sim_root = tmp_path / "Library" / "Developer" / "CoreSimulator" / "Devices"
    sim_uuid = sim_root / "A1B2C3D4-1111-2222-3333-444455556666"
    sim_uuid.mkdir(parents=True)
    (sim_uuid / "device.plist").write_bytes(
        plistlib.dumps(
            {
                "name": "TheJuso-iPhone16",
                "runtime": "com.apple.CoreSimulator.SimRuntime.iOS-27-2",
            }
        )
    )
    (sim_uuid / "data.bin").write_bytes(b"s" * 8192)

    walk_sim = walk_path_size(sim_root)
    assert walk_sim.status == "complete"
    assert len(walk_sim.top_children) == 1
    assert walk_sim.top_children[0].display_label_ko == "TheJuso-iPhone16 (iOS 27.2)"

    # DerivedData/<Project>-<hash>/info.plist
    dd_root = tmp_path / "Library" / "Developer" / "Xcode" / "DerivedData"
    dd_proj = dd_root / "MyApp-abcdef123456"
    dd_proj.mkdir(parents=True)
    (dd_proj / "info.plist").write_bytes(
        plistlib.dumps({"WorkspacePath": "/Users/alice/dev/SecretRepo/MyCoolApp.xcworkspace"})
    )
    (dd_proj / "build.o").write_bytes(b"o" * 4096)

    walk_dd = walk_path_size(dd_root)
    assert walk_dd.top_children[0].display_label_ko == "MyCoolApp"

    # MoleDiagnosticAdapter also attaches display_label_ko to StorageCandidate
    cfg = DahriConfig(data_dir=tmp_path / "data", w3_diagnostic_roots=[dd_root])
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    adapter = MoleDiagnosticAdapter(
        platform=InMemoryFakePlatformAdapter(),
        db=db,
        config=cfg,
    )
    report, _ = adapter.run_storage_xray([dd_root])
    dd_cand = next(c for c in report.candidates if c.path == str(dd_proj))
    assert dd_cand.display_label_ko == "MyCoolApp"


def test_sf_dataless_guard_in_walk_path_size(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "cloud_dir"
    target.mkdir()
    target_resolved = str(target.resolve())
    orig_lstat = os.lstat

    def _dataless_lstat(path, *args, **kwargs):  # type: ignore[no-untyped-def]
        st = orig_lstat(path, *args, **kwargs)
        if str(path) == target_resolved:
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_dev=st.st_dev,
                st_ino=st.st_ino,
                st_blocks=st.st_blocks,
                st_flags=SF_DATALESS,
            )
        return st

    monkeypatch.setattr(os, "lstat", _dataless_lstat)
    res = walk_path_size(target)
    assert res.status == "unavailable"
    assert res.bytes is None


def test_native_personal_caches_blocks_protected_caches_and_uses_clean_korean_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_mo_subprocess(monkeypatch)

    home = tmp_path.resolve() / "home"
    caches = home / "Library" / "Caches"
    safe_cache = caches / "Homebrew"
    protected_hf = caches / "huggingface"
    protected_pw = caches / "ms-playwright"
    protected_safari = caches / "com.apple.Safari"
    for d in (safe_cache, protected_hf, protected_pw, protected_safari):
        d.mkdir(parents=True)
        (d / "payload.bin").write_bytes(b"p" * 4096)

    monkeypatch.setenv("HOME", str(home))
    cfg = DahriConfig(data_dir=home / ".dahri", w3_diagnostic_roots=[caches])
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    broker = PolicyBroker(platform=platform, config=cfg)

    # Double protection: exclusions.py AND PolicyBroker both block ML/browser/Apple caches
    for p in (protected_hf, protected_pw, protected_safari):
        assert is_protected_cache_path(p) is True
        assert is_reproducible_w3_artifact(p, "directory") is False
        assert broker._is_reproducible_w3_candidate(p, "directory", is_expired_ephemeral=False) is False

    # Native CacheObserver scans cleanly with zero mo calls and zero banned copy
    obs = CacheObserver(
        db,
        runner=FakeCommandRunner(default_result=CmdResult(1, "", "no docker")),
        platform=platform,
    )
    now = datetime(2026, 12, 14, 12, tzinfo=UTC)
    sizes = [100 * 1024**2, 500 * 1024**2]
    call_idx = {"n": 0}

    from dahri_core.steward.sampler import PathWalkResult

    def _fake_walk(path, **kwargs):  # type: ignore[no-untyped-def]
        del path, kwargs
        val = sizes[min(call_idx["n"], len(sizes) - 1)]
        return PathWalkResult(bytes=val, status="complete")

    monkeypatch.setattr("dahri_core.steward.personal_caches.walk_path_size", _fake_walk)

    # First sample establishes baseline
    assert obs.collect(cfg, now, refresh=True) == []
    # Second sample 7 hours later triggers growth group
    call_idx["n"] = 1
    groups = obs.collect(cfg, now + timedelta(hours=7), refresh=True)
    mole_group = next(g for g in groups if g.topic == "mole_growth")
    assert mole_group.label_ko == "시스템·앱 캐시"
    assert [item.path for item in mole_group.items] == [str(safe_cache)]
    for item in mole_group.items:
        assert "Mole" not in item.evidence_ko
        assert "임시 보관" not in item.evidence_ko
        assert "시스템·앱 캐시" in item.evidence_ko
