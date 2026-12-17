import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  Activity,
  Bell,
  BookOpenCheck,
  Compass,
  FlaskConical,
  HardDrive,
  House,
  Inbox,
  Moon,
  PanelLeft,
  Search,
  Settings,
  Sun,
  Trash2,
} from "lucide-react";
import { CommandPalette } from "./components/CommandPalette";
import { DahriMascot } from "./components/DahriMascot";
import { DebugLogConsole } from "./components/DebugLogConsole";
import { FirstRunOnboardingCard } from "./components/FirstRunOnboardingCard";
import { SettingsDialog, type SettingsTab } from "./components/SettingsDialog";
import { RecipePreviewDialog } from "./components/steward/RecipePreviewDialog";
import { dahriApi, useCleanupActivity, useDahriEvents } from "./lib/apiClient";
import { DevModeProvider, useDevMode } from "./lib/devMode";
import { formatApiErrorKo } from "./lib/errorEmpathy";
import { indexedOnlyMessage } from "./lib/scanFeedback";
import {
  type AgUiEvent,
  type CleanupSubTab,
  type ControlCenterView,
  type DebugLogEntry,
  type GovernancePatchRequest,
  type GovernanceResponse,
  type HealthResponse,
  type InboxBatchSummary,
  type LedgerBatchSummary,
  type ModelPullState,
  type NotifyFn,
  type ProfileSelectPayload,
  type RecipePreviewTarget,
  type StewardStatusResponse,
  type StorageTab,
  type ToastAction,
  type TraceRunSummary,
} from "./lib/types";
import { ActionInboxView, isKeyboardShortcutBlocked } from "./views/ActionInboxView";
import { LedgerRulesView } from "./views/LedgerRulesView";
import { isScreenshots, useConversation } from "./lib/conversation";
import { PersonalHome, type HomeState } from "./views/PersonalHome";
import { InsightsView } from "./views/InsightsView";
import { StorageAuditView } from "./views/StorageAuditView";
import { TraceContextView } from "./views/TraceContextView";

const VIEW_PATHS: Record<ControlCenterView, string> = {
  home: "/",
  inbox: "/inbox",
  traces: "/traces",
  ledger: "/ledger",
  storage: "/storage",
  insights: "/insights",
};

type LedgerFocusTab = "all" | "history" | "rules" | "governance";

function pathToView(pathname: string, route: ReturnType<typeof parseRouteParams>): ControlCenterView {
  if (pathname === "/" && !route.planId && !route.setupModels && !route.devFlag && !route.logsFlag) return "home";
  if (pathname.startsWith("/traces")) return "traces";
  if (pathname.startsWith("/ledger")) return "ledger";
  if (pathname.startsWith("/storage")) return "storage";
  if (pathname.startsWith("/insights")) return "insights";
  return "inbox";
}

function parseLedgerTab(raw: string | null): LedgerFocusTab | undefined {
  if (raw === "all" || raw === "history" || raw === "rules" || raw === "governance") {
    return raw;
  }
  return undefined;
}

function parseStorageTab(raw: string | null): StorageTab | undefined {
  if (raw === "overview" || raw === "cleanup" || raw === "apps" || raw === "maintenance") {
    return raw;
  }
  return undefined;
}

function parseCleanupSubTab(raw: string | null): CleanupSubTab | undefined {
  if (raw === "clean" || raw === "purge" || raw === "installers" || raw === "ai_weights") {
    return raw;
  }
  return undefined;
}

function parseRouteParams(
  search: string,
  pathname: string = window.location.pathname,
): {
  planId: string | null;
  ledgerTab: LedgerFocusTab | undefined;
  storageTab: StorageTab | undefined;
  storageSubTab: CleanupSubTab | undefined;
  batchId: string | null;
  insightId: string | null;
  devFlag: boolean;
  logsFlag: boolean;
  setupModels: boolean;
} {
  try {
    const params = new URLSearchParams(search);
    const planId = params.get("plan_id") || params.get("plan");
    const rawTab = params.get("tab");
    const ledgerTab = pathname.startsWith("/ledger") ? parseLedgerTab(rawTab) : undefined;
    const storageTab = pathname.startsWith("/storage") ? parseStorageTab(rawTab) : undefined;
    const storageSubTab = pathname.startsWith("/storage")
      ? parseCleanupSubTab(params.get("subtab"))
      : undefined;
    const batchId = params.get("batch_id") || params.get("batch");
    const devFlag = params.get("dev") === "1";
    const logsFlag = params.get("logs") === "1";
    const setupModels = params.get("setup") === "models";
    return {
      planId: planId && planId.trim() ? planId.trim() : null,
      ledgerTab,
      storageTab,
      storageSubTab,
      batchId: batchId && batchId.trim() ? batchId.trim() : null,
      insightId: params.get("id")?.trim() || null,
      devFlag,
      logsFlag,
      setupModels,
    };
  } catch {
    return {
      planId: null,
      ledgerTab: undefined,
      storageTab: undefined,
      storageSubTab: undefined,
      batchId: null,
      insightId: null,
      devFlag: false,
      logsFlag: false,
      setupModels: false,
    };
  }
}

interface ToastMessage {
  id: number;
  text: string;
  tone: "safe" | "pending" | "blocked";
  action?: ToastAction;
}

export interface AppProps {
  initialView?: ControlCenterView;
  enableSse?: boolean;
  storageViewSlot?: ReactNode;
}

export function App(props: AppProps) {
  return (
    <DevModeProvider>
      <AppShell {...props} />
    </DevModeProvider>
  );
}

