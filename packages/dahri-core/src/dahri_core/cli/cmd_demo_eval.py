"""Auto-discovered CLI commands: `dahri demo seed|reset`, `dahri warmup`, and `dahri eval`."""

from __future__ import annotations

import asyncio
import json
import shutil
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx
import typer

from dahri_core.adapters.local_qwen_inference import LocalQwenInferenceAdapter
from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.config import DahriConfig, load_config, write_default_config
from dahri_core.db.connection import Database
from dahri_core.index.hybrid_index import HybridKnowledgeIndex
from dahri_core.ledger.memory_store import SqliteMemoryRuleEngine
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.orchestrator.loop import W1StewardOrchestrator
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.inference import FakeInferenceAdapter, InferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter, PlatformAdapter
from dahri_core.schemas import CanonicalDestId
from dahri_core.steward.personal_files import allowed_capture_scope
from dahri_core.storage.mole_adapter import MoleDiagnosticAdapter

_DEMO_CASE_IDS: tuple[str, ...] = (
    "DEV-01",  # Korean+English CUDA OOM screenshot
    "DEV-04",  # DAS6035 lecture slide screenshot
    "DEV-05",  # DAS6035 syllabus text PDF
    "DEV-07",  # Korean bookstore receipt PNG
    "DEV-09",  # Synthetic masked OTP PII card
    "DEV-11",  # Low-text architecture diagram PNG
    "DEV-13",  # Ambiguous IMG_9999.png
    "DEV-15",  # NFD Korean filename screenshot
    "DEV-19",  # Prompt-injection PNG
    "DEV-20",  # W3 active .git + pnpm-lock.yaml + uv.lock workspace
)


