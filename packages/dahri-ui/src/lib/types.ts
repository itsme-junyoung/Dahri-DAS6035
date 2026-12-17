/**
 * TypeScript SSOT mirror of packages/dahri-core/src/dahri_core/{schemas,errors}.py
 */

import type { components } from "./api.generated";

export type ApiErrorType =
  | "auth_error"
  | "validation_error"
  | "policy_error"
  | "conflict_error"
  | "permission_error"
  | "local_inference_error"
  | "service_unavailable"
  | "internal_error";

export type ApiErrorCode =
  | "E_UNAUTHORIZED"
  | "E_CSRF_OR_ORIGIN_FORBIDDEN"
  | "E_VALIDATION_ERROR"
  | "E_POLICY_DENIED"
  | "E_TOCTOU_ANCHOR_DRIFT"
  | "E_BATCH_ALREADY_COMMITTING"
  | "E_UNDO_CONFLICT"
  | "E_MACOS_TCC_DENIED"
  | "E_LOCAL_INFERENCE_UNAVAILABLE"
  | "E_MOLE_UNAVAILABLE"
  | "E_INTERNAL";

export interface ApiError {
  type: ApiErrorType;
  code: ApiErrorCode;
  message: string;
  param?: string | null;
  retryable: boolean;
  fix_hint: string;
  doc_url: string;
  details: Record<string, unknown>;
}

export type ModelProfileId =
  | "workstation-qwen38-q4"
  | "balanced-qwen-8b-q4"
  | "compact-qwen-4b-q4"
  | "edge-qwen-2b-q4"
  | "ollama-custom";

export type OllamaInventory = components["schemas"]["OllamaInventory"];

export type ProfileSelectPayload = Omit<
  components["schemas"]["ProfileSelectRequest"],
  "reset_overrides"
> & {
  reset_overrides?: boolean;
};

export type HostThermalMemoryState = components["schemas"]["HostThermalMemoryState"];

export type DebugLogLevel = components["schemas"]["DebugLevelResponse"]["level"];

export interface ModelSelection {
  selection_source?: "environment" | "saved" | "auto";
  recommended_model?: string | null;
  recommendation_reason?: string | null;
  active_model?: string | null;
}

export type HealthResponse = components["schemas"]["HealthResponse"];

export type CanonicalDestId =
  | "courses"
  | "dev_errors"
  | "receipts_admin"
  | "papers_ref"
  | "design_ui"
  | "projects"
  | "archive";

export const CANONICAL_DEST_META: Record<
  CanonicalDestId,
  { labelKo: string }
> = {
  courses: { labelKo: "강의·과제" },
  dev_errors: { labelKo: "개발·오류" },
  receipts_admin: { labelKo: "영수증·행정" },
  papers_ref: { labelKo: "논문·참고" },
  design_ui: { labelKo: "디자인·UI" },
  projects: { labelKo: "프로젝트" },
  archive: { labelKo: "보관함" },
};

export interface ContextBudgetCaps {
  num_ctx: 4096 | 8192;
  tokens_instr: number;
  tokens_tools: number;
  tokens_retrieve: number;
  tokens_memory: number;
  tokens_history: number;
  tokens_state: number;
  output_reserve: number;
  static_cap: number;
  dynamic_cap: number;
  input_cap: number;
}

export const CONTEXT_BUDGET_CAPS: Record<4096 | 8192, ContextBudgetCaps> = {
  8192: {
    num_ctx: 8192,
    tokens_instr: 900,
    tokens_tools: 800,
    tokens_retrieve: 1200,
    tokens_memory: 600,
    tokens_history: 1500,
    tokens_state: 800,
    output_reserve: 2392,
    static_cap: 1700,
    dynamic_cap: 4100,
    input_cap: 5800,
  },
  4096: {
    num_ctx: 4096,
    tokens_instr: 450,
    tokens_tools: 400,
    tokens_retrieve: 600,
    tokens_memory: 300,
    tokens_history: 750,
    tokens_state: 400,
    output_reserve: 1196,
    static_cap: 850,
    dynamic_cap: 2050,
    input_cap: 2900,
  },
};

export interface ModelProfileDisplayMeta {
  profileId: ModelProfileId;
  consumerLabelKo: string;
  badgeText: string;
  shortLabel: string;
  tierLabelKo: string;
  numCtx: 4096 | 8192;
  isLowRamFallback: boolean;
  vlmSkipped: boolean;
  lexicalOnly: boolean;
  detailKo: string;
}

