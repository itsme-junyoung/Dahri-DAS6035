"""Semantic screenshot & document naming engine (ADR-0010): subtype, PII-scrubbed naming, collision & bursts."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from dahri_core.schemas import PDF_SCAN_EXTS, TEXT_DOC_EXTS

SYMBOLIC_RENAME_TEMPLATE = "{YYYY-MM-DD}_{주제}_{핵심요약}"
MAX_STEM_CHARS = 72

# --- Opaque auto-generated filename patterns ---
_OPAQUE_PREFIX_RE = re.compile(
    r"^(?:"
    r"스크린샷|"
    r"화면\s*기록|"
    r"화면\s*캡처|"
    r"캡처|"
    r"screenshot|"
    r"screen\s*shot|"
    r"screen\s*recording|"
    r"cleanshot|"
    r"kakaotalk_(?:photo|image)|"
    r"img_|"
    r"dsc_|"
    r"pxl_|"
    r"dcim_|"
    r"untitled"
    r")(?:[\s_.-].*|\d.*)?$",
    re.IGNORECASE,
)
_OPAQUE_IMAGE_RE = re.compile(r"^image(?:[\s_.-]*\d+|\s*\(\d+\))?$", re.IGNORECASE)
_AUTO_DOC_RE = re.compile(
    r"^(?:download(?:[ _-]doc(?:ument)?)?|scan)[ _.-]?\d+(?:[ _.-]\d+)*$", re.IGNORECASE
)
_UUID_STEM_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_HEX_STEM_RE = re.compile(r"^[0-9a-f]{8,}$", re.IGNORECASE)
_HEX_DELIM_RE = re.compile(r"^[0-9a-f_-]{12,}$", re.IGNORECASE)
_DIGITS_ONLY_RE = re.compile(r"^[\d\s._-]{6,}$")

# --- Date extraction from filename ---
_DATE_SEP_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-._](\d{1,2})[-._](\d{1,2})(?!\d)")
_DATE_COMPACT_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)")
_ALREADY_SEMANTIC_PREFIX_RE = re.compile(r"^(?:19|20)\d{2}-\d{2}-\d{2}_[^_]+_.+$")

# --- Course code & non-course prefix exclusion ---
_COURSE_CODE_RE = re.compile(r"\b([A-Za-z]{2,5}\d{3,4})\b")
_NON_COURSE_PREFIXES: frozenset[str] = frozenset(
    {
        "IMG",
        "DSC",
        "PXL",
        "DCIM",
        "HTTP",
        "HTTPS",
        "ERR",
        "UTF",
        "SHA",
        "MD",
        "ISO",
        "PORT",
        "PID",
        "EXIT",
        "CODE",
        "UUID",
        "RGB",
        "RGBA",
        "PNG",
        "JPG",
        "JPEG",
        "PDF",
        "CSV",
        "TXT",
        "JSON",
        "YAML",
        "TOML",
        "HTML",
        "CUDA",
        "PY",
        "NODE",
        "MACOS",
    }
)

# --- Subtype classification cues ---
_OTP_CONTEXT_RE = re.compile(
    r"(인증번호|verification\s*code|\bOTP\b|보안코드|2FA|일회용\s*비밀번호|로그인\s*코드)",
    re.IGNORECASE,
)
_OTP_DIGITS_RE = re.compile(r"(?<!\d)\d{4,8}(?!\d)")

_EXCEPTION_RE = re.compile(r"\b\w+\.\w+(?:Error|Exception)\b", re.IGNORECASE)
_DEV_ERROR_RE = re.compile(
    r"(traceback\s*\(most recent call last\)|cuda out of memory|"
    r"\b(?:runtimeerror|typeerror|valueerror|keyerror|attributeerror|assertionerror|"
    r"importerror|modulenotfounderror|syntaxerror|exception|segfault|panic)\b|"
    r"\berror:|\bstderr\b|\bexit\s+code\b|\berrno\b|\bfailed\b)",
    re.IGNORECASE,
)
_DEV_TERMINAL_RE = re.compile(
    r"(?:^|\n)\s*(?:\$\s+\w+|%\s+\w+)|"
    r"\b(?:zsh|bash|iterm|terminal|kubectl|docker\s+compose|git\s+(?:status|diff|push|commit)|"
    r"uv\s+run|npm\s+err|pnpm\s+err|cargo\s+build)\b",
    re.IGNORECASE,
)
_COURSE_KW_RE = re.compile(
    r"(연세|강의|과제|기말|중간고사|수업|세미나|학점|교수|\blecture\b|\bsyllabus\b|"
    r"\bslide\b|\bassignment\b|\bhomework\b|\bmidterm\b|\bfinal\s+project\b|\bweek\s*\d+\b|\d+주차)",
    re.IGNORECASE,
)
_RECEIPT_KW_RE = re.compile(
    r"(영수증|결제|승인번호|세금계산서|세금|청구서|거래명세|매출전표|카드결제|결제금액|주문내역|부가세|"
    r"\breceipt\b|\binvoice\b|\btax\b|\bpayment\b|\bsubtotal\b)",
    re.IGNORECASE,
)
_DESIGN_UI_RE = re.compile(
    r"(figma|wireframe|mockup|prototype|mobbin|storybook|typography|design\s*system|"
    r"디자인|와이어프레임|레퍼런스|컴포넌트|레이아웃|\bui\b|\bux\b|\blayout\b|\btailwind\b)",
    re.IGNORECASE,
)
_PAPERS_REF_RE = re.compile(
    r"(arxiv|abstract|doi:|et\s+al\.|proceedings|neurips|icml|iclr|cvpr|emnlp|"
    r"논문|참고문헌|초록|\bpaper\b|\bcitation\b|\breference\b|\bmethodology\b|\bieee\b|\bacm\b)",
    re.IGNORECASE,
)

# --- Scrubbing & sanitization regexes ---
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_TOKEN_SCRUB_RE = re.compile(
    r"(?:"
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|-----END [A-Z0-9 ]*PRIVATE KEY-----|"
    r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}\b|"
    r"\bsk-[A-Za-z0-9_-]{12,}\b|"
    r"\bgh[opsu]_[A-Za-z0-9]{12,}\b|"
    r"\bAIza[0-9A-Za-z_-]{12,}\b|"
    r"\bAKIA[0-9A-Z]{12,}\b|"
    r"\bxox[baprs]-[0-9A-Za-z-]{8,}\b|"
    r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}(?:\.[A-Za-z0-9_-]{6,})?\b"
    r")",
    re.IGNORECASE,
)
_PHONE_SCRUB_RE = re.compile(r"(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)")
_RRN_SCRUB_RE = re.compile(r"(?<!\d)\d{6}-?[1-8]\d{6}(?!\d)")
_KV_SECRET_SCRUB_RE = re.compile(
    r"\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|private[_-]?key)\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_COURSE_OR_DIGITS_RE = re.compile(r"([A-Za-z]{2,5}\d{3,4})|(\d{4,})")
_UNSAFE_FS_RE = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')
_CLUTTER_PUNCT_RE = re.compile(r"[\[\](){},;!~`@#$%^&+=]+")
_MULTI_SEP_RE = re.compile(r"[\s_.-]+")

_GENERIC_PLACEHOLDER_HINTS: frozenset[str] = frozenset(
    {
        "테스트 문서",
        "비신뢰 입력에서 추출한 요약이에요.",
        "비신뢰 입력에서 추출한 요약이에요",
        "비신뢰 입력에서 추출한 요약입니다.",
        "비신뢰 입력에서 추출한 요약입니다",
        "스크린샷 시각 요약 (테스트)",
    }
)

_DEST_TO_TOPIC_KO: dict[str, str] = {
    "courses": "강의자료",
    "dev_errors": "오류캡처",
    "receipts_admin": "영수증",
    "papers_ref": "논문참고",
    "design_ui": "UI레퍼런스",
    "projects": "프로젝트",
    "archive": "보관자료",
}

_CATEGORY_TAGS = {
    "courses": "course",
    "dev_errors": "dev-error",
    "receipts_admin": "receipt",
    "papers_ref": "paper",
    "design_ui": "design-ui",
    "projects": "project",
    "archive": "archive",
}


_SUBTYPE_DEFAULT_SUMMARY_KO: dict[str, str] = {
    "ephemeral_otp": "임시인증",
    "dev_errors": "디버그로그",
    "courses": "수업노트",
    "receipts_admin": "결제내역",
    "design_ui": "화면시안",
    "papers_ref": "연구메모",
    "general_capture": "캡처",
}


def classification_tag(category: str, topic: str) -> str:
    """Finder's stable category vocabulary is independent of folder IDs and display labels."""
    if category == "courses" and _COURSE_CODE_RE.fullmatch(topic):
        return topic.casefold()
    return _CATEGORY_TAGS.get(category, topic)


