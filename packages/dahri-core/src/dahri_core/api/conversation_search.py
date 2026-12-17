"""Read-only keyword search and evidence for a conversation turn."""

from __future__ import annotations

import re
from pathlib import Path

from dahri_core.api.app import DahriAppState
from dahri_core.index.hybrid_index import HybridKnowledgeIndex
from dahri_core.index.korean_tokens import extract_short_query_tokens, normalize_nfc
from dahri_core.schemas import RecallHit
from dahri_core.steward.personal_files import allowed_capture_scope

_SEARCH_SUFFIX = re.compile(
    r"(?:(?:을|를)\s*)?(?:찾아(?:\s*(?:봐|줘|주세요|줄래요?|줄\s*수\s*있(?:어|나요)))?"
    r"|검색(?:해(?:\s*(?:줘|주세요|줄래))?)?|어디(?:야|예요|에?\s*있(?:어|나요)))$"
)
_SEARCH_PREFIX = re.compile(r"^(?:찾아줘|검색|search|find)(?:\s+|[:：]\s*)(.+)$", re.IGNORECASE)


def search_terms(text: str) -> str | None:
    """Keep spaces in the actual keywords, with or without spacing in a Korean request."""
    text = normalize_nfc(text).strip().rstrip("?!。.").strip()
    if prefix := _SEARCH_PREFIX.fullmatch(text):
        return prefix[1].strip()
    if suffix := _SEARCH_SUFFIX.search(text):
        return text[: suffix.start()].strip()
    return None


def keyword_hits(state: DahriAppState, query: str) -> list[RecallHit]:
    # A view without an embedder keeps keyword queries local to SQLite, even when the
    # active profile has a model. No interaction with the shared index's live settings.
    cfg = state.config
    candidates = HybridKnowledgeIndex(state.db).search(query)
    if not candidates:
        return []
    placeholders = ",".join("?" for _ in candidates)
    with state.db.read_connection() as conn:
        visible = {
            (row["file_id"], row["current_path"])
            for row in conn.execute(
                f"""SELECT file_id, current_path FROM files
                    WHERE file_id IN ({placeholders}) AND contains_pii=0
                    AND is_stale=0 AND is_purged=0""",
                [hit.file_id for hit in candidates],
            )
        }
    roots = [*cfg.w1_managed_roots, *cfg.canonical_destinations.values(), cfg.sample_inbox_dir]
    hits = []
    for hit in candidates:
        path = Path(hit.path)
        if (
            (hit.file_id, hit.path) in visible
            and ".." not in path.parts
            and any(root in path.parents for root in roots)
            and allowed_capture_scope(path, cfg)
            and not state.policy.check_symlink_escape(path, None, roots)
            and not state.policy.check_sacred_fence(path, stat=None, managed_roots=roots)
        ):
            hits.append(hit)
    return hits if state.config is cfg else []


def match_reason(hit: RecallHit, query: str) -> str:
    # No excerpts from untrusted text, even for a direct follow-up.
    tokens = [*extract_short_query_tokens(query), *re.findall(r"[A-Za-z0-9가-힣_.-]{3,}", query)]
    if any(token.casefold() in hit.basename_nfc.casefold() for token in tokens):
        return "파일 이름에 검색어의 일부가 들어 있어요."
    if any(token.casefold() in tag.casefold() for tag in hit.tags for token in tokens):
        return "Finder 태그에 검색어의 일부가 들어 있어요."
    return "이 파일에서 색인한 글자나 요약에 검색어의 일부가 들어 있어요."