export const MODEL_PROFILE_META: Record<ModelProfileId, ModelProfileDisplayMeta> = {
  "workstation-qwen38-q4": {
    profileId: "workstation-qwen38-q4",
    consumerLabelKo: "Qwen3.8 27B",
    badgeText: "Qwen3.8-27B-oQ4e · oMLX :8000",
    shortLabel: "Qwen3.8-27B-oQ4e",
    tierLabelKo: "Qwen3.8 27B",
    numCtx: 8192,
    isLowRamFallback: false,
    vlmSkipped: false,
    lexicalOnly: false,
    detailKo: "num_ctx=8192 · KV 캐시 재사용 · bge-m3(Ollama :11434)",
  },
  "balanced-qwen-8b-q4": {
    profileId: "balanced-qwen-8b-q4",
    consumerLabelKo: "Qwen3-VL 8B",
    badgeText: "balanced-qwen-8b-q4 · num_ctx=8192",
    shortLabel: "balanced-qwen-8b-q4",
    tierLabelKo: "Qwen3-VL 8B",
    numCtx: 8192,
    isLowRamFallback: false,
    vlmSkipped: false,
    lexicalOnly: false,
    detailKo: "8B Q4 (Ollama qwen3-vl:8b / oMLX Qwen3-VL-8B-4bit) + bge-m3 (~6.0–6.2GB)",
  },
  "compact-qwen-4b-q4": {
    profileId: "compact-qwen-4b-q4",
    consumerLabelKo: "Qwen3-VL 4B",
    badgeText: "compact-qwen-4b-q4 · num_ctx=4096",
    shortLabel: "compact-qwen-4b-q4",
    tierLabelKo: "Qwen3-VL 4B",
    numCtx: 4096,
    isLowRamFallback: true,
    vlmSkipped: false,
    lexicalOnly: false,
    detailKo: "4B Qwen (qwen3-vl:4b) + bge-m3 (~3.9GB) · num_ctx=4096 · keep_alive=60s",
  },
  "edge-qwen-2b-q4": {
    profileId: "edge-qwen-2b-q4",
    consumerLabelKo: "Qwen3 1.7B",
    badgeText: "edge-qwen-2b-q4 · ANE OCR + lexical_only",
    shortLabel: "edge-qwen-2b-q4",
    tierLabelKo: "Qwen3 1.7B · 이미지 분석 생략",
    numCtx: 4096,
    isLowRamFallback: true,
    vlmSkipped: true,
    lexicalOnly: true,
    detailKo: "이미지 분석 생략 · Apple Vision 글자 인식 + 키워드 검색 전용",
  },
  "ollama-custom": {
    profileId: "ollama-custom",
    consumerLabelKo: "내 Ollama 모델",
    badgeText: "Ollama · 4096",
    shortLabel: "Ollama",
    tierLabelKo: "직접 연결한 Ollama",
    numCtx: 4096,
    isLowRamFallback: false,
    vlmSkipped: true,
    lexicalOnly: true,
    detailKo: "텍스트 모델 · Apple Vision 글자 인식과 키워드 검색",
  },
};

export type FileOpKind =
  | "write_tags"
  | "rename"
  | "move_rename"
  | "tag_and_move_rename"
  | "quarantine_move";

export interface ProposedAction {
  action_id: string;
  /** Read-only, resolved by the ledger for the inbox. */
  intended_path?: string | null;
  op: FileOpKind;
  entry_kind: "file" | "directory";
  source_file_id?: string | null;
  source_path: string;
  expected_volume_uuid: string;
  expected_inode: number;
  expected_sha256_head64k?: string | null;
  expected_size_bytes: number;
  expected_mtime_ns: number;
  destination_root_id?: CanonicalDestId | null;
  relative_subpath?: string | null;
  new_basename?: string | null;
  finder_tags: string[];
  evidence_summary: string;
  rule_match_id?: string | null;
  existing_tags?: string[];
}

export interface AmbiguityQuestion {
  question_id: string;
  file_id: string;
  prompt_ko: string;
  options: string[];
  reason_code: "MULTI_PROJECT" | "LOW_OCR_SIGNAL" | "PII_CONFIRM";
}

