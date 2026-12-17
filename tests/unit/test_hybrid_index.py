"""Unit tests for M2 HybridKnowledgeIndex (T01, T02, T06, T32, <100ms p95, optional live bge-m3)."""

from __future__ import annotations

import hashlib
import statistics
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from dahri_core.adapters.local_qwen_inference import LocalQwenInferenceAdapter
from dahri_core.config import DahriConfig, probe_ollama_models
from dahri_core.db.connection import Database
from dahri_core.index.hybrid_index import HybridKnowledgeIndex
from dahri_core.index.korean_tokens import extract_hangul_2grams, normalize_nfc
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.schemas import ArtifactObservation, FileAnchorStat


def _make_obs(
    file_id: str,
    path: Path,
    *,
    inode: int,
    ocr_text: str = "",
    vlm_summary: str = "",
    tags: list[str] | None = None,
    basename_override: str | None = None,
) -> ArtifactObservation:
    raw = f"{file_id}:{path}:{ocr_text}".encode()
    return ArtifactObservation(
        anchor=FileAnchorStat(
            file_id=file_id,
            volume_uuid="VOL-TEST-01",
            inode=inode,
            sha256_head64k=hashlib.sha256(raw).hexdigest(),
            hard_link_count=1,
            path=str(path),
            basename_nfc=basename_override if basename_override is not None else path.name,
            size_bytes=len(raw),
            mtime_ns=1_700_000_000_000 + inode,
            finder_tags=list(tags) if tags else [],
        ),
        ext=path.suffix or ".png",
        uttype="public.png",
        perception_tier=1,
        ocr_text=ocr_text,
        vlm_summary=vlm_summary,
        existing_tags=list(tags) if tags else [],
        observed_at=datetime.now(UTC),
    )


def test_t01_hangul_2gram_extractor_and_short_query_recall_under_100ms_p95(tmp_path: Path) -> None:
    assert extract_hangul_2grams("영수증") == ["영수", "수증"]
    assert extract_hangul_2grams("세미나자료") == ["세미", "미나", "나자", "자료"]
    assert extract_hangul_2grams("연세 과제 AI") == ["연세", "과제", "ai"]

    db = Database(tmp_path / "dahri.sqlite3")
    db.apply_migrations()
    inf = FakeInferenceAdapter(profile_id="workstation-qwen38-q4")
    idx = HybridKnowledgeIndex(db=db, inference=inf)

    # Seed 50 documents including 3 canonical Korean recall targets
    idx.upsert_observation(
        _make_obs(
            "f-yonsei",
            tmp_path / "연세대학교_기말안내.png",
            inode=101,
            ocr_text="연세대학교 DAS6035 기말 발표 안내",
            tags=["연세", "DAS6035"],
        )
    )
    idx.upsert_observation(
        _make_obs(
            "f-homework",
            tmp_path / "과제_제출본.pdf",
            inode=102,
            ocr_text="3주차 과제 피드백 및 제출 체크리스트",
            tags=["과제"],
        )
    )
    idx.upsert_observation(
        _make_obs(
            "f-receipt",
            tmp_path / "세미나_영수증.png",
            inode=103,
            ocr_text="연구실 세미나 다과 영수증 합계 45000원",
            tags=["영수증"],
        )
    )
    for i in range(47):
        idx.upsert_observation(
            _make_obs(
                f"f-bg-{i}",
                tmp_path / f"screenshot_{i}.png",
                inode=200 + i,
                ocr_text=f"PyTorch CUDA out of memory traceback batch {i}",
                tags=["DevError"],
            )
        )

    # Verify 1-2 char Korean recall (impossible for FTS5 trigram alone!)
    hits_yonsei = idx.search("연세", limit=5)
    assert hits_yonsei and hits_yonsei[0].file_id == "f-yonsei"
    assert "hangul_2gram" in hits_yonsei[0].match_sources

    hits_hw = idx.search("과제", limit=5)
    assert hits_hw and hits_hw[0].file_id == "f-homework"
    assert "hangul_2gram" in hits_hw[0].match_sources

    hits_receipt = idx.search("영수", limit=5)
    assert hits_receipt and hits_receipt[0].file_id == "f-receipt"
    assert "hangul_2gram" in hits_receipt[0].match_sources

    # Verify trigram + vector fusion for >=3 char English/code query
    hits_cuda = idx.search("CUDA traceback", limit=5)
    assert hits_cuda and "trigram" in hits_cuda[0].match_sources

    # Measure p95 latency across 30 queries (<100ms requirement)
    latencies_ms: list[float] = []
    for q in ("연세", "과제", "영수", "CUDA", "세미나", "DAS6035") * 5:
        t0 = time.perf_counter()
        idx.search(q, limit=10)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
    p95 = statistics.quantiles(latencies_ms, n=20)[18]
    assert p95 < 100.0, f"p95 search latency {p95:.2f}ms exceeded 100ms"


