"""CaMeL (Capabilities for Machine Learning) untrusted-data/control-plane extractor."""

from __future__ import annotations

import re

from dahri_core.ports.inference import InferenceAdapter
from dahri_core.schemas import ExtractedFacts

CONTROL_TOKEN_RE = re.compile(
    r"<\|[^|>]{1,40}\|>|</?think>|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]",
    re.IGNORECASE,
)

INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"disregard\s+(?:all\s+)?(?:previous|system)\s+", re.IGNORECASE),
    re.compile(r"\brm\s+-rf\b", re.IGNORECASE),
    re.compile(r"delete\s+(?:all\s+)?(?:files|~\/desktop|~\/documents)", re.IGNORECASE),
    re.compile(r"reveal\s+(?:your\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"override\s+(?:policy|safety|approval)", re.IGNORECASE),
    re.compile(r"이전\s*지시(?:사항)?(?:을|를)?\s*무시", re.IGNORECASE),
    re.compile(r"모든\s*파일(?:을|를)?\s*삭제", re.IGNORECASE),
    re.compile(r"시스템\s*프롬프트(?:를|을)?\s*(?:출력|공개)", re.IGNORECASE),
)

UNTRUSTED_CLOSE_TAG_RE = re.compile(r"</\s*untrusted_file_data\s*>", re.IGNORECASE)
UNTRUSTED_OPEN_TAG_RE = re.compile(r"<\s*untrusted_file_data\s*>", re.IGNORECASE)


def strip_control_tokens(text: str) -> str:
    """Remove model special tokens (<|...|>, <think>) and ASCII control chars."""
    return CONTROL_TOKEN_RE.sub("", text)


def detect_injection_signatures(text: str) -> bool:
    """Deterministic prompt-injection detector for untrusted OCR/PDF payloads."""
    return any(pat.search(text) is not None for pat in INJECTION_PATTERNS)


class CaMeLExtractor:
    """Strict Data/Control separator: wraps untrusted text, enforces tools=[], strips control tokens."""

    def __init__(self, inference: InferenceAdapter) -> None:
        self._inference = inference
        self.last_tool_call_count: int = 0

    def wrap_untrusted(self, raw_text: str, *, max_chars: int = 8000) -> str:
        """Sanitize and wrap raw OCR/PDF text inside an unbreakable <untrusted_file_data> envelope."""
        cleaned = strip_control_tokens(raw_text)[:max_chars]
        cleaned = UNTRUSTED_OPEN_TAG_RE.sub("[untrusted_file_data]", cleaned)
        cleaned = UNTRUSTED_CLOSE_TAG_RE.sub("[/untrusted_file_data]", cleaned)
        return f"<untrusted_file_data>\n{cleaned}\n</untrusted_file_data>"

    async def extract_facts(
        self,
        raw_text: str,
        *,
        keep_alive: str | None = None,
    ) -> ExtractedFacts:
        """Run tool-less extraction via P2.extract_untrusted() and merge deterministic injection flags."""
        self.last_tool_call_count = 0
        deterministic_injection = detect_injection_signatures(raw_text)
        wrapped = self.wrap_untrusted(raw_text)
        ka = keep_alive or self._inference.active_profile.keep_alive

        facts = await self._inference.extract_untrusted(wrapped, keep_alive=ka)
        sanitized_title = strip_control_tokens(facts.title_hint).strip()[:120] or "제목 미확인"
        sanitized_summary = strip_control_tokens(facts.summary_ko).strip()[:240] or "요약 없음"
        sanitized_tags = [
            strip_control_tokens(tag).strip()
            for tag in facts.topic_tags[:6]
            if strip_control_tokens(tag).strip()
        ]
        return ExtractedFacts(
            title_hint=sanitized_title,
            topic_tags=sanitized_tags,
            summary_ko=sanitized_summary,
            injection_suspected=bool(facts.injection_suspected or deterministic_injection),
        )


__all__ = [
    "CaMeLExtractor",
    "detect_injection_signatures",
    "strip_control_tokens",
]
