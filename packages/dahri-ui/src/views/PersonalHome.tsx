import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ArrowUp, ChevronLeft, ChevronRight, FileText, History, Paperclip, ScanSearch, Square, SquarePen } from "lucide-react";
import { DahriMascot, type DahriMascotState } from "../components/DahriMascot";
import { ChatSetup } from "../components/ChatSetup";
import { ThinkingIndicator } from "../components/ThinkingIndicator";
import type { SettingsTab } from "../components/SettingsDialog";
import { dahriApi } from "../lib/apiClient";
import { applyUndoOverlay } from "../lib/careModel";
import { ask, isScreenshots, newThread, type Conversation, type Hit, type Message, type Thread } from "../lib/conversation";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import { CANONICAL_DEST_META, type CanonicalDestId, type CleanupSubTab, type InboxBatchSummary, type ManagedRootStatus,
  type NotifyFn, type PersonalReviewResponse, type StewardInsightItem, type StewardStatusResponse, type StorageSection, type StorageTab } from "../lib/types";
import { HomeStorage } from "./HomeStorage";
import { HomeGlance, HomeRequests, isCache, requestFor } from "./HomeRequests";
import { MacCare, requestedOrder, useMacCare, type Care } from "./MacCare";
import { ConversationLog, useCareHistory } from "./ConversationLog";
import { useStorageDecision } from "./PreparedCleanup";
import { DeviceChoices } from "./DeviceChoices";
import { DirectReview } from "./DirectReview";
import { InsightEvidence, InsightSummary } from "./InsightEvidence";
import { ConversationMenu } from "./ConversationMenu";
import { MovementReceipt, PhotoImage, PhotoReview, withMetadata, type PhotoMove } from "./PhotoReview";
import "./PersonalHome.css";

export type HomeState = "loading" | "review" | "news" | "error" | "welcome" | "quiet";
export interface PersonalHomeProps {
  session: Conversation;
  state: HomeState;
  stewardStatus: StewardStatusResponse | null;
  stewardStatusError: string;
  count: number;
  sampleCount: number;
  scanning: boolean;
  inbox: InboxBatchSummary[];
  roots: ManagedRootStatus[];
  destinations: Record<string, string>;
  refreshSeq: number;
  careOpenSeq?: number;
  showPhotos: boolean;
  onBusyChange?: (busy: boolean) => void;
  onChanged: () => void;
  onRefresh: () => void;
  onPrimary: () => void;
  onNews: (insightId?: string) => void;
  onSearch: () => void;
  onOpenSettings: (tab?: SettingsTab) => void;
  settingsOpen?: boolean;
  onHistory: (batchId?: string) => void;
  onInbox: (planId?: string) => void;
  onSample: () => Promise<void>;
  onSkip: () => void;
  onNotify: NotifyFn;
  onOpenStorageTab?: (tab: StorageTab, subtab?: CleanupSubTab, section?: StorageSection) => void;
}

function matchDestination(name: string, destinations: Record<string, string>) {
  const normalize = (text: string) => text.normalize("NFC").replace(/\s+/g, "").toLowerCase();
  const matches = Object.entries(destinations).filter(([key, path]) => {
    if (!path || !Object.hasOwn(CANONICAL_DEST_META, key)) return false;
    const label = CANONICAL_DEST_META[key as CanonicalDestId]?.labelKo;
    const folder = path.replace(/\/+$/, "").split("/").at(-1);
    return [label, folder, key === "courses" && "수업 자료"]
      .some(alias => alias && normalize(alias) === normalize(name));
  });
  return matches.length === 1 ? matches[0][0] : undefined;
}

function Assistant({ children, state, summary }: { children: ReactNode; state?: DahriMascotState; summary?: boolean }) {
  if (summary) return <div className="talk-summary">
    <DahriMascot size={48} state={state} />{children}
  </div>;
  return <div className="talk-turn">
    <DahriMascot size={32} state={state} />
    <div><strong>따리</strong>{children}</div>
  </div>;
}

function SearchHits({ hits, onWhy, disabled }: { hits: Hit[]; onWhy: (id: string) => void; disabled: boolean }) {
  const [expanded, setExpanded] = useState(false);
  return <div className="talk-hits">
    {hits.slice(0, expanded ? hits.length : 3).map(hit => <div key={hit.file_id}>
      <FileText size={17} /><span>{hit.basename_nfc}<small>{hit.path}</small></span>
      <button disabled={disabled} onClick={() => onWhy(hit.file_id)}>찾은 이유</button>
    </div>)}
    {hits.length > 3 && <button onClick={() => setExpanded(!expanded)}>
      {expanded ? "접기" : `${hits.length - 3}개 더 보기`}</button>}
  </div>;
}

