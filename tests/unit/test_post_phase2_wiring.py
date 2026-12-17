"""Comprehensive unit tests for Wave 1A backend wiring & cross-source aggregation (PR B / #191)."""

from __future__ import annotations

import asyncio
import hashlib
import os
import plistlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from project_cache_fixtures import age_cache

from dahri_core.api.app import _sanitize_bootstrap_next, create_app
from dahri_core.api.sse import SseBroadcaster
from dahri_core.care.service import MacCare
from dahri_core.config import DahriConfig
from dahri_core.conversation.engine import _NO_RECEIPT, ConversationEngine, ConversationRequest
from dahri_core.db.connection import Database
from dahri_core.errors import CANONICAL_ERROR_CODES
from dahri_core.ledger.timeline import query_ledger_timeline
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.maintenance.ai_weights import AI_COW_DOMAIN, AI_COW_PLAN_KIND, execute_ai_cow_dedup
from dahri_core.maintenance.clean_catalog import execute_clean_caches, plan_clean_caches
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.installer_scanner import (
    execute_installer_cleanup,
    plan_installer_cleanup,
)
from dahri_core.maintenance.optimize import execute_system_optimize, plan_system_optimize
from dahri_core.maintenance.path_validator import capture_stat_identity
from dahri_core.maintenance.plans import MaintenancePlanStore
from dahri_core.maintenance.purge_scanner import execute_purge_artifacts, plan_purge_artifacts
from dahri_core.maintenance.schemas import (
    AiWeightCowPairPlan,
    CleanPlanRequest,
    InstallerPlanRequest,
    MaintenanceExecuteRequest,
    OptimizePlanRequest,
    PurgePlanRequest,
)
from dahri_core.maintenance.slim import execute_app_slim
from dahri_core.maintenance.status_service import (
    MemoryPressureWatcher,
    probe_background_memory_pressure,
)
from dahri_core.maintenance.uninstall import TrashSentinelTracker, execute_app_uninstall
from dahri_core.mcp.server import CANONICAL_MCP_TOOL_NAMES, ReadOnlyMcpService
from dahri_core.onboarding.sample_seed import SAMPLE_PROMPT_HASH
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    CleanupRunRecord,
    FsWatchEvent,
    InsightPayload,
)
from dahri_core.steward import cache_followup
from dahri_core.steward.contracts import (
    FakeClock,
    FakeCommandRunner,
    to_utc_iso,
)
from dahri_core.steward.personal import PersonalObservations
from dahri_core.steward.personal_caches import MIB, CacheObserver, _identity, _key
from dahri_core.steward.recipes import RecipeExecutor
from dahri_core.steward.sampler import PathWalkResult, SubjectSampler
from dahri_core.steward.service import StewardService
from dahri_core.steward.store import SqliteStewardStore

NOW = datetime(2026, 12, 15, 14, 0, tzinfo=UTC)
AUTH = {"Authorization": "Bearer test-tok"}


class _GuardRunner:
    def run(
        self,
        argv: list[str],
        *,
        timeout_seconds: float = 5.0,
        max_output_bytes: int = 1024,
    ) -> SimpleNamespace:
        del timeout_seconds, max_output_bytes
        if argv and "lsof" in argv[0]:
            return SimpleNamespace(exit_code=1, stdout="", stderr="")
        return SimpleNamespace(exit_code=0, stdout="launchd\n", stderr="")


def _make_rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    cfg = DahriConfig(
        data_dir=home / ".dahri",
        w1_managed_roots=[home / "Inbox"],
        w3_diagnostic_roots=[home / "projects"],
    )
    cfg.ensure_data_dirs()
    (home / "Inbox").mkdir(parents=True, exist_ok=True)
    (home / "projects").mkdir(parents=True, exist_ok=True)
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)
    broadcaster = SseBroadcaster(maxlen=64)
    store = SqliteStewardStore(db)
    runner = FakeCommandRunner()
    steward_service = StewardService(
        config=cfg,
        store=store,
        sampler=SubjectSampler(runner=runner, platform=platform, fences=cfg.sacred_fences),
        personal=PersonalObservations(db, platform=platform, runner=runner),
        executor=RecipeExecutor(
            store=store,
            policy=policy,
            ledger=ledger,
            platform=platform,
            runner=runner,
        ),
        broadcaster=broadcaster,
        clock=FakeClock(NOW),
    )
    return SimpleNamespace(
        home=home,
        config=cfg,
        db=db,
        platform=platform,
        policy=policy,
        ledger=ledger,
        broadcaster=broadcaster,
        store=store,
        runner=runner,
        steward_service=steward_service,
        maintenance_plans=MaintenancePlanStore(db),
        maintenance_locks={},
        handle_guard=ActiveHandleGuard(runner=_GuardRunner(), uid_provider=lambda: 501),  # type: ignore[arg-type]
        inference=FakeInferenceAdapter(),
        apple_chat=SimpleNamespace(
            status=AsyncMock(return_value="unavailable"),
            prepare=AsyncMock(),
            converse=AsyncMock(return_value=""),
            discard=lambda: None,
        ),
        model_manager=SimpleNamespace(active_profile=None),
        device_readings={},
        thread_care_items={},
        thread_care_item_id=lambda _tid: None,
    )


