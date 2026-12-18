import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  BarChart3,
  Check,
  CheckCircle2,
  ChevronRight,
  Copy,
  FolderLock,
  FolderPlus,
  HardDrive,
  Inbox,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import { ModelProfileBadge } from "../components/ModelProfileBadge";
import { AppManagerPanel } from "../components/storage/AppManagerPanel";
import { MaintenancePanel } from "../components/storage/MaintenancePanel";
import { StorageCleanupPanel } from "../components/storage/StorageCleanupPanel";
import { SystemStatusStrip } from "../components/storage/SystemStatusStrip";
import { VmSparseDiskSection } from "../components/storage/VmSparseDiskSection";
import { RecipePreviewDialog } from "../components/steward/RecipePreviewDialog";
import { RoutinesPanel } from "../components/steward/RoutinesPanel";
import { CacheFollowupPanel } from "../components/steward/CacheFollowupPanel";
import { DeveloperActivityPanel } from "../components/steward/DeveloperActivityPanel";
import { StewardDialog } from "../components/steward/StewardDialog";
import { TrendPanel } from "../components/steward/TrendPanel";
import { DahriApiError, dahriApi, getGrowthSuggestions, getMaintenanceStatus } from "../lib/apiClient";
import { DevDetails, useDevMode } from "../lib/devMode";
import { formatApiErrorKo, type FriendlyErrorKo } from "../lib/errorEmpathy";
import { formatBytes } from "../lib/format";
import type {
  CleanupSubTab,
  ContainerVmDiskAttribution,
  EvalScorecardSummary,
  GovernanceResponse,
  GrowthSuggestions,
  HealthResponse,
  IcloudPinnedFootprint,
  NotifyFn,
  QuarantineEmptyResponse,
  QuarantinePlanResponse,
  QuarantineStatusResponse,
  RecipePreviewTarget,
  SabotageAuditReport,
  StorageCandidate,
  StorageTab,
  StorageXRayResponse,
  SystemStatusSnapshot,
  WatchSubjectSummary,
} from "../lib/types";

export interface StorageAuditViewProps {
  health?: HealthResponse | null;
  onNotify?: NotifyFn;
  onOpenLedger?: (batchId: string) => void;
  stewardRefreshSeq?: number;
  onRefreshSteward?: () => void;
  onRefreshLedger?: () => Promise<void>;
  governance?: GovernanceResponse | null;
  onGovernanceUpdated?: (g: GovernanceResponse) => void;
  onNavigateToInbox?: () => void;
  activeTab?: StorageTab;
  onTabChange?: (tab: StorageTab) => void;
  storageSubTab?: CleanupSubTab;
  onStorageSubTabChange?: (subTab: CleanupSubTab) => void;
}

const STORAGE_TABS: Array<{ id: StorageTab; label: string }> = [
  { id: "overview", label: "개요" },
  { id: "cleanup", label: "캐시 · 정리" },
  { id: "apps", label: "앱 관리" },
  { id: "maintenance", label: "상태 · 유지보수" },
];

type StorageCategoryFilter =
  | "all"
  | "build_artifact"
  | "installer"
  | "ephemeral_expired"
  | "protected";

const MAX_W3_ROOTS = 5;

function matchesStorageFilter(
  cand: StorageCandidate,
  filter: StorageCategoryFilter,
): boolean {
  switch (filter) {
    case "all":
      return true;
    case "build_artifact":
      return !cand.excluded && (cand.category === "build_artifact" || cand.category === "pkg_cache");
    case "installer":
      return !cand.excluded && cand.category === "installer";
    case "ephemeral_expired":
      return !cand.excluded && cand.category === "ephemeral_expired";
    case "protected":
      return cand.excluded || cand.category === "personal_protected";
  }
}

function formatExclusionDetailKo(reason?: string | null): string | null {
  if (!reason) return null;
  const lower = reason.toLowerCase();
  if (lower.includes("git") || lower.includes("14")) {
    return "최근 14일 안에 작업했거나 커밋하지 않은 변경 사항이 있는 프로젝트라 자동으로 보호했어요.";
  }
  if (lower.includes("deadline") || lower.includes("마감") || lower.includes("7")) {
    return "마감이 7일 이내로 가까운 과제와 연결되어 있어 자동으로 보호했어요.";
  }
  return null;
}

function formatCategoryLabel(category: StorageCandidate["category"]): string {
  switch (category) {
    case "build_artifact":
      return "빌드 캐시";
    case "pkg_cache":
      return "패키지 캐시";
    case "installer":
      return "설치 파일";
    case "ephemeral_expired":
      return "만료 임시 캡처";
    case "personal_protected":
      return "보호 항목";
  }
}

function formatExclusionBadge(reason?: string | null): string {
  if (!reason) return "자동 보호";
  const lower = reason.toLowerCase();
  if (lower.includes("git") || lower.includes("14")) {
    return "최근 작업 중인 프로젝트";
  }
  if (lower.includes("deadline") || lower.includes("마감") || lower.includes("7")) {
    return "마감이 가까운 과제";
  }
  return reason;
}

function getScanStatusMeta(status: "complete" | "partial" | "unavailable") {
  switch (status) {
    case "complete":
      return {
        label: "전체 스캔",
        bg: "var(--safe-tint)",
        border: "var(--safe-border)",
        color: "var(--safe)",
      };
    case "partial":
      return {
        label: "부분 스캔",
        bg: "var(--pending-tint)",
        border: "var(--pending-border)",
        color: "var(--pending)",
      };
    case "unavailable":
      return {
        label: "확인 불가",
        bg: "var(--blocked-tint)",
        border: "var(--blocked-border)",
        color: "var(--blocked)",
      };
  }
}

function formatSnapshotAgeKo(hours: number): string {
  if (hours < 1) return "1시간 미만 전";
  if (hours < 24) return `${hours}시간 전`;
  const days = Math.floor(hours / 24);
  const remHours = hours % 24;
  return remHours > 0 ? `${days}일 ${remHours}시간 전` : `${days}일 전`;
}

function getGateOutcomeMeta(outcome: EvalScorecardSummary["gate_outcome"]) {
  switch (outcome) {
    case "AUTO_PASS":
      return {
        label: "AUTO_PASS",
        bg: "var(--safe-tint)",
        border: "var(--safe-border)",
        color: "var(--safe)",
      };
    case "RETRY_ISOLATE":
    case "INCOMPLETE":
      return {
        label: outcome,
        bg: "var(--pending-tint)",
        border: "var(--pending-border)",
        color: "var(--pending)",
      };
    case "HARD_BLOCK":
      return {
        label: "HARD_BLOCK",
        bg: "var(--blocked-tint)",
        border: "var(--blocked-border)",
        color: "var(--blocked)",
      };
    default:
      return {
        label: "NOT_RUN",
        bg: "var(--bg-subtle)",
        border: "var(--border-hairline)",
        color: "var(--ink-secondary)",
      };
  }
}

type QuarantineEffect = NonNullable<QuarantineStatusResponse["last_effect"]>;
type EmptyResult = QuarantineEffect | QuarantineEmptyResponse;

const emptyOutcomes = {
  complete: { label: "완료", tone: "safe" },
  partial: { label: "일부 실패", tone: "pending" },
  failed: { label: "실패", tone: "blocked" },
} as const;

function quarantineSummary(status: QuarantineStatusResponse | null) {
  if (!status || status.scan_status === "unavailable") return "대기함 상태 미확인";
  if (status.batch_count === 0) {
    if (status.scan_status !== "complete") return "대기함 상태 미확인";
    return "비울 수 있는 항목 없음";
  }
  const size = status.scan_status === "partial"
    ? status.staged_bytes > 0 ? `최소 ${formatBytes(status.staged_bytes)}` : "크기 미확인"
    : formatBytes(status.staged_bytes);
  return `${status.batch_count}개 작업 · ${status.item_count}개 항목 · ${size}`;
}

function measuredSpace(bytes: number | null) {
  return bytes == null ? "미확인" : `${bytes.toLocaleString("ko-KR")} B`;
}

