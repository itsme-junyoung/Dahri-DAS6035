import { useState } from "react";
import { AlertTriangle, Check, Copy, HardDrive, Terminal } from "lucide-react";
import { formatBytes } from "../../lib/format";
import type { ContainerVmDiskAttribution, NotifyFn } from "../../lib/types";
import { InfoTooltip } from "../InfoTooltip";

export interface VmSparseDiskSectionProps {
  disks: ContainerVmDiskAttribution[];
  onNotify?: NotifyFn;
  testIdPrefix: string;
}

export function VmSparseDiskSection({
  disks,
  onNotify,
  testIdPrefix,
}: VmSparseDiskSectionProps) {
  const [copiedId, setCopiedId] = useState<string | null>(null);

  if (disks.length === 0) {
    return null;
  }

  const handleCopy = async (id: string, command: string) => {
    try {
      await navigator.clipboard?.writeText(command);
    } catch {
      // Clipboard may be unavailable in headless tests
    }
    setCopiedId(id);
    onNotify?.(`터미널 명령을 복사했어요: ${command}`, "safe");
    window.setTimeout(() => {
      setCopiedId((curr) => (curr === id ? null : curr));
    }, 2000);
  };

  return (
    <section
      aria-label="가상 디스크 용량"
      className="rounded-[10px] border p-4 space-y-3"
      style={{
        background: "var(--bg-panel)",
        borderColor: "var(--border-hairline)",
      }}
      data-testid={`${testIdPrefix}-vm-sparse-section`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <HardDrive size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
          <h3 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
            가상 디스크 용량
          </h3>
          <InfoTooltip
            label="가상 디스크 용량 안내"
            content="실제 디스크 점유 크기, 컨테이너 내부 사용량, 최대 허용 크기 차이를 보여줘요."
            align="start"
            side="bottom"
            testId={`${testIdPrefix}-vm-sparse-info`}
          />
        </div>
        <span className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
          실제 디스크 점유 크기와 최대 허용 크기를 비교해요
        </span>
      </div>

      <div className="divide-y" style={{ borderColor: "var(--border-hairline)" }}>
        {disks.map((disk) => {
          const unavailable = disk.status === "unavailable" || disk.measurement_mode === "unavailable";
          const standalone = !unavailable && disk.measurement_mode === "standalone_physical";
          const handoff = disk.terminal_handoff;
          const copyKey = `${disk.vendor}:${disk.disk_path}`;
          const showActualUsed = !standalone && disk.daemon_used_bytes != null;
          const badgeStyle = unavailable
            ? {
                background: "var(--pending-tint)",
                borderColor: "var(--pending-border)",
                color: "var(--pending)",
              }
            : handoff
              ? {
                  background: "var(--pending-tint)",
                  borderColor: "var(--pending-border)",
                  color: "var(--pending)",
                }
              : standalone
                ? {
                    background: "var(--accent-tint)",
                    borderColor: "var(--accent-border)",
                    color: "var(--accent)",
                  }
                : {
                    background: "var(--safe-tint)",
                    borderColor: "var(--safe-border)",
                    color: "var(--safe)",
                  };

          const badgeLabel = unavailable
            ? disk.reason === "permission_denied"
              ? "권한 필요"
              : "확인 불가"
            : standalone
              ? "직접 측정"
              : handoff
                ? "공간 회수 가능"
                : "정상";

          return (
            <div
              key={copyKey}
              className="py-3 first:pt-1 last:pb-1 space-y-2"
              data-testid={`vm-sparse-item-${disk.vendor}`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-[13px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                    {disk.vendor_label_ko}
                  </div>
                  <div
                    className="font-mono-tabular text-[11.5px] truncate"
                    style={{ color: "var(--ink-muted)" }}
                    title={disk.disk_path}
                  >
                    {disk.disk_path}
                  </div>
                </div>
                <span
                  className="px-2 py-0.5 rounded-[4px] border text-[11.5px] font-medium shrink-0"
                  style={badgeStyle}
                  data-testid={`vm-sparse-status-${disk.vendor}`}
                >
                  {badgeLabel}
                </span>
              </div>

              {unavailable ? (
                <div className="space-y-1 text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                  <p>
                    {disk.reason === "permission_denied"
                      ? "접근 권한이 없어 VM 디스크 파일을 확인하지 못했어요."
                      : disk.reason === "inactive_vm_vendor"
                        ? "지금 실행 중인 컨테이너 도구와 다른 가상 디스크예요."
                        : "디스크 파일 크기나 컨테이너 사용량을 확인할 수 없어요."}
                  </p>
                  {disk.physical_bytes != null && disk.logical_bytes != null && (
                    <p className="font-mono-tabular text-[11.5px]" style={{ color: "var(--ink-muted)" }}>
                      {`디스크 점유 ${formatBytes(disk.physical_bytes)} · 최대 크기 ${formatBytes(disk.logical_bytes)}`}
                    </p>
                  )}
                </div>
              ) : (
                <div className="space-y-1">
                  <div
                    className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] font-mono-tabular"
                    data-testid={`vm-sparse-metrics-${disk.vendor}`}
                  >
                    <span style={{ color: "var(--ink-primary)" }}>
                      디스크 점유 {formatBytes(disk.physical_bytes)}
                    </span>
                    {showActualUsed && (
                      <span style={{ color: "var(--ink-secondary)" }}>
                        실제 사용 {formatBytes(disk.daemon_used_bytes)}
                      </span>
                    )}
                    <span style={{ color: "var(--ink-muted)" }}>
                      최대 크기 {formatBytes(disk.logical_bytes)}
                    </span>
                    {disk.sparse_waste_bytes != null && disk.sparse_waste_bytes > 0 && (
                      <span style={{ color: handoff ? "var(--pending)" : "var(--ink-secondary)" }}>
                        회수 가능 {formatBytes(disk.sparse_waste_bytes)}
                      </span>
                    )}
                    {disk.extra_cache_bytes != null && (
                      <span
                        style={{ color: "var(--ink-secondary)" }}
                        title={disk.extra_cache_path ?? undefined}
                        data-testid={`vm-sparse-extra-cache-${disk.vendor}`}
                      >
                        OCI 캐시 {formatBytes(disk.extra_cache_bytes)}
                        {disk.extra_cache_path ? ` (${disk.extra_cache_path})` : ""}
                      </span>
                    )}
                  </div>
                  {standalone && (
                    <p
                      className="text-[12px]"
                      style={{ color: "var(--ink-muted)" }}
                      data-testid={`vm-sparse-standalone-note-${disk.vendor}`}
                    >
                      Docker 연결 없이 디스크 파일 크기를 직접 확인했어요.
                    </p>
                  )}
                </div>
              )}

              {handoff && (
                <div
                  className="rounded-[6px] border p-2.5 space-y-1.5"
                  style={{
                    background: "var(--pending-tint)",
                    borderColor: "var(--pending-border)",
                  }}
                  data-testid={`vm-sparse-handoff-${disk.vendor}`}
                >
                  <div className="flex items-start gap-2">
                    <AlertTriangle
                      size={14}
                      className="shrink-0 mt-0.5"
                      style={{ color: "var(--pending)" }}
                      aria-hidden="true"
                    />
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="text-[12.5px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                        {handoff.title}
                      </div>
                      <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                        {handoff.reason}
                      </p>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <code
                      className="font-mono-tabular text-[11.5px] px-2 py-1 rounded-[4px] border break-all inline-flex items-center gap-1.5"
                      style={{
                        background: "var(--bg-panel)",
                        borderColor: "var(--border-hairline)",
                        color: "var(--ink-primary)",
                      }}
                    >
                      <Terminal size={12} aria-hidden="true" />
                      <span>{handoff.command}</span>
                    </code>
                    <button
                      type="button"
                      onClick={() => void handleCopy(copyKey, handoff.command)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[5px] border text-[11.5px] font-medium shrink-0"
                      style={{
                        background: "var(--bg-panel)",
                        borderColor: "var(--border-strong)",
                        color: "var(--ink-primary)",
                      }}
                      data-testid={`vm-sparse-copy-${disk.vendor}`}
                    >
                      {copiedId === copyKey ? (
                        <>
                          <Check size={12} style={{ color: "var(--safe)" }} aria-hidden="true" />
                          <span>복사됨</span>
                        </>
                      ) : (
                        <>
                          <Copy size={12} aria-hidden="true" />
                          <span>명령 복사</span>
                        </>
                      )}
                    </button>
                  </div>
                  <p className="text-[11.5px]" style={{ color: "var(--ink-muted)" }}>
                    {handoff.reversible_note}
                  </p>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