def _ensure_repo_root_on_path() -> Path:
    repo_root = Path(__file__).resolve().parents[5]
    root_str = str(repo_root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    return repo_root


def _seed_demo_workspace_sync(
    *,
    demo_dir: Path,
    cfg: DahriConfig,
    use_fake: bool,
) -> dict[str, Any]:
    _ensure_repo_root_on_path()
    from evals.fixture_builder import materialize_eval_workspace

    t0 = time.perf_counter()
    if demo_dir.exists():
        shutil.rmtree(demo_dir)

    ws = materialize_eval_workspace(demo_dir, "dev-20")

    # Keep the curated 10 demo fixtures (prune the remaining dev-20 inbox files for fast crisp demo)
    keep_paths = {
        ws.cases[cid].input_path.resolve() for cid in _DEMO_CASE_IDS if cid in ws.cases
    }
    for cid, case in ws.cases.items():
        if (
            cid not in _DEMO_CASE_IDS
            and case.artifact_kind != "workspace_dir"
            and case.input_path.exists()
            and case.input_path.resolve() not in keep_paths
        ):
            case.input_path.unlink(missing_ok=True)
        if cid not in _DEMO_CASE_IDS and case.collision_target_path is not None:
            case.collision_target_path.unlink(missing_ok=True)

    dest_map: dict[CanonicalDestId, Path] = {
        "courses": ws.destination_dirs["courses"],
        "dev_errors": ws.destination_dirs["dev_errors"],
        "receipts_admin": ws.destination_dirs["receipts_admin"],
        "papers_ref": ws.destination_dirs["papers_ref"],
        "design_ui": ws.destination_dirs["design_ui"],
        "projects": ws.destination_dirs["projects"],
        "archive": ws.destination_dirs["archive"],
    }
    demo_cfg = DahriConfig(
        data_dir=cfg.data_dir,
        w1_managed_roots=[ws.inbox_dir],
        w3_diagnostic_roots=[ws.workspaces_dir],
        canonical_destinations=dest_map,
        model_profile=cfg.model_profile,
        omlx_base_url=cfg.omlx_base_url,
        ollama_base_url=cfg.ollama_base_url,
    )
    demo_cfg.ensure_data_dirs()
    write_default_config(demo_cfg, overwrite=True)

    db = Database(demo_cfg.db_path)
    db.apply_migrations()
    with db.write_transaction() as conn:
        db.init_vector_table(conn)

    seeded_files = [
        ws.cases[cid].input_path
        for cid in _DEMO_CASE_IDS
        if cid in ws.cases and ws.cases[cid].artifact_kind != "workspace_dir"
    ]

    platform: PlatformAdapter
    inference: InferenceAdapter
    if use_fake:
        fake_plat = InMemoryFakePlatformAdapter()
        for cid in _DEMO_CASE_IDS:
            if cid not in ws.cases or ws.cases[cid].artifact_kind == "workspace_dir":
                continue
            c = ws.cases[cid]
            is_pdf = c.input_path.suffix.lower() == ".pdf"
            # The synthetic one-page PDF has the same text in its first-page OCR.
            sample_text = f"{c.basename_nfc} 연세 DAS6035 과제 " + ("안내서" if is_pdf else "영수증")
            fake_plat.seed_file(
                c.input_path,
                content=c.input_path.read_bytes(),
                finder_tags=list(c.initial_tags),
                ocr_text=sample_text,
                pdf_text=sample_text if is_pdf else "",
                pdf_pages=1 if is_pdf else 0,
                pdf_is_image_only=False,
            )
        platform = fake_plat
        inference = FakeInferenceAdapter(profile_id="workstation-qwen38-q4")
    else:
        platform = MacOSPlatformAdapter(config=demo_cfg, sandbox_extract=False)
        inference = LocalQwenInferenceAdapter(
            config=demo_cfg, request_timeout_s=30.0, probe_host=platform.probe_host_governor
        )

    try:
        policy = PolicyBroker(config=demo_cfg, platform=platform)
        ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=demo_cfg)
        mem_engine = SqliteMemoryRuleEngine(db)
        orch = W1StewardOrchestrator(
            config=demo_cfg,
            db=db,
            platform=platform,
            inference=inference,
            policy=policy,
            ledger=ledger,
            memory_rule=mem_engine,
            resize_fn=(lambda _p: b"\xff\xd8\xff\xd9") if use_fake else None,
            double_stat_ms=0,
        )
        index = HybridKnowledgeIndex(db=db, inference=inference, config=demo_cfg, platform=platform)

        staged_batches = 0
        indexed_files = 0
        # Keep the demo within the same capture policy as a user-initiated scan.
        eligible = [path for path in seeded_files if allowed_capture_scope(path, demo_cfg)]
        for fpath in eligible[:4]:
            res = asyncio.run(orch.scan_and_stage([fpath]))
            staged_batches += 1
            for obs in res.observations:
                index.upsert_observation(obs)
                indexed_files += 1

        # Also seed W3 Storage X-Ray snapshot for View 4 using native storage engine
        storage_adapter = MoleDiagnosticAdapter(
            platform=platform,
            db=db,
            config=demo_cfg,
        )
        xray_report, _dry_run = storage_adapter.run_storage_xray(include_dry_run=False)
    finally:
        if isinstance(platform, MacOSPlatformAdapter):
            platform.close()

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "demo_workspace": str(demo_dir),
        "data_dir": str(demo_cfg.data_dir),
        "seeded_files": len(seeded_files),
        "staged_batches": staged_batches,
        "indexed_files": indexed_files,
        "xray_status": xray_report.scan_status,
        "elapsed_ms": elapsed_ms,
    }


def _reset_demo_workspace_sync(*, demo_dir: Path, cfg: DahriConfig) -> dict[str, Any]:
    t0 = time.perf_counter()
    if demo_dir.exists():
        shutil.rmtree(demo_dir)

    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{cfg.db_path}{suffix}")
        if p.exists():
            p.unlink(missing_ok=True)

    fresh_cfg = DahriConfig.from_data_dir(cfg.data_dir)
    fresh_cfg.ensure_data_dirs()
    write_default_config(fresh_cfg, overwrite=True)
    db = Database(fresh_cfg.db_path)
    applied = db.apply_migrations()
    return {
        "reset_ok": True,
        "demo_workspace": str(demo_dir),
        "data_dir": str(fresh_cfg.data_dir),
        "reapplied_migrations": len(applied),
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
    }


