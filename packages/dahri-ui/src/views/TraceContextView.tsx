import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Copy,
  Info,
  Layers,
  ShieldAlert,
} from "lucide-react";
import { ModelProfileBadge } from "../components/ModelProfileBadge";
import { dahriApi } from "../lib/apiClient";
import { useDevMode } from "../lib/devMode";
import { BATCH_STATUS_KO, TRIGGER_KIND_KO } from "../lib/errorEmpathy";
import "./TraceContextView.css";
import {
  CONTEXT_BUDGET_CAPS,
  MODEL_PROFILE_META,
  type HealthResponse,
  type ModelProfileId,
  type RecoveryStage,
  type RoutingPattern,
  type TracePhase,
  type TraceRunDetail,
  type TraceRunSummary,
  type TraceSpan,
} from "../lib/types";

export interface TraceContextViewProps {
  runs: TraceRunSummary[];
  health: HealthResponse | null;
  sseStatus: "connected" | "reconnecting" | "disconnected";
  lastEventAt: string | null;
  onNavigateToBatch?: (target: {
    view: "inbox" | "ledger";
    batchId?: string;
    planId?: string;
  }) => void;
}

const RECOVERY_STAGES: Array<{ id: Exclude<RecoveryStage, "NONE">; labelKo: string }> = [
  { id: "RETRY", labelKo: "다시 시도 (최대 2)" },
  { id: "REPAIR", labelKo: "형식 보정 (최대 2)" },
  { id: "LOCAL_REPLAN", labelKo: "파일별 다시 추천" },
  { id: "GLOBAL_REPLAN", labelKo: "안전 모드 전환" },
  { id: "ESCALATE", labelKo: "사용자 확인 요청" },
];

const PHASE_LABEL_KO: Record<TracePhase, string> = {
  OBSERVE: "파일 확인",
  EXTRACT: "내용 읽기",
  ROUTE: "정리 방식 고르기",
  PLAN: "정리 방법 추천",
  REFLECT: "추천 다시 점검",
  POLICY_VALIDATE: "안전 기준 확인",
  EXECUTE: "파일 정리",
  VERIFY: "정리 결과 확인",
  LEARN: "수정한 방식 기억",
  RECOVER: "문제 자동 복구",
};

const ROUTING_PATTERN_KO: Record<RoutingPattern, string> = {
  DIRECT_RULE: "자동 규칙",
  DIRECT_1TURN: "빠른 AI 추천",
  REACT: "상세 AI 추천",
  REFLECTION: "꼼꼼한 AI 추천",
};

const RECOVERY_STAGE_KO: Record<RecoveryStage, string> = {
  NONE: "이상 없음",
  RETRY: "다시 시도",
  REPAIR: "형식 보정",
  LOCAL_REPLAN: "파일별 다시 추천",
  GLOBAL_REPLAN: "안전 모드로 전환",
  ESCALATE: "사용자 확인 요청",
};

type SegmentKey =
  | "instr"
  | "tools"
  | "retrieve"
  | "memory"
  | "history"
  | "state"
  | "reserve";

type InspectorTab = "easy" | "budget" | "json";
export type TraceLogFilter = "completed" | "warning" | "error" | "all";

function classifyTraceRun(run: TraceRunSummary): Exclude<TraceLogFilter, "all"> {
  const statusUpper = (run.status ?? "").trim().toUpperCase();
  const spanRecoveryStages = (run.spans ?? [])
    .map((s) => s.recovery_stage)
    .filter((stage): stage is Exclude<RecoveryStage, "NONE"> =>
      Boolean(stage && stage !== "NONE"),
    );

  if (
    statusUpper === "FAILED" ||
    statusUpper === "ERROR" ||
    statusUpper === "BLOCKED" ||
    statusUpper === "DENIED" ||
    run.recovery_stage === "ESCALATE" ||
    spanRecoveryStages.includes("ESCALATE")
  ) {
    return "error";
  }

  const hasRecovery =
    (run.recovery_stage && run.recovery_stage !== "NONE") ||
    spanRecoveryStages.length > 0 ||
    (run.spans ?? []).some((s) => s.phase === "RECOVER");

  if (
    hasRecovery ||
    statusUpper === "WARNING" ||
    statusUpper === "DEGRADED" ||
    statusUpper === "NEEDS_REVIEW"
  ) {
    return "warning";
  }

  return "completed";
}

function formatBudgetPct(tokens: number, total: number): string {
  if (total <= 0 || tokens <= 0) return "0%";
  const pct = (tokens / total) * 100;
  return `${pct.toFixed(1)}%`;
}

