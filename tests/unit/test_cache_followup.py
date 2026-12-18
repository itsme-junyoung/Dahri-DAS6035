"""Project identity and ledger boundaries for cache follow-ups."""

from datetime import UTC, datetime, timedelta

import pytest
from project_cache_fixtures import age_cache

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import ValidationDahriError
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import CleanupRunRecord
from dahri_core.steward import cache_followup as follow
from dahri_core.steward import contracts
from dahri_core.steward.contracts import FakeCommandRunner, to_utc_iso
from dahri_core.steward.personal_caches import MIB, CacheObserver
from dahri_core.steward.sampler import PathWalkResult

NOW = datetime(2026, 12, 11, 12, tzinfo=UTC)


@pytest.fixture
def moved(tmp_path, monkeypatch):
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(contracts, "resolve_local_docker_host", lambda: None)
    root = home / "projects"
    path = root / "pkg" / "node_modules"
    path.mkdir(parents=True)
    age_cache(path, NOW)
    config = DahriConfig(data_dir=home / ".dahri", w3_diagnostic_roots=[root])
    db = Database(config.db_path)
    db.apply_migrations()
    obs = CacheObserver(db, platform=InMemoryFakePlatformAdapter(), runner=FakeCommandRunner())
    sample = {"bytes": 600 * MIB, "status": "complete"}
    monkeypatch.setattr("dahri_core.steward.personal_caches.walk_path_size",
                        lambda *a, **kw: PathWalkResult(**sample))
    group, = obs.collect(config, NOW, refresh=True)
    before = follow.capture(obs, config, [str(path)], NOW)
    assert len(before) == 1
    inode = path.lstat().st_ino
    path.rename(home / "held")
    stamp = to_utc_iso(NOW)
    with db.write_transaction() as conn:
        conn.execute("""INSERT INTO action_batches
            (batch_id,plan_id,run_id,trigger_kind,autonomy_tier,status,policy_version,model_digest,
             prompt_hash,approved_by,plan_json,verdict_json)
            VALUES ('b','p','RUN-S-r','storage_xray','L3','VERIFIED','v','steward-static-recipe',
                    'h','user','{}','{}')""")
        conn.execute("""INSERT INTO undo_ledger
            (entry_id,batch_id,seq_in_batch,entry_kind,op_kind,state,pre_path,pre_volume_uuid,
             pre_inode,pre_size_bytes,pre_mtime_ns,intended_path,intended_tags_json)
            VALUES ('e','b',1,'directory','quarantine_move','VERIFIED',?,'volume',?,12,1,?,'[]')""",
                     (str(path), inode, str(home / "held")))
        conn.execute("""INSERT INTO steward_cleanup_runs
            (id,recipe_id,preview_hash,batch_id,started_at,finished_at,status)
            VALUES ('r','path_quarantine','hash','b',?,?,'succeeded')""", (stamp, stamp))
    run = CleanupRunRecord(id="r", batch_id="b", recipe_id="path_quarantine", preview_hash="hash",
                           started_at=stamp, finished_at=stamp, status="succeeded")
    follow.record(obs, config, run, before)
    initial, = follow.recent(obs, config, NOW)
    assert initial.current_bytes == 0 and initial.before_bytes == 600 * MIB
    return obs, config, path, sample, group.subject_id, initial.key


