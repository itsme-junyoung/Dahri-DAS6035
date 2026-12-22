import { useLayoutEffect, useRef, useState } from "react";
import { statusLabels } from "../components/storage/statusMeasurement";
import { dahriApi } from "../lib/apiClient";
import type { Message } from "../lib/conversation";
import type { StorageTab } from "../lib/types";

interface Props {
  message?: Message;
  composing: boolean;
  dismissible?: boolean;
  detailOpen?: boolean;
  ask: (text: string) => void;
  onOpenProposal: (proposalId: string, reading: NonNullable<Message["reading"]>) => Promise<boolean>;
  settings: () => void;
  files: () => void;
  search: () => void;
  onOpenStorageTab?: (tab: StorageTab) => void;
}

function getBottleneckTone(level?: "calm" | "watch" | "urgent" | null) {
  switch (level) {
    case "urgent":
      return {
        bg: "var(--blocked-tint)",
        border: "var(--blocked-border)",
        color: "var(--blocked)",
      };
    case "watch":
      return {
        bg: "var(--pending-tint)",
        border: "var(--pending-border)",
        color: "var(--pending)",
      };
    default:
      return {
        bg: "var(--safe-tint)",
        border: "var(--safe-border)",
        color: "var(--safe)",
      };
  }
}

export function DeviceChoices({
  message,
  composing,
  dismissible = true,
  detailOpen,
  ask,
  onOpenProposal,
  settings,
  files,
  search,
  onOpenStorageTab,
}: Props) {
  const [closed, setClosed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [help, setHelp] = useState("");
  const active = useRef(false);
  useLayoutEffect(() => {
    active.current = !composing;
    return () => { active.current = false; };
  }, [composing]);
  const reading = message?.reading;
  const memory = reading?.metric === "memory";
  const statusReading = reading?.metric === "status";
  const step = reading?.next_step;
  const measure = () =>
    ask(statusReading ? "전체 상태 점검하기" : memory ? "메모리 상태" : "저장 공간 확인");
  async function showDetail() {
    if (!reading?.proposal_id || busy) return;
    setBusy(true);
    setHelp("");
    try {
      const ok = await onOpenProposal(reading.proposal_id, reading);
      if (!ok) setHelp("이 제안을 확인할 수 없어요. 저장 공간을 다시 측정해 주세요.");
    } catch {
      setHelp("이 제안을 확인할 수 없어요. 저장 공간을 다시 측정해 주세요.");
    } finally { setBusy(false); }
  }
  async function check() {
    if (!reading?.id || busy) return;
    setBusy(true);
    setHelp("연결한 점검 폴더를 살펴보고 있어요.");
    try {
      await dahriApi.refreshStorageXRay(reading.id);
      setHelp("");
      // A completed scan must not reopen another thread or replace a new draft.
      if (active.current) measure();
    } catch {
      setHelp("점검을 마치지 못했어요. 점검 폴더와 접근 권한을 확인하고 다시 측정해 주세요.");
    } finally { setBusy(false); }
  }
  if (closed || composing) return null;

  const tone = statusReading && step !== "retry" && reading.health_score != null && reading.bottleneck_level
    ? getBottleneckTone(reading.bottleneck_level) : null;
  const summaryShown = reading?.bottleneck_summary_ko && message?.text.includes(reading.bottleneck_summary_ko);
  const scoreShown = reading?.health_score != null && new RegExp(`(^|[^0-9])${reading.health_score}점`).test(message?.text ?? "");
  const preferCleanup = reading?.recommended_tab === "cleanup" || step === "cleanup";

  return <fieldset className="talk-actions device-choices" disabled={busy || composing} aria-label="이어서 할 일">
    {help && <span className="device-note" role="status">{help}</span>}
    {reading && tone && (!summaryShown || !scoreShown || !!reading.process_alerts?.length) && (
      <div
        className="w-full rounded-[10px] border p-3.5 mb-2 space-y-2"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
          color: "var(--ink-primary)",
        }}
        data-testid="device-status-card"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <strong className="text-[13.5px]" style={{ color: "var(--ink-primary)" }}>
            Mac 상태 점검
          </strong>
          {!scoreShown && reading.bottleneck_level && <span
            className="px-2 py-0.5 rounded-[4px] border text-[12px] font-mono-tabular font-semibold"
            style={{
              background: tone.bg,
              borderColor: tone.border,
              color: tone.color,
            }}
            data-testid="device-status-score"
          >
            {`${reading.health_score}점 · ${statusLabels[reading.bottleneck_level]}`}
          </span>}
        </div>

        {reading.bottleneck_summary_ko && !summaryShown && (
          <p
            className="text-[13px] m-0"
            style={{ color: "var(--ink-secondary)" }}
            data-testid="device-status-summary"
          >
            {reading.bottleneck_summary_ko}
          </p>
        )}

        {Array.isArray(reading.process_alerts) && reading.process_alerts.length > 0 && (
          <ul
            className="space-y-1 text-[12px] m-0 pl-4 list-disc"
            style={{ color: "var(--pending)" }}
            data-testid="device-status-alerts"
          >
            {reading.process_alerts.map((alertText, idx) => (
              <li key={idx} style={{ color: "var(--ink-primary)" }}>
                {alertText}
              </li>
            ))}
          </ul>
        )}
      </div>
    )}
    {(statusReading || memory) &&
      reading &&
      (reading.causal_summary_ko ||
        (reading.top_memory_groups?.length ?? 0) > 0 ||
        (reading.os_daemon_flags?.length ?? 0) > 0 ||
        (reading.dangling_launch_agents?.length ?? 0) > 0) && (
        <div
          className="w-full rounded-[10px] border p-3.5 mb-2 space-y-2"
          style={{
            background: "var(--bg-panel)",
            borderColor: "var(--border-hairline)",
            color: "var(--ink-primary)",
          }}
          data-testid="device-causal-card"
        >
          {reading.causal_summary_ko && (
            <p
              className="text-[13px] m-0"
              style={{ color: "var(--ink-primary)" }}
              data-testid="device-causal-summary"
            >
              {reading.causal_summary_ko}
            </p>
          )}

          {Array.isArray(reading.top_memory_groups) && reading.top_memory_groups.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5" data-testid="device-top-memory-groups">
              <span className="text-[11.5px] font-medium" style={{ color: "var(--ink-muted)" }}>
                주요 메모리 사용:
              </span>
              {reading.top_memory_groups.slice(0, 5).map((grp, idx) => (
                <span
                  key={`${grp}-${idx}`}
                  className="px-2 py-0.5 rounded-[4px] text-[12px] font-mono-tabular"
                  style={{
                    background: "var(--bg-subtle)",
                    color: "var(--ink-secondary)",
                  }}
                >
                  {grp}
                </span>
              ))}
            </div>
          )}

          {Array.isArray(reading.os_daemon_flags) && reading.os_daemon_flags.length > 0 && (
            <div className="space-y-1" data-testid="device-os-daemon-flags">
              <span className="block text-[11.5px] font-medium" style={{ color: "var(--ink-muted)" }}>
                macOS 시스템 활동 참고
              </span>
              <ul className="space-y-0.5 text-[12px] m-0 pl-4 list-disc">
                {reading.os_daemon_flags.map((flag, idx) => (
                  <li key={idx} style={{ color: "var(--ink-secondary)" }}>
                    {flag}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {Array.isArray(reading.dangling_launch_agents) && reading.dangling_launch_agents.length > 0 && (
            <div className="space-y-1" data-testid="device-dangling-launch-agents">
              <span className="block text-[11.5px] font-medium" style={{ color: "var(--ink-muted)" }}>
                지운 앱의 남은 실행 설정
              </span>
              <ul className="space-y-0.5 text-[12px] m-0 pl-4 list-disc font-mono-tabular">
                {reading.dangling_launch_agents.map((agent, idx) => (
                  <li key={idx} style={{ color: "var(--ink-secondary)" }}>
                    {agent}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    {message?.follow_up === "files" ? <>
      <button onClick={files}>파일 직접 고르기</button>
      <button onClick={search}>먼저 검색하기</button>
    </> : <>
      {statusReading && onOpenStorageTab && (
        preferCleanup ? <>
          <button
            type="button"
            onClick={() => onOpenStorageTab("cleanup")}
            data-testid="device-open-cleanup"
          >
            캐시 · 정리 보기
          </button>
          <button
            type="button"
            onClick={() => onOpenStorageTab("maintenance")}
            data-testid="device-open-maintenance"
          >
            상태 · 유지보수 보기
          </button>
        </> : <>
          <button
            type="button"
            onClick={() => onOpenStorageTab("maintenance")}
            data-testid="device-open-maintenance"
          >
            상태 · 유지보수 보기
          </button>
          <button
            type="button"
            onClick={() => onOpenStorageTab("cleanup")}
            data-testid="device-open-cleanup"
          >
            캐시 · 정리 보기
          </button>
        </>
      )}
      {step === "apps" && <button onClick={() => setHelp(
        "활성 상태 보기에서 ‘메모리’를 열고 메모리 열을 눌러 사용량이 큰 앱부터 확인해 주세요. 앱은 종료하지 않았어요."
      )}>앱 사용량 보는 법</button>}
      {step === "folder" && <button onClick={settings}>살펴볼 폴더 고르기</button>}
      {step === "check" && reading?.id && <button onClick={() => void check()}>지금 점검</button>}
      {step === "detail" && reading?.proposal_id && !detailOpen && <button onClick={() => void showDetail()}>자세히 보기</button>}
      {reading && <>
        {step !== "retry" && <button onClick={() => ask("왜?")}>왜?</button>}
        <button onClick={measure}>다시 측정</button>
      </>}
      {!memory && <button onClick={() => ask("메모리부터 보기")}>메모리부터 보기</button>}
      {(!reading || memory || statusReading) && <button onClick={() => ask("저장 공간 확인")}>남은 저장 공간</button>}
      {(message?.follow_up === "device" || !statusReading) && (
        <button onClick={() => ask("전체 상태 점검하기")}>전체 상태 점검하기</button>
      )}
      {dismissible && <button onClick={() => setClosed(true)}>{reading ? "여기서 마치기" : "나중에"}</button>}
    </>}
  </fieldset>;
}
