import { productScope } from "../../lib/productScope";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Battery,
  BatteryCharging,
  Check,
  CheckCircle2,
  Copy,
  Cpu,
  HardDrive,
  MemoryStick,
  RefreshCw,
  ShieldAlert,
  Terminal,
  Wrench,
} from "lucide-react";
import { executeOptimize, planOptimize } from "../../lib/apiClient";
import { DevDetails } from "../../lib/devMode";
import { formatApiErrorKo, type FriendlyErrorKo } from "../../lib/errorEmpathy";
import type {
  NotifyFn,
  OptimizeActionPreview,
  OptimizeActionResult,
  OptimizePlanResponse,
  SystemStatusSnapshot,
} from "../../lib/types";
import { formatMemoryUsage, memoryHeadroom } from "../../lib/format";
import { hasMeasurement } from "./statusMeasurement";
import "./MaintenancePanel.css";

export interface MaintenancePanelProps {
  snapshot: SystemStatusSnapshot | null;
  statusLoading?: boolean;
  statusError?: FriendlyErrorKo | null;
  onRefreshStatus: () => Promise<void> | void;
  onMutated?: () => Promise<void> | void;
  onNotify?: NotifyFn;
}

type OptimizeOutcome = OptimizeActionPreview["outcome"];

const OUTCOME_LABELS: Record<OptimizeOutcome, string> = {
  applied: "적용됐어요",
  unchanged: "이미 최적 상태예요",
  skipped: "건너뛰었어요",
  unavailable: "지금 확인할 수 없어요",
  attention: "점검이 필요해요",
  failed: "실행하지 못했어요",
};

function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) {
    return "측정 안 됨";
  }
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

function getThermalLabel(t: SystemStatusSnapshot["thermal_state"]): string {
  switch (t) {
    case "nominal":
      return "안정";
    case "fair":
      return "약간 따뜻함";
    case "serious":
      return "높음";
    case "critical":
      return "매우 높음";
  }
}

function getPowerLabel(p: SystemStatusSnapshot["power_source"]): string {
  switch (p) {
    case "ac":
      return "전원 연결됨";
    case "battery":
      return "배터리 사용 중";
    default:
      return "확인 안 됨";
  }
}

