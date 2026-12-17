"""Exercise the actual personal insight, preview, quarantine and undo as one decision."""

import asyncio
import json
import sqlite3
from datetime import timedelta
from pathlib import Path
from subprocess import run

import pytest
from project_cache_fixtures import age_cache
from test_prepared_cleanup import MIB
from test_prepared_cleanup import rig as rig

from dahri_core.api.app import create_app
from dahri_core.api.routes_w1 import get_ledger, get_ledger_timeline
from dahri_core.care import projects
from dahri_core.care.types import Proposal
from dahri_core.errors import ToctouAnchorDriftError
from dahri_core.ledger.timeline import query_ledger_timeline
from dahri_core.steward.contracts import to_utc_iso
from dahri_core.steward.sampler import PathWalkResult


def care_for(rig):
    app = create_app(
        config=rig.svc.config,
        db=rig.db,
        ledger=rig.ledger,
        platform=rig.platform,
        steward_service=rig.svc,
    )
    app.state.care.providers = {"project": projects}
    return app.state.care


async def approval_keys(care, offer):
    detail = await care.read_detail(offer.id)
    assert len(detail.targets) == offer.count
    return [target.selection_key for target in detail.targets]


async def test_project_result_and_restore_cancel_repeat_at_every_undo_entry_point(rig):
    care = care_for(rig)
    await care.check()
    (offer,) = care.board().items
    assert offer.insight_id == rig.item.id and offer.count == 2
    assert not offer.can_auto and str(rig.root) not in offer.model_dump_json()
    receipt = await care.decide(offer.id, accept=True, selected_keys=await approval_keys(care, offer))
    assert receipt.status == "done" and receipt.batch_id
    with pytest.raises(ToctouAnchorDriftError):
        care.repeat(offer.id, 1, "auto")
    care.repeat(offer.id, 7, "ask")
    assert rig.ledger.undo_batch(receipt.batch_id).status == "ROLLED_BACK"
    assert not care.board().rules and care.read(offer.id).status == "restored"
    (restored,) = care.history().items
    assert (
        restored.completed_message == receipt.message
        and restored.completed_at == receipt.updated_at
    )


async def test_authorized_git_status_is_read_only_and_rechecked_before_quarantine(rig):
    root = rig.root

    def git(*args):
        run(
            [
                "/usr/bin/git",
                "-C",
                root,
                "-c",
                "user.name=Tester",
                "-c",
                "user.email=a@example.org",
                *args,
            ],
            check=True,
            capture_output=True,
            env={
                "PATH": "/usr/bin:/bin",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_COMMITTER_DATE": "2025-01-01T00:00:00Z",
                "GIT_AUTHOR_DATE": "2025-01-01T00:00:00Z",
            },
        )

    git("init", "-b", "main")
    (root / ".gitignore").write_text("node_modules/\n__pycache__/\n")
    git("add", ".gitignore", "package.json", "package-lock.json")
    git("commit", "-m", "initial")
    care = care_for(rig)
    assert not projects.activity(care.state)[0]
    care.state.apply_config(care.state.config.model_copy(update={"git_observation_roots": [root]}))
    await care.check()
    (offer,) = care.board().items
    assert care.board().projects[0].project == root.name
    keys = await approval_keys(care, offer)
    before = (root / ".git" / "index").stat().st_mtime_ns
    (root / "draft.md").write_text("do not touch")
    with pytest.raises(ToctouAnchorDriftError):
        await care.decide(offer.id, accept=True, selected_keys=keys)
    assert care.read(offer.id).status == "review"
    await care.check()
    assert "변경" in care.board().projects[0].status
    assert not care.board().items
    assert (root / ".git" / "index").stat().st_mtime_ns == before
    assert (root / "draft.md").read_text() == "do not touch"
    assert rig.store.get_insight(rig.item.id).status != "acted"


