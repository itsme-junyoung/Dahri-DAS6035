import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  ChevronRight,
  Copy,
  Download,
  Loader2,
  Play,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  Wifi,
  X,
} from "lucide-react";
import { DahriApiError, dahriApi } from "../lib/apiClient";
import { useDevMode } from "../lib/devMode";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import { formatBinaryProgressBytes as formatBinaryBytes } from "../lib/format";
import {
  MODEL_PROFILE_META,
  type ConnectionVerifyResult,
  type HealthResponse,
  type ModelOnboardingStatus,
  type ModelProfileId,
  type ModelPullPhase,
  type ModelPullState,
  type ProfileSelectPayload,
} from "../lib/types";
import { ModelSelectionSummary } from "./ModelProfileBadge";
import { OllamaConnection } from "./OllamaConnection";
import type { NotifyFn } from "./FirstRunOnboardingCard";

export interface LocalModelSetupPanelProps {
  health: HealthResponse | null;
  livePullState?: ModelPullState | null;
  onRefreshParent?: () => Promise<void>;
  onSelectProfile?: (preset: ProfileSelectPayload) => Promise<void>;
  onSkipWithoutAi?: () => void;
  onNotify: NotifyFn;
}

const PULL_PHASE_KO: Record<ModelPullPhase, string> = {
  starting: "목록 확인 중",
  manifest: "목록 확인 중",
  downloading: "모델 내려받는 중",
  verifying: "무결성 검증 중",
  finalizing: "마무리 중",
  completed: "내려받기 완료",
  cancelled: "내려받기 취소됨",
  error: "내려받지 못함",
};

const LOOPBACK_URL_ERROR_KO =
  "보안을 위해 이 Mac 내부 주소(http://127.0.0.1 또는 http://localhost, 포트 1024~65535)만 입력할 수 있어요.";

const PULL_FAILED_ERROR_KO =
  "모델을 내려받지 못했어요. 네트워크나 저장 공간을 확인한 뒤 다시 시도해 주세요.";

const RUNTIME_TIMEOUT_ERROR_KO =
  "로컬 AI 엔진을 켜는 데 시간이 초과됐어요. 터미널에서 ollama serve로 직접 확인해 주세요.";

export function isValidModelOnboardingStatus(
  raw: unknown,
): raw is ModelOnboardingStatus {
  if (!raw || typeof raw !== "object") return false;
  const rec = raw as Record<string, unknown>;
  return typeof rec.active_profile === "string" && Array.isArray(rec.profiles);
}

