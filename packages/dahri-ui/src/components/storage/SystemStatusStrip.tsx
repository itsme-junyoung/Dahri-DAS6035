import { Activity, AlertTriangle, ArrowRight, CheckCircle2, RefreshCw, ShieldAlert } from "lucide-react";
import { formatMemoryUsage, memoryHeadroom } from "../../lib/format";
import type { StorageTab, SystemStatusSnapshot } from "../../lib/types";
import { hasMeasurement, statusLabels } from "./statusMeasurement";
import "./SystemStatusStrip.css";

export interface SystemStatusStripProps {
  snapshot: SystemStatusSnapshot | null;
  loading?: boolean;
  refreshKey?: number;
  activeTab: StorageTab;
  onOpenMaintenance: () => void;
  onRefresh?: () => void;
}

const statusIcons = { calm: CheckCircle2, watch: AlertTriangle, urgent: ShieldAlert };

const memoryTone = { normal: "safe", warn: "warn", critical: "danger" };

function getThermalMeta(thermal: SystemStatusSnapshot["thermal_state"]) {
  switch (thermal) {
    case "nominal":
      return { label: "안정", tone: "safe" as const };
    case "fair":
      return { label: "약간 따뜻함", tone: "warn" as const };
    case "serious":
      return { label: "높음", tone: "warn" as const };
    case "critical":
      return { label: "매우 높음", tone: "danger" as const };
  }
}

export function SystemStatusStrip({
  snapshot,
  loading = false,
  refreshKey,
  activeTab,
  onOpenMaintenance,
  onRefresh,
}: SystemStatusStripProps) {
  const alertsCount = snapshot?.process_alerts?.length;
  const hasSnapshot = hasMeasurement(snapshot);

  if (activeTab === "maintenance" && !hasSnapshot) return null;

  const StatusIcon = hasSnapshot ? statusIcons[snapshot.bottleneck_level] : null;
  const thermalMeta = hasSnapshot
    ? getThermalMeta(snapshot.thermal_state)
    : null;

  return (
    <section
      aria-label="Mac 상태 요약"
      className="dahri-status-strip"
      data-testid="system-status-strip"
      data-refresh-key={refreshKey}
    >
      <div className="dahri-status-strip-main">
        {hasSnapshot && StatusIcon && thermalMeta ? (
          <>
            <span
              className="dahri-status-score-pill"
              data-level={snapshot.bottleneck_level}
              data-testid="status-strip-health-score"
            >
              <StatusIcon size={14} strokeWidth={1.6} aria-hidden="true" />
              <span>{snapshot.bottleneck_level === "calm" ? `${snapshot.health_score}점` :
                `${snapshot.health_score}점 · ${statusLabels[snapshot.bottleneck_level]}`}</span>
            </span>

            <div className="dahri-status-metrics">
              <span className="dahri-status-metric">
                <span className="dahri-status-metric-label">메모리 사용량</span>
                <span className="dahri-status-metric-val">
                  {formatMemoryUsage(snapshot.memory_used_bytes, snapshot.memory_total_bytes)}
                </span>
                <span
                  className="dahri-status-metric-val"
                  data-testid="status-strip-memory-pressure"
                  data-tone={memoryTone[snapshot.memory_pressure]}
                >
                  여유 {memoryHeadroom[snapshot.memory_pressure]}
                </span>
              </span>

              <span className="dahri-status-metric" data-testid="status-strip-thermal">
                <span className="dahri-status-metric-label">발열</span>
                <span className="dahri-status-metric-val" data-tone={thermalMeta.tone}>
                  {thermalMeta.label}
                </span>
              </span>

              <span className="dahri-status-metric" data-testid="status-strip-cpu-alerts">
                <span className="dahri-status-metric-label">CPU 알림</span>
                <span
                  className="dahri-status-metric-val"
                  data-tone={alertsCount == null ? undefined : alertsCount > 0 ? "warn" : "safe"}
                >
                  {alertsCount == null ? "확인 불가" : `${alertsCount}건`}
                </span>
              </span>
            </div>
          </>
        ) : (
          <div className="dahri-status-metrics">
            <Activity size={14} strokeWidth={1.6} style={{ color: "var(--accent)" }} aria-hidden="true" />
            <span>
              {loading
                ? "Mac 상태를 점검하고 있어요…"
                : "지금 Mac 상태를 불러오지 못했어요."}
            </span>
          </div>
        )}
      </div>

      <div className="dahri-status-strip-actions">
        {activeTab !== "maintenance" && onRefresh && (
          <button
            type="button"
            disabled={loading}
            onClick={onRefresh}
            aria-label="Mac 상태 다시 확인"
            title="Mac 상태 다시 확인"
            className="dahri-status-refresh-btn"
            data-testid="status-strip-refresh"
          >
            <RefreshCw size={13} className={loading ? "animate-spin" : ""} aria-hidden="true" />
          </button>
        )}

        {activeTab !== "maintenance" && (
          <button
            type="button"
            onClick={onOpenMaintenance}
            className="dahri-status-jump-btn"
            data-testid="status-strip-jump-maintenance"
          >
            <span>상태 · 유지보수</span>
            <ArrowRight size={13} strokeWidth={1.6} aria-hidden="true" />
          </button>
        )}
      </div>
    </section>
  );
}
