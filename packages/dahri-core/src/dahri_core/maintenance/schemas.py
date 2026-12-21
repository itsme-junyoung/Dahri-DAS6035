"""Frozen Pydantic v2 domain and API contracts for Dahri clean-room maintenance."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from dahri_core.schemas import DisconnectedIdeWorkspace
from dahri_core.schemas import TerminalHandoff as TerminalHandoff

MaintenanceDomain = Literal["clean", "purge", "installer", "uninstall", "optimize", "slim"]
MaintenanceScope = Literal[
    "default",
    "cache",
    "purge",
    "installer",
    "uninstall",
    "optimize_plist",
    "app_bundle",
    "ai_weight",
]
RegretTier = Literal[0, 1, 2, 3]

REGRET_TIER_RECOVERABILITY_KO: dict[RegretTier, str] = {
    0: "대기함을 비우기 전까지 정리 내역에서 복원할 수 있습니다.",
    1: "다음 실행이 잠시 느려질 수 있습니다.",
    2: "다음 설치나 빌드에 시간이 걸릴 수 있습니다.",
    3: "필요한 항목인지 먼저 확인하세요.",
}

REGRET_TIER_LABEL_KO: dict[RegretTier, str] = {
    0: "영향 적음",
    1: "짧은 지연",
    2: "시간 소요",
    3: "주의 필요",
}

ScanStatus = Literal["complete", "partial", "unavailable"]
OptimizeOutcome = Literal[
    "applied", "unchanged", "skipped", "unavailable", "attention", "failed"
]
DisposalMode = Literal[
    "quarantine", "trash", "swap", "repair", "eject", "audit_only", "handoff"
]
UninstallBucketKind = Literal[
    "own", "with_data", "keep_data", "review_only_system_files"
]


class StatIdentity(BaseModel):
    """Filesystem inode identity captured at plan time and re-verified pre-sink."""

    model_config = ConfigDict(frozen=True)

    dev: int
    ino: int
    mtime_ns: int
    size_bytes: int
    link_count: int = 1
    volume_uuid: str | None = None


class ExplanationTuple(BaseModel):
    """Structured explanation of why a candidate is safe or preserved."""

    model_config = ConfigDict(frozen=True)

    source_rule: str
    size_bytes: int = 0
    regret_tier: RegretTier = 0
    recoverability: str
    why_safe: str
    why_kept_if_filtered: str | None = None


class ApprovalTokenGrant(BaseModel):
    """Single-use constant-time approval token bound to plan_id and target digest."""

    model_config = ConfigDict(frozen=True)

    plan_id: str
    domain: MaintenanceDomain
    token: str
    targets_digest: str
    expires_at: datetime
    item_count: int
    total_bytes: int


class MaintenanceCandidateItem(BaseModel):
    """Unified item card produced by clean, purge, installer, and uninstall planners."""

    model_config = ConfigDict(frozen=True)

    item_id: str
    domain: MaintenanceDomain
    label: str
    path: str
    category: str
    size_bytes: int
    net_size_bytes: int
    covered_by: str | None = None
    regret_tier: RegretTier = 0
    selected_by_default: bool = True
    disposal_mode: DisposalMode = "quarantine"
    undoable: bool = True
    explanation: ExplanationTuple
    expected_stat: StatIdentity | None = None
    protected_reason: str | None = None
    churn_demoted: bool = False
    churn_score: float = Field(default=0.0, ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SystemStatusProcessInfo(BaseModel):
    """Single top-CPU, top-memory, or zombie process entry."""

    model_config = ConfigDict(frozen=True)

    pid: int
    ppid: int
    command: str
    cpu_percent: float
    memory_bytes: int
    is_zombie: bool = False


class SystemStatusAlert(BaseModel):
    """Sustained high-CPU alert tracked by ProcessWatcher across samples."""

    model_config = ConfigDict(frozen=True)

    pid: int
    ppid: int
    command: str
    cpu_percent: float
    consecutive_samples: int
    reason_ko: str


class SystemStatusMemoryGroup(BaseModel):
    """Top memory consumer grouped by app bundle / parent family (merging Electron Helpers)."""

    model_config = ConfigDict(frozen=True)

    group_name: str
    bundle_id: str | None = None
    process_count: int = 1
    memory_bytes: int
    cpu_percent: float = 0.0


class OSDaemonFlag(BaseModel):
    """High-CPU macOS indexing/sync daemon flag (`mds_stores`, `mediaanalysisd`, `bird`)."""

    model_config = ConfigDict(frozen=True)

    daemon: str
    pid: int = 0
    cpu_percent: float = 0.0
    memory_bytes: int = 0
    label_ko: str = ""


class DanglingLaunchAgent(BaseModel):
    """Stopped LaunchAgent (`PID == '-'`, non-zero exit) whose binary is missing on disk."""

    model_config = ConfigDict(frozen=True)

    label: str
    plist_path: str
    program_path: str
    last_exit_status: int = 0
    terminal_handoff: TerminalHandoff | None = None


class SystemStatusSnapshot(BaseModel):
    """Comprehensive native host status & Korean bottleneck summary."""

    model_config = ConfigDict(frozen=True)

    cpu_percent: float
    cpu_per_core: list[float] = Field(default_factory=list)
    p_core_count: int = 0
    e_core_count: int = 0
    memory_total_bytes: int
    memory_used_bytes: int
    memory_wired_bytes: int = 0
    memory_compressed_bytes: int = 0
    swap_used_bytes: int = 0
    memory_pressure: Literal["normal", "warn", "critical"] = "normal"
    thermal_state: Literal["nominal", "fair", "serious", "critical"] = "nominal"
    disk_total_bytes: int = 0
    disk_free_bytes: int = 0
    disk_purgeable_bytes: int = 0
    local_snapshot_count: int = 0
    oldest_snapshot_age_hours: int | None = None
    battery_percent: float | None = None
    battery_charging: bool | None = None
    power_source: Literal["ac", "battery", "unknown"] = "unknown"
    trash_approx_bytes: int = 0
    trash_approx_complete: bool = False
    zombie_count: int = 0
    zombie_parents: list[str] = Field(default_factory=list)
    zombie_parents_complete: bool = True
    top_cpu_processes: list[SystemStatusProcessInfo] = Field(default_factory=list)
    top_memory_processes: list[SystemStatusProcessInfo] = Field(default_factory=list)
    top_memory_groups: list[SystemStatusMemoryGroup] = Field(default_factory=list)
    os_daemon_flags: list[OSDaemonFlag] = Field(default_factory=list)
    dangling_launch_agents: list[DanglingLaunchAgent] = Field(default_factory=list)
    launch_agents_complete: bool = True
    process_alerts: list[SystemStatusAlert] = Field(default_factory=list)
    health_score: int = 100
    bottleneck_level: Literal["calm", "watch", "urgent"] = "calm"
    bottleneck_summary_ko: str = "지금 Mac 상태가 전반적으로 쾌적해요."
    causal_summary_ko: str = ""
    source: Literal["swift", "fallback"] = "swift"
    captured_at: datetime


def _default_clean_tiers() -> list[RegretTier]:
    return [0, 1, 2]


class CleanPlanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    include_regret_tiers: list[RegretTier] = Field(default_factory=_default_clean_tiers)
    include_docker: bool = False


class CleanPlanResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    scan_status: ScanStatus
    items: list[MaintenanceCandidateItem] = Field(default_factory=list)
    protected_items: list[MaintenanceCandidateItem] = Field(default_factory=list)
    gross_reclaimable_bytes: int = 0
    net_reclaimable_bytes: int = 0
    approval_grant: ApprovalTokenGrant
    generated_at: datetime


class PurgePlanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    roots: list[str] | None = None


class PurgePlanResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    scan_status: ScanStatus
    items: list[MaintenanceCandidateItem] = Field(default_factory=list)
    protected_items: list[MaintenanceCandidateItem] = Field(default_factory=list)
    gross_reclaimable_bytes: int = 0
    net_reclaimable_bytes: int = 0
    approval_grant: ApprovalTokenGrant
    generated_at: datetime


class InstallerPlanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    roots: list[str] | None = None
    include_zip_archives: bool = True


class InstallerPlanResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    scan_status: ScanStatus
    items: list[MaintenanceCandidateItem] = Field(default_factory=list)
    protected_items: list[MaintenanceCandidateItem] = Field(default_factory=list)
    total_bytes: int = 0
    approval_grant: ApprovalTokenGrant
    generated_at: datetime


class InstalledAppSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    app_id: str
    name: str
    bundle_id: str | None = None
    bundle_path: str
    version: str | None = None
    source: Literal["application", "homebrew_cask", "mas"] = "application"
    cask_token: str | None = None
    size_bytes: int = 0
    architectures: list[str] = Field(default_factory=list)
    is_apple_system: bool = False
    is_critical_protected: bool = False
    is_data_protected: bool = False
    official_uninstaller_hint: str | None = None
    last_used_at: datetime | None = None


class UninstallInventoryResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    scan_status: ScanStatus
    apps: list[InstalledAppSummary] = Field(default_factory=list)
    scanned_at: datetime


class HistoricalOrphanItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    item_id: str
    label: str
    path: str
    category: str
    size_bytes: int
    last_modified_at: datetime
    inactive_days: int
    bundle_id: str | None = None
    team_id: str | None = None
    expected_stat: StatIdentity | None = None


class HistoricalOrphanGroup(BaseModel):
    model_config = ConfigDict(frozen=True)

    orphan_id: str
    app_name: str
    bundle_id: str | None = None
    inferred_bundle_path: str
    team_id: str | None = None
    total_bytes: int = 0
    last_modified_at: datetime
    inactive_days: int
    items: list[HistoricalOrphanItem] = Field(default_factory=list)


class HistoricalOrphanProtectedItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    label: str
    path: str
    category: str
    size_bytes: int = 0
    bundle_id: str | None = None
    team_id: str | None = None
    reason_code: str
    reason_ko: str


class HistoricalOrphanScanResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    scan_status: ScanStatus
    inactivity_days_threshold: int = 30
    orphans: list[HistoricalOrphanGroup] = Field(default_factory=list)
    protected_items: list[HistoricalOrphanProtectedItem] = Field(default_factory=list)
    total_reclaimable_bytes: int = 0
    sandbox_profile: str = "orphan-meta-worker.sbpl"
    scanned_at: datetime


class UninstallPlanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    bundle_path: str
    bundle_id: str | None = None
    app_name: str | None = None
    insight_id: str | None = None
    remnant_only: bool = False


class UninstallRemnantBucket(BaseModel):
    model_config = ConfigDict(frozen=True)

    bucket: UninstallBucketKind
    label_ko: str
    items: list[MaintenanceCandidateItem] = Field(default_factory=list)
    total_bytes: int = 0
    selectable: bool = True


class UninstallPlanResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    app: InstalledAppSummary
    scan_status: ScanStatus
    sibling_present: bool = False
    sibling_apps: list[str] = Field(default_factory=list)
    official_uninstaller_guidance: str | None = None
    buckets: list[UninstallRemnantBucket] = Field(default_factory=list)
    brew_nozap_command: str | None = None
    approval_grant: ApprovalTokenGrant
    generated_at: datetime


class UninstallExecuteRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    approval_token: str
    selected_item_ids: list[str] = Field(default_factory=list)
    include_keep_data: bool = False
    use_brew_nozap: bool = False


class IdeWorkspacePlanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    storage_paths: list[str] | None = None


class IdeWorkspacePlanResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    approval_grant: ApprovalTokenGrant
    scan_status: ScanStatus
    items: list[MaintenanceCandidateItem] = Field(default_factory=list)
    workspaces: list[DisconnectedIdeWorkspace] = Field(default_factory=list)
    ide_notice: str | None = None
    total_bytes: int = 0
    generated_at: datetime


class OptimizePlanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    action_ids: list[str] | None = None


class OptimizeActionPreview(BaseModel):
    model_config = ConfigDict(frozen=True)

    action_id: str
    title_ko: str
    category_ko: str
    description_ko: str
    requires_sudo: bool = False
    outcome: OptimizeOutcome = "attention"
    finding_count: int = 0
    finding_summary_ko: str = ""
    target_paths: list[str] = Field(default_factory=list)
    selectable: bool = True
    selected_by_default: bool = True
    terminal_handoff: TerminalHandoff | None = None


class OptimizePlanResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    executable_actions: list[OptimizeActionPreview] = Field(default_factory=list)
    handoff_actions: list[OptimizeActionPreview] = Field(default_factory=list)
    approval_grant: ApprovalTokenGrant
    generated_at: datetime


class OptimizeActionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    action_id: str
    title_ko: str
    outcome: OptimizeOutcome
    bytes_reclaimed: int = 0
    affected_paths: list[str] = Field(default_factory=list)
    detail_ko: str = ""
    error_code: str | None = None


class OptimizeExecuteResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    domain: MaintenanceDomain = "optimize"
    results: list[OptimizeActionResult] = Field(default_factory=list)
    audit_ids: list[str] = Field(default_factory=list)
    executed_at: datetime


class SlimAppSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    app_id: str
    name: str
    bundle_id: str | None = None
    bundle_path: str
    team_identifier: str | None = None
    total_bytes: int = 0
    estimated_savings_bytes: int = 0
    mach_o_targets: int = 0
    sealed_excluded_targets: int = 0
    arm64e_excluded_targets: int = 0
    eligible: bool = False
    ineligible_reason_ko: str | None = None


class SlimInventoryResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    host_arch: str
    is_apple_silicon: bool
    scan_status: ScanStatus
    apps: list[SlimAppSummary] = Field(default_factory=list)
    scanned_at: datetime


class SlimPlanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    bundle_path: str


class SlimPlanResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    app: SlimAppSummary
    slim_targets: list[str] = Field(default_factory=list)
    excluded_sealed_targets: list[str] = Field(default_factory=list)
    baseline_codesign_valid: bool = False
    baseline_spctl_status: Literal["accepted", "rejected", "ad_hoc", "unknown"] = "unknown"
    estimated_savings_bytes: int = 0
    approval_grant: ApprovalTokenGrant
    generated_at: datetime


class MaintenanceExecuteRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    approval_token: str
    selected_item_ids: list[str] = Field(default_factory=list)


class MaintenanceExecutionItemResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    item_id: str
    path: str
    outcome: str
    bytes_moved: int | None = Field(default=None, ge=0)
    bytes_reclaimed: int = 0
    trash_path: str | None = None
    batch_id: str | None = None
    error_code: str | None = None
    detail_ko: str = ""


class MaintenanceExecuteResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    domain: MaintenanceDomain
    results: list[MaintenanceExecutionItemResult] = Field(default_factory=list)
    total_bytes_moved: int | None = Field(default=None, ge=0)
    total_bytes_reclaimed: int = 0
    quarantine_batch_id: str | None = None
    undoable: bool = False
    restore_guidance_ko: str = ""
    audit_ids: list[str] = Field(default_factory=list)
    executed_at: datetime


class MaintenanceAuditEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    audit_id: str
    plan_id: str
    domain: MaintenanceDomain
    action_id: str
    target_path: str
    outcome: str
    bytes_moved: int | None = Field(default=None, ge=0)
    bytes_reclaimed: int = 0
    trash_path: str | None = None
    batch_id: str | None = None
    error_code: str | None = None
    executed_at: datetime


class MaintenanceAuditListResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    entries: list[MaintenanceAuditEntry] = Field(default_factory=list)
    total_count: int = 0


AiRuntimeId = Literal["ollama", "lmstudio", "huggingface", "comfyui", "omlx"]
AiWeightFormatFamily = Literal["gguf", "mlx_safetensors", "pytorch", "other"]


class AiRuntimeSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    runtime: AiRuntimeId
    label: str
    root_path: str
    available: bool = False
    model_count: int = 0
    total_bytes: int = 0
    scan_status: ScanStatus = "complete"


class AiWeightFileEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    runtime: AiRuntimeId
    runtime_label: str
    model_name: str
    path: str
    format_family: AiWeightFormatFamily
    size_bytes: int
    private_bytes: int | None = None
    already_shared: bool = False
    is_primary: bool = False


class AiWeightDuplicateGroup(BaseModel):
    model_config = ConfigDict(frozen=True)

    group_id: str
    format_family: AiWeightFormatFamily
    size_bytes: int
    reclaimable_bytes: int
    already_shared: bool = False
    badge_ko: str | None = None
    same_volume: bool = True
    can_deduplicate: bool = True
    ineligible_reason_ko: str | None = None
    recommended_source_path: str
    suggested_targets: list[str] = Field(default_factory=list)
    files: list[AiWeightFileEntry] = Field(default_factory=list)


class AiWeightsInventoryResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    scan_status: ScanStatus
    runtimes: list[AiRuntimeSummary] = Field(default_factory=list)
    duplicate_groups: list[AiWeightDuplicateGroup] = Field(default_factory=list)
    ollama_handoffs: list[TerminalHandoff] = Field(default_factory=list)
    total_bytes: int = 0
    reclaimable_bytes: int = 0
    scanned_at: datetime


class AiWeightCowPairPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    pair_id: str
    group_id: str
    format_family: AiWeightFormatFamily
    source_path: str
    source_runtime: AiRuntimeId
    target_path: str
    target_runtime: AiRuntimeId
    size_bytes: int
    reclaimable_bytes: int
    sha256_full: str
    expected_source: StatIdentity
    expected_target: StatIdentity


class AiWeightCowPlanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    group_ids: list[str] | None = None


class AiWeightCowPlanResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    scan_status: ScanStatus
    pairs: list[AiWeightCowPairPlan] = Field(default_factory=list)
    skipped_items: list[MaintenanceCandidateItem] = Field(default_factory=list)
    total_reclaimable_bytes: int = 0
    approval_grant: ApprovalTokenGrant
    generated_at: datetime
