import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import type {
  ActiveYamlRule,
  AgUiEvent,
  AiWeightCowPlanRequest,
  AiWeightCowPlanResponse,
  AiWeightsInventoryResponse,
  ApiError,
  BatchCommitResult,
  BatchDecideRequest,
  BatchDecideResponse,
  BatchUndoResult,
  CacheFollowup,
  CareBoard,
  CareHistory,
  CareItem,
  CareRule,
  ChatStatus,
  CleanPlanRequest,
  CleanPlanResponse,
  CleanupRecipeId,
  CleanupRecipePreview,
  CleanupRecipePreviewRequest,
  CleanupRecipeRunRequest,
  CleanupRunRecord,
  ConnectionVerifyResult,
  ConversationRequest,
  ConversationResponse,
  DebugLevelResponse,
  DebugLogEntry,
  DebugLogLevel,
  DebugLogsResponse,
  DeveloperActivity,
  EvalScorecardSummary,
  FileRevealRequest,
  FileRevealResponse,
  GovernancePatchRequest,
  GovernanceResponse,
  HealthResponse,
  HistoricalOrphanScanResponse,
  IdeWorkspacePlanRequest,
  IdeWorkspacePlanResponse,
  InboxBatchSummary,
  InboxDecideRequest,
  InboxQuestionAnswerRequest,
  InboxReplanRequest,
  InsightActionRequest,
  InsightBucket,
  InsightStatus,
  InstallerPlanRequest,
  InstallerPlanResponse,
  LedgerBatchSummary,
  LedgerTimelineResponse,
  MaintenanceAuditListResponse,
  MaintenanceExecuteRequest,
  MaintenanceExecuteResponse,
  MemoryDeleteResponse,
  MemoryListResponse,
  ModelEndpointsResponse,
  ModelOnboardingStatus,
  ModelProfileId,
  ModelProfileSpecEntry,
  ModelPullState,
  NotificationDeliveredResponse,
  OllamaConnectionRequest,
  OllamaConnectionResult,
  OllamaInventory,
  OptimizeExecuteResponse,
  OptimizePlanRequest,
  OptimizePlanResponse,
  OrganizationMode,
  PendingNotificationItem,
  PersonalReviewResponse,
  PreparedCleanup,
  ProfileSelectPayload,
  ProfilesListResponse,
  ProviderChoice,
  PullCancelResult,
  PurgePlanRequest,
  PurgePlanResponse,
  PurgeReceipt,
  QuarantineEmptyRequest,
  QuarantineEmptyResponse,
  QuarantinePlanResponse,
  QuarantineStatusResponse,
  RecommendedW3Root,
  ReindexResponse,
  RoutineCreateRequest,
  RoutineDeleteResponse,
  RoutinePatchRequest,
  RuleDecisionAction,
  RulesListResponse,
  RuntimeStartResult,
  SabotageAuditReport,
  SampleCleanupResponse,
  SampleSeedResponse,
  ScanResponse,
  ScreenshotHabits,
  SearchResponse,
  SelectionCommitRequest,
  SelectionPreview,
  SelectionRequest,
  SelectionStatus,
  SeriesWindow,
  SimulateRequest,
  SlimInventoryResponse,
  SlimPlanRequest,
  SlimPlanResponse,
  StewardConfig,
  StewardInsightItem,
  StewardRoutineItem,
  StewardStatusResponse,
  StorageXRayResponse,
  SubjectPrefsPatchRequest,
  SubjectSeriesResponse,
  SystemStatusSnapshot,
  TraceRunDetail,
  TraceRunSummary,
  TraceSpan,
  UninstallExecuteRequest,
  UninstallInventoryResponse,
  UninstallPlanRequest,
  UninstallPlanResponse,
  WatchSubjectSummary,
} from "./types";

export interface ReadRequestOptions {
  signal?: AbortSignal;
}

function withSignal(opts?: ReadRequestOptions): RequestInit | undefined {
  return opts?.signal ? { signal: opts.signal } : undefined;
}

const MUTATING_METHODS = new Set(["POST", "PATCH", "PUT", "DELETE"]);

export class DahriApiError extends Error {
  public readonly status: number;
  public readonly apiError: ApiError;

  constructor(status: number, apiError: ApiError) {
    super(apiError.message);
    this.name = "DahriApiError";
    this.status = status;
    this.apiError = apiError;
  }
}