def fold_basename_nfc(name: str) -> str:
    """APFS case-insensitive NFC folding key for filename collision checks."""
    return unicodedata.normalize("NFC", name).casefold()


def screenshot_tags(
    existing: list[str], candidates: list[str], *, category: str,
    summary: str, ocr: str, remembered: Sequence[str] = (),
) -> list[str]:
    """Prefer two specific labels. Add more only with supporting evidence."""

    def key(tag: str) -> str:
        return "".join(fold_basename_nfc(tag).split())

    def tag_key(tag: str) -> str:
        return key(tag[:-4] if tag.casefold().endswith(" app") else tag)

    tags = list(existing)
    if len(tags) >= 5:
        return tags
    seen = {tag_key(tag) for tag in existing}
    for tag in remembered:
        if tag_key(tag) and tag_key(tag) not in seen:
            tags.append(tag)
            seen.add(tag_key(tag))
            if len(tags) >= 5:
                return tags

    title, text = key(summary), key(ocr)
    generic = {"screenshot", "스크린샷", "화면캡처", "캡처", "이미지", "png", "macos", "app"}
    categories = {*_CATEGORY_TAGS, *_CATEGORY_TAGS.values(), key(category)}
    ranked: list[tuple[int, str]] = []
    for tag in candidates:
        tag = " ".join(tag.split())
        label = tag_key(tag)
        if not label or label in seen or label in generic or label in categories:
            continue
        seen.add(label)
        score = 2 * int(label in title) + int(label in text)
        ranked.append((score, tag))

    for score, tag in sorted(ranked, key=lambda pair: -pair[0]):
        # A third needs the title/summary or OCR, a fourth and fifth need both.
        if len(tags) >= 5 or (len(tags) >= 3 and score < 3) or (len(tags) >= 2 and not score):
            break
        tags.append(tag)
    if len(tags) < 2 and category and key(category) not in seen | generic:
        tags.append(category)
    return tags