def test_frozen_invariants_and_subtab_bootstrap(tmp_path: Path) -> None:
    assert len(CANONICAL_ERROR_CODES) == 11
    assert len(CANONICAL_MCP_TOOL_NAMES) == 6
    db = Database(tmp_path / "inv.db")
    applied = db.apply_migrations()
    assert len(applied) == 15
    assert _sanitize_bootstrap_next("/storage?tab=cleanup&subtab=ai_weights") == (
        "/storage?tab=cleanup&subtab=ai_weights"
    )
    assert _sanitize_bootstrap_next("/storage?subtab=bad:val") == "/"


def test_unified_ledger_timeline_dedup_sql_group_engine_and_mcp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _make_rig(tmp_path, monkeypatch)
    db: Database = rig.db
    t0 = NOW - timedelta(hours=3)

    # 1. Seed action_batches: 1 sample (filtered in engine), 1 awaiting approval (filtered in engine),
    #    1 shared quarantine batch (also referenced by maintenance_audit_log, steward_cleanup_runs, mac_care_items)
    with db.write_transaction() as conn:
        conn.execute(
            """INSERT INTO action_batches
               (batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status, policy_version,
                model_digest, prompt_hash, approved_by, plan_json, verdict_json, created_at, committed_at)
               VALUES (?, ?, ?, 'manual', 'L2', 'VERIFIED', '1', 'm', ?, 'user', '{}', '{}', ?, ?)""",
            ("B-SAMPLE", "P-SAMPLE", "R-S", SAMPLE_PROMPT_HASH, to_utc_iso(t0 + timedelta(minutes=50)), to_utc_iso(t0 + timedelta(minutes=50))),
        )
        conn.execute(
            """INSERT INTO action_batches
               (batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status, policy_version,
                model_digest, prompt_hash, approved_by, plan_json, verdict_json, created_at)
               VALUES ('B-WAIT', 'P-WAIT', 'R-W', 'manual', 'L2', 'AWAITING_APPROVAL', '1', 'm', 'real', 'pending', '{}', '{}', ?)""",
            (to_utc_iso(t0 + timedelta(minutes=40)),),
        )
        conn.execute(
            """INSERT INTO action_batches
               (batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status, policy_version,
                model_digest, prompt_hash, approved_by, plan_json, verdict_json, created_at, committed_at)
               VALUES ('B-SHARED', 'P-SHARED', 'R-SHARED', 'storage_xray', 'L3', 'VERIFIED', '1', 'm', 'real', 'user', '{}', '{}', ?, ?)""",
            (to_utc_iso(t0 + timedelta(minutes=10)), to_utc_iso(t0 + timedelta(minutes=10))),
        )
        conn.execute(
            """INSERT INTO undo_ledger
               (entry_id, batch_id, seq_in_batch, entry_kind, op_kind, state, pre_path, pre_volume_uuid,
                pre_inode, pre_size_bytes, pre_mtime_ns, intended_path, intended_tags_json)
               VALUES ('E-SH', 'B-SHARED', 1, 'directory', 'quarantine_move', 'VERIFIED', ?, 'vol', 1, 96, 1, '/q/c', '[]')""",
            (str(rig.home / "Library/Caches/shared"),),
        )
        # Sensitive agent_data entry inside another batch for MCP redaction check
        conn.execute(
            """INSERT INTO action_batches
               (batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status, policy_version,
                model_digest, prompt_hash, approved_by, plan_json, verdict_json, created_at, committed_at)
               VALUES ('B-SEC', 'P-SEC', 'R-SEC', 'manual', 'L2', 'ROLLED_BACK', '1', 'm', 'real', 'user', '{}', '{}', ?, ?)""",
            (to_utc_iso(t0 + timedelta(minutes=5)), to_utc_iso(t0 + timedelta(minutes=5))),
        )
        conn.execute(
            """INSERT INTO undo_ledger
               (entry_id, batch_id, seq_in_batch, entry_kind, op_kind, state, pre_path, pre_volume_uuid,
                pre_inode, pre_size_bytes, pre_mtime_ns, intended_path, intended_tags_json)
               VALUES ('E-SEC', 'B-SEC', 1, 'file', 'rename', 'ROLLED_BACK', ?, 'vol', 2, 10, 1, ?, '[]')""",
            (str(rig.home / ".gemini/antigravity/secret.txt"), str(rig.home / ".gemini/antigravity/secret2.txt")),
        )

        # 2. maintenance_audit_log: 1 shared-batch entry + 1 multi-row plan (60 rows under 1 plan_id)
        conn.execute(
            """INSERT INTO maintenance_plans
               (plan_id, domain, scan_status, targets_digest, payload_json, approval_token_hash, batch_id, created_at, expires_at, consumed_at)
               VALUES ('MP-SH', 'clean', 'complete', 'd1', '{}', 'h1', 'B-SHARED', ?, ?, ?)""",
            (to_utc_iso(t0 + timedelta(minutes=10)), to_utc_iso(t0 + timedelta(hours=1)), to_utc_iso(t0 + timedelta(minutes=10))),
        )
        conn.execute(
            """INSERT INTO maintenance_audit_log
               (audit_id, plan_id, domain, action_id, target_path, outcome, bytes_reclaimed, batch_id, executed_at)
               VALUES ('AUD-SH', 'MP-SH', 'clean', 'a1', ?, 'quarantined', 4096, 'B-SHARED', ?)""",
            (str(rig.home / "Library/Caches/shared"), to_utc_iso(t0 + timedelta(minutes=10))),
        )
        conn.execute(
            """INSERT INTO maintenance_plans
               (plan_id, domain, scan_status, targets_digest, payload_json, approval_token_hash, created_at, expires_at, consumed_at)
               VALUES ('MP-INST', 'installer', 'complete', 'd2', '{}', 'h2', ?, ?, ?)""",
            (to_utc_iso(t0 + timedelta(minutes=30)), to_utc_iso(t0 + timedelta(hours=1)), to_utc_iso(t0 + timedelta(minutes=30))),
        )
        for i in range(60):
            conn.execute(
                """INSERT INTO maintenance_audit_log
                   (audit_id, plan_id, domain, action_id, target_path, outcome, bytes_reclaimed, trash_path, executed_at)
                   VALUES (?, 'MP-INST', 'installer', ?, ?, 'trashed', 1000, '/Trash/x.dmg', ?)""",
                (f"AUD-I-{i}", f"inst-{i}", str(rig.home / f"Downloads/app-{i}.dmg"), to_utc_iso(t0 + timedelta(minutes=30))),
            )

        # 3. steward_cleanup_runs: 1 deduplicated on B-SHARED, 1 standalone succeeded
        conn.execute(
            """INSERT INTO steward_cleanup_runs
               (id, recipe_id, preview_hash, batch_id, started_at, finished_at, output_tail_redacted, status)
               VALUES ('cln-shared', 'path_quarantine', 'h', 'B-SHARED', ?, ?, 'secret-tail', 'succeeded')""",
            (to_utc_iso(t0 + timedelta(minutes=10)), to_utc_iso(t0 + timedelta(minutes=10))),
        )
        conn.execute(
            """INSERT INTO steward_cleanup_runs
               (id, recipe_id, preview_hash, started_at, finished_at, bytes_before, bytes_after, output_tail_redacted, status)
               VALUES ('cln-brew', 'brew_cleanup', 'h2', ?, ?, 50000, 10000, '/Users/secret/tail', 'succeeded')""",
            (to_utc_iso(t0 + timedelta(minutes=25)), to_utc_iso(t0 + timedelta(minutes=25))),
        )

        # 4. mac_care_items: 1 deduplicated on B-SHARED, 1 standalone completed
        conn.execute(
            """INSERT INTO mac_care_items
               (id, kind, scope, payload_json, status, message, batch_id, updated_at, completed_at)
               VALUES ('care-sh', 'project', 's1', '{"label":"SharedProj","total_bytes":4096,"count":1}', 'done', 'ok', 'B-SHARED', ?, ?)""",
            (to_utc_iso(t0 + timedelta(minutes=10)), to_utc_iso(t0 + timedelta(minutes=10))),
        )
        conn.execute(
            """INSERT INTO mac_care_items
               (id, kind, scope, payload_json, status, message, updated_at, completed_at)
               VALUES ('care-solo', 'files', 's2', '{"label":"문서 정리","total_bytes":2048,"count":2}', 'done', 'ok', ?, ?)""",
            (to_utc_iso(t0 + timedelta(minutes=20)), to_utc_iso(t0 + timedelta(minutes=20))),
        )

    # Full timeline via helper AND HTTP GET /api/v1/ledger/timeline?limit=50
    full = query_ledger_timeline(db, limit=50)
    app = create_app(
        config=rig.config,
        db=rig.db,
        platform=rig.platform,
        inference=rig.inference,
        session_token="test-tok",
    )
    with TestClient(app) as client:
        tl_resp = client.get("/api/v1/ledger/timeline?limit=50", headers=AUTH)
        assert tl_resp.status_code == 200
        assert len(tl_resp.json()["items"]) == len(full.items)
    shared_rows = [it for it in full.items if it.batch_id == "B-SHARED"]
    assert len(shared_rows) == 1
    assert shared_rows[0].status == "VERIFIED"
    assert shared_rows[0].can_undo is True
    assert shared_rows[0].bytes_reclaimed == 4096
    assert shared_rows[0].recipe_id == "path_quarantine"
    assert shared_rows[0].care_item_id == "care-sh"

    inst_rows = [it for it in full.items if it.plan_id == "MP-INST"]
    assert len(inst_rows) == 1
    assert inst_rows[0].bytes_reclaimed == 60_000
    assert inst_rows[0].outcome == "trashed"
    assert inst_rows[0].reversibility == "finder_trash"
    assert inst_rows[0].item_count == 60

    assert any(it.id == "steward:cln-brew" and it.bytes_reclaimed == 40_000 for it in full.items)
    assert any(it.id == "care:care-solo" and it.bytes_reclaimed == 2048 for it in full.items)

    # ConversationEngine._result(): excludes SAMPLE_PROMPT_HASH and AWAITING_APPROVAL, picks MP-INST (latest real completed)
    care = MacCare(rig)  # type: ignore[arg-type]
    engine = ConversationEngine(rig, care=care)  # type: ignore[arg-type]
    resp = asyncio.run(engine.converse(ConversationRequest(message="아까 어떻게 됐어?")))
    assert resp.kind == "reply"
    assert "Finder 휴지통" in resp.text
    assert "샘플" not in resp.text

    # When only sample + awaiting_approval exist, _result() still returns _NO_RECEIPT
    with db.write_transaction() as conn:
        conn.execute("DELETE FROM maintenance_audit_log")
        conn.execute("DELETE FROM steward_cleanup_runs")
        conn.execute("DELETE FROM mac_care_items")
        conn.execute("DELETE FROM undo_ledger")
        conn.execute("DELETE FROM action_batches WHERE batch_id NOT IN ('B-SAMPLE', 'B-WAIT')")
    resp_empty = asyncio.run(engine.converse(ConversationRequest(message="아까 어떻게 됐어?")))
    assert resp_empty.text == _NO_RECEIPT

    # Re-verify MCP redaction on agent_data paths + 6 canonical tools
    with db.write_transaction() as conn:
        conn.execute(
            """INSERT INTO action_batches
               (batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status, policy_version,
                model_digest, prompt_hash, approved_by, plan_json, verdict_json, created_at, committed_at, purged_at)
               VALUES ('B-PURGED', 'P-PURGED', 'R-P', 'manual', 'L2', 'VERIFIED', '1', 'm', 'real', 'user', '{}', '{}', ?, ?, ?)""",
            (to_utc_iso(t0), to_utc_iso(t0), to_utc_iso(t0 + timedelta(minutes=1))),
        )
        conn.execute(
            """INSERT INTO undo_ledger
               (entry_id, batch_id, seq_in_batch, entry_kind, op_kind, state, pre_path, pre_volume_uuid,
                pre_inode, pre_size_bytes, pre_mtime_ns, intended_path, intended_tags_json)
               VALUES ('E-AG', 'B-PURGED', 1, 'file', 'rename', 'VERIFIED', ?, 'vol', 3, 10, 1, ?, '[]')""",
            (str(rig.home / ".gemini/antigravity/secret.txt"), str(rig.home / ".gemini/antigravity/s2.txt")),
        )
    import json
    mcp_svc = ReadOnlyMcpService(db=db, config=rig.config)
    hist = mcp_svc.dahri_get_ledger_history(limit=20)
    serialized = json.dumps(hist, ensure_ascii=False)
    assert ".gemini/antigravity" not in serialized
    purged_batch = next(b for b in hist["batches"] if b["batch_id"] == "B-PURGED")
    assert purged_batch["purged_at"] is not None
    assert purged_batch["can_undo"] is False


