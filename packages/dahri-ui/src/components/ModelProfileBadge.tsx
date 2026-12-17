import { useEffect, useState } from "react";
import { Cpu, Gauge, ShieldCheck } from "lucide-react";
import { ChatSetup } from "./ChatSetup";
import { DahriApiError } from "../lib/apiClient";
import { useDevMode } from "../lib/devMode";
import { formatMemoryUsage, memoryHeadroom } from "../lib/format";
import {
  MODEL_PROFILE_META,
  type HealthResponse,
  type ModelProfileId,
  type ModelSelection,
  type ProfileSelectPayload,
} from "../lib/types";

interface ProfilePresetOption {
  key: string;
  consumerLabel: string;
  defaultModel?: string;
  payload: ProfileSelectPayload;
}

const PROFILE_PRESET_OPTIONS: ProfilePresetOption[] = [
  {
    key: "auto",
    consumerLabel: "자동 선택",
    payload: { profile_id: "auto" },
  },
  {
    key: "balanced-ollama",
    consumerLabel: "Qwen3-VL 8B · Ollama",
    payload: {
      profile_id: "balanced-qwen-8b-q4",
      backend: "ollama_local",
      chat_model: "qwen3-vl:8b",
      vlm_model: "qwen3-vl:8b",
      num_ctx: 8192,
      keep_alive: "5m",
    },
  },
  {
    key: "balanced-omlx",
    consumerLabel: "Qwen3-VL 8B · oMLX",
    payload: {
      profile_id: "balanced-qwen-8b-q4",
      backend: "openai_compat_local",
      chat_model: "mlx-community/Qwen3-VL-8B-Instruct-4bit",
      vlm_model: "mlx-community/Qwen3-VL-8B-Instruct-4bit",
      num_ctx: 8192,
      keep_alive: "5m",
    },
  },
  {
    key: "compact-4b",
    consumerLabel: "Qwen3-VL 4B · Ollama",
    defaultModel: "qwen3-vl:4b",
    payload: { profile_id: "compact-qwen-4b-q4" },
  },
  {
    key: "workstation-38",
    consumerLabel: "Qwen3.8 27B · oMLX",
    defaultModel: "Qwen3.8-27B-Uncensored-oQ4e-mtp",
    payload: { profile_id: "workstation-qwen38-q4" },
  },
  {
    key: "edge-2b",
    consumerLabel: "Qwen3 1.7B · Ollama",
    defaultModel: "qwen3:1.7b-q4_K_M",
    payload: { profile_id: "edge-qwen-2b-q4" },
  },
];

interface ModelProfileBadgeProps {
  profileId?: ModelProfileId | null;
  health?: HealthResponse | null;
  kvHitPct?: number | null;
  ttftMs?: number | null;
  variant?: "compact" | "expanded";
}

