import { useEffect, useRef, useState, type ReactNode } from "react";
import { Check, Folder, Image as ImageIcon, X } from "lucide-react";
import { DahriApiError, dahriApi } from "../lib/apiClient";
import type {
  InboxBatchSummary,
  InboxFileMeta,
  PersonalReviewItem,
  ScreenshotHabits,
  SelectionPreview,
  SelectionStatus,
} from "../lib/types";
import type { Conversation, Thread } from "../lib/conversation";
import { formatApiErrorKo } from "../lib/errorEmpathy";

export type Photo = PersonalReviewItem & { meta?: InboxFileMeta };
export function withMetadata(items: PersonalReviewItem[], inbox: InboxBatchSummary[]): Photo[] {
  const plans = new Map(inbox.map(plan => [plan.plan_id, plan]));
  return items.map(item => {
    const meta = item.plan_id && item.file_id ? plans.get(item.plan_id)?.file_previews?.[item.file_id] : undefined;
    return { ...item, meta };
  });
}

export function PhotoImage({ item, visible, identify = false }: { item: Photo; visible: boolean; identify?: boolean }) {
  const [failed, setFailed] = useState(false);
  const meta = item.meta;
  if (visible && meta?.is_image && meta.preview_available && !failed && meta.contains_pii === false &&
      !meta.is_dataless && !meta.ttl_expired && meta.preview_url?.startsWith("/api/v1/")) {
    return <img src={meta.preview_url} loading="lazy" alt="" onError={() => setFailed(true)} />;
  }
  if (identify && visible && failed && meta?.contains_pii === false) {
    return <span className="review-filename">{item.label}</span>;
  }
  return <ImageIcon aria-hidden="true" size={22} strokeWidth={1.4} />;
}