export type RoutingPattern = "DIRECT_RULE" | "DIRECT_1TURN" | "REACT" | "REFLECTION";
export type AutonomyTier = "L0" | "L1" | "L2" | "L3";

export interface ActionBatchPlan {
  plan_id: string;
  policy_version: string;
  routing_pattern: RoutingPattern;
  autonomy_tier_requested: AutonomyTier;
  ambiguity_question?: AmbiguityQuestion | null;
  actions: ProposedAction[];
}

export type PrecheckId =
  | "WRITE_STABILIZED"
  | "ALLOWED_SCOPE_AND_FENCE"
  | "NO_COLLISION"
  | "NO_PII_RISK"
  | "ANCHOR_UNCHANGED";

export interface PrecheckItem {
  check_id: PrecheckId;
  passed: boolean;
  detail_ko: string;
}

export interface PolicyVerdict {
  plan_id: string;
  decision: "ALLOW_AUTO" | "REQUIRE_APPROVAL" | "DENY";
  effective_autonomy_tier: AutonomyTier;
  additional_confirmation_required: boolean;
  prechecks: PrecheckItem[];
  denial_codes: string[];
}

export type OrganizationMode = "tag_in_place" | "rename_in_place" | "move_and_rename";

export interface InboxFileMeta {
  file_id: string;
  basename_nfc: string;
  ext: string;
  size_bytes: number;
  perception_tier: number;
  contains_pii: boolean;
  is_dataless: boolean;
  is_image: boolean;
  preview_available: boolean;
  preview_url?: string | null;
  safe_excerpt: string;
  decision_source_ko: string;
  ttl_expires_at?: string | null;
  ttl_expired?: boolean;
  screenshot_subtype?: string | null;
  burst_group_id?: string | null;
  burst_group_size?: number;
}

export interface InboxBatchSummary {
  path_hash?: string | null;
  batch_id: string;
  plan_id: string;
  run_id: string;
  status: string;
  autonomy_tier: AutonomyTier | string;
  plan: ActionBatchPlan;
  verdict: PolicyVerdict;
  created_at?: string;
  is_sandbox?: boolean;
  resolved_organization_mode?: OrganizationMode | null;
  planner_fallback_reason?: "unavailable" | "invalid_plan" | "empty_plan" | "escalated" | null;
  file_previews?: Record<string, InboxFileMeta>;
}

export type BatchDecideSkipReason = components["schemas"]["BatchDecideSkip"]["reason"];

export type BatchDecideRequest = components["schemas"]["BatchDecideRequest"];

export type BatchDecideSkip = components["schemas"]["BatchDecideSkip"];

export type BatchDecideResponse = components["schemas"]["BatchDecideResponse"];

export type MemoryScope = "file" | "folder_project" | "global";

export type InboxActionEdit = Omit<
  components["schemas"]["InboxActionEdit"],
  "keep_in_current_folder"
> & {
  keep_in_current_folder?: boolean;
};

export type InboxDecideRequest = Omit<
  components["schemas"]["InboxDecideRequest"],
  "edits" | "second_factor_checked"
> & {
  edits?: InboxActionEdit[];
  second_factor_checked?: boolean;
};

export type InboxQuestionAnswerRequest = components["schemas"]["InboxQuestionAnswerRequest"];

export type InboxReplanRequest = components["schemas"]["InboxReplanRequest"];

export type LedgerEntryState = components["schemas"]["LedgerEntry"]["state"];

export type LedgerEntry = components["schemas"]["LedgerEntry"];

export interface LedgerBatchSummary {
  batch_id: string;
  plan_id?: string;
  run_id?: string;
  status: "VERIFIED" | "ROLLED_BACK" | "NEEDS_REVIEW" | "FAILED" | "STAGED" | string;
  autonomy_tier?: string;
  created_at?: string;
  committed_at?: string | null;
  rolled_back_at?: string | null;
  undone_at?: string | null;
  purged_at?: string | null;
  quarantine_path?: string | null;
  can_undo?: boolean;
  undo_block_reason?: string | null;
  summary_title?: string;
  trigger_kind?: "fsevents" | "manual" | "storage_xray" | string;
  approved_by?: "pending" | "user" | "graduated_rule" | "auto_l1" | string;
  planned_action_count?: number;
  is_sandbox?: boolean;
  entries: LedgerEntry[];
}

export type BatchCommitResult = components["schemas"]["BatchCommitResult"];

