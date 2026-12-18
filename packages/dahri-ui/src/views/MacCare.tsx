import { ChevronRight } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { RestoreCare as SharedRestoreCare } from "../components/RestoreCare";
import { formatBytesSummaryKo } from "../components/steward/Sparkline";
import { dahriApi, DahriApiError } from "../lib/apiClient";
import {
  applyUndoOverlay,
  canUndoCareItem,
  periods,
  ruleFor,
  verifyCareUndo,
} from "../lib/careModel";
import type { Thread } from "../lib/conversation";
import type { CareBoard, CareItem, CareRule } from "../lib/types";
import type { PersonalHomeProps } from "./PersonalHome";

export { periods, ruleFor, verifyCareUndo };

export interface PinnedProposal {
  threadId: string;
  item: CareItem;
  readingId?: string;
  spaceIntent?: boolean;
  openedAt: string;
  checkedAtSeq: number;
  refreshFailed?: boolean;
}

function matchesProjectSelection(row: CareItem, expected?: string[]) {
  if (!expected?.length) return true;
  const actual = row.selected_keys ?? [];
  if (row.status === "done" || row.status === "restored") {
    if (!row.batch_id || row.count !== expected.length) return false;
  } else if (!actual.length && !row.batch_id) {
    return row.status === "review" || row.status === "pending" || row.status === "running";
  }
  return actual.length === expected.length && expected.every(key => actual.includes(key));
}

type NamingOrder = NonNullable<CareItem["naming_order"]>;
const orderLabels = { first: "시각 먼저", last: "이름 먼저", keep: "원래 이름 유지" } as const;

// Match whole requests only. Questions, negations and combined instructions
// must not silently become a new naming preference.
export function requestedOrder(message: string): NamingOrder | undefined {
  const text = message.replace(/\s+/g, "").replace(/[.!]+$/, "")
    .replace(/(?:파일)?이름(?:은|을)?/g, "이름")
    .replace(/(?:촬영|캡처)?(?:시각|시간)(?:은|을)?/g, "시각");
  if (/^이름(?:그대로(?:둬|두세요)?|유지(?:해(?:줘|주세요)?)?|바꾸지(?:마|말아줘|마세요))$/.test(text) ||
      /^원래이름(?:유지|으로)?$/.test(text)) return "keep";
  const order = text.replace(/(?:으로|로)?(?:해|붙여|넣어)?(?:줘|주세요)?$/, "");
  if (/^(?:시각먼저(?:,?이름뒤에?)?|시각(?:이름)?앞에?|이름앞에?시각)$/.test(order)) return "first";
  if (/^(?:이름먼저(?:,?시각뒤에?)?|시각(?:이름)?뒤에?|이름뒤에?시각)$/.test(order)) return "last";
}

