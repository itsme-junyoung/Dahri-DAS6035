"""Auto-discovered CLI command group: `dahri steward` (daemon-first with offline SQLite fallback)."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, NoReturn

import httpx
import typer
from pydantic import BaseModel

from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.config import DahriConfig, load_config
from dahri_core.db.connection import Database
from dahri_core.errors import DahriError
from dahri_core.maintenance.ai_weights import scan_ai_weights_inventory
from dahri_core.maintenance.schemas import AiWeightsInventoryResponse, SystemStatusSnapshot
from dahri_core.maintenance.status_service import StatusMonitor
from dahri_core.schemas import (
    InsightBucket,
    SimulateRequest,
    StewardInsightItem,
    StewardRoutineItem,
    StewardStatusResponse,
    WatchSubjectSummary,
)
from dahri_core.steward.budget import StewardInsightEvaluator
from dahri_core.steward.contracts import (
    InsightEvaluatorPort,
    RecipeExecutorPort,
    SubjectSamplerPort,
)
from dahri_core.steward.copy_ko import format_bytes_ko, memory_status_ko
from dahri_core.steward.sampler import SubjectSampler
from dahri_core.steward.service import (
    DEMO_SCENARIOS,
    SIMULATE_SCENARIOS,
    StewardService,
    validate_scenario_name,
)
from dahri_core.steward.store import SqliteStewardStore

COMMAND_NAME = "steward"
app = typer.Typer(
    name=COMMAND_NAME,
    help="먼저 챙기는 다리 (Proactive Storage Steward): 저장 공간 추세·저장 공간 알림·정리 루틴.",
    no_args_is_help=True,
)

JsonOpt = Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")]


# --- Daemon discovery (session.json -> loopback bearer) ---


@dataclass(frozen=True)
class DaemonClient:
    base_url: str
    token: str
    timeout_s: float = 30.0

    def request(self, method: str, path: str, *, json_body: Any = None) -> httpx.Response:
        with httpx.Client(timeout=self.timeout_s, trust_env=False) as client:
            return client.request(
                method,
                f"{self.base_url}{path}",
                headers={"Authorization": f"Bearer {self.token}"},
                json=json_body,
            )


def discover_daemon(cfg: DahriConfig, *, timeout_s: float = 1.5) -> DaemonClient | None:
    """Return a client when a live daemon with a wired steward answers `GET /steward/status` with 200."""
    try:
        session = json.loads(cfg.session_path.read_text(encoding="utf-8"))
        token = str(session["token"])
        host = str(session.get("host") or "127.0.0.1")
        port = int(session.get("port") or 47821)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if host not in ("127.0.0.1", "localhost", "::1"):
        return None
    host_part = f"[{host}]" if ":" in host else host
    client = DaemonClient(base_url=f"http://{host_part}:{port}", token=token)
    try:
        with httpx.Client(timeout=timeout_s, trust_env=False) as hc:
            resp = hc.get(
                f"{client.base_url}/api/v1/steward/status",
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError:
        return None
    return client if resp.status_code == 200 else None


def build_offline_service(
    cfg: DahriConfig,
    *,
    sampler: SubjectSamplerPort | None = None,
    evaluator: InsightEvaluatorPort | None = None,
    executor: RecipeExecutorPort | None = None,
) -> StewardService:
    """Read the local catalog and evaluate demo samples when there is no running daemon."""
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    return StewardService(
        config=cfg,
        store=SqliteStewardStore(db),
        sampler=sampler or SubjectSampler(fences=cfg.sacred_fences),
        evaluator=evaluator or StewardInsightEvaluator(),
        executor=executor,
    )


# --- Output helpers ---


def _dump(obj: Any) -> Any:
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    if isinstance(obj, list | tuple):
        return [_dump(o) for o in obj]
    return obj


def _echo_json(obj: Any) -> None:
    typer.echo(json.dumps(_dump(obj), ensure_ascii=False, indent=2))


def _fail(payload: dict[str, Any], *, as_json: bool, status_code: int = 400) -> NoReturn:
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        typer.echo(f"오류 ({payload.get('code', 'E_INTERNAL')}): {payload.get('message', '')}", err=True)
    raise typer.Exit(code=2 if status_code == 400 else 1)


def _fail_dahri(exc: DahriError, *, as_json: bool) -> NoReturn:
    _fail(exc.to_api_error().model_dump(mode="json"), as_json=as_json, status_code=exc.http_status)


def _daemon_call(
    client: DaemonClient,
    method: str,
    path: str,
    *,
    as_json: bool,
    json_body: Any = None,
) -> Any:
    try:
        resp = client.request(method, path, json_body=json_body)
    except httpx.HTTPError as exc:
        _fail({"code": "E_INTERNAL", "message": f"데몬에 연결하지 못했어요: {exc}"}, as_json=as_json, status_code=500)
    try:
        body = resp.json()
    except ValueError:
        body = {"code": "E_INTERNAL", "message": resp.text[:500]}
    if resp.status_code >= 400:
        payload = body if isinstance(body, dict) else {"code": "E_INTERNAL", "message": str(body)}
        _fail(payload, as_json=as_json, status_code=resp.status_code)
    return body


def _render_status(st: StewardStatusResponse) -> None:
    flags = []
    if st.has_synthetic_data:
        flags.append("데모 데이터 있음")
    if st.degraded_disk_full:
        flags.append("디스크 가득 참(임시 메모리 모드)")
    if st.low_power_mode:
        flags.append("저전력 모드")
    typer.echo(f"자동 저장 공간 점검: {'켜짐' if st.enabled else '꺼짐'} · 예약 실행: {'동작 중' if st.scheduler_running else '멈춤'}")
    typer.echo(f"점검 항목 {st.watched_subject_count}개 · 확인 필요 {st.unread_insight_count}개 · 루틴 {st.active_routine_count}개")
    quiet = " (조용한 시간)" if st.in_quiet_hours else ""
    typer.echo(f"오늘 알림 {st.notifications_sent_today}/{st.daily_notification_cap}{quiet}")
    typer.echo(f"마지막 측정: {st.last_tick_at or '아직 없음'}")
    if flags:
        typer.echo("상태: " + ", ".join(flags))


def _render_subjects(items: Sequence[WatchSubjectSummary]) -> None:
    if not items:
        typer.echo("아직 점검 항목이 없어요.")
        return
    for s in items:
        delta = (
            f"{'+' if s.delta_24h_bytes >= 0 else ''}{format_bytes_ko(s.delta_24h_bytes)}"
            if s.delta_24h_bytes is not None
            else "-"
        )
        tags = (" [데모]" if s.is_synthetic else "") + (" [알림 끔]" if s.muted else "")
        typer.echo(
            f"{s.subject_id:<28} {s.label_ko:<16} {format_bytes_ko(s.latest_bytes):>10}  24시간 {delta}{tags}"
        )


def _render_insights(items: Sequence[StewardInsightItem]) -> None:
    if not items:
        typer.echo("새 저장 공간 알림이 없어요.")
        return
    for i in items:
        tag = " [데모]" if i.is_synthetic else ""
        typer.echo(f"{i.id}  [{i.severity}/{i.status}] {i.title_ko}{tag}")
        typer.echo(f"    {i.body_ko}")


def _render_routines(items: Sequence[StewardRoutineItem]) -> None:
    if not items:
        typer.echo("등록된 정리 루틴이 없어요.")
        return
    for r in items:
        state = "켜짐" if r.enabled else "꺼짐"
        typer.echo(
            f"{r.id}  {r.subject_label_ko} · {r.interval_days}일마다 · {r.recipe_id or '알림만'} · 다음 {r.next_due_at} ({state})"
        )


def _resolve(as_json: bool) -> tuple[DahriConfig, DaemonClient | None]:
    _ = as_json
    cfg = load_config()
    return cfg, discover_daemon(cfg)


def _read_command(
    *,
    as_json: bool,
    path: str,
    offline: Callable[[StewardService], Any],
    parse: Callable[[Any], Any],
    render: Callable[[Any], None],
) -> None:
    cfg, client = _resolve(as_json)
    try:
        result = parse(_daemon_call(client, "GET", path, as_json=as_json)) if client else offline(
            build_offline_service(cfg)
        )
    except DahriError as exc:
        _fail_dahri(exc, as_json=as_json)
    if as_json:
        _echo_json(result)
    else:
        render(result)


# --- Commands ---


@app.command("status")
def cmd_status(as_json: JsonOpt = False) -> None:
    """Show steward status (budget, unread insights, routines, demo data)."""
    _read_command(
        as_json=as_json,
        path="/api/v1/steward/status",
        offline=lambda svc: svc.get_status(),
        parse=StewardStatusResponse.model_validate,
        render=_render_status,
    )


@app.command("subjects")
def cmd_subjects(as_json: JsonOpt = False) -> None:
    """List watch subjects with latest size and 24h/7d trend."""
    _read_command(
        as_json=as_json,
        path="/api/v1/steward/subjects",
        offline=lambda svc: svc.list_subjects(),
        parse=lambda body: [WatchSubjectSummary.model_validate(x) for x in body],
        render=_render_subjects,
    )


@app.command("insights")
def cmd_insights(
    bucket: Annotated[
        str, typer.Option("--bucket", help="active | snoozed | history")
    ] = "active",
    limit: Annotated[int, typer.Option("--limit", min=1, max=200)] = 50,
    as_json: JsonOpt = False,
) -> None:
    """List 저장 공간 알림 (steward insights) by bucket."""
    if bucket not in ("active", "snoozed", "history"):
        _fail(
            {"code": "E_VALIDATION_ERROR", "message": f"bucket은 active, snoozed, history 중 하나여야 해요: {bucket!r}"},
            as_json=as_json,
        )
    bucket_lit: InsightBucket = bucket  # type: ignore[assignment]
    _read_command(
        as_json=as_json,
        path=f"/api/v1/steward/insights?bucket={bucket}&limit={limit}",
        offline=lambda svc: svc.list_insights(bucket=bucket_lit, limit=limit),
        parse=lambda body: [StewardInsightItem.model_validate(x) for x in body],
        render=_render_insights,
    )


@app.command("routines")
def cmd_routines(as_json: JsonOpt = False) -> None:
    """List 정리 루틴 (cleanup routines)."""
    _read_command(
        as_json=as_json,
        path="/api/v1/steward/routines",
        offline=lambda svc: svc.list_routines(),
        parse=lambda body: [StewardRoutineItem.model_validate(x) for x in body],
        render=_render_routines,
    )


def _render_pressure(snap: SystemStatusSnapshot) -> None:
    if snap.source == "fallback":
        typer.echo("Mac 상태 미확인 · 메모리 사용량 미확인")
        return
    memory = memory_status_ko(snap.memory_used_bytes, snap.memory_total_bytes, snap.memory_pressure)
    typer.echo(f"Mac 상태 {snap.health_score}점 · {memory}")
    typer.echo(snap.bottleneck_summary_ko)
    if snap.causal_summary_ko:
        typer.echo(snap.causal_summary_ko)
    if snap.top_memory_groups:
        typer.echo("메모리 상위 앱 묶음:")
        for grp in snap.top_memory_groups[:5]:
            procs = f" ({grp.process_count}개 프로세스)" if grp.process_count > 1 else ""
            typer.echo(
                f"  - {grp.group_name}{procs}: {format_bytes_ko(grp.memory_bytes, iec=True)} · CPU {grp.cpu_percent:.1f}%"
            )
    if snap.os_daemon_flags:
        typer.echo("OS 백그라운드 작업:")
        for flag in snap.os_daemon_flags:
            typer.echo(f"  - {flag.label_ko}: CPU {flag.cpu_percent:.1f}%")
    if snap.dangling_launch_agents:
        typer.echo("남아 있는 백그라운드 항목 (터미널 안내):")
        for agent in snap.dangling_launch_agents:
            cmd = agent.terminal_handoff.command if agent.terminal_handoff else f"launchctl bootout gui/$(id -u)/{agent.label}"
            typer.echo(f"  - {agent.label} (exit={agent.last_exit_status}) → {cmd}")


@app.command("pressure")
def cmd_pressure(as_json: JsonOpt = False) -> None:
    """Show causal memory pressure, Top-5 app groups, OS loops, and dangling LaunchAgents."""
    cfg, client = _resolve(as_json)
    try:
        if client is not None:
            snap = SystemStatusSnapshot.model_validate(
                _daemon_call(client, "GET", "/api/v1/maintenance/status", as_json=as_json)
            )
        else:
            platform = MacOSPlatformAdapter(config=cfg)
            snap = StatusMonitor().evaluate(platform.probe_system_status())
    except DahriError as exc:
        _fail_dahri(exc, as_json=as_json)
    if as_json:
        _echo_json(snap)
    else:
        _render_pressure(snap)


def _render_ai_weights(inv: AiWeightsInventoryResponse) -> None:
    typer.echo(
        f"로컬 AI 모델 총 {format_bytes_ko(inv.total_bytes, iec=True)} · "
        f"중복 정리 가능 {format_bytes_ko(inv.reclaimable_bytes, iec=True)}"
    )
    for rt in inv.runtimes:
        state_ko = f"{rt.model_count}개 ({format_bytes_ko(rt.total_bytes, iec=True)})" if rt.available else "미설치"
        typer.echo(f"  - {rt.label}: {state_ko}")
    if inv.duplicate_groups:
        typer.echo("중복 AI 모델 파일 그룹:")
        for grp in inv.duplicate_groups:
            badge = f" [{grp.badge_ko}]" if grp.badge_ko else ""
            typer.echo(
                f"  - {grp.group_id} ({grp.format_family}, {format_bytes_ko(grp.size_bytes, iec=True)}) "
                f"절감 가능 {format_bytes_ko(grp.reclaimable_bytes, iec=True)}{badge}"
            )
    else:
        typer.echo("중복 저장된 AI 모델이 없어요.")
    if inv.ollama_handoffs:
        typer.echo("다른 앱과 겹치지 않는 Ollama 모델 터미널 정리 안내:")
        for h in inv.ollama_handoffs:
            typer.echo(f"  - {h.title}: {h.command}")


@app.command("ai-weights")
def cmd_ai_weights(as_json: JsonOpt = False) -> None:
    """Inspect local AI weights across Ollama, LM Studio, Hugging Face, ComfyUI, and oMLX."""
    cfg, client = _resolve(as_json)
    try:
        if client is not None:
            inv = AiWeightsInventoryResponse.model_validate(
                _daemon_call(client, "GET", "/api/v1/maintenance/ai-weights", as_json=as_json)
            )
        else:
            platform = MacOSPlatformAdapter(config=cfg)
            inv = scan_ai_weights_inventory(platform=platform, config=cfg)
    except DahriError as exc:
        _fail_dahri(exc, as_json=as_json)
    if as_json:
        _echo_json(inv)
    else:
        _render_ai_weights(inv)


@app.command("sample-now")
def cmd_sample_now(as_json: JsonOpt = False) -> None:
    """Ask the running daemon to sample every watch subject now (409 while a sweep is running)."""
    _cfg, client = _resolve(as_json)
    if client is None:
        _fail(
            {
                "code": "E_INTERNAL",
                "message": "지금 측정하려면 다리 데몬이 켜져 있어야 해요. `dahri serve`로 먼저 시작해 주세요.",
            },
            as_json=as_json,
            status_code=503,
        )
    st = StewardStatusResponse.model_validate(
        _daemon_call(client, "POST", "/api/v1/steward/sample-now", as_json=as_json)
    )
    if as_json:
        _echo_json(st)
    else:
        typer.echo("저장 공간을 다시 살펴봤어요.")
        _render_status(st)


def _is_default_data_dir(cfg: DahriConfig) -> bool:
    try:
        return cfg.data_dir.expanduser().resolve() == (Path.home() / ".dahri").resolve()
    except OSError:
        return False


@app.command("simulate")
def cmd_simulate(
    scenario: Annotated[
        str | None,
        typer.Option("--scenario", help=f"One of: {', '.join(SIMULATE_SCENARIOS)}"),
    ] = None,
    demo: Annotated[
        bool,
        typer.Option("--demo", help=f"Seed {', '.join(DEMO_SCENARIOS)} with bypass_budget."),
    ] = False,
    list_only: Annotated[bool, typer.Option("--list", help="List scenario names and exit.")] = False,
    clear: Annotated[bool, typer.Option("--clear", help="Delete all synthetic demo data first.")] = False,
    bypass_budget: Annotated[
        bool, typer.Option("--bypass-budget", help="Skip the Interruption Budget for synthetic insights.")
    ] = False,
    as_json: JsonOpt = False,
) -> None:
    """Seed synthetic (데모) storage scenarios; daemon first, else direct SQLite."""
    if list_only:
        if as_json:
            _echo_json({"scenarios": list(SIMULATE_SCENARIOS), "demo": list(DEMO_SCENARIOS)})
        else:
            for name in SIMULATE_SCENARIOS:
                typer.echo(f"{name}{'  (--demo)' if name in DEMO_SCENARIOS else ''}")
        return

    try:
        scenario_lit = validate_scenario_name(scenario) if scenario is not None else None
    except DahriError as exc:
        _fail_dahri(exc, as_json=as_json)

    if scenario_lit is None and not demo and not clear:
        _fail(
            {"code": "E_VALIDATION_ERROR", "message": "--scenario, --demo, --clear 중 하나를 지정해 주세요 (--list로 목록 확인)."},
            as_json=as_json,
        )
    cfg, client = _resolve(as_json)
    if scenario_lit is not None and not (demo or clear) and _is_default_data_dir(cfg):
        _fail(
            {
                "code": "E_VALIDATION_ERROR",
                "message": "기본 데이터 폴더(~/.dahri)에 데모 데이터를 넣으려면 --demo 또는 --clear를 함께 지정해 주세요.",
            },
            as_json=as_json,
        )
    req = SimulateRequest(scenario=scenario_lit, demo=demo, bypass_budget=bypass_budget, clear=clear)
    mode: Literal["daemon", "offline"]
    extra: dict[str, Any] = {}
    if client is not None:
        st = StewardStatusResponse.model_validate(
            _daemon_call(
                client,
                "POST",
                "/api/v1/steward/simulate",
                as_json=as_json,
                json_body=req.model_dump(mode="json"),
            )
        )
        mode = "daemon"
    else:
        try:
            st, extra = build_offline_service(cfg).simulate_blocking(req)
        except DahriError as exc:
            _fail_dahri(exc, as_json=as_json)
        mode = "offline"
    if as_json:
        _echo_json({"mode": mode, "status": _dump(st), **({"result": extra} if extra else {})})
        return
    where = "실행 중인 다리 데몬" if mode == "daemon" else f"로컬 DB ({cfg.db_path})"
    typer.echo(f"데모 데이터를 {where}에 반영했어요.")
    _render_status(st)


__all__ = ["COMMAND_NAME", "DaemonClient", "app", "build_offline_service", "discover_daemon"]