async def test_project_copy_detail_privacy_and_verified_completion(rig):
    care = care_for(rig)
    await care.check()
    (offer,) = care.board().items
    dumped = offer.model_dump_json()
    assert str(rig.root) not in dumped
    assert offer.action == "응, 비워 줘"
    assert offer.project_name == rig.root.name
    assert offer.total_bytes and offer.total_bytes > 0
    for forbidden in (
        "다시 만들 수 있는 폴더",
        "원래 위치로 되돌릴 수 있습니다",
        "다음 빌드가 오래 걸릴 수 있습니다",
        "안전하게 복원할 수 있는 작업입니다",
    ):
        assert forbidden not in dumped
    assert offer.source_location is None and offer.quarantine_location is None and not offer.targets

    detail = await care.read_detail(offer.id)
    assert detail.source_location == str(rig.root)
    assert detail.quarantine_location == str(rig.svc.config.quarantine_dir)
    assert "pending-batch" not in detail.quarantine_location
    assert detail.same_volume is True
    assert len(detail.targets) == 2
    assert {t.source_path for t in detail.targets} == set(map(str, rig.paths))
    assert all(t.recommended and t.last_effect is None for t in detail.targets)
    keys = [t.selection_key for t in detail.targets]
    assert len(set(keys)) == 2 and set(keys).isdisjoint(rig.item.payload.item_keys)

    receipt = await care.decide(offer.id, accept=True, selected_keys=keys)
    assert receipt.status == "done" and receipt.batch_id
    assert receipt.selected_keys == keys
    assert receipt.message.startswith(f"{rig.root.name}의 빌드 캐시 2개(")
    assert receipt.message.endswith(")를 복원 대기함으로 옮겼어요.")
    with rig.db.read_connection() as conn:
        run_row = conn.execute(
            "SELECT id FROM steward_cleanup_runs WHERE batch_id = ?", (receipt.batch_id,)
        ).fetchone()
    assert run_row is not None
    run_record = rig.store.get_cleanup_run(str(run_row["id"]))
    assert run_record is not None and run_record.status == "succeeded" and run_record.reclaimed_bytes == 0


async def test_mixed_selection_receipt_scope_timeline_and_undo_use_only_the_approved_path(rig):
    from test_project_experience import recurring_offer

    chosen = rig.root / "other" / ".next"
    chosen.mkdir(parents=True)
    (chosen / "data").write_bytes(b"fixture")
    age_cache(chosen, rig.clock.now())
    before = rig.platform.seed_file(chosen, is_directory=True)
    untouched = {p: rig.platform.stat_identity(p) for p in rig.paths}
    care, offer = await recurring_offer(rig, mixed=True)
    detail = await care.read_detail(offer.id)
    rows = {Path(t.source_path): t for t in detail.targets}
    assert {path for path, row in rows.items() if row.recommended} == {chosen, rig.paths[1]}
    recurring = rows[rig.paths[0]]
    assert "300.0 MiB" in recurring.last_effect and str(rig.root) not in recurring.last_effect
    assert rows[chosen].last_effect is None
    keys = [rows[chosen].selection_key]
    selected_scope = projects._project_scope(projects._targets(care.state, [chosen]))
    done = await care.decide(offer.id, accept=True, selected_keys=keys)
    assert done.id == offer.id and done.status == "done" and done.can_undo
    assert done.title == offer.title and done.undo_block_reason is None
    assert done.count == 1 and done.total_bytes == 7 and done.project_name == "other"
    assert done.selected_keys == keys and not done.recurring_cache_indices
    assert len(done.details) == 1 and "other/.next" in done.details[0]
    assert done.message.startswith("other의 빌드 캐시 1개(")
    assert str(rig.root) not in done.model_dump_json() and not done.targets
    assert (await care.read_detail(offer.id)) == done == care.history().items[0]
    (entry,) = rig.ledger.get_batch_entries(done.batch_id)
    assert entry.pre_path == str(chosen) and entry.state == "VERIFIED"
    assert all(rig.platform.stat_identity(p) == stat for p, stat in untouched.items())
    (history,) = [r for r in query_ledger_timeline(rig.db).items if r.care_item_id == offer.id]
    assert history.batch_id == done.batch_id and history.bytes_reclaimed == 0
    care.repeat(offer.id, 7, "ask")
    with rig.db.read_connection() as conn:
        row = conn.execute(
            """SELECT r.scope, i.payload_json FROM mac_care_rules r JOIN mac_care_items i
               ON i.id = r.source_id WHERE i.id=?""", (offer.id,)
        ).fetchone()
    assert row["scope"] == selected_scope
    assert Proposal.model_validate_json(row["payload_json"]).id == offer.id
    with pytest.raises(ToctouAnchorDriftError):
        await care.decide(offer.id, accept=True, selected_keys=[recurring.selection_key])
    assert rig.ledger.undo_batch(done.batch_id).status == "ROLLED_BACK"
    assert rig.platform.stat_identity(chosen).inode == before.inode
    restored = care.read(offer.id)
    assert restored.status == "restored" and not restored.can_undo and not care.board().rules
    assert restored.selected_keys == keys and restored.details == done.details


