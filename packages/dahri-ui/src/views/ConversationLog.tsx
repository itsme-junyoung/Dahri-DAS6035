import { Fragment, useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { RestoreCare } from "../components/RestoreCare";
import { dahriApi } from "../lib/apiClient";
import { choiceLabelFor } from "../lib/careModel";
import type { Message } from "../lib/conversation";
import type { CareItem } from "../lib/types";

export { choiceLabelFor };

// Older decisions are read-only. Keep text and drafts in the existing session,
// never in browser storage or in the action ledger.
export function useCareHistory(enabled: boolean, refresh: number, viewport: RefObject<HTMLDivElement | null>) {
  const [items, setItems] = useState<CareItem[]>([]);
  const [before, setBefore] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const loading = useRef(false);
  const paged = useRef(false);
  const follow = useRef(true);
  const lastTop = useRef(0);
  const anchor = useRef<{ element: Element; top: number } | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let active = true;
    void dahriApi.getCareHistory().then(page => {
      if (!active || !Array.isArray(page?.items)) return;
      const ids = new Set(page.items.map(r => r.id));
      setItems(previous => [...page.items, ...previous.filter(r => !ids.has(r.id))]);
      if (!paged.current) setBefore(page.next_before);
      setFailed(false);
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [enabled, refresh]);

  // scrollHeight includes the entering reply's temporary translation.
  // Follow the laid-out content so the last frame never snaps back.
  function contentHeight(node: HTMLElement) {
    return (node.firstElementChild as HTMLElement | null)?.offsetHeight || node.scrollHeight;
  }

  // Keep the tail attached through dock transitions, wrapping and composer
  // growth. A reader who scrolled up owns their position until the next send.
  useLayoutEffect(() => {
    const node = viewport.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (follow.current && !anchor.current) node.scrollTop = contentHeight(node) - node.clientHeight;
    });
    observer.observe(node);
    if (node.firstElementChild) observer.observe(node.firstElementChild);
    return () => observer.disconnect();
  }, [viewport]);

  function rememberPosition(element?: Element | null) {
    if (element) anchor.current = { element, top: element.getBoundingClientRect().top };
  }

  // The 24-message limit can drop two older rows when an answer arrives.
  // The pending question survives that trim with the same key.
  function preserveReadingPosition() {
    if (!follow.current) rememberPosition(viewport.current?.querySelector(".talk-user[data-enter]"));
  }

  async function older() {
    if (loading.current || !enabled) return;
    loading.current = true;
    try {
      const page = await dahriApi.getCareHistory(before || undefined);
      if (!Array.isArray(page?.items)) throw new Error();
      rememberPosition(viewport.current?.querySelector("[data-turn]"));
      setItems(previous => {
        const ids = new Set(previous.map(r => r.id));
        return [...previous, ...page.items.filter(r => !ids.has(r.id))];
      });
      paged.current = true;
      setBefore(page.next_before);
      setFailed(false);
    } catch { setFailed(true); }
    finally { loading.current = false; }
  }

  function onScroll() {
    const node = viewport.current;
    if (!node) return;
    // A scroll event from the previous frame can arrive after the dock has
    // grown again. Only scrolling up should disengage an attached reader.
    const atEnd = contentHeight(node) - node.scrollTop - node.clientHeight < 48;
    if (atEnd || node.scrollTop < lastTop.current) follow.current = atEnd;
    lastTop.current = node.scrollTop;
    if (node.scrollTop < 36 && before && !failed) void older();
  }

  useLayoutEffect(() => {
    if (!anchor.current) return;
    const node = viewport.current;
    const { element, top } = anchor.current;
    if (node?.contains(element)) node.scrollTop += element.getBoundingClientRect().top - top;
    anchor.current = null;
  });
  return { items: enabled ? items : [], onScroll, follow, older, before, failed, preserveReadingPosition };
}

const calendar = new Intl.DateTimeFormat("ko-KR", { month: "long", day: "numeric", weekday: "short" });

function dayLabel(at: number) {
  if (!at) return "이전 대화";
  const date = new Date(at);
  const today = new Date();
  if (today.toDateString() === date.toDateString()) return "오늘";
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  if (yesterday.toDateString() === date.toDateString()) return "어제";
  return (date.getFullYear() === today.getFullYear() ? "" : date.getFullYear() + "년 ") + calendar.format(date);
}

type Turn = { key: string; at: number; mine?: boolean; entering?: boolean; body: ReactNode };
const timeOf = (iso?: string | null) => iso ? Date.parse(iso) || 0 : 0;

interface RecordOptions {
  live?: ReactNode;
  openedAt?: string | null;
  presentedAt?: number;
  fallbackAt?: number;
  onUndo?: (entry: CareItem) => void;
  onHistory?: (batchId: string) => void;
  busy?: boolean;
}