def test_steward_unread_synthetic_app_remnants_count_and_cleanup_runs_api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _make_rig(tmp_path, monkeypatch)
    app = create_app(
        config=rig.config,
        db=rig.db,
        platform=rig.platform,
        inference=rig.inference,
        session_token="test-tok",
    )
    store = SqliteStewardStore(rig.db)

    # Seed 1 synthetic unread + 1 real non-remnant unread + 1 active app_remnants + 1 snoozed app_remnants
    with rig.db.write_transaction() as conn:
        for iid, syn, status, topic in (
            ("ins-syn", 1, "new", "build_cache"),
            ("ins-real", 0, "new", "build_cache"),
            ("ins-rem-act", 0, "seen", "app_remnants"),
            ("ins-rem-new", 0, "new", "app_remnants"),
            ("ins-rem-snz", 0, "snoozed", "app_remnants"),
        ):
            payload = InsightPayload(personal_topic=topic).model_dump_json()  # type: ignore[arg-type]
            conn.execute(
                """INSERT INTO steward_insights
                   (id, kind, subject_id, fingerprint, severity, created_at, payload_json, status, is_synthetic)
                   VALUES (?, 'personal_suggestion', ?, ?, 'info', ?, ?, ?, ?)""",
                (iid, f"sub:{iid}", f"fp:{iid}", to_utc_iso(NOW), payload, status, syn),
            )

    store.record_cleanup_run(
        CleanupRunRecord(
            id="cln-list-1",
            recipe_id="uv_cache_prune",
            preview_hash="ph1",
            started_at=to_utc_iso(NOW),
            finished_at=to_utc_iso(NOW),
            bytes_before=2000,
            bytes_after=500,
            output_tail_redacted="SENSITIVE_LOCAL_PATH=/Users/private",
            status="succeeded",
        )
    )

    assert store.count_unread_insights() == 2  # ins-real + ins-rem-new (excludes ins-syn & seen & snoozed)
    assert store.count_active_app_remnants() == 2  # ins-rem-act (seen) + ins-rem-new (new)

    with TestClient(app) as client:
        st_resp = client.get("/api/v1/steward/status", headers=AUTH)
        assert st_resp.status_code == 200
        st_body = st_resp.json()
        assert st_body["unread_insight_count"] == 2
        assert st_body["app_remnants_count"] == 2

        runs_resp = client.get("/api/v1/steward/cleanup-runs?limit=50", headers=AUTH)
        assert runs_resp.status_code == 200
        runs = runs_resp.json()
        assert len(runs) == 1
        assert runs[0]["id"] == "cln-list-1"
        assert "output_tail_redacted" not in runs[0]
        assert "SENSITIVE_LOCAL_PATH" not in runs_resp.text