export function useMacCare(
  { refreshSeq, careOpenSeq, session, state, scanning, onRefresh, onHistory }: PersonalHomeProps,
  thread: Thread, busy: boolean, setBusy: (value: boolean) => void,
) {
  const [board, setBoard] = useState<CareBoard>();
  const [owner, setOwner] = useState<string | null>();
  const [pinned, setPinned] = useState<PinnedProposal | null>(null);
  const [receipt, setReceipt] = useState<CareItem>();
  const [decidedItems, setDecidedItems] = useState<CareItem[]>([]);
  const [suppressAutoAdvance, setSuppressAutoAdvance] = useState(false);
  const [undoResults, setUndoResults] = useState<Record<string, CareItem>>({});
  const working = useRef(false);
  const [revised, setRevised] = useState<{ id: string; remember: boolean }>();
  const revision = useRef(0);
  const openSeq = useRef(0);
  useEffect(() => {
    const version = revision.current;
    let current = true;
    void dahriApi.getCare().then(value => {
      if (current && version === revision.current) setBoard(Array.isArray(value?.items) ? value : undefined);
    }).catch(() => { if (current && version === revision.current) setBoard(undefined); });
    return () => { current = false; };
  }, [refreshSeq]);

  const activePinned = pinned?.threadId === thread.id ? pinned : null;
  const refreshing = !!activePinned && !receipt && activePinned.item.status === "pending" &&
    activePinned.checkedAtSeq !== refreshSeq;
  const offer = board?.items.find(row => row.id === revised?.id && row.status === "pending") ??
    board?.items.find(row => row.status === "pending" || row.status === "running");
  // A refresh after an undo may still contain the old completed entry.
  const current = (entry: CareItem) => entry.status === "done" && entry.batch_id
    ? undoResults[entry.batch_id] ?? entry : entry;
  const recent = applyUndoOverlay(board?.recent ?? [], undoResults);
  const resolveReceipt = (base: CareItem) => {
    const recentMatch = board?.recent.find(
      row => row.id === base.id && row.kind === base.kind && (row.status === "restored" || row.status === "review") &&
        (base.kind !== "project" || ((!base.batch_id || base.batch_id === row.batch_id) &&
          matchesProjectSelection(row, base.selected_keys))),
    );
    const localUndo = base.batch_id ? undoResults[base.batch_id] : undefined;
    if (recentMatch) {
      if (recentMatch.status === "review" && localUndo?.status === "review" && localUndo.message) {
        return { ...recentMatch, message: recentMatch.message || localUndo.message };
      }
      return recentMatch;
    }
    return current(base);
  };
  const item = activePinned
    ? (receipt && receipt.id === activePinned.item.id
      ? resolveReceipt(receipt)
      : current(activePinned.item))
    : receipt
      ? resolveReceipt(receipt)
      : offer;

  async function openProposal(
    itemId: string,
    options?: { threadId?: string; readingId?: string; spaceIntent?: boolean },
  ): Promise<boolean> {
    if (!itemId) return false;
    const seq = ++openSeq.current;
    const targetThreadId = options?.threadId ?? thread.id;
    try {
      const fetched = await dahriApi.getCareItem(itemId, {
        threadId: targetThreadId,
        readingId: options?.readingId,
      });
      if (seq !== openSeq.current) return false;
      if (!fetched || fetched.id !== itemId || fetched.kind !== "project" ||
          fetched.automatic || fetched.status !== "pending") {
        return false;
      }
      setReceipt(undefined);
      setPinned({
        checkedAtSeq: refreshSeq,
        threadId: targetThreadId,
        item: fetched,
        readingId: options?.readingId,
        spaceIntent: options?.spaceIntent,
        openedAt: new Date().toISOString(),
      });
      setOwner(targetThreadId);
      return true;
    } catch {
      return false;
    }
  }

  // Refresh a pinned proposal by its exact ID only. Never substitute board.items[0].
  useEffect(() => {
    if (!activePinned || !refreshing) return;
    const targetId = activePinned.item.id;
    const targetThreadId = activePinned.threadId;
    const targetReadingId = activePinned.readingId;
    let alive = true;
    void dahriApi.getCareItem(targetId, {
      threadId: targetThreadId,
      readingId: targetReadingId,
    }).then(fresh => {
      if (!alive) return;
      if (!fresh || fresh.id !== targetId || fresh.kind !== activePinned.item.kind) {
        setPinned(prev => prev && prev.item.id === targetId
          ? { ...prev, item: { ...prev.item, status: "review", message: "대상이 달라졌어요. 다시 점검해 주세요." } }
          : prev);
        return;
      }
      setPinned(prev => prev === activePinned
        ? { ...prev, item: fresh, checkedAtSeq: refreshSeq, refreshFailed: false } : prev);
    }).catch(error => {
      if (!alive) return;
      if (error instanceof DahriApiError && (error.status === 404 || error.status === 409)) {
        const msg = error.apiError.message &&
            !error.apiError.message.startsWith("잠시 오류가 생겨") &&
            !error.apiError.message.startsWith("요청을 처리하지 못했어요")
          ? error.apiError.message
          : "대상이 달라졌어요. 다시 점검해 주세요.";
        setPinned(prev => prev && prev.item.id === targetId
          ? { ...prev, item: { ...prev.item, status: "review", message: msg } }
          : prev);
      } else {
        setPinned(prev => prev === activePinned
          ? { ...prev, checkedAtSeq: refreshSeq, refreshFailed: true } : prev);
      }
    });
    return () => { alive = false; };
  }, [refreshSeq, activePinned, refreshing]);

  const open = () => {
    const target = "chat:home";
    if (target !== thread.id) session.open(target);
    setPinned(null);
    setReceipt(undefined);
    setSuppressAutoAdvance(false);
    setOwner(target);
  };
  const showNextOffer = open;
  const close = () => {
    if (activePinned) {
      setPinned(null);
      setReceipt(undefined);
      setOwner(null);
      return;
    }
    setOwner(receipt && receipt.id !== offer?.id ? undefined : null);
    setReceipt(undefined);
  };
  const handledCareOpenSeq = useRef(0);
  useEffect(() => {
    if (!careOpenSeq || careOpenSeq === handledCareOpenSeq.current) return;
    handledCareOpenSeq.current = careOpenSeq;
    const target = "chat:home";
    if (target !== thread.id) session.open(target);
    setReceipt(undefined);
    setSuppressAutoAdvance(false);
    setOwner(target);
  }, [careOpenSeq, thread.id, session]);
  useEffect(() => {
    if (offer && !activePinned && !suppressAutoAdvance && owner === undefined && thread.id === "chat:home" && !thread.draft && !thread.messages.at(-1)?.follow_up &&
        !scanning && session.ready && ["review", "quiet", "news"].includes(state)) {
      setOwner(thread.id);
    }
  }, [offer, activePinned, suppressAutoAdvance, owner, thread, state, session.ready, scanning]);
  const prevOfferOrSuppressRef = useRef<{ offerId?: string; suppress: boolean }>({
    offerId: offer?.id,
    suppress: suppressAutoAdvance,
  });
  useEffect(() => {
    const prev = prevOfferOrSuppressRef.current;
    const changed = prev.offerId !== offer?.id || prev.suppress !== suppressAutoAdvance;
    prevOfferOrSuppressRef.current = { offerId: offer?.id, suppress: suppressAutoAdvance };
    if (changed && owner === null && !receipt && !activePinned && !suppressAutoAdvance) {
      setOwner(undefined);
    }
  }, [offer?.id, suppressAutoAdvance, owner, receipt, activePinned]);

  async function run(action: () => Promise<void>) {
    if (busy || working.current) return;
    working.current = true;
    setBusy(true);
    try { await action(); }
    finally { working.current = false; setBusy(false); }
  }

  // Pin the exact proposal across incoming updates. A lost response can only
  // lead to a lookup, never a second decision or a decision on the next item.
  function decide(choice?: "accept" | "skip", selectedKeys?: string[]) {
    if (choice && (refreshing || activePinned?.refreshFailed)) return;
    if (!item || (item.kind === "project" && choice === "accept" && !selectedKeys?.length)) return;
    const expected = selectedKeys ?? receipt?.selected_keys;
    const pending = expected?.length ? { ...item, selected_keys: expected } : item;
    const scope = activePinned
      ? { threadId: activePinned.threadId, readingId: activePinned.readingId }
      : undefined;
    return run(async () => {
      setReceipt(pending);
      let result: CareItem | undefined;
      let decideError: unknown;
      const matches = (row?: CareItem) => {
        if (!row || row.id !== item.id || row.kind !== item.kind) return false;
        if (row.status === "done" && row.kind !== "installer" && !row.batch_id) return false;
        if (item.kind === "project" && expected?.length) return matchesProjectSelection(row, expected);
        return row.count === item.count;
      };
      if (choice && !receipt && item.status === "pending") {
        try {
          result = await dahriApi.decideCareItem(item.id, choice, scope, selectedKeys);
        } catch (error) {
          decideError = error;
          result = undefined;
        }
      }
      if (!matches(result)) {
        try {
          result = await dahriApi.getCareItem(item.id, scope);
        } catch (error) {
          if (error instanceof DahriApiError && (error.status === 409 || error.status === 404)) {
            const msg = error.apiError.message &&
                !error.apiError.message.startsWith("잠시 오류가 생겨") &&
                !error.apiError.message.startsWith("요청을 처리하지 못했어요")
              ? error.apiError.message
              : "대상이 달라졌어요. 다시 점검해 주세요.";
            setReceipt({ ...item, status: "review", message: msg });
          }
        }
      }
      if (choice) {
        setSuppressAutoAdvance(true);
      }
      if (result && matches(result)) {
        if (result.status === "pending" && decideError instanceof DahriApiError && decideError.status === 409) {
          const msg = decideError.apiError.message &&
              !decideError.apiError.message.startsWith("잠시 오류가 생겨") &&
              !decideError.apiError.message.startsWith("요청을 처리하지 못했어요")
            ? decideError.apiError.message
            : "대상이 달라졌어요. 다시 점검해 주세요.";
          setReceipt({ ...result, status: "review", message: msg });
        } else {
          const stamped =
            result.status !== "pending" && result.status !== "running" && !result.decided_at
              ? { ...result, decided_at: new Date().toISOString() }
              : result;
          setReceipt(expected?.length && (stamped.status === "pending" || stamped.status === "running")
            ? { ...stamped, selected_keys: expected } : stamped);
          if (stamped.status !== "pending" && stamped.status !== "running") {
            setDecidedItems(prev => [stamped, ...prev.filter(row => row.id !== stamped.id)].slice(0, 20));
          }
        }
      } else if (result && expected?.length) {
        setReceipt({ ...pending, message: "선택한 항목과 처리 결과가 일치하지 않아요." });
      }
      onRefresh();
    });
  }

  function revise(order: NamingOrder, remember: boolean) {
    if (receipt || item?.kind !== "screenshots" || !item.can_rename || item.status !== "pending") return;
    return run(async () => {
      const next = await dahriApi.reviseCareItem(item.id, order, remember).catch(() => undefined);
      // A board read started before the revision must not restore the old buttons.
      revision.current++;
      if (!next?.id || next.id === item.id || next.kind !== item.kind || next.count !== item.count ||
          next.status !== "pending" || next.destination !== item.destination || next.naming_order !== order) {
        setReceipt({ ...item, status: "review", message: "바뀐 제안을 확인하지 못했어요. 다시 점검해 주세요." });
        onRefresh();
        return;
      }
      setRevised({ id: next.id, remember });
      setBoard(previous => previous && { ...previous,
        items: previous.items.map(row => row.id === item.id ? next : row) });
    });
  }

  function undo(entry: CareItem) {
    const batch = entry.batch_id;
    if (!batch || !canUndoCareItem(entry)) return;
    void run(async () => {
      let undoError: unknown;
      const result = await dahriApi.undoBatch(batch).catch(error => {
        undoError = error;
        return undefined;
      });
      setUndoResults(previous => ({ ...previous, [batch]: verifyCareUndo(entry, result, undoError) }));
      onRefresh();
    });
  }

  const queuedCount = (board?.items ?? []).filter(
    row => row.status === "pending" && row.id !== receipt?.id && row.id !== activePinned?.item.id,
  ).length;

  return { board, setBoard, offer, item, recent, receipt, decidedItems, undoResults,
    suppressAutoAdvance, queuedCount, showNextOffer,
    busy, decide, revise, run, undo, refreshing,
    pinned: activePinned, isPinned: Boolean(activePinned), openedAt: activePinned?.openedAt ?? null, openProposal,
    revision: revised?.id === item?.id ? revised : undefined,
    onRefresh, onHistory, visible: (Boolean(activePinned) || owner === thread.id) && !!item, open, close };
}

