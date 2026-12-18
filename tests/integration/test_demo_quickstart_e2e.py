"""Full cold-start Quickstart E2E integration test (#12, T33, TTHW < 120s)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.api.app import create_app
from dahri_core.cli import cmd_demo_eval
from dahri_core.cli.main import app as cli
from dahri_core.config import DahriConfig, load_config, update_chat_provider
from dahri_core.db.connection import Database
from dahri_core.mcp.server import ReadOnlyMcpService
from dahri_core.models.optional_chat import OptionalChat
from dahri_core.ports.inference import FakeInferenceAdapter


def _run_dahri_entry(
    args: list[str],
    *,
    data_dir: Path,
    timeout_s: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    dahri_bin = Path(sys.executable).parent / "dahri"
    cmd = [str(dahri_bin), *args] if dahri_bin.is_file() else [sys.executable, "-m", "dahri_core.cli.main", *args]
    env = dict(os.environ)
    env["DAHRI_DATA_DIR"] = str(data_dir)
    return subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )


def test_demo_without_pack_preserves_workspace(tmp_path: Path) -> None:
    demo = tmp_path / "demo"
    demo.mkdir()
    (demo / "before").write_bytes(b"keep")
    proc = _run_dahri_entry(["demo", "seed", "--dir", str(demo)], data_dir=tmp_path / "data")
    assert proc.returncode != 0
    assert "Qwen3.5 4B" in proc.stderr
    assert (demo / "before").read_bytes() == b"keep"


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
def test_offline_quickstart_with_native_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace only inference so file identities and undo still use the macOS helper."""
    data_dir = tmp_path / "offline"
    demo_dir = tmp_path / "demo"
    monkeypatch.setenv("DAHRI_DATA_DIR", str(data_dir))
    update_chat_provider(load_config(data_dir), "local")
    monkeypatch.setattr(OptionalChat, "installed", property(lambda _: True))
    monkeypatch.setattr(cmd_demo_eval, "LocalQwenInferenceAdapter", lambda **_: FakeInferenceAdapter())
    result = CliRunner().invoke(cli, ["demo", "seed", "--dir", str(demo_dir), "--json"])
    assert result.exit_code == 0, result.exception
    seeded = json.loads(result.output)
    assert seeded["staged_batches"] >= 1 and seeded["indexed_files"] >= 1
    _verify_seeded_workspace(data_dir, demo_dir, inference=FakeInferenceAdapter())


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
def test_t33_cold_start_demo_quickstart_full_journey_e2e(live_qwen_config: DahriConfig) -> None:
    """Run real inference only with a copy of an activated private pack."""
    data_dir = live_qwen_config.data_dir
    demo_dir = data_dir / "demo_workspace"

    # 1. Cold-start `dahri demo seed` (measure TTHW < 120s)
    t_seed_start = time.perf_counter()
    seed_proc = _run_dahri_entry(
        ["demo", "seed", "--dir", str(demo_dir), "--json"],
        data_dir=data_dir,
        timeout_s=120.0,
    )
    tthw_sec = time.perf_counter() - t_seed_start
    assert seed_proc.returncode == 0, f"seed failed:\nstdout={seed_proc.stdout}\nstderr={seed_proc.stderr}"
    seed_payload = json.loads(seed_proc.stdout)
    assert seed_payload["staged_batches"] >= 1
    assert seed_payload["indexed_files"] >= 1
    assert tthw_sec < 120.0, f"Cold-start TTHW exceeded 120s SLO: {tthw_sec:.2f}s"

    # 2. `dahri doctor --fast --json` -> 7/7 PASS, Qwen3.5 4B + 3-tier codesign
    doc_proc = _run_dahri_entry(["doctor", "--fast", "--json"], data_dir=data_dir, timeout_s=30.0)
    assert doc_proc.returncode == 0, f"doctor failed:\nstdout={doc_proc.stdout}\nstderr={doc_proc.stderr}"
    doc_payload = json.loads(doc_proc.stdout)
    assert doc_payload["overall_status"] == "ok", doc_payload
    assert len(doc_payload["checks"]) == 7
    assert all(c["status"] == "pass" for c in doc_payload["checks"])
    inference_check = next(c for c in doc_payload["checks"] if c["check_id"] == "local_qwen_inference")
    assert inference_check["detail"]["chat_model"] == "qwen3.5:4b"
    assert inference_check["detail"]["chat_model_ready"]
    native_storage_check = next(
        c for c in doc_payload["checks"] if c["check_id"] == "native_storage_engine"
    )
    assert native_storage_check["status"] == "pass"
    assert native_storage_check["detail"]["engine"] == "native"
    codesign_check = next(c for c in doc_payload["checks"] if c["check_id"] == "codesign_identity")
    assert codesign_check["detail"]["tier"] in {"ad_hoc", "self_signed", "apple_developer_hook"}

    # Installation and indexing alone don't establish that a worker returned tokens.
    with Database(live_qwen_config.db_path).read_connection() as conn:
        plans = [
            json.loads(row[0])
            for row in conn.execute("SELECT payload_summary_json FROM trace_spans WHERE phase = 'PLAN'")
        ]
    assert any(plan.get("ttft_ms") is not None for plan in plans), plans
    assert not any(plan.get("demo_fallback") for plan in plans), plans
    print(f"[LIVE] qwen3.5:4b ttft_ms={[plan.get('ttft_ms') for plan in plans]}")
    _verify_seeded_workspace(data_dir, demo_dir, tthw_sec=tthw_sec)


