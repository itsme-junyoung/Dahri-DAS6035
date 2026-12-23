import { useCallback, useEffect, useRef, useState } from "react";
import { dahriApi } from "./apiClient";
import type { ConversationHit, ConversationResponse, ModelSetupStage, StewardInsightItem } from "./types";

export type Hit = ConversationHit;
export interface Message {
  role: "user" | "assistant";
  text: string;
  hits?: Hit[];
  sentAt?: string;
  reading?: Answer["reading"];
  follow_up?: Answer["follow_up"];
}
export interface Thread {
  id: string;
  insightId?: string;
  title: string;
  draft: string;
  messages: Message[];
  displayedKeys?: string[];
  selectedKeys?: string[];
  keepOriginalName?: boolean;
  destination?: string;
  review: boolean;
  batchId?: string;
  resultText?: string;
  careItemId?: string | null;
  careDetailOpen?: boolean;
}
interface Snapshot {
  version: number;
  activeId: string;
  threads: Thread[];
  presentedAtByItemId?: Record<string, number>;
  settings?: boolean;
  conflict?: boolean;
}
export type MacAccess = "allowed" | "denied" | "undecided";
interface Bridge {
  postMessage(request: { op: "notificationStatus" | "requestNotifications" }): Promise<MacAccess>;
  postMessage(request: { op: "openNotificationSettings" | "openDiskSettings" | "finishWelcome" }): Promise<boolean>;
  postMessage(request: { op: "modelStage"; stage: ModelSetupStage }): Promise<boolean>;
  postMessage(request: { op: "organizing"; active: boolean }): Promise<boolean>;
  postMessage(request: { op: "ready" } | { op: "save"; state: Snapshot }): Promise<Snapshot>;
}
const empty: Snapshot = { version: 0, activeId: "", threads: [], presentedAtByItemId: {} };
export function newThread(id: string, title = "새 대화"): Thread {
  return { id, title, draft: "", messages: [], review: false };
}
export function isScreenshots(item: StewardInsightItem) {
  return item.kind === "personal_suggestion" && item.payload?.personal_topic === "screenshots_pending" && !item.is_synthetic;
}

export function getBridge(): Bridge | undefined {
  return (window as Window & { webkit?: { messageHandlers?: { dahriConversation?: Bridge } } })
    .webkit?.messageHandlers?.dahriConversation;
}

