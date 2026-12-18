"""File evidence, identity changes and the aggregate-only boundary for agent data."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import PolicyDeniedError
from dahri_core.mcp.server import ReadOnlyMcpService
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ChildSizeEntry,
    MoleDryRunPreview,
    MoleScanReport,
    SampleDetailPayload,
    StorageCandidate,
)
from dahri_core.steward import personal_files
from dahri_core.steward.agent_paths import in_agent_data, overlaps_agent_data
from dahri_core.steward.contracts import RawSample, to_utc_iso
from dahri_core.steward.personal import personal_candidate
from dahri_core.steward.sampler import SubjectSampler, walk_path_size
from dahri_core.steward.store import SqliteStewardStore
from dahri_core.steward.subjects import build_watch_subjects, user_subject_id
from dahri_core.storage.mole_adapter import (
    MoleDiagnosticAdapter,
    discover_nested_w3_artifacts,
)
from dahri_core.storage.quarantine_plan import build_quarantine_plan


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path.resolve() / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    return path


def _batch(
    db: Database,
    files: list[Path],
    plan: str,
    staged: datetime,
    *,
    status: str = "AWAITING_APPROVAL",
) -> None:
    actions = []
    with db.write_transaction() as conn:
        for p in files:
            st = p.stat()
            fid = f"F-{st.st_ino}"
            conn.execute(
                """
                INSERT OR IGNORE INTO files(file_id, inode, volume_uuid, sha256_head64k, current_path,
                    basename_nfc, ext, uttype, size_bytes, mtime_ns)
                VALUES (?, ?, 'testvol', 'digest', ?, ?, ?, 'public.image', ?, ?)
                """,
                (fid, st.st_ino, str(p), p.name, p.suffix, st.st_size, st.st_mtime_ns),
            )
            actions.append(
                {
                    "op": "write_tags",
                    "source_path": str(p),
                    "source_file_id": fid,
                    "expected_volume_uuid": "testvol",
                    "expected_inode": st.st_ino,
                    "expected_size_bytes": st.st_size,
                    "expected_mtime_ns": st.st_mtime_ns,
                }
            )
        conn.execute(
            """
            INSERT INTO action_batches (batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                       policy_version, model_digest, prompt_hash, plan_json, verdict_json, created_at)
            VALUES (?,?,?,'manual','L2',?,'1','local','live',?,'{}',?)
            """,
            (plan, plan, "run", status, json.dumps({"actions": actions}), to_utc_iso(staged)),
        )


@pytest.mark.skip(reason="Screenshot organization tests are paused")
def test_capture_time_needs_timestamp_with_timezone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "Screenshot.png"
    path.write_bytes(b"local fixture")
    output = (
        "kMDItemIsScreenCapture = 1\n"
        "kMDItemLastUsedDate = 2026-12-12 03:14:00 +0000\n"
        "kMDItemContentCreationDate = 2026-12-08 10:12:00"
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda args, **kwargs: subprocess.CompletedProcess(args, 0, stdout=output),
    )
    marked, opened, captured = personal_files._spotlight(path, 0.5)
    assert marked and opened is not None and captured is None
    output += " +0900"
    assert personal_files._spotlight(path, 0.5)[2] == datetime(2026, 12, 8, 1, 12, tzinfo=UTC)
    output = output.replace("Capture = 1", "Capture = (null)")
    assert personal_files._spotlight(path, 0.5)[2] is None


@pytest.mark.skip(reason="Screenshot organization tests are paused")
def test_pending_uses_real_w1_plans_and_old_open_uses_recorded_metadata(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inbox, done = home / "inbox", home / "organized"
    inbox.mkdir()
    done.mkdir()
    config = DahriConfig(
        data_dir=home / "state", w1_managed_roots=[inbox], canonical_destinations={"archive": done}
    )
    db = Database(home / "state.sqlite3")
    db.apply_migrations()
    now = datetime.now(UTC)
    old = now - timedelta(days=4)
    source = home / "fixture.png"
    source.write_bytes(b"copied file fixture")
    names = [
        "Screenshot 1.png",
        "Screen Shot 2.png",
        "화면 캡처 3.png",
        "notes.pdf",
        "Screenshot 5.png",
        "diagram.png",
        "Screenshot 7.png",
        "Screenshot 8.png",
    ]
    paths = [inbox / name for name in names]
    for path in paths:
        shutil.copyfile(source, path)
    _batch(db, paths[:4], "first", old)
    _batch(
        db, paths[:4], "mixed", now
    )  # Re-staging the unchanged pending files does not reset their age.
    _batch(db, paths[4:5], "classified", old, status="VERIFIED")
    _batch(db, paths[5:6], "ordinary", old)
    _batch(db, paths[6:7], "fresh", now)
    _batch(db, paths[7:8], "rejected", old, status="REJECTED")
    moved = paths[4].rename(done / "회의.png")
    with db.write_transaction() as conn:
        conn.execute(
            "UPDATE files SET current_path=?, basename_nfc=? WHERE current_path=?",
            (str(moved), moved.name, str(paths[4])),
        )
    reads = {moved: now - timedelta(days=45), paths[0]: now - timedelta(days=1)}
    monkeypatch.setattr(
        personal_files, "_spotlight", lambda p, timeout: (False, reads.get(p), None)
    )
    platform = InMemoryFakePlatformAdapter(volume_uuid="testvol")
    platform.seed_file(inbox, is_directory=True)
    platform.seed_file(done, is_directory=True)

    def groups(*, review: str | None = None):
        return {
            g.topic: g
            for g in personal_files.screenshot_groups(
                db,
                config,
                now,
                platform=platform,
                review_subject=review,
            )
        }

    emitted = groups()
    pending = emitted["screenshots_pending"]
    assert {i.label for i in pending.items} == set(names[:3])
    assert {i.plan_id for i in pending.items} == {"mixed"}
    assert all("계획 전체 4개" in i.evidence_ko for i in pending.items)
    assert pending.subject_id != emitted["screenshots_last_open"].subject_id
    [last] = emitted["screenshots_last_open"].items
    assert (
        last.path == str(moved) and last.plan_id is None and "macOS 마지막 열기" in last.evidence_ko
    )
    payload = personal_candidate(pending).payload.model_dump_json()
    assert all(re.fullmatch("[0-9a-f]{64}", i.key) for i in pending.items)
    assert all(name not in payload for name in names) and str(inbox) not in payload
    paths[2].unlink()
    paths[2].write_bytes(b"replacement")
    assert "screenshots_pending" not in groups()
    survivors = groups(review=pending.subject_id)["screenshots_pending"].items
    assert {i.key for i in survivors} == {i.key for i in pending.items if i.label != paths[2].name}
    assert (
        personal_files.screenshot_groups(
            db, config.model_copy(update={"w1_managed_roots": []}), now, platform=platform
        )
        == []
    )


def test_seven_agent_homes_and_xdg_data_are_aggregate_only(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ordinary = home / "workspace"
    ordinary.mkdir()
    xdg = ordinary / "data"
    xdg.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg))
    monkeypatch.setenv("CODEX_HOME", str(home))  # A broad override cannot enroll the home.
    suffixes = ("claude", "codex", "gemini", "t3", "opencode", "paperclip", "hermes")
    agent_roots = [home / ("." + s) for s in suffixes] + [xdg / "opencode"]
    for root in agent_roots:
        (root / "private-session-title" / "node_modules").mkdir(parents=True)
        (root / "private-session-title" / "node_modules" / "run.md").write_bytes(b"x" * 65_536)
    alias = ordinary / "shortcut"
    alias.symlink_to(home / ".claude", target_is_directory=True)
    config = DahriConfig(
        data_dir=home / "state",
        w1_managed_roots=[ordinary, alias],
        w3_diagnostic_roots=[xdg / "opencode", xdg / "opencode/private-session-title"],
    )
    subjects = build_watch_subjects(config, docker_present=False, home=home)
    agents = [s for s in subjects if s.subject_id.startswith("path:agent_")]
    assert {s.path for s in agents} == set(agent_roots)
    sampler = SubjectSampler(home=home)
    for agent in agents:
        record = sampler.sample_subject(agent)
        assert record.status == "complete" and record.bytes >= 65_536
        assert not record.detail.top_children and not agent.recipe_ids
    outer = next(s for s in subjects if s.path == ordinary)
    assert (sampler.sample_subject(outer).bytes or 0) < 65_536
    assert not [s for s in subjects if s.subject_id == user_subject_id(alias)]
    assert in_agent_data(alias / "private-session-title") and overlaps_agent_data(xdg)
    assert not in_agent_data(home / ".codex-project")
    external = home.parent / "other-drive" / "state"
    external.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(external))
    assert in_agent_data(external / "history")
    assert all(s.path != external for s in build_watch_subjects(config, docker_present=False))
    enrolled = config.model_copy(update={"w3_diagnostic_roots": [external.parent]})
    assert any(
        s.path == external and s.recipe_ids == ()
        for s in build_watch_subjects(enrolled, docker_present=False)
    )
    discovered, handoffs = discover_nested_w3_artifacts(
        ordinary, sacred_fences=config.sacred_fences
    )
    assert discovered == [] and handoffs == set()
    platform = InMemoryFakePlatformAdapter()
    broker = PolicyBroker(platform, config)
    for candidate in (alias / "private-session-title/node_modules", xdg, agent_roots[0]):
        with pytest.raises(PolicyDeniedError):
            broker.check_recipe_path_scope([str(candidate)])
        with pytest.raises(PolicyDeniedError):
            build_quarantine_plan([str(candidate)], platform=platform, policy=broker)


def test_older_names_stay_out_of_store_mcp_and_cached_xray(home: Path) -> None:
    private = home / ".hermes"
    secret = private / "private-session-title"
    secret.mkdir(parents=True)
    db = Database(home / "test.sqlite3")
    db.apply_migrations()
    config = DahriConfig(data_dir=home / "state")
    store = SqliteStewardStore(db)
    now = datetime.now(UTC)
    child = ChildSizeEntry(name=secret.name, path=str(secret), bytes=256)
    old_id = user_subject_id(private)
    store.record_samples(
        [
            RawSample(
                "old",
                old_id,
                to_utc_iso(now),
                256,
                "complete",
                "path_walk",
                SampleDetailPayload(top_children=[child]),
            )
        ]
    )
    candidate = StorageCandidate(
        path=str(secret),
        entry_kind="directory",
        logical_bytes=256,
        private_footprint_bytes=None,
        category="pkg_cache",
        excluded=False,
    )
    report = MoleScanReport(
        mole_version="1",
        diagnostic_roots=[str(secret)],
        scan_status="complete",
        trash_whitelist_enforced=True,
        literal_free_bytes=256,
        important_usage_available_bytes=None,
        local_snapshot_names=[],
        measured_at=now,
        reclaimable_estimate_bytes=256,
        candidates=[candidate],
        warnings_ko=[f"{secret} 측정"],
        configured_roots=[str(secret)],
    )
    dry = MoleDryRunPreview(item_count=1, estimated_bytes=256, paths=[str(secret) + "  # 256B"])
    with db.write_transaction() as conn:
        conn.execute(
            "INSERT INTO storage_xray_snapshots(snapshot_id,mole_version,scan_status,report_json,dry_run_json) VALUES ('s','1','complete',?,?)",
            (report.model_dump_json(), dry.model_dump_json()),
        )
        conn.execute(
            """
            INSERT INTO steward_insights(id,kind,subject_id,fingerprint,severity,created_at,payload_json,status)
            VALUES('legacy','growth_spike',?,'legacy','info',?,?,'new')
            """,
            (
                old_id,
                to_utc_iso(now),
                json.dumps(
                    {
                        "top_children": [child.model_dump()],
                        "subject_label_ko": secret.name,
                        "recipe_id": "path_quarantine",
                    }
                ),
            ),
        )
    assert not store.latest_samples()[old_id].detail.top_children
    insight = store.get_insight("legacy")
    assert (
        insight
        and secret.name not in insight.model_dump_json()
        and insight.recommended_recipe_id is None
    )
    service = ReadOnlyMcpService(db, config)
    assert secret.name not in json.dumps(service.dahri_get_storage_trends(), ensure_ascii=False)
    cached = service.dahri_get_storage_xray()
    assert (
        secret.name not in json.dumps(cached)
        and cached["report"]["reclaimable_estimate_bytes"] == 0
    )
    adapter = MoleDiagnosticAdapter(
        platform=InMemoryFakePlatformAdapter(), db=db, config=config
    )
    safe = adapter.get_latest_snapshot()
    assert safe and safe[0].candidates == []


def test_agent_totals_resume_next_tick_and_only_completed_bytes_enter_history(home: Path) -> None:
    root = home / ".gemini"
    root.mkdir()
    for i in range(9):
        (root / f"private-title-{i}").write_bytes(os.urandom(5_000))
    os.link(root / "private-title-0", root / "another-link")
    # A resume in the middle of a directory preserves both its offset and hardlink accounting.
    config = DahriConfig(data_dir=home / "state", w1_managed_roots=[])
    sampler = SubjectSampler(home=home, path_max_entries=2, low_power_probe=lambda: False)
    sid = "path:agent_gemini"
    start = datetime.now(UTC)
    recent = {s.subject_id: start for s in sampler.list_subjects(config)}
    del recent[sid]
    received = []
    for tick in range(8):
        now = start + timedelta(minutes=tick)
        samples = sampler.sample_due(config, now_utc=now, last_sampled_by_subject=recent)
        received.extend(s for s in samples if s.subject_id == sid)
        if received:
            break
        # A nearly recent observation cannot make an unfinished scan wait for its hourly cadence.
        recent[sid] = now
    assert tick >= 4 and len(received) == 1
    assert received[0].status == "complete"
    assert received[0].bytes == walk_path_size(root).bytes
    assert received[0].detail.top_children == []

    assert not [
        s
        for s in sampler.sample_due(
            config, now_utc=now, last_sampled_by_subject={**recent, sid: now}
        )
        if s.subject_id == sid
    ]
    sampler.sample_subject(next(s for s in sampler.list_subjects(config) if s.subject_id == sid))
    sampler.discard_agent_progress()
    assert not [
        s
        for s in sampler.sample_due(
            config, now_utc=now, last_sampled_by_subject={**recent, sid: now}
        )
        if s.subject_id == sid
    ]


@pytest.mark.skip(reason="Screenshot organization tests are paused")
@pytest.mark.usefixtures("enable_screenshots")
def test_screenshot_only_root_filters_mixed_desktop(tmp_path: Path) -> None:
    from dahri_core.config import load_config, write_default_config

    root = tmp_path.resolve() / "Desktop"
    root.mkdir()
    cfg = DahriConfig(data_dir=tmp_path / "data", w1_managed_roots=[root], w1_screenshot_only_roots=[root])
    write_default_config(cfg)
    cfg = load_config(cfg.data_dir)
    screenshot = root / "스크린샷 2026-12-09.png"
    screenshot.touch()
    link = root / "Screenshot 1.png"
    link.symlink_to(screenshot)
    assert personal_files.allowed_capture_scope(screenshot, cfg)
    for p in [link, root / "invoice.png", root / "Screenshot.pdf", root / "code" / "Screenshot 1.png"]:
        assert not personal_files.allowed_capture_scope(p, cfg)
    assert personal_files.allowed_capture_scope(root.parent / "other.png", cfg)
    assert not any(s.path == root for s in build_watch_subjects(cfg, docker_present=False))
