"""The CLI seed and a subsequently opened Control Center share one local steward."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from dahri_core.api.app import create_app
from dahri_core.cli.main import app as cli
from dahri_core.config import DahriConfig
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter


def test_offline_demo_to_daemon_inbox_and_idempotent_delivery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = tmp_path / "profile"
    monkeypatch.setenv("DAHRI_DATA_DIR", str(data))
    result = CliRunner().invoke(cli, ["steward", "simulate", "--demo", "--json"])
    assert result.exit_code == 0, result.output

    app = create_app(config=DahriConfig(data_dir=data), platform=InMemoryFakePlatformAdapter(),
                     inference=FakeInferenceAdapter(), session_token="test-session")
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer test-session"
        root = "/api/v1/steward"
        status = client.get(root + "/status").json()
        assert status["has_synthetic_data"] and not status["scheduler_running"]
        assert status["notifications_sent_today"] == 0
        deliveries = client.get(root + "/notifications/pending").json()
        offer = next(d for d in deliveries if d["category"] == "ROUTINE_OFFER")
        assert offer["is_synthetic"] and offer["deep_link_path"] == "/insights?id=" + offer["insight_id"]
        ack = root + "/notifications/" + offer["id"] + "/delivered"
        assert client.post(ack).json()["status"] == "delivered"
        assert client.post(ack).json()["status"] == "already_delivered"
        focus = {"id": offer["insight_id"]}
        [item] = client.get(root + "/insights", params=focus).json()
        assert item["recommended_interval_days"] == 7
        action_route = root + "/insights/" + item["id"] + "/action"
        assert client.post(action_route, json={"action": "accept_routine"}).status_code == 400
        assert client.get(root + "/routines").json() == []
        assert client.post(action_route, json={"action": "dismiss"}).json()["status"] == "dismissed"
        [history] = client.get(root + "/insights", params=focus).json()
        assert history["status"] == "dismissed"
        series = root + "/subjects/app:docker/series"
        assert client.get(series, params={"synthetic_only": True}).json()["points"]
        assert not client.get(series, params={"synthetic_only": False}).json()["points"]
        assert client.post(root + "/simulate", json={"clear": True}).json()["unread_insight_count"] == 0
