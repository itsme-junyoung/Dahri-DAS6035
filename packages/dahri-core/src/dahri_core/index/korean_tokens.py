"""Deterministic Unicode NFC normalization and Hangul 2-gram sliding token extractor (T01, T02)."""

from __future__ import annotations

import re
import unicodedata

_HANGUL_RUN_RE = re.compile(r"[가-힣]+")
_SHORT_ASCII_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{1,2}(?![A-Za-z0-9])")


def normalize_nfc(text: str) -> str:
    """Normalize macOS NFD filenames and Korean text to canonical Unicode NFC."""
    return unicodedata.normalize("NFC", text)


def extract_hangul_2grams(text: str) -> list[str]:
    """Extract 1-2 char Hangul tokens, sliding Hangul 2-grams, and 1-2 char ASCII tokens.

    Examples:
        "영수증" -> ["영수", "수증"]
        "세미나자료" -> ["세미", "미나", "나자", "자료"]
        "연세 과제 AI" -> ["연세", "과제", "ai"]
    """
    nfc = normalize_nfc(text)
    tokens: list[str] = []

    for match in _HANGUL_RUN_RE.finditer(nfc):
        run = match.group(0)
        run_len = len(run)
        if run_len <= 2:
            tokens.append(run)
        else:
            for idx in range(run_len - 1):
                tokens.append(run[idx : idx + 2])

    for match in _SHORT_ASCII_RE.finditer(nfc):
        tok = match.group(0).lower()
        if 1 <= len(tok) <= 2:
            tokens.append(tok)

    return tokens


def extract_short_query_tokens(query: str) -> list[str]:
    """Deduplicated 1-2 char Hangul/ASCII query tokens preserving discovery order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for tok in extract_hangul_2grams(query):
        if tok not in seen:
            seen.add(tok)
            ordered.append(tok)
    return ordered


__all__ = [
    "extract_hangul_2grams",
    "extract_short_query_tokens",
    "normalize_nfc",
]
