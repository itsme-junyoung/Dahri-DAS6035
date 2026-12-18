"""Unit tests for Ticket #09 (GitHub #10): Scoped Episodic Memory (T04) & N>=3 Rule Graduation (T05)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dahri_core.cli.main import app as cli_app
from dahri_core.config import DahriConfig, write_default_config
from dahri_core.db.connection import Database
from dahri_core.errors import PolicyDeniedError, ValidationDahriError
from dahri_core.ledger.graduation import render_rule_yaml_preview, validate_raw_rule_payload
from dahri_core.ledger.memory_store import SqliteMemoryRuleEngine
from dahri_core.ports.memory_rule import MemoryRulePort
from dahri_core.schemas import (
    ArtifactObservation,
    FileAnchorStat,
    ScopedCorrectionInput,
)


def _make_db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "dahri.sqlite3")
    db.apply_migrations()
    return db


def _make_obs(
    *,
    file_id: str,
    path: str,
    ext: str = "png",
    ocr_text: str = "",
    vlm_summary: str = "",
    contains_pii: bool = False,
) -> ArtifactObservation:
    basename = Path(path).name
    return ArtifactObservation(
        anchor=FileAnchorStat(
            file_id=file_id,
            volume_uuid="VOL-TEST-001",
            inode=1001,
            sha256_head64k="a" * 64,
            hard_link_count=1,
            path=path,
            basename_nfc=basename,
            size_bytes=4096,
            mtime_ns=1_700_000_000_000_000_000,
        ),
        ext=ext,
        uttype="public.png" if ext == "png" else "com.adobe.pdf",
        perception_tier=1,
        ocr_text=ocr_text,
        vlm_summary=vlm_summary,
        contains_pii=contains_pii,
        observed_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
    )


class TestScopedEpisodicMemoryT04:
    """T04: 3-tier scope precedence (file > folder_project > global) and zero cross-folder/file leakage."""

    def test_implements_memory_rule_port_protocol(self, tmp_path: Path) -> None:
        engine = SqliteMemoryRuleEngine(_make_db(tmp_path))
        assert isinstance(engine, MemoryRulePort)

    def test_file_scope_never_leaks_to_other_files_in_same_or_other_folder(
        self, tmp_path: Path
    ) -> None:
        engine = SqliteMemoryRuleEngine(_make_db(tmp_path))

        engine.record_scoped_correction(
            ScopedCorrectionInput(
                scope="file",
                scope_key="file-001",
                file_id="file-001",
                source_root="/Users/test/Inbox/DAS6035",
                ext="png",
                ocr_keywords=["DAS6035", "CUDA"],
                target_dest_id="courses",
                relative_subpath="DAS6035",
                tags=["das6035"],
                evidence_note="Only move this single file",
            )
        )

        # Same file_id recalls it
        same_obs = _make_obs(
            file_id="file-001",
            path="/Users/test/Inbox/DAS6035/slide1.png",
            ocr_text="DAS6035 CUDA OOM",
        )
        recalled_same = engine.recall_memories(same_obs)
        assert len(recalled_same) == 1
        assert recalled_same[0].scope == "file"
        assert recalled_same[0].correction.file_id == "file-001"

        # Different file in SAME folder with IDENTICAL OCR gets ZERO leakage
        sibling_obs = _make_obs(
            file_id="file-002",
            path="/Users/test/Inbox/DAS6035/slide2.png",
            ocr_text="DAS6035 CUDA OOM",
        )
        assert engine.recall_memories(sibling_obs) == []

        # Different file in ANOTHER folder gets ZERO leakage
        other_folder_obs = _make_obs(
            file_id="file-003",
            path="/Users/test/Inbox/OtherCourse/slide3.png",
            ocr_text="DAS6035 CUDA OOM",
        )
        assert engine.recall_memories(other_folder_obs) == []

    def test_three_tier_precedence_and_folder_project_isolation(self, tmp_path: Path) -> None:
        engine = SqliteMemoryRuleEngine(_make_db(tmp_path))

        # Record global, folder_project (DAS6035), folder_project (Finance), and file memories
        engine.record_scoped_correction(
            ScopedCorrectionInput(
                scope="global",
                scope_key="global",
                file_id="g-1",
                source_root="/Users/test/Inbox",
                ext="png",
                ocr_keywords=["DAS6035"],
                target_dest_id="archive",
                tags=["global-tag"],
                evidence_note="Global fallback",
            )
        )
        engine.record_scoped_correction(
            ScopedCorrectionInput(
                scope="folder_project",
                scope_key="/Users/test/Inbox/DAS6035",
                file_id="fp-1",
                source_root="/Users/test/Inbox/DAS6035",
                ext="png",
                ocr_keywords=["DAS6035"],
                target_dest_id="courses",
                relative_subpath="DAS6035",
                tags=["folder-tag"],
                evidence_note="Folder scope for DAS6035",
            )
        )
        engine.record_scoped_correction(
            ScopedCorrectionInput(
                scope="folder_project",
                scope_key="/Users/test/Inbox/Finance",
                file_id="fp-fin",
                source_root="/Users/test/Inbox/Finance",
                ext="png",
                ocr_keywords=["영수증"],
                target_dest_id="receipts_admin",
                tags=["finance-only"],
                evidence_note="Finance folder only",
            )
        )
        engine.record_scoped_correction(
            ScopedCorrectionInput(
                scope="file",
                scope_key="file-target",
                file_id="file-target",
                source_root="/Users/test/Inbox/DAS6035",
                ext="png",
                ocr_keywords=["DAS6035"],
                target_dest_id="dev_errors",
                tags=["file-tag"],
                evidence_note="File-specific override",
            )
        )

        # Target file in DAS6035 matches file > folder_project > global (and NOT Finance!)
        target_obs = _make_obs(
            file_id="file-target",
            path="/Users/test/Inbox/DAS6035/note.png",
            ocr_text="DAS6035 영수증 CUDA",
        )
        recalled = engine.recall_memories(target_obs, limit=5)
        assert [m.scope for m in recalled] == ["file", "folder_project", "global"]
        assert all(m.scope_key != "/Users/test/Inbox/Finance" for m in recalled)

        # Protocol alias retrieve_scoped_memories returns same precedence
        proto_recalled = engine.retrieve_scoped_memories(target_obs, limit=8)
        assert [m.memory_id for m in proto_recalled] == [m.memory_id for m in recalled]

        # Revoking the file-scope memory removes it immediately
        assert engine.revoke_memory(recalled[0].memory_id) is True
        after_revoke = engine.recall_memories(target_obs, limit=5)
        assert [m.scope for m in after_revoke] == ["folder_project", "global"]


class TestRuleGraduationT05:
    """T05: N>=3 candidate synthesis, destination_root_id safety, FP=0 gate, approve/disable/enable."""

    def _seed_consistent_corrections(
        self, engine: SqliteMemoryRuleEngine, count: int, *, dest: str = "courses"
    ) -> None:
        for i in range(1, count + 1):
            engine.record_user_correction(
                ScopedCorrectionInput(
                    scope="folder_project",
                    scope_key="/Users/test/Inbox",
                    file_id=f"das-file-{i}",
                    source_root="/Users/test/Inbox",
                    ext="png",
                    ocr_keywords=["DAS6035", "연세"],
                    target_dest_id=dest,  # type: ignore[arg-type]
                    relative_subpath="DAS6035",
                    tags=["das6035", "lecture"],
                    evidence_note=f"Consistent user correction #{i}",
                )
            )

    def test_fewer_than_three_corrections_does_not_graduate(self, tmp_path: Path) -> None:
        engine = SqliteMemoryRuleEngine(_make_db(tmp_path))
        self._seed_consistent_corrections(engine, count=2)
        assert engine.propose_graduations(min_support=3) == []
        assert engine.evaluate_graduation_candidates() == []

    @pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
    def test_n_ge_3_synthesizes_candidate_yaml_and_activates_0_token_tier0_match(
        self, tmp_path: Path
    ) -> None:
        engine = SqliteMemoryRuleEngine(_make_db(tmp_path))
        self._seed_consistent_corrections(engine, count=3)

        candidates = engine.propose_graduations(min_support=3)
        assert len(candidates) == 1
        cand = candidates[0]
        assert cand.support_count == 3
        assert cand.regression_checked is True
        assert cand.regression_fp_count == 0
        assert cand.spec.destination_root_id == "courses"
        assert cand.spec.relative_subpath == "DAS6035"
        assert "destination_root_id: courses" in cand.yaml_preview
        assert "das6035" in cand.spec.action_tags

        # Before human approval, CANDIDATE must NOT trigger Tier 0 DIRECT_RULE match!
        obs = _make_obs(
            file_id="new-file-99",
            path="/Users/test/Inbox/Screenshot_new.png",
            ocr_text="연세대학교 DAS6035 Week 11",
        )
        assert engine.match_tier0_rule(obs) is None

        # Approve -> becomes ACTIVE and matches 0-token Tier 0 rule!
        active = engine.transition_rule_status(cand.rule_id, "approve")
        assert active.status == "ACTIVE"
        assert active.approved_at is not None
        assert active.yaml_preview

        hit = engine.match_tier0_rule(obs)
        assert hit is not None
        assert hit.rule_id == cand.rule_id
        assert hit.spec.destination_root_id == "courses"
        assert hit.spec.relative_subpath == "DAS6035"

        # Non-matching file does not match
        other_obs = _make_obs(
            file_id="other-1",
            path="/Users/test/Inbox/receipt.png",
            ocr_text="스타벅스 영수증 5500원",
        )
        assert engine.match_tier0_rule(other_obs) is None

        # Disable -> stops matching immediately
        disabled = engine.transition_rule_status(cand.rule_id, "disable")
        assert disabled.status == "DISABLED"
        assert engine.match_tier0_rule(obs) is None

        # Re-enable -> matches again
        reenabled = engine.transition_rule_status(cand.rule_id, "enable")
        assert reenabled.status == "ACTIVE"
        assert engine.match_tier0_rule(obs) is not None

        # Invalid transition from ACTIVE -> reject fails
        with pytest.raises(ValidationDahriError):
            engine.transition_rule_status(cand.rule_id, "reject")

    def test_historical_rejection_fp_blocks_graduation_promotion(self, tmp_path: Path) -> None:
        engine = SqliteMemoryRuleEngine(_make_db(tmp_path))
        self._seed_consistent_corrections(engine, count=3)

        # Record a historical rejection whose file matches the candidate predicate (png + DAS6035 in Inbox)
        engine.record_rejection(
            ScopedCorrectionInput(
                scope="file",
                scope_key="rej-file-1",
                file_id="rej-file-1",
                source_root="/Users/test/Inbox",
                ext="png",
                ocr_keywords=["DAS6035"],
                target_dest_id="courses",
                evidence_note="User rejected moving this DAS6035 draft screenshot",
            )
        )

        candidates = engine.propose_graduations(min_support=3)
        assert len(candidates) == 1
        cand = candidates[0]
        assert cand.regression_checked is True
        assert cand.regression_fp_count >= 1

        # Promotion to ACTIVE MUST be blocked when regression_fp_count > 0!
        with pytest.raises(PolicyDeniedError, match="false-positive"):
            engine.transition_rule_status(cand.rule_id, "approve")

        # Rejecting the candidate is allowed
        rejected = engine.transition_rule_status(cand.rule_id, "reject")
        assert rejected.status == "REJECTED"

    def test_raw_path_in_rule_spec_is_rejected(self) -> None:
        with pytest.raises(ValidationDahriError):
            validate_raw_rule_payload(
                {
                    "rule_id": "rule-bad-path",
                    "match_ext": ["png"],
                    "match_ocr_any": ["DAS6035"],
                    "action_op": "tag_and_move_rename",
                    "action_tags": ["das6035"],
                    "destination_root_id": "/Users/example/Desktop",
                }
            )
        with pytest.raises(ValidationDahriError):
            validate_raw_rule_payload(
                {
                    "rule_id": "rule-bad-extra-path",
                    "match_ext": ["png"],
                    "match_ocr_any": ["DAS6035"],
                    "action_op": "tag_and_move_rename",
                    "action_tags": ["das6035"],
                    "destination_root_id": "courses",
                    "destination_path": "~/Desktop/evil",
                }
            )
        with pytest.raises(ValidationDahriError):
            validate_raw_rule_payload(
                {
                    "rule_id": "rule-bad-rename",
                    "match_ext": ["png"],
                    "match_ocr_any": ["DAS6035"],
                    "action_op": "tag_and_move_rename",
                    "action_tags": ["das6035"],
                    "destination_root_id": "courses",
                    "rename_template": "../escape.png",
                }
            )

    def test_yaml_preview_renders_korean_and_rule_fields(self) -> None:
        spec = validate_raw_rule_payload(
            {
                "rule_id": "rule-ko-01",
                "match_ext": ["png"],
                "match_ocr_any": ["연세", "과제"],
                "action_op": "tag_and_move_rename",
                "action_tags": ["연세", "das6035"],
                "destination_root_id": "courses",
                "relative_subpath": "DAS6035",
            }
        )
        preview = render_rule_yaml_preview(spec)
        assert "연세" in preview
        assert "destination_root_id: courses" in preview

    @pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
    def test_rename_rule_graduation_and_safety_validation(self, tmp_path: Path) -> None:
        engine = SqliteMemoryRuleEngine(_make_db(tmp_path))
        for i in range(1, 4):
            engine.record_user_correction(
                ScopedCorrectionInput(
                    scope="folder_project",
                    scope_key="/Users/test/Desktop",
                    file_id=f"shot-{i}",
                    source_root="/Users/test/Desktop",
                    ext="png",
                    ocr_keywords=["Traceback", "PyTorch"],
                    target_dest_id=None,
                    relative_subpath=None,
                    tags=["오류캡처", "DevError"],
                    rename_template="{YYYY-MM-DD}_{주제}_{핵심요약}",
                    evidence_note=f"In-place rename correction #{i}",
                )
            )

        memories = engine.list_active_memories()
        assert len(memories) == 3
        assert all(m.support_progress == 3 for m in memories)

        candidates = engine.propose_graduations(min_support=3)
        assert len(candidates) == 1
        cand = candidates[0]
        assert cand.spec.action_op == "rename"
        assert cand.spec.destination_root_id is None
        assert cand.spec.relative_subpath is None
        assert cand.spec.rename_template == "{YYYY-MM-DD}_{주제}_{핵심요약}"
        assert set(cand.spec.action_tags) == {"오류캡처", "DevError"}

        active = engine.transition_rule_status(cand.rule_id, "approve")
        assert active.status == "ACTIVE"
        obs = _make_obs(
            file_id="shot-new",
            path="/Users/test/Desktop/스크린샷 2026-12-08.png",
            ocr_text="PyTorch CUDA Traceback Error",
        )
        hit = engine.match_tier0_rule(obs)
        assert hit is not None
        assert hit.spec.action_op == "rename"
        assert hit.spec.rename_template == "{YYYY-MM-DD}_{주제}_{핵심요약}"

        # Safety invariants on rename RuleSpec
        with pytest.raises(ValidationDahriError):
            validate_raw_rule_payload(
                {
                    "rule_id": "rule-rename-with-dest",
                    "match_ext": ["png"],
                    "match_ocr_any": ["Traceback"],
                    "action_op": "rename",
                    "action_tags": ["오류캡처"],
                    "destination_root_id": "dev_errors",
                    "rename_template": "{YYYY-MM-DD}_{주제}_{핵심요약}",
                }
            )
        with pytest.raises(ValidationDahriError):
            validate_raw_rule_payload(
                {
                    "rule_id": "rule-rename-with-subpath",
                    "match_ext": ["png"],
                    "match_ocr_any": ["Traceback"],
                    "action_op": "rename",
                    "action_tags": ["오류캡처"],
                    "relative_subpath": "sub",
                    "rename_template": "{YYYY-MM-DD}_{주제}_{핵심요약}",
                }
            )
        with pytest.raises(ValidationDahriError):
            validate_raw_rule_payload(
                {
                    "rule_id": "rule-rename-no-template",
                    "match_ext": ["png"],
                    "match_ocr_any": ["Traceback"],
                    "action_op": "rename",
                    "action_tags": ["오류캡처"],
                    "rename_template": None,
                }
            )


class TestRulesCli:
    """Verify auto-discovered `dahri rules list|propose|approve|reject|disable|enable --json`."""

    def test_rules_cli_full_lifecycle(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        data_dir = tmp_path / "dahri_data"
        monkeypatch.setenv("DAHRI_DATA_DIR", str(data_dir))
        cfg = DahriConfig.from_data_dir(data_dir)
        write_default_config(cfg)
        db = Database(cfg.db_path)
        db.apply_migrations()

        engine = SqliteMemoryRuleEngine(db)
        for i in range(1, 4):
            engine.record_user_correction(
                ScopedCorrectionInput(
                    scope="folder_project",
                    scope_key=str(tmp_path / "inbox"),
                    file_id=f"cli-f-{i}",
                    source_root=str(tmp_path / "inbox"),
                    ext="png",
                    ocr_keywords=["영수증"],
                    target_dest_id="receipts_admin",
                    tags=["receipt"],
                    evidence_note=f"CLI test receipt #{i}",
                )
            )

        runner = CliRunner()

        # Propose
        res_prop = runner.invoke(cli_app, ["rules", "propose", "--json"])
        assert res_prop.exit_code == 0, res_prop.output
        proposed = json.loads(res_prop.output)
        assert len(proposed) == 1
        rule_id = proposed[0]["rule_id"]

        # Approve
        res_app = runner.invoke(cli_app, ["rules", "approve", rule_id, "--json"])
        assert res_app.exit_code == 0, res_app.output
        assert json.loads(res_app.output)["status"] == "ACTIVE"

        # List
        res_list = runner.invoke(cli_app, ["rules", "list", "--json"])
        assert res_list.exit_code == 0, res_list.output
        listed = json.loads(res_list.output)
        assert len(listed) == 1
        assert listed[0]["rule_id"] == rule_id
        assert listed[0]["status"] == "ACTIVE"

        # Disable
        res_dis = runner.invoke(cli_app, ["rules", "disable", rule_id, "--json"])
        assert res_dis.exit_code == 0, res_dis.output
        assert json.loads(res_dis.output)["status"] == "DISABLED"

        # Enable
        res_en = runner.invoke(cli_app, ["rules", "enable", rule_id, "--json"])
        assert res_en.exit_code == 0, res_en.output
        assert json.loads(res_en.output)["status"] == "ACTIVE"

    def test_expired_memory_excluded_and_propose_is_idempotent(self, tmp_path: Path) -> None:
        engine = SqliteMemoryRuleEngine(_make_db(tmp_path))
        engine.record_scoped_correction(
            ScopedCorrectionInput(
                scope="global",
                scope_key="global",
                file_id="exp-1",
                source_root="/Users/test/Inbox",
                ext="png",
                ocr_keywords=["EXPIRED"],
                target_dest_id="archive",
                tags=["old"],
                evidence_note="Expired entry",
            ),
            expires_at="2020-01-01T00:00:00.000000Z",
        )
        obs = _make_obs(
            file_id="exp-test",
            path="/Users/test/Inbox/x.png",
            ocr_text="EXPIRED item",
        )
        assert engine.recall_memories(obs) == []

        # Re-proposing after human reject never revives a REJECTED rule
        for i in range(1, 4):
            engine.record_user_correction(
                ScopedCorrectionInput(
                    scope="folder_project",
                    scope_key="/Users/test/Inbox",
                    file_id=f"idem-{i}",
                    source_root="/Users/test/Inbox",
                    ext="pdf",
                    ocr_keywords=["논문"],
                    target_dest_id="papers_ref",
                    tags=["paper"],
                    evidence_note=f"Paper #{i}",
                )
            )
        cands = engine.propose_graduations(min_support=3)
        assert len(cands) == 1
        rule_id = cands[0].rule_id
        assert engine.transition_rule_status(rule_id, "reject").status == "REJECTED"
        assert engine.propose_graduations(min_support=3) == []
        assert [r.status for r in engine.list_rules(status="REJECTED")] == ["REJECTED"]
