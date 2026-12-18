"""W1 care only touches registered paths inside an isolated temporary home."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from dahri_core import product_scope
from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.api.app import create_app
from dahri_core.care import files
from dahri_core.config import DahriConfig
from dahri_core.errors import ToctouAnchorDriftError
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.schemas import (
    ActionBatchPlan,
    ArtifactObservation,
    ProposedAction,
    RuleSpec,
    StewardConfig,
)
from dahri_core.steward.contracts import FakeClock

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or not os.getenv("DAHRI_HELPER_BIN"),
    reason="requires an isolated macOS helper",
)


@pytest.fixture
def enable_screenshots(monkeypatch):
    # Exercise the paused workflow only in tests that stage screenshots.
    monkeypatch.setattr(product_scope, "SCREENSHOTS", True)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("DAHRI_DATA_DIR", str(home / "data"))
    downloads, desk, inbox, dest = [home / p for p in ("Downloads", "Desktop", "Inbox", "수업")]
    for directory in (downloads, desk, inbox, dest):
        directory.mkdir()
    monkeypatch.setattr(files, "SCREENSHOT_OFFER_MIN_COUNT", 1)
    monkeypatch.setattr(files, "_screenshot_cooldown_active", lambda state, conn: False)
    cfg = DahriConfig(
        data_dir=home / "data",
        w1_managed_roots=[downloads, desk, inbox],
        w1_screenshot_only_roots=[desk],
        canonical_destinations={"courses": dest},
        steward=StewardConfig(proactive_screenshot_care=True),
    )
    platform = MacOSPlatformAdapter(config=cfg, helper_bin=os.environ["DAHRI_HELPER_BIN"])
    app = create_app(
        config=cfg,
        platform=platform,
        inference=FakeInferenceAdapter(),
        port=49331,
        session_token="test",
    )
    state, service = app.state.dahri, app.state.care
    service.providers = {"screenshots": files, "downloads": files, "files": files}
    state.steward_service.clock = FakeClock(datetime.now(UTC))
    state.orchestrator.cascade._double_stat_ms = 0
    try:
        yield SimpleNamespace(
            app=app,
            state=state,
            service=service,
            downloads=downloads,
            desk=desk,
            inbox=inbox,
            dest=dest,
        )
    finally:
        state.platform.close()


def _rule(rig):
    spec = RuleSpec(
        rule_id="lectures",
        match_source_root=str(rig.downloads),
        match_ext=["txt"],
        match_ocr_any=["DAS6035"],
        action_op="tag_and_move_rename",
        action_tags=["강의"],
        destination_root_id="courses",
    )
    with rig.state.db.write_transaction() as conn:
        conn.execute(
            """INSERT INTO graduated_rules(rule_id,status,support_count,rule_json,approved_at)
               VALUES ('lectures','ACTIVE',3,?,?)""",
            (spec.model_dump_json(), datetime.now(UTC).isoformat()),
        )


async def test_new_downloads_use_real_w1_and_separate_manual_and_automatic_proofs(rig):
    state = rig.state
    _rule(rig)
    original = rig.downloads / "lesson.txt"
    original.write_text("DAS6035 lecture materials")
    (rig.desk / "private.txt").write_text("DAS6035")
    (rig.downloads / "install.dmg").write_bytes(b"file")
    (rig.inbox / "nested").mkdir()
    (rig.inbox / "nested" / "notes.txt").write_text("private")
    (rig.inbox / "link.txt").symlink_to(original)
    assert await files.discover(state) == []
    [first] = await files.discover(state, scan=True)
    assert first.kind == "downloads" and first.can_auto
    assert await files.discover(state, scan=True) == [first]
    with state.db.read_connection() as conn:
        assert conn.execute("SELECT count(*) FROM files").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM action_batches").fetchone()[0] == 1
    await rig.service.check()
    [pending] = rig.service.board().items
    manual = await rig.service.decide(pending.id, accept=True)
    assert manual.status == "done" and not manual.automatic
    rule = rig.service.repeat(manual.id, 7, "auto")
    assert (rig.dest / original.name).read_text() == "DAS6035 lecture materials"
    later = rig.downloads / "another.txt"
    later.write_text("DAS6035 lecture notes")
    [next_item] = await files.discover(state, scan=True)
    assert next_item.id != first.id and next_item.scope == first.scope and next_item.can_auto
    with pytest.raises(ToctouAnchorDriftError):
        await files.execute(state, next_item, rule_id="weekly")
    state.steward_service.clock.advance(timedelta(days=7))
    await rig.service.check()
    assert later.is_file() and not rig.service.board().items
    await rig.service.check(scheduled=True)
    auto = rig.service.board().recent[0]
    assert auto.id == next_item.id and auto.status == "done" and auto.automatic
    assert (rig.dest / later.name).is_file() and not later.exists()
    with state.db.read_connection() as conn:
        rows = conn.execute(
            "SELECT batch_id, autonomy_tier, approved_by, approval_proof_json FROM action_batches ORDER BY rowid"
        ).fetchall()
        assert [tuple(row)[:3] for row in rows] == [
            (manual.batch_id, "L2", "user"),
            (auto.batch_id, "L1", "auto_l1"),
        ]
        assert json.loads(rows[1]["approval_proof_json"])["rule_id"] == rule.id
    assert state.ledger.undo_batch(auto.batch_id).restored_count == 1
    assert later.is_file() and not original.exists()
    assert not rig.service.board().rules and rig.service.read(auto.id).status == "restored"
    assert await files.discover(state, scan=True) == []


async def test_undo_blocks_external_edit_beyond_first_64_kib(rig):
    _rule(rig)
    source = rig.downloads / "lesson.txt"
    source.write_bytes(b"DAS6035 lecture".ljust(65536, b" ") + b"A")
    [offer] = await files.discover(rig.state, scan=True)
    result = await files.execute(rig.state, offer)
    moved = rig.dest / source.name
    before = moved.stat()
    with moved.open("r+b") as stream:
        stream.seek(65536)
        stream.write(b"B")
    os.utime(moved, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
    undo = rig.state.ledger.undo_batch(result.batch_id)
    assert undo.status == "NEEDS_REVIEW" and undo.restored_count == 0
    assert not source.exists() and moved.read_bytes().endswith(b"B")


async def test_first_move_creating_destination_can_repeat_only_after_confirmation(rig):
    _rule(rig)
    rig.dest.rmdir()
    (rig.downloads / "first.txt").write_text("DAS6035 lecture one")
    await rig.service.check()
    [pending] = rig.service.board().items
    assert not pending.can_auto
    done = await rig.service.decide(pending.id, accept=True)
    assert (rig.dest / "first.txt").is_file()
    with pytest.raises(ToctouAnchorDriftError):
        rig.service.repeat(done.id, 7, "auto")
    rule = rig.service.repeat(done.id, 7, "ask")
    second = rig.downloads / "second.txt"
    second.write_text("DAS6035 lecture two")
    await rig.service.check()
    assert not rig.service.board().items
    rig.state.steward_service.clock.advance(timedelta(days=7))
    await rig.service.check(scheduled=True)
    [followup] = rig.service.board().items
    assert followup.rule_id == rule.id and not followup.automatic and second.is_file()


def _stage(rig, paths, *, suggested=None, plan_id="source", tags=None):
    state = rig.state
    actions = []
    for path in paths:
        path.write_bytes(path.name.encode())
        observation = state.orchestrator._upsert_observed_file(
            ArtifactObservation(
                anchor=state.platform.stat_identity(path),
                ext=path.suffix,
                uttype="public.data",
                perception_tier=1,
                observed_at=datetime.now(UTC),
            )
        )
        anchor = observation.anchor
        actions.append(
            ProposedAction(
                action_id=path.name,
                op="tag_and_move_rename" if tags else "move_rename",
                finder_tags=tags or [],
                source_path=str(path),
                source_file_id=anchor.file_id,
                expected_volume_uuid=anchor.volume_uuid,
                expected_inode=anchor.inode,
                expected_size_bytes=anchor.size_bytes,
                expected_mtime_ns=anchor.mtime_ns,
                expected_sha256_head64k=anchor.sha256_head64k,
                destination_root_id="courses",
                new_basename=suggested or f"file-{path.name}",
                evidence_summary="비공개",
            )
        )
    plan = ActionBatchPlan(
        plan_id=plan_id,
        policy_version=state.orchestrator.policy_version,
        routing_pattern="DIRECT_1TURN",
        autonomy_tier_requested="L2",
        actions=actions,
    )
    state.ledger.stage_batch(plan, state.policy.validate_plan(plan))


@pytest.mark.usefixtures("enable_screenshots")
async def test_pending_screenshot_uses_same_short_tags_for_preview_and_move(rig):
    shot = rig.desk / "Screenshot 2026-12-13 at 2.01.01 PM.png"
    _stage(rig, [shot], suggested="2026-12-13_디자인_Sketch-Layout.png",
           tags=["macOS", "Cache", "Sketch App", "Layout", "Archive", "Notifications", "courses"])
    [offer] = await files.discover(rig.state)
    assert offer.tag_note == "태그 2개를 붙여요."
    assert "Sketch App, Layout" in offer.details[-1]
    assert not offer.can_auto and shot.is_file()
    result = await files.execute(rig.state, offer)
    target = rig.dest / offer.name_example
    assert set(rig.state.platform.stat_identity(target).finder_tags) == {"Sketch App", "Layout"}
    assert rig.state.ledger.undo_batch(result.batch_id).restored_count == 1
    assert rig.state.platform.stat_identity(shot).finder_tags == []


@pytest.mark.usefixtures("enable_screenshots")
async def test_only_chosen_group_moves_and_undo_keeps_other_plans(rig):
    shots = [rig.desk / "Screenshot 0.png", rig.desk / "Screenshot 1 at 11.45.02\u202fAM.png"]
    others = [rig.downloads / "doc.pdf", rig.inbox / "note.md", rig.inbox / "memo.txt"]
    _stage(rig, [*shots, *others])
    offers = await files.discover(rig.state)
    assert sorted(o.kind for o in offers) == ["downloads", "files", "files", "screenshots"]
    assert all(not o.can_auto for o in offers)
    selected = next(o for o in offers if o.kind == "screenshots")
    assert selected.count == 2 and selected.naming_order == "keep"
    assert not selected.can_rename and not selected.name_example
    assert selected.details[0].endswith("/Screenshot 0.png")
    assert str(rig.desk.parent) not in str(selected.details) and "비공개" not in str(selected)
    with pytest.raises(ToctouAnchorDriftError):
        await files.execute(rig.state, selected, rule_id="weekly")
    result = await files.execute(rig.state, selected)
    assert all(not p.exists() and (rig.dest / p.name).exists() for p in shots)
    assert all(p.exists() for p in others)
    [remaining] = rig.state.orchestrator.list_inbox()
    assert remaining.plan_id != "source" and len(remaining.plan.actions) == 3
    assert rig.state.ledger.undo_batch(result.batch_id).restored_count == 2
    assert all(p.is_file() for p in shots + others)
    assert len(await files.discover(rig.state, scan=True)) == 3


async def test_stale_scope_sensitive_duplicate_and_collision_stay_put(rig):
    paths = [rig.inbox / f"lesson-{n}.txt" for n in range(5)]
    _stage(rig, paths)
    [before] = await files.discover(rig.state)
    with rig.state.db.write_transaction() as conn:
        conn.execute("UPDATE files SET contains_pii=1 WHERE current_path=?", (str(paths[0]),))
        conn.execute("UPDATE files SET is_dataless=1 WHERE current_path=?", (str(paths[1]),))
        conn.execute(
            """UPDATE action_batches SET plan_json=json_insert(plan_json,'$.actions[#]',
               json_extract(plan_json,'$.actions[2]'))"""
        )
    (rig.dest / f"file-{paths[3].name}").write_bytes(b"occupied")
    [after] = await files.discover(rig.state)
    assert after.count == 1 and paths[4].name in after.details[0]
    with pytest.raises(ToctouAnchorDriftError):
        await files.execute(rig.state, before)
    rig.dest.rename(rig.dest.with_name("old"))
    rig.dest.mkdir()
    (rig.dest / f"file-{paths[3].name}").write_bytes(b"occupied")
    [replacement] = await files.discover(rig.state)
    assert replacement.members == after.members and replacement.scope != after.scope
    with pytest.raises(ToctouAnchorDriftError):
        await files.execute(rig.state, after)
    assert all(p.exists() for p in paths)


@pytest.mark.parametrize("change", ["stop", "classification", "pii"])
async def test_recheck_consent_and_w1_eligibility_under_ledger_lock(rig, monkeypatch, change):
    state, service = rig.state, rig.service
    _rule(rig)
    (rig.downloads / "before.txt").write_text("DAS6035 lecture materials")
    await service.check()
    [before] = service.board().items
    await service.decide(before.id, accept=True)
    rule = service.repeat(before.id, 1, "auto")
    later = rig.downloads / "after.txt"
    later.write_text("DAS6035 lecture notes")
    state.steward_service.clock.advance(timedelta(days=1))
    prepare = state.ledger.prepare_entries

    def revoke_before_tx1(batch_id, plan):
        entries = prepare(batch_id, plan)
        if change == "stop":
            service.stop(rule.id)
        else:
            with state.db.write_transaction() as conn:
                if change == "classification":
                    conn.execute("UPDATE graduated_rules SET status='DISABLED'")
                else:
                    conn.execute(
                        "UPDATE files SET contains_pii=1 WHERE current_path=?", (str(later),)
                    )
        return entries

    monkeypatch.setattr(state.ledger, "prepare_entries", revoke_before_tx1)
    await service.check(scheduled=True)
    assert service.board().recent[0].status == "review" and not service.board().rules
    assert later.is_file() and not (rig.dest / later.name).exists()
    [pending] = state.orchestrator.list_inbox()
    assert pending.status == "AWAITING_APPROVAL"
    assert not state.ledger.get_batch_entries(pending.batch_id)


async def test_skip_applies_to_the_files_even_if_another_one_arrives(rig):
    _rule(rig)
    first = rig.downloads / "first.txt"
    first.write_text("DAS6035 lecture one")
    await rig.service.check()
    [pending] = rig.service.board().items
    await rig.service.decide(pending.id, accept=False)
    second = rig.downloads / "second.txt"
    second.write_text("DAS6035 lecture two")
    await rig.service.check()
    [fresh] = rig.service.board().items
    assert fresh.count == 1 and second.name in fresh.details[0]
    assert first.is_file() and second.is_file()


async def test_same_folder_and_extension_do_not_grant_auto_on_policy_or_action_change(
    rig, monkeypatch
):
    state = rig.state
    _rule(rig)
    path = rig.downloads / "lesson.txt"
    path.write_text("DAS6035 lecture materials")
    (rig.downloads / "another.txt").write_text("DAS6035 lecture notes")
    [first] = await files.discover(state, scan=True)
    assert first.can_auto and first.count == 2
    validate = state.policy.validate_plan

    def require_review(plan, **kwargs):
        if len(plan.actions) == 1:
            return validate(plan, **kwargs)
        return validate(plan, **kwargs).model_copy(
            update={"decision": "REQUIRE_APPROVAL", "effective_autonomy_tier": "L2"}
        )

    monkeypatch.setattr(state.policy, "validate_plan", require_review)
    [review] = await files.discover(state)
    assert not review.can_auto
    monkeypatch.setattr(state.policy, "validate_plan", validate)
    with state.db.write_transaction() as conn:
        conn.execute(
            """UPDATE action_batches SET plan_json=json_set(plan_json,
               '$.actions[0].finder_tags[1]', '추가 태그')"""
        )
    [changed] = await files.discover(state)
    assert not changed.can_auto and changed.scope != first.scope
    with pytest.raises(ToctouAnchorDriftError):
        await files.execute(state, first)
    assert path.is_file()


def test_short_timestamped_suggestion_uses_one_phrase_and_no_repeated_keywords():
    source = Path("Screenshot 2026-12-13 at 12.41.13 PM.png")
    suggested = Path("2026-12-13_프로젝트_따리-저장-공간-관리-및-알림-스크린샷.png")
    assert files._names(source, suggested) == {
        "first": "2026-12-13_12-41-13_저장 공간 관리.png",
        "last": "저장 공간 관리_2026-12-13_12-41-13.png",
    }
    assert files._names(source, Path("Swift-swift-빌드.png"))["first"].endswith("_Swift 빌드.png")
    assert not files._names(Path("Screenshot.png"), suggested)


@pytest.mark.usefixtures("enable_screenshots")
async def test_revise_screenshot_replaces_preview_and_only_latest_approval_moves(rig):
    shot = rig.desk / "스크린샷 2026-12-13 오후 12.41.13.png"
    _stage(rig, [shot], suggested="2026-12-13_따리-화면.png")
    service = rig.service
    await service.check()
    [original] = service.board().items
    assert original.naming_order == "first" and original.can_rename
    assert original.name_example == "2026-12-13_12-41-13_따리 화면.png"
    revised = await service.revise(original.id, order="last", remember=False)
    assert revised.id != original.id and revised.status == "pending" and not revised.can_auto
    assert revised.details[0].endswith("/따리 화면_2026-12-13_12-41-13.png")
    await service.check()
    assert service.board().items == [revised] and shot.is_file()
    with pytest.raises(ToctouAnchorDriftError):
        await service.decide(original.id, accept=True)
    with pytest.raises(ToctouAnchorDriftError):
        await service.revise(original.id, order="keep", remember=True)
    done = await service.decide(revised.id, accept=True)
    assert done.status == "done" and (rig.dest / revised.name_example).is_file()
    assert rig.state.ledger.undo_batch(done.batch_id).restored_count == 1
    assert shot.is_file()


@pytest.mark.usefixtures("enable_screenshots")
async def test_remembered_order_is_a_preview_only_and_keep_can_clear_it(rig):
    service = rig.service
    shot = rig.desk / "Screenshot 2026-12-13 at 12.02.03\u202fAM.png"
    _stage(rig, [shot], suggested="따리.png")
    await service.check()
    [first] = service.board().items
    revised = await service.revise(first.id, order="first", remember=True)
    assert revised.name_example == "2026-12-13_00-02-03_따리 캡처.png"
    once = await service.revise(revised.id, order="keep", remember=False)
    assert once.id not in (first.id, revised.id) and once.naming_order == "keep"
    second = rig.desk / "Screenshot 2026-12-13 at 1.00.01 PM.png"
    _stage(rig, [second], suggested="따리.png", plan_id="next")
    await service.check()
    items = service.board().items
    assert once in items
    [later] = [p for p in items if p.id != once.id]
    assert later.name_example == "2026-12-13_13-00-01_따리 캡처.png"
    assert later.naming_order == "first" and later.status == "pending" and not later.can_auto
    rig.state.steward_service.clock.advance(timedelta(seconds=1))
    reset = await service.revise(later.id, order="keep", remember=True)
    await service.check()
    assert service.board().items == [reset, once]
    await service.decide(reset.id, accept=False)
    third = rig.desk / "스크린샷 2026-12-13 오전 9.09.09.png"
    _stage(rig, [third], suggested="따리.png", plan_id="final")
    await service.check()
    [fresh] = [p for p in service.board().items if p.id != once.id]
    assert fresh.naming_order == "keep" and fresh.can_rename
    assert all(p.is_file() for p in (shot, second, third)) and not service.board().rules


@pytest.mark.parametrize("change", ["destination", "plan", "file"])
@pytest.mark.usefixtures("enable_screenshots")
async def test_renamed_shot_rechecks_original_and_preview_before_approval(rig, change):
    shot = rig.desk / "Screenshot 2026-12-13 at 1.25.01 PM.png"
    _stage(rig, [shot], suggested="화면.png")
    await rig.service.check()
    [before] = rig.service.board().items
    revised = await rig.service.revise(before.id, order="last", remember=False)
    target = rig.dest / "화면 캡처_2026-12-13_13-25-01.png"
    if change == "destination":
        target.symlink_to(shot)
    elif change == "plan":
        with rig.state.db.write_transaction() as conn:
            conn.execute(
                """UPDATE action_batches SET plan_json=json_set(
                   plan_json,'$.actions[0].new_basename','2026-12-13_화면.png')"""
            )
    else:
        shot.write_text("edited")
    with pytest.raises(ToctouAnchorDriftError):
        await rig.service.revise(revised.id, order="first", remember=True)
    with pytest.raises(ToctouAnchorDriftError):
        await rig.service.decide(revised.id, accept=True)
    assert shot.is_file() and (
        target.is_symlink() if change == "destination" else not target.exists()
    )


@pytest.mark.usefixtures("enable_screenshots")
async def test_concurrent_revision_and_skip_cannot_both_claim_a_pending_shot(rig):
    shot = rig.desk / "Screenshot 2026-12-13 at 1.00.00 PM.png"
    _stage(rig, [shot], suggested="창.png")
    await rig.service.check()
    [item] = rig.service.board().items
    results = await asyncio.gather(
        rig.service.revise(item.id, order="first", remember=True),
        rig.service.decide(item.id, accept=False),
        return_exceptions=True,
    )
    assert sum(isinstance(r, ToctouAnchorDriftError) for r in results) == 1
    assert shot.is_file() and not list(rig.dest.iterdir())


@pytest.mark.usefixtures("enable_screenshots")
async def test_legacy_pending_files_refresh_details_without_replaying_consent(rig):
    shot = rig.desk / "Screenshot 2026-12-13 at 2.01.01 PM.png"
    report = rig.downloads / "report.pdf"
    _stage(rig, [shot, report])
    await rig.service.check()
    with rig.state.db.write_transaction() as conn:
        conn.execute(
            """UPDATE mac_care_items SET payload_json=json_remove(payload_json,
                '$.explanation','$.destination','$.naming_order','$.can_rename','$.name_example')"""
        )
    await rig.service.check()
    current = rig.service.board().items
    assert len(current) == 2 and all(item.explanation and item.destination for item in current)
    assert shot.is_file() and report.is_file()


@pytest.mark.usefixtures("enable_screenshots")
def test_revision_endpoint_requires_auth_and_rejects_paths_and_collisions(rig):
    shot = rig.desk / "스크린샷 2026-12-13 오후 1.00.00.png"
    _stage(rig, [shot], suggested="따리.png")
    client = TestClient(rig.app, headers={"Authorization": "Bearer test"})
    target = rig.dest / "2026-12-13_13-00-00_따리 캡처.png"
    target.write_text("occupied")
    [item] = client.post("/api/v1/care/check").json()["items"]
    assert item["naming_order"] == "keep"
    url = f"/api/v1/care/items/{item['id']}/revise"
    args = {"order": "first", "remember": True}
    assert client.post(url, headers={"Authorization": "Bearer wrong"}, json=args).status_code == 401
    assert client.post(url, json={**args, "destination": "elsewhere"}).status_code == 400
    assert client.post(url, json={**args, "remember": "false"}).status_code == 400
    assert client.post(url, json=args).status_code == 409
    revised = client.post(url, json={"order": "last", "remember": False}).json()
    assert revised["id"] != item["id"] and revised["naming_order"] == "last"
    assert shot.is_file() and target.read_text() == "occupied"


@pytest.mark.usefixtures("enable_screenshots")
async def test_revised_name_is_independent_of_unused_name_and_old_buttons_never_revive(rig):
    shot = rig.desk / "Screenshot 2026-12-13 at 2.01.01 PM.png"
    _stage(rig, [shot], suggested="따리.png")
    await rig.service.check()
    [first] = rig.service.board().items
    revised = await rig.service.revise(first.id, order="last", remember=False)
    shadow = rig.dest / shot.name
    shadow.write_text("unrelated")
    await rig.service.check()
    assert [p.id for p in rig.service.board().items] == [revised.id]
    shadow.unlink()
    parked = shot.rename(rig.desk / "parked.png")
    await rig.service.check()
    assert not rig.service.board().items
    parked.rename(shot)
    await rig.service.check()
    [fresh] = rig.service.board().items
    assert fresh.id not in (first.id, revised.id)
    for expired in (first, revised):
        with pytest.raises(ToctouAnchorDriftError):
            await rig.service.decide(expired.id, accept=True)
    assert shot.is_file()