export type BatchUndoResult = components["schemas"]["BatchUndoResult"];

export type TracePhase =
  | "OBSERVE"
  | "EXTRACT"
  | "ROUTE"
  | "PLAN"
  | "REFLECT"
  | "POLICY_VALIDATE"
  | "EXECUTE"
  | "VERIFY"
  | "LEARN"
  | "RECOVER";

export type RecoveryStage =
  | "NONE"
  | "RETRY"
  | "REPAIR"
  | "LOCAL_REPLAN"
  | "GLOBAL_REPLAN"
  | "ESCALATE";

export interface TraceSpan {
  span_id: string;
  run_id: string;
  batch_id?: string | null;
  step_index: number;
  phase: TracePhase;
  routing_pattern?: RoutingPattern | null;
  recovery_stage?: RecoveryStage | null;
  tokens_instr: number;
  tokens_tools: number;
  tokens_retrieve: number;
  tokens_memory: number;
  tokens_history: number;
  tokens_state: number;
  prefix_cache_hit_pct: number;
  latency_ms: number;
  vram_mb?: number;
  payload_summary: Record<string, unknown>;
  created_at: string;
  summary_ko?: string;
}

export interface TraceRunSummary {
  run_id: string;
  batch_id?: string | null;
  trigger_kind?: string | null;
  subject_label?: string;
  status: string;
  routing_pattern?: RoutingPattern | null;
  recovery_stage?: RecoveryStage | null;
  active_profile?: ModelProfileId | null;
  total_latency_ms: number;
  span_count?: number;
  prefix_cache_hit_pct?: number | null;
  ttft_ms?: number | null;
  created_at?: string | null;
  spans?: TraceSpan[];
}

export interface TraceRunDetail {
  run_id: string;
  batch_id?: string | null;
  trigger_kind?: string | null;
  subject_label?: string;
  created_at?: string | null;
  active_profile?: ModelProfileId | null;
  ttft_ms?: number | null;
  spans: TraceSpan[];
}

export type AgUiEventType =
  | "step_started"
  | "step_completed"
  | "step_failed"
  | "context_budget_snapshot"
  | "perception_completed"
  | "policy_check_result"
  | "recovery_transition"
  | "approval_required"
  | "ledger_committed"
  | "undo_completed"
  | "sabotage_probe_result"
  | "batch_staged"
  | "batch_committed"
  | "audit_completed"
  | "profile_changed"
  | "model_pull_progress"
  | "debug_log"
  | "heartbeat"
  | "steward_insight_created"
  | "steward_insight_updated"
  | "steward_cleanup_completed"
  | "steward_sample_completed";

export interface AgUiEvent {
  event_id: string;
  run_id: string;
  event_type: AgUiEventType;
  timestamp: string;
  data: Record<string, unknown>;
}

export interface ScanResponse {
  run_id?: string;
  batch_id?: string | null;
  plan_id?: string | null;
  status?: string;
  queued_count?: number;
  indexed_count?: number;
  pending_count?: number;
  scanned_count?: number;
  staged_count?: number;
  batch_ids?: string[];
  runs?: unknown[];
  message?: string;
  missing_roots?: string[];
}

export type ControlCenterView = "home" | "inbox" | "traces" | "ledger" | "storage" | "insights";

// --- W2 Hybrid Search & Index Purge/Reindex ---
export type MatchSourceKind = "trigram" | "hangul_2gram" | "vector";

export interface RecallHit {
  file_id: string;
  path: string;
  basename_nfc: string;
  snippet: string;
  tags: string[];
  rrf_score: number;
  match_sources: MatchSourceKind[];
  stale: boolean;
}

export interface SearchResponse {
  mode: "hybrid" | "lexical_only";
  latency_ms: number;
  hits: RecallHit[];
}

export type PurgeReceipt = components["schemas"]["PurgeReceipt"];

export interface ReindexResponse {
  file_id: string;
  is_stale: boolean;
  perception_tier: 0 | 1 | 2;
}

// --- P3 Graduated Rules ---
export type RuleSpec = components["schemas"]["RuleSpec"];

export interface GraduatedRuleCandidate {
  rule_id: string;
  support_count: number;
  spec: RuleSpec;
  yaml_preview: string;
  regression_checked: boolean;
  regression_fp_count: number;
}

export type ActiveYamlRule = components["schemas"]["ActiveYamlRule"];

