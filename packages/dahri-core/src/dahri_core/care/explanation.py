"""Explain existing local classifications without exporting OCR or running inference again."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from dahri_core.perception.pii_ttl import scan_pii_and_ttl

if TYPE_CHECKING:
    from dahri_core.care.files import _Move

_USES = {
    "projects": "프로젝트 자료",
    "courses": "수업 자료",
    "dev_errors": "개발 오류 기록",
    "receipts_admin": "영수증이나 행정 자료",
    "papers_ref": "논문 참고 자료",
    "design_ui": "디자인 참고 자료",
    "archive": "보관할 자료",
}
_TOPICS = {
    "오류캡처": ("오류 메시지", "dev_errors"),
    "터미널": ("터미널", "dev_errors"),
    "UI레퍼런스": ("화면 디자인", "design_ui"),
    "영수증": ("영수증", "receipts_admin"),
    "강의자료": ("강의", "courses"),
    "논문참고": ("논문", "papers_ref"),
}


def folder_label(path: Path) -> str:
    if path.is_relative_to(Path.home()):
        return str(path.relative_to(Path.home()))
    return "/".join(path.parts[-2:])


def _why(first: _Move, moves: list[_Move]) -> str:
    if first.rule is not None:
        return "전에 승인한 정리 규칙의 조건과 맞아서 같은 폴더를 제안했어요."
    use = _USES.get(first.action.destination_root_id or "", "관련 자료")
    category = use + ("으로" if use.endswith("록") else "로")
    topic, expected = _TOPICS.get(first.topic, ("", ""))
    if not topic and re.fullmatch(r"[A-Z]{2,8}[0-9]{3,5}", first.topic):
        topic, expected = first.topic, "courses"
    if topic:
        clue = f"파일 이름이나 내용에서 ‘{topic}’ 관련 단서를 찾았어요."
        if expected != first.action.destination_root_id:
            return f"{clue} 다만 {category} 분류한 근거가 부족해요. 폴더를 확인해 주세요."
        return f"{clue} {category} 보여 이 폴더를 제안했어요."
    # Only repeat a short, already visible tag corroborated by every file.
    for tag in (word for label in first.tags for word in label.split()):
        if not re.fullmatch(r"[가-힣A-Za-z]{3,24}", tag) or tag.casefold() in {
            *_USES,
            "macos",
            "app",
            "png",
            "jpg",
            "pdf",
        }:
            continue
        word = re.compile(rf"(?<!\w){re.escape(tag)}(?!\w)", re.I)
        if all(word.search(m.row["ocr_text"]) for m in moves):
            return f"파일에서 ‘{tag}’ 문구를 확인했어요. {category} 보여 이 폴더를 제안했어요."
    # Quote a short shared descriptive sentence only. Never surface paths, arbitrary
    # commands, multi-line text, identifiers or the synthetic rule/plan summaries.
    hint = first.action.evidence_summary.strip()
    if (
        re.fullmatch(r"[가-힣A-Za-z ]{3,48}(?:이에요|예요|입니[다])[.]?", hint)
        and not scan_pii_and_ttl(hint).contains_pii
        and all(m.action.evidence_summary.strip() == hint for m in moves)
    ):
        return f"이 Mac에서 내용을 살펴보니 {category} 추정돼 이 폴더를 제안했어요. “{hint}”"
    return f"{category} 분류했지만, 이 폴더가 적합한 이유를 설명할 만한 단서가 부족해요."


def tag_change(first: _Move) -> tuple[str, str]:
    if first.tags == first.anchor.finder_tags:
        return "", ""
    if not first.tags:
        return "기존 태그를 지워요.", "기존 태그를 지워요."
    tags = ", ".join(first.tags)
    if first.anchor.finder_tags:
        if set(first.anchor.finder_tags) < set(first.tags):
            added = [t for t in first.tags if t not in first.anchor.finder_tags]
            return f"태그 {len(added)}개를 추가해요.", f"기존 태그에 ‘{', '.join(added)}’를 추가해요."
        return f"태그를 {len(first.tags)}개로 바꿔요.", f"태그를 ‘{tags}’로 바꿔요."
    return f"태그 {len(first.tags)}개를 붙여요.", f"‘{tags}’ 태그를 붙여요."


class FileContext(TypedDict):
    destination: str
    explanation: str


def file_context(first: _Move, moves: list[_Move]) -> FileContext:
    return {"destination": folder_label(first.target.parent), "explanation": _why(first, moves)}
