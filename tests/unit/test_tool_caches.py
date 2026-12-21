"""Only private HOME fixtures. Never invoke a host tool from the unit suite."""

import base64
import hashlib
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_clean_now import API, BREW, old

from dahri_core.maintenance import tool_caches as tools
from dahri_core.maintenance.handle_guard import HandleProbeResult

pytest_plugins = ("test_clean_now",)

URL = API + "/tools"
GO = "Library/Caches/go-build/ab/ab" + "2" * 62 + "-d"


@pytest.fixture
def commands(client, monkeypatch):
    binary = old("bin/go")
    calls = []
    monkeypatch.setattr(tools, "_binaries", lambda tool: (binary,))

    def execute(argv, **kwargs):
        if argv[-1] == "version":
            return 0, "go version go1.25.2 darwin/arm64", "", False
        if argv[-1] == "--version":
            return 0, "11.0.0", "", False
        calls.append((argv, kwargs))
        return 0, "", "", False

    monkeypatch.setattr(tools, "run_subprocess_killpg", execute)
    return calls


def token(client: TestClient):
    response = client.get(URL)
    assert response.status_code == 200
    assert str(Path.home()) not in response.text
    (item,) = response.json()["items"]
    assert item["tool"] == "go" and item["bytes"] == 4
    return {"token": item["token"]}


def test_explicit_scope_and_replay(client, commands):
    old(GO, b"data")
    old(BREW)
    file_token = client.get(API + "/preview").json()["token"]
    assert client.post(URL + "/run", json={"token": file_token}).status_code == 403
    assert client.post(API + "/run", json=token(client)).status_code == 403
    grant = token(client)
    assert not commands
    assert client.post(URL + "/run", json={**grant, "path": "/tmp"}).status_code == 400
    with client.app.state.dahri.ledger.cleanup_slot(instant=True):
        assert client.post(URL + "/run", json=grant).status_code == 409
    result = client.post(URL + "/run", json=grant).json()
    assert result["outcome"] == "completed" and "free_delta_bytes" in result
    entry = client.get("/api/v1/ledger/timeline?limit=10").json()["items"][0]
    assert "go 캐시 정리 · 명령 완료" in entry["title_ko"]
    assert not entry["can_undo"]
    ((argv, opts),) = commands
    assert argv[-2:] == ["clean", "-cache"]
    assert opts["env"]["GOCACHE"] == str(Path.home() / "Library/Caches/go-build")
    assert opts["env"]["HOME"] != str(Path.home()) and opts["timeout_s"] == 120
    assert client.post(URL + "/run", json=grant).status_code == 403


@pytest.mark.parametrize(
    "change", ["new", "changed", "link", "opened", "running", "binary", "missing"]
)
def test_changed_scope_skips_tool(client, commands, monkeypatch, change):
    path = old(GO, b"data")
    grant = token(client)
    if change == "new":
        old(GO.replace("2", "3"))
    elif change == "link":
        (path.parent / "other").symlink_to(path)
    elif change == "changed":
        path.write_bytes(b"test")
    elif change == "missing":
        path.unlink()
    elif change == "binary":
        old("bin/go", b"another")
    else:
        probe = HandleProbeResult(
            "direct",
            frozenset([str(path)] if change == "opened" else []),
            frozenset(["go"] if change == "running" else []),
            time.monotonic(),
        )
        monkeypatch.setattr(client.app.state.dahri.handle_guard, "probe", lambda **_: probe)
    assert client.post(URL + "/run", json=grant).json()["outcome"] == "skipped"
    assert not commands


def test_timeout_unconfirmed(client, commands, monkeypatch):
    old(GO, b"data")
    grant = token(client)
    run = tools.run_subprocess_killpg
    monkeypatch.setattr(
        tools,
        "run_subprocess_killpg",
        lambda argv, **kw: run(argv, **kw) if argv[-1] == "version" else (-9, "", "", True),
    )
    result = client.post(URL + "/run", json=grant).json()
    assert result["outcome"] == "unknown" and result["free_delta_bytes"] is None


def test_arrival_during_final_probe_cancels_tool(client, commands, monkeypatch):
    old(GO, b"data")
    grant = token(client)

    def probe(**_):
        old(GO.replace("2", "7"), b"new")
        return HandleProbeResult("direct", frozenset(), frozenset(), time.monotonic())

    monkeypatch.setattr(client.app.state.dahri.handle_guard, "probe", probe)
    assert client.post(URL + "/run", json=grant).json()["outcome"] == "skipped"
    assert not commands


