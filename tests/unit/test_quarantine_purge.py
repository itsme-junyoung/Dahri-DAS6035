"""Unit tests for TransactionalLedger quarantine status, Rule-of-Two purge, and protected caches."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from dahri_core.config import DahriConfig, load_config, write_default_config
from dahri_core.db.connection import Database
from dahri_core.errors import (
    SUBCODE_QUARANTINE_BUSY,
    SUBCODE_QUARANTINE_STALE,
    BatchAlreadyCommittingError,
    UndoConflictError,
    ValidationDahriError,
)
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ApprovalProof,
    MoleScanReport,
)
from dahri_core.storage.exclusions import is_protected_cache_path, is_reproducible_w3_artifact
from dahri_core.storage.quarantine_plan import build_quarantine_plan


def _make_ledger(tmp_path: Path) -> tuple[DahriConfig, Database, InMemoryFakePlatformAdapter, TransactionalLedger]:
    data_dir = tmp_path / "dahri-data"
    diag_root = tmp_path / "workspace"
    diag_root.mkdir(parents=True)
    cfg = DahriConfig.from_data_dir(data_dir).model_copy(
        update={"w3_diagnostic_roots": [diag_root]}
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    broker = PolicyBroker(platform, cfg)
    ledger = TransactionalLedger(db, platform, broker, cfg)
    return cfg, db, platform, ledger


def _stage_and_commit_quarantine(
    cfg: DahriConfig,
    platform: InMemoryFakePlatformAdapter,
    ledger: TransactionalLedger,
    name: str,
) -> str:
    # Use a build_artifact dir directly under diagnostic root
    build_dir = cfg.w3_diagnostic_roots[0] / name / "node_modules"
    build_dir.parent.mkdir(parents=True, exist_ok=True)
    platform.seed_file(build_dir, content=b"x" * 2048, is_directory=True)
    built = build_quarantine_plan([str(build_dir)], platform=platform, policy=ledger.policy)
    plan, verdict = built.plan, built.verdict
    assert verdict.decision != "DENY", verdict.denial_codes
    bid = ledger.stage_batch(plan, verdict, run_id=f"RUN-Q-{name}", trigger_kind="storage_xray")
    res = ledger.commit_batch(
        bid,
        ApprovalProof(
            actor="user",
            approved_at=datetime.now(UTC),
            plan_id=plan.plan_id,
            second_factor_checked=verdict.additional_confirmation_required,
        ),
    )
    assert res.status == "VERIFIED"
    return bid


def test_storage_overview_undo_rejects_redirected_parent(tmp_path):
    cfg, _, platform, ledger = _make_ledger(tmp_path.resolve())
    bid = _stage_and_commit_quarantine(cfg, platform, ledger, "redirect")
    entry, = ledger.get_batch_entries(bid)
    assert ledger.can_restore_quarantine([entry], 1)
    parent = Path(entry.pre_path).parent
    saved = parent.rename(parent.with_name("saved"))
    parent.symlink_to(saved, target_is_directory=True)
    assert not ledger.can_restore_quarantine([entry], 1)
    result = ledger.undo_batch(bid)
    assert result.status == "NEEDS_REVIEW" and result.restored_count == 0
    assert platform.stat_identity(Path(entry.intended_path)).inode == entry.post_inode


def test_restore_preview_rejects_folded_name_collision_on_case_sensitive_disk(tmp_path, monkeypatch):
    import os
    from types import SimpleNamespace

    cfg, _, platform, ledger = _make_ledger(tmp_path.resolve())
    bid = _stage_and_commit_quarantine(cfg, platform, ledger, "project")
    entry, = ledger.get_batch_entries(bid)
    original = Path(entry.pre_path)
    Path(entry.intended_path).mkdir(parents=True)
    # Use the real parent/device checks with a helper stat double.
    ledger.platform = SimpleNamespace(stat_identity=platform.stat_identity)
    assert ledger.can_restore_quarantine([entry], 1)
    # Simulate a case-sensitive listing even on a case-insensitive test volume.
    alternate = original.name.upper()
    platform.seed_file(original.with_name(alternate), is_directory=True)
    listdir = os.listdir
    monkeypatch.setattr(os, "listdir", lambda p: [alternate] if p == original.parent else listdir(p))
    assert not ledger.can_restore_quarantine([entry], 1)


def test_quarantine_purge_rule_of_two_and_undo_invalidation(tmp_path: Path) -> None:
    cfg, db, platform, ledger = _make_ledger(tmp_path)

    # Empty quarantine is idempotent 200 OK
    empty_status = ledger.get_quarantine_status()
    assert empty_status.batch_count == 0
    assert empty_status.staged_bytes == 0
    empty_resp = ledger.purge_quarantine(confirm=True, expected_batch_ids=[])
    assert empty_resp.purged_batch_ids == []
    assert empty_resp.purged_bytes == 0

    # Stage & commit a quarantine batch
    bid = _stage_and_commit_quarantine(cfg, platform, ledger, "proj1")
    status = ledger.get_quarantine_status()
    assert status.batch_ids == [bid]
    assert status.batch_count == 1
    assert status.item_count == 1

    # confirm=False rejected
    with pytest.raises(ValidationDahriError):
        ledger.purge_quarantine(confirm=False, expected_batch_ids=[bid])

    # Stale expected_batch_ids rejected (409 E_QUARANTINE_STALE)
    with pytest.raises(UndoConflictError) as stale_exc:
        ledger.purge_quarantine(confirm=True, expected_batch_ids=["wrong-batch"])
    assert stale_exc.value.details.get("subcode") == SUBCODE_QUARANTINE_STALE

    # Busy COMMITTING/UNDOING batch rejected (409 E_QUARANTINE_BUSY)
    with db.write_transaction() as conn:
        conn.execute("UPDATE action_batches SET status = 'UNDOING' WHERE batch_id = ?", (bid,))
    with pytest.raises(BatchAlreadyCommittingError) as busy_exc:
        ledger.purge_quarantine(confirm=True, expected_batch_ids=[bid])
    assert busy_exc.value.details.get("subcode") == SUBCODE_QUARANTINE_BUSY
    with db.write_transaction() as conn:
        conn.execute("UPDATE action_batches SET status = 'VERIFIED' WHERE batch_id = ?", (bid,))

    # Confirmed purge succeeds, stamps purged_at while preserving status='VERIFIED', and blocks Undo
    purged = ledger.purge_quarantine(confirm=True, expected_batch_ids=[bid])
    assert purged.purged_batch_ids == [bid]
    assert purged.purged_item_count == 1
    assert ledger.get_quarantine_status().batch_count == 0

    with db.read_connection() as conn:
        row = conn.execute("SELECT status, purged_at FROM action_batches WHERE batch_id = ?", (bid,)).fetchone()
        assert row is not None
        assert row["status"] == "VERIFIED"
        assert row["purged_at"] is not None

    with pytest.raises(UndoConflictError) as undo_exc:
        ledger.undo_batch(bid)
    assert "복원 대기함을 비워" in undo_exc.value.message


def test_protected_ml_browser_apple_caches_blocked_in_exclusions_and_broker(tmp_path: Path) -> None:
    cfg, _, platform, ledger = _make_ledger(tmp_path)
    protected_paths = [
        Path.home() / "Library/Caches/huggingface/hub",
        Path.home() / "Library/Caches/ms-playwright/chromium-1234",
        Path.home() / "Library/Caches/com.apple.Safari/WebKitCache",
        Path.home() / "Library/Caches/GeoServices/tiles",
        Path.home() / "Library/Caches/CloudKit/zone",
        Path.home() / "Library/Caches/ollama/blobs",
    ]
    for p in protected_paths:
        assert is_protected_cache_path(p)
        assert not is_reproducible_w3_artifact(p, "directory")
        assert not ledger.policy._is_reproducible_w3_candidate(
            p, "directory", is_expired_ephemeral=False
        )

    # Normal Homebrew cache remains eligible
    brew_cache = Path.home() / "Library/Caches/Homebrew/downloads"
    assert not is_protected_cache_path(brew_cache)
    assert is_reproducible_w3_artifact(brew_cache, "directory")


@pytest.mark.skip(reason="Screenshot organization tests are paused")
def test_steward_proactive_screenshot_care_defaults_false_and_persists(tmp_path: Path) -> None:
    cfg = DahriConfig.from_data_dir(tmp_path / "data")
    assert cfg.steward.proactive_screenshot_care is False
    write_default_config(cfg, overwrite=True)
    loaded = load_config(cfg.data_dir)
    assert loaded.steward.proactive_screenshot_care is False

    enabled_cfg = loaded.model_copy(
        update={"steward": loaded.steward.model_copy(update={"proactive_screenshot_care": True})}
    )
    write_default_config(enabled_cfg, overwrite=True)
    assert load_config(cfg.data_dir).steward.proactive_screenshot_care is True


def test_legacy_mole_version_snapshot_deserializes_cleanly() -> None:
    legacy = MoleScanReport.model_validate(
        {
            "mole_version": "1.75.0",
            "diagnostic_roots": ["/tmp/x"],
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
    )
    assert legacy.mole_version == "1.75.0"
    assert legacy.quarantine_staged_bytes == 0
    assert legacy.quarantine_staged_batch_count == 0


def test_quarantine_staging_skips_dataless_and_symlinks_and_matches_mole_adapter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    from types import SimpleNamespace

    from dahri_core.schemas import ApfsStorageMetrics
    from dahri_core.storage.exclusions import SF_DATALESS
    from dahri_core.storage.mole_adapter import MoleDiagnosticAdapter

    class _RealDiskStubPlatform:
        def probe_storage_metrics(self, volume_path: Path = Path("/"), candidate_paths=()):  # type: ignore[no-untyped-def]
            return ApfsStorageMetrics(
                volume_path=str(volume_path),
                literal_free_bytes=1000,
                important_usage_available_bytes=2000,
                local_snapshot_names=[],
                private_sizes_by_path={},
            )

    data_dir = tmp_path.resolve() / "dahri-data"
    cfg = DahriConfig.from_data_dir(data_dir)
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = _RealDiskStubPlatform()
    broker = PolicyBroker(platform=platform, config=cfg)  # type: ignore[arg-type]
    ledger = TransactionalLedger(db=db, platform=platform, policy=broker, config=cfg)  # type: ignore[arg-type]
    adapter = MoleDiagnosticAdapter(platform=platform, db=db, config=cfg)  # type: ignore[arg-type]

    staged_dir = cfg.quarantine_dir / "b-real" / "e1" / "node_modules"
    staged_dir.mkdir(parents=True)
    real_file = staged_dir / "bundle.js"
    real_file.write_bytes(b"a" * 4096)

    outside_file = tmp_path.resolve() / "outside_huge.bin"
    outside_file.write_bytes(b"z" * 65536)
    (staged_dir / "escape_link").symlink_to(outside_file)

    dataless_staged = cfg.quarantine_dir / "b-real" / "e2" / "cloud.dmg"
    dataless_staged.parent.mkdir(parents=True)
    dataless_staged.write_bytes(b"c" * 16384)
    dataless_real = str(dataless_staged.resolve())

    orig_lstat = os.lstat

    def _patched_lstat(path, *args, **kwargs):  # type: ignore[no-untyped-def]
        st = orig_lstat(path, *args, **kwargs)
        if os.path.abspath(str(path)) == dataless_real:
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_dev=st.st_dev,
                st_ino=st.st_ino,
                st_size=st.st_size,
                st_blocks=st.st_blocks,
                st_flags=SF_DATALESS,
            )
        return st

    monkeypatch.setattr(os, "lstat", _patched_lstat)

    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO action_batches (
                batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                policy_version, model_digest, prompt_hash, approved_by, plan_json, verdict_json
            ) VALUES ('b-real', 'p-real', 'RUN-Q-REAL', 'storage_xray', 'L3', 'VERIFIED',
                      'v1', 'native', 'h', 'user', '{}', '{}')
            """
        )
        for idx, (eid, kind, qpath) in enumerate(
            [("e1", "directory", staged_dir), ("e2", "file", dataless_staged)],
            start=1,
        ):
            conn.execute(
                """
                INSERT INTO undo_ledger (
                    entry_id, batch_id, seq_in_batch, entry_kind, op_kind, state,
                    pre_path, pre_volume_uuid, pre_inode, pre_size_bytes, pre_mtime_ns,
                    intended_path, post_path, intended_tags_json
                ) VALUES (?, 'b-real', ?, ?, 'quarantine_move', 'VERIFIED',
                          ?, 'VOL', ?, 123, 1, ?, ?, '[]')
                """,
                (eid, idx, kind, str(qpath), idx, str(qpath), str(qpath)),
            )

    status = ledger.get_quarantine_status()
    report, _ = adapter.run_storage_xray([], include_dry_run=False)

    assert status.batch_count == 1
    assert status.item_count == 2
    assert status.staged_bytes > 0
    assert status.staged_bytes < 65536  # outside symlink target NOT counted
    assert status.staged_bytes == report.quarantine_staged_bytes
    assert status.batch_count == report.quarantine_staged_batch_count


