"""Read-only cache questions over scheduled observations and verified moves."""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from project_cache_fixtures import age_cache
from test_mac_care_projects import care_for
from test_prepared_cleanup import MIB
from test_prepared_cleanup import rig as rig

from dahri_core.api.device_readings import DeviceReading
from dahri_core.care import projects
from dahri_core.conversation.engine import ConversationEngine, ConversationRequest
from dahri_core.maintenance.purge_scanner import plan_purge_artifacts
from dahri_core.maintenance.schemas import PurgePlanRequest
from dahri_core.onboarding.sample_seed import SAMPLE_PROMPT_HASH
from dahri_core.schemas import CleanupRunRecord
from dahri_core.steward import cache_followup
from dahri_core.steward.contracts import to_utc_iso
from dahri_core.steward.sampler import PathWalkResult


async def growth_offer(rig, monkeypatch):
    care = care_for(rig)
    monkeypatch.setattr(
        "dahri_core.steward.personal_caches.walk_path_size",
        lambda *a, **kw: PathWalkResult(bytes=320 * MIB, status="complete"),
    )
    rig.svc._observe_personal(rig.clock.advance(timedelta(minutes=30)), force=True)
    await care.check(scheduled=True)
    (offer,) = care.board().items
    return care, offer


async def test_growth_expires_on_same_offer_without_preparing_another_action(rig, monkeypatch):
    start = rig.clock.now()
    care, offer = await growth_offer(rig, monkeypatch)
    end = rig.clock.now()
    engine = ConversationEngine(care.state, care=care)
    care.state.apply_config(care.state.config.model_copy(update={"chat_provider": "local", "qwen_features_enabled": True}))
    model = AsyncMock(return_value="모델 답변")
    monkeypatch.setattr(care.state.inference, "converse", model)
    confirmations = dict(rig.svc._personal_confirmations)
    nonces = dict(rig.executor.nonce_store._entries)
    request = ConversationRequest(message="얼마나 늘었어?", care_item_id=offer.id)
    reply = await engine.converse(request)
    assert reply.kind == "reply" and reply.explained_by == "app" and reply.proposal_id is None
    assert "40.0 MiB" in reply.text and str(rig.root) not in reply.text
    for when in start, end:
        assert when.astimezone().strftime("%H:%M") in reply.text

    rig.clock.advance(timedelta(minutes=31))
    expired = await engine.converse(request)
    assert "확인할 수 없어요" in expired.text and "MiB" not in expired.text
    model.assert_not_awaited()
    assert confirmations == rig.svc._personal_confirmations
    assert nonces == rig.executor.nonce_store._entries
    assert all((path / "data").read_bytes() == b"fixture" for path in rig.paths)


async def recurring_offer(rig, *, mixed=False, moves=2):
    """Seed verified history, then let real observations detect each return."""
    caches, config = rig.svc.personal.caches, rig.svc.config
    paths = rig.paths[:1] if mixed else rig.paths
    for number in range(1, moves + 1):
        batch, run = f"b{number}", f"r{number}"
        stamp = to_utc_iso(rig.clock.advance(timedelta(minutes=1)))
        before = cache_followup.capture(caches, config, list(map(str, paths)), rig.clock.now())
        assert len(before) == len(paths)
        with rig.db.write_transaction() as conn:
            conn.execute(
                """INSERT INTO action_batches
                   (batch_id,plan_id,run_id,trigger_kind,autonomy_tier,status,policy_version,
                    model_digest,prompt_hash,approved_by,plan_json,verdict_json)
                   VALUES (?,?,?,'storage_xray','L3','VERIFIED','v','steward-static-recipe',
                           'h','user','{}','{}')""",
                (batch, f"p{number}", f"RUN-S-{run}"),
            )
            conn.execute(
                """INSERT INTO steward_cleanup_runs
                   (id,recipe_id,preview_hash,batch_id,started_at,finished_at,status)
                   VALUES (?,'path_quarantine','hash',?,?,?,'succeeded')""",
                (run, batch, stamp, stamp),
            )
            for seq, old in enumerate(before, 1):
                held = rig.root.parent / f"held-{batch}-{seq}"
                old.path.rename(held)
                conn.execute(
                    """INSERT INTO undo_ledger
                       (entry_id,batch_id,seq_in_batch,entry_kind,op_kind,state,pre_path,
                        pre_volume_uuid,pre_inode,pre_size_bytes,pre_mtime_ns,intended_path,intended_tags_json)
                       VALUES (?,?,?,'directory','quarantine_move','VERIFIED',?,'volume',?,12,1,?,'[]')""",
                    (f"{batch}-{seq}", batch, seq, str(old.path), old.inode, str(held)),
                )
        record = CleanupRunRecord(
            id=run,
            batch_id=batch,
            recipe_id="path_quarantine",
            preview_hash="hash",
            started_at=stamp,
            finished_at=stamp,
            status="succeeded",
        )
        cache_followup.record(caches, config, record, before)
        for path in paths:
            path.mkdir()
            (path / "data").write_bytes(b"fixture")
            age_cache(path, rig.clock.now())
        rig.svc._observe_personal(rig.clock.advance(timedelta(days=2)), force=True)
    care = care_for(rig)
    await care.check(scheduled=True)
    (offer,) = care.board().items
    return care, offer


