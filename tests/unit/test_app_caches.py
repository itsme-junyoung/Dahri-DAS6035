"""The authenticated Home action may remove complete, idle Chromium stores only."""

import hashlib
import json
import os
import struct
import time
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_clean_now import API
from test_clean_now import client as client

from dahri_core.maintenance import clean_now
from dahri_core.maintenance.handle_guard import HandleProbeResult

CHROME = "Application Support/Google/Chrome"
PROFILE = CHROME + "/Default"
CODE = PROFILE + "/Code Cache/js"
MAGIC = 0xFCFB6D1BA7725C30


def simple(relative: str, key: bytes = b"_keyhttps://example.test/demo.js") -> Path:
    path = Path.home() / "Library" / relative
    (path / "index-dir").mkdir(parents=True)
    (path / "index").write_bytes(struct.pack("<QI12x", MAGIC, 9))
    digest = hashlib.sha1(key).digest()[:8]
    payload = struct.pack("<8sIQQI8s24x", b"oy retne", 9, 1, 256, 0, digest)
    (path / "index-dir/the-real-index").write_bytes(
        struct.pack("<II", len(payload), zlib.crc32(payload)) + payload
    )
    entry = path / (digest[::-1].hex() + "_0")
    entry.write_bytes(
        struct.pack("<QII8x", MAGIC, 5, len(key))
        + key
        + struct.pack("<Q16x", 0xF4FA6F45970D41D8) * 2
    )
    return path


def graphics(relative: str) -> Path:
    path = Path.home() / "Library" / relative
    path.mkdir(parents=True)
    (path / "index").write_bytes(
        struct.pack("<II20xI", 0xC103CAC3, 0x30000, 65536).ljust(262512, b"\0")
    )
    for n, size in enumerate((36, 256, 1024, 4096)):
        (path / f"data_{n}").write_bytes(
            struct.pack("<IIHHI", 0xC104CAC3, 0x20000, n, 0, size).ljust(8192, b"\0")
        )
    return path


def test_only_registered_recent_stores_and_no_session_state(client: TestClient) -> None:
    targets = [
        simple(CODE),
        simple("Caches/Dia/User Data/Profile 3/Cache/Cache_Data", b"1/0/https://example.test/"),
        simple("Caches/Codex/Default/Partitions/demo/Code Cache/wasm"),
        simple("Application Support/Claude/Cache/Cache_Data", b"1/0/https://example.test/"),
        simple("Application Support/Cursor/Code Cache/js"),
        simple("Application Support/Code/Code Cache/js"),
        graphics("Application Support/Arc/User Data/Default/GPUCache"),
        graphics("Application Support/BraveSoftware/Brave-Browser/ShaderCache"),
    ]
    saved = [
        simple(PROFILE + "/Service Worker/ScriptCache"),
        simple(PROFILE + "/Sessions"),
        simple("Application Support/Unlisted/Code Cache/js"),
        simple("Caches/Codex/Default/Partitions/demo/extra/Code Cache/js"),
        simple(PROFILE + "/Cache/Cache_Data", b"file:///private/archive"),
        graphics("Caches/Codex/Default/GPUCache"),
    ]
    response = client.get(API + "/preview")
    assert str(Path.home()) not in response.text
    data = response.json()
    assert {g["category"] for g in data["groups"]} == {"browser", "desktop", "graphics"}
    assert not data["partial"]
    result = client.post(API + "/run", json={"token": data["token"]}).json()
    assert result["deleted_count"] == 28 and result["skipped_count"] == 0
    assert all(not p.exists() for p in targets)
    assert all((p / "index").exists() for p in saved)