type Selection = SelectionPreview;
type Receipt = SelectionStatus;
function lookup(id: string, batch: string) {
  return dahriApi.getStewardSelectionStatus(id, batch);
}
function folder(path: string) {
  return path.slice(0, path.lastIndexOf("/"));
}
function name(path: string) {
  return path.split("/").at(-1);
}
function capture(item: Photo) {
  if (!item.captured_at || !Number.isFinite(Date.parse(item.captured_at))) return item.label;
  return new Date(item.captured_at).toLocaleString("ko-KR", {
    month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}
export type PhotoMove = { batch: string; phase: "moving" | "checking" };
interface Props {
  thread: Thread;
  session: Conversation;
  items: Photo[];
  selected: string[];
  displayed: string[];
  staleOrder: boolean;
  destinations: Record<string, string>;
  showPhotos: boolean;
  reason?: string | null;
  loading: boolean;
  error: boolean;
  busy: boolean;
  canCommit: boolean;
  movePhase?: PhotoMove["phase"];
  onMove: (move?: PhotoMove) => void;
  onRefresh: () => void;
  onInbox: (planId?: string) => void;
  onClose: () => void;
}
export function PhotoReview({ thread, session, items, selected, displayed, staleOrder, destinations, showPhotos, reason,
  loading, error, busy, canCommit, movePhase, onMove, onRefresh, onInbox, onClose }: Props) {
  const id = thread.insightId!;
  const all = items.filter(item => item.eligible);
  const chosen = all.filter(item => selected.includes(item.key));
  const rest = items.filter(item => !item.eligible);
  const [habits, setHabits] = useState<ScreenshotHabits>();
  const [result, setResult] = useState<{ input: string; preview?: Selection; error?: string }>();
  const [problem, setProblem] = useState("");
  const lock = useRef(false);
  // Capture only the rows the review actually numbered. Insight keys are sorted for deduplication.
  useEffect(() => {
    if (!loading && !error && displayed.length && !thread.displayedKeys) {
      session.remember(thread.id, { displayedKeys: displayed, selectedKeys: selected });
    }
  }, [loading, error, displayed, selected, thread.id, thread.displayedKeys, session.remember]);
  const selectionPayload = {
    item_keys: selected,
    displayed_keys: displayed,
    keep_original_name: thread.keepOriginalName,
    destination_root_id: thread.destination as SelectionPreview["items"] extends never ? never : Parameters<typeof dahriApi.previewStewardSelection>[1]["destination_root_id"],
  };
  const body = JSON.stringify(selectionPayload);
  const input = id + body;
  const current = result?.input === input && !error && !loading && !staleOrder ? result : undefined;
  const preview = current?.preview;
  useEffect(() => {
    let active = true;
    void dahriApi.getScreenshotHabits()
      .then(data => { if (active && data?.enabled) setHabits(data); }).catch(() => {});
    return () => { active = false; };
  }, [id]);
  useEffect(() => {
    setResult(undefined);
    setProblem("");
    if (!selected.length || error || loading || staleOrder) return;
    const abort = new AbortController();
    void dahriApi.previewStewardSelection(id, JSON.parse(body), { signal: abort.signal })
      .then(data => {
        if (abort.signal.aborted) return;
        if (!data.batch_id || !data.preview_token || data.items.length !== selected.length ||
            !selected.every((key, index) => data.items[index].key === key &&
              (!thread.keepOriginalName || name(data.items[index].source) === name(data.items[index].target)))) {
          setResult({ input, error: "선택한 사진과 미리보기가 달라요." });
        } else setResult({ input, preview: data });
      }).catch(err => {
        if (!abort.signal.aborted) setResult({ input, error: formatApiErrorKo(err).title });
      });
    return () => abort.abort();
  }, [input, body, id, error, loading, staleOrder]);
  const hints = chosen.map(item => habits?.suggestions.find(h =>
    h.plan_id === item.plan_id && h.action_id === item.action_id));
  const hint = hints[0];
  const suggested = hint && hints.every(h => h?.destination_root_id === hint.destination_root_id &&
    h.approval_dates.join() === hint.approval_dates.join()) ? destinations[hint.destination_root_id] : undefined;
  const change = (patch: Partial<Thread>) => {
    setProblem("");
    session.open(thread.id, patch);
  };
  const commit = async () => {
    if (!canCommit || !preview || !selected.length || busy || lock.current || problem) return;
    lock.current = true;
    const batch = preview.batch_id;
    onMove({ batch, phase: "moving" });
    // The menu may ask for the result before this request returns. Never reuse an older batch.
    session.remember(thread.id, { batchId: batch, resultText: undefined });
    let receipt: Receipt | undefined;
    try {
      receipt = await dahriApi.commitStewardSelection(id, {
        ...JSON.parse(body),
        batch_id: batch,
        preview_token: preview.preview_token,
      });
    } catch (err) {
      if (err instanceof DahriApiError && err.status >= 400 && err.status < 500) {
        session.remember(thread.id, { batchId: undefined }, batch);
        setProblem(formatApiErrorKo(err).title);
        onMove();
        lock.current = false;
        return;
      }
      // A lost response is never grounds for a second commit.
      onMove({ batch, phase: "checking" });
      receipt = await lookup(id, batch).catch(() => undefined);
    }
    const verified = receipt?.batch_id === batch && receipt.status === "VERIFIED";
    session.remember(thread.id, {
      batchId: batch, review: false, displayedKeys: undefined, selectedKeys: [], keepOriginalName: undefined,
      resultText: verified ? `선택한 스크린샷 ${selected.length}장을 옮겼어요.` : undefined,
    }, batch);
    onRefresh();
    lock.current = false;
    onMove();
  };
  const folders = [...new Set(preview?.items.map(i => folder(i.target)))];
  const showNames = thread.keepOriginalName || preview?.items.some(i =>
    name(i.source) !== name(i.target) || i.tags.length || i.previous_tags?.length);
  const failure = problem || current?.error;
  const remaining = all.length - selected.length;
  const single = folders.length === 1 ? folders[0] : undefined;
  const targetLabel = single ? single.split("/").slice(-2).join(" › ") : "원래 제안";
  const folderLabel = (path: string) => {
    const sameName = Object.values(destinations).filter(value => name(value) === name(path));
    return sameName.length > 1 ? path : name(path);
  };
  return <aside className="photo-review" aria-label="스크린샷 검토">
    <div className="review-title">
      <h2>옮길 사진</h2>
      <button type="button" className="talk-icon" disabled={busy} aria-label="검토 닫기"
        onClick={onClose}><X size={17} /></button>
    </div>
    <div className="review-scroll">
      {loading ? <p role="status">사진을 확인하고 있어요.</p> : error ?
        <p role="alert">사진을 불러오지 못했어요. <button onClick={onRefresh}>다시 확인</button></p> :
        !items.length && <p>{reason || "지금 검토할 사진이 없어요."}</p>}
      {!!all.length && <>
        <div className="review-grid">
          {all.map((item, index) => {
            const checked = selected.includes(item.key);
            return <button key={item.key} type="button" aria-pressed={checked} disabled={busy}
              title={item.label} aria-label={item.label + " 선택"} aria-description={`${index + 1}번`}
              onClick={() => change({
                selectedKeys: checked ? selected.filter(k => k !== item.key) : [...selected, item.key],
              })}>
              <span className="review-image">
                <PhotoImage key={item.meta?.preview_url} item={item} visible={showPhotos} identify />
                <span className="review-tick">{checked && <Check size={12} strokeWidth={3} />}</span>
              </span>
              <span className="review-caption"><strong>{index + 1}번</strong> · {capture(item)}</span>
            </button>;
          })}
        </div>
        <div className="review-line"><strong aria-live="polite">{selected.length}장 선택</strong>
          <button disabled={busy} onClick={() => change({
            selectedKeys: remaining ? all.map(item => item.key) : [],
          })}>{remaining ? "모두 선택" : "선택 해제"}</button></div>
        <label className="review-line">원래 이름 유지
          <input type="checkbox" checked={!!thread.keepOriginalName} disabled={busy}
            onChange={event => change({ keepOriginalName: event.target.checked })} />
        </label>
        <label className="review-line"><span><Folder size={16} /> 옮길 곳</span>
          <select value={thread.destination ?? ""} disabled={busy} onChange={event =>
            change({ destination: event.target.value || undefined })}>
            <option value="">{thread.destination ? "원래 제안" : targetLabel}</option>
            {Object.entries(destinations).map(([key, value]) =>
              <option key={key} value={key} title={value}>{folderLabel(value)}</option>)}
          </select></label>
        {suggested && hint && <p>최근 한 달 사이 서로 다른 사흘에 ‘{name(suggested)}’ 폴더를 고르셨어요.{" "}
          <button disabled={busy} onClick={() => change({ destination: hint.destination_root_id })}>이 폴더 선택</button></p>}
        {preview && <>
          {showNames && <ul className="review-names" aria-label="옮길 파일 이름과 태그">
            {preview.items.map(item => <li key={item.key}>
              <span>{displayed.indexOf(item.key) + 1}번 · {name(item.source) === name(item.target) ? name(item.source) :
                <>{name(item.source)} → <strong>{name(item.target)}</strong></>}</span>
              {(!!item.tags.length || !!item.previous_tags?.length) && <span>태그 · {
                item.previous_tags?.length && item.previous_tags.join() !== item.tags.join()
                  ? item.previous_tags.join(", ") + " → " : ""}{item.tags.join(", ") || "없음"}</span>}
            </li>)}
          </ul>}
          <details key={input} open={!single}>
            <summary>{single ? "전체 경로 확인" : "사진마다 옮길 곳이 달라요"}</summary>
            {preview.items.map(item => <div key={item.key} className="review-detail">
              <span>{item.source}</span><strong>→ {item.target}</strong>
            </div>)}
          </details>
        </>}
      </>}
      {!!rest.length && <div className="review-other">
        <p>아래 파일은 정리할 파일에서 계획 전체를 확인해 주세요.</p>
        {rest.map(item => <button key={item.key} disabled={busy} onClick={() => onInbox(item.plan_id ?? undefined)}>
          {item.label} · 계획 보기</button>)}
      </div>}
    </div>
    {!!all.length && <footer>
      {staleOrder ? <p role="alert">옮길 사진과 번호를 다시 확인해 주세요.{" "}
        <button disabled={busy} onClick={() => change({ displayedKeys: displayed, selectedKeys: selected })}>현재 번호 확인</button></p> :
        failure ? <p role="alert">{failure} <button disabled={busy} onClick={() => {
        setProblem(""); setResult(undefined); onRefresh();
      }}>다시 확인</button></p> :
        movePhase === "moving" ? <p role="status">선택한 사진을 옮기는 중이에요.</p> :
        movePhase === "checking" ? <p role="status">정리 결과를 확인하고 있어요.</p> :
        !selected.length ? <p>옮길 사진을 선택해 주세요.</p> : !preview ? <p>변경 내용을 확인하고 있어요.</p> :
        <p aria-live="polite"><strong>{single ? targetLabel : `폴더 ${folders.length}곳`}</strong>
          {remaining ? ` · 나머지 ${remaining}장은 그대로 둬요.` : " · 선택한 사진만 옮겨요."}</p>}
      <button className="talk-primary" disabled={!canCommit || busy || !!failure || !preview || !selected.length}
        onClick={() => void commit()}>{selected.length}장 옮기기</button>
    </footer>}
  </aside>;
}

export function MovementReceipt({ thread, session, onLedger, onRefresh, refreshSeq, renderTurn }: {
  thread: Thread; session: Conversation; onLedger: (batch: string) => void; onRefresh: () => void; refreshSeq: number;
  renderTurn: (verified: boolean, receipt: ReactNode) => ReactNode;
}) {
  const batch = thread.batchId!;
  const [status, setStatus] = useState("");
  const [undoText, setUndoText] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [revision, refresh] = useState(0);
  useEffect(() => {
    let active = true;
    setStatus("");
    void lookup(thread.insightId!, batch).then(receipt => {
      if (active) setStatus(receipt.batch_id === batch ? receipt.status : "UNKNOWN");
    }).catch(() => { if (active) setStatus("UNKNOWN"); });
    return () => { active = false; };
  }, [thread.insightId, batch, revision, refreshSeq]);
  const undo = async () => {
    if (busy || status !== "VERIFIED") return;
    setBusy(true);
    try {
      const result = await dahriApi.undoBatch(batch);
      const ok = result.batch_id === batch && result.status === "ROLLED_BACK" &&
        Number.isInteger(result.restored_count) && result.restored_count > 0 &&
        Array.isArray(result.conflicts) && !result.conflicts.length;
      const resultText = ok ? `${result.restored_count}장을 원래 위치로 돌려놓았어요.` : undefined;
      setUndoText(resultText);
      setStatus(ok ? "ROLLED_BACK" : "NEEDS_REVIEW");
      session.remember(thread.id, { resultText }, batch);
    } catch {
      setStatus("UNKNOWN");
      session.remember(thread.id, { resultText: undefined }, batch);
    } finally {
      setBusy(false);
      onRefresh();
    }
  };
  return renderTurn(!busy && status === "VERIFIED", <div className="receipt" role="status">
    {busy || status === "UNDOING" ? "사진을 원래 위치로 되돌리는 중이에요." :
      status === "VERIFIED" ? thread.resultText || "사진을 옮겼어요." :
      status === "ROLLED_BACK" ? undoText || "처리 기록상 사진은 원래 위치에 있어요." :
      status === "FAILED" ? "사진을 옮기지 못했어요." :
      status === "NEEDS_REVIEW" ? "사진별 처리 결과를 정리 내역에서 확인해 주세요." :
      status === "COMMITTING" ? "승인한 사진을 옮기는 중이에요." :
      !status ? "결과를 확인하고 있어요." : "아직 결과를 확인하지 못했어요."}
    <div className="talk-actions">
      {status === "VERIFIED" && <button disabled={busy} onClick={() => void undo()}>되돌리기</button>}
      {status && !["VERIFIED", "ROLLED_BACK", "FAILED"].includes(status) &&
        <button onClick={() => refresh(n => n + 1)}>결과 다시 확인</button>}
      <button onClick={() => onLedger(batch)}>정리 내역</button>
    </div>
  </div>);
}