async def test_recommendation_change_invalidates_other_row_but_allows_new_manual_choice(rig, monkeypatch):
    care = care_for(rig)
    await care.check()
    (offer,) = care.board().items
    old = {t.source_path: t for t in (await care.read_detail(offer.id)).targets}
    targets = projects._targets(care.state, rig.paths)
    recurring = {targets[rig.paths[0]]: 2}
    monkeypatch.setattr(
        "dahri_core.steward.cache_followup.regeneration_counts", lambda *_: recurring
    )
    with pytest.raises(ToctouAnchorDriftError):
        await care.decide(offer.id, accept=True, selected_keys=[old[str(rig.paths[1])].selection_key])
    assert care.read(offer.id).status == "pending"
    recurring[targets[rig.paths[1]]] = 2
    new = await care.read_detail(offer.id)
    assert all(not row.recommended for row in new.targets)
    assert all(row.selection_key != old[row.source_path].selection_key for row in new.targets)
    key = new.targets[0].selection_key
    done = await care.decide(offer.id, accept=True, selected_keys=[key])
    assert done.selected_keys == [key] and done.count == 1
    (entry,) = rig.ledger.get_batch_entries(done.batch_id)
    assert entry.pre_path == new.targets[0].source_path


async def test_competing_approvals_bind_one_receipt_and_only_verified_batches_offer_undo(rig):
    care = care_for(rig)
    await care.check()
    (offer,) = care.board().items
    keys = await approval_keys(care, offer)
    results = await asyncio.gather(
        *(care.decide(offer.id, accept=True, selected_keys=[key]) for key in keys),
        return_exceptions=True,
    )
    assert sum(isinstance(r, ToctouAnchorDriftError) for r in results) == 1
    done = care.read(offer.id)
    assert done.status == "done" and done.can_undo
    assert done.selected_keys == [keys[results.index(done)]]
    with rig.db.write_transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM action_batches").fetchone()[0] == 1
        conn.execute("UPDATE action_batches SET status='EXECUTED' WHERE batch_id=?", (done.batch_id,))
    unverified = care.read(offer.id)
    assert not unverified.can_undo and "이동 결과" in unverified.undo_block_reason
    with rig.db.write_transaction() as conn:
        conn.execute(
            "UPDATE action_batches SET status='VERIFIED', purged_at=? WHERE batch_id=?",
            (to_utc_iso(rig.clock.now()), done.batch_id),
        )
    purged = care.read(offer.id)
    assert not purged.can_undo and "복원 대기함을 비워" in purged.undo_block_reason