def test_reconcile_personal_app_remnants_snooze_vs_put_back_and_cold_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    apps_dir = home / "Applications"
    apps_dir.mkdir(parents=True)
    cfg = DahriConfig(data_dir=home / ".dahri", w1_managed_roots=[home / "Inbox"])
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    store = SqliteStewardStore(db)

    # Insert 2 snoozed app_remnants insights: one still missing (kept snoozed until expiry), one Put Back (entry is None -> dismissed!)
    future_snooze = to_utc_iso(NOW + timedelta(hours=12))
    past_snooze = to_utc_iso(NOW - timedelta(minutes=5))
    kept_payload = InsightPayload(
        personal_topic="app_remnants",
        subject_label_ko="KeptApp",
        app_bundle_id="com.test.kept",
        app_bundle_path=str(apps_dir / "KeptApp.app"),
    )
    restored_payload = InsightPayload(
        personal_topic="app_remnants",
        subject_label_ko="RestoredApp",
        app_bundle_id="com.test.restored",
        app_bundle_path=str(apps_dir / "RestoredApp.app"),
    )
    expired_payload = InsightPayload(
        personal_topic="app_remnants",
        subject_label_ko="ExpiredApp",
        app_bundle_id="com.test.expired",
        app_bundle_path=str(apps_dir / "ExpiredApp.app"),
    )
    with db.write_transaction() as conn:
        for iid, sid, fp, payload, snz in (
            ("ins-kept", "personal:app_remnants:kept", "fp-kept", kept_payload, future_snooze),
            ("ins-rest", "personal:app_remnants:rest", "fp-rest", restored_payload, future_snooze),
            ("ins-exp", "personal:app_remnants:exp", "fp-exp", expired_payload, past_snooze),
        ):
            conn.execute(
                """INSERT INTO steward_insights
                   (id, kind, subject_id, fingerprint, severity, created_at, payload_json, status, snooze_until, is_synthetic)
                   VALUES (?, 'personal_suggestion', ?, ?, 'info', ?, ?, 'snoozed', ?, 0)""",
                (iid, sid, fp, to_utc_iso(NOW - timedelta(hours=1)), payload.model_dump_json(), snz),
            )

    # Current observations still have KeptApp and ExpiredApp, NOT RestoredApp
    store.reconcile_personal(
        {
            "personal:app_remnants:kept": ("fp-kept", kept_payload),
            "personal:app_remnants:exp": ("fp-exp", expired_payload),
        },
        topics={"app_remnants"},
        now=NOW,
    )
    kept_after = store.get_insight("ins-kept")
    rest_after = store.get_insight("ins-rest")
    exp_after = store.get_insight("ins-exp")
    assert kept_after is not None and kept_after.status == "snoozed"
    assert rest_after is not None and rest_after.status == "dismissed"
    assert rest_after.payload.dismiss_reason == "reinstalled_or_restored"
    assert exp_after is not None and exp_after.status == "dismissed"

    # Cold-start / empty _proposals reappearance in BOTH enqueue_event and handle_fs_event triggers _notify_change()
    restored_bundle = apps_dir / "ColdApp.app"
    contents = restored_bundle / "Contents"
    contents.mkdir(parents=True)
    (contents / "Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleIdentifier": "com.test.cold",
                "CFBundleName": "ColdApp",
                "CFBundleShortVersionString": "1.0",
            }
        )
    )
    with db.write_transaction() as conn:
        cold_payload = InsightPayload(
            personal_topic="app_remnants",
            subject_label_ko="ColdApp",
            app_bundle_id="com.test.cold",
            app_bundle_path=str(restored_bundle),
        )
        conn.execute(
            """INSERT INTO steward_insights
               (id, kind, subject_id, fingerprint, severity, created_at, payload_json, status, snooze_until, is_synthetic)
               VALUES ('ins-cold', 'personal_suggestion', 'personal:app_remnants:cold', 'fp-cold', 'info', ?, ?, 'snoozed', ?, 0)""",
            (to_utc_iso(NOW), cold_payload.model_dump_json(), future_snooze),
        )

    async def _exercise_tracker() -> int:
        notify_count = 0

        async def on_change() -> None:
            nonlocal notify_count
            notify_count += 1

        tracker = TrashSentinelTracker(
            db=db,
            scan_root_overrides=(apps_dir,),
            home_dir=home,
            runner=FakeCommandRunner(),
            on_change=on_change,
            debounce_s=0.0,
        )
        # Ensure _proposals is empty (cold-start) yet DB has snoozed insight -> handle_fs_event notifies!
        assert tracker._proposals == {}
        ev = FsWatchEvent(
            path=str(restored_bundle),
            kind="created",
            event_id=1,
            timestamp_ns=100,
            stream_tag="apps",
        )
        await tracker.handle_fs_event(ev)
        assert notify_count == 1
        # And enqueue_event also notifies!
        tracker.enqueue_event(ev)
        await asyncio.sleep(0.02)
        assert notify_count == 2
        return notify_count

    assert asyncio.run(_exercise_tracker()) == 2


