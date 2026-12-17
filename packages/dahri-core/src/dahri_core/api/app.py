"""FastAPI loopback gateway factory: 0600 session.json, nonce->HttpOnly cookie, CSRF/Origin, CSP, 11-code ApiError."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError as PydanticValidationError

from dahri_core.adapters.local_qwen_inference import LocalQwenInferenceAdapter
from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.api.device_readings import DeviceReading
from dahri_core.api.sse import SseBroadcaster
from dahri_core.config import DahriConfig, load_config
from dahri_core.db.connection import Database
from dahri_core.errors import (
    SUBCODE_NOT_FOUND,
    CsrfOrOriginForbiddenError,
    DahriError,
    InternalDahriError,
    PolicyDeniedError,
    UnauthorizedError,
    ValidationDahriError,
)
from dahri_core.index.hybrid_index import HybridKnowledgeIndex
from dahri_core.ledger.memory_store import SqliteMemoryRuleEngine
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.plans import MaintenancePlanStore
from dahri_core.maintenance.status_service import (
    _monitor_for_state,
    probe_background_memory_pressure,
)
from dahri_core.maintenance.uninstall import TrashSentinelTracker
from dahri_core.models.apple_chat import AppleChat
from dahri_core.models.manager import LocalModelManager
from dahri_core.observability.debug_log import DebugActivityLogger, DebugLogLevel
from dahri_core.orchestrator.loop import (
    IndexedOnlyResult,
    W1StewardOrchestrator,
    collect_eligible_scan_paths,
)
from dahri_core.policy.broker import PolicyBroker
from dahri_core.policy.seatbelt import SabotageAuditor
from dahri_core.ports.inference import InferenceAdapter
from dahri_core.ports.memory_rule import MemoryRulePort
from dahri_core.ports.platform import PlatformAdapter
from dahri_core.schemas import ALL_SCAN_EXTS
from dahri_core.steward.agent_paths import in_agent_data
from dahri_core.steward.budget import StewardInsightEvaluator
from dahri_core.steward.contracts import RawSample, RealCommandRunner
from dahri_core.steward.personal import PersonalObservations
from dahri_core.steward.personal_files import allowed_capture_scope, paused_managed_path
from dahri_core.steward.recipes import RecipeExecutor
from dahri_core.steward.sampler import SubjectSampler
from dahri_core.steward.scheduler import StewardScheduler
from dahri_core.steward.service import StewardService
from dahri_core.steward.store import SqliteStewardStore
from dahri_core.storage.mole_adapter import MoleDiagnosticAdapter

SESSION_COOKIE_NAME = "dahri_session"
NONCE_TTL_SECONDS = 30
MUTATING_METHODS: frozenset[str] = frozenset({"POST", "PATCH", "PUT", "DELETE"})
DEFAULT_ALLOWED_ORIGINS: frozenset[str] = frozenset(
    {
        "http://127.0.0.1:47821",
        "http://localhost:47821",
    }
)
CSP_HEADER_VALUE = (
    "default-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self' data:; "
    "connect-src 'self'"
)
_BOOTSTRAP_ALLOWED_PATHS = frozenset({"/", "/inbox", "/traces", "/ledger", "/storage", "/insights"})
_BOOTSTRAP_ALLOWED_QUERY_KEYS = frozenset(
    {"plan_id", "plan", "batch_id", "batch", "tab", "subtab", "dev", "logs", "setup", "id"}
)
_BOOTSTRAP_QUERY_VAL_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _sanitize_bootstrap_next(raw_next: str | None) -> str:
    """Restrict post-bootstrap redirect strictly to allowed local Control Center SPA routes."""
    if not raw_next:
        return "/"
    if (
        "\r" in raw_next
        or "\n" in raw_next
        or "\\" in raw_next
        or "//" in raw_next
        or "://" in raw_next
        or ".." in raw_next
        or raw_next.startswith("/api/")
    ):
        return "/"
    parsed = urlsplit(raw_next)
    if parsed.scheme or parsed.netloc or parsed.fragment:
        return "/"
    if parsed.path not in _BOOTSTRAP_ALLOWED_PATHS:
        return "/"
    if not parsed.query:
        return parsed.path
    pairs = parse_qsl(parsed.query, keep_blank_values=False)
    if not pairs:
        return parsed.path
    sanitized_pairs: list[tuple[str, str]] = []
    for k, v in pairs:
        if k not in _BOOTSTRAP_ALLOWED_QUERY_KEYS or _BOOTSTRAP_QUERY_VAL_RE.fullmatch(v) is None:
            return "/"
        sanitized_pairs.append((k, v))
    return f"{parsed.path}?{urlencode(sanitized_pairs)}"


class NonceStore:
    """Thread-safe single-use 30-second nonce store for browser session bootstrap."""

    def __init__(self, *, ttl_seconds: int = NONCE_TTL_SECONDS) -> None:
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._nonces: dict[str, float] = {}

    def mint(self) -> tuple[str, datetime]:
        now_m = time.monotonic()
        nonce = secrets.token_urlsafe(24)
        expires_at = datetime.now(UTC) + timedelta(seconds=self._ttl)
        with self._lock:
            self._prune(now_m)
            self._nonces[nonce] = now_m + self._ttl
        return nonce, expires_at

    def consume(self, nonce: str) -> bool:
        now_m = time.monotonic()
        with self._lock:
            self._prune(now_m)
            exp = self._nonces.pop(nonce, None)
            return exp is not None and exp >= now_m

    def _prune(self, now_m: float) -> None:
        expired = [k for k, exp in self._nonces.items() if exp < now_m]
        for k in expired:
            del self._nonces[k]


@dataclass(frozen=True)
class ThreadCareBinding:
    """In-memory binding between a conversation thread and its reviewed/surfaced care item."""

    item_id: str
    reading_id: str | None = None


@dataclass
class DahriAppState:
    """Shared dependency container mounted on `app.state.dahri`."""

    config: DahriConfig
    db: Database
    platform: PlatformAdapter
    inference: InferenceAdapter
    policy: PolicyBroker
    ledger: TransactionalLedger
    memory_port: MemoryRulePort
    orchestrator: W1StewardOrchestrator
    index: HybridKnowledgeIndex
    mole_adapter: MoleDiagnosticAdapter
    auditor: SabotageAuditor
    broadcaster: SseBroadcaster
    debug_logger: DebugActivityLogger
    model_manager: LocalModelManager
    apple_chat: AppleChat
    session_token: str
    scorecard_path: Path
    steward_service: StewardService
    maintenance_plans: MaintenancePlanStore
    handle_guard: ActiveHandleGuard
    trash_sentinel: TrashSentinelTracker | None = None
    maintenance_locks: dict[str, threading.Lock] = field(
        default_factory=lambda: {
            "status": threading.Lock(),
            "clean": threading.Lock(),
            "purge": threading.Lock(),
            "installer": threading.Lock(),
            "uninstall": threading.Lock(),
            "optimize": threading.Lock(),
            "slim": threading.Lock(),
            "ai_weights": threading.Lock(),
        }
    )
    device_readings: dict[str, DeviceReading] = field(default_factory=dict)
    thread_care_items: dict[str, ThreadCareBinding] = field(default_factory=dict)
    nonce_store: NonceStore = field(default_factory=NonceStore)
    allowed_origins: frozenset[str] = DEFAULT_ALLOWED_ORIGINS
    watcher_reload_event: asyncio.Event = field(default_factory=asyncio.Event)
    steward_reload_event: asyncio.Event = field(default_factory=asyncio.Event)
    steward_settings_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    preview_semaphore: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    sample_seed_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def remember_thread_care(
        self, thread_id: str, item_id: str, *, reading_id: str | None = None
    ) -> None:
        """Bind a care item to a conversation thread in daemon memory (max 64, FIFO eviction)."""
        existing = self.thread_care_items.get(thread_id)
        effective_reading_id = reading_id
        if effective_reading_id is None and existing is not None and existing.item_id == item_id:
            effective_reading_id = existing.reading_id
        if thread_id in self.thread_care_items:
            del self.thread_care_items[thread_id]
        elif len(self.thread_care_items) >= 64:
            self.thread_care_items.pop(next(iter(self.thread_care_items)))
        self.thread_care_items[thread_id] = ThreadCareBinding(
            item_id=item_id, reading_id=effective_reading_id
        )

    def thread_care_item_id(self, thread_id: str) -> str | None:
        binding = self.thread_care_items.get(thread_id)
        return binding.item_id if binding is not None else None

    def verify_reading_proposal(
        self, *, thread_id: str | None, reading_id: str, item_id: str
    ) -> bool:
        """Verify that reading_id belongs to thread_id (when supplied) and surfaced item_id."""
        reading = self.device_readings.get(reading_id)
        if reading is None:
            return False
        if thread_id is not None and reading.thread != thread_id:
            return False
        return reading.proposal_id == item_id

    def apply_config(self, new_cfg: DahriConfig) -> None:
        """Propagate updated DahriConfig to all live holders and wake FSEvents/Steward loops."""
        if new_cfg.conversation_provider != self.config.conversation_provider:
            self.apple_chat.discard()
        self.config = new_cfg
        self.policy.config = new_cfg
        self.ledger.config = new_cfg
        self.orchestrator.config = new_cfg
        self.orchestrator.cascade._config = new_cfg
        self.index.config = new_cfg
        self.mole_adapter.config = new_cfg
        self.auditor._config = new_cfg
        if hasattr(self.inference, "_config"):
            self.inference._config = new_cfg
        if hasattr(self.platform, "config"):
            self.platform.config = new_cfg
        self.steward_service.apply_config(new_cfg)
        self.watcher_reload_event.set()
        self.steward_reload_event.set()


def _write_session_file_0600(
    session_path: Path,
    *,
    token: str,
    host: str = "127.0.0.1",
    port: int = 47821,
) -> None:
    """Atomically write $DAHRI_DATA_DIR/run/session.json with strict 0600 permissions."""
    session_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(session_path.parent, 0o700)
    payload = json.dumps(
        {
            "token": token,
            "host": host,
            "port": port,
            "created_at": datetime.now(UTC).isoformat(),
        },
        ensure_ascii=False,
        indent=2,
    )
    fd, tmp_name = tempfile.mkstemp(dir=str(session_path.parent), prefix=".session-")
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_name, session_path)
        os.chmod(session_path, 0o600)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def get_app_state(request: Request) -> DahriAppState:
    state: DahriAppState = request.app.state.dahri
    return state


def _extract_bearer_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return None


AppStateDep = Annotated[DahriAppState, Depends(get_app_state)]


def require_bearer_only(
    request: Request,
    state: AppStateDep,
) -> DahriAppState:
    """Strict Bearer-only dependency for POST /api/v1/auth/nonce."""
    bearer = _extract_bearer_token(request)
    if not bearer or not secrets.compare_digest(bearer, state.session_token):
        raise UnauthorizedError("Valid Bearer session token required")
    return state


def require_auth(
    request: Request,
    state: AppStateDep,
) -> DahriAppState:
    """Authenticate via HttpOnly cookie OR Bearer token + enforce Origin & X-Dahri-CSRF on mutations (T33)."""
    bearer = _extract_bearer_token(request)
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)

    bearer_valid = bool(bearer and secrets.compare_digest(bearer, state.session_token))
    cookie_valid = bool(cookie_token and secrets.compare_digest(cookie_token, state.session_token))

    if not (bearer_valid or cookie_valid):
        raise UnauthorizedError("Missing or invalid Dahri session credentials")

    if request.method.upper() in MUTATING_METHODS:
        origin = request.headers.get("origin")
        csrf = request.headers.get("x-dahri-csrf")
        if cookie_valid and not bearer_valid:
            if not origin or origin not in state.allowed_origins:
                raise CsrfOrOriginForbiddenError(
                    f"Blocked mutating request from disallowed Origin: {origin!r}",
                    param="Origin",
                )
            if csrf != "1":
                raise CsrfOrOriginForbiddenError(
                    "Missing required `X-Dahri-CSRF: 1` header on cookie-authenticated mutation",
                    param="X-Dahri-CSRF",
                )
        elif origin is not None and origin not in state.allowed_origins:
            raise CsrfOrOriginForbiddenError(
                f"Blocked cross-origin mutating request from Origin: {origin!r}",
                param="Origin",
            )

    return state


def _default_ui_dist_dir() -> Path:
    repo_root = Path(__file__).resolve().parents[5]
    return repo_root / "packages" / "dahri-ui" / "dist"


def _default_scorecard_path() -> Path:
    repo_root = Path(__file__).resolve().parents[5]
    return repo_root / "evals" / "results" / "latest_eval.json"


logger = logging.getLogger(__name__)
WATCH_SCAN_EXTS: frozenset[str] = ALL_SCAN_EXTS


def _is_dir_readable(path: Path) -> bool:
    """Probe directory readability without mutating (blocks `~/.Trash` without FDA)."""
    try:
        if not path.is_dir():
            return False
        with os.scandir(path) as it:
            next(it, None)
        return True
    except OSError:
        return False


async def _run_fsevents_watcher(
    state: DahriAppState,
    *,
    debounce_s: float = 0.8,
    app_watch_roots_override: list[Path] | None = None,
    trash_watch_root_override: Path | None = None,
) -> None:
    """Background FSEvents watcher: W1 coalescer + Trash Sentinel `/Applications` & opt-in `~/.Trash`."""
    seen_versions: dict[tuple[int, int], float] = {}

    def _collect_eligible(
        paths: list[Path], config: DahriConfig
    ) -> list[tuple[Path, tuple[int, int]]]:
        managed_roots = [r.expanduser().resolve() for r in config.w1_managed_roots]
        candidates = collect_eligible_scan_paths(
            paths,
            max_files=256,
            sacred_fences=config.sacred_fences,
            config=config,
        )
        versions: list[tuple[Path, tuple[int, int]]] = []
        for p in candidates:
            if not any(p.is_relative_to(root) for root in managed_roots):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            versions.append((p, (st.st_ino, st.st_mtime_ns)))
        return versions

    async def _flush_coalescer() -> None:
        events = state.orchestrator.watch_coalescer.drain_events()
        dirty_roots = state.orchestrator.watch_coalescer.drain_dirty_roots()
        candidate_paths: list[Path] = [Path(ev.path) for ev in events if ev.kind != "rescan_required"]
        for ev in events:
            if ev.kind == "rescan_required":
                dirty_roots.append(ev.path)
        for root_str in dirty_roots:
            candidate_paths.append(Path(root_str))

        # A slow directory or a macOS access prompt must not stall the menu bar API.
        config = state.config
        versions = await asyncio.to_thread(_collect_eligible, candidate_paths, config)
        if config is not state.config:
            return

        eligible: list[Path] = []
        for p, sig in versions:
            if sig in seen_versions:
                continue
            seen_versions[sig] = time.monotonic()
            if len(seen_versions) > 1024:
                oldest = sorted(seen_versions.items(), key=lambda kv: kv[1])[:256]
                for k, _ in oldest:
                    seen_versions.pop(k, None)
            eligible.append(p)

        if not eligible:
            # Support InMemoryFakePlatformAdapter paths not on disk
            for p in candidate_paths:
                if not allowed_capture_scope(p, state.config):
                    continue
                if p.suffix.lower() in WATCH_SCAN_EXTS and not p.name.startswith(".") and not in_agent_data(p):
                    try:
                        anchor = state.platform.stat_identity(p)
                    except Exception:
                        continue
                    sig = (int(anchor.inode), int(anchor.mtime_ns))
                    if sig not in seen_versions:
                        seen_versions[sig] = time.monotonic()
                        eligible.append(p)

        if not eligible:
            return
        try:
            result = await state.orchestrator.scan_new_files(eligible, trigger_kind="fsevents")
            if result is None or isinstance(result, IndexedOnlyResult):
                return
            for obs in result.observations:
                await asyncio.to_thread(state.index.upsert_observation, obs)
            state.broadcaster.publish(
                "batch_staged",
                run_id=result.run_id,
                data={
                    "batch_id": result.batch_id,
                    "plan_id": result.plan.plan_id,
                    "status": result.status,
                    "action_count": len(result.plan.actions),
                    "trigger": "fsevents",
                },
            )
        except Exception as exc:  # pragma: no cover - defensive background guard
            logger.warning("FSEvents watcher staging skipped due to error: %s", exc)

    async def _sleep_or_reload(delay_s: float) -> bool:
        if state.watcher_reload_event.is_set():
            state.watcher_reload_event.clear()
            return True
        sleep_task = asyncio.create_task(asyncio.sleep(delay_s))
        reload_task = asyncio.create_task(state.watcher_reload_event.wait())
        done, pending = await asyncio.wait(
            {sleep_task, reload_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for p_task in pending:
            p_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await p_task
        if reload_task in done:
            state.watcher_reload_event.clear()
            return True
        return False

    while True:
        state.watcher_reload_event.clear()
        roots = [
            r.expanduser()
            for r in state.config.w1_managed_roots
            if not paused_managed_path(r.expanduser(), state.config)
        ]
        existing_roots = [r for r in roots if r.is_dir()]
        watch_targets = existing_roots if existing_roots else roots

        apps_roots: list[Path] = []
        trash_roots: list[Path] = []
        sentinel_active = (
            state.trash_sentinel is not None
            and state.config.steward.enabled
            and state.config.steward.trash_sentinel_enabled
        )
        if sentinel_active:
            candidate_apps = (
                [Path(p).expanduser() for p in app_watch_roots_override]
                if app_watch_roots_override is not None
                else [Path("/Applications"), Path.home() / "Applications"]
            )
            if isinstance(state.platform, MacOSPlatformAdapter):
                apps_roots = [r for r in candidate_apps if r.is_dir()]
            else:
                apps_roots = [r for r in candidate_apps if r.is_dir()] or candidate_apps
            if state.config.steward.trash_sentinel_watch_trash:
                candidate_trash = (
                    trash_watch_root_override.expanduser()
                    if trash_watch_root_override is not None
                    else (Path.home() / ".Trash")
                )
                if _is_dir_readable(candidate_trash):
                    trash_roots = [candidate_trash]
                else:
                    state.steward_service.log(
                        "WARNING",
                        "trash_sentinel_trash_unavailable",
                        "Skipped ~/.Trash watch: Full Disk Access not granted",
                        fields={"decision": "ignored", "reason_code": "trash_eperm", "subject_hash": "trash"},
                    )
            assert state.trash_sentinel is not None
            if not state.trash_sentinel.baseline_initialized:
                await asyncio.to_thread(state.trash_sentinel.refresh_baseline)

        if not watch_targets and not apps_roots and not trash_roots:
            await _sleep_or_reload(5.0)
            continue
        if isinstance(state.platform, MacOSPlatformAdapter) and not existing_roots and not apps_roots and not trash_roots:
            await _sleep_or_reload(5.0)
            continue

        stream = state.platform.watch_roots(
            watch_targets if (existing_roots or not isinstance(state.platform, MacOSPlatformAdapter)) else [],
            apps_roots=apps_roots,
            trash_roots=trash_roots,
        )

        async def _next_event(it: AsyncIterator[Any]) -> Any:
            return await anext(it)

        try:
            while True:
                next_task: asyncio.Task[Any] = asyncio.create_task(_next_event(stream))
                reload_task: asyncio.Task[bool] = asyncio.create_task(
                    state.watcher_reload_event.wait()
                )
                done, pending = await asyncio.wait(
                    {next_task, reload_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for p_task in pending:
                    p_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await p_task

                if reload_task in done:
                    state.watcher_reload_event.clear()
                    break

                try:
                    ev = next_task.result()
                except StopAsyncIteration:
                    await _sleep_or_reload(0.2)
                    break

                if ev.stream_tag in ("apps", "trash"):
                    if state.trash_sentinel is not None and state.config.steward.trash_sentinel_enabled:
                        state.trash_sentinel.enqueue_event(ev)
                    continue

                if not watch_targets:
                    continue
                root_key = str(watch_targets[0])
                state.orchestrator.watch_coalescer.enqueue(ev, root=root_key)
                if debounce_s > 0 and await _sleep_or_reload(debounce_s):
                    await _flush_coalescer()
                    break
                await _flush_coalescer()
        except asyncio.CancelledError:
            if state.trash_sentinel is not None:
                state.trash_sentinel.shutdown()
            raise
        except Exception as exc:  # pragma: no cover - defensive reconnect guard
            logger.warning("FSEvents watcher stream interrupted: %s", exc)
            await _sleep_or_reload(2.0)
        finally:
            aclose = getattr(stream, "aclose", None)
            if callable(aclose):
                with contextlib.suppress(Exception):
                    await aclose()


def create_app(
    *,
    config: DahriConfig | None = None,
    db: Database | None = None,
    platform: PlatformAdapter | None = None,
    inference: InferenceAdapter | None = None,
    memory_port: MemoryRulePort | None = None,
    policy: PolicyBroker | None = None,
    ledger: TransactionalLedger | None = None,
    orchestrator: W1StewardOrchestrator | None = None,
    index: HybridKnowledgeIndex | None = None,
    mole_adapter: MoleDiagnosticAdapter | None = None,
    auditor: SabotageAuditor | None = None,
    broadcaster: SseBroadcaster | None = None,
    debug_logger: DebugActivityLogger | None = None,
    model_manager: LocalModelManager | None = None,
    log_level: DebugLogLevel | None = None,
    ui_dist_dir: Path | None = None,
    scorecard_path: Path | None = None,
    session_token: str | None = None,
    allowed_origins: set[str] | frozenset[str] | None = None,
    enable_watcher: bool = False,
    enable_steward: bool = False,
    steward_service: StewardService | None = None,
    watcher_debounce_s: float = 0.8,
    host: str = "127.0.0.1",
    port: int = 47821,
) -> FastAPI:
    """Create configured FastAPI loopback app with 0600 session.json, CSP, auth, SSE, and W1/W2/W3 routes."""
    cfg = config or load_config()
    cfg.ensure_data_dirs()

    database = db or Database(cfg.db_path)
    database.apply_migrations()

    sse_bus = broadcaster or SseBroadcaster(maxlen=256)
    dbg_logger = debug_logger or DebugActivityLogger(
        log_path=cfg.debug_log_path,
        broadcaster=sse_bus,
        level=log_level,
    )
    mgr = model_manager or LocalModelManager(
        broadcaster=sse_bus,
        debug_logger=dbg_logger,
        exclude_port=port,
    )

    plat: PlatformAdapter = platform or MacOSPlatformAdapter(config=cfg)
    inf: InferenceAdapter = inference or LocalQwenInferenceAdapter(
        config=cfg,
        debug_logger=dbg_logger,
        probe_host=plat.probe_host_governor,
    )
    mem: MemoryRulePort = memory_port or SqliteMemoryRuleEngine(database)
    pol = policy or PolicyBroker(platform=plat, config=cfg)
    led = ledger or TransactionalLedger(db=database, platform=plat, policy=pol, config=cfg)
    orch = orchestrator or W1StewardOrchestrator(
        config=cfg,
        db=database,
        platform=plat,
        inference=inf,
        policy=pol,
        ledger=led,
        memory_rule=mem,
        debug_logger=dbg_logger,
    )
    hybrid_index = index or HybridKnowledgeIndex(
        db=database,
        inference=inf,
        config=cfg,
        platform=plat,
    )
    mole = mole_adapter or MoleDiagnosticAdapter(
        platform=plat,
        db=database,
        config=cfg,
    )
    sabotage_auditor = auditor or SabotageAuditor(config=cfg)
    resolved_scorecard = scorecard_path if scorecard_path is not None else _default_scorecard_path()

    token = session_token or secrets.token_urlsafe(32)
    _write_session_file_0600(cfg.session_path, token=token, host=host, port=port)

    origins = frozenset(
        allowed_origins
        if allowed_origins is not None
        else {
            *DEFAULT_ALLOWED_ORIGINS,
            f"http://{host}:{port}",
            f"http://localhost:{port}",
        }
    )

    trash_sentinel: TrashSentinelTracker | None = None
    if steward_service is None:
        store = SqliteStewardStore(database)
        runner = RealCommandRunner()
        sampler = SubjectSampler(runner=runner, platform=plat, fences=cfg.sacred_fences)

        def sample_for_recipe(subject_id: str) -> RawSample | None:
            for subject in sampler.list_subjects(pol.config):
                if subject.subject_id == subject_id:
                    point = sampler.sample_subject(subject, timeout_s=3.0)
                    store.record_samples([point])
                    return point
            return None

        personal_obs = PersonalObservations(database, platform=plat, runner=runner)
        steward_service = StewardService(
            config=cfg,
            store=store,
            sampler=sampler,
            evaluator=StewardInsightEvaluator(),
            personal=personal_obs,
            executor=RecipeExecutor(
                store=store, policy=pol, ledger=led, platform=plat,
                runner=runner, sample_subject=sample_for_recipe,
            ),
            broadcaster=sse_bus,
            debug_logger=dbg_logger,
        )
        trash_sentinel = TrashSentinelTracker(
            db=database,
            runner=runner,
            log_fn=steward_service.log,
            on_change=lambda: asyncio.to_thread(steward_service.observe_app_remnants),
        )
        personal_obs.trash_sentinel = trash_sentinel
    elif steward_service.personal is not None:
        if steward_service.personal.trash_sentinel is None:
            trash_sentinel = TrashSentinelTracker(
                db=database,
                runner=RealCommandRunner(),
                log_fn=steward_service.log,
                on_change=lambda: asyncio.to_thread(steward_service.observe_app_remnants),
            )
            steward_service.personal.trash_sentinel = trash_sentinel
        else:
            trash_sentinel = steward_service.personal.trash_sentinel

    state = DahriAppState(
        config=cfg,
        db=database,
        platform=plat,
        inference=inf,
        policy=pol,
        ledger=led,
        memory_port=mem,
        orchestrator=orch,
        index=hybrid_index,
        mole_adapter=mole,
        auditor=sabotage_auditor,
        broadcaster=sse_bus,
        debug_logger=dbg_logger,
        model_manager=mgr,
        apple_chat=AppleChat(plat.helper_bin if isinstance(plat, MacOSPlatformAdapter) else None),
        session_token=token,
        scorecard_path=resolved_scorecard,
        allowed_origins=origins,
        steward_service=steward_service,
        maintenance_plans=MaintenancePlanStore(database),
        handle_guard=ActiveHandleGuard(),
        trash_sentinel=trash_sentinel,
    )
    if getattr(steward_service, "pressure_tick_fn", None) is None and hasattr(
        steward_service, "set_pressure_probe"
    ):
        steward_service.set_pressure_probe(
            lambda: probe_background_memory_pressure(state),
            has_critical_streak_fn=lambda: _monitor_for_state(
                state
            ).memory_pressure_watcher.has_critical_streak(),
        )

    from dahri_core.care.service import MacCare

    care = MacCare(state)
    owns_platform = platform is None

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await asyncio.to_thread(state.ledger.reconcile_on_startup)
        service = state.steward_service
        await asyncio.to_thread(service.store.reconcile_stale_cleanup_runs, service.clock.now())
        await asyncio.to_thread(care.recover)
        if state.trash_sentinel is not None:
            await asyncio.to_thread(state.trash_sentinel.reconcile_active)
            if enable_steward and service.steward_config.enabled and service.steward_config.trash_sentinel_enabled:
                await asyncio.to_thread(service.observe_app_remnants)

        async def scheduled_tick() -> None:
            if await service.run_tick():
                await care.check(scheduled=True)

        scheduler = StewardScheduler(
            scheduled_tick, reload_event=state.steward_reload_event,
            clock=service.clock, is_enabled=lambda: service.steward_config.enabled,
        )
        if enable_steward:
            service.mark_scheduler_running(True)
            scheduler.start()
        state.debug_logger.emit(
            level="INFO",
            subsystem="daemon",
            event="startup",
            message=f"Dahri daemon ready on {host}:{port} (level={state.debug_logger.level})",
            fields={"host": host, "port": port, "log_level": state.debug_logger.level},
        )
        watcher_task: asyncio.Task[None] | None = None
        if enable_watcher:
            watcher_task = asyncio.create_task(
                _run_fsevents_watcher(state, debounce_s=watcher_debounce_s),
                name="dahri-fsevents-watcher",
            )
        try:
            yield
        finally:
            service.shutdown()
            if enable_steward:
                await scheduler.stop()
                service.mark_scheduler_running(False)
            state.apple_chat.discard()
            await state.model_manager.aclose()
            if watcher_task is not None:
                watcher_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await watcher_task
            if owns_platform and isinstance(plat, MacOSPlatformAdapter):
                plat.close()

    app = FastAPI(
        title="Dahri Loopback Control Center API",
        version="0.1.0",
        docs_url="/api/docs",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    app.state.dahri = state
    app.state.care = care

    # --- Strict Offline CSP & Path-Only Debug Activity Middleware ---
    @app.middleware("http")
    async def add_csp_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        t0 = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        response.headers.setdefault("Content-Security-Policy", CSP_HEADER_VALUE)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")

        path = request.url.path
        if path.startswith("/api/"):
            is_debug_route = path.startswith("/api/v1/debug/")
            is_steward_poll = path in (
                "/api/v1/steward/notifications/pending",
                "/api/v1/steward/status",
            )
            is_noisy = (
                is_debug_route
                or is_steward_poll
                or path == "/api/v1/health"
                or path == "/api/v1/events"
            )
            level: DebugLogLevel
            if response.status_code >= 500:
                level = "ERROR"
            elif response.status_code >= 400 and not is_noisy:
                level = "WARNING"
            elif is_noisy:
                level = "DEBUG"
            else:
                level = "INFO"
            state.debug_logger.emit(
                level=level,
                subsystem="http",
                event="api_request",
                message=f"{request.method} {path} -> {response.status_code}",
                duration_ms=elapsed_ms,
                fields={
                    "method": request.method,
                    "path": path,
                    "status_code": response.status_code,
                },
                emit_sse=(not is_debug_route and not is_steward_poll),
            )
        return response

    # --- Canonical 11-Code ApiError Exception Handlers ---
    @app.exception_handler(DahriError)
    async def handle_dahri_error(_request: Request, exc: DahriError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content=exc.to_api_error().model_dump(mode="json"),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        err = ValidationDahriError(
            "Request schema validation failed",
            details={"errors": [{k: e[k] for k in ("type", "loc", "msg") if k in e} for e in exc.errors()]},
        )
        return JSONResponse(
            status_code=400,
            content=err.to_api_error().model_dump(mode="json"),
        )

    @app.exception_handler(PydanticValidationError)
    async def handle_pydantic_validation_error(
        _request: Request, exc: PydanticValidationError
    ) -> JSONResponse:
        err = ValidationDahriError(
            "Domain schema validation failed",
            details={"errors": [{k: e[k] for k in ("type", "loc", "msg") if k in e} for e in exc.errors()]},
        )
        return JSONResponse(
            status_code=400,
            content=err.to_api_error().model_dump(mode="json"),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(_request: Request, exc: HTTPException) -> JSONResponse:
        detail_str = str(exc.detail)
        mapped: DahriError
        if exc.status_code == 401:
            mapped = UnauthorizedError(detail_str)
        elif exc.status_code == 403:
            mapped = PolicyDeniedError(detail_str)
        elif exc.status_code == 404:
            mapped = ValidationDahriError(detail_str, details={"subcode": SUBCODE_NOT_FOUND})
            mapped.http_status = 404
        else:
            mapped = InternalDahriError(detail_str)
            mapped.http_status = exc.status_code
        return JSONResponse(
            status_code=mapped.http_status,
            content=mapped.to_api_error().model_dump(mode="json"),
        )

    @app.exception_handler(Exception)
    async def handle_unhandled_exception(_request: Request, exc: Exception) -> JSONResponse:
        err = InternalDahriError(f"Unhandled internal error: {type(exc).__name__}")
        return JSONResponse(
            status_code=500,
            content=err.to_api_error().model_dump(mode="json"),
        )

    # --- Auth Bootstrap Endpoints ---
    @app.post("/api/v1/auth/nonce")
    async def mint_auth_nonce(
        app_state: Annotated[DahriAppState, Depends(require_bearer_only)],
    ) -> dict[str, object]:
        nonce, expires_at = app_state.nonce_store.mint()
        return {
            "nonce": nonce,
            "expires_in_sec": NONCE_TTL_SECONDS,
            "expires_at": expires_at.isoformat(),
        }

    @app.get("/api/v1/auth/bootstrap")
    async def bootstrap_browser_session(
        nonce: str,
        app_state: AppStateDep,
        next_path: Annotated[str | None, Query(alias="next")] = None,
    ) -> RedirectResponse:
        if not nonce or not app_state.nonce_store.consume(nonce):
            raise UnauthorizedError("Invalid, expired, or already-used bootstrap nonce")
        target_url = _sanitize_bootstrap_next(next_path)
        resp = RedirectResponse(url=target_url, status_code=302)
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=app_state.session_token,
            httponly=True,
            samesite="strict",
            path="/",
            secure=False,
        )
        return resp

    # --- Mount W1, Governance, Models/Debug & Proactive Steward Routes ---
    from dahri_core.api.routes_cache_followup import router as cache_followup_router
    from dahri_core.api.routes_care import router as care_router
    from dahri_core.api.routes_conversation import router as conversation_router
    from dahri_core.api.routes_developer_activity import router as developer_activity_router
    from dahri_core.api.routes_governance import router as governance_router
    from dahri_core.api.routes_maintenance import router as maintenance_router
    from dahri_core.api.routes_models_debug import router as models_debug_router
    from dahri_core.api.routes_selection import router as selection_router
    from dahri_core.api.routes_steward import router as steward_router
    from dahri_core.api.routes_w1 import router as w1_router
    from dahri_core.api.routes_w2_w3 import router as w2_w3_router

    app.include_router(w1_router)
    app.include_router(governance_router)
    app.include_router(maintenance_router)
    app.include_router(models_debug_router)
    app.include_router(steward_router)
    app.include_router(cache_followup_router)
    app.include_router(care_router)
    app.include_router(developer_activity_router)
    app.include_router(conversation_router)
    app.include_router(selection_router)
    app.include_router(w2_w3_router)

    # --- Static React 19 UI + SPA Fallback ---
    dist_dir = ui_dist_dir if ui_dist_dir is not None else _default_ui_dist_dir()
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="dahri-ui-assets")

    @app.get("/", include_in_schema=False)
    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str = "") -> Response:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail=f"API route not found: /{full_path}")
        if dist_dir.is_dir():
            resolved_dist = dist_dir.resolve()
            candidate = (resolved_dist / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(resolved_dist):
                return FileResponse(candidate)
            index_html = resolved_dist / "index.html"
            if index_html.is_file():
                return FileResponse(index_html)
        return HTMLResponse(
            "<!doctype html><html><head><title>Dahri Control Center</title></head>"
            "<body><h1>Dahri Loopback API Active</h1>"
            "<p>Build packages/dahri-ui to enable the React 19 Control Center.</p></body></html>"
        )

    return app


__all__ = [
    "CSP_HEADER_VALUE",
    "DEFAULT_ALLOWED_ORIGINS",
    "DahriAppState",
    "NONCE_TTL_SECONDS",
    "NonceStore",
    "SESSION_COOKIE_NAME",
    "create_app",
    "get_app_state",
    "require_auth",
    "require_bearer_only",
]