export function ModelProfileBadge({
  profileId,
  health,
  kvHitPct,
  ttftMs,
  variant = "compact",
}: ModelProfileBadgeProps) {
  const { devMode } = useDevMode();
  const resolvedId = profileId ?? health?.active_profile;
  if (!resolvedId || !MODEL_PROFILE_META[resolvedId]) return <span>모델 미확인</span>;
  const meta = MODEL_PROFILE_META[resolvedId];
  const isFallback = meta.isLowRamFallback;
  const effectiveTtft = ttftMs ?? health?.ttft_ms ?? null;
  const activeModel = health?.active_model ?? null;

  const host = health?.thermal_memory;
  const memoryLabel = host?.memory_measured
    ? `메모리 사용량 ${formatMemoryUsage(host.ram_used_bytes, host.ram_total_bytes)} · 여유 ${memoryHeadroom[host.memory_pressure]}`
    : "메모리 사용량 미확인";
  const tooltip = isFallback && host
    ? `${meta.tierLabelKo} — ${meta.detailKo} (${memoryLabel} · 열 ${host.thermal_state})`
    : `${meta.tierLabelKo} — ${meta.detailKo}`;

  const pillColors = isFallback
    ? {
        background: "var(--pending-tint)",
        borderColor: "var(--pending-border)",
        color: "var(--pending)",
      }
    : {
        background: "var(--shield-tint)",
        borderColor: "var(--shield-border)",
        color: "var(--shield)",
      };

  if (variant === "compact") {
    const compactTitle = devMode
      ? activeModel
        ? `${tooltip} · 모델: ${activeModel}`
        : tooltip
      : meta.consumerLabelKo;

    return (
      <div
        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[4px] border text-[12px] font-medium whitespace-nowrap min-w-0 max-w-full"
        style={pillColors}
        title={compactTitle}
        data-testid="model-profile-badge"
        data-profile-id={resolvedId}
      >
        {isFallback ? (
          <Gauge size={13} strokeWidth={1.75} aria-hidden="true" />
        ) : (
          <Cpu size={13} strokeWidth={1.75} aria-hidden="true" />
        )}
        {devMode ? (
          <>
            <span className="font-mono-tabular">
              {activeModel && resolvedId === "balanced-qwen-8b-q4"
                ? `${resolvedId} · ${activeModel}`
                : meta.badgeText}
            </span>
            {!isFallback && !meta.badgeText.includes("num_ctx") && (
              <span className="host-telemetry-secondary opacity-85 font-mono-tabular">
                · 컨텍스트 길이 {Math.round(meta.numCtx / 1024)}K
              </span>
            )}
            {isFallback && (
              <span className="host-telemetry-secondary text-[11.5px]">
                ({meta.tierLabelKo})
              </span>
            )}
          </>
        ) : (
          <span>{meta.consumerLabelKo}</span>
        )}
      </div>
    );
  }

  return (
    <div
      className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-[6px] border"
      style={{
        background: "var(--bg-panel)",
        borderColor: isFallback ? "var(--pending-border)" : "var(--border-hairline)",
      }}
      data-testid="trace-model-profile-header"
      data-profile-id={resolvedId}
    >
      <div className="flex flex-wrap items-center gap-2 min-w-0">
        <span
          className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-[4px] border text-[12px] font-medium"
          style={pillColors}
          title={tooltip}
        >
          {isFallback ? (
            <Gauge size={13} strokeWidth={1.75} aria-hidden="true" />
          ) : (
            <ShieldCheck size={13} strokeWidth={1.75} aria-hidden="true" />
          )}
          <span className="font-mono-tabular">{meta.badgeText}</span>
        </span>
        <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
          {meta.tierLabelKo} ·{" "}
          <span className="font-mono-tabular">컨텍스트 길이 {Math.round(meta.numCtx / 1024)}K</span>
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-[12px] font-mono-tabular">
        <span
          className="px-2 py-0.5 rounded-[4px] border"
          style={{
            background: kvHitPct != null && kvHitPct > 0 ? "var(--safe-tint)" : "var(--bg-subtle)",
            borderColor: kvHitPct != null && kvHitPct > 0 ? "var(--safe-border)" : "var(--border-hairline)",
            color: kvHitPct != null && kvHitPct > 0 ? "var(--safe)" : "var(--ink-secondary)",
          }}
          data-testid="kv-cache-hit-badge"
        >
          KV 캐시 적중률 {kvHitPct != null ? `${kvHitPct.toFixed(1)}%` : "미측정"}
        </span>
        <span
          className="px-2 py-0.5 rounded-[4px] border"
          style={{
            background: "var(--bg-subtle)",
            borderColor: "var(--border-hairline)",
            color: "var(--ink-secondary)",
          }}
        >
          첫 토큰 응답 (TTFT) {effectiveTtft != null ? `${effectiveTtft} ms` : "미측정"}
        </span>
        {health && (
          <span
            className="px-2 py-0.5 rounded-[4px] border"
            style={{
              background: "var(--bg-subtle)",
              borderColor: "var(--border-hairline)",
              color: "var(--ink-secondary)",
            }}
          >
            oMLX {health.omlx_ok ? "연결" : "대기"} · Ollama{" "}
            {health.ollama_ok ? "연결" : "대기"}
          </span>
        )}
      </div>
    </div>
  );
}