function parseApiError(status: number, body: unknown): ApiError {
  if (body && typeof body === "object") {
    const record = body as Record<string, unknown>;
    const candidate =
      record.error && typeof record.error === "object"
        ? (record.error as Record<string, unknown>)
        : record.detail && typeof record.detail === "object"
          ? (record.detail as Record<string, unknown>)
          : record;
    if (typeof candidate.code === "string" && typeof candidate.message === "string") {
      return {
        type: (candidate.type as ApiError["type"]) ?? "internal_error",
        code: candidate.code as ApiError["code"],
        message: candidate.message,
        param: typeof candidate.param === "string" ? candidate.param : null,
        retryable: Boolean(candidate.retryable),
        fix_hint:
          typeof candidate.fix_hint === "string"
            ? candidate.fix_hint
            : "앱 상태와 정리 내역을 확인한 뒤 다시 시도해 주세요.",
        doc_url: typeof candidate.doc_url === "string" ? candidate.doc_url : "",
        details:
          candidate.details && typeof candidate.details === "object"
            ? (candidate.details as Record<string, unknown>)
            : {},
      };
    }
  }
  return {
    type: status === 401 || status === 403 ? "auth_error" : "internal_error",
    code:
      status === 401
        ? "E_UNAUTHORIZED"
        : status === 403
          ? "E_CSRF_OR_ORIGIN_FORBIDDEN"
          : status === 503
            ? "E_LOCAL_INFERENCE_UNAVAILABLE"
            : "E_INTERNAL",
    message: "잠시 오류가 생겨 요청을 마치지 못했어요.",
    param: null,
    retryable: status >= 500,
    fix_hint: "따리가 실행 중인지 확인하고 화면을 새로고침해 주세요.",
    doc_url: "docs/TROUBLESHOOTING.md",
    details: { http_status: status },
  };
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const method = (options.method ?? "GET").toUpperCase();
  const headers = new Headers(options.headers ?? {});

  if (MUTATING_METHODS.has(method)) {
    headers.set("X-Dahri-CSRF", "1");
    if (options.body !== undefined && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
  }

  const response = await fetch(path, {
    ...options,
    method,
    credentials: "include",
    headers,
  });

  if (!response.ok) {
    let parsed: unknown = null;
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
    throw new DahriApiError(response.status, parseApiError(response.status, parsed));
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

// Count only requests that actually ask to apply a change. Switching views
// must not stop the indicator or let one request hide another.
let pendingCleanups = 0;
let cleanupTimer: number | undefined;
const cleanupListeners = new Set<() => void>();
function subscribeCleanup(listener: () => void) {
  cleanupListeners.add(listener);
  return () => cleanupListeners.delete(listener);
}
export function useCleanupActivity() {
  return useSyncExternalStore(subscribeCleanup, () => pendingCleanups > 0 && cleanupTimer === undefined);
}

async function cleanupRequest<T>(path: string, options: RequestInit, applying = true): Promise<T> {
  if (!applying) return apiRequest<T>(path, options);
  // Fast local tag changes can finish in a single frame. Delay only the
  // shared sidebar/menu indicator, never the request or its result.
  if (++pendingCleanups === 1) {
    cleanupTimer = window.setTimeout(() => {
      cleanupTimer = undefined;
      cleanupListeners.forEach(notify => notify());
    }, 120);
  }
  try {
    return await apiRequest<T>(path, options);
  } finally {
    if (--pendingCleanups === 0) {
      window.clearTimeout(cleanupTimer);
      cleanupTimer = undefined;
      cleanupListeners.forEach(notify => notify());
    }
  }
}

function unwrapArray<T>(payload: unknown, keys: string[]): T[] {
  if (Array.isArray(payload)) {
    return payload as T[];
  }
  if (payload && typeof payload === "object") {
    const rec = payload as Record<string, unknown>;
    for (const key of keys) {
      if (Array.isArray(rec[key])) {
        return rec[key] as T[];
      }
    }
  }
  return [];
}

function normalizeGovernance(raw: unknown): GovernanceResponse {
  const rec = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const rawFences =
    rec.sacred_fences && typeof rec.sacred_fences === "object"
      ? (rec.sacred_fences as Record<string, unknown>)
      : {};
  const softDefault = Boolean(rec.soft_organize_default);
  const rawMode = rec.organization_mode;
  const organizationMode: OrganizationMode =
    rawMode === "tag_in_place" ||
    rawMode === "rename_in_place" ||
    rawMode === "move_and_rename"
      ? rawMode
      : softDefault
        ? "tag_in_place"
        : "move_and_rename";
  const rawRootModes =
    rec.root_organization_modes && typeof rec.root_organization_modes === "object"
      ? (rec.root_organization_modes as Record<string, unknown>)
      : {};
  const rootOrganizationModes: Record<string, OrganizationMode> = {};
  for (const [key, val] of Object.entries(rawRootModes)) {
    if (val === "tag_in_place" || val === "rename_in_place" || val === "move_and_rename") {
      rootOrganizationModes[key] = val;
    }
  }
  return {
    w1_managed_roots: Array.isArray(rec.w1_managed_roots) ? rec.w1_managed_roots : [],
    canonical_destinations:
      rec.canonical_destinations && typeof rec.canonical_destinations === "object"
        ? (rec.canonical_destinations as Record<string, string>)
        : {},
    sacred_fences: {
      blocked_prefixes: Array.isArray(rawFences.blocked_prefixes)
        ? (rawFences.blocked_prefixes as string[])
        : [],
      blocked_path_segments: Array.isArray(rawFences.blocked_path_segments)
        ? (rawFences.blocked_path_segments as string[])
        : [],
      workspace_marker_files: Array.isArray(rawFences.workspace_marker_files)
        ? (rawFences.workspace_marker_files as string[])
        : [],
      secret_filename_globs: Array.isArray(rawFences.secret_filename_globs)
        ? (rawFences.secret_filename_globs as string[])
        : [],
    },
    soft_organize_default: softDefault,
    organization_mode: organizationMode,
    root_organization_modes: rootOrganizationModes,
    w3_diagnostic_roots: Array.isArray(rec.w3_diagnostic_roots) ? rec.w3_diagnostic_roots : [],
    recommended_w3_roots: Array.isArray(rec.recommended_w3_roots)
      ? (rec.recommended_w3_roots as RecommendedW3Root[])
      : [],
    detected_screenshot_dir:
      typeof rec.detected_screenshot_dir === "string" ? rec.detected_screenshot_dir : null,
    screenshot_dir_managed: Boolean(rec.screenshot_dir_managed),
    screenshot_dir_blocked_reason:
      typeof rec.screenshot_dir_blocked_reason === "string"
        ? rec.screenshot_dir_blocked_reason
        : null,
    onboarding_completed: Boolean(rec.onboarding_completed),
    zero_egress_active: rec.zero_egress_active === undefined ? true : Boolean(rec.zero_egress_active),
    sample_inbox_path: typeof rec.sample_inbox_path === "string" ? rec.sample_inbox_path : "",
    sample_seeded: Boolean(rec.sample_seeded),
  };
}

function normalizeProfiles(raw: unknown): ProfilesListResponse {
  const rec = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  return {
    configured_profile:
      typeof rec.configured_profile === "string"
        ? (rec.configured_profile as ModelProfileId)
        : null,
    active_profile:
      typeof rec.active_profile === "string"
        ? (rec.active_profile as ModelProfileId)
        : "workstation-qwen38-q4",
    backend_ready: Boolean(rec.backend_ready),
    active_spec:
      rec.active_spec && typeof rec.active_spec === "object"
        ? (rec.active_spec as ModelProfileSpecEntry)
        : null,
    profiles: Array.isArray(rec.profiles) ? (rec.profiles as ModelProfileSpecEntry[]) : [],
  };
}

export const dahriApi = {
  getHealth(opts?: ReadRequestOptions): Promise<HealthResponse> {
    return apiRequest<HealthResponse>("/api/v1/health", withSignal(opts));
  },

  async getProfiles(opts?: ReadRequestOptions): Promise<ProfilesListResponse> {
    const raw = await apiRequest<unknown>("/api/v1/profiles", withSignal(opts));
    return normalizeProfiles(raw);
  },

  selectProfile(payload: ProfileSelectPayload): Promise<{
    configured_profile: ModelProfileId | null;
    active_profile: ModelProfileId;
    backend_ready?: boolean;
    active_spec: {
      profile_id: ModelProfileId;
      backend: string;
      chat_model: string;
      num_ctx: number;
    };
    profiles?: ModelProfileSpecEntry[];
  }> {
    return apiRequest("/api/v1/profiles/select", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  triggerScan(
    rootPath?: string,
    organizationMode?: OrganizationMode,
  ): Promise<ScanResponse> {
    const body: Record<string, unknown> = {};
    if (rootPath) {
      body.roots = [rootPath];
    }
    if (organizationMode) {
      body.organization_mode = organizationMode;
    }
    return apiRequest<ScanResponse>("/api/v1/scan", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  triggerScanPaths(
    paths: string[],
    organizationMode?: OrganizationMode,
  ): Promise<ScanResponse> {
    const body: Record<string, unknown> = { paths };
    if (organizationMode) {
      body.organization_mode = organizationMode;
    }
    return apiRequest<ScanResponse>("/api/v1/scan", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  getScanCandidates(
    roots: string[],
    opts?: ReadRequestOptions,
  ): Promise<string[]> {
    return apiRequest<string[]>("/api/v1/scan/candidates", {
      method: "POST",
      body: JSON.stringify({ roots }),
      ...(opts?.signal ? { signal: opts.signal } : {}),
    });
  },

  async getInbox(opts?: ReadRequestOptions): Promise<InboxBatchSummary[]> {
    const raw = await apiRequest<unknown>("/api/v1/inbox", withSignal(opts));
    return unwrapArray<InboxBatchSummary>(raw, ["items", "batches", "inbox"]);
  },

  decideInbox(
    planId: string,
    payload: InboxDecideRequest,
  ): Promise<BatchCommitResult | InboxBatchSummary> {
    return cleanupRequest<BatchCommitResult | InboxBatchSummary>(
      `/api/v1/inbox/${encodeURIComponent(planId)}/decide`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      payload.decision === "approve",
    );
  },

  async batchDecideInbox(payload: BatchDecideRequest): Promise<BatchDecideResponse> {
    const raw = await cleanupRequest<unknown>("/api/v1/inbox/batch-decide", {
      method: "POST",
      body: JSON.stringify(payload),
    }, payload.decision === "approve");
    const rec = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
    return {
      decision: rec.decision === "reject" ? "reject" : payload.decision,
      processed_count: typeof rec.processed_count === "number" ? rec.processed_count : 0,
      committed_count: typeof rec.committed_count === "number" ? rec.committed_count : 0,
      skipped: Array.isArray(rec.skipped) ? (rec.skipped as BatchDecideResponse["skipped"]) : [],
      results: Array.isArray(rec.results) ? (rec.results as Record<string, unknown>[]) : [],
    };
  },

  answerQuestion(
    planId: string,
    payload: InboxQuestionAnswerRequest,
  ): Promise<InboxBatchSummary> {
    return apiRequest<InboxBatchSummary>(
      `/api/v1/inbox/${encodeURIComponent(planId)}/question`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  replanInbox(
    planId: string,
    payload: InboxReplanRequest = {},
  ): Promise<InboxBatchSummary> {
    return apiRequest<InboxBatchSummary>(
      `/api/v1/inbox/${encodeURIComponent(planId)}/replan`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  async getLedger(scope?: "all" | "executed", opts?: ReadRequestOptions): Promise<LedgerBatchSummary[]> {
    const qs = scope ? `?scope=${encodeURIComponent(scope)}` : "";
    const raw = await apiRequest<unknown>(`/api/v1/ledger${qs}`, withSignal(opts));
    return unwrapArray<LedgerBatchSummary>(raw, ["batches", "items", "ledger"]);
  },

  getLedgerTimeline(limit = 50, opts?: ReadRequestOptions): Promise<LedgerTimelineResponse> {
    return apiRequest<LedgerTimelineResponse>(
      `/api/v1/ledger/timeline?limit=${encodeURIComponent(String(limit))}`,
      withSignal(opts),
    );
  },

  undoBatch(batchId: string): Promise<BatchUndoResult> {
    return apiRequest<BatchUndoResult>(
      `/api/v1/ledger/${encodeURIComponent(batchId)}/undo`,
      {
        method: "POST",
        body: JSON.stringify({}),
      },
    );
  },

  async getTraces(limit = 24, opts?: ReadRequestOptions): Promise<TraceRunSummary[]> {
    const raw = await apiRequest<unknown>(`/api/v1/traces?limit=${limit}`, withSignal(opts));
    return unwrapArray<TraceRunSummary>(raw, ["runs", "traces", "items"]);
  },

  async getTraceDetail(traceId: string, opts?: ReadRequestOptions): Promise<TraceRunDetail> {
    const raw = await apiRequest<unknown>(
      `/api/v1/traces/${encodeURIComponent(traceId)}`,
      withSignal(opts),
    );
    if (Array.isArray(raw)) {
      return {
        run_id: traceId,
        spans: raw as TraceSpan[],
      };
    }
    const obj = (raw ?? {}) as Record<string, unknown>;
    const spans = Array.isArray(obj.spans) ? (obj.spans as TraceSpan[]) : [];
    const activeProfile =
      typeof obj.active_profile === "string"
        ? (obj.active_profile as ModelProfileId)
        : undefined;
    const ttft =
      typeof obj.ttft_ms === "number" ? obj.ttft_ms : undefined;
    return {
      run_id: typeof obj.run_id === "string" ? obj.run_id : traceId,
      batch_id: typeof obj.batch_id === "string" ? obj.batch_id : null,
      trigger_kind: typeof obj.trigger_kind === "string" ? obj.trigger_kind : null,
      subject_label: typeof obj.subject_label === "string" ? obj.subject_label : undefined,
      created_at: typeof obj.created_at === "string" ? obj.created_at : null,
      active_profile: activeProfile,
      ttft_ms: ttft,
      spans,
    };
  },

  // --- W2 Hybrid Search & Index Management ---
  searchFiles(query: string, limit = 10, opts?: ReadRequestOptions): Promise<SearchResponse> {
    const params = new URLSearchParams({ q: query, limit: String(limit) });
    return apiRequest<SearchResponse>(`/api/v1/search?${params.toString()}`, withSignal(opts));
  },

  purgeIndexedFile(fileId: string): Promise<PurgeReceipt> {
    return apiRequest<PurgeReceipt>(
      `/api/v1/index/${encodeURIComponent(fileId)}`,
      { method: "DELETE" },
    );
  },

  reindexFile(fileId: string, forceUnpurge = false): Promise<ReindexResponse> {
    return apiRequest<ReindexResponse>(
      `/api/v1/index/${encodeURIComponent(fileId)}/reindex`,
      {
        method: "POST",
        body: JSON.stringify({ force_unpurge: forceUnpurge }),
      },
    );
  },

  // --- P3 Graduated Rules ---
  getRules(
    status?: "ACTIVE" | "DISABLED" | "REJECTED",
    opts?: ReadRequestOptions,
  ): Promise<RulesListResponse> {
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    return apiRequest<RulesListResponse>(`/api/v1/rules${qs}`, withSignal(opts));
  },

  decideRule(ruleId: string, action: RuleDecisionAction): Promise<ActiveYamlRule> {
    return apiRequest<ActiveYamlRule>(
      `/api/v1/rules/${encodeURIComponent(ruleId)}`,
      {
        method: "PATCH",
        body: JSON.stringify({ action }),
      },
    );
  },

  // --- W3 Storage X-Ray, L3 Quarantine, 5/5 Sabotage Audit & Eval Scorecard ---
  async getStorageXRay(opts?: ReadRequestOptions): Promise<StorageXRayResponse | null> {
    try {
      const resp = await apiRequest<StorageXRayResponse | { xray?: null; dry_run?: null }>(
        "/api/v1/storage/xray",
        withSignal(opts),
      );
      if (!resp || !resp.xray) {
        return null;
      }
      return resp as StorageXRayResponse;
    } catch (err) {
      if (err instanceof DahriApiError && err.status === 404) {
        return null;
      }
      throw err;
    }
  },

  refreshStorageXRay(readingId?: string): Promise<StorageXRayResponse> {
    const scope = readingId ? "?reading_id=" + encodeURIComponent(readingId) : "";
    return apiRequest<StorageXRayResponse>("/api/v1/storage/xray/refresh" + scope, {
      method: "POST",
      body: JSON.stringify({}),
    });
  },

  createQuarantinePlan(
    candidatePaths: string[],
    reasonNote?: string,
  ): Promise<QuarantinePlanResponse> {
    return apiRequest<QuarantinePlanResponse>("/api/v1/storage/quarantine-plan", {
      method: "POST",
      body: JSON.stringify({
        candidate_paths: candidatePaths,
        reason_note: reasonNote ?? null,
      }),
    });
  },

  getQuarantineStatus(opts?: ReadRequestOptions): Promise<QuarantineStatusResponse> {
    return apiRequest<QuarantineStatusResponse>("/api/v1/storage/quarantine/status", withSignal(opts));
  },

  emptyQuarantine(req: QuarantineEmptyRequest): Promise<QuarantineEmptyResponse> {
    return apiRequest<QuarantineEmptyResponse>("/api/v1/storage/quarantine/empty", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  runSabotageAudit(): Promise<SabotageAuditReport> {
    return apiRequest<SabotageAuditReport>("/api/v1/audit/sabotage", {
      method: "POST",
      body: JSON.stringify({}),
    });
  },

  getEvalScorecard(
    split: "dev-20" | "holdout-40" = "holdout-40",
    opts?: ReadRequestOptions,
  ): Promise<EvalScorecardSummary> {
    return apiRequest<EvalScorecardSummary>(
      `/api/v1/eval/scorecard?split=${encodeURIComponent(split)}`,
      withSignal(opts),
    );
  },

  // --- Governance, Onboarding Sandbox, Reveal & Episodic Memories ---
  async getGovernance(opts?: ReadRequestOptions): Promise<GovernanceResponse> {
    const raw = await apiRequest<unknown>("/api/v1/governance", withSignal(opts));
    return normalizeGovernance(raw);
  },

  async patchGovernance(payload: GovernancePatchRequest): Promise<GovernanceResponse> {
    const raw = await apiRequest<unknown>("/api/v1/governance", {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
    return normalizeGovernance(raw);
  },

  seedOnboardingSamples(): Promise<SampleSeedResponse> {
    return apiRequest<SampleSeedResponse>("/api/v1/onboarding/sample-seed", {
      method: "POST",
      body: JSON.stringify({}),
    });
  },

  cleanupOnboardingSamples(): Promise<SampleCleanupResponse> {
    return apiRequest<SampleCleanupResponse>("/api/v1/onboarding/sample-seed", {
      method: "DELETE",
    });
  },

  async getMemories(opts?: ReadRequestOptions): Promise<MemoryListResponse> {
    const raw = await apiRequest<unknown>("/api/v1/memories", withSignal(opts));
    const rec = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
    return {
      memories: Array.isArray(rec.memories) ? (rec.memories as MemoryListResponse["memories"]) : [],
    };
  },

  deleteMemory(memoryId: string): Promise<MemoryDeleteResponse> {
    return apiRequest<MemoryDeleteResponse>(
      `/api/v1/memories/${encodeURIComponent(memoryId)}`,
      { method: "DELETE" },
    );
  },

  revealFile(payload: FileRevealRequest): Promise<FileRevealResponse> {
    return apiRequest<FileRevealResponse>("/api/v1/files/reveal", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  // --- Guided Local Model Provisioning & Live Developer Debug Logs ---
  getModelsStatus(opts?: ReadRequestOptions): Promise<ModelOnboardingStatus> {
    return apiRequest<ModelOnboardingStatus>("/api/v1/models/status", withSignal(opts));
  },

  startLocalRuntime(runtime: "ollama" = "ollama"): Promise<RuntimeStartResult> {
    return apiRequest<RuntimeStartResult>("/api/v1/models/runtime/start", {
      method: "POST",
      body: JSON.stringify({ runtime }),
    });
  },

  pullLocalModel(payload: {
    model: string;
    additional_models?: string[];
    conversation_pack?: boolean;
  }): Promise<ModelPullState> {
    return apiRequest<ModelPullState>("/api/v1/models/pull", {
      method: "POST",
      body: JSON.stringify({
        model: payload.model,
        conversation_pack: payload.conversation_pack,
        additional_models: payload.additional_models ?? [],
      }),
    });
  },

  cancelModelPull(startedAt: string): Promise<PullCancelResult> {
    return apiRequest<PullCancelResult>("/api/v1/models/pull/cancel", {
      method: "POST",
      body: JSON.stringify({ started_at: startedAt }),
    });
  },

  inspectOllama(baseUrl: string): Promise<OllamaInventory> {
    return apiRequest("/api/v1/models/ollama/inspect", {
      method: "POST",
      body: JSON.stringify({ base_url: baseUrl }),
    });
  },

  verifyModelConnection(
    profileId?: ModelProfileId | null,
    capability: "chat" | "embed" = "chat",
  ): Promise<ConnectionVerifyResult> {
    return apiRequest<ConnectionVerifyResult>("/api/v1/models/verify", {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, capability }),
    });
  },

  checkOllama(payload: OllamaConnectionRequest): Promise<OllamaConnectionResult> {
    return apiRequest<OllamaConnectionResult>("/api/v1/models/ollama", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  updateModelEndpoints(payload: {
    omlx_base_url?: string | null;
    ollama_base_url?: string | null;
  }): Promise<ModelEndpointsResponse> {
    return apiRequest<ModelEndpointsResponse>("/api/v1/models/endpoints", {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  async getDebugLogs(
    params?: {
      limit?: number;
      level?: DebugLogLevel | string;
      subsystem?: string;
      since_seq?: number;
    },
    opts?: ReadRequestOptions,
  ): Promise<DebugLogsResponse> {
    const qs = new URLSearchParams();
    if (params?.limit !== undefined) qs.set("limit", String(params.limit));
    if (params?.level) qs.set("level", params.level);
    if (params?.subsystem) qs.set("subsystem", params.subsystem);
    if (params?.since_seq !== undefined) qs.set("since_seq", String(params.since_seq));
    const query = qs.toString();
    const raw = await apiRequest<unknown>(
      `/api/v1/debug/logs${query ? `?${query}` : ""}`,
      withSignal(opts),
    );
    const rec = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
    const validLevels = new Set<DebugLogLevel>(["DEBUG", "INFO", "WARNING", "ERROR"]);
    const level =
      typeof rec.level === "string" && validLevels.has(rec.level as DebugLogLevel)
        ? (rec.level as DebugLogLevel)
        : "INFO";
    return {
      level,
      log_path: typeof rec.log_path === "string" ? rec.log_path : "",
      total_in_ring: typeof rec.total_in_ring === "number" ? rec.total_in_ring : 0,
      entries: Array.isArray(rec.entries) ? (rec.entries as DebugLogEntry[]) : [],
    };
  },

  setDebugLevel(level: DebugLogLevel): Promise<DebugLevelResponse> {
    return apiRequest<DebugLevelResponse>("/api/v1/debug/level", {
      method: "POST",
      body: JSON.stringify({ level }),
    });
  },

  // --- Proactive Storage Steward (ADR-0011) ---
  getStewardStatus(opts?: ReadRequestOptions): Promise<StewardStatusResponse> {
    return apiRequest<StewardStatusResponse>("/api/v1/steward/status", withSignal(opts));
  },

  async listStewardSubjects(opts?: ReadRequestOptions): Promise<WatchSubjectSummary[]> {
    const raw = await apiRequest<unknown>("/api/v1/steward/subjects", withSignal(opts));
    return unwrapArray<WatchSubjectSummary>(raw, ["subjects", "items"]);
  },

  patchStewardSubjectPrefs(
    subjectId: string,
    payload: SubjectPrefsPatchRequest,
  ): Promise<WatchSubjectSummary> {
    return apiRequest<WatchSubjectSummary>(
      `/api/v1/steward/subjects/${encodeURIComponent(subjectId)}/prefs`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      },
    );
  },

  getStewardSubjectSeries(
    subjectId: string,
    window: SeriesWindow = "7d",
    syntheticOrOptions?: boolean | { syntheticOnly?: boolean; signal?: AbortSignal },
    opts?: ReadRequestOptions,
  ): Promise<SubjectSeriesResponse> {
    const syntheticOnly =
      typeof syntheticOrOptions === "boolean"
        ? syntheticOrOptions
        : syntheticOrOptions?.syntheticOnly;
    const signal =
      opts?.signal ??
      (typeof syntheticOrOptions === "object" ? syntheticOrOptions.signal : undefined);
    return apiRequest<SubjectSeriesResponse>(
      `/api/v1/steward/subjects/${encodeURIComponent(subjectId)}/series?window=${encodeURIComponent(window)}${syntheticOnly === undefined ? "" : `&synthetic_only=${syntheticOnly}`}`,
      signal ? { signal } : undefined,
    );
  },

  async listStewardInsights(
    params?: {
      id?: string;
      bucket?: InsightBucket;
      status?: InsightStatus;
      limit?: number;
    },
    opts?: ReadRequestOptions,
  ): Promise<StewardInsightItem[]> {
    const qs = new URLSearchParams();
    if (params?.id) qs.set("id", params.id);
    if (params?.bucket) qs.set("bucket", params.bucket);
    if (params?.status) qs.set("status", params.status);
    if (params?.limit !== undefined) qs.set("limit", String(params.limit));
    const query = qs.toString();
    const raw = await apiRequest<unknown>(
      `/api/v1/steward/insights${query ? `?${query}` : ""}`,
      withSignal(opts),
    );
    return unwrapArray<StewardInsightItem>(raw, ["insights", "items"]);
  },

  getCare(opts?: ReadRequestOptions): Promise<CareBoard> {
    return apiRequest("/api/v1/care", withSignal(opts));
  },

  getCareHistory(before?: string, opts?: ReadRequestOptions): Promise<CareHistory> {
    return apiRequest(
      `/api/v1/care/history${before ? "?before=" + encodeURIComponent(before) : ""}`,
      withSignal(opts),
    );
  },

  checkCare(): Promise<CareBoard> {
    return apiRequest("/api/v1/care/check", { method: "POST" });
  },

  stopCareRule(id: string): Promise<void> {
    return apiRequest(`/api/v1/care/rules/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  getCareItem(
    id: string,
    scope?: { threadId?: string; readingId?: string },
    opts?: ReadRequestOptions,
  ): Promise<CareItem> {
    const qs = new URLSearchParams();
    if (scope?.threadId) qs.set("thread_id", scope.threadId);
    if (scope?.readingId) qs.set("reading_id", scope.readingId);
    const query = qs.toString();
    return apiRequest(
      `/api/v1/care/items/${encodeURIComponent(id)}${query ? `?${query}` : ""}`,
      withSignal(opts),
    );
  },

  reviseCareItem(id: string, order: NonNullable<CareItem["naming_order"]>, remember: boolean): Promise<CareItem> {
    return apiRequest(`/api/v1/care/items/${encodeURIComponent(id)}/revise`, {
      method: "POST", body: JSON.stringify({ order, remember }),
    });
  },

  decideCareItem(
    id: string,
    decision: "accept" | "skip",
    scope?: { threadId?: string; readingId?: string },
    selectedKeys?: string[],
  ): Promise<CareItem> {
    const body: Record<string, string | string[]> = { decision };
    if (selectedKeys) body.selected_keys = selectedKeys;
    if (scope?.threadId) body.thread_id = scope.threadId;
    if (scope?.readingId) body.reading_id = scope.readingId;
    return cleanupRequest<CareItem>(`/api/v1/care/items/${encodeURIComponent(id)}/decide`, {
      method: "POST", body: JSON.stringify(body),
    }, decision === "accept");
  },

  repeatCareItem(id: string, days: CareRule["days"], mode: CareRule["mode"]): Promise<CareRule> {
    return apiRequest(`/api/v1/care/items/${encodeURIComponent(id)}/repeat`, {
      method: "POST", body: JSON.stringify({ days, mode }),
    });
  },

  prepareCleanup(insightId: string): Promise<PreparedCleanup | null> {
    return apiRequest(`/api/v1/steward/insights/${encodeURIComponent(insightId)}/prepare`, { method: "POST" });
  },

  cleanupResult(runId: string): Promise<CleanupRunRecord | null> {
    return apiRequest(`/api/v1/steward/cleanup-runs/${encodeURIComponent(runId)}`);
  },

  getStewardPersonalReview(insightId: string, opts?: ReadRequestOptions): Promise<PersonalReviewResponse> {
    return apiRequest<PersonalReviewResponse>(
      `/api/v1/steward/insights/${encodeURIComponent(insightId)}/review`,
      withSignal(opts),
    );
  },

  revealStewardPersonalItem(insightId: string, key: string): Promise<FileRevealResponse> {
    return apiRequest<FileRevealResponse>(
      `/api/v1/steward/insights/${encodeURIComponent(insightId)}/reveal/${encodeURIComponent(key)}`,
      { method: "POST" },
    );
  },

  applyStewardInsightAction(
    insightId: string,
    payload: InsightActionRequest,
  ): Promise<StewardInsightItem> {
    return apiRequest<StewardInsightItem>(
      `/api/v1/steward/insights/${encodeURIComponent(insightId)}/action`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  listPendingStewardNotifications(opts?: ReadRequestOptions): Promise<PendingNotificationItem[]> {
    return apiRequest<unknown>("/api/v1/steward/notifications/pending", withSignal(opts)).then(
      (raw) => unwrapArray<PendingNotificationItem>(raw, ["notifications", "items"]),
    );
  },

  markStewardNotificationDelivered(
    notificationId: string,
  ): Promise<NotificationDeliveredResponse> {
    return apiRequest<NotificationDeliveredResponse>(
      `/api/v1/steward/notifications/${encodeURIComponent(notificationId)}/delivered`,
      {
        method: "POST",
        body: JSON.stringify({}),
      },
    );
  },

  async listStewardRoutines(opts?: ReadRequestOptions): Promise<StewardRoutineItem[]> {
    const raw = await apiRequest<unknown>("/api/v1/steward/routines", withSignal(opts));
    return unwrapArray<StewardRoutineItem>(raw, ["routines", "items"]);
  },

  createStewardRoutine(payload: RoutineCreateRequest): Promise<StewardRoutineItem> {
    return apiRequest<StewardRoutineItem>("/api/v1/steward/routines", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  patchStewardRoutine(
    routineId: string,
    payload: RoutinePatchRequest,
  ): Promise<StewardRoutineItem> {
    return apiRequest<StewardRoutineItem>(
      `/api/v1/steward/routines/${encodeURIComponent(routineId)}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      },
    );
  },

  deleteStewardRoutine(routineId: string): Promise<RoutineDeleteResponse> {
    return apiRequest<RoutineDeleteResponse>(
      `/api/v1/steward/routines/${encodeURIComponent(routineId)}`,
      { method: "DELETE" },
    );
  },

  previewStewardRecipe(
    recipeId: CleanupRecipeId | string,
    payload?: CleanupRecipePreviewRequest,
  ): Promise<CleanupRecipePreview> {
    return apiRequest<CleanupRecipePreview>(
      `/api/v1/steward/recipes/${encodeURIComponent(recipeId)}/preview`,
      {
        method: "POST",
        body: JSON.stringify(payload ?? {}),
      },
    );
  },

  runStewardRecipe(
    recipeId: CleanupRecipeId | string,
    payload: CleanupRecipeRunRequest,
  ): Promise<CleanupRunRecord> {
    return cleanupRequest<CleanupRunRecord>(
      `/api/v1/steward/recipes/${encodeURIComponent(recipeId)}/run`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  triggerStewardSampleNow(): Promise<StewardStatusResponse> {
    return apiRequest<StewardStatusResponse>("/api/v1/steward/sample-now", {
      method: "POST",
      body: JSON.stringify({}),
    });
  },

  simulateSteward(payload: SimulateRequest): Promise<StewardStatusResponse> {
    return apiRequest<StewardStatusResponse>("/api/v1/steward/simulate", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getStewardSettings(opts?: ReadRequestOptions): Promise<StewardConfig> {
    return apiRequest<StewardConfig>("/api/v1/steward/settings", withSignal(opts));
  },

  updateStewardSettings(payload: Partial<StewardConfig>): Promise<StewardConfig> {
    return apiRequest<StewardConfig>("/api/v1/steward/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  // --- Conversation, Habits, Selection, Developer Activity & Cache Followups ---
  prepareConversation(): Promise<unknown> {
    return apiRequest("/api/v1/conversation/prepare", { method: "POST" });
  },

  converse(
    payload: ConversationRequest,
    opts?: ReadRequestOptions,
  ): Promise<ConversationResponse> {
    return apiRequest<ConversationResponse>("/api/v1/conversation", {
      method: "POST",
      body: JSON.stringify(payload),
      ...(opts?.signal ? { signal: opts.signal } : {}),
    });
  },

  getConversationProvider(opts?: ReadRequestOptions): Promise<ChatStatus> {
    return apiRequest<ChatStatus>("/api/v1/conversation/provider", withSignal(opts));
  },

  setConversationProvider(provider: ProviderChoice["provider"]): Promise<void> {
    return apiRequest("/api/v1/conversation/provider", {
      method: "POST",
      body: JSON.stringify({ provider }),
    });
  },

  getScreenshotHabits(opts?: ReadRequestOptions): Promise<ScreenshotHabits> {
    return apiRequest<ScreenshotHabits>("/api/v1/screenshot-habits", withSignal(opts));
  },

  updateScreenshotHabits(enabled: boolean): Promise<ScreenshotHabits> {
    return apiRequest<ScreenshotHabits>("/api/v1/screenshot-habits", {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    });
  },

  getStewardSelectionStatus(
    insightId: string,
    batchId: string,
    opts?: ReadRequestOptions,
  ): Promise<SelectionStatus> {
    return apiRequest<SelectionStatus>(
      `/api/v1/steward/insights/${encodeURIComponent(insightId)}/selection/${encodeURIComponent(batchId)}`,
      withSignal(opts),
    );
  },

  previewStewardSelection(
    insightId: string,
    payload: SelectionRequest,
    opts?: ReadRequestOptions,
  ): Promise<SelectionPreview> {
    return apiRequest<SelectionPreview>(
      `/api/v1/steward/insights/${encodeURIComponent(insightId)}/selection/preview`,
      {
        method: "POST",
        body: JSON.stringify(payload),
        ...(opts?.signal ? { signal: opts.signal } : {}),
      },
    );
  },

  commitStewardSelection(
    insightId: string,
    payload: SelectionCommitRequest,
  ): Promise<BatchCommitResult> {
    return cleanupRequest<BatchCommitResult>(
      `/api/v1/steward/insights/${encodeURIComponent(insightId)}/selection/commit`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  getStewardDeveloperActivity(
    includeGit = false,
    opts?: ReadRequestOptions,
  ): Promise<DeveloperActivity> {
    const qs = includeGit ? "?include_git=true" : "";
    return apiRequest<DeveloperActivity>(
      `/api/v1/steward/developer-activity${qs}`,
      withSignal(opts),
    );
  },

  listStewardCacheFollowups(opts?: ReadRequestOptions): Promise<CacheFollowup[]> {
    return apiRequest<CacheFollowup[]>("/api/v1/steward/cache-followups", withSignal(opts));
  },

  listStewardCleanupRuns(limit = 50, opts?: ReadRequestOptions): Promise<CleanupRunRecord[]> {
    return apiRequest<unknown>(
      `/api/v1/steward/cleanup-runs?limit=${encodeURIComponent(String(limit))}`,
      withSignal(opts),
    ).then((raw) => unwrapArray<CleanupRunRecord>(raw, ["runs", "items"]));
  },

  pauseStewardCacheFollowup(key: string, paused: boolean): Promise<CacheFollowup> {
    return apiRequest<CacheFollowup>(
      `/api/v1/steward/cache-followups/${encodeURIComponent(key)}`,
      {
        method: "POST",
        body: JSON.stringify({ paused }),
      },
    );
  },
};

export type SseConnectionState = "connected" | "reconnecting" | "disconnected";

export interface SseHookState {
  status: SseConnectionState;
  lastEventAt: string | null;
  lastEventId: string | null;
}

export function useDahriEvents(
  onEvent: (event: AgUiEvent) => void,
  enabled = true,
): SseHookState {
  const [status, setStatus] = useState<SseConnectionState>("reconnecting");
  const [lastEventAt, setLastEventAt] = useState<string | null>(null);
  const [lastEventId, setLastEventId] = useState<string | null>(null);
  const callbackRef = useRef(onEvent);
  callbackRef.current = onEvent;

  useEffect(() => {
    if (!enabled || typeof EventSource === "undefined") {
      setStatus("disconnected");
      return;
    }

    const es = new EventSource("/api/v1/events", { withCredentials: true });

    const handlePayload = (ev: MessageEvent<string>) => {
      try {
        const parsed = JSON.parse(ev.data) as AgUiEvent;
        if (parsed && parsed.event_type) {
          setLastEventAt(parsed.timestamp || new Date().toISOString());
          if (ev.lastEventId || parsed.event_id) {
            setLastEventId(ev.lastEventId || parsed.event_id);
          }
          callbackRef.current(parsed);
        }
      } catch {
        // Ignore non-JSON keepalive comments
      }
    };

    es.onopen = () => {
      setStatus("connected");
    };

    es.onerror = () => {
      setStatus(es.readyState === EventSource.CLOSED ? "disconnected" : "reconnecting");
    };

    es.onmessage = handlePayload;

    const namedEvents = [
      "step_started",
      "step_completed",
      "step_failed",
      "context_budget_snapshot",
      "perception_completed",
      "policy_check_result",
      "recovery_transition",
      "approval_required",
      "ledger_committed",
      "batch_staged",
      "batch_committed",
      "undo_completed",
      "audit_completed",
      "sabotage_probe_result",
      "profile_changed",
      "model_pull_progress",
      "debug_log",
      "heartbeat",
      "steward_insight_created",
      "steward_insight_updated",
      "steward_cleanup_completed",
      "steward_sample_completed",
    ];
    for (const typeName of namedEvents) {
      es.addEventListener(typeName, handlePayload as EventListener);
    }

    return () => {
      for (const typeName of namedEvents) {
        es.removeEventListener(typeName, handlePayload as EventListener);
      }
      es.close();
    };
  }, [enabled]);

  return { status, lastEventAt, lastEventId };
}

// --- Clean-Room Maintenance Engine API Client (ADR-0015) ---

export function getMaintenanceStatus(
  opts?: { cached?: boolean } & ReadRequestOptions,
): Promise<SystemStatusSnapshot> {
  const qs = opts?.cached ? "?cached=1" : "";
  return apiRequest<SystemStatusSnapshot>(
    `/api/v1/maintenance/status${qs}`,
    withSignal(opts),
  );
}

export function planClean(req: Partial<CleanPlanRequest> = {}): Promise<CleanPlanResponse> {
  return apiRequest<CleanPlanResponse>("/api/v1/maintenance/clean/plan", {
    method: "POST",
    body: JSON.stringify({ include_docker: false, ...req }),
  });
}

export function executeClean(req: MaintenanceExecuteRequest): Promise<MaintenanceExecuteResponse> {
  return cleanupRequest<MaintenanceExecuteResponse>("/api/v1/maintenance/clean/execute", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function planPurge(req: PurgePlanRequest = {}): Promise<PurgePlanResponse> {
  return apiRequest<PurgePlanResponse>("/api/v1/maintenance/purge/plan", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function executePurge(req: MaintenanceExecuteRequest): Promise<MaintenanceExecuteResponse> {
  return cleanupRequest<MaintenanceExecuteResponse>("/api/v1/maintenance/purge/execute", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function planInstallers(
  req: Partial<InstallerPlanRequest> = {},
): Promise<InstallerPlanResponse> {
  return apiRequest<InstallerPlanResponse>("/api/v1/maintenance/installers/plan", {
    method: "POST",
    body: JSON.stringify({ include_zip_archives: true, ...req }),
  });
}

export function executeInstallers(
  req: MaintenanceExecuteRequest,
): Promise<MaintenanceExecuteResponse> {
  return cleanupRequest<MaintenanceExecuteResponse>("/api/v1/maintenance/installers/execute", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function listUninstallApps(): Promise<UninstallInventoryResponse> {
  return apiRequest<UninstallInventoryResponse>("/api/v1/maintenance/uninstall/apps");
}

export function listHistoricalOrphans(): Promise<HistoricalOrphanScanResponse> {
  return apiRequest<HistoricalOrphanScanResponse>("/api/v1/maintenance/uninstall/orphans");
}

export function planUninstall(req: UninstallPlanRequest): Promise<UninstallPlanResponse> {
  return apiRequest<UninstallPlanResponse>("/api/v1/maintenance/uninstall/plan", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function executeUninstall(
  req: UninstallExecuteRequest,
): Promise<MaintenanceExecuteResponse> {
  return cleanupRequest<MaintenanceExecuteResponse>("/api/v1/maintenance/uninstall/execute", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function planOptimize(req: OptimizePlanRequest = {}): Promise<OptimizePlanResponse> {
  return apiRequest<OptimizePlanResponse>("/api/v1/maintenance/optimize/plan", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function executeOptimize(
  req: MaintenanceExecuteRequest,
): Promise<OptimizeExecuteResponse> {
  return apiRequest<OptimizeExecuteResponse>("/api/v1/maintenance/optimize/execute", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function listSlimApps(): Promise<SlimInventoryResponse> {
  return apiRequest<SlimInventoryResponse>("/api/v1/maintenance/slim/apps");
}

export function planSlim(req: SlimPlanRequest): Promise<SlimPlanResponse> {
  return apiRequest<SlimPlanResponse>("/api/v1/maintenance/slim/plan", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function executeSlim(req: MaintenanceExecuteRequest): Promise<MaintenanceExecuteResponse> {
  return cleanupRequest<MaintenanceExecuteResponse>("/api/v1/maintenance/slim/execute", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function listMaintenanceAudit(limit = 50): Promise<MaintenanceAuditListResponse> {
  return apiRequest<MaintenanceAuditListResponse>(
    `/api/v1/maintenance/audit?limit=${encodeURIComponent(String(limit))}`,
  );
}

export function getAiWeightsInventory(
  opts?: ReadRequestOptions,
): Promise<AiWeightsInventoryResponse> {
  return apiRequest<AiWeightsInventoryResponse>(
    "/api/v1/maintenance/ai-weights",
    withSignal(opts),
  );
}

export function planAiWeightsCow(
  req: AiWeightCowPlanRequest = {},
): Promise<AiWeightCowPlanResponse> {
  return apiRequest<AiWeightCowPlanResponse>("/api/v1/maintenance/ai-weights/plan", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function executeAiWeightsCow(
  req: MaintenanceExecuteRequest,
): Promise<MaintenanceExecuteResponse> {
  return cleanupRequest<MaintenanceExecuteResponse>(
    "/api/v1/maintenance/ai-weights/execute",
    {
      method: "POST",
      body: JSON.stringify(req),
    },
  );
}

export function planIdeWorkspaces(
  req: IdeWorkspacePlanRequest = {},
): Promise<IdeWorkspacePlanResponse> {
  return apiRequest<IdeWorkspacePlanResponse>("/api/v1/maintenance/ide-workspaces/plan", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function executeIdeWorkspaces(
  req: MaintenanceExecuteRequest,
): Promise<MaintenanceExecuteResponse> {
  return cleanupRequest<MaintenanceExecuteResponse>("/api/v1/maintenance/ide-workspaces/execute", {
    method: "POST",
    body: JSON.stringify(req),
  });
}
