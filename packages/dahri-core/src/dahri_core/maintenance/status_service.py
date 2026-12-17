"""Native system status evaluation, ProcessWatcher tracking, and Korean bottleneck summary."""

from __future__ import annotations

import contextlib
import math
import re
import shlex
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from dahri_core.maintenance.protection import PRESERVED_PLIST_PREFIXES
from dahri_core.maintenance.schemas import (
    DanglingLaunchAgent,
    OSDaemonFlag,
    SystemStatusAlert,
    SystemStatusMemoryGroup,
    SystemStatusProcessInfo,
    SystemStatusSnapshot,
    TerminalHandoff,
)
from dahri_core.schemas import InsightPayload
from dahri_core.steward.copy_ko import format_bytes_ko
from dahri_core.steward.detectors import InsightCandidate

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

BottleneckLevel = Literal["calm", "watch", "urgent"]
MemoryPressure = Literal["normal", "warn", "critical"]
ThermalState = Literal["nominal", "fair", "serious", "critical"]
PowerSource = Literal["ac", "battery", "unknown"]

_VALID_PRESSURES: frozenset[str] = frozenset({"normal", "warn", "critical"})
_VALID_THERMALS: frozenset[str] = frozenset({"nominal", "fair", "serious", "critical"})
_VALID_POWER_SOURCES: frozenset[str] = frozenset({"ac", "battery", "unknown"})

_GIB = 1024**3
_SNAPSHOT_TS_RE = re.compile(r"(?:^|\.)(\d{4}-\d{2}-\d{2}-\d{6})(?:\.|$)")
_SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_OS_DAEMON_LABELS_KO: Mapping[str, str] = {
    "mds_stores": "Spotlight 검색 색인 (mds_stores)",
    "mediaanalysisd": "사진·미디어 분석 (mediaanalysisd)",
    "bird": "iCloud Drive 동기화 (bird)",
}
_DEFAULT_PRESSURE_HYSTERESIS_SAMPLES = 3
_DEFAULT_PRESSURE_HYSTERESIS_WINDOW_S = 600.0  # 10 minutes, independent of 4x Low Power Mode backoff
_DEFAULT_PRESSURE_MIN_SAMPLE_INTERVAL_S = 55.0
_DEFAULT_STATUS_CACHE_TTL_S = 30.0


def sanitize_process_name(name: str | None, *, max_len: int = 40) -> str:
    """Scrub non-printable/control characters and clamp process/label names to `<= 40` chars."""
    if not isinstance(name, str):
        return "알 수 없는 앱"
    cleaned_chars = [
        ch
        for ch in name
        if ord(ch) >= 0x20 and ord(ch) != 0x7F and unicodedata.category(ch) not in ("Cc", "Cf")
    ]
    collapsed = " ".join("".join(cleaned_chars).split()).strip()
    if not collapsed:
        return "알 수 없는 앱"
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max(1, max_len - 1)] + "…"