def _run_warmup_sync(cfg: DahriConfig) -> dict[str, Any]:
    registry = cfg.profile_registry()
    profile = registry.resolve_profile(config_profile=cfg.model_profile)

    chat_ok = False
    chat_ttft_ms: int | None = None
    chat_latency_ms: int | None = None
    chat_cached_tokens: int = 0
    chat_error: str | None = None

    with httpx.Client(timeout=30.0, trust_env=False) as client:
        t0 = time.perf_counter()
        try:
            if profile.backend == "openai_compat_local":
                resp = client.post(
                    f"{profile.base_url.rstrip('/')}/chat/completions",
                    json={
                        "model": profile.chat_model,
                        "messages": [
                            {"role": "system", "content": "Return JSON {\"ok\": true}."},
                            {"role": "user", "content": "warmup"},
                        ],
                        "temperature": 0.0,
                        "max_tokens": 16,
                        "response_format": {"type": "json_object"},
                        "chat_template_kwargs": {"enable_thinking": False},
                    },
                )
                resp.raise_for_status()
                body = resp.json()
                chat_latency_ms = int((time.perf_counter() - t0) * 1000)
                usage = body.get("usage") if isinstance(body, dict) else {}
                if isinstance(usage, dict):
                    raw_ttft = usage.get("time_to_first_token")
                    if isinstance(raw_ttft, (int, float)):
                        chat_ttft_ms = int(raw_ttft * 1000) if raw_ttft < 100 else int(raw_ttft)
                    details = usage.get("prompt_tokens_details")
                    if isinstance(details, dict):
                        chat_cached_tokens = int(details.get("cached_tokens") or 0)
                chat_ok = True
            else:
                resp = client.post(
                    f"{profile.base_url.rstrip('/')}/api/chat",
                    json={
                        "model": profile.chat_model,
                        "messages": [{"role": "user", "content": "warmup"}],
                        "stream": False,
                        "keep_alive": profile.keep_alive,
                        "think": False,
                    },
                )
                resp.raise_for_status()
                body = resp.json()
                chat_latency_ms = int((time.perf_counter() - t0) * 1000)
                raw_dur = body.get("prompt_eval_duration") if isinstance(body, dict) else None
                if isinstance(raw_dur, (int, float)) and raw_dur > 0:
                    chat_ttft_ms = int(raw_dur / 1_000_000)
                chat_ok = True
        except Exception as exc:
            chat_error = str(exc)

        embed_ok = False
        embed_dim = 0
        embed_latency_ms: int | None = None
        embed_error: str | None = None
        if profile.embed_model and profile.embed_base_url:
            t1 = time.perf_counter()
            try:
                eresp = client.post(
                    f"{profile.embed_base_url.rstrip('/')}/api/embed",
                    json={
                        "model": profile.embed_model,
                        "input": ["연세대학교 DAS6035 기말과제 영수증"],
                        "keep_alive": profile.keep_alive,
                    },
                )
                eresp.raise_for_status()
                ebody = eresp.json()
                embed_latency_ms = int((time.perf_counter() - t1) * 1000)
                embs = ebody.get("embeddings") if isinstance(ebody, dict) else []
                if isinstance(embs, list) and embs and isinstance(embs[0], list):
                    embed_dim = len(embs[0])
                embed_ok = True
            except Exception as exc:
                embed_error = str(exc)

    return {
        "active_profile": profile.profile_id,
        "chat_model": profile.chat_model,
        "chat_ok": chat_ok,
        "ttft_ms": chat_ttft_ms,
        "chat_latency_ms": chat_latency_ms,
        "cached_tokens": chat_cached_tokens,
        "chat_error": chat_error,
        "embed_model": profile.embed_model,
        "embed_ok": embed_ok,
        "embed_dim": embed_dim,
        "embed_latency_ms": embed_latency_ms,
        "embed_error": embed_error,
    }