function record(item: CareItem, options: RecordOptions = {}): Turn[] {
  const { live, openedAt, presentedAt, fallbackAt, onUndo, onHistory, busy } = options;
  const at = timeOf(item.updated_at);
  const opened = timeOf(openedAt);
  const turns: Turn[] = [];
  const pending = item.status === "pending" || item.status === "running";
  const summary = item.status === "skipped" ? "네, 그대로 두었어요." : item.message;

  if (!item.automatic && !pending && item.decided_at) {
    const rawDecided = timeOf(item.decided_at) || at;
    // Keep decided question + verbatim choice + receipt atomically grouped at decidedAt.
    // For a live receipt just decided in this session, keep it anchored at or below presentation time.
    const decidedAt = live && presentedAt ? Math.max(rawDecided, presentedAt) : rawDecided;
    turns.push({ key: item.id + "-asked", at: decidedAt - 2, body: <p>{item.title}</p> });
    turns.push({
      key: item.id + "-choice",
      at: decidedAt - 1,
      mine: true,
      body: <p>{choiceLabelFor(item)}</p>,
    });
    if ((item.status === "restored" || item.status === "review") && item.completed_at && item.completed_message) {
      turns.push({
        key: item.id + "-done",
        at: decidedAt,
        body: <p>{item.completed_message}</p>,
      });
      turns.push({
        key: item.id,
        at: Math.max(decidedAt + 1, at),
        body: live ?? (
          <>
            <p>{summary}</p>
            <div className="talk-actions">
              <RestoreCare item={item} busy={busy} onUndo={onUndo} onHistory={onHistory} />
            </div>
          </>
        ),
      });
      return turns;
    }
    turns.push({
      key: item.id,
      at: decidedAt,
      body: live ?? (
        <>
          <p>{summary}</p>
          <div className="talk-actions">
            <RestoreCare item={item} busy={busy} onUndo={onUndo} onHistory={onHistory} />
          </div>
        </>
      ),
    });
    return turns;
  }

  if ((item.status === "restored" || item.status === "review") && item.completed_at && item.completed_message) {
    turns.push({
      key: item.id + "-done",
      at: Math.max(opened, timeOf(item.completed_at)),
      body: <p>{item.automatic && <>{item.label} · </>}{item.completed_message}</p>,
    });
  }

  const prompt = presentedAt || opened || fallbackAt || timeOf(item.proposed_at) || at;
  const liveAt = pending
    ? prompt
    : (presentedAt && live ? Math.max(presentedAt, at) : (opened ? Math.max(opened, at) : at));
  turns.push({
    key: item.id,
    at: liveAt,
    body: live ?? (
      <>
        <p>{item.automatic && <>{item.label} · </>}{summary}</p>
        <div className="talk-actions">
          <RestoreCare item={item} busy={busy} onUndo={onUndo} onHistory={onHistory} />
        </div>
      </>
    ),
  });
  return turns;
}

export function ConversationLog({
  messages,
  sentAt,
  history,
  current,
  currentOpenedAt,
  presentedAtByItemId,
  onUndo,
  onHistory,
  busy,
  renderMessage,
  children,
}: {
  messages: Message[];
  sentAt?: string;
  history: CareItem[];
  current?: CareItem;
  currentOpenedAt?: string | null;
  presentedAtByItemId?: Record<string, number>;
  onUndo?: (entry: CareItem) => void;
  onHistory?: (batchId: string) => void;
  busy?: boolean;
  renderMessage: (message: Message) => ReactNode;
  children?: ReactNode;
}) {
  const turns: Turn[] = history
    .filter(row => row.id !== current?.id)
    .reverse()
    .flatMap(row => record(row, { onUndo, onHistory, busy }));
  messages.forEach((message, i) =>
    turns.push({
      key: `chat-${message.role}-${message.sentAt ?? i}`,
      entering: !!sentAt && (message.sentAt === sentAt ||
        (message.role === "assistant" && messages[i - 1]?.sentAt === sentAt)),
      at: timeOf(message.sentAt),
      mine: message.role === "user",
      body: renderMessage(message),
    }),
  );
  if (current) {
    const latestOtherAt = turns.reduce((max, row) => Math.max(max, row.at), 0);
    const storedPresented = presentedAtByItemId?.[current.id];
    const presentedAt =
      typeof storedPresented === "number" && storedPresented > 0
        ? storedPresented
        : undefined;
    turns.push(
      ...record(current, {
        live: children,
        openedAt: currentOpenedAt,
        presentedAt,
        fallbackAt: latestOtherAt ? latestOtherAt + 1 : undefined,
        onUndo,
        onHistory,
        busy,
      }),
    );
  }
  turns.sort((a, b) => a.at - b.at);
  let last = "";
  return <>{turns.map(row => {
    const date = dayLabel(row.at);
    const separator = date !== last;
    last = date;
    const timestamp = row.at ? new Date(row.at) : null;
    return <Fragment key={row.key}>
      {separator && <time className="chat-day" dateTime={timestamp?.toISOString()}>{date}</time>}
      <div data-turn={row.key} data-enter={row.entering || undefined} className={row.mine ? "talk-user" : "chat-bubble"}
        title={timestamp?.toLocaleString("ko-KR")}>{row.body}</div>
    </Fragment>;
  })}</>;
}
