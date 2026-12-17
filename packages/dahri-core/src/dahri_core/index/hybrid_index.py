"""Module M2: HybridKnowledgeIndex (FTS5 trigram + Hangul 2-gram + conditional bge-m3 sqlite-vec + RRF(k=60))."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import re
import sqlite3
import struct
import uuid
from collections import Counter
from collections.abc import Collection, Coroutine, Sequence
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any, Literal

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import SUBCODE_NOT_FOUND, DahriError, ValidationDahriError
from dahri_core.index.korean_tokens import (
    extract_hangul_2grams,
    extract_short_query_tokens,
    normalize_nfc,
)
from dahri_core.ports.inference import InferenceAdapter
from dahri_core.ports.platform import PlatformAdapter
from dahri_core.schemas import ArtifactObservation, PurgeReceipt, RecallHit

_RRF_K = 60.0
_EXPECTED_EMBED_DIM = 1024
_TRIGRAM_TERM_RE = re.compile(r"[A-Za-z0-9가-힣_.-]{3,}")
PII_REDACTED_SNIPPET = "개인정보가 포함돼 미리보기를 가렸어요"


def _run_coro_sync[T](coro: Coroutine[Any, Any, T]) -> T:
    """Execute a coroutine safely whether or not an asyncio event loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _pack_float32(vec: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _build_fts_trigram_query(query_nfc: str) -> str | None:
    terms = _TRIGRAM_TERM_RE.findall(query_nfc)
    if not terms:
        return None
    escaped = ['"' + t.replace('"', '""') + '"' for t in terms[:8]]
    return " OR ".join(escaped)


def _make_snippet(basename_nfc: str, ocr_text: str, vlm_summary: str, query_nfc: str) -> str:
    combined = (ocr_text or vlm_summary or basename_nfc).strip()
    if not combined:
        return basename_nfc
    norm = normalize_nfc(combined)
    idx = norm.lower().find(query_nfc.lower()) if query_nfc else -1
    if idx >= 0:
        start = max(0, idx - 30)
        end = min(len(norm), idx + len(query_nfc) + 90)
        return norm[start:end].replace("\n", " ")
    return norm[:140].replace("\n", " ")


class HybridKnowledgeIndex:
    """Single-file SQLite WAL hybrid index supporting Korean 1-2 char recall and privacy purge."""

    def __init__(
        self,
        db: Database,
        inference: InferenceAdapter | None = None,
        config: DahriConfig | None = None,
        platform: PlatformAdapter | None = None,
    ) -> None:
        self.db = db
        self.inference = inference
        self.config = config
        self.platform = platform

    def init_vector_table(self, conn: sqlite3.Connection) -> bool:
        """Conditionally load sqlite-vec and create chunks_vec (FLOAT[1024] cosine)."""
        return self.db.init_vector_table(conn)

    def _compute_embedding_or_none(self, text: str) -> list[float] | None:
        if self.inference is None:
            return None
        profile = self.inference.active_profile
        if profile.embed_model is None:
            return None
        cleaned = text.strip()
        if not cleaned:
            return None
        try:
            vectors = _run_coro_sync(
                self.inference.embed([cleaned], keep_alive=profile.keep_alive)
            )
            if not vectors or len(vectors[0]) != _EXPECTED_EMBED_DIM:
                return None
            return [float(x) for x in vectors[0]]
        except Exception:
            # Graceful lexical_only fallback when embedder is unavailable (T06)
            return None

    async def _acompute_embedding_or_none(self, text: str) -> list[float] | None:
        if self.inference is None:
            return None
        profile = self.inference.active_profile
        if profile.embed_model is None:
            return None
        cleaned = text.strip()
        if not cleaned:
            return None
        try:
            vectors = await self.inference.embed([cleaned], keep_alive=profile.keep_alive)
            if not vectors or len(vectors[0]) != _EXPECTED_EMBED_DIM:
                return None
            return [float(x) for x in vectors[0]]
        except Exception:
            return None

    def _resolve_file_id_and_purge_state(self, obs: ArtifactObservation) -> tuple[str, bool]:
        """Resolve canonical file_id and detect if an existing row is already purged."""
        preferred = obs.anchor.file_id or obs.anchor.dahri_id_xattr
        with self.db.read_connection() as conn:
            if preferred is not None:
                row = conn.execute(
                    "SELECT file_id, is_purged FROM files WHERE file_id = ?",
                    (preferred,),
                ).fetchone()
                if row is not None:
                    return (str(row["file_id"]), int(row["is_purged"]) == 1)

            anchor_row = conn.execute(
                "SELECT file_id, is_purged FROM files WHERE volume_uuid = ? AND inode = ? AND is_stale = 0",
                (obs.anchor.volume_uuid, obs.anchor.inode),
            ).fetchone()
            if anchor_row is not None:
                return (str(anchor_row["file_id"]), int(anchor_row["is_purged"]) == 1)

        return (preferred or str(uuid.uuid4()), False)

    def _write_observation_tx(
        self,
        obs: ArtifactObservation,
        *,
        file_id: str,
        tags: list[str],
        embedding_vec: list[float] | None,
        force_unpurge: bool,
    ) -> str:
        basename_nfc = normalize_nfc(obs.anchor.basename_nfc or Path(obs.anchor.path).name)
        ocr_nfc = normalize_nfc(obs.ocr_text)
        summary_nfc = normalize_nfc(obs.vlm_summary)
        tags_nfc = [normalize_nfc(t) for t in tags]
        tags_text = " ".join(tags_nfc)
        if obs.contains_pii:
            # Never index raw or partially scrubbed PII basenames/text into FTS
            fts_title = ""
            content_text = ""
        else:
            fts_title = basename_nfc
            content_text = "\n".join(part for part in (ocr_nfc, summary_nfc) if part)
        ttl_expires_at = (
            (obs.observed_at + timedelta(hours=obs.ttl_hint_hours))
            .astimezone(UTC)
            .strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            if obs.ttl_hint_hours is not None
            else None
        )
        is_dataless_int = 1 if obs.anchor.is_dataless else 0
        sha_head = None if obs.anchor.is_dataless else (obs.anchor.sha256_head64k or "")
        if not obs.anchor.is_dataless and obs.anchor.sha256_head64k is None:
            sha_head = ""

        with self.db.write_transaction() as conn:
            existing = conn.execute(
                "SELECT rowid_seq, is_purged FROM files WHERE file_id = ?",
                (file_id,),
            ).fetchone()
            if existing is not None and int(existing["is_purged"]) == 1 and not force_unpurge:
                return file_id

            # Preserve rowid_seq strictly via ON CONFLICT(file_id) DO UPDATE (NEVER INSERT OR REPLACE)
            conn.execute(
                """
                INSERT INTO files (
                    file_id, volume_uuid, inode, sha256_head64k, sha256_full,
                    current_path, basename_nfc, ext, uttype, size_bytes, mtime_ns,
                    is_dataless, contains_pii, ttl_expires_at, perception_tier,
                    ocr_text, vlm_summary, finder_tags_json, observed_revision,
                    is_stale, is_purged
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, 1,
                    0, 0
                )
                ON CONFLICT(file_id) DO UPDATE SET
                    volume_uuid = excluded.volume_uuid,
                    inode = excluded.inode,
                    sha256_head64k = excluded.sha256_head64k,
                    sha256_full = excluded.sha256_full,
                    current_path = excluded.current_path,
                    basename_nfc = excluded.basename_nfc,
                    ext = excluded.ext,
                    uttype = excluded.uttype,
                    size_bytes = excluded.size_bytes,
                    mtime_ns = excluded.mtime_ns,
                    is_dataless = excluded.is_dataless,
                    contains_pii = excluded.contains_pii,
                    ttl_expires_at = COALESCE(files.ttl_expires_at, excluded.ttl_expires_at),
                    perception_tier = excluded.perception_tier,
                    ocr_text = excluded.ocr_text,
                    vlm_summary = excluded.vlm_summary,
                    finder_tags_json = excluded.finder_tags_json,
                    observed_revision = files.observed_revision + 1,
                    is_stale = 0,
                    is_purged = 0,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                """,
                (
                    file_id,
                    obs.anchor.volume_uuid,
                    obs.anchor.inode,
                    sha_head,
                    obs.anchor.sha256_full,
                    obs.anchor.path,
                    basename_nfc,
                    obs.ext,
                    obs.uttype,
                    obs.anchor.size_bytes,
                    obs.anchor.mtime_ns,
                    is_dataless_int,
                    1 if obs.contains_pii else 0,
                    ttl_expires_at,
                    obs.perception_tier,
                    ocr_nfc,
                    summary_nfc,
                    json.dumps(tags_nfc, ensure_ascii=False),
                ),
            )

            row_seq = int(
                conn.execute("SELECT rowid_seq FROM files WHERE file_id = ?", (file_id,)).fetchone()[0]
            )

            # Axis 1: FTS5 trigram mapped 1:1 to files.rowid_seq
            conn.execute("DELETE FROM chunks_fts WHERE rowid = ?", (row_seq,))
            conn.execute(
                """
                INSERT INTO chunks_fts(rowid, file_id, title_nfc, tags_text, content_text)
                VALUES (?, ?, ?, ?, ?)
                """,
                (row_seq, file_id, fts_title, tags_text, content_text),
            )

            # Axis 2: Hangul 2-gram & 1-2 char short token table
            conn.execute("DELETE FROM chunks_fts_short WHERE file_id = ?", (file_id,))
            short_rows: list[tuple[str, str, str, int]] = []
            field_texts: tuple[tuple[str, str], ...] = (
                (("tag", tags_text),)
                if obs.contains_pii
                else (
                    ("title", basename_nfc),
                    ("tag", tags_text),
                    ("ocr", ocr_nfc),
                    ("summary", summary_nfc),
                )
            )
            for field_kind, f_text in field_texts:
                if not f_text:
                    continue
                counts = Counter(extract_hangul_2grams(f_text))
                for token, freq in counts.items():
                    short_rows.append((token, file_id, field_kind, int(freq)))
            if short_rows:
                conn.executemany(
                    """
                    INSERT INTO chunks_fts_short(token_nfc, file_id, field_kind, term_freq)
                    VALUES (?, ?, ?, ?)
                    """,
                    short_rows,
                )

            # Axis 3: Conditional sqlite-vec FLOAT[1024] vector index (strictly excluded for PII)
            if obs.contains_pii:
                if self.db.load_sqlite_vec(conn):
                    vec_tbl = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chunks_vec'"
                    ).fetchone()
                    if vec_tbl is not None:
                        conn.execute("DELETE FROM chunks_vec WHERE file_id = ?", (file_id,))
            elif embedding_vec is not None and self.db.init_vector_table(conn):
                conn.execute("DELETE FROM chunks_vec WHERE file_id = ?", (file_id,))
                conn.execute(
                    "INSERT INTO chunks_vec(file_id, embedding) VALUES (?, ?)",
                    (file_id, _pack_float32(embedding_vec)),
                )

        return file_id

    def upsert_observation(
        self,
        obs: ArtifactObservation,
        *,
        tags: Sequence[str] | None = None,
        force_unpurge: bool = False,
    ) -> str:
        """Index an observation across FTS5 trigram, Hangul 2-gram, and conditional sqlite-vec."""
        file_id, is_purged = self._resolve_file_id_and_purge_state(obs)
        if is_purged and not force_unpurge:
            return file_id

        merged_tags = list(tags) if tags is not None else list(obs.existing_tags or obs.anchor.finder_tags)
        embed_input = "\n".join(
            p for p in (obs.anchor.basename_nfc, " ".join(merged_tags), obs.ocr_text, obs.vlm_summary) if p
        )
        embedding_vec = (
            None
            if (obs.anchor.is_dataless or obs.contains_pii)
            else self._compute_embedding_or_none(embed_input)
        )

        return self._write_observation_tx(
            obs,
            file_id=file_id,
            tags=merged_tags,
            embedding_vec=embedding_vec,
            force_unpurge=force_unpurge,
        )

    async def aupsert_observation(
        self,
        obs: ArtifactObservation,
        *,
        tags: Sequence[str] | None = None,
        force_unpurge: bool = False,
    ) -> str:
        """Async variant of upsert_observation (computes embeddings without blocking event loop)."""
        file_id, is_purged = self._resolve_file_id_and_purge_state(obs)
        if is_purged and not force_unpurge:
            return file_id

        merged_tags = list(tags) if tags is not None else list(obs.existing_tags or obs.anchor.finder_tags)
        embed_input = "\n".join(
            p for p in (obs.anchor.basename_nfc, " ".join(merged_tags), obs.ocr_text, obs.vlm_summary) if p
        )
        embedding_vec = (
            None
            if (obs.anchor.is_dataless or obs.contains_pii)
            else await self._acompute_embedding_or_none(embed_input)
        )

        return self._write_observation_tx(
            obs,
            file_id=file_id,
            tags=merged_tags,
            embedding_vec=embedding_vec,
            force_unpurge=force_unpurge,
        )

    def _run_search_readonly(
        self,
        query_nfc: str,
        *,
        query_vec: list[float] | None,
        limit: int,
        verify_liveness: bool,
    ) -> list[RecallHit]:
        candidate_k = max(limit * 3, 20)
        trigram_ranked: list[str] = []
        short_ranked: list[str] = []
        vector_ranked: list[str] = []

        with self.db.read_connection() as conn:
            # 1. FTS5 trigram axis (terms >= 3 chars)
            fts_query = _build_fts_trigram_query(query_nfc)
            if fts_query is not None:
                try:
                    t_rows = conn.execute(
                        """
                        SELECT f.file_id
                        FROM chunks_fts c
                        JOIN files f ON f.rowid_seq = c.rowid
                        WHERE chunks_fts MATCH ? AND f.is_purged = 0
                        ORDER BY bm25(chunks_fts) ASC
                        LIMIT ?
                        """,
                        (fts_query, candidate_k),
                    ).fetchall()
                    trigram_ranked = [str(r["file_id"]) for r in t_rows]
                except sqlite3.OperationalError:
                    trigram_ranked = []

            # 2. Hangul 2-gram & 1-2 char short token axis (indexed PK lookup, NEVER LIKE)
            short_tokens = extract_short_query_tokens(query_nfc)
            if short_tokens:
                placeholders = ",".join("?" for _ in short_tokens)
                s_rows = conn.execute(
                    f"""
                    SELECT s.file_id,
                           COUNT(DISTINCT s.token_nfc) AS matched_tokens,
                           SUM(
                               s.term_freq * CASE s.field_kind
                                   WHEN 'title' THEN 3
                                   WHEN 'tag' THEN 2
                                   ELSE 1
                               END
                           ) AS weighted_tf
                    FROM chunks_fts_short s
                    JOIN files f ON f.file_id = s.file_id
                    WHERE s.token_nfc IN ({placeholders}) AND f.is_purged = 0
                    GROUP BY s.file_id
                    ORDER BY matched_tokens DESC, weighted_tf DESC
                    LIMIT ?
                    """,
                    (*short_tokens, candidate_k),
                ).fetchall()
                short_ranked = [str(r["file_id"]) for r in s_rows]

            # 3. Conditional sqlite-vec KNN axis
            if query_vec is not None and self.db.load_sqlite_vec(conn):
                vec_tbl = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chunks_vec'"
                ).fetchone()
                if vec_tbl is not None:
                    try:
                        v_rows = conn.execute(
                            """
                            SELECT v.file_id, v.distance
                            FROM chunks_vec v
                            JOIN files f ON f.file_id = v.file_id
                            WHERE v.embedding MATCH ? AND k = ? AND f.is_purged = 0
                            ORDER BY v.distance ASC
                            """,
                            (_pack_float32(query_vec), candidate_k),
                        ).fetchall()
                        vector_ranked = [str(r["file_id"]) for r in v_rows]
                    except sqlite3.OperationalError:
                        vector_ranked = []

            # 4. Reciprocal Rank Fusion RRF(k=60)
            rrf_scores: dict[str, float] = {}
            sources_map: dict[str, list[Literal["trigram", "hangul_2gram", "vector"]]] = {}

            def _accumulate(
                ranked_ids: list[str],
                source_tag: Literal["trigram", "hangul_2gram", "vector"],
            ) -> None:
                for rank_idx, fid in enumerate(ranked_ids, start=1):
                    rrf_scores[fid] = rrf_scores.get(fid, 0.0) + (1.0 / (_RRF_K + rank_idx))
                    src_list = sources_map.setdefault(fid, [])
                    if source_tag not in src_list:
                        src_list.append(source_tag)

            _accumulate(trigram_ranked, "trigram")
            _accumulate(short_ranked, "hangul_2gram")
            _accumulate(vector_ranked, "vector")

            if not rrf_scores:
                return []

            top_ids = sorted(
                rrf_scores.keys(),
                key=lambda fid: (-rrf_scores[fid], fid),
            )[:limit]

            id_placeholders = ",".join("?" for _ in top_ids)
            meta_rows = conn.execute(
                f"""
                SELECT file_id, current_path, basename_nfc, ocr_text, vlm_summary,
                       finder_tags_json, is_stale, contains_pii
                FROM files
                WHERE file_id IN ({id_placeholders}) AND is_purged = 0
                """,
                tuple(top_ids),
            ).fetchall()

        meta_by_id = {str(r["file_id"]): r for r in meta_rows}
        hits: list[RecallHit] = []
        for fid in top_ids:
            row = meta_by_id.get(fid)
            if row is None:
                continue
            path_str = str(row["current_path"])
            is_stale = int(row["is_stale"]) == 1
            if verify_liveness and not is_stale and self.platform is not None:
                try:
                    self.platform.stat_identity(Path(path_str))
                except (DahriError, OSError, FileNotFoundError):
                    is_stale = True

            tags_parsed = json.loads(str(row["finder_tags_json"] or "[]"))
            tags_list = [str(t) for t in tags_parsed] if isinstance(tags_parsed, list) else []
            is_pii = int(row["contains_pii"]) == 1
            snippet = (
                PII_REDACTED_SNIPPET
                if is_pii
                else _make_snippet(
                    str(row["basename_nfc"]),
                    str(row["ocr_text"]),
                    str(row["vlm_summary"]),
                    query_nfc,
                )
            )
            hits.append(
                RecallHit(
                    file_id=fid,
                    path=path_str,
                    basename_nfc=str(row["basename_nfc"]),
                    snippet=snippet,
                    tags=tags_list,
                    rrf_score=round(rrf_scores[fid], 6),
                    match_sources=sources_map[fid],
                    stale=is_stale,
                )
            )
        return hits

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        verify_liveness: bool = False,
    ) -> list[RecallHit]:
        """Hybrid search fusing FTS5 trigram + Hangul 2-gram + optional bge-m3 vector KNN via RRF(k=60)."""
        query_nfc = normalize_nfc(query).strip()
        if not query_nfc or limit <= 0:
            return []
        query_vec = self._compute_embedding_or_none(query_nfc)
        return self._run_search_readonly(
            query_nfc,
            query_vec=query_vec,
            limit=limit,
            verify_liveness=verify_liveness,
        )

    async def asearch(
        self,
        query: str,
        *,
        limit: int = 10,
        verify_liveness: bool = False,
    ) -> list[RecallHit]:
        """Async variant of hybrid search."""
        query_nfc = normalize_nfc(query).strip()
        if not query_nfc or limit <= 0:
            return []
        query_vec = await self._acompute_embedding_or_none(query_nfc)
        return self._run_search_readonly(
            query_nfc,
            query_vec=query_vec,
            limit=limit,
            verify_liveness=verify_liveness,
        )

    def purge_file(self, file_id: str) -> PurgeReceipt:
        """5-step atomic privacy purge leaving the original disk file 100% untouched (T32)."""
        with self.db.write_transaction() as conn:
            row = conn.execute(
                "SELECT rowid_seq FROM files WHERE file_id = ?",
                (file_id,),
            ).fetchone()
            if row is None:
                raise ValidationDahriError(
                    f"Cannot purge unknown file_id: {file_id}",
                    param="file_id",
                    details={"subcode": SUBCODE_NOT_FOUND},
                )
            row_seq = int(row["rowid_seq"])

            c_fts = conn.execute("DELETE FROM chunks_fts WHERE rowid = ?", (row_seq,))
            deleted_fts = max(0, c_fts.rowcount)

            c_short = conn.execute("DELETE FROM chunks_fts_short WHERE file_id = ?", (file_id,))
            deleted_short = max(0, c_short.rowcount)

            deleted_vec = 0
            if self.db.load_sqlite_vec(conn):
                vec_tbl = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chunks_vec'"
                ).fetchone()
                if vec_tbl is not None:
                    c_vec = conn.execute("DELETE FROM chunks_vec WHERE file_id = ?", (file_id,))
                    deleted_vec = max(0, c_vec.rowcount)

            conn.execute(
                """
                UPDATE files
                SET is_purged = 1,
                    basename_nfc = '[PURGED]',
                    ocr_text = '',
                    vlm_summary = '',
                    finder_tags_json = '[]',
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE file_id = ?
                """,
                (file_id,),
            )

            c_mem = conn.execute(
                "DELETE FROM episodic_memories WHERE scope = 'file' AND scope_key = ?",
                (file_id,),
            )
            deleted_mem = max(0, c_mem.rowcount)

        return PurgeReceipt(
            file_id=file_id,
            deleted_fts=deleted_fts,
            deleted_short_tokens=deleted_short,
            deleted_vectors=deleted_vec,
            deleted_file_memories=deleted_mem,
            original_disk_file_untouched=True,
        )

    def mark_stale_files(
        self,
        existing_paths: Collection[str | Path] | None = None,
    ) -> list[str]:
        """Mark indexed files missing or externally moved (e.g. via Finder) as is_stale=1 (T30)."""
        with self.db.read_connection() as conn:
            rows = conn.execute(
                "SELECT file_id, current_path FROM files WHERE is_purged = 0 AND is_stale = 0"
            ).fetchall()

        existing_set: set[str] | None = None
        if existing_paths is not None:
            existing_set = {normalize_nfc(str(Path(p).expanduser())) for p in existing_paths}

        newly_stale: list[str] = []
        for row in rows:
            fid = str(row["file_id"])
            path_str = str(row["current_path"])
            if existing_set is not None:
                if normalize_nfc(path_str) not in existing_set:
                    newly_stale.append(fid)
            elif self.platform is not None:
                try:
                    self.platform.stat_identity(Path(path_str))
                except (DahriError, OSError, FileNotFoundError):
                    newly_stale.append(fid)
            else:
                if not Path(path_str).exists():
                    newly_stale.append(fid)

        if newly_stale:
            with self.db.write_transaction() as conn:
                conn.executemany(
                    """
                    UPDATE files
                    SET is_stale = 1,
                        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE file_id = ?
                    """,
                    [(fid,) for fid in newly_stale],
                )
        return newly_stale

    def reindex_file(self, file_id: str, obs: ArtifactObservation) -> bool:
        """Refresh a stale or updated file observation in place, clearing is_stale."""
        anchored_obs = obs.model_copy(
            update={"anchor": obs.anchor.model_copy(update={"file_id": file_id})}
        )
        self.upsert_observation(anchored_obs, force_unpurge=False)
        with self.db.read_connection() as conn:
            row = conn.execute(
                "SELECT is_stale, is_purged FROM files WHERE file_id = ?",
                (file_id,),
            ).fetchone()
        return row is not None and int(row["is_stale"]) == 0 and int(row["is_purged"]) == 0


__all__ = ["HybridKnowledgeIndex"]