function presetOptions(health: HealthResponse | null): ProfilePresetOption[] {
  const models = health?.profile_models;
  if (!models) return PROFILE_PRESET_OPTIONS;
  const options = PROFILE_PRESET_OPTIONS.map(option => {
    const id = option.payload.profile_id;
    const model = id === "auto" ? undefined : models[id];
    return model && option.defaultModel && model !== option.defaultModel
      ? { ...option, consumerLabel: model } : option;
  });
  const balanced = models["balanced-qwen-8b-q4"];
  if (balanced && !options.some(option => option.payload.chat_model === balanced)) {
    options.push({
      key: "balanced-saved", consumerLabel: balanced,
      payload: { profile_id: "balanced-qwen-8b-q4" },
    });
  }
  if (models["ollama-custom"]) {
    options.push({
      key: "ollama-custom", consumerLabel: `${models["ollama-custom"]} · 내 Ollama`,
      payload: { profile_id: "ollama-custom" },
    });
  }
  return options;
}

function configuredPreset(health: HealthResponse | null, options: ProfilePresetOption[]) {
  const configured = health?.configured_profile;
  if (configured === null) return "auto";
  if (configured === undefined) return "";
  const model = health?.profile_models?.[configured] ??
    (health?.active_profile === configured ? health.active_model : null);
  return options.find(({ payload, key }) =>
    payload.profile_id === configured && (configured !== "balanced-qwen-8b-q4" ||
      key === "balanced-saved" || model === payload.chat_model),
  )?.key ?? "";
}

export function ModelSelectionSummary({ status, deferred, installed }: {
  status: ModelSelection; deferred?: boolean; installed?: boolean;
}) {
  if (!status.selection_source) return null;
  // The automatic profile is a compatibility choice, not a release endorsement.
  const showRecommendation = status.selection_source !== "auto" || installed === true;
  const source = status.selection_source === "environment"
    ? "환경변수 DAHRI_MODEL_PROFILE로 고정했어요."
    : status.selection_source === "saved" ? "직접 선택" : "자동 선택";
  return (
    <div className="space-y-1 break-words text-[13px] text-[var(--ink-secondary)]">
      <p>{source}{showRecommendation && status.recommended_model && <> · 추천 모델 {status.recommended_model}</>}</p>
      {!showRecommendation && <p>이 Mac에 설치한 모델이 있다면 아래에서 연결할 수 있어요.</p>}
      {showRecommendation && status.recommendation_reason && <p>{status.recommendation_reason}</p>}
      {deferred && <p>지금 Mac이 바빠서 AI 분석을 잠시 미뤄 둘게요. 검색과 검토는 계속할 수 있어요.</p>}
    </div>
  );
}

export interface ModelSettingsContentProps {
  health: HealthResponse | null;
  checking: boolean;
  onSelectPreset: (preset: ProfileSelectPayload) => Promise<void>;
  onRetry: () => void;
  onSetup: () => void;
  onClose?: () => void;
  onBusyChange?: (busy: boolean) => void;
}