function formatRunTimestamp(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString("ko-KR", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function fallbackSpanSummaryKo(span: TraceSpan): string {
  const phaseKo = PHASE_LABEL_KO[span.phase] ?? span.phase;
  if (span.payload_summary?.demo_fallback === true) {
    return `샘플 체험으로 ${phaseKo} 단계를 마쳤어요.`;
  }
  if (span.recovery_stage && span.recovery_stage !== "NONE") {
    return `${phaseKo} 중 ${RECOVERY_STAGE_KO[span.recovery_stage]} 단계로 전환했어요.`;
  }
  return `${phaseKo} 단계를 마쳤어요.`;
}

function formatRunStatusKo(status: string | undefined): string {
  if (!status) return "완료";
  if (status === "COMPLETED") return "완료";
  return BATCH_STATUS_KO[status] ?? status;
}

export function TraceContextView({
  runs,
  health,
  sseStatus,
  lastEventAt,
  onNavigateToBatch,
}: TraceContextViewProps) {
  const { devMode } = useDevMode();
  const [logFilter, setLogFilter] = useState<TraceLogFilter>("completed");
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [detail, setDetail] = useState<TraceRunDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [selectedSpanId, setSelectedSpanId] = useState<string | null>(null);
  const [selectedSegment, setSelectedSegment] = useState<SegmentKey | null>(null);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("easy");
  const [recoveryExpanded, setRecoveryExpanded] = useState(false);
  const [recoveryManualCollapse, setRecoveryManualCollapse] = useState(false);
  const [copiedJson, setCopiedJson] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const filterCounts = useMemo(() => {
    let completed = 0;
    let warning = 0;
    let error = 0;
    for (const run of runs) {
      const bucket = classifyTraceRun(run);
      if (bucket === "completed") completed += 1;
      else if (bucket === "warning") warning += 1;
      else error += 1;
    }
    return { completed, warning, error, all: runs.length };
  }, [runs]);

  const filteredRuns = useMemo(() => {
    if (logFilter === "all") return runs;
    return runs.filter((run) => classifyTraceRun(run) === logFilter);
  }, [runs, logFilter]);

  const effectiveRunId = useMemo(() => {
    if (selectedRunId && filteredRuns.some((r) => r.run_id === selectedRunId)) {
      return selectedRunId;
    }
    return filteredRuns[0]?.run_id ?? null;
  }, [selectedRunId, filteredRuns]);

  const activeRunSummary = useMemo(
    () => filteredRuns.find((r) => r.run_id === effectiveRunId) ?? null,
    [filteredRuns, effectiveRunId],
  );

  useEffect(() => {
    setRecoveryExpanded(false);
    setRecoveryManualCollapse(false);
    setCopiedJson(false);
  }, [effectiveRunId]);

  useEffect(() => {
    setCopiedJson(false);
  }, [selectedSpanId]);

  useEffect(() => {
    if (!effectiveRunId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    setLoadingDetail(true);
    dahriApi
      .getTraceDetail(effectiveRunId)
      .then((res) => {
        if (!cancelled) {
          setDetail(res);
          const planSpan = res.spans.find((s) => s.phase === "PLAN");
          setSelectedSpanId(
            planSpan?.span_id ?? res.spans[res.spans.length - 1]?.span_id ?? null,
          );
        }
      })
      .catch(() => {
        if (!cancelled) {
          setDetail({ run_id: effectiveRunId, spans: [] });
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingDetail(false);
      });
    return () => {
      cancelled = true;
    };
  }, [effectiveRunId]);

  const spans: TraceSpan[] = detail?.spans ?? [];
  const selectedSpan: TraceSpan | null =
    spans.find((s) => s.span_id === selectedSpanId) ?? spans[spans.length - 1] ?? null;

  // Resolve active profile from span payload -> detail -> run summary -> health
  const resolvedProfileId: ModelProfileId = useMemo(() => {
    const fromSpan = selectedSpan?.payload_summary?.active_profile;
    if (
      fromSpan === "workstation-qwen38-q4" ||
      fromSpan === "balanced-qwen-8b-q4" ||
      fromSpan === "compact-qwen-4b-q4" ||
      fromSpan === "edge-qwen-2b-q4" ||
      fromSpan === "ollama-custom"
    ) {
      return fromSpan;
    }
    return (
      detail?.active_profile ??
      activeRunSummary?.active_profile ??
      health?.active_profile ??
      "workstation-qwen38-q4"
    );
  }, [selectedSpan, detail, activeRunSummary, health]);

  const profileMeta = MODEL_PROFILE_META[resolvedProfileId];
  const budgetCaps = CONTEXT_BUDGET_CAPS[profileMeta.numCtx];

  // Pick span that recorded context tokens (usually PLAN or selectedSpan)
  const budgetSpan = useMemo(() => {
    if (
      selectedSpan &&
      selectedSpan.tokens_instr +
        selectedSpan.tokens_tools +
        selectedSpan.tokens_retrieve +
        selectedSpan.tokens_memory +
        selectedSpan.tokens_history +
        selectedSpan.tokens_state >
        0
    ) {
      return selectedSpan;
    }
    return (
      [...spans]
        .reverse()
        .find(
          (s) =>
            s.tokens_instr +
              s.tokens_tools +
              s.tokens_retrieve +
              s.tokens_memory +
              s.tokens_history +
              s.tokens_state >
            0,
        ) ?? null
    );
  }, [selectedSpan, spans]);

  const kvHitPct = useMemo(() => {
    if (budgetSpan && budgetSpan.prefix_cache_hit_pct > 0) {
      return budgetSpan.prefix_cache_hit_pct;
    }
    if (activeRunSummary?.prefix_cache_hit_pct != null) {
      return activeRunSummary.prefix_cache_hit_pct;
    }
    return null;
  }, [budgetSpan, activeRunSummary]);

  const ttftMs = useMemo(() => {
    const fromSpan = budgetSpan?.payload_summary?.ttft_ms;
    if (typeof fromSpan === "number") return fromSpan;
    return detail?.ttft_ms ?? activeRunSummary?.ttft_ms ?? health?.ttft_ms ?? null;
  }, [budgetSpan, detail, activeRunSummary, health]);

  const cachedTokensCount = useMemo(() => {
    const fromBudget = budgetSpan?.payload_summary?.cached_tokens;
    if (typeof fromBudget === "number") return fromBudget;
    const fromSelected = selectedSpan?.payload_summary?.cached_tokens;
    if (typeof fromSelected === "number") return fromSelected;
    return null;
  }, [budgetSpan, selectedSpan]);

  const segments = useMemo(() => {
    const s = budgetSpan;
    const raw = [
      {
        key: "instr" as const,
        partCode: "f_instr",
        labelKo: "시스템 지침",
        tokens: s?.tokens_instr ?? 0,
        cap: budgetCaps.tokens_instr,
        group: "static" as const,
        color: "var(--shield)",
      },
      {
        key: "tools" as const,
        partCode: "f_tools",
        labelKo: "도구 정의",
        tokens: s?.tokens_tools ?? 0,
        cap: budgetCaps.tokens_tools,
        group: "static" as const,
        color: "var(--safe)",
      },
      {
        key: "retrieve" as const,
        partCode: "f_retrieve",
        labelKo: "검색 자료",
        tokens: s?.tokens_retrieve ?? 0,
        cap: budgetCaps.tokens_retrieve,
        group: "dynamic" as const,
        color: "var(--accent)",
      },
      {
        key: "memory" as const,
        partCode: "f_memory",
        labelKo: "장기 기억",
        tokens: s?.tokens_memory ?? 0,
        cap: budgetCaps.tokens_memory,
        group: "dynamic" as const,
        color: "var(--seg-memory)",
      },
      {
        key: "history" as const,
        partCode: "f_history",
        labelKo: "대화 기록",
        tokens: s?.tokens_history ?? 0,
        cap: budgetCaps.tokens_history,
        group: "dynamic" as const,
        color: "var(--pending)",
      },
      {
        key: "state" as const,
        partCode: "f_state",
        labelKo: "현재 상태",
        tokens: s?.tokens_state ?? 0,
        cap: budgetCaps.tokens_state,
        group: "dynamic" as const,
        color: "var(--seg-state)",
      },
      {
        key: "reserve" as const,
        partCode: "output_reserve",
        labelKo: "응답 여유",
        tokens: budgetCaps.output_reserve,
        cap: budgetCaps.output_reserve,
        group: "reserve" as const,
        color: "var(--border-strong)",
      },
    ];
    return raw.map((seg) => ({
      ...seg,
      pctOfCtx: budgetCaps.num_ctx > 0 ? (seg.tokens / budgetCaps.num_ctx) * 100 : 0,
      pctText: formatBudgetPct(seg.tokens, budgetCaps.num_ctx),
    }));
  }, [budgetSpan, budgetCaps]);

  const staticTokens = (budgetSpan?.tokens_instr ?? 0) + (budgetSpan?.tokens_tools ?? 0);
  const dynamicTokens =
    (budgetSpan?.tokens_retrieve ?? 0) +
    (budgetSpan?.tokens_memory ?? 0) +
    (budgetSpan?.tokens_history ?? 0) +
    (budgetSpan?.tokens_state ?? 0);
  const totalInputTokens = staticTokens + dynamicTokens;

  const visitedRecoveryStages = useMemo(() => {
    const set = new Set<string>();
    for (const sp of spans) {
      if (sp.recovery_stage && sp.recovery_stage !== "NONE") {
        set.add(sp.recovery_stage);
      }
    }
    return set;
  }, [spans]);

  const activeRecoveryStage: RecoveryStage =
    selectedSpan?.recovery_stage && selectedSpan.recovery_stage !== "NONE"
      ? selectedSpan.recovery_stage
      : [...spans]
          .reverse()
          .find((s) => s.recovery_stage && s.recovery_stage !== "NONE")?.recovery_stage ??
        "NONE";

  const hasRecoveryTriggered =
    visitedRecoveryStages.size > 0 || activeRecoveryStage !== "NONE";
  const isRecoveryExpanded = hasRecoveryTriggered
    ? !recoveryManualCollapse
    : recoveryExpanded;

  const toggleRecoveryExpanded = () => {
    if (hasRecoveryTriggered) {
      setRecoveryManualCollapse((prev) => !prev);
    } else {
      setRecoveryExpanded((prev) => !prev);
    }
  };

  // Run-level subject, trigger, timing & cross-link metadata
  const spanLatencySum = useMemo(
    () => spans.reduce((acc, sp) => acc + Math.max(0, sp.latency_ms), 0),
    [spans],
  );
  const totalRunDurationMs =
    spanLatencySum > 0 ? spanLatencySum : (activeRunSummary?.total_latency_ms ?? 0);

  const waterfallItems = useMemo(() => {
    const denom = Math.max(spanLatencySum, 1);
    let offsetMs = 0;
    return spans.map((span) => {
      const safeLatency = Math.max(0, span.latency_ms);
      const sharePct = spanLatencySum > 0 ? (safeLatency / denom) * 100 : 0;
      const startPct = spanLatencySum > 0 ? (offsetMs / denom) * 100 : 0;
      const rawWidthPct = safeLatency > 0 ? Math.max(sharePct, 2) : 0;
      const clampedStartPct = Math.min(startPct, Math.max(0, 100 - rawWidthPct));
      const clampedWidthPct = Math.min(rawWidthPct, 100 - clampedStartPct);
      const isBottleneck = spanLatencySum > 0 && sharePct >= 50;
      offsetMs += safeLatency;
      return {
        span,
        sharePct,
        clampedStartPct,
        clampedWidthPct,
        isBottleneck,
      };
    });
  }, [spans, spanLatencySum]);

  const runSubjectLabel =
    detail?.subject_label ??
    activeRunSummary?.subject_label ??
    (effectiveRunId ? "파일 정리 기록" : null);

  const runTriggerKind = detail?.trigger_kind ?? activeRunSummary?.trigger_kind ?? null;
  const runTriggerLabel = runTriggerKind
    ? (TRIGGER_KIND_KO[runTriggerKind] ?? runTriggerKind)
    : null;

  const runCreatedAt =
    detail?.created_at ?? activeRunSummary?.created_at ?? spans[0]?.created_at ?? null;
  const formattedRunStart = formatRunTimestamp(runCreatedAt);

  const runBatchId =
    detail?.batch_id ??
    activeRunSummary?.batch_id ??
    spans.find((s) => s.batch_id)?.batch_id ??
    null;

  const runPlanId = useMemo(() => {
    for (const sp of spans) {
      const pid = sp.payload_summary?.plan_id;
      if (typeof pid === "string" && pid.length > 0) return pid;
    }
    return undefined;
  }, [spans]);

  const inspectedSegment = segments.find((seg) => seg.key === selectedSegment) ?? null;

  const selectedSpanWaterfall =
    waterfallItems.find((item) => item.span.span_id === selectedSpan?.span_id) ?? null;

  const selectedSpanFormattedJson = useMemo(() => {
    if (!selectedSpan) return "";
    return JSON.stringify(
      {
        span_id: selectedSpan.span_id,
        run_id: selectedSpan.run_id,
        batch_id: selectedSpan.batch_id ?? null,
        step_index: selectedSpan.step_index,
        phase: selectedSpan.phase,
        summary_ko: selectedSpan.summary_ko ?? fallbackSpanSummaryKo(selectedSpan),
        routing_pattern: selectedSpan.routing_pattern ?? null,
        recovery_stage: selectedSpan.recovery_stage ?? "NONE",
        latency_ms: selectedSpan.latency_ms,
        prefix_cache_hit_pct: selectedSpan.prefix_cache_hit_pct,
        tokens: {
          instr: selectedSpan.tokens_instr,
          tools: selectedSpan.tokens_tools,
          retrieve: selectedSpan.tokens_retrieve,
          memory: selectedSpan.tokens_memory,
          history: selectedSpan.tokens_history,
          state: selectedSpan.tokens_state,
        },
        payload_summary: selectedSpan.payload_summary,
        created_at: selectedSpan.created_at,
      },
      null,
      2,
    );
  }, [selectedSpan]);

  const handleCopyJson = async () => {
    if (!selectedSpanFormattedJson) return;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(selectedSpanFormattedJson);
      }
    } catch {
      // Clipboard API may be unavailable in restricted/headless contexts
    }
    setCopiedJson(true);
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
    copyTimerRef.current = window.setTimeout(() => {
      setCopiedJson(false);
      copyTimerRef.current = null;
    }, 2000);
  };

  const selectedSpanTokens = selectedSpan
    ? {
        staticTotal: selectedSpan.tokens_instr + selectedSpan.tokens_tools,
        dynamicTotal:
          selectedSpan.tokens_retrieve +
          selectedSpan.tokens_memory +
          selectedSpan.tokens_history +
          selectedSpan.tokens_state,
      }
    : null;

  const isSelectedSpanDemoFallback =
    selectedSpan?.payload_summary?.demo_fallback === true;

  return (
    <div
      className="h-full flex flex-col overflow-y-auto lg:overflow-hidden p-6 gap-4"
      data-testid="trace-context-view"
    >
      {/* Header + Run Subject & Cross-Link Bar */}
      <div className="space-y-2.5 shrink-0">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="space-y-0.5">
            <h1
              className="text-[20px] font-semibold tracking-[-0.02em]"
              style={{ color: "var(--ink-primary)" }}
            >
              작동 기록
            </h1>
            <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
              따리가 파일을 읽고 정리한 과정을 확인해요.
            </p>
          </div>
          <div className="text-[12px] font-mono-tabular" style={{ color: "var(--ink-muted)" }}>
            {devMode ? "SSE: " : ""}
            <strong
              style={{
                color:
                  sseStatus === "connected"
                    ? "var(--safe)"
                    : sseStatus === "reconnecting"
                      ? "var(--pending)"
                      : "var(--ink-secondary)",
              }}
            >
              {sseStatus === "connected"
                ? "실시간 연결됨"
                : sseStatus === "reconnecting"
                  ? "다시 연결하는 중"
                  : "연결 끊김"}
            </strong>
            {lastEventAt && (
              <span> · 마지막 기록 {new Date(lastEventAt).toLocaleTimeString("ko-KR")}</span>
            )}
          </div>
        </div>

        {/* Log Filter Chips (Default: 완료) + Filtered Run Picker */}
        <div className="trace-filter-toolbar">
          <div
            role="group"
            aria-label="작동 기록 필터"
            className="trace-filter-chips"
            data-testid="trace-log-filters"
          >
            {(
              [
                { id: "completed", label: "완료", count: filterCounts.completed, tone: "default" },
                { id: "warning", label: "주의 · 복구", count: filterCounts.warning, tone: "warning" },
                { id: "error", label: "오류 · 차단", count: filterCounts.error, tone: "error" },
                { id: "all", label: "전체 로그", count: filterCounts.all, tone: "default" },
              ] as const
            ).map((chip) => {
              const active = logFilter === chip.id;
              return (
                <button
                  key={chip.id}
                  type="button"
                  aria-pressed={active}
                  data-tone={chip.tone}
                  onClick={() => setLogFilter(chip.id)}
                  className="trace-filter-chip"
                  data-testid={`trace-filter-${chip.id}`}
                >
                  <span>{chip.label}</span>
                  <span className="trace-filter-count">{chip.count}</span>
                </button>
              );
            })}
          </div>

          {filteredRuns.length > 1 && (
            <select
              aria-label="기록 선택"
              className="trace-run-selector"
              value={effectiveRunId ?? ""}
              onChange={(e) => setSelectedRunId(e.target.value)}
              data-testid="trace-run-selector"
            >
              {filteredRuns.map((run) => (
                <option key={run.run_id} value={run.run_id}>
                  {(run.subject_label || run.run_id)} · {formatRunStatusKo(run.status)}
                </option>
              ))}
            </select>
          )}
        </div>

        {/* Run Subject & Inbox/Ledger Cross-Link Bar */}
        {effectiveRunId && runSubjectLabel && (
          <div
            className="rounded-[10px] border px-3.5 py-2 flex flex-wrap items-center justify-between gap-2"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-hairline)",
            }}
            data-testid="trace-run-subject-bar"
          >
            <div className="flex flex-wrap items-center gap-2 min-w-0">
              <span
                className="text-[13.5px] font-semibold truncate"
                style={{ color: "var(--ink-primary)" }}
                data-testid="trace-run-subject-label"
              >
                {runSubjectLabel}
              </span>
              {runTriggerLabel && (
                <span
                  className="px-2 py-0.5 rounded-[4px] border text-[12px] font-medium"
                  style={{
                    background: "var(--bg-subtle)",
                    borderColor: "var(--border-hairline)",
                    color: "var(--ink-secondary)",
                  }}
                  data-testid="trace-run-trigger-badge"
                >
                  {runTriggerLabel}
                </span>
              )}
              {activeRunSummary?.status && (
                <span
                  className="px-2 py-0.5 rounded-[4px] border text-[12px] font-medium"
                  style={
                    activeRunSummary.status === "FAILED"
                      ? {
                          background: "var(--blocked-tint)",
                          borderColor: "var(--blocked-border)",
                          color: "var(--blocked)",
                        }
                      : activeRunSummary.status === "VERIFIED" ||
                          activeRunSummary.status === "COMPLETED"
                        ? {
                            background: "var(--safe-tint)",
                            borderColor: "var(--safe-border)",
                            color: "var(--safe)",
                          }
                        : {
                            background: "var(--pending-tint)",
                            borderColor: "var(--pending-border)",
                            color: "var(--pending)",
                          }
                  }
                >
                  {formatRunStatusKo(activeRunSummary.status)}
                </span>
              )}
              <span
                className="inline-flex items-center gap-1 text-[12px] font-mono-tabular"
                style={{ color: "var(--ink-muted)" }}
              >
                <Clock size={12} aria-hidden="true" />
                {formattedRunStart && (
                  <span data-testid="trace-run-start-time">{formattedRunStart}</span>
                )}
                {formattedRunStart && <span aria-hidden="true">·</span>}
                <strong
                  style={{ color: "var(--ink-primary)" }}
                  data-testid="trace-run-total-duration"
                >
                  {totalRunDurationMs.toLocaleString()} ms
                </strong>
              </span>
            </div>

            {runBatchId && (
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={() =>
                    onNavigateToBatch?.({
                      view: "inbox",
                      batchId: runBatchId,
                      ...(runPlanId ? { planId: runPlanId } : {}),
                    })
                  }
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium transition-colors"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-primary)",
                  }}
                  data-testid="trace-link-inbox"
                >
                  <span>정리할 파일에서 보기</span>
                  <ArrowUpRight size={13} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onNavigateToBatch?.({
                      view: "ledger",
                      batchId: runBatchId,
                      ...(runPlanId ? { planId: runPlanId } : {}),
                    })
                  }
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium transition-colors"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-primary)",
                  }}
                  data-testid="trace-link-ledger"
                >
                  <span>정리 내역에서 보기</span>
                  <ArrowUpRight size={13} aria-hidden="true" />
                </button>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Main 2-Column Split: Step Duration Waterfall + 3-Tab Inspector */}
      <div className="flex-1 lg:min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-y-auto lg:overflow-hidden">
        {/* Left: Step Duration Waterfall Timeline */}
        <section
          className="lg:col-span-6 flex flex-col gap-3 lg:min-h-0 lg:overflow-hidden"
          aria-label="단계별 처리 시간"
        >
          <div
            className="flex-1 min-h-[260px] lg:min-h-0 rounded-[10px] border flex flex-col lg:overflow-hidden"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-hairline)",
            }}
          >
            <div
              className="px-4 py-2.5 border-b flex items-center justify-between text-[13px] shrink-0"
              style={{
                background: "var(--bg-shell)",
                borderColor: "var(--border-hairline)",
              }}
            >
              <div className="flex items-center gap-2 font-semibold">
                <Activity size={14} style={{ color: "var(--accent)" }} aria-hidden="true" />
                <span>단계별 처리 시간</span>
              </div>
              {devMode && effectiveRunId && (
                <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
                  {effectiveRunId}
                </span>
              )}
            </div>

            <div
              className="flex-1 overflow-y-auto divide-y divide-[var(--border-hairline)]"
              data-testid="trace-waterfall-list"
            >
              {loadingDetail ? (
                <div className="p-4 text-[13px]" style={{ color: "var(--ink-muted)" }}>
                  단계 기록을 불러오는 중이에요…
                </div>
              ) : waterfallItems.length === 0 ? (
                <div className="p-4 text-[13px] space-y-2" style={{ color: "var(--ink-muted)" }}>
                  {runs.length === 0 ? (
                    <p>
                      아직 기록된 작동 내역이 없어요. ‘정리할 파일’에서 ‘새 파일 찾기’를 눌러 시작해 보세요.
                    </p>
                  ) : filteredRuns.length === 0 ? (
                    <div className="flex flex-wrap items-center gap-2.5">
                      <span>선택한 필터에 맞는 작동 기록이 없어요.</span>
                      <button
                        type="button"
                        onClick={() => setLogFilter("all")}
                        className="px-2.5 py-1 rounded-[6px] border text-[12px] font-medium cursor-pointer"
                        style={{
                          background: "var(--bg-panel)",
                          borderColor: "var(--border-strong)",
                          color: "var(--accent)",
                        }}
                        data-testid="trace-show-all-button"
                      >
                        전체 로그 보기
                      </button>
                    </div>
                  ) : (
                    <p>선택한 기록에 저장된 단계가 없어요.</p>
                  )}
                </div>
              ) : (
                waterfallItems.map(
                  ({ span, sharePct, clampedStartPct, clampedWidthPct, isBottleneck }) => {
                    const selected = selectedSpan?.span_id === span.span_id;
                    const isRecover =
                      span.phase === "RECOVER" ||
                      (span.recovery_stage && span.recovery_stage !== "NONE");
                    const summaryText = span.summary_ko || fallbackSpanSummaryKo(span);
                    const phaseDisplay = PHASE_LABEL_KO[span.phase] ?? span.phase;

                    return (
                      <button
                        key={span.span_id}
                        type="button"
                        onClick={() => setSelectedSpanId(span.span_id)}
                        data-testid={`trace-span-row-${span.span_id}`}
                        data-bottleneck={isBottleneck ? "true" : "false"}
                        className={`queue-row w-full text-left px-4 py-2.5 space-y-1.5 ${
                          selected ? "queue-row-selected" : ""
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-2 min-w-0">
                            <span
                              className="font-mono-tabular text-[12px] w-6 shrink-0"
                              style={{ color: "var(--ink-muted)" }}
                            >
                              #{span.step_index}
                            </span>
                            <span
                              className="px-2 py-0.5 rounded-[4px] text-[12px] font-medium border shrink-0"
                              style={
                                isRecover
                                  ? {
                                      background: "var(--pending-tint)",
                                      borderColor: "var(--pending-border)",
                                      color: "var(--pending)",
                                    }
                                  : {
                                      background: "var(--bg-subtle)",
                                      borderColor: "var(--border-hairline)",
                                      color: "var(--ink-primary)",
                                    }
                              }
                            >
                              {devMode ? `${phaseDisplay} (${span.phase})` : phaseDisplay}
                            </span>
                            {span.recovery_stage && span.recovery_stage !== "NONE" && (
                              <span
                                className="text-[12px] font-medium shrink-0"
                                style={{
                                  color:
                                    span.recovery_stage === "ESCALATE"
                                      ? "var(--blocked)"
                                      : "var(--pending)",
                                }}
                              >
                                {devMode
                                  ? `[${span.recovery_stage}]`
                                  : RECOVERY_STAGE_KO[span.recovery_stage]}
                              </span>
                            )}
                            {isBottleneck && (
                              <span
                                className="px-1.5 py-0.5 rounded-[4px] border text-[12px] font-medium shrink-0"
                                style={{
                                  background: "var(--pending-tint)",
                                  borderColor: "var(--pending-border)",
                                  color: "var(--pending)",
                                }}
                                data-testid={`bottleneck-badge-${span.span_id}`}
                              >
                                오래 걸림
                              </span>
                            )}
                          </div>
                          <span
                            className="font-mono-tabular text-[12px] font-medium shrink-0"
                            style={{
                              color: isBottleneck ? "var(--pending)" : "var(--ink-secondary)",
                            }}
                            data-testid={`span-latency-${span.span_id}`}
                          >
                            {span.latency_ms.toLocaleString()} ms
                          </span>
                        </div>

                        <p
                          className="text-[12.5px] leading-[1.4] truncate pl-8"
                          style={{ color: "var(--ink-secondary)" }}
                          title={summaryText}
                        >
                          {summaryText}
                        </p>

                        {/* Proportional Horizontal Waterfall Bar */}
                        <div className="pl-8">
                          <div
                            className="h-2 w-full rounded-[4px] relative overflow-hidden"
                            style={{
                              background: isBottleneck
                                ? "var(--pending-tint)"
                                : "var(--bg-subtle)",
                            }}
                            data-testid={`waterfall-track-${span.span_id}`}
                          >
                            <div
                              className="h-full rounded-[4px] absolute top-0 transition-all"
                              style={{
                                left: `${clampedStartPct}%`,
                                width: `${clampedWidthPct}%`,
                                background: isBottleneck
                                  ? "var(--pending)"
                                  : isRecover
                                    ? "var(--blocked)"
                                    : "var(--accent)",
                              }}
                              data-testid={`waterfall-bar-${span.span_id}`}
                              data-bottleneck={isBottleneck ? "true" : "false"}
                              data-share-pct={sharePct.toFixed(1)}
                            />
                          </div>
                        </div>
                      </button>
                    );
                  },
                )
              )}
            </div>
          </div>
        </section>

        {/* Right: 3-Tab Step Inspector */}
        <section
          className="lg:col-span-6 flex flex-col gap-3 lg:min-h-0 lg:overflow-hidden"
          aria-label="단계 상세 보기"
        >
          <div
            className="flex-1 min-h-[280px] lg:min-h-0 rounded-[10px] border flex flex-col lg:overflow-hidden"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-hairline)",
            }}
          >
            <div
              className="px-3.5 py-2 border-b flex flex-wrap items-center justify-between gap-2 shrink-0"
              style={{
                background: "var(--bg-shell)",
                borderColor: "var(--border-hairline)",
              }}
            >
              <div
                role="tablist"
                aria-label="단계 상세 보기 탭"
                className="inline-flex items-center p-0.5 rounded-[6px] gap-0.5"
                style={{ background: "var(--bg-subtle)" }}
              >
                {(
                  [
                    { id: "easy", label: "쉽게 보기" },
                    { id: "budget", label: "AI가 본 내용" },
                    {
                      id: "json",
                      label: devMode ? "원본 데이터 (JSON)" : "원본 데이터",
                    },
                  ] as const
                ).map((tab) => {
                  const active = inspectorTab === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={active}
                      onClick={() => setInspectorTab(tab.id)}
                      data-testid={`inspector-tab-${tab.id}`}
                      className="px-2.5 py-1 rounded-[5px] text-[12.5px] font-medium transition-colors"
                      style={
                        active
                          ? {
                              background: "var(--bg-panel)",
                              color: "var(--ink-primary)",
                            }
                          : {
                              background: "transparent",
                              color: "var(--ink-secondary)",
                            }
                      }
                    >
                      {tab.label}
                    </button>
                  );
                })}
              </div>

              {selectedSpan && (
                <span
                  className="font-mono-tabular text-[12px]"
                  style={{ color: "var(--ink-muted)" }}
                >
                  #{selectedSpan.step_index} ·{" "}
                  {devMode
                    ? selectedSpan.phase
                    : (PHASE_LABEL_KO[selectedSpan.phase] ?? selectedSpan.phase)}
                </span>
              )}
            </div>

            <div className="flex-1 overflow-y-auto p-4">
              {!selectedSpan ? (
                <p className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                  왼쪽 목록에서 단계를 고르면 자세한 내용을 보여드려요.
                </p>
              ) : inspectorTab === "easy" ? (
                /* Tab 1: 쉽게 보기 (Default) */
                <div className="space-y-4" data-testid="inspector-panel-easy">
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className="px-2 py-0.5 rounded-[4px] border text-[12px] font-medium"
                        style={{
                          background: "var(--accent-tint)",
                          borderColor: "var(--accent-border)",
                          color: "var(--accent)",
                        }}
                      >
                        {PHASE_LABEL_KO[selectedSpan.phase] ?? selectedSpan.phase}
                      </span>
                      {isSelectedSpanDemoFallback && (
                        <span
                          className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] border text-[12px] font-medium"
                          style={{
                            background: "var(--pending-tint)",
                            borderColor: "var(--pending-border)",
                            color: "var(--pending)",
                          }}
                          data-testid="demo-fallback-badge"
                        >
                          <Info size={13} aria-hidden="true" />
                          샘플 체험
                        </span>
                      )}
                    </div>

                    <p
                      className="text-[14px] leading-[1.55] max-w-[68ch]"
                      style={{ color: "var(--ink-primary)" }}
                      data-testid="easy-summary-ko"
                    >
                      {selectedSpan.summary_ko || fallbackSpanSummaryKo(selectedSpan)}
                    </p>
                  </div>

                  {/* Human-readable Key-Value Summary */}
                  <dl
                    className="divide-y divide-[var(--border-hairline)] border-t border-b text-[13px]"
                    style={{ borderColor: "var(--border-hairline)" }}
                  >
                    <div className="py-2.5 flex items-center justify-between gap-4">
                      <dt style={{ color: "var(--ink-secondary)" }}>진행 단계</dt>
                      <dd className="font-medium text-right" style={{ color: "var(--ink-primary)" }}>
                        {PHASE_LABEL_KO[selectedSpan.phase] ?? selectedSpan.phase}
                        {devMode && (
                          <span
                            className="ml-1 font-mono-tabular text-[12px]"
                            style={{ color: "var(--ink-muted)" }}
                          >
                            ({selectedSpan.phase})
                          </span>
                        )}
                      </dd>
                    </div>

                    <div className="py-2.5 flex items-center justify-between gap-4">
                      <dt style={{ color: "var(--ink-secondary)" }}>걸린 시간</dt>
                      <dd className="font-mono-tabular text-right">
                        <strong
                          style={{
                            color: selectedSpanWaterfall?.isBottleneck
                              ? "var(--pending)"
                              : "var(--ink-primary)",
                          }}
                        >
                          {selectedSpan.latency_ms.toLocaleString()} ms
                        </strong>
                        {selectedSpanWaterfall && spanLatencySum > 0 && (
                          <span className="ml-1.5 text-[12px]" style={{ color: "var(--ink-muted)" }}>
                            (전체의 {Math.round(selectedSpanWaterfall.sharePct)}%)
                          </span>
                        )}
                      </dd>
                    </div>

                    <div className="py-2.5 flex items-center justify-between gap-4">
                      <dt style={{ color: "var(--ink-secondary)" }}>정리 방식</dt>
                      <dd className="text-right" style={{ color: "var(--ink-primary)" }}>
                        {selectedSpan.routing_pattern
                          ? devMode
                            ? `${ROUTING_PATTERN_KO[selectedSpan.routing_pattern]} (${selectedSpan.routing_pattern})`
                            : ROUTING_PATTERN_KO[selectedSpan.routing_pattern]
                          : "기본 순서"}
                      </dd>
                    </div>

                    <div className="py-2.5 flex items-center justify-between gap-4">
                      <dt style={{ color: "var(--ink-secondary)" }}>문제 복구</dt>
                      <dd
                        className="text-right font-medium"
                        style={{
                          color:
                            selectedSpan.recovery_stage &&
                            selectedSpan.recovery_stage !== "NONE"
                              ? selectedSpan.recovery_stage === "ESCALATE"
                                ? "var(--blocked)"
                                : "var(--pending)"
                              : "var(--safe)",
                        }}
                      >
                        {RECOVERY_STAGE_KO[selectedSpan.recovery_stage ?? "NONE"]}
                      </dd>
                    </div>

                    {devMode && (
                      <>
                        <div className="py-2.5 flex items-center justify-between gap-4">
                          <dt style={{ color: "var(--ink-secondary)" }}>사용 토큰</dt>
                          <dd
                            className="font-mono-tabular text-right"
                            style={{ color: "var(--ink-primary)" }}
                          >
                            {selectedSpanTokens &&
                            selectedSpanTokens.staticTotal + selectedSpanTokens.dynamicTotal > 0 ? (
                              <>
                                {(
                                  selectedSpanTokens.staticTotal + selectedSpanTokens.dynamicTotal
                                ).toLocaleString()}{" "}
                                tok{" "}
                                <span className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                                  (고정 {selectedSpanTokens.staticTotal.toLocaleString()} · 동적{" "}
                                  {selectedSpanTokens.dynamicTotal.toLocaleString()})
                                </span>
                              </>
                            ) : (
                              <span style={{ color: "var(--ink-secondary)" }}>0 tok</span>
                            )}
                          </dd>
                        </div>

                        <div className="py-2.5 flex items-center justify-between gap-4">
                          <dt style={{ color: "var(--ink-secondary)" }}>KV 캐시 적중률</dt>
                          <dd
                            className="font-mono-tabular text-right"
                            style={{
                              color:
                                selectedSpan.prefix_cache_hit_pct > 0
                                  ? "var(--safe)"
                                  : "var(--ink-secondary)",
                            }}
                          >
                            {selectedSpan.prefix_cache_hit_pct > 0
                              ? `${selectedSpan.prefix_cache_hit_pct.toFixed(1)}%`
                              : "해당 없음"}
                            {typeof selectedSpan.payload_summary?.cached_tokens === "number" && (
                              <span className="ml-1.5 text-[12px]" style={{ color: "var(--ink-muted)" }}>
                                ({selectedSpan.payload_summary.cached_tokens.toLocaleString()} cached)
                              </span>
                            )}
                          </dd>
                        </div>

                        {typeof selectedSpan.payload_summary?.ttft_ms === "number" && (
                          <div className="py-2.5 flex items-center justify-between gap-4">
                            <dt style={{ color: "var(--ink-secondary)" }}>첫 토큰 응답 (TTFT)</dt>
                            <dd
                              className="font-mono-tabular text-right"
                              style={{ color: "var(--ink-primary)" }}
                            >
                              {selectedSpan.payload_summary.ttft_ms.toLocaleString()} ms
                            </dd>
                          </div>
                        )}
                      </>
                    )}

                    <div className="py-2.5 flex items-center justify-between gap-4">
                      <dt style={{ color: "var(--ink-secondary)" }}>기록 시각</dt>
                      <dd
                        className="font-mono-tabular text-[12px] text-right"
                        style={{ color: "var(--ink-muted)" }}
                      >
                        {formatRunTimestamp(selectedSpan.created_at) ?? selectedSpan.created_at}
                      </dd>
                    </div>
                  </dl>
                </div>
              ) : inspectorTab === "budget" ? (
                /* Tab 2: AI가 본 내용 */
                <div className="space-y-3" data-testid="inspector-panel-budget">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[12.5px]">
                    <span style={{ color: "var(--ink-secondary)" }}>
                      기준 단계:{" "}
                      <strong
                        className="font-mono-tabular"
                        style={{ color: "var(--ink-primary)" }}
                      >
                        {budgetSpan
                          ? `#${budgetSpan.step_index} ${
                              devMode
                                ? budgetSpan.phase
                                : (PHASE_LABEL_KO[budgetSpan.phase] ?? budgetSpan.phase)
                            }`
                          : "기록 없음"}
                      </strong>
                    </span>
                    <span
                      className="font-mono-tabular text-[12px]"
                      style={{ color: "var(--ink-muted)" }}
                    >
                      {devMode
                        ? `num_ctx=${budgetCaps.num_ctx.toLocaleString()} tok`
                        : `최대 ${budgetCaps.num_ctx.toLocaleString()} 토큰`}
                    </span>
                  </div>

                  <table className="w-full text-[12.5px] border-collapse">
                    <thead>
                      <tr
                        className="border-b text-left text-[12px]"
                        style={{
                          borderColor: "var(--border-hairline)",
                          color: "var(--ink-muted)",
                        }}
                      >
                        <th className="py-1.5 font-medium">항목</th>
                        <th className="py-1.5 font-medium">구분</th>
                        <th className="py-1.5 font-medium text-right">사용 / 한도</th>
                        <th className="py-1.5 font-medium text-right">비율</th>
                      </tr>
                    </thead>
                    <tbody
                      className="divide-y divide-[var(--border-hairline)]"
                    >
                      {segments.map((seg) => {
                        const pct = seg.cap > 0 ? Math.min(100, (seg.tokens / seg.cap) * 100) : 0;
                        const isReserve = seg.group === "reserve";
                        return (
                          <tr
                            key={seg.key}
                            data-testid={`budget-row-${seg.key}`}
                            style={{
                              background:
                                selectedSegment === seg.key ? "var(--bg-selected)" : "transparent",
                            }}
                          >
                            <td className="py-2 pr-2">
                              <div className="inline-flex items-center gap-2">
                                <span
                                  className="w-2.5 h-2.5 rounded-[3px] shrink-0"
                                  style={{
                                    background: isReserve ? "var(--border-strong)" : seg.color,
                                  }}
                                  aria-hidden="true"
                                />
                                <span
                                  className="font-medium"
                                  style={{ color: "var(--ink-primary)" }}
                                >
                                  {seg.labelKo}
                                  {devMode && (
                                    <span
                                      className="ml-1 font-mono-tabular text-[11.5px] font-normal"
                                      style={{ color: "var(--ink-muted)" }}
                                    >
                                      ({seg.partCode})
                                    </span>
                                  )}
                                </span>
                              </div>
                            </td>
                            <td className="py-2 pr-2 text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                              {devMode
                                ? seg.group === "static"
                                  ? "고정 프롬프트 (Prefix)"
                                  : seg.group === "dynamic"
                                    ? "동적 입력"
                                    : "응답 예약"
                                : seg.group === "static"
                                  ? "고정 안내"
                                  : seg.group === "dynamic"
                                    ? "이번 파일 정보"
                                    : "응답 여유"}
                            </td>
                            <td
                              className="py-2 pr-2 font-mono-tabular text-right"
                              style={{ color: "var(--ink-primary)" }}
                            >
                              {seg.tokens.toLocaleString()} / {seg.cap.toLocaleString()}
                            </td>
                            <td
                              className="py-2 font-mono-tabular text-right text-[12px]"
                              style={{ color: "var(--ink-secondary)" }}
                            >
                              {Math.round(pct)}%
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>

                  <div
                    className="rounded-[6px] px-3 py-2.5 flex flex-wrap items-center justify-between gap-2 text-[12px] font-mono-tabular"
                    style={{
                      background: "var(--bg-subtle)",
                      color: "var(--ink-primary)",
                    }}
                  >
                    <span>
                      입력 {totalInputTokens.toLocaleString()}/
                      {budgetCaps.input_cap.toLocaleString()} · 답변 여유{" "}
                      {budgetCaps.output_reserve.toLocaleString()} 토큰
                    </span>
                    <span
                      style={{
                        color:
                          cachedTokensCount != null || (kvHitPct != null && kvHitPct > 0)
                            ? "var(--safe)"
                            : "var(--ink-secondary)",
                      }}
                      data-testid="budget-cached-tokens"
                    >
                      {devMode ? (
                        <>
                          cached_tokens:{" "}
                          {cachedTokensCount != null
                            ? `${cachedTokensCount.toLocaleString()} tok`
                            : "미측정"}
                          {kvHitPct != null ? ` (${kvHitPct.toFixed(1)}%)` : ""}
                        </>
                      ) : (
                        <>
                          재사용 캐시:{" "}
                          {cachedTokensCount != null
                            ? `${cachedTokensCount.toLocaleString()} 토큰`
                            : "없음"}
                          {kvHitPct != null ? ` (${kvHitPct.toFixed(1)}%)` : ""}
                        </>
                      )}
                    </span>
                  </div>
                </div>
              ) : (
                /* Tab 3: 원본 데이터 */
                <div className="space-y-2.5" data-testid="inspector-panel-json">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                      {devMode
                        ? `개인정보를 가린 원본 데이터 (${selectedSpan.span_id})`
                        : "개인정보를 가린 원본 데이터예요."}
                    </span>
                    <button
                      type="button"
                      onClick={() => void handleCopyJson()}
                      data-testid="copy-json-button"
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium transition-colors"
                      style={
                        copiedJson
                          ? {
                              background: "var(--safe-tint)",
                              borderColor: "var(--safe-border)",
                              color: "var(--safe)",
                            }
                          : {
                              background: "var(--bg-panel)",
                              borderColor: "var(--border-strong)",
                              color: "var(--ink-primary)",
                            }
                      }
                    >
                      {copiedJson ? (
                        <>
                          <Check size={13} aria-hidden="true" />
                          <span>복사했어요</span>
                        </>
                      ) : (
                        <>
                          <Copy size={13} aria-hidden="true" />
                          <span>복사하기</span>
                        </>
                      )}
                    </button>
                  </div>

                  <pre
                    className="font-mono-tabular text-[12.5px] leading-[1.55] p-3 rounded-[6px] border overflow-x-auto"
                    style={{
                      background: "var(--bg-subtle)",
                      borderColor: "var(--border-hairline)",
                      color: "var(--ink-primary)",
                    }}
                    data-testid="raw-json-block"
                  >
                    {selectedSpanFormattedJson}
                  </pre>
                </div>
              )}
            </div>
          </div>
        </section>
      </div>

      {/* Collapsible Developer Diagnostics (collapsed by default) */}
      <details
        className="trace-dev-details"
        data-testid="trace-dev-diagnostics"
      >
        <summary className="trace-dev-summary">
          <span>개발자 진단 정보 보기</span>
          <ChevronDown
            size={15}
            className="trace-dev-summary-chevron"
            aria-hidden="true"
          />
        </summary>
        <div
          className="px-4 pb-4 pt-3 border-t space-y-3 max-h-[42vh] overflow-y-auto"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          <ModelProfileBadge
            profileId={resolvedProfileId}
            health={health}
            kvHitPct={kvHitPct}
            ttftMs={ttftMs}
            variant="expanded"
          />

          {/* Context Usage (Prompt Cache) */}
          <section
            aria-label="컨텍스트 사용량 (프롬프트 캐시)"
            className="rounded-[10px] border p-3.5 space-y-3"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-hairline)",
            }}
            data-testid="context-budget-strip"
            data-num-ctx={budgetCaps.num_ctx}
          >
            <div className="flex flex-wrap items-center justify-between gap-2 text-[12.5px]">
              <div
                className="flex items-center gap-2 font-semibold"
                style={{ color: "var(--ink-primary)" }}
              >
                <Layers size={14} style={{ color: "var(--accent)" }} aria-hidden="true" />
                <span>컨텍스트 사용량 (프롬프트 캐시)</span>
                {profileMeta.isLowRamFallback && (
                  <span
                    className="px-2 py-0.5 rounded-[4px] text-[12px] font-medium border"
                    style={{
                      background: "var(--pending-tint)",
                      borderColor: "var(--pending-border)",
                      color: "var(--pending)",
                    }}
                  >
                    {profileMeta.vlmSkipped
                      ? "VLM 건너뜀 · ANE OCR + lexical_only"
                      : "저메모리 4K 비례 예산"}
                  </span>
                )}
              </div>
              <div className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                고정 프롬프트 (Prefix) {staticTokens.toLocaleString()}/{budgetCaps.static_cap.toLocaleString()} + 동적 입력{" "}
                {dynamicTokens.toLocaleString()}/{budgetCaps.dynamic_cap.toLocaleString()} (입력{" "}
                {totalInputTokens.toLocaleString()}/{budgetCaps.input_cap.toLocaleString()} + 응답 여유{" "}
                {budgetCaps.output_reserve.toLocaleString()} ={" "}
                <strong style={{ color: "var(--ink-primary)" }}>
                  {budgetCaps.num_ctx.toLocaleString()} 토큰
                </strong>
                )
              </div>
            </div>

            {/* Clean Proportional Horizontal Stacked Bar */}
            <div
              className="trace-budget-bar"
              role="group"
              aria-label="컨텍스트 비율 막대"
              data-testid="context-budget-bar"
            >
              {segments.map((seg) => {
                const isReserve = seg.group === "reserve";
                const widthPct =
                  totalInputTokens > 0 || isReserve
                    ? seg.pctOfCtx
                    : 0;
                const isSelected = selectedSegment === seg.key;
                return (
                  <button
                    key={seg.key}
                    type="button"
                    onClick={() =>
                      setSelectedSegment((prev) => (prev === seg.key ? null : seg.key))
                    }
                    data-testid={`budget-segment-${seg.key}`}
                    data-selected={isSelected ? "true" : "false"}
                    style={{
                      width: `${widthPct}%`,
                      background: isReserve ? "var(--bg-subtle)" : seg.color,
                      color: isReserve ? "var(--ink-secondary)" : "var(--accent-ink)",
                    }}
                    className={`trace-budget-seg${isReserve ? " trace-budget-seg-reserve" : ""}`}
                    aria-label={`${seg.labelKo} ${seg.tokens.toLocaleString()} 토큰 (${seg.pctText})`}
                    title={`${seg.labelKo}: ${seg.tokens.toLocaleString()} / ${seg.cap.toLocaleString()} 토큰 (${seg.pctText})`}
                  />
                );
              })}
            </div>

            {/* 7-Item Color-Coded Korean Legend Grid */}
            <div
              className="trace-budget-legend"
              data-testid="context-budget-legend"
            >
              {segments.map((seg) => {
                const isReserve = seg.group === "reserve";
                const isSelected = selectedSegment === seg.key;
                return (
                  <button
                    key={seg.key}
                    type="button"
                    onClick={() =>
                      setSelectedSegment((prev) => (prev === seg.key ? null : seg.key))
                    }
                    className="trace-budget-legend-item"
                    data-testid={`budget-legend-${seg.key}`}
                    data-selected={isSelected ? "true" : "false"}
                  >
                    <span className="trace-budget-legend-left">
                      <span
                        className="trace-budget-swatch"
                        style={{
                          background: isReserve ? "var(--border-strong)" : seg.color,
                        }}
                        aria-hidden="true"
                      />
                      <span className="trace-budget-legend-label">{seg.labelKo}</span>
                    </span>
                    <span className="trace-budget-legend-stats">
                      <span className="trace-budget-legend-tokens">
                        {seg.tokens.toLocaleString()}
                      </span>
                      <span className="trace-budget-legend-pct">{seg.pctText}</span>
                    </span>
                  </button>
                );
              })}
            </div>

            {inspectedSegment && (
              <div
                className="flex items-center justify-between text-[12px] px-2.5 py-1.5 rounded-[6px]"
                style={{
                  background: "var(--bg-subtle)",
                  color: "var(--ink-primary)",
                }}
                data-testid="context-budget-inspected"
              >
                <span>
                  <strong>{inspectedSegment.labelKo}</strong> (
                  {inspectedSegment.group === "static"
                    ? "고정 프롬프트 (Prefix)"
                    : inspectedSegment.group === "dynamic"
                      ? "동적 입력"
                      : "응답 예약"}
                  )
                </span>
                <span className="font-mono-tabular">
                  {inspectedSegment.tokens.toLocaleString()} /{" "}
                  {inspectedSegment.cap.toLocaleString()} 토큰 ({inspectedSegment.pctText})
                </span>
              </div>
            )}
          </section>

          {/* 24-Run Status Pulse Strip */}
          <div
            className="rounded-[10px] border p-3.5 shrink-0 space-y-2"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-hairline)",
            }}
            data-testid="run-pulse-strip"
          >
            <div className="flex items-center justify-between text-[12.5px]">
              <span className="font-semibold" style={{ color: "var(--ink-primary)" }}>
                최근 24회 작동 기록
              </span>
              <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
                {filteredRuns.length}개 표시 · 전체 {runs.length}개
              </span>
            </div>

            {filteredRuns.length === 0 ? (
              <p className="text-[12.5px] py-2" style={{ color: "var(--ink-muted)" }}>
                {runs.length === 0
                  ? "아직 기록된 작동 내역이 없어요. ‘정리할 파일’에서 ‘새 파일 찾기’를 눌러 첫 기록을 남겨 보세요."
                  : "현재 필터에 해당하는 기록이 없어요."}
              </p>
            ) : (
              <div className="grid grid-cols-12 gap-1.5" role="list">
                {filteredRuns.slice(0, 24).map((run) => {
                  const selected = run.run_id === effectiveRunId;
                  const failed =
                    run.status === "FAILED" || run.recovery_stage === "ESCALATE";
                  const recovered =
                    !failed &&
                    run.recovery_stage &&
                    run.recovery_stage !== "NONE";
                  const color = failed
                    ? "var(--blocked)"
                    : recovered
                      ? "var(--pending)"
                      : "var(--safe)";
                  const label = run.subject_label || run.run_id;
                  return (
                    <button
                      key={run.run_id}
                      type="button"
                      onClick={() => setSelectedRunId(run.run_id)}
                      className="h-7 rounded-[4px] border transition-transform"
                      style={{
                        background: color,
                        borderColor: selected ? "var(--ink-primary)" : "transparent",
                        opacity: selected ? 1 : 0.72,
                        transform: selected ? "scaleY(1.08)" : "none",
                      }}
                      title={`${label} · ${formatRunStatusKo(run.status)} · ${run.total_latency_ms}ms`}
                      aria-label={`기록 ${label} (${formatRunStatusKo(run.status)})`}
                    />
                  );
                })}
              </div>
            )}
          </div>

          {/* 5-Stage Dynamic Recovery State Machine (Collapsible 36px Idle Strip) */}
          <div
            className="rounded-[10px] border shrink-0 overflow-hidden"
            style={{
              background: "var(--bg-panel)",
              borderColor: hasRecoveryTriggered
                ? activeRecoveryStage === "ESCALATE"
                  ? "var(--blocked-border)"
                  : "var(--pending-border)"
                : "var(--border-hairline)",
            }}
            data-testid="recovery-state-machine"
            data-recovery-state={hasRecoveryTriggered ? "active" : "idle"}
            data-expanded={isRecoveryExpanded ? "true" : "false"}
          >
            {!isRecoveryExpanded ? (
              <button
                type="button"
                onClick={toggleRecoveryExpanded}
                aria-expanded={false}
                data-testid="recovery-toggle-button"
                className="w-full h-9 px-3.5 flex items-center justify-between gap-2 text-[12.5px] transition-colors"
                style={{
                  background: "var(--bg-panel)",
                  color: "var(--ink-primary)",
                }}
              >
                <span className="inline-flex items-center gap-2 min-w-0 truncate">
                  <CheckCircle2
                    size={14}
                    style={{ color: "var(--safe)" }}
                    aria-hidden="true"
                  />
                  <span className="font-medium truncate">
                    문제 자동 복구 · 이상 없음
                  </span>
                </span>
                <span
                  className="inline-flex items-center gap-1 text-[12px] font-medium shrink-0"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  <span> · 5단계 보기</span>
                  <ChevronDown size={14} aria-hidden="true" />
                </span>
              </button>
            ) : (
              <div className="p-3.5 space-y-2.5">
                <div className="flex items-center justify-between gap-2 text-[12.5px]">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="font-semibold" style={{ color: "var(--ink-primary)" }}>
                      문제 자동 복구 (5단계)
                    </span>
                    {activeRecoveryStage === "NONE" ? (
                      <span
                        className="inline-flex items-center gap-1 text-[12px]"
                        style={{ color: "var(--safe)" }}
                      >
                        <CheckCircle2 size={13} aria-hidden="true" />
                        이상 없음
                      </span>
                    ) : (
                      <span
                        className="inline-flex items-center gap-1 text-[12px] font-mono-tabular font-medium"
                        style={{
                          color:
                            activeRecoveryStage === "ESCALATE"
                              ? "var(--blocked)"
                              : "var(--pending)",
                        }}
                      >
                        {activeRecoveryStage === "ESCALATE" ? (
                          <ShieldAlert size={13} aria-hidden="true" />
                        ) : (
                          <AlertTriangle size={13} aria-hidden="true" />
                        )}
                        {activeRecoveryStage}
                      </span>
                    )}
                  </div>

                  <button
                    type="button"
                    onClick={toggleRecoveryExpanded}
                    aria-expanded={true}
                    data-testid="recovery-toggle-button"
                    className="inline-flex items-center gap-1 text-[12px] font-medium px-2 py-0.5 rounded-[4px]"
                    style={{ color: "var(--ink-secondary)" }}
                  >
                    <span>접기</span>
                    <ChevronUp size={14} aria-hidden="true" />
                  </button>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-5 gap-1.5">
                  {RECOVERY_STAGES.map((stage) => {
                    const isActive = activeRecoveryStage === stage.id;
                    const wasVisited = visitedRecoveryStages.has(stage.id);
                    const isEscalate = stage.id === "ESCALATE";
                    const style = isActive
                      ? isEscalate
                        ? {
                            background: "var(--blocked-tint)",
                            borderColor: "var(--blocked)",
                            color: "var(--blocked)",
                          }
                        : {
                            background: "var(--pending-tint)",
                            borderColor: "var(--pending)",
                            color: "var(--pending)",
                          }
                      : wasVisited
                        ? {
                            background: "var(--pending-tint)",
                            borderColor: "var(--pending-border)",
                            color: "var(--pending)",
                          }
                        : {
                            background: "var(--bg-subtle)",
                            borderColor: "var(--border-hairline)",
                            color: "var(--ink-secondary)",
                          };

                    return (
                      <div
                        key={stage.id}
                        className="px-2 py-2 rounded-[6px] border text-center"
                        style={style}
                        data-testid={`recovery-stage-${stage.id}`}
                        data-active={isActive ? "true" : "false"}
                      >
                        <div className="font-mono-tabular text-[12px] font-semibold truncate">
                          {stage.id}
                        </div>
                        <div className="text-[12px] mt-0.5 truncate">{stage.labelKo}</div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        </div>
      </details>
    </div>
  );
}