def _detect_course_code(text: str) -> str | None:
    for match in _COURSE_CODE_RE.finditer(text):
        token = match.group(1).upper()
        prefix = re.match(r"^[A-Z]+", token)
        if prefix and prefix.group(0) not in _NON_COURSE_PREFIXES:
            return token
    return None


def is_opaque_filename(basename: str) -> bool:
    """Return True for auto-generated / opaque screenshot, camera, KakaoTalk, hex, or UUID basenames."""
    nfc = unicodedata.normalize("NFC", basename.strip())
    if not nfc:
        return True
    stem = Path(nfc).stem.strip()
    if not stem:
        return True
    if _OPAQUE_PREFIX_RE.match(stem):
        return True
    if _OPAQUE_IMAGE_RE.match(stem):
        return True
    if _AUTO_DOC_RE.fullmatch(stem):
        return True
    if _UUID_STEM_RE.match(stem):
        return True
    if _HEX_STEM_RE.match(stem):
        return True
    if _HEX_DELIM_RE.match(stem):
        hex_only = re.sub(r"[^0-9a-fA-F]", "", stem)
        if len(hex_only) >= 8 and len(hex_only) == len(re.sub(r"[_-]", "", stem)):
            return True
    return _DIGITS_ONLY_RE.match(stem) is not None


