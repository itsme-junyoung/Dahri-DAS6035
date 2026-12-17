"""Read-only stdio MCP server (PRAGMA query_only=ON) exposing exactly 6 canonical tools."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.index.hybrid_index import HybridKnowledgeIndex
from dahri_core.ledger.timeline import query_ledger_timeline
from dahri_core.schemas import MoleDryRunPreview, MoleScanReport, SeriesWindow
from dahri_core.steward.agent_paths import agent_data_roots, in_agent_data
from dahri_core.steward.contracts import to_utc_iso
from dahri_core.steward.copy_ko import subject_kind_from_id, subject_label_ko
from dahri_core.steward.service import SERIES_WINDOW_DELTAS, compute_subject_trend, series_points
from dahri_core.steward.store import SqliteStewardStore
from dahri_core.storage.mole_adapter import public_storage_snapshot

CANONICAL_MCP_TOOL_NAMES: tuple[str, ...] = (
    "dahri_search_files",
    "dahri_get_file_evidence",
    "dahri_get_ledger_history",
    "dahri_get_storage_xray",
    "dahri_get_active_rules",
    "dahri_get_storage_trends",
)

_READONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


class ReadOnlyMcpService:
    """Strictly read-only service backing all 6 MCP tools over PRAGMA query_only=ON connections."""

    def __init__(self, db: Database, config: DahriConfig | None = None) -> None:
        self.db = db
        self.config = config
        self._index = HybridKnowledgeIndex(db=db, inference=None, config=config)
        self._steward_store = SqliteStewardStore(db)

    def dahri_search_files(self, query: str, limit: int = 10) -> dict[str, Any]:
        """Search indexed files using hybrid Korean 2-gram + FTS5 trigram recall (read-only)."""
        clamped_limit = max(1, min(int(limit), 50))
        roots = agent_data_roots()
        hits = [h for h in self._index.search(query, limit=clamped_limit, verify_liveness=False)
                if not in_agent_data(h.path, roots)]
        return {
            "query": query,
            "count": len(hits),
            "hits": [h.model_dump(mode="json") for h in hits],
        }

    def dahri_get_file_evidence(self, file_id: str) -> dict[str, Any]:
        """Return read-only anchor, OCR/VLM evidence, tags, and staleness for one file_id."""
        with self.db.read_connection() as conn:
            row = conn.execute(
                """
                SELECT file_id, volume_uuid, inode, sha256_head64k, current_path,
                       basename_nfc, ext, uttype, size_bytes, mtime_ns,
                       is_dataless, contains_pii, ttl_expires_at, perception_tier,
                       ocr_text, vlm_summary, finder_tags_json, is_stale, is_purged,
                       created_at, updated_at
                FROM files
                WHERE file_id = ?
                """,
                (file_id,),
            ).fetchone()
        if row is None or in_agent_data(str(row["current_path"])):
            return {"found": False, "file_id": file_id}
        if int(row["is_purged"]) == 1:
            return {"found": True, "file_id": file_id, "is_purged": True, "basename_nfc": "[PURGED]"}
        tags_raw = json.loads(str(row["finder_tags_json"] or "[]"))
        contains_pii = int(row["contains_pii"]) == 1
        ocr_text = "[REDACTED: PII detected]" if contains_pii else str(row["ocr_text"])
        vlm_summary = "[REDACTED: PII detected]" if contains_pii else str(row["vlm_summary"])
        return {
            "found": True,
            "file_id": str(row["file_id"]),
            "current_path": str(row["current_path"]),
            "basename_nfc": str(row["basename_nfc"]),
            "ext": str(row["ext"]),
            "uttype": str(row["uttype"]),
            "volume_uuid": str(row["volume_uuid"]),
            "inode": int(row["inode"]),
            "size_bytes": int(row["size_bytes"]),
            "mtime_ns": int(row["mtime_ns"]),
            "sha256_head64k": row["sha256_head64k"],
            "is_dataless": int(row["is_dataless"]) == 1,
            "contains_pii": contains_pii,
            "ttl_expires_at": row["ttl_expires_at"],
            "perception_tier": int(row["perception_tier"]),
            "ocr_text": ocr_text,
            "vlm_summary": vlm_summary,
            "finder_tags": [str(t) for t in tags_raw] if isinstance(tags_raw, list) else [],
            "is_stale": int(row["is_stale"]) == 1,
            "is_purged": False,
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def dahri_get_ledger_history(self, limit: int = 20) -> dict[str, Any]:
        """Return unified chronological ledger history across all 4 tables (read-only)."""
        clamped = max(1, min(int(limit), 100))
        timeline = query_ledger_timeline(
            self.db,
            limit=clamped,
            include_sandbox=True,
            completed_only=False,
            redact_agent_paths=True,
        )
        batches: list[dict[str, Any]] = []
        for item in timeline.items:
            if item.source != "action_batches":
                continue
            batches.append(
                {
                    "batch_id": item.batch_id,
                    "plan_id": item.plan_id,
                    "trigger_kind": item.trigger_kind,
                    "autonomy_tier": item.autonomy_tier,
                    "status": item.status,
                    "approved_by": item.approved_by,
                    "created_at": item.created_at,
                    "committed_at": item.completed_at,
                    "rolled_back_at": item.rolled_back_at,
                    "purged_at": item.purged_at,
                    "can_undo": item.can_undo,
                    "bytes_reclaimed": item.bytes_reclaimed,
                    "domain": item.domain,
                    "title_ko": item.title_ko,
                    "entries": [e.model_dump(mode="json") for e in item.entries],
                }
            )
        return {
            "count": len(timeline.items),
            "has_more": timeline.has_more,
            "batches": batches,
            "timeline": [item.model_dump(mode="json") for item in timeline.items],
        }

    def dahri_get_storage_xray(self) -> dict[str, Any]:
        """Return latest cached storage_xray_snapshots row with ZERO subprocess spawn."""
        with self.db.read_connection() as conn:
            row = conn.execute(
                """
                SELECT snapshot_id, mole_version, scan_status, report_json, dry_run_json, created_at
                FROM storage_xray_snapshots
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """
            ).fetchone()
        if row is None:
            return {"available": False, "snapshot": None}
        report = MoleScanReport.model_validate_json(str(row["report_json"]))
        dry_raw = row["dry_run_json"]
        dry_run = MoleDryRunPreview.model_validate_json(str(dry_raw)) if dry_raw else None
        report, dry_run = public_storage_snapshot(report, dry_run)
        return {
            "available": True,
            "snapshot_id": str(row["snapshot_id"]),
            "created_at": str(row["created_at"]),
            "report": report.model_dump(mode="json"),
            "dry_run": dry_run.model_dump(mode="json") if dry_run is not None else None,
        }

    def dahri_get_active_rules(self) -> dict[str, Any]:
        """Return ACTIVE graduated_rules rows (read-only)."""
        with self.db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT rule_id, status, support_count, rule_json,
                       regression_checked, regression_fp_count, approved_at, created_at
                FROM graduated_rules
                WHERE status = 'ACTIVE'
                ORDER BY approved_at DESC, created_at DESC
                """
            ).fetchall()
        rules: list[dict[str, Any]] = []
        for r in rows:
            rules.append(
                {
                    "rule_id": str(r["rule_id"]),
                    "status": str(r["status"]),
                    "support_count": int(r["support_count"]),
                    "rule_spec": json.loads(str(r["rule_json"])),
                    "regression_checked": int(r["regression_checked"]) == 1,
                    "regression_fp_count": int(r["regression_fp_count"]),
                    "approved_at": r["approved_at"],
                    "created_at": str(r["created_at"]),
                }
            )
        return {"count": len(rules), "rules": rules}

    def dahri_get_storage_trends(
        self,
        window: str = "7d",
        subject_id: str | None = None,
        include_series: bool = False,
        include_insights: bool = True,
        include_synthetic: bool = False,
        max_points_per_subject: int = 24,
    ) -> dict[str, Any]:
        """Return Proactive Steward storage trends + active insights (read-only, no raw local paths)."""
        if window not in SERIES_WINDOW_DELTAS:
            raise ValueError(f"window must be one of {sorted(SERIES_WINDOW_DELTAS)}: {window!r}")
        win: SeriesWindow = window  # type: ignore[assignment]
        max_points = max(1, min(int(max_points_per_subject), 48))
        store = self._steward_store
        now_utc = datetime.now(UTC)
        latest = store.latest_samples(include_synthetic=include_synthetic)
        subject_ids = sorted(latest) if subject_id is None else [s for s in sorted(latest) if s == subject_id]

        subjects: list[dict[str, Any]] = []
        for sid in subject_ids:
            synthetic = latest[sid].method == "synthetic"
            trend = compute_subject_trend(store, sid, now_utc, synthetic=synthetic)
            entry: dict[str, Any] = {
                "subject_id": sid,
                "label_ko": subject_label_ko(sid),
                "kind": subject_kind_from_id(sid),
                "latest_bytes": trend.latest.bytes if trend.latest else None,
                "latest_status": trend.latest.status if trend.latest else None,
                "delta_24h_bytes": trend.delta_24h_bytes,
                "delta_24h_pct": trend.delta_24h_pct,
                "delta_7d_bytes": trend.delta_7d_bytes,
                "is_synthetic": synthetic,
            }
            if include_series:
                pts = series_points(
                    store,
                    sid,
                    now_utc - SERIES_WINDOW_DELTAS[win],
                    synthetic=synthetic,
                    max_points=max_points,
                )
                if len(pts) > max_points:
                    pts = pts[-max_points:]
                entry["series"] = [
                    {"measured_at": p.measured_at, "bytes": p.bytes, "status": p.status} for p in pts
                ]
            subjects.append(entry)

        result: dict[str, Any] = {
            "window": win,
            "measured_at": to_utc_iso(now_utc),
            "synthetic_data_present": store.has_synthetic_data(),
            "subjects": subjects,
        }
        if include_insights:
            items = store.list_insights(
                bucket="active", limit=50, include_synthetic=include_synthetic, subject_id=subject_id
            )
            result["insights"] = [
                {
                    "id": i.id,
                    "kind": i.kind,
                    "subject_id": i.subject_id,
                    "severity": i.severity,
                    "status": i.status,
                    "title_ko": i.title_ko,
                    "delta_bytes": i.delta_bytes,
                    "created_at": i.created_at,
                }
                for i in items
            ]
        return result