def test_tool_exclusions_separate_protection_version_and_activity(client, commands, monkeypatch):
    old(".cache/uv/CACHEDIR.TAG")
    old(".cache/uv/archive-v0/private.pem")
    old("Library/pnpm/store/v10/entry")
    old("Library/pnpm/store/v11/index.db")
    old(".npm/_cacache/content-v2/a")
    monkeypatch.setattr(tools, "_command", lambda *args, **kw: "uv 0.10.1")
    monkeypatch.setattr(
        client.app.state.dahri.handle_guard,
        "probe",
        lambda **kw: HandleProbeResult(
            "direct", frozenset(), frozenset({"npm exec", "pnpm"}), time.monotonic()
        ),
    )
    response = client.get(URL)
    assert "private.pem" not in response.text and str(Path.home()) not in response.text
    data = response.json()
    assert data["items"] == [] and not commands
    assert {(row["label"], row["reason"]) for row in data["exclusions"]} == {
        ("uv", "protected"),
        ("pnpm v10", "unsupported"),
        ("pnpm v11", "busy"),
        ("npm", "busy"),
    }
    assert all(
        row["occupied_bytes"] is None or row["occupied_bytes"] > 0 for row in data["exclusions"]
    )


def test_allocated_tool_usage_counts_linked_blocks_once(client, commands):
    import os

    target = old(GO, b"data")
    os.link(target, target.with_name("a" * 64 + "-d"))
    (item,) = client.get(URL).json()["items"]
    assert item["occupied_bytes"] == target.stat().st_blocks * 512


def test_unknown_npm_storage_version_is_explicit(client, commands, monkeypatch):
    monkeypatch.setattr(tools, "_command", lambda *args, **kw: "11.0.0")
    old(".npm/_cacache/content-v3/something")
    result = client.get(URL).json()
    assert not result["items"]
    assert result["exclusions"][0]["reason"] == "unsupported"


def npm_pair(url: str = "https://registry.npmjs.org/demo", public: bool = True):
    data = json.dumps({"name": url.rpartition("/")[2], "versions": {}}).encode()
    key = "make-fetch-happen:request-cache:" + url
    content = hashlib.sha512(data).digest()
    entry = json.dumps(
        {
            "key": key,
            "size": len(data),
            "time": 1700000000000,
            "integrity": "sha512-" + base64.b64encode(content).decode(),
            "metadata": {
                "url": url,
                "reqHeaders": {},
                "resHeaders": {
                    "cache-control": "public, max-age=300" if public else "private",
                    "content-type": "application/json",
                },
            },
        }
    ).encode()
    index = b"\n" + hashlib.sha1(entry).hexdigest().encode() + b"\t" + entry

    def path(folder, digest):
        return ".npm/_cacache/" + folder + "/" + "/".join((digest[:2], digest[2:4], digest[4:]))

    return (
        old(path("index-v5", hashlib.sha256(key.encode()).hexdigest()), index),
        old(path("content-v2/sha512", content.hex()), data),
    )


@pytest.mark.parametrize(
    "other",
    [
        "https://registry.npmjs.org.example.invalid/demo",
        "file:///local/demo",
        "https://registry.npmjs.org/@team%2fdemo",
        "private",
        "orphan",
        "corrupt",
        "checksum",
    ],
)
def test_npm_refuses_the_whole_unverified_store(client, commands, other):
    index, content = npm_pair()
    if other == "private":
        npm_pair("https://registry.npmjs.org/another", public=False)
    elif other == "orphan":
        old(".npm/_cacache/content-v2/sha512/aa/bb/" + "f" * 124, b"unknown")
    elif other == "corrupt":
        content.write_bytes(b"x" * content.stat().st_size)
    elif other == "checksum":
        index.write_bytes(index.read_bytes() + b" ")
    else:
        npm_pair(other)
    result = client.get(URL).json()
    assert not result["items"] and result["exclusions"][0]["reason"] == "unverified"
    assert index.exists() and content.exists() and not commands


def test_npm_verified_store_rechecks_before_command(client, commands):
    npm_pair()
    (item,) = client.get(URL).json()["items"]
    assert item["tool"] == "npm"
    assert client.post(URL + "/run", json={"token": item["token"]}).json()["outcome"] == "completed"
    assert commands[0][0][-5:-1] == ["cache", "clean", "--force", "--cache"]
    (item,) = client.get(URL).json()["items"]
    npm_pair("file:///local/demo")
    assert client.post(URL + "/run", json={"token": item["token"]}).json()["outcome"] == "skipped"
    assert len(commands) == 1