def classify_screenshot_subtype(
    basename: str,
    ocr_text: str,
    ext: str,
    *,
    contains_pii: bool = False,
    pii_reasons: Sequence[str] = (),
) -> tuple[str, str]:
    """Classify a capture/document into (subtype_key, topic_ko)."""
    del contains_pii
    nfc_name = unicodedata.normalize("NFC", basename or "")
    nfc_text = unicodedata.normalize("NFC", ocr_text or "")
    combined = f"{nfc_name}\n{nfc_text}"
    ext_norm = ext.lower() if ext.startswith(".") else f".{ext.lower()}" if ext else ""

    # 1. Ephemeral OTP
    if (
        any(r.lower() in ("otp", "otp_code") for r in pii_reasons)
        or (_OTP_CONTEXT_RE.search(combined) and _OTP_DIGITS_RE.search(combined))
        or (
            "인증번호" in combined
            and ("입력" in combined or "보안" in combined or "코드" in combined)
        )
    ):
        return ("ephemeral_otp", "인증번호")

    # 2. Dev errors / terminal
    if _DEV_ERROR_RE.search(combined) or _EXCEPTION_RE.search(combined):
        return ("dev_errors", "오류캡처")
    if _DEV_TERMINAL_RE.search(combined):
        return ("dev_errors", "터미널")

    # 3. Courses (with detected course code e.g. DAS6035)
    course_code = _detect_course_code(combined)
    if course_code is not None or _COURSE_KW_RE.search(combined):
        return ("courses", course_code or "강의자료")

    # 4. Receipts / admin
    if _RECEIPT_KW_RE.search(combined):
        return ("receipts_admin", "영수증")

    # 5. Design / UI reference
    if _DESIGN_UI_RE.search(combined):
        return ("design_ui", "UI레퍼런스")

    # 6. Papers / references
    if _PAPERS_REF_RE.search(combined):
        return ("papers_ref", "논문참고")

    # 7. General capture / document
    if ext_norm in TEXT_DOC_EXTS or ext_norm in PDF_SCAN_EXTS:
        return ("general_capture", "문서")
    return ("general_capture", "화면캡처")


def _extract_date_str(basename: str, mtime_ns: int) -> str:
    """Extract YYYY-MM-DD from filename timestamp or fall back to local date of mtime_ns."""
    m_sep = _DATE_SEP_RE.search(basename)
    if m_sep:
        year, month, day = int(m_sep.group(1)), int(m_sep.group(2)), int(m_sep.group(3))
        if 1990 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31:
            return f"{year:04d}-{month:02d}-{day:02d}"

    m_compact = _DATE_COMPACT_RE.search(basename)
    if m_compact:
        year, month, day = int(m_compact.group(1)), int(m_compact.group(2)), int(m_compact.group(3))
        if 1990 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31:
            return f"{year:04d}-{month:02d}-{day:02d}"

    if mtime_ns > 0:
        try:
            return datetime.fromtimestamp(mtime_ns / 1_000_000_000).strftime("%Y-%m-%d")
        except (OSError, OverflowError, ValueError):
            pass
    return datetime.now().strftime("%Y-%m-%d")


def _scrub_sensitive_fragments(text: str) -> str:
    """Deterministically strip URLs, emails, secret tokens, phones, RRNs, and >=4-digit runs outside course codes."""
    cleaned = unicodedata.normalize("NFC", text)
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = _EMAIL_RE.sub(" ", cleaned)
    cleaned = _KV_SECRET_SCRUB_RE.sub(" ", cleaned)
    cleaned = _TOKEN_SCRUB_RE.sub(" ", cleaned)
    cleaned = _RRN_SCRUB_RE.sub(" ", cleaned)
    cleaned = _PHONE_SCRUB_RE.sub(" ", cleaned)

    def _keep_course_drop_long_digits(match: re.Match[str]) -> str:
        course = match.group(1)
        if course is not None:
            upper = course.upper()
            prefix_match = re.match(r"^[A-Z]+", upper)
            if prefix_match and prefix_match.group(0) not in _NON_COURSE_PREFIXES:
                return upper
            return " "
        return " "

    cleaned = _COURSE_OR_DIGITS_RE.sub(_keep_course_drop_long_digits, cleaned)
    return cleaned


def _sanitize_segment(raw: str, *, max_len: int = 44) -> str:
    """Sanitize a filename segment: scrub sensitive runs, strip unsafe chars, collapse whitespace to '-'."""
    scrubbed = _scrub_sensitive_fragments(raw)
    scrubbed = _UNSAFE_FS_RE.sub(" ", scrubbed)
    scrubbed = _CLUTTER_PUNCT_RE.sub(" ", scrubbed)
    scrubbed = _MULTI_SEP_RE.sub("-", scrubbed.strip())
    scrubbed = scrubbed.strip("-_.")
    if len(scrubbed) > max_len:
        scrubbed = scrubbed[:max_len].rstrip("-_.")
    return scrubbed


