from pathlib import Path

import pytest

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.ledger.memory_store import SqliteMemoryRuleEngine
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.orchestrator.loop import W1StewardOrchestrator
from dahri_core.orchestrator.naming import (
    is_opaque_filename,
    screenshot_tags,
    synthesize_semantic_filename,
)
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import ScopedCorrectionInput

pytestmark = pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")


def test_auto_names_retain_document_identifiers_and_visible_technical_terms() -> None:
    assert not is_opaque_filename("scan_report_2025.pdf")
    assert not is_opaque_filename("download_notes.pdf")
    assert "Diagram" in synthesize_semantic_filename(
        original_basename="IMG_0102.png", mtime_ns=1, dest_id="design_ui",
        ocr_text="APP CDN", visual_summary="두 상자가 화살표로 이어집니다.",
    )
    for name, evidence, dest, term in (
        ("download_doc_181.pdf", "BIO2410 강의 계획서", "courses", "BIO2410"),
        ("scan_20250102_33.pdf", "CS552 참고 자료", "courses", "CS552"),
        ("Screenshot 2025.png", "redis.ConnectionError: server unavailable", "dev_errors", "redis"),
        ("Screenshot 2026.png", "APP → PROXY → CDN", "design_ui", "Diagram"),
    ):
        assert is_opaque_filename(name)
        proposed = synthesize_semantic_filename(
            original_basename=name,
            mtime_ns=1,
            ocr_text=evidence,
            dest_id=dest,
            title_hint="문서 요약",
        )
        assert term in proposed
        assert Path(proposed).suffix == Path(name).suffix


@pytest.mark.usefixtures("enable_screenshots")
async def test_keep_in_place_matches_this_file_and_preserves_tag_priority(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    cfg = DahriConfig(
        data_dir=tmp_path / "data",
        w1_managed_roots=[inbox],
        canonical_destinations={"design_ui": tmp_path / "design"},
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    memory = SqliteMemoryRuleEngine(db)
    platform = InMemoryFakePlatformAdapter()
    policy = PolicyBroker(platform=platform, config=cfg)
    orch = W1StewardOrchestrator(
        config=cfg,
        db=db,
        platform=platform,
        inference=FakeInferenceAdapter(),
        policy=policy,
        ledger=TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg),
        memory_rule=memory,
        double_stat_ms=0,
    )
    for i in range(5):
        memory.record_user_correction(
            ScopedCorrectionInput(
                scope="folder_project" if i else "global",
                scope_key=str(inbox) if i else "global",
                file_id=str(i),
                source_root=str(inbox),
                ext="png",
                ocr_keywords=["레시피" if i else "작업중"],
                tags=["초안"],
                evidence_note="태그만",
            )
        )
    for name in ("작업중.png", "최종.png"):
        path = inbox / name
        platform.seed_file(
            path, finder_tags=["개인"], ocr_text="Figma wireframe layout for checkout"
        )
        action = (await orch.scan_and_stage([path], max_tier=1)).plan.actions[0]
        assert action.finder_tags[:2] == ["개인", "design-ui"]
        if name == "작업중.png":
            assert action.op == "write_tags"
            assert "초안" in action.finder_tags
        else:
            assert action.op == "tag_and_move_rename"
            assert "초안" not in action.finder_tags

    shot = inbox / "스크린샷 2026-12-13 오후 1.00.00.png"
    personal = ["보관", "설계", "문서", "연구", "리뷰", "중요"]
    platform.seed_file(shot, finder_tags=personal, ocr_text="Figma wireframe for checkout")
    proposal = (await orch.scan_and_stage([shot], max_tier=1)).plan.actions[0]
    assert proposal.finder_tags == personal


def test_screenshot_tags_require_evidence_and_respect_personal_labels() -> None:
    candidates = ["macOS", "App", "Cache", "Swift", "swift", "Release Notes", "projects"]
    assert screenshot_tags(
        [], candidates, category="project", summary="Swift release notes", ocr="Swift",
    ) == ["Swift", "Release Notes"]
    assert screenshot_tags(
        ["Swift"], candidates, category="project", summary="Release Notes", ocr="swift",
        remembered=["보관"],
    ) == ["Swift", "보관", "Release Notes"]
    assert screenshot_tags(
        [], ["A1", "B2", "C3", "D4", "E5", "F6"], category="project",
        summary="A1 B2 C3 D4 E5 F6", ocr="A1 B2 C3 D4 E5 F6",
    ) == ["A1", "B2", "C3", "D4", "E5"]
    assert screenshot_tags(
        [], ["A1", "B2", "C3", "D4"], category="project",
        summary="A1 B2 C3 D4", ocr="",
    ) == ["A1", "B2", "C3"]
    original = ["A", "B", "C", "D", "E", "F"]
    assert screenshot_tags(
        original, candidates, category="project", summary="Swift", ocr="Swift",
    ) == original
    assert screenshot_tags(
        [], ["macOS", "screenshot"], category="project", summary="", ocr="",
    ) == ["project"]