function AppShell({
  initialView,
  enableSse = true,
  storageViewSlot,
}: AppProps) {
  const { devMode, setDevMode } = useDevMode();
  const devModeRef = useRef(devMode);
  devModeRef.current = devMode;
  const activeViewRef = useRef<ControlCenterView>("home");
  const initialRoute = parseRouteParams(window.location.search, window.location.pathname);
  const organizing = useCleanupActivity();
  const conversation = useConversation(organizing);
  const [showPhotos, setShowPhotos] = useState(true);
  const [activeView, setActiveView] = useState<ControlCenterView>(
    () => initialView ?? pathToView(window.location.pathname, initialRoute),
  );
  activeViewRef.current = activeView;
  const [selectedInboxPlanId, setSelectedInboxPlanId] = useState<string | null>(
    () => initialRoute.planId,
  );
  const [ledgerTab, setLedgerTab] = useState<LedgerFocusTab>(
    () => initialRoute.ledgerTab ?? "all",
  );
  const [storageTab, setStorageTab] = useState<StorageTab>(
    () => initialRoute.storageTab ?? "overview",
  );
  const [storageSubTab, setStorageSubTab] = useState<CleanupSubTab>(
    () => initialRoute.storageSubTab ?? "clean",
  );
  const [focusLedgerBatchId, setFocusLedgerBatchId] = useState<string | null>(
    () => initialRoute.batchId,
  );
  const [onboardingOpen, setOnboardingOpen] = useState(
    () => initialRoute.setupModels,
  );
  const [setupModelsOpen, setSetupModelsOpen] = useState(
    () => initialRoute.setupModels,
  );
  const [onboardingDismissed, setOnboardingDismissed] = useState(false);
  const [debugConsoleOpen, setDebugConsoleOpen] = useState(
    () => initialRoute.logsFlag,
  );
  const [livePullState, setLivePullState] = useState<ModelPullState | null>(
    null,
  );
  const [liveDebugLogBatch, setLiveDebugLogBatch] = useState<DebugLogEntry[]>(
    [],
  );
  const [cleaningSamples, setCleaningSamples] = useState(false);
  const [focusInsightId, setFocusInsightId] = useState(initialRoute.insightId);
  const [stewardStatus, setStewardStatus] = useState<StewardStatusResponse | null>(null);
  const [stewardStatusError, setStewardStatusError] = useState("");
  const [stewardRefreshSeq, setStewardRefreshSeq] = useState(0);
  const [measuring, setMeasuring] = useState(false);
  const [recipeTarget, setRecipeTarget] = useState<RecipePreviewTarget | null>(null);
  const refreshSteward = useCallback(() => setStewardRefreshSeq((n) => n + 1), []);
  useEffect(() => {
    let current = true;
    void dahriApi.getStewardStatus().then((next) => {
      if (current) { setStewardStatus(next); setStewardStatusError(""); }
    }).catch((err: unknown) => {
      if (current) { setStewardStatus(null); setStewardStatusError(formatApiErrorKo(err).title); }
    });
    return () => { current = false; };
  }, [stewardRefreshSeq]);

  // Honor ?dev=1 and ?logs=1 on initial load
  useEffect(() => {
    if (initialRoute.devFlag || initialRoute.logsFlag) {
      setDevMode(true);
    }
    if (initialRoute.logsFlag) {
      setDebugConsoleOpen(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const [theme, setTheme] = useState<"light" | "dark">(() => {
    try {
      const saved = window.localStorage.getItem("dahri-theme");
      return saved === "dark" ? "dark" : "light";
    } catch {
      return "light";
    }
  });
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("dahri-sidebar-collapsed") === "true";
    } catch {
      return false;
    }
  });
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsTab, setSettingsTab] = useState<SettingsTab>("general");
  const [homeBusy, setHomeBusy] = useState(false);
  const homeBusyRef = useRef(false);
  homeBusyRef.current = homeBusy;
  const [careOpenSeq, setCareOpenSeq] = useState(0);

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthRead, setHealthRead] = useState<boolean | null>(null);
  const healthVersion = useRef(0);
  const refreshHealth = useCallback(async () => {
    const version = ++healthVersion.current;
    try {
      const latest = await dahriApi.getHealth();
      if (version !== healthVersion.current) return;
      setHealth(latest);
      setHealthRead(true);
    } catch {
      if (version === healthVersion.current) setHealthRead(false);
    }
  }, []);
  const isHomeBusy = useCallback(
    () => homeBusyRef.current || Boolean(document.querySelector(".personal-home[aria-busy=true]")),
    [],
  );
  const openSettings = useCallback(
    (tab: SettingsTab = "general") => {
      if (isHomeBusy()) return;
      setPaletteOpen(false);
      if (tab === "governance") {
        setLedgerTab((prev) => (prev === "governance" ? "all" : prev));
      }
      setSettingsTab(tab);
      setSettingsOpen(true);
      if (tab === "models") {
        setHealthRead(null);
        void refreshHealth();
      }
    },
    [isHomeBusy, refreshHealth],
  );
  const handleSelectSettingsTab = useCallback(
    (tab: SettingsTab) => {
      if (tab === "governance") {
        setLedgerTab((prev) => (prev === "governance" ? "all" : prev));
      }
      setSettingsTab(tab);
      if (tab === "models") {
        if (!health) setHealthRead(null);
        void refreshHealth();
      }
    },
    [health, refreshHealth],
  );
  const [governance, setGovernance] = useState<GovernanceResponse | null>(null);
  const [inboxItems, setInboxItems] = useState<InboxBatchSummary[]>([]);
  const [ledgerBatches, setLedgerBatches] = useState<LedgerBatchSummary[]>([]);
  const [traceRuns, setTraceRuns] = useState<TraceRunSummary[]>([]);
  const refreshVersion = useRef(0);
  // null while waiting for initial data or scan results, then true on success or false on failure.
  const [inboxRead, setInboxRead] = useState<boolean | null>(null);
  const [ledgerRead, setLedgerRead] = useState<boolean | null>(null);
  const [governanceRead, setGovernanceRead] = useState<boolean | null>(null);
  const [scanning, setScanning] = useState(false);
  const [headerScratch, setHeaderScratch] = useState(false);
  const headerScratchTimerRef = useRef<number | null>(null);
  const [lastScanAt, setLastScanAt] = useState<string | null>(null);
  const [toast, setToast] = useState<ToastMessage | null>(null);

  const notify: NotifyFn = useCallback(
    (
      text: string,
      tone: "safe" | "pending" | "blocked" = "safe",
      action?: ToastAction,
    ) => {
      setToast({ id: Date.now(), text, tone, action });
    },
    [],
  );

  useEffect(() => {
    if (!toast) return;
    const duration = toast.action ? 5500 : 4500;
    const timer = window.setTimeout(() => setToast(null), duration);
    return () => window.clearTimeout(timer);
  }, [toast]);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      window.localStorage.setItem("dahri-theme", theme);
    } catch {
      // ignore storage errors in restricted environments
    }
  }, [theme]);

  useEffect(() => {
    try {
      window.localStorage.setItem("dahri-sidebar-collapsed", String(sidebarCollapsed));
    } catch {
      // ignore storage errors in restricted environments
    }
  }, [sidebarCollapsed]);

  const navigateView = useCallback(
    (
      view: ControlCenterView,
      opts?: {
        planId?: string | null;
        ledgerTab?: LedgerFocusTab;
        storageTab?: StorageTab;
        storageSubTab?: CleanupSubTab;
        batchId?: string | null;
        insightId?: string | null;
      },
    ) => {
      if (isHomeBusy()) return;
      if (view !== "home") setCareOpenSeq(0);
      if (view === "ledger" && opts?.ledgerTab === "governance") {
        setSettingsOpen(false);
      }
      setActiveView(view);
      setRecipeTarget(null);
      // A caller entering the inbox can request the guide in the same event.
      if (view !== "inbox" || activeView === "inbox") setOnboardingOpen(false);
      setSetupModelsOpen(false);
      const params = new URLSearchParams();
      if (view === "inbox") {
        setSelectedInboxPlanId(opts?.planId ?? null);
        if (opts?.planId) {
          params.set("plan_id", opts.planId);
        }
      } else if (view === "ledger") {
        setLedgerTab(opts?.ledgerTab ?? "all");
        setFocusLedgerBatchId(opts?.batchId ?? null);
        if (opts?.ledgerTab && opts.ledgerTab !== "all") {
          params.set("tab", opts.ledgerTab);
        }
        if (opts?.batchId) {
          params.set("batch_id", opts.batchId);
        }
      } else if (view === "storage") {
        const nextStorageTab = opts?.storageTab ?? "overview";
        const nextSubTab = opts?.storageSubTab ?? "clean";
        setStorageTab(nextStorageTab);
        if (nextStorageTab === "cleanup") {
          setStorageSubTab(nextSubTab);
        }
        if (nextStorageTab !== "overview") {
          params.set("tab", nextStorageTab);
        }
        if (nextStorageTab === "cleanup" && nextSubTab !== "clean") {
          params.set("subtab", nextSubTab);
        }
      } else if (view === "insights") {
        setFocusInsightId(opts?.insightId ?? null);
        if (opts?.insightId) params.set("id", opts.insightId);
      }
      const query = params.toString();
      const nextUrl = `${VIEW_PATHS[view]}${query ? `?${query}` : ""}`;
      if (`${window.location.pathname}${window.location.search}` !== nextUrl) {
        window.history.pushState({ view }, "", nextUrl);
      }
    },
    [activeView, isHomeBusy],
  );

  useEffect(() => {
    const onPopState = () => {
      if (isHomeBusy()) {
        window.history.pushState({ view: "home" }, "", VIEW_PATHS.home);
        return;
      }
      setRecipeTarget(null);
      const parsed = parseRouteParams(window.location.search, window.location.pathname);
      const nextView = pathToView(window.location.pathname, parsed);
      if (nextView !== "home") setCareOpenSeq(0);
      if (nextView === "ledger" && parsed.ledgerTab === "governance") {
        setSettingsOpen(false);
      }
      setActiveView(nextView);
      if (nextView === "home") setPaletteOpen(false);
      setSelectedInboxPlanId(parsed.planId);
      setLedgerTab(parsed.ledgerTab ?? "all");
      setStorageTab(parsed.storageTab ?? "overview");
      setStorageSubTab(parsed.storageSubTab ?? "clean");
      setFocusLedgerBatchId(parsed.batchId);
      setFocusInsightId(parsed.insightId);
      if (parsed.devFlag || parsed.logsFlag) {
        setDevMode(true);
      }
      setDebugConsoleOpen(parsed.logsFlag);
      setSetupModelsOpen(parsed.setupModels);
      setOnboardingOpen(parsed.setupModels);
      if (parsed.setupModels) {
        setOnboardingDismissed(false);
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [isHomeBusy, setDevMode]);

  const prevDevModeRef = useRef(devMode);
  useEffect(() => {
    if (prevDevModeRef.current && !devMode && activeView === "traces") {
      navigateView("home");
    }
    prevDevModeRef.current = devMode;
  }, [devMode, activeView, navigateView]);

  const stepRefreshTimerRef = useRef<number | null>(null);
  const stepRefreshPendingRef = useRef(false);
  const refreshInFlightRef = useRef(false);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (stepRefreshTimerRef.current !== null) {
        window.clearTimeout(stepRefreshTimerRef.current);
        stepRefreshTimerRef.current = null;
      }
    };
  }, []);

  const refreshAll = useCallback(async () => {
    if (stepRefreshTimerRef.current !== null) {
      window.clearTimeout(stepRefreshTimerRef.current);
      stepRefreshTimerRef.current = null;
    }
    stepRefreshPendingRef.current = false;
    refreshInFlightRef.current = true;
    const version = ++refreshVersion.current;
    function receive<T>(
      request: Promise<T>, apply: (value: T) => void, setRead?: (ok: boolean) => void,
    ) {
      return request.then((value) => {
        if (version !== refreshVersion.current) return;
        apply(value);
        setRead?.(true);
      }, () => {
        if (version === refreshVersion.current) setRead?.(false);
      });
    }

    const tasks: Array<Promise<unknown>> = [
      receive(dahriApi.getInbox(), setInboxItems, setInboxRead),
      receive(dahriApi.getGovernance(), setGovernance, setGovernanceRead),
      receive(dahriApi.getLedger(), setLedgerBatches, setLedgerRead),
      refreshHealth(),
    ];
    if (devModeRef.current || activeViewRef.current === "traces") {
      tasks.push(receive(dahriApi.getTraces(24), setTraceRuns));
    }

    try {
      await Promise.all(tasks);
    } finally {
      refreshInFlightRef.current = false;
      if (mountedRef.current && stepRefreshPendingRef.current) {
        stepRefreshPendingRef.current = false;
        void refreshAll();
      }
    }
  }, [refreshHealth]);

  const scheduleStepRefresh = useCallback(() => {
    stepRefreshPendingRef.current = true;
    if (refreshInFlightRef.current || stepRefreshTimerRef.current !== null) {
      return;
    }
    stepRefreshTimerRef.current = window.setTimeout(() => {
      stepRefreshTimerRef.current = null;
      if (!mountedRef.current) return;
      if (!refreshInFlightRef.current && stepRefreshPendingRef.current) {
        void refreshAll();
      }
    }, 150);
  }, [refreshAll]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    if (!devMode && activeView !== "traces") return;
    let active = true;
    void dahriApi
      .getTraces(24)
      .then((runs) => {
        if (active) setTraceRuns(runs);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [devMode, activeView]);

  const handleSseEvent = useCallback(
    (ev: AgUiEvent) => {
      if (ev.event_type === "heartbeat") return;
      if (ev.event_type === "steward_insight_created" || ev.event_type === "steward_insight_updated" ||
          ev.event_type === "steward_sample_completed" || ev.event_type === "steward_cleanup_completed") {
        refreshSteward();
        if (ev.event_type === "steward_cleanup_completed" && ev.data?.batch_id) void refreshAll();
        return;
      }
      if (ev.event_type === "model_pull_progress") {
        const d = ev.data;
        if (d && typeof d.model === "string" && typeof d.phase === "string") {
          const nextPull = d as unknown as ModelPullState;
          setLivePullState(nextPull);
          if (nextPull.phase === "completed") {
            void refreshAll();
          }
        }
        return;
      }
      if (ev.event_type === "profile_changed") {
        if (!ev.data?.initial_setup) conversation.reset();
        refreshSteward();
      }
      if (ev.event_type === "debug_log") {
        const d = ev.data;
        if (d && typeof d.seq === "number" && typeof d.message === "string") {
          const entry = d as unknown as DebugLogEntry;
          setLiveDebugLogBatch((prev) => [...prev.slice(-199), entry]);
        }
        return;
      }
      if (ev.event_type === "step_completed") {
        scheduleStepRefresh();
        refreshSteward();
        return;
      }
      if (
        ev.event_type === "batch_committed" ||
        ev.event_type === "ledger_committed" ||
        ev.event_type === "undo_completed"
      ) {
        refreshSteward();
        void refreshAll();
        return;
      }
      if (
        ev.event_type === "batch_staged" ||
        ev.event_type === "approval_required" ||
        ev.event_type === "step_failed" ||
        ev.event_type === "profile_changed"
      ) {
        void refreshAll();
      }
    },
    [refreshAll, scheduleStepRefresh, refreshSteward, conversation.reset],
  );

  const sseState = useDahriEvents(handleSseEvent, enableSse);

  const handleSelectProfile = useCallback(
    async (preset: ProfileSelectPayload) => {
      const inModelsSettings = settingsOpen && settingsTab === "models";
      try {
        const res = await dahriApi.selectProfile(preset);
        if (inModelsSettings) {
          await refreshHealth();
          return;
        }
        const specId = res.active_spec.profile_id;
        notify(
          devMode
            ? `AI 설정을 바꿨어요 (${specId} · ${res.active_spec.chat_model}).`
            : `AI 설정을 저장했어요 (${res.active_spec.chat_model}).`,
          "safe",
        );
        await refreshAll();
      } catch (err) {
        if (inModelsSettings) throw err;
        const emp = formatApiErrorKo(err);
        notify(`${emp.title} — ${emp.actionHint}`, "blocked");
      }
    },
    [devMode, settingsOpen, settingsTab, notify, refreshAll, refreshHealth],
  );

  const handleTriggerScan = useCallback(async () => {
    if (scanning) return;
    setScanning(true);
    try {
      const res = await dahriApi.triggerScan();
      setLastScanAt(new Date().toISOString());
      const count = res.queued_count ?? res.staged_count ?? res.scanned_count ?? 0;
      const missingCount = res.missing_roots?.length ?? 0;
      if (res.status === "INDEXED_ONLY") {
        notify(indexedOnlyMessage(res), "pending",
          res.indexed_count ? { label: "파일 검색하기", onClick: () => setPaletteOpen(true) } : undefined);
      } else if (count > 0) {
        notify(`새 파일 ${count}개를 찾았어요. 정리할 파일에서 확인해 보세요.`, "safe");
      } else if (missingCount > 0) {
        notify(
          `정리할 폴더 ${missingCount}곳을 찾지 못했어요. 폴더 · 보호 설정에서 경로를 확인해 주세요.`,
          "pending",
          {
            label: "폴더 설정 보기",
            onClick: () => openSettings("governance"),
          },
        );
      } else if (res.pending_count) {
        notify(`파일 ${res.pending_count}개는 이미 검토를 기다리고 있어요.`, "safe", {
          label: "검토하기",
          onClick: () => navigateView("inbox", { planId: null }),
        });
      } else {
        notify("새로 정리할 파일이 없어요.", "safe");
      }
      // The pre-scan inbox no longer describes the result.
      setInboxRead(null);
      void refreshAll();
    } catch (err) {
      const emp = formatApiErrorKo(err);
      notify(`${emp.title} — ${emp.actionHint}`, "blocked");
    } finally {
      setScanning(false);
    }
  }, [scanning, notify, refreshAll, navigateView, openSettings]);

  const handleSeedSamples = useCallback(async () => {
    try {
      const res = await dahriApi.seedOnboardingSamples();
      setOnboardingOpen(false);
      setSetupModelsOpen(false);
      if (res.already_seeded) {
        notify("샘플 파일이 이미 준비돼 있어요.", "safe");
      } else if (res.mode === "offline_demo_fallback") {
        notify(
          `샘플 파일 ${res.staged_count}개를 만들었어요. 내 폴더는 건드리지 않아요.`,
          "pending",
        );
      } else {
        notify(
          `샘플 파일 ${res.staged_count}개를 준비했어요. 태그만 붙이고 바로 되돌릴 수 있어요.`,
          "safe",
        );
      }
      await refreshAll();
      if (res.plan_id) {
        navigateView("inbox", { planId: res.plan_id });
      }
    } catch (err) {
      const emp = formatApiErrorKo(err);
      notify(`${emp.title} — ${emp.actionHint}`, "blocked");
    }
  }, [notify, refreshAll, navigateView]);

  const handleCleanupSamples = useCallback(async () => {
    if (cleaningSamples) return;
    setCleaningSamples(true);
    try {
      const res = await dahriApi.cleanupOnboardingSamples();
      notify(
        `샘플 파일 ${res.removed_files}개와 기록 ${res.cleaned_batches}건을 모두 지웠어요.`,
        "safe",
      );
      await refreshAll();
    } catch (err) {
      const emp = formatApiErrorKo(err);
      notify(`${emp.title} — ${emp.actionHint}`, "blocked");
    } finally {
      setCleaningSamples(false);
    }
  }, [cleaningSamples, notify, refreshAll]);

  const handleUpdateGovernance = useCallback(
    async (patch: GovernancePatchRequest) => {
      try {
        const updated = await dahriApi.patchGovernance(patch);
        setGovernance(updated);
        await refreshAll();
      } catch (err) {
        const emp = formatApiErrorKo(err);
        notify(`${emp.title} — ${emp.actionHint}`, "blocked");
        throw err;
      }
    },
    [notify, refreshAll],
  );

  const handleDismissOnboarding = useCallback(() => {
    setOnboardingOpen(false);
    setSetupModelsOpen(false);
    setOnboardingDismissed(true);
    try {
      const params = new URLSearchParams(window.location.search);
      if (params.has("setup")) {
        params.delete("setup");
        const qs = params.toString();
        const nextUrl = `${VIEW_PATHS.inbox}${qs ? `?${qs}` : ""}${window.location.hash}`;
        window.history.replaceState(window.history.state, "", nextUrl);
      }
    } catch {
      // ignore history errors in restricted environments
    }
    void dahriApi
      .patchGovernance({ onboarding_completed: true })
      .then((updated) => setGovernance(updated))
      .catch(() => {
        // non-blocking dismiss even if governance endpoint is mocked
      });
  }, []);

  const measureSteward = async () => {
    if (measuring) return;
    setMeasuring(true);
    try {
      await dahriApi.triggerStewardSampleNow();
      refreshSteward();
      notify("저장 공간을 측정했어요.", "safe", {
        label: "추세 보기", onClick: () => navigateView("storage"),
      });
    } catch (err) { notify(formatApiErrorKo(err).title, "blocked"); }
    finally { setMeasuring(false); }
  };

  // Global keyboard shortcuts: Cmd/Ctrl+, for Settings, Cmd/Ctrl+K or / for palette, Cmd/Ctrl+Z for Ledger Undo, 0-5 for views
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (isHomeBusy() || e.isComposing || e.keyCode === 229) return;
      if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key === ",") {
        if (
          settingsOpen ||
          document.querySelector("[data-recipe-dialog]") ||
          (!paletteOpen && document.querySelector('[aria-modal="true"]'))
        ) {
          return;
        }
        e.preventDefault();
        setPaletteOpen(false);
        openSettings("general");
        return;
      }
      if (document.querySelector("[data-recipe-dialog]")) return;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        if (settingsOpen || (!paletteOpen && document.querySelector('[aria-modal="true"]'))) return;
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
        return;
      }
      if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "z") {
        if (paletteOpen || settingsOpen) return;
        const target = e.target as HTMLElement | null;
        const tag = target?.tagName;
        const inEditable =
          tag === "INPUT" ||
          tag === "TEXTAREA" ||
          tag === "SELECT" ||
          Boolean(target?.isContentEditable);
        if (!inEditable) {
          e.preventDefault();
          navigateView("ledger");
          return;
        }
      }
      if (e.key === "Escape" && paletteOpen) {
        e.preventDefault();
        setPaletteOpen(false);
        return;
      }
      if (paletteOpen || settingsOpen || document.querySelector('[aria-modal="true"]')) return;
      if (isKeyboardShortcutBlocked(e)) return;

      if (e.key === "/") {
        e.preventDefault();
        setPaletteOpen(true);
      } else if (e.key === "0") {
        e.preventDefault();
        navigateView("home");
      } else if (e.key === "1") {
        e.preventDefault();
        navigateView("inbox");
      } else if (e.key === "2" && devMode) {
        e.preventDefault();
        navigateView("traces");
      } else if (e.key === "3") {
        e.preventDefault();
        navigateView("ledger");
      } else if (e.key === "4") {
        e.preventDefault();
        navigateView("storage");
      } else if (e.key === "5") {
        e.preventDefault();
        navigateView("insights");
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [paletteOpen, settingsOpen, devMode, isHomeBusy, openSettings, navigateView]);

  const pendingCount = inboxItems.length;
  const verifiedUndoableCount = ledgerBatches.filter(
    (b) => b.status === "VERIFIED" && !b.purged_at && b.can_undo !== false,
  ).length;
  const hasVerifiedNonSandboxBatch = ledgerBatches.some(
    (b) => b.status === "VERIFIED" && !b.is_sandbox,
  );
  const showOnboarding =
    setupModelsOpen ||
    onboardingOpen ||
    (inboxItems.length === 0 &&
      !onboardingDismissed &&
      !governance?.onboarding_completed &&
      !hasVerifiedNonSandboxBatch);
  const sampleCount = inboxItems.filter((item) => item.is_sandbox).length;
  const localEngineDegraded =
    health !== null &&
    (typeof health.chat_model_ready === "boolean"
      ? !health.chat_model_ready
      : !health.omlx_ok && !health.ollama_ok);

  const clearHeaderScratchTimer = useCallback(() => {
    if (headerScratchTimerRef.current !== null) {
      window.clearTimeout(headerScratchTimerRef.current);
      headerScratchTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    if (scanning || localEngineDegraded) {
      clearHeaderScratchTimer();
      setHeaderScratch(false);
    }
  }, [scanning, localEngineDegraded, clearHeaderScratchTimer]);

  useEffect(() => {
    return () => {
      clearHeaderScratchTimer();
    };
  }, [clearHeaderScratchTimer]);

  const handleHeaderMascotClick = useCallback(() => {
    if (scanning || localEngineDegraded) return;
    clearHeaderScratchTimer();
    setHeaderScratch(true);
    headerScratchTimerRef.current = window.setTimeout(() => {
      headerScratchTimerRef.current = null;
      setHeaderScratch(false);
    }, 1400);
  }, [scanning, localEngineDegraded, clearHeaderScratchTimer]);

  const recentNews = stewardStatusError ? undefined : stewardStatus?.unread_insight_count;
  const guideCompleted = onboardingDismissed ||
    (governanceRead && governance?.onboarding_completed) ||
    (ledgerRead && hasVerifiedNonSandboxBatch);
  let homeState: HomeState;
  if (inboxRead === null) {
    homeState = "loading";
  } else if (inboxRead && pendingCount > 0) {
    homeState = "review";
  } else if (typeof recentNews === "number" && recentNews > 0) {
    homeState = "news";
  } else if (!stewardStatus && !stewardStatusError) {
    homeState = "loading";
  } else if (!inboxRead || (!stewardStatusError && typeof recentNews !== "number")) {
    homeState = "error";
  } else if (guideCompleted) {
    homeState = "quiet";
  } else if (governanceRead === null || ledgerRead === null) {
    homeState = "loading";
  } else {
    homeState = governanceRead && ledgerRead ? "welcome" : "error";
  }

  const openGuide = useCallback(() => {
    if (isHomeBusy()) return;
    setSettingsOpen(false);
    navigateView("inbox");
    setOnboardingOpen(true);
    setOnboardingDismissed(false);
  }, [isHomeBusy, navigateView]);

  const handleHomeAction = () => {
    switch (homeState) {
      case "review":
        navigateView("inbox", { planId: null });
        break;
      case "news":
        navigateView("insights");
        break;
      case "error":
        refreshSteward();
        void refreshAll();
        break;
      case "welcome":
        openGuide();
        break;
      case "quiet":
        void handleTriggerScan();
        break;
    }
  };

  const isHome = activeView === "home";
  const previousShellWasHome = useRef(isHome);
  useEffect(() => {
    if (previousShellWasHome.current !== isHome) {
      document.getElementById("dahri-main")?.focus({ preventScroll: true });
      previousShellWasHome.current = isHome;
    }
  }, [isHome]);
  const navItems: Array<{
    id: ControlCenterView;
    label: string;
    shortcut?: string;
    icon: typeof Inbox;
    count?: number;
  }> = [
    { id: "home", label: "홈", shortcut: "0", icon: House },
    {
      id: "inbox",
      label: "정리할 파일",
      shortcut: "1",
      icon: Inbox,
      count: pendingCount > 0 ? pendingCount : undefined,
    },
    {
      id: "ledger",
      label: "정리 내역",
      shortcut: "3",
      icon: BookOpenCheck,
      count: verifiedUndoableCount > 0 ? verifiedUndoableCount : undefined,
    },
    {
      id: "storage",
      label: "저장 공간",
      shortcut: "4",
      icon: HardDrive,
    },
    {
      id: "insights",
      label: "알림",
      shortcut: "5",
      icon: Bell,
      count: stewardStatus?.unread_insight_count || undefined,
    },
    ...(devMode
      ? [
          {
            id: "traces" as const,
            label: "작동 기록",
            shortcut: "2",
            icon: Activity,
          },
        ]
      : []),
  ];

  const showSidebarOnboardingPill =
    Boolean(governance?.sample_seeded) || (governanceRead === true && !guideCompleted);
  const connectionStatusLabel = localEngineDegraded
    ? "대기 중"
    : sseState.status === "connected"
      ? "실시간 연결됨"
      : sseState.status === "reconnecting"
        ? "다시 연결하는 중"
        : "대기 중";

  return (
    <div
      className="dahri-shell"
      data-logs={devMode ? (debugConsoleOpen ? "open" : "collapsed") : undefined}
      data-collapsed={sidebarCollapsed ? "true" : undefined}
    >
      {/* Persistent Left Sidebar (224px expanded / 64px collapsed or <=1024px) */}
      <aside
        aria-label="주요 메뉴"
        className="flex flex-col justify-between border-r p-2.5 overflow-y-auto min-h-0"
        style={{
          background: "var(--bg-shell)",
          borderColor: "var(--border-hairline)",
        }}
      >
        <div className="space-y-2.5">
          {/* Top Brand + Collapse Row */}
          <div className="sidebar-brand-row flex items-center justify-between gap-1">
            <button
              type="button"
              disabled={homeBusy}
              onClick={() => {
                handleHeaderMascotClick();
                navigateView("home");
              }}
              className="dahri-mascot-trigger sidebar-nav-item h-[32px] px-1.5 rounded-[6px] inline-flex items-center gap-2 font-semibold text-[14px] tracking-[-0.015em] transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer min-w-0"
              style={{ color: "var(--ink-primary)" }}
              aria-label="다리"
              title={
                organizing ? "다리가 정리하고 있어요" :
                scanning
                  ? "다리가 파일을 점검하고 있어요"
                  : localEngineDegraded
                    ? "파일 분석 모델의 상태를 확인해 주세요"
                    : "다리 홈으로 이동"
              }
              data-testid="brand-mascot-header"
            >
              <DahriMascot
                size={24}
                state={
                  organizing ? "munching" :
                  scanning
                    ? "thinking"
                    : localEngineDegraded
                      ? "question"
                      : headerScratch
                        ? "scratch"
                        : "idle"
                }
                interactive={false}
                enableIdleEasterEgg={!showOnboarding}
              />
              <span className="sidebar-label truncate">다리</span>
            </button>

            <button
              type="button"
              onClick={() => setSidebarCollapsed((prev) => !prev)}
              aria-label={sidebarCollapsed ? "사이드바 펼치기" : "사이드바 접기"}
              title={sidebarCollapsed ? "사이드바 펼치기" : "사이드바 접기"}
              aria-expanded={!sidebarCollapsed}
              className="sidebar-collapse-btn inline-flex items-center justify-center size-[30px] shrink-0 rounded-[6px] text-[var(--ink-secondary)] hover:bg-[var(--bg-hover)] transition-colors cursor-pointer"
              data-testid="sidebar-collapse-toggle"
            >
              <PanelLeft size={16} strokeWidth={1.7} aria-hidden="true" />
            </button>
          </div>

          {/* Global Search Trigger */}
          <button
            type="button"
            disabled={homeBusy}
            onClick={() => {
              if (!homeBusy) setPaletteOpen(true);
            }}
            className="sidebar-nav-item w-full flex items-center justify-between gap-2 h-[32px] px-2.5 rounded-[6px] border text-[12.5px] transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-hairline)",
              color: "var(--ink-muted)",
            }}
            aria-label="검색 열기"
            title="검색 열기 (⌘K)"
          >
            <span className="flex items-center gap-2 min-w-0">
              <Search size={14} strokeWidth={1.7} className="shrink-0" aria-hidden="true" />
              <span className="sidebar-label truncate">검색…</span>
            </span>
            <kbd className="kbd-cap sidebar-kbd">⌘K</kbd>
          </button>

          {/* Primary Navigation */}
          <nav className="flex flex-col gap-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = activeView === item.id;
              const showCompactDot =
                (item.id === "inbox" && pendingCount > 0) ||
                (item.id === "insights" && (stewardStatus?.unread_insight_count ?? 0) > 0);
              return (
                <button
                  key={item.id}
                  type="button"
                  disabled={homeBusy}
                  aria-current={active ? "page" : undefined}
                  aria-label={
                    item.id === "insights" && item.count
                      ? `${item.label} ${item.count}건`
                      : item.label
                  }
                  title={
                    item.shortcut
                      ? `${item.label}${item.id === "insights" && item.count ? ` · 미확인 ${item.count}건` : ""} (${item.shortcut})`
                      : item.label
                  }
                  onClick={() => navigateView(item.id)}
                  className="sidebar-nav-item relative w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-[6px] text-[13px] font-medium transition-colors disabled:opacity-50 cursor-pointer"
                  style={{
                    background: active ? "var(--accent-tint)" : "transparent",
                    color: active ? "var(--accent)" : "var(--ink-primary)",
                  }}
                  data-testid={`nav-${item.id}`}
                >
                  <span className="flex items-center gap-2.5 min-w-0">
                    <Icon size={16} strokeWidth={1.7} className="shrink-0" aria-hidden="true" />
                    <span className="sidebar-label truncate">{item.label}</span>
                    {showCompactDot && <span className="sidebar-unread-dot" aria-hidden="true" />}
                  </span>
                  {item.count !== undefined && (
                    <span
                      className="sidebar-count px-1.5 py-0.5 rounded-full text-[11px] font-mono-tabular font-semibold"
                      style={{
                        background: active ? "var(--accent)" : "var(--bg-subtle)",
                        color: active ? "var(--accent-ink)" : "var(--ink-secondary)",
                      }}
                    >
                      {item.count}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>
        </div>

        {/* Pinned Sidebar Footer */}
        <div
          className="space-y-2 pt-2.5 border-t"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          {showSidebarOnboardingPill && (
            <button
              type="button"
              disabled={homeBusy}
              onClick={openGuide}
              title={governance?.sample_seeded ? "샘플 체험 중" : "시작 가이드 열기"}
              aria-label="시작 가이드 열기"
              className="sidebar-nav-item w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-[6px] border text-[12px] font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-hairline)",
                color: "var(--ink-secondary)",
              }}
              data-testid="sidebar-onboarding-pill"
            >
              <span className="flex items-center gap-2 min-w-0">
                <Compass size={14} strokeWidth={1.7} className="shrink-0" aria-hidden="true" />
                <span className="sidebar-label truncate">
                  {governance?.sample_seeded ? "샘플 체험 중" : "시작 가이드"}
                </span>
              </span>
            </button>
          )}

          <div className="sidebar-footer-controls flex items-center gap-1.5">
            <button
              type="button"
              disabled={homeBusy}
              onClick={() => openSettings("general")}
              aria-label="설정 열기"
              title="설정 열기 (⌘,)"
              aria-haspopup="dialog"
              className="sidebar-nav-item flex-1 min-w-0 flex items-center justify-between gap-2 h-[32px] px-2.5 rounded-[6px] border text-[12.5px] font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-hairline)",
                color: "var(--ink-primary)",
              }}
              data-testid="sidebar-settings-button"
            >
              <span className="flex items-center gap-2 min-w-0">
                <Settings size={15} strokeWidth={1.7} className="shrink-0" aria-hidden="true" />
                <span className="sidebar-label truncate">설정</span>
              </span>
              {devMode && (
                <span
                  className="sidebar-dev-chip px-1 py-0.5 rounded-[4px] text-[10px] font-mono-tabular font-semibold shrink-0"
                  style={{
                    background: "var(--accent-tint)",
                    color: "var(--accent)",
                  }}
                  data-testid="sidebar-dev-badge"
                >
                  DEV
                </span>
              )}
            </button>

            <button
              type="button"
              onClick={() => setTheme((prev) => (prev === "light" ? "dark" : "light"))}
              className="inline-flex items-center justify-center size-[32px] shrink-0 rounded-[6px] border hover:bg-[var(--bg-hover)] transition-colors cursor-pointer"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-hairline)",
                color: "var(--ink-primary)",
              }}
              aria-label={theme === "light" ? "다크 모드로 바꾸기" : "라이트 모드로 바꾸기"}
              title={theme === "light" ? "다크 모드" : "라이트 모드"}
            >
              {theme === "light" ? <Moon size={14} /> : <Sun size={14} />}
            </button>
          </div>

          <div
            className="sidebar-status-row flex items-center gap-2 px-2 py-1 text-[11.5px]"
            title={connectionStatusLabel}
          >
            <span
              className="w-2 h-2 rounded-full shrink-0"
              style={{
                background: localEngineDegraded
                  ? "var(--pending)"
                  : sseState.status === "connected"
                    ? "var(--shield)"
                    : sseState.status === "reconnecting"
                      ? "var(--pending)"
                      : "var(--ink-muted)",
              }}
            />
            <span
              className="sidebar-footer-text font-medium truncate"
              style={{ color: "var(--ink-secondary)" }}
            >
              {connectionStatusLabel}
            </span>
          </div>
        </div>
      </aside>

      {/* Main Adaptive Workspace (Column 2 — Home renders its own <main id="dahri-main">) */}
      {isHome ? (
        <PersonalHome
          session={conversation}
          state={homeState}
          inbox={inboxRead ? inboxItems : []}
          roots={governanceRead ? governance?.w1_managed_roots ?? [] : []}
          destinations={governance?.canonical_destinations ?? {}}
          showPhotos={showPhotos}
          refreshSeq={stewardRefreshSeq}
          careOpenSeq={careOpenSeq}
          onBusyChange={setHomeBusy}
          onChanged={refreshSteward}
          onRefresh={() => { refreshSteward(); void refreshAll(); }}
          onNotify={notify}
          onSample={handleSeedSamples}
          onSkip={handleDismissOnboarding}
          onOpenSettings={openSettings}
          settingsOpen={settingsOpen}
          onInbox={planId => navigateView("inbox", { planId })}
          stewardStatus={stewardStatus}
          stewardStatusError={stewardStatusError}
          count={pendingCount}
          sampleCount={sampleCount}
          scanning={scanning}
          onPrimary={handleHomeAction}
          onNews={insightId => navigateView("insights", { insightId })}
          onSearch={() => { if (!homeBusy) setPaletteOpen(true); }}
          onHistory={batchId => navigateView("ledger", { ledgerTab: "history", batchId })}
          onOpenStorageTab={(tab, subtab) => navigateView("storage", { storageTab: tab, storageSubTab: subtab })}
        />
      ) : (
        <main id="dahri-main" tabIndex={-1} aria-label={navItems.find((item) => item.id === activeView)?.label ?? (activeView === "traces" ? "작동 기록" : undefined)}
          className="min-w-0 h-full overflow-hidden relative">
          {activeView === "inbox" && (
            <ActionInboxView
              items={inboxItems}
              destinations={governanceRead ? governance?.canonical_destinations : undefined}
              loading={inboxRead === null}
              scanning={scanning}
            lastScanAt={lastScanAt}
            onRefresh={refreshAll}
            onTriggerScan={handleTriggerScan}
            onNotify={notify}
            initialSelectedPlanId={selectedInboxPlanId}
            onOpenLedger={(batchId) =>
              navigateView("ledger", { ledgerTab: "history", batchId })
            }
            forceShowOnboardingSlot={setupModelsOpen || onboardingOpen}
            emptyInboxSlot={
              showOnboarding ? (
                <FirstRunOnboardingCard
                  health={health}
                  governance={governance}
                  onSeedSamples={handleSeedSamples}
                  onCleanupSamples={handleCleanupSamples}
                  onTriggerScan={handleTriggerScan}
                  onUpdateGovernance={handleUpdateGovernance}
                  onDismiss={handleDismissOnboarding}
                  onStartChat={!guideCompleted && !setupModelsOpen ? () => {
                    handleDismissOnboarding();
                    navigateView("home");
                  } : undefined}
                  onNotify={notify}
                  livePullState={livePullState}
                  onRefreshHealth={refreshAll}
                  onSelectProfile={handleSelectProfile}
                />
              ) : undefined
            }
            sampleBannerSlot={
              sampleCount > 0 || governance?.sample_seeded ? (
                <div
                  className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 border-b text-[12.5px]"
                  style={{
                    background: "var(--shield-tint)",
                    borderColor: "var(--shield-border)",
                    color: "var(--shield)",
                  }}
                  data-testid="sandbox-active-banner"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <FlaskConical size={14} strokeWidth={1.7} className="shrink-0" aria-hidden="true" />
                    <span className="font-medium">
                      샘플 파일로 체험 중이에요 · 내 폴더는 바뀌지 않아요
                    </span>
                  </div>
                  <button
                    type="button"
                    disabled={cleaningSamples}
                    onClick={() => void handleCleanupSamples()}
                    className="inline-flex items-center gap-1.5 h-[26px] px-2.5 rounded-[5px] border text-[12px] font-medium disabled:opacity-50"
                    style={{
                      background: "var(--bg-panel)",
                      borderColor: "var(--shield-border)",
                      color: "var(--shield)",
                    }}
                    data-testid="sandbox-banner-cleanup"
                  >
                    <Trash2 size={12} aria-hidden="true" />
                    <span>{cleaningSamples ? "지우는 중…" : "샘플 지우기"}</span>
                  </button>
                </div>
              ) : undefined
            }
          />
        )}

        {activeView === "traces" && (
          <TraceContextView
            runs={traceRuns}
            health={health}
            sseStatus={sseState.status}
            lastEventAt={sseState.lastEventAt}
            onNavigateToBatch={(target) => {
              if (target.view === "inbox") {
                navigateView("inbox", { planId: target.planId ?? null });
              } else {
                navigateView("ledger", {
                  ledgerTab: "history",
                  batchId: target.batchId ?? null,
                });
              }
            }}
          />
        )}

        {activeView === "ledger" && (
          <LedgerRulesView
            batches={ledgerBatches}
            loading={ledgerRead === null}
            onRefresh={refreshAll}
            onNotify={notify}
            initialTab={ledgerTab}
            focusBatchId={focusLedgerBatchId}
            governance={governance}
            onGovernanceChange={refreshAll}
            onJumpToStorageAudit={() => navigateView("storage")}
          />
        )}

        {activeView === "storage" &&
          (storageViewSlot ?? (
            <StorageAuditView
              health={health}
              onNotify={notify}
              onRefreshLedger={refreshAll}
              onRefreshSteward={refreshSteward}
              onOpenLedger={(batchId) => navigateView("ledger", { ledgerTab: "history", batchId })}
              stewardRefreshSeq={stewardRefreshSeq}
              governance={governance}
              onGovernanceUpdated={(updated) => setGovernance(updated)}
              onNavigateToInbox={() => navigateView("inbox")}
              activeTab={storageTab}
              onTabChange={(tab) => navigateView("storage", { storageTab: tab })}
              storageSubTab={storageSubTab}
              onStorageSubTabChange={(subtab) =>
                navigateView("storage", { storageTab: "cleanup", storageSubTab: subtab })
              }
            />
          ))}

        {activeView === "insights" && <InsightsView status={stewardStatus} statusError={stewardStatusError}
          focusId={focusInsightId} refreshSeq={stewardRefreshSeq} measuring={measuring} onMeasure={() => void measureSteward()}
          onChanged={refreshSteward} onOpenStorage={() => navigateView("storage")}
          onOpenStorageTab={(tab, subtab) => navigateView("storage", { storageTab: tab, storageSubTab: subtab })}
          onOpenNotificationSettings={() => openSettings("notifications")}
          hasFileFolders={governance ? governance.w1_managed_roots.some((root) => root.exists) : undefined}
          hasDiagnosticFolders={governance ? !!governance.w3_diagnostic_roots?.some((root) => root.exists) : undefined}
          onOpenSetup={() => { setOnboardingOpen(true); setOnboardingDismissed(false); navigateView("inbox", { planId: null }); }}
          findingFiles={scanning} onFindFiles={() => void handleTriggerScan()}
          onConversation={(item, deepLink) => {
            conversation.showInsight(item, isScreenshots(item));
            if (deepLink) {
              window.history.replaceState({}, "", "/");
              if (item.status !== "seen") {
                void dahriApi.applyStewardInsightAction(item.id, { action: "inspect" }).then(refreshSteward)
                  .catch(() => notify("읽음 상태를 저장하지 못했어요.", "pending"));
              }
            }
            navigateView("home");
          }}
          onOpenPlan={async (planId) => {
            const pending = await dahriApi.getInbox();
            setInboxItems(pending);
            if (!pending.some((item) => item.plan_id === planId)) return false;
            setOnboardingOpen(false); setSetupModelsOpen(false);
            navigateView("inbox", { planId });
            return true;
          }}
          onOpenRecipePreview={setRecipeTarget} onNotify={notify} />}
        {recipeTarget && <RecipePreviewDialog target={recipeTarget} onClose={() => setRecipeTarget(null)}
          onNotify={notify} onOpenLedger={(batchId) => navigateView("ledger", { ledgerTab: "history", batchId })}
          onComplete={() => { refreshSteward(); void refreshAll(); }} />}
      </main>
      )}

      {/* Toast Confirmation (centered bottom pill with optional quick action) */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="fixed left-1/2 -translate-x-1/2 z-40 max-w-xl px-4 py-2 rounded-[8px] border text-[13px] font-medium flex items-center gap-3"
          style={{
            bottom: "max(76px, calc(var(--log-height) + 16px))",
            transition: "bottom var(--dahri-motion)",
            background:
              toast.tone === "blocked"
                ? "var(--blocked-tint)"
                : toast.tone === "pending"
                  ? "var(--pending-tint)"
                  : "var(--safe-tint)",
            borderColor:
              toast.tone === "blocked"
                ? "var(--blocked-border)"
                : toast.tone === "pending"
                  ? "var(--pending-border)"
                  : "var(--safe-border)",
            color:
              toast.tone === "blocked"
                ? "var(--blocked)"
                : toast.tone === "pending"
                  ? "var(--pending)"
                  : "var(--safe)",
            boxShadow: "var(--shadow-popover)",
          }}
          data-testid="app-toast"
        >
          <span>{toast.text}</span>
          {toast.action && (
            <button
              type="button"
              disabled={homeBusy}
              onClick={() => {
                if (isHomeBusy()) return;
                const fn = toast.action?.onClick;
                setToast(null);
                fn?.();
              }}
              className="shrink-0 px-2 py-0.5 rounded-[5px] border text-[12px] font-semibold underline-offset-2 hover:underline disabled:opacity-45"
              style={{
                background: "var(--bg-panel)",
                borderColor: "currentColor",
                color: "inherit",
              }}
              data-testid="app-toast-action"
            >
              {toast.action.label}
            </button>
          )}
        </div>
      )}

      {/* Live Developer Debug Log Console (2nd grid row, strictly devMode only, across ALL views including Home) */}
      {devMode && (
        <DebugLogConsole
          open={debugConsoleOpen}
          onToggleOpen={setDebugConsoleOpen}
          incomingEvents={liveDebugLogBatch}
          onNotify={notify}
        />
      )}

      {/* Global ⌘K Hybrid Recall & Command Palette */}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        vectorEnabled={health?.vector_enabled ?? false}
        ledgerBatches={ledgerBatches}
        onNavigate={navigateView}
        onTriggerScan={handleTriggerScan}
        onNotify={notify}
        onOpenGovernance={() => openSettings("governance")}
        onOpenOnboarding={openGuide}
        onOpenSettings={openSettings}
      />

      {/* Unified In-Place 6-Tab Settings Dialog */}
      {settingsOpen && (
        <SettingsDialog
          notificationCountToday={stewardStatus?.notifications_sent_today}
          activeTab={settingsTab}
          onSelectTab={handleSelectSettingsTab}
          onClose={() => setSettingsOpen(false)}
          theme={theme}
          onThemeChange={setTheme}
          showPhotos={showPhotos}
          onTogglePhotos={() => setShowPhotos((value) => !value)}
          onOpenGuide={openGuide}
          health={healthRead ? health : null}
          healthChecking={healthRead === null}
          onRetryHealth={() => {
            setHealthRead(null);
            void refreshHealth();
          }}
          onSelectPreset={handleSelectProfile}
          governance={governance}
          onGovernanceChange={refreshAll}
          onJumpToStorageAudit={() => {
            setSettingsOpen(false);
            navigateView("storage");
          }}
          stewardRefreshSeq={stewardRefreshSeq}
          onChanged={refreshSteward}
          onRefresh={() => {
            refreshSteward();
            void refreshAll();
          }}
          onNotify={notify}
          onOpenCareOffer={() => {
            setSettingsOpen(false);
            navigateView("home");
            setCareOpenSeq((n) => n + 1);
          }}
          onOpenHistory={(batchId) => {
            setSettingsOpen(false);
            navigateView("ledger", { ledgerTab: "history", batchId });
          }}
          debugConsoleOpen={debugConsoleOpen}
          onToggleDebugConsole={setDebugConsoleOpen}
        />
      )}
    </div>
  );
}

export default App;