@pytest.mark.parametrize("legacy", [True, False])
async def test_latest_detail_keys_distinguish_valid_approval_after_disappearance(rig, monkeypatch, legacy):
    care = care_for(rig)
    await care.check()
    (offer,) = care.board().items
    if legacy:
        with rig.db.write_transaction() as conn:
            conn.execute("UPDATE mac_care_items SET payload_json=json_remove(payload_json, '$.members')")
    else:
        targets = projects._targets(care.state, rig.paths)
        monkeypatch.setattr(
            "dahri_core.steward.cache_followup.regeneration_counts",
            lambda *_: {targets[rig.paths[0]]: 2},
        )
    keys = await approval_keys(care, offer)
    with rig.db.read_connection() as conn:
        payload = conn.execute("SELECT payload_json FROM mac_care_items").fetchone()[0]
    assert Proposal.model_validate_json(payload).members == keys and str(rig.root) not in payload
    with monkeypatch.context() as unchanged:
        unchanged.setattr(rig.db, "write_transaction", lambda: pytest.fail("unchanged detail wrote to DB"))
        assert await approval_keys(care, offer) == keys
    rig.paths[0].rename(rig.root / "gone")
    with pytest.raises(ToctouAnchorDriftError):
        await care.decide(offer.id, accept=True, selected_keys=["unknown"])
    assert care.read(offer.id).status == "pending"
    with pytest.raises(ToctouAnchorDriftError):
        await care.decide(offer.id, accept=True, selected_keys=keys[:1])
    review = care.read(offer.id)
    assert review.status == "review" and review.selected_keys == keys[:1]


@pytest.mark.parametrize("problem", ["disk_full", "batch_id", "preview_hash"])
async def test_in_memory_success_requires_matching_persisted_run(rig, monkeypatch, problem):
    care = care_for(rig)
    await care.check()
    (offer,) = care.board().items
    keys = (await approval_keys(care, offer))[:1]
    if problem == "disk_full":
        def full(*args, **kwargs):
            raise sqlite3.OperationalError("database or disk is full")

        monkeypatch.setattr(rig.store, "update_cleanup_run", full)
    else:
        original = rig.store.get_cleanup_run
        monkeypatch.setattr(
            rig.store, "get_cleanup_run",
            lambda run_id: original(run_id).model_copy(update={problem: "other"}),
        )
    with pytest.raises(ToctouAnchorDriftError):
        await care.decide(offer.id, accept=True, selected_keys=keys)
    review = care.read(offer.id)
    assert review.status == "review" and not review.can_undo and review.selected_keys == keys
    assert rig.ledger.get_batch_status(review.batch_id) == "VERIFIED"
    if problem == "disk_full":
        assert rig.executor.degraded_disk_full and not review.completed_message


@pytest.mark.parametrize(
    "drift", ["before_approval", "one_byte", "before_subset", "unchecked_recurrence", "ledger_path"]
)
async def test_equal_size_target_drift_and_wrong_ledger_path_cannot_confirm_selection(rig, monkeypatch, drift):
    care = care_for(rig)
    await care.check()
    (offer,) = care.board().items
    row, other = (await care.read_detail(offer.id)).targets
    data = Path(row.source_path) / "data"
    claims = []
    if drift == "before_approval":
        data.rename(data.with_name("renamed"))
    elif drift == "one_byte":
        with data.open("r+b") as stream:
            stream.write(b"X")
    elif drift in ("before_subset", "unchecked_recurrence"):
        original = rig.svc.prepare_cleanup
        targets = projects._targets(care.state, rig.paths)

        async def replace_before_subset(insight_id, *, selected_keys=None, original_nonce=None):
            if selected_keys:
                claims.append((care.read(offer.id), original_nonce))
                if drift == "before_subset":
                    data.rename(data.with_name("renamed"))
                else:
                    monkeypatch.setattr(
                        "dahri_core.steward.cache_followup.regeneration_counts",
                        lambda *_: {targets[Path(other.source_path)]: 2},
                    )
            return await original(insight_id, selected_keys=selected_keys, original_nonce=original_nonce)

        monkeypatch.setattr(rig.svc, "prepare_cleanup", replace_before_subset)
    else:
        entries = rig.ledger.get_batch_entries
        monkeypatch.setattr(
            rig.ledger, "get_batch_entries",
            lambda batch: [e.model_copy(update={"pre_path": other.source_path}) for e in entries(batch)],
        )
    with pytest.raises(ToctouAnchorDriftError) as blocked:
        await care.decide(offer.id, accept=True, selected_keys=[row.selection_key])
    assert blocked.value.http_status == 409 and blocked.value.code == "E_TOCTOU_ANCHOR_DRIFT"
    review = await care.read_detail(offer.id)
    assert review.status == "review" and not review.can_undo and review.selected_keys == [row.selection_key]
    if drift in ("before_subset", "unchecked_recurrence"):
        ((running, nonce),) = claims
        assert nonce and running.status == "running" and running.selected_keys == [row.selection_key]
    if drift == "ledger_path":
        assert review.message == "결과를 확인할 수 없어요. 작업 기록을 확인해 주세요."
    else:
        assert not review.batch_id and data.parent.exists()
        assert review.message == blocked.value.message
        assert offer.display_project_name in review.message
        assert "파일을 옮기지 않았어요" in review.message
        assert "빌드 캐시" in review.message and "내 Mac 관리" in review.message and "지금 점검" in review.message
        with rig.db.read_connection() as conn:
            assert conn.execute("SELECT COUNT(*) FROM action_batches").fetchone()[0] == 0


