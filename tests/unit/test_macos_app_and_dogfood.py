"""Unit tests for Issue #15: M3 Pro 18 GiB [inference] overrides, FastAPI lifespan/FSEvents watcher, and dogfood CLI."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from dahri_core.api.app import create_app
from dahri_core.cli.main import app as cli_app
from dahri_core.config import (
    BUDGET_8192,
    DahriConfig,
    InferenceOverrides,
    load_config,
    write_default_config,
)
from dahri_core.db.connection import Database
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import HostThermalMemoryState


def test_inference_overrides_roundtrip_and_m3_pro_18gb_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DAHRI_MODEL_PROFILE", raising=False)
    data_dir = tmp_path / "dahri-m3pro"
    cfg = DahriConfig(
        data_dir=data_dir,
        model_profile="compact-qwen-4b-q4",
        inference_overrides=InferenceOverrides(
            backend="ollama_local",
            chat_model="qwen3-vl:8b",
            vlm_model="qwen3-vl:8b",
            embed_model="bge-m3",
            num_ctx=8192,
            keep_alive="5m",
            concurrency=1,
        ),
    )
    write_default_config(cfg, overwrite=True)

    loaded = load_config(data_dir)
    assert loaded.inference_overrides is not None
    assert loaded.inference_overrides.chat_model == "qwen3-vl:8b"
    assert loaded.inference_overrides.num_ctx == 8192

    m3_pro_18gb = HostThermalMemoryState(
        ram_total_bytes=18 * 1024**3,
        ram_used_bytes=7 * 1024**3,
        memory_pressure="normal",
        thermal_state="nominal",
    )
    spec = loaded.profile_registry().resolve_profile(
        host_state=m3_pro_18gb,
        config_profile=loaded.model_profile,
        omlx_models=[],
    )
    assert spec.profile_id == "compact-qwen-4b-q4"
    assert spec.backend == "ollama_local"
    assert spec.chat_model == "qwen3-vl:8b"
    assert spec.vlm_model == "qwen3-vl:8b"
    assert spec.embed_model == "bge-m3"
    assert spec.num_ctx == 8192
    assert spec.keep_alive == "5m"
    assert spec.context_budget == BUDGET_8192


def test_fastapi_lifespan_reconciles_and_fsevents_watcher_auto_stages(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "dahri-watch"
    inbox_dir = tmp_path / "inbox"
    inbox_dir.mkdir(parents=True)

    cfg = DahriConfig(
        data_dir=data_dir,
        w1_managed_roots=[inbox_dir],
    )
    cfg.ensure_data_dirs()

    fake_platform = InMemoryFakePlatformAdapter()
    img_path = inbox_dir / "screenshot_das6035.png"
    from PIL import Image

    Image.new("RGB", (64, 64), color=(255, 255, 255)).save(img_path, format="PNG")
    fake_platform.seed_file(
        img_path,
        content=img_path.read_bytes(),
        ocr_text="DAS6035 AI 에이전트 설계 및 응용 기말 과제 슬라이드 평가 기준 안내 2026-12-18",
    )
    fake_platform.push_watch_event(img_path, kind="created")

    fake_inf = FakeInferenceAdapter(profile_id="workstation-qwen38-q4")
    app = create_app(
        config=cfg,
        platform=fake_platform,
        inference=fake_inf,
        enable_watcher=True,
        watcher_debounce_s=0.02,
        session_token="test-token-watch",
    )

    with TestClient(app) as client:
        # Poll briefly until background FSEvents task stages the pushed file and publishes SSE
        staged_items: list[dict[str, object]] = []
        has_batch_event = False
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            resp = client.get(
                "/api/v1/inbox",
                headers={"Authorization": "Bearer test-token-watch"},
            )
            assert resp.status_code == 200
            staged_items = resp.json()
            replay = app.state.dahri.broadcaster.replay_since(0)
            has_batch_event = any(ev.event_type == "batch_staged" for ev in replay)
            if staged_items and has_batch_event:
                break
            time.sleep(0.05)

        assert len(staged_items) >= 1
        assert has_batch_event


@pytest.mark.parametrize("mode", ["watcher", "manual", "scope-changed"])
def test_menu_status_responds_while_scan_waits_for_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    from collections.abc import Iterator
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    watch = mode == "watcher"
    root = (tmp_path / "inbox").resolve()
    root.mkdir()
    platform = InMemoryFakePlatformAdapter()
    if watch:
        platform.push_watch_event(root, kind="rescan_required")
    app = create_app(
        config=DahriConfig(data_dir=tmp_path / "data", w1_managed_roots=[root]),
        platform=platform,
        inference=FakeInferenceAdapter(profile_id="workstation-qwen38-q4"),
        enable_watcher=watch,
        watcher_debounce_s=0,
        session_token="test-status",
    )
    entered, release, expired = Event(), Event(), Event()
    real_iterdir = Path.iterdir

    def wait_for_folder(path: Path) -> Iterator[Path]:
        if path == root:
            entered.set()
            if not release.wait(2):
                expired.set()
        return real_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", wait_for_folder)
    headers = {"Authorization": "Bearer test-status"}
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        pending = None if watch else pool.submit(client.post, "/api/v1/scan", headers=headers)
        try:
            assert entered.wait(3)
            assert client.get("/api/v1/steward/status", headers=headers).status_code == 200
            assert not expired.is_set(), "Menu status waited for the directory listing"
            if mode == "scope-changed":
                state = app.state.dahri
                assert client.portal is not None
                client.portal.call(
                    state.apply_config, state.config.model_copy(update={"w1_managed_roots": []})
                )
        finally:
            release.set()
        if pending is not None:
            assert pending.result(timeout=3).status_code == (403 if mode == "scope-changed" else 202)


def test_dogfood_status_cli_json_and_markdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "dahri-dogfood-cli"
    monkeypatch.setenv("DAHRI_DATA_DIR", str(data_dir))
    monkeypatch.delenv("DAHRI_MODEL_PROFILE", raising=False)

    cfg = DahriConfig.from_data_dir(data_dir)
    write_default_config(cfg, overwrite=True)
    db = Database(cfg.db_path)
    db.apply_migrations()

    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO files(
                file_id, volume_uuid, inode, sha256_head64k, current_path,
                basename_nfc, ext, uttype, size_bytes, mtime_ns, is_dataless, contains_pii
            ) VALUES
                ('f-1', 'VOL-1', 101, 'aaa', '/tmp/a.png', 'a.png', '.png', 'public.png', 100, 1, 0, 0),
                ('f-2', 'VOL-1', 102, 'bbb', '/tmp/otp.png', 'otp.png', '.png', 'public.png', 200, 2, 0, 1)
            """
        )
        conn.execute(
            """
            INSERT INTO action_batches(
                batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                policy_version, model_digest, prompt_hash, plan_json, verdict_json
            ) VALUES
                ('B-1', 'P-1', 'R-1', 'fsevents', 'L2', 'VERIFIED', '1.0', 'qwen3-vl:8b', 'h1', '{}', '{}'),
                ('B-2', 'P-2', 'R-2', 'manual', 'L2', 'ROLLED_BACK', '1.0', 'qwen3-vl:8b', 'h2', '{}', '{}')
            """
        )
        conn.execute(
            """
            INSERT INTO episodic_memories(
                memory_id, scope, scope_key, pattern_json, correction_json, evidence_note, hit_count
            ) VALUES
                ('M-1', 'folder_project', 'DAS6035', '{}', '{}', '강의 슬라이드는 Courses로 이동', 3)
            """
        )
        conn.execute(
            """
            INSERT INTO trace_spans(
                span_id, run_id, batch_id, step_index, phase, latency_ms, prefix_cache_hit_pct
            ) VALUES
                ('S-1', 'R-1', 'B-1', 1, 'PLAN', 420, 82.5)
            """
        )

    runner = CliRunner()
    res_json = runner.invoke(cli_app, ["dogfood", "status", "--json"])
    assert res_json.exit_code == 0, res_json.output
    payload = json.loads(res_json.stdout)
    assert payload["observed_files"] == 2
    assert payload["pii_redacted_files"] == 1
    assert payload["batches_by_status"]["VERIFIED"] == 1
    assert payload["batches_by_status"]["ROLLED_BACK"] == 1
    assert payload["corrections_logged"] == 1
    assert payload["median_plan_latency_ms"] == 420

    res_md = runner.invoke(cli_app, ["dogfood", "status", "--markdown"])
    assert res_md.exit_code == 0, res_md.output
    assert "## EXP-009 실사용 도그푸딩 스냅샷" in res_md.stdout
    assert "강의 슬라이드는 Courses로 이동" in res_md.stdout


