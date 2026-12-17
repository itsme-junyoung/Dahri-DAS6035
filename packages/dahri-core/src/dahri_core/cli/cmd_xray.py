"""Auto-discovered `dahri xray` CLI command for W3 Storage X-Ray diagnostics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.config import load_config
from dahri_core.db.connection import Database
from dahri_core.storage.mole_adapter import MoleDiagnosticAdapter


def _fmt_gib(val: int | None) -> str:
    if val is None:
        return "n/a"
    return f"{val / (1024**3):.2f} GiB"


def register(app: typer.Typer) -> None:
    """Register `dahri xray` on the root Typer app."""

    @app.command("xray")
    def cmd_xray(
        refresh: Annotated[
            bool,
            typer.Option("--refresh", help="Run fresh native APFS + cache scan instead of serving cached snapshot."),
        ] = False,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output Storage X-Ray report and dry-run preview as JSON."),
        ] = False,
        roots: Annotated[
            list[Path] | None,
            typer.Option("--root", help="Override diagnostic root(s) for this read-only X-Ray scan."),
        ] = None,
        no_dry_run: Annotated[
            bool,
            typer.Option("--no-dry-run", help="Skip advisory cleanup preview."),
        ] = False,
    ) -> None:
        """Inspect W3 read-only Storage X-Ray (native APFS + cache snapshot)."""
        cfg = load_config()
        cfg.ensure_data_dirs()
        db = Database(cfg.db_path)
        db.apply_migrations()

        with MacOSPlatformAdapter(config=cfg) as platform:
            adapter = MoleDiagnosticAdapter(platform=platform, db=db, config=cfg)

            cached = None if refresh else adapter.get_latest_snapshot()
            if cached is not None and not roots:
                report, dry_run = cached
                source = "cached"
            else:
                report, dry_run = adapter.run_storage_xray(
                    diagnostic_roots=roots if roots else None,
                    include_dry_run=not no_dry_run,
                )
                source = "fresh"

        if json_output:
            payload = {
                "source": source,
                "report": report.model_dump(mode="json"),
                "dry_run": dry_run.model_dump(mode="json") if dry_run is not None else None,
            }
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            return

        typer.echo(
            f"Dahri Storage X-Ray [{report.scan_status.upper()}] "
            f"(source={source}, engine=native)"
        )
        typer.echo(
            f"  APFS Available: {_fmt_gib(report.important_usage_available_bytes)} | "
            f"Free: {_fmt_gib(report.literal_free_bytes)} | "
            f"Snapshots: {len(report.local_snapshot_names) if report.local_snapshot_names is not None else 'n/a'}"
        )
        typer.echo(
            f"  Reclaimable Estimate: {_fmt_gib(report.reclaimable_estimate_bytes)} "
            f"(candidates={len(report.candidates)}, quarantine_staged={_fmt_gib(report.quarantine_staged_bytes)})"
        )
        for c in report.candidates:
            tag = f"EXCLUDED ({c.exclusion_reason})" if c.excluded else c.category
            typer.echo(f"    - {c.path} [{tag}] private={_fmt_gib(c.private_footprint_bytes)}")
        for w in report.warnings_ko:
            typer.echo(f"  [warn] {w}")


__all__ = ["register"]