// One in-memory session per App. Only the menu bar process issues version numbers.
// Keep typing responsive by coalescing edits while a WebKit reply is in flight.
export function useConversation(organizing: boolean, stage?: ModelSetupStage) {
  const local = useRef(empty);
  const [snapshot, render] = useState(empty);
  const [ready, setReady] = useState(!getBridge());
  const [offline, setOffline] = useState(false);
  const [generation, setGeneration] = useState(0);
  useEffect(() => {
    const bridge = getBridge();
    if (!bridge || !ready || !organizing) return;
    const signal = (active: boolean) => {
      // Display only. Older launchers may not support this message.
      void bridge.postMessage({ op: "organizing", active }).catch(() => {});
    };
    signal(true);
    return () => signal(false);
  }, [ready, organizing]);
  useEffect(() => {
    const bridge = getBridge();
    if (bridge && ready && stage) {
      void bridge.postMessage({ op: "modelStage", stage }).catch(() => {});
    }
  }, [ready, stage]);
  const saving = useRef(false);
  const dirty = useRef(false);
  const adopt = useCallback((incoming: Snapshot) => {
    if (incoming.version < local.current.version) return;
    const pending = local.current.threads.find(t => t.id === local.current.activeId);
    let threads = incoming.threads;
    // A stale save must never overwrite the newer selection. Rescue unsent text
    // from an overlapping edit, as a separate draft if both windows typed.
    if (dirty.current && pending?.draft && threads.length) {
      const other = threads.find(t => t.id === pending.id);
      if (other && !other.draft) {
        threads = threads.map(t => t === other ? { ...t, draft: pending.draft } : t);
      } else if (other?.draft !== pending.draft) {
        const saved = newThread("chat:" + crypto.randomUUID(), "쓰던 질문");
        threads = [...threads.slice(0, 15), { ...saved, draft: pending.draft }];
      }
    }
    const mergedPresented = {
      ...(local.current.presentedAtByItemId ?? {}),
      ...(incoming.presentedAtByItemId ?? {}),
    };
    dirty.current = threads !== incoming.threads;
    local.current = { ...incoming, conflict: undefined, threads, presentedAtByItemId: mergedPresented };
    render(local.current);
    setGeneration(v => v + 1);
    setReady(true);
  }, []);
  const flush = useCallback(async () => {
    const bridge = getBridge();
    if (!bridge || saving.current) return;
    saving.current = true;
    try {
      while (dirty.current) {
        const state = local.current;
        // WKScriptMessage rejects undefined properties even on optional fields.
        const reply = await bridge.postMessage({ op: "save", state: JSON.parse(JSON.stringify(state)) });
        if (reply.version < local.current.version) continue;
        if (reply.conflict) {
          adopt(reply);
        } else {
          dirty.current = state !== local.current;
          local.current = { ...local.current, version: reply.version };
        }
        setOffline(false);
      }
    } catch {
      setOffline(true);
    } finally {
      saving.current = false;
    }
  }, [adopt]);
  useEffect(() => {
    const bridge = getBridge();
    if (!bridge) return;
    let mounted = true;
    function receive(event: Event) {
      const next = (event as CustomEvent<Snapshot>).detail;
      if (next.version > local.current.version) {
        adopt(next);
        void flush();
      }
    }
    window.addEventListener("dahri-session", receive);
    void bridge.postMessage({ op: "ready" }).then(state => {
      if (mounted) adopt(state);
    }).catch(() => {
      if (mounted) { setReady(true); setOffline(true); }
    });
    return () => { mounted = false; window.removeEventListener("dahri-session", receive); };
  }, [adopt, flush]);
  const retry = async () => {
    const bridge = getBridge();
    if (!bridge) return;
    try {
      const current = await bridge.postMessage({ op: "ready" });
      if (current.version > local.current.version || !dirty.current) adopt(current);
      setOffline(false);
      await flush();
    } catch { setOffline(true); }
  };
  const publish = useCallback((state: Snapshot) => {
    local.current = state;
    render(state);
    dirty.current = true;
    void flush();
  }, [flush]);
  const open = useCallback((id: string, changes: Partial<Thread> = {}) => {
    const current = local.current;
    const base = current.threads.find(t => t.id === id) ?? newThread(id);
    const thread = { ...base, ...changes };
    const rest = current.threads.filter(t => t.id !== id && (t.insightId || t.draft || t.messages.length || t.careItemId));
    publish({
      version: current.version,
      activeId: id,
      threads: [thread, ...rest.slice(0, 15)],
      presentedAtByItemId: current.presentedAtByItemId ?? {},
    });
  }, [publish]);
  const showInsight = useCallback((item: StewardInsightItem, review: boolean) => {
    open("insight:" + item.id, { insightId: item.id, title: isScreenshots(item) ? "스크린샷 정리" : item.title_ko, review });
  }, [open]);
  const reset = useCallback(() => {
    publish({ ...empty, version: local.current.version });
    setGeneration(n => n + 1);
  }, [publish]);
  const markPresented = useCallback((itemId: string, latestTurnAt: number) => {
    const current = local.current;
    const existing = current.presentedAtByItemId?.[itemId];
    if (typeof existing === "number" && existing > 0) return existing;
    const at = Math.max(latestTurnAt + 1, Date.now());
    publish({
      ...current,
      presentedAtByItemId: { ...(current.presentedAtByItemId ?? {}), [itemId]: at },
    });
    return at;
  }, [publish]);
  // A background receipt belongs to its initiating thread, even after navigation.
  const remember = useCallback((id: string, changes: Partial<Thread>, expectedBatch?: string) => {
    const state = local.current;
    const thread = state.threads.find(t => t.id === id);
    if (!thread || (expectedBatch && thread.batchId !== expectedBatch)) return;
    publish({ ...state, threads: state.threads.map(t => t.id === id ? { ...t, ...changes } : t) });
  }, [publish]);
  const active = snapshot.threads.find(t => t.id === snapshot.activeId);
  const presentedAtByItemId = snapshot.presentedAtByItemId ?? {};
  return { ready, active, threads: snapshot.threads, presentedAtByItemId, markPresented,
    settings: snapshot.settings, generation,
    open, showInsight, remember, reset, offline, retry };
}
export type Conversation = ReturnType<typeof useConversation>;

type Answer = ConversationResponse;
export function ask(thread: Thread, message: string, signal: AbortSignal, fileId?: string) {
  return dahriApi.converse(
    {
      message,
      thread_id: thread.id,
      reading_id: thread.messages.at(-1)?.reading?.id,
      history: thread.messages.slice(-8).map(({ role, text }) => ({ role, text })),
      insight_id: thread.insightId,
      batch_id: thread.batchId,
      care_item_id: thread.careItemId || undefined,
      displayed_keys: thread.review ? thread.displayedKeys : undefined,
      selected_keys: thread.selectedKeys,
      destination: thread.destination,
      file_id: fileId,
    },
    { signal },
  );
}