export function ModelSettingsContent({
  health,
  checking,
  onSelectPreset,
  onRetry,
  onSetup,
  onClose,
  onBusyChange,
}: ModelSettingsContentProps) {
  const { devMode } = useDevMode();
  const [draft, setDraft] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");

  useEffect(() => {
    onBusyChange?.(busy);
    return () => onBusyChange?.(false);
  }, [busy, onBusyChange]);

  const pinned = health?.selection_source === "environment";
  const options = presetOptions(health);
  const configured = configuredPreset(health, options);
  const key = draft ?? configured;
  const choice = options.find(option => option.key === key);
  const active = health && MODEL_PROFILE_META[health.active_profile];
  const matching = health?.active_model && PROFILE_PRESET_OPTIONS.find(option =>
    option.payload.profile_id === health.active_profile &&
    (option.payload.chat_model ?? option.defaultModel) === health.active_model,
  );
  const modelName = matching ? matching.consumerLabel : health?.active_model || active?.consumerLabelKo;
  const ready = health?.chat_model_ready ?? (health ? health.status === "ok" : undefined);
  const limited = key === "edge-2b" || key === "ollama-custom" || (key === "auto" && active?.vlmSkipped);
  const changed = !pinned && choice && key !== configured;
  const apply = async () => {
    if (!choice || !changed || busy || !health) return;
    setBusy(true);
    setFailure("");
    try {
      await onSelectPreset(choice.payload);
      setDraft(undefined);
    } catch (error) {
      setFailure(error instanceof DahriApiError && error.apiError.param === "base_url"
        ? "기존 주소를 유지했어요. 프로필에 새 엔진의 로컬 주소를 함께 지정해 주세요."
        : "모델 설정을 바꾸지 못했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="space-y-4">
      {!checking && !changed && <ChatSetup key={health?.active_model}
        profileReady={ready} busy={busy} setBusy={setBusy} onReady={() => onClose?.()} />}
      <div className="space-y-2 border-t border-[var(--border-hairline)] pt-3">
        <strong>파일 분석 설정</strong>
        <p className="text-[13px] text-[var(--ink-secondary)]">Apple Intelligence와 추가 대화 모델은 이 설정 없이 쓸 수 있어요.</p>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label htmlFor="profile-choice">모델 선택</label>
          <select id="profile-choice" value={key} disabled={pinned || busy || !health}
            className="steward-input max-w-full" data-testid="model-profile-selector"
            onChange={event => { setDraft(event.target.value); setFailure(""); }}>
            {!configured && <option value="" disabled>{checking ? "확인 중…" :
              health?.configured_profile === "balanced-qwen-8b-q4" ? "8B · 실행 환경 미확인" : "설정 미확인"}</option>}
            {options.map(option =>
              <option key={option.key} value={option.key}>{option.consumerLabel}</option>)}
          </select>
        </div>
        {health && <ModelSelectionSummary status={health} installed={ready} deferred={health.inference_deferred} />}
        {!health?.selection_source && key === "auto" && <p className="text-[13px] text-[var(--ink-secondary)]">
          이 Mac의 메모리와 연결된 실행 환경에 맞춰 모델을 골라요.
        </p>}
        {limited && <p className="text-[13px] text-[var(--ink-secondary)]">
          이미지 내용은 분석하지 않아요. 파일명과 사진에서 읽은 글자로 검색할 수 있어요.
        </p>}
      </div>
      <div className="space-y-2 border-t border-[var(--border-hairline)] pt-4" aria-live="polite">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span>{health?.active_model && ready ? "파일 분석 모델" : "현재 프로필"}</span>
          <span className="min-w-0 break-all text-[var(--ink-secondary)]" data-testid="current-model"
            data-profile-id={health?.active_profile}>
            {checking ? "확인 중…" : modelName || "미확인"}
          </span>
        </div>
        {!checking && (!active || !ready) && <div className="flex flex-wrap items-center gap-3 text-[13px]">
          <p>{active ? "이 모델을 사용할 수 없어요." : "모델 상태를 확인하지 못했어요."}</p>
          <button className="steward-link" disabled={busy} onClick={onRetry}>다시 확인</button>
        </div>}
        <button className="steward-link text-[13px]" disabled={busy} onClick={onSetup}>시작 가이드 열기</button>
        {devMode && active && <details className="text-[13px]">
          <summary className="cursor-pointer text-[var(--ink-secondary)]">진단 정보</summary>
          <ModelProfileBadge health={health} />
        </details>}
      </div>
      {changed && <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[13px] text-[var(--ink-secondary)]">모델을 바꾸면 대화와 작성 중인 내용이 지워져요.</p>
        <button className="steward-button steward-primary" disabled={busy || !health} onClick={apply}>
          {busy ? "변경 중…" : key === "ollama-custom" ? "응답 확인 후 연결" : "변경 적용"}
        </button>
      </div>}
      {failure && <p role="alert" className="text-[13px] text-[var(--blocked)]">
        {failure}
      </p>}
    </div>
  );
}
