from datetime import UTC, datetime
from unittest.mock import Mock

from dahri_core.api.device_readings import read_status
from dahri_core.maintenance.schemas import SystemStatusSnapshot


def test_partial_host_probe_cannot_report_a_healthy_mac(monkeypatch) -> None:
    state = Mock()
    state.steward_service.clock.now.return_value = datetime.now(UTC)
    probe = SystemStatusSnapshot(
        source="fallback",
        captured_at=datetime.now(UTC),
        cpu_percent=0,
        memory_total_bytes=16 << 30,
        memory_used_bytes=8 << 30,
    )
    monkeypatch.setattr("dahri_core.api.device_readings.collect_system_status", lambda _: probe)
    reading = read_status(state, "chat:home")
    assert reading.next_step == "retry"
    assert reading.health_score is None
    assert "100점" not in reading.render()


def test_only_complete_probe_data_can_back_a_swift_summary() -> None:
    from dahri_core.maintenance.status_service import StatusMonitor
    from dahri_core.ports.platform import InMemoryFakePlatformAdapter

    raw = InMemoryFakePlatformAdapter().probe_system_status()
    monitor = StatusMonitor()
    assert monitor.evaluate(raw).source == "swift"
    zero = {**raw, "memory_used_bytes": 0}
    assert monitor.evaluate({**zero, "memory_measured": True}).source == "swift"
    assert monitor.evaluate({**zero, "memory_measured": False}).source == "fallback"
    monitor.evaluate({**raw, "memory_measured": False, "memory_pressure": "critical"})
    assert not monitor.memory_pressure_watcher.has_critical_streak()
    assert monitor.evaluate({**raw, "memory_used_bytes": raw["memory_total_bytes"] + 1}).source == "fallback"
    for key in ("captured_at", "thermal_state", "memory_pressure", "cpu_percent"):
        assert monitor.evaluate({**raw, key: None}).source == "fallback"
    assert monitor.evaluate({**raw, "captured_at": "2026-02-30T12:00:00Z"}).source == "fallback"


def test_cli_distinguishes_measured_memory_from_fallback(tmp_path, monkeypatch) -> None:
    from typer.testing import CliRunner

    from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
    from dahri_core.cli.main import app
    from dahri_core.ports.platform import InMemoryFakePlatformAdapter

    monkeypatch.setenv("DAHRI_DATA_DIR", str(tmp_path))
    raw = InMemoryFakePlatformAdapter().probe_system_status()
    monkeypatch.setattr(MacOSPlatformAdapter, "probe_system_status", lambda _: raw)
    runner = CliRunner()
    result = runner.invoke(app, ["steward", "pressure"])
    assert result.exit_code == 0, result.output
    assert "메모리 사용량 20.0GiB / 64GiB · 여유 충분" in result.output
    raw.pop("memory_used_bytes")
    result = runner.invoke(app, ["steward", "pressure"])
    assert result.exit_code == 0, result.output
    assert "메모리 사용량 미확인" in result.output
    assert "GiB" not in result.output and "여유 충분" not in result.output