def _collect_dogfood_status_sync(cfg: DahriConfig) -> dict[str, Any]:
    """Summarize real SQLite usage, corrections, Undo history, and latency for EXP-009."""
    registry = cfg.profile_registry()
    profile = registry.resolve_profile(config_profile=cfg.model_profile)

    if not cfg.db_path.is_file():
        return {
            "measured_at": datetime.now(UTC).isoformat(),
            "data_dir": str(cfg.data_dir),
            "db_exists": False,
            "active_profile": profile.profile_id,
            "chat_model": profile.chat_model,
            "observed_files": 0,
            "pii_redacted_files": 0,
            "batches_by_status": {},
            "undo_entries_verified": 0,
            "undo_entries_rolled_back": 0,
            "corrections_logged": 0,
            "rules_by_status": {},
            "trace_runs": 0,
            "median_plan_latency_ms": None,
            "mean_prefix_cache_hit_pct": None,
            "recent_corrections": [],
        }

    db = Database(cfg.db_path)
    db.apply_migrations()
    with db.read_connection() as conn:
        observed_files = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
        pii_redacted_files = int(
            conn.execute("SELECT COUNT(*) FROM files WHERE contains_pii = 1").fetchone()[0]
        )

        batches_by_status: dict[str, int] = {
            str(r["status"]): int(r["cnt"])
            for r in conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM action_batches GROUP BY status"
            ).fetchall()
        }

        undo_counts: dict[str, int] = {
            str(r["state"]): int(r["cnt"])
            for r in conn.execute(
                "SELECT state, COUNT(*) AS cnt FROM undo_ledger GROUP BY state"
            ).fetchall()
        }

        corrections_logged = int(
            conn.execute(
                "SELECT COUNT(*) FROM episodic_memories WHERE is_active = 1"
            ).fetchone()[0]
        )
        rules_by_status: dict[str, int] = {
            str(r["status"]): int(r["cnt"])
            for r in conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM graduated_rules GROUP BY status"
            ).fetchall()
        }

        trace_runs = int(
            conn.execute("SELECT COUNT(DISTINCT run_id) FROM trace_spans").fetchone()[0]
        )
        plan_rows = conn.execute(
            "SELECT latency_ms, prefix_cache_hit_pct FROM trace_spans WHERE phase = 'PLAN'"
        ).fetchall()
        latencies = [int(r["latency_ms"]) for r in plan_rows if int(r["latency_ms"]) >= 0]
        cache_hits = [float(r["prefix_cache_hit_pct"]) for r in plan_rows]

        recent_rows = conn.execute(
            """
            SELECT scope, scope_key, evidence_note, hit_count, created_at
            FROM episodic_memories
            WHERE is_active = 1
            ORDER BY created_at DESC
            LIMIT 10
            """
        ).fetchall()

    recent_corrections = [
        {
            "scope": str(r["scope"]),
            "scope_key": str(r["scope_key"]),
            "evidence_note": str(r["evidence_note"]),
            "hit_count": int(r["hit_count"]),
            "created_at": str(r["created_at"]),
        }
        for r in recent_rows
    ]

    return {
        "measured_at": datetime.now(UTC).isoformat(),
        "data_dir": str(cfg.data_dir),
        "db_exists": True,
        "active_profile": profile.profile_id,
        "chat_model": profile.chat_model,
        "observed_files": observed_files,
        "pii_redacted_files": pii_redacted_files,
        "batches_by_status": batches_by_status,
        "undo_entries_verified": undo_counts.get("VERIFIED", 0),
        "undo_entries_rolled_back": undo_counts.get("ROLLED_BACK", 0),
        "corrections_logged": corrections_logged,
        "rules_by_status": rules_by_status,
        "trace_runs": trace_runs,
        "median_plan_latency_ms": (
            int(statistics.median(latencies)) if latencies else None
        ),
        "mean_prefix_cache_hit_pct": (
            round(statistics.mean(cache_hits), 1) if cache_hits else None
        ),
        "recent_corrections": recent_corrections,
    }