function inspect(item: StewardInsightItem, { onChanged, onNotify }: PersonalHomeProps) {
  if (item.is_synthetic || !["new", "queued", "notified"].includes(item.status)) return;
  void dahriApi.applyStewardInsightAction(item.id, { action: "inspect" }).then(onChanged)
    .catch(() => onNotify("읽음 상태를 저장하지 못했어요.", "pending"));
}

function slideFrom(element: Element | null, offset: number) {
  if (!offset || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
  element?.animate?.(
    [{ transform: `translateY(${offset}px)` }, { transform: "none" }],
    { duration: 200, easing: "cubic-bezier(0.25, 0.75, 0.25, 1)" },
  );
}

export function PersonalHome(props: PersonalHomeProps) {
  const { session, state, refreshSeq, onNews, onChanged, onOpenSettings, onBusyChange } = props;
  const [chatsOpen, setChatsOpen] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [active, setActive] = useState<StewardInsightItem[]>([]);
  const [newsFailed, setNewsFailed] = useState<boolean>();
  const thread = session.active ?? newThread("chat:home", "따리");
  const origin = useRef<{ id: string; title: string; target: string } | null>(null);
  const emptyChat = !thread.insightId && !thread.messages.length;
  const care = useMacCare(props, thread, committing, setCommitting);
  const showCare = !thread.insightId && care.visible;
  const requests = active.filter(row => !care.board?.items.some(item => item.insight_id === row.id) &&
    !care.board?.suppressed_insight_ids?.includes(row.id));

  useEffect(() => {
    onBusyChange?.(committing);
    return () => onBusyChange?.(false);
  }, [committing, onBusyChange]);

  useEffect(() => {
    let mounted = true;
    void dahriApi.listStewardInsights({ bucket: "active", limit: 20 }).then(list => {
      if (mounted) { setActive(list); setNewsFailed(false); }
    }).catch(() => { if (mounted) { setActive([]); setNewsFailed(true); } });
    return () => { mounted = false; };
  }, [refreshSeq]);
  const urgent = active.find(row => row.severity === "urgent" && !row.is_synthetic);
  useEffect(() => {
    const close = () => { if (!committing) { setChatsOpen(false); onChanged(); } };
    window.addEventListener("popstate", close);
    return () => window.removeEventListener("popstate", close);
  }, [onChanged, committing]);
  useEffect(() => {
    if (session.settings && !committing) {
      onOpenSettings("general");
      session.open(thread.id);
    }
  }, [session.settings, session.open, thread.id, committing, onOpenSettings]);
  const select = (item: StewardInsightItem) => {
    setChatsOpen(false);
    inspect(item, props);
    if (!requestFor(item)) {
      onNews(item.id);
      return;
    }
    if (item.id !== thread.insightId) {
      origin.current = { id: thread.id, title: thread.title, target: item.id };
    }
    session.showInsight(item, isScreenshots(item));
  };
  const back = () => {
    if (committing) return;
    if (showCare) return care.close();
    const from = origin.current?.target === thread.insightId ? origin.current : null;
    origin.current = null;
    if (from) session.open(from.id, { title: from.title });
    else if (session.threads.some(t => t.id === "chat:home")) session.open("chat:home");
    else session.open("chat:" + crypto.randomUUID());
    setChatsOpen(false);
  };
  const backRef = useRef(back);
  backRef.current = back;
  useEffect(() => {
    if (origin.current?.target !== thread.insightId) origin.current = null;
    if ((!thread.insightId && !showCare) || chatsOpen) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented && !event.isComposing &&
          !(event.target instanceof HTMLSelectElement) &&
          !document.querySelector('[aria-modal="true"], .dahri-shell[data-logs="open"]')) backRef.current();
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [thread.insightId, chatsOpen, showCare]);
  return <div className="personal-home" data-testid="personal-home" aria-busy={committing}>
    <header className="talk-header">
      <div>
        {(thread.insightId || showCare) && <button className="talk-icon" aria-label="뒤로" disabled={committing}
          onClick={back}><ChevronLeft /></button>}
        <button className="talk-icon" data-menu aria-label="대화 목록" title="대화 목록" disabled={committing}
          aria-expanded={chatsOpen} onClick={() => setChatsOpen(open => !open)}><History /></button>
        {!showCare && <button className="talk-icon" aria-label="새 대화" title="새 대화" disabled={committing}
          onClick={() => { setChatsOpen(false); session.open("chat:" + crypto.randomUUID()); }}><SquarePen /></button>}
      </div>
      {emptyChat && !showCare ? <span aria-hidden="true" /> : thread.id === "chat:home" ? <strong className="chat-profile">
        <DahriMascot size={28} interactive={false} />따리
      </strong> : <strong>{thread.insightId ? "따리" : thread.title}</strong>}
      <div>
        {emptyChat && !showCare && !committing && state === "quiet" && !props.scanning &&
          <button className="talk-icon" aria-label="새 파일 찾기" title="새 파일 찾기"
            data-testid="home-scan-button" onClick={props.onPrimary}><ScanSearch /></button>}
      </div>
      {chatsOpen && <ConversationMenu session={session} care={care} onClose={() => setChatsOpen(false)} />}
    </header>
    {session.offline && <div className="talk-warning" role="alert">메뉴 막대와 연결이 끊겼어요.{" "}
      <button disabled={committing} onClick={() => void session.retry()}>다시 연결</button></div>}
    {newsFailed && state !== "error" && <div className="talk-warning">알림을 확인하지 못했어요.{" "}
      <button onClick={onChanged}>다시 확인</button></div>}
    {urgent && urgent.id !== thread.insightId && <div className="talk-warning" role="alert">
      <button disabled={committing} onClick={() => select(urgent)}>긴급 · {urgent.title_ko}</button>
    </div>}
    <ConversationBody {...props} key={thread.id}
      thread={thread} committing={committing} setCommitting={setCommitting}
      noPendingRequests={newsFailed === false && !active.length && !!care.board && !care.offer}
      items={requests} care={care} select={select} back={back} />
  </div>;
}

type BodyProps = PersonalHomeProps & {
  thread: Thread;
  care: Care;
  noPendingRequests: boolean;
  items: StewardInsightItem[];
  select: (item: StewardInsightItem) => void;
  back: () => void;
  committing: boolean;
  setCommitting: (value: boolean) => void;
};
function ConversationBody(props: BodyProps) {
  const { thread, session, refreshSeq, inbox, onChanged, onRefresh, onNotify, committing, setCommitting,
    state, scanning, onPrimary, showPhotos, onHistory, onInbox, onNews, onOpenSettings } = props;
  const [item, setItem] = useState<StewardInsightItem>();
  const [review, setReview] = useState<PersonalReviewResponse>();
  // The shared lock also covers snoozing. Only a matching move request changes the pose.
  const [photoMove, setPhotoMove] = useState<PhotoMove>();
  const movePhase = photoMove?.batch === thread.batchId ? photoMove?.phase : undefined;
  const [loading, setLoading] = useState(!!thread.insightId);
  const [failed, setFailed] = useState(false);
  const [waiting, setWaiting] = useState<Message>();
  const [lastSentAt, setLastSentAt] = useState<string>();
  const questionTop = useRef<number | undefined>(undefined);
  const landingComposerTop = useRef<number | undefined>(undefined);
  const [problem, setProblem] = useState("");
  const [retryDraft, setRetryDraft] = useState(false);
  const sendLabel = retryDraft ? "다시 보내기" : "보내기";
  const [seeding, setSeeding] = useState(false);
  const [setupBusy, setSetupBusy] = useState(false);
  const last = thread.messages.at(-1);
  const request = useRef<AbortController | null>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const id = thread.insightId;
  const [direct, setDirect] = useState(false);
  const patch = (changes: Partial<Thread>) => session.open(thread.id, changes);
  useEffect(() => {
    if (!id) return;
    let active = true;
    setLoading(true);
    setFailed(false);
    setReview(undefined);
    void dahriApi.listStewardInsights({ id }).then(async rows => {
      const found = rows.find(row => row.id === id);
      if (!active) return;
      if (!found) throw new Error("missing insight");
      setItem(found);
      const data = found.kind === "personal_suggestion" && requestFor(found) && !isCache(found)
        ? await dahriApi.getStewardPersonalReview(id) : undefined;
      if (active) { setReview(data); setFailed(false); }
    }).catch(() => {
      if (active) { setFailed(true); setItem(undefined); setReview(undefined); }
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [id, refreshSeq]);
  const screenshots = !!item && isScreenshots(item);
  const evidence = item && !screenshots && requestFor(item) && !loading && !failed;
  const photos = screenshots ? withMetadata(review?.items ?? [], inbox) : [];
  const eligible = photos.filter(row => row.eligible);
  const displayed = eligible.map(row => row.key);
  const selected = displayed.filter(key => !thread.selectedKeys || thread.selectedKeys.includes(key));
  const staleOrder = !!thread.displayedKeys && JSON.stringify(thread.displayedKeys) !== JSON.stringify(displayed);
  const reviewing = thread.review && !!id && (!item || (screenshots && !!requestFor(item)));
  const history = useCareHistory(thread.id === "chat:home" && !!props.care.board, refreshSeq, viewport);
  const mergedHistory = (() => {
    const seen = new Set<string>();
    const combined = [...history.items, ...props.care.decidedItems].filter(row => {
      if (seen.has(row.id)) return false;
      seen.add(row.id);
      return true;
    });
    return applyUndoOverlay(combined, props.care.undoResults);
  })();
  const home = !id && !thread.messages.length && !waiting && !mergedHistory.length;
  const start = home && !props.care.visible && state === "welcome" && thread.id === "chat:home";
  const hasFolder = props.roots.some(root => root.exists);
  const showCare = !id && props.care.visible && !direct;
  const offer = showCare && !props.care.receipt && props.care.item?.status === "pending" ? props.care.item : undefined;

  // Record monotonic bottom-of-thread presentation time for every newly visible offer.
  useEffect(() => {
    if (!showCare || !offer || !session.ready) return;
    if (session.presentedAtByItemId[offer.id]) return;
    const latestMessageAt = thread.messages.reduce(
      (max, msg) => Math.max(max, msg.sentAt ? Date.parse(msg.sentAt) || 0 : 0),
      0,
    );
    const latestHistoryAt = mergedHistory.reduce(
      (max, row) => Math.max(max, Date.parse(row.decided_at || row.updated_at || "") || 0),
      0,
    );
    session.markPresented(offer.id, Math.max(latestMessageAt, latestHistoryAt));
  }, [showCare, offer?.id, session.ready, session.presentedAtByItemId, session.markPresented, thread.messages, mergedHistory]);
  // ConversationBody is keyed by thread. Keep this draft local so it cannot
  // become a regular chat message or be handed off to the next offer.
  const [reply, setReply] = useState<{ id: string; draft: string }>();
  const replying = !!reply && reply.id === offer?.id;
  const draft = replying ? reply.draft : thread.draft;
  const tooLong = [...draft].length > 2000;
  useEffect(() => {
    if (reply && !replying) setReply(undefined);
  }, [reply, replying]);
  const cancelReply = () => {
    setReply(undefined);
    input.current?.focus();
  };
  const openProposal = async (proposalId: string, reading?: Message["reading"]) => {
    const ok = await props.care.openProposal(proposalId, {
      threadId: thread.id,
      readingId: reading?.id,
      spaceIntent: Boolean(reading?.space_intent),
    });
    if (ok) patch({ careItemId: proposalId, careDetailOpen: false });
    return ok;
  };
  const openProposalRef = useRef(props.care.openProposal);
  openProposalRef.current = props.care.openProposal;
  const patchRef = useRef(patch);
  patchRef.current = patch;
  const handoffKeyRef = useRef("");
  useEffect(() => {
    if (!session.ready || id || !thread.careDetailOpen || !thread.careItemId) return;
    const key = `${thread.id}:${thread.careItemId}:${session.generation}`;
    if (handoffKeyRef.current === key) return;
    handoffKeyRef.current = key;
    const targetId = thread.careItemId;
    const matchingReading = [...thread.messages].reverse().find(m => m.reading?.proposal_id === targetId)?.reading;
    patchRef.current({ careDetailOpen: false });
    void openProposalRef.current(targetId, {
      threadId: thread.id,
      readingId: matchingReading?.id,
      spaceIntent: Boolean(matchingReading?.space_intent),
    }).then(ok => {
      if (!ok) setProblem("이 제안을 확인할 수 없어요. 저장 공간을 다시 측정해 주세요.");
    });
  }, [session.ready, session.generation, id, thread.id, thread.careDetailOpen, thread.careItemId, thread.messages]);
  const landing = home && !showCare && !direct && !start && state !== "loading" && state !== "error";
  // On first send the composer leaves the centered welcome layout. Move
  // the column as one so the composer never sweeps across the first reply.
  useLayoutEffect(() => {
    const top = landingComposerTop.current;
    landingComposerTop.current = undefined;
    const form = input.current?.form;
    if (!landing && form && top !== undefined) {
      slideFrom(form.closest(".talk-column"), top - form.getBoundingClientRect().top);
    }
  }, [landing, lastSentAt]);
  const glance = landing && session.ready && !session.offline && !scanning;
  const lock = committing || !session.ready || loading;
  const { decision, result } = useStorageDecision(item, lock || !!waiting || session.offline, props);
  const canDefer = item?.kind === "personal_suggestion" && item.severity !== "urgent" && !item.is_synthetic &&
    !["acted", "dismissed"].includes(item.status) && !failed;
  const snoozed = item?.status === "snoozed";
  const selection = JSON.stringify([thread.displayedKeys, thread.selectedKeys, thread.destination, thread.review,
    thread.keepOriginalName, thread.batchId, reviewing && displayed]);
  useEffect(() => {
    if (thread.id.startsWith("chat:") && (thread.messages.length || thread.id !== "chat:home")) input.current?.focus();
  }, [thread.id]);
  useLayoutEffect(() => {
    const node = viewport.current;
    const top = questionTop.current;
    questionTop.current = undefined;
    if (!node || !history.follow.current) return;
    node.scrollTop = node.scrollHeight;
    // Keep the question in place as the reply and follow-up buttons enter.
    // Bound the travel for replies longer than the viewport.
    if (top !== undefined) {
      const question = node.querySelector(".talk-user[data-enter]");
      if (question) slideFrom(question.closest(".talk-flow"), Math.min(160, Math.max(0, top - question.getBoundingClientRect().top)));
    }
  }, [thread.messages.length, waiting, thread.batchId, showCare, props.care.item?.status, history.items.length]);
  useEffect(() => {
    setWaiting(undefined);
    setProblem("");
    setRetryDraft(false);
    setReply(undefined);
    return () => { request.current?.abort(); request.current = null; };
  }, [selection, session.generation]);
  const defer = async () => {
    if (!item || !canDefer || lock) return;
    setCommitting(true);
    try {
      const updated = await dahriApi.applyStewardInsightAction(item.id, { action: snoozed ? "unsnooze" : "snooze" });
      setItem(updated);
      onChanged();
      return true;
    } catch (err) {
      onNotify(formatApiErrorKo(err).title, "blocked");
      return false;
    } finally { setCommitting(false); }
  };
  const send = async (message: string, fileId?: string) => {
    const text = message.trim();
    if (!text || lock || request.current || [...message].length > 2000) return;
    setRetryDraft(false);
    history.follow.current = true;
    const sentAt = new Date().toISOString();
    if (landing) landingComposerTop.current = input.current?.form?.getBoundingClientRect().top;
    setLastSentAt(sentAt);
    const append = (answer: string, hits?: Hit[], result?: Pick<Message, "reading" | "follow_up">) => {
      const pair: Message[] = [{ role: "user", text, sentAt },
        { role: "assistant", text: answer, hits, sentAt: new Date().toISOString(),
          reading: result?.reading ?? undefined, follow_up: result?.follow_up ?? undefined }];
      return [...thread.messages, ...pair].slice(-24);
    };
    if (reply && (!replying || fileId)) return;
    if (offer && !fileId && !props.care.isPinned) {
      const ongoing = /^(앞으로는?|다음부터는?)\s*(?:스크린샷(?:은|의)?\s*)?/.exec(text);
      const order = replying && offer.kind === "screenshots" && offer.can_rename &&
        requestedOrder(ongoing ? text.slice(ongoing[0].length) : text);
      if (order) {
        setProblem("");
        setReply(undefined);
        const message: Message = { role: "user", text, sentAt };
        patch({ messages: [...thread.messages, message].slice(-24) });
        await props.care.revise(order, !!ongoing);
        return;
      }
    }
    if (!id && !fileId && /^(?:파일\s*)?직접\s*정리(?:해\s*줘|하기)?[.!]?$/.test(text)) {
      setProblem("");
      setDirect(true);
      patch({ draft: "", messages: append("폴더와 파일을 골라 주세요. 정리할 내용을 먼저 보여 드릴게요.") });
      return;
    }
    const folder = reviewing && review && /^이번엔\s+(.+?)(?:으)?로[.!]?$/.exec(text);
    if (folder) {
      const destination = matchDestination(folder[1], props.destinations);
      if (!selected.length || !destination) {
        setProblem(!selected.length ? "먼저 옮길 사진을 골라 주세요." :
          "옮길 곳을 바꾸지 않았어요. 폴더 목록에서 직접 골라 주세요.");
        return;
      }
      // Only the existing preview path may resolve a registered key to a file target.
      setProblem("");
      const label = props.destinations[destination].split("/").filter(Boolean).at(-1);
      patch({ destination, selectedKeys: selected, draft: "",
        messages: append(`선택한 ${selected.length}장의 목적지를 ‘${label}’로 바꿨어요. 아직 옮기지 않았어요.`) });
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setProblem("");
    setWaiting({ role: "user", text, sentAt });
    const timeout = window.setTimeout(() => controller.abort(), 70000);
    try {
      const boundCareId = offer?.id ?? props.care.pinned?.item.id ?? thread.careItemId ?? undefined;
      const context = boundCareId && boundCareId !== thread.careItemId
        ? { ...thread, careItemId: boundCareId }
        : thread;
      const answer = await ask(staleOrder ? { ...context, displayedKeys: [] } : context, text, controller.signal, fileId);
      if (request.current !== controller || controller.signal.aborted) return;
      if (answer.kind === "unavailable") {
        setProblem(answer.text);
        setRetryDraft(!fileId);
        return;
      }
      const changes: Partial<Thread> = {};
      const requestedProposalId = answer.proposal_id || undefined;
      if (!requestedProposalId && (answer.reading || answer.follow_up === "device")) props.care.close();
      if (requestedProposalId) {
        changes.careItemId = requestedProposalId;
      } else if (answer.reading?.proposal_id) {
        changes.careItemId = answer.reading.proposal_id;
      }
      if (answer.kind === "settings") onOpenSettings("general");
      if (answer.kind === "snooze") {
        if (!canDefer || snoozed || !await defer() || request.current !== controller) return;
        answer.text = "이 저장 공간 알림을 하루 미뤘어요.";
      }
      // Search results introduce a different list. Reconfirm photo numbers before reusing them.
      if (answer.kind === "search" && thread.displayedKeys) changes.displayedKeys = [];
      if (answer.kind === "selection" && answer.selected_keys && screenshots) {
        if (staleOrder || answer.selected_keys.some(key => !displayed.includes(key))) {
          setProblem("사진 목록이 바뀌었어요. 검토에서 다시 골라 주세요.");
          return;
        }
        changes.selectedKeys = answer.selected_keys;
        changes.keepOriginalName = answer.keep_original_name ?? thread.keepOriginalName;
      }
      if (answer.kind === "review") {
        if (item && isScreenshots(item)) {
          changes.review = true;
          inspect(item, props);
        } else answer.text = "사이드바의 ‘알림’에서 옮길 사진을 먼저 골라 주세요.";
      }
      if (!id && !thread.messages.length) changes.title = text.slice(0, 32);
      if (replying && reply) setReply({ ...reply, draft: "" });
      if (history.follow.current) {
        questionTop.current = viewport.current?.querySelector(".talk-user[data-enter]")?.getBoundingClientRect().top;
      }
      history.preserveReadingPosition();
      patch({ ...changes, resultText: undefined, draft: (fileId || replying) ? thread.draft : "", messages: append(answer.text, answer.hits, answer) });
      if (requestedProposalId) {
        const reading = answer.reading ?? last?.reading;
        const readingForProposal = reading?.proposal_id === requestedProposalId ? reading : undefined;
        void props.care.openProposal(requestedProposalId, {
          threadId: thread.id,
          readingId: readingForProposal?.id,
          spaceIntent: Boolean(readingForProposal?.space_intent),
        });
      }
    } catch {
      if (request.current === controller) {
        setProblem("따리에 연결할 수 없어요. 잠시 후 다시 보내 주세요.");
        setRetryDraft(!fileId);
      }
    } finally {
      window.clearTimeout(timeout);
      if (request.current === controller) {
        request.current = null;
        setWaiting(undefined);
      }
    }
  };
  const choices = !id && !direct && (landing || (last?.follow_up && (!showCare ||
    (props.care.isPinned && props.care.item?.status === "pending" && !props.care.receipt)))) &&
    <DeviceChoices key={last?.reading?.id ?? last?.sentAt ?? thread.id} composing={!!waiting || !!draft || lock}
      detailOpen={showCare && props.care.pinned?.item.id === last?.reading?.proposal_id}
      message={last} ask={text => void send(text)} onOpenProposal={openProposal}
      settings={() => onOpenSettings("governance")} files={() => setDirect(true)} search={props.onSearch}
      onOpenStorageTab={props.onOpenStorageTab} />;
  return <main id="dahri-main" tabIndex={-1} aria-label="따리 홈" className="talk-main">
    <section className={landing ? "talk-column talk-landing" : "talk-column"} aria-label="대화">
      {!id && !direct && !start && state !== "loading" &&
        <HomeStorage compact={!landing} disabled={lock || scanning || !!waiting} setBusy={setCommitting}
          refreshSeq={refreshSeq} onHistory={onHistory} onOpenStorageTab={props.onOpenStorageTab} />}
      <div className="talk-scroll" ref={viewport} onScroll={history.onScroll}>
        <div className={id || (home && !showCare) ? "talk-flow" : "talk-flow messenger"} role="log">
          {(history.before || history.failed) && <button className="older-talk"
            onClick={() => void history.older()}>{history.failed ? "이전 기록 다시 불러오기" : "이전 기록 보기"}</button>}
          {home && !showCare && <div className="talk-intro">
            <DahriMascot size={64} interactive={false} state={scanning || state === "loading" ? "thinking" : "idle"} />
            {glance ? <HomeGlance {...props} /> : <h1>{scanning ? "새 파일을 찾고 있어요" : start ? "대화 준비" :
              state === "loading" ? "확인할 일을 살펴보고 있어요" :
              state === "error" ? "홈을 불러오지 못했어요" : "무엇을 도와드릴까요?"}</h1>}
            {start && <>
              <ChatSetup key={session.generation} welcome busy={setupBusy || seeding || committing}
                settingsOpen={Boolean(props.settingsOpen)} setBusy={setSetupBusy}
                onReady={() => { props.onSkip(); window.requestAnimationFrame(() => input.current?.focus()); }} />
              {!direct && <>
                <p>대화 없이도 파일부터 살펴볼 수 있어요.</p>
                <div className="talk-actions">
                  <button disabled={seeding || scanning}
                    onClick={hasFolder ? () => setDirect(true) : () => onOpenSettings("governance")}>{hasFolder ? "폴더 선택" : "폴더 연결"}</button>
                  <button disabled={seeding} onClick={async () => {
                    setSeeding(true);
                    await props.onSample();
                    setSeeding(false);
                  }}>{seeding ? "샘플 준비 중…" : "샘플로 둘러보기"}</button>
                  <button disabled={seeding || setupBusy} onClick={props.onSkip}>건너뛰기</button>
                </div>
              </>}
            </>}
            {state === "error" && <div className="talk-actions"><button onClick={onPrimary}>다시 불러오기</button></div>}
          </div>}
          {result && <Assistant summary>{result}</Assistant>}
          {id && !result && loading && <Assistant state="thinking"><p>알림을 확인하고 있어요.</p></Assistant>}
          {id && !result && failed && <p role="alert">최신 자료를 불러오지 못했어요. <button onClick={onRefresh}>다시 확인</button></p>}
          {item && !result && !loading && !(thread.batchId && !photos.length) &&
            <Assistant summary state={movePhase === "moving" ? "munching" : "idle"}>
            {isScreenshots(item) && review?.items.length ?
              <><h2>{eligible.length ? `스크린샷 ${photos.length}장 중 어떤 사진을 옮길까요?` :
                "정리할 파일에서 계획을 확인해 주세요."}</h2>
                {reviewing && !!eligible.length && <p>남겨 둘 사진은 선택을 해제해 주세요.</p>}</> :
              evidence ? <>
                {!isCache(item) && <InsightSummary item={item} review={review} />}
                {decision}
                {isCache(item) && !decision && <h2>{item.title_ko}</h2>}
              </> :
                <><h2>{item.title_ko}</h2><p>{review?.reason_ko || item.body_ko}</p></>}
            {!reviewing && !failed && isScreenshots(item) && !!photos.length &&
              <button className="talk-preview" disabled={lock} onClick={() => {
                inspect(item, props);
                patch({ review: true });
              }}>
                <span className="photo-fan" aria-hidden="true">
                  {photos.slice(0, 3).map(photo => <span key={photo.key}><PhotoImage item={photo} visible={showPhotos} /></span>)}
                </span>
                {selected.length ? `${selected.length}장 확인` : "사진 확인"} <ChevronRight size={16} />
              </button>}
            <div className="talk-actions">
              {!evidence && !isScreenshots(item) && <button onClick={() => { inspect(item, props); onNews(item.id); }}>자세히 보기</button>}
              {canDefer && !decision && (!isScreenshots(item) || !!photos.length) && <button disabled={lock || !!waiting} onClick={() => void defer()}>
                {snoozed ? "보류 취소" : "하루 미루기"}</button>}
              {snoozed && <span>보류 중</span>}
            </div>
          </Assistant>}
          <ConversationLog
            messages={waiting ? [...thread.messages, waiting] : thread.messages}
            sentAt={lastSentAt}
            history={mergedHistory}
            current={showCare ? props.care.item : undefined}
            currentOpenedAt={showCare ? props.care.openedAt : null}
            presentedAtByItemId={session.presentedAtByItemId}
            onUndo={props.care.undo}
            onHistory={onHistory}
            busy={props.care.busy || lock}
            renderMessage={message => <>
              <p>{message.text}</p>
              {!!message.hits?.length && <SearchHits hits={message.hits} disabled={lock || !!waiting || replying}
                onWhy={fileId => void send("왜 이 자료야?", fileId)} />}
            </>}>
            {showCare && <MacCare key={props.care.item?.id} care={props.care} manage={() => onOpenSettings("care")}
              waiting={!!waiting || lock} onReply={() => {
                if (!offer) return;
                if (!replying) setReply({ id: offer.id, draft: "" });
                input.current?.focus();
              }} />}
          </ConversationLog>
          {thread.batchId && id && !committing && <MovementReceipt key={thread.batchId} session={session}
            thread={thread} onLedger={onHistory} onRefresh={onRefresh} refreshSeq={refreshSeq}
            renderTurn={(verified, receipt) => <Assistant state={verified ? "happy" : "idle"}>{receipt}</Assistant>} />}
          {waiting && <ThinkingIndicator />}
        </div>
      </div>
      {(!home || state !== "loading" || !!thread.draft) && <div className="talk-bottom">
        {!landing && choices}
        {!id && !direct && thread.id === "chat:home" && props.care.suppressAutoAdvance && props.care.queuedCount > 0 && !offer && (
          <div className="talk-actions">
            <button
              type="button"
              className="next-offer-chip"
              disabled={lock || !!waiting}
              onClick={props.care.showNextOffer}
            >
              다음 제안 보기 ({props.care.queuedCount})
            </button>
          </div>
        )}
        {!landing && !direct && !showCare && !last?.follow_up && !props.care.suppressAutoAdvance && thread.id === "chat:home" && props.care.offer &&
          <div className="talk-actions"><button disabled={lock} onClick={props.care.open}>
            {props.care.offer.label} 제안 보기<ChevronRight size={15} />
          </button></div>}
        {tooLong ? <p role="alert">질문이 2,000자를 넘었어요. 조건이 잘리지 않도록 나눠서 보내 주세요.</p>
          : problem && <p role="alert">{problem}</p>}
        {replying && <div className="talk-actions"><span>이번 제안에 답하기</span>
          <button disabled={lock} onClick={cancelReply}>취소</button></div>}
        <form className="talk-composer" onSubmit={event => { event.preventDefault(); void send(draft); }}>
          {!id && <button type="button" className="direct-toggle" title="파일 직접 정리" aria-label="파일 직접 정리"
            aria-expanded={direct} disabled={lock || !!waiting || scanning || replying}
            onClick={() => setDirect(!direct)}><Paperclip size={18} /></button>}
          <textarea ref={input} rows={1} aria-invalid={tooLong} aria-label="따리에게 부탁하기"
            placeholder={replying ? offer?.can_rename ? "예) 이름 뒤에 시간을 붙여 줘" : "이번 제안에 대해 물어보세요" :
              "따리에게 부탁하기"} value={waiting ? "" : draft}
            readOnly={!!waiting || lock} onChange={event => {
              setProblem("");
              setRetryDraft(false);
              const value = event.target.value;
              if (replying) { setReply({ ...reply, draft: value }); return; }
              patch({ draft: value });
            }}
            onKeyDown={event => {
              if (event.key === "Escape" && replying && !event.nativeEvent.isComposing && !lock) {
                event.preventDefault();
                cancelReply();
              }
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
                event.preventDefault();
                void send(draft);
              }
            }} />
          {waiting ? <button type="button" aria-label="답변 중지" onClick={() => {
            request.current?.abort(); request.current = null; setWaiting(undefined);
          }}><Square size={13} /></button> :
            <button aria-label={sendLabel} title={sendLabel} disabled={!draft.trim() || tooLong || lock}><ArrowUp size={18} /></button>}
        </form>
        {landing && choices}
        {glance && <HomeRequests {...props} careRequest={props.care.offer &&
          { label: props.care.offer.label, open: props.care.open }} />}
      </div>}
    </section>
    {direct && !id && <DirectReview {...props} busy={committing} setBusy={setCommitting}
      onClose={() => { setDirect(false); input.current?.focus(); }} />}
    {item && evidence && !decision && !result && !isCache(item) && <InsightEvidence item={item} review={review} busy={lock}
      onClose={props.back} onOpenStorageTab={props.onOpenStorageTab} />}
    {reviewing && <PhotoReview thread={thread} session={session} items={photos} selected={selected}
      displayed={displayed} staleOrder={staleOrder}
      destinations={props.destinations} showPhotos={showPhotos} reason={review?.reason_ko}
      loading={loading} error={failed} busy={committing} canCommit={!waiting && !lock && !session.offline}
      movePhase={movePhase} onMove={move => { setPhotoMove(move); setCommitting(!!move); }}
      onRefresh={onRefresh} onInbox={onInbox} onClose={props.back} />}
  </main>;
}