export type Care = ReturnType<typeof useMacCare>;

export function RestoreCare({ care, item, label }: { care: Care; item: CareItem; label?: string }) {
  return (
    <SharedRestoreCare
      item={item}
      busy={care.busy}
      label={label}
      onUndo={care.undo}
      onHistory={care.onHistory}
    />
  );
}

type DecisionProps = { care: Care; manage: () => void };

function Completed({ item, care, manage }: DecisionProps & { item: CareItem }) {
  const [step, setStep] = useState<"done" | "repeat" | "auto" | "once" | "failed">("done");
  const heading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => {
    heading.current?.closest("[data-turn]")?.scrollIntoView?.({ block: "nearest" });
  }, [step]);
  const [days, setDays] = useState<CareRule["days"]>(7);
  const rule = ruleFor(item, care.board?.rules ?? []);
  const justSaved = rule && step === "once";
  const summary = rule && periods[rule.days] + (rule.mode === "auto" ?
    " 조건에 맞는 파일을 옮겨요." : " 확인한 뒤 먼저 물어요.");
  const retired = item.kind === "downloads" || item.kind === "screenshots";
  const canAuto = item.can_auto && item.kind === "files";

  function save(mode: CareRule["mode"]) {
    if (mode === "auto" && (!canAuto || step !== "auto")) return;
    void care.run(async () => {
      const saved = await dahriApi.repeatCareItem(item.id, days, mode).catch(() => undefined);
      const valid = saved?.source_id === item.id && saved.days === days && saved.mode === mode;
      setStep(valid ? "once" : "failed");
      care.onRefresh();
    });
  }

  if (!rule && step === "auto" && canAuto) return <>
    <h2 ref={heading}>{periods[days]} 자동으로 옮길까요?</h2>
    <p>{item.scope_label}</p>
    <div className="cleanup-actions">
      <button className="talk-primary" disabled={care.busy} onClick={() => save("auto")}>자동 정리 시작</button>
      <button disabled={care.busy} onClick={() => setStep("repeat")}>돌아가기</button>
    </div>
  </>;
  if (!rule && step === "repeat") return <>
    <h2 ref={heading}>얼마나 자주 살펴볼까요?</h2>
    <p>{item.scope_label}</p>
    <label className="review-line care-period">
      확인 주기
      <select value={days} disabled={care.busy} onChange={e => setDays(Number(e.target.value) as CareRule["days"])}>
        {Object.entries(periods).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
      </select>
    </label>
    <div className="cleanup-actions">
      <button className="talk-primary" disabled={care.busy} onClick={() => save("ask")}>매번 먼저 묻기</button>
      {canAuto && <button disabled={care.busy} onClick={() => setStep("auto")}>조건이 맞으면 자동 정리</button>}
      <button disabled={care.busy} onClick={() => setStep("once")}>이번만</button>
    </div>
  </>;

  return <>
    <h2 ref={heading}>{justSaved ? summary : item.message}</h2>
    {rule && <p>{justSaved ? item.message : summary}</p>}
    {item.batch_id && item.kind !== "installer" && <div className="talk-actions">
      <RestoreCare item={item} care={care} />
      {rule && <span>복원하면 이 작업의 반복도 중지해요.</span>}
    </div>}
    {!rule && step === "failed" && <p role="alert">반복 설정을 확인하지 못했어요.</p>}
    {retired ? null : !rule && !item.rule_id && step === "done" && !item.automatic ? <>
      <p>다음에도 이렇게 정리할까요?</p>
      <div className="cleanup-actions">
        <button className="talk-primary" disabled={care.busy} onClick={() => setStep("repeat")}>반복 설정</button>
        <button disabled={care.busy} onClick={() => setStep("once")}>이번만</button>
      </div>
    </> : (rule || item.rule_id) ? <div className="talk-actions">
      <button disabled={care.busy} onClick={manage}>반복해서 맡긴 일</button>
    </div> : null}
  </>;
}