@pytest.mark.parametrize(("after", "delta"), [(12288, 4096), (8192, 0), (4096, -4096), (None, None)])
def test_quarantine_effect_is_one_signed_observation_across_batches_and_restart(
    tmp_path, monkeypatch, after, delta
):
    cfg, db, platform, ledger = _make_ledger(tmp_path)
    bids = [_stage_and_commit_quarantine(cfg, platform, ledger, name) for name in ("one", "two")]
    assert ledger.get_quarantine_status().last_effect is None
    readings = iter([8192, after])
    with monkeypatch.context() as patch:
        patch.setattr(ledger, "_probe_quarantine_apfs", lambda: (next(readings), True))
        response = ledger.purge_quarantine(confirm=True, expected_batch_ids=bids)

    effect = response.effect
    assert effect.status == "complete" and effect.failed_item_count == 0
    assert effect.purged_item_count == 2 and effect.purged_bytes == 4096
    assert effect.before_free_bytes == 8192 and effect.after_free_bytes == after
    assert effect.delta_bytes == delta and effect.finished_at >= effect.started_at
    assert response.apfs_literal_free_delta_bytes == max(0, delta or 0)
    reopened = TransactionalLedger(Database(cfg.db_path), platform, ledger.policy, cfg)
    assert reopened.purge_quarantine(confirm=True, expected_batch_ids=[]).effect is None
    assert reopened.get_quarantine_status().last_effect == effect
    with db.read_connection() as conn:
        (row,) = conn.execute("SELECT payload_json FROM quarantine_effect").fetchall()
        assert str(tmp_path) not in row[0] and not any(bid in row[0] for bid in bids)