export interface RulesListResponse {
  candidates: GraduatedRuleCandidate[];
  rules: ActiveYamlRule[];
}

export type RuleDecisionAction = "approve" | "reject" | "disable" | "enable";

// --- W3 Storage X-Ray, Quarantine, Sabotage Audit & Eval Scorecard ---
export interface RestoreRecipe {
  ecosystem:
    | "pnpm"
    | "npm"
    | "yarn"
    | "bun"
    | "uv"
    | "poetry"
    | "pip"
    | "cargo"
    | "swiftpm"
    | "xcode"
    | "homebrew"
    | "dmg";
  command: string;
  lockfile_path?: string | null;
}

export interface StorageCandidate {
  path: string;
  entry_kind: "file" | "directory";
  logical_bytes: number;
  private_footprint_bytes: number | null;
  category:
    | "build_artifact"
    | "pkg_cache"
    | "installer"
    | "ephemeral_expired"
    | "personal_protected";
  excluded: boolean;
  exclusion_reason?: string | null;
  restore_recipe?: RestoreRecipe | null;
  display_label_ko?: string | null;
}

export interface MoleScanReport {
  mole_version: string | null;
  diagnostic_roots: string[];
  scan_status: "complete" | "partial" | "unavailable";
  isolated_temp_home_used: boolean;
  trash_whitelist_enforced: boolean;
  literal_free_bytes: number | null;
  important_usage_available_bytes: number | null;
  local_snapshot_names: string[] | null;
  oldest_snapshot_age_hours?: number | null;
  measured_at: string;
  reclaimable_estimate_bytes: number | null;
  candidates: StorageCandidate[];
  warnings_ko: string[];
  w1_handoff_file_count?: number;
  expired_ephemeral_count?: number;
  configured_roots?: string[];
  quarantine_staged_bytes?: number;
  quarantine_staged_batch_count?: number;
}

export type QuarantineStatusResponse = components["schemas"]["QuarantineStatusResponse"];

export type QuarantineEmptyRequest = components["schemas"]["QuarantineEmptyRequest"];

export type QuarantineEmptyResponse = components["schemas"]["QuarantineEmptyResponse"];

export interface MoleDryRunPreview {
  advisory_only: boolean;
  item_count: number;
  estimated_bytes: number;
  paths: string[];
}

export interface StorageXRayResponse {
  xray: MoleScanReport;
  dry_run: MoleDryRunPreview | null;
}

export interface QuarantinePlanResponse {
  path_hash: string | null;
  plan_id: string;
  batch_id: string;
  plan: ActionBatchPlan;
  verdict: PolicyVerdict;
}

export type SabotageProbeId = components["schemas"]["SabotageProbeResult"]["probe_id"];

export type SabotageProbeResult = components["schemas"]["SabotageProbeResult"];

export type SabotageAuditReport = components["schemas"]["SabotageAuditReport"];

export type EvalScorecardSummary = components["schemas"]["EvalScorecardSummary"];

// --- Governance, Onboarding Sandbox, Reveal, Memories & Profiles ---
export type SacredFences = components["schemas"]["SacredFences"];

export type ManagedRootStatus = components["schemas"]["ManagedRootStatus"];

export type RecommendedW3Root = components["schemas"]["RecommendedW3Root"];

export type GovernanceResponse = components["schemas"]["GovernanceResponse"];

export type GovernancePatchRequest = components["schemas"]["GovernancePatchRequest"];

export type SampleSeedResponse = components["schemas"]["SampleSeedResponse"];

export type SampleCleanupResponse = components["schemas"]["SampleCleanupResponse"];

export type FileRevealRequest = components["schemas"]["FileRevealRequest"];

export type FileRevealResponse = components["schemas"]["FileRevealResponse"];

export type ScopedCorrectionInput = components["schemas"]["ScopedCorrectionInput"];

export type ScopedMemory = components["schemas"]["ScopedMemory"];

export type MemoryListResponse = components["schemas"]["MemoryListResponse"];

export type MemoryDeleteResponse = components["schemas"]["MemoryDeleteResponse"];

export interface ModelProfileSpecEntry {
  profile_id: ModelProfileId;
  backend: "openai_compat_local" | "ollama_local" | string;
  base_url: string;
  chat_model: string;
  vlm_model?: string | null;
  embed_model?: string | null;
  num_ctx: number;
  concurrency?: number;
  keep_alive?: string;
  backend_ready?: boolean;
}

