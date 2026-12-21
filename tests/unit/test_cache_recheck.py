"""An exit is a hint to inspect one app. Only an explicit fresh preview grants a run."""

import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_app_caches import CODE, PROFILE, simple
from test_clean_now import API, BREW, old
from test_clean_now import client as client

from dahri_core.maintenance.handle_guard import HandleProbeResult


def test_notification_preview_never_widens_on_run(client: TestClient) -> None:
    chrome = simple(CODE)
    others = [simple("Application Support/Code/Code Cache/js"), old(BREW)]
    assert client.get(API + "/preview?app=Other").status_code == 400
    data = client.get(API + "/preview?app=Chrome").json()
    assert [row["label"] for row in data["groups"]] == ["Chrome · 코드"]
    others.append(simple(PROFILE + "/Code Cache/wasm"))
    result = client.post(API + "/run", json={"token": data["token"]}).json()
    assert result["deleted_count"] == 3 and result["skipped_count"] == 0
    assert not chrome.exists() and all(path.exists() for path in others)
    assert client.post(API + "/run", json={"token": data["token"]}).status_code == 403


def test_exit_waits_for_last_helper_and_lock_then_notifies_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dahri_core.steward.contracts import FakeClock

    state = client.app.state.dahri
    clock = FakeClock(datetime(2026, 12, 21, 12, tzinfo=UTC))
    state.steward_service.clock = clock
    chrome = simple(CODE)
    running = {"google chrome helper (renderer)"}
    monkeypatch.setattr(
        state.handle_guard,
        "probe",
        lambda **_: HandleProbeResult("direct", frozenset(), frozenset(running), time.monotonic()),
    )

    def recheck(notify: bool = True) -> dict:
        response = client.post(API + "/recheck", params={"app": "Chrome", "notify": notify})
        assert response.status_code == 200 and "token" not in response.text
        return response.json()

    assert recheck()["retry"]
    running.clear()
    lock = chrome.parents[2] / "SingletonLock"
    lock.symlink_to("test-lock")
    assert recheck()["retry"]
    lock.unlink()
    assert recheck(False)["delivery_id"] is None
    clock.advance(timedelta(hours=11))
    assert recheck()["delivery_id"] is None
    clock.advance(timedelta(hours=13))
    first = recheck()
    assert first["bytes"] > 0 and first["delivery_id"]
    assert client.post(
        "/api/v1/steward/notifications/" + first["delivery_id"] + "/delivered"
    ).is_success
    assert recheck()["delivery_id"] is None
    clock.advance(timedelta(days=2))
    assert recheck()["delivery_id"] is None
    assert chrome.is_dir()
    with state.db.read_connection() as conn:
        assert conn.execute("SELECT count(*) FROM maintenance_plans").fetchone()[0] == 0


def test_daily_cap_and_disabled_notifications(client: TestClient) -> None:
    from dahri_core.steward.contracts import FakeClock

    state = client.app.state.dahri
    service = state.steward_service
    service.clock = FakeClock(datetime(2026, 12, 21, 12, tzinfo=UTC))
    simple(CODE)
    simple("Application Support/Code/Code Cache/js")

    def reserve(app: str) -> str | None:
        return client.post(API + "/recheck", params={"app": app, "notify": True}).json()[
            "delivery_id"
        ]

    cfg = state.config.steward
    service.apply_config(
        state.config.model_copy(update={"steward": cfg.model_copy(update={"enabled": False})})
    )
    assert not reserve("Chrome")
    service.apply_config(
        state.config.model_copy(
            update={"steward": cfg.model_copy(update={"daily_notification_cap": 1})}
        )
    )
    assert reserve("Chrome")
    assert not reserve("VS Code")