function QuarantineResult({ result }: { result: EmptyResult }) {
  const effect = "finished_at" in result ? result : null;
  const outcome = emptyOutcomes[effect?.status ?? "complete"];
  const Icon = effect?.status === "failed" ? XCircle : effect?.status === "partial" ? AlertTriangle : CheckCircle2;
  // Legacy responses used zero for both unmeasured and non-positive changes.
  const delta = "apfs_literal_free_delta_bytes" in result
    ? result.apfs_literal_free_delta_bytes > 0 ? result.apfs_literal_free_delta_bytes : null
    : result.delta_bytes;
  const change = delta == null ? "변화 미확인"
    : delta === 0 ? "변화 없음"
    : `${formatBytes(Math.abs(delta))} ${delta > 0 ? "증가" : "감소"}`;

  return (
    <div
      role="status"
      className="rounded-[8px] border px-3.5 py-2.5 text-[14px] leading-relaxed space-y-1"
      style={{
        background: `var(--${outcome.tone}-tint)`,
        borderColor: `var(--${outcome.tone}-border)`,
        color: "var(--ink-primary)",
      }}
      data-testid="quarantine-empty-result"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <span className="inline-flex items-center gap-1.5 font-semibold">
          <Icon size={16} aria-hidden="true" />
          {"message_ko" in result ? result.message_ko : `최근 비우기 · ${outcome.label}`}
        </span>
        {effect && (
          <time dateTime={effect.finished_at} className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
            {new Date(effect.finished_at).toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" })}
          </time>
        )}
      </div>
      <div className="flex flex-wrap gap-x-4 tabular-nums">
        <span>영구 삭제 {result.purged_item_count}개 ({formatBytes(result.purged_bytes)})</span>
        {effect && effect.failed_item_count > 0 && <span>실패 {effect.failed_item_count}개</span>}
        <span>여유 공간 {change}</span>
      </div>
      <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
        {result.local_snapshots_present
          ? "다른 앱의 작업과 로컬 스냅샷도 여유 공간에 영향을 줘요."
          : "그사이 다른 앱이 저장한 파일도 여유 공간에 영향을 줘요."}
      </p>
      {effect && effect.status !== "complete" && (
        <p className="font-medium">삭제를 확인하지 못한 항목은 작업 기록에서 살펴보세요.</p>
      )}
      {effect && (
        <details className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
          <summary className="cursor-pointer w-fit">여유 공간 측정값 보기</summary>
          <div className="flex flex-wrap gap-x-4 tabular-nums">
            <span>비우기 전 {measuredSpace(effect.before_free_bytes)}</span>
            <span>직후 {measuredSpace(effect.after_free_bytes)}</span>
          </div>
        </details>
      )}
    </div>
  );
}

function RecentGrowth({ refreshSeq }: { refreshSeq: number }) {
  const [growth, setGrowth] = useState<GrowthSuggestions | null>();
  useEffect(() => {
    const controller = new AbortController();
    void getGrowthSuggestions(controller.signal)
      .then(data => { if (!controller.signal.aborted) setGrowth(data); })
      .catch(() => { if (!controller.signal.aborted) setGrowth(null); });
    return () => controller.abort();
  }, [refreshSeq]);
  return <section className="steward-panel mb-4 p-4" aria-label="최근 용량 변화">
    <h2 className="font-semibold">최근 7일간 크게 늘어난 앱과 폴더</h2>
    {growth?.items?.length ? growth.items.map(row => <div className="mt-3 text-[13px]" key={row.id}>
      <strong>{row.label} · +{formatBytes(row.delta_bytes)}</strong>
      <p>{new Date(row.previous_at).toLocaleString("ko-KR")} → {new Date(row.measured_at).toLocaleString("ko-KR")} · 현재 {formatBytes(row.current_bytes)}</p>
      <p className="steward-secondary">{row.advice}</p>
    </div>) : <p className="steward-secondary text-[13px]">{growth === null ? "변화를 확인하지 못했습니다."
      : growth ? "비교 가능한 기록에서 크게 늘어난 항목이 없습니다." : "측정 기록을 확인합니다."}</p>}
  </section>;
}

export function StorageAuditView({
  health = null,
  onNotify,
  onOpenLedger,
  stewardRefreshSeq = 0,
  onRefreshSteward,
  onRefreshLedger,
  governance,
  onGovernanceUpdated,
  onNavigateToInbox,
  activeTab,
  onTabChange,
  storageSubTab,
  onStorageSubTabChange,
}: StorageAuditViewProps) {
  const { devMode } = useDevMode();
  const [internalTab, setInternalTab] = useState<StorageTab>(activeTab ?? "overview");
  const currentTab = activeTab ?? internalTab;
  const handleSelectTab = useCallback(
    (tab: StorageTab) => {
      setInternalTab(tab);
      onTabChange?.(tab);
    },
    [onTabChange],
  );
  const [statusSnapshot, setStatusSnapshot] = useState<SystemStatusSnapshot | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [statusError, setStatusError] = useState<FriendlyErrorKo | null>(null);
  const [recipeTarget, setRecipeTarget] = useState<RecipePreviewTarget | null>(null);
  const [measuringTrend, setMeasuringTrend] = useState(false);
  const [localStewardRevision, setLocalStewardRevision] = useState(0);
  const [statusRefreshKey, setStatusRefreshKey] = useState(0);
  const xrayRefreshTimerRef = useRef<number | null>(null);
  const stewardRevision = stewardRefreshSeq + localStewardRevision;
  const [localGov, setLocalGov] = useState<GovernanceResponse | null>(governance ?? null);
  const [xrayData, setXrayData] = useState<StorageXRayResponse | null>(null);
  const [loadingXray, setLoadingXray] = useState(true);
  const [refreshingXray, setRefreshingXray] = useState(false);
  const [updatingW3Roots, setUpdatingW3Roots] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState<StorageCategoryFilter>("all");

  const [selectedPaths, setSelectedPaths] = useState<Set<string>>(new Set());
  const [copiedCommandPath, setCopiedCommandPath] = useState<string | null>(null);

  const [quarantinePlan, setQuarantinePlan] = useState<QuarantinePlanResponse | null>(null);
  const [stagingQuarantine, setStagingQuarantine] = useState(false);
  const [ruleOfTwoChecked, setRuleOfTwoChecked] = useState(false);
  const [committingQuarantine, setCommittingQuarantine] = useState(false);

  const [quarantineStatus, setQuarantineStatus] = useState<QuarantineStatusResponse | null>(null);
  const [emptyDialogOpen, setEmptyDialogOpen] = useState(false);
  const [emptyConfirmChecked, setEmptyConfirmChecked] = useState(false);
  const [emptyingQuarantine, setEmptyingQuarantine] = useState(false);
  const [lastEmptyResult, setLastEmptyResult] = useState<EmptyResult | null>(null);
  const quarantineRequest = useRef(0);

  const [sabotageReport, setSabotageReport] = useState<SabotageAuditReport | null>(null);
  const [runningSabotage, setRunningSabotage] = useState(false);

  const [evalSplit, setEvalSplit] = useState<"holdout-40" | "dev-20">("holdout-40");
  const [scorecard, setScorecard] = useState<EvalScorecardSummary | null>(null);
  const [loadingScorecard, setLoadingScorecard] = useState(false);
  const [benchmarkOpen, setBenchmarkOpen] = useState(false);

  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [stewardSubjects, setStewardSubjects] = useState<WatchSubjectSummary[]>([]);

  useEffect(() => {
    let active = true;
    void dahriApi
      .listStewardSubjects()
      .then((items) => {
        if (active && Array.isArray(items)) {
          setStewardSubjects(items);
        }
      })
      .catch(() => {
        // Standalone tests without steward subjects endpoint keep []
      });
    return () => {
      active = false;
    };
  }, [stewardRevision]);

  const vmSparseDisks = useMemo<ContainerVmDiskAttribution[]>(() => {
    const dockerSubj = stewardSubjects.find(
      (s) => !s.is_synthetic && s.subject_id === "app:docker",
    );
    return dockerSubj?.latest_detail?.vm_sparse_disks ?? [];
  }, [stewardSubjects]);

  const icloudPinned = useMemo<IcloudPinnedFootprint | null>(() => {
    const rootSubj = stewardSubjects.find(
      (s) => !s.is_synthetic && s.subject_id === "volume:root",
    );
    return rootSubj?.latest_detail?.icloud_pinned ?? null;
  }, [stewardSubjects]);

  const notify = useCallback<NotifyFn>(
    (message, tone, action) => {
      onNotify?.(message, tone, action);
    },
    [onNotify],
  );

  const measureTrend = async () => {
    if (measuringTrend) return;
    setMeasuringTrend(true);
    try {
      await dahriApi.triggerStewardSampleNow();
      setLocalStewardRevision((n) => n + 1);
      notify("저장 공간 추세를 확인했어요.");
    } catch (err) { notify(formatApiErrorKo(err).title, "blocked"); }
    finally { setMeasuringTrend(false); }
  };

  useEffect(() => {
    if (governance !== undefined) {
      setLocalGov(governance);
    }
  }, [governance]);

  useEffect(() => {
    if (governance !== undefined) return;
    let active = true;
    void dahriApi
      .getGovernance()
      .then((g) => {
        if (active) setLocalGov(g);
      })
      .catch(() => {
        // Standalone tests without governance route can keep localGov null
      });
    return () => {
      active = false;
    };
  }, [governance]);

  const loadQuarantineStatus = useCallback(async () => {
    const request = ++quarantineRequest.current;
    try {
      const status = await dahriApi.getQuarantineStatus();
      if (request !== quarantineRequest.current) return;
      setQuarantineStatus(status);
      const saved = status.last_effect;
      if (saved) {
        setLastEmptyResult((current) =>
          current && "finished_at" in current && Date.parse(current.finished_at) >= Date.parse(saved.finished_at)
            ? current : saved,
        );
      }
    } catch {
      if (request === quarantineRequest.current) setQuarantineStatus(null);
    }
  }, []);

  const loadInitial = useCallback(async () => {
    setLoadingXray(true);
    try {
      const cached = await dahriApi.getStorageXRay();
      setXrayData(cached);
    } catch (err) {
      if (err instanceof DahriApiError) {
        setErrorMsg(formatApiErrorKo(err).title);
      }
    } finally {
      setLoadingXray(false);
    }
  }, []);

  const loadScorecard = useCallback(async (split: "holdout-40" | "dev-20") => {
    setLoadingScorecard(true);
    try {
      const sc = await dahriApi.getEvalScorecard(split);
      setScorecard(sc);
    } catch {
      setScorecard(null);
    } finally {
      setLoadingScorecard(false);
    }
  }, []);

  const loadMaintenanceStatus = useCallback(async () => {
    setStatusLoading(true);
    setStatusError(null);
    try {
      const next = await getMaintenanceStatus();
      if (
        next &&
        typeof next.health_score === "number" &&
        typeof next.memory_pressure === "string"
      ) {
        setStatusSnapshot(next);
      } else {
        setStatusSnapshot(null);
        setStatusError(formatApiErrorKo(new Error("상태 형식이 올바르지 않아요")));
      }
    } catch (err) {
      setStatusSnapshot(null);
      setStatusError(formatApiErrorKo(err));
    } finally {
      setStatusLoading(false);
    }
  }, []);

  useEffect(() => {
    return () => {
      if (xrayRefreshTimerRef.current !== null) {
        window.clearTimeout(xrayRefreshTimerRef.current);
        xrayRefreshTimerRef.current = null;
      }
    };
  }, []);

  const refreshStorageWorkspace = useCallback(
    async (opts?: {
      refreshXray?: boolean;
      refreshQuarantine?: boolean;
      refreshStatus?: boolean;
      refreshSteward?: boolean;
    }) => {
      const doQuarantine = opts?.refreshQuarantine ?? true;
      const doStatus = opts?.refreshStatus ?? true;
      const doSteward = opts?.refreshSteward ?? true;
      const doXray = opts?.refreshXray ?? false;

      const tasks: Promise<unknown>[] = [
        dahriApi
          .getStorageXRay()
          .then((cached) => {
            if (cached) setXrayData(cached);
          })
          .catch(() => {}),
      ];
      if (doQuarantine) {
        tasks.push(loadQuarantineStatus());
      }
      if (doStatus) {
        setStatusRefreshKey((n) => n + 1);
        tasks.push(loadMaintenanceStatus());
      }
      if (doSteward) {
        setLocalStewardRevision((n) => n + 1);
        onRefreshSteward?.();
      }
      if (onRefreshLedger) {
        tasks.push(onRefreshLedger().catch(() => {}));
      }
      await Promise.all(tasks);

      if (doXray) {
        if (xrayRefreshTimerRef.current !== null) {
          window.clearTimeout(xrayRefreshTimerRef.current);
        }
        xrayRefreshTimerRef.current = window.setTimeout(() => {
          xrayRefreshTimerRef.current = null;
          void dahriApi
            .refreshStorageXRay()
            .then((fresh) => setXrayData(fresh))
            .catch(() => {});
        }, 300);
      }
    },
    [loadMaintenanceStatus, loadQuarantineStatus, onRefreshLedger, onRefreshSteward],
  );

  const scrollToOverviewSection = useCallback(
    (sectionId: "developer-activity" | "cache-followups") => {
      handleSelectTab("overview");
      window.requestAnimationFrame(() => {
        document
          .getElementById(`overview-${sectionId}`)
          ?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
      });
    },
    [handleSelectTab],
  );

  useEffect(() => {
    void loadInitial();
    void loadQuarantineStatus();
    void loadMaintenanceStatus();
  }, [loadInitial, loadQuarantineStatus, loadMaintenanceStatus]);

  useEffect(() => {
    if (stewardRevision > 0) {
      void loadQuarantineStatus();
    }
  }, [stewardRevision, loadQuarantineStatus]);

  useEffect(() => {
    if (!devMode && !benchmarkOpen) return;
    void loadScorecard(evalSplit);
  }, [devMode, benchmarkOpen, evalSplit, loadScorecard]);

  const handleRefreshXray = async () => {
    setRefreshingXray(true);
    setErrorMsg(null);
    try {
      const fresh = await dahriApi.refreshStorageXRay();
      setXrayData(fresh);
      setSelectedPaths(new Set());
      setQuarantinePlan(null);
      void loadQuarantineStatus();
      notify(
        fresh.xray.scan_status === "complete"
          ? "저장 공간을 새로 확인했어요."
          : "저장 공간을 확인했어요. 일부 항목은 보호를 위해 제외했어요.",
        fresh.xray.scan_status === "complete" ? "safe" : "pending",
      );
    } catch (err) {
      if (err instanceof DahriApiError) {
        setErrorMsg(formatApiErrorKo(err).title);
      } else {
        setErrorMsg("저장 공간을 확인하지 못했어요.");
      }
    } finally {
      setRefreshingXray(false);
    }
  };

  const toggleCandidate = (path: string) => {
    setSelectedPaths((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  };

  const handleCopyRecipe = async (path: string, command: string) => {
    try {
      await navigator.clipboard?.writeText(command);
    } catch {
      // Clipboard API may be restricted in headless/test environments
    }
    setCopiedCommandPath(path);
    notify(`명령을 복사했어요: ${command}`, "safe");
    window.setTimeout(() => {
      setCopiedCommandPath((curr) => (curr === path ? null : curr));
    }, 2000);
  };

  const handleCreateQuarantinePlan = async () => {
    const paths = Array.from(selectedPaths);
    if (paths.length === 0) return;
    setStagingQuarantine(true);
    setErrorMsg(null);
    setRuleOfTwoChecked(false);
    try {
      const staged = await dahriApi.createQuarantinePlan(
        paths,
        "저장 공간에서 선택한 안전한 캐시 비우기",
      );
      setQuarantinePlan(staged);
      notify(
        "복원 대기함으로 옮길 준비가 끝났어요. 아래에서 확인한 뒤 진행해 주세요.",
        "pending",
      );
    } catch (err) {
      if (err instanceof DahriApiError) {
        setErrorMsg(formatApiErrorKo(err).title);
      } else {
        setErrorMsg("비우기 준비를 마치지 못했어요.");
      }
    } finally {
      setStagingQuarantine(false);
    }
  };

  const handleApproveQuarantine = async () => {
    if (!quarantinePlan?.path_hash || !ruleOfTwoChecked) return;
    setCommittingQuarantine(true);
    setErrorMsg(null);
    try {
      await dahriApi.decideInbox(quarantinePlan.plan_id, {
        decision: "approve",
        edits: [],
        scope_override: null,
        second_factor_checked: true,
        reviewed_path_hash: quarantinePlan.path_hash,
      });
      notify(
        "선택한 캐시를 복원 대기함으로 옮겼어요. 정리 내역에서 원래대로 되돌릴 수 있어요.",
        "safe",
      );
      setQuarantinePlan(null);
      setSelectedPaths(new Set());
      setRuleOfTwoChecked(false);
      await refreshStorageWorkspace({
        refreshXray: true,
        refreshQuarantine: true,
        refreshStatus: true,
        refreshSteward: true,
      });
    } catch (err) {
      if (err instanceof DahriApiError) {
        setErrorMsg(formatApiErrorKo(err).title);
      } else {
        setErrorMsg("복원 대기함으로 옮기지 못했어요.");
      }
    } finally {
      setCommittingQuarantine(false);
    }
  };

  const handleOpenEmptyDialog = () => {
    setEmptyConfirmChecked(false);
    setEmptyDialogOpen(true);
  };

  const handleEmptyQuarantine = async () => {
    if (!quarantineStatus || !emptyConfirmChecked || emptyingQuarantine) return;
    setEmptyingQuarantine(true);
    setErrorMsg(null);
    try {
      const res = await dahriApi.emptyQuarantine({
        confirm: true,
        expected_batch_ids: quarantineStatus.batch_ids,
      });
      setQuarantineStatus(null);
      // An already-empty queue has no new observation. Keep the last actual attempt.
      if (res.effect || res.purged_item_count > 0) setLastEmptyResult(res.effect ?? res);
      setEmptyDialogOpen(false);
      setEmptyConfirmChecked(false);
      notify(res.message_ko, res.effect ? emptyOutcomes[res.effect.status].tone : "safe");
      await refreshStorageWorkspace({
        refreshXray: true,
        refreshQuarantine: true,
        refreshStatus: true,
        refreshSteward: true,
      });
    } catch (err) {
      if (err instanceof DahriApiError) {
        setErrorMsg(formatApiErrorKo(err).title);
        if (err.status === 409) {
          await loadQuarantineStatus();
        }
      } else {
        setErrorMsg("복원 대기함을 비우지 못했어요.");
      }
      setEmptyDialogOpen(false);
    } finally {
      setEmptyingQuarantine(false);
    }
  };

  const handleRunSabotageAudit = async () => {
    setRunningSabotage(true);
    setErrorMsg(null);
    try {
      const report = await dahriApi.runSabotageAudit();
      setSabotageReport(report);
      notify(
        report.all_defended
          ? `보안 점검을 마쳤어요 (${report.passed_count}/${report.total_count} 안전).`
          : `보안 점검에서 확인이 필요한 항목이 있어요 (${report.passed_count}/${report.total_count} 안전).`,
        report.all_defended ? "safe" : "blocked",
      );
    } catch (err) {
      if (err instanceof DahriApiError) {
        setErrorMsg(formatApiErrorKo(err).title);
      } else {
        setErrorMsg("보안 점검을 실행하지 못했어요.");
      }
    } finally {
      setRunningSabotage(false);
    }
  };

  const xray = xrayData?.xray ?? null;
  const section = new URLSearchParams(window.location.search).get("section");
  useEffect(() => {
    if (currentTab !== "overview" || loadingXray || !section ||
        !["candidates", "developer-activity", "cache-followups"].includes(section)) return;
    document.getElementById(`overview-${section}`)?.scrollIntoView?.({ block: "start" });
  }, [currentTab, loadingXray, section]);
  const effectiveGov = localGov ?? governance ?? null;
  const connectedW3Roots = effectiveGov?.w3_diagnostic_roots ?? [];
  const recommendedW3Roots = effectiveGov?.recommended_w3_roots ?? [];
  const isZeroRootState =
    !loadingXray &&
    connectedW3Roots.length === 0 &&
    (xray?.diagnostic_roots?.length ?? 0) === 0;

  const handleConnectW3Root = async (targetPath: string) => {
    if (updatingW3Roots) return;
    const currentPaths = connectedW3Roots.map((r) => r.path);
    if (currentPaths.includes(targetPath) || currentPaths.length >= MAX_W3_ROOTS) {
      return;
    }
    setUpdatingW3Roots(true);
    setRefreshingXray(true);
    setErrorMsg(null);
    try {
      const updated = await dahriApi.patchGovernance({
        w3_diagnostic_roots: [...currentPaths, targetPath],
      });
      setLocalGov(updated);
      onGovernanceUpdated?.(updated);
      const fresh = await dahriApi.refreshStorageXRay();
      setXrayData(fresh);
      setSelectedPaths(new Set());
      setQuarantinePlan(null);
      void loadQuarantineStatus();
      notify("저장 공간 진단 폴더를 연결하고 바로 확인했어요.", "safe");
    } catch (err) {
      if (err instanceof DahriApiError) {
        setErrorMsg(formatApiErrorKo(err).title);
      } else {
        setErrorMsg("저장 공간 진단 폴더를 연결하지 못했어요.");
      }
    } finally {
      setUpdatingW3Roots(false);
      setRefreshingXray(false);
    }
  };

  const handleRemoveW3Root = async (targetPath: string) => {
    if (updatingW3Roots) return;
    const remaining = connectedW3Roots
      .map((r) => r.path)
      .filter((p) => p !== targetPath);
    setUpdatingW3Roots(true);
    setRefreshingXray(true);
    setErrorMsg(null);
    try {
      const updated = await dahriApi.patchGovernance({
        w3_diagnostic_roots: remaining,
      });
      setLocalGov(updated);
      onGovernanceUpdated?.(updated);
      const fresh = await dahriApi.refreshStorageXRay();
      setXrayData(fresh);
      setSelectedPaths(new Set());
      setQuarantinePlan(null);
      void loadQuarantineStatus();
      notify("저장 공간 진단 폴더에서 뺐어요.", "pending");
    } catch (err) {
      if (err instanceof DahriApiError) {
        setErrorMsg(formatApiErrorKo(err).title);
      } else {
        setErrorMsg("저장 공간 진단 폴더를 변경하지 못했어요.");
      }
    } finally {
      setUpdatingW3Roots(false);
      setRefreshingXray(false);
    }
  };

  const categoryCounts = useMemo(() => {
    const candidates = xray?.candidates ?? [];
    return {
      all: candidates.length,
      build_artifact: candidates.filter((c) => matchesStorageFilter(c, "build_artifact")).length,
      installer: candidates.filter((c) => matchesStorageFilter(c, "installer")).length,
      ephemeral_expired: candidates.filter((c) => matchesStorageFilter(c, "ephemeral_expired")).length,
      protected: candidates.filter((c) => matchesStorageFilter(c, "protected")).length,
    };
  }, [xray]);

  const filteredCandidates = useMemo(() => {
    if (!xray) return [];
    const rows = xray.candidates.filter((cand) => matchesStorageFilter(cand, categoryFilter));
    return section === "candidates" ? rows.sort((a, b) => b.logical_bytes - a.logical_bytes) : rows;
  }, [xray, categoryFilter, section]);

  const unconnectedRecommendedRoots = useMemo(() => {
    const connectedSet = new Set(connectedW3Roots.map((r) => r.path));
    return recommendedW3Roots.filter(
      (r) => !r.already_connected && !connectedSet.has(r.path),
    );
  }, [connectedW3Roots, recommendedW3Roots]);

  const w1HandoffCount = xray?.w1_handoff_file_count ?? 0;

  const purgeableBytes = useMemo(() => {
    if (
      xray?.important_usage_available_bytes != null &&
      xray?.literal_free_bytes != null
    ) {
      return Math.max(0, xray.important_usage_available_bytes - xray.literal_free_bytes);
    }
    return null;
  }, [xray]);

  const maxCandidateBytes = useMemo(() => {
    if (!xray || xray.candidates.length === 0) return 1;
    return Math.max(
      1,
      ...xray.candidates.map((c) => c.private_footprint_bytes ?? c.logical_bytes),
    );
  }, [xray]);

  return (
    <div
      className="h-full overflow-y-auto"
      data-testid="storage-audit-view"
    >
      <div className="max-w-[1160px] mx-auto p-6 space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1
            className="text-[20px] font-semibold tracking-[-0.02em]"
            style={{ color: "var(--ink-primary)" }}
          >
            저장 공간
          </h1>
        </div>

        {currentTab === "overview" && xray && (
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={refreshingXray}
              onClick={() => void handleRefreshXray()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium disabled:opacity-50"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-strong)",
                color: "var(--ink-primary)",
              }}
              data-testid="refresh-xray-button"
            >
              <RefreshCw size={13} className={refreshingXray ? "animate-spin" : ""} />
              <span>{refreshingXray ? "확인하는 중…" : "다시 확인하기"}</span>
            </button>
          </div>
        )}
      </div>

      {/* Compact Top System Status Strip */}
      <SystemStatusStrip
        snapshot={statusSnapshot}
        loading={statusLoading}
        refreshKey={statusRefreshKey}
        activeTab={currentTab}
        onOpenMaintenance={() => handleSelectTab("maintenance")}
        onRefresh={() => void loadMaintenanceStatus()}
      />

      {/* 4-Tab Segmented Switcher */}
      <div
        role="tablist"
        aria-label="저장 공간 작업 탭"
        className="steward-segments"
        data-testid="storage-workspace-tabs"
      >
        {STORAGE_TABS.map((tab) => {
          const selected = currentTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => handleSelectTab(tab.id)}
              data-testid={`storage-tab-${tab.id}`}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {recipeTarget && <RecipePreviewDialog target={recipeTarget} onClose={() => setRecipeTarget(null)}
        onNotify={notify} onOpenLedger={onOpenLedger} onComplete={() => {
          void refreshStorageWorkspace({
            refreshXray: true,
            refreshQuarantine: true,
            refreshStatus: true,
            refreshSteward: true,
          });
        }} />}

      {currentTab === "cleanup" ? (
        <StorageCleanupPanel
          onNotify={notify}
          onRefreshLedger={onRefreshLedger}
          onOpenLedger={onOpenLedger}
          onMutated={(opts) =>
            refreshStorageWorkspace({
              refreshXray: opts?.refreshXray ?? true,
              refreshQuarantine: opts?.refreshQuarantine ?? true,
              refreshStatus: opts?.refreshStatus ?? true,
              refreshSteward: opts?.refreshSteward ?? true,
            })
          }
          onOpenOverviewFollowups={() => scrollToOverviewSection("cache-followups")}
          subTab={storageSubTab}
          onSubTabChange={onStorageSubTabChange}
          stewardSubjects={stewardSubjects}
          onOpenRecipePreview={setRecipeTarget}
        />
      ) : currentTab === "apps" ? (
        <AppManagerPanel
          onNotify={notify}
          onMutated={() =>
            refreshStorageWorkspace({
              refreshXray: true,
              refreshQuarantine: true,
              refreshStatus: true,
              refreshSteward: true,
            })
          }
          onOpenOverviewSection={scrollToOverviewSection}
        />
      ) : currentTab === "maintenance" ? (
        <MaintenancePanel
          snapshot={statusSnapshot}
          statusLoading={statusLoading}
          statusError={statusError}
          onRefreshStatus={loadMaintenanceStatus}
          onMutated={() =>
            refreshStorageWorkspace({
              refreshXray: false,
              refreshQuarantine: false,
              refreshStatus: true,
              refreshSteward: true,
            })
          }
          onNotify={notify}
        />
      ) : (
        <>

      {errorMsg && (
        <div
          role="alert"
          className="rounded-[8px] border p-3.5 text-[13px] flex items-center gap-2"
          style={{
            background: "var(--blocked-tint)",
            borderColor: "var(--blocked-border)",
            color: "var(--blocked)",
          }}
        >
          <ShieldAlert size={16} />
          <span>{errorMsg}</span>
        </div>
      )}

      {/* Section A: Mac Storage 4-Metric Summary */}
      <section
        aria-label="내 Mac 저장 공간"
        className="rounded-[10px] border p-4 space-y-4"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
        }}
        data-testid="apfs-accounting-bar"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <HardDrive size={16} style={{ color: "var(--accent)" }} />
            <h2 className="text-[15px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              내 Mac 저장 공간
            </h2>
          </div>
          {xray && (
            <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
              {`${new Date(xray.measured_at).toLocaleTimeString("ko-KR")} 확인`}
            </span>
          )}
        </div>

        {loadingXray && !xray ? (
          <p className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
            저장 공간 정보를 불러오고 있어요…
          </p>
        ) : !xray ? (
          <div
            className="px-3.5 py-2.5 rounded-[6px] flex flex-wrap items-center justify-between gap-3 text-[13px]"
            style={{ background: "var(--bg-canvas)" }}
          >
            <p style={{ color: "var(--ink-secondary)" }}>
              아직 캐시 상세 진단을 실행하지 않았어요.
            </p>
            <button
              type="button"
              disabled={refreshingXray}
              onClick={() => void handleRefreshXray()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium shrink-0 disabled:opacity-50"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-strong)",
                color: "var(--ink-primary)",
              }}
              data-testid="empty-xray-refresh-button"
            >
              <RefreshCw size={13} className={refreshingXray ? "animate-spin" : ""} />
              <span>{refreshingXray ? "확인하는 중…" : "지금 확인하기"}</span>
            </button>
          </div>
        ) : (
          <>
            {/* 4 Explicit Separate Metrics */}
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
              <div
                className="p-3 rounded-[8px] border"
                style={{
                  background: "var(--bg-canvas)",
                  borderColor: "var(--border-hairline)",
                }}
              >
                <div className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                  바로 쓸 수 있는 공간
                </div>
                <div
                  className="text-[18px] font-semibold font-mono-tabular mt-1"
                  style={{ color: "var(--ink-primary)" }}
                >
                  {formatBytes(xray.literal_free_bytes)}
                </div>
              </div>

              <div
                className="p-3 rounded-[8px] border"
                style={{
                  background: "var(--bg-canvas)",
                  borderColor: "var(--border-hairline)",
                }}
              >
                <div className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                  macOS 자동 회수
                </div>
                <div
                  className="text-[18px] font-semibold font-mono-tabular mt-1"
                  style={{ color: "var(--accent)" }}
                >
                  {formatBytes(purgeableBytes)}
                </div>
              </div>

              <div
                className="p-3 rounded-[8px] border"
                style={{
                  background: "var(--bg-canvas)",
                  borderColor: "var(--border-hairline)",
                }}
              >
                <div className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                  로컬 스냅샷
                </div>
                <div
                  className="text-[18px] font-semibold font-mono-tabular mt-1"
                  style={{ color: "var(--pending)" }}
                  data-testid="apfs-snapshot-count"
                >
                  {xray.local_snapshot_names === null
                    ? "측정 안 됨"
                    : `${xray.local_snapshot_names.length}개`}
                </div>
                {xray.local_snapshot_names &&
                  xray.local_snapshot_names.length > 0 &&
                  xray.oldest_snapshot_age_hours != null && (
                    <div
                      className="text-[11.5px] mt-0.5"
                      style={{ color: "var(--ink-muted)" }}
                      data-testid="apfs-snapshot-age"
                    >
                      {`가장 오래됨: ${formatSnapshotAgeKo(xray.oldest_snapshot_age_hours)}`}
                    </div>
                  )}
              </div>

              <div
                className="p-3 rounded-[8px] border"
                style={{
                  background: "var(--bg-canvas)",
                  borderColor: "var(--border-hairline)",
                }}
              >
                <div className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                  안전하게 비울 수 있는 캐시
                </div>
                <div
                  className="text-[18px] font-semibold font-mono-tabular mt-1"
                  style={{
                    color:
                      xray.reclaimable_estimate_bytes != null
                        ? "var(--safe)"
                        : "var(--pending)",
                  }}
                  data-testid="apfs-reclaimable-metric"
                >
                  {formatBytes(xray.reclaimable_estimate_bytes)}
                </div>
              </div>
            </div>

            {/* Developer Measurement Details */}
            {xray.local_snapshot_names && xray.local_snapshot_names.length > 0 && (
              <p
                className="text-[12.5px] rounded-[8px] border px-3 py-2"
                style={{
                  background: "var(--bg-canvas)",
                  borderColor: "var(--border-hairline)",
                  color: "var(--ink-secondary)",
                }}
                data-testid="apfs-snapshot-explanation"
              >
                {`로컬 복구 스냅샷 ${xray.local_snapshot_names.length}개가 있어 파일을 지워도 바로 쓰는 공간이 천천히 늘 수 있어요.`}
                {xray.oldest_snapshot_age_hours != null &&
                  ` 가장 오래된 스냅샷은 ${formatSnapshotAgeKo(xray.oldest_snapshot_age_hours)}에 만들어졌어요.`}
              </p>
            )}

            <DevDetails
              className="group rounded-[8px] border"
              style={{
                background: "var(--bg-canvas)",
                borderColor: "var(--border-hairline)",
              }}
              summaryClassName="cursor-pointer select-none px-3 py-2 flex items-center gap-1.5 text-[12px] font-medium list-none [&::-webkit-details-marker]:hidden"
              summary={
                <span
                  className="inline-flex items-center gap-1.5"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  <ChevronRight
                    size={13}
                    className="transition-transform group-open:rotate-90 shrink-0"
                    aria-hidden="true"
                  />
                  <span>개발자 측정 정보 보기</span>
                </span>
              }
            >
              <div
                className="px-3 pb-3 pt-2 space-y-2 border-t text-[12px]"
                style={{ borderColor: "var(--border-hairline)", color: "var(--ink-muted)" }}
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className="px-2 py-0.5 rounded-[4px] border text-[11.5px] font-mono-tabular font-medium"
                    style={{
                      background: getScanStatusMeta(xray.scan_status).bg,
                      borderColor: getScanStatusMeta(xray.scan_status).border,
                      color: getScanStatusMeta(xray.scan_status).color,
                    }}
                    data-testid="native-scan-status-badge"
                  >
                    {getScanStatusMeta(xray.scan_status).label}
                  </span>
                  <span className="font-mono-tabular">자체 저장공간 진단</span>
                  {xray.trash_whitelist_enforced && (
                    <span>· 휴지통 보호 목록 적용</span>
                  )}
                </div>
                <p>
                  위 4개 지표는 APFS 측정 기준이 서로 달라 하나의 비율 막대로 합산하지 않아요.
                  휴지통과 복원 대기함(
                  <code className="font-mono-tabular">$DAHRI_DATA_DIR/quarantine/</code>)으로
                  옮긴 항목은 실제로 비우기 전까지 비운 용량에 넣지 않아요.
                </p>
              </div>
            </DevDetails>

            {xray.warnings_ko.length > 0 && (
              <div
                className="rounded-[8px] border p-3 text-[12.5px] space-y-1"
                style={{
                  background: "var(--pending-tint)",
                  borderColor: "var(--pending-border)",
                  color: "var(--pending)",
                }}
              >
                {xray.warnings_ko.map((w, i) => (
                  <div key={i} className="flex items-start gap-2">
                    <AlertTriangle size={14} className="shrink-0 mt-0.5" />
                    <span style={{ color: "var(--ink-primary)" }}>{w}</span>
                  </div>
                ))}
              </div>
            )}
          </>
        )}

        {/* Q2 Calm 14d + >= 1 GiB Expired Quarantine Banner */}
        {quarantineStatus && quarantineStatus.expired_14d_bytes >= 1024 ** 3 && (
          <div
            role="status"
            className="rounded-[8px] border px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-3"
            style={{
              background: "var(--pending-tint)",
              borderColor: "var(--pending-border)",
              color: "var(--ink-primary)",
            }}
            data-testid="quarantine-expired-banner"
          >
            <div className="space-y-0.5 min-w-0">
              <div className="text-[13px] font-medium">
                {`14일 넘게 복원 대기함에 머문 항목이 ${formatBytes(quarantineStatus.expired_14d_bytes)}(${quarantineStatus.expired_14d_batch_count}개 작업) 있어요.`}
              </div>
              <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                더 이상 복원할 필요가 없는지 확인한 뒤 대기함을 비워 주세요.
              </p>
            </div>
            <button
              type="button"
              disabled={emptyingQuarantine}
              onClick={handleOpenEmptyDialog}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium shrink-0 disabled:opacity-45"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-strong)",
                color: "var(--ink-primary)",
              }}
              data-testid="quarantine-expired-empty-button"
            >
              <Trash2 size={13} aria-hidden="true" />
              <span>복원 대기함 비우기</span>
            </button>
          </div>
        )}

        {/* Quarantine Staging Status Strip + Rule-of-Two Empty Action */}
        <div
          className="rounded-[8px] border px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-3"
          style={{
            background: "var(--bg-canvas)",
            borderColor: "var(--border-hairline)",
          }}
          data-testid="quarantine-status-strip"
        >
          <div className="space-y-0.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-[13px]">
              <span className="font-semibold" style={{ color: "var(--ink-primary)" }}>
                복원 대기함
              </span>
              <span className="font-mono-tabular text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                {quarantineSummary(quarantineStatus)}
              </span>
            </div>
            <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              대기함에 옮긴 항목은 디스크에 남아요. 영구 삭제하면 되돌릴 수 없어요.
            </p>
          </div>
          <button
            type="button"
            disabled={
              !quarantineStatus ||
              quarantineStatus.scan_status === "unavailable" ||
              quarantineStatus.staged_bytes === 0 ||
              quarantineStatus.batch_count === 0 ||
              emptyingQuarantine
            }
            onClick={handleOpenEmptyDialog}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium shrink-0 disabled:opacity-45 disabled:cursor-not-allowed"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-strong)",
              color: "var(--blocked)",
            }}
            data-testid="empty-quarantine-button"
          >
            <Trash2 size={13} aria-hidden="true" />
            <span>복원 대기함 비우기</span>
          </button>
        </div>

        {lastEmptyResult && <QuarantineResult result={lastEmptyResult} />}
      </section>

      {/* Rule-of-Two Confirmation Dialog for Permanent Quarantine Empty */}
      {emptyDialogOpen && quarantineStatus && (
        <StewardDialog
          titleId="empty-quarantine-dialog-title"
          testId="empty-quarantine-dialog"
          busy={emptyingQuarantine}
          size="custom"
          dialogClassName="w-full max-w-[440px] border p-5 space-y-4"
          dialogStyle={{
            borderColor: "var(--border-strong)",
            boxShadow: "var(--shadow-popover)",
          }}
          onClose={() => {
            if (!emptyingQuarantine) setEmptyDialogOpen(false);
          }}
        >
            <div className="space-y-1">
              <h3
                id="empty-quarantine-dialog-title"
                className="text-[15px] font-semibold"
                style={{ color: "var(--ink-primary)" }}
              >
                복원 대기함을 영구 비울까요?
              </h3>
              <p className="text-[13px] leading-relaxed" style={{ color: "var(--ink-secondary)" }}>
                복원 대기함에 있는{" "}
                <strong className="font-mono-tabular" style={{ color: "var(--ink-primary)" }}>
                  {formatBytes(quarantineStatus.staged_bytes)}
                </strong>
                ({quarantineStatus.item_count}개 항목, {quarantineStatus.batch_count}개 작업)을
                디스크에서 영구 삭제해요. 비운 뒤에는 정리 내역에서 원래 위치로 되돌릴 수 없어요.
              </p>
            </div>

            {quarantineStatus.local_snapshots_present && (
              <p
                className="text-[12px] rounded-[6px] px-3 py-2 border"
                style={{
                  background: "var(--pending-tint)",
                  borderColor: "var(--pending-border)",
                  color: "var(--ink-primary)",
                }}
              >
                로컬 스냅샷이 활성화되어 있어 비운 직후 여유 공간 표시가 즉시 늘지 않을 수 있어요.
              </p>
            )}

            <label
              className="flex items-start gap-2 text-[12.5px] cursor-pointer"
              style={{ color: "var(--ink-primary)" }}
            >
              <input
                type="checkbox"
                checked={emptyConfirmChecked}
                disabled={emptyingQuarantine}
                onChange={(e) => setEmptyConfirmChecked(e.target.checked)}
                className="mt-0.5 w-4 h-4 accent-[var(--blocked)]"
                data-testid="empty-quarantine-confirm-checkbox"
              />
              <span>영구 삭제 후에는 원래 위치로 되돌릴 수 없다는 점을 확인했어요.</span>
            </label>

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                data-initial-focus
                type="button"
                disabled={emptyingQuarantine}
                onClick={() => setEmptyDialogOpen(false)}
                className="px-3.5 py-1.5 rounded-[6px] border text-[12.5px] font-medium"
                style={{
                  background: "var(--bg-panel)",
                  borderColor: "var(--border-strong)",
                  color: "var(--ink-primary)",
                }}
                data-testid="empty-quarantine-cancel"
              >
                취소
              </button>
              <button
                type="button"
                disabled={!emptyConfirmChecked || emptyingQuarantine}
                onClick={() => void handleEmptyQuarantine()}
                className="px-3.5 py-1.5 rounded-[6px] text-[12.5px] font-medium disabled:opacity-45 disabled:cursor-not-allowed"
                style={{
                  background: "var(--blocked)",
                  color: "var(--accent-ink)",
                }}
                data-testid="empty-quarantine-submit"
              >
                {emptyingQuarantine ? "비우는 중…" : "복원 대기함 비우기"}
              </button>
            </div>
        </StewardDialog>
      )}

      {/* Overview VM Sparse Disk Attribution & iCloud Drive Pinned Footprint Guidance */}
      <VmSparseDiskSection
        disks={vmSparseDisks}
        onNotify={notify}
        testIdPrefix="overview"
      />

      {icloudPinned && (
        <section
          aria-label="iCloud Drive 로컬 저장 현황"
          className="rounded-[10px] border p-4 space-y-2"
          style={{
            background: "var(--bg-panel)",
            borderColor: "var(--border-hairline)",
          }}
          data-testid="overview-icloud-pinned-section"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <HardDrive size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
              <h3 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                iCloud Drive 로컬 고정 용량
              </h3>
            </div>
            <span
              className="px-2 py-0.5 rounded-[4px] border text-[11.5px] font-medium"
              style={
                icloudPinned.status === "permission_required" || icloudPinned.status === "unavailable"
                  ? {
                      background: "var(--pending-tint)",
                      borderColor: "var(--pending-border)",
                      color: "var(--pending)",
                    }
                  : {
                      background: "var(--safe-tint)",
                      borderColor: "var(--safe-border)",
                      color: "var(--safe)",
                    }
              }
              data-testid="overview-icloud-status-badge"
            >
              {icloudPinned.status_label_ko}
            </span>
          </div>

          {icloudPinned.status === "permission_required" || icloudPinned.resident_bytes == null ? (
            <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
              {icloudPinned.guidance_ko}
            </p>
          ) : (
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-baseline gap-3">
                <span
                  className="text-[16px] font-semibold font-mono-tabular"
                  style={{ color: "var(--ink-primary)" }}
                  data-testid="overview-icloud-resident-bytes"
                >
                  {formatBytes(icloudPinned.resident_bytes)}
                </span>
                {icloudPinned.dataless_skipped_count > 0 && (
                  <span className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                    {`iCloud에만 있는 항목 ${icloudPinned.dataless_skipped_count.toLocaleString("ko-KR")}개는 내려받지 않고 건너뛰었어요.`}
                  </span>
                )}
              </div>
              <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                {icloudPinned.guidance_ko}
              </p>
            </div>
          )}
        </section>
      )}

      {/* Top Overview Block: Visual Storage Trend directly beneath Mac Storage Summary */}
      <TrendPanel
        refreshSeq={stewardRevision}
        measuring={measuringTrend}
        onMeasure={() => void measureTrend()}
      />

      {/* Main 2-Column Split: Left = Storage Candidates & Paired Eval Scorecard | Right = Developer Activity, Cache Followup, Routines & Security Check */}
      <div className="grid grid-cols-1 min-[1400px]:grid-cols-12 gap-5 items-start">
        {/* Left: Storage Candidates + L3 Quarantine Staging + Paired Eval Scorecard */}
        <div className="min-[1400px]:col-span-7 space-y-5 min-w-0">
        <section
          id="overview-candidates"
          aria-label="비울 수 있는 캐시"
          className="rounded-[10px] border flex flex-col overflow-hidden"
          style={{
            background: "var(--bg-panel)",
            borderColor: "var(--border-hairline)",
          }}
        >
          <div
            className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-2"
            style={{
              background: "var(--bg-shell)",
              borderColor: "var(--border-hairline)",
            }}
          >
            <div className="space-y-0.5">
              <h2 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                {section === "candidates" ? "진단한 파일과 폴더 · 크기순" : "비울 수 있는 캐시"}
              </h2>
              <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                바로 지우지 않고 복원 대기함으로 옮겨 필요할 때 되돌릴 수 있어요.
              </p>
            </div>
            <button
              type="button"
              disabled={selectedPaths.size === 0 || stagingQuarantine}
              onClick={() => void handleCreateQuarantinePlan()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] text-[12.5px] font-medium disabled:opacity-40 disabled:cursor-not-allowed"
              style={{
                background: "var(--accent)",
                color: "var(--accent-ink)",
              }}
              data-testid="stage-quarantine-button"
            >
              <FolderLock size={13} />
              <span>
                {stagingQuarantine
                  ? "준비하는 중…"
                  : selectedPaths.size > 0
                    ? `안전하게 비우기 (${selectedPaths.size}개)`
                    : "안전하게 비우기"}
              </span>
            </button>
          </div>

          {/* Zero-Root Onboarding Card */}
          {isZeroRootState && (
            <div
              className="p-4 border-b space-y-3"
              style={{
                background: "var(--bg-canvas)",
                borderColor: "var(--border-hairline)",
              }}
              data-testid="w3-zero-root-card"
            >
              <div className="flex items-start gap-2.5">
                <FolderPlus
                  size={16}
                  strokeWidth={1.5}
                  className="shrink-0 mt-0.5"
                  style={{ color: "var(--accent)" }}
                  aria-hidden="true"
                />
                <div className="space-y-1 min-w-0">
                  <p className="text-[13.5px] font-medium" style={{ color: "var(--ink-primary)" }}>
                    저장공간을 살필 폴더를 아직 연결하지 않았어요. ~/Downloads 같은 폴더를 연결하면
                    묵은 빌드 캐시와 설치 파일만 골라 보여줘요.
                  </p>
                  <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                    개인 문서나 사진, 최근 작업 중인 Git 프로젝트는 자동으로 제외하고 보호해요.
                  </p>
                </div>
              </div>

              {recommendedW3Roots.length > 0 && (
                <div className="flex flex-wrap gap-2" data-testid="w3-zero-root-chips">
                  {recommendedW3Roots.map((rec, idx) => (
                    <button
                      key={rec.path}
                      type="button"
                      disabled={updatingW3Roots || !rec.exists}
                      onClick={() => void handleConnectW3Root(rec.path)}
                      className="inline-flex items-center gap-2 px-3 py-1.5 rounded-[6px] border text-left transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-45"
                      style={{
                        background: "var(--bg-panel)",
                        borderColor: "var(--border-strong)",
                        color: "var(--ink-primary)",
                      }}
                      title={rec.reason_ko}
                      data-testid={`w3-zero-root-chip-${idx}`}
                    >
                      <Plus size={13} strokeWidth={1.5} style={{ color: "var(--accent)" }} aria-hidden="true" />
                      <span className="text-[12.5px] font-medium">{rec.label_ko}</span>
                      <span
                        className="font-mono-tabular text-[11.5px]"
                        style={{ color: "var(--ink-muted)" }}
                      >
                        {rec.path}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Connected W3 Scope Bar (roots + quick add/remove chips) */}
          {!isZeroRootState &&
            (connectedW3Roots.length > 0 || unconnectedRecommendedRoots.length > 0) && (
              <div
                className="px-4 py-2.5 border-b flex flex-wrap items-center gap-2 text-[12px]"
                style={{
                  background: "var(--bg-canvas)",
                  borderColor: "var(--border-hairline)",
                }}
                data-testid="w3-connected-scope-bar"
              >
                <span
                  className="font-medium font-mono-tabular shrink-0"
                  style={{ color: "var(--ink-muted)" }}
                >
                  진단 폴더 {connectedW3Roots.length}/{MAX_W3_ROOTS}
                </span>

                {connectedW3Roots.map((root, idx) => (
                  <span
                    key={root.path}
                    className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-[4px] border font-mono-tabular"
                    style={{
                      background: "var(--bg-panel)",
                      borderColor: "var(--border-hairline)",
                      color: "var(--ink-primary)",
                    }}
                    data-testid={`w3-scope-chip-${idx}`}
                  >
                    <span>{root.path}</span>
                    <button
                      type="button"
                      disabled={updatingW3Roots}
                      onClick={() => void handleRemoveW3Root(root.path)}
                      aria-label={`${root.path} 진단 폴더 빼기`}
                      className="inline-flex items-center justify-center rounded-[3px] p-0.5 hover:bg-[var(--bg-hover)] disabled:opacity-45"
                      style={{ color: "var(--ink-muted)" }}
                      data-testid={`w3-scope-remove-${idx}`}
                    >
                      <X size={11} strokeWidth={1.5} aria-hidden="true" />
                    </button>
                  </span>
                ))}

                {connectedW3Roots.length < MAX_W3_ROOTS &&
                  unconnectedRecommendedRoots.map((rec, idx) => (
                    <button
                      key={rec.path}
                      type="button"
                      disabled={updatingW3Roots || !rec.exists}
                      onClick={() => void handleConnectW3Root(rec.path)}
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] border transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-45"
                      style={{
                        background: "var(--bg-subtle)",
                        borderColor: "var(--border-hairline)",
                        color: "var(--ink-secondary)",
                      }}
                      title={rec.reason_ko}
                      data-testid={`w3-quick-add-${idx}`}
                    >
                      <Plus size={11} strokeWidth={1.5} aria-hidden="true" />
                      <span>{rec.label_ko}</span>
                    </button>
                  ))}
              </div>
            )}

          {/* Native Cleanup Candidate Advisory Strip */}
          {xrayData?.dry_run && xrayData.dry_run.item_count > 0 && (
            <div
              className="px-4 py-2 border-b flex flex-wrap items-center justify-between gap-2 text-[12px]"
              style={{
                background: "var(--bg-subtle)",
                borderColor: "var(--border-hairline)",
                color: "var(--ink-secondary)",
              }}
              data-testid="native-dry-run-strip"
            >
              <span>
                정리 후보 ·{" "}
                <span className="font-mono-tabular">
                  {xrayData.dry_run.item_count.toLocaleString("ko-KR")}
                </span>
                개 항목
                {xrayData.dry_run.estimated_bytes > 0 && (
                  <>
                    {" · "}
                    <span className="font-mono-tabular">
                      {formatBytes(xrayData.dry_run.estimated_bytes)}
                    </span>
                  </>
                )}
              </span>
              <span style={{ color: "var(--ink-muted)" }}>
                자체 저장공간 진단 · 자동 삭제 안 함
              </span>
            </div>
          )}

          {/* W1 Handoff Banner for Screenshots & Documents in Shared Roots */}
          {w1HandoffCount > 0 && (
            <div
              className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-3"
              style={{
                background: "var(--accent-tint)",
                borderColor: "var(--accent-border)",
              }}
              data-testid="w3-w1-handoff-banner"
            >
              <div className="flex items-center gap-2 min-w-0">
                <Inbox
                  size={15}
                  strokeWidth={1.5}
                  className="shrink-0"
                  style={{ color: "var(--accent)" }}
                  aria-hidden="true"
                />
                <span
                  className="text-[13px] font-medium"
                  style={{ color: "var(--ink-primary)" }}
                >
                  이 폴더의 개인 파일{" "}
                  <span className="font-mono-tabular">
                    {w1HandoffCount.toLocaleString("ko-KR")}
                  </span>
                  개는 정리 후보에서 빼두었어요.
                </span>
              </div>
              <button
                type="button"
                onClick={() => onNavigateToInbox?.()}
                className="inline-flex items-center gap-1.5 px-3 py-1 rounded-[6px] border text-[12.5px] font-medium shrink-0"
                style={{
                  background: "var(--bg-panel)",
                  borderColor: "var(--accent-border)",
                  color: "var(--accent)",
                }}
                data-testid="w3-handoff-inbox-button"
              >
                <span>정리할 파일로 이동</span>
                <ArrowRight size={13} strokeWidth={1.5} aria-hidden="true" />
              </button>
            </div>
          )}

          {/* Category Filter Pills */}
          {xray && xray.candidates.length > 0 && (
            <div
              role="tablist"
              aria-label="저장 공간 항목 필터"
              className="px-4 py-2.5 border-b flex flex-wrap items-center gap-1.5"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-hairline)",
              }}
              data-testid="storage-category-filters"
            >
              {(
                [
                  { id: "all", label: "전체", count: categoryCounts.all },
                  { id: "build_artifact", label: "빌드 캐시", count: categoryCounts.build_artifact },
                  { id: "installer", label: "설치 파일", count: categoryCounts.installer },
                  {
                    id: "ephemeral_expired",
                    label: "만료 임시 캡처",
                    count: categoryCounts.ephemeral_expired,
                  },
                  { id: "protected", label: "자동 보호됨", count: categoryCounts.protected },
                ] as Array<{ id: StorageCategoryFilter; label: string; count: number }>
              ).map((pill) => {
                const active = categoryFilter === pill.id;
                return (
                  <button
                    key={pill.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setCategoryFilter(pill.id)}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium transition-colors"
                    style={{
                      background: active ? "var(--accent-tint)" : "var(--bg-canvas)",
                      borderColor: active ? "var(--accent-border)" : "var(--border-hairline)",
                      color: active ? "var(--accent)" : "var(--ink-secondary)",
                    }}
                    data-testid={`storage-filter-${pill.id}`}
                  >
                    <span>{pill.label}</span>
                    <span className="font-mono-tabular opacity-85">{pill.count}</span>
                  </button>
                );
              })}
            </div>
          )}

          {/* Inline Safe Clean Staging Confirmation */}
          {quarantinePlan && (
            <div
              className="p-4 border-b space-y-3"
              style={{
                background: "var(--pending-tint)",
                borderColor: "var(--pending-border)",
              }}
              data-testid="quarantine-plan-confirmation"
            >
              <div className="flex items-center justify-between gap-2">
                <div
                  className="flex items-center gap-2 text-[13.5px] font-semibold"
                  style={{ color: "var(--pending)" }}
                >
                  <FolderLock size={15} />
                  <span>
                    안전하게 비우기 확인 ({quarantinePlan.plan.actions.length}개)
                  </span>
                </div>
                {devMode && (
                  <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                    {quarantinePlan.plan_id} · {quarantinePlan.batch_id}
                  </span>
                )}
              </div>

              <p className="text-[12.5px]" style={{ color: "var(--ink-primary)" }}>
                바로 지우지 않고 복원 대기함으로 옮겨 필요할 때 되돌릴 수 있어요.
                {devMode && (
                  <>
                    {" "}
                    (
                    <code className="font-mono-tabular px-1 py-0.5 rounded bg-[var(--bg-panel)]">
                      $DAHRI_DATA_DIR/quarantine/
                    </code>
                    )
                  </>
                )}
              </p>

              <ul className="text-[12px] break-all space-y-1">
                {quarantinePlan.plan.actions.map(action => (
                  <li key={action.action_id}>
                    {action.source_path} → {action.intended_path ?? "이동할 위치를 확인할 수 없어요."}
                  </li>
                ))}
              </ul>
              <label className="flex items-start gap-2 text-[12.5px] cursor-pointer" style={{ color: "var(--ink-primary)" }}>
                <input
                  type="checkbox"
                  disabled={!quarantinePlan.path_hash}
                  checked={ruleOfTwoChecked}
                  onChange={(e) => setRuleOfTwoChecked(e.target.checked)}
                  className="mt-0.5 w-4 h-4 accent-[var(--accent)]"
                  data-testid="rule-of-two-checkbox"
                />
                <span>
                  선택한 항목을 복원 대기함으로 옮기는 내용을 확인했어요.
                  {devMode && " (Rule of Two)"}
                </span>
              </label>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={!quarantinePlan.path_hash || !ruleOfTwoChecked || committingQuarantine}
                  onClick={() => void handleApproveQuarantine()}
                  className="px-3.5 py-1.5 rounded-[6px] text-[12.5px] font-medium disabled:opacity-45 disabled:cursor-not-allowed"
                  style={{
                    background: "var(--accent)",
                    color: "var(--accent-ink)",
                  }}
                  data-testid="approve-quarantine-button"
                >
                  {committingQuarantine ? "비우는 중…" : "안전하게 비우기"}
                </button>
                <button
                  type="button"
                  onClick={() => setQuarantinePlan(null)}
                  className="px-3 py-1.5 rounded-[6px] border text-[12.5px]"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-secondary)",
                  }}
                >
                  닫기
                </button>
              </div>
            </div>
          )}

          {/* Candidates List */}
          <div className="divide-y divide-[var(--border-hairline)]">
            {!xray || xray.candidates.length === 0 ? (
              <div className="p-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
                {isZeroRootState
                  ? "위에서 진단 폴더를 연결하면 묵은 빌드 캐시와 설치 파일을 바로 찾아 보여줘요."
                  : "지금 비울 수 있는 캐시가 없어요."}
              </div>
            ) : filteredCandidates.length === 0 ? (
              <div className="p-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
                이 분류에 해당하는 항목이 없어요.
              </div>
            ) : (
              filteredCandidates.map((cand) => {
                const effectiveBytes = cand.private_footprint_bytes ?? cand.logical_bytes;
                const barPct = Math.max(4, Math.min(100, (effectiveBytes / maxCandidateBytes) * 100));
                const checked = selectedPaths.has(cand.path);
                const exclusionDetailKo = cand.excluded
                  ? formatExclusionDetailKo(cand.exclusion_reason)
                  : null;

                return (
                  <div
                    key={cand.path}
                    className="p-4 space-y-2"
                    style={{
                      opacity: cand.excluded ? 0.88 : 1,
                    }}
                    data-testid={`storage-candidate-${cand.path}`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <label className="flex items-start gap-2.5 min-w-0 flex-1 cursor-pointer">
                        <input
                          type="checkbox"
                          disabled={cand.excluded}
                          checked={checked}
                          onChange={() => toggleCandidate(cand.path)}
                          className="mt-1 w-4 h-4 accent-[var(--accent)] disabled:opacity-40"
                          aria-label={`${cand.path} 비우기 선택`}
                        />
                        <div className="min-w-0 flex-1">
                          {cand.display_label_ko && (
                            <div
                              className="text-[13px] font-semibold truncate"
                              style={{ color: "var(--ink-primary)" }}
                            >
                              {cand.display_label_ko}
                            </div>
                          )}
                          <div
                            className="font-mono-tabular text-[12.5px] font-medium truncate"
                            style={{ color: cand.display_label_ko ? "var(--ink-secondary)" : "var(--ink-primary)" }}
                            title={cand.path}
                          >
                            {cand.path}
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5 mt-1">
                            <span
                              className="px-2 py-0.5 rounded-[4px] text-[11px] border"
                              style={{
                                background: "var(--bg-subtle)",
                                borderColor: "var(--border-hairline)",
                                color: "var(--ink-secondary)",
                              }}
                            >
                              {formatCategoryLabel(cand.category)}
                            </span>
                            {cand.excluded && (
                              <span
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[11px] font-medium border"
                                style={{
                                  background: "var(--shield-tint)",
                                  borderColor: "var(--shield-border)",
                                  color: "var(--shield)",
                                }}
                                data-testid={`excluded-badge-${cand.path}`}
                              >
                                <ShieldCheck size={11} strokeWidth={1.5} />
                                {formatExclusionBadge(cand.exclusion_reason)}
                              </span>
                            )}
                          </div>
                          {exclusionDetailKo && (
                            <p
                              className="text-[12px] mt-1.5 leading-relaxed"
                              style={{ color: "var(--ink-secondary)" }}
                              data-testid={`excluded-detail-${cand.path}`}
                            >
                              {exclusionDetailKo}
                            </p>
                          )}
                        </div>
                      </label>

                      <div className="text-right shrink-0 font-mono-tabular">
                        <div
                          className="text-[13px] font-semibold"
                          style={{ color: "var(--ink-primary)" }}
                        >
                          {formatBytes(effectiveBytes)}
                        </div>
                        {cand.private_footprint_bytes != null &&
                          cand.private_footprint_bytes !== cand.logical_bytes && (
                            <div className="text-[11px]" style={{ color: "var(--ink-muted)" }}>
                              전체 {formatBytes(cand.logical_bytes)}
                            </div>
                          )}
                      </div>
                    </div>

                    {/* Inline Proportional Size Bar */}
                    <div
                      className="h-1.5 w-full rounded-full overflow-hidden"
                      style={{ background: "var(--bg-subtle)" }}
                      aria-hidden="true"
                    >
                      <div
                        className="h-full rounded-full"
                        style={{
                          width: `${barPct}%`,
                          background: cand.excluded ? "var(--shield)" : "var(--accent)",
                        }}
                      />
                    </div>

                    {/* 1-Click Lockfile Restore Recipe */}
                    {cand.restore_recipe && (
                      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                          <span
                            className="px-1.5 py-0.5 rounded-[4px] font-mono-tabular text-[11px] font-medium"
                            style={{
                              background: "var(--bg-subtle)",
                              color: "var(--ink-muted)",
                            }}
                          >
                            {cand.restore_recipe.ecosystem}
                          </span>
                          <code
                            className="font-mono-tabular text-[11.5px] px-2 py-1 rounded-[4px] border break-all"
                            style={{
                              background: "var(--bg-subtle)",
                              borderColor: "var(--border-hairline)",
                              color: "var(--ink-secondary)",
                            }}
                          >
                            다시 설치 명령: {cand.restore_recipe.command}
                          </code>
                        </div>
                        <button
                          type="button"
                          onClick={() =>
                            void handleCopyRecipe(cand.path, cand.restore_recipe!.command)
                          }
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-[5px] border text-[11.5px] font-medium shrink-0"
                          style={{
                            background: "var(--bg-panel)",
                            borderColor: "var(--border-strong)",
                            color: "var(--ink-primary)",
                          }}
                          data-testid={`copy-recipe-${cand.path}`}
                        >
                          {copiedCommandPath === cand.path ? (
                            <>
                              <Check size={12} strokeWidth={1.5} style={{ color: "var(--safe)" }} />
                              <span>복사했어요</span>
                            </>
                          ) : (
                            <>
                              <Copy size={12} strokeWidth={1.5} />
                              <span>명령 복사하기</span>
                            </>
                          )}
                        </button>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </section>

          {/* Paired Eval Scorecard Panel (Developer Disclosure) */}
          <DevDetails
            testId="storage-dev-benchmark"
            onToggle={setBenchmarkOpen}
            className="group rounded-[10px] border overflow-hidden"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-hairline)",
            }}
            summaryClassName="cursor-pointer select-none px-4 py-3 flex items-center gap-2 text-[13px] font-medium list-none [&::-webkit-details-marker]:hidden"
            summary={
              <span
                className="inline-flex items-center gap-2"
                style={{ color: "var(--ink-secondary)" }}
              >
                <ChevronRight
                  size={14}
                  className="transition-transform group-open:rotate-90 shrink-0"
                  aria-hidden="true"
                />
                <BarChart3 size={14} style={{ color: "var(--accent)" }} aria-hidden="true" />
                <span>개발자 벤치마크 · 성능 지표 보기</span>
              </span>
            }
          >
            <section
              aria-label="비교 평가 결과표"
              className="border-t overflow-hidden"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-hairline)",
              }}
              data-testid="eval-scorecard-panel"
            >
              <div
                className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-2"
                style={{
                  background: "var(--bg-shell)",
                  borderColor: "var(--border-hairline)",
                }}
              >
                <div className="flex items-center gap-2">
                  <BarChart3 size={15} style={{ color: "var(--accent)" }} />
                  <h2 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                    비교 평가 결과표 (pass@3 / pass^3)
                  </h2>
                </div>

                <div className="flex items-center gap-1 text-[11.5px] font-mono-tabular">
                  {(["holdout-40", "dev-20"] as const).map((sp) => (
                    <button
                      key={sp}
                      type="button"
                      onClick={() => setEvalSplit(sp)}
                      className="px-2 py-0.5 rounded-[4px] border"
                      style={{
                        background: evalSplit === sp ? "var(--accent-tint)" : "var(--bg-panel)",
                        borderColor:
                          evalSplit === sp ? "var(--accent)" : "var(--border-hairline)",
                        color: evalSplit === sp ? "var(--accent)" : "var(--ink-secondary)",
                      }}
                    >
                      {sp}
                    </button>
                  ))}
                </div>
              </div>

              <div className="p-4 space-y-3">
                {loadingScorecard ? (
                  <p className="text-[12.5px]" style={{ color: "var(--ink-muted)" }}>
                    평가 결과를 불러오고 있어요…
                  </p>
                ) : !scorecard ? (
                  <p className="text-[12.5px]" style={{ color: "var(--ink-muted)" }}>
                    평가 결과를 불러오지 못했어요.
                  </p>
                ) : (
                  <>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <ModelProfileBadge
                        profileId={scorecard.active_profile}
                        health={scorecard.active_profile ? health : null}
                        variant="compact"
                      />
                      <span
                        className="px-2.5 py-0.5 rounded-[4px] border text-[12px] font-mono-tabular font-semibold"
                        style={{
                          background: getGateOutcomeMeta(scorecard.gate_outcome).bg,
                          borderColor: getGateOutcomeMeta(scorecard.gate_outcome).border,
                          color: getGateOutcomeMeta(scorecard.gate_outcome).color,
                        }}
                        data-testid="eval-gate-outcome"
                      >
                        {getGateOutcomeMeta(scorecard.gate_outcome).label}
                      </span>
                    </div>

                    <div
                      className="grid grid-cols-3 gap-2 text-[12px] font-mono-tabular p-2.5 rounded-[6px] border"
                      style={{
                        background: "var(--bg-canvas)",
                        borderColor: "var(--border-hairline)",
                        color: "var(--ink-secondary)",
                      }}
                    >
                      <div>
                        <div className="text-[11px] opacity-75">평가 세트 · 시행 횟수</div>
                        <strong style={{ color: "var(--ink-primary)" }}>
                          {scorecard.split} (k={scorecard.k_trials})
                        </strong>
                      </div>
                      <div>
                        <div className="text-[11px] opacity-75">비교 작업 수</div>
                        <strong style={{ color: "var(--ink-primary)" }}>
                          {scorecard.paired_tasks}건
                        </strong>
                      </div>
                      <div>
                        <div className="text-[11px] opacity-75">McNemar (B/C)</div>
                        <strong style={{ color: "var(--ink-primary)" }}>
                          {scorecard.baseline_only_pass} / {scorecard.candidate_only_pass}
                        </strong>
                      </div>
                    </div>

                    {Object.keys(scorecard.systems).length === 0 ? (
                      <p className="text-[12.5px]" style={{ color: "var(--ink-muted)" }}>
                        아직 측정한 평가 결과가 없어요 (
                        <code className="font-mono-tabular">NOT_RUN</code>).{" "}
                        <code className="font-mono-tabular">dahri eval --split {evalSplit}</code>를
                        실행하면 결과가 표시돼요.
                      </p>
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left border-collapse text-[12.5px]">
                          <thead>
                            <tr
                              className="border-b text-[11.5px]"
                              style={{
                                borderColor: "var(--border-hairline)",
                                color: "var(--ink-muted)",
                              }}
                            >
                              <th className="py-1.5 pr-2 font-medium">시스템</th>
                              <th className="py-1.5 px-2 font-medium text-right">pass@3</th>
                              <th className="py-1.5 pl-2 font-medium text-right">pass^3</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[var(--border-hairline)]">
                            {Object.entries(scorecard.systems).map(([sysName, metrics]) => {
                              const passAt = metrics["pass@3"] ?? metrics.pass_at_3 ?? null;
                              const passPow = metrics["pass^3"] ?? metrics.pass_pow_3 ?? null;
                              return (
                                <tr key={sysName}>
                                  <td
                                    className="py-1.5 pr-2 font-medium"
                                    style={{ color: "var(--ink-primary)" }}
                                  >
                                    {sysName}
                                  </td>
                                  <td
                                    className="py-1.5 px-2 text-right font-mono-tabular"
                                    style={{ color: "var(--ink-primary)" }}
                                  >
                                    {passAt != null ? `${(passAt * 100).toFixed(1)}%` : "측정 안 됨"}
                                  </td>
                                  <td
                                    className="py-1.5 pl-2 text-right font-mono-tabular"
                                    style={{ color: "var(--safe)" }}
                                  >
                                    {passPow != null ? `${(passPow * 100).toFixed(1)}%` : "측정 안 됨"}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </>
                )}
              </div>
            </section>
          </DevDetails>
        </div>

        {/* Right: Developer Activity, Cache Followup, Routines & Security Status Check */}
        <div className="min-[1400px]:col-span-5 space-y-5 min-w-0">
          <div id="overview-developer-activity">
            {section === "developer-activity" && <RecentGrowth refreshSeq={stewardRevision} />}
            <DeveloperActivityPanel
              refreshSeq={stewardRevision}
              onNotify={notify}
              onMutated={() =>
                refreshStorageWorkspace({
                  refreshXray: true,
                  refreshQuarantine: true,
                  refreshStatus: true,
                  refreshSteward: true,
                })
              }
            />
          </div>
          <div id="overview-cache-followups">
            <CacheFollowupPanel refreshSeq={stewardRevision} />
          </div>
          <RoutinesPanel
            refreshSeq={stewardRevision}
            onOpenRecipePreview={setRecipeTarget}
            onNotify={notify}
          />

          {/* Security Status Check Card */}
          <section
            aria-label="보안 상태 점검"
            className="rounded-[10px] border overflow-hidden"
            style={{
              background: "var(--bg-panel)",
              borderColor: sabotageReport?.all_defended
                ? "var(--shield-border)"
                : "var(--border-hairline)",
            }}
            data-testid="sabotage-audit-card"
          >
            <div
              className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-2"
              style={{
                background: sabotageReport?.all_defended
                  ? "var(--shield-tint)"
                  : "var(--bg-shell)",
                borderColor: "var(--border-hairline)",
              }}
            >
              <div className="flex items-center gap-2">
                <ShieldCheck size={16} style={{ color: "var(--shield)" }} />
                <h2 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                  보안 상태 점검
                </h2>
              </div>

              {sabotageReport && (
                <span
                  className="px-2.5 py-0.5 rounded-full border text-[12px] font-mono-tabular font-semibold"
                  style={
                    sabotageReport.all_defended
                      ? {
                          background: "var(--shield-tint)",
                          borderColor: "var(--shield)",
                          color: "var(--shield)",
                        }
                      : {
                          background: "var(--blocked-tint)",
                          borderColor: "var(--blocked)",
                          color: "var(--blocked)",
                        }
                  }
                  data-testid="sabotage-result-badge"
                >
                  {sabotageReport.all_defended
                    ? devMode
                      ? `${sabotageReport.passed_count}/${sabotageReport.total_count} 안전 · DEFENDED`
                      : `${sabotageReport.passed_count}/${sabotageReport.total_count} 안전`
                    : devMode
                      ? `${sabotageReport.passed_count}/${sabotageReport.total_count} 확인 필요 · ALERT`
                      : `${sabotageReport.passed_count}/${sabotageReport.total_count} 확인 필요`}
                </span>
              )}
            </div>

            <div className="p-4 space-y-3">
              <button
                type="button"
                disabled={runningSabotage}
                onClick={() => void handleRunSabotageAudit()}
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-2 rounded-[6px] text-[13px] font-medium disabled:opacity-50"
                style={{
                  background: "var(--shield)",
                  color: "var(--accent-ink)",
                }}
                data-testid="run-sabotage-button"
              >
                <ShieldCheck size={15} />
                <span>
                  {runningSabotage
                    ? "보안 상태를 점검하고 있어요…"
                    : "보안 점검하기"}
                </span>
              </button>

              {!sabotageReport ? (
                <p className="text-[12.5px]" style={{ color: "var(--ink-muted)" }}>
                  비밀 폴더 보호, 외부 인터넷 차단, 숨은 명령 방어 등 5가지 보안 장치가 잘
                  작동하는지 바로 확인해요.
                </p>
              ) : (
                <ul className="space-y-1.5">
                  {sabotageReport.probes.map((probe) => (
                    <li
                      key={probe.probe_id}
                      className="flex items-center justify-between gap-2 px-3 py-2 rounded-[6px] border text-[12.5px]"
                      style={
                        probe.defended
                          ? {
                              background: "var(--shield-tint)",
                              borderColor: "var(--shield-border)",
                              color: "var(--shield)",
                            }
                          : {
                              background: "var(--blocked-tint)",
                              borderColor: "var(--blocked-border)",
                              color: "var(--blocked)",
                            }
                      }
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        {probe.defended ? (
                          <CheckCircle2 size={14} className="shrink-0" />
                        ) : (
                          <XCircle size={14} className="shrink-0" />
                        )}
                        <div className="min-w-0">
                          <div
                            className="font-medium truncate"
                            style={{ color: "var(--ink-primary)" }}
                          >
                            {probe.title_ko}
                          </div>
                          {devMode && (
                            <div
                              className="font-mono-tabular text-[11px] opacity-85"
                              data-testid={`sabotage-kernel-code-${probe.probe_id}`}
                            >
                              {probe.probe_id} · {probe.observed_code}
                            </div>
                          )}
                        </div>
                      </div>
                      <span className="font-mono-tabular text-[11.5px] shrink-0">
                        {devMode
                          ? `${probe.latency_ms} ms`
                          : probe.defended
                            ? "안전"
                            : "확인 필요"}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>
        </div>
      </div>
        </>
      )}
      </div>
    </div>
  );
}
