"""Exercise the Home action against real files in a private temporary home."""

import gzip
import hashlib
import io
import json
import os
import tarfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig
from dahri_core.maintenance.handle_guard import HandleProbeResult
from dahri_core.ports.platform import InMemoryFakePlatformAdapter

API = "/api/v1/maintenance/clean-now"
BREW = "Library/Caches/Homebrew/downloads/" + "a" * 64 + "--demo--1.0.arm64_tahoe.bottle.tar.gz"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("HOME", str(tmp_path.resolve()))
    cfg = DahriConfig.from_data_dir(tmp_path.resolve() / ".dahri")
    cfg.ensure_data_dirs()
    app = create_app(config=cfg, platform=InMemoryFakePlatformAdapter())
    monkeypatch.setattr(
        app.state.dahri.handle_guard,
        "probe",
        lambda **_: HandleProbeResult("direct", frozenset(), frozenset(), time.monotonic()),
    )
    return TestClient(app, headers={"Authorization": f"Bearer {app.state.dahri.session_token}"})


def archive() -> bytes:
    stream = io.BytesIO()
    with tarfile.open(mode="w:gz", fileobj=stream) as tar:
        member = tarfile.TarInfo("demo/1.0/INSTALL_RECEIPT.json")
        member.size = 2
        tar.addfile(member, io.BytesIO(b"{}"))
    return stream.getvalue()


def old(name: str, content: bytes | None = None) -> Path:
    path = Path.home() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(archive() if content is None else content)
    stamp = time.time() - 10 * 86400
    os.utime(path, (stamp, stamp))
    return path


def test_one_click_only_runs_once_on_displayed_files(client: TestClient) -> None:
    target = old(BREW)
    saved = [old(".Trash/keep"), old(BREW + ".incomplete"), old("project/node_modules/file")]
    preview = client.get(API + "/preview")
    assert preview.status_code == 200
    token = preview.json()["token"]
    assert token and target.exists() and str(target) not in preview.text
    amount = target.stat().st_size
    assert preview.json()["groups"][0]["bytes"] == amount
    saved.append(old(BREW.replace("demo", "added")))
    response = client.post(API + "/run", json={"token": token})
    assert response.status_code == 200
    result = response.json()
    assert result["deleted_count"] == 1 and result["deleted_bytes"] == amount
    assert result["skipped_count"] == 0 and "free_delta_bytes" in result
    assert not target.exists() and all(p.exists() for p in saved)
    assert client.post(API + "/run", json={"token": token}).status_code == 403


def pip_pair(
    origin: str = "https://pypi.org", *, name: str = "Demo_Pkg", compressed: bool = False
) -> tuple[Path, Path]:
    key = hashlib.sha224(f"{origin}/simple/demo-pkg/".encode()).hexdigest()
    path = "Library/Caches/pip/http-v2/" + "/".join(key[:5]) + "/" + key
    body = json.dumps(
        {
            "meta": {"api-version": "1.2"},
            "name": name,
            "files": [
                {
                    "filename": "demo.tar.gz",
                    "url": "https://files.pythonhosted.org/packages/aa/bb/"
                    + "c" * 60
                    + "/demo.tar.gz",
                    "hashes": {"sha256": "a" * 64},
                }
            ],
        }
    ).encode()
    if compressed:
        body = gzip.compress(body)
    # CacheControl v4, separate body, HTTP 200 and an empty Vary map.
    metadata = (
        b"cc=4,\x82\xa8response\x86\xa4body\xc4\x00\xa7headers"
        + (b"\x82\xb0Content-Encoding\xa4gzip" if compressed else b"\x81")
        + b"\xacContent-Type\xd9\x23application/vnd.pypi.simple.v1+json"
        b"\xa6status\xcc\xc8\xa7version\x0b\xa6reason\xa2OK\xaedecode_content\xc2\xa4vary\x80"
    )
    return old(path, metadata), old(path + ".body", body)


def test_preserve_non_pypi_and_ambiguous_pairs(client: TestClient) -> None:
    saved = [
        *pip_pair("https://example.invalid"),
        *pip_pair("file:///packages"),
        *pip_pair(name="different"),
    ]
    response = client.get(API + "/preview").json()
    assert not response["token"] and not response["groups"]
    assert all(path.exists() for path in saved)


@pytest.mark.parametrize("damage", ["metadata", "link", "gzip"])
def test_pypi_key_alone_cannot_authorize_deletion(client: TestClient, damage: str) -> None:
    metadata, body = pip_pair(compressed=damage == "gzip")
    if damage == "metadata":
        old(str(metadata), metadata.read_bytes()[:-1])
    elif damage == "link":
        old(str(body), body.read_bytes().replace(b"files.pythonhosted.org", b"example.invalid"))
    else:
        old(str(body), body.read_bytes()[:-8])
    response = client.get(API + "/preview").json()
    assert not response["token"] and not response["groups"]
    assert metadata.exists() and body.exists()


