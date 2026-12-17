"""Integration tests for WAL concurrency (100 writes + 50 MCP reads -> 0 SQLITE_BUSY), 6 MCP tools, & staleness (T30)."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.index.hybrid_index import HybridKnowledgeIndex
from dahri_core.mcp.server import (
    CANONICAL_MCP_TOOL_NAMES,
    ReadOnlyMcpService,
    create_mcp_server,
)
from dahri_core.schemas import (
    ArtifactObservation,
    ChildSizeEntry,
    FileAnchorStat,
    MoleScanReport,
    SampleDetailPayload,
)
from dahri_core.steward.contracts import RawSample, to_utc_iso
from dahri_core.steward.store import SqliteStewardStore


def _obs(fid: str, path: Path, inode: int, text: str) -> ArtifactObservation:
    raw = f"{fid}:{text}".encode()
    return ArtifactObservation(
        anchor=FileAnchorStat(
            file_id=fid,
            volume_uuid="VOL-CONC-1",
            inode=inode,
            sha256_head64k=hashlib.sha256(raw).hexdigest(),
            hard_link_count=1,
            path=str(path),
            basename_nfc=path.name,
            size_bytes=len(raw),
            mtime_ns=1_700_000_000_000 + inode,
        ),
        ext=".png",
        uttype="public.png",
        perception_tier=1,
        ocr_text=text,
        existing_tags=["DAS6035"],
        observed_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_mcp_server_exposes_exactly_six_readonly_tools(tmp_path: Path) -> None:
    db = Database(tmp_path / "mcp.sqlite3")
    db.apply_migrations()
    server = create_mcp_server(db=db)

    tools = await server.list_tools()
    tool_names = [t.name for t in tools]
    assert len(tool_names) == 6
    assert tuple(tool_names) == CANONICAL_MCP_TOOL_NAMES
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


def test_t30_wal_concurrency_100_writes_and_50_mcp_reads_zero_sqlite_busy(tmp_path: Path) -> None:
    cfg = DahriConfig(data_dir=tmp_path / "dahri_data")
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()

    # Seed one cached storage snapshot, one ACTIVE rule and steward samples so all 6 MCP tools return real data
    report = MoleScanReport(
        mole_version="1.75.0",
        diagnostic_roots=[],
        scan_status="complete",
        isolated_temp_home_used=True,
        trash_whitelist_enforced=True,
        literal_free_bytes=100 * 1024**3,
        important_usage_available_bytes=110 * 1024**3,
        local_snapshot_names=[],
        measured_at=datetime.now(UTC),
        reclaimable_estimate_bytes=0,
        candidates=[],
    )
    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO storage_xray_snapshots (snapshot_id, mole_version, scan_status, report_json, dry_run_json)
            VALUES ('snap-1', '1.75.0', 'complete', ?, NULL)
            """,
            (report.model_dump_json(),),
        )
        conn.execute(
            """
            INSERT INTO graduated_rules (rule_id, status, support_count, rule_json, regression_checked, regression_fp_count)
            VALUES ('rule-1', 'ACTIVE', 3, ?, 1, 0)
            """,
            (json.dumps({"rule_id": "rule-1", "action_op": "write_tags", "action_tags": ["DAS6035"]}),),
        )

    now = datetime.now(UTC)
    SqliteStewardStore(db).record_samples(
        [
            RawSample(
                id=f"smp-real-{h}",
                subject_id="path:npm_cache",
                measured_at=to_utc_iso(now - timedelta(hours=h)),
                bytes=(4 if h == 0 else 2) * 1024**3,
                status="complete",
                method="path_walk",
                detail=SampleDetailPayload(
                    top_children=[
                        ChildSizeEntry(name="_cacache", path=str(tmp_path / "secret_npm"), bytes=1)
                    ]
                ),
            )
            for h in (0, 12, 25, 30)
        ]
        + [
            RawSample(
                id="smp-syn-1",
                subject_id="app:docker",
                measured_at=to_utc_iso(now - timedelta(hours=1)),
                bytes=10 * 1024**3,
                status="complete",
                method="synthetic",
            )
        ]
    )

    idx = HybridKnowledgeIndex(db=db, inference=None, config=cfg)
    mcp_svc = ReadOnlyMcpService(db=db, config=cfg)

    # Pre-seed 1 doc so initial reads always have hits
    idx.upsert_observation(_obs("f-seed", tmp_path / "seed_연세.png", 1, "연세 과제 초기 문서"))

    errors: list[Exception] = []

    def _writer_worker(i: int) -> str:
        return idx.upsert_observation(
            _obs(
                f"f-w-{i:03d}",
                tmp_path / f"note_연세_{i:03d}.png",
                1000 + i,
                f"연세 DAS6035 과제 노트 {i}",
            )
        )

    def _reader_worker(i: int) -> dict[str, object]:
        tool_slot = i % 6
        if tool_slot == 0:
            return mcp_svc.dahri_search_files("연세", limit=5)
        if tool_slot == 1:
            return mcp_svc.dahri_get_file_evidence("f-seed")
        if tool_slot == 2:
            return mcp_svc.dahri_get_ledger_history(limit=10)
        if tool_slot == 3:
            return mcp_svc.dahri_get_storage_xray()
        if tool_slot == 4:
            return mcp_svc.dahri_get_storage_trends(window="7d", include_series=True)
        return mcp_svc.dahri_get_active_rules()

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        write_futs = [pool.submit(_writer_worker, i) for i in range(100)]
        read_futs = [pool.submit(_reader_worker, i) for i in range(50)]

        for fut in write_futs:
            try:
                fut.result()
            except Exception as exc:
                errors.append(exc)
        read_results = []
        for fut in read_futs:
            try:
                read_results.append(fut.result())
            except Exception as exc:
                errors.append(exc)

    assert errors == [], f"Unexpected concurrency/SQLITE_BUSY errors: {errors}"
    assert len(read_results) == 50

    with db.read_connection() as conn:
        total_files = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
    assert total_files == 101

    # Verify all 6 MCP read-only tools return expected shapes
    assert mcp_svc.dahri_search_files("연세", limit=5)["count"] == 5
    assert mcp_svc.dahri_get_file_evidence("f-seed")["found"] is True
    assert mcp_svc.dahri_get_ledger_history(limit=5)["count"] == 0
    assert mcp_svc.dahri_get_storage_xray()["available"] is True
    assert mcp_svc.dahri_get_active_rules()["count"] == 1
    trends = mcp_svc.dahri_get_storage_trends(window="7d", include_series=True)
    assert trends["window"] == "7d"
    assert trends["synthetic_data_present"] is True
    # include_synthetic=False (default): only the real subject, never the synthetic demo series
    assert [s["subject_id"] for s in trends["subjects"]] == ["path:npm_cache"]
    real = trends["subjects"][0]
    assert real["delta_24h_bytes"] == 2 * 1024**3
    assert real["is_synthetic"] is False
    assert len(real["series"]) >= 2
    assert "path" not in real and str(tmp_path) not in json.dumps(trends, ensure_ascii=False)
    with_syn = mcp_svc.dahri_get_storage_trends(window="24h", include_synthetic=True)
    assert {s["subject_id"] for s in with_syn["subjects"]} == {"path:npm_cache", "app:docker"}


def test_t30_external_finder_move_marks_stale_and_reindex_clears(tmp_path: Path) -> None:
    db = Database(tmp_path / "stale.sqlite3")
    db.apply_migrations()
    idx = HybridKnowledgeIndex(db=db, inference=None)

    orig = tmp_path / "과제_슬라이드.png"
    orig.write_bytes(b"slide-img")
    idx.upsert_observation(_obs("f-slide", orig, 701, "과제 발표 슬라이드"))

    # Simulate user moving the file externally in Finder
    moved = tmp_path / "finder_moved_슬라이드.png"
    orig.rename(moved)

    marked = idx.mark_stale_files()
    assert marked == ["f-slide"]

    hits = idx.search("과제", limit=5)
    assert len(hits) == 1
    assert hits[0].file_id == "f-slide"
    assert hits[0].stale is True

    # Re-index at new path clears stale flag
    ok = idx.reindex_file("f-slide", _obs("f-slide", moved, 701, "과제 발표 슬라이드"))
    assert ok is True
    refreshed = idx.search("과제", limit=5)
    assert len(refreshed) == 1 and refreshed[0].stale is False