async def test_cross_volume_quarantine_is_rejected_before_proposal_and_execution(rig):
    care = care_for(rig)
    await care.check()
    (offer,) = care.board().items
    keys = await approval_keys(care, offer)
    assert projects.eligible_for_roots(care.state, offer, rig.svc.config.w3_diagnostic_roots)

    # Simulate target residing on an external volume distinct from quarantine_dir volume.
    rig.platform._entries[str(rig.paths[0])].volume_uuid = "EXTERNAL-USB-VOL-9999"
    assert not projects.eligible_for_roots(care.state, offer, rig.svc.config.w3_diagnostic_roots)
    unverified = await care.read_detail(offer.id)
    assert unverified.same_volume is False
    assert unverified.source_location is None and unverified.quarantine_location is None
    assert unverified.targets == []

    with pytest.raises(ToctouAnchorDriftError):
        await care.decide(offer.id, accept=True, selected_keys=keys)
    assert care.read(offer.id).status == "review"
    with rig.db.read_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM action_batches").fetchone()[0] == 0

    await care.check()
    assert care.board().items == []


async def test_target_change_and_unverified_ledger_block_completion(rig, monkeypatch):
    care = care_for(rig)
    await care.check()
    (offer,) = care.board().items
    keys = await approval_keys(care, offer)

    # Target drift: rename one cache folder after staging -> inspect_pending unverified & execute rejected.
    moved = rig.root / "renamed_cache"
    rig.paths[0].rename(moved)
    unverified = await care.read_detail(offer.id)
    assert unverified.same_volume is None and unverified.source_location is None
    with pytest.raises(ToctouAnchorDriftError):
        await care.decide(offer.id, accept=True, selected_keys=keys)
    assert care.read(offer.id).status == "review"
    moved.rename(rig.paths[0])

    # Re-stage fresh offer and simulate ledger entry count mismatch -> must not mark done.
    with rig.db.write_transaction() as conn:
        conn.execute("DELETE FROM mac_care_items")
    await care.check()
    (fresh,) = care.board().items
    keys = await approval_keys(care, fresh)
    orig_get_entries = rig.ledger.get_batch_entries
    monkeypatch.setattr(rig.ledger, "get_batch_entries", lambda batch_id: orig_get_entries(batch_id)[:1])
    with pytest.raises(ToctouAnchorDriftError):
        await care.decide(fresh.id, accept=True, selected_keys=keys)
    assert care.read(fresh.id).status == "review"