def test_only_verified_cache_formats_and_intact_pairs(client: TestClient) -> None:
    pip = "Library/Caches/pip/http-v2/a/b/c/d/e/abcde" + "1" * 51
    cargo = ".cargo/registry/cache/index.crates.io-1949cf8c6b5b557f/"
    thumbs = "Library/Caches/Quick Look/"
    allowed = [
        *pip_pair(compressed=True),
        old(cargo + "demo-0.1.0.crate"),
        old(thumbs + "a" * 32 + ".png", b"\x89PNG\r\n\x1a\nthumb"),
    ]
    saved = [
        old(pip, b"cc=4,\x81metadata"),
        old(pip + ".body", b"download"),
        old(pip[:-1] + "2.body"),
        old(cargo + "user.crate"),
        old(BREW, b"not an archive"),
        old(thumbs + "photo.png"),
        old("Library/Caches/pip/wheels/private.whl"),
    ]
    token = client.get(API + "/preview").json()["token"]
    assert token
    result = client.post(API + "/run", json={"token": token}).json()
    assert [p.name for p in allowed if p.exists()] == []
    assert result["deleted_count"] == 4
    assert all(p.exists() for p in saved)


def test_protects_links_open_unknown_and_replaced_files(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = old(BREW)
    second = old(BREW.replace("demo", "second"))
    linked = old(BREW.replace("demo", "linked"))
    linked.with_name("keep").hardlink_to(linked)
    first.with_name(first.name.replace("demo", "symlink")).symlink_to(first)
    fresh = old(BREW.replace("demo", "fresh"))
    fresh.touch()
    preview = client.get(API + "/preview").json()
    assert preview["groups"][0]["count"] == 2
    first.write_bytes(b"changed")
    guard = client.app.state.dahri.handle_guard
    monkeypatch.setattr(
        guard,
        "probe",
        lambda **_: HandleProbeResult(
            "direct", frozenset({str(second)}), frozenset(), time.monotonic()
        ),
    )
    result = client.post(API + "/run", json={"token": preview["token"]}).json()
    assert result["deleted_count"] == 0 and result["skipped_count"] == 2
    monkeypatch.setattr(
        guard,
        "probe",
        lambda **_: HandleProbeResult("unknown", frozenset(), frozenset(), time.monotonic()),
    )
    assert client.get(API + "/preview").status_code == 400
    assert all(p.exists() for p in (first, second, linked, fresh))


def test_no_arbitrary_paths_no_redirects_no_unauthorized_run(client: TestClient) -> None:
    target = old(BREW)
    token = client.get(API + "/preview").json()["token"]
    assert TestClient(client.app).post(API + "/run", json={"token": token}).status_code == 401
    assert client.post(API + "/run", json={"token": token, "path": str(target)}).status_code == 400
    other = target.parent.rename(target.parent.with_name("moved"))
    target.parent.symlink_to(other)
    assert client.get(API + "/preview").json()["token"] is None
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["deleted_count"] == 0 and target.exists()


def test_pair_is_rechecked_after_preview(client: TestClient) -> None:
    meta, body = pip_pair()
    token = client.get(API + "/preview").json()["token"]
    body.touch()
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["skipped_count"] == 2 and meta.exists() and body.exists()


def test_timeline_distinguishes_deletion_from_space_change(client: TestClient) -> None:
    old(BREW)
    token = client.get(API + "/preview").json()["token"]
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["deleted_count"] == 1
    entry = client.get("/api/v1/ledger/timeline?limit=10").json()["items"][0]
    assert "캐시 정리 · 1개 삭제" in entry["title_ko"]
    assert "여유 공간" in entry["title_ko"] and " B" in entry["title_ko"]
    assert entry["can_undo"] is False
    assert entry["bytes_reclaimed"] == 0


def test_exclusion_rules_and_protected_project_root(client: TestClient) -> None:
    target = old(BREW)
    old("Library/Caches/Homebrew/.git", b"gitdir: elsewhere")
    assert client.get(API + "/preview").json()["token"] is None
    assert target.exists()


def test_skip_files_opened_after_preview(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = old(BREW)
    token = client.get(API + "/preview").json()["token"]
    monkeypatch.setattr(
        client.app.state.dahri.handle_guard,
        "probe",
        lambda **_: HandleProbeResult("direct", frozenset(), frozenset({"brew"}), time.monotonic()),
    )
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["deleted_count"] == 0 and result["skipped_count"] == 1 and target.exists()


def test_bad_archives_and_other_ongoing_cleanup(client: TestClient) -> None:
    old(BREW, archive()[:-8])
    old(BREW.replace("demo", "bad"), b"\x1f\x8b\x08" + b"0" * 2000)
    assert client.get(API + "/preview").json()["token"] is None
    target = old(BREW)
    token = client.get(API + "/preview").json()["token"]
    with client.app.state.dahri.maintenance_locks["purge"]:
        assert client.post(API + "/run", json={"token": token}).status_code == 409
    assert target.exists()
    assert client.post(API + "/run", json={"token": token}).json()["deleted_count"] == 1


def test_probe_again_after_enumeration(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    target = old(BREW)
    token = client.get(API + "/preview").json()["token"]
    probes = iter([frozenset(), frozenset({str(target)})])
    monkeypatch.setattr(
        client.app.state.dahri.handle_guard,
        "probe",
        lambda **_: HandleProbeResult("direct", next(probes), frozenset(), time.monotonic()),
    )
    assert client.post(API + "/run", json={"token": token}).json()["deleted_count"] == 0
    assert target.exists()


@pytest.mark.parametrize(
    "status,output,warning", [(1, "", ""), (0, "", ""), (0, "n/tmp/test", "incomplete")]
)
def test_no_preview_with_inconclusive_lsof(
    client: TestClient, status: int, output: str, warning: str
) -> None:
    from dahri_core.maintenance.handle_guard import ActiveHandleGuard
    from dahri_core.steward.contracts import CmdResult, FakeCommandRunner

    runner = FakeCommandRunner(
        handler=lambda argv, *_: (
            CmdResult(status, output, warning) if "lsof" in argv[0] else CmdResult(0, "launchd", "")
        )
    )
    client.app.state.dahri.handle_guard = ActiveHandleGuard(runner=runner)
    target = old(BREW)
    response = client.get(API + "/preview")
    assert response.status_code == 400
    assert "E_CACHE_OPEN_FILES_INCOMPLETE" in response.text
    assert target.exists()


def test_no_run_with_concurrent_recipe_or_expired_token(client: TestClient) -> None:
    from dahri_core.maintenance.plans import MaintenancePlanStore

    state = client.app.state.dahri
    state.maintenance_plans = MaintenancePlanStore(state.db, token_ttl_seconds=-1)
    target = old(BREW)
    token = client.get(API + "/preview").json()["token"]
    with state.ledger.cleanup_slot():
        assert client.post(API + "/run", json={"token": token}).status_code == 409
    assert client.post(API + "/run", json={"token": token}).status_code == 403
    assert target.exists()


def test_expired_passive_previews_do_not_accumulate_or_erase_history(client: TestClient) -> None:
    from dahri_core.maintenance.plans import MaintenancePlanStore

    state = client.app.state.dahri
    old(BREW)
    token = client.get(API + "/preview").json()["token"]
    assert client.post(API + "/run", json={"token": token}).status_code == 200
    old(BREW)
    plans = MaintenancePlanStore(state.db, token_ttl_seconds=-1)
    state.maintenance_plans = plans
    manual, _ = plans.create_plan(
        domain="clean", scan_status="complete", target_paths=[], payload={}, total_bytes=0
    )
    expired = client.get(API + "/preview").json()["token"]
    assert client.get(API + "/preview").json()["token"]
    assert plans.load_plan(expired.split(".")[0]) is None
    assert plans.load_plan(manual) and plans.load_plan(token.split(".")[0])
    assert plans.list_audit_entries()[1] == 1


def test_unrestored_file_requires_attention(client, monkeypatch):
    from dahri_core.maintenance import clean_now

    old(BREW)
    token = client.get(API + "/preview").json()["token"]

    def restore_failure(*_):
        raise clean_now.RestoreFailed()

    monkeypatch.setattr(clean_now, "_delete_verified", restore_failure)
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["unrestored_files"] == 1
    assert result["deleted_count"] == result["skipped_count"] == 0
    entry = client.get("/api/v1/ledger/timeline?limit=10").json()["items"][0]
    assert entry["outcome"] == "attention" and "파일 1개 복구 실패" in entry["title_ko"]


def test_new_download_has_explanation_but_no_grant(client: TestClient) -> None:
    target = old(BREW)
    os.utime(target)
    data = client.get(API + "/preview").json()
    assert not data["groups"] and not data["token"]
    note = next(item for item in data["exclusions"] if item["label"] == "Homebrew")
    assert note["reason"] == "recent" and note["occupied_bytes"] == target.stat().st_blocks * 512
    assert note["measured_at"] and note["action"] == "wait"


def test_manual_summary_only_counts_actual_deletions(client: TestClient) -> None:
    removed = old(BREW)
    size = removed.stat().st_size
    kept = old("Library/Caches/Quick Look/" + "a" * 32 + ".png", b"\x89PNG\r\n\x1a\nthumb")
    preview = client.get(API + "/preview").json()
    assert len(preview["groups"]) == 2
    kept.write_bytes(b"changed")
    receipt = client.post(API + "/run", json={"token": preview["token"]}).json()
    assert receipt["deleted_groups"] == [{"label": "Homebrew", "count": 1, "bytes": size}]
    assert receipt["deleted_bytes"] == size and receipt["skipped_count"] == 1
    assert not removed.exists() and kept.exists()
