"""Auto-discovered CLI commands: `dahri search`, `dahri purge`, and `dahri mcp serve`."""

from __future__ import annotations

import json
from typing import Annotated

import typer

from dahri_core.adapters.local_qwen_inference import LocalQwenInferenceAdapter
from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.config import load_config
from dahri_core.db.connection import Database
from dahri_core.errors import InternalDahriError
from dahri_core.index.hybrid_index import HybridKnowledgeIndex
from dahri_core.mcp.server import create_mcp_server


def _execute_search(
    *,
    query: str,
    limit: int,
    json_output: bool,
    lexical_only: bool,
) -> None:
    cfg = load_config()
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    try:
        platform = None if lexical_only else MacOSPlatformAdapter(config=cfg)
    except InternalDahriError:
        platform = None  # Keep lexical search available without the macOS helper.
    try:
        inference = LocalQwenInferenceAdapter(
            config=cfg, probe_host=platform.probe_host_governor
        ) if platform else None
        index = HybridKnowledgeIndex(db=db, inference=inference, config=cfg)
        hits = index.search(query, limit=limit)
    finally:
        if platform:
            platform.close()

    if json_output:
        typer.echo(
            json.dumps(
                [h.model_dump(mode="json") for h in hits],
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    if not hits:
        typer.echo(f"No matches found for: {query}")
        return
    for rank, hit in enumerate(hits, 1):
        stale_tag = " [STALE]" if hit.stale else ""
        sources = ",".join(hit.match_sources)
        typer.echo(
            f"{rank}. {hit.basename_nfc}{stale_tag} (rrf={hit.rrf_score:.4f}, via={sources})"
        )
        typer.echo(f"   path: {hit.path}")
        if hit.snippet:
            typer.echo(f"   snippet: {hit.snippet}")


def register(app: typer.Typer) -> None:
    """Register `dahri search`, `dahri recall`, `dahri purge`, and `dahri mcp serve` on the root Typer app."""

    @app.command("search")
    def cmd_search(
        query: Annotated[str, typer.Argument(help="Korean or English recall query.")],
        limit: Annotated[int, typer.Option("--limit", "-n", help="Max recall hits to return.")] = 10,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output RecallHit list as JSON."),
        ] = False,
        lexical_only: Annotated[
            bool,
            typer.Option("--lexical-only", help="Skip vector embedding query and run lexical RRF only."),
        ] = False,
    ) -> None:
        """Search indexed screenshots and documents via FTS5 trigram + Hangul 2-gram + optional bge-m3."""
        _execute_search(
            query=query,
            limit=limit,
            json_output=json_output,
            lexical_only=lexical_only,
        )

    @app.command("recall")
    def cmd_recall(
        query: Annotated[str, typer.Argument(help="Korean or English recall query.")],
        limit: Annotated[int, typer.Option("--limit", "-n", help="Max recall hits to return.")] = 10,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output RecallHit list as JSON."),
        ] = False,
        lexical_only: Annotated[
            bool,
            typer.Option("--lexical-only", help="Skip vector embedding query and run lexical RRF only."),
        ] = False,
    ) -> None:
        """Alias for `dahri search`: hybrid Korean/English recall via FTS5 + Hangul 2-gram + bge-m3."""
        _execute_search(
            query=query,
            limit=limit,
            json_output=json_output,
            lexical_only=lexical_only,
        )

    @app.command("purge")
    def cmd_purge(
        file_id: Annotated[str, typer.Argument(help="Canonical file_id to purge from local index.")],
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output PurgeReceipt as JSON."),
        ] = False,
    ) -> None:
        """5-step atomic privacy purge from index and file-scoped memory (disk file untouched)."""
        cfg = load_config()
        cfg.ensure_data_dirs()
        db = Database(cfg.db_path)
        db.apply_migrations()
        index = HybridKnowledgeIndex(db=db, inference=None, config=cfg)
        receipt = index.purge_file(file_id)

        if json_output:
            typer.echo(receipt.model_dump_json(indent=2))
            return
        typer.echo(
            f"Purged {receipt.file_id}: fts={receipt.deleted_fts}, "
            f"short_tokens={receipt.deleted_short_tokens}, vectors={receipt.deleted_vectors}, "
            f"file_memories={receipt.deleted_file_memories}, "
            f"disk_untouched={receipt.original_disk_file_untouched}"
        )

    mcp_app = typer.Typer(name="mcp", help="Read-only stdio MCP server commands.")

    @mcp_app.command("serve")
    def cmd_mcp_serve() -> None:
        """Start read-only stdio MCP server (PRAGMA query_only=ON, 5 canonical tools)."""
        cfg = load_config()
        cfg.ensure_data_dirs()
        db = Database(cfg.db_path)
        db.apply_migrations()
        server = create_mcp_server(db=db, config=cfg)
        server.run(transport="stdio")

    app.add_typer(mcp_app, name="mcp")


__all__ = ["register"]
