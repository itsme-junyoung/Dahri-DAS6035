"""Wave 1D tests: StewardService (fake Ports), 18 HTTP routes, `dahri steward` CLI, logs/serve flags & MCP trends."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from dahri_core.api.app import create_app
from dahri_core.api.sse import SseBroadcaster
from dahri_core.cli import cmd_serve_ui, cmd_steward
from dahri_core.cli.main import app as cli_app
from dahri_core.config import DahriConfig, load_config
from dahri_core.db.connection import Database
from dahri_core.errors import (
    SUBCODE_INSIGHT_ACTION_INVALID,
    SUBCODE_RECIPE_UNAVAILABLE,
    SUBCODE_STEWARD_BUSY,
    BatchAlreadyCommittingError,
    ValidationDahriError,
)
from dahri_core.mcp.server import ReadOnlyMcpService
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ChildSizeEntry,
    CleanupRecipePreview,
    CleanupRecipePreviewRequest,
    CleanupRecipeRunRequest,
    CleanupRunRecord,
    InsightPayload,
    SampleDetailPayload,
    StewardConfig,
    StewardInsightItem,
)
from dahri_core.steward.budget import StewardInsightEvaluator
from dahri_core.steward.contracts import (
    FakeClock,
    InsightEvaluatorPort,
    RawSample,
    RecipeExecutorPort,
    StewardStore,
    SubjectSamplerPort,
    WatchSubjectDef,
    new_insight_id,
    parse_utc_iso,
    to_utc_iso,
)
from dahri_core.steward.copy_ko import project_insight_item
from dahri_core.steward.service import (
    DEMO_SCENARIOS,
    MEM_DISK_FULL_ID,
    SIMULATE_SCENARIOS,
    SYNTHETIC_SUBJECTS,
    StewardService,
    build_scenario_samples,
    compute_subject_trend,
    in_quiet_hours,
    local_midnight_utc,
)
from dahri_core.steward.store import SqliteStewardStore

GIB = 1024**3
MIB = 1024**2
KST = timezone(timedelta(hours=9))
NOW_LOCAL = datetime(2026, 12, 11, 12, 0, tzinfo=KST)  # outside default quiet hours 22:00-09:00
TOKEN = "steward-token-1d"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


# --- Fakes for Wave 1A / 1B / 1C Ports (Waves built in parallel; never imported) ---


def _def(sid: str, *, parent: str | None = "volume:root", path: Path | None = None) -> WatchSubjectDef:
    return WatchSubjectDef(
        subject_id=sid,
        label_ko=sid,
        kind="volume" if sid.startswith("volume:") else ("app" if sid.startswith("app:") else "path"),
        path=path,
        parent_subject_id=parent if not sid.startswith("volume:") else None,
        recipe_ids=("docker_builder_prune",) if sid == "app:docker" else (),
        interval_minutes=30,
    )


class FakeSampler:
    def __init__(self, subjects: Sequence[WatchSubjectDef]) -> None:
        self.subjects = list(subjects)
        self.next_samples: list[RawSample] = []
        self.calls: list[dict[str, Any]] = []
        self.block: threading.Event | None = None
        self.started = threading.Event()
        self.raise_exc: Exception | None = None
        self.low_power = True

    def list_subjects(self, config: DahriConfig) -> list[WatchSubjectDef]:
        _ = config
        return list(self.subjects)

    def sample_due(
        self,
        config: DahriConfig,
        *,
        now_utc: datetime,
        last_sampled_by_subject: Mapping[str, datetime],
        force: bool = False,
        stop_event: threading.Event | None = None,
        deadline_s: float = 25.0,
    ) -> list[RawSample]:
        _ = (config, deadline_s)
        self.calls.append(
            {"now_utc": now_utc, "last": dict(last_sampled_by_subject), "force": force, "stop": stop_event}
        )
        self.started.set()
        if self.block is not None:
            self.block.wait(timeout=5)
        if self.raise_exc is not None:
            raise self.raise_exc
        out, self.next_samples = self.next_samples, []
        return out

    def sample_subject(
        self,
        subject: WatchSubjectDef,
        *,
        timeout_s: float = 8.0,
        stop_event: threading.Event | None = None,
    ) -> RawSample:  # pragma: no cover - not used by StewardService
        raise NotImplementedError

    def is_low_power_mode(self) -> bool:
        return self.low_power


class FakeEvaluator:
    """Mimics Wave 1B: persists an insight and its delivery row; records every call."""

    def __init__(self, *, emit: bool = True) -> None:
        self.emit = emit
        self.eval_calls: list[dict[str, Any]] = []
        self.maintain_calls: list[dict[str, Any]] = []

    def evaluate_after_sample(
        self,
        store: StewardStore,
        subjects: Sequence[WatchSubjectDef],
        config: StewardConfig,
        now_local: datetime,
        *,
        is_synthetic: bool = False,
        bypass_budget: bool = False,
    ) -> list[StewardInsightItem]:
        self.eval_calls.append(
            {
                "subjects": [s.subject_id for s in subjects],
                "config": config,
                "is_synthetic": is_synthetic,
                "bypass_budget": bypass_budget,
            }
        )
        if not self.emit:
            return []
        sid = "path:xcode_derived_data" if is_synthetic else subjects[0].subject_id
        item = _insight(sid, kind="growth_spike", created=now_local, is_synthetic=is_synthetic)
        fp = f"{'syn:' if is_synthetic else ''}growth_spike:{sid}:24h:{now_local:%Y-%m-%d}"
        if not store.upsert_insight(item, fingerprint=fp):
            return []
        store.create_pending_delivery("INSIGHT", [item.id], is_synthetic, now_local.astimezone(UTC))
        return [item]

    def maintain_deliveries(
        self,
        store: StewardStore,
        config: StewardConfig,
        now_local: datetime,
        *,
        is_synthetic: bool = False,
    ) -> int:
        _ = (store, config)
        self.maintain_calls.append({"now_local": now_local, "is_synthetic": is_synthetic})
        return 0


class FakeExecutor:
    def __init__(self) -> None:
        self.preview_calls: list[tuple[str, CleanupRecipePreviewRequest]] = []
        self.run_calls: list[tuple[str, CleanupRecipeRunRequest]] = []

    async def preview(self, recipe_id: str, req: CleanupRecipePreviewRequest) -> CleanupRecipePreview:
        self.preview_calls.append((recipe_id, req))
        if recipe_id not in ("docker_builder_prune", "path_quarantine"):
            from dahri_core.errors import PolicyDeniedError

            raise PolicyDeniedError("not allowlisted", details={"subcode": "E_RECIPE_NOT_ALLOWLISTED"})
        return CleanupRecipePreview(
            recipe_id="docker_builder_prune",
            label_ko="Docker 빌드 캐시 정리",
            reversible=False,
            reversibility_note_ko="바로 지워져서 되돌릴 수 없어요.",
            estimated_reclaim_bytes=3 * GIB,
            preview_summary_ko="약 3.0 GB를 비울 수 있어요.",
            preview_hash="ph-1",
            nonce="nonce-1",
            nonce_expires_at=to_utc_iso(NOW_LOCAL + timedelta(minutes=5)),
        )

    async def run(self, recipe_id: str, req: CleanupRecipeRunRequest) -> CleanupRunRecord:
        self.run_calls.append((recipe_id, req))
        return CleanupRunRecord(
            id="cln-abc",
            recipe_id="docker_builder_prune",
            routine_id=req.routine_id,
            preview_hash=req.preview_hash,
            started_at=to_utc_iso(NOW_LOCAL),
            finished_at=to_utc_iso(NOW_LOCAL),
            exit_code=0,
            bytes_before=10 * GIB,
            bytes_after=7 * GIB,
            reclaimed_bytes=3 * GIB,
            status="succeeded",
        )


class RecordingBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(
        self,
        event_type: str,
        *,
        run_id: str = "system",
        data: dict[str, Any] | None = None,
        ephemeral: bool = False,
    ) -> None:
        _ = (run_id, ephemeral)
        self.events.append((event_type, dict(data or {})))

    def types(self) -> list[str]:
        return [e for e, _ in self.events]


class RecordingLogger:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    def emit(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


def _assert_ports(sampler: SubjectSamplerPort, evaluator: InsightEvaluatorPort, executor: RecipeExecutorPort) -> None:
    assert isinstance(sampler, SubjectSamplerPort)
    assert isinstance(evaluator, InsightEvaluatorPort)
    assert isinstance(executor, RecipeExecutorPort)


# --- Builders ---


def _insight(
    sid: str,
    *,
    kind: Any = "growth_spike",
    created: datetime = NOW_LOCAL,
    is_synthetic: bool = False,
    severity: Any = "info",
    status: Any = "new",
    payload: InsightPayload | None = None,
) -> StewardInsightItem:
    return project_insight_item(
        insight_id=new_insight_id(),
        kind=kind,
        subject_id=sid,
        severity=severity,
        status=status,
        created_at=to_utc_iso(created),
        payload=payload or InsightPayload(window="24h", delta_bytes=6 * GIB, delta_pct=40.0),
        is_synthetic=is_synthetic,
    )


def _sample(
    sid: str,
    hours_ago: float,
    num_bytes: int | None,
    *,
    status: Any = "complete",
    free: int | None = None,
    total: int | None = None,
    children: Sequence[ChildSizeEntry] = (),
) -> RawSample:
    measured = NOW_LOCAL - timedelta(hours=hours_ago)
    return RawSample(
        id=f"smp-{sid.replace(':', '-')}-{hours_ago}",
        subject_id=sid,
        measured_at=to_utc_iso(measured),
        bytes=num_bytes,
        status=status,
        method="statvfs" if sid == "volume:root" else "path_walk",
        detail=SampleDetailPayload(free_bytes=free, total_bytes=total, top_children=list(children)),
    )


class Harness:
    def __init__(self, tmp_path: Path, *, wire: bool = True) -> None:
        self.cfg = DahriConfig(data_dir=tmp_path / "dahri-home")
        self.cfg.ensure_data_dirs()
        self.db = Database(self.cfg.db_path)
        self.db.apply_migrations()
        self.store = SqliteStewardStore(self.db)
        self.clock = FakeClock(NOW_LOCAL)
        self.sampler = FakeSampler(
            [_def("volume:root"), _def("app:docker"), _def("path:xcode_derived_data", path=tmp_path / "dd")]
        )
        self.evaluator = FakeEvaluator()
        self.executor = FakeExecutor()
        self.bus = RecordingBus()
        self.log = RecordingLogger()
        _assert_ports(self.sampler, self.evaluator, self.executor)
        self.svc = StewardService(
            config=self.cfg,
            store=self.store,
            sampler=self.sampler,
            evaluator=self.evaluator,
            executor=self.executor,
            clock=self.clock,
            broadcaster=self.bus,
            debug_logger=self.log,
        )
        self.app: FastAPI = create_app(
            config=self.cfg,
            db=self.db,
            platform=InMemoryFakePlatformAdapter(),
            inference=FakeInferenceAdapter(),
            session_token=TOKEN,
            steward_service=self.svc if wire else None,
        )

    def seed_real(self) -> None:
        self.store.record_samples(
            [
                _sample("volume:root", 30, 400 * GIB, free=100 * GIB, total=500 * GIB),
                _sample("volume:root", 0, 410 * GIB, free=90 * GIB, total=500 * GIB),
                _sample("app:docker", 25, 10 * GIB),
                _sample(
                    "app:docker",
                    0,
                    13 * GIB,
                    children=[ChildSizeEntry(name="buildx", path="/tmp/buildx", bytes=GIB)],
                ),
            ]
        )

    def table_snapshot(self) -> dict[str, list[tuple[Any, ...]]]:
        with self.db.read_connection() as conn:
            return {
                t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()]
                for t in (
                    "steward_notification_deliveries",
                    "steward_insights",
                    "steward_routines",
                    "storage_samples",
                )
            }


# --- 1. All 18 HTTP endpoints end-to-end over fake Ports ---


def test_all_18_steward_endpoints_with_fake_ports(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    h.seed_real()
    churn = _insight(
        "app:docker",
        kind="churn_cycle",
        payload=InsightPayload(interval_days=7, cycle_count=3, typical_peak_bytes=12 * GIB),
    )
    h.store.upsert_insight(churn, fingerprint="churn_cycle:app:docker:2026-12")
    delivery_id = h.store.create_pending_delivery("ROUTINE_OFFER", [churn.id], False, NOW_LOCAL.astimezone(UTC))
    hit: set[tuple[str, str]] = set()

    with TestClient(h.app) as client:

        def call(method: str, path: str, route: str, **kw: Any) -> httpx.Response:
            hit.add((method, route))
            return client.request(method, path, headers=AUTH, **kw)

        st = call("GET", "/api/v1/steward/status", "/status")
        assert st.status_code == 200, st.text
        body = st.json()
        assert body["enabled"] is True and body["watched_subject_count"] == 3
        assert body["unread_insight_count"] == 1 and body["in_quiet_hours"] is False
        assert body["daily_notification_cap"] == 3 and body["degraded_disk_full"] is False

        subs = call("GET", "/api/v1/steward/subjects", "/subjects").json()
        by_id = {s["subject_id"]: s for s in subs}
        assert set(by_id) == {"volume:root", "app:docker", "path:xcode_derived_data"}
        assert by_id["app:docker"]["delta_24h_bytes"] == 3 * GIB
        assert by_id["app:docker"]["delta_24h_pct"] == 30.0
        assert by_id["app:docker"]["recipe_ids"] == ["docker_builder_prune"]
        assert by_id["volume:root"]["latest_bytes"] == 410 * GIB
        assert by_id["path:xcode_derived_data"]["latest_bytes"] is None
        assert all(s["is_synthetic"] is False for s in subs)

        pref = call(
            "PATCH",
            "/api/v1/steward/subjects/path:xcode_derived_data/prefs",
            "/subjects/{subject_id}/prefs",
            json={"muted": True},
        )
        assert pref.status_code == 200 and pref.json()["muted"] is True
        assert call(
            "PATCH",
            "/api/v1/steward/subjects/path:nope/prefs",
            "/subjects/{subject_id}/prefs",
            json={"muted": True},
        ).status_code == 404

        series = call(
            "GET", "/api/v1/steward/subjects/app:docker/series?window=24h", "/subjects/{subject_id}/series"
        ).json()
        assert series["window"] == "24h" and [p["bytes"] for p in series["points"]] == [13 * GIB]
        assert series["top_children"][0]["name"] == "buildx" and series["is_synthetic"] is False

        insights = call("GET", "/api/v1/steward/insights?bucket=active&limit=10", "/insights").json()
        assert [i["id"] for i in insights] == [churn.id]
        assert insights[0]["sparkline_points"]  # real 24h sparkline attached

        pending = call("GET", "/api/v1/steward/notifications/pending", "/notifications/pending").json()
        assert [p["id"] for p in pending] == [delivery_id]
        delivered = call(
            "POST",
            f"/api/v1/steward/notifications/{delivery_id}/delivered",
            "/notifications/{notification_id}/delivered",
        ).json()
        assert delivered["status"] == "delivered" and delivered["marked_insight_ids"] == [churn.id]
        again = client.post(f"/api/v1/steward/notifications/{delivery_id}/delivered", headers=AUTH).json()
        assert again["status"] == "already_delivered"

        acted = call(
            "POST",
            f"/api/v1/steward/insights/{churn.id}/action",
            "/insights/{insight_id}/action",
            json={"action": "accept_routine", "interval_days": 7},
        )
        assert acted.status_code == 200 and acted.json()["status"] == "acted"

        routines = call("GET", "/api/v1/steward/routines", "/routines").json()
        assert len(routines) == 1 and routines[0]["interval_days"] == 7

        created = call(
            "POST",
            "/api/v1/steward/routines",
            "/routines",
            json={"subject_id": "path:xcode_derived_data", "recipe_id": "path_quarantine", "interval_days": 14},
        )
        assert created.status_code == 201
        rid = created.json()["id"]
        upsert_again = client.post(
            "/api/v1/steward/routines",
            headers=AUTH,
            json={"subject_id": "path:xcode_derived_data", "recipe_id": "path_quarantine", "interval_days": 3},
        ).json()
        assert upsert_again["id"] == rid and upsert_again["interval_days"] == 3  # idempotent upsert

        patched = call(
            "PATCH", f"/api/v1/steward/routines/{rid}", "/routines/{routine_id}", json={"enabled": False}
        ).json()
        assert patched["enabled"] is False
        deleted = call("DELETE", f"/api/v1/steward/routines/{rid}", "/routines/{routine_id}").json()
        assert deleted == {"routine_id": rid, "deleted": True, "dismissed_insight_ids": []}
        assert client.delete(f"/api/v1/steward/routines/{rid}", headers=AUTH).status_code == 404

        preview = call(
            "POST", "/api/v1/steward/recipes/docker_builder_prune/preview", "/recipes/{recipe_id}/preview"
        )
        assert preview.status_code == 200 and preview.json()["nonce"] == "nonce-1"
        assert h.executor.preview_calls[0][1] == CleanupRecipePreviewRequest()
        denied = client.post("/api/v1/steward/recipes/rm_rf_root/preview", headers=AUTH)
        assert denied.status_code == 403
        assert denied.json()["details"]["subcode"] == "E_RECIPE_NOT_ALLOWLISTED"

        spike = _insight("app:docker")
        h.store.upsert_insight(spike, fingerprint="growth_spike:app:docker:24h:x")
        run = call(
            "POST",
            "/api/v1/steward/recipes/docker_builder_prune/run",
            "/recipes/{recipe_id}/run",
            json={"preview_hash": "ph-1", "nonce": "nonce-1", "insight_id": spike.id},
        )
        assert run.status_code == 200 and run.json()["reclaimed_bytes"] == 3 * GIB
        assert h.executor.run_calls[-1][1].insight_id == spike.id

        h.sampler.next_samples = [_sample("app:docker", -0.0, 14 * GIB)]
        now_resp = call("POST", "/api/v1/steward/sample-now", "/sample-now")
        assert now_resp.status_code == 200 and now_resp.json()["low_power_mode"] is True
        assert h.sampler.calls[-1]["force"] is True
        assert h.evaluator.eval_calls[-1]["is_synthetic"] is False

        sim = call("POST", "/api/v1/steward/simulate", "/simulate", json={"demo": True})
        assert sim.status_code == 200 and sim.json()["has_synthetic_data"] is True

        settings = call("GET", "/api/v1/steward/settings", "/settings").json()
        assert settings == StewardConfig().model_dump(mode="json")
        new_settings = {**settings, "daily_notification_cap": 5, "quiet_hours": "23:00-07:00"}
        put = call("PUT", "/api/v1/steward/settings", "/settings", json=new_settings)
        assert put.status_code == 200 and put.json()["daily_notification_cap"] == 5
        assert h.svc.steward_config.daily_notification_cap == 5
        assert load_config(h.cfg.data_dir).steward.quiet_hours == "23:00-07:00"
        bad = client.put("/api/v1/steward/settings", headers=AUTH, json={**settings, "quiet_hours": "late"})
        assert bad.status_code == 400

        assert client.get("/api/v1/steward/status").status_code == 401

    assert len(hit) == 18
    types = h.bus.types()
    for ev in (
        "steward_insight_created",
        "steward_insight_updated",
        "steward_cleanup_completed",
        "steward_sample_completed",
    ):
        assert ev in types
    assert h.log.entries and all(e["subsystem"] == "steward" for e in h.log.entries)
    assert {"sample_now", "simulate", "recipe_run", "insight_action"} <= {e["event"] for e in h.log.entries}


def test_app_builds_steward_service_with_scheduler_off_by_default(tmp_path: Path) -> None:
    h = Harness(tmp_path, wire=False)
    with TestClient(h.app) as client:
        resp = client.get("/api/v1/steward/status", headers=AUTH)
        assert resp.status_code == 200 and resp.json()["scheduler_running"] is False
        assert client.get("/api/v1/steward/settings", headers=AUTH).status_code == 200


# --- 2. GET /notifications/pending purity & action-driven delivery invalidation ---


def test_pending_notifications_is_strictly_read_only(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    stale = _insight("app:docker", created=NOW_LOCAL - timedelta(hours=30), status="queued")
    h.store.upsert_insight(stale, fingerprint="growth_spike:app:docker:24h:stale")
    h.store.create_pending_delivery("INSIGHT", [stale.id], False, NOW_LOCAL.astimezone(UTC) - timedelta(hours=30))
    other = _insight("volume:root", kind="volume_pressure", severity="warn", status="queued")
    h.store.upsert_insight(other, fingerprint="volume_pressure:volume:root:warn:x")
    before = h.table_snapshot()
    with TestClient(h.app) as client:
        for _ in range(3):
            resp = client.get("/api/v1/steward/notifications/pending", headers=AUTH)
            assert resp.status_code == 200 and len(resp.json()) == 1
    assert h.table_snapshot() == before  # zero writes: no new deliveries, no status flips, no coalescing
    assert h.evaluator.maintain_calls == [] and h.evaluator.eval_calls == []
    assert h.bus.events == []


def test_deferred_notifications_respect_quiet_hours_and_actual_delivery_day(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    yesterday = NOW_LOCAL.replace(hour=21, minute=59)
    for i in range(6):
        item = _insight("app:docker", created=yesterday)
        h.store.upsert_insight(item, fingerprint=f"old-{i}", delivery_category="INSIGHT")
    urgent = _insight("volume:root", kind="volume_pressure", severity="urgent", created=yesterday)
    h.store.upsert_insight(urgent, fingerprint="low-space", delivery_category="INSIGHT")

    h.clock.set(yesterday.replace(hour=22, minute=0))
    before = h.table_snapshot()
    assert [row.insight_id for row in h.svc.list_pending_notifications()] == [urgent.id]
    assert h.table_snapshot() == before
    h.svc.mark_notification_delivered(h.svc.list_pending_notifications()[0].id)
    h.clock.set(NOW_LOCAL + timedelta(days=1))
    batch = h.svc.list_pending_notifications()
    assert len(batch) == 3
    for notification in batch:
        h.svc.mark_notification_delivered(notification.id)
    assert h.svc.list_pending_notifications() == []


def test_pause_and_mute_withdraw_pending_notifications(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    routine = h.store.upsert_routine(subject_id="app:docker", recipe_id=None, interval_days=7, next_due_at=NOW_LOCAL)
    due = _insight("app:docker", kind="routine_due", payload=InsightPayload(routine_id=routine.id))
    ordinary = _insight("app:docker")
    demo = _insight("app:docker", is_synthetic=True)
    urgent = _insight("volume:root", kind="volume_pressure", severity="urgent")
    for item in (due, ordinary, demo, urgent):
        h.store.upsert_insight(item, fingerprint=item.id, delivery_category="INSIGHT")
    h.store.set_subject_pref("app:docker", muted=True)
    h.store.set_subject_pref("volume:root", muted=True)
    assert {n.insight_id for n in h.svc.list_pending_notifications()} == {due.id, demo.id, urgent.id}
    with TestClient(h.app) as client:
        url = f"/api/v1/steward/routines/{routine.id}"
        assert client.patch(url, headers=AUTH, json={"enabled": False}).status_code == 200
        assert {n.insight_id for n in h.svc.list_pending_notifications()} == {demo.id, urgent.id}
        resumed = client.patch(url, headers=AUTH, json={"enabled": True}).json()
        assert parse_utc_iso(resumed["next_due_at"]) == NOW_LOCAL + timedelta(days=7)
    assert {i.id for i in h.store.list_insights(bucket="history")} == {ordinary.id, due.id}


@pytest.mark.parametrize("status,measured", [("partial", 2 * GIB), ("unavailable", None)])
def test_incomplete_trend_does_not_report_reclaimed_space(tmp_path: Path, status: str, measured: int | None) -> None:
    h = Harness(tmp_path)
    h.store.record_samples([_sample("app:docker", 25, 10 * GIB), _sample("app:docker", 0, measured, status=status)])
    trend = compute_subject_trend(h.store, "app:docker", NOW_LOCAL)
    assert trend.latest is not None and trend.latest.status == status
    assert trend.delta_24h_bytes is None and trend.delta_24h_pct is None


async def test_newly_finished_volume_sample_raises_urgent_warning_on_first_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = Harness(tmp_path)
    h.svc.evaluator = StewardInsightEvaluator()
    sample = _sample("volume:root", 0, 499 * GIB, free=GIB, total=500 * GIB)

    def finish_sample(*args: Any, **kwargs: Any) -> list[RawSample]:
        finished = h.clock.advance(timedelta(seconds=2))
        return [replace(sample, measured_at=to_utc_iso(finished))]

    monkeypatch.setattr(h.sampler, "sample_due", finish_sample)
    await h.svc.sample_now()
    [item] = h.store.list_insights(bucket="active")
    assert (item.kind, item.severity) == ("volume_pressure", "urgent")


def test_apply_insight_action_invalidates_undelivered_delivery(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    a, b = _insight("app:docker"), _insight("path:xcode_derived_data")
    h.store.upsert_insight(a, fingerprint="fp-a")
    h.store.upsert_insight(b, fingerprint="fp-b")
    single = h.store.create_pending_delivery("INSIGHT", [a.id], False, NOW_LOCAL.astimezone(UTC))
    digest = h.store.create_pending_delivery("DIGEST", [a.id, b.id], False, NOW_LOCAL.astimezone(UTC))
    with TestClient(h.app) as client:
        resp = client.post(f"/api/v1/steward/insights/{a.id}/action", headers=AUTH, json={"action": "dismiss"})
        assert resp.status_code == 200 and resp.json()["status"] == "dismissed"
        pending = {p["id"] for p in client.get("/api/v1/steward/notifications/pending", headers=AUTH).json()}
        assert single not in pending and digest in pending
        assert h.store.list_undelivered_insight_ids() == {b.id}
        bad = client.post(f"/api/v1/steward/insights/{b.id}/action", headers=AUTH, json={"action": "accept_routine"})
        assert bad.status_code == 400 and bad.json()["details"]["subcode"] == SUBCODE_INSIGHT_ACTION_INVALID
        missing = client.post("/api/v1/steward/insights/ins-000000000000/action", headers=AUTH, json={"action": "inspect"})
        assert missing.status_code == 404
    assert ("steward_insight_updated", {"insight_ids": [a.id], "action": "dismiss", "status": "dismissed"}) in h.bus.events


# --- 3. SQLITE_FULL / < 128 MiB in-memory overlay ---


def test_disk_full_overlay_is_memory_only_and_merges_everywhere(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    h.sampler.next_samples = [_sample("volume:root", 0, 500 * GIB - 64 * MIB, free=64 * MIB, total=500 * GIB)]
    with TestClient(h.app) as client:
        st = client.post("/api/v1/steward/sample-now", headers=AUTH).json()
        assert st["degraded_disk_full"] is True and st["unread_insight_count"] == 1
        assert h.evaluator.eval_calls == [] and h.evaluator.maintain_calls == []  # no SQLite insight writes

        active = client.get("/api/v1/steward/insights", headers=AUTH).json()
        assert active[0]["id"] == MEM_DISK_FULL_ID
        assert active[0]["severity"] == "urgent" and active[0]["kind"] == "volume_pressure"
        assert "64.0 MB" in active[0]["title_ko"]
        assert client.get("/api/v1/steward/insights?bucket=history", headers=AUTH).json() == []

        pending = client.get("/api/v1/steward/notifications/pending", headers=AUTH).json()
        assert [p["id"] for p in pending] == [MEM_DISK_FULL_ID]
        assert pending[0]["deep_link_path"] == f"/insights?id={MEM_DISK_FULL_ID}"
        first = client.post(f"/api/v1/steward/notifications/{MEM_DISK_FULL_ID}/delivered", headers=AUTH).json()
        assert first["status"] == "delivered" and first["marked_insight_ids"] == [MEM_DISK_FULL_ID]
        second = client.post(f"/api/v1/steward/notifications/{MEM_DISK_FULL_ID}/delivered", headers=AUTH).json()
        assert second["status"] == "already_delivered"
        assert client.get("/api/v1/steward/notifications/pending", headers=AUTH).json() == []

        bad = client.post(
            f"/api/v1/steward/insights/{MEM_DISK_FULL_ID}/action", headers=AUTH, json={"action": "accept_routine"}
        )
        assert bad.status_code == 400
        snoozed = client.post(
            f"/api/v1/steward/insights/{MEM_DISK_FULL_ID}/action",
            headers=AUTH,
            json={"action": "snooze", "snooze_hours": 2},
        ).json()
        assert snoozed["status"] == "snoozed"
        assert [i["id"] for i in client.get("/api/v1/steward/insights?bucket=snoozed", headers=AUTH).json()] == [
            MEM_DISK_FULL_ID
        ]
        h.clock.advance(timedelta(hours=3))  # snooze expiry -> seen
        seen = client.get("/api/v1/steward/insights?status=seen", headers=AUTH).json()
        assert [i["id"] for i in seen] == [MEM_DISK_FULL_ID]

        with h.db.read_connection() as conn:
            assert conn.execute("SELECT COUNT(*) FROM steward_insights").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM steward_notification_deliveries").fetchone()[0] == 0

        h.sampler.next_samples = [_sample("volume:root", -1, 400 * GIB, free=100 * GIB, total=500 * GIB)]
        recovered = client.post("/api/v1/steward/sample-now", headers=AUTH).json()
        assert recovered["degraded_disk_full"] is False
        assert all(i["id"] != MEM_DISK_FULL_ID for i in client.get("/api/v1/steward/insights", headers=AUTH).json())


class _FullStore(SqliteStewardStore):
    def record_samples(self, samples: Sequence[RawSample]) -> int:
        _ = samples
        raise sqlite3.OperationalError("database or disk is full")


async def test_sqlite_full_on_record_enters_overlay_without_evaluation(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    h.svc.store = _FullStore(h.db)
    h.sampler.next_samples = [_sample("app:docker", 0, GIB)]
    st = await h.svc.sample_now()
    assert st.degraded_disk_full is True
    assert h.evaluator.eval_calls == []
    assert h.svc.list_pending_notifications()[0].id == MEM_DISK_FULL_ID
    assert any(e["event"] == "disk_full_overlay" and e["level"] == "ERROR" for e in h.log.entries)


# --- 4. Concurrency: 409 E_STEWARD_BUSY ---


async def test_sample_now_conflict_returns_steward_busy(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    h.sampler.block = threading.Event()
    first = asyncio.create_task(h.svc.sample_now())
    await asyncio.to_thread(h.sampler.started.wait, 5)
    assert h.svc.is_sweeping
    with pytest.raises(BatchAlreadyCommittingError) as exc_info:
        await h.svc.sample_now()
    assert exc_info.value.details["subcode"] == SUBCODE_STEWARD_BUSY
    await h.svc.run_tick()  # scheduler tick silently skips while a manual sweep runs
    assert len(h.sampler.calls) == 1
    h.sampler.block.set()
    await first


def test_sample_now_http_409_when_sweep_in_flight(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    lock = asyncio.Lock()
    asyncio.run(lock.acquire())
    h.svc._sweep_lock = lock
    with TestClient(h.app) as client:
        resp = client.post("/api/v1/steward/sample-now", headers=AUTH)
    assert resp.status_code == 409
    assert resp.json()["details"]["subcode"] == SUBCODE_STEWARD_BUSY


# --- 5. Scheduler tick ---


async def test_run_tick_maintains_budget_and_never_raises(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    snoozed = _insight("app:docker", status="snoozed")
    h.store.upsert_insight(
        snoozed.model_copy(update={"snooze_until": to_utc_iso(NOW_LOCAL - timedelta(hours=1))}),
        fingerprint="fp-snooze",
    )
    h.sampler.next_samples = [_sample("app:docker", 0, 2 * GIB)]
    await h.svc.run_tick()
    assert h.sampler.calls[-1]["force"] is False
    assert h.sampler.calls[-1]["stop"] is not None
    assert len(h.evaluator.maintain_calls) == 1 and len(h.evaluator.eval_calls) == 1
    got = h.store.get_insight(snoozed.id)
    assert got is not None and got.status == "seen"  # expire_snoozed_insights ran on tick
    assert h.svc.last_tick_at is not None and parse_utc_iso(h.svc.last_tick_at) == NOW_LOCAL.astimezone(UTC)

    h.sampler.raise_exc = RuntimeError("probe exploded")
    await h.svc.run_tick()
    assert any(e["event"] == "tick_failed" and e["level"] == "ERROR" for e in h.log.entries)

    h.svc.apply_config(h.cfg.model_copy(update={"steward": StewardConfig(enabled=False)}))
    calls = len(h.sampler.calls)
    await h.svc.run_tick()
    assert len(h.sampler.calls) == calls  # disabled steward never samples in background


def test_quiet_hours_wraparound_and_local_midnight() -> None:
    assert in_quiet_hours(NOW_LOCAL.replace(hour=23), "22:00-09:00") is True
    assert in_quiet_hours(NOW_LOCAL.replace(hour=8, minute=59), "22:00-09:00") is True
    assert in_quiet_hours(NOW_LOCAL.replace(hour=9), "22:00-09:00") is False
    assert in_quiet_hours(NOW_LOCAL.replace(hour=13, minute=30), "13:00-14:00") is True
    assert in_quiet_hours(NOW_LOCAL, "00:00-00:00") is False
    assert local_midnight_utc(NOW_LOCAL) == datetime(2026, 12, 10, 15, 0, tzinfo=UTC)


def test_routine_patch_recomputes_due_and_clears_recipe(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    with TestClient(h.app) as client:
        rid = client.post(
            "/api/v1/steward/routines",
            headers=AUTH,
            json={"subject_id": "app:docker", "recipe_id": "docker_builder_prune", "interval_days": 30},
        ).json()["id"]
        patched = client.patch(
            f"/api/v1/steward/routines/{rid}", headers=AUTH, json={"interval_days": 2, "recipe_id": None}
        ).json()
        assert patched["recipe_id"] is None and patched["interval_days"] == 2
        assert parse_utc_iso(patched["next_due_at"]) == NOW_LOCAL.astimezone(UTC) + timedelta(days=2)
        assert client.patch("/api/v1/steward/routines/rtn-missing", headers=AUTH, json={"enabled": True}).status_code == 404
        assert client.post(
            "/api/v1/steward/routines", headers=AUTH, json={"subject_id": "app:docker", "interval_days": 91}
        ).status_code == 400


async def test_recipe_endpoints_without_executor_are_unavailable(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    h.svc.executor = None
    with pytest.raises(ValidationDahriError) as exc_info:
        await h.svc.preview_recipe("brew_cleanup", None)
    assert exc_info.value.details["subcode"] == SUBCODE_RECIPE_UNAVAILABLE


# --- 6. Simulate: 5 scenarios, --demo, --clear, invalid scenario 400 ---


def test_scenario_generators_are_deterministic_and_shaped() -> None:
    now = NOW_LOCAL.astimezone(UTC)
    for name in SIMULATE_SCENARIOS:
        samples = build_scenario_samples(name, now)
        assert samples and all(s.method == "synthetic" and s.status == "complete" for s in samples)
        stamps = [parse_utc_iso(s.measured_at) for s in samples]
        assert stamps == sorted(stamps) and stamps[-1] == now
        assert [s.id for s in samples] == [s.id for s in build_scenario_samples(name, now - timedelta(hours=1))]
        assert all(not s.detail.top_children for s in samples)  # synthetic never carries host paths

    spike = build_scenario_samples("derived-data-spike", now)
    by_time = {parse_utc_iso(s.measured_at): s.bytes or 0 for s in spike}
    assert by_time[now] - by_time[now - timedelta(hours=24)] >= 8 * GIB - 32 * MIB
    vol = build_scenario_samples("volume-pressure", now)
    assert vol[-1].detail.free_bytes == int(4.5 * GIB) and vol[-1].bytes == 500 * GIB - int(4.5 * GIB)
    assert vol[0].detail.free_bytes == 12 * GIB
    growth = build_scenario_samples("steady-growth", now)
    assert (growth[-1].bytes or 0) - (growth[0].bytes or 0) == 24 * GIB
    noise = build_scenario_samples("noise", now)
    assert max(s.bytes or 0 for s in noise) - min(s.bytes or 0 for s in noise) < 200 * MIB
    docker = build_scenario_samples("docker-weekly", now)
    drops = [
        (a.bytes or 0) - (b.bytes or 0)
        for a, b in zip(docker, docker[1:], strict=False)
        if (a.bytes or 0) - (b.bytes or 0) >= 8 * GIB
    ]
    assert len(drops) == 2
    breakdown = docker[-1].detail.docker_breakdown or {}
    assert breakdown["build_cache_reclaimable"] + breakdown["images_reclaimable"] >= 10 * GIB


def test_simulate_http_demo_clear_and_validation(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    with TestClient(h.app) as client:
        bad = client.post("/api/v1/steward/simulate", headers=AUTH, json={"scenario": "meteor-strike"})
        assert bad.status_code == 400 and bad.json()["code"] == "E_VALIDATION_ERROR"
        empty = client.post("/api/v1/steward/simulate", headers=AUTH, json={})
        assert empty.status_code == 400

        st = client.post("/api/v1/steward/simulate", headers=AUTH, json={"demo": True}).json()
        assert st["has_synthetic_data"] is True and st["notifications_sent_today"] == 0
        call = h.evaluator.eval_calls[-1]
        assert call["is_synthetic"] is True and call["bypass_budget"] is True
        assert call["subjects"] == [d.subject_id for d in SYNTHETIC_SUBJECTS]
        assert ("steward_insight_created", "path:xcode_derived_data") in [
            (e, d.get("subject_id")) for e, d in h.bus.events
        ]
        with h.db.read_connection() as conn:
            n_syn = conn.execute("SELECT COUNT(*) FROM storage_samples WHERE method='synthetic'").fetchone()[0]
        expected = sum(len(build_scenario_samples(n, NOW_LOCAL)) for n in DEMO_SCENARIOS)
        assert n_syn == expected
        client.post("/api/v1/steward/simulate", headers=AUTH, json={"demo": True})  # re-run replaces rows
        with h.db.read_connection() as conn:
            assert conn.execute("SELECT COUNT(*) FROM storage_samples WHERE method='synthetic'").fetchone()[0] == expected

        subs = client.get("/api/v1/steward/subjects", headers=AUTH).json()
        syn_subs = {s["subject_id"] for s in subs if s["is_synthetic"]}
        assert syn_subs == {"app:docker", "path:xcode_derived_data", "volume:root"}
        series = client.get("/api/v1/steward/subjects/app:docker/series?window=30d", headers=AUTH).json()
        assert series["is_synthetic"] is True and 2 <= len(series["points"]) <= 96

        noise = client.post(
            "/api/v1/steward/simulate", headers=AUTH, json={"scenario": "noise", "bypass_budget": False}
        )
        assert noise.status_code == 200 and h.evaluator.eval_calls[-1]["bypass_budget"] is False

        cleared = client.post("/api/v1/steward/simulate", headers=AUTH, json={"clear": True}).json()
        assert cleared["has_synthetic_data"] is False
        assert all(not s["is_synthetic"] for s in client.get("/api/v1/steward/subjects", headers=AUTH).json())


# --- 7. CLI: `dahri steward` (offline SQLite fallback + daemon-first) ---


def _cli_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    data_dir = tmp_path / "cli-home"
    monkeypatch.setenv("DAHRI_DATA_DIR", str(data_dir))
    return data_dir


def test_cli_offline_simulate_status_and_guards(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _cli_env(monkeypatch, tmp_path)
    runner = CliRunner()

    help_out = runner.invoke(cli_app, ["steward"])
    assert "simulate" in help_out.output and "sample-now" in help_out.output  # no_args_is_help

    listed = runner.invoke(cli_app, ["steward", "simulate", "--list", "--json"])
    assert listed.exit_code == 0 and json.loads(listed.output)["scenarios"] == list(SIMULATE_SCENARIOS)

    bogus = runner.invoke(cli_app, ["steward", "simulate", "--scenario", "bogus", "--json"])
    assert bogus.exit_code == 2 and json.loads(bogus.output)["code"] == "E_VALIDATION_ERROR"
    nothing = runner.invoke(cli_app, ["steward", "simulate", "--json"])
    assert nothing.exit_code == 2

    demo = runner.invoke(cli_app, ["steward", "simulate", "--demo", "--json"])
    assert demo.exit_code == 0, demo.output
    payload = json.loads(demo.output)
    assert payload["mode"] == "offline" and payload["status"]["has_synthetic_data"] is True
    assert payload["result"]["scenarios"] == list(DEMO_SCENARIOS)

    status = runner.invoke(cli_app, ["steward", "status", "--json"])
    assert status.exit_code == 0 and json.loads(status.output)["has_synthetic_data"] is True
    human = runner.invoke(cli_app, ["steward", "status"])
    assert human.exit_code == 0 and "데모 데이터 있음" in human.output

    subjects = json.loads(runner.invoke(cli_app, ["steward", "subjects", "--json"]).output)
    assert {s["subject_id"] for s in subjects if s["is_synthetic"]} == {
        "app:docker",
        "path:xcode_derived_data",
        "volume:root",
    }
    assert runner.invoke(cli_app, ["steward", "subjects"]).exit_code == 0
    insights = json.loads(runner.invoke(cli_app, ["steward", "insights", "--json"]).output)
    assert insights and all(row["is_synthetic"] for row in insights)
    assert runner.invoke(cli_app, ["steward", "insights", "--bucket", "nope"]).exit_code == 2
    assert json.loads(runner.invoke(cli_app, ["steward", "routines", "--json"]).output) == []

    offline_now = runner.invoke(cli_app, ["steward", "sample-now", "--json"])
    assert offline_now.exit_code == 1 and "dahri serve" in json.loads(offline_now.output)["message"]

    cleared = runner.invoke(cli_app, ["steward", "simulate", "--clear", "--json"])
    assert cleared.exit_code == 0 and json.loads(cleared.output)["status"]["has_synthetic_data"] is False


def test_cli_simulate_refuses_default_data_dir_without_demo_or_clear(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("DAHRI_DATA_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    runner = CliRunner()
    refused = runner.invoke(cli_app, ["steward", "simulate", "--scenario", "noise", "--json"])
    assert refused.exit_code == 2 and "--demo" in json.loads(refused.output)["message"]
    assert not (tmp_path / ".dahri" / "db").exists() or not any((tmp_path / ".dahri" / "db").iterdir())
    allowed = runner.invoke(cli_app, ["steward", "simulate", "--scenario", "noise", "--clear", "--json"])
    assert allowed.exit_code == 0, allowed.output


class _TestClientDaemon(cmd_steward.DaemonClient):
    def __init__(self, client: TestClient) -> None:
        super().__init__(base_url="http://testserver", token=TOKEN)
        object.__setattr__(self, "_client", client)

    def request(self, method: str, path: str, *, json_body: Any = None) -> httpx.Response:
        client: TestClient = object.__getattribute__(self, "_client")
        return client.request(method, path, headers=AUTH, json=json_body)


def test_cli_prefers_live_daemon(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _cli_env(monkeypatch, tmp_path)
    h = Harness(tmp_path)
    runner = CliRunner()
    with TestClient(h.app) as client:
        monkeypatch.setattr(cmd_steward, "discover_daemon", lambda cfg: _TestClientDaemon(client))
        sim = runner.invoke(cli_app, ["steward", "simulate", "--scenario", "derived-data-spike", "--json"])
        assert sim.exit_code == 0, sim.output
        assert json.loads(sim.output)["mode"] == "daemon"
        assert h.evaluator.eval_calls[-1]["is_synthetic"] is True

        h.sampler.next_samples = [_sample("app:docker", 0, GIB)]
        now = runner.invoke(cli_app, ["steward", "sample-now", "--json"])
        assert now.exit_code == 0 and h.sampler.calls[-1]["force"] is True

        insights = json.loads(runner.invoke(cli_app, ["steward", "insights", "--limit", "5", "--json"]).output)
        assert {i["subject_id"] for i in insights} >= {"path:xcode_derived_data"}

        lock = asyncio.Lock()
        asyncio.run(lock.acquire())
        h.svc._sweep_lock = lock
        busy = runner.invoke(cli_app, ["steward", "sample-now", "--json"])
        assert busy.exit_code == 1 and json.loads(busy.output)["details"]["subcode"] == SUBCODE_STEWARD_BUSY
    # no local data dir was touched in daemon mode
    assert not (tmp_path / "cli-home" / "db").exists()


def test_discover_daemon_requires_live_wired_steward(tmp_path: Path) -> None:
    cfg = DahriConfig(data_dir=tmp_path / "nohome")
    assert cmd_steward.discover_daemon(cfg) is None  # no session.json
    cfg.ensure_data_dirs()
    cfg.session_path.write_text(json.dumps({"token": "t", "host": "8.8.8.8", "port": 1}), encoding="utf-8")
    assert cmd_steward.discover_daemon(cfg) is None  # non-loopback refused
    cfg.session_path.write_text(json.dumps({"token": "t", "host": "127.0.0.1", "port": 9}), encoding="utf-8")
    assert cmd_steward.discover_daemon(cfg, timeout_s=0.2) is None  # nothing listening


# --- 8. `dahri serve --steward/--no-steward` banner & `dahri logs --subsystem steward` ---


async def test_quit_ends_live_events_before_waiting_for_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    events = SseBroadcaster()
    stream = events.subscribe()
    pending = asyncio.create_task(anext(stream, None))
    await asyncio.sleep(0)
    async def drain_connections(self, sockets=None):
        assert await asyncio.wait_for(pending, timeout=0.5) is None

    monkeypatch.setattr(cmd_serve_ui.uvicorn.Server, "shutdown", drain_connections)
    server = cmd_serve_ui._ControlCenterServer(cmd_serve_ui.uvicorn.Config(FastAPI()), events)
    await server.shutdown()
    assert await asyncio.wait_for(anext(events.subscribe(), None), timeout=0.5) is None
    assert events.replay_since(0) == []


def test_serve_steward_flag_and_banner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _cli_env(monkeypatch, tmp_path)
    captured: list[dict[str, Any]] = []
    real_create_app = cmd_serve_ui.create_app

    def _fake_create_app(**kwargs: Any) -> FastAPI:
        captured.append(kwargs)
        return real_create_app(
            **kwargs, platform=InMemoryFakePlatformAdapter(), inference=FakeInferenceAdapter()
        )

    monkeypatch.setattr(cmd_serve_ui, "create_app", _fake_create_app)
    monkeypatch.setattr(cmd_serve_ui._ControlCenterServer, "run", lambda self: setattr(self, "started", True))
    runner = CliRunner()
    off = runner.invoke(cli_app, ["serve", "--no-watch", "--no-steward"])
    assert off.exit_code == 0, off.output
    assert "steward=off" in off.output and captured[-1]["enable_steward"] is False
    on = runner.invoke(cli_app, ["serve", "--no-watch"])
    assert on.exit_code == 0 and "steward=on" in on.output and captured[-1]["enable_steward"] is True


def test_logs_filters_steward_subsystem(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _cli_env(monkeypatch, tmp_path)
    cfg = load_config()
    cfg.ensure_data_dirs()
    cfg.debug_log_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        {"ts": "2026-12-11T03:00:00+00:00", "level": "INFO", "subsystem": "steward", "event": "tick", "message": "a"},
        {"ts": "2026-12-11T03:00:01+00:00", "level": "INFO", "subsystem": "http", "event": "api", "message": "b"},
    ]
    cfg.debug_log_path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    runner = CliRunner()
    out = runner.invoke(cli_app, ["logs", "--subsystem", "steward", "--json"])
    assert out.exit_code == 0
    parsed = [json.loads(ln) for ln in out.output.strip().splitlines()]
    assert [p["event"] for p in parsed] == ["tick"]
    assert "steward" in runner.invoke(cli_app, ["logs", "--help"]).output


# --- 9. MCP `dahri_get_storage_trends` ---


def test_mcp_storage_trends_real_only_by_default_and_path_free(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    now = datetime.now(UTC)
    secret = str(tmp_path / "very-secret-dir")
    h.store.record_samples(
        [
            RawSample(
                id="r1",
                subject_id="path:user_deadbeef",
                measured_at=to_utc_iso(now - timedelta(hours=26)),
                bytes=GIB,
                status="complete",
                method="path_walk",
                detail=SampleDetailPayload(top_children=[ChildSizeEntry(name="x", path=secret, bytes=1)]),
            ),
            RawSample(
                id="r2",
                subject_id="path:user_deadbeef",
                measured_at=to_utc_iso(now),
                bytes=3 * GIB,
                status="complete",
                method="path_walk",
            ),
        ]
    )
    real_ins = _insight("path:user_deadbeef", created=now)
    syn_ins = _insight("app:docker", created=now, is_synthetic=True)
    h.store.upsert_insight(real_ins, fingerprint="fp-real")
    h.store.upsert_insight(syn_ins, fingerprint="fp-syn")
    h.store.record_samples(build_scenario_samples("docker-weekly", now))

    svc = ReadOnlyMcpService(db=h.db, config=h.cfg)
    out = svc.dahri_get_storage_trends()
    assert out["window"] == "7d" and out["synthetic_data_present"] is True
    assert [s["subject_id"] for s in out["subjects"]] == ["path:user_deadbeef"]
    subj = out["subjects"][0]
    assert subj["delta_24h_bytes"] == 2 * GIB and subj["delta_24h_pct"] == 200.0 and "series" not in subj
    assert [i["id"] for i in out["insights"]] == [real_ins.id]
    assert secret not in json.dumps(out, ensure_ascii=False)

    full = svc.dahri_get_storage_trends(
        window="30d", include_series=True, include_synthetic=True, max_points_per_subject=99
    )
    by_id = {s["subject_id"]: s for s in full["subjects"]}
    assert by_id["app:docker"]["is_synthetic"] is True
    assert 2 <= len(by_id["app:docker"]["series"]) <= 48
    assert {i["id"] for i in full["insights"]} == {real_ins.id, syn_ins.id}

    only = svc.dahri_get_storage_trends(subject_id="app:docker", include_synthetic=True, include_insights=False)
    assert [s["subject_id"] for s in only["subjects"]] == ["app:docker"] and "insights" not in only
    with pytest.raises(ValueError):
        svc.dahri_get_storage_trends(window="1y")


def test_notification_selection_preserves_inbox_and_blocks_even_urgent(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    urgent = _insight("volume:root", kind="volume_pressure", severity="urgent")
    ordinary = _insight("app:docker")
    for item in (urgent, ordinary):
        h.store.upsert_insight(item, fingerprint=item.id, delivery_category="INSIGHT")
    with TestClient(h.app) as client:
        url = "/api/v1/steward/settings"
        assert client.put(url, headers=AUTH, json={"mac_notification_topics": ["cache"]}).is_success
        assert h.svc.list_pending_notifications() == []
        assert h.svc.steward_config.enabled
        assert load_config(h.cfg.data_dir).steward.mac_notification_topics == ("cache",)
        assert len(h.table_snapshot()["steward_insights"]) == 2
        assert not h.table_snapshot()["steward_notification_deliveries"]
        for active in (False, True):
            assert client.put(url, headers=AUTH, json={"mac_notifications_enabled": active}).is_success
            cfg = load_config(h.cfg.data_dir).steward
            assert cfg.mac_notification_topics == ("cache",)
            assert cfg.active_banner_topics == (("cache",) if active else ())
        assert not client.put(url, headers=AUTH, json={"mac_notification_topics": ["bad"]}).is_success


def test_only_probe_trash_after_opt_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(tmp_path)
    probes: list[Path] = []

    def denied(path: Path) -> bool:
        probes.append(path)
        return False

    monkeypatch.setattr("dahri_core.api.routes_steward._is_dir_readable", denied)
    with TestClient(h.app) as client:
        url = "/api/v1/steward/trash-access"
        assert client.get(url, headers=AUTH).json() is None and not probes
        assert client.put("/api/v1/steward/settings", headers=AUTH, json={"trash_sentinel_watch_trash": True}).is_success
        assert client.get(url, headers=AUTH).json() is False and probes == [Path.home() / ".Trash"]
