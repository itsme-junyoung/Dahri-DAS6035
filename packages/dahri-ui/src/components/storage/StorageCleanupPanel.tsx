import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  FolderLock,
  Info,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import {
  dahriApi,
  executeClean,
  executeInstallers,
  executePurge,
  planClean,
  planInstallers,
  planPurge,
} from "../../lib/apiClient";
import { useDevMode } from "../../lib/devMode";
import { formatApiErrorKo, type FriendlyErrorKo } from "../../lib/errorEmpathy";
import type {
  CacheFollowup,
  CleanPlanResponse,
  CleanupRecipeId,
  CleanupSubTab,
  ContainerVmDiskAttribution,
  InstallerPlanResponse,
  MaintenanceCandidateItem,
  MaintenanceExecuteResponse,
  MaintenanceRegretTier,
  NotifyFn,
  PurgePlanResponse,
  RecipePreviewTarget,
  WatchSubjectSummary,
} from "../../lib/types";
import { cacheReturnNote } from "../../lib/cacheFollowup";
import { RecipePreviewDialog } from "../steward/RecipePreviewDialog";
import { AiWeightDuplicatesCard } from "./AiWeightDuplicatesCard";
import { VmSparseDiskSection } from "./VmSparseDiskSection";
import "./StorageCleanupPanel.css";

export type { CleanupSubTab };

export interface StorageCleanupPanelProps {
  onNotify?: NotifyFn;
  onRefreshLedger?: () => Promise<void>;
  onOpenLedger?: (batchId: string) => void;
  onMutated?: (opts?: {
    refreshXray?: boolean;
    refreshQuarantine?: boolean;
    refreshStatus?: boolean;
    refreshSteward?: boolean;
  }) => Promise<void> | void;
  onOpenOverviewFollowups?: () => void;
  initialSubTab?: CleanupSubTab;
  subTab?: CleanupSubTab;
  onSubTabChange?: (tab: CleanupSubTab) => void;
  stewardSubjects?: WatchSubjectSummary[];
  onOpenRecipePreview?: (target: RecipePreviewTarget) => void;
}

const DEV_GC_RECIPES: ReadonlyArray<{
  recipeId: CleanupRecipeId;
  subjectId: string;
  labelKo: string;
  commandHint: string;
  descriptionKo: string;
}> = [
  {
    recipeId: "pnpm_store_prune",
    subjectId: "path:pnpm_store",
    labelKo: "pnpm 스토어 정리",
    commandHint: "pnpm store prune",
    descriptionKo: "미참조 패키지",
  },
  {
    recipeId: "uv_cache_prune",
    subjectId: "path:uv_cache",
    labelKo: "uv 캐시 정리",
    commandHint: "uv cache prune",
    descriptionKo: "미사용 캐시와 임시 환경",
  },
  {
    recipeId: "nix_collect_garbage",
    subjectId: "volume:root",
    labelKo: "안 쓰는 Nix 스토어 정리",
    commandHint: "nix-collect-garbage",
    descriptionKo: "미참조 저장 경로",
  },
  {
    recipeId: "simctl_runtime_delete",
    subjectId: "volume:root",
    labelKo: "사용하지 않는 시뮬레이터 런타임 삭제",
    commandHint: "xcrun simctl runtime delete",
    descriptionKo: "미사용 시뮬레이터 런타임",
  },
];

type UnifiedPlan =
  | { kind: "clean"; data: CleanPlanResponse }
  | { kind: "purge"; data: PurgePlanResponse }
  | { kind: "installers"; data: InstallerPlanResponse };

const REGRET_TIER_LABELS: Record<MaintenanceRegretTier, string> = {
  0: "영향 적음",
  1: "짧은 지연",
  2: "시간 소요",
  3: "주의 필요",
};