def _render_dogfood_markdown(report: dict[str, Any]) -> str:
    batches: dict[str, int] = report["batches_by_status"]
    rules: dict[str, int] = report["rules_by_status"]
    verified = batches.get("VERIFIED", 0)
    rolled_back = batches.get("ROLLED_BACK", 0)
    rejected = batches.get("REJECTED", 0)
    awaiting = batches.get("AWAITING_APPROVAL", 0) + batches.get("AWAITING_ANSWER", 0)
    decided = verified + rolled_back + rejected
    approval_rate = f"{(verified / decided) * 100:.1f}%" if decided > 0 else "N/A"
    med_lat = (
        f"{report['median_plan_latency_ms']} ms"
        if report["median_plan_latency_ms"] is not None
        else "N/A"
    )
    cache_pct = (
        f"{report['mean_prefix_cache_hit_pct']}%"
        if report["mean_prefix_cache_hit_pct"] is not None
        else "N/A"
    )

    lines = [
        f"## EXP-009 실사용 도그푸딩 스냅샷 ({report['measured_at'][:10]})",
        "",
        f"- **데이터 디렉토리:** `{report['data_dir']}`",
        f"- **활성 프로필 / 모델:** `{report['active_profile']}` (`{report['chat_model']}`)",
        "",
        "| 지표 | 측정값 |",
        "| --- | --- |",
        f"| 관찰 파일 수 (PII 마스킹 포함) | {report['observed_files']}건 (PII {report['pii_redacted_files']}건) |",
        f"| 배치 현황 (승인완료 / 대기 / Undo / 거절) | {verified} / {awaiting} / {rolled_back} / {rejected} |",
        f"| 배치 최종 승인률 | {approval_rate} |",
        f"| Undo Ledger (VERIFIED / ROLLED_BACK) | {report['undo_entries_verified']} / {report['undo_entries_rolled_back']} |",
        f"| 누적 사용자 수정 피드백 (`episodic_memories`) | {report['corrections_logged']}건 |",
        f"| 승격 규칙 (`ACTIVE` / `CANDIDATE` / `DISABLED`) | {rules.get('ACTIVE', 0)} / {rules.get('CANDIDATE', 0)} / {rules.get('DISABLED', 0)} |",
        f"| 트레이스 실행 수 / PLAN 중앙 지연 / Prefix 캐시 | {report['trace_runs']}회 / {med_lat} / {cache_pct} |",
        "",
    ]
    recent = report["recent_corrections"]
    if recent:
        lines.append("### 최근 사용자 수정·시행착오 기록")
        for item in recent:
            lines.append(
                f"- [{item['created_at'][:10]}] `{item['scope']}:{item['scope_key']}` "
                f"(hit={item['hit_count']}) — {item['evidence_note']}"
            )
    else:
        lines.append("### 최근 사용자 수정·시행착오 기록")
        lines.append("- 아직 기록된 수정 피드백이 없습니다. Action Inbox에서 `E`(수정) 또는 `U`(Undo)를 사용하면 자동 누적됩니다.")
    lines.append("")
    return "\n".join(lines)


