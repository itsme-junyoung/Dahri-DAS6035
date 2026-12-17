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
