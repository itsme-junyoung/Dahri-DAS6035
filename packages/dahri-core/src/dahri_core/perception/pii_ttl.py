"""Deterministic PII and TTL hint detector (T31) — never logs or returns raw secret values."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

KOREAN_RRN_RE = re.compile(r"\b\d{6}-?[1-8]\d{6}\b")
KOREAN_PHONE_RE = re.compile(r"(?<!\d)01[016789]-?\d{3,4}-?\d{4}(?!\d)")
CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){15,16}(?!\d)")
PEM_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
API_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[opsu]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}\b", re.IGNORECASE),
    re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"),
)
KV_SECRET_RE = re.compile(
    r"\b(?:password|passwd|secret|api_key|apikey|access_token|private_key)\s*[:=]\s*['\"]?[^\s'\"#]{6,}['\"]?",
    re.IGNORECASE,
)
SENSITIVE_KEYWORD_RE = re.compile(r"(승인번호|카드번호|비밀번호|주민등록번호)")

OTP_CONTEXT_RE = re.compile(r"(인증\s*번호|verification\s*code|(?<![a-z])OTP(?![a-z])|보안\s*코드)", re.IGNORECASE)
OTP_SIX_DIGIT_RE = re.compile(r"(?<!\d)\d{6}(?!\d)")

ERROR_STACKTRACE_RE = re.compile(
    r"(Traceback\s*\(most recent call last\)|CUDA out of memory|\b(?:RuntimeError|TypeError|ValueError|KeyError|Exception|Error):)",
    re.IGNORECASE,
)


class PiiTtlScan(BaseModel):
    """Structured PII & TTL scan result containing only safe reason codes (zero raw PII)."""

    model_config = ConfigDict(frozen=True)

    contains_pii: bool = False
    pii_reasons: list[str] = Field(default_factory=list)
    ttl_hint_hours: int | None = None


def _luhn_valid(digits: str) -> bool:
    if len(digits) not in (15, 16) or not digits.isdigit():
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _contains_luhn_card(text: str) -> bool:
    for match in CARD_CANDIDATE_RE.finditer(text):
        digits = re.sub(r"[^0-9]", "", match.group(0))
        if _luhn_valid(digits):
            return True
    return False


def scan_pii_and_ttl(text: str, *, filename: str = "") -> PiiTtlScan:
    """Deterministically detect PII (without leaking values) and compute optional TTL hints."""
    combined = f"{filename}\n{text}" if filename else text
    reasons: list[str] = []

    if KOREAN_RRN_RE.search(combined):
        reasons.append("korean_rrn")

    if KOREAN_PHONE_RE.search(combined):
        reasons.append("korean_phone")

    if _contains_luhn_card(combined):
        reasons.append("credit_card_luhn")

    if PEM_PRIVATE_KEY_RE.search(combined):
        reasons.append("pem_private_key")

    if any(pat.search(combined) for pat in API_TOKEN_PATTERNS):
        reasons.append("api_token")

    if KV_SECRET_RE.search(combined):
        reasons.append("kv_secret")

    if SENSITIVE_KEYWORD_RE.search(combined):
        reasons.append("sensitive_keyword")

    ttl_hint_hours: int | None = None
    # A screenshot's timestamp must not supply the missing code in its OCR text.
    if any(OTP_CONTEXT_RE.search(s) and OTP_SIX_DIGIT_RE.search(s) for s in (text, filename)):
        reasons.append("otp_code")
        ttl_hint_hours = 24
    elif ERROR_STACKTRACE_RE.search(combined):
        ttl_hint_hours = 168

    return PiiTtlScan(
        contains_pii=bool(reasons),
        pii_reasons=reasons,
        ttl_hint_hours=ttl_hint_hours,
    )


detect_pii_and_ttl = scan_pii_and_ttl

__all__ = ["PiiTtlScan", "detect_pii_and_ttl", "scan_pii_and_ttl"]
