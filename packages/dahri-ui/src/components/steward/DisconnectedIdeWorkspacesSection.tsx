import { useEffect, useMemo, useState } from "react";
import { CheckCircle2, ShieldAlert, Trash2 } from "lucide-react";
import { executeIdeWorkspaces, planIdeWorkspaces } from "../../lib/apiClient";
import { formatApiErrorKo, type FriendlyErrorKo } from "../../lib/errorEmpathy";
import type {
  DisconnectedIdeWorkspace,
  IdeWorkspacePlanResponse,
  MaintenanceExecuteResponse,
  NotifyFn,
} from "../../lib/types";
import { formatBytesSummaryKo } from "./Sparkline";

export interface DisconnectedIdeWorkspacesSectionProps {
  workspaces: DisconnectedIdeWorkspace[];
  ideNotice?: string | null;
  onMutated?: () => Promise<void> | void;
  onNotify?: NotifyFn;
}

export function DisconnectedIdeWorkspacesSection({
  workspaces,
  ideNotice,
  onMutated,
  onNotify,
}: DisconnectedIdeWorkspacesSectionProps) {
  const [selectedPaths, setSelectedPaths] = useState<Set<string>>(new Set());
  const [plan, setPlan] = useState<IdeWorkspacePlanResponse | null>(null);
  const [planning, setPlanning] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [errorInfo, setErrorInfo] = useState<FriendlyErrorKo | null>(null);
  const [lastResult, setLastResult] = useState<MaintenanceExecuteResponse | null>(null);

  useEffect(() => {
    setSelectedPaths(new Set(workspaces.map((ws) => ws.storage_path)));
    setPlan(null);
    setConfirmed(false);
  }, [workspaces]);

  const selectedBytes = useMemo(
    () =>
      workspaces
        .filter((ws) => selectedPaths.has(ws.storage_path))
        .reduce((acc, ws) => acc + ws.storage_bytes, 0),
    [workspaces, selectedPaths],
  );

  if (workspaces.length === 0 && !ideNotice && !lastResult) {
    return null;
  }

  const togglePath = (storagePath: string) => {
    setPlan(null);
    setConfirmed(false);
    setErrorInfo(null);
    setSelectedPaths((prev) => {
      const next = new Set(prev);
      if (next.has(storagePath)) next.delete(storagePath);
      else next.add(storagePath);
      return next;
    });
  };

  const handleOpenPreview = async () => {
    if (selectedPaths.size === 0 || planning || executing) return;
    setPlanning(true);
    setErrorInfo(null);
    setLastResult(null);
    setConfirmed(false);
    try {
      const nextPlan = await planIdeWorkspaces({
        storage_paths: Array.from(selectedPaths),
      });
      setPlan(nextPlan);
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      onNotify?.(`${friendly.title} — ${friendly.actionHint}`, "blocked");
    } finally {
      setPlanning(false);
    }
  };

  const handleExecute = async () => {
    if (!plan || !confirmed || executing || (plan.items ?? []).length === 0) return;
    setExecuting(true);
    setErrorInfo(null);
    try {
      const res = await executeIdeWorkspaces({
        plan_id: plan.plan_id,
        approval_token: plan.approval_grant.token,
        selected_item_ids: (plan.items ?? []).map((item) => item.item_id),
      });
      setLastResult(res);
      setPlan(null);
      setConfirmed(false);
      onNotify?.(
        res.restore_guidance_ko ||
          "연결 끊긴 IDE 작업공간 기록을 Finder 휴지통으로 옮겼어요.",
        "safe",
      );
      await onMutated?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      setPlan(null);
      setConfirmed(false);
      onNotify?.(`${friendly.title} — ${friendly.actionHint}`, "blocked");
    } finally {
      setExecuting(false);
    }
  };

  return (
    <div
      className="mt-4 pt-3 border-t steward-divider space-y-2.5"
      data-testid="disconnected-ide-workspaces"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-0.5">
          <h3 className="font-semibold text-[13.5px]" style={{ color: "var(--ink-primary)" }}>
            연결 끊긴 IDE 작업공간
          </h3>
          <p className="steward-secondary text-[12.5px]">
            원래 프로젝트 폴더가 없어져 더 이상 연결되지 않은 Cursor · VS Code · Antigravity 작업공간 기록이에요.
          </p>
        </div>
        {workspaces.length > 0 && (
          <div className="flex items-center gap-2 shrink-0">
            <span
              className="font-mono-tabular text-[12px]"
              style={{ color: "var(--ink-muted)" }}
              data-testid="ide-workspaces-selected-summary"
            >
              {`${selectedPaths.size}/${workspaces.length}개 · ${formatBytesSummaryKo(selectedBytes)}`}
            </span>
            <button
              type="button"
              disabled={selectedPaths.size === 0 || planning || executing}
              onClick={() => void handleOpenPreview()}
              className="steward-button steward-primary"
              data-testid="ide-workspaces-preview-button"
            >
              <Trash2 size={13} aria-hidden="true" />
              <span>{planning ? "확인 중…" : "정리 미리보기"}</span>
            </button>
          </div>
        )}
      </div>

      {ideNotice && (
        <p className="steward-secondary text-[12px]" data-testid="ide-workspaces-notice">
          {ideNotice}
        </p>
      )}

      {errorInfo && (
        <div
          role="alert"
          className="px-3 py-2 border-y text-[12.5px] flex items-start gap-2"
          style={{
            background: "var(--blocked-tint)",
            borderColor: "var(--blocked-border)",
            color: "var(--blocked)",
          }}
          data-testid="ide-workspaces-error"
        >
          <ShieldAlert size={15} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="min-w-0 space-y-0.5" style={{ color: "var(--ink-primary)" }}>
            <strong className="block">{errorInfo.title}</strong>
            <span className="block text-[12px]" style={{ color: "var(--ink-secondary)" }}>
              {`${errorInfo.cause} ${errorInfo.actionHint}`}
            </span>
          </div>
        </div>
      )}

      {lastResult && (
        <div
          role="status"
          className="px-3 py-2 border-y text-[12.5px] flex items-start gap-2"
          style={{
            background: "var(--safe-tint)",
            borderColor: "var(--safe-border)",
            color: "var(--safe)",
          }}
          data-testid="ide-workspaces-result"
        >
          <CheckCircle2 size={15} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="min-w-0 space-y-0.5" style={{ color: "var(--ink-primary)" }}>
            <strong className="block font-mono-tabular">
              {`정리를 마쳤어요 · ${formatBytesSummaryKo(lastResult.total_bytes_reclaimed)}`}
            </strong>
            <span className="block text-[12px]" style={{ color: "var(--ink-secondary)" }}>
              {lastResult.restore_guidance_ko || "Finder 휴지통으로 옮겼어요."}
            </span>
          </div>
        </div>
      )}

      {plan && (
        <div
          className="px-3 py-3 border-y space-y-2 text-[12.5px]"
          style={{
            background: "var(--pending-tint)",
            borderColor: "var(--pending-border)",
          }}
          data-testid="ide-workspaces-confirm-panel"
        >
          <strong className="block text-[13px] font-mono-tabular" style={{ color: "var(--pending)" }}>
            {`선택한 작업공간 ${plan.items?.length ?? 0}개 (${formatBytesSummaryKo(plan.total_bytes)})를 Finder 휴지통으로 옮겨요`}
          </strong>
          <p style={{ color: "var(--ink-secondary)" }}>
            열려 있는 편집기가 없음을 확인한 뒤 Finder 휴지통으로 옮겨요.
          </p>
          {plan.ide_notice && (
            <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              {plan.ide_notice}
            </p>
          )}
          {(plan.items ?? []).length === 0 ? (
            <p style={{ color: "var(--ink-secondary)" }}>
              정리할 수 있는 작업공간이 없어요.
            </p>
          ) : (
            <label className="flex items-start gap-2 cursor-pointer" style={{ color: "var(--ink-primary)" }}>
              <input
                type="checkbox"
                checked={confirmed}
                disabled={executing}
                onChange={(e) => setConfirmed(e.target.checked)}
                className="mt-0.5 accent-[var(--accent)]"
                data-testid="ide-workspaces-confirm-checkbox"
              />
              <span>Finder 휴지통으로 옮기는 내용을 확인했어요</span>
            </label>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={!confirmed || executing || (plan.items ?? []).length === 0}
              onClick={() => void handleExecute()}
              className="steward-button steward-primary"
              data-testid="ide-workspaces-execute-button"
            >
              {executing ? "옮기는 중…" : "Finder 휴지통으로 옮기기"}
            </button>
            <button
              type="button"
              disabled={executing}
              onClick={() => {
                setPlan(null);
                setConfirmed(false);
              }}
              className="steward-button"
            >
              취소
            </button>
          </div>
        </div>
      )}

      {workspaces.length > 0 && (
        <ul>
          {workspaces.map((ws) => {
            const checked = selectedPaths.has(ws.storage_path);
            return (
              <li
                key={`${ws.ide}:${ws.workspace_id}`}
                className="py-2 border-b last:border-b-0 steward-divider text-[13px]"
                data-testid={`disconnected-workspace-${ws.ide}-${ws.workspace_id}`}
              >
                <label className="flex items-start gap-2.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={planning || executing}
                    onChange={() => togglePath(ws.storage_path)}
                    className="mt-1 accent-[var(--accent)]"
                    aria-label={`${ws.ide_label} ${ws.workspace_name} 선택`}
                    data-testid={`ide-workspace-checkbox-${ws.ide}-${ws.workspace_id}`}
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span>
                        <strong>{ws.ide_label}</strong> · {ws.workspace_name}
                      </span>
                      <span className="tnum font-mono-tabular" style={{ color: "var(--ink-secondary)" }}>
                        {formatBytesSummaryKo(ws.storage_bytes)}
                      </span>
                    </div>
                    <small className="block steward-secondary font-mono-tabular break-all">
                      {ws.target_path}
                    </small>
                  </div>
                </label>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