function NamingPicker({ item, care, disabled, open, toggle }: {
  item: CareItem; care: Care; disabled: boolean; open: boolean; toggle: () => void;
}) {
  const [remember, setRemember] = useState(false);
  const picker = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (open) picker.current?.scrollIntoView?.({ block: "nearest" });
  }, [open]);
  const label = item.naming_order && item.naming_order !== "keep" ?
    orderLabels[item.naming_order] + " · 변경" : "이름도 정리하기";
  return <div className="care-naming" ref={picker}>
    <button aria-expanded={open} disabled={disabled} onClick={toggle}>
      {open ? "이름 형식 닫기" : label}<ChevronRight aria-hidden="true" size={14} />
    </button>
    {open && <div>
      이번 스크린샷의 이름을 어떻게 할까요?
      {item.naming_order === "keep" && item.name_example && <small>시각 먼저 예시　{item.name_example}</small>}
      <label><input type="checkbox" checked={remember} disabled={disabled}
        onChange={event => setRemember(event.target.checked)} />다음 스크린샷도 이 형식으로 제안</label>
      <div>{(Object.keys(orderLabels) as NamingOrder[]).map(order =>
        <button key={order} disabled={disabled} aria-pressed={order === item.naming_order}
          onClick={() => void care.revise(order, remember)}>{orderLabels[order]}</button>)}</div>
    </div>}
  </div>;
}

