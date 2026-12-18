"""Verify the private model boundary using a temporary server and the real worker."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig, load_config, write_default_config
from dahri_core.errors import LocalInferenceUnavailableError
from dahri_core.models.manager import LocalModelManager
from dahri_core.ports.platform import InMemoryFakePlatformAdapter

ENDPOINT = "/api/v1/models/ollama"
TAG = "local:exact"


@pytest.fixture
def local_server():
    calls = []
    replies = {
        "/api/version": {"version": "0.40.22"},
        "/api/tags": {"models": [{"name": TAG, "digest": "a" * 64,
                                  "details": {"format": "gguf", "parameter_size": "1.8B"}}]},
        "/api/show": {
            "details": {"format": "gguf"},
            "modelfile": "FROM /tmp/blobs/sha256-" + "b" * 64,
        },
        "/api/chat": {"model": TAG, "done": True, "message": {"content": "확인"}},
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            calls.append((self.path, json.loads(data) if data else None))
            if replies.get(self.path) is None:
                self.send_response(307)
                self.send_header("Location", "/redirect")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(replies[self.path]).encode())

        do_POST = do_GET

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield (
                {"base_url": f"http://127.0.0.1:{server.server_port}", "chat_model": TAG},
                calls,
                replies,
            )
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("DAHRI_MODEL_PROFILE", raising=False)
    cfg = DahriConfig(data_dir=tmp_path, model_profile="compact-qwen-4b-q4")
    write_default_config(cfg)
    # Ordinary status checks never contact installed engines.
    manager = LocalModelManager(
        probe_omlx_fn=lambda _: (False, [], None),
        probe_ollama_fn=lambda _: (False, [], None),
        binary_locator=lambda _: None,
        exclude_port=48484,
    )
    app = create_app(
        config=cfg,
        platform=InMemoryFakePlatformAdapter(),
        model_manager=manager,
        session_token="local",
        port=48484,
    )
    with TestClient(app, headers={"Authorization": "Bearer local"}) as client:
        yield client


@pytest.mark.skipif(not Path("/usr/bin/sandbox-exec").exists(), reason="macOS Seatbelt")
def test_activation_needs_an_answer_and_only_uses_the_private_pack(api, local_server, tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    candidate, calls, replies = local_server
    state = api.app.state.dahri
    pack = state.model_manager.optional_chat(state.config)
    monkeypatch.setattr(type(pack), "installed", property(lambda _: True))
    monkeypatch.setattr(type(pack), "running", property(lambda _: True))
    close = AsyncMock()
    monkeypatch.setattr(pack, "close", close)
    monkeypatch.setattr(pack, "endpoint", AsyncMock(return_value=candidate["base_url"]))
    path = "/api/v1/conversation/provider"
    def vision():
        return asyncio.run(state.inference.describe_image_1280px(b"image", keep_alive="60s"))

    with pytest.raises(LocalInferenceUnavailableError):
        vision()
    assert not calls
    replies["/api/chat"]["model"] = "qwen3.5:4b"
    replies["/api/chat"]["message"]["content"] = "다른 응답"
    assert api.post(path, json={"provider": "local"}).status_code == 503
    assert load_config(tmp_path).conversation_provider == "off"
    close.assert_awaited_once()
    replies["/api/chat"]["message"]["content"] = "확인"
    result = api.post(path, json={"provider": "local"})
    assert result.status_code == 200, result.text
    assert load_config(tmp_path).conversation_provider == "local"
    assert api.get("/api/v1/health").json()["chat_model_ready"]
    reply = api.post("/api/v1/conversation", json={"message": "오늘 하루를 응원해 줘"})
    assert reply.json()["text"] == "확인"
    assert vision() == "확인"
    assert api.post(path, json={"provider": "off"}).status_code == 200
    with pytest.raises(LocalInferenceUnavailableError):
        vision()
    assert [body["model"] for route, body in calls if route == "/api/chat"] == ["qwen3.5:4b"] * 4


def test_only_private_pack_is_exposed(api, local_server):
    connection, calls, _ = local_server
    for path in ("health", "models/status", "profiles"):
        status = api.get("/api/v1/" + path).json()
        assert status["active_model"] == status["recommended_model"] == "qwen3.5:4b"
    assert len(status["profiles"]) == 1
    assert not status["backend_ready"]
    for path, body in (
        ("profiles/select", {"profile_id": "compact-qwen-4b-q4"}),
        ("models/ollama", connection),
        ("models/ollama/inspect", {"base_url": connection["base_url"]}),
        ("models/runtime/start", {}),
        ("models/verify", {}),
    ):
        assert api.post("/api/v1/" + path, json=body).status_code in (404, 405)
    for body in (
        {"model": TAG}, {"model": "qwen3.5:4b"},
        {"model": TAG, "conversation_pack": True},
        {"model": "qwen3.5:4b", "conversation_pack": True, "additional_models": [TAG]},
    ):
        assert api.post("/api/v1/models/pull", json=body).status_code == 400
    assert calls == []


def test_new_download_requires_fresh_activation(api, tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from dahri_core.config import update_chat_provider
    from dahri_core.models.manager import ModelPullState

    state = api.app.state.dahri
    state.apply_config(update_chat_provider(state.config, "local"))
    request = {"model": "qwen3.5:4b", "conversation_pack": True}
    pull = AsyncMock(return_value=ModelPullState(
        **request, active=True, status="starting", phase="starting", started_at="now", updated_at="now"
    ))
    monkeypatch.setattr(state.model_manager, "start_pull", pull)
    assert api.post("/api/v1/models/pull", json=request).status_code == 202
    assert load_config(tmp_path).conversation_provider == "off"
    pack = state.model_manager.optional_chat(state.config)
    monkeypatch.setattr(type(pack), "installed", property(lambda _: True))
    assert api.post("/api/v1/models/pull", json=request).status_code == 409
    pull.assert_awaited_once()


def test_legacy_chat_only_install_does_not_enable_file_analysis(api, tmp_path, monkeypatch):
    state = api.app.state.dahri
    pack = state.model_manager.optional_chat(state.config)
    monkeypatch.setattr(type(pack), "installed", property(lambda _: True))
    state.config.config_path.write_text('chat_provider = "local"\n')
    state.apply_config(load_config(tmp_path))
    assert state.config.chat_provider == "local"
    status = api.get("/api/v1/conversation/provider").json()
    assert status["pack_installed"] and not status["configured"]
    assert status["provider"] == "off"
    assert not api.get("/api/v1/health").json()["chat_model_ready"]
    with pytest.raises(LocalInferenceUnavailableError):
        asyncio.run(state.inference.describe_image_1280px(b"image", keep_alive="60s"))
    assert not pack.running