def _pick_summary_candidate(
    *,
    original_basename: str,
    ocr_text: str,
    title_hint: str | None,
    summary_ko: str | None,
    topic_ko: str,
    subtype_key: str,
    ext: str,
) -> str:
    """Select the cleanest concise summary phrase from title_hint, summary_ko, ocr_text, or non-opaque stem."""
    candidates: list[str] = []
    if subtype_key == "dev_errors":
        # An exception line identifies the fault more precisely than a generic model title.
        for line in ocr_text.splitlines():
            if _EXCEPTION_RE.search(line):
                candidates.append(line.strip())
                break
    if title_hint and title_hint.strip() not in _GENERIC_PLACEHOLDER_HINTS:
        t_clean = title_hint.strip()
        if not is_opaque_filename(t_clean):
            candidates.append(t_clean)
    if summary_ko and summary_ko.strip() not in _GENERIC_PLACEHOLDER_HINTS:
        candidates.append(summary_ko.strip())
    if ocr_text and ocr_text.strip():
        lines = [ln.strip() for ln in ocr_text.splitlines() if ln.strip()]
        if lines:
            candidates.append(" ".join(lines[:2])[:120])
    if not is_opaque_filename(original_basename):
        stem = Path(original_basename).stem
        candidates.append(stem)

    topic_lower = topic_ko.casefold()
    for raw_cand in candidates:
        seg = _sanitize_segment(raw_cand, max_len=44)
        if not seg:
            continue
        # Trim duplicate leading topic token (e.g. DAS6035-AI-Agent -> AI-Agent)
        if seg.casefold().startswith(topic_lower + "-"):
            seg = seg[len(topic_ko) + 1 :].lstrip("-_.")
        elif seg.casefold() == topic_lower:
            continue
        if seg:
            return seg

    ext_lower = ext.lower()
    if subtype_key == "general_capture" and ext_lower in TEXT_DOC_EXTS:
        return "데이터" if ext_lower == ".csv" else "문서메모"
    return _SUBTYPE_DEFAULT_SUMMARY_KO.get(subtype_key, "캡처")


def synthesize_semantic_filename(
    *,
    original_basename: str,
    mtime_ns: int,
    ocr_text: str,
    dest_id: str | None = None,
    visual_summary: str = "",
    title_hint: str | None = None,
    summary_ko: str | None = None,
    contains_pii: bool = False,
    pii_reasons: Sequence[str] = (),
) -> str:
    """Build NFC-normalized `{YYYY-MM-DD}_{주제}_{핵심요약}.{ext}` (<=72-char stem, PII-safe)."""
    orig_nfc = unicodedata.normalize("NFC", original_basename)
    if contains_pii:
        return orig_nfc

    ext = Path(orig_nfc).suffix
    orig_stem = Path(orig_nfc).stem

    # If the filename already follows a clean semantic date_topic_summary pattern and is non-opaque,
    # keep it untouched so rename_in_place cleanly degrades to write_tags without churn.
    if (
        not is_opaque_filename(orig_nfc)
        and _ALREADY_SEMANTIC_PREFIX_RE.match(orig_stem) is not None
        and len(orig_stem) <= MAX_STEM_CHARS
        and _UNSAFE_FS_RE.search(orig_stem) is None
    ):
        return orig_nfc

    date_str = _extract_date_str(orig_nfc, mtime_ns)
    subtype_key, topic_ko = classify_screenshot_subtype(
        orig_nfc,
        ocr_text,
        ext,
        contains_pii=contains_pii,
        pii_reasons=pii_reasons,
    )
    if dest_id is not None and subtype_key == "general_capture" and dest_id in _DEST_TO_TOPIC_KO:
        topic_ko = _DEST_TO_TOPIC_KO[dest_id]
    if dest_id == "design_ui":
        evidence = f"{ocr_text}\n{visual_summary}\n{title_hint or ''}\n{summary_ko or ''}"
        if re.search(
            r"→|->|diagram|flowchart|arrow|다이어그램|흐름도|구성도|아키텍처|화살표", evidence, re.IGNORECASE
        ):
            topic_ko = "Diagram"

    topic_clean = _sanitize_segment(topic_ko, max_len=20) or "화면캡처"
    summary_clean = _pick_summary_candidate(
        original_basename=orig_nfc,
        ocr_text=ocr_text,
        title_hint=title_hint,
        summary_ko=summary_ko,
        topic_ko=topic_clean,
        subtype_key=subtype_key,
        ext=ext,
    )

    body = f"{topic_clean}_{summary_clean}" if summary_clean else topic_clean
    # Final defense-in-depth scrub on body (after leading YYYY-MM-DD_)
    body_parts = [_sanitize_segment(p, max_len=48) for p in body.split("_")]
    body_clean = "_".join(p for p in body_parts if p) or "화면캡처"

    stem = f"{date_str}_{body_clean}"
    if len(stem) > MAX_STEM_CHARS:
        stem = stem[:MAX_STEM_CHARS].rstrip("-_.")
    if not stem or stem.startswith("."):
        stem = f"{date_str}_화면캡처"

    return unicodedata.normalize("NFC", f"{stem}{ext}")