def test_regeneration_pause_still_measures_and_undo_stops_tracking(moved):
    obs, config, path, sample, _, key = moved
    path.mkdir()
    age_cache(path, NOW)
    sample.update(bytes=540 * MIB, status="partial")
    invalid = set()
    assert not obs.collect(config, NOW + timedelta(hours=1), refresh=True, invalid_topics=invalid)
    assert "build_cache" in invalid
    assert follow.recent(obs, config, NOW)[0].current_bytes == 0
    with pytest.raises(ValidationDahriError):
        follow.set_paused(obs, config, NOW, key, True)
    sample.update(status="complete")
    at = NOW + timedelta(days=7)
    group, = obs.collect(config, at, refresh=True)
    assert group.current_bytes == sample["bytes"]
    row = follow.set_paused(obs, config, at, key, True)
    assert row.regenerated_at == to_utc_iso(at)
    assert row.paused_until == to_utc_iso(at + timedelta(days=30))
    assert not obs.collect(config, at, refresh=False)
    follow.set_paused(obs, config, at, key, False)
    assert obs.collect(config, at, refresh=False) == [group]
    follow.set_paused(obs, config, at, key, True)
    sample.update(bytes=800 * MIB)
    assert not obs.collect(config, at + timedelta(days=1), refresh=True)
    assert follow.recent(obs, config, at + timedelta(days=1))[0].current_bytes == 800 * MIB
    assert obs.collect(config, at + timedelta(days=30), refresh=True)
    with obs.db.write_transaction() as conn:
        conn.execute("UPDATE undo_ledger SET state='ROLLED_BACK'")
    assert not follow.recent(obs, config, at)
    with pytest.raises(ValidationDahriError):
        follow.set_paused(obs, config, at, key, True)


def test_replaced_project_is_distinct_and_late_return_is_not_regeneration(moved):
    obs, config, path, _, _, key = moved
    path.mkdir()
    age_cache(path, NOW)
    at = NOW + timedelta(days=7, seconds=1)
    obs.collect(config, at, refresh=True)
    assert follow.recent(obs, config, at)[0].regenerated_at is None
    path.parent.rename(path.parent.with_name("old"))
    path.mkdir(parents=True)
    assert not follow.recent(obs, config, at)
    with pytest.raises(ValidationDahriError):
        follow.set_paused(obs, config, at, key, True)


def test_due_subject_rechecks_only_its_own_small_remainder(moved):
    obs, config, path, sample, subject, _ = moved
    path.mkdir()
    age_cache(path, NOW)
    sample.update(bytes=64 * MIB)
    at = NOW + timedelta(minutes=1)
    assert not obs.collect(config, at, refresh=True, followup_subjects={"different"})
    group, = obs.collect(config, at, refresh=True, followup_subjects={subject})
    assert group.current_bytes == 64 * MIB
    disconnected = config.model_copy(update={"w3_diagnostic_roots": []})
    follow.disconnect(obs.db, obs, disconnected)
    assert not follow.recent(obs, config, at)


def test_pausing_keeps_the_other_suggestion_and_excludes_only_this_path(moved):
    from dahri_core.schemas import InsightPayload
    from dahri_core.steward.personal import personal_candidate

    obs, config, path, _, _, key = moved
    path.mkdir()
    age_cache(path, NOW)
    other = path.parent / ".next"
    other.mkdir()
    age_cache(other, NOW)
    at = NOW + timedelta(hours=1)
    group, = obs.collect(config, at, refresh=True)
    assert len(group.items) == 2
    candidate = personal_candidate(group)
    with obs.db.write_transaction() as conn:
        conn.execute("""INSERT INTO steward_insights
            (id,kind,subject_id,fingerprint,severity,created_at,payload_json,status)
            VALUES ('i','personal_suggestion',?,?,'info',?,?,'new')""",
                     (candidate.subject_id, candidate.fingerprint, to_utc_iso(at),
                      candidate.payload.model_dump_json()))
    follow.set_paused(obs, config, at, key, True)
    remaining, = obs.collect(config, at, refresh=False)
    assert [item.path for item in remaining.items] == [str(other)]
    with obs.db.read_connection() as conn:
        row = conn.execute("SELECT status,payload_json FROM steward_insights WHERE id='i'").fetchone()
    payload = InsightPayload.model_validate_json(row["payload_json"])
    assert row["status"] == "new" and payload.item_keys == [remaining.items[0].key]
    assert payload.current_bytes == 600 * MIB


