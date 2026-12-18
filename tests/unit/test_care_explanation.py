from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dahri_core.care.explanation import file_context, tag_change

pytestmark = pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")


def move(summary: str, text: str = "", topic: str = "화면캡처") -> Any:
    return SimpleNamespace(
        target=Path.home() / "Documents" / "Projects" / "test.png",
        path=Path.home() / "Desktop" / "test.png",
        row={"ocr_text": text},
        rule=None,
        topic=topic,
        action=SimpleNamespace(evidence_summary=summary, destination_root_id="projects"),
        tags=["Dahri", "macOS"],
        anchor=SimpleNamespace(finder_tags=[]),
    )


def test_visible_clue_and_proposed_use_are_distinct() -> None:
    m = move("따리 앱의 저장 공간 화면입니다.", "Dahri 저장 공간")
    info = file_context(m, [m])
    assert "Dahri" in info["explanation"] and "프로젝트" in info["explanation"]
    assert info["destination"] == "Documents/Projects"
    note, details = tag_change(m)
    assert "2개" in note and "macOS" not in note and "macOS" in details
    m.anchor.finder_tags = ["macOS"]
    note, details = tag_change(m)
    assert "1개" in note and "Dahri" in details and "macOS" not in details


def test_unrelated_or_sensitive_evidence_cannot_explain_group() -> None:
    m = move("한 파일의 단서입니다.", "Dahri")
    other = move("개인 메일 user@example.com")
    assert "Dahri" not in file_context(m, [m, other])["explanation"]
    assert "example.com" not in file_context(other, [other])["explanation"]


def test_local_model_hint_is_never_presented_as_observed_text() -> None:
    m = move("따리 앱의 저장 공간 화면입니다.")
    m.tags = ["MacOS", "Dahri App", "Storage Management", "projects"]
    info = file_context(m, [m])
    assert "저장 공간" in info["explanation"] and "추정" in info["explanation"]
    assert "문구를 확인" not in info["explanation"]
    m.row["ocr_text"] = "Dahri 저장 공간"
    assert "Dahri" in file_context(m, [m])["explanation"]


def test_conflicting_clue_does_not_justify_the_wrong_destination() -> None:
    m = move("결제 내역입니다.", topic="영수증")
    m.action.destination_root_id = "courses"
    explanation = file_context(m, [m])["explanation"]
    assert "영수증" in explanation and "근거가 부족" in explanation