def test_rejects_changed_members_corruption_links_locks_and_open_files(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = simple(CODE)
    b = graphics(PROFILE + "/GPUCache")
    c = simple("Caches/Codex/Default/Code Cache/js")
    d = simple("Application Support/Code/Code Cache/js")
    e = simple("Application Support/Claude/Code Cache/js")
    f = simple("Application Support/Cursor/Code Cache/js")
    g = graphics("Application Support/Arc/ShaderCache")
    token = client.get(API + "/preview").json()["token"]
    assert token
    (a / "another").write_bytes(b"new")
    (b / "data_1").unlink()
    (b / "data_1").symlink_to(b / "data_0")
    (d.parents[1] / "SingletonLock").symlink_to("missing")
    (f / "index").write_bytes(struct.pack("<QI12x", MAGIC, 99))
    (g / "data_0").write_bytes(b"SQLite format 3\x00")
    monkeypatch.setattr(
        client.app.state.dahri.handle_guard,
        "probe",
        lambda **_: HandleProbeResult(
            "direct",
            frozenset({str(c / "index-dir/the-real-index")}),
            frozenset({"claude helper (renderer)"}),
            time.monotonic(),
        ),
    )
    assert client.get(API + "/preview").json()["token"] is None
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["deleted_count"] == 0 and result["skipped_count"] == 25
    assert all((p / "index").exists() for p in [a, b, c, d, e, f, g])


@pytest.mark.parametrize("conflict", [False, True])
def test_race_at_claim_never_deletes_a_member_or_overwrites_new_directory(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, conflict: bool
) -> None:
    target = simple(CODE)
    token = client.get(API + "/preview").json()["token"]
    assert token
    rename = clean_now._rename_exclusive

    def race(fd: int, old: str, new: str) -> None:
        rename(fd, old, new)
        if old == target.name:
            (target.with_name(new) / "new").write_bytes(b"new")
            if conflict:
                target.mkdir()
                (target / "session").write_bytes(b"keep")

    monkeypatch.setattr(clean_now, "_rename_exclusive", race)
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["deleted_count"] == 0 and result["skipped_count"] == 3
    assert result["unrestored_stores"] == int(conflict)
    if conflict:
        assert (target / "session").read_bytes() == b"keep"
        target = next(target.parent.glob(".dahri-*"))
    assert (target / "index").exists() and (target / "new").exists()


def test_partial_delete_returns_and_audits_counts(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = simple(CODE)
    token = client.get(API + "/preview").json()["token"]
    assert token
    original = os.unlink
    count = 0

    def interrupt(path: str, *, dir_fd: int | None = None) -> None:
        nonlocal count
        if dir_fd is not None:
            count += 1
            if count == 2:
                raise OSError
        original(path, dir_fd=dir_fd)

    monkeypatch.setattr(os, "unlink", interrupt)
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["deleted_count"] == 1 and result["skipped_count"] == 2
    assert result["interrupted_stores"] == 1 and result["unrestored_stores"] == 0
    assert len([p for p in target.rglob("*") if p.is_file()]) == 2
    with client.app.state.dahri.db.read_connection() as conn:
        outcome, detail = conn.execute(
            "SELECT outcome, detail_json FROM maintenance_audit_log"
        ).fetchone()
    assert outcome == "attention" and json.loads(detail) == result


def test_changed_valid_store_and_new_process_are_skipped(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = simple(CODE)
    token = client.get(API + "/preview").json()["token"]
    assert token
    index = target / "index"
    original = index.read_bytes()
    index.unlink()
    index.write_bytes(original)
    assert client.get(API + "/preview").json()["token"]
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["deleted_count"] == 0 and index.exists()

    token = client.get(API + "/preview").json()["token"]
    calls = 0

    def probe(*, force: bool = False) -> HandleProbeResult:
        nonlocal calls
        if force:
            calls += 1
        commands = frozenset({"google chrome helper (gpu)"}) if calls >= 2 else frozenset()
        return HandleProbeResult("direct", frozenset(), commands, time.monotonic())

    monkeypatch.setattr(client.app.state.dahri.handle_guard, "probe", probe)
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["deleted_count"] == 0 and result["skipped_count"] == 3 and index.exists()


def test_explicit_fences_and_truncated_enumeration_are_never_approved(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dahri_core.maintenance import app_caches

    state = client.app.state.dahri
    target = simple(CODE)
    cfg = state.config
    fences = cfg.sacred_fences.model_copy(
        update={"blocked_prefixes": ("~/Library/Application Support",)}
    )
    monkeypatch.setattr(state, "config", cfg.model_copy(update={"sacred_fences": fences}))
    assert client.get(API + "/preview").json()["token"] is None
    monkeypatch.setattr(state, "config", cfg)
    budget = app_caches.Budget
    monkeypatch.setattr(app_caches, "Budget", lambda deadline: budget(deadline, remaining=2))
    preview = client.get(API + "/preview").json()
    assert preview["partial"] and preview["token"] is None and target.exists()


def test_separate_cache_path_obeys_profile_lock(client: TestClient) -> None:
    target = simple("Caches/Google/Chrome/Default/Code Cache/js")
    profile = Path.home() / "Library" / CHROME
    profile.mkdir(parents=True)
    lock = profile / "SingletonLock"
    lock.symlink_to("host-123")
    assert client.get(API + "/preview").json()["token"] is None
    lock.unlink()
    assert client.get(API + "/preview").json()["token"]
    assert target.exists()


def test_governance_update_keeps_default_desktop_cache_scope(client):
    from dahri_core.config import update_governance_config

    state = client.app.state.dahri
    simple("Application Support/Claude/Code Cache/js")
    state.apply_config(update_governance_config(state.config.data_dir, onboarding_completed=True))
    assert client.get(API + "/preview").json()["token"]