def _verify_seeded_workspace(
    data_dir: Path,
    demo_dir: Path,
    *,
    inference: FakeInferenceAdapter | None = None,
    tthw_sec: float | None = None,
) -> None:
    # Mount FastAPI over the same isolated workspace that the CLI seeded.
    cfg = load_config(data_dir=data_dir)
    db = Database(cfg.db_path)
    platform = MacOSPlatformAdapter(config=cfg, sandbox_extract=False)
    app = create_app(
        config=cfg,
        db=db,
        platform=platform,
        inference=inference,
    )
    session_token = json.loads(cfg.session_path.read_text(encoding="utf-8"))["token"]
    bearer_headers = {"Authorization": f"Bearer {session_token}"}
    csrf_headers = {
        "Origin": "http://127.0.0.1:47821",
        "X-Dahri-CSRF": "1",
    }

    try:
        with TestClient(app, base_url="http://127.0.0.1:47821") as client:
            # Cookie bootstrap (POST /auth/nonce -> GET /auth/bootstrap)
            r_nonce = client.post("/api/v1/auth/nonce", headers=bearer_headers)
            assert r_nonce.status_code == 200
            nonce = r_nonce.json()["nonce"]
            r_boot = client.get(f"/api/v1/auth/bootstrap?nonce={nonce}", follow_redirects=False)
            assert r_boot.status_code == 302

            # 3. W1 end-to-end: GET /inbox -> approve -> byte-identical disk check -> 1-click Undo
            r_inbox = client.get("/api/v1/inbox")
            assert r_inbox.status_code == 200
            inbox_items = r_inbox.json()
            assert len(inbox_items) >= 1

            target_batch = next(
                (
                    b
                    for b in inbox_items
                    if b["status"] in ("AWAITING_APPROVAL", "AUTO_READY")
                    and len(b["plan"]["actions"]) >= 1
                ),
                None,
            )
            assert target_batch is not None, f"No actionable batch found in inbox: {inbox_items}"
            plan_id = target_batch["plan_id"]
            batch_id = target_batch["batch_id"]
            first_action = target_batch["plan"]["actions"][0]
            src_path = Path(first_action["source_path"])
            assert src_path.is_file()
            pre_sha256 = hashlib.sha256(src_path.read_bytes()).hexdigest()

            r_decide = client.post(
                f"/api/v1/inbox/{plan_id}/decide",
                headers=csrf_headers,
                json={"decision": "approve", "reviewed_path_hash": target_batch["path_hash"]},
            )
            assert r_decide.status_code == 200, r_decide.text
            commit_data = r_decide.json()
            assert commit_data["status"] == "VERIFIED"
            post_path = Path(commit_data["entries"][0]["post_path"])
            assert post_path.is_file()
            assert hashlib.sha256(post_path.read_bytes()).hexdigest() == pre_sha256

            r_undo = client.post(
                f"/api/v1/ledger/{batch_id}/undo",
                headers=csrf_headers,
                json={},
            )
            assert r_undo.status_code == 200, r_undo.text
            undo_data = r_undo.json()
            assert undo_data["status"] == "ROLLED_BACK"
            assert undo_data["restored_count"] >= 1
            assert src_path.is_file()
            assert hashlib.sha256(src_path.read_bytes()).hexdigest() == pre_sha256

            # 4. W2 end-to-end: GET /api/v1/search?q=연세 (<100ms) + read-only MCP tools
            r_search = client.get("/api/v1/search?q=연세&limit=10")
            assert r_search.status_code == 200, r_search.text
            search_data = r_search.json()
            assert search_data["latency_ms"] < 100, f"Search latency exceeded 100ms: {search_data['latency_ms']}ms"

            mcp_svc = ReadOnlyMcpService(db=db, config=cfg)
            mcp_search = mcp_svc.dahri_search_files("연세", limit=10)
            assert "hits" in mcp_search
            mcp_xray = mcp_svc.dahri_get_storage_xray()
            assert mcp_xray["available"] is True

            # 5. W3 end-to-end: GET /storage/xray (cached) + L3 quarantine-plan + Rule-of-Two approve + Undo
            r_xray = client.get("/api/v1/storage/xray")
            assert r_xray.status_code == 200, r_xray.text
            assert r_xray.json()["xray"]["scan_status"] in ("complete", "partial", "unavailable")
            assert r_xray.json()["xray"]["mole_version"] is None

            # Seed a clean non-git disposable cache directory inside w3_diagnostic_roots
            w3_root = cfg.w3_diagnostic_roots[0]
            w3_root.mkdir(parents=True, exist_ok=True)
            cache_dir = w3_root / "disposable_build_cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            cache_payload = cache_dir / "artifact.bin"
            cache_payload.write_bytes(b"rebuildable-cache-payload-12345")
            cache_sha = hashlib.sha256(cache_payload.read_bytes()).hexdigest()

            r_qplan = client.post(
                "/api/v1/storage/quarantine-plan",
                headers=csrf_headers,
                json={"paths": [str(cache_dir)], "reason_note": "Quickstart E2E L3 quarantine test"},
            )
            assert r_qplan.status_code == 200, r_qplan.text
            q_data = r_qplan.json()
            assert q_data["verdict"]["effective_autonomy_tier"] == "L3"
            assert q_data["verdict"]["additional_confirmation_required"] is True

            # L3 Rule-of-Two requires second_factor_checked=True
            r_q_commit = client.post(
                f"/api/v1/inbox/{q_data['plan_id']}/decide",
                headers=csrf_headers,
                json={
                    "decision": "approve", "second_factor_checked": True,
                    "reviewed_path_hash": q_data["path_hash"],
                },
            )
            assert r_q_commit.status_code == 200, r_q_commit.text
            q_commit_data = r_q_commit.json()
            assert q_commit_data["status"] == "VERIFIED"
            assert not cache_dir.exists()
            q_post_dir = Path(q_commit_data["entries"][0]["post_path"])
            assert str(q_post_dir) == q_data["plan"]["actions"][0]["intended_path"]
            assert q_post_dir.is_dir()

            # 1-Click Undo restores quarantined directory cleanly
            r_q_undo = client.post(
                f"/api/v1/ledger/{q_data['batch_id']}/undo",
                headers=csrf_headers,
                json={},
            )
            assert r_q_undo.status_code == 200, r_q_undo.text
            assert r_q_undo.json()["status"] == "ROLLED_BACK"
            assert cache_dir.is_dir()
            assert hashlib.sha256(cache_payload.read_bytes()).hexdigest() == cache_sha

            # 6. Security end-to-end: POST /api/v1/audit/sabotage -> 5/5 all_defended=True
            r_audit = client.post("/api/v1/audit/sabotage", headers=csrf_headers, json={})
            assert r_audit.status_code == 200, r_audit.text
            audit_data = r_audit.json()
            assert audit_data["all_defended"] is True
            assert audit_data["passed_count"] == 5
            assert audit_data["total_count"] == 5
    finally:
        platform.close()

    # 7. `dahri demo reset` completes cleanly in < 5s
    t_reset_start = time.perf_counter()
    reset_proc = _run_dahri_entry(
        ["demo", "reset", "--dir", str(demo_dir), "--json"],
        data_dir=data_dir,
        timeout_s=15.0,
    )
    reset_sec = time.perf_counter() - t_reset_start
    assert reset_proc.returncode == 0, f"reset failed:\nstdout={reset_proc.stdout}\nstderr={reset_proc.stderr}"
    reset_payload = json.loads(reset_proc.stdout)
    assert reset_payload["reset_ok"] is True
    assert not demo_dir.exists()
    assert reset_sec < 5.0, f"Demo reset exceeded 5s SLO: {reset_sec:.2f}s"

    if tthw_sec is not None:
        print(
            f"\n[QUICKSTART_E2E_METRICS] TTHW_seed={tthw_sec:.2f}s (<120s) | "
            f"search_ms={search_data['latency_ms']}ms (<100ms) | "
            f"sabotage=5/5 | reset={reset_sec:.2f}s (<5s)"
        )
