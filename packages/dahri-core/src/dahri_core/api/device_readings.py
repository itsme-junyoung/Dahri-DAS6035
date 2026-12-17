"""Read-only evidence for a device conversation. No file discovery or model access."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from dahri_core.care import projects
from dahri_core.care.types import CareItem
from dahri_core.errors import DahriError
from dahri_core.maintenance.status_service import (
    build_causal_summary_ko,
    collect_system_status,
    sanitize_process_name,
)
from dahri_core.steward.contracts import parse_utc_iso
from dahri_core.steward.copy_ko import format_bytes_ko, josa, memory_status_ko

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState
    from dahri_core.care.service import MacCare

Metric = Literal["memory", "storage", "status"]
Step = Literal["retry", "apps", "folder", "check", "detail", "maintenance", "cleanup", "none"]
RECENT = timedelta(hours=24)
READ_ERRORS = (DahriError, OSError, ValueError, sqlite3.Error, TimeoutError)


class DeviceReading(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    metric: Metric
    measured_at: datetime
    next_step: Step = "none"
    scan_at: datetime | None = None
    proposal_id: str | None = None
    space_intent: bool = False
    pressure: Literal["normal", "warn", "critical"] | None = None
    ram_used_bytes: int | None = None
    ram_total_bytes: int | None = None
    literal_free_bytes: int | None = None
    health_score: int | None = None
    bottleneck_level: Literal["calm", "watch", "urgent"] | None = None
    bottleneck_summary_ko: str | None = None
    causal_summary_ko: str | None = None
    top_memory_groups: list[str] = Field(default_factory=list)
    os_daemon_flags: list[str] = Field(default_factory=list)
    dangling_launch_agents: list[str] = Field(default_factory=list)
    process_alerts: list[str] = Field(default_factory=list)
    recommended_tab: Literal["overview", "cleanup", "apps", "maintenance"] | None = None
    # Server-owned evidence. Neither a client nor a language model supplies the facts.
    thread: str = Field(exclude=True)
    summary: str = Field(exclude=True)
    reason: str = Field(exclude=True)
    roots: tuple[str, ...] = Field(default=(), exclude=True)

    def render(self, explanation: str = "") -> str:
        stamp = self.measured_at.astimezone().strftime("%m월 %d일 %H:%M:%S")
        if self.metric == "status":
            source = "macOS 시스템 상태"
        elif self.metric == "memory":
            source = "macOS 메모리"
        else:
            source = "macOS 시동 디스크"
        return f"{self.summary}\n{explanation or self.reason}\n{source} · {stamp} 확인"


def read_memory(state: DahriAppState, thread: str) -> DeviceReading:
    try:
        host = state.platform.probe_host_governor()
    except READ_ERRORS:
        host = None
    when = state.steward_service.clock.now()
    if (not host or not host.memory_measured or not host.ram_total_bytes
            or not 0 <= host.ram_used_bytes <= host.ram_total_bytes):
        return DeviceReading(
            metric="memory", measured_at=when, thread=thread, next_step="retry",
            summary="메모리 사용량을 확인하지 못했어요.",
            reason="현재 상태를 판단할 수 없어요. 잠시 후 다시 측정해 주세요.",
        )
    pressure = host.memory_pressure
    summary = memory_status_ko(host.ram_used_bytes, host.ram_total_bytes, pressure)

    top_group_labels: list[str] = []
    daemon_labels: list[str] = []
    agent_labels: list[str] = []
    causal = ""
    try:
        snap = collect_system_status(state)
        top_group_labels = [
            f"{sanitize_process_name(g.group_name)} ({format_bytes_ko(g.memory_bytes, iec=True)})"
            for g in snap.top_memory_groups[:5]
        ]
        daemon_labels = [sanitize_process_name(f.daemon) for f in snap.os_daemon_flags]
        agent_labels = [sanitize_process_name(a.label) for a in snap.dangling_launch_agents]
        causal = snap.causal_summary_ko or build_causal_summary_ko(
            memory_pressure=pressure,
            top_memory_groups=snap.top_memory_groups,
            os_daemon_flags=snap.os_daemon_flags,
            dangling_launch_agents=snap.dangling_launch_agents,
        )
    except READ_ERRORS:
        pass

    if pressure == "normal":
        reason = "Mac이 느려질 때 다시 확인해 보세요."
        if causal:
            reason = f"{reason} {causal}"
    else:
        if causal:
            reason = f"원인을 살펴볼 때 참고해 주세요. {causal}"
        else:
            reason = "어떤 앱이 원인인지는 이 값만으로 알 수 없어요."
    return DeviceReading(
        metric="memory",
        measured_at=when,
        thread=thread,
        pressure=pressure,
        ram_total_bytes=host.ram_total_bytes,
        ram_used_bytes=host.ram_used_bytes,
        next_step="none" if pressure == "normal" else "apps",
        causal_summary_ko=causal or None,
        top_memory_groups=top_group_labels,
        os_daemon_flags=daemon_labels,
        dangling_launch_agents=agent_labels,
        summary=summary,
        reason=reason,
    )


def _recent(when: datetime, now: datetime) -> bool:
    return when.tzinfo is not None and timedelta() <= now.astimezone(UTC) - when.astimezone(UTC) <= RECENT


def _scan_context(state: DahriAppState, care: MacCare, reading: DeviceReading) -> str:
    if not reading.roots:
        reading.next_step = "folder"
        return "연결한 점검 폴더가 없어요. 폴더를 고르기 전에는 파일을 살펴보지 않아요."
    reading.next_step = "check"
    pair = state.mole_adapter.get_latest_snapshot()
    if not pair:
        return "연결한 폴더를 점검한 기록이 없어요."
    report, _ = pair
    if set(report.configured_roots or report.diagnostic_roots) != set(reading.roots):
        return "현재 연결한 폴더와 일치하는 점검 기록이 없어요."
    reading.scan_at = report.measured_at
    prefix = f"마지막 폴더 점검 · {report.measured_at.astimezone():%m월 %d일 %H:%M:%S} · "
    if report.scan_status == "unavailable":
        return prefix + "폴더를 확인하지 못했어요. 접근 권한을 확인해 주세요."
    if report.scan_status == "partial" or set(report.diagnostic_roots) != set(reading.roots):
        return prefix + "일부 폴더 또는 항목을 확인하지 못했어요. 접근 권한을 확인해 주세요."
    if not _recent(report.measured_at, reading.measured_at):
        return prefix + "최근 하루 안의 기록이 없어요."
    # Mac care and X-Ray have independent clocks. Only attach an existing, current
    # proposal from the active board, never synthesize one from the disk reading.
    for item in care.board().items:
        if not (
            item.kind == "project"
            and item.status == "pending"
            and item.count > 0
            and not item.automatic
            and _recent(parse_utc_iso(item.updated_at), reading.measured_at)
        ):
            continue
        if isinstance(item, CareItem):
            if not projects.eligible_for_roots(state, item, reading.roots):
                continue
            project_name = item.display_project_name
            if project_name and item.total_bytes is not None:
                size_text = format_bytes_ko(item.total_bytes, iec=True)
                detail_line = f"{project_name}의 빌드 캐시 {item.count}개가 {size_text}를 차지해요."
            else:
                detail_line = f"빌드 캐시 {item.count}개를 별도로 검토할 수 있어요."
        else:
            detail_line = f"별도로 검토할 수 있는 빌드 캐시 {item.count}개가 있어요."
        reading.proposal_id = item.id
        reading.next_step = "detail"
        if reading.space_intent:
            return (
                prefix
                + f"{detail_line} 복원 대기함으로 옮기므로 바로 여유 공간이 늘지는 않아요."
            )
        return prefix + detail_line
    reading.next_step = "none"
    if any(not candidate.excluded for candidate in report.candidates):
        return prefix + "후보는 있지만 지금 검토할 수 있는 빌드 캐시 제안은 없어요."
    return prefix + "이번에 확인한 폴더에는 지금 정리할 항목이 없어요."


def read_storage(
    state: DahriAppState, care: MacCare, thread: str, *, space_intent: bool = False
) -> DeviceReading:
    try:
        free = state.platform.probe_storage_metrics().literal_free_bytes
    except READ_ERRORS:
        free = None
    reading = DeviceReading(
        metric="storage",
        thread=thread,
        measured_at=state.steward_service.clock.now(),
        literal_free_bytes=free,
        space_intent=space_intent,
        roots=tuple(map(str, state.config.w3_diagnostic_roots)),
        summary="디스크의 여유 공간을 확인하지 못했어요.",
        reason="남은 용량을 판단할 수 없어요. 잠시 후 다시 측정해 주세요.",
    )
    if free is None:
        reading.next_step = "retry"
        return reading
    amount = "0.1GB 미만" if 0 < free < 100_000_000 else f"{free / 1_000_000_000:,.1f}GB"
    reading.summary = (
        f"디스크 여유 공간은 {josa(amount, '이에요/예요')}."
        if space_intent
        else f"디스크 여유 공간은 {josa(amount, '이에요/예요')}. 이 값만으로 느려진 원인은 알 수 없어요."
    )
    try:
        reading.reason = _scan_context(state, care, reading)
    except READ_ERRORS:
        reading.next_step = "check"
        reading.reason = "폴더 점검 기록을 읽을 수 없어요. 다시 점검해 주세요."
    return reading


_DISK_LOW_BYTES = 15 * 1024**3
_TRASH_CLEANUP_THRESHOLD_BYTES = 5 * 1024**3


def read_status(state: DahriAppState, thread: str) -> DeviceReading:
    """Read whole-Mac health telemetry and bottleneck diagnosis as a server-owned reading."""
    when = state.steward_service.clock.now()
    try:
        snap = collect_system_status(state)
    except READ_ERRORS:
        snap = None
    # The fallback probe fills unmeasured CPU and process fields with zeros.
    if snap is None or snap.source == "fallback":
        return DeviceReading(
            metric="status",
            measured_at=when,
            thread=thread,
            next_step="retry",
            summary="Mac 전체 상태를 확인하지 못했어요.",
            reason="현재 상태를 판단할 수 없어요. 잠시 후 다시 측정해 주세요.",
        )

    disk_tight = snap.disk_total_bytes > 0 and (
        snap.disk_free_bytes < _DISK_LOW_BYTES
        or (snap.disk_free_bytes / snap.disk_total_bytes) < 0.12
    )
    compute_bottleneck = (
        snap.memory_pressure != "normal"
        or snap.thermal_state in ("serious", "critical")
        or bool(snap.process_alerts)
        or bool(snap.os_daemon_flags)
        or bool(snap.dangling_launch_agents)
        or snap.cpu_percent >= 75.0
    )
    recommended_tab: Literal["cleanup", "maintenance"] = (
        "cleanup"
        if (disk_tight or snap.trash_approx_bytes >= _TRASH_CLEANUP_THRESHOLD_BYTES)
        and not compute_bottleneck
        else "maintenance"
    )
    next_step: Step = (
        "none"
        if snap.bottleneck_level == "calm" and not snap.dangling_launch_agents
        else recommended_tab
    )
    alerts = [alert.reason_ko for alert in snap.process_alerts]
    top_group_labels = [
        f"{sanitize_process_name(g.group_name)} ({format_bytes_ko(g.memory_bytes, iec=True)})"
        for g in snap.top_memory_groups[:5]
    ]
    daemon_labels = [sanitize_process_name(f.daemon) for f in snap.os_daemon_flags]
    agent_labels = [sanitize_process_name(a.label) for a in snap.dangling_launch_agents]
    causal = snap.causal_summary_ko or build_causal_summary_ko(
        memory_pressure=snap.memory_pressure,
        top_memory_groups=snap.top_memory_groups,
        os_daemon_flags=snap.os_daemon_flags,
        dangling_launch_agents=snap.dangling_launch_agents,
    )

    memory = memory_status_ko(snap.memory_used_bytes, snap.memory_total_bytes, snap.memory_pressure)
    disk_free_gb = snap.disk_free_bytes / 1_000_000_000
    summary = f"Mac 상태 점수는 {snap.health_score}점이에요."
    if snap.bottleneck_level != "calm":
        summary += f" {snap.bottleneck_summary_ko}"
    reason = (
        f"CPU {snap.cpu_percent:.0f}% · {memory} · 디스크 여유 {disk_free_gb:,.1f}GB 기준이에요."
    )
    if causal:
        reason += f" {causal}"
    if snap.zombie_count > 0:
        reason += f" 종료되지 않은 잔여 프로세스 {snap.zombie_count}개가 확인됐어요."

    return DeviceReading(
        metric="status",
        measured_at=when,
        thread=thread,
        next_step=next_step,
        pressure=snap.memory_pressure,
        ram_used_bytes=snap.memory_used_bytes,
        ram_total_bytes=snap.memory_total_bytes,
        literal_free_bytes=snap.disk_free_bytes,
        health_score=snap.health_score,
        bottleneck_level=snap.bottleneck_level,
        bottleneck_summary_ko=snap.bottleneck_summary_ko,
        causal_summary_ko=causal or None,
        top_memory_groups=top_group_labels,
        os_daemon_flags=daemon_labels,
        dangling_launch_agents=agent_labels,
        process_alerts=alerts,
        recommended_tab=recommended_tab,
        summary=summary,
        reason=reason,
    )


def explanations(reading: DeviceReading) -> tuple[str, str]:
    # Only the wording varies. No model prose can introduce a new fact or action.
    if reading.metric == "status":
        return (
            "CPU, 메모리 여유, 열 상태, 저장 공간 여유를 함께 보고 전체 점수를 계산해요.",
            "특정 앱이 CPU를 오래 쓰거나 메모리 여유가 줄면 Mac이 느려질 수 있어요.",
        )
    if reading.metric == "memory":
        return (
            "Mac은 남는 메모리도 캐시로 써요. 사용량이 많아도 메모리에 여유가 있을 수 있어요.",
            "메모리 여유는 앱에 필요한 메모리를 더 내줄 수 있는 정도예요.",
        )
    return (
        "남은 디스크 용량만으로는 어느 폴더가 커졌는지 알 수 없어요.",
        "파일이 머무는 곳이 저장 공간(디스크)이고, 앱이 켜져 있을 때 작업하는 책상이 메모리(RAM)예요.",
    )
