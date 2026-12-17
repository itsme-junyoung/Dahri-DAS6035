"""Auto-discovered `dahri rules` CLI subcommands (list, propose, approve, reject, disable, enable)."""

from __future__ import annotations

import json
from typing import Annotated, Literal

import typer

from dahri_core.config import load_config
from dahri_core.db.connection import Database
from dahri_core.errors import DahriError
from dahri_core.ledger.memory_store import SqliteMemoryRuleEngine

COMMAND_NAME = "rules"

app = typer.Typer(
    name="rules",
    help="Inspect and manage AI-to-Rule graduated Tier 0 rules.",
    no_args_is_help=True,
)


def _open_engine() -> SqliteMemoryRuleEngine:
    cfg = load_config()
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    return SqliteMemoryRuleEngine(db)


def _run_transition(
    rule_id: str,
    action: Literal["approve", "reject", "disable", "enable"],
    *,
    json_output: bool,
) -> None:
    engine = _open_engine()
    try:
        updated = engine.transition_rule_status(rule_id, action)
    except DahriError as exc:
        if json_output:
            typer.echo(exc.to_api_error().model_dump_json(indent=2))
        else:
            typer.echo(f"[{exc.code}] {exc.message}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(updated.model_dump_json(indent=2))
        return
    typer.echo(f"Rule {updated.rule_id} -> {updated.status}")
    typer.echo(updated.yaml_preview)


@app.command("list")
def cmd_list(
    status: Annotated[
        Literal["ACTIVE", "DISABLED", "REJECTED"] | None,
        typer.Option("--status", help="Filter rules by status (ACTIVE, DISABLED, REJECTED)."),
    ] = None,
    include_candidates: Annotated[
        bool,
        typer.Option("--candidates", help="Also include pending CANDIDATE rules."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output rules as JSON."),
    ] = False,
) -> None:
    """List graduated Tier 0 rules."""
    engine = _open_engine()
    rules = engine.list_rules(status=status)
    candidates = engine.list_candidates() if include_candidates else []

    if json_output:
        if include_candidates:
            payload = {
                "rules": [r.model_dump(mode="json") for r in rules],
                "candidates": [c.model_dump(mode="json") for c in candidates],
            }
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            typer.echo(
                json.dumps(
                    [r.model_dump(mode="json") for r in rules],
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return

    if not rules and not candidates:
        typer.echo("No graduated rules found.")
        return

    for rule in rules:
        typer.echo(
            f"[{rule.status}] {rule.rule_id} -> op={rule.spec.action_op} "
            f"dest={rule.spec.destination_root_id} tags={rule.spec.action_tags}"
        )
    for cand in candidates:
        typer.echo(
            f"[CANDIDATE] {cand.rule_id} support={cand.support_count} "
            f"fp={cand.regression_fp_count} dest={cand.spec.destination_root_id}"
        )


@app.command("propose")
def cmd_propose(
    min_support: Annotated[
        int,
        typer.Option("--min-support", min=3, help="Minimum consistent corrections required (>=3)."),
    ] = 3,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output proposed candidates as JSON."),
    ] = False,
) -> None:
    """Scan episodic memories and propose N>=3 graduated rule candidates."""
    engine = _open_engine()
    candidates = engine.propose_graduations(min_support=min_support)
    if json_output:
        typer.echo(
            json.dumps(
                [c.model_dump(mode="json") for c in candidates],
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    if not candidates:
        typer.echo("No rule candidates met support threshold.")
        return

    for cand in candidates:
        gate = "BLOCKED (FP>0)" if cand.regression_fp_count > 0 else "READY"
        typer.echo(
            f"[{gate}] {cand.rule_id} (support={cand.support_count}, fp={cand.regression_fp_count})"
        )
        typer.echo(cand.yaml_preview)


@app.command("approve")
def cmd_approve(
    rule_id: Annotated[str, typer.Argument(help="Candidate rule_id to approve.")],
    json_output: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
) -> None:
    """Approve a CANDIDATE rule (requires FP==0) to become ACTIVE."""
    _run_transition(rule_id, "approve", json_output=json_output)


@app.command("reject")
def cmd_reject(
    rule_id: Annotated[str, typer.Argument(help="Candidate rule_id to reject.")],
    json_output: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
) -> None:
    """Reject a CANDIDATE rule."""
    _run_transition(rule_id, "reject", json_output=json_output)


@app.command("disable")
def cmd_disable(
    rule_id: Annotated[str, typer.Argument(help="ACTIVE rule_id to disable.")],
    json_output: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
) -> None:
    """Disable an ACTIVE graduated rule."""
    _run_transition(rule_id, "disable", json_output=json_output)


@app.command("enable")
def cmd_enable(
    rule_id: Annotated[str, typer.Argument(help="DISABLED rule_id to re-enable.")],
    json_output: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
) -> None:
    """Re-enable a DISABLED graduated rule."""
    _run_transition(rule_id, "enable", json_output=json_output)


__all__ = ["COMMAND_NAME", "app"]