export function MaintenancePanel({
  snapshot,
  statusLoading = false,
  statusError = null,
  onRefreshStatus,
  onMutated,
  onNotify,
}: MaintenancePanelProps) {
  const [optPlan, setOptPlan] = useState<OptimizePlanResponse | null>(null);
  const [cachedActions, setCachedActions] = useState<OptimizeActionPreview[]>([]);
  const [loadingOpt, setLoadingOpt] = useState(false);
  const [selectedActionIds, setSelectedActionIds] = useState<Set<string>>(new Set());
  const [previewConfirmed, setPreviewConfirmed] = useState(false);
  const [executingOpt, setExecutingOpt] = useState(false);
  const [resultsByAction, setResultsByAction] = useState<Record<string, OptimizeActionResult>>({});
  const [optError, setOptError] = useState<FriendlyErrorKo | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [copyAnnouncement, setCopyAnnouncement] = useState("");

  const hasSnapshot = hasMeasurement(snapshot);
  const alerts = snapshot?.process_alerts;

  const topMemoryGroups = useMemo(
    () => snapshot?.top_memory_groups ?? [],
    [snapshot],
  );
  const osDaemonFlags = useMemo(
    () => snapshot?.os_daemon_flags ?? [],
    [snapshot],
  );
  const danglingAgents = useMemo(
    () => snapshot?.dangling_launch_agents ?? [],
    [snapshot],
  );
  const isPartialStatus =
    hasSnapshot &&
    (snapshot.launch_agents_complete === false || snapshot.zombie_parents_complete === false);
  const hasCausalFindings =
    topMemoryGroups.length > 0 ||
    osDaemonFlags.length > 0 ||
    danglingAgents.length > 0 ||
    (hasSnapshot && snapshot.memory_pressure !== "normal");
  const causalCardState: "loading" | "error" | "partial" | "empty" | "success" =
    statusLoading && !hasSnapshot
      ? "loading"
      : !hasSnapshot || statusError
        ? "error"
        : isPartialStatus
          ? "partial"
          : !hasCausalFindings
            ? "empty"
            : "success";

  const loadOptimizePlan = useCallback(async (options?: { preserveError?: boolean }) => {
    setLoadingOpt(true);
    if (!options?.preserveError) {
      setOptError(null);
    }
    setPreviewConfirmed(false);
    try {
      const plan = await planOptimize({});
      setOptPlan(plan);
      setCachedActions(plan.executable_actions ?? []);
      const defaults = new Set<string>(
        (plan.executable_actions ?? [])
          .filter((a) => a.selectable && a.selected_by_default)
          .map((a) => a.action_id),
      );
      setSelectedActionIds(defaults);
    } catch (err) {
      setOptPlan(null);
      setSelectedActionIds(new Set());
      if (!options?.preserveError) {
        setOptError(formatApiErrorKo(err));
      }
    } finally {
      setLoadingOpt(false);
    }
  }, []);

  useEffect(() => {
    if (productScope.systemChanges) void loadOptimizePlan();
  }, [loadOptimizePlan]);

  const executableActions = useMemo(
    () =>
      optPlan?.executable_actions ??
      (Object.keys(resultsByAction).length > 0 ? cachedActions : []),
    [optPlan, cachedActions, resultsByAction],
  );
  const handoffActions = useMemo(
    () => optPlan?.handoff_actions ?? [],
    [optPlan],
  );

  const toggleAction = (actionId: string) => {
    setPreviewConfirmed(false);
    setSelectedActionIds((prev) => {
      const next = new Set(prev);
      if (next.has(actionId)) next.delete(actionId);
      else next.add(actionId);
      return next;
    });
  };

  const handleOpenPreview = async () => {
    if (!optPlan) {
      await loadOptimizePlan();
    }
    setPreviewConfirmed(true);
  };

  const handleExecuteOptimize = async () => {
    if (!optPlan || selectedActionIds.size === 0 || executingOpt) return;
    setExecutingOpt(true);
    setOptError(null);
    try {
      const res = await executeOptimize({
        plan_id: optPlan.plan_id,
        approval_token: optPlan.approval_grant.token,
        selected_item_ids: Array.from(selectedActionIds),
      });
      const map: Record<string, OptimizeActionResult> = {};
      for (const r of res.results ?? []) {
        map[r.action_id] = r;
      }
      setResultsByAction(map);
      setPreviewConfirmed(false);
      onNotify?.(
        `점검 ${res.results?.length ?? 0}건 실행을 마쳤어요.`,
        "safe",
      );
      await loadOptimizePlan();
      if (onMutated) {
        await onMutated();
      } else {
        await onRefreshStatus();
      }
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setOptError(friendly);
      onNotify?.(`${friendly.title} — ${friendly.actionHint}`, "blocked");
      const status = (err as { status?: number })?.status;
      if (status === 403 || status === 409) {
        await loadOptimizePlan({ preserveError: true });
      }
    } finally {
      setExecutingOpt(false);
    }
  };

  const handleCopyCommand = async (actionId: string, command: string) => {
    try {
      await navigator.clipboard?.writeText(command);
    } catch {
      // Clipboard API may be restricted in headless/test environments
    }
    setCopiedId(actionId);
    setCopyAnnouncement("명령어를 복사했어요");
    onNotify?.("명령어를 복사했어요", "safe");
    window.setTimeout(() => {
      setCopiedId((curr) => (curr === actionId ? null : curr));
    }, 2000);
  };

  return (
    <div className="dahri-maint-panel" data-testid="maintenance-panel">
      {hasSnapshot && (
        <div className="dahri-maint-header-card">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <Activity size={16} style={{ color: "var(--accent)" }} aria-hidden="true" />
              <h2 className="text-[15px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                Mac 상태 점검
              </h2>
              <time dateTime={snapshot.captured_at} className="text-[12px] tabular-nums" style={{ color: "var(--ink-secondary)" }}>
                {new Date(snapshot.captured_at).toLocaleString("ko-KR", {
                  month: "long", day: "numeric", hour: "numeric", minute: "2-digit",
                })} 측정
              </time>
            </div>
            {snapshot.bottleneck_level !== "calm" && (
              <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                {snapshot.bottleneck_summary_ko}
              </p>
            )}
          </div>
          <button
            type="button"
            disabled={statusLoading}
            onClick={() => void onRefreshStatus()}
            className="dahri-btn-secondary"
            data-testid="maint-refresh-status"
          >
            <RefreshCw size={13} className={statusLoading ? "animate-spin" : ""} aria-hidden="true" />
            <span>{statusLoading ? "측정 중…" : "상태 다시 측정"}</span>
          </button>
        </div>
      )}

      {/* 5-State Causal Diagnosis Card (Loading / Empty / Error / Partial / Success) */}
      <section
        aria-label="원인 진단"
        className="dahri-diag-card"
        data-testid="causal-diagnosis-card"
        data-state={causalCardState}
      >
        <div className="dahri-diag-head">
          <span className="dahri-diag-title">
            <MemoryStick size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
            {hasSnapshot ? "느려짐 · 메모리 원인 진단" : "Mac 상태 점검"}
          </span>
          {hasSnapshot && (
            <span className="dahri-app-pill">
              메모리 여유 {memoryHeadroom[snapshot.memory_pressure]}
            </span>
          )}
        </div>

        {causalCardState === "loading" ? (
          <p className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
            Mac 상태를 확인하고 있어요
          </p>
        ) : causalCardState === "error" ? (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-[13px]" style={{ color: "var(--blocked)" }}>
                {snapshot?.source === "fallback"
                  ? "일부 항목을 측정하지 못해 Mac 상태 점수를 표시할 수 없어요."
                  : "상태를 읽지 못했어요"}
              </p>
              <button
                type="button"
                onClick={() => void onRefreshStatus()}
                className="dahri-btn-secondary"
                data-testid="causal-retry-button"
              >
                다시 확인
              </button>
            </div>
            {statusError && (
              <DevDetails
                summary={<span className="text-[12px] cursor-pointer" style={{ color: "var(--ink-muted)" }}>기술 세부 정보</span>}
                testId="causal-error-dev-details"
              >
                <p className="font-mono-tabular text-[11.5px] mt-1" style={{ color: "var(--ink-muted)" }}>
                  {`${statusError.code}: ${statusError.cause}`}
                </p>
              </DevDetails>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            {causalCardState === "partial" && (
              <div
                className="rounded-[6px] border px-3 py-2 text-[12.5px] flex items-center gap-2"
                style={{
                  background: "var(--pending-tint)",
                  borderColor: "var(--pending-border)",
                  color: "var(--ink-primary)",
                }}
                data-testid="causal-partial-notice"
              >
                <AlertTriangle size={14} style={{ color: "var(--pending)" }} aria-hidden="true" />
                <span>일부 백그라운드 목록은 권한이 필요해요</span>
              </div>
            )}

            {snapshot?.causal_summary_ko && (
              <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                {snapshot.causal_summary_ko}
              </p>
            )}

            {topMemoryGroups.length > 0 && (
              <div className="dahri-diag-sublist" data-testid="causal-top-memory-groups">
                <div className="text-[11.5px] font-medium" style={{ color: "var(--ink-muted)" }}>
                  메모리를 많이 쓰는 앱 묶음 (상위 5개)
                </div>
                {topMemoryGroups.slice(0, 5).map((grp) => (
                  <div key={grp.bundle_id ?? grp.group_name} className="space-y-1">
                    <div className="dahri-diag-proc-row">
                      <span className="dahri-diag-proc-name">
                        {grp.group_name}
                        {grp.process_count > 1 ? ` (${grp.process_count}개 프로세스)` : ""}
                      </span>
                      <span className="dahri-diag-proc-val">
                        {`${formatBytes(grp.memory_bytes)} · CPU ${grp.cpu_percent.toFixed(1)}%`}
                      </span>
                    </div>
                    {grp.bundle_id && (
                      <DevDetails
                        summary={<span className="text-[11px] cursor-pointer" style={{ color: "var(--ink-muted)" }}>식별자 보기</span>}
                      >
                        <div className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                          {grp.bundle_id}
                        </div>
                      </DevDetails>
                    )}
                  </div>
                ))}
              </div>
            )}

            {osDaemonFlags.length > 0 && (
              <div className="dahri-diag-sublist" data-testid="causal-os-daemons">
                <div className="text-[11.5px] font-medium" style={{ color: "var(--ink-muted)" }}>
                  시스템 인덱싱 · 동기화 부하
                </div>
                {osDaemonFlags.map((flag) => (
                  <div key={`${flag.daemon}-${flag.pid}`} className="space-y-1">
                    <div className="dahri-diag-proc-row">
                      <span>{flag.label_ko || flag.daemon}</span>
                      <span className="dahri-diag-proc-val" style={{ color: "var(--pending)" }}>
                        {`CPU ${flag.cpu_percent.toFixed(1)}%`}
                      </span>
                    </div>
                    <DevDetails
                      summary={<span className="text-[11px] cursor-pointer" style={{ color: "var(--ink-muted)" }}>프로세스 정보</span>}
                    >
                      <div className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                        {`${flag.daemon} (PID ${flag.pid})`}
                      </div>
                    </DevDetails>
                  </div>
                ))}
              </div>
            )}

            {danglingAgents.length > 0 && (
              <div className="dahri-diag-sublist" data-testid="causal-dangling-agents">
                <div className="text-[11.5px] font-medium" style={{ color: "var(--ink-muted)" }}>
                  앱은 지웠지만 백그라운드 실행 목록에 남아 있어요
                </div>
                {danglingAgents.map((agent) => {
                  const cmd = agent.terminal_handoff?.command ?? "";
                  const isCopied = copiedId === `agent-${agent.label}`;
                  return (
                    <div
                      key={agent.label}
                      className="rounded-[6px] border px-3 py-2 space-y-1.5"
                      style={{
                        background: "var(--bg-canvas)",
                        borderColor: "var(--border-hairline)",
                      }}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[12.5px]">
                        <span className="font-medium" style={{ color: "var(--ink-primary)" }}>
                          {agent.terminal_handoff?.title ?? "남아 있는 백그라운드 항목"}
                        </span>
                        {cmd && (
                          <button
                            type="button"
                            onClick={() => void handleCopyCommand(`agent-${agent.label}`, cmd)}
                            className="dahri-btn-secondary"
                            data-testid={`copy-dangling-agent-${agent.label}`}
                          >
                            {isCopied ? (
                              <>
                                <Check size={13} style={{ color: "var(--safe)" }} aria-hidden="true" />
                                <span>명령어를 복사했어요</span>
                              </>
                            ) : (
                              <>
                                <Copy size={13} aria-hidden="true" />
                                <span>명령어 복사</span>
                              </>
                            )}
                          </button>
                        )}
                      </div>
                      {cmd && <code className="dahri-handoff-code block">{cmd}</code>}
                      <DevDetails
                        summary={<span className="text-[11px] cursor-pointer" style={{ color: "var(--ink-muted)" }}>세부 경로 · 종료 코드</span>}
                      >
                        <div className="font-mono-tabular text-[11px] space-y-0.5" style={{ color: "var(--ink-muted)" }}>
                          <div>{`label: ${agent.label} (exit=${agent.last_exit_status})`}</div>
                          <div>{`plist: ${agent.plist_path}`}</div>
                          <div>{`missing binary: ${agent.program_path}`}</div>
                        </div>
                      </DevDetails>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Live 2-Column Diagnostic Cards */}
      {hasSnapshot && (
        <div className="dahri-maint-grid" data-testid="maint-diagnostic-grid">
          {/* Card 1: CPU P/E + Sustained High-CPU Alerts */}
          <section className="dahri-diag-card" aria-label="CPU와 작업 부하">
            <div className="dahri-diag-head">
              <span className="dahri-diag-title">
                <Cpu size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
                CPU · 작업 부하
              </span>
              <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
                {`P코어 ${snapshot.p_core_count ?? 0} · E코어 ${snapshot.e_core_count ?? 0}`}
              </span>
            </div>

            <div className="dahri-diag-kv-grid">
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">전체 사용률</div>
                <div className="dahri-diag-v">{`${(snapshot.cpu_percent ?? 0).toFixed(1)}%`}</div>
              </div>
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">지속 고부하 알림</div>
                <div
                  className="dahri-diag-v"
                  style={{
                    color: !alerts ? "var(--ink-muted)" : alerts.length ? "var(--pending)" : "var(--safe)",
                  }}
                >
                  {alerts ? `${alerts.length}건` : "확인 불가"}
                </div>
              </div>
            </div>

            {alerts && alerts.length > 0 && (
              <div className="space-y-1.5" data-testid="maint-cpu-alerts">
                {alerts.map((alert) => (
                  <div
                    key={alert.pid}
                    className="rounded-[6px] border px-2.5 py-2 text-[12px] space-y-0.5"
                    style={{
                      background: "var(--pending-tint)",
                      borderColor: "var(--pending-border)",
                      color: "var(--ink-primary)",
                    }}
                  >
                    <div className="flex items-center justify-between gap-2 font-mono-tabular font-semibold">
                      <span className="truncate">{alert.command}</span>
                      <span style={{ color: "var(--pending)" }}>
                        {`${alert.cpu_percent.toFixed(1)}% · ${alert.consecutive_samples}회 연속`}
                      </span>
                    </div>
                    <div style={{ color: "var(--ink-secondary)" }}>{alert.reason_ko}</div>
                  </div>
                ))}
              </div>
            )}

            {(snapshot.top_cpu_processes?.length ?? 0) > 0 && (
              <div className="dahri-diag-sublist">
                <div className="text-[11.5px] font-medium" style={{ color: "var(--ink-muted)" }}>
                  CPU 사용 상위 프로세스
                </div>
                {snapshot.top_cpu_processes!.slice(0, 4).map((proc) => (
                  <div key={proc.pid} className="dahri-diag-proc-row">
                    <span className="dahri-diag-proc-name">{proc.command}</span>
                    <span className="dahri-diag-proc-val">{`${proc.cpu_percent.toFixed(1)}%`}</span>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Card 2: Memory / Pressure / Swap */}
          <section className="dahri-diag-card" aria-label="메모리 사용량과 스왑">
            <div className="dahri-diag-head">
              <span className="dahri-diag-title">
                <MemoryStick size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
                메모리 사용량과 스왑
              </span>
              <span
                className="dahri-app-pill"
                data-tone={snapshot.memory_pressure === "normal" ? "safe" : "pending"}
              >
                여유 {memoryHeadroom[snapshot.memory_pressure]}
              </span>
            </div>

            <div className="dahri-diag-kv-grid">
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">사용 중 · 전체</div>
                <div className="dahri-diag-v">
                  {formatMemoryUsage(snapshot.memory_used_bytes, snapshot.memory_total_bytes)}
                </div>
              </div>
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">스왑 사용</div>
                <div className="dahri-diag-v">{formatBytes(snapshot.swap_used_bytes)}</div>
              </div>
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">고정(와이어드) 메모리</div>
                <div className="dahri-diag-v">{formatBytes(snapshot.memory_wired_bytes)}</div>
              </div>
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">압축된 메모리</div>
                <div className="dahri-diag-v">{formatBytes(snapshot.memory_compressed_bytes)}</div>
              </div>
            </div>

            {(snapshot.top_memory_processes?.length ?? 0) > 0 && (
              <div className="dahri-diag-sublist">
                <div className="text-[11.5px] font-medium" style={{ color: "var(--ink-muted)" }}>
                  메모리 사용 상위 프로세스
                </div>
                {snapshot.top_memory_processes!.slice(0, 4).map((proc) => (
                  <div key={proc.pid} className="dahri-diag-proc-row">
                    <span className="dahri-diag-proc-name">{proc.command}</span>
                    <span className="dahri-diag-proc-val">{formatBytes(proc.memory_bytes)}</span>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Card 3: APFS Free / Purgeable / Snapshots */}
          <section className="dahri-diag-card" aria-label="Mac 저장 공간">
            <div className="dahri-diag-head">
              <span className="dahri-diag-title">
                <HardDrive size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
                Mac 저장 공간
              </span>
            </div>

            <div className="dahri-diag-kv-grid">
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">바로 쓸 수 있는 공간</div>
                <div className="dahri-diag-v">{formatBytes(snapshot.disk_free_bytes)}</div>
              </div>
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">macOS 자동 회수 가능</div>
                <div className="dahri-diag-v">{formatBytes(snapshot.disk_purgeable_bytes)}</div>
              </div>
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">로컬 스냅샷</div>
                <div className="dahri-diag-v">{`${snapshot.local_snapshot_count ?? 0}개`}</div>
              </div>
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">전체 디스크</div>
                <div className="dahri-diag-v">{formatBytes(snapshot.disk_total_bytes)}</div>
              </div>
            </div>
          </section>

          {/* Card 4: Battery / Thermal / Zombies / 휴지통 추정 */}
          <section className="dahri-diag-card" aria-label="배터리, 발열, 프로세스와 휴지통">
            <div className="dahri-diag-head">
              <span className="dahri-diag-title">
                {snapshot.battery_charging ? (
                  <BatteryCharging size={15} style={{ color: "var(--safe)" }} aria-hidden="true" />
                ) : (
                  <Battery size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
                )}
                배터리 · 발열 · 프로세스 · 휴지통
              </span>
              <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
                {getPowerLabel(snapshot.power_source)}
              </span>
            </div>

            <div className="dahri-diag-kv-grid">
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">배터리</div>
                <div className="dahri-diag-v">
                  {snapshot.battery_percent != null
                    ? `${Math.round(snapshot.battery_percent)}%${snapshot.battery_charging ? " · 충전 중" : ""}`
                    : "연결 정보 없음"}
                </div>
              </div>
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">발열 상태</div>
                <div className="dahri-diag-v">{getThermalLabel(snapshot.thermal_state)}</div>
              </div>
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">종료되지 않은 잔여 프로세스</div>
                <div className="dahri-diag-v">{`${snapshot.zombie_count ?? 0}개`}</div>
              </div>
              <div className="dahri-diag-kv">
                <div className="dahri-diag-k">휴지통 추정</div>
                <div className="dahri-diag-v">{formatBytes(snapshot.trash_approx_bytes)}</div>
              </div>
            </div>

            {!snapshot.trash_approx_complete && (
              <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                휴지통 용량은 대략적인 추정치예요.
              </p>
            )}
            {!snapshot.zombie_parents_complete && (
              <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                일부 상위 프로세스 이름은 권한 제한으로 확인하지 못했어요.
              </p>
            )}
          </section>
        </div>
      )}

      {productScope.systemChanges && <>
      {/* Optimize Error */}
      {optError && (
        <div role="alert" className="dahri-cleanup-banner" data-tone="blocked">
          <ShieldAlert size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="dahri-cleanup-banner-body">
            <strong>{optError.title}</strong>
            <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
              {`${optError.cause} ${optError.actionHint}`}
            </span>
          </div>
        </div>
      )}

      {/* Screen-reader / visible live region for clipboard copy */}
      <div
        role="status"
        aria-live="polite"
        className={copyAnnouncement ? "dahri-cleanup-banner" : "sr-only"}
        data-tone={copyAnnouncement ? "safe" : undefined}
        data-testid="copy-handoff-status"
      >
        {copyAnnouncement && (
          <>
            <CheckCircle2 size={15} className="shrink-0 mt-0.5" aria-hidden="true" />
            <span>{copyAnnouncement}</span>
          </>
        )}
      </div>

      {/* Section A: Immediately Executable Optimize Tasks */}
      <section
        aria-label="바로 실행 가능한 점검"
        className="dahri-optimize-card"
        data-testid="optimize-executable-section"
      >
        <div className="dahri-optimize-head">
          <div className="space-y-0.5">
            <div className="flex items-center gap-2">
              <Wrench size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
              <h3 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                바로 실행 가능한 점검
              </h3>
            </div>
            <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
              관리자 비밀번호 없이 다리가 바로 확인하고 정리할 수 있는 항목이에요.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={loadingOpt || executingOpt}
              onClick={() => void loadOptimizePlan()}
              className="dahri-btn-secondary"
              data-testid="optimize-rescan-button"
            >
              <RefreshCw size={13} className={loadingOpt ? "animate-spin" : ""} aria-hidden="true" />
              <span>다시 확인하기</span>
            </button>
            <button
              type="button"
              disabled={!optPlan || loadingOpt || executingOpt || selectedActionIds.size === 0}
              onClick={() => void handleOpenPreview()}
              className="dahri-btn-primary"
              data-testid="optimize-preview-button"
            >
              <span>미리보기</span>
            </button>
          </div>
        </div>

        {previewConfirmed && optPlan && selectedActionIds.size > 0 && (
          <div
            className="dahri-cleanup-confirm-box"
            data-testid="optimize-confirm-panel"
          >
            <strong className="text-[13.5px]" style={{ color: "var(--pending)" }}>
              {`선택한 점검 ${selectedActionIds.size}개를 실행할 준비가 됐어요`}
            </strong>
            <p className="text-[12.5px]" style={{ color: "var(--ink-primary)" }}>
              손상된 설정 파일은 Finder 휴지통으로 옮기고, 시스템 읽기 전용 점검은 변경 없이 결과만 기록해요.
            </p>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={loadingOpt || executingOpt}
                onClick={() => void handleExecuteOptimize()}
                className="dahri-btn-primary"
                data-testid="optimize-execute-button"
              >
                {executingOpt ? "점검 실행 중…" : "선택한 점검 실행"}
              </button>
              <button
                type="button"
                disabled={loadingOpt || executingOpt}
                onClick={() => setPreviewConfirmed(false)}
                className="dahri-btn-secondary"
              >
                취소
              </button>
            </div>
          </div>
        )}

        <div>
          {loadingOpt && !optPlan ? (
            <div className="p-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
              점검 가능한 항목을 살펴보고 있어요…
            </div>
          ) : executableActions.length === 0 ? (
            <div className="p-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
              표시할 점검 항목이 없어요.
            </div>
          ) : (
            executableActions.map((action) => {
              const result = resultsByAction[action.action_id];
              const outcome = result?.outcome ?? action.outcome;
              const checked = selectedActionIds.has(action.action_id);
              const detailText = result?.detail_ko || action.finding_summary_ko || action.description_ko;

              return (
                <div
                  key={action.action_id}
                  className="dahri-optimize-row"
                  data-testid={`optimize-action-${action.action_id}`}
                >
                  <label className="flex items-start gap-2.5 min-w-0 flex-1 cursor-pointer">
                    <input
                      type="checkbox"
                      disabled={!optPlan || !action.selectable || loadingOpt || executingOpt}
                      checked={checked}
                      onChange={() => toggleAction(action.action_id)}
                      className="mt-1 w-4 h-4 accent-[var(--accent)]"
                      aria-label={`${action.title_ko} 선택`}
                    />
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[13.5px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                          {action.title_ko}
                        </span>
                        <span className="dahri-app-pill">{action.category_ko}</span>
                        {action.finding_count > 0 && (
                          <span className="dahri-app-pill font-mono-tabular">
                            {`${action.finding_count}건`}
                          </span>
                        )}
                      </div>
                      <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                        {detailText}
                      </p>
                      {(action.target_paths?.length ?? 0) > 0 && (
                        <div
                          className="font-mono-tabular text-[11.5px] space-y-0.5"
                          style={{ color: "var(--ink-muted)" }}
                        >
                          {action.target_paths!.slice(0, 3).map((p) => (
                            <div key={p} className="truncate">
                              {p}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </label>

                  <span
                    className="dahri-outcome-pill"
                    data-outcome={outcome}
                    data-testid={`optimize-outcome-${action.action_id}`}
                  >
                    {OUTCOME_LABELS[outcome] ?? outcome}
                  </span>
                </div>
              );
            })
          )}
        </div>
      </section>

      {/* Section B: Read-Only Terminal Handoff Actions (sudo required) */}
      <section
        aria-label="터미널에서 직접 실행할 점검"
        className="dahri-optimize-card"
        data-testid="optimize-handoff-section"
      >
        <div className="dahri-optimize-head">
          <div className="space-y-0.5">
            <div className="flex items-center gap-2">
              <Terminal size={15} style={{ color: "var(--pending)" }} aria-hidden="true" />
              <h3 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                터미널에서 직접 실행할 점검
              </h3>
            </div>
            <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
              관리자 권한이 필요해 다리가 대신 실행하지 않아요. 명령어를 복사해 터미널에서 직접 실행해 주세요.
            </p>
          </div>
        </div>

        <div>
          {handoffActions.length === 0 ? (
            <div className="p-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
              터미널에서 직접 실행할 항목이 없어요.
            </div>
          ) : (
            handoffActions.map((action) => {
              const handoff = action.terminal_handoff;
              const cmd = handoff?.command ?? "";
              const isCopied = copiedId === action.action_id;

              return (
                <div
                  key={action.action_id}
                  className="dahri-optimize-row"
                  data-testid={`optimize-handoff-${action.action_id}`}
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[13.5px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                        {handoff?.title || action.title_ko}
                      </span>
                      <span className="dahri-app-pill" data-tone="pending">
                        <AlertTriangle size={11} aria-hidden="true" />
                        <span>터미널에서 직접 실행해 주세요</span>
                      </span>
                    </div>
                    <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                      {handoff?.reason || action.description_ko}
                    </p>
                    {handoff?.reversible_note && (
                      <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                        {handoff.reversible_note}
                      </p>
                    )}

                    {cmd && (
                      <div className="dahri-handoff-code-row">
                        <code className="dahri-handoff-code">{cmd}</code>
                        <button
                          type="button"
                          onClick={() => void handleCopyCommand(action.action_id, cmd)}
                          className="dahri-btn-secondary"
                          data-testid={`copy-handoff-${action.action_id}`}
                        >
                          {isCopied ? (
                            <>
                              <Check size={13} style={{ color: "var(--safe)" }} aria-hidden="true" />
                              <span>명령어를 복사했어요</span>
                            </>
                          ) : (
                            <>
                              <Copy size={13} aria-hidden="true" />
                              <span>명령어 복사</span>
                            </>
                          )}
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </section>
      </>}
    </div>
  );
}
