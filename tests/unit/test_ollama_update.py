"""System app and update staging area are both synthetic. Never use the real installer."""

import hashlib
import io
import os
import plistlib
import subprocess
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_clean_now import API, BREW, old
from test_clean_now import client as client
from test_system_caches import UPDATE

from dahri_core.maintenance import ollama_update as update
from dahri_core.maintenance.handle_guard import HandleProbeResult
from dahri_core.steward.contracts import FakeClock
from dahri_core.storage.exclusions import is_protected_cache_path

URL = API + "/ollama"
VERSION = "0.40.25"


@pytest.fixture
def staged(client, monkeypatch):
    app = Path.home() / "system/Applications/Ollama.app"
    files = {
        "Contents/Info.plist": plistlib.dumps(
            {
                "CFBundleIdentifier": "com.electron.ollama",
                "CFBundleExecutable": "Ollama",
                "CFBundleVersion": VERSION,
                "CFBundleShortVersionString": VERSION,
            }
        ),
        "Contents/MacOS/Ollama": b"program",
        "Contents/Resources/library": b"resource",
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for folder in ("", "Contents", "Contents/MacOS", "Contents/Resources"):
            archive.mkdir(f"Ollama.app/{folder}".rstrip("/"))
        for name, data in files.items():
            archive.writestr("Ollama.app/" + name, data)
    content = buffer.getvalue()
    target = old(UPDATE, content)
    for name, data in files.items():
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (app / "Contents/MacOS/Ollama").chmod(0o755)
    monkeypatch.setattr(update, "_APP", app)
    clock = FakeClock(datetime(2026, 12, 21, 12, tzinfo=UTC))
    monkeypatch.setattr(update, "_CHECKED", clock.now().date())
    monkeypatch.setattr(client.app.state.dahri.steward_service, "clock", clock)
    monkeypatch.setattr(
        update, "_RELEASES", {len(content): (VERSION, hashlib.sha256(content).hexdigest())}
    )
    monkeypatch.setattr(update, "_verify_signature", lambda: None)
    return target


def test_proposal_requires_separate_approval_and_records_one_deletion(client, staged):
    model = old(".ollama/models/blobs/keep")
    settings = old(".ollama/settings")
    executable = update._APP / "Contents/MacOS/Ollama"
    size = staged.stat().st_size
    assert is_protected_cache_path(staged)
    assert not client.get(API + "/preview").json()["token"]
    proposal = client.get(URL)
    assert str(Path.home()) not in proposal.text
    data = proposal.json()
    assert data["bytes"] == size and data["version"] == VERSION and staged.exists()
    request = {"token": data["token"]}
    assert client.post(URL + "/run", json={**request, "path": str(model)}).status_code == 400
    assert client.post(API + "/run", json=request).status_code == 403
    assert staged.exists()
    old(BREW)
    other = client.get(API + "/preview").json()["token"]
    assert client.post(URL + "/run", json={"token": other}).status_code == 403
    request = {"token": client.get(URL).json()["token"]}
    result = client.post(URL + "/run", json=request).json()
    assert result["deleted_count"] == 1 and result["deleted_bytes"] == size
    assert result["skipped_count"] == 0 and result["unrestored_files"] == 0
    assert result["deleted_groups"][0]["label"] == "Ollama 설치 파일"
    assert not staged.exists() and staged.parent.exists()
    assert all(p.exists() for p in (settings, model, executable, Path.home() / BREW))
    assert client.post(URL + "/run", json=request).status_code == 403
    entry = client.get("/api/v1/ledger/timeline?limit=1").json()["items"][0]
    assert "Ollama 설치 파일 · 1개 삭제" in entry["title_ko"]
    assert not entry["can_undo"] and "여유 공간" in entry["title_ko"]


@pytest.mark.parametrize(
    "case",
    [
        "pending",
        "rollback",
        "backup",
        "upgraded",
        "unknown",
        "unsigned",
        "same_version_incomplete",
        "wrong_archive",
        "extra_update",
        "reinstall",
        "link",
        "in_use",
        "open",
        "incomplete_probe",
        "expired_release",
        "ambiguous_install",
        "not_executable",
        "redirected",
    ],
)
def test_unconfirmed_or_changing_updates_stay_protected(client, staged, case, monkeypatch):
    request = {"token": client.get(URL).json()["token"]}
    root = staged.parents[2]
    if case in {"pending", "rollback"}:
        plist = update._APP / "Contents/Info.plist"
        meta = plistlib.loads(plist.read_bytes())
        meta["CFBundleVersion"] = meta["CFBundleShortVersionString"] = (
            "0.40.22" if case == "pending" else "0.40.26"
        )
        plist.write_bytes(plistlib.dumps(meta))
    elif case in {"backup", "upgraded"}:
        (root / case).mkdir()
    elif case == "unknown":
        monkeypatch.setattr(update, "_RELEASES", {})
    elif case == "unsigned":

        def deny():
            raise subprocess.CalledProcessError(1, "codesign")

        monkeypatch.setattr(update, "_verify_signature", deny)
    elif case == "same_version_incomplete":
        (update._APP / "Contents/Resources/library").write_bytes(b"modified")
    elif case == "wrong_archive":
        monkeypatch.setattr(update, "_RELEASES", {staged.stat().st_size: (VERSION, "0" * 64)})
    elif case == "extra_update":
        (staged.parent / "other.zip").touch()
    elif case == "reinstall":
        staged.touch()
    elif case == "link":
        (staged.parent / "keep").hardlink_to(staged)
    elif case == "not_executable":
        (update._APP / "Contents/MacOS/Ollama").chmod(0o644)
    elif case == "redirected":
        parent = staged.parent
        moved = parent.rename(Path.home() / "moved")
        parent.symlink_to(moved)
    elif case == "ambiguous_install":
        (update._APP.parent / "Ollama 2.app").mkdir()
    elif case == "expired_release":
        client.app.state.dahri.steward_service.clock.advance(timedelta(days=30))
    else:
        probe = HandleProbeResult(
            "direct",
            frozenset({str(staged)}) if case == "open" else frozenset(),
            frozenset({"ollama"}) if case == "in_use" else frozenset(),
            time.monotonic(),
            complete=case != "incomplete_probe",
        )
        monkeypatch.setattr(client.app.state.dahri.handle_guard, "probe", lambda **_: probe)
    assert client.get(URL).json() is None
    result = client.post(URL + "/run", json=request).json()
    assert result["deleted_count"] == 0 and result["skipped_count"] == 1 and staged.exists()
    entry = client.get("/api/v1/ledger/timeline?limit=1").json()["items"][0]
    assert "Ollama 설치 파일" in entry["title_ko"] and "1개 건너뜀" in entry["title_ko"]


def test_same_bytes_new_inode_is_not_approved(client, staged):
    request = {"token": client.get(URL).json()["token"]}
    content = staged.read_bytes()
    other = old("replacement.zip", content)
    os.replace(other, staged)
    result = client.post(URL + "/run", json=request).json()
    assert result["skipped_count"] == 1 and staged.read_bytes() == content


def test_recheck_after_expensive_bundle_verification(client, staged, monkeypatch):
    request = {"token": client.get(URL).json()["token"]}
    monkeypatch.setattr(
        update, "_verify_signature", lambda: (staged.parents[2] / "upgraded").touch()
    )
    result = client.post(URL + "/run", json=request).json()
    assert result["skipped_count"] == 1 and staged.exists()


def test_new_installation_of_same_release_requires_new_grant(client, staged):
    request = {"token": client.get(URL).json()["token"]}
    binary = update._APP / "Contents/MacOS/Ollama"
    replacement = binary.with_suffix(".replacement")
    replacement.write_bytes(binary.read_bytes())
    replacement.chmod(0o755)
    os.replace(replacement, binary)
    assert client.get(URL).json()["token"] != request["token"]
    result = client.post(URL + "/run", json=request).json()
    assert result["skipped_count"] == 1 and staged.exists()


def test_restoration_failure_never_reports_success(client, staged, monkeypatch):
    request = {"token": client.get(URL).json()["token"]}

    def unconfirmed(*args, **kwargs):
        raise update.clean.RestoreFailed

    monkeypatch.setattr(update.clean, "_delete_verified", unconfirmed)
    result = client.post(URL + "/run", json=request).json()
    assert result["deleted_count"] == result["skipped_count"] == 0 and staged.exists()
    assert result["unrestored_files"] == 1 and result["free_delta_bytes"] is None
    entry = client.get("/api/v1/ledger/timeline?limit=1").json()["items"][0]
    assert entry["outcome"] == "attention" and "복구 실패" in entry["title_ko"]


def test_backup_during_final_bundle_walk_blocks_deletion(client, staged, monkeypatch):
    request = {"token": client.get(URL).json()["token"]}
    bundle = update._bundle

    def race(file, archive=None):
        stamp = bundle(file, archive)
        if archive is None:
            (staged.parents[2] / "backup").mkdir()
        return stamp

    monkeypatch.setattr(update, "_bundle", race)
    result = client.post(URL + "/run", json=request).json()
    assert result["skipped_count"] == 1 and staged.exists()
