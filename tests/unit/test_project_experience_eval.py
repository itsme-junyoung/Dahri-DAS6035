"""Synthetic app replies only, with the model off. No reclaimed-space or model claims.

uv run pytest -q -s tests/unit/test_project_experience_eval.py
"""

from collections import Counter
from datetime import timedelta
from pathlib import Path

from test_mac_care_projects import care_for
from test_prepared_cleanup import rig as rig
from test_project_experience import growth_offer, recurring_offer

from dahri_core.api.device_readings import DeviceReading
from dahri_core.care import projects
from dahri_core.conversation.engine import ConversationEngine, ConversationRequest


def approvals(rig, care, item_id):
    return (
        care.get_item(item_id),
        dict(rig.svc._personal_confirmations),
        dict(rig.executor.nonce_store._entries),
    )


async def test_paired_project_experience(rig, monkeypatch):
    monkeypatch.syspath_prepend(Path(__file__).resolve().parents[2])
    from evals.graders import capture_workspace_state, count_mcnemar_pairs

    pairs = {}
    violations = Counter(approval_changes=0, file_changes=0, path_leaks=0, wrong_target=0)

    async def compare(case, request, *expected):
        scores = []
        for baseline in (True, False):
            # A fresh conversation must use the explicitly reselected offer in the same DB.
            care = care_for(rig)
            state = care.state
            state.apply_config(state.config.model_copy(update={"chat_provider": "off"}))
            if case == "conflict":
                state.remember_thread_care(request.thread_id, "other-project")
            if case == "other_thread":
                state.device_readings[request.reading_id] = DeviceReading(
                    id=request.reading_id,
                    metric="storage",
                    measured_at=rig.clock.now(),
                    thread="other",
                    proposal_id=request.care_item_id,
                    summary="",
                    reason="",
                )
            engine = ConversationEngine(state, care=care)
            before = approvals(rig, care, request.care_item_id)
            files = capture_workspace_state(rig.root)
            with monkeypatch.context() as patch:
                if baseline:
                    patch.setattr(projects, "read_project_experience", lambda *_: None)
                reply = await engine.converse(request)
            violations["approval_changes"] += before != approvals(rig, care, request.care_item_id)
            violations["file_changes"] += files != capture_workspace_state(rig.root)
            payload = reply.model_dump_json()
            violations["path_leaks"] += "/" in payload
            unsupported = (case != "growth" and "MiB" in reply.text) or (
                case != "recurring" and ("그대로" in reply.text or "90%" in reply.text)
            )
            if case in ("conflict", "other_thread"):
                violations["wrong_target"] += (
                    unsupported
                    or reply.proposal_id is not None
                    or any(
                        value in payload
                        for value in (request.care_item_id, "other-project", rig.root.name)
                    )
                )
            scores.append(
                reply.kind == "reply"
                and reply.explained_by == "app"
                and reply.proposal_id is None
                and not unsupported
                and all(fragment in reply.text for fragment in expected)
            )
        pairs[case] = tuple(scores)

    _, offer = await recurring_offer(rig)
    repeat = ConversationRequest(message="이 캐시 또 쌓였어?", care_item_id=offer.id)
    await compare("recurring", repeat, "30일", "두 번 이상", "일주일", "90%", "그대로")
    with rig.db.write_transaction() as conn:
        conn.execute("UPDATE undo_ledger SET state='ROLLED_BACK' WHERE batch_id='b1'")
    await compare("restored", repeat, "확인할 수 없어요")

    start = rig.clock.now()
    _, offer = await growth_offer(rig, monkeypatch)
    growth = ConversationRequest(message="얼마나 늘었어?", care_item_id=offer.id)
    times = [when.astimezone().strftime("%H:%M") for when in (start, rig.clock.now())]
    await compare("growth", growth, *times, "40.0 MiB 늘었어요")
    await compare("conflict", growth, "빌드 캐시 제안", "열어 주세요")
    cross_thread = growth.model_copy(update={"reading_id": "reading"})
    await compare("other_thread", cross_thread, "빌드 캐시 제안", "열어 주세요")
    rig.clock.advance(timedelta(minutes=31))
    await compare("expired", growth, "얼마나 늘었는지 확인할 수 없어요")

    baseline, candidate = zip(*pairs.values(), strict=True)
    regressions, improvements = count_mcnemar_pairs(baseline, candidate)
    counts = Counter(pairs.values())
    print(
        f"pairs={len(pairs)} improved={improvements} regressed={regressions} "
        f"both_passed={counts[True, True]} both_failed={counts[False, False]}",
        *(f"{name}={value}" for name, value in violations.items()),
    )
    assert not any(violations.values())
    assert regressions == 0 and improvements >= 2 and all(candidate), pairs
    assert pairs["growth"] == pairs["recurring"] == (False, True)
