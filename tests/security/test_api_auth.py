"""Security & API tests for Wave 4 #10a FastAPI Loopback Gateway (T11, T33)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path

import httpx

from dahri_core.config import DahriConfig, ModelProfileRegistry
from dahri_core.db.connection import Database
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.orchestrator.loop import W1StewardOrchestrator
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter


def _build_test_gateway(tmp_path: Path):  # type: ignore[no-untyped-def]
    from dahri_core.api.app import create_app

    inbox = tmp_path / "inbox"
    courses = tmp_path / "sorted" / "Courses"
    inbox.mkdir(parents=True)
    courses.mkdir(parents=True)

    cfg = DahriConfig.from_data_dir(tmp_path / "dahri-api").model_copy(
        update={
            "w1_managed_roots": [inbox],
            "canonical_destinations": {
                **DahriConfig.from_data_dir(tmp_path / "dahri-api").canonical_destinations,
                "courses": courses,
            },
        }
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()

    platform = InMemoryFakePlatformAdapter()
    slide = inbox / "das6035_api_slide.png"
    platform.seed_file(
        slide,
        content=b"png-bytes-api",
        ocr_text="DAS6035 AI Agent Week 12 Security Architecture Lecture Slide",
    )
    inference = FakeInferenceAdapter(
        registry=ModelProfileRegistry(
            omlx_base_url=cfg.omlx_base_url,
            ollama_base_url=cfg.ollama_base_url,
        )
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
        resize_fn=lambda _p: b"jpg",
        double_stat_ms=0,
    )
    app = create_app(
        config=cfg,
        db=db,
        platform=platform,
        inference=inference,
        policy=policy,
        ledger=ledger,
        orchestrator=orch,
    )
    return app, cfg, orch, slide


async def test_t33_session_0600_auth_nonce_bootstrap_cookie_csrf_and_csp(tmp_path: Path) -> None:
    app, cfg, orch, slide = _build_test_gateway(tmp_path)

    # 1. session.json written atomically with 0600 permissions
    assert cfg.session_path.is_file()
    mode = stat.S_IMODE(os.stat(cfg.session_path).st_mode)
    assert mode == 0o600
    session_data = json.loads(cfg.session_path.read_text(encoding="utf-8"))
    token = session_data["token"]
    assert len(token) >= 32

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:47821") as client:
        # 2. Unauthenticated request -> 401 E_UNAUTHORIZED with 11-code ApiError shape + CSP
        r_unauth = await client.get("/api/v1/inbox")
        assert r_unauth.status_code == 401
        err_body = r_unauth.json()
        assert err_body["code"] == "E_UNAUTHORIZED"
        assert err_body["type"] == "auth_error"
        assert err_body["fix_hint"]
        assert "default-src 'self'" in r_unauth.headers.get("content-security-policy", "")

        # 3. POST /api/v1/auth/nonce requires Bearer token
        r_nonce_unauth = await client.post("/api/v1/auth/nonce")
        assert r_nonce_unauth.status_code == 401

        r_nonce = await client.post(
            "/api/v1/auth/nonce",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r_nonce.status_code == 200
        nonce = r_nonce.json()["nonce"]
        assert nonce

        # 4. GET /api/v1/auth/bootstrap?nonce=... sets HttpOnly SameSite=Strict cookie & redirects to /
        r_boot = await client.get(
            f"/api/v1/auth/bootstrap?nonce={nonce}",
            follow_redirects=False,
        )
        assert r_boot.status_code == 302
        assert r_boot.headers["location"] == "/"
        set_cookie = r_boot.headers.get("set-cookie", "")
        assert "dahri_session=" in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=strict" in set_cookie.lower()

        # 5. Single-use nonce replay rejected with 401
        r_replay = await client.get(
            f"/api/v1/auth/bootstrap?nonce={nonce}",
            follow_redirects=False,
        )
        assert r_replay.status_code == 401
        assert r_replay.json()["code"] == "E_UNAUTHORIZED"

        # 6. Cookie-authenticated GET /api/v1/health & /api/v1/inbox succeed
        r_health = await client.get("/api/v1/health")
        assert r_health.status_code == 200
        health = r_health.json()
        assert health["active_profile"] in {
            "workstation-qwen38-q4",
            "balanced-qwen-8b-q4",
            "compact-qwen-4b-q4",
            "edge-qwen-2b-q4",
        }

        staged = await orch.scan_and_stage([slide])
        r_inbox = await client.get("/api/v1/inbox")
        assert r_inbox.status_code == 200
        item = next(b for b in r_inbox.json() if b["plan_id"] == staged.plan.plan_id)

        # 7. Mutating cookie request with missing X-Dahri-CSRF: 1 -> 403 E_CSRF_OR_ORIGIN_FORBIDDEN
        r_no_csrf = await client.post(
            f"/api/v1/inbox/{staged.plan.plan_id}/decide",
            headers={"Origin": "http://127.0.0.1:47821"},
            json={"decision": "defer"},
        )
        assert r_no_csrf.status_code == 403
        assert r_no_csrf.json()["code"] == "E_CSRF_OR_ORIGIN_FORBIDDEN"

        # 8. Mutating cookie request with wrong Origin -> 403 E_CSRF_OR_ORIGIN_FORBIDDEN
        r_bad_origin = await client.post(
            f"/api/v1/inbox/{staged.plan.plan_id}/decide",
            headers={
                "Origin": "https://evil.example.com",
                "X-Dahri-CSRF": "1",
            },
            json={"decision": "defer"},
        )
        assert r_bad_origin.status_code == 403
        assert r_bad_origin.json()["code"] == "E_CSRF_OR_ORIGIN_FORBIDDEN"

        # 9. Valid Origin + X-Dahri-CSRF: 1 succeeds -> approve -> ledger -> undo -> traces
        r_approve = await client.post(
            f"/api/v1/inbox/{staged.plan.plan_id}/decide",
            headers={
                "Origin": "http://127.0.0.1:47821",
                "X-Dahri-CSRF": "1",
            },
            json={"decision": "approve", "reviewed_path_hash": item["path_hash"]},
        )
        assert r_approve.status_code == 200, r_approve.text
        assert r_approve.json()["status"] == "VERIFIED"

        r_ledger = await client.get("/api/v1/ledger")
        assert r_ledger.status_code == 200
        assert any(b["batch_id"] == staged.batch_id for b in r_ledger.json())

        r_undo = await client.post(
            f"/api/v1/ledger/{staged.batch_id}/undo",
            headers={
                "Origin": "http://127.0.0.1:47821",
                "X-Dahri-CSRF": "1",
            },
            json={},
        )
        assert r_undo.status_code == 200
        assert r_undo.json()["status"] == "ROLLED_BACK"

        r_traces = await client.get("/api/v1/traces?limit=24")
        assert r_traces.status_code == 200
        runs = r_traces.json()
        assert len(runs) >= 1
        trace_id = runs[0]["run_id"]
        r_trace_detail = await client.get(f"/api/v1/traces/{trace_id}")
        assert r_trace_detail.status_code == 200
        assert r_trace_detail.json()["run_id"] == trace_id


async def test_t33_sse_events_stream_and_last_event_id_replay(tmp_path: Path) -> None:
    app, cfg, _orch, _slide = _build_test_gateway(tmp_path)
    token = json.loads(cfg.session_path.read_text(encoding="utf-8"))["token"]

    # Publish 3 events before client connects with Last-Event-ID: 1
    broadcaster = app.state.dahri.broadcaster
    ev1 = broadcaster.publish("step_started", run_id="RUN-1", data={"step": 1})
    ev2 = broadcaster.publish("batch_staged", run_id="RUN-1", data={"batch_id": "B-1"})
    ev3 = broadcaster.publish("batch_committed", run_id="RUN-1", data={"batch_id": "B-1"})
    assert ev1.event_id < ev2.event_id < ev3.event_id

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:47821") as client:
        r_sse = await client.get(
            "/api/v1/events?max_events=2",
            headers={
                "Authorization": f"Bearer {token}",
                "Last-Event-ID": str(ev1.event_id),
            },
        )
        assert r_sse.status_code == 200
        assert "text/event-stream" in r_sse.headers["content-type"]
        body = r_sse.text
        assert f"id: {ev1.event_id}\n" not in body
        assert f"id: {ev2.event_id}\n" in body
        assert f"id: {ev3.event_id}\n" in body
        assert "batch_staged" in body
        assert "batch_committed" in body


async def test_t11_concurrent_double_click_decide_returns_one_200_and_one_409(tmp_path: Path) -> None:
    app, cfg, orch, slide = _build_test_gateway(tmp_path)
    token = json.loads(cfg.session_path.read_text(encoding="utf-8"))["token"]
    staged = await orch.scan_and_stage([slide])

    # Slow down OS IPC slightly so two concurrent POST /decide requests overlap deterministically
    orig_apply = orch.platform.apply_file_op
    import time

    def _slow_apply(op, *, expected_anchor):  # type: ignore[no-untyped-def]
        time.sleep(0.08)
        return orig_apply(op, expected_anchor=expected_anchor)

    orch.platform.apply_file_op = _slow_apply  # type: ignore[method-assign]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:47821") as client:
        headers = {"Authorization": f"Bearer {token}"}
        req_url = f"/api/v1/inbox/{staged.plan.plan_id}/decide"
        [item] = (await client.get("/api/v1/inbox", headers=headers)).json()
        approval = {"decision": "approve", "reviewed_path_hash": item["path_hash"]}
        r1, r2 = await asyncio.gather(
            client.post(req_url, headers=headers, json=approval),
            client.post(req_url, headers=headers, json=approval),
        )

    codes = sorted([r1.status_code, r2.status_code])
    assert codes == [200, 409], f"got {(r1.status_code, r1.text)} and {(r2.status_code, r2.text)}"
    conflict_resp = r1 if r1.status_code == 409 else r2
    assert conflict_resp.json()["code"] == "E_BATCH_ALREADY_COMMITTING"


async def test_scan_rejects_out_of_scope_paths_and_static_sibling_prefix_traversal(
    tmp_path: Path,
) -> None:
    from dahri_core.api.app import create_app

    # Build sibling directories `dist/` and `dist-secret/` to verify is_relative_to() blocks prefix trick
    dist_dir = tmp_path / "dist"
    dist_sibling = tmp_path / "dist-secret"
    dist_dir.mkdir()
    dist_sibling.mkdir()
    (dist_dir / "index.html").write_text("<html>SPA_OK</html>", encoding="utf-8")
    (dist_sibling / "leak.txt").write_text("TOP_SECRET_SIBLING", encoding="utf-8")

    inbox = tmp_path / "inbox"
    outside = tmp_path / "outside"
    inbox.mkdir()
    outside.mkdir()
    (outside / "secret.png").write_bytes(b"not-managed")

    cfg = DahriConfig.from_data_dir(tmp_path / "dahri-sec").model_copy(
        update={
            "w1_managed_roots": [inbox],
            "omlx_base_url": "http://127.0.0.1:19991/v1",
            "ollama_base_url": "http://127.0.0.1:19992",
        }
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    inference = FakeInferenceAdapter(
        registry=ModelProfileRegistry(
            omlx_base_url=cfg.omlx_base_url,
            ollama_base_url=cfg.ollama_base_url,
        )
    )
    app = create_app(
        config=cfg,
        db=db,
        platform=platform,
        inference=inference,
        ui_dist_dir=dist_dir,
    )
    token = json.loads(cfg.session_path.read_text(encoding="utf-8"))["token"]
    bearer = {"Authorization": f"Bearer {token}"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:47821") as client:
        # 1. POST /api/v1/scan outside w1_managed_roots -> 403 E_POLICY_DENIED
        r_out_root = await client.post(
            "/api/v1/scan",
            headers=bearer,
            json={"roots": [str(outside)]},
        )
        assert r_out_root.status_code == 403
        assert r_out_root.json()["code"] == "E_POLICY_DENIED"

        r_out_path = await client.post(
            "/api/v1/scan",
            headers=bearer,
            json={"paths": [str(outside / "secret.png")]},
        )
        assert r_out_path.status_code == 403
        assert r_out_path.json()["code"] == "E_POLICY_DENIED"

        # 2. Static sibling-prefix traversal (`../dist-secret/leak.txt`) NEVER leaks sibling file
        r_trav = await client.get("/..%2Fdist-secret/leak.txt")
        assert "TOP_SECRET_SIBLING" not in r_trav.text

        # 3. Health reports `degraded` when both oMLX and Ollama loopback endpoints are down
        r_health = await client.get("/api/v1/health", headers=bearer)
        assert r_health.status_code == 200
        h = r_health.json()
        assert h["omlx_ok"] is False
        assert h["ollama_ok"] is False
        assert h["status"] == "degraded"