def test_t02_macos_nfd_filename_normalized_to_nfc_for_recall(tmp_path: Path) -> None:
    db = Database(tmp_path / "dahri.sqlite3")
    db.apply_migrations()
    idx = HybridKnowledgeIndex(db=db, inference=None)

    nfd_name = unicodedata.normalize("NFD", "연세_과제_초안.png")
    nfc_name = normalize_nfc(nfd_name)
    assert nfd_name != nfc_name

    idx.upsert_observation(
        _make_obs(
            "f-nfd",
            tmp_path / nfd_name,
            inode=301,
            ocr_text="NFD 파일명 정규화 테스트",
            basename_override=nfd_name,
        )
    )

    # Query with both NFC and NFD forms
    for q in (unicodedata.normalize("NFC", "과제"), unicodedata.normalize("NFD", "연세")):
        hits = idx.search(q, limit=5)
        assert len(hits) == 1
        assert hits[0].file_id == "f-nfd"
        assert hits[0].basename_nfc == nfc_name


def test_t06_lexical_only_fallback_on_edge_profile_and_missing_sqlite_vec(tmp_path: Path) -> None:
    def _broken_vec_loader(_conn: object) -> None:
        raise RuntimeError("sqlite-vec extension missing")

    # 1. Missing sqlite-vec extension
    db_no_vec = Database(tmp_path / "novec.sqlite3", vec_loader=_broken_vec_loader)
    db_no_vec.apply_migrations()
    idx_no_vec = HybridKnowledgeIndex(db=db_no_vec, inference=FakeInferenceAdapter())
    idx_no_vec.upsert_observation(
        _make_obs("f-lex-1", tmp_path / "세금계산서.pdf", inode=401, ocr_text="세금 신고 자료")
    )
    hits = idx_no_vec.search("세금", limit=5)
    assert len(hits) == 1 and hits[0].file_id == "f-lex-1"
    assert "vector" not in hits[0].match_sources

    # 2. edge-qwen-2b-q4 profile (embed_model=None -> lexical_only, 0 embed calls!)
    db_edge = Database(tmp_path / "edge.sqlite3")
    db_edge.apply_migrations()
    edge_inf = FakeInferenceAdapter(profile_id="edge-qwen-2b-q4")
    assert edge_inf.active_profile.embed_model is None
    idx_edge = HybridKnowledgeIndex(db=db_edge, inference=edge_inf)
    idx_edge.upsert_observation(
        _make_obs("f-edge-1", tmp_path / "영수증.png", inode=402, ocr_text="커피 영수증")
    )
    edge_hits = idx_edge.search("영수", limit=5)
    assert len(edge_hits) == 1 and edge_hits[0].file_id == "f-edge-1"
    assert "embed" not in edge_inf.calls