def test_balanced_8b_dual_backend_and_per_profile_selection_cli_and_api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "dahri-profiles"
    monkeypatch.setenv("DAHRI_DATA_DIR", str(data_dir))
    monkeypatch.delenv("DAHRI_MODEL_PROFILE", raising=False)

    cfg = DahriConfig.from_data_dir(data_dir)
    write_default_config(cfg, overwrite=True)

    # 1. Zero-config 18 GiB M3 Pro -> Priority 2 default (compact-qwen-4b-q4, qwen3-vl:4b, 4096)
    m3_pro_18gb = HostThermalMemoryState(
        ram_total_bytes=18 * 1024**3,
        ram_used_bytes=6 * 1024**3,
        memory_pressure="normal",
        thermal_state="nominal",
    )
    reg = cfg.profile_registry()
    auto_spec = reg.resolve_profile(host_state=m3_pro_18gb, omlx_models=[])
    assert auto_spec.profile_id == "compact-qwen-4b-q4"
    assert auto_spec.chat_model == "qwen3-vl:4b"
    assert auto_spec.num_ctx == 4096
    assert auto_spec.keep_alive == "60s"

    # 2. Priority 1 (balanced-qwen-8b-q4): Ollama qwen3-vl:8b by default, or oMLX Qwen3-VL-8B-4bit when live
    bal_ollama = reg.resolve_profile(
        host_state=m3_pro_18gb,
        config_profile="balanced-qwen-8b-q4",
        omlx_models=[],
    )
    assert bal_ollama.profile_id == "balanced-qwen-8b-q4"
    assert bal_ollama.backend == "ollama_local"
    assert bal_ollama.chat_model == "qwen3-vl:8b"
    assert bal_ollama.embed_model == "bge-m3"
    assert bal_ollama.num_ctx == 8192
    assert bal_ollama.keep_alive == "5m"

    bal_omlx = reg.resolve_profile(
        host_state=m3_pro_18gb,
        config_profile="balanced-qwen-8b-q4",
        omlx_models=["mlx-community/Qwen3-VL-8B-Instruct-4bit"],
    )
    assert bal_omlx.profile_id == "balanced-qwen-8b-q4"
    assert bal_omlx.backend == "openai_compat_local"
    assert bal_omlx.chat_model == "mlx-community/Qwen3-VL-8B-Instruct-4bit"
    assert bal_omlx.vlm_model == "mlx-community/Qwen3-VL-8B-Instruct-4bit"
    assert bal_omlx.embed_model == "bge-m3"
    assert bal_omlx.num_ctx == 8192

    # 3. CLI `dahri profile use` persists per-profile [profiles.<id>] model selection cleanly
    runner = CliRunner()
    use_res = runner.invoke(
        cli_app,
        [
            "profile",
            "use",
            "balanced-qwen-8b-q4",
            "--backend",
            "openai_compat_local",
            "--model",
            "mlx-community/Qwen3-VL-8B-Instruct-4bit",
            "--json",
        ],
    )
    assert use_res.exit_code == 0, use_res.output
    use_payload = json.loads(use_res.stdout)
    assert use_payload["active_profile"] == "balanced-qwen-8b-q4"
    assert use_payload["active_spec"]["chat_model"] == "mlx-community/Qwen3-VL-8B-Instruct-4bit"

    list_res = runner.invoke(cli_app, ["profile", "list", "--json"])
    assert list_res.exit_code == 0, list_res.output
    list_payload = json.loads(list_res.stdout)
    assert len(list_payload["profiles"]) == 4
    assert list_payload["configured_profile"] == "balanced-qwen-8b-q4"

    # 4. FastAPI GET /api/v1/profiles & POST /api/v1/profiles/select hot-reloads profile
    reloaded_cfg = load_config(data_dir)
    app = create_app(
        config=reloaded_cfg,
        platform=InMemoryFakePlatformAdapter(),
        inference=FakeInferenceAdapter(profile_id="workstation-qwen38-q4"),
        session_token="prof-token",
    )
    headers = {"Authorization": "Bearer prof-token"}
    with TestClient(app) as client:
        r_list = client.get("/api/v1/profiles", headers=headers)
        assert r_list.status_code == 200
        assert len(r_list.json()["profiles"]) == 4

        r_sel = client.post(
            "/api/v1/profiles/select",
            headers=headers,
            json={
                "profile_id": "balanced-qwen-8b-q4",
                "backend": "ollama_local",
                "chat_model": "qwen3-vl:8b",
                "vlm_model": "qwen3-vl:8b",
                "num_ctx": 8192,
                "keep_alive": "5m",
            },
        )
        assert r_sel.status_code == 200
        assert r_sel.json()["active_profile"] == "balanced-qwen-8b-q4"
        assert r_sel.json()["active_spec"]["chat_model"] == "qwen3-vl:8b"

        r_health = client.get("/api/v1/health", headers=headers)
        assert r_health.status_code == 200
        assert r_health.json()["active_profile"] == "balanced-qwen-8b-q4"
        assert r_health.json()["active_model"] == "qwen3-vl:8b"
        assert r_health.json()["configured_profile"] == "balanced-qwen-8b-q4"
