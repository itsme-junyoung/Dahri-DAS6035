"""Advanced connection checks use a temporary Ollama server and the real inference worker."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig, load_config, write_default_config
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
def test_try_ollama_without_saving(api, local_server, tmp_path):
    candidate, calls, _ = local_server
    before = api.get("/api/v1/profiles").json()["active_spec"]
    config = load_config(tmp_path)
    result = api.post(ENDPOINT, json=candidate)
    assert result.status_code == 200
    checked = result.json()
    assert checked["verified"] and not checked["applied"]
    assert checked["parameter_size"] == "1.8B"
    assert checked["base_url"] == candidate["base_url"] and checked["chat_model"] == TAG
    assert [path for path, _ in calls] == [
        "/api/version", "/api/tags", "/api/show", "/api/chat", "/api/version", "/api/tags",
    ]
    calls = calls[1:]
    assert calls[1][1] == {"model": TAG} and calls[2][1]["model"] == TAG
    assert calls[2][1]["messages"][1:] == [
        {"role": "user", "content": "‘확인’ 두 글자만 답해 주세요."}
    ]
    assert api.get("/api/v1/profiles").json()["active_spec"] == before
    assert load_config(tmp_path) == config


@pytest.mark.skipif(not Path("/usr/bin/sandbox-exec").exists(), reason="macOS Seatbelt")
def test_ollama_apply_rechecks_then_saves_only_the_working_pair(api, local_server, tmp_path):
    candidate, _, replies = local_server
    config = load_config(tmp_path)
    before = api.get("/api/v1/profiles").json()["active_spec"]
    assert api.post(ENDPOINT, json=candidate).json()["verified"]
    replies["/api/chat"]["message"]["content"] = "다른 응답"
    apply = {**candidate, "apply": True}
    assert not api.post(ENDPOINT, json=apply).json()["applied"]
    assert load_config(tmp_path) == config
    assert api.get("/api/v1/profiles").json()["active_spec"] == before

    replies["/api/chat"]["message"]["content"] = "확인"
    assert api.post(ENDPOINT, json=candidate).json()["verified"]
    assert api.post(ENDPOINT, json=apply).json()["applied"]
    active = api.get("/api/v1/profiles").json()["active_spec"]
    saved = load_config(tmp_path)
    assert saved.ollama_base_url == config.ollama_base_url
    assert saved.omlx_base_url == config.omlx_base_url
    assert active == before and config.profile_overrides == saved.profile_overrides
    assert saved.conversation_provider == "ollama"
    assert saved.chat_ollama.base_url == candidate["base_url"] and saved.chat_ollama.chat_model == TAG
    assert api.post("/api/v1/conversation", json={"message": "인사해 줘"}).json()["text"] == "확인"


def test_ollama_rejects_malformed_urls_control_port_remote_aliases_and_redirects(api, local_server):
    candidate, calls, replies = local_server
    for url in ("http://[", "http://localhost:48484", "http://example.invalid:4000"):
        assert api.post(ENDPOINT, json={**candidate, "base_url": url}).status_code == 400
    for tag in ("local", "local:cloud", "local:exact-cloud"):
        assert api.post(ENDPOINT, json={**candidate, "chat_model": tag}).status_code == 400
    assert not calls
    for info in ({"name": TAG + "-other"}, {"name": TAG, "remote_model": "other:remote"}):
        replies["/api/tags"] = {"models": [info]}
        assert not api.post(ENDPOINT, json=candidate).json()["verified"]
    replies["/api/tags"] = {"models": [{"name": TAG}], "error": "not a valid inventory"}
    assert not api.post(ENDPOINT, json=candidate).json()["verified"]
    replies["/api/tags"] = None
    assert not api.post(ENDPOINT, json=candidate).json()["verified"]
    assert [path for path, _ in calls] == ["/api/version", "/api/tags"] * 4


@pytest.mark.skipif(not Path("/usr/bin/sandbox-exec").exists(), reason="macOS Seatbelt")
def test_ollama_apply_requires_the_checked_pair_and_respects_pins(
    api, local_server, tmp_path, monkeypatch
):
    candidate, calls, _ = local_server
    config = load_config(tmp_path)
    assert api.post(ENDPOINT, json=candidate).json()["verified"]
    apply = {**candidate, "apply": True}
    other = candidate["base_url"].replace("127.0.0.1", "localhost")
    assert api.post(ENDPOINT, json={**apply, "base_url": other}).status_code == 400
    assert len(calls) == 6
    assert api.post(ENDPOINT, json=candidate).json()["verified"]
    monkeypatch.setenv("DAHRI_MODEL_PROFILE", "compact-qwen-4b-q4")
    assert api.post(ENDPOINT, json=apply).status_code == 400
    assert len(calls) == 12
    assert load_config(tmp_path) == config


def test_rejects_changed_digest_between_check_and_save(api, local_server, tmp_path):
    candidate, calls, replies = local_server
    before = load_config(tmp_path)
    data = {**candidate, "expected_digest": "a" * 64}
    assert api.post(ENDPOINT, json=data).json()["verified"]
    replies["/api/tags"]["models"][0]["digest"] = "e" * 64
    assert api.post(ENDPOINT, json={**data, "apply": True}).status_code == 400
    assert [p for p, _ in calls].count("/api/chat") == 1
    assert load_config(tmp_path) == before
