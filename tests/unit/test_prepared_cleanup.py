"""Home prepares exactly one current observation, through the existing recipe and ledger."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from project_cache_fixtures import age_cache

from dahri_core.api.routes_steward import get_steward_service, router
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import BatchAlreadyCommittingError, ToctouAnchorDriftError
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ChildSizeEntry,
    CleanupRecipeRunRequest,
    InsightActionRequest,
    InsightPayload,
    SampleDetailPayload,
)
from dahri_core.steward import cache_followup, contracts
from dahri_core.steward.budget import StewardInsightEvaluator
from dahri_core.steward.contracts import FakeClock, FakeCommandRunner, RawSample, to_utc_iso
from dahri_core.steward.copy_ko import project_insight_item
from dahri_core.steward.personal import PersonalObservations
from dahri_core.steward.recipes import RecipeExecutor, bounded_tree_bytes
from dahri_core.steward.sampler import PathWalkResult
from dahri_core.steward.service import StewardService
from dahri_core.steward.store import SqliteStewardStore
from dahri_core.steward.subjects import user_subject_id

NOW = datetime(2026, 12, 12, 12, tzinfo=UTC)
MIB = 1024**2


@pytest.fixture
def rig(tmp_path, monkeypatch):
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(contracts, "resolve_local_docker_host", lambda: None)
    root = home / "project"
    root.mkdir()
    cfg = DahriConfig(data_dir=home / ".dahri", w1_managed_roots=[], w3_diagnostic_roots=[root])
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    store = SqliteStewardStore(db)
    platform = InMemoryFakePlatformAdapter()
    policy = PolicyBroker(platform, cfg)
    ledger = TransactionalLedger(config=cfg, db=db, policy=policy, platform=platform)
    clock = FakeClock(NOW)
    runner = FakeCommandRunner()
    personal = PersonalObservations(db, platform=platform, runner=runner)
    monkeypatch.setattr(personal.caches, "_clean_records", lambda *_: [])
    monkeypatch.setattr(
        "dahri_core.steward.personal_caches.walk_path_size",
        lambda *a, **kw: PathWalkResult(bytes=300 * MIB, status="complete"),
    )
    paths = [root / "node_modules", root / "__pycache__"]
    for path in paths:
        path.mkdir()
        (path / "data").write_bytes(b"fixture")
        age_cache(path, NOW)
        platform.seed_file(path, is_directory=True)
    executor = RecipeExecutor(
        store=store, policy=policy, ledger=ledger, platform=platform, runner=runner, clock=clock
    )
    svc = StewardService(
        config=cfg,
        store=store,
        clock=clock,
        personal=personal,
        evaluator=StewardInsightEvaluator(),
        executor=executor,
    )
    [item] = svc._observe_personal(NOW, force=True)
    assert item.payload.personal_topic == "build_cache"
    return SimpleNamespace(
        svc=svc,
        store=store,
        db=db,
        clock=clock,
        item=item,
        paths=paths,
        root=root,
        platform=platform,
        ledger=ledger,
        executor=executor,
    )


def growth(rig, *, paths=None, status="complete", subject=None, change=MIB, synthetic=False):
    subject = subject or user_subject_id(rig.root)
    paths = paths if paths is not None else rig.paths
    samples = []
    for index, when in enumerate([NOW - timedelta(days=1), NOW]):
        children = [
            ChildSizeEntry(name=p.name, path=str(p), bytes=299 * MIB + index * change)
            for p in paths
        ]
        samples.append(
            RawSample(
                id=f"growth-{index}",
                subject_id=subject,
                measured_at=to_utc_iso(when),
                bytes=(3 + index) * 1024**3,
                method="path_walk",
                status=status,
                detail=SampleDetailPayload(top_children=children),
            )
        )
    rig.store.record_samples(samples)
    item = project_insight_item(
        insight_id="ins-growth",
        kind="growth_spike",
        subject_id=subject,
        severity="info",
        status="new",
        created_at=to_utc_iso(NOW),
        is_synthetic=synthetic,
        payload=InsightPayload(
            measurement_status=status,
            window="24h",
            baseline_bytes=samples[0].bytes,
            current_bytes=samples[1].bytes,
            delta_bytes=1024**3,
            top_children=[
                c.model_copy(update={"delta_bytes": change}) for c in samples[1].detail.top_children
            ],
        ),
    )
    assert rig.store.upsert_insight(item)
    return item


def request_for(prepared):
    insight_id, rows, preview = prepared
    return CleanupRecipeRunRequest(
        insight_id=insight_id,
        item_keys=[r.key for r in rows],
        preview_hash=preview.preview_hash,
        nonce=preview.nonce,
    )


def test_prepare_api_is_read_only_and_runs_one_verified_reversible_batch(rig):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_steward_service] = lambda: rig.svc
    url = "/api/v1/steward"
    with TestClient(app) as client:
        assert client.post(f"{url}/insights/missing/prepare").json() is None
        response = client.post(f"{url}/insights/{rig.item.id}/prepare")
        assert response.is_success
        result = response.json()
        preview = result["preview"]
        assert "path_proofs" not in preview
        receipt_url = f"{url}/cleanup-runs/{preview['run_id']}"
        assert client.get(receipt_url).json() is None
        assert result["insight_id"] == rig.item.id
        assert (
            {i["path"] for i in result["items"]}
            == set(preview["paths"])
            == set(map(str, rig.paths))
        )
        assert sum(i["bytes"] for i in result["items"]) == 600 * MIB
        assert (
            preview["reversible"]
            and preview["nonce"]
            and preview["estimated_reclaim_bytes"] is None
        )
        assert rig.store.get_insight(rig.item.id).status == rig.item.status
        with rig.db.read_connection() as conn:
            for table in ("action_batches", "steward_cleanup_runs", "undo_ledger"):
                assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        rig.svc.apply_insight_action(rig.item.id, InsightActionRequest(action="inspect"))
        request = dict(
            insight_id=result["insight_id"],
            item_keys=[i["key"] for i in result["items"]],
            preview_hash=preview["preview_hash"],
            nonce=preview["nonce"],
        )
        record = client.post(f"{url}/recipes/path_quarantine/run", json=request).json()
        assert record["id"] == preview["run_id"]
        receipt = client.get(receipt_url).json()
        assert receipt["status"] == record["status"] and receipt["batch_id"] == record["batch_id"]
        assert receipt["preview_hash"] == preview["preview_hash"]
        assert record["status"] == "succeeded" and record["reclaimed_bytes"] == 0
        assert rig.store.get_insight(rig.item.id).status == "acted"
        batch = record["batch_id"]
        entries = rig.ledger.get_batch_entries(batch)
        assert {e.pre_path for e in entries if e.state == "VERIFIED"} == set(map(str, rig.paths))
        assert rig.ledger.undo_batch(batch).status == "ROLLED_BACK"
        assert {rig.platform.stat_identity(p).inode for p in rig.paths} == {
            e.pre_inode for e in entries
        }


@pytest.mark.parametrize("failure", ["capture", "record"])
async def test_prepared_subset_keeps_the_remaining_review_without_followup(rig, monkeypatch, failure):
    full = await rig.svc.prepare_cleanup(rig.item.id)
    chosen, kept = full[1]
    prepared = await rig.svc.prepare_cleanup(rig.item.id, selected_keys=[chosen.key])
    _, rows, preview = prepared
    assert rows == [chosen] and preview.paths == [chosen.path]
    assert preview.path_proofs == {chosen.path: full[2].path_proofs[chosen.path]}
    assert preview.preview_hash == preview.path_proofs[chosen.path] != full[2].preview_hash
    failed = Mock(side_effect=OSError("optional history unavailable"))
    monkeypatch.setattr(cache_followup, failure, failed)
    record = await rig.svc.run_recipe("path_quarantine", request_for(prepared))
    failed.assert_called_once()
    if failure == "record":
        assert [str(cache.path) for cache in failed.call_args.args[-1]] == [chosen.path]
    assert record.status == "succeeded" and record.id == preview.run_id
    [entry] = rig.ledger.get_batch_entries(record.batch_id)
    assert entry.pre_path == chosen.path and entry.state == "VERIFIED"
    source = rig.store.get_insight(rig.item.id)
    assert source.status == rig.item.status and source.payload.item_keys == [kept.key]
    assert source.payload.item_count == 1 and source.payload.current_bytes == kept.bytes
    assert rig.svc.review_personal(source.id).items == [kept]
    with pytest.raises(ToctouAnchorDriftError):
        await rig.svc.run_recipe("path_quarantine", request_for(full))


async def test_prepared_subset_requires_valid_keys_and_rechecks_the_whole_review(rig):
    chosen, kept = rig.svc.review_personal(rig.item.id).items
    for keys in ([], [chosen.key, chosen.key], [chosen.key, "unknown"]):
        assert await rig.svc.prepare_cleanup(rig.item.id, selected_keys=keys) is None
    prepared = await rig.svc.prepare_cleanup(rig.item.id, selected_keys=[chosen.key])
    Path(kept.path).rename(rig.root / "gone")
    with pytest.raises(ToctouAnchorDriftError):
        await rig.svc.run_recipe("path_quarantine", request_for(prepared))
    assert rig.store.get_cleanup_run(prepared[2].run_id) is None


async def test_growth_binds_the_original_evidence_and_acts_only_on_the_cache(rig):
    original = growth(rig)
    prepared = await rig.svc.prepare_cleanup(original.id)
    request = request_for(prepared)
    assert request.insight_id == rig.item.id
    rig.svc.apply_insight_action(original.id, InsightActionRequest(action="inspect"))
    record = await rig.svc.run_recipe("path_quarantine", request)
    assert record.status == "succeeded"
    assert rig.store.get_insight(original.id).status == "seen"
    assert rig.store.get_insight(rig.item.id).status == "acted"
    with pytest.raises(ToctouAnchorDriftError):
        await rig.svc.run_recipe("path_quarantine", request)


@pytest.mark.parametrize(
    "case", ["subset", "unrelated", "partial", "zero", "volume", "synthetic", "ambiguous"]
)
async def test_growth_never_infers_cleanup_from_partial_or_ambiguous_overlap(rig, case):
    kwargs = {
        "subset": {"paths": rig.paths[:1]},
        "unrelated": {"paths": [rig.root / "other" / p.name for p in rig.paths]},
        "partial": {"status": "partial"},
        "zero": {"change": 0},
        "volume": {"subject": "volume:root"},
        "synthetic": {"synthetic": True},
    }.get(case, {})
    original = growth(rig, **kwargs)
    if case == "ambiguous":
        assert rig.store.upsert_insight(
            rig.item.model_copy(update={"id": "second"}), fingerprint="second"
        )
    assert await rig.svc.prepare_cleanup(original.id) is None


@pytest.mark.parametrize(
    "case",
    ["snooze", "source", "resumed", "expired", "removed", "path", "keys", "evidence", "nested"],
)
async def test_stale_decisions_cannot_retarget_or_execute(rig, case):
    original = growth(rig)
    child = rig.paths[0] / "nested"
    child.mkdir()
    (child / "data").write_bytes(b"before")
    age_cache(rig.paths[0], NOW)
    request = request_for(await rig.svc.prepare_cleanup(original.id))
    if case in ("snooze", "source", "resumed"):
        item = original if case == "source" else rig.item
        rig.svc.apply_insight_action(item.id, InsightActionRequest(action="snooze"))
        assert await rig.svc.prepare_cleanup(original.id) is None
        if case == "resumed":
            rig.svc.apply_insight_action(item.id, InsightActionRequest(action="unsnooze"))
    elif case == "nested":
        (child / "data").rename(child / "new-file")
    elif case == "expired":
        rig.clock.advance(timedelta(minutes=6))
    elif case == "removed":
        rig.paths[0].rename(rig.root / "gone")
        assert await rig.svc.prepare_cleanup(rig.item.id) is None
    elif case == "path":
        request = request.model_copy(update={"paths": [str(rig.root / "other")]})
    elif case == "keys":
        request = request.model_copy(update={"item_keys": request.item_keys[:1]})
    else:
        with rig.db.write_transaction() as conn:
            conn.execute(
                "UPDATE steward_insights SET payload_json=json_set(payload_json, '$.baseline_bytes', 0)"
                " WHERE id=?",
                (original.id,),
            )
    with pytest.raises(ToctouAnchorDriftError):
        await rig.svc.run_recipe("path_quarantine", request)
    with rig.db.read_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM action_batches").fetchone()[0] == 0


@pytest.mark.parametrize("case", ["snooze", "missing", "zero", "incomplete", "empty_nonce"])
async def test_no_offer_without_a_complete_current_preview(rig, monkeypatch, case):
    if case == "snooze":
        rig.svc.apply_insight_action(rig.item.id, InsightActionRequest(action="snooze"))
    elif case == "missing":
        rig.paths[0].rename(rig.root / "moved")
    elif case == "zero":
        (rig.paths[0] / "data").write_bytes(b"")
    elif case == "incomplete":
        monkeypatch.setattr(
            "dahri_core.steward.recipes.bounded_tree_bytes", lambda *args, **kwargs: None
        )
    else:
        monkeypatch.setattr(
            rig.executor.nonce_store, "mint", lambda **kw: ("", NOW + timedelta(minutes=5))
        )
    assert await rig.svc.prepare_cleanup(rig.item.id) is None


def test_stopping_a_directory_measurement_never_returns_a_partial_size(tmp_path):
    (tmp_path / "file").write_bytes(b"first")
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "second").write_bytes(b"second")
    assert bounded_tree_bytes(str(tmp_path), max_entries=2) is None
    assert bounded_tree_bytes(str(tmp_path), deadline_s=0) is None
    assert bounded_tree_bytes(str(tmp_path)) == 11


async def test_two_mole_observations_prepare_only_the_actionable_cache(rig, monkeypatch):
    observer = rig.svc.personal.caches

    def current(roots, config, now):
        return [
            observer._path_record(rig.paths[0], 400 * MIB, roots, config, now, build_only=False)
        ]

    monkeypatch.setattr(observer, "_clean_records", current)
    now = rig.clock.advance(timedelta(hours=6))
    [item] = rig.svc._observe_personal(now, force=True)
    assert item.payload.personal_topic == "mole_growth"
    target, rows, preview = await rig.svc.prepare_cleanup(item.id)
    assert target == item.id and preview.recipe_id == "path_quarantine"
    assert [i.path for i in rows] == preview.paths == [str(rig.paths[0])]


@pytest.mark.parametrize("name", ["Installer.dmg", "Installer.pkg", "other-cache"])
async def test_mole_does_not_offer_a_mixed_project_and_nonbuild_group(rig, monkeypatch, name):
    observer = rig.svc.personal.caches
    extra = rig.root / name
    if name.endswith(".dmg"):
        extra.write_bytes(b"disk image")
    else:
        extra.mkdir()
        (extra / "data").write_bytes(b"not a project cache")
    rig.platform.seed_file(extra, is_directory=extra.is_dir())

    def current(roots, config, now):
        return [
            observer._path_record(p, 400 * MIB, roots, config, now, build_only=False)
            for p in (rig.paths[0], extra)
        ]

    monkeypatch.setattr(observer, "_clean_records", current)
    now = rig.clock.advance(timedelta(hours=6))
    [item] = rig.svc._observe_personal(now, force=True)
    assert item.payload.personal_topic == "mole_growth" and item.payload.item_count == 2
    assert await rig.svc.prepare_cleanup(item.id) is None


async def test_nested_directory_link_is_bound_without_following_its_target(rig):
    outside = rig.root.parent / "outside"
    outside.mkdir()
    nested = rig.paths[0] / "nested"
    nested.mkdir()
    link = nested / "dependency"
    link.symlink_to(outside, target_is_directory=True)
    age_cache(rig.paths[0], NOW)
    prepared = await rig.svc.prepare_cleanup(rig.item.id)
    assert all(entry.bytes == len(b"fixture") for entry in prepared[2].preview_items)
    before, after = {}, {}
    bounded_tree_bytes(str(rig.paths[0]), tree_hashes=before)
    (outside / "unrelated").write_bytes(b"excluded")
    bounded_tree_bytes(str(rig.paths[0]), tree_hashes=after)
    assert after == before
    link.unlink()
    with pytest.raises(ToctouAnchorDriftError):
        await rig.svc.run_recipe("path_quarantine", request_for(prepared))
    # Rejection frees the claim just as a successful run does.
    assert (
        rig.svc.apply_insight_action(rig.item.id, InsightActionRequest(action="snooze")).status
        == "snoozed"
    )


async def test_running_preparation_serializes_decisions_on_both_insights(rig, monkeypatch):
    original = growth(rig)
    request = request_for(await rig.svc.prepare_cleanup(original.id))
    rejected = []

    def recheck(*args, **kwargs):
        if not rejected:
            for item in (rig.item, original):
                for action in ("snooze", "unsnooze", "dismiss"):
                    with pytest.raises(BatchAlreadyCommittingError):
                        rig.svc.apply_insight_action(item.id, InsightActionRequest(action=action))
                    rejected.append((item.id, action))
                rig.svc.apply_insight_action(item.id, InsightActionRequest(action="inspect"))
        return bounded_tree_bytes(*args, **kwargs)

    monkeypatch.setattr("dahri_core.steward.recipes.bounded_tree_bytes", recheck)
    record = await rig.svc.run_recipe("path_quarantine", request)
    assert len(rejected) == 6 and record.status == "succeeded"
    assert (
        rig.svc.apply_insight_action(original.id, InsightActionRequest(action="dismiss")).status
        == "dismissed"
    )


async def test_quarantine_undo_protects_new_file_collision_and_verifies_restore(rig):
    prepared = await rig.svc.prepare_cleanup(rig.item.id)
    assert prepared is not None
    record = await rig.svc.run_recipe("path_quarantine", request_for(prepared))
    assert record.status == "succeeded" and record.batch_id and record.reclaimed_bytes == 0
    batch_id = record.batch_id
    entries = rig.ledger.get_batch_entries(batch_id)
    assert len(entries) == 2

    # Simulate a brand-new folder recreated at the original path -> undo must NOT overwrite it.
    new_anchor = rig.platform.seed_file(rig.paths[0], content=b"rebuilt-cache", is_directory=True)
    result = rig.ledger.undo_batch(batch_id)
    assert result.status == "NEEDS_REVIEW" and result.restored_count == 0
    assert any("E_UNDO_PATH_COLLISION" in c for c in result.conflicts)
    # Newly created entry remains intact; quarantined entry remains in quarantine.
    assert rig.platform.stat_identity(rig.paths[0]).inode == new_anchor.inode
    assert rig.platform.stat_identity(entries[0].post_path).inode == entries[0].post_inode


async def test_quarantine_undo_rejects_volume_drift_and_post_restore_mismatch(rig, monkeypatch):
    prepared = await rig.svc.prepare_cleanup(rig.item.id)
    assert prepared is not None
    record = await rig.svc.run_recipe("path_quarantine", request_for(prepared))
    assert record.status == "succeeded" and record.batch_id
    batch_id = record.batch_id
    entries = rig.ledger.get_batch_entries(batch_id)

    # Volume drift on quarantined entry must block undo before any move.
    rig.platform._entries[entries[0].post_path].volume_uuid = "DRIFTED-VOL"
    drifted = rig.ledger.undo_batch(batch_id)
    assert drifted.status == "NEEDS_REVIEW" and drifted.restored_count == 0
    assert any("E_UNDO_HASH_MISMATCH" in c for c in drifted.conflicts)

    # Restore volume & reset batch/entries to VERIFIED, then simulate post-restore stat failure.
    rig.platform._entries[entries[0].post_path].volume_uuid = entries[0].post_volume_uuid
    with rig.db.write_transaction() as conn:
        conn.execute("UPDATE action_batches SET status='VERIFIED' WHERE batch_id=?", (batch_id,))
        conn.execute("UPDATE undo_ledger SET state='VERIFIED' WHERE batch_id=?", (batch_id,))

    orig_safe_stat = rig.ledger._safe_stat
    calls = {"apply_done": 0}
    orig_apply = rig.platform.apply_file_op

    def spy_apply(op, *, expected_anchor):
        res = orig_apply(op, expected_anchor=expected_anchor)
        calls["apply_done"] += 1
        return res

    monkeypatch.setattr(rig.platform, "apply_file_op", spy_apply)
    monkeypatch.setattr(
        rig.ledger,
        "_safe_stat",
        lambda p: None if calls["apply_done"] > 0 and str(p) == str(entries[0].pre_path) else orig_safe_stat(p),
    )
    failed_verify = rig.ledger.undo_batch(batch_id)
    assert failed_verify.status == "NEEDS_REVIEW"
    assert rig.ledger.get_batch_status(batch_id) == "NEEDS_REVIEW"


async def test_quarantine_undo_refuses_redirected_project_before_restoring_any_entry(rig):
    prepared = await rig.svc.prepare_cleanup(rig.item.id)
    record = await rig.svc.run_recipe("path_quarantine", request_for(prepared))
    entries = rig.ledger.get_batch_entries(record.batch_id)
    assert len(entries) == 2
    rig.root.rename(rig.root.with_name("original"))
    replacement = rig.root.with_name("unrelated")
    replacement.mkdir()
    rig.root.symlink_to(replacement, target_is_directory=True)

    result = rig.ledger.undo_batch(record.batch_id)

    assert result.status == "NEEDS_REVIEW" and result.restored_count == 0
    assert all(rig.platform.stat_identity(e.post_path).inode == e.post_inode for e in entries)
