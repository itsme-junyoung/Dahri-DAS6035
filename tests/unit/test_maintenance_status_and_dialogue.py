"""Unit & integration tests for native system status, ProcessWatcher, read_status, and slow-Mac dialogue."""

from __future__ import annotations

import threading
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.api.device_readings import read_memory, read_status, read_storage
from dahri_core.config import DahriConfig
from dahri_core.errors import DahriError
from dahri_core.maintenance.schemas import SystemStatusProcessInfo
from dahri_core.maintenance.status_service import (
    ProcessWatcher,
    StatusMonitor,
    collect_system_status,
)
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import HostThermalMemoryState

AUTH = {"Authorization": "Bearer test-status-token"}


@pytest.fixture
def status_client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = DahriConfig(
        data_dir=tmp_path / "data",
        w1_managed_roots=[tmp_path / "Inbox"],
        model_profile="edge-qwen-2b-q4",
    )
    app = create_app(
        config=cfg,
        platform=InMemoryFakePlatformAdapter(),
        inference=FakeInferenceAdapter(profile_id="edge-qwen-2b-q4"),
        session_token="test-status-token",
    )
    with TestClient(app) as client:
        yield client, app.state.dahri


def _proc(
    pid: int,
    ppid: int,
    command: str,
    cpu: float,
    *,
    mem: int = 256 * 1024**2,
    zombie: bool = False,
) -> dict[str, object]:
    return {
        "pid": pid,
        "ppid": ppid,
        "command": command,
        "cpu_percent": cpu,
        "memory_bytes": mem,
        "is_zombie": zombie,
    }


def _status_payload(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "cpu_percent": 14.0,
        "cpu_per_core": [14.0, 14.0, 12.0, 16.0],
        "p_core_count": 6,
        "e_core_count": 12,
        "memory_total_bytes": 64 * 1024**3,
        "memory_used_bytes": 20 * 1024**3,
        "memory_wired_bytes": 4 * 1024**3,
        "memory_compressed_bytes": 2 * 1024**3,
        "swap_used_bytes": 0,
        "memory_pressure": "normal",
        "thermal_state": "nominal",
        "disk_total_bytes": 1000 * 1024**3,
        "disk_free_bytes": 500 * 1024**3,
        "disk_purgeable_bytes": 40 * 1024**3,
        "local_snapshot_count": 1,
        "battery_percent": 85.0,
        "battery_charging": True,
        "power_source": "ac",
        "trash_approx_bytes": 0,
        "trash_approx_complete": True,
        "zombie_count": 0,
        "zombie_parents": [],
        "zombie_parents_complete": True,
        "top_cpu_processes": [],
        "top_memory_processes": [],
        "captured_at": datetime.now(UTC).isoformat(),
    }
    base.update(overrides)
    return base


def test_process_watcher_requires_sustained_samples_and_resets_on_pid_reuse() -> None:
    watcher = ProcessWatcher(cpu_threshold=70.0, min_samples=2)

    # First sample: 1 occurrence >= 70% must not alert yet
    assert watcher.update([_proc(101, 1, "swift-frontend", 88.4)]) == []

    # Second consecutive sample for same (pid, ppid, command): fires alert
    alerts = watcher.update([_proc(101, 1, "swift-frontend", 91.2)])
    assert len(alerts) == 1
    assert alerts[0].pid == 101
    assert alerts[0].ppid == 1
    assert alerts[0].command == "swift-frontend"
    assert alerts[0].consecutive_samples == 2
    assert "해요" in alerts[0].reason_ko or "있어요" in alerts[0].reason_ko

    # Third consecutive sample increments count
    alerts_3 = watcher.update([_proc(101, 1, "swift-frontend", 74.0)])
    assert len(alerts_3) == 1
    assert alerts_3[0].consecutive_samples == 3

    # PID reuse with changed command or ppid must reset streak (no false alert)
    assert watcher.update([_proc(101, 1, "other-worker", 95.0)]) == []
    assert watcher.update([_proc(101, 99, "other-worker", 95.0)]) == []
    reused = watcher.update([_proc(101, 99, "other-worker", 95.0)])
    assert len(reused) == 1
    assert reused[0].ppid == 99
    assert reused[0].consecutive_samples == 2

    # Dropping below threshold clears streak
    assert watcher.update([_proc(101, 99, "other-worker", 35.0)]) == []
    assert watcher.update([_proc(101, 99, "other-worker", 80.0)]) == []

    # Zombies are ignored
    assert watcher.update([_proc(202, 1, "defunct", 99.0, zombie=True)]) == []
    assert watcher.update([_proc(202, 1, "defunct", 99.0, zombie=True)]) == []


def test_process_watcher_is_thread_safe() -> None:
    watcher = ProcessWatcher(cpu_threshold=70.0, min_samples=2)
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            for _ in range(25):
                watcher.update(
                    [
                        SystemStatusProcessInfo(
                            pid=500 + (idx % 3),
                            ppid=1,
                            command=f"worker-{idx % 3}",
                            cpu_percent=82.0,
                            memory_bytes=128 * 1024**2,
                        )
                    ]
                )
                watcher.snapshot()
        except Exception as exc:  # pragma: no cover - failure path
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors


def test_health_score_penalties_and_korean_bottleneck_classification() -> None:
    monitor = StatusMonitor()

    calm = monitor.evaluate(_status_payload())
    assert calm.health_score == 100
    assert calm.bottleneck_level == "calm"
    assert calm.bottleneck_summary_ko == "지금 Mac 상태가 전반적으로 쾌적해요."

    # Single sample high-CPU process (no alert yet, but high overall CPU)
    high_cpu = monitor.evaluate(
        _status_payload(
            cpu_percent=92.0,
            top_cpu_processes=[_proc(301, 1, "WindowServer", 92.0)],
        )
    )
    assert high_cpu.health_score < calm.health_score
    assert high_cpu.bottleneck_level == "urgent"
    assert "WindowServer" in high_cpu.bottleneck_summary_ko

    # Second consecutive sample triggers sustained process_alert
    sustained = monitor.evaluate(
        _status_payload(
            cpu_percent=42.0,
            top_cpu_processes=[_proc(301, 1, "WindowServer", 84.0)],
        )
    )
    assert len(sustained.process_alerts) == 1
    assert sustained.bottleneck_level == "watch"
    assert sustained.health_score < 100
    assert "WindowServer" in sustained.bottleneck_summary_ko

    # Memory pressure warn vs critical
    monitor.reset()
    mem_warn = monitor.evaluate(
        _status_payload(
            memory_pressure="warn",
            swap_used_bytes=2 * 1024**3,
            top_memory_processes=[_proc(401, 1, "Safari", 12.0, mem=12 * 1024**3)],
        )
    )
    mem_crit = monitor.evaluate(
        _status_payload(
            memory_pressure="critical",
            swap_used_bytes=5 * 1024**3,
            top_memory_processes=[_proc(401, 1, "Safari", 12.0, mem=22 * 1024**3)],
        )
    )
    assert mem_crit.health_score < mem_warn.health_score < 100
    assert mem_warn.bottleneck_level == "watch"
    assert mem_crit.bottleneck_level == "urgent"
    assert "메모리 여유가 거의 없어요" in mem_crit.bottleneck_summary_ko
    assert "Safari" in mem_crit.bottleneck_summary_ko

    # Thermal serious vs critical
    therm_serious = monitor.evaluate(_status_payload(thermal_state="serious"))
    therm_crit = monitor.evaluate(_status_payload(thermal_state="critical"))
    assert therm_crit.health_score < therm_serious.health_score < 100
    assert therm_serious.bottleneck_level == "watch"
    assert therm_crit.bottleneck_level == "urgent"
    assert "발열" in therm_serious.bottleneck_summary_ko

    # Low disk & zombie penalties & clamped floor
    low_disk = monitor.evaluate(_status_payload(disk_free_bytes=3 * 1024**3))
    assert low_disk.bottleneck_level == "urgent"
    assert "디스크" in low_disk.bottleneck_summary_ko

    zombies = monitor.evaluate(_status_payload(zombie_count=4))
    assert zombies.bottleneck_level == "watch"
    assert zombies.health_score == 95
    assert "잔여 프로세스" in zombies.bottleneck_summary_ko

    worst = monitor.evaluate(
        _status_payload(
            cpu_percent=99.0,
            memory_pressure="critical",
            swap_used_bytes=8 * 1024**3,
            thermal_state="critical",
            disk_free_bytes=1 * 1024**3,
            zombie_count=15,
            power_source="battery",
            battery_percent=5.0,
        )
    )
    assert 0 <= worst.health_score <= 100

    # Copy discipline: 해요체 only, no ~습니다/~입니다, no Mole or 임시 보관
    for snap in (calm, high_cpu, sustained, mem_warn, mem_crit, therm_serious, therm_crit, low_disk, zombies):
        assert "습니다" not in snap.bottleneck_summary_ko
        assert "입니다" not in snap.bottleneck_summary_ko
        assert "임시 보관" not in snap.bottleneck_summary_ko
        assert "Mole" not in snap.bottleneck_summary_ko