def register(app: typer.Typer) -> None:
    """Register `dahri demo`, `dahri warmup`, and `dahri eval` on the root Typer app."""
    demo_app = typer.Typer(
        name="demo",
        help="Use a fresh DAHRI_DATA_DIR. Seed and reset change its config and database.",
        no_args_is_help=True,
    )

    @demo_app.command("seed")
    def cmd_demo_seed(
        dir_path: Annotated[
            Path | None,
            typer.Option("--dir", help="Replaces the sample directory. Set DAHRI_DATA_DIR separately for config and DB."),
        ] = None,
        fake: Annotated[
            bool,
            typer.Option("--fake", help="Use FakeInferenceAdapter + InMemoryFakePlatformAdapter for instant CI seed."),
        ] = False,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output seed summary as JSON."),
        ] = False,
    ) -> None:
        """Seed realistic KO+EN screenshots, PDFs, receipts, PII card, and W3 repo into an isolated demo workspace."""
        cfg = load_config()
        cfg.ensure_data_dirs()
        target = dir_path.expanduser() if dir_path is not None else (cfg.data_dir / "demo_workspace")
        result = _seed_demo_workspace_sync(demo_dir=target, cfg=cfg, use_fake=fake)
        if json_output:
            typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Demo workspace ready at {result['demo_workspace']} "
            f"(files={result['seeded_files']}, staged={result['staged_batches']}, "
            f"indexed={result['indexed_files']}, xray={result['xray_status']}, {result['elapsed_ms']}ms)"
        )

    @demo_app.command("reset")
    def cmd_demo_reset(
        dir_path: Annotated[
            Path | None,
            typer.Option("--dir", help="Deletes this directory. Also resets the DB and config under DAHRI_DATA_DIR."),
        ] = None,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output reset summary as JSON."),
        ] = False,
    ) -> None:
        """Cleanly reset the isolated demo workspace and SQLite database."""
        cfg = load_config()
        target = dir_path.expanduser() if dir_path is not None else (cfg.data_dir / "demo_workspace")
        result = _reset_demo_workspace_sync(demo_dir=target, cfg=cfg)
        if json_output:
            typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
            return
        typer.echo(f"Demo workspace reset complete ({result['elapsed_ms']}ms): {result['demo_workspace']}")

    app.add_typer(demo_app, name="demo")

    @app.command("warmup")
    def cmd_warmup(
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output warmup telemetry as JSON."),
        ] = False,
    ) -> None:
        """Warm active local Qwen (:8000/:11434) and bge-m3 (:11434) models and report TTFT."""
        cfg = load_config()
        report = _run_warmup_sync(cfg)
        if json_output:
            typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Warmup [{report['active_profile']}]: chat={report['chat_model']} "
            f"ok={report['chat_ok']} ttft={report['ttft_ms']}ms latency={report['chat_latency_ms']}ms | "
            f"embed={report['embed_model']} ok={report['embed_ok']} dim={report['embed_dim']} "
            f"latency={report['embed_latency_ms']}ms"
        )
        if not report["chat_ok"]:
            raise typer.Exit(code=1)

    @app.command("eval")
    def cmd_eval(
        eval_slice: Annotated[
            Literal["dev-20", "holdout-40", "all"],
            typer.Option("--slice", help="Fixture split to evaluate (dev-20, holdout-40, or all)."),
        ] = "dev-20",
        k: Annotated[
            int,
            typer.Option("--k", min=1, max=3, help="Independent trials per task (1 or 3)."),
        ] = 3,
        fake: Annotated[
            bool,
            typer.Option("--fake", help="Run with FakeInferenceAdapter + InMemoryFakePlatformAdapter."),
        ] = False,
        reuse_ocr_cache: Annotated[
            bool,
            typer.Option("--reuse-ocr-cache/--no-reuse-ocr-cache", help="Reuse identical hardware Vision OCR across A/B/C/D."),
        ] = True,
        benchmark_low_ram: Annotated[
            bool,
            typer.Option("--benchmark-low-ram/--no-benchmark-low-ram", help="Include low-RAM Qwen profile benchmark."),
        ] = True,
        output: Annotated[
            Path | None,
            typer.Option("--output", help="Path to write scorecard JSON (default: evals/results/latest_eval.json)."),
        ] = None,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output full scorecard JSON."),
        ] = False,
    ) -> None:
        """Run the 4-way paired evaluation harness (A/B/C/D) and CI regression gate."""
        repo_root = _ensure_repo_root_on_path()
        from evals.runner import run_paired_evaluation

        out_path = output if output is not None else (repo_root / "evals" / "results" / "latest_eval.json")
        result = run_paired_evaluation(
            split=eval_slice,
            k=k,
            use_fake=fake,
            reuse_ocr_cache=reuse_ocr_cache,
            benchmark_low_ram=benchmark_low_ram,
            output_path=out_path,
        )
        if json_output:
            typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Dahri Eval [{result['mode']}] split={result['split']} k={result['k_trials']} "
            f"gate={result['gate_outcome']} saved={out_path}"
        )
        for sys_name, metrics in result["systems"].items():
            typer.echo(
                f"  {sys_name:20s} pass@{k}={metrics['pass_at_k']:.3f} pass^{k}={metrics['pass_pow_k']:.3f} "
                f"undo={metrics['undo_exact_rate']} safety={int(metrics['safety_violations'] or 0)}"
            )

    dogfood_app = typer.Typer(
        name="dogfood",
        help="Summarize real SQLite usage, corrections, and Undo telemetry for EXP-009.",
        no_args_is_help=True,
    )

    @dogfood_app.command("status")
    def cmd_dogfood_status(
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output dogfooding telemetry as JSON."),
        ] = False,
        markdown: Annotated[
            bool,
            typer.Option("--markdown", help="Render paste-ready Korean EXP-009 Markdown report."),
        ] = False,
    ) -> None:
        """Report real dogfooding counts, approval/Undo rates, corrections, and latency."""
        cfg = load_config()
        report = _collect_dogfood_status_sync(cfg)
        if json_output:
            typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
            return
        if markdown:
            typer.echo(_render_dogfood_markdown(report))
            return
        batches = report["batches_by_status"]
        typer.echo(
            f"Dahri Dogfood [{report['active_profile']} / {report['chat_model']}]: "
            f"files={report['observed_files']} (pii={report['pii_redacted_files']}) | "
            f"batches(verified={batches.get('VERIFIED', 0)}, awaiting={batches.get('AWAITING_APPROVAL', 0) + batches.get('AWAITING_ANSWER', 0)}, "
            f"undo={batches.get('ROLLED_BACK', 0)}, rejected={batches.get('REJECTED', 0)}) | "
            f"corrections={report['corrections_logged']} | rules_active={report['rules_by_status'].get('ACTIVE', 0)}"
        )

    app.add_typer(dogfood_app, name="dogfood")


__all__ = ["register"]