function choices(item: CareItem) {
  if (item.kind === "project") return ["옮길 항목 고르기", "지난 정리 결과를 보고 선택을 바꿀 수 있어요."];
  if (item.kind === "installer") return ["응, 휴지통으로 옮겨", "설치 파일만 옮기고 앱은 그대로 둬요."];
  if (item.kind === "screenshots" && item.naming_order) {
    return item.naming_order === "keep"
      ? ["응, 옮겨", `${item.count}장을 원래 이름으로 옮겨요.`]
      : ["응, 이름 바꿔서 옮겨", `${item.count}장을 바뀔 이름으로 옮겨요.`];
  }
  return ["응, 옮겨", `목록에 있는 파일 ${item.count}개를 옮겨요.`];
}

function keepProjectCache(item: CareItem) {
  return item.kind === "project" && item.count > 0 && item.recurring_cache_indices?.length === item.count;
}

function repeatLabel(item: CareItem, index: number) {
  return !keepProjectCache(item) && item.recurring_cache_indices?.includes(index) ? " · 반복해서 쌓임" : "";
}

function ProjectCacheHelp({ item, detail = false }: { item: CareItem; detail?: boolean }) {
  const recurring = item.recurring_cache_indices?.length ?? 0;
  return <>
    {!detail && recurring > 0 && <p className="care-space-note">
      {recurring === item.count
        ? <><strong>이번에는 그대로 두는 게 좋아요.</strong><br />
          비운 뒤 일주일 안에 원래 용량의 90% 이상이 다시 쌓인 적이 최근 30일 동안 두 번 이상이에요.</>
        : `최근 30일 동안 두 번 이상 다시 쌓인 캐시가 ${recurring}개 있어요. 비우기 전에 목록에서 확인해 주세요.`}
    </p>}
    <details className="cleanup-targets care-targets">
      <summary>빌드 캐시가 뭐예요? 비우면 어떻게 되나요?</summary>
      {detail && recurring > 0 && <p>최근 30일 동안 두 번 이상, 옮긴 지 일주일 안에 이전 용량의 90% 이상이 다시 쌓인 캐시는 처음에 선택하지 않아요.</p>}
      <p>빌드 캐시는 다음 빌드에서 같은 작업을 반복하지 않도록 저장해 둔 파일이에요.</p>
      <p>비우면 다음 빌드가 느려질 수 있어요. 패키지를 다시 설치해야 할 수도 있어요.</p>
      <p>따리는 파일을 복원 대기함으로 옮겨요. 대기함을 비우기 전까지는 디스크에 남아요.</p>
    </details>
  </>;
}

