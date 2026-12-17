import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Pause,
  Play,
  Search,
  Terminal,
  Trash2,
} from "lucide-react";
import { dahriApi } from "../lib/apiClient";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import type { DebugLogEntry, DebugLogLevel } from "../lib/types";
import type { NotifyFn } from "./FirstRunOnboardingCard";

export interface DebugLogConsoleProps {
  open: boolean;
  onToggleOpen: (next: boolean) => void;
  latestEvent?: DebugLogEntry | null;
  incomingEvents?: DebugLogEntry[];
  onNotify?: NotifyFn;
}

type DisplayLevelFilter = "ALL" | DebugLogLevel;

const SUBSYSTEM_CHIPS = [
  { id: "all", label: "전체" },
  { id: "http", label: "http" },
  { id: "inference", label: "inference" },
  { id: "w1", label: "w1" },
  { id: "models", label: "models" },
  { id: "ledger", label: "ledger" },
  { id: "daemon", label: "daemon" },
  { id: "governance", label: "governance" },
  { id: "steward", label: "steward" },
] as const;

const MAX_CLIENT_ENTRIES = 500;

function formatLogTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso.slice(11, 23) || "--:--:--.---";
  }
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  const ss = String(d.getSeconds()).padStart(2, "0");
  const ms = String(d.getMilliseconds()).padStart(3, "0");
  return `${hh}:${mm}:${ss}.${ms}`;
}

function mergeEntries(
  prev: DebugLogEntry[],
  incoming: DebugLogEntry[],
): DebugLogEntry[] {
  if (incoming.length === 0) return prev;
  const bySeq = new Map<number, DebugLogEntry>();
  for (const item of prev) {
    bySeq.set(item.seq, item);
  }
  for (const item of incoming) {
    bySeq.set(item.seq, item);
  }
  const merged = Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
  return merged.length > MAX_CLIENT_ENTRIES
    ? merged.slice(merged.length - MAX_CLIENT_ENTRIES)
    : merged;
}

function levelBadgeStyle(level: string): {
  background: string;
  borderColor: string;
  color: string;
} {
  switch (level.toUpperCase()) {
    case "ERROR":
      return {
        background: "var(--blocked-tint)",
        borderColor: "var(--blocked-border)",
        color: "var(--blocked)",
      };
    case "WARNING":
      return {
        background: "var(--pending-tint)",
        borderColor: "var(--pending-border)",
        color: "var(--pending)",
      };
    case "INFO":
      return {
        background: "var(--accent-tint)",
        borderColor: "var(--accent-border)",
        color: "var(--accent)",
      };
    default:
      return {
        background: "var(--bg-subtle)",
        borderColor: "var(--border-hairline)",
        color: "var(--ink-secondary)",
      };
  }
}

