import { useEffect, useRef, useState } from "react";
import { StewardDialog } from "./StewardDialog";
import { AlertTriangle, FolderInput } from "lucide-react";
import { dahriApi } from "../../lib/apiClient";
import { DevDetails } from "../../lib/devMode";
import { formatApiErrorKo } from "../../lib/errorEmpathy";
import type { CleanupRecipePreview, NotifyFn, RecipePreviewPathItem, RecipePreviewTarget } from "../../lib/types";
import { formatBytesSummaryKo } from "./Sparkline";

interface Props {
  target: RecipePreviewTarget;
  onClose: () => void;
  onNotify: NotifyFn;
  onOpenLedger?: (batchId: string) => void;
  onComplete: () => void;
}

export function RecipePreviewDialog({ target, onClose, onNotify, onOpenLedger, onComplete }: Props) {
  const [preview, setPreview] = useState<CleanupRecipePreview | null>(null);
  const [candidates, setCandidates] = useState<RecipePreviewPathItem[]>([]);
  // null asks for the initial candidates. An empty selection must never resolve to all candidates.
  const [selection, setSelection] = useState<string[] | null>(null);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const [loading, setLoading] = useState(true);
  const [expired, setExpired] = useState(false);
  const [error, setError] = useState("");
  const { recipeId, subjectId, insightId, personalItems } = target;
  const quarantine = recipeId === "path_quarantine";
  const isSimctlRuntime = recipeId === "simctl_runtime_delete";
  const isGcRecipe =
    recipeId === "pnpm_store_prune" ||
    recipeId === "uv_cache_prune" ||
    recipeId === "nix_collect_garbage";

  useEffect(() => {
    let current = true;
    setError("");
    setExpired(false);
    setPreview(null);
    if ((personalItems && (!personalItems.length || !insightId)) || (selection !== null && selection.length === 0)) {
      setLoading(false);
      return;
    }
    setLoading(true);
    void dahriApi.previewStewardRecipe(recipeId, personalItems
      ? { insight_id: insightId, item_keys: personalItems.map((item) => item.key) }
      : isSimctlRuntime
        ? { subject_id: subjectId, cache_ids: selection ?? [] }
        : { subject_id: subjectId, paths: selection ?? [] })
      .then((next) => {
        if (!current) return;
        setPreview(next);
        const nextItems = next.preview_items ?? [];
        setCandidates((previous) => selection === null ? nextItems : previous.map((item) =>
          nextItems.find((updated) => updated.path === item.path) ?? item));
      })
      .catch((err: unknown) => { if (current) setError(formatApiErrorKo(err).title); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [recipeId, subjectId, insightId, personalItems, isSimctlRuntime, revision, selection]);

  const previewRefreshing = loading && selection !== null;
  const scopeReady = quarantine
    ? (personalItems?.length ?? preview?.paths?.length ?? 0) > 0
    : isSimctlRuntime
      ? (preview?.paths?.length ?? 0) > 0 && Boolean(preview?.nonce)
      : personalItems ? personalItems.length > 0 && (preview?.estimated_reclaim_bytes ?? 0) > 0
        : preview?.estimated_reclaim_bytes !== 0;
  const canConfirm = !!(preview?.available && preview.nonce && scopeReady);
  useEffect(() => {
    if (!canConfirm || !preview) return;
    const remaining = Date.parse(preview.nonce_expires_at) - Date.now();
    if (!Number.isFinite(remaining) || remaining <= 0) {
      setExpired(true);
      return;
    }
    const timer = window.setTimeout(() => setExpired(true), remaining);
    return () => window.clearTimeout(timer);
  }, [canConfirm, preview]);

  const chosen = preview?.paths ?? selection ?? [];
  const changePaths = (paths: string[]) => {
    setPreview(null);
    setSelection(paths);
  };
  const close = () => { if (!running.current) onClose(); };
  const run = async () => {
    if (running.current || !canConfirm || !preview || error || loading) return;
    if (!(Date.parse(preview.nonce_expires_at) > Date.now())) {
      setExpired(true);
      return;
    }
    running.current = true;
    setBusy(true);
    try {
      const run = await dahriApi.runStewardRecipe(recipeId, {
        preview_hash: preview.preview_hash,
        nonce: preview.nonce,
        ...(personalItems
          ? { insight_id: insightId, item_keys: personalItems.map((item) => item.key) }
          : isSimctlRuntime
            ? { cache_ids: preview.paths, insight_id: insightId, routine_id: target.routineId }
            : { paths: preview.paths, insight_id: insightId, routine_id: target.routineId }),
      });
      if (run.status !== "succeeded") {
        if ((run.reclaimed_bytes ?? 0) > 0) {
          onComplete();
        }
        setError(run.summary_ko || "정리를 마치지 못했어요. 미리보기를 다시 확인해 주세요.");
        return;
      }
      const batchId = run.batch_id;
      const action = quarantine && batchId && onOpenLedger
        ? { label: "정리 내역에서 되돌리기", onClick: () => onOpenLedger(batchId) }
        : undefined;
      onNotify(run.summary_ko, "safe", action);
      onComplete();
      onClose();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setError(`${friendly.title} ${friendly.actionHint}`);
    } finally {
      running.current = false;
      setBusy(false);
    }
  };
  const disabled = busy || loading || previewRefreshing || !!error || expired || !canConfirm;

  return <StewardDialog titleId="recipe-preview-title" onClose={close} busy={busy} insightId={insightId} recipeDialog>
        <header className="flex items-center gap-2">
          {quarantine ? <FolderInput size={20} /> : <AlertTriangle size={20} className="text-[var(--blocked)]" />}
          <h2 id="recipe-preview-title" className="text-lg font-semibold">{preview?.label_ko ?? "정리"} 미리보기</h2>
        </header>
        {loading && <div role="status" className="steward-secondary">비울 수 있는 항목을 확인하고 있어요…</div>}
        {error && <p role="alert" className="text-[var(--blocked)]">{error}</p>}
        {preview && <div className="space-y-2">
          {preview.available
            ? <p className="tnum">{preview.preview_summary_ko}</p>
            : <p role="status">{preview.unavailable_reason_ko || "지금은 이 항목을 정리할 수 없어요."}</p>}
          {preview.available && !preview.reversible && (
            <div
              role="note"
              className="rounded-[6px] border px-3 py-2 text-[12px] flex items-start gap-2"
              style={{
                background: "var(--blocked-tint)",
                borderColor: "var(--blocked-border)",
                color: "var(--ink-primary)",
              }}
              data-testid="recipe-irreversible-warning"
            >
              <AlertTriangle size={14} className="shrink-0 mt-0.5 text-[var(--blocked)]" aria-hidden="true" />
              <span>
                복원 대기함으로 옮기지 않고 도구 자체 명령으로 즉시 정리해요. 실행한 뒤에는 되돌릴 수 없어요.
                {isGcRecipe ? " (최대 120초 제한으로 실행해요)" : ""}
              </span>
            </div>
          )}
          {!!preview.command_preview?.length && <DevDetails summary="실행할 명령" className="steward-secondary text-xs">
            <code className="block py-2 break-all">{preview.command_preview.join(" ")}</code>
          </DevDetails>}
        </div>}
        {personalItems && <section aria-label="선택한 항목" className="border-y steward-divider py-2">
          <h3 className="text-[13px] font-semibold">선택한 항목 {personalItems.length}개</h3>
          <ul className="max-h-44 overflow-y-auto">{personalItems.map((item) => <li key={item.key}
            className="flex items-baseline justify-between gap-3 text-[13px] py-1">
            <span className="min-w-0 break-all">{item.label}</span>
            {item.bytes != null && <span className="tnum whitespace-nowrap steward-secondary">{formatBytesSummaryKo(item.bytes, "iec")}</span>}
          </li>)}</ul>
          {preview && <p className="mt-2 text-xs steward-secondary">{preview.reversibility_note_ko}</p>}
        </section>}
        {!personalItems && (quarantine || isSimctlRuntime) && candidates.length > 0 && (
          <fieldset
            disabled={busy || loading}
            className="border-y steward-divider"
            data-testid={isSimctlRuntime ? "simctl-runtime-fieldset" : undefined}
          >
            <legend className="text-[13px] font-semibold pr-2">
              {isSimctlRuntime ? "삭제할 시뮬레이터 런타임" : "복원 대기함으로 옮길 항목"}
            </legend>
            {candidates.map((item) => (
              <label key={item.path} className="flex items-start gap-2 py-2 text-[13px]">
                <input
                  type="checkbox"
                  className="mt-1 accent-[var(--accent)]"
                  checked={chosen.includes(item.path)}
                  disabled={!item.eligible || busy || loading}
                  onChange={(event) =>
                    changePaths(
                      event.target.checked
                        ? [...chosen, item.path]
                        : chosen.filter((path) => path !== item.path),
                    )
                  }
                  data-testid={isSimctlRuntime ? `simctl-runtime-check-${item.path}` : undefined}
                />
                <span className="flex-1 min-w-0 break-all">
                  <span className="flex flex-wrap items-center gap-1.5">
                    <span className="font-medium">{item.subtitle_ko || item.path}</span>
                    {item.badge_ko && (
                      <span
                        className="px-1.5 py-0.5 rounded-[4px] text-[11px]"
                        style={{
                          background: "var(--bg-subtle)",
                          color: "var(--ink-secondary)",
                        }}
                      >
                        {item.badge_ko}
                      </span>
                    )}
                  </span>
                  {item.subtitle_ko && (
                    <small className="block font-mono-tabular steward-secondary">{item.path}</small>
                  )}
                  {item.last_used_at && (
                    <small className="block steward-secondary">
                      {`마지막 사용: ${new Date(item.last_used_at).toLocaleString("ko-KR", { month: "short", day: "numeric" })}`}
                    </small>
                  )}
                  {item.reason_ko && <small className="block steward-secondary">{item.reason_ko}</small>}
                </span>
                <span className="tnum whitespace-nowrap">
                  {item.bytes > 0 ? formatBytesSummaryKo(item.bytes) : "용량 미표기"}
                </span>
              </label>
            ))}
          </fieldset>
        )}
        {expired && !busy && <p role="status" className="text-[var(--pending)]">미리보기 유효 시간이 지났어요.</p>}
        {busy && <p role="status">정리하고 있어요…</p>}
        <footer className="flex flex-wrap justify-end gap-2">
          <button className="steward-button" type="button" data-initial-focus disabled={busy} onClick={close}>
            {preview?.available === false ? "닫기" : "취소"}
          </button>
          {(expired || error) && !busy
            ? <button className="steward-button" type="button" onClick={() => setRevision((n) => n + 1)}>미리보기 다시 계산</button>
            : <button type="button" disabled={disabled} onClick={() => void run()}
                data-refreshing={previewRefreshing ? "true" : undefined}
                data-testid="recipe-confirm-button"
                className={`steward-button ${quarantine ? "steward-primary" : "steward-destructive"}`}>
                {quarantine ? "복원 대기함으로 옮기기" : "지금 정리하기"}
              </button>}
        </footer>
  </StewardDialog>;
}
