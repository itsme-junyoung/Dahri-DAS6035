"""Confirmed cleanup, honest estimates, routine bookkeeping and WAL Undo."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from dahri_core.api.routes_governance import reveal_file_in_finder
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import BatchAlreadyCommittingError, ToctouAnchorDriftError
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ChildSizeEntry,
    CleanupRecipePreviewRequest,
    CleanupRecipeRunRequest,
    FileRevealRequest,
    InsightPayload,
    SampleDetailPayload,
)
from dahri_core.steward import contracts
from dahri_core.steward.contracts import (
    CmdResult,
    FakeClock,
    FakeCommandRunner,
    RawSample,
    to_utc_iso,
)
from dahri_core.steward.copy_ko import project_insight_item
from dahri_core.steward.recipes import (
    RecipeExecutor,
    compute_reclaimed_bytes,
    estimate_preview_bytes,
)
from dahri_core.steward.store import SqliteStewardStore


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    config = DahriConfig(data_dir=tmp_path / ".dahri")
    config.ensure_data_dirs()
    db = Database(config.db_path)
    db.apply_migrations()
    store = SqliteStewardStore(db)
    platform = InMemoryFakePlatformAdapter()
    policy = PolicyBroker(platform, config)
    ledger = TransactionalLedger(config=config, db=db, policy=policy, platform=platform)
    clock = FakeClock(datetime(2026, 12, 11, 3, 0, tzinfo=UTC))
    return SimpleNamespace(
        config=config,
        db=db,
        store=store,
        platform=platform,
        policy=policy,
        ledger=ledger,
        clock=clock,
    )


def executor(rig, **kwargs):
    return RecipeExecutor(
        store=rig.store,
        policy=rig.policy,
        ledger=rig.ledger,
        platform=rig.platform,
        clock=rig.clock,
        runner=kwargs.pop("runner", FakeCommandRunner()),
        **kwargs,
    )


async def test_preview_moves_only_eligible_children_and_undo_restores_them(rig, tmp_path):
    sampled = []
    recipe = executor(rig, sample_subject=sampled.append)
    cache = tmp_path / ".cache/uv/archives"
    cache.parent.mkdir(parents=True)
    protected = tmp_path / ".cache/uv/.env"
    before = rig.platform.seed_file(cache, content=b"cache fixture", finder_tags=["기존"])
    rig.platform.seed_file(protected)
    subject = "path:uv_cache"
    now = rig.clock.now()
    rig.store.record_samples(
        [
            RawSample(
                id="smp-test",
                subject_id=subject,
                measured_at=to_utc_iso(now),
                bytes=512,
                method="path_walk",
                status="complete",
                detail=SampleDetailPayload(
                    top_children=[
                        ChildSizeEntry(name=p.name, path=str(p), bytes=256)
                        for p in (cache, protected)
                    ]
                ),
            )
        ]
    )
    routine = rig.store.upsert_routine(
        subject_id=subject,
        recipe_id="path_quarantine",
        interval_days=7,
        next_due_at=now - timedelta(days=30),
    )
    insight = project_insight_item(
        insight_id="ins-due",
        kind="routine_due",
        subject_id=subject,
        severity="info",
        status="queued",
        created_at=to_utc_iso(now),
        payload=InsightPayload(routine_id=routine.id, recipe_id=routine.recipe_id),
    )
    rig.store.upsert_insight(insight)
    rig.store.create_pending_delivery("ROUTINE_DUE", [insight.id], False, now)

    preview = await recipe.preview(
        "path_quarantine", CleanupRecipePreviewRequest(subject_id=subject)
    )
    assert preview.available and preview.reversible
    assert preview.paths == [str(cache)] and preview.estimated_reclaim_bytes is None
    assert [(p.eligible, p.bytes) for p in preview.preview_items] == [(True, 256), (False, 256)]
    assert preview.preview_items[1].reason_ko and rig.platform.stat_identity(cache) == before
    request = CleanupRecipeRunRequest(
        paths=preview.paths,
        preview_hash=preview.preview_hash,
        nonce=preview.nonce,
        routine_id=routine.id,
        insight_id=insight.id,
    )
    record = await recipe.run("path_quarantine", request)
    assert record.status == "succeeded" and record.reclaimed_bytes == 0 and record.batch_id
    assert sampled == [subject]
    (entry,) = rig.ledger.get_batch_entries(record.batch_id)
    assert entry.state == "VERIFIED" and entry.op_kind == "quarantine_move"
    assert rig.store.get_insight(insight.id).status == "acted"
    assert rig.store.list_pending_deliveries() == []
    updated = rig.store.get_routine(routine.id)
    assert updated.last_reclaimed_bytes == 0 and updated.last_run_at == to_utc_iso(now)
    assert updated.next_due_at == to_utc_iso(now + timedelta(days=7))
    with pytest.raises(ToctouAnchorDriftError):
        await recipe.run("path_quarantine", request)
    assert rig.ledger.undo_batch(record.batch_id).status == "ROLLED_BACK"
    restored = rig.platform.stat_identity(cache)
    assert (restored.inode, restored.sha256_head64k, restored.finder_tags) == (
        before.inode,
        before.sha256_head64k,
        before.finder_tags,
    )
    # Reveal the restored cache even when the user has configured no W3 diagnostic roots.
    shown = await reveal_file_in_finder(FileRevealRequest(entry_id=entry.entry_id), rig)
    assert shown.revealed_path == str(cache)


@pytest.mark.parametrize("after_staging", [False, True])
async def test_changed_file_at_either_stage_fails_without_orphaned_approval(
    rig, tmp_path, monkeypatch, after_staging
):
    path = tmp_path / "Library/Caches/download"
    rig.platform.seed_file(path)
    recipe = executor(rig)
    preview = await recipe.preview(
        "path_quarantine", CleanupRecipePreviewRequest(paths=[str(path)])
    )
    req = CleanupRecipeRunRequest(
        paths=preview.paths,
        preview_hash=preview.preview_hash,
        nonce=preview.nonce,
    )
    if after_staging:
        commit = rig.ledger.commit_batch

        def commit_after_edit(*args, **kwargs):
            rig.platform.seed_file(path, content=b"changed")
            return commit(*args, **kwargs)

        monkeypatch.setattr(rig.ledger, "commit_batch", commit_after_edit)
    else:
        rig.platform.seed_file(path, content=b"changed")
    with pytest.raises(ToctouAnchorDriftError) as err:
        await recipe.run("path_quarantine", req)
    assert err.value.details["subcode"] == "E_RECIPE_ANCHOR_DRIFT"
    assert rig.platform.stat_identity(path).size_bytes == len(b"changed")
    with rig.db.read_connection() as conn:
        assert [row[0] for row in conn.execute("SELECT status FROM action_batches")] == (
            ["FAILED"] if after_staging else []
        )
        assert conn.execute("SELECT status FROM steward_cleanup_runs").fetchone()[0] == "failed"


def test_vendor_previews_measure_only_eligible_items():
    assert (
        estimate_preview_bytes(
            "docker_builder_prune",
            '{"Type":"Images","Reclaimable":"1GB"}\n{"Type":"Build Cache","Reclaimable":"8.5GB (99%)"}',
        )
        == 8_500_000_000
    )
    assert estimate_preview_bytes("docker_image_prune_dangling", "1MB\n1MiB\n") == 1_000_000 + 2**20
    assert estimate_preview_bytes("docker_image_prune_dangling", "") == 0
    assert (
        estimate_preview_bytes("brew_cleanup", "would free approximately 1.5GB of disk space")
        == 1_500_000_000
    )
    assert estimate_preview_bytes("simctl_delete_unavailable", '{"devices":{"iOS":[{}]}}') is None
    assert estimate_preview_bytes("simctl_delete_unavailable", '{"devices":{"iOS":[]}}') == 0


@pytest.mark.parametrize("full_db", [False, True])
async def test_vendor_run_declares_only_measured_reclaim_and_tolerates_full_db(
    rig, monkeypatch, full_db
):
    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _: Path("/verified/docker"))
    monkeypatch.setattr(
        contracts, "resolve_local_docker_host", lambda: "unix:///isolated/docker.sock"
    )
    runner = FakeCommandRunner(
        responses={
            ("/verified/docker", "system", "df", "--format", "{{json .}}"): CmdResult(
                0, '{"Type":"Build Cache","Reclaimable":"1GB (90%)"}', ""
            ),
            ("/verified/docker", "builder", "prune", "--force"): CmdResult(
                0, "Total: 5MB", "x" * 2500 + " https://user:fixture-secret@localhost"
            ),
        }
    )

    def disk_full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    if full_db:
        monkeypatch.setattr(rig.store, "record_cleanup_run", disk_full)
        monkeypatch.setattr(rig.store, "update_cleanup_run", disk_full)
    recipe = executor(rig, runner=runner)
    preview = await recipe.preview("docker_builder_prune", CleanupRecipePreviewRequest())
    assert preview.available and not preview.reversible and preview.estimated_reclaim_bytes == 10**9
    req = CleanupRecipeRunRequest(preview_hash=preview.preview_hash, nonce=preview.nonce)
    result = await recipe.run("docker_builder_prune", req)
    assert result.status == "succeeded" and result.reclaimed_bytes == 5_000_000
    assert result.bytes_before is None and result.bytes_after is None
    assert "fixture-secret" not in result.output_tail_redacted
    assert len(result.output_tail_redacted) <= 2000 and recipe.degraded_disk_full == full_db
    if not full_db:
        reopened = rig.store.update_cleanup_run(result.id, status=result.status)
        assert reopened.reclaimed_bytes == result.reclaimed_bytes
        old = rig.store.update_cleanup_run(
            result.id,
            output_tail_redacted="Total reclaimed space: 400kB",
            bytes_before=100,
            bytes_after=0,
        )
        assert old.reclaimed_bytes == 400_000
        assert rig.store.update_cleanup_run(result.id, status="failed").reclaimed_bytes is None
    assert [call[0] for call in runner.calls] == [
        ("/verified/docker", "system", "df", "--format", "{{json .}}"),
        ("/verified/docker", "builder", "prune", "--force"),
    ]
    assert all(call[3] == 1_048_576 for call in runner.calls)
    complete = RawSample(
        id="s1",
        subject_id="path:brew_cache",
        measured_at=to_utc_iso(rig.clock.now()),
        bytes=10,
        status="complete",
        method="path_walk",
    )
    partial = RawSample(
        id="s2",
        subject_id=complete.subject_id,
        measured_at=complete.measured_at,
        bytes=2,
        status="partial",
        method="path_walk",
    )
    assert compute_reclaimed_bytes("brew_cleanup", before=complete, after=partial) is None


async def test_disconnected_client_cannot_overlap_pending_vendor_job(rig, monkeypatch):
    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _: Path("/verified/brew"))
    running = threading.Event()
    finish = threading.Event()

    def vendor(argv, env, timeout, cap):
        if "--dry-run" in argv:
            return CmdResult(0, "would free approximately 5MB", "")
        running.set()
        assert finish.wait(timeout=3)
        return CmdResult(0, "", "")

    recipe = executor(rig, runner=FakeCommandRunner(handler=vendor))
    p = await recipe.preview("brew_cleanup", CleanupRecipePreviewRequest())
    req = CleanupRecipeRunRequest(preview_hash=p.preview_hash, nonce=p.nonce)
    job = asyncio.create_task(recipe.run("brew_cleanup", req))
    try:
        assert await asyncio.to_thread(running.wait, 3)
        job.cancel()
        await asyncio.sleep(0)
        with pytest.raises(BatchAlreadyCommittingError) as err:
            await recipe.run("brew_cleanup", req)
        assert err.value.details["subcode"] == "E_STEWARD_BUSY"
    finally:
        finish.set()
    with pytest.raises(asyncio.CancelledError):
        await job
    with rig.db.read_connection() as conn:
        assert conn.execute("SELECT status FROM steward_cleanup_runs").fetchone()[0] == "succeeded"


async def test_empty_and_unavailable_previews_do_not_authorize_a_run(rig, monkeypatch):
    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _: Path("/verified/docker"))
    monkeypatch.setattr(
        contracts, "resolve_local_docker_host", lambda: "unix:///isolated/docker.sock"
    )
    recipe = executor(rig, runner=FakeCommandRunner())
    p = await recipe.preview("docker_image_prune_dangling", CleanupRecipePreviewRequest())
    assert p.available and p.estimated_reclaim_bytes == 0 and not p.nonce

    def unavailable(*args):
        raise FileNotFoundError

    recipe = executor(rig, runner=FakeCommandRunner(handler=unavailable))
    p = await recipe.preview("docker_builder_prune", CleanupRecipePreviewRequest())
    assert not p.available and p.unavailable_reason_ko and not p.nonce