function projectHeadingFor(item: CareItem) {
  return item.project_name
    ? `${item.project_name}의 빌드 캐시를 비울까요?`
    : item.title || `${item.label}를 비울까요?`;
}

function ProjectSummary({ item }: { item: CareItem }) {
  return <>
    <div className="care-header-row">
      <h2>{projectHeadingFor(item)}</h2>
      {item.total_bytes != null && <span className="care-size-badge">
        <span>파일 크기</span> <span>{formatBytesSummaryKo(item.total_bytes, "iec")}</span>
      </span>}
    </div>
    {item.explanation && <p>{item.explanation}</p>}
    <p className="care-space-note">복원 대기함으로 옮기므로 바로 여유 공간이 늘지는 않아요.</p>
  </>;
}

function ProjectCare({ item, care, waiting }: { item: CareItem; care: Care; waiting: boolean }) {
  const locked = waiting || care.refreshing || care.pinned?.refreshFailed;
  const targets = item.targets ?? [];
  const [original] = useState(() => new Set(targets.map(t => t.selection_key)));
  const changed = original.size !== targets.length || targets.some(t => !original.has(t.selection_key));
  const allRecurring = targets.every(t => t.recommended === false);
  const [keys, setKeys] = useState(() => targets.filter(t => t.recommended).map(t => t.selection_key));
  const selected = targets.filter(t => keys.includes(t.selection_key));
  const size = selected.reduce((total, t) => total + t.size_bytes, 0);
  const verified = !changed && item.same_volume === true && item.source_location && item.quarantine_location &&
    targets.length > 0 && targets.length === item.count && targets.every(t =>
      t.selection_key && typeof t.recommended === "boolean" && t.size_bytes > 0);

  return <>
    <ProjectSummary item={item} />
    {verified && allRecurring && <p className="care-space-note">모두 금방 다시 쌓여 이번에는 그대로 두는 게 좋아요.</p>}
    {verified ? (
      <fieldset className="care-selection" disabled={locked}>
        <legend className="sr-only">복원 대기함으로 옮길 항목</legend>
        {targets.map(target => {
          const key = target.selection_key;
          const checked = keys.includes(key);
          return <label key={key}>
            <input type="checkbox" checked={checked} onChange={() =>
              setKeys(checked ? keys.filter(k => k !== key) : [...keys, key])} />
            <span>
              <strong>{target.name}</strong>
              {targets.some(other => other !== target && other.name === target.name) && <small>{target.source_path}</small>}
              {!allRecurring && !target.recommended && <small className="care-keep">금방 다시 쌓여 그대로 두는 게 좋아요.</small>}
              {target.last_effect && <small>{target.last_effect.replace(/(\d) ([KMGT]?i?B)\b/g, "$1\u00a0$2")}</small>}
            </span>
            <span className="care-size-badge">{formatBytesSummaryKo(target.size_bytes, "iec")}</span>
          </label>;
        })}
      </fieldset>
    ) : <p role="status" className="care-space-note">
      {changed ? "목록이 달라졌어요. 상세를 닫고 다시 선택해 주세요." : item.same_volume === false
        ? "같은 디스크로 확인되지 않아 비우기를 실행할 수 없어요."
        : "옮길 항목을 확인하지 못했어요. 상세를 닫고 다시 열어 주세요."}
    </p>}
    <details className="cleanup-targets care-targets" open={!verified}>
      <summary>대상 자세히 보기</summary>
      <dl className="care-locations">
        {item.source_location && <div><dt>원래 위치</dt><dd>{item.source_location}</dd></div>}
        {item.quarantine_location && <div><dt>복원 대기함 위치</dt><dd>{item.quarantine_location}</dd></div>}
      </dl>
      <ul tabIndex={0} aria-label="캐시 위치">
        {targets.length ? targets.map(t => <li key={t.source_path}>{t.source_path}</li>)
          : item.details.map((detail, index) => <li key={index}>{detail}</li>)}
      </ul>
    </details>
    <ProjectCacheHelp item={item} detail />
    {care.refreshing ? <p role="status">항목을 다시 확인하고 있어요.</p>
      : care.pinned?.refreshFailed ? <p role="status">목록을 확인하지 못했어요. 상세를 닫고 다시 열어 주세요.</p>
      : verified && <p role="status" aria-live="polite" className="care-selected-size">
      {item.count}개 중 {selected.length}개 선택 · {formatBytesSummaryKo(size, "iec")}
    </p>}
    <div className="cleanup-actions">
      {verified && selected.length > 0 && (
        <button className="talk-primary" disabled={locked} onClick={() => void care.decide("accept", keys)}>
          {selected.length}개 옮기기
        </button>
      )}
      <button className={verified && !selected.length ? "talk-primary" : undefined}
        disabled={locked} onClick={() => void care.decide("skip")}>아니, 그대로 둬</button>
      <button disabled={waiting} onClick={care.close}>상세 닫기</button>
    </div>
  </>;
}

