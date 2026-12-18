"""The submission pauses unrelated actions even with old user preferences or a retained plan."""

from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.steward.personal_files import allowed_capture_scope


def test_paused_entry_points_cannot_run_or_reset_stored_preferences(tmp_path, monkeypatch):
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    captures = home / "captures"
    captures.mkdir()
    config = DahriConfig(
        data_dir=home / "data", w1_managed_roots=[home / "mixed", captures],
        w1_screenshot_only_roots=[captures], screenshot_habits_enabled=True,
        steward={"proactive_screenshot_care": True},
    )
    app = create_app(
        config=config, platform=InMemoryFakePlatformAdapter(), session_token="test", enable_steward=False,
    )
    state = app.state.dahri
    assert "screenshots" not in app.state.care.providers and "project" in app.state.care.providers
    assert not allowed_capture_scope(captures / "other.png", config)
    assert allowed_capture_scope(home / "mixed" / "notes.pdf", config)
    path = home / "mixed" / "스크린샷 2026-12-17.png"
    assert not allowed_capture_scope(path, config)
    assert state.policy.check_sacred_fence(path, op="rename")
    with TestClient(app, headers={"Authorization": "Bearer test"}) as client:
        base = "/api/v1/maintenance/optimize/"
        plan = client.post(base + "plan", json={})
        execute = client.post(base + "execute", json={"plan_id": "old", "approval_token": "old"})
        assert plan.status_code == execute.status_code == 403
        assert client.patch("/api/v1/screenshot-habits", json={"enabled": False}).status_code == 403
        assert state.config.screenshot_habits_enabled and state.config.steward.proactive_screenshot_care
        assert state.ledger.get_quarantine_status().item_count == 0


def test_downloads_and_captures_never_enter_organization(tmp_path, monkeypatch):
    import subprocess
    import sys
    import unicodedata
    from pathlib import Path

    import pytest

    from dahri_core.care.files import _new_paths
    from dahri_core.cli.cmd_scan_inbox import _collect_scan_files
    from dahri_core.errors import PolicyDeniedError
    from dahri_core.ports.inference import FakeInferenceAdapter

    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    folder = home / "Downloads"
    nested = folder / "course"
    nested.mkdir(parents=True)
    alias = home / "alias"
    alias.symlink_to(folder)
    docs = home / "Documents"
    docs.mkdir()
    pdf = nested / "sample.pdf"
    pdf.write_bytes(b"untouched")
    shot = docs / "Screenshot 2026-12-18.png"
    shot.touch()
    cfg = DahriConfig(data_dir=home / "data", w1_managed_roots=[folder, nested, docs])
    inference = FakeInferenceAdapter()
    app = create_app(config=cfg, platform=InMemoryFakePlatformAdapter(), inference=inference,
                     session_token="test", enable_steward=False)
    state = app.state.dahri
    assert {"downloads", "screenshots"}.isdisjoint(app.state.care.providers)
    assert {"installer", "project"} <= app.state.care.providers.keys()
    for path in (pdf, shot, alias / "course" / pdf.name, home / "DOWNLOADS" / "a.pdf",
                 home / unicodedata.normalize("NFD", "다운로드") / "b.txt"):
        assert not allowed_capture_scope(path, cfg)
        assert state.policy.check_sacred_fence(path, op="move_rename")
    assert allowed_capture_scope(docs / "notes.pdf", cfg)

    original = Path.iterdir
    listed = []

    def guarded(path):
        if path.is_relative_to(folder):
            listed.append(path)
            raise PermissionError
        return original(path)

    monkeypatch.setattr(Path, "iterdir", guarded)
    assert not _new_paths(state)
    assert not _collect_scan_files(folder, config=cfg)
    with TestClient(app, headers={"Authorization": "Bearer test"}) as client:
        roots = client.get("/api/v1/governance").json()["w1_managed_roots"]
        assert [root["organization_paused"] for root in roots] == [True, True, False]
        assert not roots[0]["screenshots_only"]
        assert client.post("/api/v1/scan/candidates", json={"roots": [str(folder)]}).json() == []
        assert client.post("/api/v1/scan", json={}).json()["queued_count"] == 0
        for path in (pdf, shot):
            assert client.post("/api/v1/scan", json={"paths": [str(path)]}).status_code == 403
        async def watch_event():
            await state.orchestrator.scan_new_files([pdf], trigger_kind="fsevents")

        with pytest.raises(PolicyDeniedError):
            client.portal.call(watch_event)
        other = home / "다운로드"
        other.mkdir()
        assert client.patch("/api/v1/governance", json={"w1_managed_roots": [str(other)]}).status_code == 403
        assert not listed and not inference.calls and pdf.read_bytes() == b"untouched"

    if sys.platform == "darwin":
        renamed = docs / "renamed.png"
        renamed.touch()
        assert allowed_capture_scope(renamed, cfg)
        subprocess.run(
            ["/usr/bin/xattr", "-w", "com.apple.metadata:kMDItemIsScreenCapture", "1", renamed],
            check=True,
        )
        assert not allowed_capture_scope(renamed, cfg)