async def test_scheduled_cache_growth_is_bound_to_both_samples_before_approval(rig, monkeypatch):
    care = care_for(rig)
    start = rig.clock.now()
    end = rig.clock.advance(timedelta(minutes=30))
    monkeypatch.setattr(
        "dahri_core.steward.personal_caches.walk_path_size",
        lambda *a, **kw: PathWalkResult(bytes=320 * MIB, status="complete"),
    )
    rig.svc._observe_personal(end, force=True)
    await care.check(scheduled=True)
    (offer,) = care.board().items
    assert offer.total_bytes == 14  # Two 7-byte files in the preview, distinct from disk usage.
    assert offer.explanation and "40.0 MiB" in offer.explanation
    for when in (start, end):
        assert when.astimezone().strftime("%H:%M") in offer.explanation
    assert (await care.read_detail(offer.id)).explanation == offer.explanation
    assert all((p / "data").read_bytes() == b"fixture" for p in rig.paths)
    with rig.db.read_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM action_batches").fetchone()[0] == 0

    # A suspended scheduler must not keep stale evidence on the home board.
    later = rig.clock.advance(timedelta(minutes=31))
    assert care.board().items[0].explanation is None
    # An unchanged sample replaces the old comparison without changing the decision.
    rig.svc._observe_personal(later, force=True)
    assert care.board().items[0].explanation is None
    assert (await care.read_detail(offer.id)).explanation is None
    await care.check(scheduled=True)
    (updated,) = care.board().items
    assert updated.id == offer.id and updated.explanation is None


@pytest.mark.parametrize("problem", ["partial", "replaced", "duplicate", "decrease"])
async def test_unreliable_previous_sample_never_supplies_growth_or_blocks_preview(rig, problem):
    care = care_for(rig)
    now = rig.clock.now()
    with rig.db.write_transaction() as conn:
        sample = conn.execute("SELECT * FROM personal_cache_samples WHERE source='w3'").fetchone()
        previous = json.loads(sample["items_json"])
        for record in previous:
            record["size"] = 100 * MIB

        def insert(minutes, complete):
            conn.execute(
                "INSERT INTO personal_cache_samples VALUES ('w3', ?, ?, ?, ?)",
                (sample["scope"], to_utc_iso(now - timedelta(minutes=minutes)), complete,
                 json.dumps(previous)),
            )

        insert(60, True)  # Never skip a bad sample to claim a larger gain.
        if problem == "replaced":
            previous[0]["target"] = "different-parent"
        elif problem == "duplicate":
            previous.append(previous[0])
        elif problem == "decrease":
            previous[0]["size"] = 320 * MIB
        insert(30, problem != "partial")
    await care.check(scheduled=True)
    (offer,) = care.board().items
    assert offer.explanation is None and offer.status == "pending"


@pytest.mark.parametrize("change", ["regrown", "missing", "replaced", "redirected"])
async def test_project_only_offers_undo_while_every_move_is_still_restorable(rig, change):
    care = care_for(rig)
    await care.check()
    (offer,) = care.board().items
    done = await care.decide(offer.id, accept=True, selected_keys=await approval_keys(care, offer))
    assert done.can_undo
    assert (await get_ledger(care.state))[0]["can_undo"]
    assert (await get_ledger_timeline(care.state)).items[0].can_undo
    first, other = rig.ledger.get_batch_entries(done.batch_id)
    if change == "regrown":
        rig.platform.seed_file(first.pre_path, is_directory=True)
    elif change == "missing":
        assert rig.platform.remove_file(first.post_path)
    elif change == "replaced":
        rig.platform.seed_file(first.post_path, is_directory=True)
    else:
        original = rig.root.rename(rig.root.with_name("original"))
        rig.root.symlink_to(original, target_is_directory=True)

    for item in (
        await care.read_detail(offer.id),
        care.get_project_item(offer.id),
        care.board().recent[0],
        care.history().items[0],
    ):
        assert item.status == "done" and item.can_undo is False and item.undo_block_reason
    (batch,) = await get_ledger(care.state)
    (history,) = (await get_ledger_timeline(care.state)).items
    assert not batch["can_undo"] and not history.can_undo
    assert not any(e["can_undo"] for e in batch["entries"])
    assert not any(e.can_undo for e in history.entries)
    assert rig.ledger.get_batch_status(done.batch_id) == "VERIFIED"
    result = rig.ledger.undo_batch(done.batch_id)
    assert result.status == "NEEDS_REVIEW" and result.restored_count == 0
    assert rig.platform.stat_identity(other.post_path).inode == other.post_inode