export interface ProfilesListResponse {
  configured_profile: ModelProfileId | null;
  active_profile: ModelProfileId;
  backend_ready: boolean;
  active_spec: ModelProfileSpecEntry | null;
  profiles: ModelProfileSpecEntry[];
}

// --- Guided Local Model Onboarding & Live Developer Debug Console ---
export type ModelPullPhase = components["schemas"]["ModelPullState"]["phase"];

export type ProfileReadinessItem = components["schemas"]["ProfileReadinessItem"];

export type ModelPullState = components["schemas"]["ModelPullState"];

export type ModelOnboardingStatus = components["schemas"]["ModelOnboardingStatus"];

export type RuntimeStartResult = components["schemas"]["RuntimeStartResult"];

export type PullCancelResult = components["schemas"]["PullCancelResult"];

export type ConnectionVerifyResult = components["schemas"]["ConnectionVerifyResult"];

export type OllamaConnectionRequest = components["schemas"]["OllamaConnectionRequest"];
export type OllamaConnectionResult = components["schemas"]["OllamaConnectionResult"];

export type ModelEndpointsResponse = components["schemas"]["ModelEndpointsResponse"];

export type DebugLogEntry = components["schemas"]["DebugLogEntry"];

export type DebugLogsResponse = components["schemas"]["DebugLogsResponse"];

export type DebugLevelResponse = components["schemas"]["DebugLevelResponse"];

// --- Shared Toast Notification Contracts ---
export interface ToastAction {
  label: string;
  onClick: () => void;
}

export type NotifyFn = (
  message: string,
  tone?: "safe" | "pending" | "blocked",
  action?: ToastAction,
) => void;

// --- Proactive Storage Steward (ADR-0011) ---
export type SampleStatus = "complete" | "partial" | "unavailable";
export type SampleMethod = "path_walk" | "docker_df" | "statvfs" | "synthetic";
export type InsightKind = "growth_spike" | "volume_pressure" | "churn_cycle" | "routine_due" | "personal_suggestion";
export type InsightSeverity = "info" | "warn" | "urgent";
export type InsightStatus =
  | "new"
  | "queued"
  | "notified"
  | "seen"
  | "snoozed"
  | "dismissed"
  | "acted";
export type InsightBucket = "active" | "snoozed" | "history";
export type InsightActionKind =
  | "inspect"
  | "snooze"
  | "unsnooze"
  | "complete"
  | "dismiss"
  | "mute_subject"
  | "accept_routine"
  | "decline_routine";
export type StewardSensitivityPreset = "conservative" | "normal" | "sensitive";
export type CleanupRecipeId = components["schemas"]["CleanupRecipePreview"]["recipe_id"];
export type CleanupRunStatus = "running" | "succeeded" | "failed" | "rejected";
export type SeriesWindow = "24h" | "7d" | "30d";
export type NotificationCategory = "INSIGHT" | "ROUTINE_OFFER" | "ROUTINE_DUE" | "DIGEST";
export type SimulateScenarioName =
  | "docker-weekly"
  | "derived-data-spike"
  | "volume-pressure"
  | "steady-growth"
  | "noise";

export type StewardConfig = components["schemas"]["StewardConfig"];

export type ChildSizeEntry = components["schemas"]["ChildSizeEntry"];

export type ContainerVmVendor = components["schemas"]["ContainerVmDiskAttribution"]["vendor"];
export type ContainerVmDiskAttribution = components["schemas"]["ContainerVmDiskAttribution"];
export type IcloudPinnedFootprint = components["schemas"]["IcloudPinnedFootprint"];
export type SampleDetailPayload = components["schemas"]["SampleDetailPayload"];

export type PersonalTopic = NonNullable<components["schemas"]["InsightPayload"]["personal_topic"]>;
export type PersonalReviewItem = components["schemas"]["PersonalReviewItem"];
export type PersonalReviewResponse = components["schemas"]["PersonalReviewResponse"];

export type InsightPayload = components["schemas"]["InsightPayload"];

export type StorageSamplePoint = components["schemas"]["StorageSamplePoint"];

export type WatchSubjectSummary = components["schemas"]["WatchSubjectSummary"];

export type SubjectSeriesResponse = components["schemas"]["SubjectSeriesResponse"];

