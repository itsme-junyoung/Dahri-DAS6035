import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Info,
  Package,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import {
  dahriApi,
  executeSlim,
  executeUninstall,
  listHistoricalOrphans,
  listSlimApps,
  listUninstallApps,
  planSlim,
  planUninstall,
} from "../../lib/apiClient";
import { DevDetails } from "../../lib/devMode";
import { InfoTooltip } from "../InfoTooltip";
import { formatApiErrorKo, type FriendlyErrorKo } from "../../lib/errorEmpathy";
import type {
  HistoricalOrphanGroup,
  HistoricalOrphanScanResponse,
  InstalledAppSummary,
  MaintenanceExecuteResponse,
  NotifyFn,
  SlimAppSummary,
  SlimInventoryResponse,
  SlimPlanResponse,
  StewardInsightItem,
  UninstallInventoryResponse,
  UninstallPlanResponse,
  UninstallRemnantBucket,
} from "../../lib/types";
import "./AppManagerPanel.css";

export interface AppManagerPanelProps {
  onNotify?: NotifyFn;
  onMutated?: () => Promise<void> | void;
  onOpenOverviewSection?: (section: "developer-activity") => void;
}

type AppFilter = "all" | "homebrew" | "slimmable";

const BUCKET_ORDER: Array<UninstallRemnantBucket["bucket"]> = [
  "own",
  "with_data",
  "keep_data",
  "review_only_system_files",
];