async def test_manual_and_home_only_deselect_repeated_verified_returns(rig):
    care, offer = await recurring_offer(rig)
    first, second = map(str, rig.paths)
    with rig.db.write_transaction() as conn:
        conn.execute(
            "UPDATE undo_ledger SET state='ROLLED_BACK' WHERE batch_id='b1' AND pre_path=?",
            (second,),
        )

    detail = await care.read_detail(offer.id)
    care.state.handle_guard = rig.svc.personal.caches.project_handles
    request = PurgePlanRequest(roots=[str(rig.root)])
    now = rig.clock.now()
    plan = plan_purge_artifacts(care.state, request, now_epoch=now.timestamp())
    expected = {first: False, second: True}
    assert {t.source_path: t.recommended for t in detail.targets} == expected
    assert {i.path: i.selected_by_default for i in plan.items} == expected
    assert all(t.last_effect for t in detail.targets)
    assert all(i.churn_demoted and i.metadata["churn_note_ko"] for i in plan.items)

    # A user's explicit pause still takes precedence over the default for a single return.
    key = projects._targets(care.state, rig.paths)[rig.paths[1]]
    cache_followup.set_paused(rig.svc.personal.caches, care.state.config, now, key, True)
    paused = plan_purge_artifacts(care.state, request, now_epoch=now.timestamp())
    assert {i.path: i.selected_by_default for i in paused.items} == {first: False, second: False}
    cache_followup.set_paused(rig.svc.personal.caches, care.state.config, now, key, False)
    resumed = plan_purge_artifacts(care.state, request, now_epoch=now.timestamp())
    assert {i.path: i.selected_by_default for i in resumed.items} == expected


async def test_recurrence_uses_verified_moves_even_after_restart_and_excludes_undo(rig):
    _, offer = await recurring_offer(rig)
    care = care_for(rig)
    care.state.apply_config(care.state.config.model_copy(update={"chat_provider": "off"}))
    engine = ConversationEngine(care.state, care=care)
    request = ConversationRequest(message="이 캐시 또 쌓였어?", care_item_id=offer.id)
    reply = await engine.converse(request)
    assert reply.explained_by == "app" and reply.proposal_id is None
    assert all(word in reply.text for word in ("30일", "두 번 이상", "일주일", "90%", "그대로"))

    # A future sample must not cause the observer to fall back to older, complete records.
    with rig.db.write_transaction() as conn:
        conn.execute(
            """INSERT INTO personal_cache_samples
               SELECT source, scope, ?, complete, items_json FROM personal_cache_samples
               WHERE source='w3' ORDER BY measured_at DESC LIMIT 1""",
            (to_utc_iso(rig.clock.now() + timedelta(minutes=1)),),
        )
    future = await engine.converse(request)
    assert "확인할 수 없어요" in future.text and "그대로" not in future.text
    rig.clock.advance(timedelta(minutes=1))
    with rig.db.write_transaction() as conn:
        conn.execute("UPDATE undo_ledger SET state='ROLLED_BACK' WHERE batch_id='b1'")
    restored = await engine.converse(request)
    assert "확인할 수 없어요" in restored.text and "그대로" not in restored.text


async def test_mixed_recurrence_distinguishes_aggregate_from_last_cleanup(rig):
    care, offer = await recurring_offer(rig, mixed=True)
    care.state.apply_config(care.state.config.model_copy(update={"chat_provider": "off"}))
    care.state.remember_thread_care("cache", offer.id)
    engine = ConversationEngine(care.state, care=care)
    for question in ("지난번에도 금방 다시 쌓였어?", "그럼 왜 그대로 두는 게 좋아?"):
        reply = await engine.converse(ConversationRequest(message=question, thread_id="cache"))
        assert "2개 중 1개" in reply.text and "목록" in reply.text and "그대로" not in reply.text
        if question.startswith("지난번"):
            assert "나머지 1개" in reply.text and "90%" in reply.text
            assert "두 번" not in reply.text
        else:
            assert "두 번" in reply.text