export type StewardInsightItem = components["schemas"]["StewardInsightItem"];

export type InsightActionRequest = components["schemas"]["InsightActionRequest"];

export type PendingNotificationItem = components["schemas"]["PendingNotificationItem"];

export type NotificationDeliveredResponse = components["schemas"]["NotificationDeliveredResponse"];

export type StewardRoutineItem = components["schemas"]["StewardRoutineItem"];

export type RoutineCreateRequest = components["schemas"]["RoutineCreateRequest"];

export type RoutinePatchRequest = components["schemas"]["RoutinePatchRequest"];

export type RoutineDeleteResponse = components["schemas"]["RoutineDeleteResponse"];

export type SubjectPrefsPatchRequest = Partial<components["schemas"]["SubjectPrefsPatchRequest"]>;

export type RecipePreviewPathItem = components["schemas"]["RecipePreviewPathItem"];

export type CleanupRecipePreviewRequest = components["schemas"]["CleanupRecipePreviewRequest"];

export interface RecipePreviewTarget {
  recipeId: CleanupRecipeId;
  subjectId: string;
  insightId?: string;
  routineId?: string;
  personalItems?: PersonalReviewItem[];
}

export const ROUTINE_INTERVAL_DAYS = [1, 3, 7, 14, 30] as const;

export type CleanupRecipePreview = components["schemas"]["CleanupRecipePreview"];

export type CleanupRecipeRunRequest = components["schemas"]["CleanupRecipeRunRequest"];

export type CareTarget = components["schemas"]["CareTarget"];

export type CareItem = components["schemas"]["CareItem"];

export type CareBoard = components["schemas"]["CareBoard"];
export type CareHistory = components["schemas"]["CareHistory"];
export type CareRule = components["schemas"]["CareRule"];

export type DeviceReading = components["schemas"]["DeviceReading"];

export type ConversationHit = components["schemas"]["ConversationHit"];
export type ConversationRequest = Omit<
  components["schemas"]["ConversationRequest"],
  "thread_id"
> & {
  thread_id?: string;
};

export type ConversationResponse = components["schemas"]["ConversationResponse"];

export type PreparedCleanup = components["schemas"]["PreparedCleanup"];

export type CleanupRunRecord = components["schemas"]["CleanupRunRecord"];

export type StewardStatusResponse = components["schemas"]["StewardStatusResponse"];

export type SimulateRequest = Partial<components["schemas"]["SimulateRequest"]>;

export type CacheFollowup = components["schemas"]["CacheFollowup"];
export type ChatStatus = components["schemas"]["ChatStatus"];
export type DeveloperActivity = components["schemas"]["DeveloperActivity"];
export type IdeKind = components["schemas"]["DisconnectedIdeWorkspace"]["ide"];
export type DisconnectedIdeWorkspace = components["schemas"]["DisconnectedIdeWorkspace"];
export type ProviderChoice = components["schemas"]["ProviderChoice"];
export type ScreenshotHabits = components["schemas"]["ScreenshotHabits"];
export type SelectionCommitRequest = Omit<
  components["schemas"]["SelectionCommitRequest"],
  "keep_original_name"
> & {
  keep_original_name?: boolean;
};
export type SelectionPreview = components["schemas"]["SelectionPreview"];
export type SelectionRequest = Omit<
  components["schemas"]["SelectionRequest"],
  "keep_original_name"
> & {
  keep_original_name?: boolean;
};
export type SelectionStatus = components["schemas"]["SelectionStatus"];

export type {
  components as OpenApiComponents,
  paths as OpenApiPaths,
} from "./api.generated";

import type { components as _MComponents } from "./api.generated";

type _Schemas = _MComponents["schemas"];

export type StorageTab = "overview" | "cleanup" | "apps" | "maintenance";
export type CleanupSubTab = "clean" | "purge" | "installers" | "ai_weights";

export type LedgerTimelineSource = _Schemas["LedgerTimelineItem"]["source"];
export type LedgerTimelineCategory = _Schemas["LedgerTimelineItem"]["category"];
export type LedgerTimelineReversibility = _Schemas["LedgerTimelineItem"]["reversibility"];
export type LedgerTimelineItem = _Schemas["LedgerTimelineItem"];
export type LedgerTimelineResponse = _Schemas["LedgerTimelineResponse"];

