"""Direct unit tests for ConversationEngine without FastAPI create_app() or TestClient."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from dahri_core.api.sse import SseBroadcaster
from dahri_core.care.service import MacCare
from dahri_core.care.types import CareItem, Proposal
from dahri_core.config import DahriConfig
from dahri_core.conversation import (
    ConversationEngine,
    ConversationRequest,
    ProviderChoice,
    build_proposal_context,
    compact_message,
    deterministic_proposal_fallback,
    finalize_model_answer,
)
from dahri_core.db.connection import Database
from dahri_core.errors import (
    BatchAlreadyCommittingError,
    LocalInferenceUnavailableError,
)
from dahri_core.models.manager import LocalModelManager
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.steward.contracts import FakeClock, FakeCommandRunner, to_utc_iso
from dahri_core.steward.personal import PersonalObservations
from dahri_core.steward.recipes import RecipeExecutor
from dahri_core.steward.sampler import SubjectSampler
from dahri_core.steward.service import StewardService
from dahri_core.steward.store import SqliteStewardStore
from dahri_core.storage.mole_adapter import MoleDiagnosticAdapter

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def _make_engine_rig(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    chat_provider: str | None = None,
    selection_source: str = "auto",
) -> tuple[ConversationEngine, SimpleNamespace, MacCare]:
    monkeypatch.setenv("HOME", str(tmp_path))
    if selection_source == "environment":
        monkeypatch.setenv("DAHRI_MODEL_PROFILE", "edge-qwen-2b-q4")
    else:
        monkeypatch.delenv("DAHRI_MODEL_PROFILE", raising=False)

    cfg = DahriConfig(
        data_dir=tmp_path / ".dahri",
        w1_managed_roots=[tmp_path / "Inbox"],
        qwen_features_enabled=chat_provider == "local",
        chat_provider=chat_provider,  # type: ignore[arg-type]
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    inference = FakeInferenceAdapter(profile_id="edge-qwen-2b-q4")
    policy = PolicyBroker(platform=platform, config=cfg)
    store = SqliteStewardStore(db)
    runner = FakeCommandRunner()
    broadcaster = SseBroadcaster()
    steward_service = StewardService(
        config=cfg,
        store=store,
        sampler=SubjectSampler(runner=runner, platform=platform, fences=cfg.sacred_fences),
        personal=PersonalObservations(db, platform=platform, runner=runner),
        executor=RecipeExecutor(
            store=store,
            policy=policy,
            ledger=SimpleNamespace(),  # type: ignore[arg-type]
            platform=platform,
            runner=runner,
        ),
        broadcaster=broadcaster,
        clock=FakeClock(NOW),
    )
    apple_chat = SimpleNamespace(
        status=AsyncMock(return_value="available"),
        prepare=AsyncMock(),
        converse=AsyncMock(return_value="디스크"),
        discard=lambda: None,
    )
    model_manager = LocalModelManager(
        ram_bytes_fn=lambda: 16 * 1024**3,
        probe_omlx_fn=lambda _: (False, [], None),
        probe_ollama_fn=lambda _: (False, [], None),
        binary_locator=lambda _: None,
    )

    state = SimpleNamespace(
        config=cfg,
        db=db,
        platform=platform,
        inference=inference,
        policy=policy,
        broadcaster=broadcaster,
        model_manager=model_manager,
        apple_chat=apple_chat,
        steward_service=steward_service,
        mole_adapter=MoleDiagnosticAdapter(platform=platform, db=db, config=cfg),
        device_readings={},
        thread_care_items={},
    )

    def apply_config(new_cfg: DahriConfig) -> None:
        state.config = new_cfg
        policy.config = new_cfg
        steward_service.apply_config(new_cfg)

    def remember_thread_care(
        thread_id: str, item_id: str, *, reading_id: str | None = None
    ) -> None:
        state.thread_care_items[thread_id] = SimpleNamespace(
            item_id=item_id, reading_id=reading_id
        )

    def thread_care_item_id(thread_id: str) -> str | None:
        binding = state.thread_care_items.get(thread_id)
        return binding.item_id if binding is not None else None

    state.apply_config = apply_config
    state.remember_thread_care = remember_thread_care
    state.thread_care_item_id = thread_care_item_id

    care = MacCare(state)  # type: ignore[arg-type]
    engine = ConversationEngine(state, care=care)
    return engine, state, care


def _seed_project_item(state: SimpleNamespace, item_id: str = "care-1") -> CareItem:
    proposal = Proposal(
        kind="project",
        label="SampleProj 빌드 캐시",
        project_name=None,
        total_bytes=2048,
        title="SampleProj의 빌드 캐시를 비울까요?",
        reason="빌드 캐시 2개가 2.0 KiB를 차지해요.",
        details=["SampleProj/node_modules · 2.0 KiB"],
        action="응, 비워 줘",
        scope_label="SampleProj의 같은 빌드 캐시만 다시 확인해요.",
        scope=f"scope-{item_id}",
        proof=f"proof-{item_id}",
        count=2,
    )
    stamp = to_utc_iso(NOW)
    with state.db.write_transaction() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO mac_care_items
               (id, kind, scope, payload_json, status, message, batch_id, automatic, proposed_at, updated_at)
               VALUES (?, ?, ?, ?, 'pending', '', NULL, 0, ?, ?)""",
            (item_id, "project", proposal.scope, proposal.model_dump_json(), stamp, stamp),
        )
    return CareItem(
        **proposal.model_dump(),
        id=item_id,
        status="pending",
        message="",
        batch_id=None,
        automatic=False,
        updated_at=stamp,
    )