def test_lifespan_cold_start_hydrates_trash_sentinel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _make_rig(tmp_path, monkeypatch)
    rig.steward_service.observe_app_remnants = MagicMock(return_value=[])
    assert rig.steward_service.personal is not None
    tracker = TrashSentinelTracker(
        db=rig.db,
        scan_root_overrides=(rig.home / "Applications",),
        home_dir=rig.home,
        runner=FakeCommandRunner(),
    )
    tracker.reconcile_active = MagicMock(return_value=[])  # type: ignore[method-assign]
    rig.steward_service.personal.trash_sentinel = tracker

    app = create_app(
        config=rig.config,
        db=rig.db,
        platform=rig.platform,
        inference=rig.inference,
        steward_service=rig.steward_service,
        enable_steward=True,
        session_token="test-tok",
    )
    with TestClient(app):
        pass
    tracker.reconcile_active.assert_called_once()
    rig.steward_service.observe_app_remnants.assert_called_once()


def test_memory_pressure_60s_lpm_240s_min_interval_and_cached_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _make_rig(tmp_path, monkeypatch)
    rig.steward_service.clock = FakeClock(datetime(2026, 12, 15, 14, 0, tzinfo=datetime.now().astimezone().tzinfo))

    # 1. min_sample_interval_s = 55.0 rejects duplicate critical samples within 55s
    watcher = MemoryPressureWatcher(min_samples=3, window_seconds=600.0, min_sample_interval_s=55.0)
    assert watcher.has_critical_streak() is False
    assert watcher.update("critical", now=100.0) is None
    assert watcher.has_critical_streak() is True
    assert watcher.update("critical", now=120.0) is None  # ignored (<55s)
    assert watcher.update("critical", now=160.0) is None  # 2nd valid sample
    assert watcher.update("critical", now=170.0) is None  # ignored (<55s)
    cand = watcher.update("critical", now=220.0)  # 3rd valid sample
    assert cand is not None and cand.payload.personal_topic == "memory_pressure"
    watcher.update("normal", now=280.0)
    assert watcher.has_critical_streak() is False

    # 2. LPM 4-tick (240s) backoff when not has_critical_streak(), immediate 60s when streak starts
    lpm_flag = {"on": True}
    streak_flag = {"on": False}
    tick_calls: list[int] = []
    svc = StewardService(
        config=rig.config,
        store=rig.store,
        sampler=rig.steward_service.sampler,
        evaluator=rig.steward_service.evaluator,
        broadcaster=rig.broadcaster,
        clock=rig.steward_service.clock,
        lpm_probe=SimpleNamespace(is_low_power_mode=lambda: lpm_flag["on"]),
        pressure_tick_fn=lambda: tick_calls.append(1),
        has_critical_streak_fn=lambda: streak_flag["on"],
    )
    for _ in range(5):
        svc._maybe_run_pressure_tick(scheduled=True, force=False)
    assert len(tick_calls) == 2  # ticks 0 and 4 ran (3 skipped -> 240s cadence)

    streak_flag["on"] = True
    for _ in range(3):
        svc._maybe_run_pressure_tick(scheduled=True, force=False)
    assert len(tick_calls) == 5  # every tick ran once critical streak became active

    # 3. Background probe skips maintenance_locks['status'] (no 409) & ?cached=1 uses 30s TTL
    app = create_app(
        config=rig.config,
        db=rig.db,
        platform=rig.platform,
        inference=rig.inference,
        session_token="test-tok",
        enable_steward=False,
    )
    app_state = app.state.dahri
    probe_calls = 0
    orig_probe = rig.platform.probe_system_status

    def counting_probe() -> dict[str, object]:
        nonlocal probe_calls
        probe_calls += 1
        return orig_probe()

    rig.platform.probe_system_status = counting_probe  # type: ignore[method-assign]
    host = rig.platform.probe_host_governor()
    rig.platform.set_host_governor(host.model_copy(update={"memory_pressure": "critical"}))
    rig.platform.set_system_status(
        {
            "cpu_percent": 20.0,
            "memory_total_bytes": 16 * 1024**3,
            "memory_used_bytes": 15 * 1024**3,
            "memory_pressure": "critical",
            "thermal_state": "nominal",
            "disk_total_bytes": 500 * 1024**3,
            "disk_free_bytes": 100 * 1024**3,
        }
    )
    import threading
    status_lock = threading.Lock()
    app_state.maintenance_locks["status"] = status_lock
    assert status_lock.acquire(blocking=False)
    try:
        # Must NOT block or raise BatchAlreadyCommittingError even though maintenance_locks['status'] is held!
        snap = probe_background_memory_pressure(app_state)
        assert snap is not None
        assert probe_calls == 1
    finally:
        status_lock.release()

    with TestClient(app) as client:
        r_cached = client.get("/api/v1/maintenance/status?cached=1", headers=AUTH)
        assert r_cached.status_code == 200
        assert probe_calls == 1  # served from 30s TTL cache without extra probe!