def test_quarantine_effect_preserves_partial_failure_and_stops_retry(tmp_path, monkeypatch):
    cfg, db, platform, ledger = _make_ledger(tmp_path)
    first = _stage_and_commit_quarantine(cfg, platform, ledger, "one")
    second = _stage_and_commit_quarantine(cfg, platform, ledger, "two")
    with db.write_transaction() as conn:
        conn.execute(
            """INSERT INTO mac_care_items (id,kind,scope,payload_json,status,batch_id,updated_at)
               VALUES ('item','project','scope','{}','done',?,datetime('now'))""", (second,)
        )
        conn.execute(
            """INSERT INTO mac_care_rules (id,source_id,scope,days,mode,next_due)
               VALUES ('rule','item','scope',7,'auto',datetime('now'))"""
        )
    remove = ledger._safe_remove_quarantine_entry

    def fail_one(target, root):
        if second in str(target):
            return 4096, False  # a partial directory is not a verified deletion
        return remove(target, root)

    monkeypatch.setattr(ledger, "_safe_remove_quarantine_entry", fail_one)
    result = ledger.purge_quarantine(confirm=True, expected_batch_ids=[first, second])
    assert result.purged_batch_ids == [first]
    assert result.purged_bytes == 2048 and result.purged_item_count == 1
    assert result.effect.status == "partial" and result.effect.failed_item_count == 1
    assert ledger.get_quarantine_status().last_effect == result.effect
    with db.read_connection() as conn:
        row = conn.execute("SELECT status, purged_at FROM action_batches WHERE batch_id=?", (second,)).fetchone()
        assert tuple(row) == ("NEEDS_REVIEW", None)
        assert conn.execute("SELECT enabled FROM mac_care_rules").fetchone()[0] == 1
        assert "비우기" in conn.execute("SELECT message FROM mac_care_items").fetchone()[0]
        entry = conn.execute(
            "SELECT state, failure_reason FROM undo_ledger WHERE batch_id=?", (second,)
        ).fetchone()
        assert entry["state"] == "NEEDS_REVIEW" and entry["failure_reason"]
    with pytest.raises(UndoConflictError):
        ledger.undo_batch(second)
    assert ledger.get_quarantine_status().batch_ids == []

    third = _stage_and_commit_quarantine(cfg, platform, ledger, "three")
    monkeypatch.setattr(ledger, "_safe_remove_quarantine_entry", lambda *_: (0, False))
    failed = ledger.purge_quarantine(confirm=True, expected_batch_ids=[third])
    assert failed.effect.status == "failed" and failed.purged_batch_ids == []
    assert ledger.get_quarantine_status().last_effect == failed.effect


