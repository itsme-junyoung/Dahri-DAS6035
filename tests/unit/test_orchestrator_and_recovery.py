"""Unit tests for Wave 3 #07 W1 Orchestrator, ContextAssembler, Router, and 5-Stage Recovery."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dahri_core.config import DahriConfig, ModelProfileRegistry
from dahri_core.db.connection import Database
from dahri_core.errors import (
    LocalInferenceUnavailableError,
    PolicyDeniedError,
    ValidationDahriError,
)
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.memory_rule import NoOpMemoryRuleAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ActionBatchPlan,
    ArtifactObservation,
    FileAnchorStat,
    GraduatedRuleMatch,
    RuleSpec,
)


def _make_obs(
    *,
    file_id: str = "f-1",
    path: str = "/tmp/inbox/slide.png",
    ocr_text: str = "DAS6035 AI Agent Lecture 10",
    vlm_summary: str = "",
    contains_pii: bool = False,
) -> ArtifactObservation:
    p = Path(path)
    return ArtifactObservation(
        anchor=FileAnchorStat(
            file_id=file_id,
            volume_uuid="VOL-1",
            inode=100,
            sha256_head64k="abc123",
            hard_link_count=1,
            path=path,
            basename_nfc=p.name,
            size_bytes=512,
            mtime_ns=1_000_000,
        ),
        ext=p.suffix.lower(),
        uttype="public.png",
        perception_tier=1,
        ocr_text=ocr_text,
        vlm_summary=vlm_summary,
        contains_pii=contains_pii,
        observed_at=datetime.now(UTC),
    )


# --- Context Assembler (8192 & 4096 + Truncation Priority + KV Cache Hit) ---
def test_context_assembler_8192_and_4096_overflow_priority_and_kv_hit() -> None:
    from dahri_core.orchestrator.context_assembler import (
        assemble_context,
        compute_prefix_cache_hit_pct,
    )

    registry = ModelProfileRegistry()
    large_profile = registry.get("balanced-qwen-8b-q4")
    compact_profile = registry.get("compact-qwen-4b-q4")

    huge_history = "history_token " * 3000
    huge_retrieve = "retrieve_token " * 3000
    huge_memory = "memory_token " * 2000

    ctx_8192 = assemble_context(
        instr="SYSTEM_INSTR_IMMUTABLE",
        tools="TOOLS_SPEC_IMMUTABLE",
        retrieve=huge_retrieve,
        memory=huge_memory,
        history=huge_history,
        state="CURRENT_STATE_IMMUTABLE",
        profile=large_profile,
    )
    assert ctx_8192.tokens_instr <= 900
    assert ctx_8192.tokens_tools <= 800
    assert ctx_8192.tokens_retrieve <= 1200
    assert ctx_8192.tokens_memory <= 600
    assert ctx_8192.tokens_history <= 1500
    assert ctx_8192.tokens_state <= 800
    assert "SYSTEM_INSTR_IMMUTABLE" in ctx_8192.static_prefix
    assert "TOOLS_SPEC_IMMUTABLE" in ctx_8192.static_prefix
    assert "CURRENT_STATE_IMMUTABLE" in ctx_8192.dynamic_suffix

    # Proportional 4096 budget for compact-qwen-4b-q4
    ctx_4096 = assemble_context(
        instr="SYSTEM_INSTR_IMMUTABLE",
        tools="TOOLS_SPEC_IMMUTABLE",
        retrieve=huge_retrieve,
        memory=huge_memory,
        history=huge_history,
        state="CURRENT_STATE_IMMUTABLE",
        profile=compact_profile,
    )
    assert ctx_4096.tokens_instr <= 450
    assert ctx_4096.tokens_tools <= 400
    assert ctx_4096.tokens_retrieve <= 600
    assert ctx_4096.tokens_memory <= 300
    assert ctx_4096.tokens_history <= 750
    assert ctx_4096.tokens_state <= 400
    # Static prefix hash stays identical for identical instr+tools
    assert ctx_8192.prefix_hash == ctx_4096.prefix_hash

    # KV cache hit computation for both oMLX cached_tokens and Ollama prompt_eval_count
    assert compute_prefix_cache_hit_pct(cached_tokens=1500, total_prompt_tokens=2000) == 75.0
    assert (
        compute_prefix_cache_hit_pct(
            prompt_eval_count=400,
            total_prompt_tokens=2000,
            prefix_hash_matched=True,
        )
        == 80.0
    )
    assert compute_prefix_cache_hit_pct(cached_tokens=9999, total_prompt_tokens=1000) == 100.0
    assert compute_prefix_cache_hit_pct(cached_tokens=0, total_prompt_tokens=0) == 0.0


def test_compact_context_reserves_output_and_keeps_whole_korean_records() -> None:
    from dahri_core.orchestrator.context_assembler import assemble_context, estimate_tokens

    profile = ModelProfileRegistry().get("compact-qwen-4b-q4")
    state = "1. 수업 자료\n2. 견적서\n마지막 파일 제외, 원래 이름 유지"
    context = assemble_context(
        instr="파일 분류", tools="JSON", retrieve="", memory="",
        history="오래된 기록" * 400 + "\n최근에 고른 항목", state=state, profile=profile,
    )
    assert context.dynamic_suffix == "[HISTORY]\n최근에 고른 항목\n\n[STATE]\n" + state
    assert (
        estimate_tokens(context.static_prefix) + estimate_tokens(context.dynamic_suffix)
        + profile.context_budget.output_reserve
    ) <= profile.num_ctx

    with pytest.raises(ValidationDahriError):
        assemble_context(
            instr="파일 분류", tools="JSON", retrieve="", memory="", history="",
            state="강의 자료\n" * 600 + "마지막 파일 제외", profile=profile,
        )


# --- Router (DIRECT_RULE 0-token, T03 Ambiguity Gate, REACT, REFLECTION) ---
@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
def test_router_direct_rule_0_token_and_t03_ambiguity_gate() -> None:
    from dahri_core.orchestrator.router import route_observations

    class _RuleHitMemory(NoOpMemoryRuleAdapter):
        def match_tier0_rule(self, obs: ArtifactObservation) -> GraduatedRuleMatch | None:
            return GraduatedRuleMatch(
                rule_id="rule-das6035",
                spec=RuleSpec(
                    rule_id="rule-das6035",
                    match_ext=[".png"],
                    match_ocr_any=["DAS6035"],
                    action_op="write_tags",
                    action_tags=["DAS6035"],
                ),
            )

    # 1. Tier 0 rule match -> DIRECT_RULE (0 LLM tokens)
    obs_rule = _make_obs(ocr_text="DAS6035 강의 슬라이드")
    dec_rule = route_observations([obs_rule], memory_port=_RuleHitMemory())
    assert dec_rule.pattern == "DIRECT_RULE"
    assert dec_rule.matched_rule is not None
    assert dec_rule.matched_rule.rule_id == "rule-das6035"

    # 2. T03: Opaque sparse screenshot IMG_9999.png -> emits AmbiguityQuestion
    obs_ambig = _make_obs(path="/tmp/inbox/IMG_9999.png", ocr_text="", vlm_summary="")
    dec_ambig = route_observations([obs_ambig], memory_port=NoOpMemoryRuleAdapter())
    assert dec_ambig.ambiguity_question is not None
    assert dec_ambig.ambiguity_question.reason_code == "LOW_OCR_SIGNAL"
    diagram = _make_obs(
        path="/tmp/inbox/IMG_112.png", ocr_text="UI → API → DB",
        vlm_summary="시스템의 세 구성 요소가 화살표로 이어진 다이어그램입니다.",
    )
    assert route_observations([diagram], memory_port=NoOpMemoryRuleAdapter()).ambiguity_question is None
    assert 2 <= len(dec_ambig.ambiguity_question.options) <= 3

    # 3. T03: Conflicting multi-project signals -> MULTI_PROJECT AmbiguityQuestion
    obs_multi = _make_obs(
        path="/tmp/inbox/capture.png",
        ocr_text="DAS6035 연세 강의 과제 Traceback CUDA out of memory 영수증 결제",
    )
    dec_multi = route_observations([obs_multi], memory_port=NoOpMemoryRuleAdapter())
    assert dec_multi.ambiguity_question is not None
    assert dec_multi.ambiguity_question.reason_code == "MULTI_PROJECT"

    # 4. Single clear file with 0 memories -> DIRECT_1TURN
    obs_clear = _make_obs(path="/tmp/inbox/das6035_week10.png", ocr_text="DAS6035 AI Agent Week 10")
    dec_clear = route_observations([obs_clear], memory_port=NoOpMemoryRuleAdapter())
    assert dec_clear.pattern == "DIRECT_1TURN"
    assert dec_clear.ambiguity_question is None

    # 5. Batch >5 with potential collisions -> REFLECTION(max_rounds=1)
    batch_obs = [_make_obs(file_id=f"f-{i}", path=f"/tmp/inbox/slide_{i}.png") for i in range(6)]
    dec_ref = route_observations(batch_obs, memory_port=NoOpMemoryRuleAdapter(), has_potential_collision=True)
    assert dec_ref.pattern == "REFLECTION"
    assert dec_ref.max_rounds == 1


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
async def test_question_options_and_original_name_survive_failed_answer(tmp_path: Path) -> None:
    from dahri_core.orchestrator.loop import StagedRunResult, W1StewardOrchestrator

    inbox, archive, projects = tmp_path / "inbox", tmp_path / "archive", tmp_path / "projects"
    cfg = DahriConfig(
        data_dir=tmp_path / "data", w1_managed_roots=[inbox],
        canonical_destinations={"archive": archive, "projects": projects},
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)
    orch = W1StewardOrchestrator(
        config=cfg, db=db, platform=platform, policy=policy, ledger=ledger,
        inference=FakeInferenceAdapter(canned_description="그림 중앙에 작은 사각형과 물음표가 보입니다."),
        resize_fn=lambda _p: b"jpg", double_stat_ms=0,
    )
    photo = inbox / "IMG_314.png"
    platform.seed_file(photo, content=b"photo", ocr_text="17:26 ?", finder_tags=["소장"])
    first = await orch.scan_and_stage([photo])
    q = first.plan.ambiguity_question
    assert q and q.reason_code == "LOW_OCR_SIGNAL" and not first.plan.actions

    async def answer(option: str) -> StagedRunResult:
        return await orch.answer_question(
            plan_id=first.plan.plan_id, question_id=q.question_id, selected_option=option,
        )

    with pytest.raises(ValidationDahriError):
        await answer("archive")
    platform.seed_file(archive / photo.name, content=b"other")
    with pytest.raises(PolicyDeniedError) as conflict:
        await answer("보관함 (Archive)")
    assert "E_PATH_COLLISION" in conflict.value.details["denial_codes"]
    assert ledger.get_batch_status(first.batch_id) == "AWAITING_ANSWER"
    # A failed insert must roll back the question retirement in the same transaction.
    with pytest.raises(ValidationDahriError, match="Duplicate"):
        ledger.stage_batch(first.plan, first.verdict, answer_to_plan_id=first.plan.plan_id)
    assert ledger.get_batch_status(first.batch_id) == "AWAITING_ANSWER"
    resolved = await answer("프로젝트 (Projects)")
    assert resolved.status == "AWAITING_APPROVAL"
    assert resolved.plan.actions[0].destination_root_id == "projects"
    assert resolved.plan.actions[0].new_basename == photo.name
    assert platform.stat_identity(photo).finder_tags == ["소장"]
    with pytest.raises(ValidationDahriError):
        await answer("프로젝트 (Projects)")
    assert len(orch.list_inbox()) == 1

    another = inbox / "IMG_512.png"
    platform.seed_file(another, content=b"another", ocr_text="08:22")
    second = await orch.scan_and_stage([another])
    question = second.plan.ambiguity_question
    assert question
    soft = await orch.answer_question(
        plan_id=second.plan.plan_id, question_id=question.question_id,
        selected_option="태그만 붙이기",
    )
    assert soft.status == "AWAITING_APPROVAL"
    assert [a.op for a in soft.plan.actions] == ["write_tags"]

    replaced = inbox / "IMG_810.png"
    platform.seed_file(replaced, content=b"old", ocr_text="?")
    third = await orch.scan_and_stage([replaced])
    pending = third.plan.ambiguity_question
    assert pending
    platform.seed_file(replaced, content=b"replacement", ocr_text="new photo")
    with pytest.raises(ValidationDahriError):
        await orch.answer_question(
            plan_id=third.plan.plan_id, question_id=pending.question_id,
            selected_option="프로젝트 (Projects)",
        )
    assert ledger.get_batch_status(third.batch_id) == "AWAITING_ANSWER"


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
@pytest.mark.parametrize("scenario", ["existing", "rule", "batch"])
async def test_preserved_name_collision_refuses_move(tmp_path: Path, scenario: str) -> None:
    from dahri_core.orchestrator.loop import W1StewardOrchestrator

    inbox, dest = tmp_path / "inbox", tmp_path / "lectures"
    cfg = DahriConfig(data_dir=tmp_path / "data", w1_managed_roots=[inbox],
                      canonical_destinations={"courses": dest})
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)
    orch = W1StewardOrchestrator(
        config=cfg, db=db, platform=platform, policy=policy, ledger=ledger,
        inference=FakeInferenceAdapter(), resize_fn=lambda _p: b"jpg", double_stat_ms=0,
    )
    note = inbox / "Lecture_Notes.png"
    src = platform.seed_file(note, content=b"new", ocr_text="Lecture 4 - Introduction to statistics")
    if scenario == "rule":
        class _MoveRule(NoOpMemoryRuleAdapter):
            def match_tier0_rule(self, obs: ArtifactObservation) -> GraduatedRuleMatch:
                return GraduatedRuleMatch(
                    rule_id="lecture",
                    spec=RuleSpec(
                        rule_id="lecture", match_ext=[".png"], match_ocr_any=["lecture"],
                        action_op="tag_and_move_rename", destination_root_id="courses",
                        action_tags=["course"],
                    ),
                )

        orch.memory_rule = _MoveRule()
    other = (inbox / "week2" if scenario == "batch" else dest) / "lecture_notes.png"
    existing = platform.seed_file(other, content=b"existing", ocr_text="Lecture 3 - Statistics")
    with pytest.raises(PolicyDeniedError) as conflict:
        await orch.scan_and_stage([note, other] if scenario == "batch" else [note])
    assert "E_PATH_COLLISION" in conflict.value.details["denial_codes"]
    assert not orch.list_inbox()
    assert platform.stat_identity(note) == src
    assert platform.stat_identity(Path(existing.path)) == existing


# --- 5-Stage Dynamic Recovery (T22 REPAIR & T23 Loop Ceiling ESCALATE) ---
async def test_t22_and_t23_five_stage_dynamic_recovery() -> None:
    from dahri_core.orchestrator.recovery import DynamicRecoveryController

    controller = DynamicRecoveryController(retry_backoff_ms=(0, 0))

    # T22: Invalid JSON / Pydantic ValidationError -> REPAIR succeeds on 2nd attempt
    attempts = 0
    received_errors: list[str | None] = []

    async def _flaky_json_planner(repair_feedback: str | None) -> ActionBatchPlan:
        nonlocal attempts
        attempts += 1
        received_errors.append(repair_feedback)
        if attempts == 1:
            raise json.JSONDecodeError("Expecting value", "{bad", 1)
        return ActionBatchPlan(
            plan_id="PLAN-REPAIRED",
            policy_version="1.0",
            routing_pattern="DIRECT_1TURN",
            autonomy_tier_requested="L1",
            actions=[],
        )

    outcome = await controller.run_with_recovery(_flaky_json_planner)
    assert outcome.succeeded is True
    assert outcome.plan is not None
    assert outcome.plan.plan_id == "PLAN-REPAIRED"
    assert any(step.stage == "REPAIR" for step in outcome.history)
    assert received_errors[1] is not None

    # T22: Exhausted REPAIR (>2 rounds) -> ESCALATE
    async def _always_bad_schema(_repair_feedback: str | None) -> ActionBatchPlan:
        ActionBatchPlan.model_validate({"plan_id": 123})  # missing required fields
        raise AssertionError("unreachable")

    bad_outcome = await controller.run_with_recovery(_always_bad_schema)
    assert bad_outcome.succeeded is False
    assert bad_outcome.final_stage == "ESCALATE"
    assert bad_outcome.target_status == "NEEDS_REVIEW"

    # T23: REACT max_steps=3 / REFLECTION max_rounds=1 ceiling -> ESCALATE
    ceiling_outcome = controller.enforce_loop_ceiling(
        routing_pattern="REACT",
        step_index=3,
        repeated_observations=0,
    )
    assert ceiling_outcome is not None
    assert ceiling_outcome.final_stage == "ESCALATE"

    repeat_outcome = controller.enforce_loop_ceiling(
        routing_pattern="REACT",
        step_index=1,
        repeated_observations=2,
    )
    assert repeat_outcome is not None
    assert repeat_outcome.final_stage == "ESCALATE"

    # T19 / T21: PolicyDeniedError / LocalInferenceUnavailableError immediately ESCALATE
    async def _policy_boom(_repair_feedback: str | None) -> ActionBatchPlan:
        raise PolicyDeniedError("Sacred fence hit")

    pol_outcome = await controller.run_with_recovery(_policy_boom)
    assert pol_outcome.final_stage == "ESCALATE"

    async def _inf_down(_repair_feedback: str | None) -> ActionBatchPlan:
        raise LocalInferenceUnavailableError("oMLX offline")

    inf_outcome = await controller.run_with_recovery(_inf_down)
    assert inf_outcome.final_stage == "ESCALATE"


# --- Queue(maxsize=256) Overflow Dirty-Root Coalescing (T29) ---
async def test_t29_watch_queue_256_overflow_coalesces_dirty_roots() -> None:
    from dahri_core.orchestrator.loop import WatchEventCoalescer
    from dahri_core.schemas import FsWatchEvent

    coalescer = WatchEventCoalescer(maxsize=256)
    root = "/Users/tester/DahriDogfood/inbox"

    for i in range(300):
        coalescer.enqueue(
            FsWatchEvent(
                path=f"{root}/img_{i}.png",
                kind="created",
                event_id=i + 1,
                timestamp_ns=1_000 + i,
            ),
            root=root,
        )

    assert coalescer.overflow_count > 0
    dirty = coalescer.drain_dirty_roots()
    assert root in dirty
    assert coalescer.qsize() <= 256


# --- Orchestrator DIRECT_RULE 0-token + Trace Spans + PII Redaction ---
@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
async def test_orchestrator_direct_rule_zero_tokens_and_redacted_traces(tmp_path: Path) -> None:
    from dahri_core.orchestrator.loop import W1StewardOrchestrator

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    cfg = DahriConfig.from_data_dir(tmp_path / "dahri").model_copy(
        update={"w1_managed_roots": [inbox]}
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()

    platform = InMemoryFakePlatformAdapter()
    slide = inbox / "das6035_note.png"
    platform.seed_file(
        slide,
        content=b"png-bytes",
        ocr_text="DAS6035 AI Agent Design and Applications Week 10 Lecture Slide Summary — 연세대학교 기말과제",
    )

    inference = FakeInferenceAdapter()
    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)

    class _ActiveRuleMem(NoOpMemoryRuleAdapter):
        def match_tier0_rule(self, obs: ArtifactObservation) -> GraduatedRuleMatch | None:
            return GraduatedRuleMatch(
                rule_id="rule-das6035",
                spec=RuleSpec(
                    rule_id="rule-das6035",
                    match_ext=[".png"],
                    match_ocr_any=["DAS6035"],
                    action_op="write_tags",
                    action_tags=["DAS6035"],
                ),
            )

    orch = W1StewardOrchestrator(
        config=cfg,
        db=db,
        platform=platform,
        inference=inference,
        policy=policy,
        ledger=ledger,
        memory_rule=_ActiveRuleMem(),
        double_stat_ms=0,
    )
    result = await orch.scan_and_stage([slide])
    assert result.plan.routing_pattern == "DIRECT_RULE"
    # Zero plan_batch LLM calls made for Tier 0 graduated rule
    assert "plan_batch" not in inference.calls

    # Verify trace_spans persisted without raw OCR text
    with db.read_connection() as conn:
        spans = conn.execute("SELECT * FROM trace_spans WHERE run_id = ?", (result.run_id,)).fetchall()
        assert len(spans) >= 3
        for sp in spans:
            assert "DAS6035 강의 슬라이드 요약" not in str(sp["payload_summary_json"])


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
def test_router_skips_folder_ambiguity_for_in_place_modes() -> None:
    from dahri_core.orchestrator.router import route_observations

    obs_ambig = _make_obs(path="/tmp/inbox/IMG_9999.png", ocr_text="", vlm_summary="")

    # Default move_and_rename preserves T03 ambiguity question
    dec_move = route_observations([obs_ambig], memory_port=NoOpMemoryRuleAdapter())
    assert dec_move.ambiguity_question is not None

    # In-place modes skip folder-move ambiguity prompts
    dec_tag = route_observations(
        [obs_ambig], memory_port=NoOpMemoryRuleAdapter(), organization_mode="tag_in_place"
    )
    assert dec_tag.ambiguity_question is None

    dec_rename = route_observations(
        [obs_ambig], memory_port=NoOpMemoryRuleAdapter(), organization_mode="rename_in_place"
    )
    assert dec_rename.ambiguity_question is None


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
@pytest.mark.usefixtures("enable_screenshots")
async def test_orchestrator_3tier_modes_per_root_collision_degrade_and_debug_events(
    tmp_path: Path,
) -> None:
    from dahri_core.observability.debug_log import DebugActivityLogger
    from dahri_core.orchestrator.loop import W1StewardOrchestrator

    inbox_rename = tmp_path / "desktop"
    inbox_tag = tmp_path / "archive_inbox"
    courses_dir = tmp_path / "sorted" / "Courses"
    inbox_rename.mkdir(parents=True)
    inbox_tag.mkdir(parents=True)
    courses_dir.mkdir(parents=True)

    cfg = DahriConfig(
        data_dir=tmp_path / "dahri",
        w1_managed_roots=[inbox_rename, inbox_tag],
        canonical_destinations={
            **DahriConfig.from_data_dir(tmp_path / "dahri").canonical_destinations,
            "courses": courses_dir,
        },
        organization_mode="move_and_rename",
        root_organization_modes={
            str(inbox_rename): "rename_in_place",
            str(inbox_tag): "tag_in_place",
        },
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()

    platform = InMemoryFakePlatformAdapter()
    # Two opaque screenshots producing the same semantic name -> intra-batch -2 suffix!
    shot1 = inbox_rename / "스크린샷 2026-12-08 오후 1.22.10.png"
    shot2 = inbox_rename / "스크린샷 2026-12-08 오후 1.22.25.png"
    clean_named = inbox_rename / "2026-12-08_DAS6035_강의요약.png"
    tag_only_file = inbox_tag / "Screenshot 2026-12-08 at 1.00.00 PM.png"

    platform.seed_file(shot1, content=b"img1", ocr_text="DAS6035 AI Agent Architecture Week 10")
    platform.seed_file(shot2, content=b"img2", ocr_text="DAS6035 AI Agent Architecture Week 10")
    platform.seed_file(clean_named, content=b"img3", ocr_text="DAS6035 AI Agent Architecture Week 10")
    platform.seed_file(tag_only_file, content=b"img4", ocr_text="DAS6035 AI Agent Architecture Week 10")

    dbg = DebugActivityLogger(log_path=cfg.debug_log_path, level="DEBUG")
    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)
    orch = W1StewardOrchestrator(
        config=cfg,
        db=db,
        platform=platform,
        inference=FakeInferenceAdapter(),
        policy=policy,
        ledger=ledger,
        debug_logger=dbg,
        resize_fn=lambda _p: b"jpg",
        double_stat_ms=0,
    )

    # 1. Mixed batch honoring per-root modes (rename_in_place + tag_in_place) + clean degrade + -2 suffix
    staged = await orch.scan_and_stage([shot1, shot2, clean_named, tag_only_file])
    by_src = {a.source_path: a for a in staged.plan.actions}
    assert by_src[str(shot1)].op == "rename"
    assert by_src[str(shot1)].destination_root_id is None
    assert by_src[str(shot1)].new_basename is not None
    assert by_src[str(shot1)].new_basename.startswith("2026-12-08_DAS6035_")

    assert by_src[str(shot2)].op == "rename"
    assert by_src[str(shot2)].new_basename is not None
    assert by_src[str(shot2)].new_basename.endswith("-2.png")
    assert by_src[str(shot2)].new_basename != by_src[str(shot1)].new_basename

    # Already-semantic basename degrades cleanly to write_tags
    assert by_src[str(clean_named)].op == "write_tags"
    assert by_src[str(clean_named)].new_basename is None

    # Root configured with tag_in_place emits write_tags
    assert by_src[str(tag_only_file)].op == "write_tags"
    assert by_src[str(tag_only_file)].destination_root_id is None
    assert by_src[str(tag_only_file)].new_basename is None

    # 2. Explicit organization_mode="move_and_rename" overrides per-root rename_in_place
    staged_move = await orch.scan_and_stage([shot1], organization_mode="move_and_rename")
    assert len(staged_move.plan.actions) == 1
    act_move = staged_move.plan.actions[0]
    assert act_move.op == "tag_and_move_rename"
    assert act_move.destination_root_id == "courses"
    assert act_move.new_basename is not None
    assert act_move.new_basename.startswith("2026-12-08_DAS6035_")

    # Verify structured debug events emitted
    entries, _ = dbg.tail(limit=50)
    recent_events = [entry.event for entry in entries]
    assert "mode_resolved" in recent_events
    assert "semantic_rename" in recent_events


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
@pytest.mark.usefixtures("enable_screenshots")
async def test_orchestrator_direct_rule_rename_pii_zero_llm_zero_embedder_and_ttl_coalesce(
    tmp_path: Path,
) -> None:
    from dahri_core.index.hybrid_index import PII_REDACTED_SNIPPET, HybridKnowledgeIndex
    from dahri_core.orchestrator.loop import W1StewardOrchestrator
    from dahri_core.schemas import AssembledContext

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    cfg = DahriConfig(
        data_dir=tmp_path / "dahri",
        w1_managed_roots=[inbox],
        organization_mode="rename_in_place",
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()

    # 1. DIRECT_RULE with action_op="rename" renders semantic filename with collision suffixing
    shot = inbox / "Screenshot 2026-12-08 at 1.00.00 PM.png"
    platform.seed_file(shot, content=b"s", ocr_text="DAS6035 Week 11 Agentic Context")

    class _RenameRuleMem(NoOpMemoryRuleAdapter):
        def match_tier0_rule(self, obs: ArtifactObservation) -> GraduatedRuleMatch | None:
            return GraduatedRuleMatch(
                rule_id="rule-rename-das",
                spec=RuleSpec(
                    rule_id="rule-rename-das",
                    match_ext=[".png"],
                    match_ocr_any=["DAS6035"],
                    action_op="rename",
                    action_tags=["DAS6035"],
                    destination_root_id=None,
                    rename_template="{YYYY-MM-DD}_{주제}_{핵심요약}",
                ),
            )

    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)
    inf_rule = FakeInferenceAdapter()
    orch_rule = W1StewardOrchestrator(
        config=cfg,
        db=db,
        platform=platform,
        inference=inf_rule,
        policy=policy,
        ledger=ledger,
        memory_rule=_RenameRuleMem(),
        resize_fn=lambda _p: b"jpg",
        double_stat_ms=0,
    )
    res_rule = await orch_rule.scan_and_stage([shot])
    assert res_rule.plan.routing_pattern == "DIRECT_RULE"
    assert res_rule.plan.actions[0].op == "rename"
    assert res_rule.plan.actions[0].new_basename is not None
    assert res_rule.plan.actions[0].new_basename.startswith("2026-12-08_DAS6035_")
    assert "plan_batch" not in inf_rule.calls

    # 2. PII zero-LLM (both sole PII batch & mixed batch) + zero-embedder + FTS isolation + redacted snippet
    pii_file = inbox / "secret_rrn_capture.png"
    clean_file = inbox / "Screenshot 2026-12-08 at 2.00.00 PM.png"
    platform.seed_file(
        pii_file,
        content=b"pii-img",
        ocr_text="주민등록번호 990101-1234567 인증번호 482910",
    )
    platform.seed_file(
        clean_file,
        content=b"clean-img",
        ocr_text="Traceback (most recent call last):\nRuntimeError: CUDA out of memory",
    )

    recorded_prompts: list[str] = []

    class _SpyInference(FakeInferenceAdapter):
        async def plan_batch(
            self, assembled_prompt: AssembledContext, *, keep_alive: str
        ) -> ActionBatchPlan:
            recorded_prompts.append(assembled_prompt.dynamic_suffix)
            return await super().plan_batch(assembled_prompt, keep_alive=keep_alive)

    spy_inf = _SpyInference()
    orch = W1StewardOrchestrator(
        config=cfg,
        db=db,
        platform=platform,
        inference=spy_inf,
        policy=policy,
        ledger=ledger,
        resize_fn=lambda _p: b"jpg",
        double_stat_ms=0,
    )

    # Sole PII batch -> 0 calls to extract_untrusted and 0 calls to plan_batch!
    res_pii_only = await orch.scan_and_stage([pii_file])
    assert spy_inf.calls == []
    assert res_pii_only.plan.actions[0].op == "write_tags"
    assert res_pii_only.verdict.effective_autonomy_tier == "L2"

    # Mixed batch -> PII filename and OCR text NEVER appear in plan_batch prompt!
    res_mixed = await orch.scan_and_stage([pii_file, clean_file])
    assert len(recorded_prompts) == 1
    assert "secret_rrn_capture.png" not in recorded_prompts[0]
    assert "990101-1234567" not in recorded_prompts[0]
    mixed_by_src = {a.source_path: a for a in res_mixed.plan.actions}
    assert mixed_by_src[str(pii_file)].op == "write_tags"
    assert mixed_by_src[str(clean_file)].op == "rename"

    # HybridKnowledgeIndex: zero embed() calls on PII, no raw PII in FTS, redacted RecallHit snippet
    idx = HybridKnowledgeIndex(db=db, inference=spy_inf, config=cfg, platform=platform)
    pii_obs = next(o for o in res_pii_only.observations if o.contains_pii)
    embed_before = spy_inf.calls.count("embed")
    idx.upsert_observation(pii_obs, tags=["영수증", "개인정보확인"])
    assert spy_inf.calls.count("embed") == embed_before
    # Raw RRN must NOT be searchable via FTS
    assert idx.search("990101-1234567", limit=5) == []
    # Safe tag IS searchable and returns redacted snippet
    tag_hits = idx.search("영수", limit=5)
    assert len(tag_hits) == 1
    assert tag_hits[0].snippet == PII_REDACTED_SNIPPET

    # 3. TTL UTC 'Z' normalization & COALESCE preservation across rescans
    with db.read_connection() as conn:
        first_ttl = conn.execute(
            "SELECT ttl_expires_at FROM files WHERE file_id = ?",
            (pii_obs.anchor.file_id,),
        ).fetchone()["ttl_expires_at"]
    assert first_ttl is not None and str(first_ttl).endswith("Z")

    # Rescanning the same file later MUST preserve the original ttl_expires_at
    await orch.scan_and_stage([pii_file])
    with db.read_connection() as conn:
        second_ttl = conn.execute(
            "SELECT ttl_expires_at FROM files WHERE file_id = ?",
            (pii_obs.anchor.file_id,),
        ).fetchone()["ttl_expires_at"]
    assert second_ttl == first_ttl


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
async def test_discovery_skips_only_unchanged_pending_files(tmp_path: Path) -> None:
    import asyncio

    from dahri_core.orchestrator.loop import W1StewardOrchestrator

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    cfg = DahriConfig.from_data_dir(tmp_path / "dahri").model_copy(
        update={"w1_managed_roots": [inbox], "organization_mode": "rename_in_place"}
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    a, b = inbox / "IMG_0001.png", inbox / "IMG_0002.png"
    for path in (a, b):
        platform.seed_file(path, content=b"test", ocr_text="DAS6035 AI Agent Week 12 Evaluation")
    inference = FakeInferenceAdapter()
    policy = PolicyBroker(platform=platform, config=cfg)
    orch = W1StewardOrchestrator(
        config=cfg, db=db, platform=platform, inference=inference, policy=policy,
        ledger=TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg),
        resize_fn=lambda _p: b"jpg", double_stat_ms=0,
    )
    first, duplicate = await asyncio.gather(
        orch.scan_new_files([a]), orch.scan_new_files([a], trigger_kind="fsevents")
    )
    assert first and first.status == "AWAITING_APPROVAL"
    assert duplicate is None
    calls = list(inference.calls)
    assert await orch.scan_new_files([a]) is None
    assert inference.calls == calls
    mixed = await orch.scan_new_files([a, b, b], trigger_kind="fsevents")
    assert mixed and [obs.anchor.path for obs in mixed.observations] == [str(b)]
    assert len(orch.list_inbox()) == 2
    assert await orch.scan_new_files([a], organization_mode="tag_in_place") is not None
    platform._entries[str(a)].content = b"edit"
    assert await orch.scan_new_files([a]) is not None


def test_collect_eligible_scan_paths_and_ledger_batch_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dahri_core.orchestrator.loop import collect_eligible_scan_paths
    from dahri_core.schemas import SacredFences

    monkeypatch.setenv("HOME", str(tmp_path))
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    doc_md = inbox / "notes.md"
    img_png = inbox / "slide.png"
    secret_env = inbox / ".env.txt"
    hidden_txt = inbox / ".hidden.txt"
    outside_real = tmp_path / "outside.png"
    sym_png = inbox / "link.png"
    agent_dir = tmp_path / ".claude"
    agent_file = agent_dir / "trace.md"
    agent_dir.mkdir()
    for f in (doc_md, img_png, secret_env, hidden_txt, outside_real, agent_file):
        f.write_bytes(b"data")
    sym_png.symlink_to(outside_real)

    fences = SacredFences(secret_filename_globs=(".env*",))
    collected = collect_eligible_scan_paths(
        [inbox, agent_dir, sym_png],
        sacred_fences=fences,
    )
    assert collected == sorted([doc_md.resolve(), img_png.resolve()])
    assert collect_eligible_scan_paths([inbox], max_files=1, sacred_fences=fences) == [
        sorted([doc_md.resolve(), img_png.resolve()])[0]
    ]

    cfg = DahriConfig.from_data_dir(tmp_path / "dahri").model_copy(
        update={"w1_managed_roots": [inbox]}
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)

    with db.write_transaction() as conn:
        conn.execute(
            """INSERT INTO action_batches (
                   batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                   policy_version, model_digest, prompt_hash, plan_json, verdict_json
               ) VALUES ('B-1', 'P-1', 'R-1', 'manual', 'L1', 'AWAITING_APPROVAL', '1.0', 'm', 'h', '{"plan_id":"P-1","policy_version":"1.0","routing_pattern":"DIRECT_1TURN","autonomy_tier_requested":"L1","actions":[]}', '{"plan_id":"P-1","decision":"REQUIRE_APPROVAL","effective_autonomy_tier":"L1","denial_codes":[]}')"""
        )
        conn.execute(
            """INSERT INTO action_batches (
                   batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                   policy_version, model_digest, prompt_hash, plan_json, verdict_json
               ) VALUES ('B-2', 'P-2', 'R-2', 'manual', 'L1', 'COMMITTING', '1.0', 'm', 'h', '{"plan_id":"P-2","policy_version":"1.0","routing_pattern":"DIRECT_1TURN","autonomy_tier_requested":"L1","actions":[]}', '{"plan_id":"P-2","decision":"REQUIRE_APPROVAL","effective_autonomy_tier":"L1","denial_codes":[]}')"""
        )

    assert ledger.reject_batch("B-1") is True
    assert ledger.reject_batch("B-1") is False
    assert ledger.reject_batch("B-2") is False
    assert ledger.get_batch_status("B-1") == "REJECTED"
    assert ledger.get_entries_for_batches(["B-1", "B-2"]) == {"B-1": [], "B-2": []}
