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
    protected = client.get(API + "/preview").json()
    assert protected["token"] is None
    assert [(n["label"], n["reason"]) for n in protected["exclusions"]] == [("Chrome", "protected")]
    monkeypatch.setattr(state, "config", cfg)
    budget = app_caches.Budget
    monkeypatch.setattr(app_caches, "Budget", lambda deadline: budget(deadline, remaining=2))
    preview = client.get(API + "/preview").json()
    assert preview["partial"] and preview["token"] is None and target.exists()
    assert [(n["label"], n["reason"]) for n in preview["exclusions"]] == [("Chrome", "incomplete")]


def test_separate_cache_path_obeys_profile_lock(client: TestClient) -> None:
    target = simple("Caches/Google/Chrome/Default/Code Cache/js")
    profile = Path.home() / "Library" / CHROME
    profile.mkdir(parents=True)
    lock = profile / "SingletonLock"
    lock.symlink_to("host-123")
    locked = client.get(API + "/preview").json()
    assert locked["token"] is None and not locked["partial"]
    assert [(n["label"], n["reason"], n["occupied_bytes"]) for n in locked["exclusions"]] == [
        ("Chrome", "locked", allocated(target))
    ]
    lock.unlink()
    assert client.get(API + "/preview").json()["token"]
    assert target.exists()


def test_governance_update_keeps_default_desktop_cache_scope(client):
    from dahri_core.config import update_governance_config

    state = client.app.state.dahri
    simple("Application Support/Claude/Code Cache/js")
    state.apply_config(update_governance_config(state.config.data_dir, onboarding_completed=True))
    assert client.get(API + "/preview").json()["token"]


def allocated(*roots: Path) -> int:
    return sum(p.stat().st_blocks * 512 for root in roots for p in root.rglob("*") if p.is_file())