export function MacCare({ care, manage, waiting, onReply }: DecisionProps & { waiting: boolean; onReply: () => void }) {
  const [openFailed, setOpenFailed] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const choicesRef = useRef<HTMLDivElement>(null);
  // A revised preview moves to the latest turn even when status stays pending.
  useLayoutEffect(() => {
    if (care.revision && !choosing)
      choicesRef.current?.closest("[data-turn]")?.scrollIntoView?.({ block: "nearest" });
  }, [care.revision, choosing]);
  const { receipt, busy, decide } = care;
  const item = care.item!;
  const projectDetail = item.kind === "project" && care.isPinned;
  if (item.status === "done") {
    if (item.kind === "project") {
      return <>
        <h2>{item.message}</h2>
        {item.batch_id && item.count >= 1 && <div className="talk-actions">
          <RestoreCare item={item} care={care} />
        </div>}
      </>;
    }
    return <Completed item={item} care={care} manage={manage} />;
  }
  if (receipt || item.status !== "pending") {
    const pending = item.status === "pending" || item.status === "running";
    const result = item.status === "skipped" ? "네, 그대로 두었어요." : item.message;
    return <>
      <h2>{busy ? "처리 결과를 확인하고 있어요." : item.status === "running" ?
        "아직 정리하고 있어요." : pending ? item.message || "처리 결과를 확인하지 못했어요." : result}</h2>
      {!busy && (pending || item.status === "review") && <div className="talk-actions">
        <RestoreCare item={item} care={care} />
        {item.status === "review" && !item.batch_id && <button onClick={manage}>내 Mac 관리</button>}
        {pending && <button onClick={() => void decide()}>작업 결과 확인</button>}
      </div>}
    </>;
  }
  if (projectDetail) return <ProjectCare key={item.id} item={item} care={care} waiting={waiting} />;
  const [approve, effect] = choices(item);
  const options = [
    { key: "A", label: approve, description: effect, act: () => item.kind === "project"
      ? void care.run(async () => { setOpenFailed(!await care.openProposal(item.id)); })
      : void decide("accept") },
    { key: "B", label: "아니, 그대로 둬", description: "이번 제안을 닫아요.", act: () => void decide("skip") },
    { key: "C", label: "직접 물어보기", description: item.can_rename
      ? "추천 이유를 묻거나 이름 형식을 바꿀 수 있어요." : "이번 제안에 대해 물어보세요.", act: onReply },
  ];
  const isProject = item.kind === "project";
  return <>
    {isProject ? (
      <ProjectSummary item={item} />
    ) : (
      <>
        <h2>{item.title}</h2>
        <p>{item.reason}{item.tag_note && <> <span>{item.tag_note}</span></>}</p>
      </>
    )}
    {care.revision?.remember && <small role="status" className="care-example">다음 스크린샷도 이 형식으로 제안해요.</small>}
    {item.name_example && item.naming_order !== "keep" && <small className="care-example">
      예시　<span>{item.name_example}</span>
    </small>}
    <details className="cleanup-targets care-targets" onToggle={event => {
      if (event.currentTarget.open) event.currentTarget.closest("[data-turn]")?.scrollIntoView?.({ block: "nearest" });
    }}>
      <summary><span>{item.label}</span> · 변경 내용</summary>
      {!isProject && item.explanation && item.explanation !== item.reason && <p>{item.explanation}</p>}
      <ul tabIndex={0} aria-label="정리할 항목">{item.details.map((detail, index) => <li key={index}>{detail}{repeatLabel(item, index)}</li>)}</ul>
    </details>
    {isProject && <ProjectCacheHelp item={item} />}
    {item.kind === "screenshots" && item.can_rename && <NamingPicker item={item} care={care}
      disabled={waiting} open={choosing} toggle={() => setChoosing(!choosing)} />}
    {isProject && openFailed && <p role="alert">이 제안을 열지 못했어요. 내 Mac 관리에서 다시 점검해 주세요.</p>}
    <div className="care-choices" ref={choicesRef}>
      {options.map(({ key, label, description, act }) =>
        <button key={key} data-preferred={key === (keepProjectCache(item) ? "B" : "A")}
          aria-label={label} aria-description={description} disabled={waiting || choosing} onClick={act}>
          <span aria-hidden="true">{key}</span>
          <span><b>{label}</b><small>{description}</small></span>
          <ChevronRight aria-hidden="true" size={15} />
        </button>)}
    </div>
  </>;
}
