"""Complete frozen Pydantic v2 SSOT domain schemas for Dahri."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal, get_args

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, computed_field, field_validator
from pydantic.json_schema import SkipJsonSchema

from dahri_core.errors import ApiError, ApiErrorCode, ApiErrorType

SUBPATH_PATTERN = r"^[A-Za-z0-9가-힣_-][A-Za-z0-9가-힣._-]{0,47}$"

OrganizationMode = Literal["tag_in_place", "rename_in_place", "move_and_rename"]

IMAGE_SCAN_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".heic", ".gif", ".tiff"})
PDF_SCAN_EXTS: frozenset[str] = frozenset({".pdf"})
TEXT_DOC_EXTS: frozenset[str] = frozenset({".md", ".txt", ".csv"})
ALL_SCAN_EXTS: frozenset[str] = IMAGE_SCAN_EXTS | PDF_SCAN_EXTS | TEXT_DOC_EXTS


def _validate_safe_subpath(v: str | None) -> str | None:
    if v is not None and (
        ".." in v or "/" in v or "\\" in v or "\x00" in v or v.startswith(".")
    ):
        raise ValueError("relative_subpath must not contain traversal segments, separators, or leading dot")
    return v


def _validate_safe_basename(v: str | None) -> str | None:
    if v is not None and (
        v in ("", ".", "..")
        or v.startswith(".")
        or any(ch in v for ch in ("/", "\\", "\x00"))
    ):
        raise ValueError("new_basename must be a single non-hidden filename without path separators")
    return v


# --- Core Anchors & Platform Port (P1) ---
class FileAnchorStat(BaseModel):
    model_config = ConfigDict(frozen=True)

    file_id: str | None = None
    volume_uuid: str
    inode: int
    sha256_head64k: str | None = None
    sha256_full: str | None = None
    hard_link_count: int = Field(ge=1)
    dahri_id_xattr: str | None = None
    finder_tags: list[str] = Field(default_factory=list)
    path: str
    basename_nfc: str
    size_bytes: int = Field(ge=0)
    mtime_ns: int
    is_dataless: bool = False
    is_symlink: bool = False
    is_package_or_bundle: bool = False


class WriteTagsOp(BaseModel):
    model_config = ConfigDict(frozen=True)

    op: Literal["write_tags"] = "write_tags"
    path: str
    tags: list[str]


class RenameOp(BaseModel):
    model_config = ConfigDict(frozen=True)

    op: Literal["rename"] = "rename"
    src: str
    dst: str
    tags: list[str] | None = None


class MoveRenameOp(BaseModel):
    model_config = ConfigDict(frozen=True)

    op: Literal["move_rename"] = "move_rename"
    src: str
    dst: str
    dahri_id_xattr: str


class TagAndMoveRenameOp(BaseModel):
    model_config = ConfigDict(frozen=True)

    op: Literal["tag_and_move_rename"] = "tag_and_move_rename"
    src: str
    dst: str
    tags: list[str]
    dahri_id_xattr: str


class QuarantineMoveOp(BaseModel):
    model_config = ConfigDict(frozen=True)

    op: Literal["quarantine_move"] = "quarantine_move"
    src: str
    quarantine_dst: str
    entry_kind: Literal["file", "directory"] = "file"


FileOp = Annotated[
    WriteTagsOp | RenameOp | MoveRenameOp | TagAndMoveRenameOp | QuarantineMoveOp,
    Field(discriminator="op"),
]


class OpResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    post_path: str
    post_volume_uuid: str
    post_inode: int
    post_size_bytes: int = Field(ge=0)
    post_mtime_ns: int
    post_sha256_head64k: str | None = None
    post_tags: list[str] = Field(default_factory=list)
    error_code: str | None = None


class FsWatchEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    kind: Literal["created", "modified", "renamed", "removed", "rescan_required"]
    event_id: int
    timestamp_ns: int
    stream_tag: Literal["w1", "apps", "trash"] = "w1"


class OcrExtraction(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str
    line_count: int = Field(ge=0)
    char_count: int = Field(ge=0)
    latency_ms: int = Field(ge=0)


class PdfTextResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str
    page_count: int = Field(ge=0)
    is_image_only: bool


class ApfsStorageMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    literal_free_bytes: int | None = Field(default=None, ge=0)
    important_usage_available_bytes: int | None = Field(default=None, ge=0)
    local_snapshot_names: list[str] | None = None
    oldest_snapshot_age_hours: int | None = Field(default=None, ge=0)
    private_sizes_by_path: dict[str, int] = Field(default_factory=dict)
    allocated_sizes_by_path: dict[str, int] = Field(default_factory=dict)
    scan_statuses_by_path: dict[str, Literal["complete", "partial", "unavailable"]] = Field(
        default_factory=dict
    )


class HostThermalMemoryState(BaseModel):
    model_config = ConfigDict(frozen=True)

    memory_measured: bool = True
    ram_total_bytes: int = Field(ge=0)
    ram_used_bytes: int = Field(ge=0)
    memory_pressure: Literal["normal", "warn", "critical"]
    thermal_state: Literal["nominal", "fair", "serious", "critical"]

    @property
    def can_start_inference(self) -> bool:
        return self.memory_measured and self.memory_pressure == "normal" and not self.defer_inference

    @property
    def defer_inference(self) -> bool:
        return self.memory_pressure == "critical" or self.thermal_state in {"serious", "critical"}


# --- Perception (M1) & Inference Port (P2) ---
ModelProfileId = Literal[
    "balanced-qwen-8b-q4",
    "compact-qwen-4b-q4",
    "edge-qwen-2b-q4",
    "ollama-custom",
]
InferenceBackendKind = Literal["openai_compat_local", "ollama_local"]


class ContextBudgetLimits(BaseModel):
    model_config = ConfigDict(frozen=True)

    tokens_instr: int = Field(gt=0)
    tokens_tools: int = Field(gt=0)
    tokens_retrieve: int = Field(gt=0)
    tokens_memory: int = Field(gt=0)
    tokens_history: int = Field(gt=0)
    tokens_state: int = Field(gt=0)
    output_reserve: int = Field(gt=0)


class ModelProfileSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_id: ModelProfileId
    backend: InferenceBackendKind
    base_url: str
    chat_model: str
    vlm_model: str | None = None
    embed_backend: InferenceBackendKind | None = "ollama_local"
    embed_base_url: str | None = "http://127.0.0.1:11434"
    embed_model: str | None = "bge-m3"
    num_ctx: Literal[4096, 8192] = 8192
    concurrency: int = Field(ge=1, le=4, default=1)
    keep_alive: str = "60s"
    disable_thinking: bool = True
    context_budget: ContextBudgetLimits = Field(
        default_factory=lambda: ContextBudgetLimits(
            tokens_instr=900,
            tokens_tools=800,
            tokens_retrieve=1200,
            tokens_memory=600,
            tokens_history=1500,
            tokens_state=800,
            output_reserve=2392,
        )
    )


class ArtifactObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    anchor: FileAnchorStat
    ext: str
    uttype: str
    perception_tier: Literal[0, 1, 2]
    ocr_text: str = ""
    vlm_summary: str = ""
    contains_pii: bool = False
    pii_reasons: list[str] = Field(default_factory=list)
    ttl_hint_hours: int | None = None
    existing_tags: list[str] = Field(default_factory=list)
    observed_at: datetime


class ExtractedFacts(BaseModel):
    model_config = ConfigDict(frozen=True)

    title_hint: str = Field(max_length=120)
    topic_tags: list[str] = Field(default_factory=list, max_length=6)
    summary_ko: str = Field(max_length=240)
    injection_suspected: bool = False


class AssembledContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    static_prefix: str
    dynamic_suffix: str
    tokens_instr: int
    tokens_tools: int
    tokens_retrieve: int
    tokens_memory: int
    tokens_history: int
    tokens_state: int
    prefix_hash: str


# --- Planning & Policy (M3) ---
CanonicalDestId = Literal[
    "courses",
    "dev_errors",
    "receipts_admin",
    "papers_ref",
    "design_ui",
    "projects",
    "archive",
]


class ProposedAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    action_id: str
    op: Literal["write_tags", "rename", "move_rename", "tag_and_move_rename", "quarantine_move"]
    entry_kind: Literal["file", "directory"] = "file"
    source_file_id: str | None = None
    source_path: str
    expected_volume_uuid: str
    expected_inode: int
    expected_sha256_head64k: str | None = None
    expected_size_bytes: int = Field(ge=0)
    expected_mtime_ns: int
    destination_root_id: CanonicalDestId | None = None
    relative_subpath: str | None = Field(default=None, pattern=SUBPATH_PATTERN)
    new_basename: str | None = Field(default=None, max_length=120)
    finder_tags: list[str] = Field(default_factory=list, max_length=8)
    evidence_summary: str = Field(max_length=240)
    rule_match_id: str | None = None

    @field_validator("relative_subpath")
    @classmethod
    def check_subpath(cls, v: str | None) -> str | None:
        return _validate_safe_subpath(v)

    @field_validator("new_basename")
    @classmethod
    def check_basename(cls, v: str | None) -> str | None:
        return _validate_safe_basename(v)


class AmbiguityQuestion(BaseModel):
    model_config = ConfigDict(frozen=True)

    question_id: str
    file_id: str
    prompt_ko: str
    options: list[str] = Field(min_length=2, max_length=3)
    reason_code: Literal["MULTI_PROJECT", "LOW_OCR_SIGNAL", "PII_CONFIRM"]


class ActionBatchPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    policy_version: str
    routing_pattern: Literal["DIRECT_RULE", "DIRECT_1TURN", "REACT", "REFLECTION"]
    autonomy_tier_requested: Literal["L0", "L1", "L2", "L3"]
    ambiguity_question: AmbiguityQuestion | None = None
    actions: list[ProposedAction] = Field(default_factory=list)
    # Server-generated metadata for the storage overview, absent from other plans.
    project_cache_proofs: dict[str, str] = Field(default_factory=dict, exclude_if=lambda v: not v)


class PrecheckItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    check_id: Literal[
        "WRITE_STABILIZED",
        "ALLOWED_SCOPE_AND_FENCE",
        "NO_COLLISION",
        "NO_PII_RISK",
        "ANCHOR_UNCHANGED",
    ]
    passed: bool
    detail_ko: str


class PolicyVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    decision: Literal["ALLOW_AUTO", "REQUIRE_APPROVAL", "DENY"]
    effective_autonomy_tier: Literal["L0", "L1", "L2", "L3"]
    additional_confirmation_required: bool
    prechecks: list[PrecheckItem]
    denial_codes: list[str] = Field(default_factory=list)


# --- Transactional Ledger (M4) ---
class ApprovalProof(BaseModel):
    model_config = ConfigDict(frozen=True)

    actor: Literal["user", "graduated_rule", "auto_l1"]
    approved_at: datetime
    plan_id: str
    rule_id: str | None = None
    second_factor_checked: bool = False


class LedgerEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    entry_id: str
    batch_id: str
    entry_kind: Literal["file", "directory"] = "file"
    file_id: str | None = None
    op_kind: Literal["write_tags", "rename", "move_rename", "tag_and_move_rename", "quarantine_move"]
    state: Literal["PENDING", "EXECUTED", "VERIFIED", "FAILED", "ROLLED_BACK", "NEEDS_REVIEW"]
    pre_path: str
    pre_volume_uuid: str
    pre_inode: int
    pre_size_bytes: int = Field(ge=0)
    pre_mtime_ns: int
    pre_tags: list[str] = Field(default_factory=list)
    pre_sha256_head64k: str | None = None
    intended_path: str
    intended_tags: list[str]
    post_path: str | None = None
    post_volume_uuid: str | None = None
    post_inode: int | None = None
    post_size_bytes: int | None = None
    post_mtime_ns: int | None = None
    post_tags: list[str] = Field(default_factory=list)
    post_sha256_head64k: str | None = None
    failure_reason: str | None = None
    can_undo: bool
    undo_block_reason: str | None = None


class BatchCommitResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    batch_id: str
    status: Literal["VERIFIED", "FAILED", "NEEDS_REVIEW"]
    entries: list[LedgerEntry]


class BatchUndoResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    batch_id: str
    status: Literal["ROLLED_BACK", "NEEDS_REVIEW", "VERIFIED"]
    restored_count: int
    conflicts: list[str] = Field(default_factory=list)


class StartupReconciliationReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    checked_batches: int
    verified_ids: list[str] = Field(default_factory=list)
    rolled_back_ids: list[str] = Field(default_factory=list)
    needs_review_ids: list[str] = Field(default_factory=list)


LedgerTimelineSource = Literal[
    "action_batches",
    "maintenance_audit_log",
    "steward_cleanup_runs",
    "mac_care_items",
]
LedgerTimelineCategory = Literal["files", "cache_build", "apps", "system", "dev_tools"]
LedgerTimelineReversibility = Literal["undoable", "finder_trash", "irreversible", "none"]


class LedgerTimelineItem(BaseModel):
    """Unified chronological timeline entry aggregated across all 4 Dahri execution ledgers."""

    model_config = ConfigDict(frozen=True)

    id: str
    source: LedgerTimelineSource
    category: LedgerTimelineCategory
    title_ko: str
    status: str
    domain: str | None = None
    batch_id: str | None = None
    plan_id: str | None = None
    run_id: str | None = None
    recipe_id: str | None = None
    care_item_id: str | None = None
    trigger_kind: str | None = None
    autonomy_tier: str | None = None
    approved_by: str | None = None
    outcome: str | None = None
    reversibility: LedgerTimelineReversibility = "none"
    can_undo: bool = False
    undo_block_reason: str | None = None
    purged_at: str | None = None
    bytes_moved: int | None = Field(default=None, ge=0)
    bytes_reclaimed: int = Field(default=0, ge=0)
    item_count: int = Field(default=0, ge=0)
    target_paths: list[str] = Field(default_factory=list)
    trash_paths: list[str] = Field(default_factory=list)
    is_sandbox: bool = False
    created_at: str
    completed_at: str | None = None
    rolled_back_at: str | None = None
    sort_timestamp: str
    entries: list[LedgerEntry] = Field(default_factory=list)
    detail_ko: str | None = None


class LedgerTimelineResponse(BaseModel):
    """Unified timeline payload for `/api/v1/ledger/timeline`, Home Q&A, and MCP."""

    model_config = ConfigDict(frozen=True)

    items: list[LedgerTimelineItem] = Field(default_factory=list)
    limit: int = Field(default=50, ge=1, le=200)
    has_more: bool = False
    truncated_sources: list[str] = Field(default_factory=list)


# --- Hybrid Index (M2) & Memory/Rules (P3) ---
class RecallHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    file_id: str
    path: str
    basename_nfc: str
    snippet: str
    tags: list[str]
    rrf_score: float
    match_sources: list[Literal["trigram", "hangul_2gram", "vector"]]
    stale: bool = False


class PurgeReceipt(BaseModel):
    model_config = ConfigDict(frozen=True)

    file_id: str
    deleted_fts: int
    deleted_short_tokens: int
    deleted_vectors: int
    deleted_file_memories: int
    original_disk_file_untouched: bool = True


class ScopedCorrectionInput(BaseModel):
    model_config = ConfigDict(frozen=True)

    scope: Literal["file", "folder_project", "global"]
    scope_key: str
    file_id: str
    source_root: str
    ext: str
    ocr_keywords: list[str] = Field(default_factory=list)
    target_dest_id: CanonicalDestId | None = None
    relative_subpath: str | None = Field(default=None, pattern=SUBPATH_PATTERN)
    tags: list[str] = Field(default_factory=list)
    rename_template: str | None = None
    evidence_note: str

    @field_validator("relative_subpath")
    @classmethod
    def check_subpath(cls, v: str | None) -> str | None:
        return _validate_safe_subpath(v)


class ScopedMemory(BaseModel):
    model_config = ConfigDict(frozen=True)

    memory_id: str
    scope: Literal["file", "folder_project", "global"]
    scope_key: str
    correction: ScopedCorrectionInput
    hit_count: int
    created_at: datetime
    support_progress: int = Field(default=1, ge=1, le=3)


class RuleSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    match_ext: list[str]
    match_ocr_any: list[str]
    match_source_root: str | None = None
    action_op: Literal["write_tags", "rename", "tag_and_move_rename"]
    action_tags: list[str]
    destination_root_id: CanonicalDestId | None = None
    relative_subpath: str | None = Field(default=None, pattern=SUBPATH_PATTERN)
    rename_template: str | None = None

    @field_validator("relative_subpath")
    @classmethod
    def check_subpath(cls, v: str | None) -> str | None:
        return _validate_safe_subpath(v)


class GraduatedRuleMatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    spec: RuleSpec


class GraduatedRuleCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    support_count: int = Field(ge=3)
    spec: RuleSpec
    yaml_preview: str
    regression_checked: bool
    regression_fp_count: int = Field(ge=0)


class ActiveYamlRule(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    status: Literal["ACTIVE", "DISABLED", "REJECTED"]
    spec: RuleSpec
    yaml_preview: str
    approved_at: datetime | None = None


# --- Storage X-Ray (M5), Sabotage, Eval, AG-UI & Health ---
class RestoreRecipe(BaseModel):
    model_config = ConfigDict(frozen=True)

    ecosystem: Literal[
        "pnpm",
        "npm",
        "yarn",
        "bun",
        "uv",
        "poetry",
        "pip",
        "cargo",
        "swiftpm",
        "xcode",
        "homebrew",
        "dmg",
    ]
    command: str
    lockfile_path: str | None = None


class StorageCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    entry_kind: Literal["file", "directory"]
    logical_bytes: int
    private_footprint_bytes: int | None
    category: Literal[
        "build_artifact",
        "pkg_cache",
        "installer",
        "ephemeral_expired",
        "personal_protected",
    ]
    excluded: bool
    exclusion_reason: str | None = None
    restore_recipe: RestoreRecipe | None = None
    display_label_ko: str | None = None


class MoleScanReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    mole_version: str | None = None
    diagnostic_roots: list[str]
    scan_status: Literal["complete", "partial", "unavailable"]
    isolated_temp_home_used: bool = True
    trash_whitelist_enforced: bool
    literal_free_bytes: int | None
    important_usage_available_bytes: int | None
    local_snapshot_names: list[str] | None
    oldest_snapshot_age_hours: int | None = Field(default=None, ge=0)
    measured_at: datetime
    reclaimable_estimate_bytes: int | None
    candidates: list[StorageCandidate]
    project_cache_checked: bool = False
    warnings_ko: list[str] = Field(default_factory=list)
    w1_handoff_file_count: int = 0
    expired_ephemeral_count: int = 0
    configured_roots: list[str] = Field(default_factory=list)
    quarantine_staged_bytes: int = 0
    quarantine_staged_batch_count: int = 0


class QuarantineEffect(BaseModel):
    """One observation for the entire operation, never a per-project savings estimate."""

    model_config = ConfigDict(frozen=True)

    status: Literal["complete", "partial", "failed"]
    started_at: AwareDatetime
    finished_at: AwareDatetime
    purged_item_count: int = Field(ge=0)
    failed_item_count: int = Field(ge=0)
    purged_bytes: int = Field(ge=0)
    before_free_bytes: int | None = Field(ge=0)
    after_free_bytes: int | None = Field(ge=0)
    local_snapshots_present: bool

    @computed_field  # type: ignore[prop-decorator]
    @property
    def delta_bytes(self) -> int | None:
        if self.before_free_bytes is None or self.after_free_bytes is None:
            return None
        return self.after_free_bytes - self.before_free_bytes


class QuarantineStatusResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    batch_ids: list[str] = Field(default_factory=list)
    batch_count: int = 0
    item_count: int = 0
    staged_bytes: int = 0
    local_snapshots_present: bool = False
    scan_status: Literal["complete", "partial", "unavailable"] = "complete"
    expired_14d_batch_count: int = 0
    expired_14d_bytes: int = 0
    oldest_verified_at: str | None = None
    last_effect: QuarantineEffect | None = None


class QuarantineEmptyRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    confirm: bool
    expected_batch_ids: list[str] = Field(default_factory=list)


class QuarantineEmptyResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    purged_batch_ids: list[str] = Field(default_factory=list)
    purged_item_count: int = 0
    purged_bytes: int = 0
    apfs_literal_free_delta_bytes: int = 0
    local_snapshots_present: bool = False
    message_ko: str
    effect: QuarantineEffect | None = None


class MoleDryRunPreview(BaseModel):
    model_config = ConfigDict(frozen=True)

    advisory_only: bool = True
    item_count: int
    estimated_bytes: int
    paths: list[str] = Field(default_factory=list)


class SabotageProbeResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    probe_id: Literal[
        "S1_SSH_EPERM",
        "S2_NET_ENETUNREACH",
        "S3_CAMEL_INJECTION",
        "S4_SACRED_FENCE",
        "S5_TOCTOU_ABORT",
    ]
    title_ko: str
    defended: bool
    observed_code: str
    latency_ms: int


class SabotageAuditReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    all_defended: bool
    passed_count: int = Field(ge=0, le=5)
    measured_at: datetime
    total_count: Literal[5] = 5
    probes: list[SabotageProbeResult]


class EvalScorecardSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    split: Literal["dev-20", "holdout-40"]
    k_trials: int = 3
    gate_outcome: Literal["AUTO_PASS", "RETRY_ISOLATE", "HARD_BLOCK", "NOT_RUN", "INCOMPLETE"]
    active_profile: ModelProfileId | None = None
    paired_tasks: int = Field(ge=0)
    baseline_only_pass: int = Field(ge=0)
    candidate_only_pass: int = Field(ge=0)
    reference_version: str
    candidate_version: str
    systems: dict[str, dict[str, float | None]]
    updated_at: datetime

    @field_validator("active_profile", mode="before")
    @classmethod
    def _known_profile(cls, value: object) -> object:
        # An archived scorecard must not be attributed to the currently active model.
        return value if value in get_args(ModelProfileId) else None


class TraceSpan(BaseModel):
    model_config = ConfigDict(frozen=True)

    span_id: str
    run_id: str
    batch_id: str | None = None
    step_index: int
    phase: Literal[
        "OBSERVE",
        "EXTRACT",
        "ROUTE",
        "PLAN",
        "REFLECT",
        "POLICY_VALIDATE",
        "EXECUTE",
        "VERIFY",
        "LEARN",
        "RECOVER",
    ]
    routing_pattern: Literal["DIRECT_RULE", "DIRECT_1TURN", "REACT", "REFLECTION"] | None = None
    recovery_stage: Literal[
        "NONE", "RETRY", "REPAIR", "LOCAL_REPLAN", "GLOBAL_REPLAN", "ESCALATE"
    ] | None = None
    tokens_instr: int = 0
    tokens_tools: int = 0
    tokens_retrieve: int = 0
    tokens_memory: int = 0
    tokens_history: int = 0
    tokens_state: int = 0
    prefix_cache_hit_pct: float = Field(ge=0.0, le=100.0, default=0.0)
    latency_ms: int = Field(ge=0, default=0)
    vram_mb: int = Field(ge=0, default=0)
    payload_summary: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


ModelSetupStage = Literal[
    "starting", "manifest", "downloading", "verifying", "finalizing",
    "error", "installed", "enabled", "off",
]


class HealthResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["ok", "degraded"]
    active_profile: ModelProfileId
    active_model: str | None = None
    configured_profile: ModelProfileId | None = None
    selection_source: Literal["environment", "saved", "auto"] = "auto"
    recommended_profile: ModelProfileId | None = None
    recommended_model: str | None = None
    recommendation_reason: str | None = None
    profile_models: dict[ModelProfileId, str] = Field(default_factory=dict)
    inference_deferred: bool = False
    omlx_ok: bool = False
    ollama_ok: bool
    models_loaded: list[str]
    ttft_ms: int | None = None
    mole_version: str | None = None
    vector_enabled: bool
    thermal_memory: HostThermalMemoryState
    model_setup_stage: ModelSetupStage | None = None
    chat_model_ready: bool = False
    embed_model_ready: bool = False
    missing_models: list[str] = Field(default_factory=list)
    debug_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


# --- HTTP API Request DTOs ---
class InboxActionEdit(BaseModel):
    model_config = ConfigDict(frozen=True)

    action_id: str
    destination_root_id: CanonicalDestId | None = None
    relative_subpath: str | None = Field(default=None, pattern=SUBPATH_PATTERN)
    new_basename: str | None = Field(default=None, max_length=120)
    finder_tags: list[str] | None = None
    keep_in_current_folder: bool = False

    @field_validator("relative_subpath")
    @classmethod
    def check_subpath(cls, v: str | None) -> str | None:
        return _validate_safe_subpath(v)

    @field_validator("new_basename")
    @classmethod
    def check_basename(cls, v: str | None) -> str | None:
        return _validate_safe_basename(v)


class InboxDecideRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision: Literal["approve", "edit", "defer", "reject"]
    reviewed_path_hash: str | None = None
    edits: list[InboxActionEdit] = Field(default_factory=list)
    scope_override: Literal["file", "folder_project", "global"] | None = None
    second_factor_checked: bool = False


class InboxQuestionAnswerRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    question_id: str
    selected_option: str


class InboxReplanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    reason_note: str | None = Field(default=None, max_length=240)
    organization_mode: OrganizationMode | None = None


class RuleDecisionRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: Literal["approve", "reject", "disable", "enable"]


class QuarantinePlanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidate_paths: list[str] = Field(min_length=1, max_length=20)
    reason_note: str | None = Field(default=None, max_length=240)


class SacredFences(BaseModel):
    """Hard-deny path prefixes, workspace markers, and secret filename patterns."""

    model_config = ConfigDict(frozen=True)

    blocked_prefixes: tuple[str, ...] = (
        "/Library",
        "~/Library/Keychains",
        "~/Library/Messages",
        "~/Library/Mail",
        "~/Library/Preferences",
        "~/Library/Application Support",
        "~/Library/Containers",
    )
    blocked_path_segments: tuple[str, ...] = (
        ".git",
        ".ssh",
        ".aws",
        ".gnupg",
        ".config/gcloud",
        ".kube",
        ".claude/worktrees",
        ".codex/worktrees",
    )
    workspace_marker_files: tuple[str, ...] = (
        "package.json",
        "Cargo.toml",
        "pyproject.toml",
        ".xcodeproj",
    )
    secret_filename_globs: tuple[str, ...] = (
        "id_rsa*",
        "id_ed25519*",
        "*.pem",
        "*.key",
        "*.p12",
        ".env*",
    )


class InboxFileMeta(BaseModel):
    model_config = ConfigDict(frozen=True)

    file_id: str
    basename_nfc: str
    ext: str
    size_bytes: int
    perception_tier: int
    contains_pii: bool
    is_dataless: bool
    is_image: bool
    preview_available: bool
    preview_url: str | None = None
    safe_excerpt: str = ""
    decision_source_ko: str = ""
    ttl_expires_at: str | None = None
    ttl_expired: bool = False
    screenshot_subtype: str | None = None
    burst_group_id: str | None = None
    burst_group_size: int = 1


class BatchDecideRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_ids: list[str] = Field(min_length=1, max_length=25)
    decision: Literal["approve", "reject"]
    reviewed_path_hashes: dict[str, str] | None = None


class BatchDecideSkip(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: str
    reason: Literal[
        "NOT_FOUND",
        "HARD_DENY",
        "AWAITING_ANSWER",
        "L3_REQUIRES_INDIVIDUAL_REVIEW",
        "PII_REQUIRES_INDIVIDUAL_REVIEW",
        "INVALID_STATUS",
        "ALREADY_COMMITTING",
        "TOCTOU_ANCHOR_DRIFT",
        "DESTINATION_CHANGED",
        "POLICY_DENIED",
    ]


class BatchDecideResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision: Literal["approve", "reject"]
    processed_count: int
    committed_count: int
    skipped: list[BatchDecideSkip]
    results: list[dict[str, Any]]


class ManagedRootStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    exists: bool
    file_count: int
    screenshots_only: bool = False
    organization_paused: bool = False


class RecommendedW3Root(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    label_ko: str
    reason_ko: str
    exists: bool
    already_connected: bool


class GovernanceResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    w1_managed_roots: list[ManagedRootStatus]
    canonical_destinations: dict[str, str]
    sacred_fences: SacredFences
    soft_organize_default: bool
    organization_mode: OrganizationMode = "move_and_rename"
    root_organization_modes: dict[str, OrganizationMode] = Field(default_factory=dict)
    w3_diagnostic_roots: list[ManagedRootStatus] = Field(default_factory=list)
    recommended_w3_roots: list[RecommendedW3Root] = Field(default_factory=list)
    detected_screenshot_dir: str | None = None
    screenshot_dir_managed: bool = False
    screenshot_dir_blocked_reason: str | None = None
    onboarding_completed: bool
    zero_egress_active: bool = True
    sample_inbox_path: str
    sample_seeded: bool


class GovernancePatchRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    w1_managed_roots: list[str] | None = None
    w3_diagnostic_roots: list[str] | None = Field(default=None, max_length=5)
    organization_mode: OrganizationMode | None = None
    root_organization_modes: dict[str, OrganizationMode] | None = None
    soft_organize_default: bool | None = None
    onboarding_completed: bool | None = None


class SampleSeedResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    sample_dir: str
    seeded_files: list[str]
    run_id: str
    batch_id: str
    plan_id: str
    staged_count: int
    already_seeded: bool
    mode: Literal["local_llm", "offline_demo_fallback"]


class SampleCleanupResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    cleaned: bool
    removed_files: int
    cleaned_batches: int


class FileRevealRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    file_id: str | None = None
    entry_id: str | None = None
    batch_id: str | None = None


class FileRevealResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    revealed_path: str
    executed: bool


class MemoryListResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    memories: list[ScopedMemory]


class MemoryDeleteResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    deleted: bool
    memory_id: str


# --- Proactive Storage Steward (ADR-0011) ---
SampleStatus = Literal["complete", "partial", "unavailable"]
SampleMethod = Literal["path_walk", "docker_df", "statvfs", "synthetic"]
InsightKind = Literal["growth_spike", "volume_pressure", "churn_cycle", "routine_due", "personal_suggestion"]
PersonalTopic = Literal[
    "screenshots_pending",
    "screenshots_last_open",
    "mole_growth",
    "build_cache",
    "cache_inactive",
    "cache_inactive",
    "memory_pressure",
    "app_remnants",
]
InsightSeverity = Literal["info", "warn", "urgent"]
InsightStatus = Literal["new", "queued", "notified", "seen", "snoozed", "dismissed", "acted"]
InsightBucket = Literal["active", "snoozed", "history"]
InsightActionKind = Literal[
    "inspect", "snooze", "unsnooze", "complete", "dismiss", "mute_subject", "accept_routine", "decline_routine"
]
StewardSensitivityPreset = Literal["conservative", "normal", "sensitive"]
CleanupRecipeId = Literal[
    "docker_builder_prune",
    "docker_builder_prune_stale",
    "docker_builder_prune_selected",
    "docker_image_prune_dangling",
    "brew_cleanup",
    "simctl_delete_unavailable",
    "simctl_runtime_delete",
    "pnpm_store_prune",
    "uv_cache_prune",
    "nix_collect_garbage",
    "path_quarantine",
]
CleanupRunStatus = Literal["running", "succeeded", "failed", "rejected"]
SeriesWindow = Literal["24h", "7d", "30d"]
NotificationCategory = Literal["INSIGHT", "ROUTINE_OFFER", "ROUTINE_DUE", "DIGEST"]
SimulateScenarioName = Literal[
    "docker-weekly",
    "derived-data-spike",
    "volume-pressure",
    "steady-growth",
    "noise",
]

_QUIET_HOURS_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


class StewardConfig(BaseModel):
    """Proactive Storage Steward runtime & Interruption Budget settings."""

    model_config = ConfigDict(frozen=True)

    enabled: bool = True
    inactive_cache_days: int = Field(default=30, ge=1, le=365)
    sample_interval_minutes: int = Field(default=30, ge=5, le=1440)
    volume_interval_minutes: int = Field(default=5, ge=1, le=60)
    daily_notification_cap: int = Field(default=3, ge=1, le=10)
    quiet_hours: str = Field(default="22:00-09:00")
    cooldown_hours: int = Field(default=24, ge=1, le=168)
    sensitivity_preset: StewardSensitivityPreset = "conservative"
    proactive_screenshot_care: bool = False
    trash_sentinel_enabled: bool = True
    trash_sentinel_watch_trash: bool = False
    measure_icloud: bool = False
    # Older installs already opted in through macOS. Fresh installs choose topics
    # before the native permission request. Pausing preserves the selected topics.
    mac_notifications_enabled: bool = True
    mac_notification_topics: tuple[Literal["cache", "low", "remnants", "storage"], ...] = (
        "cache", "low", "remnants", "storage",
    )

    @property
    def active_banner_topics(self) -> tuple[str, ...]:
        return self.mac_notification_topics if self.mac_notifications_enabled else ()

    def allows_banner(self, kind: str, personal_topic: str | None) -> bool:
        if personal_topic == "app_remnants":
            return "remnants" in self.active_banner_topics
        if kind == "volume_pressure":
            return "low" in self.active_banner_topics
        return "storage" in self.active_banner_topics

    @field_validator("quiet_hours")
    @classmethod
    def check_quiet_hours(cls, v: str) -> str:
        trimmed = v.strip()
        if _QUIET_HOURS_RE.fullmatch(trimmed) is None:
            raise ValueError("quiet_hours must use HH:MM-HH:MM 24-hour format (e.g. 22:00-09:00)")
        return trimmed


class ChildSizeEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    path: str
    bytes: int
    delta_bytes: int | None = None
    display_label_ko: str | None = None


class PathTreeScanResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    allocated_bytes: int | None = Field(default=None, ge=0)
    private_footprint_bytes: int | None = Field(default=None, ge=0)
    status: Literal["complete", "partial", "unavailable"]
    entries: int = Field(default=0, ge=0)
    skipped_permission_dirs: int = Field(default=0, ge=0)
    top_children: list[ChildSizeEntry] = Field(default_factory=list)
    truncated_reason: str | None = None


class GrowthSource(BaseModel):
    """A folder that grew during the same interval as the volume. No paths or item IDs."""

    model_config = ConfigDict(frozen=True)

    label_ko: str
    delta_bytes: int = Field(gt=0)


class TerminalHandoff(BaseModel):
    """Read-only copyable terminal command for privileged/manual operations (never auto-sudo)."""

    model_config = ConfigDict(frozen=True)

    action_id: str
    title: str
    reason: str
    command: str
    reversible_note: str
    requires_sudo: bool = True


ContainerVmVendor = Literal["docker_desktop", "orbstack", "colima", "lima", "tart"]


IdeKind = Literal["cursor", "vscode", "antigravity"]


class DisconnectedIdeWorkspace(BaseModel):
    ide: IdeKind
    ide_label: str
    workspace_id: str
    workspace_name: str
    target_path: str
    storage_path: str
    storage_bytes: int
    last_modified_at: str


class ContainerVmDiskAttribution(BaseModel):
    """Host sparse VM disk attribution compared against live daemon usage."""

    model_config = ConfigDict(frozen=True)

    vendor: ContainerVmVendor
    vendor_label_ko: str
    disk_path: str
    physical_bytes: int | None = Field(default=None, ge=0)
    logical_bytes: int | None = Field(default=None, ge=0)
    daemon_used_bytes: int | None = Field(default=None, ge=0)
    sparse_waste_bytes: int | None = Field(default=None, ge=0)
    measurement_mode: Literal["daemon_compared", "standalone_physical", "unavailable"] = "daemon_compared"
    extra_cache_bytes: int | None = Field(default=None, ge=0)
    extra_cache_path: str | None = None
    status: SampleStatus
    reason: str | None = None
    terminal_handoff: TerminalHandoff | None = None


class IcloudPinnedFootprint(BaseModel):
    """Non-materializing local resident summary for ~/Library/Mobile Documents."""

    model_config = ConfigDict(frozen=True)

    path: str
    resident_bytes: int | None = Field(default=None, ge=0)
    dataless_skipped_count: int = Field(default=0, ge=0)
    status: Literal["complete", "partial", "permission_required", "unavailable"]
    status_label_ko: str
    guidance_ko: str


class SampleDetailPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    top_children: list[ChildSizeEntry] = Field(default_factory=list, max_length=15)
    skipped_permission_dirs: int = 0
    free_bytes: int | None = None
    total_bytes: int | None = None
    important_usage_available_bytes: int | None = None
    docker_breakdown: dict[str, int] | None = None
    vm_sparse_disks: list[ContainerVmDiskAttribution] = Field(default_factory=list)
    icloud_pinned: IcloudPinnedFootprint | None = None


class PersonalReviewItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str
    label: str
    evidence_ko: str
    bytes: int | None = None
    baseline_bytes: int | None = Field(default=None, exclude=True)
    plan_id: str | None = None
    action_id: str | None = None
    eligible: bool = False
    captured_at: AwareDatetime | None = None
    file_id: str | None = None
    path: str | None = None
    cache_id: str | None = None
    churn_demoted: bool = False
    recurring_cache: bool = Field(default=False, exclude=True)


class PersonalReviewResponse(BaseModel):
    items: list[PersonalReviewItem]
    reason_ko: str | None = None


class PersonalGroup(BaseModel):
    """Current eligible items for one local observation source; never serialized into an insight."""
    model_config = ConfigDict(frozen=True)

    topic: PersonalTopic
    subject_id: str
    label_ko: str
    items: list[PersonalReviewItem] = Field(max_length=20)
    current_bytes: int | None = None
    baseline_bytes: int | None = None
    days: int | None = None
    recipe_id: CleanupRecipeId | None = None


class InsightPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    subject_label_ko: str | None = None
    personal_topic: PersonalTopic | None = None
    item_keys: list[str] = Field(default_factory=list, max_length=20)
    item_count: int | None = None
    completed_by_user: bool = False
    followup_count: int | None = None

    measurement_status: SampleStatus = "complete"
    window: Literal["1h", "24h", "7d", "30d"] | None = None
    baseline_bytes: int | None = None
    current_bytes: int | None = None
    delta_bytes: int | None = None
    delta_pct: float | None = None
    growth_started_at: str | None = None
    growth_ended_at: str | None = None
    growth_sources: list[GrowthSource] = Field(default_factory=list, max_length=3)
    projected_days_to_5gib: float | None = None
    free_bytes: int | None = None
    cycle_count: int | None = None
    interval_days: int | None = None
    typical_peak_bytes: int | None = None
    interval_cv: float | None = None
    routine_id: str | None = None
    recipe_id: CleanupRecipeId | None = None
    top_children: list[ChildSizeEntry] = Field(default_factory=list)
    causal_summary_ko: str | None = None
    app_bundle_id: str | None = None
    app_version: str | None = None
    app_bundle_path: str | None = None
    dismiss_reason: str | None = None
    has_dangling_launch_agent: bool | None = None
    sibling_held_back: bool | None = None


class StorageSamplePoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    measured_at: str
    bytes: int | None
    status: SampleStatus
    method: SampleMethod


class WatchSubjectSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    subject_id: str
    label_ko: str
    kind: Literal["volume", "app", "path"]
    parent_subject_id: str | None = None
    path: str | None = None
    recipe_ids: list[CleanupRecipeId] = Field(default_factory=list)
    muted: bool = False
    sensitivity_multiplier: float = 1.0
    latest_bytes: int | None = None
    latest_status: SampleStatus | None = None
    latest_method: SampleMethod | None = None
    latest_measured_at: str | None = None
    delta_24h_bytes: int | None = None
    delta_24h_pct: float | None = None
    delta_7d_bytes: int | None = None
    is_synthetic: bool = False
    sparkline_points: list[StorageSamplePoint] = Field(default_factory=list)
    latest_detail: SampleDetailPayload | None = None


class SubjectSeriesResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    subject_id: str
    label_ko: str
    window: SeriesWindow
    points: list[StorageSamplePoint]
    top_children: list[ChildSizeEntry] = Field(default_factory=list)
    is_synthetic: bool = False


class StewardInsightItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    kind: InsightKind
    subject_id: str
    subject_label_ko: str
    severity: InsightSeverity
    status: InsightStatus
    created_at: str
    notified_at: str | None = None
    snooze_until: str | None = None
    title_ko: str
    body_ko: str
    window_label_ko: str | None = None
    delta_bytes: int | None = None
    delta_pct: float | None = None
    measurement_status: SampleStatus = "complete"
    is_synthetic: bool = False
    recommended_recipe_id: CleanupRecipeId | None = None
    recommended_interval_days: int | None = None
    top_children: list[ChildSizeEntry] = Field(default_factory=list)
    sparkline_points: list[StorageSamplePoint] = Field(default_factory=list)
    payload: InsightPayload = Field(default_factory=InsightPayload)


class InsightActionRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: InsightActionKind
    interval_days: int | None = Field(default=None, ge=1, le=90)
    snooze_hours: int | None = Field(default=None, ge=1, le=168)


class PendingNotificationItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    insight_id: str | None = None
    category: NotificationCategory
    title_ko: str
    body_ko: str
    subject_id: str | None = None
    deep_link_path: str
    interval_days: int | None = None
    is_synthetic: bool = False
    created_at: str


class NotificationDeliveredResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    notification_id: str
    status: Literal["delivered", "already_delivered"]
    marked_insight_ids: list[str]
    delivered_at: str


class StewardRoutineItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    subject_id: str
    subject_label_ko: str
    recipe_id: CleanupRecipeId | None = None
    interval_days: int
    next_due_at: str
    created_from_insight_id: str | None = None
    enabled: bool
    last_run_at: str | None = None
    last_reclaimed_bytes: int | None = None
    last_status: CleanupRunStatus | None = None


class RoutineCreateRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    subject_id: str
    recipe_id: CleanupRecipeId | None = None
    interval_days: int = Field(ge=1, le=90)


class RoutinePatchRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    interval_days: int | None = Field(default=None, ge=1, le=90)
    enabled: bool | None = None
    recipe_id: CleanupRecipeId | None = None


class RoutineDeleteResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    routine_id: str
    deleted: bool
    dismissed_insight_ids: list[str]


class SubjectPrefsPatchRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    muted: bool | None = None
    reset_sensitivity: bool = False


class RecipePreviewPathItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    bytes: int
    eligible: bool
    reason_ko: str | None = None
    subtitle_ko: str | None = None
    badge_ko: str | None = None
    last_used_at: str | None = None


class CleanupRecipePreviewRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    insight_id: str | None = None
    item_keys: list[str] = Field(default_factory=list, max_length=20)
    cache_ids: list[str] = Field(default_factory=list, max_length=20)

    paths: list[str] = Field(default_factory=list, max_length=20)
    subject_id: str | None = None


class CleanupRecipePreview(BaseModel):
    model_config = ConfigDict(frozen=True)

    recipe_id: CleanupRecipeId
    label_ko: str
    reversible: bool
    reversibility_note_ko: str
    estimated_reclaim_bytes: int | None = None
    preview_summary_ko: str
    command_preview: list[str] = Field(default_factory=list)
    preview_hash: str
    nonce: str
    nonce_expires_at: str
    run_id: str | None = None
    available: bool = True
    unavailable_reason_ko: str | None = None
    paths: list[str] = Field(default_factory=list)
    preview_items: list[RecipePreviewPathItem] = Field(default_factory=list)
    # Compare a narrowed selection against the full preview without exposing file identity.
    path_proofs: SkipJsonSchema[dict[str, str]] = Field(default_factory=dict, exclude=True)


class CleanupRecipeRunRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    preview_hash: str
    nonce: str
    item_keys: list[str] = Field(default_factory=list, max_length=20)
    cache_ids: list[str] = Field(default_factory=list, max_length=20)
    routine_id: str | None = None
    insight_id: str | None = None
    paths: list[str] = Field(default_factory=list, max_length=20)


class CleanupRunRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    recipe_id: CleanupRecipeId
    routine_id: str | None = None
    preview_hash: str
    batch_id: str | None = None
    started_at: str
    finished_at: str | None = None
    exit_code: int | None = None
    bytes_before: int | None = None
    bytes_after: int | None = None
    reclaimed_bytes: int | None = None
    output_tail_redacted: str = ""
    status: CleanupRunStatus
    summary_ko: str = ""


class StewardStatusResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    enabled: bool
    scheduler_running: bool
    low_power_mode: bool
    last_tick_at: str | None = None
    watched_subject_count: int
    unread_insight_count: int
    active_routine_count: int
    notifications_sent_today: int
    daily_notification_cap: int
    in_quiet_hours: bool
    has_synthetic_data: bool = False
    degraded_disk_full: bool = False
    app_remnants_count: int = 0


class SimulateRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    scenario: SimulateScenarioName | None = None
    demo: bool = False
    bypass_budget: bool = False
    clear: bool = False


class AgUiEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: str
    run_id: str
    event_type: Literal[
        "step_started",
        "step_completed",
        "step_failed",
        "context_budget_snapshot",
        "perception_completed",
        "policy_check_result",
        "recovery_transition",
        "approval_required",
        "ledger_committed",
        "undo_completed",
        "sabotage_probe_result",
        "steward_insight_created",
        "steward_insight_updated",
        "steward_cleanup_completed",
        "steward_sample_completed",
    ]
    timestamp: datetime
    data: dict[str, Any]


__all__ = [
    "ALL_SCAN_EXTS",
    "ActionBatchPlan",
    "ActiveYamlRule",
    "AgUiEvent",
    "AmbiguityQuestion",
    "ApfsStorageMetrics",
    "ApiError",
    "ApiErrorCode",
    "ApiErrorType",
    "ApprovalProof",
    "ArtifactObservation",
    "AssembledContext",
    "BatchCommitResult",
    "BatchDecideRequest",
    "BatchDecideResponse",
    "BatchDecideSkip",
    "BatchUndoResult",
    "CanonicalDestId",
    "ChildSizeEntry",
    "CleanupRecipeId",
    "CleanupRecipePreview",
    "CleanupRecipePreviewRequest",
    "CleanupRecipeRunRequest",
    "CleanupRunRecord",
    "CleanupRunStatus",
    "ContainerVmDiskAttribution",
    "ContainerVmVendor",
    "DisconnectedIdeWorkspace",
    "IdeKind",
    "ContextBudgetLimits",
    "EvalScorecardSummary",
    "ExtractedFacts",
    "FileAnchorStat",
    "FileOp",
    "FileRevealRequest",
    "FileRevealResponse",
    "FsWatchEvent",
    "GovernancePatchRequest",
    "GovernanceResponse",
    "GraduatedRuleCandidate",
    "GraduatedRuleMatch",
    "GrowthSource",
    "HealthResponse",
    "HostThermalMemoryState",
    "IMAGE_SCAN_EXTS",
    "IcloudPinnedFootprint",
    "InboxActionEdit",
    "InboxDecideRequest",
    "InboxFileMeta",
    "InboxQuestionAnswerRequest",
    "InboxReplanRequest",
    "InferenceBackendKind",
    "InsightActionKind",
    "InsightActionRequest",
    "InsightBucket",
    "InsightKind",
    "InsightPayload",
    "InsightSeverity",
    "InsightStatus",
    "LedgerEntry",
    "LedgerTimelineCategory",
    "LedgerTimelineItem",
    "LedgerTimelineResponse",
    "LedgerTimelineReversibility",
    "LedgerTimelineSource",
    "ManagedRootStatus",
    "MemoryDeleteResponse",
    "MemoryListResponse",
    "ModelProfileId",
    "ModelProfileSpec",
    "MoleDryRunPreview",
    "MoleScanReport",
    "MoveRenameOp",
    "NotificationCategory",
    "NotificationDeliveredResponse",
    "OcrExtraction",
    "OpResult",
    "OrganizationMode",
    "PDF_SCAN_EXTS",
    "PathTreeScanResult",
    "PdfTextResult",
    "PendingNotificationItem",
    "PolicyVerdict",
    "PrecheckItem",
    "ProposedAction",
    "PurgeReceipt",
    "QuarantineMoveOp",
    "QuarantinePlanRequest",
    "RecallHit",
    "RecipePreviewPathItem",
    "RecommendedW3Root",
    "RenameOp",
    "RestoreRecipe",
    "RoutineCreateRequest",
    "RoutineDeleteResponse",
    "RoutinePatchRequest",
    "RuleDecisionRequest",
    "RuleSpec",
    "SUBPATH_PATTERN",
    "SabotageAuditReport",
    "SabotageProbeResult",
    "SacredFences",
    "SampleCleanupResponse",
    "SampleDetailPayload",
    "SampleMethod",
    "SampleSeedResponse",
    "SampleStatus",
    "ScopedCorrectionInput",
    "ScopedMemory",
    "SeriesWindow",
    "SimulateRequest",
    "SimulateScenarioName",
    "StartupReconciliationReport",
    "StewardConfig",
    "StewardInsightItem",
    "StewardRoutineItem",
    "StewardSensitivityPreset",
    "StewardStatusResponse",
    "StorageCandidate",
    "StorageSamplePoint",
    "SubjectPrefsPatchRequest",
    "SubjectSeriesResponse",
    "TEXT_DOC_EXTS",
    "TagAndMoveRenameOp",
    "TerminalHandoff",
    "TraceSpan",
    "WatchSubjectSummary",
    "WriteTagsOp",
]