def resolve_collision_free_basename(
    parent_dir: Path,
    desired_basename: str,
    *,
    existing_folded_names: set[str],
    reserved_folded_names: set[str],
    source_basename: str | None = None,
) -> str:
    """Resolve APFS case-insensitive NFC collisions across on-disk siblings and intra-batch reservations."""
    del parent_dir
    desired_nfc = unicodedata.normalize("NFC", desired_basename)
    source_folded = fold_basename_nfc(source_basename) if source_basename is not None else None

    occupied: set[str] = set(existing_folded_names) | set(reserved_folded_names)
    if source_folded is not None:
        occupied.discard(source_folded)

    desired_folded = fold_basename_nfc(desired_nfc)
    if desired_folded not in occupied:
        reserved_folded_names.add(desired_folded)
        return desired_nfc

    ext = Path(desired_nfc).suffix
    base_stem = Path(desired_nfc).stem
    suffix_idx = 2
    while True:
        suffix = f"-{suffix_idx}"
        max_base = max(1, MAX_STEM_CHARS - len(suffix))
        trimmed_stem = base_stem[:max_base].rstrip("-_.")
        if not trimmed_stem:
            trimmed_stem = "file"
        candidate = unicodedata.normalize("NFC", f"{trimmed_stem}{suffix}{ext}")
        cand_folded = fold_basename_nfc(candidate)
        if cand_folded not in occupied:
            reserved_folded_names.add(cand_folded)
            return candidate
        suffix_idx += 1


def assign_burst_groups(
    items: Sequence[tuple[str, str, int]],
    window_sec: int = 60,
) -> dict[str, tuple[str, int]]:
    """Group consecutive captures in the same parent directory within `window_sec` seconds (size >= 2)."""
    by_parent: dict[str, list[tuple[str, int]]] = {}
    for file_id, parent_dir_str, mtime_ns in items:
        norm_parent = unicodedata.normalize("NFC", parent_dir_str)
        by_parent.setdefault(norm_parent, []).append((file_id, int(mtime_ns)))

    window_ns = max(0, int(window_sec)) * 1_000_000_000
    result: dict[str, tuple[str, int]] = {}

    for parent, entries in by_parent.items():
        entries.sort(key=lambda pair: (pair[1], pair[0]))
        clusters: list[list[tuple[str, int]]] = []
        for fid, mtime_ns in entries:
            if not clusters:
                clusters.append([(fid, mtime_ns)])
                continue
            prev_mtime_ns = clusters[-1][-1][1]
            if (mtime_ns - prev_mtime_ns) <= window_ns:
                clusters[-1].append((fid, mtime_ns))
            else:
                clusters.append([(fid, mtime_ns)])

        for cluster in clusters:
            if len(cluster) < 2:
                continue
            first_fid, first_mtime = cluster[0]
            digest = hashlib.sha256(f"{parent}:{first_fid}:{first_mtime}".encode()).hexdigest()[:8]
            group_id = f"burst-{digest}"
            group_size = len(cluster)
            for fid, _ in cluster:
                result[fid] = (group_id, group_size)

    return result


__all__ = [
    "MAX_STEM_CHARS",
    "SYMBOLIC_RENAME_TEMPLATE",
    "assign_burst_groups",
    "classification_tag",
    "classify_screenshot_subtype",
    "fold_basename_nfc",
    "is_opaque_filename",
    "resolve_collision_free_basename",
    "synthesize_semantic_filename",
]