def test_care_item_display_project_name_and_finalize_guards() -> None:
    item = CareItem(
        id="c-1",
        kind="project",
        label="MyApp 빌드 캐시",
        project_name=None,
        title="MyApp의 빌드 캐시를 비울까요?",
        reason="reason",
        details=[],
        action="응, 비워 줘",
        scope_label="scope",
        can_auto=False,
        insight_id=None,
        count=1,
        status="pending",
        message="",
        batch_id=None,
        automatic=False,
        updated_at=to_utc_iso(NOW),
    )
    assert item.display_project_name == "MyApp"
    assert compact_message("  안녕 하세요!! ") == "안녕하세요"

    assert finalize_model_answer("사진을 다 옮겼습니다.").text == "이 대화에서는 아직 마친 작업 기록을 찾지 못했어요."
    shell_blocked = finalize_model_answer("sudo rm -rf /tmp/foo")
    assert shell_blocked.kind == "reply" and shell_blocked.follow_up == "device"
    code_blocked = finalize_model_answer("```bash\nls\n```")
    assert code_blocked.kind == "reply" and code_blocked.follow_up == "device"
    raced = finalize_model_answer("정상 답변", config_changed=True)
    assert raced.kind == "unavailable"


async def test_engine_status_prepare_and_select_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, state, _ = _make_engine_rig(tmp_path, monkeypatch, chat_provider=None)
    st = await engine.status()
    assert not st.pack_installed and st.provider == "off"
    state.apple_chat.status.assert_not_awaited()

    prep = await engine.prepare()
    assert prep == {"requested": False}
    state.apple_chat.prepare.assert_not_awaited()

    # Selecting "off" updates config directly
    chosen = await engine.select_provider(ProviderChoice(provider="off"))
    assert chosen.provider == "off"
    assert state.config.conversation_provider == "off"

    # Legacy environment settings cannot block basic mode
    pinned_engine, _, _ = _make_engine_rig(
        tmp_path / "pinned", monkeypatch, selection_source="environment"
    )
    assert (await pinned_engine.select_provider(ProviderChoice(provider="off"))).provider == "off"


async def test_engine_select_provider_detects_concurrent_config_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, state, _ = _make_engine_rig(tmp_path, monkeypatch, chat_provider="off")

    async def mutating_converse(*_args, **_kwargs) -> str:
        state.config = state.config.model_copy(update={"chat_provider": "profile"})
        return "확인"

    pack = SimpleNamespace(installed=True, spec=AsyncMock(), close=AsyncMock())
    monkeypatch.setattr(state.model_manager, "optional_chat", lambda _: pack)
    state.inference.converse = AsyncMock(side_effect=mutating_converse)
    engine = ConversationEngine(state, probe_factory_fn=lambda _: lambda spec: state.inference)
    with pytest.raises(BatchAlreadyCommittingError):
        await engine.select_provider(ProviderChoice(provider="local"))


async def test_engine_nlu_routing_and_care_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, state, care = _make_engine_rig(tmp_path, monkeypatch, chat_provider="off")
    seeded = _seed_project_item(state, "proj-direct-1")

    assert care.get_item("proj-direct-1") is not None
    assert care.get_project_item("proj-direct-1") is not None
    assert care.get_item("nonexistent") is None

    mem_resp = await engine.converse(ConversationRequest(message="메모리 상태 확인"))
    assert mem_resp.kind == "reply" and mem_resp.reading is not None
    assert mem_resp.reading.metric == "memory"

    settings_resp = await engine.converse(ConversationRequest(message="설정 열어 줘"))
    assert settings_resp.kind == "settings"

    state.remember_thread_care("chat:home", seeded.id)
    approve_guard = await engine.converse(ConversationRequest(message="응, 비워 줘"))
    assert approve_guard.proposal_id == seeded.id
    assert "아직 옮기지 않았어요" in approve_guard.text


async def test_engine_pack_failure_and_host_deferral(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, state, _ = _make_engine_rig(tmp_path, monkeypatch, chat_provider="local")
    item = _seed_project_item(state, "proj-failover")

    state.inference.converse = AsyncMock(return_value="복원 대기함에서 되돌릴 수 있어요.")
    resp = await engine.converse(
        ConversationRequest(message="이게 뭔가요?", care_item_id=item.id)
    )
    assert resp.kind == "reply" and "복원 대기함" in resp.text
    ctx_passed = state.inference.converse.await_args.kwargs["proposal_context"]
    assert ctx_passed == build_proposal_context(item)

    # Pack failure uses the verified proposal
    state.inference.converse = AsyncMock(side_effect=LocalInferenceUnavailableError("offline"))
    fallback_resp = await engine.converse(
        ConversationRequest(message="보관이 무슨 뜻이야?", care_item_id=item.id)
    )
    assert fallback_resp.text == deterministic_proposal_fallback(item)

    # Host governor busy -> E_HOST_BUSY unavailable without calling models
    host = state.platform.probe_host_governor()
    state.platform.set_host_governor(
        host.model_copy(update={"memory_pressure": "critical", "defer_inference": True})
    )
    state.apple_chat.converse.reset_mock()
    state.inference.converse.reset_mock()
    busy = await engine.converse(ConversationRequest(message="안녕"))
    assert busy.kind == "unavailable" and "바빠서" in busy.text
    state.apple_chat.converse.assert_not_awaited()
    state.inference.converse.assert_not_awaited()