def test_multi_run_churn_score_velocity_and_90d_ttl_pruning(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from dahri_core.api.app import create_app
    from dahri_core.schemas import ChildSizeEntry, SampleDetailPayload
    from dahri_core.steward.contracts import RawSample
    from dahri_core.steward.sampler import TOP_CHILDREN_MAX
    from dahri_core.steward.store import SqliteStewardStore

    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(contracts, "resolve_local_docker_host", lambda: None)

    root = home / "projects"
    fast_cache = root / "fast-app" / "node_modules"
    slow_cache = root / "slow-app" / "node_modules"
    fast_cache.mkdir(parents=True)
    slow_cache.mkdir(parents=True)

    config = DahriConfig.from_data_dir(home / ".dahri").model_copy(
        update={"w3_diagnostic_roots": [root]}
    )
    db = Database(config.db_path)
    db.apply_migrations()
    obs = CacheObserver(db, platform=InMemoryFakePlatformAdapter(), runner=FakeCommandRunner())

    # 1. Pure compute_churn_score velocity & count monotonicity
    assert follow.compute_churn_score([], NOW) == 0.0
    slow_1 = follow.compute_churn_score([(96.0, to_utc_iso(NOW - timedelta(days=5)))], NOW)
    fast_1 = follow.compute_churn_score([(12.0, to_utc_iso(NOW - timedelta(days=5)))], NOW)
    fast_2 = follow.compute_churn_score(
        [
            (12.0, to_utc_iso(NOW - timedelta(days=2))),
            (20.0, to_utc_iso(NOW - timedelta(days=10))),
        ],
        NOW,
    )
    fast_3 = follow.compute_churn_score(
        [
            (8.0, to_utc_iso(NOW - timedelta(days=1))),
            (16.0, to_utc_iso(NOW - timedelta(days=8))),
            (24.0, to_utc_iso(NOW - timedelta(days=20))),
        ],
        NOW,
    )
    assert 0.0 < slow_1 < fast_1 < fast_2 < fast_3 <= 1.0
    assert fast_3 == 1.0

    # 2. Multi-run observe inserts append-only cache_followup_events and prunes >90d
    monkeypatch.setattr(
        "dahri_core.steward.personal_caches.walk_path_size",
        lambda *a, **kw: PathWalkResult(bytes=600 * MIB, status="complete"),
    )
    obs.collect(config, NOW, refresh=True)
    before = follow.capture(obs, config, [str(fast_cache)], NOW)
    assert len(before) == 1
    inode1 = fast_cache.lstat().st_ino
    fast_cache.rename(home / "held-fast-1")
    stamp0 = to_utc_iso(NOW)
    with db.write_transaction() as conn:
        conn.execute(
            """INSERT INTO action_batches
               (batch_id,plan_id,run_id,trigger_kind,autonomy_tier,status,policy_version,model_digest,
                prompt_hash,approved_by,plan_json,verdict_json)
               VALUES ('b1','p1','RUN-S-1','storage_xray','L3','VERIFIED','v','steward-static-recipe',
                       'h','user','{}','{}')"""
        )
        conn.execute(
            """INSERT INTO undo_ledger
               (entry_id,batch_id,seq_in_batch,entry_kind,op_kind,state,pre_path,pre_volume_uuid,
                pre_inode,pre_size_bytes,pre_mtime_ns,intended_path,intended_tags_json)
               VALUES ('e1','b1',1,'directory','quarantine_move','VERIFIED',?,'volume',?,12,1,?,'[]')""",
            (str(fast_cache), inode1, str(home / "held-fast-1")),
        )
        conn.execute(
            """INSERT INTO steward_cleanup_runs
               (id,recipe_id,preview_hash,batch_id,started_at,finished_at,status)
               VALUES ('r1','path_quarantine','hash','b1',?,?,'succeeded')""",
            (stamp0, stamp0),
        )
        # Seed a >90d stale event that must be pruned on next observe
        conn.execute(
            """INSERT INTO cache_followup_events
               (id, target_key, subject_id, before_bytes, regrown_bytes, hours_to_regrow, detected_at)
               VALUES ('stale-91d', 'old-key', 'sub-old', 100, 100, 5.0, ?)""",
            (to_utc_iso(NOW - timedelta(days=91)),),
        )
    follow.record(
        obs,
        config,
        CleanupRunRecord(
            id="r1",
            batch_id="b1",
            recipe_id="path_quarantine",
            preview_hash="hash",
            started_at=stamp0,
            finished_at=stamp0,
            status="succeeded",
        ),
        before,
    )

    # Regrow within 10 hours (<48h velocity)
    fast_cache.mkdir(parents=True)
    at_10h = NOW + timedelta(hours=10)
    obs.collect(config, at_10h, refresh=True)
    rows = follow.recent(obs, config, at_10h)
    assert len(rows) == 1
    assert rows[0].churn_score == pytest.approx(0.6)

    with db.read_connection() as conn:
        stale_row = conn.execute(
            "SELECT 1 FROM cache_followup_events WHERE id='stale-91d'"
        ).fetchone()
        assert stale_row is None
        ev_count = conn.execute(
            "SELECT COUNT(*) FROM cache_followup_events WHERE target_key=?",
            (rows[0].key,),
        ).fetchone()[0]
        assert ev_count == 1

    # API /api/v1/steward/cache-followups returns churn_score
    app = create_app(platform=InMemoryFakePlatformAdapter(), config=config, session_token="tok")
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer tok"
        resp = client.get("/api/v1/steward/cache-followups")
        assert resp.status_code == 200
        payload = resp.json()
        assert len(payload) == 1
        assert payload[0]["churn_score"] == pytest.approx(0.6)

    # TOP_CHILDREN_MAX == 15 with path:agent_* privacy masking preserved
    assert TOP_CHILDREN_MAX == 15
    store = SqliteStewardStore(db)
    children_16 = [
        ChildSizeEntry(name=f"c{i:02d}", path=f"/tmp/c{i:02d}", bytes=(20 - i) * 100)
        for i in range(16)
    ]
    agent_dir = home / ".claude"
    agent_dir.mkdir(parents=True, exist_ok=True)
    store.record_samples(
        [
            RawSample(
                id="smp-top15",
                subject_id="path:w3_test",
                measured_at=to_utc_iso(at_10h),
                bytes=10_000,
                status="complete",
                method="path_walk",
                detail=SampleDetailPayload(top_children=children_16[:15]),
            ),
            RawSample(
                id="smp-agent-masked",
                subject_id="path:agent_claude",
                measured_at=to_utc_iso(at_10h),
                bytes=5_000,
                status="complete",
                method="path_walk",
                detail=SampleDetailPayload(
                    top_children=[ChildSizeEntry(name="secret", path=str(agent_dir / "secret"), bytes=5000)]
                ),
            ),
        ]
    )
    latest = store.latest_samples()
    assert len(latest["path:w3_test"].detail.top_children) == 15
    assert latest["path:agent_claude"].detail.top_children == []


def test_repeat_evidence_tracks_distinct_verified_moves_after_restart(moved):
    obs, config, path, _, _, key = moved
    path.mkdir()
    age_cache(path, NOW)
    first = NOW + timedelta(days=5)
    obs.collect(config, first, refresh=True)
    obs.collect(config, first + timedelta(hours=1), refresh=True)
    assert follow.recent(obs, config, first)[0].regrowth_count_30d == 1

    before = follow.capture(obs, config, [str(path)], first + timedelta(hours=1))
    assert len(before) == 1
    path.rename(path.parents[2] / "held-again")
    stamp = to_utc_iso(first + timedelta(hours=2))
    with obs.db.write_transaction() as conn:
        conn.execute("""INSERT INTO action_batches
            (batch_id,plan_id,run_id,trigger_kind,autonomy_tier,status,policy_version,model_digest,
             prompt_hash,approved_by,plan_json,verdict_json)
            SELECT 'b2','p2','RUN-S-r2',trigger_kind,autonomy_tier,status,policy_version,model_digest,
             prompt_hash,approved_by,plan_json,verdict_json FROM action_batches WHERE batch_id='b'""")
        conn.execute("""INSERT INTO undo_ledger
            (entry_id,batch_id,seq_in_batch,entry_kind,op_kind,state,pre_path,pre_volume_uuid,
             pre_inode,pre_size_bytes,pre_mtime_ns,intended_path,intended_tags_json)
            SELECT 'e2','b2',1,entry_kind,op_kind,state,pre_path,pre_volume_uuid,?,12,1,?,'[]'
            FROM undo_ledger WHERE entry_id='e'""", (before[0].inode, str(path.parents[2] / "held-again")))
        conn.execute("""INSERT INTO steward_cleanup_runs
            (id,recipe_id,preview_hash,batch_id,started_at,finished_at,status)
            VALUES ('r2','path_quarantine','hash','b2',?,?,'succeeded')""", (stamp, stamp))
    follow.record(obs, config, CleanupRunRecord(
        id="r2", batch_id="b2", recipe_id="path_quarantine", preview_hash="hash",
        started_at=stamp, finished_at=stamp, status="succeeded",
    ), before)
    path.mkdir()
    age_cache(path, NOW)
    other = path.parent / ".next"
    other.mkdir()
    age_cache(other, NOW)
    now = first + timedelta(days=4)
    restarted = CacheObserver(Database(config.db_path), platform=InMemoryFakePlatformAdapter(), runner=FakeCommandRunner())
    group, = restarted.collect(config, now, refresh=True)
    row, = follow.recent(restarted, config, now)
    from dahri_core.steward.storage_proposals import recurring_proposals

    proposal, = recurring_proposals(restarted, config, now)
    assert proposal.destination == "history" and "2번" in proposal.summary
    assert "100%" in str(proposal.evidence) and "90%" in str(proposal.evidence)
    assert not recurring_proposals(restarted, config.model_copy(update={"w3_diagnostic_roots": []}), now)
    with obs.db.write_transaction() as conn:
        conn.execute("UPDATE undo_ledger SET pre_path=? WHERE entry_id='e'", (str(other),))
    assert not recurring_proposals(restarted, config, now)
    with obs.db.write_transaction() as conn:
        conn.execute("UPDATE undo_ledger SET pre_path=? WHERE entry_id='e'", (str(path),))
    assert row.key == key and row.regrowth_count_30d == 2
    assert row.regenerated_at == to_utc_iso(now)
    by_path = {i.path: i for i in group.items}
    assert by_path[str(path)].recurring_cache and not by_path[str(other)].recurring_cache
    assert "그대로" in by_path[str(path)].evidence_ko
    assert "그대로" not in by_path[str(other)].evidence_ko
    # The first move was 32 days ago, but the observed return was only 27 days ago.
    assert follow.regeneration_counts(obs.db, NOW + timedelta(days=32))[key] == 2
    cutoff = first + timedelta(days=30)
    assert follow.regeneration_counts(obs.db, cutoff)[key] == 2
    assert follow.regeneration_counts(obs.db, cutoff + timedelta(seconds=1))[key] == 1
    with obs.db.write_transaction() as conn:
        conn.execute("UPDATE undo_ledger SET state='ROLLED_BACK' WHERE entry_id='e'")
    assert follow.recent(restarted, config, now)[0].regrowth_count_30d == 1
    assert not recurring_proposals(restarted, config, now)
    with obs.db.write_transaction() as conn:
        conn.execute("UPDATE undo_ledger SET state='ROLLED_BACK' WHERE entry_id='e2'")
    follow.disconnect(obs.db, restarted, config.model_copy(update={"w3_diagnostic_roots": []}))
    assert not follow.recent(restarted, config, now)
    with obs.db.read_connection() as conn:
        assert not conn.execute("SELECT 1 FROM cache_followup_events WHERE target_key=?", (key,)).fetchone()
