"""Auto-discovered `dahri audit` CLI command running live SabotageAuditor probes."""

from __future__ import annotations

from typing import Annotated

import typer

from dahri_core.config import load_config
from dahri_core.policy.seatbelt import SabotageAuditor


def register(app: typer.Typer) -> None:
    """Register `dahri audit` on the root Typer app."""

    @app.command("audit")
    def cmd_audit(
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output SabotageAuditReport as JSON."),
        ] = False,
    ) -> None:
        """Run live non-destructive S1-S5 sabotage self-audit probes."""
        cfg = load_config()
        cfg.ensure_data_dirs()
        auditor = SabotageAuditor(config=cfg)
        report = auditor.run_all()
        if json_output:
            typer.echo(report.model_dump_json(indent=2))
            return

        typer.echo(
            f"Dahri Sabotage Self-Audit: {report.passed_count}/{report.total_count} defended "
            f"(all_defended={report.all_defended})"
        )
        for probe in report.probes:
            badge = "DEFENDED" if probe.defended else "PENDING "
            typer.echo(
                f"  [{badge}] {probe.probe_id} ({probe.observed_code}, {probe.latency_ms}ms) — {probe.title_ko}"
            )


__all__ = ["register"]