def test_quarantine_effect_ignores_a_different_device_and_undo(tmp_path, monkeypatch):
    cfg, _, platform, ledger = _make_ledger(tmp_path)
    restored = _stage_and_commit_quarantine(cfg, platform, ledger, "restored")
    ledger.undo_batch(restored)
    assert ledger.get_quarantine_status().last_effect is None
    bid = _stage_and_commit_quarantine(cfg, platform, ledger, "different")
    devices = iter((5, 6))
    monkeypatch.setattr(ledger, "_quarantine_device", lambda: next(devices))
    monkeypatch.setattr(ledger, "_probe_quarantine_apfs", lambda: (100, False))
    result = ledger.purge_quarantine(confirm=True, expected_batch_ids=[bid])
    assert result.effect.delta_bytes is None
    assert result.effect.purged_item_count == 1


async def test_quarantine_effect_conversation_reopens_only_the_aggregate(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from dahri_core.conversation.engine import ConversationEngine, ConversationRequest

    cfg, _, platform, ledger = _make_ledger(tmp_path)

    async def ask(message, **kwargs):
        reopened = TransactionalLedger(Database(cfg.db_path), platform, ledger.policy, cfg)
        engine = ConversationEngine(SimpleNamespace(ledger=reopened))
        response = await engine.converse(ConversationRequest(message=message, **kwargs))
        assert response.explained_by == "app" and response.proposal_id is None
        return response.text

    question = "지난번 정리로 공간이 얼마나 늘었어?"
    assert "기록이 없어요" in await ask(question)
    for after, expected in ((2048, "1.0 KiB 늘었어요"), (1024, "변화가 없었어요"),
                            (0, "1.0 KiB 줄었어요"), (None, "확인할 수 없어요")):
        bid = _stage_and_commit_quarantine(cfg, platform, ledger, f"project-{after}")
        readings = iter([1024, after])
        monkeypatch.setattr(ledger, "_probe_quarantine_apfs", lambda readings=readings: (next(readings), False))
        result = ledger.purge_quarantine(confirm=True, expected_batch_ids=[bid])
        answer = await ask(question)
        assert result.effect.finished_at.astimezone().strftime("%H:%M") in answer
        assert "복원 대기함 전체" in answer and "2.0 KiB" in answer and expected in answer
        assert str(tmp_path) not in answer and bid not in answer
        for query in ("복원 대기함 비운 결과 알려 줘", "복원 대기함 다 비웠어?", "복원 대기함 전체 비운 결과 알려 줘"):
            assert await ask(query, care_item_id="other") == answer
        selected = await ask(question, care_item_id="other")
        assert "2.0 KiB" not in selected and "확인할 수 없어요" in selected
        specific = await ask("이 캐시 정리로 얼마나 확보했어?")
        assert "2.0 KiB" not in specific and "확인할 수 없어요" in specific
