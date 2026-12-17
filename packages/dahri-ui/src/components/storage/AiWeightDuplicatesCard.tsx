import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Layers,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { InfoTooltip } from "../InfoTooltip";
import {
  executeAiWeightsCow,
  getAiWeightsInventory,
  planAiWeightsCow,
} from "../../lib/apiClient";
import { DevDetails, useDevMode } from "../../lib/devMode";
import { formatApiErrorKo, type FriendlyErrorKo } from "../../lib/errorEmpathy";
import type {
  AiWeightDuplicateGroup,
  AiWeightFormatFamily,
  AiWeightsInventoryResponse,
  AiWeightCowPlanResponse,
  MaintenanceExecuteResponse,
  NotifyFn,
} from "../../lib/types";

export interface AiWeightDuplicatesCardProps {
  onNotify?: NotifyFn;
  onMutated?: () => Promise<void> | void;
}

const FORMAT_FAMILY_LABELS: Record<AiWeightFormatFamily, string> = {
  gguf: "GGUF",
  mlx_safetensors: "MLX Safetensors",
  pytorch: "PyTorch",
  other: "기타 모델",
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

export function AiWeightDuplicatesCard({
  onNotify,
  onMutated,
}: AiWeightDuplicatesCardProps) {
  const { devMode } = useDevMode();
  const [inventory, setInventory] = useState<AiWeightsInventoryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorInfo, setErrorInfo] = useState<FriendlyErrorKo | null>(null);

  const [selectedGroupIds, setSelectedGroupIds] = useState<Set<string>>(new Set());
  const [plan, setPlan] = useState<AiWeightCowPlanResponse | null>(null);
  const [planning, setPlanning] = useState(false);
  const [confirmChecked, setConfirmChecked] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [lastResult, setLastResult] = useState<MaintenanceExecuteResponse | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const loadInventory = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setErrorInfo(null);
    setPlan(null);
    setConfirmChecked(false);
    try {
      const data = await getAiWeightsInventory(signal ? { signal } : undefined);
      setInventory(data);
      const selectable = (data.duplicate_groups ?? [])
        .filter((g) => !g.already_shared && g.can_deduplicate)
        .map((g) => g.group_id);
      setSelectedGroupIds(new Set(selectable));
    } catch (err) {
      if (signal?.aborted) return;
      setErrorInfo(formatApiErrorKo(err));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadInventory(controller.signal);
    return () => controller.abort();
  }, [loadInventory]);

  const groups: AiWeightDuplicateGroup[] = useMemo(
    () => inventory?.duplicate_groups ?? [],
    [inventory],
  );
  const handoffs = useMemo(
    () => inventory?.ollama_handoffs ?? [],
    [inventory],
  );
  const runtimes = useMemo(
    () => inventory?.runtimes ?? [],
    [inventory],
  );

  const selectedReclaimableBytes = useMemo(
    () =>
      groups
        .filter((g) => selectedGroupIds.has(g.group_id) && !g.already_shared)
        .reduce((acc, g) => acc + g.reclaimable_bytes, 0),
    [groups, selectedGroupIds],
  );

  const cardState: "loading" | "error" | "partial" | "empty" | "success" =
    loading && !inventory
      ? "loading"
      : errorInfo
        ? "error"
        : inventory && inventory.scan_status !== "complete"
          ? "partial"
          : groups.length === 0 && handoffs.length === 0
            ? "empty"
            : "success";

  const toggleGroup = (groupId: string) => {
    setPlan(null);
    setConfirmChecked(false);
    setSelectedGroupIds((prev) => {
      const next = new Set(prev);
      if (next.has(groupId)) next.delete(groupId);
      else next.add(groupId);
      return next;
    });
  };

  const handleOpenPreview = async () => {
    if (selectedGroupIds.size === 0 || planning) return;
    setPlanning(true);
    setErrorInfo(null);
    setLastResult(null);
    setConfirmChecked(false);
    try {
      const nextPlan = await planAiWeightsCow({
        group_ids: Array.from(selectedGroupIds),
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
    if (!plan || !confirmChecked || executing || (plan.pairs ?? []).length === 0) {
      return;
    }
    setExecuting(true);
    setErrorInfo(null);
    try {
      const res = await executeAiWeightsCow({
        plan_id: plan.plan_id,
        approval_token: plan.approval_grant.token,
        selected_item_ids: (plan.pairs ?? []).map((p) => p.pair_id),
      });
      setLastResult(res);
      setPlan(null);
      setConfirmChecked(false);
      onNotify?.(
        "기존 중복 파일은 Finder 휴지통으로 옮겨요. 휴지통을 비우면 물리 여유 공간이 늘어나요.",
        "safe",
      );
      await loadInventory();
      await onMutated?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      onNotify?.(`${friendly.title} — ${friendly.actionHint}`, "blocked");
    } finally {
      setExecuting(false);
    }
  };

  const handleCopyCommand = async (actionId: string, command: string) => {
    try {
      await navigator.clipboard?.writeText(command);
    } catch {
      // Clipboard API may be restricted in headless/test environments
    }
    setCopiedId(actionId);
    onNotify?.("명령어를 복사했어요.", "safe");
    window.setTimeout(() => {
      setCopiedId((curr) => (curr === actionId ? null : curr));
    }, 2000);
  };

  return (
    <section
      aria-label="중복 모델 하나로 합치기"
      className="dahri-cleanup-summary-card"
      data-testid="ai-weight-duplicates-card"
      data-state={cardState}
    >
      <div className="dahri-cleanup-summary-head">
        <div className="space-y-1">
          <div className="dahri-cleanup-metrics-row">
            <Layers size={15} style={{ color: "var(--accent)" }} aria-hidden="true" />
            <span className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              중복 모델 하나로 합치기
            </span>
            <InfoTooltip
              label="중복 모델 하나로 합치기 안내"
              content="같은 모델 파일을 한 곳의 데이터로 묶어 디스크 공간을 아껴요. 기존 중복 파일은 Finder 휴지통으로 옮겨요."
              testId="ai-weights-info-tooltip"
            />
            {inventory && (
              <span className="dahri-cleanup-net-bytes" data-testid="ai-weights-reclaimable-bytes">
                {formatBytes(inventory.reclaimable_bytes)}
              </span>
            )}
            {selectedGroupIds.size > 0 && (
              <span className="dahri-cleanup-gross-note" data-testid="ai-weights-selected-summary">
                {`선택됨 ${selectedGroupIds.size}개 · ${formatBytes(selectedReclaimableBytes)}`}
              </span>
            )}
          </div>
          <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
            Ollama, LM Studio, Hugging Face, ComfyUI, oMLX 사이의 같은 모델 파일을 한 곳으로 묶어 디스크 공간을 아껴요.
          </p>
          <DevDetails summary="APFS 중복 합치기 세부 기준">
            <span className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
              APFS clonefile 복제본 공유 방식으로 동일한 AI 모델 파일을 한곳에 연결해요.
            </span>
          </DevDetails>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={loading || planning || executing}
            onClick={() => void loadInventory()}
            className="dahri-btn-secondary"
            data-testid="ai-weights-refresh-button"
          >
            <RefreshCw
              size={13}
              className={loading ? "animate-spin" : ""}
              aria-hidden="true"
            />
            <span>다시 확인하기</span>
          </button>

          {groups.some((g) => !g.already_shared && g.can_deduplicate) && (
            <button
              type="button"
              disabled={loading || planning || executing || selectedGroupIds.size === 0}
              onClick={() => void handleOpenPreview()}
              className="dahri-btn-primary"
              data-testid="ai-weights-preview-button"
            >
              <ShieldCheck size={14} aria-hidden="true" />
              <span>{planning ? "해시 확인 중…" : "하나로 합치기"}</span>
            </button>
          )}
        </div>
      </div>

      {/* 5 Runtime Badges */}
      {runtimes.length > 0 && (
        <div
          className="px-4 py-2.5 flex flex-wrap gap-2 border-b"
          style={{ borderColor: "var(--border-hairline)" }}
          data-testid="ai-weights-runtime-badges"
        >
          {runtimes.map((rt) => (
            <span
              key={rt.runtime}
              className="dahri-cleanup-chip"
              data-testid={`ai-runtime-badge-${rt.runtime}`}
              style={{
                background: rt.available ? "var(--bg-subtle)" : "var(--bg-canvas)",
                color: rt.available ? "var(--ink-primary)" : "var(--ink-muted)",
              }}
            >
              {rt.available
                ? `${rt.label} · ${rt.model_count}개 · ${formatBytes(rt.total_bytes)}`
                : `${rt.label} · 없음`}
            </span>
          ))}
        </div>
      )}

      {/* Loading State */}
      {cardState === "loading" && (
        <div
          className="p-5 text-[13px]"
          style={{ color: "var(--ink-muted)" }}
          data-testid="ai-weights-loading"
          role="status"
        >
          로컬 AI 모델 중복을 확인하고 있어요…
        </div>
      )}

      {/* Error State */}
      {errorInfo && (
        <div
          role="alert"
          className="dahri-cleanup-banner m-4"
          data-tone="blocked"
          data-testid="ai-weights-error"
        >
          <ShieldAlert size={16} strokeWidth={1.6} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="dahri-cleanup-banner-body">
            <strong>{errorInfo.title}</strong>
            <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
              {`${errorInfo.cause} ${errorInfo.actionHint}`}
            </span>
          </div>
          <button
            type="button"
            onClick={() => void loadInventory()}
            className="dahri-btn-secondary"
            data-testid="ai-weights-retry-button"
          >
            다시 확인
          </button>
        </div>
      )}

      {/* Partial Scan Banner */}
      {inventory && inventory.scan_status !== "complete" && (
        <div
          role="status"
          className="dahri-cleanup-banner m-4"
          data-tone="pending"
          data-testid="ai-weights-partial-banner"
        >
          <AlertTriangle size={16} strokeWidth={1.6} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="dahri-cleanup-banner-body">
            <strong>일부 AI 모델 폴더를 끝까지 확인하지 못했어요</strong>
            <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
              접근 권한이나 심볼릭 링크 안전 기준 때문에 건너뛴 항목을 빼고 확인된 결과만 보여드려요.
            </span>
          </div>
        </div>
      )}

      {/* Execution Result Banner */}
      {lastResult && (
        <div
          role="status"
          className="dahri-cleanup-banner m-4"
          data-tone="safe"
          data-testid="ai-weights-result-banner"
        >
          <CheckCircle2 size={16} strokeWidth={1.6} className="shrink-0 mt-0.5" aria-hidden="true" />
          <div className="dahri-cleanup-banner-body">
            <strong>
              {`중복 모델을 하나로 합쳤어요 · ${formatBytes(lastResult.total_bytes_reclaimed)}`}
            </strong>
            <span className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
              기존 중복 파일은 Finder 휴지통으로 옮겨요. 휴지통을 비우면 물리 여유 공간이 늘어나요.
            </span>
          </div>
        </div>
      )}

      {/* Rule-of-Two Confirm Panel */}
      {plan && (
        <div className="dahri-cleanup-confirm-box m-4" data-testid="ai-weights-confirm-panel">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <strong className="text-[13.5px]" style={{ color: "var(--pending)" }}>
              {`내용이 완전히 같은 ${plan.pairs?.length ?? 0}개 파일(${formatBytes(plan.total_reclaimable_bytes)})을 하나로 합칠게요`}
            </strong>
            {devMode && (
              <span className="font-mono-tabular text-[11.5px]" style={{ color: "var(--ink-secondary)" }}>
                {plan.plan_id}
              </span>
            )}
          </div>

          <p className="text-[12.5px]" style={{ color: "var(--ink-primary)" }}>
            기존 중복 파일은 Finder 휴지통으로 옮겨요. 휴지통을 비우면 물리 여유 공간이 늘어나요.
          </p>

          {(plan.pairs ?? []).length === 0 ? (
            <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
              전체 내용 해시가 완전히 일치하거나 닫혀 있는 정리 가능 파일이 없어요.
            </p>
          ) : (
            <label className="dahri-cleanup-toggle">
              <input
                type="checkbox"
                checked={confirmChecked}
                disabled={executing}
                onChange={(e) => setConfirmChecked(e.target.checked)}
                data-testid="ai-weights-confirm-checkbox"
              />
              <span>Finder 휴지통으로 기존 중복 파일을 옮기고 하나로 합칠게요</span>
            </label>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={!confirmChecked || executing || (plan.pairs ?? []).length === 0}
              onClick={() => void handleExecute()}
              className="dahri-btn-primary"
              data-testid="ai-weights-execute-button"
            >
              {executing ? "합치는 중…" : "하나로 합치기 실행"}
            </button>
            <button
              type="button"
              disabled={executing}
              onClick={() => {
                setPlan(null);
                setConfirmChecked(false);
              }}
              className="dahri-btn-secondary"
            >
              취소
            </button>
          </div>
        </div>
      )}

      {/* Empty State */}
      {cardState === "empty" && (
        <div
          className="p-5 text-[13px]"
          style={{ color: "var(--ink-muted)" }}
          data-testid="ai-weights-empty"
        >
          중복 저장된 AI 모델이 없어요.
        </div>
      )}

      {/* Duplicate Groups */}
      {groups.length > 0 && (
        <div className="dahri-cleanup-item-list" data-testid="ai-weights-group-list">
          {groups.map((group) => {
            const selectable = !group.already_shared && group.can_deduplicate;
            const checked = selectable && selectedGroupIds.has(group.group_id);
            return (
              <div
                key={group.group_id}
                className="dahri-cleanup-item"
                data-testid={`ai-weight-group-${group.group_id}`}
              >
                <div className="dahri-cleanup-item-top">
                  <label className="dahri-cleanup-item-check">
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={!selectable || executing}
                      onChange={() => toggleGroup(group.group_id)}
                      aria-label={`${group.files?.[0]?.model_name ?? group.group_id} 선택`}
                    />
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="dahri-cleanup-item-title">
                        {group.files?.[0]?.model_name ?? group.group_id}
                      </div>
                      <div className="dahri-cleanup-badges">
                        <span className="dahri-cleanup-chip">
                          {FORMAT_FAMILY_LABELS[group.format_family] ?? group.format_family}
                        </span>
                        {group.files?.map((file) => (
                          <span key={file.path} className="dahri-cleanup-chip">
                            {file.runtime_label}
                          </span>
                        ))}
                        {group.already_shared && (
                          <span
                            className="dahri-cleanup-chip"
                            data-testid={`ai-weight-shared-badge-${group.group_id}`}
                            style={{
                              background: "var(--safe-tint)",
                              borderColor: "var(--safe-border)",
                              color: "var(--safe)",
                            }}
                          >
                            {group.badge_ko || "이미 합쳐져 있어요"}
                          </span>
                        )}
                      </div>
                      {group.ineligible_reason_ko && (
                        <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                          {group.ineligible_reason_ko}
                        </p>
                      )}
                      <ul className="space-y-1 pt-1">
                        {group.files?.map((file) => (
                          <li
                            key={file.path}
                            className="text-[12px] flex flex-wrap items-center gap-2"
                            style={{ color: "var(--ink-secondary)" }}
                          >
                            <span className="font-medium" style={{ color: "var(--ink-primary)" }}>
                              {file.is_primary ? "기준 원본" : "중복 사본"}
                            </span>
                            <span>{file.runtime_label}</span>
                            <span className="font-mono-tabular break-all">{file.path}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  </label>

                  <div className="dahri-cleanup-size-col">
                    <div className="dahri-cleanup-size-main">
                      {group.already_shared ? "이미 합쳐져 있어요" : formatBytes(group.reclaimable_bytes)}
                    </div>
                    <div className="dahri-cleanup-size-sub">
                      {`파일 크기 ${formatBytes(group.size_bytes)}`}
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Static Read-Only `ollama rm <model>` TerminalHandoff */}
      {handoffs.length > 0 && (
        <div
          className="p-4 border-t space-y-2.5"
          style={{ borderColor: "var(--border-hairline)" }}
          data-testid="ai-weights-ollama-handoffs"
        >
          <div className="flex items-center gap-2">
            <Terminal size={14} style={{ color: "var(--ink-secondary)" }} aria-hidden="true" />
            <h3 className="text-[13px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              다른 앱과 겹치지 않는 로컬 AI 모델 터미널 안내
            </h3>
          </div>
          <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
            다른 앱과 공유되지 않는 모델은 다리가 대신 지우지 않고 터미널 명령어만 안내해 드려요.
          </p>
          <div className="space-y-2">
            {handoffs.map((h) => (
              <div
                key={h.action_id}
                className="rounded-[8px] border p-3 space-y-1.5"
                style={{
                  background: "var(--bg-canvas)",
                  borderColor: "var(--border-hairline)",
                }}
                data-testid={`ollama-handoff-${h.action_id}`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <strong className="text-[13px]" style={{ color: "var(--ink-primary)" }}>
                    {h.title}
                  </strong>
                  <button
                    type="button"
                    onClick={() => void handleCopyCommand(h.action_id, h.command)}
                    className="dahri-btn-secondary"
                    data-testid={`copy-ollama-handoff-${h.action_id}`}
                  >
                    {copiedId === h.action_id ? (
                      <>
                        <Check size={12} aria-hidden="true" />
                        <span>복사됨</span>
                      </>
                    ) : (
                      <>
                        <Copy size={12} aria-hidden="true" />
                        <span>명령어 복사</span>
                      </>
                    )}
                  </button>
                </div>
                <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                  {h.reason}
                </p>
                <code
                  className="block font-mono-tabular text-[12px] px-2.5 py-1.5 rounded-[6px] border"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-hairline)",
                    color: "var(--ink-primary)",
                  }}
                >
                  {h.command}
                </code>
                <p className="text-[11.5px]" style={{ color: "var(--ink-muted)" }}>
                  {h.reversible_note}
                </p>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
