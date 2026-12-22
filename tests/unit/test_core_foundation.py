"""Unit tests for Wave 1 #01 core foundation seams."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

import pytest
from pydantic import TypeAdapter, ValidationError

from dahri_core.errors import (
    CANONICAL_ERROR_CODES,
    ApiErrorCode,
    BatchAlreadyCommittingError,
    CsrfOrOriginForbiddenError,
    DahriError,
    InternalDahriError,
    LocalInferenceUnavailableError,
    MacOSTccDeniedError,
    MoleUnavailableError,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    UnauthorizedError,
    UndoConflictError,
    ValidationDahriError,
)
from dahri_core.schemas import (
    ActionBatchPlan,
    ApiError,
    EvalScorecardSummary,
    FileOp,
    HealthResponse,
    HostThermalMemoryState,
    InboxActionEdit,
    ModelProfileSpec,
    MoveRenameOp,
    ProposedAction,
    QuarantineMoveOp,
    RenameOp,
    RuleSpec,
    ScopedCorrectionInput,
    TagAndMoveRenameOp,
    WriteTagsOp,
)


def test_canonical_11_error_codes_and_hierarchy() -> None:
    expected = {
        "E_UNAUTHORIZED",
        "E_CSRF_OR_ORIGIN_FORBIDDEN",
        "E_VALIDATION_ERROR",
        "E_POLICY_DENIED",
        "E_TOCTOU_ANCHOR_DRIFT",
        "E_BATCH_ALREADY_COMMITTING",
        "E_UNDO_CONFLICT",
        "E_MACOS_TCC_DENIED",
        "E_LOCAL_INFERENCE_UNAVAILABLE",
        "E_MOLE_UNAVAILABLE",
        "E_INTERNAL",
    }
    assert set(CANONICAL_ERROR_CODES) == expected
    assert len(CANONICAL_ERROR_CODES) == 11
    assert set(get_args(ApiErrorCode)) == expected

    instances: list[DahriError] = [
        UnauthorizedError("missing session"),
        CsrfOrOriginForbiddenError("bad origin"),
        ValidationDahriError("bad field", param="new_basename"),
        PolicyDeniedError("fence hit", details={"subcode": "E_PATH_COLLISION"}),
        ToctouAnchorDriftError("mtime changed"),
        BatchAlreadyCommittingError("already committing"),
        UndoConflictError("hash mismatch", details={"subcode": "E_UNDO_HASH_MISMATCH"}),
        MacOSTccDeniedError("tcc denied"),
        LocalInferenceUnavailableError("Qwen unavailable"),
        MoleUnavailableError("mo missing"),
        InternalDahriError("unexpected"),
    ]
    assert {err.code for err in instances} == expected
    for err in instances:
        api_err = err.to_api_error()
        assert isinstance(api_err, ApiError)
        assert api_err.code == err.code
        assert api_err.fix_hint
        if isinstance(err, LocalInferenceUnavailableError):
            assert "Qwen3.5 4B" in api_err.fix_hint
            assert api_err.doc_url == "docs/USER_GUIDE.md#모델-설치-문제-해결"
        else:
            assert api_err.doc_url.startswith("docs/TROUBLESHOOTING.md#")


def test_file_op_discriminated_union_and_frozen_immutability() -> None:
    adapter = TypeAdapter(FileOp)
    ops = [
        WriteTagsOp(path="/tmp/a.png", tags=["DAS6035"]),
        RenameOp(src="/tmp/a.png", dst="/tmp/b.png"),
        MoveRenameOp(src="/tmp/a.png", dst="/tmp/dst/b.png", dahri_id_xattr="id-1"),
        TagAndMoveRenameOp(
            src="/tmp/a.png",
            dst="/tmp/dst/b.png",
            tags=["DAS6035"],
            dahri_id_xattr="id-1",
        ),
        QuarantineMoveOp(
            src="/tmp/cache",
            quarantine_dst="/tmp/q/cache",
            entry_kind="directory",
        ),
    ]
    for op in ops:
        roundtrip = adapter.validate_python(op.model_dump())
        assert roundtrip == op

    with pytest.raises(ValidationError):
        ops[0].path = "/tmp/mutated.png"  # type: ignore[misc]


@pytest.mark.parametrize(
    "bad_subpath",
    [
        "..",
        "../escape",
        "a/b",
        "a\\b",
        "foo\x00bar",
        ".hidden",
        "a..b",
    ],
)
def test_relative_subpath_validator_rejects_traversal_and_separators(bad_subpath: str) -> None:
    base_kwargs = {
        "action_id": "act-1",
        "op": "move_rename",
        "source_path": "/tmp/in.png",
        "expected_volume_uuid": "VOL-1",
        "expected_inode": 42,
        "expected_size_bytes": 128,
        "expected_mtime_ns": 1000,
        "destination_root_id": "courses",
        "evidence_summary": "course slide",
    }
    with pytest.raises(ValidationError):
        ProposedAction(**base_kwargs, relative_subpath=bad_subpath)

    with pytest.raises(ValidationError):
        InboxActionEdit(action_id="act-1", relative_subpath=bad_subpath)

    with pytest.raises(ValidationError):
        ScopedCorrectionInput(
            scope="folder_project",
            scope_key="DAS6035",
            file_id="f-1",
            source_root="/tmp/inbox",
            ext=".png",
            relative_subpath=bad_subpath,
            evidence_note="user edit",
        )

    with pytest.raises(ValidationError):
        RuleSpec(
            rule_id="r-1",
            match_ext=[".png"],
            match_ocr_any=["DAS6035"],
            action_op="write_tags",
            action_tags=["DAS6035"],
            relative_subpath=bad_subpath,
        )


@pytest.mark.parametrize(
    "bad_basename",
    [
        ".",
        "..",
        ".env",
        ".DS_Store",
        "dir/file.png",
        "dir\\file.png",
        "bad\x00name.png",
    ],
)
def test_new_basename_validator_rejects_hidden_and_path_separators(bad_basename: str) -> None:
    with pytest.raises(ValidationError):
        ProposedAction(
            action_id="act-1",
            op="rename",
            source_path="/tmp/in.png",
            expected_volume_uuid="VOL-1",
            expected_inode=42,
            expected_size_bytes=128,
            expected_mtime_ns=1000,
            new_basename=bad_basename,
            evidence_summary="rename test",
        )

    with pytest.raises(ValidationError):
        InboxActionEdit(action_id="act-1", new_basename=bad_basename)


def test_valid_korean_subpath_and_model_profile_health_scorecard_schemas() -> None:
    action = ProposedAction(
        action_id="act-2",
        op="tag_and_move_rename",
        source_path="/tmp/in.png",
        expected_volume_uuid="VOL-1",
        expected_inode=42,
        expected_size_bytes=128,
        expected_mtime_ns=1000,
        destination_root_id="courses",
        relative_subpath="DAS6035_기말",
        new_basename="2026-12-07_과제.png",
        finder_tags=["DAS6035"],
        evidence_summary="course screenshot",
    )
    plan = ActionBatchPlan(
        plan_id="P-1",
        policy_version="1.0",
        routing_pattern="DIRECT_1TURN",
        autonomy_tier_requested="L2",
        actions=[action],
    )
    assert plan.actions[0].relative_subpath == "DAS6035_기말"

    profile = ModelProfileSpec(
        profile_id="compact-qwen-4b-q4",
        backend="openai_compat_local",
        base_url="http://127.0.0.1:8000/v1",
        chat_model="qwen3.5:4b",
        vlm_model="qwen3.5:4b",
        embed_backend="ollama_local",
        embed_base_url="http://127.0.0.1:11434",
        embed_model="bge-m3",
        num_ctx=8192,
        concurrency=2,
        keep_alive="10m",
        disable_thinking=True,
    )
    assert profile.embed_backend == "ollama_local"

    health = HealthResponse(
        status="ok",
        active_profile="compact-qwen-4b-q4",
        omlx_ok=True,
        ollama_ok=True,
        models_loaded=["qwen3.5:4b", "bge-m3:latest"],
        ttft_ms=420,
        mole_version="1.75.0",
        vector_enabled=True,
        thermal_memory=HostThermalMemoryState(
            ram_total_bytes=64 * 1024**3,
            ram_used_bytes=20 * 1024**3,
            memory_pressure="normal",
            thermal_state="nominal",
        ),
    )
    assert health.omlx_ok is True
    assert health.ttft_ms == 420

    scorecard = EvalScorecardSummary(
        split="dev-20",
        k_trials=3,
        gate_outcome="NOT_RUN",
        active_profile="compact-qwen-4b-q4",
        paired_tasks=0,
        baseline_only_pass=0,
        candidate_only_pass=0,
        reference_version="v0",
        candidate_version="v1",
        systems={"D": {"pass_at_3": None}},
        updated_at=datetime.now(UTC),
    )
    assert scorecard.active_profile == "compact-qwen-4b-q4"
    archived = scorecard.model_dump()
    archived["active_profile"] = "retired"
    assert EvalScorecardSummary.model_validate(archived).active_profile is None



# --- Slice 2: Config & 3-Tier ModelProfileRegistry ---
def test_dahri_config_disjoint_layout_and_canonical_destinations(tmp_path: pytest.TempPathFactory) -> None:
    from pathlib import Path

    from dahri_core.config import DahriConfig, load_config, write_default_config

    assert isinstance(tmp_path, Path)
    data_dir = tmp_path / "dahri-home"
    cfg = DahriConfig.from_data_dir(data_dir)
    cfg.ensure_data_dirs()

    assert cfg.db_dir == data_dir / "db"
    assert cfg.db_path == data_dir / "db" / "dahri.sqlite3"
    assert cfg.run_dir == data_dir / "run"
    assert cfg.session_path == data_dir / "run" / "session.json"
    assert cfg.tmp_dir == data_dir / "tmp"
    assert cfg.quarantine_dir == data_dir / "quarantine"
    assert cfg.config_path == data_dir / "config.toml"

    # Sibling disjointness guarantee
    assert not cfg.tmp_dir.is_relative_to(cfg.db_dir)
    assert not cfg.tmp_dir.is_relative_to(cfg.run_dir)
    assert cfg.db_dir.is_dir() and cfg.run_dir.is_dir() and cfg.tmp_dir.is_dir()

    # 7 Canonical Destinations default to ~/Documents/Dahri/{...}
    home = Path.home()
    assert cfg.canonical_destinations["courses"] == home / "Documents" / "Dahri" / "Courses"
    assert cfg.canonical_destinations["dev_errors"] == home / "Documents" / "Dahri" / "Dev-Errors"
    assert cfg.canonical_destinations["receipts_admin"] == home / "Documents" / "Dahri" / "Receipts-Admin"
    assert cfg.canonical_destinations["papers_ref"] == home / "Documents" / "Dahri" / "Papers-Ref"
    assert cfg.canonical_destinations["design_ui"] == home / "Documents" / "Dahri" / "Design-UI"
    assert cfg.canonical_destinations["projects"] == home / "Documents" / "Dahri" / "Projects"
    assert cfg.canonical_destinations["archive"] == home / "Documents" / "Dahri" / "Archive"
    assert len(cfg.canonical_destinations) == 7

    # Round-trip TOML persistence with [[deadlines]]
    written = write_default_config(cfg)
    assert written == cfg.config_path
    loaded = load_config(data_dir=data_dir)
    assert loaded.canonical_destinations == cfg.canonical_destinations
    assert ".ssh" in loaded.sacred_fences.blocked_path_segments
    assert "*.pem" in loaded.sacred_fences.secret_filename_globs


def test_first_run_starts_without_folders_and_preserves_saved_choices(tmp_path) -> None:
    from dahri_core.config import load_config

    cfg = load_config(tmp_path)
    assert cfg.w1_managed_roots == []
    assert cfg.organization_mode == "rename_in_place"
    for mode in ("move_and_rename", "tag_in_place"):
        saved = f'w1_managed_roots = ["{tmp_path}/Notes"]\norganization_mode = "{mode}"\n'
        cfg.config_path.write_text(saved, encoding="utf-8")
        existing = load_config(tmp_path)
        assert existing.w1_managed_roots == [tmp_path / "Notes"]
        assert existing.organization_mode == mode
        assert cfg.config_path.read_text(encoding="utf-8") == saved


def test_retired_profile_is_ignored_on_disk_but_cannot_be_selected(tmp_path) -> None:
    from dahri_core.config import DahriConfig, ModelProfileRegistry, load_config
    from dahri_core.errors import ValidationDahriError

    path = DahriConfig(data_dir=tmp_path).config_path
    path.parent.mkdir(parents=True, exist_ok=True)
    retired = "workstation-qwen38-q4"
    raw = f'model_profile = "{retired}"\n[profiles."{retired}"]\nchat_model = "legacy"\n'
    path.write_text(raw)
    cfg = load_config(data_dir=tmp_path)
    assert cfg.model_profile is None
    assert not cfg.profile_overrides
    assert path.read_text() == raw
    with pytest.raises(ValidationDahriError):
        ModelProfileRegistry().resolve_profile(env_override=retired)


def test_model_profile_registry_auto_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    from dahri_core.config import ModelProfileRegistry

    monkeypatch.delenv("DAHRI_MODEL_PROFILE", raising=False)
    registry = ModelProfileRegistry()

    assert set(registry.all_profiles().keys()) == {
        "balanced-qwen-8b-q4",
        "compact-qwen-4b-q4",
        "edge-qwen-2b-q4",
    }

    # Large-memory hosts stay on the compact profile without consulting oMLX.
    ws_state = HostThermalMemoryState(
        ram_total_bytes=64 * 1024**3,
        ram_used_bytes=20 * 1024**3,
        memory_pressure="normal",
        thermal_state="nominal",
    )
    resolved_ws = registry.resolve_profile(
        host_state=ws_state, omlx_probe=lambda _: pytest.fail("unexpected oMLX probe")
    )
    assert resolved_ws.profile_id == "compact-qwen-4b-q4"
    assert resolved_ws.chat_model == resolved_ws.vlm_model == "qwen3.5:4b"

    mid_state = HostThermalMemoryState(
        ram_total_bytes=16 * 1024**3,
        ram_used_bytes=8 * 1024**3,
        memory_pressure="normal",
        thermal_state="nominal",
    )
    resolved_mid = registry.resolve_profile(host_state=mid_state, omlx_models=[])
    assert resolved_mid.profile_id == "compact-qwen-4b-q4"
    assert resolved_mid.num_ctx == 4096
    assert resolved_mid.concurrency == 1
    assert resolved_mid.keep_alive == "60s"
    assert resolved_mid.context_budget.tokens_instr == 450
    assert resolved_mid.context_budget.output_reserve == 1196

    # <12 GiB host -> edge-qwen-2b-q4
    low_state = HostThermalMemoryState(
        ram_total_bytes=8 * 1024**3,
        ram_used_bytes=5 * 1024**3,
        memory_pressure="normal",
        thermal_state="nominal",
    )
    resolved_low = registry.resolve_profile(host_state=low_state, omlx_models=[])
    assert resolved_low.profile_id == "edge-qwen-2b-q4"
    assert resolved_low.vlm_model is None
    assert resolved_low.embed_model is None
    assert resolved_low.keep_alive == "0s"

    hot_ws_state = HostThermalMemoryState(
        ram_total_bytes=64 * 1024**3,
        ram_used_bytes=58 * 1024**3,
        memory_pressure="critical",
        thermal_state="critical",
    )
    resolved_hot = registry.resolve_profile(
        host_state=hot_ws_state,
    )
    assert resolved_hot == resolved_ws  # Pressure can defer work, never switch models.
    # Config override & DAHRI_MODEL_PROFILE env override precedence
    resolved_cfg = registry.resolve_profile(
        host_state=ws_state,
        config_profile="compact-qwen-4b-q4",
    )
    assert resolved_cfg.profile_id == "compact-qwen-4b-q4"

    monkeypatch.setenv("DAHRI_MODEL_PROFILE", "edge-qwen-2b-q4")
    resolved_env = registry.resolve_profile(
        host_state=ws_state,
        config_profile="compact-qwen-4b-q4",
    )
    assert resolved_env.profile_id == "edge-qwen-2b-q4"


# --- Slice 3: SQLite WAL Migrations 0001–0005 & Conditional sqlite-vec ---
def test_migrations_0001_to_0005_wal_and_constraints(tmp_path: pytest.TempPathFactory) -> None:
    import sqlite3
    from pathlib import Path

    from dahri_core.db.connection import Database

    assert isinstance(tmp_path, Path)
    db_file = tmp_path / "db" / "dahri.sqlite3"
    db = Database(db_file)
    applied = db.apply_migrations()
    assert len(applied) == 15
    # Idempotent second run applies 0 new migrations
    assert db.apply_migrations() == []

    with db.read_connection() as conn:
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(journal).lower() == "wal"
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk == 1
        qo = conn.execute("PRAGMA query_only").fetchone()[0]
        assert qo == 1

        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        expected_tables = {
            "db_meta",
            "schema_migrations",
            "files",
            "chunks_fts",
            "chunks_fts_short",
            "action_batches",
            "undo_ledger",
            "episodic_memories",
            "graduated_rules",
            "trace_spans",
            "storage_xray_snapshots",
            "storage_samples",
            "steward_insights",
            "steward_notification_deliveries",
            "steward_routines",
            "steward_cleanup_runs",
            "steward_subject_prefs",
        }
        assert expected_tables.issubset(tables)

        cols = {
            row[1]
            for row in conn.execute("PRAGMA table_info(storage_xray_snapshots)").fetchall()
        }
        assert "dry_run_json" in cols

        # Read-only connection rejects writes
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO schema_migrations(version, name) VALUES (999, 'bad')")

    # Write constraints: sha256_head64k nullable only when is_dataless=1
    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO files(
                file_id, volume_uuid, inode, sha256_head64k, current_path,
                basename_nfc, ext, uttype, size_bytes, mtime_ns, is_dataless
            ) VALUES ('f-dl', 'VOL-1', 101, NULL, '/tmp/a.icloud', 'a.icloud', '.icloud', 'public.data', 0, 1, 1)
            """
        )

    with pytest.raises(sqlite3.IntegrityError), db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO files(
                file_id, volume_uuid, inode, sha256_head64k, current_path,
                basename_nfc, ext, uttype, size_bytes, mtime_ns, is_dataless
            ) VALUES ('f-bad', 'VOL-1', 102, NULL, '/tmp/b.png', 'b.png', '.png', 'public.png', 10, 1, 0)
            """
        )

    # action_batches.plan_id UNIQUE constraint
    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO action_batches(
                batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                policy_version, model_digest, prompt_hash, plan_json, verdict_json
            ) VALUES ('B-1', 'P-1', 'R-1', 'manual', 'L2', 'AWAITING_APPROVAL', '1.0', 'm', 'h', '{}', '{}')
            """
        )
    with pytest.raises(sqlite3.IntegrityError), db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO action_batches(
                batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                policy_version, model_digest, prompt_hash, plan_json, verdict_json
            ) VALUES ('B-2', 'P-1', 'R-2', 'manual', 'L2', 'AWAITING_APPROVAL', '1.0', 'm', 'h', '{}', '{}')
            """
        )


def test_sqlite_vec_conditional_load_and_lexical_only_fallback(tmp_path: pytest.TempPathFactory) -> None:
    import sqlite3
    from pathlib import Path

    from dahri_core.db.connection import Database

    assert isinstance(tmp_path, Path)

    # 1. Live sqlite-vec load succeeds on Python 3.12 with enable_load_extension
    db_vec = Database(tmp_path / "vec" / "dahri.sqlite3")
    db_vec.apply_migrations()
    with db_vec.write_transaction() as conn:
        loaded = db_vec.init_vector_table(conn)
        assert loaded is True
        vec_flag = conn.execute("SELECT vector_enabled FROM db_meta WHERE singleton_id = 1").fetchone()[0]
        assert vec_flag == 1

    # 2. Failure to load sqlite-vec cleanly falls back to lexical_only without crashing
    def _failing_loader(_conn: sqlite3.Connection) -> None:
        raise OSError("sqlite-vec extension missing")

    db_lex = Database(tmp_path / "lex" / "dahri.sqlite3", vec_loader=_failing_loader)
    db_lex.apply_migrations()
    with db_lex.write_transaction() as conn:
        loaded_lex = db_lex.init_vector_table(conn)
        assert loaded_lex is False
        vec_flag_lex = conn.execute("SELECT vector_enabled FROM db_meta WHERE singleton_id = 1").fetchone()[0]
        assert vec_flag_lex == 0


# --- Slice 4: 3 Core Hexagonal Ports & Fakes ---
async def test_in_memory_fake_platform_adapter_all_7_methods() -> None:
    from pathlib import Path

    from dahri_core.errors import PolicyDeniedError, ToctouAnchorDriftError
    from dahri_core.ports.platform import InMemoryFakePlatformAdapter, PlatformAdapter

    fake = InMemoryFakePlatformAdapter()
    assert isinstance(fake, PlatformAdapter)

    src = Path("/Users/tester/DahriDogfood/inbox/slide.png")
    dst = Path("/Users/tester/DahriDogfood/sorted/Courses/slide_renamed.png")
    fake.seed_file(
        src,
        content=b"fake-png-bytes",
        finder_tags=["existing"],
        ocr_text="DAS6035 AI 에이전트 과제",
    )

    anchor = fake.stat_identity(src)
    assert anchor.file_id is None
    assert anchor.finder_tags == ["existing"]
    assert anchor.sha256_head64k is not None

    ocr = fake.run_native_ocr(src)
    assert "DAS6035" in ocr.text
    assert ocr.char_count == len(ocr.text)

    pdf_path = Path("/Users/tester/DahriDogfood/inbox/paper.pdf")
    fake.seed_file(pdf_path, content=b"%PDF-1.4", pdf_text="Attention Is All You Need", pdf_pages=3)
    pdf_res = fake.extract_pdf_text(pdf_path)
    assert pdf_res.page_count == 3
    assert pdf_res.is_image_only is False

    # Write tags appends/updates cleanly
    tag_res = fake.apply_file_op(
        WriteTagsOp(path=str(src), tags=["existing", "DAS6035"]),
        expected_anchor=anchor,
    )
    assert tag_res.ok is True
    assert tag_res.post_tags == ["existing", "DAS6035"]

    # TOCTOU mismatch rejected when passing stale anchor
    stale = anchor.model_copy(update={"mtime_ns": anchor.mtime_ns - 999})
    with pytest.raises(ToctouAnchorDriftError):
        fake.apply_file_op(
            RenameOp(src=str(src), dst=str(src.with_name("other.png"))),
            expected_anchor=stale,
        )

    # TagAndMoveRename moves file and preserves inode
    updated_anchor = fake.stat_identity(src)
    move_res = fake.apply_file_op(
        TagAndMoveRenameOp(
            src=str(src),
            dst=str(dst),
            tags=["existing", "DAS6035"],
            dahri_id_xattr="file-uuid-1",
        ),
        expected_anchor=updated_anchor,
    )
    assert move_res.ok is True
    assert move_res.post_path == str(dst)
    assert move_res.post_inode == anchor.inode
    assert fake.stat_identity(dst).dahri_id_xattr == "file-uuid-1"

    # Collision rejected if destination already exists
    src2 = Path("/Users/tester/DahriDogfood/inbox/dup.png")
    fake.seed_file(src2, content=b"other")
    anchor2 = fake.stat_identity(src2)
    with pytest.raises(PolicyDeniedError):
        fake.apply_file_op(
            MoveRenameOp(src=str(src2), dst=str(dst), dahri_id_xattr="file-uuid-2"),
            expected_anchor=anchor2,
        )

    metrics = fake.probe_storage_metrics(Path("/"), candidate_paths=[dst])
    assert metrics.important_usage_available_bytes is not None
    gov = fake.probe_host_governor()
    assert gov.ram_total_bytes > 0

    fake.push_watch_event(dst, kind="modified")
    events = [ev async for ev in fake.watch_roots([dst.parent])]
    assert len(events) == 1
    assert events[0].path == str(dst)


async def test_fake_inference_adapter_and_noop_memory_rule_port() -> None:
    from pathlib import Path

    from dahri_core.errors import ValidationDahriError
    from dahri_core.ports.inference import FakeInferenceAdapter, InferenceAdapter
    from dahri_core.ports.memory_rule import MemoryRulePort, NoOpMemoryRuleAdapter
    from dahri_core.schemas import ArtifactObservation, AssembledContext, FileAnchorStat

    inf = FakeInferenceAdapter()
    assert isinstance(inf, InferenceAdapter)
    assert inf.active_profile.profile_id == "compact-qwen-4b-q4"

    low_host = HostThermalMemoryState(
        ram_total_bytes=8 * 1024**3,
        ram_used_bytes=6 * 1024**3,
        memory_pressure="critical",
        thermal_state="nominal",
    )
    resolved = inf.resolve_profile(low_host)
    assert resolved.profile_id == "edge-qwen-2b-q4"
    assert inf.active_profile.profile_id == "edge-qwen-2b-q4"

    facts = await inf.extract_untrusted("<untrusted>DAS6035</untrusted>", keep_alive="60s")
    assert facts.injection_suspected is False

    desc = await inf.describe_image_1280px(b"\xff\xd8\xff", keep_alive="60s")
    assert len(desc) > 0

    plan = await inf.plan_batch(
        AssembledContext(
            static_prefix="instr",
            dynamic_suffix="state",
            tokens_instr=10,
            tokens_tools=10,
            tokens_retrieve=0,
            tokens_memory=0,
            tokens_history=0,
            tokens_state=10,
            prefix_hash="abc",
        ),
        keep_alive="60s",
    )
    assert isinstance(plan, ActionBatchPlan)

    vecs = await inf.embed(["연세 과제"])
    assert len(vecs) == 1
    assert len(vecs[0]) == 1024

    mem = NoOpMemoryRuleAdapter()
    assert isinstance(mem, MemoryRulePort)
    obs = ArtifactObservation(
        anchor=FileAnchorStat(
            file_id="f-1",
            volume_uuid="VOL-1",
            inode=10,
            sha256_head64k="deadbeef",
            hard_link_count=1,
            path=str(Path("/tmp/a.png")),
            basename_nfc="a.png",
            size_bytes=10,
            mtime_ns=100,
        ),
        ext=".png",
        uttype="public.png",
        perception_tier=1,
        observed_at=datetime.now(UTC),
    )
    assert mem.match_tier0_rule(obs) is None
    assert mem.retrieve_scoped_memories(obs) == []
    assert mem.evaluate_graduation_candidates() == []
    noop_id = mem.record_user_correction(
        ScopedCorrectionInput(
            scope="file",
            scope_key="f-1",
            file_id="f-1",
            source_root="/tmp",
            ext=".png",
            evidence_note="test",
        )
    )
    assert noop_id.startswith("noop-")
    with pytest.raises(ValidationDahriError):
        mem.transition_rule_status("r-missing", "approve")


# --- Slice 5: CLI Auto-Discovery, setup, and 7-Check doctor ---
def test_cli_setup_and_7_check_doctor_fast_json(
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json
    from pathlib import Path

    from typer.testing import CliRunner

    from dahri_core.cli.main import app

    assert isinstance(tmp_path, Path)
    data_dir = tmp_path / "dahri-cli-home"
    monkeypatch.setenv("DAHRI_DATA_DIR", str(data_dir))
    monkeypatch.delenv("DAHRI_MODEL_PROFILE", raising=False)

    runner = CliRunner()

    setup_res = runner.invoke(app, ["setup", "--json"])
    assert setup_res.exit_code == 0, setup_res.output
    setup_payload = json.loads(setup_res.stdout)
    assert Path(setup_payload["data_dir"]) == data_dir
    assert len(setup_payload["applied_migrations"]) == 15
    assert (data_dir / "config.toml").is_file()
    assert (data_dir / "db" / "dahri.sqlite3").is_file()

    # Re-running setup is idempotent (0 new migrations)
    setup_res2 = runner.invoke(app, ["setup", "--json"])
    assert setup_res2.exit_code == 0
    assert json.loads(setup_res2.stdout)["applied_migrations"] == []

    # 7-check doctor --fast --json
    doc_res = runner.invoke(app, ["doctor", "--fast", "--json"])
    assert doc_res.exit_code == 0, doc_res.output
    doc_payload = json.loads(doc_res.stdout)
    assert doc_payload["active_profile"] in {
        "balanced-qwen-8b-q4",
        "compact-qwen-4b-q4",
        "edge-qwen-2b-q4",
    }
    checks = doc_payload["checks"]
    assert len(checks) == 7
    check_ids = [c["check_id"] for c in checks]
    assert check_ids == [
        "python_312_sqlite_ext",
        "sqlite_wal_vec",
        "macos_helper_binary",
        "macos_seatbelt",
        "local_qwen_inference",
        "native_storage_engine",
        "codesign_identity",
    ]


def test_cli_importlib_cmd_autodiscovery(monkeypatch: pytest.MonkeyPatch) -> None:
    import pkgutil
    import types

    import typer
    from typer.testing import CliRunner

    from dahri_core.cli import main as cli_main

    fresh_app = typer.Typer(name="dahri")

    @fresh_app.callback()
    def _root_cb() -> None:
        pass

    fake_mod = types.ModuleType("dahri_core.cli.cmd_sample_probe")

    def _register(target_app: typer.Typer) -> None:
        @target_app.command("sample-probe")
        def _sample_probe() -> None:
            typer.echo("discovered-ok")

    fake_mod.register = _register  # type: ignore[attr-defined]

    monkeypatch.setattr(
        pkgutil,
        "iter_modules",
        lambda _paths: [pkgutil.ModuleInfo(None, "cmd_sample_probe", False)],  # type: ignore[arg-type]
    )
    monkeypatch.setattr(
        cli_main.importlib,
        "import_module",
        lambda name: fake_mod if name == "dahri_core.cli.cmd_sample_probe" else None,
    )

    loaded = cli_main.discover_cmd_modules(fresh_app)
    assert loaded == ["dahri_core.cli.cmd_sample_probe"]

    runner = CliRunner()
    res = runner.invoke(fresh_app, ["sample-probe"])
    assert res.exit_code == 0
    assert "discovered-ok" in res.stdout


def test_pre_steward_config_toml_backward_compat_and_roundtrip(tmp_path: pytest.TempPathFactory) -> None:
    from pathlib import Path

    from dahri_core.config import (
        StewardConfig,
        load_config,
        render_config_toml,
        update_steward_config,
    )

    assert isinstance(tmp_path, Path)
    data_dir = tmp_path / "legacy-home"
    data_dir.mkdir(parents=True, exist_ok=True)
    # Pre-steward config.toml omitting `[steward]`
    (data_dir / "config.toml").write_text(
        "\n".join(
            [
                '# Legacy pre-steward config',
                'w1_managed_roots = ["/tmp/inbox"]',
                'w3_diagnostic_roots = []',
                'omlx_base_url = "http://127.0.0.1:8000/v1"',
                'ollama_base_url = "http://127.0.0.1:11434"',
                'organization_mode = "move_and_rename"',
                'soft_organize_default = false',
                'onboarding_completed = true',
                "",
            ]
        ),
        encoding="utf-8",
    )

    loaded = load_config(data_dir)
    assert loaded.steward == StewardConfig()
    assert loaded.steward.enabled is True
    assert loaded.steward.quiet_hours == "22:00-09:00"
    assert loaded.steward.daily_notification_cap == 3
    assert loaded.steward.sensitivity_preset == "conservative"

    custom = StewardConfig(
        enabled=False,
        sample_interval_minutes=15,
        volume_interval_minutes=2,
        daily_notification_cap=5,
        quiet_hours="23:30-07:30",
        cooldown_hours=12,
        sensitivity_preset="sensitive",
    )
    updated = update_steward_config(data_dir, steward=custom)
    assert updated.steward == custom
    rendered = render_config_toml(updated)
    assert "[steward]" in rendered
    assert 'quiet_hours = "23:30-07:30"' in rendered
    reloaded = load_config(data_dir)
    assert reloaded.steward == custom
    assert reloaded.onboarding_completed is True


def test_backend_change_never_reuses_another_engines_address(tmp_path: Path) -> None:
    from dahri_core.config import InferenceOverrides, update_profile_config
    from dahri_core.errors import ValidationDahriError

    profile = "balanced-qwen-8b-q4"
    original = update_profile_config(
        tmp_path,
        profile_id=profile,
        override=InferenceOverrides(
            backend="openai_compat_local",
            base_url="http://localhost:8111/v1",
            keep_alive="40s",
        ),
    )
    before = original.config_path.read_bytes()
    with pytest.raises(ValidationDahriError, match="주소"):
        update_profile_config(
            tmp_path,
            profile_id=profile,
            override=InferenceOverrides(backend="ollama_local"),
        )
    with pytest.raises(ValidationDahriError):
        update_profile_config(
            tmp_path,
            profile_id=profile,
            override=InferenceOverrides(base_url="https://invalid.test"),
        )
    assert original.config_path.read_bytes() == before
    changed = update_profile_config(
        tmp_path,
        profile_id=profile,
        override=InferenceOverrides(backend="ollama_local", base_url="http://127.0.0.1:11438/"),
    )
    assert changed.profile_overrides[profile].base_url == "http://127.0.0.1:11438"
    assert changed.profile_overrides[profile].keep_alive == "40s"
