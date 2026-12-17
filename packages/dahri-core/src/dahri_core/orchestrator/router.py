"""80/20 Deterministic W1 Orchestrator Router and T03 Ambiguity Gate."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from dahri_core.orchestrator.naming import is_opaque_filename
from dahri_core.ports.memory_rule import MemoryRulePort
from dahri_core.schemas import (
    IMAGE_SCAN_EXTS,
    AmbiguityQuestion,
    ArtifactObservation,
    CanonicalDestId,
    GraduatedRuleMatch,
    OrganizationMode,
)

RoutingPattern = Literal["DIRECT_RULE", "DIRECT_1TURN", "REACT", "REFLECTION"]

OPAQUE_BASENAME_RE = re.compile(
    r"^(?:IMG|DSC|PXL|Screenshot|Screen Shot|스크린샷|화면 캡처|캡처|untitled)[ _-]?\d*",
    re.IGNORECASE,
)

CATEGORY_KEYWORDS: dict[CanonicalDestId, tuple[str, ...]] = {
    "courses": ("das6035", "연세", "강의", "과제", "기말", "수업", "세미나", "lecture", "syllabus", "slide"),
    "dev_errors": ("traceback", "cuda out of memory", "error:", "exception", "stacktrace", "pytest", "mypy", "stderr"),
    "receipts_admin": ("영수증", "결제", "승인번호", "세금", "청구서", "receipt", "invoice", "tax"),
    "papers_ref": ("arxiv", "abstract", "paper", "논문", "reference", "citation", "doi:"),
    "design_ui": ("figma", "wireframe", "ui", "ux", "layout", "typography", "디자인"),
    "projects": ("roadmap", "milestone", "github", "pull request", "sprint", "프로젝트"),
    "archive": ("archive", "backup", "old", "보관"),
}

CATEGORY_LABELS_KO: dict[CanonicalDestId, str] = {
    "courses": "수업 자료 (Courses)",
    "dev_errors": "개발 오류 (Dev-Errors)",
    "receipts_admin": "영수증·행정 (Receipts-Admin)",
    "papers_ref": "논문·참고자료 (Papers-Ref)",
    "design_ui": "디자인·UI (Design-UI)",
    "projects": "프로젝트 (Projects)",
    "archive": "보관함 (Archive)",
}


class RouteDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    pattern: RoutingPattern
    max_steps: int = 1
    max_rounds: int = 0
    matched_rule: GraduatedRuleMatch | None = None
    ambiguity_question: AmbiguityQuestion | None = None
    candidate_categories: list[CanonicalDestId] = []
    confidence: float = 1.0
    reason: str = ""


def has_only_image_noise(obs: ArtifactObservation) -> bool:
    """A verbose visual description cannot supply missing OCR evidence for an unnamed photo."""
    return (
        obs.ext.lower() in IMAGE_SCAN_EXTS
        and is_opaque_filename(obs.anchor.basename_nfc)
        and not any(char.isalpha() for char in obs.ocr_text)
    )


def infer_category_scores(obs: ArtifactObservation) -> dict[CanonicalDestId, int]:
    """Score each of the 7 Canonical Destinations from basename, OCR text, and VLM summary."""
    haystack = f"{obs.anchor.basename_nfc} {obs.ocr_text} {obs.vlm_summary}".lower()
    scores: dict[CanonicalDestId, int] = {}
    for dest_id, keywords in CATEGORY_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in haystack)
        if hits > 0:
            scores[dest_id] = hits
    return scores


def _build_ambiguity_question(
    obs: ArtifactObservation,
    *,
    reason_code: Literal["MULTI_PROJECT", "LOW_OCR_SIGNAL", "PII_CONFIRM"],
    candidates: Sequence[CanonicalDestId],
) -> AmbiguityQuestion:
    file_id = obs.anchor.file_id or obs.anchor.basename_nfc
    name = obs.anchor.basename_nfc
    if reason_code == "LOW_OCR_SIGNAL":
        options = [
            CATEGORY_LABELS_KO["archive"],
            CATEGORY_LABELS_KO["projects"],
            "태그만 붙이기",
        ]
        prompt = f"‘{name}’은 분류할 단서가 부족해요. 어디에 둘까요?"
    elif reason_code == "PII_CONFIRM":
        options = [
            CATEGORY_LABELS_KO["receipts_admin"],
            "태그만 붙이기",
        ]
        prompt = f"'{name}' 파일에 개인정보가 들어 있어요. 어떻게 정리할까요?"
    else:
        top_cats = list(candidates[:2])
        options = [CATEGORY_LABELS_KO[c] for c in top_cats] + ["태그만 붙이기"]
        labels_ko = ", ".join(CATEGORY_LABELS_KO[c] for c in top_cats)
        prompt = f"'{name}' 파일은 {labels_ko} 중 어디에 넣을까요?"
    return AmbiguityQuestion(
        question_id=f"Q-{uuid.uuid4().hex[:8]}",
        file_id=file_id,
        prompt_ko=prompt,
        options=options[:3],
        reason_code=reason_code,
    )


def route_observations(
    observations: Sequence[ArtifactObservation],
    *,
    memory_port: MemoryRulePort,
    has_potential_collision: bool = False,
    organization_mode: OrganizationMode = "move_and_rename",
) -> RouteDecision:
    """80/20 deterministic router selecting DIRECT_RULE / DIRECT_1TURN / REACT / REFLECTION."""
    if not observations:
        return RouteDecision(
            pattern="DIRECT_1TURN",
            max_steps=1,
            max_rounds=0,
            confidence=1.0,
            reason="Empty observation batch",
        )

    first = observations[0]

    # 1. Tier 0 graduated rule match -> DIRECT_RULE (0 LLM tokens!)
    if len(observations) == 1:
        matched_rule = memory_port.match_tier0_rule(first)
        if matched_rule is not None:
            return RouteDecision(
                pattern="DIRECT_RULE",
                max_steps=0,
                max_rounds=0,
                matched_rule=matched_rule,
                confidence=1.0,
                reason=f"Matched Tier 0 graduated rule {matched_rule.rule_id}",
            )

    # Evaluate ambiguity and memories across observations
    any_memories = any(bool(memory_port.retrieve_scoped_memories(o, limit=4)) for o in observations)
    scores_first = infer_category_scores(first)
    sorted_cats: list[CanonicalDestId] = [
        k for k, _ in sorted(scores_first.items(), key=lambda kv: kv[1], reverse=True)
    ]

    # 2. T03 Ambiguity Gate (only when moving into canonical folders; skipped for in-place modes)
    text_signal_len = len(first.ocr_text.strip()) + len(first.vlm_summary.strip())
    is_opaque_name = (
        is_opaque_filename(first.anchor.basename_nfc)
        or OPAQUE_BASENAME_RE.match(first.anchor.basename_nfc) is not None
    )
    if len(observations) == 1 and organization_mode == "move_and_rename":
        if has_only_image_noise(first) or (text_signal_len < 15 and (is_opaque_name or not sorted_cats)):
            q = _build_ambiguity_question(first, reason_code="LOW_OCR_SIGNAL", candidates=sorted_cats)
            return RouteDecision(
                pattern="REACT",
                max_steps=3,
                max_rounds=0,
                ambiguity_question=q,
                candidate_categories=sorted_cats,
                confidence=0.35,
                reason="Opaque filename with sparse OCR/VLM signal (<0.70 confidence)",
            )
        if len(sorted_cats) >= 2:
            top1 = scores_first[sorted_cats[0]]
            top2 = scores_first[sorted_cats[1]]
            confidence = top1 / max(1, top1 + top2)
            if confidence < 0.70:
                q = _build_ambiguity_question(
                    first,
                    reason_code="MULTI_PROJECT",
                    candidates=sorted_cats,
                )
                return RouteDecision(
                    pattern="REACT",
                    max_steps=3,
                    max_rounds=0,
                    ambiguity_question=q,
                    candidate_categories=sorted_cats,
                    confidence=round(confidence, 2),
                    reason="Conflicting multi-project/category signals (<0.70 confidence)",
                )

    # 3. Batch > 5 with potential collisions -> REFLECTION(max_rounds=1)
    if len(observations) > 5 and has_potential_collision:
        return RouteDecision(
            pattern="REFLECTION",
            max_steps=3,
            max_rounds=1,
            candidate_categories=sorted_cats,
            confidence=0.80,
            reason="Batch >5 items with potential collision requiring reflection pass",
        )

    # 4. >=2 candidate categories or episodic memories present -> REACT(max_steps=3)
    if len(sorted_cats) >= 2 or any_memories or len(observations) > 1:
        return RouteDecision(
            pattern="REACT",
            max_steps=3,
            max_rounds=0,
            candidate_categories=sorted_cats,
            confidence=0.85,
            reason="Multiple candidates, episodic memories, or multi-file batch",
        )

    # 5. Single clear file + 0 episodic memories -> DIRECT_1TURN
    return RouteDecision(
        pattern="DIRECT_1TURN",
        max_steps=1,
        max_rounds=0,
        candidate_categories=sorted_cats,
        confidence=0.92,
        reason="Single clear file with zero episodic memories",
    )


__all__ = [
    "CATEGORY_KEYWORDS",
    "CATEGORY_LABELS_KO",
    "RouteDecision",
    "RoutingPattern",
    "infer_category_scores",
    "route_observations",
]
