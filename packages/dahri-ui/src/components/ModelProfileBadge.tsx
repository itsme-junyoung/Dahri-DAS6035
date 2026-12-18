import { useEffect, useState } from "react";
import { Cpu, Gauge, ShieldCheck } from "lucide-react";
import { ChatSetup } from "./ChatSetup";
import { useDevMode } from "../lib/devMode";
import { formatMemoryUsage, memoryHeadroom } from "../lib/format";
import {
  MODEL_PROFILE_META,
  type HealthResponse,
  type ModelProfileId,
} from "../lib/types";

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
            따리 전용 엔진{" "}
            {health.ollama_ok ? "연결" : "대기"}
          </span>
        )}
      </div>
    </div>
  );
}

export function ModelSettingsContent({ onClose, onBusyChange }: {
  onClose: () => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    onBusyChange?.(busy);
    return () => onBusyChange?.(false);
  }, [busy, onBusyChange]);

  return <ChatSetup busy={busy} setBusy={setBusy} onReady={onClose} />;
}