def test_read_status_recommended_tab_render_and_fallback(status_client) -> None:
    _, state = status_client

    # Calm / compute bottleneck -> recommended_tab="maintenance"
    reading = read_status(state, "chat:home")
    assert reading.metric == "status"
    assert reading.health_score == 100
    assert reading.bottleneck_level == "calm"
    assert reading.recommended_tab == "maintenance"
    assert reading.next_step == "none"
    rendered = reading.render()
    assert "macOS 시스템 상태" in rendered
    assert "100점" in rendered
    assert "메모리 사용량 20.0GiB / 64GiB · 여유 충분" in rendered

    # Preserve verbatim render behavior for memory and storage
    mem_rendered = read_memory(state, "chat:home").render()
    assert "macOS 메모리" in mem_rendered
    stor_rendered = read_storage(state, state.steward_service, "chat:home").render()
    assert "macOS 시동 디스크" in stor_rendered

    # Disk space primary bottleneck -> recommended_tab="cleanup"
    state.platform.set_system_status(_status_payload(disk_free_bytes=4 * 1024**3))
    disk_reading = read_status(state, "chat:home")
    assert disk_reading.recommended_tab == "cleanup"
    assert disk_reading.next_step == "cleanup"
    assert disk_reading.bottleneck_level == "urgent"

    # Compute bottleneck overrides disk -> recommended_tab="maintenance"
    state.platform.set_system_status(
        _status_payload(
            disk_free_bytes=4 * 1024**3,
            memory_pressure="critical",
            top_cpu_processes=[_proc(777, 1, "clang", 92.0)],
        )
    )
    collect_system_status(state)  # 1st sample for clang
    comp_reading = read_status(state, "chat:home")  # 2nd sample triggers alert
    assert comp_reading.recommended_tab == "maintenance"
    assert comp_reading.next_step == "maintenance"
    assert len(comp_reading.process_alerts) == 1
    assert "clang" in comp_reading.process_alerts[0]

    # Error fallback -> next_step="retry"
    def broken_probe() -> dict[str, object]:
        raise DahriError("probe failed")

    state.platform.probe_system_status = broken_probe  # type: ignore[method-assign]
    retry_reading = read_status(state, "chat:home")
    assert retry_reading.metric == "status"
    assert retry_reading.next_step == "retry"
    assert retry_reading.health_score is None


def test_conversation_slow_mac_routing_and_zero_regression(status_client) -> None:
    client, state = status_client
    client.post("/api/v1/conversation/provider", json={"provider": "off"}, headers=AUTH)

    def ask(message: str, **extra: object) -> dict[str, object]:
        res = client.post("/api/v1/conversation", json={"message": message, **extra}, headers=AUTH)
        assert res.status_code == 200, res.text
        return res.json()

    # 1. Bare "맥이 느려졌어" stays follow_up="device" with reading=None (existing UX contract)
    slow = ask("맥이 느려졌어")
    assert slow["follow_up"] == "device"
    assert slow["reading"] is None

    # 2. Zero regression on explicit memory / storage queries
    state.platform.literal_free_bytes = 25_000_000_000
    state.platform.set_host_governor(
        HostThermalMemoryState(
            ram_total_bytes=64 * 1024**3,
            ram_used_bytes=20 * 1024**3,
            memory_pressure="normal",
            thermal_state="nominal",
        )
    )
    mem_reply = ask("메모리 상태")
    assert mem_reply["follow_up"] == "memory"
    assert mem_reply["reading"]["metric"] == "memory"
    assert "여유 충분" in mem_reply["text"]

    stor_reply = ask("저장 공간 확인")
    assert stor_reply["follow_up"] == "storage"
    assert stor_reply["reading"]["metric"] == "storage"
    assert "25.0GB" in stor_reply["text"]

    # 3. Direct bottleneck & follow-up status queries route via _device() -> read_status()
    state.platform.set_system_status(
        _status_payload(
            cpu_percent=85.0,
            thermal_state="serious",
            top_cpu_processes=[_proc(808, 1, "Xcode", 85.0)],
        )
    )
    for query in (
        "전체 상태 점검하기",
        "상태 점검",
        "맥 상태",
        "맥이 버벅거려",
        "발열",
        "좀비 프로세스",
        "CPU 확인",
        "병목",
    ):
        ans = ask(query)
        assert ans["follow_up"] == "status", f"query={query!r}"
        reading = ans["reading"]
        assert reading is not None
        assert reading["metric"] == "status"
        assert reading["bottleneck_level"] in ("watch", "urgent")
        assert reading["recommended_tab"] == "maintenance"
        assert "macOS 시스템 상태" in ans["text"]

    # After 2+ probes on the same state, sustained alert is attached on reading
    latest = ask("전체 상태")
    assert latest["reading"]["process_alerts"]
    assert "Xcode" in latest["reading"]["process_alerts"][0]

    # 4. Follow-up "왜?" with reading_id explains status reading cleanly
    why = ask("왜?", reading_id=latest["reading"]["id"])
    assert why["follow_up"] == "status"
    assert why["reading"]["id"] == latest["reading"]["id"]
    assert why["explained_by"] == "app"


def test_get_maintenance_status_endpoint_and_sustained_alerts(status_client) -> None:
    client, state = status_client

    assert client.get("/api/v1/maintenance/status").status_code == 401

    state.platform.set_system_status(
        _status_payload(
            cpu_percent=78.0,
            top_cpu_processes=[_proc(911, 1, "python3", 79.5)],
        )
    )

    first = client.get("/api/v1/maintenance/status", headers=AUTH)
    assert first.status_code == 200
    body1 = first.json()
    assert body1["process_alerts"] == []
    assert body1["health_score"] < 100
    assert body1["bottleneck_level"] == "watch"

    second = client.get("/api/v1/maintenance/status", headers=AUTH)
    assert second.status_code == 200
    body2 = second.json()
    assert len(body2["process_alerts"]) == 1
    assert body2["process_alerts"][0]["command"] == "python3"
    assert body2["process_alerts"][0]["consecutive_samples"] == 2
    assert "python3" in body2["bottleneck_summary_ko"]