const BUCKET_LABELS: Record<UninstallRemnantBucket["bucket"], string> = {
  own: "앱 본체",
  with_data: "함께 정리할 캐시·설정",
  keep_data: "기본 유지 데이터",
  review_only_system_files: "검토 전용 시스템 파일 — 자동 삭제 안 함",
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

function getSourceLabel(source: InstalledAppSummary["source"]): string {
  switch (source) {
    case "homebrew_cask":
      return "Homebrew 앱";
    case "mas":
      return "App Store";
    default:
      return "일반 앱";
  }
}

function getSpctlLabel(status: SlimPlanResponse["baseline_spctl_status"]): string {
  switch (status) {
    case "accepted":
      return "Apple 보안 서명 확인됨";
    case "ad_hoc":
      return "로컬 서명 앱";
    case "rejected":
      return "Apple 보안 서명 미승인";
    default:
      return "서명 상태 미확인";
  }
}

export function AppManagerPanel({
  onNotify,
  onMutated,
  onOpenOverviewSection,
}: AppManagerPanelProps) {
  const [uninstallInv, setUninstallInv] = useState<UninstallInventoryResponse | null>(null);
  const [slimInv, setSlimInv] = useState<SlimInventoryResponse | null>(null);
  const [remnantInsights, setRemnantInsights] = useState<StewardInsightItem[] | null>(null);
  const [sentinelError, setSentinelError] = useState<FriendlyErrorKo | null>(null);
  const [sentinelErrorDetail, setSentinelErrorDetail] = useState<string | null>(null);
  const [dismissingInsightId, setDismissingInsightId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorInfo, setErrorInfo] = useState<FriendlyErrorKo | null>(null);
  const [lastResult, setLastResult] = useState<MaintenanceExecuteResponse | null>(null);
  const [orphanScan, setOrphanScan] = useState<HistoricalOrphanScanResponse | null>(null);
  const [orphanLoading, setOrphanLoading] = useState(false);
  const [orphanError, setOrphanError] = useState<FriendlyErrorKo | null>(null);
  const [orphanErrorDetail, setOrphanErrorDetail] = useState<string | null>(null);

  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<AppFilter>("all");

  // Uninstall drawer state
  const [uninstallTarget, setUninstallTarget] = useState<InstalledAppSummary | null>(null);
  const [uninstallPlan, setUninstallPlan] = useState<UninstallPlanResponse | null>(null);
  const [planningUninstall, setPlanningUninstall] = useState(false);
  const [selectedUninstallIds, setSelectedUninstallIds] = useState<Set<string>>(new Set());
  const [useBrewNozap, setUseBrewNozap] = useState(false);
  const [uninstallConfirmed, setUninstallConfirmed] = useState(false);
  const [executingUninstall, setExecutingUninstall] = useState(false);
  const [uninstallError, setUninstallError] = useState<FriendlyErrorKo | null>(null);

  // Slim drawer state
  const [slimTarget, setSlimTarget] = useState<SlimAppSummary | null>(null);
  const [slimPlan, setSlimPlan] = useState<SlimPlanResponse | null>(null);
  const [planningSlim, setPlanningSlim] = useState(false);
  const [slimConfirmed, setSlimConfirmed] = useState(false);
  const [executingSlim, setExecutingSlim] = useState(false);
  const [slimError, setSlimError] = useState<FriendlyErrorKo | null>(null);

  const loadInventory = useCallback(async () => {
    setLoading(true);
    setErrorInfo(null);
    setSentinelError(null);
    setSentinelErrorDetail(null);
    try {
      const [uRes, sRes, insightOutcome] = await Promise.all([
        listUninstallApps().catch(() => null),
        listSlimApps().catch(() => null),
        dahriApi
          .listStewardInsights({ bucket: "active" })
          .then((items) => ({ ok: true as const, items }))
          .catch((err: unknown) => ({ ok: false as const, err })),
      ]);
      if (uRes && Array.isArray(uRes.apps)) {
        setUninstallInv(uRes);
      } else {
        setUninstallInv(null);
      }
      if (sRes && Array.isArray(sRes.apps)) {
        setSlimInv(sRes);
      } else {
        setSlimInv(null);
      }
      if (insightOutcome.ok) {
        const list = Array.isArray(insightOutcome.items) ? insightOutcome.items : [];
        setRemnantInsights(
          list.filter(
            (item) =>
              item.kind === "personal_suggestion" &&
              item.payload?.personal_topic === "app_remnants" &&
              !item.is_synthetic,
          ),
        );
      } else {
        setRemnantInsights([]);
        const friendly = formatApiErrorKo(insightOutcome.err);
        setSentinelError({
          ...friendly,
          title: "폴더 접근 권한이 없어 확인하지 못했어요",
        });
        setSentinelErrorDetail(
          insightOutcome.err instanceof Error
            ? insightOutcome.err.message
            : String(insightOutcome.err),
        );
      }
      if (!uRes && !sRes) {
        setErrorInfo({
          title: "앱 목록을 불러오지 못했어요",
          cause: "일시적으로 설치된 앱 정보를 읽지 못했어요.",
          actionHint: "잠시 뒤 다시 확인하기를 눌러 주세요.",
          safetyNote: "설치된 앱과 데이터는 그대로 안전하게 남아 있어요.",
          code: "E_INTERNAL",
        });
      }
    } catch (err) {
      setErrorInfo(formatApiErrorKo(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadInventory();
  }, [loadInventory]);

  const slimByPath = useMemo(() => {
    const map = new Map<string, SlimAppSummary>();
    for (const app of slimInv?.apps ?? []) {
      map.set(app.bundle_path, app);
    }
    return map;
  }, [slimInv]);

  const rows = useMemo(() => {
    const uninstallApps = uninstallInv?.apps ?? [];
    const seenPaths = new Set<string>();
    const combined: Array<{
      key: string;
      app: InstalledAppSummary | null;
      slim: SlimAppSummary | null;
      name: string;
      bundlePath: string;
      bundleId: string | null;
      sizeBytes: number;
    }> = [];

    for (const app of uninstallApps) {
      seenPaths.add(app.bundle_path);
      combined.push({
        key: app.app_id || app.bundle_path,
        app,
        slim: slimByPath.get(app.bundle_path) ?? null,
        name: app.name,
        bundlePath: app.bundle_path,
        bundleId: app.bundle_id ?? null,
        sizeBytes: app.size_bytes,
      });
    }

    for (const sApp of slimInv?.apps ?? []) {
      if (seenPaths.has(sApp.bundle_path)) continue;
      combined.push({
        key: sApp.app_id || sApp.bundle_path,
        app: null,
        slim: sApp,
        name: sApp.name,
        bundlePath: sApp.bundle_path,
        bundleId: sApp.bundle_id ?? null,
        sizeBytes: sApp.total_bytes,
      });
    }

    const q = query.trim().toLowerCase();
    return combined.filter((row) => {
      if (filter === "homebrew" && row.app?.source !== "homebrew_cask") {
        return false;
      }
      if (filter === "slimmable" && !row.slim?.eligible) {
        return false;
      }
      if (!q) return true;
      return (
        row.name.toLowerCase().includes(q) ||
        row.bundlePath.toLowerCase().includes(q) ||
        (row.bundleId?.toLowerCase().includes(q) ?? false)
      );
    });
  }, [uninstallInv, slimInv, slimByPath, query, filter]);

  const partialScan =
    (uninstallInv && uninstallInv.scan_status !== "complete") ||
    (slimInv && slimInv.scan_status !== "complete");

  const openUninstallDrawer = async (app: InstalledAppSummary) => {
    setSlimTarget(null);
    setSlimPlan(null);
    setUninstallTarget(app);
    setUninstallPlan(null);
    setUninstallError(null);
    setUninstallConfirmed(false);
    setUseBrewNozap(false);
    setPlanningUninstall(true);
    try {
      const plan = await planUninstall({
        bundle_path: app.bundle_path,
        bundle_id: app.bundle_id ?? null,
        remnant_only: false,
      });
      setUninstallPlan(plan);
      const defaults = new Set<string>();
      for (const bucket of plan.buckets ?? []) {
        if (bucket.bucket === "review_only_system_files" || !bucket.selectable) {
          continue;
        }
        if (bucket.bucket === "keep_data") {
          continue;
        }
        for (const item of bucket.items ?? []) {
          if (item.selected_by_default) {
            defaults.add(item.item_id);
          }
        }
      }
      setSelectedUninstallIds(defaults);
      setUseBrewNozap(Boolean(plan.brew_nozap_command));
    } catch (err) {
      setUninstallError(formatApiErrorKo(err));
    } finally {
      setPlanningUninstall(false);
    }
  };

  const openRemnantUninstallDrawer = async (item: StewardInsightItem) => {
    const appName = item.subject_label_ko || "지운 앱";
    const bundlePath =
      item.payload?.app_bundle_path || `/Applications/${appName}.app`;
    const bundleId = item.payload?.app_bundle_id ?? null;
    const summaryTarget: InstalledAppSummary = {
      app_id: item.subject_id,
      name: appName,
      bundle_id: bundleId,
      bundle_path: bundlePath,
      version: item.payload?.app_version ?? null,
      source: "application",
      cask_token: null,
      size_bytes: item.payload?.current_bytes ?? 0,
      architectures: [],
      is_apple_system: false,
      is_critical_protected: false,
      is_data_protected: false,
      official_uninstaller_hint: null,
      last_used_at: null,
    };
    setSlimTarget(null);
    setSlimPlan(null);
    setUninstallTarget(summaryTarget);
    setUninstallPlan(null);
    setUninstallError(null);
    setUninstallConfirmed(false);
    setUseBrewNozap(false);
    setPlanningUninstall(true);
    try {
      const plan = await planUninstall({
        bundle_path: bundlePath,
        bundle_id: bundleId,
        app_name: appName,
        insight_id: item.id,
        remnant_only: true,
      });
      setUninstallPlan(plan);
      const defaults = new Set<string>();
      for (const bucket of plan.buckets ?? []) {
        if (bucket.bucket === "review_only_system_files" || !bucket.selectable) {
          continue;
        }
        if (bucket.bucket === "keep_data") {
          continue;
        }
        for (const cand of bucket.items ?? []) {
          if (cand.selected_by_default) {
            defaults.add(cand.item_id);
          }
        }
      }
      setSelectedUninstallIds(defaults);
    } catch (err) {
      setUninstallError(formatApiErrorKo(err));
    } finally {
      setPlanningUninstall(false);
    }
  };

  const handleDismissRemnantInsight = async (insightId: string) => {
    if (dismissingInsightId) return;
    setDismissingInsightId(insightId);
    try {
      await dahriApi.applyStewardInsightAction(insightId, { action: "dismiss" });
      setRemnantInsights((prev) => (prev ? prev.filter((item) => item.id !== insightId) : prev));
      onNotify?.("이 앱의 남은 파일 안내를 닫았어요. 같은 버전은 다시 알리지 않아요.", "safe");
      await onMutated?.();
    } catch (err) {
      onNotify?.(formatApiErrorKo(err).title, "blocked");
    } finally {
      setDismissingInsightId(null);
    }
  };

  const handleScanHistoricalOrphans = useCallback(async () => {
    setOrphanLoading(true);
    setOrphanError(null);
    setOrphanErrorDetail(null);
    try {
      const res = await listHistoricalOrphans();
      setOrphanScan(res);
    } catch (err) {
      setOrphanError(formatApiErrorKo(err));
      setOrphanErrorDetail(err instanceof Error ? err.message : String(err));
    } finally {
      setOrphanLoading(false);
    }
  }, []);

  const openOrphanUninstallDrawer = async (group: HistoricalOrphanGroup) => {
    const summaryTarget: InstalledAppSummary = {
      app_id: group.orphan_id,
      name: group.app_name,
      bundle_id: group.bundle_id ?? null,
      bundle_path: group.inferred_bundle_path,
      version: null,
      source: "application",
      cask_token: null,
      size_bytes: group.total_bytes,
      architectures: [],
      is_apple_system: false,
      is_critical_protected: false,
      is_data_protected: false,
      official_uninstaller_hint: null,
      last_used_at: group.last_modified_at,
    };
    setSlimTarget(null);
    setSlimPlan(null);
    setUninstallTarget(summaryTarget);
    setUninstallPlan(null);
    setUninstallError(null);
    setUninstallConfirmed(false);
    setUseBrewNozap(false);
    setPlanningUninstall(true);
    try {
      const plan = await planUninstall({
        bundle_path: group.inferred_bundle_path,
        bundle_id: group.bundle_id ?? null,
        app_name: group.app_name,
        remnant_only: true,
      });
      setUninstallPlan(plan);
      const defaults = new Set<string>();
      for (const bucket of plan.buckets ?? []) {
        if (bucket.bucket === "review_only_system_files" || !bucket.selectable) {
          continue;
        }
        if (bucket.bucket === "keep_data") {
          continue;
        }
        for (const cand of bucket.items ?? []) {
          if (cand.selected_by_default) {
            defaults.add(cand.item_id);
          }
        }
      }
      setSelectedUninstallIds(defaults);
    } catch (err) {
      setUninstallError(formatApiErrorKo(err));
    } finally {
      setPlanningUninstall(false);
    }
  };

  const openSlimDrawer = async (slimApp: SlimAppSummary) => {
    setUninstallTarget(null);
    setUninstallPlan(null);
    setSlimTarget(slimApp);
    setSlimPlan(null);
    setSlimError(null);
    setSlimConfirmed(false);
    setPlanningSlim(true);
    try {
      const plan = await planSlim({ bundle_path: slimApp.bundle_path });
      setSlimPlan(plan);
    } catch (err) {
      setSlimError(formatApiErrorKo(err));
    } finally {
      setPlanningSlim(false);
    }
  };

  const toggleUninstallItem = (itemId: string) => {
    setSelectedUninstallIds((prev) => {
      const next = new Set(prev);
      if (next.has(itemId)) next.delete(itemId);
      else next.add(itemId);
      return next;
    });
  };

  const selectedKeepData = useMemo(() => {
    if (!uninstallPlan) return false;
    const keepBucket = uninstallPlan.buckets?.find((b) => b.bucket === "keep_data");
    if (!keepBucket) return false;
    return (keepBucket.items ?? []).some((item) => selectedUninstallIds.has(item.item_id));
  }, [uninstallPlan, selectedUninstallIds]);

  const handleExecuteUninstall = async () => {
    if (!uninstallPlan || !uninstallConfirmed || executingUninstall) return;
    setExecutingUninstall(true);
    setUninstallError(null);
    try {
      const res = await executeUninstall({
        plan_id: uninstallPlan.plan_id,
        approval_token: uninstallPlan.approval_grant.token,
        selected_item_ids: Array.from(selectedUninstallIds),
        include_keep_data: selectedKeepData,
        use_brew_nozap: Boolean(uninstallPlan.brew_nozap_command && useBrewNozap),
      });
      setLastResult(res);
      setUninstallTarget(null);
      setUninstallPlan(null);
      onNotify?.(
        res.restore_guidance_ko || "선택한 앱과 캐시를 Finder 휴지통으로 옮겼어요.",
        "safe",
      );
      await loadInventory();
      await onMutated?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setUninstallError(friendly);
      onNotify?.(`${friendly.title} — ${friendly.actionHint}`, "blocked");
    } finally {
      setExecutingUninstall(false);
    }
  };

  const handleExecuteSlim = async () => {
    if (!slimPlan || !slimConfirmed || executingSlim) return;
    setExecutingSlim(true);
    setSlimError(null);
    try {
      const targets =
        slimPlan.slim_targets && slimPlan.slim_targets.length > 0
          ? slimPlan.slim_targets
          : [slimPlan.app.bundle_path];
      const res = await executeSlim({
        plan_id: slimPlan.plan_id,
        approval_token: slimPlan.approval_grant.token,
        selected_item_ids: targets,
      });
      setLastResult(res);
      setSlimTarget(null);
      setSlimPlan(null);
      onNotify?.(
        res.restore_guidance_ko ||
          `${slimPlan.app.name} 용량 줄이기를 마쳐 ${formatBytes(res.total_bytes_reclaimed)} 공간을 확보했어요.`,
        "safe",
      );
      await loadInventory();
      await onMutated?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setSlimError(friendly);
      onNotify?.(`${friendly.title} — ${friendly.actionHint}`, "blocked");
    } finally {
      setExecutingSlim(false);
    }
  };

  useEffect(() => {
    if (!uninstallTarget && !slimTarget) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !executingUninstall && !executingSlim) {
        setUninstallTarget(null);
        setSlimTarget(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [uninstallTarget, slimTarget, executingUninstall, executingSlim]);

  return (
    <div className="dahri-apps-panel" data-testid="app-manager-panel">
      {/* Toolbar */}
      <div className="dahri-apps-toolbar">
        <div className="flex flex-wrap items-center gap-3 flex-1 min-w-0">
          <div className="dahri-apps-search-wrap">
            <Search size={14} className="dahri-apps-search-icon" aria-hidden="true" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="앱 이름 또는 경로로 검색해요…"
              aria-label="설치된 앱 검색"
              className="dahri-apps-search-input"
              data-testid="app-manager-search"
            />
          </div>

          <div
            role="tablist"
            aria-label="앱 필터"
            className="dahri-cleanup-subtabs"
          >
            {(
              [
                { id: "all", label: "전체" },
                { id: "homebrew", label: "Homebrew 앱" },
                { id: "slimmable", label: "용량 줄이기 가능" },
              ] as Array<{ id: AppFilter; label: string }>
            ).map((pill) => (
              <button
                key={pill.id}
                type="button"
                role="tab"
                aria-selected={filter === pill.id}
                onClick={() => setFilter(pill.id)}
                className="dahri-cleanup-subtab"
                data-testid={`app-filter-${pill.id}`}
              >
                {pill.label}
              </button>
            ))}
          </div>
          <InfoTooltip
            label="앱 용량 줄이기 안내"
            content="Apple Silicon에서 쓰지 않는 Intel용 실행 코드만 덜어내고, 원래 앱은 Finder 휴지통으로 옮겨요."
            testId="app-slim-info-tooltip"
          />
        </div>

        <button
          type="button"
          disabled={loading}
          onClick={() => void loadInventory()}
          className="dahri-btn-secondary"
          data-testid="app-manager-refresh"
        >
          <RefreshCw size={13} className={loading ? "animate-spin" : ""} aria-hidden="true" />
          <span>{loading ? "확인하는 중…" : "다시 확인하기"}</span>
        </button>
      </div>

      {/* Partial-Scan Honest Banner */}
      {partialScan && (
        <div
          role="status"
          className="dahri-cleanup-banner"
          data-tone="pending"
          data-testid="app-partial-scan-banner"
        >
          <AlertTriangle size={16} strokeWidth={1.6} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="dahri-cleanup-banner-body">
            <strong>앱 목록을 끝까지 확인하지 못해 공유 데이터는 건드리지 않았어요</strong>
            <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
              다른 앱과 연결된 설정이나 공유 폴더는 안전을 위해 자동으로 보호해요.
            </span>
          </div>
        </div>
      )}

      {/* Error or Result Banner */}
      {errorInfo && (
        <div role="alert" className="dahri-cleanup-banner" data-tone="blocked">
          <ShieldAlert size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="dahri-cleanup-banner-body">
            <strong>{errorInfo.title}</strong>
            <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
              {`${errorInfo.cause} ${errorInfo.actionHint}`}
            </span>
          </div>
        </div>
      )}

      {lastResult && (
        <div
          role="status"
          className="dahri-cleanup-banner"
          data-tone="safe"
          data-testid="app-manager-result-banner"
        >
          <CheckCircle2 size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="dahri-cleanup-banner-body">
            <strong>{`작업을 마쳤어요 · ${formatBytes(lastResult.total_bytes_reclaimed)}`}</strong>
            {lastResult.restore_guidance_ko && (
              <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                {lastResult.restore_guidance_ko}
              </span>
            )}
          </div>
        </div>
      )}

      {/* 5-State Trash Sentinel Card */}
      <section
        aria-label="지운 앱 남은 파일 감시"
        className="rounded-[10px] border p-4 space-y-3"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
        }}
        data-testid="trash-sentinel-card"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Trash2 size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
            <h2 className="text-[14.5px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              지운 앱 남은 파일
            </h2>
          </div>
          <span className="text-[12px]" style={{ color: "var(--ink-muted)" }} data-testid="trash-sentinel-disclosure">
            Finder 휴지통으로 옮겨요
          </span>
        </div>

        {loading && remnantInsights === null ? (
          <p className="text-[13px]" style={{ color: "var(--ink-muted)" }} data-testid="trash-sentinel-loading">
            방금 지운 앱의 남은 파일을 확인하고 있어요…
          </p>
        ) : sentinelError ? (
          <div
            role="alert"
            className="dahri-cleanup-banner"
            data-tone="blocked"
            data-testid="trash-sentinel-error"
          >
            <ShieldAlert size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
            <div className="dahri-cleanup-banner-body">
              <strong>{sentinelError.title}</strong>
              <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                {`${sentinelError.cause} ${sentinelError.actionHint}`}
              </span>
              {sentinelErrorDetail && (
                <DevDetails
                  summary="자세한 오류 정보"
                  testId="trash-sentinel-error-details"
                  className="mt-1 text-[12px]"
                  style={{ color: "var(--ink-muted)" }}
                >
                  <code className="font-mono-tabular break-all">{sentinelErrorDetail}</code>
                </DevDetails>
              )}
            </div>
          </div>
        ) : !remnantInsights || remnantInsights.length === 0 ? (
          <p className="text-[13px]" style={{ color: "var(--ink-muted)" }} data-testid="trash-sentinel-empty">
            방금 지운 앱의 남은 파일이 없어요
          </p>
        ) : (
          <div className="space-y-2.5" data-testid="trash-sentinel-success">
            {remnantInsights.map((item) => {
              const isPartial =
                item.measurement_status === "partial" ||
                Boolean(item.payload?.sibling_held_back);
              const bytes = item.payload?.current_bytes ?? 0;
              return (
                <div
                  key={item.id}
                  className="rounded-[8px] border p-3 flex flex-wrap items-center justify-between gap-3"
                  style={{
                    background: "var(--bg-canvas)",
                    borderColor: "var(--border-hairline)",
                  }}
                  data-testid={`trash-sentinel-item-${item.id}`}
                >
                  <div className="space-y-1 min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-[13.5px]" style={{ color: "var(--ink-primary)" }}>
                        {item.subject_label_ko}
                      </span>
                      <span className="font-mono-tabular text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                        {formatBytes(bytes)}
                      </span>
                      {isPartial && (
                        <span
                          className="dahri-app-pill"
                          data-tone="pending"
                          data-testid="trash-sentinel-partial"
                        >
                          <AlertTriangle size={11} aria-hidden="true" />
                          <span>일부 항목은 활성 앱 보호로 제외했어요</span>
                        </span>
                      )}
                    </div>
                    <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                      {item.body_ko || "남은 캐시와 설정 파일을 Finder 휴지통으로 옮겨요."}
                    </p>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      disabled={dismissingInsightId === item.id}
                      onClick={() => void handleDismissRemnantInsight(item.id)}
                      className="dahri-btn-secondary"
                      data-testid={`trash-sentinel-dismiss-btn-${item.id}`}
                    >
                      괜찮아요
                    </button>
                    <button
                      type="button"
                      onClick={() => void openRemnantUninstallDrawer(item)}
                      className="dahri-btn-primary"
                      data-testid={`trash-sentinel-trash-btn-${item.id}`}
                    >
                      <Trash2 size={13} aria-hidden="true" />
                      <span>휴지통으로 옮기기</span>
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* On-Demand Historical Orphan Hunter (Phase 2-4, Process 5 Seatbelt + >=30d guard) */}
      <section
        aria-label="오래된 앱 남은 파일 찾기"
        className="rounded-[10px] border p-4 space-y-3"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
        }}
        data-testid="historical-orphans-card"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="space-y-0.5">
            <div className="flex items-center gap-2">
              <Search size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
              <h2 className="text-[14.5px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                오래된 앱 남은 파일 찾기
              </h2>
            </div>
            <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              30일 이상 바뀌지 않고 설치된 앱과 패키지 기록이 없는 흔적만 읽기 전용 격리 환경에서 찾아요. Finder 휴지통으로 옮겨요.
            </p>
          </div>
          <button
            type="button"
            disabled={orphanLoading}
            onClick={() => void handleScanHistoricalOrphans()}
            className="dahri-btn-secondary"
            data-testid="historical-orphans-scan-btn"
          >
            <RefreshCw size={13} className={orphanLoading ? "animate-spin" : ""} aria-hidden="true" />
            <span>{orphanLoading ? "찾는 중…" : "30일 지난 흔적 찾기"}</span>
          </button>
        </div>

        {orphanError ? (
          <div
            role="alert"
            className="dahri-cleanup-banner"
            data-tone="blocked"
            data-testid="historical-orphans-error"
          >
            <ShieldAlert size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
            <div className="dahri-cleanup-banner-body">
              <strong>{orphanError.title}</strong>
              <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                {`${orphanError.cause} ${orphanError.actionHint}`}
              </span>
              {orphanErrorDetail && (
                <DevDetails summary="자세한 오류 정보" className="mt-1 text-[12px]">
                  <code className="font-mono-tabular break-all">{orphanErrorDetail}</code>
                </DevDetails>
              )}
            </div>
          </div>
        ) : orphanScan === null ? (
          <p className="text-[13px]" style={{ color: "var(--ink-muted)" }} data-testid="historical-orphans-idle">
            필요할 때 버튼을 눌러 예전에 지운 앱의 오래된 캐시·설정 흔적이 남아 있는지 확인해 보세요.
          </p>
        ) : (
          <div className="space-y-2.5">
            {orphanScan.scan_status !== "complete" && (
              <div
                role="status"
                className="dahri-cleanup-banner"
                data-tone="pending"
                data-testid="historical-orphans-partial"
              >
                <AlertTriangle size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
                <div className="dahri-cleanup-banner-body">
                  <strong>일부 라이브러리 폴더는 권한이 없어 건너뛰었어요</strong>
                  <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                    확인할 수 있는 범위에서 30일 이상 지난 안전 항목만 보여드려요.
                  </span>
                </div>
              </div>
            )}

            {(orphanScan.orphans ?? []).length === 0 ? (
              <p className="text-[13px]" style={{ color: "var(--ink-muted)" }} data-testid="historical-orphans-empty">
                30일 이상 남은 과거 앱 파일이 없어요.
              </p>
            ) : (
              <div className="space-y-2.5" data-testid="historical-orphans-list">
                {orphanScan.orphans!.map((group) => (
                  <div
                    key={group.orphan_id}
                    className="rounded-[8px] border p-3 flex flex-wrap items-center justify-between gap-3"
                    style={{
                      background: "var(--bg-canvas)",
                      borderColor: "var(--border-hairline)",
                    }}
                    data-testid={`historical-orphan-${group.orphan_id}`}
                  >
                    <div className="space-y-1 min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-[13.5px]" style={{ color: "var(--ink-primary)" }}>
                          {group.app_name}
                        </span>
                        <span className="font-mono-tabular text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                          {formatBytes(group.total_bytes)}
                        </span>
                        <span className="dahri-app-pill">
                          {`${group.inactive_days}일 이상 사용 안 함`}
                        </span>
                      </div>
                      <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                        {`${group.items?.length ?? 0}개 폴더·설정 파일 · ${(group.items ?? []).map((it) => it.category).filter((v, i, a) => a.indexOf(v) === i).join(", ")}`}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => void openOrphanUninstallDrawer(group)}
                      className="dahri-btn-primary"
                      data-testid={`historical-orphan-clean-${group.orphan_id}`}
                    >
                      <Trash2 size={13} aria-hidden="true" />
                      <span>정리 미리보기</span>
                    </button>
                  </div>
                ))}
              </div>
            )}

            {(orphanScan.protected_items ?? []).length > 0 && (
              <DevDetails
                summary={`안전 규칙으로 보호한 항목 ${orphanScan.protected_items!.length}개`}
                testId="historical-orphans-protected"
                className="text-[12px]"
                style={{ color: "var(--ink-muted)" }}
              >
                <ul className="space-y-1 pt-1">
                  {orphanScan.protected_items!.map((p) => (
                    <li key={p.path}>
                      <span className="font-medium">{p.label}</span> · {p.reason_ko}
                    </li>
                  ))}
                </ul>
              </DevDetails>
            )}
          </div>
        )}
      </section>

      {/* Link to canonical Disconnected IDE Workspaces section in Overview */}
      {onOpenOverviewSection && (
        <div
          className="flex flex-wrap items-center justify-between gap-2 px-1 text-[12.5px]"
          style={{ color: "var(--ink-secondary)" }}
          data-testid="app-ide-workspaces-link-row"
        >
          <span>연결이 끊긴 Cursor · VS Code · Antigravity 작업공간 기록은 개발 활동 섹션에서 관리할 수 있어요.</span>
          <button
            type="button"
            className="dahri-btn-secondary"
            onClick={() => onOpenOverviewSection("developer-activity")}
            data-testid="app-open-ide-workspaces-link"
          >
            개발 활동에서 보기
          </button>
        </div>
      )}

      {/* Scannable Apps Table */}
      <div className="dahri-apps-table-card">
        {loading && rows.length === 0 ? (
          <div className="p-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
            설치된 앱 목록을 불러오고 있어요…
          </div>
        ) : rows.length === 0 ? (
          <div className="p-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
            조건에 맞는 앱이 없어요.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="dahri-apps-table" data-testid="app-manager-table">
              <thead>
                <tr>
                  <th>앱</th>
                  <th>구성 · 출처</th>
                  <th className="text-right">용량</th>
                  <th className="text-right">작업</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const protectedApp =
                    Boolean(row.app?.is_apple_system) ||
                    Boolean(row.app?.is_critical_protected);
                  const canSlim = Boolean(row.slim?.eligible);
                  return (
                    <tr key={row.key} data-testid={`app-row-${row.key}`}>
                      <td>
                        <div className="font-semibold" style={{ color: "var(--ink-primary)" }}>
                          {row.name}
                        </div>
                        <div
                          className="font-mono-tabular text-[11.5px]"
                          style={{ color: "var(--ink-muted)" }}
                        >
                          {row.bundlePath}
                        </div>
                      </td>

                      <td>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {row.app && (
                            <span className="dahri-app-pill">
                              {getSourceLabel(row.app.source)}
                            </span>
                          )}
                          {row.app?.architectures?.map((arch) => (
                            <span key={arch} className="dahri-app-pill font-mono-tabular">
                              {arch}
                            </span>
                          ))}
                          {protectedApp && (
                            <span className="dahri-app-pill" data-tone="shield">
                              <ShieldCheck size={11} aria-hidden="true" />
                              보호 앱
                            </span>
                          )}
                          {row.app?.is_data_protected && (
                            <span className="dahri-app-pill" data-tone="pending">
                              데이터 보호
                            </span>
                          )}
                        </div>
                      </td>

                      <td className="text-right font-mono-tabular">
                        <div className="font-semibold" style={{ color: "var(--ink-primary)" }}>
                          {formatBytes(row.sizeBytes)}
                        </div>
                        {canSlim && row.slim && (
                          <div
                            className="text-[11.5px] whitespace-nowrap"
                            style={{ color: "var(--safe)" }}
                          >
                            {`용량 줄이기 약 ${formatBytes(row.slim.estimated_savings_bytes)} 절약`}
                          </div>
                        )}
                      </td>

                      <td className="text-right">
                        <div className="inline-flex items-center justify-end gap-2">
                          {row.slim && (
                            <button
                              type="button"
                              disabled={!canSlim}
                              title={
                                canSlim
                                  ? "앱 용량 줄이기 미리보기"
                                  : row.slim.ineligible_reason_ko || "용량을 줄일 수 없어요"
                              }
                              onClick={() => void openSlimDrawer(row.slim!)}
                              className="dahri-btn-secondary"
                              data-testid={`app-slim-btn-${row.key}`}
                            >
                              <Cpu size={13} aria-hidden="true" />
                              <span>앱 용량 줄이기</span>
                            </button>
                          )}

                          {row.app && (
                            <button
                              type="button"
                              disabled={protectedApp}
                              title={
                                protectedApp
                                  ? "macOS 기본 앱이나 필수 보호 앱은 정리하지 않아요"
                                  : "앱과 관련 캐시 정리하기"
                              }
                              onClick={() => void openUninstallDrawer(row.app!)}
                              className="dahri-btn-secondary"
                              data-testid={`app-uninstall-btn-${row.key}`}
                            >
                              <Trash2 size={13} aria-hidden="true" />
                              <span>앱 정리</span>
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Drawer 1: App Uninstall Drawer */}
      {uninstallTarget && (
        <div
          className="dahri-drawer-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="앱 정리 미리보기"
          onClick={() => {
            if (!executingUninstall) setUninstallTarget(null);
          }}
          data-testid="uninstall-drawer"
        >
          <div
            className="dahri-drawer-panel"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="dahri-drawer-header">
              <div>
                <h2 className="text-[16px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                  {`${uninstallTarget.name} 정리`}
                </h2>
                <p className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
                  {uninstallTarget.bundle_path}
                </p>
              </div>
              <button
                type="button"
                disabled={executingUninstall}
                onClick={() => setUninstallTarget(null)}
                aria-label="닫기"
                className="p-1.5 rounded-[6px] hover:bg-[var(--bg-hover)]"
              >
                <X size={16} />
              </button>
            </div>

            <div className="dahri-drawer-body">
              {planningUninstall && (
                <p className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                  앱과 연결된 캐시·설정 파일을 살펴보고 있어요…
                </p>
              )}

              {uninstallError && (
                <div role="alert" className="dahri-cleanup-banner" data-tone="blocked">
                  <ShieldAlert size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
                  <div className="dahri-cleanup-banner-body">
                    <strong>{uninstallError.title}</strong>
                    <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                      {`${uninstallError.cause} ${uninstallError.actionHint}`}
                    </span>
                    <span className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                      {uninstallError.safetyNote}
                    </span>
                  </div>
                </div>
              )}

              {uninstallPlan && (
                <>
                  {/* 17-vendor official uninstaller guidance */}
                  {(uninstallPlan.official_uninstaller_guidance ||
                    uninstallTarget.official_uninstaller_hint) && (
                    <div
                      className="dahri-cleanup-banner"
                      data-tone="pending"
                      data-testid="official-uninstaller-banner"
                    >
                      <Info size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
                      <div className="dahri-cleanup-banner-body">
                        <strong>공식 제거 프로그램 사용을 권장해요</strong>
                        <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                          {uninstallPlan.official_uninstaller_guidance ||
                            uninstallTarget.official_uninstaller_hint}
                        </span>
                      </div>
                    </div>
                  )}

                  {/* Amber sibling_present notice */}
                  {uninstallPlan.sibling_present && (
                    <div
                      className="dahri-cleanup-banner"
                      data-tone="pending"
                      data-testid="sibling-guard-banner"
                    >
                      <AlertTriangle size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
                      <div className="dahri-cleanup-banner-body">
                        <strong>같은 개발사 앱이 남아 있어 공유 데이터를 지켜요</strong>
                        <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                          {uninstallPlan.sibling_apps && uninstallPlan.sibling_apps.length > 0
                            ? `남아 있는 관련 앱: ${uninstallPlan.sibling_apps.join(", ")}`
                            : "공유 설정과 그룹 컨테이너는 자동으로 제외했어요."}
                        </span>
                      </div>
                    </div>
                  )}

                  {/* Partial scan shared-data protection */}
                  {uninstallPlan.scan_status !== "complete" && (
                    <div
                      className="dahri-cleanup-banner"
                      data-tone="pending"
                      data-testid="uninstall-partial-guard-banner"
                    >
                      <AlertTriangle size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
                      <div className="dahri-cleanup-banner-body">
                        <strong>앱 목록을 끝까지 확인하지 못해 공유 데이터는 건드리지 않았어요</strong>
                        <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                          전체 목록을 확인하기 전에는 기본 유지 데이터를 함께 정리할 수 없어요.
                        </span>
                      </div>
                    </div>
                  )}

                  {/* 4 Explicit Buckets */}
                  {BUCKET_ORDER.map((bucketKey) => {
                    const bucket = uninstallPlan.buckets?.find(
                      (b) => b.bucket === bucketKey,
                    );
                    const bucketItems = bucket?.items ?? [];
                    const isReviewOnly = bucketKey === "review_only_system_files";
                    const isKeepData = bucketKey === "keep_data";
                    const disableKeepData =
                      isKeepData &&
                      (uninstallPlan.sibling_present ||
                        uninstallPlan.scan_status !== "complete");

                    return (
                      <section
                        key={bucketKey}
                        className="dahri-bucket-card"
                        data-testid={`uninstall-bucket-${bucketKey}`}
                      >
                        <div className="dahri-bucket-head">
                          <span>{BUCKET_LABELS[bucketKey]}</span>
                          <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
                            {`${bucketItems.length}개 · ${formatBytes(bucket?.total_bytes ?? 0)}`}
                          </span>
                        </div>

                        {bucketItems.length === 0 ? (
                          <div className="px-3 py-2.5 text-[12px]" style={{ color: "var(--ink-muted)" }}>
                            해당 항목이 없어요.
                          </div>
                        ) : (
                          <div>
                            {bucketItems.map((item) => {
                              const checked =
                                !isReviewOnly && selectedUninstallIds.has(item.item_id);
                              const selectable =
                                !isReviewOnly &&
                                (bucket?.selectable ?? true) &&
                                !disableKeepData;

                              return (
                                <div key={item.item_id} className="dahri-bucket-item">
                                  {isReviewOnly ? (
                                    <div className="min-w-0 flex-1">
                                      <div className="font-medium" style={{ color: "var(--ink-primary)" }}>
                                        {item.label}
                                      </div>
                                      <div
                                        className="font-mono-tabular text-[11.5px] break-all"
                                        style={{ color: "var(--ink-muted)" }}
                                      >
                                        {item.path}
                                      </div>
                                    </div>
                                  ) : (
                                    <label className="flex items-start gap-2 min-w-0 flex-1 cursor-pointer">
                                      <input
                                        type="checkbox"
                                        disabled={!selectable || executingUninstall}
                                        checked={checked}
                                        onChange={() => toggleUninstallItem(item.item_id)}
                                        className="mt-0.5 w-4 h-4 accent-[var(--accent)]"
                                      />
                                      <div className="min-w-0 flex-1">
                                        <div className="font-medium" style={{ color: "var(--ink-primary)" }}>
                                          {item.label}
                                        </div>
                                        <div
                                          className="font-mono-tabular text-[11.5px] break-all"
                                          style={{ color: "var(--ink-muted)" }}
                                        >
                                          {item.path}
                                        </div>
                                      </div>
                                    </label>
                                  )}
                                  <span
                                    className="font-mono-tabular text-[12px] shrink-0"
                                    style={{ color: "var(--ink-secondary)" }}
                                  >
                                    {formatBytes(item.size_bytes)}
                                  </span>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </section>
                    );
                  })}

                  {/* Homebrew nozap option */}
                  {uninstallPlan.brew_nozap_command && (
                    <div
                      className="rounded-[8px] border p-3 space-y-2"
                      style={{
                        background: "var(--bg-canvas)",
                        borderColor: "var(--border-hairline)",
                      }}
                    >
                      <label className="flex items-center gap-2 text-[13px] font-medium cursor-pointer">
                        <input
                          type="checkbox"
                          checked={useBrewNozap}
                          onChange={(e) => setUseBrewNozap(e.target.checked)}
                          className="w-4 h-4 accent-[var(--accent)]"
                          data-testid="uninstall-brew-nozap-toggle"
                        />
                        <span>Homebrew로 설치한 앱 기록도 함께 지우기</span>
                      </label>
                      <code
                        className="block font-mono-tabular text-[12px] px-2.5 py-1.5 rounded-[4px] border"
                        style={{
                          background: "var(--bg-subtle)",
                          borderColor: "var(--border-hairline)",
                          color: "var(--ink-secondary)",
                        }}
                      >
                        {uninstallPlan.brew_nozap_command}
                      </code>
                    </div>
                  )}
                </>
              )}
            </div>

            {uninstallPlan && (
              <div className="dahri-drawer-footer">
                <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                  선택한 항목은 Finder 휴지통으로 옮겨요. 검토 전용 시스템 파일은 건드리지 않아요.
                </p>
                <label className="flex items-center gap-2 text-[12.5px] cursor-pointer">
                  <input
                    type="checkbox"
                    checked={uninstallConfirmed}
                    disabled={executingUninstall}
                    onChange={(e) => setUninstallConfirmed(e.target.checked)}
                    className="w-4 h-4 accent-[var(--accent)]"
                    data-testid="uninstall-confirm-checkbox"
                  />
                  <span>선택한 항목을 Finder 휴지통으로 옮기는 내용을 확인했어요</span>
                </label>
                <div className="flex items-center justify-end gap-2">
                  <button
                    type="button"
                    disabled={executingUninstall}
                    onClick={() => setUninstallTarget(null)}
                    className="dahri-btn-secondary"
                  >
                    취소
                  </button>
                  <button
                    type="button"
                    disabled={
                      !uninstallConfirmed ||
                      executingUninstall ||
                      selectedUninstallIds.size === 0
                    }
                    onClick={() => void handleExecuteUninstall()}
                    className="dahri-btn-primary"
                    data-testid="uninstall-execute-button"
                  >
                    {executingUninstall ? "옮기는 중…" : "Finder 휴지통으로 옮겨요"}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Drawer 2: Universal App Slim Drawer */}
      {slimTarget && (
        <div
          className="dahri-drawer-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="앱 용량 줄이기 미리보기"
          onClick={() => {
            if (!executingSlim) setSlimTarget(null);
          }}
          data-testid="slim-drawer"
        >
          <div
            className="dahri-drawer-panel"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="dahri-drawer-header">
              <div>
                <div className="flex items-center gap-1.5">
                  <h2 className="text-[16px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                    {`${slimTarget.name} · 앱 용량 줄이기`}
                  </h2>
                  <InfoTooltip
                    label="앱 용량 줄이기 안내"
                    content="Apple Silicon에서 쓰지 않는 Intel용 실행 코드만 덜어내고, 원래 앱은 Finder 휴지통으로 옮겨요."
                    testId="slim-drawer-info-tooltip"
                  />
                </div>
                <p className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
                  {slimTarget.bundle_path}
                </p>
              </div>
              <button
                type="button"
                disabled={executingSlim}
                onClick={() => setSlimTarget(null)}
                aria-label="닫기"
                className="p-1.5 rounded-[6px] hover:bg-[var(--bg-hover)]"
              >
                <X size={16} />
              </button>
            </div>

            <div className="dahri-drawer-body">
              {planningSlim && (
                <p className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                  앱 서명 보호 상태와 줄일 수 있는 용량을 계산하고 있어요…
                </p>
              )}

              {slimError && (
                <div role="alert" className="dahri-cleanup-banner" data-tone="blocked">
                  <ShieldAlert size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
                  <div className="dahri-cleanup-banner-body">
                    <strong>{slimError.title}</strong>
                    <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                      {`${slimError.cause} ${slimError.actionHint}`}
                    </span>
                    <span className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                      {slimError.safetyNote}
                    </span>
                  </div>
                </div>
              )}

              {slimPlan && (
                <>
                  {/* Seal safety badge & signature summary */}
                  <div
                    className="rounded-[10px] border p-3.5 space-y-2"
                    style={{
                      background: "var(--bg-canvas)",
                      borderColor: "var(--border-hairline)",
                    }}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className="dahri-app-pill"
                        data-tone={slimPlan.baseline_codesign_valid ? "shield" : "pending"}
                        data-testid="slim-seal-badge"
                      >
                        <ShieldCheck size={12} aria-hidden="true" />
                        <span>
                          {slimPlan.baseline_codesign_valid
                            ? "앱 서명 보호 확인됨"
                            : "서명 상태를 다시 확인해 주세요"}
                        </span>
                      </span>
                      <span className="dahri-app-pill">
                        {getSpctlLabel(slimPlan.baseline_spctl_status)}
                      </span>
                    </div>

                    <div className="grid grid-cols-2 gap-3 pt-1">
                      <div>
                        <div className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                          예상 확보 용량
                        </div>
                        <div
                          className="font-mono-tabular text-[18px] font-semibold"
                          style={{ color: "var(--safe)" }}
                          data-testid="slim-savings-preview"
                        >
                          {formatBytes(slimPlan.estimated_savings_bytes)}
                        </div>
                      </div>
                      <div>
                        <div className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                          현재 앱 용량
                        </div>
                        <div
                          className="font-mono-tabular text-[18px] font-semibold"
                          style={{ color: "var(--ink-primary)" }}
                        >
                          {formatBytes(slimPlan.app.total_bytes)}
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Target binaries */}
                  <section className="dahri-bucket-card">
                    <div className="dahri-bucket-head">
                      <span>용량을 줄일 실행 파일</span>
                      <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
                        {`${slimPlan.slim_targets?.length ?? 0}개`}
                      </span>
                    </div>
                    {(slimPlan.slim_targets ?? []).length === 0 ? (
                      <div className="px-3 py-2.5 text-[12px]" style={{ color: "var(--ink-muted)" }}>
                        용량을 줄일 수 있는 실행 파일이 없어요.
                      </div>
                    ) : (
                      <div>
                        {(slimPlan.slim_targets ?? []).map((t) => (
                          <div key={t} className="dahri-bucket-item font-mono-tabular text-[12px] break-all">
                            {t}
                          </div>
                        ))}
                      </div>
                    )}
                  </section>

                  {/* Excluded sealed targets */}
                  {(slimPlan.excluded_sealed_targets?.length ?? 0) > 0 && (
                    <section className="dahri-bucket-card" data-testid="slim-excluded-sealed">
                      <div className="dahri-bucket-head">
                        <span>서명 보호로 제외한 항목</span>
                        <span className="font-mono-tabular text-[12px]" style={{ color: "var(--shield)" }}>
                          {`${slimPlan.excluded_sealed_targets!.length}개`}
                        </span>
                      </div>
                      <div>
                        {slimPlan.excluded_sealed_targets!.map((t) => (
                          <div key={t} className="dahri-bucket-item font-mono-tabular text-[12px] break-all">
                            {t}
                          </div>
                        ))}
                      </div>
                    </section>
                  )}
                </>
              )}
            </div>

            {slimPlan && (
              <div className="dahri-drawer-footer">
                <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                  Apple Silicon에서 쓰지 않는 실행 코드만 안전하게 덜어내고, 교체 전 원래 앱은 Finder 휴지통으로 옮겨요.
                </p>
                <DevDetails summary="아키텍처·서명 세부 정보">
                  <span className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                    제거 대상 아키텍처: x86_64 · CodeResources 서명 보호 파일은 제외해요.
                  </span>
                </DevDetails>
                <label className="flex items-center gap-2 text-[12.5px] cursor-pointer">
                  <input
                    type="checkbox"
                    checked={slimConfirmed}
                    disabled={executingSlim}
                    onChange={(e) => setSlimConfirmed(e.target.checked)}
                    className="w-4 h-4 accent-[var(--accent)]"
                    data-testid="slim-confirm-checkbox"
                  />
                  <span>예상 확보 용량과 서명 보호 대상을 확인했어요</span>
                </label>
                <div className="flex items-center justify-end gap-2">
                  <button
                    type="button"
                    disabled={executingSlim}
                    onClick={() => setSlimTarget(null)}
                    className="dahri-btn-secondary"
                  >
                    취소
                  </button>
                  <button
                    type="button"
                    disabled={!slimConfirmed || executingSlim}
                    onClick={() => void handleExecuteSlim()}
                    className="dahri-btn-primary"
                    data-testid="slim-execute-button"
                  >
                    <Package size={14} aria-hidden="true" />
                    <span>{executingSlim ? "용량 줄이는 중…" : "용량 줄이기 적용"}</span>
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