def test_t32_rowid_seq_preservation_and_five_step_atomic_purge(tmp_path: Path) -> None:
    db = Database(tmp_path / "purge.sqlite3")
    db.apply_migrations()
    idx = HybridKnowledgeIndex(db=db, inference=FakeInferenceAdapter())

    disk_file = tmp_path / "private_receipt.png"
    disk_file.write_bytes(b"real-disk-bytes")
    obs = _make_obs(
        "f-priv",
        disk_file,
        inode=501,
        ocr_text="민감 영수증 승인번호 998877",
        tags=["영수증"],
    )
    idx.upsert_observation(obs)

    # Verify ON CONFLICT(file_id) DO UPDATE preserves rowid_seq
    with db.read_connection() as conn:
        rowid_before = int(
            conn.execute("SELECT rowid_seq FROM files WHERE file_id = 'f-priv'").fetchone()[0]
        )
    idx.upsert_observation(obs.model_copy(update={"vlm_summary": "updated summary"}))
    with db.read_connection() as conn:
        rowid_after = int(
            conn.execute("SELECT rowid_seq FROM files WHERE file_id = 'f-priv'").fetchone()[0]
        )
    assert rowid_before == rowid_after

    # Seed file-scoped & folder-scoped episodic memories to verify ONLY file-scoped is purged
    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO episodic_memories (memory_id, scope, scope_key, pattern_json, correction_json, evidence_note)
            VALUES ('m-file', 'file', 'f-priv', '{}', '{}', 'file note'),
                   ('m-folder', 'folder_project', 'inbox', '{}', '{}', 'folder note')
            """
        )

    # Execute 5-step atomic purge
    receipt = idx.purge_file("f-priv")
    assert receipt.file_id == "f-priv"
    assert receipt.deleted_fts == 1
    assert receipt.deleted_short_tokens > 0
    assert receipt.deleted_vectors == 1
    assert receipt.deleted_file_memories == 1
    assert receipt.original_disk_file_untouched is True
    assert disk_file.read_bytes() == b"real-disk-bytes"

    # Purged file must NOT appear in search
    assert idx.search("영수", limit=10) == []
    assert idx.search("승인번호", limit=10) == []

    # Re-observation with force_unpurge=False MUST be skipped (no privacy resurrection!)
    idx.upsert_observation(obs, force_unpurge=False)
    assert idx.search("영수", limit=10) == []

    # Explicit force_unpurge=True restores indexing when user explicitly requests it
    idx.upsert_observation(obs, force_unpurge=True)
    restored = idx.search("영수", limit=10)
    assert len(restored) == 1 and restored[0].file_id == "f-priv"


def test_live_bge_m3_vector_smoke_if_ollama_ready(tmp_path: Path) -> None:
    """Opportunistic live bge-m3 vector KNN test when local Ollama :11434 serves bge-m3."""
    ollama_models = probe_ollama_models(timeout_sec=0.5)
    if not any(m.startswith("bge-m3") for m in ollama_models):
        return

    cfg = DahriConfig(data_dir=tmp_path / "dahri_data")
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    adapter = LocalQwenInferenceAdapter(config=cfg)
    idx = HybridKnowledgeIndex(db=db, inference=adapter, config=cfg)

    idx.upsert_observation(
        _make_obs(
            "f-live-vec-1",
            tmp_path / "gpu_memory_crash.png",
            inode=601,
            ocr_text="RuntimeError: CUDA out of memory when training PyTorch transformer",
        )
    )
    idx.upsert_observation(
        _make_obs(
            "f-live-vec-2",
            tmp_path / "coffee_bill.png",
            inode=602,
            ocr_text="스타벅스 아메리카노 영수증 4500원 결제 완료",
        )
    )

    hits = idx.search("딥러닝 GPU 메모리 부족 오류", limit=2)
    assert len(hits) >= 1
    assert hits[0].file_id == "f-live-vec-1"
    assert "vector" in hits[0].match_sources


def test_mcp_get_file_evidence_masks_pii_ocr_and_vlm_summary(tmp_path: Path) -> None:
    from dahri_core.mcp.server import ReadOnlyMcpService

    db = Database(tmp_path / "mcp_pii.sqlite3")
    db.apply_migrations()
    idx = HybridKnowledgeIndex(db=db, inference=None)

    pii_obs = _make_obs(
        "f-pii-card",
        tmp_path / "card_receipt.png",
        inode=701,
        ocr_text="주민번호 990101-1234567 카드번호 4111-1111-1111-1111",
        vlm_summary="신용카드 번호가 포함된 결제 화면",
        tags=["영수증"],
    ).model_copy(update={"contains_pii": True, "pii_reasons": ["KR_RRN", "CARD_NUMBER"]})

    clean_obs = _make_obs(
        "f-clean-note",
        tmp_path / "lecture_slide.png",
        inode=702,
        ocr_text="DAS6035 Agentic Context Engineering",
        vlm_summary="강의 슬라이드 요약",
        tags=["DAS6035"],
    )

    idx.upsert_observation(pii_obs)
    idx.upsert_observation(clean_obs)

    mcp_svc = ReadOnlyMcpService(db=db)
    pii_ev = mcp_svc.dahri_get_file_evidence("f-pii-card")
    assert pii_ev["found"] is True
    assert pii_ev["contains_pii"] is True
    assert pii_ev["ocr_text"] == "[REDACTED: PII detected]"
    assert pii_ev["vlm_summary"] == "[REDACTED: PII detected]"
    assert "990101-1234567" not in str(pii_ev)

    clean_ev = mcp_svc.dahri_get_file_evidence("f-clean-note")
    assert clean_ev["found"] is True
    assert clean_ev["contains_pii"] is False
    assert clean_ev["ocr_text"] == "DAS6035 Agentic Context Engineering"
    assert clean_ev["vlm_summary"] == "강의 슬라이드 요약"