const CATEGORY_LABELS_KO: Record<string, string> = {
  logs: "로그 · 진단",
  browser_cache: "브라우저 캐시",
  app_cache: "앱 캐시",
  dev_toolchain: "개발 도구",
  system_cache: "사용자 캐시",
  xcode: "Xcode",
  docker: "Docker",
  homebrew: "Homebrew",
  build_artifact: "빌드 산출물",
  installer: "설치 파일",
  caches: "캐시",
  user_cache: "사용자 캐시",
  orphan_cache: "남은 앱 캐시",
};

function getCategoryLabelKo(cat: string): string {
  return CATEGORY_LABELS_KO[cat] ?? cat;
}

function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) {
    return "측정 안 됨";
  }
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

function cleanupResult(result: MaintenanceExecuteResponse) {
  const blocked = result.results?.some(row => row.outcome === "blocked" || row.outcome === "failed");
  const size = result.total_bytes_moved ?? result.total_bytes_reclaimed ?? 0;
  const title = size > 0
    ? `옮긴 항목 크기 · ${formatBytes(size)}${blocked ? " · 일부 항목 제외" : ""}`
    : blocked ? "옮기지 못한 항목이 있어요" : "옮긴 항목 크기 · 0 B";
  return { blocked, title };
}

export function StorageCleanupPanel({
  onNotify,
  onRefreshLedger,
  onOpenLedger,
  onMutated,
  onOpenOverviewFollowups,
  initialSubTab = "clean",
  subTab: controlledSubTab,
  onSubTabChange,
  stewardSubjects,
  onOpenRecipePreview,
}: StorageCleanupPanelProps) {
  const { devMode } = useDevMode();
  const [internalSubTab, setInternalSubTab] = useState<CleanupSubTab>(
    controlledSubTab ?? initialSubTab,
  );
  const subTab = controlledSubTab ?? internalSubTab;
  const selectSubTab = useCallback(
    (next: CleanupSubTab) => {
      setLastResult(null);
      setInternalSubTab(next);
      onSubTabChange?.(next);
    },
    [onSubTabChange],
  );
  const [includeDocker, setIncludeDocker] = useState(false);
  const [includeZipArchives, setIncludeZipArchives] = useState(true);

  const [installerConsent, setInstallerConsent] = useState(false);
  const needsConsent = subTab === "installers" && !installerConsent;
  const revision = useRef(0);
  const [plan, setPlan] = useState<UnifiedPlan | null>(null);
  const [loadingPlan, setLoadingPlan] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [previewConfirmed, setPreviewConfirmed] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [lastResult, setLastResult] = useState<MaintenanceExecuteResponse | null>(null);
  const summary = lastResult && cleanupResult(lastResult);
  const [errorInfo, setErrorInfo] = useState<FriendlyErrorKo | null>(null);
  const [churnFollowups, setChurnFollowups] = useState<CacheFollowup[]>([]);
  const [fetchedSubjects, setFetchedSubjects] = useState<WatchSubjectSummary[]>([]);
  const [localRecipeTarget, setLocalRecipeTarget] = useState<RecipePreviewTarget | null>(null);

  useEffect(() => {
    if (stewardSubjects !== undefined) return;
    let active = true;
    void dahriApi
      .listStewardSubjects()
      .then((items) => {
        if (active && Array.isArray(items)) {
          setFetchedSubjects(items);
        }
      })
      .catch(() => {
        // Standalone tests without steward subjects endpoint remain unaffected
      });
    return () => {
      active = false;
    };
  }, [stewardSubjects]);

  const vmSparseDisks = useMemo<ContainerVmDiskAttribution[]>(() => {
    const subjects = stewardSubjects ?? fetchedSubjects;
    const dockerSubj = subjects.find((s) => !s.is_synthetic && s.subject_id === "app:docker");
    return dockerSubj?.latest_detail?.vm_sparse_disks ?? [];
  }, [stewardSubjects, fetchedSubjects]);

  const openRecipePreview = (target: RecipePreviewTarget) => {
    if (onOpenRecipePreview) {
      onOpenRecipePreview(target);
      return;
    }
    setLocalRecipeTarget(target);
  };

  const loadPlan = useCallback(
    async (
      targetTab: CleanupSubTab,
      opts?: { docker?: boolean; zip?: boolean },
    ) => {
      if (targetTab === "installers" && !installerConsent) return;
      const current = ++revision.current;
      setLoadingPlan(true);
      setErrorInfo(null);
      setPreviewConfirmed(false);
      try {
        if (targetTab === "ai_weights") {
          return;
        }
        let nextPlan: UnifiedPlan;
        if (targetTab === "clean") {
          const data = await planClean({
            include_docker: opts?.docker ?? includeDocker,
          });
          nextPlan = { kind: "clean", data };
        } else if (targetTab === "purge") {
          const data = await planPurge({});
          nextPlan = { kind: "purge", data };
        } else {
          const data = await planInstallers({
            include_zip_archives: opts?.zip ?? includeZipArchives,
          });
          nextPlan = { kind: "installers", data };
        }
        if (current !== revision.current) return;
        setPlan(nextPlan);
        const items = nextPlan.data.items ?? [];
        setSelectedIds(
          new Set(
            items
              .filter((item) => item.selected_by_default && !item.covered_by)
              .map((item) => item.item_id),
          ),
        );
      } catch (err) {
        if (current === revision.current) setErrorInfo(formatApiErrorKo(err));
      } finally {
        if (current === revision.current) setLoadingPlan(false);
      }
    },
    [includeDocker, includeZipArchives, installerConsent],
  );

  useEffect(() => {
    setPlan(null);
    setPreviewConfirmed(false);
    setLoadingPlan(false);
    void loadPlan(subTab);
    return () => { ++revision.current; };
  }, [subTab, loadPlan]);

  useEffect(() => {
    if (subTab !== "clean") return;
    let active = true;
    void dahriApi
      .listStewardCacheFollowups()
      .then((rows) => {
        if (!active || !Array.isArray(rows)) return;
        setChurnFollowups(
          rows.filter(
            (r) =>
              Boolean(r.regenerated_at) ||
              (typeof r.churn_score === "number" && r.churn_score > 0),
          ),
        );
      })
      .catch(() => {
        if (active) setChurnFollowups([]);
      });
    return () => {
      active = false;
    };
  }, [subTab]);

  const items: MaintenanceCandidateItem[] = useMemo(() => {
    const raw = plan?.data.items ?? [];
    return [...raw].sort((a, b) => {
      const aCov = a.covered_by ? 1 : 0;
      const bCov = b.covered_by ? 1 : 0;
      if (aCov !== bCov) return aCov - bCov;
      const aChurn = a.churn_demoted ? 1 : 0;
      const bChurn = b.churn_demoted ? 1 : 0;
      if (aChurn !== bChurn) return aChurn - bChurn;
      return b.net_size_bytes - a.net_size_bytes;
    });
  }, [plan]);
  const itemLabelById = useMemo(
    () => new Map(items.map((it) => [it.item_id, it.label])),
    [items],
  );
  const protectedItems: MaintenanceCandidateItem[] = useMemo(
    () => plan?.data.protected_items ?? [],
    [plan],
  );

  const selectedItems = useMemo(
    () => items.filter((item) => selectedIds.has(item.item_id)),
    [items, selectedIds],
  );

  const selectedNetBytes = useMemo(
    () =>
      selectedItems.reduce(
        (acc, item) => acc + (item.covered_by ? 0 : item.net_size_bytes),
        0,
      ),
    [selectedItems],
  );

  const hasCoveredOverlap = useMemo(() => {
    if (!plan || plan.kind === "installers") return false;
    return (
      plan.data.gross_reclaimable_bytes > plan.data.net_reclaimable_bytes ||
      items.some((item) => Boolean(item.covered_by))
    );
  }, [plan, items]);

  const netTotalBytes = useMemo(() => {
    if (!plan) return 0;
    if (plan.kind === "installers") return plan.data.total_bytes;
    return plan.data.net_reclaimable_bytes;
  }, [plan]);

  const grossTotalBytes = useMemo(() => {
    if (!plan) return 0;
    if (plan.kind === "installers") return plan.data.total_bytes;
    return plan.data.gross_reclaimable_bytes;
  }, [plan]);

  const allSelectedAreTrash = useMemo(
    () =>
      selectedItems.length > 0 &&
      selectedItems.every((item) => item.disposal_mode === "trash"),
    [selectedItems],
  );

  const hasMixedDisposal = useMemo(() => {
    const hasTrash = selectedItems.some((item) => item.disposal_mode === "trash");
    const hasQuarantine = selectedItems.some(
      (item) => item.disposal_mode === "quarantine",
    );
    return hasTrash && hasQuarantine;
  }, [selectedItems]);

  const isInstallerOrTrashOnly =
    subTab === "installers" || allSelectedAreTrash;

  const toggleItem = (itemId: string) => {
    setPreviewConfirmed(false);
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(itemId)) next.delete(itemId);
      else next.add(itemId);
      return next;
    });
  };

  const handleOpenPreview = async () => {
    if (!plan) {
      await loadPlan(subTab);
    }
    setLastResult(null);
    setPreviewConfirmed(true);
  };

  const handleExecute = async () => {
    if (!plan || selectedIds.size === 0 || executing) return;
    setExecuting(true);
    setErrorInfo(null);
    const req = {
      plan_id: plan.data.plan_id,
      approval_token: plan.data.approval_grant.token,
      selected_item_ids: Array.from(selectedIds),
    };
    try {
      const res =
        plan.kind === "clean"
          ? await executeClean(req)
          : plan.kind === "purge"
            ? await executePurge(req)
            : await executeInstallers(req);
      setLastResult(res);
      setPreviewConfirmed(false);
      const result = cleanupResult(res);
      onNotify?.(result.title, result.blocked ? "blocked" : "safe");
      if (onRefreshLedger) {
        await onRefreshLedger();
      }
      await onMutated?.({
        refreshXray: true,
        refreshQuarantine: true,
        refreshStatus: true,
        refreshSteward: true,
      });
      await loadPlan(subTab);
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      onNotify?.(`${friendly.title} — ${friendly.actionHint}`, "blocked");
    } finally {
      setExecuting(false);
    }
  };

  const subTabMeta: Array<{ id: CleanupSubTab; label: string }> = [
    { id: "clean", label: "개발 · 앱 캐시" },
    { id: "purge", label: "프로젝트 빌드 폴더" },
    { id: "installers", label: "설치 파일" },
    { id: "ai_weights", label: "AI 모델 중복" },
  ];

  return (
    <div className="dahri-cleanup-panel" data-testid="storage-cleanup-panel">
      {/* Toolbar: Sub-tabs + Options + Refresh */}
      <div className="dahri-cleanup-toolbar">
        <div
          role="tablist"
          aria-label="정리 항목 분류"
          className="dahri-cleanup-subtabs"
        >
          {subTabMeta.map((tab) => {
            const active = subTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => selectSubTab(tab.id)}
                className="dahri-cleanup-subtab"
                data-testid={`cleanup-subtab-${tab.id}`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        <div className="dahri-cleanup-options">
          {subTab === "clean" && (
            <label className="dahri-cleanup-toggle">
              <input
                type="checkbox"
                checked={includeDocker}
                onChange={(e) => {
                  const next = e.target.checked;
                  setIncludeDocker(next);
                }}
                data-testid="cleanup-include-docker"
              />
              <span>Docker 캐시 포함</span>
            </label>
          )}

          {subTab === "installers" && (
            <label className="dahri-cleanup-toggle">
              <input
                type="checkbox"
                checked={includeZipArchives}
                onChange={(e) => {
                  const next = e.target.checked;
                  setIncludeZipArchives(next);
                }}
                data-testid="cleanup-include-zip"
              />
              <span>앱이 든 압축 파일 포함</span>
            </label>
          )}

          {!needsConsent && subTab !== "ai_weights" && (
            <button
              type="button"
              disabled={loadingPlan || executing}
              onClick={() => void loadPlan(subTab)}
              className="dahri-btn-secondary"
              data-testid="cleanup-rescan-button"
            >
              <RefreshCw
                size={13}
                className={loadingPlan ? "animate-spin" : ""}
                aria-hidden="true"
              />
              <span>{loadingPlan ? "확인하는 중…" : "다시 확인하기"}</span>
            </button>
          )}
        </div>
      </div>

      {needsConsent ? (
        <div className="dahri-cleanup-banner" data-tone="pending">
          <div className="dahri-cleanup-banner-body">
            <strong>남아 있는 설치 파일 찾기</strong>
            <p>다운로드, 데스크탑, 문서, 공유 폴더와 라이브러리의 다운로드·Homebrew 캐시, 연결한 진단 폴더에서 설치 파일을 찾습니다.</p>
            <p>macOS가 폴더별로 접근 허용을 요청할 수 있습니다. 휴지통으로 옮길 파일은 직접 선택합니다.</p>
            <button type="button" className="dahri-btn-secondary" onClick={() => setInstallerConsent(true)}>설치 파일 찾기</button>
          </div>
        </div>
      ) : subTab === "ai_weights" ? (
        <AiWeightDuplicatesCard
          onNotify={onNotify}
          onMutated={() =>
            onMutated?.({
              refreshXray: true,
              refreshQuarantine: true,
              refreshStatus: true,
              refreshSteward: true,
            })
          }
        />
      ) : (
        <>

      {/* Honest Partial-Scan Banner */}
      {plan && plan.data.scan_status !== "complete" && (
        <div
          role="status"
          className="dahri-cleanup-banner"
          data-tone="pending"
          data-testid="cleanup-partial-scan-banner"
        >
          <AlertTriangle size={16} strokeWidth={1.6} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="dahri-cleanup-banner-body">
            <strong>
              {plan.data.scan_status === "partial"
                ? "일부 폴더만 점검했습니다."
                : "저장 공간을 확인하지 못했습니다."}
            </strong>
          </div>
        </div>
      )}

      {/* Error Banner */}
      {errorInfo && (
        <div
          role="alert"
          className="dahri-cleanup-banner"
          data-tone="blocked"
          data-testid="cleanup-error-banner"
        >
          <ShieldAlert size={16} strokeWidth={1.6} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="dahri-cleanup-banner-body">
            <strong>{errorInfo.title}</strong>
            <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
              {`${errorInfo.cause} ${errorInfo.actionHint}`}
            </span>
            <span className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              {errorInfo.safetyNote}
            </span>
          </div>
        </div>
      )}

      {/* Execution Result Banner */}
      {lastResult && summary && (
        <div
          role="status"
          className="dahri-cleanup-banner"
          data-tone={summary.blocked ? "blocked" : "safe"}
          data-testid="cleanup-result-banner"
        >
          {summary.blocked
            ? <ShieldAlert size={16} strokeWidth={1.6} className="shrink-0 mt-0.5" aria-hidden="true" />
            : <CheckCircle2 size={16} strokeWidth={1.6} className="shrink-0 mt-0.5" aria-hidden="true" />}
          <div className="dahri-cleanup-banner-body">
            <strong>{summary.title}</strong>
            {lastResult.restore_guidance_ko && (
              <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                {lastResult.restore_guidance_ko}
              </span>
            )}
          </div>
          {lastResult.quarantine_batch_id && lastResult.undoable && onOpenLedger && (
            <button
              type="button"
              onClick={() => onOpenLedger(lastResult.quarantine_batch_id!)}
              className="dahri-btn-secondary"
              data-testid="cleanup-open-ledger-button"
            >
              정리 내역에서 보기
            </button>
          )}
        </div>
      )}

      {/* Multi-Run Churn Follow-up Summary (Phase 2-2) */}
      {subTab === "clean" && churnFollowups.length > 0 && (
        <div
          role="status"
          className="dahri-cleanup-banner"
          data-tone="pending"
          data-testid="cleanup-churn-followups"
        >
          <Info size={16} strokeWidth={1.6} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="dahri-cleanup-banner-body">
            <strong>
              {`정리한 뒤 다시 쌓인 캐시 ${churnFollowups.length}곳`}
            </strong>
            <div className="space-y-0.5 text-[12px]" style={{ color: "var(--ink-secondary)" }}>
              {churnFollowups.slice(0, 3).map((f) => {
                const score = typeof f.churn_score === "number" ? f.churn_score : 0;
                return (
                  <div key={f.key} className="flex flex-wrap items-center gap-2">
                    <span>{f.label}</span>
                    <span>
                      · {cacheReturnNote(f)}
                    </span>
                    {devMode && (
                      <code className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                        {`churn_score=${score.toFixed(2)}`}
                      </code>
                    )}
                  </div>
                );
              })}
            </div>
            {onOpenOverviewFollowups && (
              <div className="pt-1">
                <button
                  type="button"
                  onClick={onOpenOverviewFollowups}
                  className="text-[12px] font-medium underline underline-offset-2"
                  style={{ color: "var(--accent)" }}
                  data-testid="cleanup-open-followups-link"
                >
                  다시 쌓인 캐시 관리 보기
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Main Summary + 2-Phase Preview/Confirm + Candidate List */}
      <section
        aria-label="정리 후보 목록"
        className="dahri-cleanup-summary-card"
      >
        <div className="dahri-cleanup-summary-head">
          <div className="space-y-1">
            <div className="dahri-cleanup-metrics-row">
              <span className="text-[13.5px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                정리 후보 크기
              </span>
              <span className="dahri-cleanup-net-bytes" data-testid="cleanup-net-bytes">
                {formatBytes(netTotalBytes)}
              </span>
              {selectedItems.length > 0 && (
                <span className="dahri-cleanup-gross-note" data-testid="cleanup-selected-summary">
                  {`선택됨 ${selectedItems.length}개 · ${formatBytes(selectedNetBytes)}`}
                </span>
              )}
            </div>
            {hasCoveredOverlap && (
              <p
                className="text-[12px] flex items-center gap-1.5"
                style={{ color: "var(--ink-secondary)" }}
                data-testid="cleanup-dedup-notice"
              >
                <Info size={13} strokeWidth={1.6} style={{ color: "var(--shield)" }} aria-hidden="true" />
                <span>
                  {`전체 ${formatBytes(grossTotalBytes)} 중 겹치는 하위 폴더를 빼면 ${formatBytes(netTotalBytes)}가 남아요.`}
                </span>
              </p>
            )}
          </div>

          <button
            type="button"
            disabled={loadingPlan || executing || selectedIds.size === 0}
            onClick={() => void handleOpenPreview()}
            className="dahri-btn-primary"
            data-testid="cleanup-preview-button"
          >
            {subTab === "installers" ? (
              <Trash2 size={14} aria-hidden="true" />
            ) : (
              <FolderLock size={14} aria-hidden="true" />
            )}
            <span>미리보기</span>
          </button>
        </div>

        {/* Phase 2 Confirmation Panel */}
        {previewConfirmed && plan && selectedItems.length > 0 && (
          <div
            className="dahri-cleanup-confirm-box"
            data-testid="cleanup-confirm-panel"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <strong className="text-[13.5px]" style={{ color: "var(--pending)" }}>
                선택한 항목 {selectedItems.length}개 · {formatBytes(selectedNetBytes)}
              </strong>
              {devMode && (
                <span className="font-mono-tabular text-[11.5px]" style={{ color: "var(--ink-secondary)" }}>
                  {plan.data.plan_id}
                </span>
              )}
            </div>

            {hasMixedDisposal && <p className="text-[12.5px]">
              같은 볼륨의 항목은 복원 대기함으로, 다른 볼륨의 항목은 Finder 휴지통으로 옮깁니다.
            </p>}

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={executing}
                onClick={() => void handleExecute()}
                className="dahri-btn-primary"
                data-testid="cleanup-execute-button"
              >
                {executing
                  ? "옮기는 중…"
                  : isInstallerOrTrashOnly
                    ? "Finder 휴지통으로 옮기기"
                    : hasMixedDisposal ? "선택 항목 옮기기" : "복원 대기함으로 옮기기"}
              </button>
              <button
                type="button"
                disabled={executing}
                onClick={() => setPreviewConfirmed(false)}
                className="dahri-btn-secondary"
              >
                취소
              </button>
            </div>
          </div>
        )}

        {/* Item List */}
        <div className="dahri-cleanup-item-list">
          {loadingPlan && !plan ? (
            <div className="p-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
              정리 항목 점검 중
            </div>
          ) : items.length === 0 && !errorInfo && plan?.data.scan_status === "complete" ? (
            <div className="p-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
              정리할 항목이 없습니다.
            </div>
          ) : (
            items.map((item) => {
              const checked = selectedIds.has(item.item_id);
              const tierLabel = REGRET_TIER_LABELS[item.regret_tier] ?? "확인 필요";
              const isTrashMode = item.disposal_mode === "trash";
              return (
                <div
                  key={item.item_id}
                  className="dahri-cleanup-item"
                  data-testid={`cleanup-item-${item.item_id}`}
                >
                  <div className="dahri-cleanup-item-top">
                    <label className="dahri-cleanup-item-check">
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={executing}
                        onChange={() => toggleItem(item.item_id)}
                        aria-label={`${item.label} 선택`}
                      />
                      <div className="min-w-0 flex-1">
                        <div className="dahri-cleanup-item-title">{item.label}</div>
                        <div className="dahri-cleanup-item-path">{item.path}</div>
                        <div className="dahri-cleanup-badges">
                          <span
                            className="dahri-regret-badge"
                            data-tier={item.regret_tier}
                            data-testid={`regret-badge-${item.item_id}`}
                          >
                            {tierLabel}
                          </span>
                          <span className="dahri-cleanup-chip">
                            {getCategoryLabelKo(item.category)}
                          </span>
                          <span className="dahri-cleanup-chip">
                            {isTrashMode ? "Finder 휴지통으로 옮겨요" : "복원 대기함"}
                          </span>
                          {item.churn_demoted && (
                            <span
                              className="dahri-cleanup-chip"
                              data-testid={`churn-demoted-${item.item_id}`}
                              style={{
                                background: "var(--pending-tint)",
                                borderColor: "var(--pending-border)",
                                color: "var(--pending)",
                              }}
                            >
                              정리한 뒤 다시 쌓인 기록이 있어요
                            </span>
                          )}
                          {item.covered_by && (
                            <span
                              className="dahri-cleanup-chip"
                              data-testid={`covered-by-${item.item_id}`}
                            >
                              {`${itemLabelById.get(item.covered_by) ?? item.covered_by}에 포함되어 중복 계산 제외`}
                            </span>
                          )}
                        </div>
                      </div>
                    </label>

                    <div className="dahri-cleanup-size-col">
                      <div className="dahri-cleanup-size-main">
                        {item.covered_by ? "중복 제외" : formatBytes(item.net_size_bytes)}
                      </div>
                      {(item.covered_by || item.size_bytes !== item.net_size_bytes) && (
                        <div className="dahri-cleanup-size-sub">
                          {`원본 ${formatBytes(item.size_bytes)}`}
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Expandable "항목 정보" Disclosure */}
                  <details
                    className="dahri-why-safe"
                    data-testid={`why-safe-${item.item_id}`}
                  >
                    <summary>
                      <ChevronRight size={13} aria-hidden="true" />
                      <span>항목 정보</span>
                    </summary>
                    <div className="dahri-why-safe-body">
                      <p>{item.explanation.why_safe}</p>
                      <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                        {item.explanation.recoverability}
                      </p>
                      {devMode && (
                        <p className="font-mono-tabular text-[11.5px]" style={{ color: "var(--ink-muted)" }}>
                          {item.explanation.source_rule}
                          {typeof item.churn_score === "number" && item.churn_score > 0
                            ? ` · churn_score=${item.churn_score.toFixed(2)}`
                            : ""}
                        </p>
                      )}
                    </div>
                  </details>
                </div>
              );
            })
          )}
        </div>
      </section>

      {/* Protected Items Disclosure */}
      {protectedItems.length > 0 && (
        <details
          className="dahri-cleanup-summary-card"
          data-testid="cleanup-protected-items"
        >
          <summary className="cursor-pointer px-4 py-3 text-[13px] font-medium flex items-center gap-2" style={{ color: "var(--ink-secondary)" }}>
            <ShieldCheck size={15} style={{ color: "var(--shield)" }} aria-hidden="true" />
            <span>{`제외 이유 · ${protectedItems.length}개`}</span>
          </summary>
          <div className="divide-y divide-[var(--border-hairline)]">
            {protectedItems.map((pItem) => (
              <div key={pItem.item_id} className="px-4 py-2.5 text-[12.5px] space-y-0.5">
                <div className="font-medium" style={{ color: "var(--ink-primary)" }}>
                  {pItem.label}
                </div>
                <div className="font-mono-tabular text-[11.5px]" style={{ color: "var(--ink-muted)" }}>
                  {pItem.path}
                </div>
                <div style={{ color: "var(--shield)" }}>
                  {pItem.protected_reason || pItem.explanation.why_kept_if_filtered || "사용 중이거나 보호 대상입니다."}
                </div>
              </div>
            ))}
          </div>
        </details>
      )}

      {subTab === "clean" && (
        <VmSparseDiskSection
          disks={vmSparseDisks}
          onNotify={onNotify}
          testIdPrefix="cleanup"
        />
      )}

      {subTab === "clean" && (
        <section
          aria-label="개발 도구 공식 정리 명령"
          className="dahri-cleanup-summary-card p-4 space-y-3"
          data-testid="cleanup-dev-recipes-card"
        >
          <div className="space-y-0.5">
            <h3 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              개발 도구 공식 정리 명령
            </h3>
            <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
              도구별 정리 범위를 확인하세요.
            </p>
          </div>
          <div className="divide-y divide-[var(--border-hairline)]">
            {DEV_GC_RECIPES.map((recipe) => (
              <div
                key={recipe.recipeId}
                className="py-2.5 first:pt-0 last:pb-0 flex flex-wrap items-center justify-between gap-3"
                data-testid={`cleanup-recipe-row-${recipe.recipeId}`}
              >
                <div className="min-w-0 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[13px] font-medium" style={{ color: "var(--ink-primary)" }}>
                      {recipe.labelKo}
                    </span>
                    <code
                      className="font-mono-tabular text-[11px] px-1.5 py-0.5 rounded-[4px] border"
                      style={{
                        background: "var(--bg-canvas)",
                        borderColor: "var(--border-hairline)",
                        color: "var(--ink-muted)",
                      }}
                    >
                      {recipe.commandHint}
                    </code>
                  </div>
                  <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                    {recipe.descriptionKo}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() =>
                    openRecipePreview({
                      recipeId: recipe.recipeId,
                      subjectId: recipe.subjectId,
                    })
                  }
                  className="dahri-btn-secondary shrink-0"
                  data-testid={`cleanup-recipe-btn-${recipe.recipeId}`}
                >
                  미리보기
                </button>
              </div>
            ))}
          </div>
        </section>
      )}

      {localRecipeTarget && (
        <RecipePreviewDialog
          target={localRecipeTarget}
          onClose={() => setLocalRecipeTarget(null)}
          onNotify={onNotify ?? (() => {})}
          onOpenLedger={onOpenLedger}
          onComplete={() => {
            void onRefreshLedger?.();
            void onMutated?.({
              refreshXray: true,
              refreshQuarantine: true,
              refreshStatus: true,
              refreshSteward: true,
            });
            void loadPlan(subTab);
          }}
        />
      )}
        </>
      )}
    </div>
  );
}