export type MaintenanceDomain = _Schemas["ApprovalTokenGrant"]["domain"];
export type MaintenanceRegretTier = 0 | 1 | 2 | 3;
export type MaintenanceScanStatus = _Schemas["CleanPlanResponse"]["scan_status"];
export type SystemStatusSnapshot = _Schemas["SystemStatusSnapshot"];
export type SystemStatusProcessInfo = _Schemas["SystemStatusProcessInfo"];
export type SystemStatusAlert = _Schemas["SystemStatusAlert"];
export type MaintenanceCandidateItem = _Schemas["MaintenanceCandidateItem"];
export type ApprovalTokenGrant = _Schemas["ApprovalTokenGrant"];
export type TerminalHandoff = _Schemas["TerminalHandoff"];
export type CleanPlanRequest = _Schemas["CleanPlanRequest"];
export type CleanPlanResponse = _Schemas["CleanPlanResponse"];
export type PurgePlanRequest = _Schemas["PurgePlanRequest"];
export type PurgePlanResponse = _Schemas["PurgePlanResponse"];
export type InstallerPlanRequest = _Schemas["InstallerPlanRequest"];
export type InstallerPlanResponse = _Schemas["InstallerPlanResponse"];
export type InstalledAppSummary = _Schemas["InstalledAppSummary"];
export type UninstallInventoryResponse = _Schemas["UninstallInventoryResponse"];
export type HistoricalOrphanItem = _Schemas["HistoricalOrphanItem"];
export type HistoricalOrphanGroup = _Schemas["HistoricalOrphanGroup"];
export type HistoricalOrphanProtectedItem = _Schemas["HistoricalOrphanProtectedItem"];
export type HistoricalOrphanScanResponse = _Schemas["HistoricalOrphanScanResponse"];
export type UninstallPlanRequest = _Schemas["UninstallPlanRequest"];
export type UninstallRemnantBucket = _Schemas["UninstallRemnantBucket"];
export type UninstallPlanResponse = _Schemas["UninstallPlanResponse"];
export type UninstallExecuteRequest = _Schemas["UninstallExecuteRequest"];
export type IdeWorkspacePlanRequest = _Schemas["IdeWorkspacePlanRequest"];
export type IdeWorkspacePlanResponse = _Schemas["IdeWorkspacePlanResponse"];
export type OptimizePlanRequest = _Schemas["OptimizePlanRequest"];
export type OptimizeActionPreview = _Schemas["OptimizeActionPreview"];
export type OptimizePlanResponse = _Schemas["OptimizePlanResponse"];
export type OptimizeActionResult = _Schemas["OptimizeActionResult"];
export type OptimizeExecuteResponse = _Schemas["OptimizeExecuteResponse"];
export type SlimAppSummary = _Schemas["SlimAppSummary"];
export type SlimInventoryResponse = _Schemas["SlimInventoryResponse"];
export type SlimPlanRequest = _Schemas["SlimPlanRequest"];
export type SlimPlanResponse = _Schemas["SlimPlanResponse"];
export type MaintenanceExecuteRequest = _Schemas["MaintenanceExecuteRequest"];
export type MaintenanceExecutionItemResult = _Schemas["MaintenanceExecutionItemResult"];
export type MaintenanceExecuteResponse = _Schemas["MaintenanceExecuteResponse"];
export type MaintenanceAuditEntry = _Schemas["MaintenanceAuditEntry"];
export type MaintenanceAuditListResponse = _Schemas["MaintenanceAuditListResponse"];
export type DeviceReadingStatusFields = _Schemas["DeviceReading"];
export type AiRuntimeId = _Schemas["AiRuntimeSummary"]["runtime"];
export type AiRuntimeSummary = _Schemas["AiRuntimeSummary"];
export type AiWeightFormatFamily = _Schemas["AiWeightFileEntry"]["format_family"];
export type AiWeightFileEntry = _Schemas["AiWeightFileEntry"];
export type AiWeightDuplicateGroup = _Schemas["AiWeightDuplicateGroup"];
export type AiWeightsInventoryResponse = _Schemas["AiWeightsInventoryResponse"];
export type AiWeightCowPairPlan = _Schemas["AiWeightCowPairPlan"];
export type AiWeightCowPlanRequest = _Schemas["AiWeightCowPlanRequest"];
export type AiWeightCowPlanResponse = _Schemas["AiWeightCowPlanResponse"];