async def test_last_cleanup_uses_first_return_even_if_later_size_changed(rig, monkeypatch):
    rig.paths.pop().rename(rig.root.parent / "other")
    size = 600
    monkeypatch.setattr(
        "dahri_core.steward.personal_caches.walk_path_size",
        lambda *a, **kw: PathWalkResult(bytes=size * MIB, status="complete"),
    )
    rig.svc._observe_personal(rig.clock.advance(timedelta(minutes=30)), force=True)
    size = 540
    care, _ = await recurring_offer(rig, moves=1)
    returned = rig.clock.now()
    size = 580
    rig.svc._observe_personal(rig.clock.advance(timedelta(hours=1)), force=True)
    await care.check(scheduled=True)
    (offer,) = care.board().items
    assert offer.count == 1
    care.state.apply_config(care.state.config.model_copy(update={"chat_provider": "local", "qwen_features_enabled": True}))
    model = AsyncMock(return_value="모델 답변")
    monkeypatch.setattr(care.state.inference, "converse", model)
    monkeypatch.setattr(rig.svc, "prepare_cleanup", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr(rig.svc.personal.caches, "_build_records", lambda *_: pytest.fail("scan"))
    confirmations = dict(rig.svc._personal_confirmations)
    nonces = dict(rig.executor.nonce_store._entries)
    targets = projects._targets(care.state, rig.paths)
    effect = projects.project_effects(care.state, targets)[rig.paths[0]]
    # The last-move description expires by move date, even if the return was more recent.
    cutoff = returned + timedelta(days=28)
    assert cache_followup.latest_effects(rig.db, cutoff, targets)
    assert not cache_followup.latest_effects(rig.db, cutoff + timedelta(seconds=1), targets)
    engine = ConversationEngine(care.state, care=care)
    request = ConversationRequest(message="지난번에도 금방 다시 쌓였어?", care_item_id=offer.id)
    reply = await engine.converse(request)
    assert reply.explained_by == "app" and reply.proposal_id is None
    assert "다시 쌓" in reply.text and "→" in effect
    for text in (effect, reply.text):
        assert "디스크 사용량" in text and "600.0 MiB" in text and "540.0 MiB" in text
        for when in (returned - timedelta(days=2), returned):
            assert when.astimezone().strftime("%m월 %d일 %H:%M") in text
        assert not any(word in text for word in ("580.0", "그대로", "두 번", str(rig.root)))
    rig.clock.advance(timedelta(minutes=31))
    expired = await engine.converse(request)
    assert "확인할 수 없어요" in expired.text and "MiB" not in expired.text
    model.assert_not_awaited()
    assert confirmations == rig.svc._personal_confirmations
    assert nonces == rig.executor.nonce_store._entries


async def test_last_cleanup_distinguishes_measurement_return_and_missing(rig, monkeypatch):
    third = rig.root / ".next"
    third.mkdir()
    (third / "data").write_bytes(b"fixture")
    age_cache(third, rig.clock.now())
    rig.platform.seed_file(third, is_directory=True)
    monkeypatch.setattr(
        "dahri_core.steward.personal_caches.walk_path_size",
        lambda path, **kw: PathWalkResult(
            bytes=(260 if path == rig.paths[0] else 300) * MIB, status="complete"
        ),
    )
    care, offer = await recurring_offer(rig, moves=1)
    assert offer.count == 3
    targets = projects._targets(care.state, [*rig.paths, third])
    effects = projects.project_effects(care.state, targets)
    assert third not in effects
    measured, returned = (effects[p] for p in rig.paths)
    assert "260.0 MiB" in measured and "다시 쌓" not in measured and "90%" not in measured
    assert "300.0 MiB 확인" in returned
    engine = ConversationEngine(care.state, care=care)
    request = ConversationRequest(message="지난번에도 금방 다시 쌓였어?", care_item_id=offer.id)
    reply = await engine.converse(request)
    assert "3개 중 2개" in reply.text and "그중 1개" in reply.text and "90%" in reply.text
    assert "나머지 1개" in reply.text and "목록" in reply.text
    assert "두 번" not in reply.text and "그대로" not in reply.text


@pytest.mark.parametrize(
    "case", ["undo", "sample", "future", "initial", "event", "baseline", "path", "newer"]
)
async def test_last_cleanup_skips_unverified_history(rig, case):
    care, offer = await recurring_offer(rig)
    targets = projects._targets(care.state, rig.paths)
    with rig.db.write_transaction() as conn:
        if case == "undo":
            conn.execute("UPDATE undo_ledger SET state='ROLLED_BACK' WHERE batch_id='b2'")
        elif case == "sample":
            conn.execute(
                "UPDATE action_batches SET prompt_hash=? WHERE batch_id='b2'", (SAMPLE_PROMPT_HASH,)
            )
        elif case == "future":
            conn.execute(
                "UPDATE cache_followups SET measured_at=?",
                (to_utc_iso(rig.clock.now() + timedelta(minutes=1)),),
            )
        elif case == "initial":
            conn.execute("""UPDATE cache_followups SET current_bytes=0, regenerated_at=NULL,
                measured_at=(SELECT finished_at FROM steward_cleanup_runs WHERE id='r2')""")
        elif case == "event":
            conn.execute("UPDATE cache_followup_events SET id='wrong-' || id")
        elif case == "baseline":
            conn.execute("UPDATE cache_followup_events SET before_bytes=before_bytes-1")
        elif case == "path":
            conn.execute("UPDATE undo_ledger SET pre_path=pre_path || '-other' WHERE batch_id='b2'")
        else:
            conn.execute(
                "UPDATE steward_cleanup_runs SET finished_at=? WHERE id='r1'",
                (to_utc_iso(rig.clock.now()),),
            )
    assert not projects.project_effects(care.state, targets)
    engine = ConversationEngine(care.state, care=care)
    request = ConversationRequest(message="지난번에도 금방 다시 쌓였어?", care_item_id=offer.id)
    reply = await engine.converse(request)
    assert "확인할 수 없어요" in reply.text and "90%" not in reply.text and "MiB" not in reply.text


async def test_only_selected_project_can_answer_even_when_model_is_available(rig, monkeypatch):
    care, offer = await growth_offer(rig, monkeypatch)
    care.state.apply_config(care.state.config.model_copy(update={"chat_provider": "local", "qwen_features_enabled": True}))
    model = AsyncMock(return_value="일반 대화")
    monkeypatch.setattr(care.state.inference, "converse", model)
    engine = ConversationEngine(care.state, care=care)
    care.state.remember_thread_care("conflict", "different-project")
    care.state.remember_thread_care("selected", offer.id)
    for question, selection in (
        ("얼마나 늘었어?", {"thread_id": "conflict", "care_item_id": offer.id}),
        ("얼마나 늘었어?", {"thread_id": "selected", "reading_id": "expired"}),
        ("얼마나 늘었어?", {"care_item_id": "missing"}),
        ("이 캐시 또 쌓였어?", {}),
        ("왜 그대로 두는 게 좋아?", {}),
    ):
        answer = await engine.converse(ConversationRequest(message=question, **selection))
        assert answer.explained_by == "app" and "빌드 캐시 제안" in answer.text
        assert (
            "열어 주세요" in answer.text
            and "MiB" not in answer.text
            and "그대로" not in answer.text
        )
    model.assert_not_awaited()

    for question in ("얼마나 늘었어요?", "이 캐시 얼마나 늘었어?"):
        bound = await engine.converse(ConversationRequest(thread_id="selected", message=question))
        assert "40.0 MiB" in bound.text
    general = await engine.converse(
        ConversationRequest(thread_id="other", message="얼마나 늘었어?")
    )
    assert general.text == "일반 대화"


async def test_project_explanation_no_guess_after_expiry_or_lookup_error(rig, monkeypatch):
    care, offer = await growth_offer(rig, monkeypatch)
    care.state.apply_config(care.state.config.model_copy(update={"chat_provider": "local", "qwen_features_enabled": True}))
    model = AsyncMock(return_value="999 MiB 늘었어요.")
    monkeypatch.setattr(care.state.inference, "converse", model)
    engine = ConversationEngine(care.state, care=care)
    request = ConversationRequest(message="설명해 줘", care_item_id=offer.id)
    rig.clock.advance(timedelta(minutes=31))
    expired = await engine.converse(request)
    assert expired.explained_by == "app" and "확인할 수 없어요" in expired.text
    assert "복원 대기함" in expired.text and "MiB" not in expired.text

    def failed_lookup(item_id):
        raise OSError("cannot read")

    monkeypatch.setattr(care, "get_item", failed_lookup)
    failed = await engine.converse(request)
    assert failed.explained_by == "app" and "열어 주세요" in failed.text
    model.assert_not_awaited()


async def test_non_project_reading_does_not_redirect_growth_to_previous_cache(rig, monkeypatch):
    care, offer = await growth_offer(rig, monkeypatch)
    state = care.state
    state.apply_config(state.config.model_copy(update={"chat_provider": "local", "qwen_features_enabled": True}))
    monkeypatch.setattr(state.inference, "converse", AsyncMock(return_value="일반 대화"))
    engine = ConversationEngine(state, care=care)
    state.remember_thread_care("previous", offer.id)
    for thread in ("previous", "fresh"):
        reading = DeviceReading(
            metric="memory", thread=thread, measured_at=rig.clock.now(), summary="", reason=""
        )
        state.device_readings[reading.id] = reading
        answer = await engine.converse(
            ConversationRequest(message="얼마나 늘었어?", thread_id=thread, reading_id=reading.id)
        )
        assert answer.text == "일반 대화"