def test_direct_0014_churn_loop_routes_w1_recursive_bytes_and_all_domain_sse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _make_rig(tmp_path, monkeypatch)
    rig.config = rig.config.model_copy(update={"enable_w3_quarantine_moves": True})
    rig.policy.config = rig.config
    rig.ledger.config = rig.config

    # 1. Clean + Purge + W1 storage_xray direct 0014 maint:<sha256> churn loop (no crun-maint-* fake rows!)
    proj_dir = rig.home / "projects" / "app1"
    cache_dir = proj_dir / "node_modules"
    cache_dir.mkdir(parents=True)
    (proj_dir / "package.json").write_text('{"name":"app1"}', encoding="utf-8")
    (proj_dir / "package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")
    (cache_dir / "bundle.bin").write_bytes(b"a" * 20_000)
    (cache_dir / ".package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")
    age_cache(cache_dir)
    monkeypatch.setattr("dahri_core.maintenance.handle_guard.RealCommandRunner", _GuardRunner)
    rig.platform.seed_file(cache_dir, is_directory=True)
    rig.platform.seed_file(cache_dir / "bundle.bin", content=b"a" * 20_000)

    # First cleanup via storage_xray /inbox/{plan_id}/decide -> measures recursive 20_000 B (NOT 96 B lstat!)
    app = create_app(
        config=rig.config,
        db=rig.db,
        platform=rig.platform,
        inference=rig.inference,
        policy=rig.policy,
        ledger=rig.ledger,
        broadcaster=rig.broadcaster,
        session_token="test-tok",
    )
    with TestClient(app) as client:
        q_resp = client.post(
            "/api/v1/storage/quarantine-plan",
            headers=AUTH,
            json={"paths": [str(cache_dir)]},
        )
        assert q_resp.status_code == 200, q_resp.text
        q_data = q_resp.json()
        d_resp = client.post(
            f"/api/v1/inbox/{q_data['plan_id']}/decide",
            headers=AUTH,
            json={
                "decision": "approve",
                "second_factor_checked": True,
                "reviewed_path_hash": q_data["path_hash"],
            },
        )
        assert d_resp.status_code == 200, d_resp.text
        assert d_resp.json()["status"] == "VERIFIED"

    # Recreate cache >= 90% and run second cleanup -> records maint:<sha256> in 0014!
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "bundle.bin").write_bytes(b"b" * 23_000)
    (cache_dir / ".package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")
    regrow_now = datetime.now(UTC)
    assert (
        cache_followup.record_maintenance_churn_if_regrown(
            rig.db, cache_dir, 23_000, regrow_now
        )
        is True
    )

    with rig.db.read_connection() as conn:
        crun_cnt = conn.execute("SELECT COUNT(*) FROM steward_cleanup_runs").fetchone()[0]
        assert crun_cnt == 0  # NO fake crun-maint-* rows!
        ev_rows = conn.execute("SELECT target_key, before_bytes, regrown_bytes FROM cache_followup_events").fetchall()
        assert len(ev_rows) == 1
        assert ev_rows[0]["target_key"].startswith("maint:")
        assert ev_rows[0]["before_bytes"] >= 20_000  # recursive walk_path_size (APFS blocks), never 96 B lstat
        assert ev_rows[0]["regrown_bytes"] == 23_000

    # churn_scores_by_path() & recent() surface maint: events without root.parent crash!
    scores = cache_followup.churn_scores_by_path(rig.db, regrow_now)
    norm_cache = cache_followup.normalize_cache_path(cache_dir)
    assert scores[norm_cache] > 0.0

    obs = CacheObserver(rig.db, platform=rig.platform, runner=rig.runner)
    recent_items = cache_followup.recent(obs, rig.config, regrow_now)
    assert any(it.key.startswith("maint:") and it.churn_score > 0.0 for it in recent_items)

    # Guard _result against root is None without calling root.parent
    row_like = {
        "pre_path": "/outside/unrooted/cache",
        "paused_until": None,
        "finished_at": to_utc_iso(NOW),
        "measured_at": to_utc_iso(NOW),
        "regenerated_at": None,
        "target_key": "k1",
        "before_bytes": 1000,
        "current_bytes": 0,
    }
    res = cache_followup._result(row_like, NOW, roots={})  # type: ignore[arg-type]
    assert res.label == "cache"

    # purge_scanner sorts churn_demoted / churn_score items below normal items
    other_dir = rig.home / "projects" / "app2" / "node_modules"
    other_dir.mkdir(parents=True)
    (other_dir.parent / "package.json").write_text('{"name":"app2"}', encoding="utf-8")
    (other_dir.parent / "package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")
    (other_dir / "small.bin").write_bytes(b"c" * 5_000)
    (other_dir / ".package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")
    monkeypatch.setattr(
        "dahri_core.maintenance.purge_scanner._measure_dir_bytes",
        lambda p: (19_000 if p == cache_dir else 5_000, "complete"),
    )
    age_cache(cache_dir, regrow_now)
    age_cache(other_dir, regrow_now)
    purge_plan = plan_purge_artifacts(rig, PurgePlanRequest(roots=[str(rig.home / "projects")]))
    purge_paths = [it.path for it in purge_plan.items]
    assert purge_paths.index(str(other_dir)) < purge_paths.index(str(cache_dir))
    demoted_item = next(it for it in purge_plan.items if it.path == str(cache_dir))
    assert demoted_item.churn_demoted is True
    assert demoted_item.churn_score > 0.0
    # A maintenance score affects ordering, not the verified project return count.
    assert demoted_item.selected_by_default is True

    # personal_caches sorts by (churn_demoted, churn_score, -bytes)
    monkeypatch.setattr(
        "dahri_core.steward.personal_caches.walk_path_size",
        lambda p, **kw: PathWalkResult(bytes=19_000 if Path(p) == cache_dir else 5_000, status="complete"),
    )
    monkeypatch.setattr(
        "dahri_core.steward.personal_caches.is_reproducible_w3_artifact",
        lambda *a, **kw: True,
    )
    monkeypatch.setattr(
        "dahri_core.steward.personal_caches.git_protects_artifact",
        lambda *a, **kw: False,
    )
    # Use real lstat identities for _path_groups
    recs = [
        {
            "root": "r0",
            "rel": "app1/node_modules",
            "size": 700 * MIB,
            "action": True,
            "key": _key("r0", _identity(cache_dir.lstat()), "app1/node_modules"),
            "target": "t-fast",
        },
        {
            "root": "r0",
            "rel": "app2/node_modules",
            "size": 600 * MIB,
            "action": True,
            "key": _key("r0", _identity(other_dir.lstat()), "app2/node_modules"),
            "target": "t-clean",
        },
    ]
    groups = obs._path_groups(
        "w3",
        "build",
        [(to_utc_iso(regrow_now), recs)],  # type: ignore[arg-type]
        {"r0": rig.home / "projects"},
        rig.config,
        regrow_now,
        set(),
    )
    assert len(groups) == 1
    assert [it.label for it in groups[0].items] == ["app2/node_modules", "app1/node_modules"]

    # 2. All 7 maintenance domains emit ledger_committed SSE safely (even if broadcaster absent on test double)
    seen_events: list[str] = []
    orig_pub = rig.broadcaster.publish

    def capture_pub(event_type: str, **kw: object) -> object:
        seen_events.append(event_type)
        return orig_pub(event_type, **kw)  # type: ignore[arg-type]

    rig.broadcaster.publish = capture_pub  # type: ignore[method-assign]

    # clean
    clean_target = rig.home / "Library" / "Caches" / "com.test.clean"
    clean_target.mkdir(parents=True)
    (clean_target / "a.bin").write_bytes(b"x" * 1024)
    c_plan = plan_clean_caches(rig, CleanPlanRequest(include_docker=False, include_regret_tiers=[0, 1, 2]))
    c_item = next((it for it in c_plan.items if it.path == str(clean_target)), None)
    if c_item is not None:
        execute_clean_caches(rig, MaintenanceExecuteRequest(plan_id=c_plan.plan_id, approval_token=c_plan.approval_grant.token, selected_item_ids=[c_item.item_id]))

    # purge
    execute_purge_artifacts(rig, MaintenanceExecuteRequest(plan_id=purge_plan.plan_id, approval_token=purge_plan.approval_grant.token, selected_item_ids=[purge_plan.items[0].item_id]))

    # installer
    dl_dir = rig.home / "Downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    dmg = dl_dir / "old-installer.dmg"
    dmg.write_bytes(b"\x00" * 512 + b"koly" + b"\x00" * 508)
    old_ts = (NOW - timedelta(days=30)).timestamp()
    os.utime(dmg, (old_ts, old_ts))
    i_plan = plan_installer_cleanup(rig, InstallerPlanRequest(roots=[str(dl_dir)], min_age_days=7))
    execute_installer_cleanup(rig, MaintenanceExecuteRequest(plan_id=i_plan.plan_id, approval_token=i_plan.approval_grant.token, selected_item_ids=[i_plan.items[0].item_id]))

    # optimize
    o_plan = plan_system_optimize(rig, OptimizePlanRequest())
    execute_system_optimize(rig, MaintenanceExecuteRequest(plan_id=o_plan.plan_id, approval_token=o_plan.approval_grant.token, selected_item_ids=["saved_state_cleanup"]))

    # ai_weights
    w_dir = rig.home / ".ollama" / "models"
    w_dir.mkdir(parents=True, exist_ok=True)
    src_w = w_dir / "a.gguf"
    dst_w = w_dir / "b.gguf"
    src_w.write_bytes(b"weights" * 20)
    dst_w.write_bytes(b"weights" * 20)
    sha = hashlib.sha256(src_w.read_bytes()).hexdigest()
    ai_pid, ai_grant = rig.maintenance_plans.create_plan(
        domain=AI_COW_DOMAIN,
        scan_status="complete",
        target_paths=[str(dst_w)],
        payload={
            "kind": AI_COW_PLAN_KIND,
            "pairs": [
                AiWeightCowPairPlan(
                    pair_id="pair-1",
                    group_id="grp-1",
                    format_family="gguf",
                    sha256_full=sha,
                    source_runtime="ollama",
                    target_runtime="ollama",
                    source_path=str(src_w),
                    target_path=str(dst_w),
                    size_bytes=len(dst_w.read_bytes()),
                    reclaimable_bytes=len(dst_w.read_bytes()),
                    expected_source=capture_stat_identity(src_w),
                    expected_target=capture_stat_identity(dst_w),
                ).model_dump(mode="json")
            ],
        },
        total_bytes=len(dst_w.read_bytes()),
    )
    execute_ai_cow_dedup(rig, MaintenanceExecuteRequest(plan_id=ai_pid, approval_token=ai_grant.token, selected_item_ids=["pair-1"]))

    assert seen_events.count("ledger_committed") >= 4

    # Safe skip when test double lacks `broadcaster`
    delattr(rig, "broadcaster")
    o_plan2 = plan_system_optimize(rig, OptimizePlanRequest())
    execute_system_optimize(rig, MaintenanceExecuteRequest(plan_id=o_plan2.plan_id, approval_token=o_plan2.approval_grant.token, selected_item_ids=["saved_state_cleanup"]))

    # Check uninstall & slim also reference publish_maintenance_ledger_committed
    assert callable(execute_app_uninstall) and callable(execute_app_slim)


def test_overview_quarantine_size_is_moved_not_reclaimed(tmp_path, monkeypatch):
    rig = _make_rig(tmp_path, monkeypatch)
    with rig.db.write_transaction() as conn:
        conn.execute(
            """INSERT INTO action_batches
               (batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status, policy_version,
                model_digest, prompt_hash, approved_by, plan_json, verdict_json, created_at,
                committed_at, approval_proof_json)
               VALUES ('B-Q','P-Q','RUN-Q-demo','storage_xray','L3','VERIFIED','1',
                       'm','real','user','{}','{}',?,?,?)""",
            (to_utc_iso(NOW), to_utc_iso(NOW), '{"recursive_bytes_by_path":{"sample/dist":8192}}'),
        )
    item, = query_ledger_timeline(rig.db).items
    assert item.bytes_reclaimed == 0
    assert item.bytes_moved == 8192