def create_mcp_server(db: Database, config: DahriConfig | None = None) -> MCPServer:
    """Create a read-only stdio MCPServer exposing exactly 6 canonical Dahri tools."""
    service = ReadOnlyMcpService(db=db, config=config)
    server = MCPServer(
        name="dahri",
        instructions=(
            "Read-only Dahri local knowledge index, ledger, storage X-Ray, rule inspector, "
            "and Proactive Steward storage trends."
        ),
    )

    @server.tool(
        name="dahri_search_files",
        description="Search Dahri's local hybrid Korean/English index (read-only).",
        annotations=_READONLY_ANNOTATIONS,
    )
    def dahri_search_files(query: str, limit: int = 10) -> dict[str, Any]:
        return service.dahri_search_files(query=query, limit=limit)

    @server.tool(
        name="dahri_get_file_evidence",
        description="Inspect indexed metadata, OCR text, VLM summary, and tags for a file_id (read-only).",
        annotations=_READONLY_ANNOTATIONS,
    )
    def dahri_get_file_evidence(file_id: str) -> dict[str, Any]:
        return service.dahri_get_file_evidence(file_id=file_id)

    @server.tool(
        name="dahri_get_ledger_history",
        description="Inspect recent Dahri action batches and write-ahead undo ledger entries (read-only).",
        annotations=_READONLY_ANNOTATIONS,
    )
    def dahri_get_ledger_history(limit: int = 20) -> dict[str, Any]:
        return service.dahri_get_ledger_history(limit=limit)

    @server.tool(
        name="dahri_get_storage_xray",
        description="Read the latest cached W3 Storage X-Ray snapshot without spawning subprocesses (read-only).",
        annotations=_READONLY_ANNOTATIONS,
    )
    def dahri_get_storage_xray() -> dict[str, Any]:
        return service.dahri_get_storage_xray()

    @server.tool(
        name="dahri_get_active_rules",
        description="List currently ACTIVE graduated Tier-0 organization rules (read-only).",
        annotations=_READONLY_ANNOTATIONS,
    )
    def dahri_get_active_rules() -> dict[str, Any]:
        return service.dahri_get_active_rules()

    @server.tool(
        name="dahri_get_storage_trends",
        description=(
            "Read Proactive Steward storage size trends (24h/7d deltas, optional series) and active "
            "insights per watch subject. Real data only unless include_synthetic=True; never returns "
            "raw local filesystem paths (read-only)."
        ),
        annotations=_READONLY_ANNOTATIONS,
    )
    def dahri_get_storage_trends(
        window: str = "7d",
        subject_id: str | None = None,
        include_series: bool = False,
        include_insights: bool = True,
        include_synthetic: bool = False,
        max_points_per_subject: int = 24,
    ) -> dict[str, Any]:
        return service.dahri_get_storage_trends(
            window=window,
            subject_id=subject_id,
            include_series=include_series,
            include_insights=include_insights,
            include_synthetic=include_synthetic,
            max_points_per_subject=max_points_per_subject,
        )

    return server


__all__ = [
    "CANONICAL_MCP_TOOL_NAMES",
    "ReadOnlyMcpService",
    "create_mcp_server",
]
