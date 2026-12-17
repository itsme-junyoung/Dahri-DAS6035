"""Unit, API, Security & CLI tests for Issue #36 Local Model Onboarding & Developer Debug Logging."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from dahri_core.adapters.local_qwen_inference import LocalQwenInferenceAdapter
from dahri_core.api.app import _sanitize_bootstrap_next, create_app
from dahri_core.api.sse import SseBroadcaster
from dahri_core.cli.main import app as cli_app
from dahri_core.config import (
    GIB,
    DahriConfig,
    InferenceOverrides,
    load_config,
    model_matches_installed,
    validate_loopback_url,
    write_default_config,
)
from dahri_core.db.connection import Database
from dahri_core.errors import (
    BatchAlreadyCommittingError,
    LocalInferenceUnavailableError,
    ValidationDahriError,
)
from dahri_core.models.manager import LocalModelManager, validate_model_tag
from dahri_core.observability.debug_log import DebugActivityLogger
from dahri_core.policy.seatbelt import build_inference_sandbox_cmd
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter


def _build_test_config(tmp_path: Path) -> DahriConfig:
    cfg = DahriConfig(
        data_dir=tmp_path / "dahri-data",
        w1_managed_roots=[tmp_path / "inbox"],
    )
    cfg.ensure_data_dirs()
    write_default_config(cfg, overwrite=True)
    return cfg


def test_model_matches_installed_fixes_bge_m3_false_positive() -> None:
    """Reproduces M5 Max bug: Ollama having only bge-m3:latest must NOT satisfy qwen3-vl:4b/8b."""
    ollama_only_bge = ["bge-m3:latest"]
    assert model_matches_installed("bge-m3", ollama_only_bge) is True
    assert model_matches_installed("library/bge-m3", ollama_only_bge) is True
    assert model_matches_installed("qwen3-vl:4b", ollama_only_bge) is False
    assert model_matches_installed("qwen3-vl:8b", ollama_only_bge) is False
    assert model_matches_installed("qwen3:1.7b-q4_K_M", ollama_only_bge) is False

    # Explicit tag must never match a different tag
    assert model_matches_installed("qwen3-vl:4b", ["qwen3-vl:8b"]) is False
    assert model_matches_installed("qwen3-vl:4b", ["library/qwen3-vl:4b"]) is True

    assert not model_matches_installed(
        "Qwen3.8-27B-Uncensored-oQ4e-mtp", ["Qwen3.8-27B-Custom-Q4"]
    )


@pytest.mark.parametrize(
    ("ram", "models", "expected"),
    [
        (11, [], "qwen3:1.7b-q4_K_M"),
        (12, [], "qwen3-vl:4b"),
        (16, [], "qwen3-vl:4b"),
        (18, [], "qwen3-vl:4b"),
        (31, ["Qwen3.8-27B-Uncensored-oQ4e-mtp"], "qwen3-vl:4b"),
        (32, [], "qwen3-vl:4b"),
        (32, ["Qwen3.8-custom"], "qwen3-vl:4b"),
        (32, ["Qwen3.8-27B-Uncensored-oQ4e-mtp"], "Qwen3.8-27B-Uncensored-oQ4e-mtp"),
    ],
)
async def test_auto_recommendation_matches_active_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ram: int, models: list[str], expected: str
) -> None:
    monkeypatch.delenv("DAHRI_MODEL_PROFILE", raising=False)
    manager = LocalModelManager(
        ram_bytes_fn=lambda: ram * GIB,
        probe_omlx_fn=lambda _: (True, models, 0.5),
        probe_ollama_fn=lambda _: (True, ["qwen3-vl:4b"], 0.4),
        binary_locator=lambda _: None,
    )
    status = await manager.inspect_status(DahriConfig(data_dir=tmp_path))
    assert status.recommended_profile == status.active_profile
    assert status.selection_source == "auto"
    assert status.active_model == status.recommended_model == expected
    assert status.recommendation_reason
    assert next(p.chat_model for p in status.profiles if p.is_active) == expected


async def test_env_pinned_model_uses_its_own_server_and_preserves_embedding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DAHRI_MODEL_PROFILE", "compact-qwen-4b-q4")
    cfg = DahriConfig(
        data_dir=tmp_path,
        model_profile="edge-qwen-2b-q4",
        profile_overrides={
            "compact-qwen-4b-q4": InferenceOverrides(
                base_url="http://localhost:11492",
                chat_model="saved:4b",
            ),
            "workstation-qwen38-q4": InferenceOverrides(
                base_url="http://localhost:8111/v1",
                chat_model="custom-27b",
            ),
        },
    )
    manager = LocalModelManager(
        ram_bytes_fn=lambda: 32 * GIB,
        probe_omlx_fn=lambda url: (True, ["custom-27b"] if ":8111/" in url else [], 0.5),
        probe_ollama_fn=lambda url: (
            True,
            ["saved:4b", "bge-m3:latest"] if url == cfg.ollama_base_url else [],
            0.4,
        ),
        binary_locator=lambda _: None,
    )
    status = await manager.inspect_status(cfg)
    assert status.selection_source == "environment"
    assert status.configured_profile == "edge-qwen-2b-q4"
    assert status.active_model == "saved:4b"
    assert status.recommended_model == "custom-27b"
    assert not status.active_chat_model_ready
    assert status.active_embed_model_ready
    # The already active model takes precedence over newly discovered catalog names.
    running = cfg.profile_registry().resolve_profile().model_copy(update={"chat_model": "old:4b"})
    current = await manager.inspect_status(cfg, active_spec=running)
    assert next(p.chat_model for p in current.profiles if p.is_active) == "old:4b"


def test_env_pinned_selection_agrees_across_cli_health_and_profiles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = DahriConfig(
        data_dir=tmp_path,
        model_profile="edge-qwen-2b-q4",
        profile_overrides={
            "workstation-qwen38-q4": InferenceOverrides(
                base_url="http://localhost:8111/v1",
                chat_model="Qwen3.8-private",
            ),
        },
    )
    write_default_config(cfg)
    monkeypatch.setenv("DAHRI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DAHRI_MODEL_PROFILE", "workstation-qwen38-q4")

    def models(url: str) -> list[str]:
        return ["Qwen3.8-other"] if ":8111/" in url else ["Qwen3.8-private"]

    manager = LocalModelManager(
        ram_bytes_fn=lambda: 18 * GIB,
        probe_omlx_fn=lambda url: (True, models(url), 0.5),
        probe_ollama_fn=lambda _: (True, [], 0.4),
        binary_locator=lambda _: None,
    )
    inference = FakeInferenceAdapter()
    inference.reconfigure(cfg)
    platform = InMemoryFakePlatformAdapter()
    platform.set_host_governor(
        platform.probe_host_governor().model_copy(update={"memory_pressure": "critical"})
    )
    events = SseBroadcaster()
    app = create_app(
        config=cfg,
        model_manager=manager,
        platform=platform,
        inference=inference,
        session_token="pinned",
        broadcaster=events,
    )
    with TestClient(app, headers={"Authorization": "Bearer pinned"}) as client:
        health = client.get("/api/v1/health").json()
        profiles = client.get("/api/v1/profiles").json()
        assert not health["chat_model_ready"]
        assert not profiles["backend_ready"]
        assert health["inference_deferred"] is True
        assert health["profile_models"]["workstation-qwen38-q4"] == "Qwen3.8-private"
        # Saving an unchanged choice must not reset an open conversation.
        saved = client.post("/api/v1/profiles/select", json={"profile_id": "edge-qwen-2b-q4"})
        assert saved.status_code == 200
        assert saved.json()["active_spec"]["base_url"] == "http://localhost:8111/v1"
        assert not any(evt.event_type == "profile_changed" for evt in events.replay_since(0))

    def get(_client: httpx.Client, url: str) -> httpx.Response:
        data = [{"id": name} for name in models(url)]
        return httpx.Response(200, json={"data": data}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.Client, "get", get)
    result = CliRunner().invoke(cli_app, ["profile", "list", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["selection_scope"] == "next_start"
    for view in (health, profiles, json.loads(result.stdout)):
        assert view["selection_source"] == "environment"
        assert view["configured_profile"] == "edge-qwen-2b-q4"
        assert view["active_model"] == "Qwen3.8-private"
        assert view["recommended_model"] == "qwen3-vl:4b"


async def test_compact_worker_defers_under_load_then_serializes_chat_and_embedding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DAHRI_MODEL_PROFILE", raising=False)
    cfg = DahriConfig(
        data_dir=tmp_path,
        model_profile="compact-qwen-4b-q4",
        profile_overrides={
            "compact-qwen-4b-q4": InferenceOverrides(
                base_url="http://localhost:11492",
                concurrency=3,
            )
        },
    )
    platform = InMemoryFakePlatformAdapter()
    adapter = LocalQwenInferenceAdapter(config=cfg, probe_host=platform.probe_host_governor)
    selected = adapter.active_profile
    calls: list[str] = []
    running = peak = 0

    def worker(command: list[str], **kwargs: str) -> subprocess.CompletedProcess[str]:
        nonlocal running, peak
        op = json.loads(kwargs["input"])["op"]
        calls.append(op)
        assert "OMLX_PORT=8000" in command
        assert ("OLLAMA_PORT=11434" if op == "embed" else "OLLAMA_PORT=11492") in command
        running += 1
        peak = max(peak, running)
        time.sleep(0.02)
        running -= 1
        result = [[0.1]] if op == "embed" else "확인"
        return subprocess.CompletedProcess(command, 0, json.dumps({"ok": True, "result": result}))

    monkeypatch.setattr(subprocess, "run", worker)
    normal = platform.probe_host_governor()
    for pressure in ({"thermal_state": "serious"}, {"memory_pressure": "critical"}):
        platform.set_host_governor(normal.model_copy(update=pressure))
        with pytest.raises(LocalInferenceUnavailableError) as deferred:
            await adapter.converse("예시", history=[])
        assert deferred.value.details["subcode"] == "E_HOST_BUSY"
        assert await adapter.embed(["예시"]) == []
        assert adapter.active_profile == selected
    assert not calls
    platform.set_host_governor(normal)
    answer, vectors = await asyncio.gather(
        adapter.converse("예시", history=[]), adapter.embed(["예시"])
    )
    assert answer == "확인" and vectors == [[0.1]]
    assert peak == 1 and selected.concurrency == 1


def test_validate_loopback_url_ssrf_guards() -> None:
    assert validate_loopback_url("http://127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert (
        validate_loopback_url("http://localhost:8000", require_v1_path=True)
        == "http://localhost:8000/v1"
    )
    assert (
        validate_loopback_url("http://127.0.0.1:8080/v1/", require_v1_path=True)
        == "http://127.0.0.1:8080/v1"
    )

    bad_urls = [
        "https://api.openai.com/v1",
        "http://169.254.169.254:80",
        "http://user:pass@127.0.0.1:11434",
        "http://127.0.0.1:11434?x=1",
        "http://127.0.0.1:11434#frag",
        "http://127.0.0.1:80",
        "http://127.0.0.1:47821",  # Dahri control-plane port excluded
        "http://[::1]:11434",
        "http://127.0.0.1:11434/extra",
    ]
    for bad in bad_urls:
        with pytest.raises(ValidationDahriError) as exc_info:
            validate_loopback_url(bad, exclude_port=47821)
        assert exc_info.value.http_status == 400


def test_validate_model_tag_rejects_traversal_and_shell() -> None:
    assert validate_model_tag("qwen3-vl:4b") == "qwen3-vl:4b"
    assert validate_model_tag("qwen3:1.7b-q4_K_M") == "qwen3:1.7b-q4_K_M"
    for bad in ("qwen3:cloud", "qwen:4b-cloud", "qwen-cloud:latest", "../etc/passwd", "qwen3; rm -rf /", "model with spaces", "", "-leading"):
        with pytest.raises(ValidationDahriError):
            validate_model_tag(bad)


def test_seatbelt_parameterizes_custom_loopback_ports(tmp_path: Path) -> None:
    cfg = _build_test_config(tmp_path).model_copy(
        update={
            "omlx_base_url": "http://127.0.0.1:8123/v1",
            "ollama_base_url": "http://127.0.0.1:11499",
        }
    )
    cmd = build_inference_sandbox_cmd(
        ["/usr/bin/true"],
        config=cfg,
        infer_tmp_dir=tmp_path / "infer-tmp",
    )
    assert "OMLX_PORT=8123" in cmd
    assert "OLLAMA_PORT=11499" in cmd


def test_bootstrap_next_preserves_existing_and_new_deep_links() -> None:
    assert _sanitize_bootstrap_next("/?dev=1&logs=1") == "/?dev=1&logs=1"
    assert _sanitize_bootstrap_next("/?setup=models") == "/?setup=models"
    assert _sanitize_bootstrap_next("/ledger?tab=governance") == "/ledger?tab=governance"
    assert (
        _sanitize_bootstrap_next("/ledger?tab=history&batch_id=B-123")
        == "/ledger?tab=history&batch_id=B-123"
    )
    assert _sanitize_bootstrap_next("/?plan_id=P-001") == "/?plan_id=P-001"
    assert _sanitize_bootstrap_next("/traces") == "/traces"
    assert _sanitize_bootstrap_next("/storage") == "/storage"
    # Rejects open redirects, traversal, unknown keys, API paths
    for evil in (
        "//evil.com",
        "https://evil.com",
        "/\\evil.com",
        "/api/v1/health",
        "/?next=https://evil.com",
        "/?dev=1\r\nSet-Cookie: x=1",
        "/../etc/passwd",
    ):
        assert _sanitize_bootstrap_next(evil) == "/"


def test_debug_activity_logger_redaction_permissions_and_ephemeral_sse(tmp_path: Path) -> None:
    broadcaster = SseBroadcaster(maxlen=4)
    # Seed 1 domain event
    broadcaster.publish("batch_staged", run_id="r1", data={"batch_id": "B-1"})
    log_path = tmp_path / "logs" / "dahri-debug.jsonl"
    logger = DebugActivityLogger(
        log_path=log_path,
        broadcaster=broadcaster,
        level="DEBUG",
        maxlen=10,
    )

    for i in range(15):
        logger.emit(
            level="INFO",
            subsystem="inference",
            event=f"step_{i}",
            message=f"Bearer supersecret123 nonce=abc999 dahri_session=tok_{i}",
            fields={
                "authorization": "Bearer leaked",
                "nested": {"ocr_text": "SECRET SSN 123-45-6789", "ok_key": "visible"},
                "long_val": "x" * 400,
            },
        )

    # Ring cap enforced at maxlen=10
    entries, total = logger.tail(limit=50)
    assert total == 10
    assert len(entries) == 10
    latest = entries[-1]
    assert "supersecret123" not in latest.message
    assert "abc999" not in latest.message
    assert "tok_14" not in latest.message
    assert latest.fields["authorization"] == "[REDACTED]"
    assert latest.fields["nested"]["ocr_text"] == "[REDACTED]"
    assert latest.fields["nested"]["ok_key"] == "visible"
    assert len(latest.fields["long_val"]) <= 256

    # Ephemeral debug_log events did NOT evict domain event from SseBroadcaster replay ring
    replayed = broadcaster.replay_since(0)
    assert len(replayed) == 1
    assert replayed[0].event_type == "batch_staged"

    # File permissions must be 0600
    mode = stat.S_IMODE(os.stat(log_path).st_mode)
    assert mode == 0o600


@pytest.mark.asyncio
async def test_local_model_manager_streaming_pull_conflict_and_error(tmp_path: Path) -> None:
    cfg = _build_test_config(tmp_path)
    broadcaster = SseBroadcaster(maxlen=16)

    frames = [
        json.dumps({"status": "pulling manifest"}) + "\n",
        json.dumps({"status": "pulling abc", "completed": 50, "total": 100}) + "\n",
        json.dumps({"status": "verifying sha256 digest", "completed": 100, "total": 100}) + "\n",
        json.dumps({"status": "success"}) + "\n",
    ]

    class _SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for f in frames:
                await asyncio.sleep(0.02)
                yield f.encode("utf-8")

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/pull"
        return httpx.Response(200, stream=_SlowStream())

    mgr = LocalModelManager(
        broadcaster=broadcaster,
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(_handler),
            trust_env=False,
            follow_redirects=False,
        ),
        probe_omlx_fn=lambda _u: (False, [], None),
        probe_ollama_fn=lambda _u: (True, ["bge-m3:latest", "qwen3-vl:4b"], 8.5),
        binary_locator=lambda name: "/usr/local/bin/ollama" if name == "ollama" else None,
        ram_bytes_fn=lambda: 16 * GIB,
    )

    state = await mgr.start_pull(cfg, model="qwen3-vl:4b")
    assert state.active is True
    assert state.model == "qwen3-vl:4b"

    # Single-flight 409 conflict while active
    with pytest.raises(BatchAlreadyCommittingError) as conflict:
        await mgr.start_pull(cfg, model="qwen3-vl:8b")
    assert conflict.value.http_status == 409
    assert conflict.value.details.get("subcode") == "E_MODEL_PULL_IN_PROGRESS"

    # Wait for pull completion
    assert mgr._pull_task is not None
    await mgr._pull_task
    status = await mgr.inspect_status(cfg)
    assert status.active_pull is not None
    assert status.active_pull.phase == "completed"
    assert status.active_pull.percent == 100.0
    assert status.recommended_profile == "compact-qwen-4b-q4"
    await mgr.aclose()


@pytest.mark.asyncio
async def test_runtime_start_validates_the_configured_loopback_before_probing(tmp_path: Path) -> None:
    from unittest.mock import Mock, call

    cfg = _build_test_config(tmp_path)
    probe = Mock(side_effect=[(False, [], None), (True, [], 1)])
    spawn = Mock()
    mgr = LocalModelManager(
        exclude_port=47822,
        probe_ollama_fn=probe,
        process_spawner=spawn,
        binary_locator=lambda _: "/test/ollama",
    )
    for invalid in ("http://0.0.0.0:11434", "http://localhost:47822"):
        with pytest.raises(ValidationDahriError):
            await mgr.start_ollama_runtime(cfg.model_copy(update={"ollama_base_url": invalid}))
    probe.assert_not_called()
    spawn.assert_not_called()

    local = "http://localhost:11439"
    result = await mgr.start_ollama_runtime(cfg.model_copy(update={"ollama_base_url": local + "/"}))
    assert result.started and probe.call_args_list == [call(local), call(local)]
    assert spawn.call_args.args[1]["OLLAMA_HOST"] == "localhost:11439"


@pytest.mark.asyncio
async def test_local_model_manager_detects_http200_ndjson_error_and_cancels(tmp_path: Path) -> None:
    cfg = _build_test_config(tmp_path)

    def _err_handler(_req: httpx.Request) -> httpx.Response:
        body = (json.dumps({"error": "pull model manifest: file does not exist"}) + "\n").encode()
        return httpx.Response(200, content=body)

    mgr = LocalModelManager(
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(_err_handler),
            trust_env=False,
            follow_redirects=False,
        ),
        probe_omlx_fn=lambda _u: (False, [], None),
        probe_ollama_fn=lambda _u: (True, [], 5.0),
    )
    await mgr.start_pull(cfg, model="nonexistent:latest")
    assert mgr._pull_task is not None
    await mgr._pull_task
    assert mgr._pull_state is not None
    assert mgr._pull_state.phase == "error"
    assert "does not exist" in (mgr._pull_state.error or "")

    # Runtime start when binary missing returns clean non-500 result
    mgr_no_bin = LocalModelManager(
        probe_ollama_fn=lambda _u: (False, [], None),
        binary_locator=lambda _name: None,
    )
    start_res = await mgr_no_bin.start_ollama_runtime(cfg)
    assert start_res.started is False
    assert start_res.reachable is False
    assert start_res.binary_path is None


def test_existing_ollama_requires_a_local_inventory_and_verified_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _build_test_config(tmp_path)
    db = Database(cfg.db_path)
    db.apply_migrations()
    before = cfg.config_path.read_bytes()
    # The live adapter and status manager must both see the synthetic 18 GiB host.
    monkeypatch.setattr("dahri_core.config.detect_host_ram_bytes", lambda: 18 * GIB)
    inference = LocalQwenInferenceAdapter(config=cfg, spec=cfg.profile_registry().get("compact-qwen-4b-q4"))
    original = inference.active_profile
    endpoint = "http://127.0.0.1:11439"
    name, digest = "tiny:latest", "a" * 64
    details = {"format": "gguf", "parameter_size": "950M"}
    local = {"name": name, "digest": digest, "details": details}
    calls: list[str] = []
    prompts: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        calls.append(request.url.path)
        if request.url.port != 11439:
            return httpx.Response(200, json={"error": "no inventory"})
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.22"})
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [
            local,
            {**local, "name": "model:cloud"},
            {**local, "name": "alias:latest", "remote_model": "remote"},
            {**local, "name": "mlx:latest", "details": {"format": "mlx"}},
            {**local, "name": "bad:latest", "digest": ""},
        ]})

    async def respond(self: LocalQwenInferenceAdapter, message: str, *, history: list[object]) -> str:
        assert self.active_profile.chat_model == name and self.active_profile.base_url == endpoint
        assert history == []
        prompts.append(message)
        if len(prompts) == 2:
            local["digest"] = "b" * 64
        return "확인" if len(prompts) > 1 else "확인할 수 없습니다."

    monkeypatch.setattr(LocalQwenInferenceAdapter, "converse", respond)
    mgr = LocalModelManager(
        http_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        probe_omlx_fn=lambda _: (False, [], None),
        probe_ollama_fn=lambda url: (url == endpoint, [name], 1.0),
        binary_locator=lambda _: None,
        ram_bytes_fn=lambda: 18 * GIB,
    )
    token = "synthetic-connection-test"
    app = create_app(
        config=cfg, db=db, platform=InMemoryFakePlatformAdapter(),
        inference=inference, model_manager=mgr, session_token=token,
    )
    inspect = "/api/v1/models/ollama/inspect"
    select = "/api/v1/profiles/select"
    body = {"profile_id": "ollama-custom", "base_url": endpoint, "chat_model": name, "expected_digest": digest}
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as client:
        for url in ("https://example.com:11434", "http://[", "http://localhost:47821", endpoint + "/api"):
            assert client.post(inspect, json={"base_url": url}).status_code == 400
        assert not calls
        assert client.post(inspect, json={"base_url": "http://localhost:11438"}).status_code == 503
        assert client.post("/api/v1/models/verify", json={"profile_id": "ollama-custom"}).status_code == 400
        result = client.post(inspect, json={"base_url": endpoint + "/"})
        assert result.json() == {
            "base_url": endpoint, "version": "0.40.22",
            "models": [{"name": name, "digest": digest, "parameter_size": "950M"}],
        }
        assert calls[-2:] == ["/api/version", "/api/tags"]
        assert client.post(select, json={**body, "chat_model": "alias:latest"}).status_code == 400
        assert client.post(select, json={**body, "expected_digest": "c" * 64}).status_code == 400
        assert not prompts
        assert client.post(select, json=body).status_code == 503
        assert client.post(select, json=body).status_code == 400  # Tag changed during generation.
        assert len(prompts) == 2
        assert cfg.config_path.read_bytes() == before
        assert inference.active_profile == original
        local["digest"] = digest
        response = client.post(select, json=body)
        assert response.status_code == 200
        assert response.json()["active_spec"]["profile_id"] == "ollama-custom"
        assert response.json()["recommended_profile"] == "compact-qwen-4b-q4"
        health = client.get("/api/v1/health").json()
        assert health["ollama_ok"] is True and health["chat_model_ready"] is True
        assert name in health["models_loaded"]
        assert len(prompts) == 3 and set(prompts) == {"‘확인’ 두 글자만 답해 주세요."}
        saved = load_config(cfg.data_dir)
        spec = saved.profile_registry().get("ollama-custom")
        assert saved.conversation_provider == "profile"
        assert saved.model_profile == "ollama-custom" and spec == inference.active_profile
        assert spec.base_url == endpoint and spec.chat_model == name
        assert spec.vlm_model is None and spec.embed_model is None
        assert saved.ollama_base_url == cfg.ollama_base_url
        assert saved.profile_registry().get("compact-qwen-4b-q4") == original
        assert client.post(select, json={"profile_id": "auto"}).status_code == 200
        assert inference.active_profile == original
        assert client.post(select, json={"profile_id": "ollama-custom"}).status_code == 200
        assert len(prompts) == 4 and inference.active_profile == spec


def test_models_and_debug_api_routes_and_cli_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _build_test_config(tmp_path)
    db = Database(cfg.db_path)
    db.apply_migrations()
    plat = InMemoryFakePlatformAdapter()
    inf = FakeInferenceAdapter(profile_id="compact-qwen-4b-q4")

    broadcaster = SseBroadcaster(maxlen=32)
    dbg = DebugActivityLogger(log_path=cfg.debug_log_path, broadcaster=broadcaster, level="INFO")
    mgr = LocalModelManager(
        broadcaster=broadcaster,
        debug_logger=dbg,
        probe_omlx_fn=lambda _u: (False, [], None),
        probe_ollama_fn=lambda _u: (True, ["bge-m3:latest"], 11.2),
        binary_locator=lambda name: "/usr/local/bin/ollama" if name == "ollama" else None,
        ram_bytes_fn=lambda: 128 * GIB,
    )
    token = "test-bearer-token-issue36"
    app = create_app(
        config=cfg,
        db=db,
        platform=plat,
        inference=inf,
        broadcaster=broadcaster,
        debug_logger=dbg,
        model_manager=mgr,
        session_token=token,
    )
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(app) as client:
        r_status = client.get("/api/v1/models/status", headers=headers)
        assert r_status.status_code == 200
        body = r_status.json()
        assert body["host_ram_gib"] == 128.0
        assert body["ollama_reachable"] is True
        assert body["ollama_models"] == ["bge-m3:latest"]
        # FakeInferenceAdapter defaults to compact-qwen-4b-q4 (qwen3-vl:4b) -> NOT ready!
        assert body["active_chat_model_ready"] is False
        assert body["active_embed_model_ready"] is True
        assert body["active_overall_ready"] is False
        assert "qwen3-vl:4b" in body["active_missing_models"]

        # Verify connection
        r_verify = client.post("/api/v1/models/verify", headers=headers, json={})
        assert r_verify.status_code == 200
        assert r_verify.json()["overall_ready"] is False
        assert r_verify.json()["latency_ms"] == 11.2

        # Reject non-loopback endpoint update with HTTP 400
        r_bad_ep = client.patch(
            "/api/v1/models/endpoints",
            headers=headers,
            json={"ollama_base_url": "https://evil.example.com:11434"},
        )
        assert r_bad_ep.status_code == 400

        # Valid loopback endpoint update succeeds
        r_ok_ep = client.patch(
            "/api/v1/models/endpoints",
            headers=headers,
            json={"ollama_base_url": "http://127.0.0.1:11435"},
        )
        assert r_ok_ep.status_code == 200
        assert r_ok_ep.json()["ollama_base_url"] == "http://127.0.0.1:11435"

        # Debug level update + logs retrieval
        r_lvl = client.post("/api/v1/debug/level", headers=headers, json={"level": "DEBUG"})
        assert r_lvl.status_code == 200
        assert r_lvl.json()["level"] == "DEBUG"

        r_logs = client.get("/api/v1/debug/logs?limit=50", headers=headers)
        assert r_logs.status_code == 200
        logs_body = r_logs.json()
        assert logs_body["level"] == "DEBUG"
        assert len(logs_body["entries"]) >= 2

    # CLI `dahri logs` reads the rotating JSONL file cleanly
    monkeypatch.setenv("DAHRI_DATA_DIR", str(cfg.data_dir))
    runner = CliRunner()
    cli_res = runner.invoke(cli_app, ["logs", "--tail", "10", "--json"])
    assert cli_res.exit_code == 0
    lines = [ln for ln in cli_res.stdout.splitlines() if ln.strip()]
    assert len(lines) >= 2
    parsed = json.loads(lines[-1])
    assert "subsystem" in parsed and "event" in parsed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        "",
        '{"status":"pulling x","completed":50,"total":100}',
        'bad json\n{"status":"success"}',
        '{"status":"success"}\n{"error":"no space left"}',
        '{"status":"success"}\n{"status":"still pulling"}',
        '{"status":"success"}',  # Only the 8B model is installed
    ],
)
async def test_pull_needs_success_and_exact_inventory(tmp_path: Path, body: str) -> None:
    cfg = _build_test_config(tmp_path)
    mgr = LocalModelManager(
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, text=body))
        ),
        probe_ollama_fn=lambda _: (True, ["qwen3-vl:8b"], 1),
    )
    await mgr.start_pull(cfg, model="qwen3-vl:4b")
    assert mgr._pull_task
    await mgr._pull_task
    assert mgr._pull_state and mgr._pull_state.phase == "error"
    assert not mgr._pull_state.active and mgr._pull_state.percent < 100


@pytest.mark.asyncio
async def test_optional_chat_pull_is_private_opt_in_and_does_not_switch_provider(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock, Mock

    from dahri_core.models.optional_chat import CHAT_MODEL

    cfg = _build_test_config(tmp_path)
    address = "http://127.0.0.1:12349"

    def handle(request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith(address + "/api/")
        if request.url.path == "/api/pull":
            assert json.loads(request.content) == {"name": CHAT_MODEL, "stream": True, "runner": "llamacpp"}
            return httpx.Response(200, json={"status": "success"})
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.22"})
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [
            {"name": CHAT_MODEL, "digest": "b" * 64, "details": {"format": "gguf"}},
        ]})

    mgr = LocalModelManager(
        http_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        probe_ollama_fn=lambda url: (url == address, [CHAT_MODEL], 1.0),
    )
    pack = Mock(installed=True, install_engine=AsyncMock(), endpoint=AsyncMock(return_value=address), close=AsyncMock())
    mgr._optional = pack
    with pytest.raises(ValidationDahriError):
        await mgr.start_pull(cfg, model="other:4b", conversation_pack=True)
    pack.install_engine.assert_not_awaited()
    await mgr.start_pull(cfg, model=CHAT_MODEL, conversation_pack=True)
    assert mgr._pull_task
    await mgr._pull_task
    pack.install_engine.assert_awaited_once()
    pack.close.assert_awaited_once()
    assert mgr.chat_pull and mgr.chat_pull.phase == "completed"
    assert load_config(cfg.data_dir).conversation_provider == "apple"
    await mgr.aclose()


@pytest.mark.asyncio
async def test_pull_keeps_first_model_and_scopes_cancel(tmp_path: Path) -> None:
    cfg = _build_test_config(tmp_path)
    inventory = ["qwen3-vl:4b"]

    def pull(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{cfg.ollama_base_url}/api/pull"
        if json.loads(request.content)["name"] == "bge-m3":
            raise httpx.ReadTimeout("stalled")
        return httpx.Response(200, json={"status": "success"})

    mgr = LocalModelManager(
        http_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(pull)),
        probe_ollama_fn=lambda url: (url == cfg.ollama_base_url, inventory, 1),
        probe_omlx_fn=lambda _: (False, [], None),
    )
    first = await mgr.start_pull(cfg, model=inventory[0], additional_models=["bge-m3"])
    assert mgr._pull_task
    await mgr._pull_task
    spec = cfg.profile_registry().get("compact-qwen-4b-q4")
    status = await mgr.inspect_status(cfg, active_spec=spec)
    assert status.active_pull and status.active_pull.phase == "error"
    assert status.active_pull.model == "bge-m3"
    assert status.active_chat_model_ready and not status.active_embed_model_ready
    second = await mgr.start_pull(cfg, model="bge-m3")
    assert not (await mgr.cancel_pull(started_at=first.started_at)).cancelled
    assert (await mgr.cancel_pull(started_at=second.started_at)).cancelled
    assert mgr._pull_state and mgr._pull_state.phase == "cancelled"


@pytest.mark.asyncio
async def test_synthetic_probe_is_explicit_and_capability_specific(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock, Mock

    cfg = _build_test_config(tmp_path)
    spec = cfg.profile_registry().get("compact-qwen-4b-q4")
    inventory = [spec.chat_model, "bge-m3:latest"]
    mgr = LocalModelManager(
        probe_ollama_fn=lambda _: (True, inventory, 4.2),
        probe_omlx_fn=lambda _: (False, [], None),
    )
    adapter = Mock()
    adapter.converse = AsyncMock(
        side_effect=["확인", " “확인”입니다.", " ‘확인’! ", "확인할 수 없습니다.", "", RuntimeError("private")]
    )
    adapter.embed = AsyncMock(side_effect=[[[0.1] * 1024], [[0.1]], [[float("nan")] * 1024]])
    make_probe = Mock(return_value=adapter)
    assert (await mgr.inspect_status(cfg, active_spec=spec)).active_chat_model_ready
    make_probe.assert_not_called()
    for ok in (True, False, True, False, False, False):
        result = await mgr.verify_connection(cfg, active_spec=spec, make_probe=make_probe)
        assert result.chat_model_ready and result.overall_ready and result.verified is ok
        assert "private" not in result.message_ko
    make_probe.assert_called_with(spec)
    assert adapter.converse.await_args.kwargs["history"] == []
    adapter.embed.assert_not_called()
    for ok in (True, False, False):
        result = await mgr.verify_connection(
            cfg, active_spec=spec, make_probe=make_probe, capability="embed"
        )
        assert result.chat_model_ready and result.overall_ready and result.verified is ok
    custom = spec.model_copy(update={"base_url": "http://127.0.0.1:11439"})
    mgr = LocalModelManager(
        probe_ollama_fn=lambda url: (url == custom.base_url, inventory, 2.1),
        probe_omlx_fn=lambda _: (False, [], None),
    )
    adapter.converse = AsyncMock(return_value="확인")
    result = await mgr.verify_connection(cfg, active_spec=custom, make_probe=make_probe)
    assert result.verified and result.base_url == custom.base_url
    make_probe.assert_called_with(custom)
    inventory.clear()
    result = await mgr.verify_connection(cfg, active_spec=spec, make_probe=make_probe)
    assert not result.chat_model_ready and not result.overall_ready and not result.verified
    assert adapter.converse.await_count == 1
