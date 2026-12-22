"""Auto-discovered CLI commands for W1: `dahri scan`, `dahri inbox`, `dahri approve`, `dahri undo`."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Annotated

import typer

from dahri_core.adapters.local_qwen_inference import LocalQwenInferenceAdapter
from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.config import DahriConfig, load_config
from dahri_core.db.connection import Database
from dahri_core.index import HybridKnowledgeIndex
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.models.optional_chat import OptionalChat
from dahri_core.orchestrator.loop import (
    IndexedOnlyResult,
    StagedRunResult,
    W1StewardOrchestrator,
    collect_eligible_scan_paths,
)
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.inference import FakeInferenceAdapter, InferenceAdapter


def _collect_scan_files(target: Path, *, config: DahriConfig | None = None) -> list[Path]:
    return collect_eligible_scan_paths(
        [target],
        sacred_fences=config.sacred_fences if config is not None else None,
        config=config,
    )


def _build_runtime(cfg: DahriConfig, pack: OptionalChat | None = None) -> tuple[W1StewardOrchestrator, MacOSPlatformAdapter]:
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = MacOSPlatformAdapter(config=cfg)
    inference: InferenceAdapter
    if os.environ.get("DAHRI_CLI_FAKE_INFERENCE") == "1":
        inference = FakeInferenceAdapter()
    else:
        inference = LocalQwenInferenceAdapter(
            config=cfg, pack=pack or OptionalChat(cfg), probe_host=platform.probe_host_governor
        )
    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)
    orch = W1StewardOrchestrator(
        config=cfg,
        db=db,
        platform=platform,
        inference=inference,
        policy=policy,
        ledger=ledger,
        double_stat_ms=0 if os.environ.get("DAHRI_CLI_FAKE_INFERENCE") == "1" else 1200,
    )
    return orch, platform


def register(app: typer.Typer) -> None:
    """Register `scan`, `inbox`, `approve`, and `undo` on the root Typer app."""

    @app.command("scan")
    def cmd_scan(
        path: Annotated[
            Path | None,
            typer.Argument(help="File or directory to scan (defaults to first w1_managed_root)."),
        ] = None,
        root: Annotated[
            Path | None,
            typer.Option("--root", help="Explicit managed directory root to scan."),
        ] = None,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output staged plan summary as JSON."),
        ] = False,
    ) -> None:
        """Scan images/PDFs under a managed root and stage a policy-validated ActionBatchPlan."""
        cfg = load_config()
        if not (root or path or cfg.w1_managed_roots):
            raise typer.BadParameter("먼저 설정에서 정리할 폴더를 연결해 주세요.")
        target = (root or path or cfg.w1_managed_roots[0]).expanduser()
        files = _collect_scan_files(target, config=cfg)
        if not files:
            payload = {"batch_id": None, "status": "EMPTY", "queued_count": 0, "target": str(target)}
            if json_output:
                typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                typer.echo(f"No supported scan files found in {target}")
            return

        pack = OptionalChat(cfg)
        orch, platform = _build_runtime(cfg, pack)

        async def scan() -> StagedRunResult | IndexedOnlyResult | None:
            try:
                return await orch.scan_new_files(files)
            finally:
                await pack.close()

        try:
            result = asyncio.run(scan())
            if result is not None and not isinstance(result, IndexedOnlyResult):
                index = HybridKnowledgeIndex(
                    db=orch.db,
                    inference=orch.inference,
                    config=cfg,
                    platform=platform,
                )
                for obs in result.observations:
                    index.upsert_observation(obs)
        finally:
            platform.close()

        if result is None:
            typer.echo('{"batch_id":null,"queued_count":0}' if json_output else "Already in inbox.")
            return
        if json_output:
            typer.echo(result.model_dump_json(indent=2))
            return

        if isinstance(result, IndexedOnlyResult):
            typer.echo(f"Indexed {result.indexed_count} files for search. No new proposals.")
            return
        typer.echo(
            f"Staged batch {result.batch_id} (status={result.status}, "
            f"pattern={result.plan.routing_pattern}, actions={len(result.plan.actions)})"
        )
        if result.plan.ambiguity_question is not None:
            typer.echo(f"  Question: {result.plan.ambiguity_question.prompt_ko}")

    @app.command("inbox")
    def cmd_inbox(
        status: Annotated[
            str | None,
            typer.Option("--status", help="Filter by batch status (e.g. AWAITING_APPROVAL)."),
        ] = None,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output inbox batches as JSON."),
        ] = False,
    ) -> None:
        """List staged W1 batches awaiting answer or user approval."""
        cfg = load_config()
        cfg.ensure_data_dirs()
        db = Database(cfg.db_path)
        db.apply_migrations()
        orch, platform = _build_runtime(cfg)
        try:
            items = orch.list_inbox(status=status)
        finally:
            platform.close()

        if json_output:
            typer.echo(
                json.dumps([item.model_dump(mode="json") for item in items], ensure_ascii=False, indent=2)
            )
            return

        if not items:
            typer.echo("Inbox is empty.")
            return
        for item in items:
            typer.echo(
                f"  {item.batch_id} [{item.status} / {item.autonomy_tier}] "
                f"plan={item.plan_id} actions={len(item.plan.actions)}"
            )

    @app.command("approve")
    def cmd_approve(
        batch_id: Annotated[str, typer.Argument(help="Batch ID to approve and commit.")],
        second_factor: Annotated[
            bool,
            typer.Option("--second-factor", help="Confirm L3 second-factor check."),
        ] = False,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output BatchCommitResult as JSON."),
        ] = False,
    ) -> None:
        """Approve and commit a staged batch through PolicyBroker + TransactionalLedger."""
        cfg = load_config()
        orch, platform = _build_runtime(cfg)
        try:
            result = orch.approve_and_commit(batch_id, second_factor_checked=second_factor)
        finally:
            platform.close()

        if json_output:
            typer.echo(result.model_dump_json(indent=2))
            return
        typer.echo(f"Batch {result.batch_id} committed: status={result.status}, entries={len(result.entries)}")

    @app.command("undo")
    def cmd_undo(
        batch_id: Annotated[str, typer.Argument(help="Verified Batch ID to roll back in reverse order.")],
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output BatchUndoResult as JSON."),
        ] = False,
    ) -> None:
        """Roll back a verified batch in reverse order restoring paths, tags, and content."""
        cfg = load_config()
        orch, platform = _build_runtime(cfg)
        try:
            result = orch.undo_batch(batch_id)
        finally:
            platform.close()

        if json_output:
            typer.echo(result.model_dump_json(indent=2))
            return
        typer.echo(
            f"Batch {result.batch_id} undo: status={result.status}, "
            f"restored={result.restored_count}, conflicts={len(result.conflicts)}"
        )


__all__ = ["register"]