export function LocalModelSetupPanel({
  health,
  livePullState,
  onRefreshParent,
  onSelectProfile,
  onSkipWithoutAi,
  onNotify,
}: LocalModelSetupPanelProps) {
  const { devMode } = useDevMode();
  const [modelStatus, setModelStatus] = useState<ModelOnboardingStatus | null>(
    null,
  );
  const [pullState, setPullState] = useState<ModelPullState | null>(null);
  const [checking, setChecking] = useState(false);
  const [startingRuntime, setStartingRuntime] = useState(false);
  const [includeSearch, setIncludeSearch] = useState(false);
  const [pullActionBusy, setPullActionBusy] = useState(false);
  const [pendingProfile, setPendingProfile] = useState<ModelProfileId | "auto" | null>(null);
  const [switchingProfile, setSwitchingProfile] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [verifyResult, setVerifyResult] =
    useState<ConnectionVerifyResult | null>(null);
  const [statusFeedback, setStatusFeedback] = useState<{
    tone: "safe" | "pending" | "blocked";
    text: string;
  } | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [omlxUrlInput, setOmlxUrlInput] = useState("");
  const [searchUrl, setSearchUrl] = useState("");
  const [globalConfirmed, setGlobalConfirmed] = useState(false);
  const [savingEndpoint, setSavingEndpoint] = useState<"omlx" | "ollama" | null>(null);
  const savingEndpoints = savingEndpoint !== null;
  const [endpointsError, setEndpointsError] = useState<string | null>(null);
  const [endpointsSavedNote, setEndpointsSavedNote] = useState<string | null>(
    null,
  );

  const mountedRef = useRef(true);
  const copyTimerRef = useRef<number | null>(null);
  const latestPull = useRef<ModelPullState | null>(null);
  const acceptPull = useCallback((next: ModelPullState) => {
    const prev = latestPull.current;
    if (prev && (next.started_at < prev.started_at ||
        (prev.started_at === next.started_at &&
          (!prev.active || next.updated_at < prev.updated_at || (next.active && next.updated_at === prev.updated_at))))) return;
    latestPull.current = next;
    setPullState(next);
  }, []);
  const verifyEpoch = useRef(0);
  const statusEpoch = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const fetchModelStatus = useCallback(async (showSpinner = false) => {
    const epoch = ++statusEpoch.current;
    if (showSpinner) setChecking(true);
    try {
      const res = await dahriApi.getModelsStatus();
      if (!mountedRef.current || statusEpoch.current !== epoch) return;
      if (isValidModelOnboardingStatus(res)) {
        setModelStatus(res);
        if (res.active_pull) acceptPull(res.active_pull);
      } else {
        setModelStatus(null);
      }
    } catch {
      if (mountedRef.current && statusEpoch.current === epoch) setModelStatus(null);
    } finally {
      if (mountedRef.current && showSpinner) {
        setChecking(false);
      }
    }
  }, [acceptPull]);

  useEffect(() => {
    setOmlxUrlInput(modelStatus?.omlx_base_url ?? "");
  }, [modelStatus?.omlx_base_url]);

  useEffect(() => {
    setSearchUrl(modelStatus?.ollama_base_url ?? "");
    setGlobalConfirmed(false);
  }, [modelStatus?.ollama_base_url, modelStatus?.active_profile]);


  useEffect(() => {
    void fetchModelStatus(false);
  }, [
    fetchModelStatus,
    health?.active_profile,
    health?.status,
    health?.chat_model_ready,
  ]);

  useEffect(() => {
    if (livePullState) acceptPull(livePullState);
  }, [livePullState, acceptPull]);

  // Status recovers terminal events missed while the window or SSE stream was closed.
  useEffect(() => {
    if (!pullState?.active) return;
    const timer = window.setInterval(() => void fetchModelStatus(), 5000);
    return () => window.clearInterval(timer);
  }, [pullState?.active, fetchModelStatus]);

  const lastReceipt = useRef<string | null>(null);
  useEffect(() => {
    if (!pullState || pullState.active || lastReceipt.current === pullState.started_at) return;
    lastReceipt.current = pullState.started_at;
    if (pullState.phase === "completed") {
      setStatusFeedback({ tone: "safe", text: "내려받은 모델의 설치를 확인했어요." });
    } else if (pullState.phase === "cancelled") {
      setStatusFeedback({ tone: "pending", text: "모델 내려받기를 취소했어요." });
    } else {
      setStatusFeedback({ tone: "blocked", text: pullState.model + " · " + PULL_FAILED_ERROR_KO });
    }
    void fetchModelStatus();
    void onRefreshParent?.();
  }, [pullState, fetchModelStatus, onRefreshParent]);

  const copyCommand = useCallback(async (key: string, command: string) => {
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(command);
      }
    } catch {
      // Fallback gracefully in restricted clipboard contexts
    }
    setCopiedKey(key);
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
    copyTimerRef.current = window.setTimeout(() => {
      setCopiedKey(null);
    }, 2200);
  }, []);

  // Derive readiness with strict fallback compatibility for legacy /api/v1/health mocks
  const fallbackReady = useMemo(() => {
    if (!health) return false;
    if (typeof health.chat_model_ready === "boolean") {
      return health.chat_model_ready;
    }
    return false;
  }, [health]);

  const isReady = modelStatus ? modelStatus.active_overall_ready : fallbackReady;

  const activeProfileId: ModelProfileId =
    modelStatus?.active_profile ??
    health?.active_profile ??
    "workstation-qwen38-q4";
  const profileMeta = MODEL_PROFILE_META[activeProfileId] ?? null;

  const activeProfileItem = useMemo(() => {
    const profiles = modelStatus?.profiles ?? [];
    if (!modelStatus) return null;
    return (
      profiles.find(
        (p) => p.profile_id === modelStatus.active_profile,
      ) ??
      profiles.find((p) => p.is_active) ??
      null
    );
  }, [modelStatus]);

  const pinned = modelStatus?.selection_source === "environment";
  const profilesList = modelStatus?.profiles ?? [];
  const savedOllama = profilesList.find(p => p.profile_id === "ollama-custom");
  const [showDefaultSetup, setShowDefaultSetup] = useState(false);
  const fallbackProfile = profilesList.find(
    (p) => p.is_recommended && !p.is_active && p.backend === "ollama_local",
  );
  const pendingItem = profilesList.find((p) =>
    pendingProfile === "auto" ? p.is_recommended : p.profile_id === pendingProfile,
  );
  const pendingModel = pendingItem?.chat_model;

  const isOmlxProfile = activeProfileItem
    ? activeProfileItem.backend === "openai_compat_local"
    : activeProfileId === "workstation-qwen38-q4";

  const customOllama = Boolean(
    activeProfileId === "ollama-custom" || (!isOmlxProfile && activeProfileItem?.base_url &&
    activeProfileItem.base_url !== modelStatus?.ollama_base_url),
  );
  useEffect(() => {
    verifyEpoch.current++;
    setIncludeSearch(false);
    setGlobalConfirmed(false);
    setVerifyResult(null);
  }, [activeProfileId, activeProfileItem?.base_url, activeProfileItem?.chat_model,
    activeProfileItem?.embed_model, modelStatus?.ollama_base_url, isReady]);

  type SetupJourney =
    | "custom_ollama"
    | "ready"
    | "ollama_missing"
    | "ollama_stopped"
    | "ollama_missing_models"
    | "omlx_offline"
    | "fallback_offline";

  const journey: SetupJourney = useMemo(() => {
    if (!modelStatus) {
      return fallbackReady ? "ready" : "fallback_offline";
    }
    if (modelStatus.active_overall_ready) {
      return "ready";
    }
    if (isOmlxProfile) {
      return "omlx_offline";
    }
    if (customOllama) return "custom_ollama";
    if (!modelStatus.ollama_reachable) {
      return modelStatus.ollama_binary_path ? "ollama_stopped" : "ollama_missing";
    }
    return "ollama_missing_models";
  }, [modelStatus, fallbackReady, isOmlxProfile, customOllama]);

  const badgeLabel = useMemo(() => {
    switch (journey) {
      case "ready":
        return "대화 모델 설치 확인";
      case "custom_ollama":
      case "fallback_offline":
        return "모델 확인 필요";
      case "ollama_missing":
        return "로컬 엔진 미설치";
      case "ollama_stopped":
        return "로컬 엔진 꺼짐";
      case "ollama_missing_models":
        return "모델 내려받기 필요";
      case "omlx_offline":
        return devMode ? "oMLX 연결 필요" : "로컬 고속 AI 엔진 연결 필요";
    }
  }, [journey, devMode]);

  const activeRuntimeSummary = useMemo(() => {
    const portOf = (rawUrl: string | undefined, fallback: string): string => {
      if (!rawUrl) return fallback;
      try {
        const parsed = new URL(rawUrl);
        return parsed.port || fallback;
      } catch {
        return fallback;
      }
    };
    if (modelStatus) {
      return [
        modelStatus.active_model ?? profileMeta?.shortLabel ?? modelStatus.active_profile,
        modelStatus.omlx_reachable
          ? (devMode ? `oMLX :${portOf(modelStatus.omlx_base_url, "8000")}` : "로컬 고속 AI 엔진")
          : null,
        activeProfileItem?.profile_id === "ollama-custom"
          ? (activeProfileItem.reachable ? `Ollama :${portOf(activeProfileItem.base_url, "11434")}` : null)
          : modelStatus.ollama_reachable
          ? `Ollama :${portOf(modelStatus.ollama_base_url, "11434")}`
          : null,
      ]
        .filter(Boolean)
        .join(" · ");
    }
    if (!health) return null;
    return [
      profileMeta?.shortLabel ?? health.active_profile,
      health.omlx_ok ? (devMode ? "oMLX :8000" : "로컬 고속 AI 엔진") : null,
      health.ollama_ok ? (health.active_profile === "ollama-custom" ? "내 Ollama" : "Ollama :11434") : null,
    ]
      .filter(Boolean)
      .join(" · ");
  }, [modelStatus, health, profileMeta, activeProfileItem, devMode]);

  const isPullActive = Boolean(pullState?.active);
  const offerSaved = !pinned && !isPullActive && savedOllama?.reachable && savedOllama.chat_model_ready &&
    (journey === "ollama_missing" || journey === "ollama_stopped" || journey === "ollama_missing_models");
  const showSetup = !offerSaved || showDefaultSetup;

  const handleRecheck = useCallback(async () => {
    setVerifyResult(null);
    setStatusFeedback(null);
    await fetchModelStatus(true);
    await onRefreshParent?.();
  }, [fetchModelStatus, onRefreshParent]);

  const handleStartOllama = useCallback(async () => {
    if (startingRuntime) return;
    setStartingRuntime(true);
    setStatusFeedback(null);
    try {
      const res = await dahriApi.startLocalRuntime("ollama");
      if (res.reachable) {
        setStatusFeedback({
          tone: "safe",
          text: res.message_ko || "로컬 AI 엔진을 켰어요.",
        });
        onNotify(res.message_ko || "로컬 AI 엔진을 켰어요.", "safe");
        await fetchModelStatus(false);
        await onRefreshParent?.();
      } else {
        const msg = res.message_ko || RUNTIME_TIMEOUT_ERROR_KO;
        setStatusFeedback({ tone: "pending", text: msg });
        onNotify(msg, "pending");
        await fetchModelStatus(false);
      }
    } catch (err) {
      const emp = formatApiErrorKo(err);
      const msg = `${emp.title} — ${emp.actionHint}`;
      setStatusFeedback({ tone: "blocked", text: msg });
      onNotify(msg, "blocked");
    } finally {
      setStartingRuntime(false);
    }
  }, [startingRuntime, fetchModelStatus, onRefreshParent, onNotify]);

  const handlePullModels = useCallback(
    async (models: string[]) => {
      if (pullActionBusy || models.length === 0) return;
      setPullActionBusy(true);
      setStatusFeedback(null);
      try {
        const [primary, ...additional] = models;
        const started = await dahriApi.pullLocalModel({
          model: primary,
          additional_models: additional,
        });
        acceptPull(started);
      } catch (err) {
        const emp = formatApiErrorKo(err);
        const msg =
          emp.subcode === "E_MODEL_PULL_IN_PROGRESS"
            ? "이미 다른 모델을 내려받고 있어요. 완료되거나 취소된 뒤 다시 시도해 주세요."
            : `${emp.title} — ${emp.actionHint}`;
        setStatusFeedback({ tone: "blocked", text: msg });
        onNotify(msg, "blocked");
      } finally {
        setPullActionBusy(false);
      }
    },
    [pullActionBusy, onNotify, acceptPull],
  );

  const handleCancelPull = useCallback(async () => {
    if (pullActionBusy || !pullState?.active) return;
    setPullActionBusy(true);
    try {
      const res = await dahriApi.cancelModelPull(pullState.started_at);
      if (res.cancelled && latestPull.current?.started_at === pullState.started_at) {
        acceptPull({ ...latestPull.current, active: false, phase: "cancelled", status: "cancelled" });
      }
      await fetchModelStatus();
    } catch (err) {
      const emp = formatApiErrorKo(err);
      onNotify(`${emp.title} — ${emp.actionHint}`, "blocked");
    } finally {
      setPullActionBusy(false);
    }
  }, [pullActionBusy, pullState, acceptPull, fetchModelStatus, onNotify]);

  const handleSwitchProfile = useCallback(
    async (profileId: ModelProfileId | "auto") => {
      if (switchingProfile || pinned) return;
      verifyEpoch.current++;
      setSwitchingProfile(true);
      setVerifyResult(null);
      setStatusFeedback(null);
      try {
        const preset = { profile_id: profileId };
        if (onSelectProfile) {
          await onSelectProfile(preset);
        } else {
          await dahriApi.selectProfile(preset);
        }
        setPendingProfile(null);
        await fetchModelStatus(false);
        await onRefreshParent?.();
      } catch (err) {
        const emp = formatApiErrorKo(err);
        const msg = `${emp.title} — ${emp.actionHint}`;
        setStatusFeedback({ tone: "blocked", text: msg });
        onNotify(msg, "blocked");
      } finally {
        setSwitchingProfile(false);
      }
    },
    [switchingProfile, pinned, onSelectProfile, fetchModelStatus, onRefreshParent, onNotify],
  );

  const handleVerifyConnection = useCallback(async (
    profileId = activeProfileId, capability: "chat" | "embed" = "chat",
  ) => {
    if (verifying) return;
    const epoch = ++verifyEpoch.current;
    setVerifyResult(null);
    setVerifying(true);
    setStatusFeedback(null);
    try {
      const res = await dahriApi.verifyModelConnection(profileId, capability);
      if (epoch !== verifyEpoch.current || !mountedRef.current) return;
      setVerifyResult(res);
      onNotify(res.message_ko, res.verified ? "safe" : "pending");
      await fetchModelStatus(false);
    } catch (err) {
      const emp = formatApiErrorKo(err);
      const msg = `${emp.title} — ${emp.actionHint}`;
      setStatusFeedback({ tone: "blocked", text: msg });
      onNotify(msg, "blocked");
    } finally {
      setVerifying(false);
    }
  }, [verifying, activeProfileId, fetchModelStatus, onNotify]);

  const globalChat = !customOllama && activeProfileItem?.backend === "ollama_local"
    ? activeProfileItem.chat_model : null;
  const globalUrl = searchUrl.trim().replace(/\/+$/, "").toLowerCase();
  const canSaveGlobal = globalConfirmed && !!globalUrl && globalUrl !== modelStatus?.ollama_base_url;
  const handleSaveEndpoints = async (target: "omlx" | "ollama") => {
    const global = target === "ollama";
    if (savingEndpoints || pinned || switchingProfile || (global && !canSaveGlobal)) return;
    const epoch = ++verifyEpoch.current;
    setVerifyResult(null);
    setSavingEndpoint(target);
    setEndpointsError(null);
    setEndpointsSavedNote(null);
    try {
      if (global && globalChat) {
        const check = await dahriApi.checkOllama({
          base_url: globalUrl, chat_model: globalChat, apply: false,
        });
        if (epoch !== verifyEpoch.current || !mountedRef.current) return;
        if (!check.verified || check.base_url !== globalUrl || check.chat_model !== globalChat) {
          setEndpointsError("현재 대화 모델의 응답을 확인하지 못해 기본 주소를 저장하지 않았어요.");
          return;
        }
      }
      await dahriApi.updateModelEndpoints(global
        ? { ollama_base_url: globalUrl }
        : { omlx_base_url: omlxUrlInput.trim() || null });
      if (global) setGlobalConfirmed(false);
      const note = global ? "Ollama 기본 주소를 저장했어요." : "oMLX 주소를 저장했어요.";
      setEndpointsSavedNote(note);
      onNotify(note, "safe");
      await fetchModelStatus(false);
      await onRefreshParent?.();
    } catch (err) {
      if (err instanceof DahriApiError && err.status === 400) {
        setEndpointsError(LOOPBACK_URL_ERROR_KO);
      } else {
        const emp = formatApiErrorKo(err);
        setEndpointsError(
          emp.subcode === "E_MODEL_PULL_IN_PROGRESS"
            ? "이미 다른 모델을 내려받고 있어요. 완료되거나 취소된 뒤 다시 시도해 주세요."
            : `${emp.title} — ${emp.actionHint}`,
        );
      }
    } finally {
      setSavingEndpoint(null);
    }
  };

  const ramBadgeText = modelStatus
    ? modelStatus.host_ram_gib > 0
      ? `이 Mac (${Math.round(modelStatus.host_ram_gib)}GB) 기준`
      : "기기 기준 프로필"
    : null;

  const missingSearch = !modelStatus?.active_embed_model_ready && activeProfileItem?.embed_model;
  const missingModelsToPull = activeProfileItem
    ? [activeProfileItem.chat_model, ...(missingSearch && includeSearch ? [missingSearch] : [])]
    : [];

  const brewCommand =
    modelStatus?.install_commands?.brew_ollama || "brew install ollama";
  const omlxCommand =
    modelStatus?.install_commands?.omlx_serve || "omlx serve --port 8000";

  const renderPullProgressBlock = () => {
    if (!pullState || !pullState.active) return null;
    const measured = pullState.phase === "downloading" && pullState.total_bytes > 0;
    const clampedPct = Math.max(0, Math.min(100, Math.round(pullState.percent)));
    const phaseLabel = PULL_PHASE_KO[pullState.phase] ?? "모델 내려받는 중";
    const remainingCount = Math.max(0, (pullState.queue?.length ?? 0) - 1);

    return (
      <div
        className="rounded-[6px] border p-3 space-y-2.5"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--accent-border)",
        }}
        data-testid="model-pull-progress"
        aria-live="polite"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 text-[12.5px]">
          <div className="flex items-center gap-2 min-w-0">
            <Loader2
              size={14}
              strokeWidth={1.75}
              className="animate-spin shrink-0"
              style={{ color: "var(--accent)" }}
              aria-hidden="true"
            />
            <span className="font-medium" style={{ color: "var(--ink-primary)" }}>
              {phaseLabel}
            </span>
            <span
              className="font-mono-tabular text-[12px] truncate"
              style={{ color: "var(--ink-secondary)" }}
            >
              {pullState.model}
              {pullState.model_count && pullState.model_count > 1
                ? ` · ${pullState.model_count - remainingCount}/${pullState.model_count}`
                : remainingCount > 0 ? ` 외 ${remainingCount}개` : ""}
            </span>
          </div>

          {measured && <span
            className="font-mono-tabular text-[12px] font-medium shrink-0"
            style={{ color: "var(--accent)" }}
            data-testid="model-pull-percent"
          >
            현재 파일 {pullState.percent.toFixed(1)}%
          </span>}
        </div>

        {measured && <div
          role="progressbar"
          aria-label="모델 내려받기 진행률"
          aria-valuenow={clampedPct}
          aria-valuemin={0}
          aria-valuemax={100}
          className="w-full h-2 rounded-full overflow-hidden"
          style={{ background: "var(--bg-subtle)" }}
        >
          <div
            className="h-full rounded-full transition-all"
            style={{
              width: `${clampedPct}%`,
              background: "var(--accent)",
            }}
          />
        </div>}

        <div className="flex flex-wrap items-center justify-between gap-2">
          <span
            className="font-mono-tabular text-[12px]"
            style={{ color: "var(--ink-secondary)" }}
            data-testid="model-pull-bytes"
          >
            {measured
              ? `${formatBinaryBytes(pullState.completed_bytes)} / ${formatBinaryBytes(pullState.total_bytes)}`
              : null}
          </span>

          <button
            type="button"
            disabled={pullActionBusy}
            onClick={() => void handleCancelPull()}
            data-testid="model-pull-cancel-button"
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[5px] border text-[12px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
            style={{
              borderColor: "var(--border-strong)",
              color: "var(--ink-primary)",
            }}
          >
            <X size={12} strokeWidth={1.75} aria-hidden="true" />
            <span>내려받기 취소</span>
          </button>
        </div>
      </div>
    );
  };

  return (
    <div className="space-y-3" data-testid="local-model-setup-panel">
      {!isReady && onSkipWithoutAi && !isPullActive && (
        <p className="text-[14px] leading-relaxed">
          다리와 자유롭게 대화하려면 이 Mac에서 쓸 AI 모델이 필요해요.
          지금 연결하거나 나중에 AI 모델 설정에서 추가할 수 있어요.
        </p>
      )}
      {/* Readiness Summary Strip */}
      <div
        className="rounded-[6px] px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2"
        style={{ background: "var(--bg-subtle)" }}
      >
        <div className="flex items-center gap-2 min-w-0">
          {isReady ? (
            <CheckCircle2
              size={15}
              strokeWidth={1.5}
              className="shrink-0"
              style={{ color: "var(--safe)" }}
              aria-hidden="true"
            />
          ) : (
            <AlertCircle
              size={15}
              strokeWidth={1.5}
              className="shrink-0"
              style={{ color: "var(--pending)" }}
              aria-hidden="true"
            />
          )}
          <span
            className="text-[13px] font-medium"
            style={{ color: "var(--ink-primary)" }}
            data-testid="model-readiness-badge"
          >
            {offerSaved ? "선택한 모델을 사용할 수 없음" : badgeLabel}
          </span>
          {modelStatus && activeProfileItem?.is_recommended && ramBadgeText && (
            <span
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-[4px] border text-[11.5px] font-medium"
              style={{
                background: "var(--accent-tint)",
                borderColor: "var(--accent-border)",
                color: "var(--accent)",
              }}
              data-testid="model-ram-recommendation-badge"
            >
              <Sparkles size={11} strokeWidth={1.7} aria-hidden="true" />
              {ramBadgeText}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 min-w-0">
          {devMode
            ? activeRuntimeSummary && (
                <span
                  className="font-mono-tabular text-[12px] truncate"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  {activeRuntimeSummary}
                </span>
              )
            : profileMeta && (
                <span
                  className="text-[12px] truncate"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  {modelStatus?.active_model ?? activeProfileItem?.chat_model ?? health?.active_model ?? profileMeta.consumerLabelKo}
                </span>
              )}

          {isReady && modelStatus && (
            <button
              type="button"
              disabled={verifying || switchingProfile}
              onClick={() => void handleVerifyConnection()}
              data-testid="model-verify-button"
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[5px] border text-[12px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
              style={{
                borderColor: "var(--border-strong)",
                color: "var(--ink-primary)",
              }}
            >
              {verifying ? (
                <Loader2
                  size={12}
                  strokeWidth={1.75}
                  className="animate-spin"
                  aria-hidden="true"
                />
              ) : (
                <Wifi size={12} strokeWidth={1.75} aria-hidden="true" />
              )}
              <span>{verifying ? "확인 중…" : "대화 응답 확인"}</span>
            </button>
          )}
        </div>
      </div>

      {modelStatus && <ModelSelectionSummary status={modelStatus} installed={modelStatus.active_chat_model_ready} deferred={health?.inference_deferred} />}

      {/* Live verification result (polite aria-live) */}
      {verifyResult && (
        <div
          role="status"
          aria-live="polite"
          data-testid="model-verify-result"
          className="rounded-[6px] border px-3 py-2 flex items-center gap-2 text-[12.5px] font-medium"
          style={
            verifyResult.verified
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
          {verifyResult.verified ? (
            <CheckCircle2 size={14} strokeWidth={1.7} aria-hidden="true" />
          ) : (
            <AlertCircle size={14} strokeWidth={1.7} aria-hidden="true" />
          )}
          <span className="font-mono-tabular">
            {verifyResult.capability === "embed" ? verifyResult.embed_model : verifyResult.chat_model}
            {" · "}{verifyResult.message_ko}
          </span>
        </div>
      )}

      {/* Optional Embedding Model Notice when Chat Model is Ready */}
      {journey === "ready" &&
        modelStatus &&
        !modelStatus.active_embed_model_ready &&
        activeProfileItem?.embed_model && (
          <div
            className="rounded-[6px] border px-3.5 py-2.5 space-y-2.5"
            style={{
              background: "var(--bg-canvas)",
              borderColor: "var(--border-hairline)",
            }}
            data-testid="model-optional-embed-notice"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p
                className="text-[12.5px] leading-[1.45]"
                style={{ color: "var(--ink-secondary)" }}
              >
                내용으로 파일을 찾으려면{" "}
                <span
                  className="font-mono-tabular font-medium"
                  style={{ color: "var(--ink-primary)" }}
                >
                  {activeProfileItem.embed_model}
                </span>
                을 추가로 내려받으세요.
              </p>
              {modelStatus.ollama_reachable && !isPullActive && (
                <button
                  type="button"
                  disabled={pullActionBusy}
                  onClick={() =>
                    void handlePullModels([activeProfileItem.embed_model!])
                  }
                  data-testid="model-pull-embed-button"
                  className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[5px] border text-[12px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)] disabled:opacity-50 shrink-0"
                  style={{
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-primary)",
                  }}
                >
                  <Download size={12} strokeWidth={1.7} aria-hidden="true" />
                  <span>검색 모델 내려받기</span>
                </button>
              )}
            </div>

          </div>
        )}

      {offerSaved && !pendingProfile && (
        <div className="space-y-2 text-[13px]">
          <p>저장한 Ollama 서버에 {savedOllama.chat_model} 모델이 있어요. 새로 받지 않고 연결할까요?</p>
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className="steward-button steward-primary" disabled={switchingProfile}
              onClick={() => setPendingProfile("ollama-custom")}>기존 모델 선택</button>
            <button type="button" className="steward-link" aria-expanded={showDefaultSetup}
              onClick={() => setShowDefaultSetup(!showDefaultSetup)}>
              {showDefaultSetup ? "기본 서버 설정 접기" : "기본 서버 설정 보기"}
            </button>
          </div>
        </div>
      )}
      {modelStatus && !pinned && !isPullActive && !pendingProfile && (
        <OllamaConnection
          initialUrl={savedOllama?.base_url ??
            (customOllama ? activeProfileItem?.base_url : modelStatus.ollama_base_url)}
          busy={switchingProfile || verifying || savingEndpoints || pullActionBusy}
          setBusy={setSwitchingProfile}
          onConnected={() => { void fetchModelStatus(false); void onRefreshParent?.(); }}
        />
      )}
      {renderPullProgressBlock()}
      {journey === "custom_ollama" && (
        <div role="status" className="text-[13px] space-y-2">
          <p>직접 설정한 Ollama 서버에서 {activeProfileItem?.chat_model} 설치를 확인해 주세요.</p>
          <button type="button" onClick={() => void handleRecheck()}>다시 확인</button>
        </div>
      )}
      {/* Non-Ready Journey Callouts */}
      {journey === "fallback_offline" && (
        <div
          role="status"
          className="rounded-[6px] border px-3.5 py-2.5 flex items-start gap-2.5 text-[13px] leading-[1.5]"
          style={{
            background: "var(--pending-tint)",
            borderColor: "var(--pending-border)",
            color: "var(--pending)",
          }}
          data-testid="onboarding-offline-notice"
        >
          <AlertCircle
            size={15}
            strokeWidth={1.5}
            className="shrink-0 mt-0.5"
            aria-hidden="true"
          />
          <div className="space-y-0.5">
            <p className="font-medium">
              AI가 꺼져 있어도 샘플로 먼저 써볼 수 있어요.
            </p>
            <p style={{ color: "var(--ink-primary)" }}>
              내 폴더를 정리할 때만 이 Mac의 AI를 켜 주세요.
              {devMode ? " (oMLX :8000 · Ollama :11434)" : ""}
            </p>
          </div>
        </div>
      )}

      {/* Journey 1: Ollama Not Installed */}
      {showSetup && journey === "ollama_missing" && (
        <div
          role="status"
          className="rounded-[6px] border px-3.5 py-3 space-y-3 text-[13px] leading-[1.5]"
          style={{
            background: "var(--pending-tint)",
            borderColor: "var(--pending-border)",
          }}
          data-testid="onboarding-offline-notice"
        >
          <p style={{ color: "var(--ink-primary)" }}>
            기본 주소에서 Ollama를 찾지 못했어요. 새로 설치하려면 터미널에서 아래 한 줄을
            실행하거나 Ollama 앱을 설치해 주세요. 먼저 AI 없이 규칙 기반 문서
            정리로 시작할 수도 있어요.
          </p>

          <div
            className="rounded-[6px] border px-3 py-2 flex items-center justify-between gap-2"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-hairline)",
            }}
          >
            <code
              className="font-mono-tabular text-[12.5px] truncate"
              style={{ color: "var(--ink-primary)" }}
              data-testid="brew-ollama-command"
            >
              {brewCommand}
            </code>
            <button
              type="button"
              onClick={() => void copyCommand("brew", brewCommand)}
              data-testid="copy-brew-ollama-button"
              className="inline-flex items-center gap-1 px-2 py-1 rounded-[4px] border text-[12px] font-medium shrink-0 transition-colors bg-[var(--bg-subtle)] hover:bg-[var(--bg-hover)]"
              style={{
                borderColor: "var(--border-hairline)",
                color: "var(--ink-primary)",
              }}
            >
              {copiedKey === "brew" ? (
                <>
                  <Check size={12} style={{ color: "var(--safe)" }} aria-hidden="true" />
                  <span>복사했어요</span>
                </>
              ) : (
                <>
                  <Copy size={12} aria-hidden="true" />
                  <span>복사</span>
                </>
              )}
            </button>
          </div>

          <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
            터미널 대신{" "}
            <strong style={{ color: "var(--ink-primary)" }}>Ollama.app</strong>
            을 설치해 실행한 뒤 아래 버튼을 눌러 확인해도 돼요.
          </p>

          <div className="flex flex-wrap items-center gap-2 pt-0.5">
            <button
              type="button"
              disabled={checking}
              onClick={() => void handleRecheck()}
              data-testid="model-recheck-button"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] text-[13px] font-medium transition-colors bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-ink)] disabled:opacity-50"
            >
              <RefreshCw
                size={13}
                className={checking ? "animate-spin" : ""}
                aria-hidden="true"
              />
              <span>{checking ? "확인 중…" : "다시 확인"}</span>
            </button>
          </div>
        </div>
      )}

      {/* Journey 2: Ollama Installed but Stopped */}
      {showSetup && journey === "ollama_stopped" && (
        <div
          role="status"
          className="rounded-[6px] border px-3.5 py-3 space-y-3 text-[13px] leading-[1.5]"
          style={{
            background: "var(--pending-tint)",
            borderColor: "var(--pending-border)",
          }}
          data-testid="onboarding-offline-notice"
        >
          <p style={{ color: "var(--ink-primary)" }}>
            이 Mac에 Ollama가 설치되어 있지만 지금은 꺼져 있어요. 아래 버튼을
            누르면 바로 켤 수 있어요.
          </p>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={startingRuntime}
              onClick={() => void handleStartOllama()}
              data-testid="model-start-runtime-button"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] text-[13px] font-medium transition-colors bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-ink)] disabled:opacity-50"
            >
              {startingRuntime ? (
                <Loader2 size={13} className="animate-spin" aria-hidden="true" />
              ) : (
                <Play size={13} aria-hidden="true" />
              )}
              <span>{startingRuntime ? "엔진 켜는 중…" : "로컬 AI 엔진 켜기"}</span>
            </button>

            <button
              type="button"
              disabled={checking || startingRuntime}
              onClick={() => void handleRecheck()}
              data-testid="model-recheck-button"
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] border text-[12.5px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
              style={{
                borderColor: "var(--border-strong)",
                color: "var(--ink-primary)",
              }}
            >
              <RefreshCw
                size={12}
                className={checking ? "animate-spin" : ""}
                aria-hidden="true"
              />
              <span>다시 확인</span>
            </button>
          </div>
        </div>
      )}

      {/* Journey 3: Ollama Running, Models Missing */}
      {showSetup && journey === "ollama_missing_models" && (
        <div
          role="status"
          className="rounded-[6px] border px-3.5 py-3 space-y-3 text-[13px] leading-[1.5]"
          style={{
            background: "var(--pending-tint)",
            borderColor: "var(--pending-border)",
          }}
          data-testid="onboarding-offline-notice"
        >
          <div className="space-y-1">
            <p className="font-medium" style={{ color: "var(--ink-primary)" }}>
              {isPullActive ? "대화 모델을 준비하고 있어요." :
                "대화에 쓸 모델을 이 Mac에 내려받을까요? 모델에 따라 수 GB의 공간이 필요해요."}
            </p>
            {missingModelsToPull.length > 0 && (
              <p
                className="text-[12.5px]"
                style={{ color: "var(--ink-secondary)" }}
              >
                내려받을 모델{" "}
                <span
                  className="font-mono-tabular font-medium"
                  style={{ color: "var(--ink-primary)" }}
                  data-testid="model-missing-list"
                >
                  {missingModelsToPull.join(", ")}
                </span>
              </p>
            )}
          </div>

          {!isPullActive && missingSearch && (
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={includeSearch}
                onChange={(event) => setIncludeSearch(event.target.checked)} />
              검색 모델도 함께 내려받기 ({missingSearch})
            </label>
          )}
          {!isPullActive && (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={pullActionBusy || switchingProfile || missingModelsToPull.length === 0}
                onClick={() => void handlePullModels(missingModelsToPull)}
                data-testid="model-pull-button"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] text-[13px] font-medium transition-colors bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-ink)] disabled:opacity-50"
              >
                {pullActionBusy ? (
                  <Loader2 size={13} className="animate-spin" aria-hidden="true" />
                ) : (
                  <Download size={13} aria-hidden="true" />
                )}
                <span>{pullActionBusy ? "준비 중…" : "모델 내려받기"}</span>
              </button>

              <button
                type="button"
                disabled={checking}
                onClick={() => void handleRecheck()}
                data-testid="model-recheck-button"
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] border text-[12.5px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
                style={{
                  borderColor: "var(--border-strong)",
                  color: "var(--ink-primary)",
                }}
              >
                <RefreshCw
                  size={12}
                  className={checking ? "animate-spin" : ""}
                  aria-hidden="true"
                />
                <span>다시 확인</span>
              </button>
            </div>
          )}
        </div>
      )}

      {/* Journey 4: oMLX Offline or Model Mismatch */}
      {journey === "omlx_offline" && (
        <div
          role="status"
          className="rounded-[6px] border px-3.5 py-3 space-y-3 text-[13px] leading-[1.5]"
          style={{
            background: "var(--pending-tint)",
            borderColor: "var(--pending-border)",
          }}
          data-testid="onboarding-offline-notice"
        >
          <p style={{ color: "var(--ink-primary)" }}>
            {(activeProfileItem?.reachable ?? modelStatus?.omlx_reachable)
              ? `${devMode ? "oMLX" : "로컬 고속 AI 엔진"}에서 ${activeProfileItem?.chat_model ?? "선택한 모델"}을 찾지 못했어요.`
              : `${devMode ? "oMLX" : "로컬 고속 AI 엔진"}에 연결할 수 없어요. 실행 상태와 로컬 주소를 확인해 주세요.`}
          </p>

          <div
            className="rounded-[6px] border px-3 py-2 flex items-center justify-between gap-2"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-hairline)",
            }}
          >
            <code
              className="font-mono-tabular text-[12.5px] truncate"
              style={{ color: "var(--ink-primary)" }}
              data-testid="omlx-serve-command"
            >
              {omlxCommand}
            </code>
            <button
              type="button"
              onClick={() => void copyCommand("omlx", omlxCommand)}
              data-testid="copy-omlx-command-button"
              className="inline-flex items-center gap-1 px-2 py-1 rounded-[4px] border text-[12px] font-medium shrink-0 transition-colors bg-[var(--bg-subtle)] hover:bg-[var(--bg-hover)]"
              style={{
                borderColor: "var(--border-hairline)",
                color: "var(--ink-primary)",
              }}
            >
              {copiedKey === "omlx" ? (
                <>
                  <Check size={12} style={{ color: "var(--safe)" }} aria-hidden="true" />
                  <span>복사했어요</span>
                </>
              ) : (
                <>
                  <Copy size={12} aria-hidden="true" />
                  <span>복사</span>
                </>
              )}
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {fallbackProfile && !pinned && <button
              type="button"
              disabled={switchingProfile}
              onClick={() => setPendingProfile(fallbackProfile.profile_id)}
              data-testid="model-switch-ollama-button"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] text-[13px] font-medium transition-colors bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-ink)] disabled:opacity-50"
            >
              {switchingProfile && (
                <Loader2 size={13} className="animate-spin" aria-hidden="true" />
              )}
              <span>모델 전환 검토 · {fallbackProfile.chat_model}</span>
            </button>}

            <button
              type="button"
              disabled={checking}
              onClick={() => void handleRecheck()}
              data-testid="model-recheck-button"
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] border text-[12.5px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
              style={{
                borderColor: "var(--border-strong)",
                color: "var(--ink-primary)",
              }}
            >
              <RefreshCw
                size={12}
                className={checking ? "animate-spin" : ""}
                aria-hidden="true"
              />
              <span>다시 확인</span>
            </button>
          </div>
        </div>
      )}

      {!isReady && onSkipWithoutAi && (
        <button
          type="button"
          onClick={onSkipWithoutAi}
          disabled={switchingProfile}
          data-testid="model-skip-without-ai-button"
          className="px-2.5 py-1.5 rounded-[6px] text-[12.5px] font-medium transition-colors hover:bg-[var(--bg-hover)]"
          style={{ color: "var(--ink-secondary)" }}
        >
          AI 없이 먼저 시작하기
        </button>
      )}

      {/* Inline Status Feedback (polite live region) */}
      {statusFeedback && (
        <div
          role="status"
          aria-live="polite"
          data-testid="model-setup-feedback"
          className="rounded-[6px] border px-3 py-2 text-[12.5px]"
          style={
            statusFeedback.tone === "blocked"
              ? {
                  background: "var(--blocked-tint)",
                  borderColor: "var(--blocked-border)",
                  color: "var(--blocked)",
                }
              : statusFeedback.tone === "pending"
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
        >
          <span>{statusFeedback.text}</span>
          {devMode && pullState?.phase === "error" && pullState.error && (
            <span className="block font-mono-tabular text-[11.5px] mt-0.5 opacity-85">
              {pullState.error}
            </span>
          )}
        </div>
      )}

      {/* Compact Profile Switcher Strip (only when modelStatus loaded) */}
      {modelStatus && profilesList.length > 0 && (
        <div
          className="flex flex-wrap items-center gap-1.5"
          role="group"
          aria-label="로컬 AI 프로필"
          data-testid="model-profile-pills"
        >
          {modelStatus.configured_profile !== "auto" && !pinned && (
            <button type="button" className="steward-link text-[12px]" disabled={switchingProfile}
              onClick={() => setPendingProfile("auto")}>자동 선택</button>
          )}
          {profilesList.map((prof) => {
            return (
              <button
                key={prof.profile_id}
                type="button"
                disabled={pinned || switchingProfile || prof.is_active}
                onClick={() => setPendingProfile(prof.profile_id)}
                data-testid={`profile-pill-${prof.profile_id}`}
                aria-pressed={prof.is_active}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[5px] border text-[12px] font-medium transition-colors disabled:cursor-default"
                style={
                  prof.is_active
                    ? {
                        background: "var(--accent-tint)",
                        borderColor: "var(--accent-border)",
                        color: "var(--accent)",
                      }
                    : {
                        background: "var(--bg-panel)",
                        borderColor: "var(--border-hairline)",
                        color: "var(--ink-secondary)",
                      }
                }
              >
                <span
                  className="w-1.5 h-1.5 rounded-full shrink-0"
                  style={{
                    background: prof.overall_ready
                      ? "var(--safe)"
                      : "var(--pending)",
                  }}
                  aria-hidden="true"
                />
                <span className="break-all">{prof.chat_model}{prof.profile_id === "ollama-custom" && " · 내 Ollama"}</span>
                {prof.is_recommended && ramBadgeText && !prof.is_active && (
                  <span
                    className="text-[11px]"
                    style={{ color: "var(--accent)" }}
                  >
                    기기 기준
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}

      {pendingProfile && !pinned && (
        <div className="space-y-2 text-[13px]" aria-live="polite">
          <p>{pendingModel ?? "자동 선택"} 적용 시 모델이 바뀌면 대화와 작성 중인 내용이 지워져요.</p>
          <div className="flex flex-wrap gap-2">
            {pendingItem?.chat_model_ready && pendingItem.profile_id !== "ollama-custom" ? (
              <button type="button" className="steward-link" disabled={verifying || switchingProfile}
                onClick={() => void handleVerifyConnection(pendingItem.profile_id)}>
                전환 전 응답 확인
              </button>
            ) : pendingItem?.backend === "ollama_local" && pendingItem.profile_id !== "ollama-custom" && modelStatus?.ollama_reachable &&
              pendingItem.base_url === modelStatus.ollama_base_url && !isPullActive && (
              <button type="button" className="steward-link" disabled={pullActionBusy}
                onClick={() => void handlePullModels([pendingItem.chat_model])}>
                전환 전 모델 내려받기
              </button>
            )}
            <button className="steward-button steward-primary" type="button" disabled={switchingProfile || verifying || isPullActive}
              onClick={() => void handleSwitchProfile(pendingProfile)}>
              {pendingProfile === "ollama-custom" ? (switchingProfile ? "응답 확인 중…" : "응답 확인 후 연결") : "변경 적용"}
            </button>
            <button type="button" className="steward-link" disabled={switchingProfile}
              onClick={() => setPendingProfile(null)}>취소</button>
          </div>
        </div>
      )}

      {/* Collapsible Advanced Loopback Endpoint Settings (hidden from DOM when closed) */}
      {modelStatus && (
        <details
          open={advancedOpen}
          className="rounded-[6px] border"
          style={{
            background: "var(--bg-canvas)",
            borderColor: "var(--border-hairline)",
          }}
          data-testid="advanced-endpoints-details"
        >
          <summary
            data-testid="advanced-endpoints-summary"
            onClick={(e) => {
              e.preventDefault();
              setAdvancedOpen((prev) => !prev);
            }}
            className="px-3 py-2 flex items-center gap-1.5 text-[12.5px] font-medium cursor-pointer select-none list-none"
            style={{ color: "var(--ink-secondary)" }}
          >
            <ChevronRight
              size={13}
              strokeWidth={1.75}
              className={advancedOpen ? "rotate-90 transition-transform" : "transition-transform"}
              aria-hidden="true"
            />
            <SlidersHorizontal size={13} strokeWidth={1.6} aria-hidden="true" />
            <span>고급 연결 설정</span>
          </summary>

          {advancedOpen && (
            <div
              className="px-3 pb-3 pt-2 border-t space-y-2.5"
              style={{ borderColor: "var(--border-hairline)" }}
            >
              <div className="flex flex-wrap gap-3 text-[12.5px]">
                {activeProfileItem?.embed_model && modelStatus.active_embed_model_ready && (
                  <button type="button" disabled={verifying} className="underline"
                    onClick={() => void handleVerifyConnection(activeProfileId, "embed")}>
                    검색 응답 확인
                  </button>
                )}
              </div>
              <fieldset className="border-t border-[var(--border-hairline)] pt-2.5 space-y-2 text-[12.5px]"
                disabled={pinned || savingEndpoints || switchingProfile || verifying || isPullActive}>
                <label className="block space-y-1">
                  <span>검색용 Ollama 기본 주소</span>
                  <input className="steward-input w-full" value={searchUrl} spellCheck={false}
                    onChange={e => {
                      setSearchUrl(e.target.value);
                      setGlobalConfirmed(false);
                      setEndpointsError(null);
                      setEndpointsSavedNote(null);
                    }} />
                </label>
                <p>검색과 별도 주소를 지정하지 않은 Ollama 프로필에 적용돼요. 대화와 작성 중인 내용이 지워질 수 있어요.
                  {globalChat && ` 저장 전에 현재 대화 모델(${globalChat})의 응답을 확인해요.`}
                </p>
                <label className="flex items-center gap-1.5">
                  <input type="checkbox" checked={globalConfirmed} onChange={e => setGlobalConfirmed(e.target.checked)} />
                  기본 주소 변경에 동의해요
                </label>
                <button type="button" className="steward-button" disabled={!canSaveGlobal}
                  onClick={() => void handleSaveEndpoints("ollama")}>
                  {savingEndpoint === "ollama" ? "기본 주소 확인 중…" : "Ollama 기본 주소 저장"}
                </button>
              </fieldset>
              <div className="border-t border-[var(--border-hairline)] pt-2.5">
                <label className="block space-y-1">
                  <span
                    className="text-[12px] font-medium"
                    style={{ color: "var(--ink-secondary)" }}
                  >
                    oMLX 로컬 주소
                  </span>
                  <input
                    type="text"
                    value={omlxUrlInput}
                    onChange={(e) => {
                      setOmlxUrlInput(e.target.value);
                      setEndpointsError(null);
                      setEndpointsSavedNote(null);
                    }}
                    placeholder="http://127.0.0.1:8000/v1"
                    data-testid="input-omlx-url"
                    className="w-full px-2.5 py-1.5 rounded-[5px] border font-mono-tabular text-[12px]"
                    style={{
                      background: "var(--bg-panel)",
                      borderColor: "var(--border-strong)",
                      color: "var(--ink-primary)",
                    }}
                  />
                </label>
              </div>

              {endpointsError && (
                <p
                  role="alert"
                  data-testid="endpoints-error"
                  className="rounded-[5px] border px-2.5 py-1.5 text-[12px]"
                  style={{
                    background: "var(--blocked-tint)",
                    borderColor: "var(--blocked-border)",
                    color: "var(--blocked)",
                  }}
                >
                  <AlertCircle size={14} className="inline mr-1" aria-hidden="true" />
                  {endpointsError}
                </p>
              )}

              {endpointsSavedNote && (
                <p
                  role="status"
                  aria-live="polite"
                  data-testid="endpoints-saved-note"
                  className="text-[12px] font-medium"
                  style={{ color: "var(--safe)" }}
                >
                  <CheckCircle2 size={14} className="inline mr-1" aria-hidden="true" />
                  {endpointsSavedNote}
                </p>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2">
                <span
                  className="text-[11.5px]"
                  style={{ color: "var(--ink-muted)" }}
                >
                  127.0.0.1 또는 localhost만 사용할 수 있어요.
                  주소를 변경하면 대화와 작성 중인 내용이 지워질 수 있어요.
                </span>
                <button
                  type="button"
                  disabled={savingEndpoints || switchingProfile || pinned}
                  onClick={() => void handleSaveEndpoints("omlx")}
                  data-testid="save-endpoints-button"
                  className="inline-flex items-center gap-1.5 px-3 py-1 rounded-[5px] text-[12px] font-medium transition-colors bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-ink)] disabled:opacity-50"
                >
                  {savingEndpoint === "omlx" ? "저장 중…" : "oMLX 주소 저장"}
                </button>
              </div>
            </div>
          )}
        </details>
      )}
    </div>
  );
}