export function DebugLogConsole({
  open,
  onToggleOpen,
  latestEvent = null,
  incomingEvents,
  onNotify,
}: DebugLogConsoleProps) {
  const [entries, setEntries] = useState<DebugLogEntry[]>([]);
  const [pausedBuffer, setPausedBuffer] = useState<DebugLogEntry[]>([]);
  const [paused, setPaused] = useState(false);
  const [serverLevel, setServerLevel] = useState<DebugLogLevel>("INFO");
  const [updatingServerLevel, setUpdatingServerLevel] = useState(false);
  const [displayLevel, setDisplayLevel] = useState<DisplayLevelFilter>("ALL");
  const [subsystem, setSubsystem] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [copiedJsonl, setCopiedJsonl] = useState(false);

  const listRef = useRef<HTMLDivElement | null>(null);
  const copyTimerRef = useRef<number | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  // Load initial ring snapshot on mount
  useEffect(() => {
    let cancelled = false;
    void dahriApi
      .getDebugLogs({ limit: 100 })
      .then((res) => {
        if (cancelled || !mountedRef.current) return;
        setServerLevel(res.level);
        const entries = res.entries ?? [];
        if (entries.length > 0) {
          setEntries((prev) => mergeEntries(prev, entries));
        }
      })
      .catch(() => {
        // Non-blocking fallback when backend debug route is mocked/unavailable
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Receive live SSE debug_log events (supports both burst arrays and single-event props)
  const pausedRef = useRef(paused);
  pausedRef.current = paused;

  useEffect(() => {
    const batch = incomingEvents && incomingEvents.length > 0
      ? incomingEvents
      : latestEvent
        ? [latestEvent]
        : [];
    if (batch.length === 0) return;
    if (pausedRef.current) {
      setPausedBuffer((prev) => mergeEntries(prev, batch));
    } else {
      setEntries((prev) => mergeEntries(prev, batch));
    }
  }, [incomingEvents, latestEvent]);

  // Keep the log visible as the grid row closes, without keeping controls active.
  const [retainBody, setRetainBody] = useState(false);
  useEffect(() => {
    if (open) {
      setRetainBody(true);
      return;
    }
    if (!retainBody) return;
    const timer = window.setTimeout(() => setRetainBody(false), 200);
    return () => window.clearTimeout(timer);
  }, [open, retainBody]);

  // Collapse on Escape when open
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
      if (e.key === "Escape" && !document.querySelector('[aria-modal="true"]')) {
        e.preventDefault();
        onToggleOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onToggleOpen]);

  const filteredEntries = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return entries.filter((entry) => {
      if (
        displayLevel !== "ALL" &&
        entry.level.toUpperCase() !== displayLevel
      ) {
        return false;
      }
      if (subsystem !== "all" && entry.subsystem !== subsystem) {
        return false;
      }
      if (q) {
        const haystack =
          `${entry.message} ${entry.event} ${entry.subsystem}`.toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
  }, [entries, displayLevel, subsystem, searchQuery]);

  // Auto-scroll to bottom when live and open
  useEffect(() => {
    if (!open || paused || !listRef.current) return;
    listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [filteredEntries.length, open, paused]);

  const handleTogglePause = useCallback(() => {
    setPaused((prev) => {
      const next = !prev;
      if (!next && pausedBuffer.length > 0) {
        setEntries((curr) => mergeEntries(curr, pausedBuffer));
        setPausedBuffer([]);
      }
      return next;
    });
  }, [pausedBuffer]);

  const handleToggleServerDebugLevel = useCallback(async () => {
    if (updatingServerLevel) return;
    const nextLevel: DebugLogLevel = serverLevel === "DEBUG" ? "INFO" : "DEBUG";
    setUpdatingServerLevel(true);
    try {
      const res = await dahriApi.setDebugLevel(nextLevel);
      if (mountedRef.current) {
        setServerLevel(res.level);
        onNotify?.(
          res.level === "DEBUG"
            ? "서버 상세 수집 (DEBUG)을 켰어요."
            : "서버 수집 수준을 기본(INFO)으로 돌렸어요.",
          "safe",
        );
      }
    } catch (err) {
      const emp = formatApiErrorKo(err);
      onNotify?.(`${emp.title} — ${emp.actionHint}`, "blocked");
    } finally {
      if (mountedRef.current) {
        setUpdatingServerLevel(false);
      }
    }
  }, [serverLevel, updatingServerLevel, onNotify]);

  const handleClearClient = useCallback(() => {
    setEntries([]);
    setPausedBuffer([]);
  }, []);

  const handleCopyJsonl = useCallback(async () => {
    const jsonl = filteredEntries.map((item) => JSON.stringify(item)).join("\n");
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(jsonl);
      }
    } catch {
      // Ignore clipboard failures in restricted test environments
    }
    setCopiedJsonl(true);
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
    copyTimerRef.current = window.setTimeout(() => {
      setCopiedJsonl(false);
    }, 2200);
  }, [filteredEntries]);

  return (
    <section
      aria-label="실시간 개발자 로그"
      data-testid="debug-log-console"
      data-open={open ? "true" : "false"}
      className="col-span-full min-h-0 border-t flex flex-col overflow-hidden"
      style={{
        background: "var(--bg-panel)",
        borderColor: "var(--border-hairline)",
      }}
    >
      {/* Collapsed/Expanded Top Bar (~36px) */}
      <div
        className="h-[36px] shrink-0 px-3 flex items-center justify-between gap-2 border-b"
        style={{
          background: "var(--bg-shell)",
          borderColor: open ? "var(--border-hairline)" : "transparent",
        }}
      >
        <div className="flex items-center gap-2 min-w-0">
          <button
            type="button"
            onClick={() => onToggleOpen(!open)}
            aria-expanded={open}
            data-testid="debug-console-toggle"
            className="inline-flex items-center gap-1.5 px-1.5 py-1 rounded-[5px] text-[12.5px] font-semibold transition-colors hover:bg-[var(--bg-hover)]"
            style={{ color: "var(--ink-primary)" }}
          >
            <Terminal size={13} strokeWidth={1.8} aria-hidden="true" />
            <span>실시간 개발자 로그</span>
            <span
              className="px-1.5 py-0.2 rounded-[4px] font-mono-tabular text-[11px] font-medium"
              style={{
                background: "var(--bg-subtle)",
                color: "var(--ink-secondary)",
              }}
              data-testid="debug-console-count"
            >
              {filteredEntries.length}건
            </span>
            {open ? (
              <ChevronDown size={13} aria-hidden="true" />
            ) : (
              <ChevronUp size={13} aria-hidden="true" />
            )}
          </button>

          <span
            className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-[4px] border text-[11.5px] font-medium"
            style={
              paused
                ? {
                    background: "var(--pending-tint)",
                    borderColor: "var(--pending-border)",
                    color: "var(--pending)",
                  }
                : {
                    background: "var(--safe-tint)",
                    borderColor: "var(--safe-border)",
                    color: "var(--safe)",
                  }
            }
            data-testid="debug-console-stream-badge"
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${paused ? "" : "animate-pulse"}`}
              style={{ background: paused ? "var(--pending)" : "var(--safe)" }}
              aria-hidden="true"
            />
            <span>{paused ? "일시 정지됨" : "실시간 수신 중"}</span>
          </span>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {/* Explicit Server Capture Level Toggle (POST /api/v1/debug/level) */}
          <button
            type="button"
            role="switch"
            aria-checked={serverLevel === "DEBUG"}
            disabled={updatingServerLevel}
            onClick={() => void handleToggleServerDebugLevel()}
            data-testid="debug-server-level-toggle"
            className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-[4px] border text-[11.5px] font-medium transition-colors disabled:opacity-50"
            style={
              serverLevel === "DEBUG"
                ? {
                    background: "var(--accent-tint)",
                    borderColor: "var(--accent-border)",
                    color: "var(--accent)",
                  }
                : {
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-hairline)",
                    color: "var(--ink-secondary)",
                  }
            }
          >
            <span>상세 로그 수집 (DEBUG)</span>
          </button>

          {open && (
            <>
              <button
                type="button"
                onClick={handleTogglePause}
                data-testid="debug-stream-pause-button"
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] border text-[11.5px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)]"
                style={{
                  borderColor: "var(--border-strong)",
                  color: "var(--ink-primary)",
                }}
              >
                {paused ? (
                  <>
                    <Play size={11} aria-hidden="true" />
                    <span>다시 받기</span>
                  </>
                ) : (
                  <>
                    <Pause size={11} aria-hidden="true" />
                    <span>일시 정지</span>
                  </>
                )}
              </button>

              <button
                type="button"
                onClick={handleClearClient}
                data-testid="debug-clear-button"
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] border text-[11.5px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)]"
                style={{
                  borderColor: "var(--border-hairline)",
                  color: "var(--ink-secondary)",
                }}
              >
                <Trash2 size={11} aria-hidden="true" />
                <span>화면 비우기</span>
              </button>

              <button
                type="button"
                onClick={() => void handleCopyJsonl()}
                data-testid="debug-copy-jsonl-button"
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] border text-[11.5px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)]"
                style={{
                  borderColor: "var(--border-hairline)",
                  color: "var(--ink-secondary)",
                }}
              >
                {copiedJsonl ? (
                  <>
                    <Check
                      size={11}
                      style={{ color: "var(--safe)" }}
                      aria-hidden="true"
                    />
                    <span>복사했어요</span>
                  </>
                ) : (
                  <>
                    <Copy size={11} aria-hidden="true" />
                    <span>JSONL 복사</span>
                  </>
                )}
              </button>
            </>
          )}
        </div>
      </div>

      {/* Expanded Toolbar + Log Table */}
      {(open || retainBody) && (
        <div className="flex flex-col min-h-0 flex-1" inert={!open}>
          <div
            className="shrink-0 px-3 py-1.5 border-b flex flex-wrap items-center justify-between gap-2"
            style={{
              background: "var(--bg-canvas)",
              borderColor: "var(--border-hairline)",
            }}
          >
            {/* Subsystem Chips */}
            <div
              className="flex flex-wrap items-center gap-1"
              role="group"
              aria-label="모듈 필터"
            >
              {SUBSYSTEM_CHIPS.map((chip) => {
                const active = subsystem === chip.id;
                return (
                  <button
                    key={chip.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setSubsystem(chip.id)}
                    data-testid={`debug-subsystem-chip-${chip.id}`}
                    className={`px-2 py-0.5 rounded-[4px] border text-[11.5px] font-medium transition-colors ${
                      chip.id === "all" ? "" : "font-mono-tabular"
                    }`}
                    style={
                      active
                        ? {
                            background: "var(--accent-tint)",
                            borderColor: "var(--accent-border)",
                            color: "var(--accent)",
                          }
                        : {
                            background: "var(--bg-panel)",
                            borderColor: "var(--border-hairline)",
                            color: "var(--ink-secondary)",
                          }
                    }
                  >
                    {chip.label}
                  </button>
                );
              })}
            </div>

            {/* UI Display Level Filter (client-only) + Search Box */}
            <div className="flex items-center gap-2 shrink-0">
              <label className="inline-flex items-center gap-1.5 text-[11.5px]">
                <span style={{ color: "var(--ink-secondary)" }}>로그 레벨</span>
                <select
                  aria-label="로그 레벨"
                  value={displayLevel}
                  onChange={(e) =>
                    setDisplayLevel(e.target.value as DisplayLevelFilter)
                  }
                  data-testid="debug-display-level-filter"
                  className="h-[24px] px-1.5 rounded-[4px] border text-[11.5px] font-medium"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-primary)",
                  }}
                >
                  <option value="ALL">전체</option>
                  <option value="DEBUG">DEBUG</option>
                  <option value="INFO">INFO</option>
                  <option value="WARNING">WARNING</option>
                  <option value="ERROR">ERROR</option>
                </select>
              </label>

              <div className="relative">
                <Search
                  size={12}
                  className="absolute left-2 top-1/2 -translate-y-1/2 pointer-events-none"
                  style={{ color: "var(--ink-muted)" }}
                  aria-hidden="true"
                />
                <input
                  type="search"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="로그 검색…"
                  aria-label="로그 검색"
                  data-testid="debug-log-search"
                  className="h-[24px] w-[160px] pl-6 pr-2 rounded-[4px] border text-[11.5px]"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-hairline)",
                    color: "var(--ink-primary)",
                  }}
                />
              </div>
            </div>
          </div>

          {/* Tabular Log Rows */}
          <div
            ref={listRef}
            className="flex-1 overflow-y-auto divide-y divide-[var(--border-hairline)]"
            style={{
              background: "var(--bg-panel)",
            }}
            data-testid="debug-log-list"
          >
            {filteredEntries.length === 0 ? (
              <div
                className="h-full grid place-items-center px-6 py-4 text-center text-[12.5px]"
                style={{ color: "var(--ink-muted)" }}
                data-testid="debug-log-empty"
              >
                아직 기록된 활동이 없어요. 폴더 스캔이나 연결 테스트를 실행하면
                여기에 실시간으로 표시돼요.
              </div>
            ) : (
              filteredEntries.map((entry) => {
                const kvHit =
                  typeof entry.fields?.prefix_cache_hit_pct === "number"
                    ? entry.fields.prefix_cache_hit_pct
                    : null;
                return (
                  <div
                    key={entry.seq}
                    data-testid={`debug-log-row-${entry.seq}`}
                    className="px-3 py-1 flex items-baseline gap-2 text-[12px] hover:bg-[var(--bg-hover)]"
                    style={{ borderColor: "var(--border-hairline)" }}
                  >
                    <span
                      className="font-mono-tabular text-[11px] shrink-0"
                      style={{ color: "var(--ink-muted)" }}
                    >
                      {formatLogTime(entry.ts)}
                    </span>

                    <span
                      className="px-1.5 py-0 rounded-[3px] border font-mono-tabular text-[10.5px] font-semibold shrink-0"
                      style={levelBadgeStyle(entry.level)}
                    >
                      {entry.level}
                    </span>

                    <span
                      className="px-1.5 py-0 rounded-[3px] font-mono-tabular text-[11px] shrink-0"
                      style={{
                        background: "var(--bg-subtle)",
                        color: "var(--ink-secondary)",
                      }}
                    >
                      {entry.subsystem}
                    </span>

                    <span
                      className="font-mono-tabular text-[11px] shrink-0"
                      style={{ color: "var(--ink-muted)" }}
                    >
                      {entry.event}
                    </span>

                    <span
                      className="min-w-0 flex-1 truncate"
                      style={{ color: "var(--ink-primary)" }}
                      title={entry.message}
                    >
                      {entry.message}
                    </span>

                    {entry.duration_ms != null && (
                      <span
                        className="font-mono-tabular text-[11px] shrink-0"
                        style={{ color: "var(--ink-secondary)" }}
                      >
                        {Math.round(entry.duration_ms)}ms
                      </span>
                    )}

                    {kvHit != null && (
                      <span
                        className="font-mono-tabular text-[11px] shrink-0"
                        style={{ color: "var(--shield)" }}
                      >
                        KV {kvHit.toFixed(1)}%
                      </span>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>
      )}
    </section>
  );
}