def test_refresh_distinguishes_busy_idle_and_unknown_store(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = simple(CODE)
    simple(PROFILE + "/Sessions")
    running = frozenset({"google chrome"})
    monkeypatch.setattr(
        client.app.state.dahri.handle_guard,
        "probe",
        lambda **_: HandleProbeResult("direct", frozenset(), running, time.monotonic()),
    )
    busy = client.get(API + "/preview").json()
    assert busy["token"] is None and not busy["groups"] and not busy["partial"]
    assert [(n["label"], n["reason"], n["occupied_bytes"]) for n in busy["exclusions"]] == [
        ("Chrome", "busy", allocated(target))
    ]

    running = frozenset()
    idle = client.get(API + "/preview").json()
    assert idle["token"] and not idle["exclusions"]

    (target / "unknown-private-name").write_bytes(b"keep")
    response = client.get(API + "/preview")
    assert "unknown-private-name" not in response.text
    unknown = response.json()
    assert unknown["token"] is None and not unknown["groups"] and not unknown["partial"]
    assert [(n["label"], n["reason"], n["occupied_bytes"]) for n in unknown["exclusions"]] == [
        ("Chrome", "format", allocated(target))
    ]
    assert client.post(API + "/run", json={"token": idle["token"]}).json()["deleted_count"] == 0


def test_measurement_failure_keeps_independent_grant_and_omits_unknown_size(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    idle = simple(CODE)
    busy = simple("Caches/Codex/Default/Partitions/private/Code Cache/js")
    monkeypatch.setattr(
        client.app.state.dahri.handle_guard,
        "probe",
        lambda **_: HandleProbeResult(
            "direct", frozenset({str(busy / "index")}), frozenset(), time.monotonic()
        ),
    )
    original = os.scandir
    denied = busy.stat().st_ino

    def restricted(path):
        if isinstance(path, int) and os.fstat(path).st_ino == denied:
            raise PermissionError
        return original(path)

    monkeypatch.setattr(os, "scandir", restricted)
    preview = client.get(API + "/preview").json()
    assert preview["partial"] and preview["token"]
    assert any(
        n["label"] == "Codex" and n["reason"] == "busy" and n["occupied_bytes"] is None
        for n in preview["exclusions"]
    )
    result = client.post(API + "/run", json={"token": preview["token"]}).json()
    assert result["deleted_count"] == 3 and not idle.exists() and busy.exists()


def test_nested_profile_lock_blocks_only_its_own_stores(client: TestClient) -> None:
    local = simple(CODE)
    remote = simple("Caches/Google/Chrome/Default/Code Cache/js")
    sibling = simple("Caches/Google/Chrome/Profile 1/Code Cache/js")
    (local.parents[1] / "SingletonLock").symlink_to("device-123")
    preview = client.get(API + "/preview").json()
    assert [(n["label"], n["reason"], n["occupied_bytes"]) for n in preview["exclusions"]] == [
        ("Chrome", "locked", allocated(local, remote))
    ]
    result = client.post(API + "/run", json={"token": preview["token"]}).json()
    assert result["deleted_count"] == 3 and not sibling.exists()
    assert local.exists() and remote.exists()


CLAUDE_HTTP = "Application Support/Claude/Cache/Cache_Data"


def retired_http(root: Path, key: bytes, *, complete: bool) -> Path:
    # Chromium invalidates a GET during a POST. The old key no longer belongs
    # to the live index, whether the body arrived before or after invalidation.
    digest = hashlib.sha1(key).digest()[:8][::-1].hex()
    file = root / f"todelete_{digest}_0_1"
    data = struct.pack("<QII8x", MAGIC, 5, len(key)) + key
    if complete:
        eof = 0xF4FA6F45970D41D8
        body, meta = b"response", b"headers"
        data += body + struct.pack("<QIIII", eof, 1, zlib.crc32(body), 0, 0)
        data += meta + hashlib.sha256(key).digest()
        data += struct.pack("<QIIII", eof, 3, zlib.crc32(meta), len(meta), 0)
    file.write_bytes(data)
    return file


def test_claude_accepts_only_verified_retired_http_entries(client: TestClient) -> None:
    target = simple(CLAUDE_HTTP, b"1/0/https://example.test/")
    retired_http(target, b"1/0/https://example.test/first", complete=False)
    retired_http(target, b"1/0/https://example.test/second", complete=True)
    opaque = graphics("Application Support/Claude/GraphiteDawnCache")
    (opaque / "f_000015").write_bytes(b"unknown")
    preview = client.get(API + "/preview").json()
    assert preview["token"] and preview["groups"][0]["count"] == 5
    assert [(n["label"], n["reason"], n["occupied_bytes"]) for n in preview["exclusions"]] == [
        ("Claude", "format", allocated(opaque))
    ]
    result = client.post(API + "/run", json={"token": preview["token"]}).json()
    assert result["deleted_count"] == 5 and not target.exists() and opaque.exists()


def test_unverified_retired_entries_hold_the_whole_claude_store(client: TestClient) -> None:
    active = b"1/0/https://example.test/"
    retired = active + b"first"
    target = simple(CLAUDE_HTTP, active)
    other = simple(PROFILE + "/Cache/Cache_Data", active)
    retired_http(other, retired, complete=False)
    conflict = retired_http(target, active, complete=True)
    assert client.get(API + "/preview").json()["token"] is None
    conflict.unlink()

    file = retired_http(target, retired, complete=False)
    with file.open("ab") as stream:
        stream.write(b"partial")
    assert client.get(API + "/preview").json()["token"] is None

    retired_http(target, retired, complete=True)
    token = client.get(API + "/preview").json()["token"]
    assert token
    file.write_bytes(file.read_bytes().replace(b"response", b"corrupt!"))
    assert client.get(API + "/preview").json()["token"] is None
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["deleted_count"] == 0 and result["skipped_count"] == 4
    assert (target / "index").exists() and (other / "index").exists()