def compute_oldest_snapshot_age_hours(
    snapshot_names: Sequence[str] | None,
    *,
    now: datetime | None = None,
) -> int | None:
    """Parse `YYYY-MM-DD-HHMMSS` timestamps from `tmutil listlocalsnapshots` names (never fabricate GiB)."""
    if not snapshot_names:
        return None
    local_tz = (now.tzinfo if now is not None and now.tzinfo is not None else datetime.now().astimezone().tzinfo)
    ref_now = now.astimezone(local_tz) if now is not None else datetime.now(local_tz)
    oldest: datetime | None = None
    for raw in snapshot_names:
        if not isinstance(raw, str):
            continue
        match = _SNAPSHOT_TS_RE.search(raw.strip())
        if match is None:
            continue
        try:
            parsed = datetime.strptime(match.group(1), "%Y-%m-%d-%H%M%S").replace(tzinfo=local_tz)
        except ValueError:
            continue
        if oldest is None or parsed < oldest:
            oldest = parsed
    if oldest is None:
        return None
    return max(0, int((ref_now - oldest).total_seconds() // 3600))


def _is_preserved_plist_label(label: str) -> bool:
    lower = label.strip().lower()
    return any(lower.startswith(pref.lower()) for pref in PRESERVED_PLIST_PREFIXES)


@dataclass
class _TrackedProcess:
    pid: int
    ppid: int
    command: str
    cpu_percent: float
    consecutive_samples: int
    first_seen: float
    last_seen: float


def _coerce_process(entry: SystemStatusProcessInfo | Mapping[str, Any]) -> SystemStatusProcessInfo | None:
    if isinstance(entry, SystemStatusProcessInfo):
        return entry
    if isinstance(entry, Mapping):
        try:
            return SystemStatusProcessInfo.model_validate(entry)
        except Exception:
            return None
    return None


def _finite_nonneg(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num) or num < 0.0:
        return default
    return num


def _nonneg_int(value: Any, default: int = 0) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, num)


class ProcessWatcher:
    """Thread-safe tracker keyed by `(pid, ppid, command)` detecting sustained high CPU."""

    def __init__(
        self,
        *,
        cpu_threshold: float = 70.0,
        min_samples: int = 2,
        min_window_seconds: float = 0.0,
    ) -> None:
        if cpu_threshold < 0.0:
            raise ValueError("cpu_threshold must be non-negative")
        if min_samples < 1:
            raise ValueError("min_samples must be at least 1")
        if min_window_seconds < 0.0:
            raise ValueError("min_window_seconds must be non-negative")
        self._cpu_threshold = float(cpu_threshold)
        self._min_samples = int(min_samples)
        self._min_window_seconds = float(min_window_seconds)
        self._lock = threading.Lock()
        self._tracked: dict[tuple[int, int, str], _TrackedProcess] = {}

    def _build_alerts_locked(self) -> list[SystemStatusAlert]:
        alerts: list[SystemStatusAlert] = []
        for rec in self._tracked.values():
            if rec.consecutive_samples < self._min_samples:
                continue
            if (rec.last_seen - rec.first_seen) < self._min_window_seconds:
                continue
            alerts.append(
                SystemStatusAlert(
                    pid=rec.pid,
                    ppid=rec.ppid,
                    command=rec.command,
                    cpu_percent=round(rec.cpu_percent, 1),
                    consecutive_samples=rec.consecutive_samples,
                    reason_ko=(
                        f"{rec.command} 프로세스가 연속 {rec.consecutive_samples}회 동안 "
                        f"CPU {rec.cpu_percent:.1f}%를 쓰고 있어요."
                    ),
                )
            )
        alerts.sort(key=lambda item: (-item.cpu_percent, -item.consecutive_samples, item.pid, item.command))
        return alerts

    def update(
        self,
        processes: Sequence[SystemStatusProcessInfo | Mapping[str, Any]],
        *,
        now: float | None = None,
    ) -> list[SystemStatusAlert]:
        """Record one process sample and return currently active sustained high-CPU alerts."""
        ts = time.monotonic() if now is None else float(now)
        hot_by_key: dict[tuple[int, int, str], float] = {}
        for raw_entry in processes:
            proc = _coerce_process(raw_entry)
            if proc is None or proc.is_zombie or proc.pid <= 0:
                continue
            command = proc.command.strip()
            if not command:
                continue
            cpu = _finite_nonneg(proc.cpu_percent)
            if cpu < self._cpu_threshold:
                continue
            key = (proc.pid, proc.ppid, command)
            prev = hot_by_key.get(key)
            if prev is None or cpu > prev:
                hot_by_key[key] = cpu

        with self._lock:
            next_tracked: dict[tuple[int, int, str], _TrackedProcess] = {}
            for key, cpu in hot_by_key.items():
                existing = self._tracked.get(key)
                if existing is not None:
                    next_tracked[key] = _TrackedProcess(
                        pid=key[0],
                        ppid=key[1],
                        command=key[2],
                        cpu_percent=cpu,
                        consecutive_samples=existing.consecutive_samples + 1,
                        first_seen=existing.first_seen,
                        last_seen=ts,
                    )
                else:
                    next_tracked[key] = _TrackedProcess(
                        pid=key[0],
                        ppid=key[1],
                        command=key[2],
                        cpu_percent=cpu,
                        consecutive_samples=1,
                        first_seen=ts,
                        last_seen=ts,
                    )
            self._tracked = next_tracked
            return self._build_alerts_locked()

    def snapshot(self) -> list[SystemStatusAlert]:
        """Return currently active sustained high-CPU alerts without advancing samples."""
        with self._lock:
            return self._build_alerts_locked()

    def reset(self) -> None:
        """Clear all tracked process streaks."""
        with self._lock:
            self._tracked.clear()


def compute_health_score(
    *,
    cpu_percent: float,
    memory_pressure: MemoryPressure,
    memory_total_bytes: int,
    memory_used_bytes: int,
    swap_used_bytes: int,
    thermal_state: ThermalState,
    disk_total_bytes: int,
    disk_free_bytes: int,
    zombie_count: int,
    process_alerts: Sequence[SystemStatusAlert],
    battery_percent: float | None = None,
    power_source: PowerSource = "unknown",
) -> int:
    """Compute deterministic 0-100 health score from normalized telemetry."""
    score = 100

    # CPU load & sustained process alerts
    if cpu_percent >= 90.0:
        score -= 25
    elif cpu_percent >= 75.0:
        score -= 15
    elif cpu_percent >= 55.0:
        score -= 7
    if process_alerts:
        score -= min(15, 8 + 4 * (len(process_alerts) - 1))

    # Memory pressure, RAM saturation, and swap usage
    if memory_pressure == "critical":
        score -= 30
    elif memory_pressure == "warn":
        score -= 16
    elif memory_total_bytes > 0 and (memory_used_bytes / memory_total_bytes) >= 0.90:
        score -= 6

    if swap_used_bytes >= 4 * _GIB:
        score -= 8
    elif swap_used_bytes >= 1 * _GIB:
        score -= 4

    # Thermal posture
    if thermal_state == "critical":
        score -= 25
    elif thermal_state == "serious":
        score -= 15
    elif thermal_state == "fair":
        score -= 6

    # Disk free capacity
    if disk_total_bytes > 0:
        free_ratio = disk_free_bytes / disk_total_bytes
        if disk_free_bytes < 5 * _GIB or free_ratio < 0.05:
            score -= 25
        elif disk_free_bytes < 15 * _GIB or free_ratio < 0.10:
            score -= 15
        elif free_ratio < 0.15:
            score -= 8

    # Zombie processes
    if zombie_count >= 10:
        score -= 10
    elif zombie_count >= 3:
        score -= 5
    elif zombie_count >= 1:
        score -= 2

    # Low unplugged battery
    if power_source == "battery" and battery_percent is not None:
        if battery_percent < 10.0:
            score -= 8
        elif battery_percent < 20.0:
            score -= 4

    return max(0, min(100, int(score)))


def classify_bottleneck(
    *,
    health_score: int,
    cpu_percent: float,
    memory_pressure: MemoryPressure,
    swap_used_bytes: int,
    thermal_state: ThermalState,
    disk_total_bytes: int,
    disk_free_bytes: int,
    zombie_count: int,
    top_cpu_processes: Sequence[SystemStatusProcessInfo],
    top_memory_processes: Sequence[SystemStatusProcessInfo],
    process_alerts: Sequence[SystemStatusAlert],
    top_memory_groups: Sequence[SystemStatusMemoryGroup] = (),
    os_daemon_flags: Sequence[OSDaemonFlag] = (),
) -> tuple[BottleneckLevel, str]:
    """Classify bottleneck severity and render a crisp Korean 해요체 diagnosis line."""
    disk_critical = disk_total_bytes > 0 and (
        disk_free_bytes < 5 * _GIB or (disk_free_bytes / disk_total_bytes) < 0.05
    )
    disk_low = disk_total_bytes > 0 and (
        disk_free_bytes < 15 * _GIB or (disk_free_bytes / disk_total_bytes) < 0.12
    )

    is_urgent = (
        memory_pressure == "critical"
        or thermal_state == "critical"
        or cpu_percent >= 90.0
        or disk_critical
        or health_score < 60
    )
    is_watch = (
        is_urgent
        or memory_pressure == "warn"
        or thermal_state in ("fair", "serious")
        or cpu_percent >= 65.0
        or bool(process_alerts)
        or bool(os_daemon_flags)
        or zombie_count >= 3
        or swap_used_bytes >= 1 * _GIB
        or disk_low
        or health_score < 85
    )
    level: BottleneckLevel = "urgent" if is_urgent else ("watch" if is_watch else "calm")

    lead_mem_name = (
        sanitize_process_name(top_memory_groups[0].group_name)
        if top_memory_groups
        else (sanitize_process_name(top_memory_processes[0].command) if top_memory_processes else None)
    )

    # Highest-priority Korean bottleneck diagnosis (해요체, zero ~습니다/~입니다)
    if memory_pressure == "critical":
        if lead_mem_name:
            return level, f"메모리 여유가 거의 없어요. {lead_mem_name} 앱의 메모리 사용량을 확인해 보세요."
        return level, "메모리 여유가 거의 없어요. 쓰지 않는 앱을 닫아 여유를 확보해 보세요."

    if thermal_state == "critical":
        return level, "기기가 많이 뜨거워져 속도를 낮추고 있어요. 무거운 작업을 잠시 멈춰 보세요."

    if thermal_state == "serious":
        return level, "발열이 높아져 성능이 제한될 수 있어요. 부하가 큰 앱을 확인해 보세요."

    if process_alerts:
        lead_alert = process_alerts[0]
        return (
            level,
            f"{lead_alert.command} 프로세스가 CPU {lead_alert.cpu_percent:.0f}%를 계속 쓰고 있어 느려질 수 있어요.",
        )

    if os_daemon_flags:
        lead_flag = os_daemon_flags[0]
        return level, f"{lead_flag.label_ko} 작업이 CPU를 많이 쓰고 있어 잠시 느려질 수 있어요."

    if cpu_percent >= 75.0:
        if top_cpu_processes:
            lead_cpu = top_cpu_processes[0]
            return level, f"CPU 사용률이 {cpu_percent:.0f}%로 높아요. {lead_cpu.command} 작업을 확인해 보세요."
        return level, f"CPU 사용률이 {cpu_percent:.0f}%로 높아요. 실행 중인 작업을 확인해 보세요."

    if memory_pressure == "warn":
        if lead_mem_name:
            return level, f"메모리 여유가 적어요. {lead_mem_name} 앱 사용량을 살펴보세요."
        return level, "메모리 여유가 적어요. 열어 둔 앱을 확인해 보세요."

    if disk_critical:
        return level, "시동 디스크 여유 공간이 아주 부족해요. 캐시와 불필요한 파일을 정리해 보세요."

    if disk_low:
        return level, "시동 디스크 여유 공간이 줄어들고 있어요. 캐시 정리를 검토해 보세요."

    if zombie_count >= 3:
        return level, f"종료되지 않은 잔여 프로세스가 {zombie_count}개 있어요. 실행한 앱을 확인해 보세요."

    if swap_used_bytes >= 1 * _GIB:
        return level, "스왑 메모리 사용량이 늘어나 반응이 느려질 수 있어요."

    if level == "watch":
        return level, "백그라운드 작업이 평소보다 조금 많아졌어요. 상태를 가볍게 살펴보세요."

    return "calm", "지금 Mac 상태가 전반적으로 쾌적해요."


def _parse_process_list(raw_items: Any) -> list[SystemStatusProcessInfo]:
    if not isinstance(raw_items, Sequence) or isinstance(raw_items, (str, bytes)):
        return []
    parsed: list[SystemStatusProcessInfo] = []
    for item in raw_items:
        proc = _coerce_process(item)
        if proc is not None:
            parsed.append(
                proc.model_copy(update={"command": sanitize_process_name(proc.command)})
            )
    return parsed


def _parse_captured_at(raw_value: Any) -> datetime | None:
    if isinstance(raw_value, str):
        try:
            raw_value = datetime.fromisoformat(raw_value)
        except ValueError:
            return None
    if isinstance(raw_value, datetime) and raw_value.tzinfo is not None:
        return raw_value
    return None


class MemoryPressureWatcher:
    """Thread-safe 3-consecutive-sample / 10-min `critical` memory-pressure hysteresis detector."""

    def __init__(
        self,
        *,
        min_samples: int = _DEFAULT_PRESSURE_HYSTERESIS_SAMPLES,
        window_seconds: float = _DEFAULT_PRESSURE_HYSTERESIS_WINDOW_S,
        min_sample_interval_s: float = _DEFAULT_PRESSURE_MIN_SAMPLE_INTERVAL_S,
    ) -> None:
        if min_samples < 1:
            raise ValueError("min_samples must be at least 1")
        if window_seconds <= 0.0:
            raise ValueError("window_seconds must be positive")
        if min_sample_interval_s < 0.0:
            raise ValueError("min_sample_interval_s must be non-negative")
        self._min_samples = int(min_samples)
        self._window_seconds = float(window_seconds)
        self._min_sample_interval_s = float(min_sample_interval_s)
        self._lock = threading.Lock()
        self._critical_timestamps: deque[float] = deque()

    def update(
        self,
        memory_pressure: MemoryPressure | None,
        *,
        top_memory_groups: Sequence[SystemStatusMemoryGroup] = (),
        os_daemon_flags: Sequence[OSDaemonFlag] = (),
        dangling_launch_agents: Sequence[DanglingLaunchAgent] = (),
        now: float | None = None,
        now_local: datetime | None = None,
    ) -> InsightCandidate | None:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if memory_pressure != "critical":
                self._critical_timestamps.clear()
                return None
            cutoff = ts - self._window_seconds
            while self._critical_timestamps and self._critical_timestamps[0] < cutoff:
                self._critical_timestamps.popleft()
            if (
                self._critical_timestamps
                and (ts - self._critical_timestamps[-1]) < self._min_sample_interval_s
            ):
                return None
            self._critical_timestamps.append(ts)
            if len(self._critical_timestamps) < self._min_samples:
                return None

        causal = build_causal_summary_ko(
            memory_pressure=memory_pressure,
            top_memory_groups=top_memory_groups,
            os_daemon_flags=os_daemon_flags,
            dangling_launch_agents=dangling_launch_agents,
        )
        day_stamp = (now_local or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%d")
        group_names = [sanitize_process_name(g.group_name) for g in top_memory_groups[:5]]
        return InsightCandidate(
            kind="personal_suggestion",
            subject_id="system:memory_pressure",
            severity="warn",
            payload=InsightPayload(
                personal_topic="memory_pressure",
                subject_label_ko="메모리 여유",
                item_keys=group_names,
                item_count=len(group_names),
                causal_summary_ko=causal or "메모리 여유가 계속 부족해요. 상태 · 유지보수 탭에서 원인 앱을 확인해 보세요.",
            ),
            fingerprint=f"memory_pressure:critical:{day_stamp}",
        )

    def has_critical_streak(self, *, now: float | None = None) -> bool:
        """Return True when one or more unexpired critical pressure samples are recorded."""
        with self._lock:
            if now is not None:
                cutoff = float(now) - self._window_seconds
                while self._critical_timestamps and self._critical_timestamps[0] < cutoff:
                    self._critical_timestamps.popleft()
            return len(self._critical_timestamps) > 0

    def reset(self) -> None:
        with self._lock:
            self._critical_timestamps.clear()


def _parse_memory_groups(raw_groups: Any) -> list[SystemStatusMemoryGroup]:
    if not isinstance(raw_groups, Sequence) or isinstance(raw_groups, (str, bytes)):
        return []
    parsed: list[SystemStatusMemoryGroup] = []
    for entry in raw_groups:
        if not isinstance(entry, Mapping):
            continue
        raw_name = entry.get("group_name") or entry.get("name") or entry.get("command")
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        bundle_id = entry.get("bundle_id")
        clean_bid = sanitize_process_name(str(bundle_id), max_len=80) if isinstance(bundle_id, str) and bundle_id.strip() else None
        parsed.append(
            SystemStatusMemoryGroup(
                group_name=sanitize_process_name(raw_name),
                bundle_id=clean_bid,
                process_count=max(1, _nonneg_int(entry.get("process_count"), default=1)),
                memory_bytes=_nonneg_int(entry.get("memory_bytes")),
                cpu_percent=round(_finite_nonneg(entry.get("cpu_percent")), 1),
            )
        )
    parsed.sort(key=lambda g: (-g.memory_bytes, g.group_name))
    return parsed[:5]


def _parse_os_daemon_flags(raw_flags: Any) -> list[OSDaemonFlag]:
    if not isinstance(raw_flags, Sequence) or isinstance(raw_flags, (str, bytes)):
        return []
    parsed: list[OSDaemonFlag] = []
    for entry in raw_flags:
        if isinstance(entry, str):
            daemon = sanitize_process_name(entry)
            if daemon not in _OS_DAEMON_LABELS_KO:
                continue
            parsed.append(
                OSDaemonFlag(
                    daemon=daemon,
                    label_ko=_OS_DAEMON_LABELS_KO[daemon],
                )
            )
            continue
        if not isinstance(entry, Mapping):
            continue
        raw_daemon = entry.get("daemon")
        if not isinstance(raw_daemon, str) or not raw_daemon.strip():
            continue
        daemon = sanitize_process_name(raw_daemon)
        label_ko = _OS_DAEMON_LABELS_KO.get(daemon, f"시스템 백그라운드 작업 ({daemon})")
        parsed.append(
            OSDaemonFlag(
                daemon=daemon,
                pid=_nonneg_int(entry.get("pid")),
                cpu_percent=round(_finite_nonneg(entry.get("cpu_percent")), 1),
                memory_bytes=_nonneg_int(entry.get("memory_bytes")),
                label_ko=label_ko,
            )
        )
    parsed.sort(key=lambda f: (-f.cpu_percent, f.daemon, f.pid))
    return parsed


def _parse_dangling_launch_agents(raw_agents: Any) -> list[DanglingLaunchAgent]:
    if not isinstance(raw_agents, Sequence) or isinstance(raw_agents, (str, bytes)):
        return []
    parsed: list[DanglingLaunchAgent] = []
    seen: set[str] = set()
    for entry in raw_agents:
        if not isinstance(entry, Mapping):
            continue
        raw_label = entry.get("label")
        raw_plist = entry.get("plist_path")
        raw_program = entry.get("program_path")
        if not isinstance(raw_label, str) or not raw_label.strip():
            continue
        label = raw_label.strip()
        if "/" in label or ".." in label or _is_preserved_plist_label(label) or label in seen:
            continue
        seen.add(label)
        safe_label = sanitize_process_name(label)
        plist_path = str(raw_plist).strip() if isinstance(raw_plist, str) and raw_plist.strip() else f"~/Library/LaunchAgents/{safe_label}.plist"
        program_path = str(raw_program).strip() if isinstance(raw_program, str) else ""
        try:
            exit_status = int(entry.get("last_exit_status") or 0)
        except (TypeError, ValueError):
            exit_status = 0

        if _SAFE_LABEL_RE.fullmatch(label):
            bootout_cmd = f"launchctl bootout gui/$(id -u)/{shlex.quote(label)}"
        else:
            bootout_cmd = f"launchctl bootout gui/$(id -u) {shlex.quote(plist_path)}"

        handoff = TerminalHandoff(
            action_id=f"bootout-{safe_label}",
            title=f"남아 있는 백그라운드 항목 정리 ({safe_label})",
            reason=f"앱은 지웠지만 백그라운드 실행 목록({safe_label})에 남아 있고 실행 파일이 없어요.",
            command=bootout_cmd,
            reversible_note="실행 목록에서 내린 뒤에도 앱을 다시 설치하면 자동으로 다시 등록돼요.",
            requires_sudo=False,
        )
        parsed.append(
            DanglingLaunchAgent(
                label=label,
                plist_path=plist_path,
                program_path=program_path,
                last_exit_status=exit_status,
                terminal_handoff=handoff,
            )
        )
    parsed.sort(key=lambda a: a.label)
    return parsed


def build_causal_summary_ko(
    *,
    memory_pressure: MemoryPressure = "normal",
    top_memory_groups: Sequence[SystemStatusMemoryGroup] = (),
    os_daemon_flags: Sequence[OSDaemonFlag] = (),
    dangling_launch_agents: Sequence[DanglingLaunchAgent] = (),
) -> str:
    """Synthesize a deterministic 0-MiB Korean 해요체 causal summary (no LLM, scrubbed names)."""
    parts: list[str] = []
    if top_memory_groups:
        top_items = [
            f"{sanitize_process_name(g.group_name)} ({format_bytes_ko(g.memory_bytes, iec=True)})"
            for g in top_memory_groups[:5]
        ]
        if memory_pressure == "critical":
            parts.append(f"메모리를 가장 많이 쓰는 앱 묶음은 {', '.join(top_items)}예요.")
        elif memory_pressure == "warn":
            parts.append(f"메모리 사용 상위 앱 묶음은 {', '.join(top_items)}예요.")
        else:
            parts.append(f"현재 메모리 상위 앱 묶음은 {', '.join(top_items[:3])}예요.")

    if os_daemon_flags:
        lead_daemon = os_daemon_flags[0]
        label = _OS_DAEMON_LABELS_KO.get(
            lead_daemon.daemon,
            f"시스템 작업 ({sanitize_process_name(lead_daemon.daemon)})",
        )
        if lead_daemon.cpu_percent > 0:
            parts.append(f"{label} 작업이 CPU {lead_daemon.cpu_percent:.0f}%를 쓰고 있어요.")
        else:
            parts.append(f"{label} 작업이 높은 부하로 동작 중이에요.")

    if dangling_launch_agents:
        first_label = sanitize_process_name(dangling_launch_agents[0].label)
        count = len(dangling_launch_agents)
        if count == 1:
            parts.append(f"앱은 지웠지만 백그라운드 실행 목록에 남은 항목이 1개 있어요 ({first_label}).")
        else:
            parts.append(
                f"앱은 지웠지만 백그라운드 실행 목록에 남은 항목이 {count}개 있어요 ({first_label} 외 {count - 1}개)."
            )

    return " ".join(parts)


class StatusMonitor:
    """Stateful status collector combining `ProcessWatcher`, `MemoryPressureWatcher`, and health scoring."""

    def __init__(
        self,
        *,
        cpu_threshold: float = 70.0,
        min_samples: int = 2,
        min_window_seconds: float = 0.0,
        pressure_min_samples: int = _DEFAULT_PRESSURE_HYSTERESIS_SAMPLES,
        pressure_window_seconds: float = _DEFAULT_PRESSURE_HYSTERESIS_WINDOW_S,
        pressure_min_sample_interval_s: float = _DEFAULT_PRESSURE_MIN_SAMPLE_INTERVAL_S,
    ) -> None:
        self.watcher = ProcessWatcher(
            cpu_threshold=cpu_threshold,
            min_samples=min_samples,
            min_window_seconds=min_window_seconds,
        )
        self.memory_pressure_watcher = MemoryPressureWatcher(
            min_samples=pressure_min_samples,
            window_seconds=pressure_window_seconds,
            min_sample_interval_s=pressure_min_sample_interval_s,
        )
        self._lock = threading.Lock()
        self._pressure_probe_lock = threading.Lock()
        self._last_memory_pressure_candidate: InsightCandidate | None = None
        self._cached_snapshot: SystemStatusSnapshot | None = None
        self._cached_at_monotonic: float | None = None

    def evaluate(
        self,
        raw: Mapping[str, Any],
        *,
        now: float | None = None,
    ) -> SystemStatusSnapshot:
        """Build a scored `SystemStatusSnapshot` from raw probe telemetry."""
        raw_cpu = _finite_nonneg(raw.get("cpu_percent"), default=-1.0)
        cpu_percent = min(100.0, max(0.0, raw_cpu))
        raw_cores = raw.get("cpu_per_core")
        cpu_per_core = (
            [min(100.0, _finite_nonneg(c)) for c in raw_cores]
            if isinstance(raw_cores, Sequence) and not isinstance(raw_cores, (str, bytes))
            else []
        )

        p_core_count = _nonneg_int(raw.get("p_core_count"))
        e_core_count = _nonneg_int(raw.get("e_core_count"))

        memory_total_bytes = _nonneg_int(raw.get("memory_total_bytes"))
        memory_used_bytes = _nonneg_int(raw.get("memory_used_bytes"))
        memory_wired_bytes = _nonneg_int(raw.get("memory_wired_bytes"))
        memory_compressed_bytes = _nonneg_int(raw.get("memory_compressed_bytes"))
        swap_used_bytes = _nonneg_int(raw.get("swap_used_bytes"))

        raw_pressure = str(raw.get("memory_pressure"))
        memory_pressure: MemoryPressure = (
            raw_pressure if raw_pressure in _VALID_PRESSURES else "normal"  # type: ignore[assignment]
        )

        raw_thermal = str(raw.get("thermal_state"))
        thermal_state: ThermalState = (
            raw_thermal if raw_thermal in _VALID_THERMALS else "nominal"  # type: ignore[assignment]
        )

        disk_total_bytes = _nonneg_int(raw.get("disk_total_bytes"))
        disk_free_bytes = _nonneg_int(raw.get("disk_free_bytes"))
        disk_purgeable_bytes = _nonneg_int(raw.get("disk_purgeable_bytes"))
        local_snapshot_count = _nonneg_int(raw.get("local_snapshot_count"))
        raw_oldest_age = raw.get("oldest_snapshot_age_hours")
        oldest_snapshot_age_hours = (
            _nonneg_int(raw_oldest_age) if raw_oldest_age is not None else None
        )

        raw_bat = raw.get("battery_percent")
        battery_percent: float | None = None
        if raw_bat is not None:
            bat_val = _finite_nonneg(raw_bat, default=-1.0)
            if 0.0 <= bat_val <= 100.0:
                battery_percent = bat_val

        raw_charging = raw.get("battery_charging")
        battery_charging = bool(raw_charging) if raw_charging is not None else None

        raw_power = str(raw.get("power_source") or "unknown")
        power_source: PowerSource = (
            raw_power if raw_power in _VALID_POWER_SOURCES else "unknown"  # type: ignore[assignment]
        )

        trash_approx_bytes = _nonneg_int(raw.get("trash_approx_bytes"))
        trash_approx_complete = bool(raw.get("trash_approx_complete", False))
        zombie_count = _nonneg_int(raw.get("zombie_count"))
        raw_zparents = raw.get("zombie_parents")
        zombie_parents = (
            [sanitize_process_name(str(p)) for p in raw_zparents if str(p).strip()]
            if isinstance(raw_zparents, Sequence) and not isinstance(raw_zparents, (str, bytes))
            else []
        )
        zombie_parents_complete = bool(raw.get("zombie_parents_complete", True))

        top_cpu = _parse_process_list(raw.get("top_cpu_processes"))
        top_memory = _parse_process_list(raw.get("top_memory_processes"))
        top_memory_groups = _parse_memory_groups(raw.get("top_memory_groups"))
        os_daemon_flags = _parse_os_daemon_flags(raw.get("os_daemon_flags"))
        dangling_launch_agents = _parse_dangling_launch_agents(raw.get("dangling_launch_agents"))
        launch_agents_complete = bool(raw.get("launch_agents_complete", True))

        # Native probes omit source. Never promote substituted defaults to a measurement.
        measured_at = _parse_captured_at(raw.get("captured_at"))
        complete = (
            raw.get("source", "swift") == "swift"
            and measured_at is not None
            and raw_cpu >= 0
            and raw_pressure in _VALID_PRESSURES
            and raw_thermal in _VALID_THERMALS
            and raw.get("memory_measured", True) is True
            and memory_total_bytes > 0
            and 0 <= _finite_nonneg(raw.get("memory_used_bytes"), default=-1.0) <= memory_total_bytes
        )
        source: Literal["swift", "fallback"] = "swift" if complete else "fallback"
        captured_at = measured_at or datetime.now(UTC)

        with self._lock:
            combined_procs = [*top_cpu, *top_memory]
            process_alerts = self.watcher.update(combined_procs, now=now)
            self._last_memory_pressure_candidate = self.memory_pressure_watcher.update(
                memory_pressure if complete else None,
                top_memory_groups=top_memory_groups,
                os_daemon_flags=os_daemon_flags,
                dangling_launch_agents=dangling_launch_agents,
                now=now,
                now_local=captured_at,
            )

        health_score = compute_health_score(
            cpu_percent=cpu_percent,
            memory_pressure=memory_pressure,
            memory_total_bytes=memory_total_bytes,
            memory_used_bytes=memory_used_bytes,
            swap_used_bytes=swap_used_bytes,
            thermal_state=thermal_state,
            disk_total_bytes=disk_total_bytes,
            disk_free_bytes=disk_free_bytes,
            zombie_count=zombie_count,
            process_alerts=process_alerts,
            battery_percent=battery_percent,
            power_source=power_source,
        )
        bottleneck_level, bottleneck_summary_ko = classify_bottleneck(
            health_score=health_score,
            cpu_percent=cpu_percent,
            memory_pressure=memory_pressure,
            swap_used_bytes=swap_used_bytes,
            thermal_state=thermal_state,
            disk_total_bytes=disk_total_bytes,
            disk_free_bytes=disk_free_bytes,
            zombie_count=zombie_count,
            top_cpu_processes=top_cpu,
            top_memory_processes=top_memory,
            process_alerts=process_alerts,
            top_memory_groups=top_memory_groups,
            os_daemon_flags=os_daemon_flags,
        )
        causal_summary_ko = build_causal_summary_ko(
            memory_pressure=memory_pressure,
            top_memory_groups=top_memory_groups,
            os_daemon_flags=os_daemon_flags,
            dangling_launch_agents=dangling_launch_agents,
        )

        return SystemStatusSnapshot(
            cpu_percent=cpu_percent,
            cpu_per_core=cpu_per_core,
            p_core_count=p_core_count,
            e_core_count=e_core_count,
            memory_total_bytes=memory_total_bytes,
            memory_used_bytes=memory_used_bytes,
            memory_wired_bytes=memory_wired_bytes,
            memory_compressed_bytes=memory_compressed_bytes,
            swap_used_bytes=swap_used_bytes,
            memory_pressure=memory_pressure,
            thermal_state=thermal_state,
            disk_total_bytes=disk_total_bytes,
            disk_free_bytes=disk_free_bytes,
            disk_purgeable_bytes=disk_purgeable_bytes,
            local_snapshot_count=local_snapshot_count,
            oldest_snapshot_age_hours=oldest_snapshot_age_hours,
            battery_percent=battery_percent,
            battery_charging=battery_charging,
            power_source=power_source,
            trash_approx_bytes=trash_approx_bytes,
            trash_approx_complete=trash_approx_complete,
            zombie_count=zombie_count,
            zombie_parents=zombie_parents,
            zombie_parents_complete=zombie_parents_complete,
            top_cpu_processes=top_cpu,
            top_memory_processes=top_memory,
            top_memory_groups=top_memory_groups,
            os_daemon_flags=os_daemon_flags,
            dangling_launch_agents=dangling_launch_agents,
            launch_agents_complete=launch_agents_complete,
            process_alerts=process_alerts,
            health_score=health_score,
            bottleneck_level=bottleneck_level,
            bottleneck_summary_ko=bottleneck_summary_ko,
            causal_summary_ko=causal_summary_ko,
            source=source,
            captured_at=captured_at,
        )

    def get_cached_snapshot(
        self,
        *,
        max_age_s: float = _DEFAULT_STATUS_CACHE_TTL_S,
        now: float | None = None,
    ) -> SystemStatusSnapshot | None:
        """Return a fresh cached `SystemStatusSnapshot` within `max_age_s` if available."""
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if self._cached_snapshot is None or self._cached_at_monotonic is None:
                return None
            if (ts - self._cached_at_monotonic) <= max_age_s:
                return self._cached_snapshot
            return None

    def collect(self, state: DahriAppState, *, now: float | None = None) -> SystemStatusSnapshot:
        """Probe platform telemetry via `state.platform` and evaluate a snapshot."""
        raw = state.platform.probe_system_status()
        snap = self.evaluate(raw, now=now)
        self._maybe_emit_pressure_insight(state)
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self._cached_snapshot = snap
            self._cached_at_monotonic = ts
        return snap

    def _maybe_emit_pressure_insight(self, state: DahriAppState) -> None:
        with self._lock:
            candidate = self._last_memory_pressure_candidate
            self._last_memory_pressure_candidate = None
        if candidate is None:
            return
        steward = getattr(state, "steward_service", None)
        if steward is None or not getattr(steward.config.steward, "enabled", True):
            return
        evaluator = getattr(steward, "evaluator", None)
        if evaluator is None:
            return
        now_local = steward.clock.now()
        with contextlib.suppress(Exception):
            created = list(
                evaluator.admit_candidates(
                    steward.store,
                    [candidate],
                    steward.steward_config,
                    now_local,
                )
            )
            if created and hasattr(steward, "_publish_created"):
                steward._publish_created(created)

    def reset(self) -> None:
        self.watcher.reset()
        self.memory_pressure_watcher.reset()
        with self._lock:
            self._last_memory_pressure_candidate = None
            self._cached_snapshot = None
            self._cached_at_monotonic = None


_STATE_MONITORS_LOCK = threading.Lock()


def _monitor_for_state(state: Any) -> StatusMonitor:
    with _STATE_MONITORS_LOCK:
        monitor = getattr(state, "_dahri_status_monitor", None)
        if isinstance(monitor, StatusMonitor):
            return monitor
        monitor = StatusMonitor()
        with contextlib.suppress(AttributeError, TypeError):
            state._dahri_status_monitor = monitor
        return monitor


def collect_system_status(
    state: DahriAppState,
    *,
    monitor: StatusMonitor | None = None,
    cached: bool = False,
    cache_ttl_s: float = _DEFAULT_STATUS_CACHE_TTL_S,
) -> SystemStatusSnapshot:
    """Collect and score a live (or 30s TTL cached) `SystemStatusSnapshot` from `state.platform`."""
    active_monitor = monitor if monitor is not None else _monitor_for_state(state)
    if cached:
        cached_snap = active_monitor.get_cached_snapshot(max_age_s=cache_ttl_s)
        if cached_snap is not None:
            return cached_snap
    return active_monitor.collect(state)


def probe_background_memory_pressure(state: DahriAppState) -> SystemStatusSnapshot | None:
    """Background 60s/240s memory pressure tick without acquiring `maintenance_locks['status']`."""
    active_monitor = _monitor_for_state(state)
    if not active_monitor._pressure_probe_lock.acquire(blocking=False):
        return None
    try:
        host = state.platform.probe_host_governor()
        has_streak = active_monitor.memory_pressure_watcher.has_critical_streak()
        if host.memory_pressure == "critical" or has_streak:
            return collect_system_status(state, monitor=active_monitor)
        with active_monitor._lock:
            active_monitor.memory_pressure_watcher.update(host.memory_pressure)
            active_monitor._last_memory_pressure_candidate = None
        return None
    finally:
        active_monitor._pressure_probe_lock.release()
