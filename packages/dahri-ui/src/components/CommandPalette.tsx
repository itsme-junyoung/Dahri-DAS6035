import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BookOpenCheck,
  Bell,
  Compass,
  Cpu,
  Eraser,
  FileText,
  FolderOpen,
  HardDrive,
  House,
  Inbox,
  Package,
  RefreshCw,
  Search,
  Settings,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import { DahriMascot } from "./DahriMascot";
import type { SettingsTab } from "./SettingsDialog";
import { StewardDialog } from "./steward/StewardDialog";
import { dahriApi } from "../lib/apiClient";
import { useDevMode } from "../lib/devMode";
import { BATCH_STATUS_KO, formatApiErrorKo } from "../lib/errorEmpathy";
import type {
  CleanupSubTab,
  ControlCenterView,
  LedgerBatchSummary,
  RecallHit,
  SearchResponse,
  StorageTab,
} from "../lib/types";

export interface CommandNavigateOptions {
  planId?: string | null;
  ledgerTab?: "all" | "history" | "rules" | "governance";
  storageTab?: StorageTab;
  storageSubTab?: CleanupSubTab;
  batchId?: string | null;
  insightId?: string | null;
}

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  vectorEnabled?: boolean;
  ledgerBatches: LedgerBatchSummary[];
  onNavigate: (view: ControlCenterView, opts?: CommandNavigateOptions) => void;
  onTriggerScan: () => Promise<void>;
  onNotify: (
    message: string,
    tone?: "safe" | "pending" | "blocked",
    action?: { label: string; onClick: () => void },
  ) => void;
  onOpenGovernance?: () => void;
  onOpenOnboarding?: () => void;
  onOpenSettings?: (tab?: SettingsTab) => void;
}

interface PaletteCommand {
  id: string;
  label: string;
  hint: string;
  keywords?: string;
  icon: typeof Inbox;
  run: () => void;
}

export function CommandPalette({
  open,
  onClose,
  vectorEnabled = false,
  ledgerBatches,
  onNavigate,
  onTriggerScan,
  onNotify,
  onOpenGovernance,
  onOpenOnboarding,
  onOpenSettings,
}: CommandPaletteProps) {
  const { devMode } = useDevMode();
  const [query, setQuery] = useState("");
  const [searchResult, setSearchResult] = useState<SearchResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [busyFileId, setBusyFileId] = useState<string | null>(null);
  const [activeIdx, setActiveIdx] = useState(0);
  const [statusNote, setStatusNote] = useState<string | null>(null);
  const [statusTone, setStatusTone] = useState<"safe" | "pending" | "blocked">("safe");

  const inputRef = useRef<HTMLInputElement | null>(null);
  const searchAbortRef = useRef<AbortController | null>(null);
  const searchRequestIdRef = useRef(0);

  // Reset transient state on open and cancel pending searches on close/unmount
  useEffect(() => {
    if (open) {
      setStatusNote(null);
      setStatusTone("safe");
      setActiveIdx(0);
    } else {
      searchRequestIdRef.current += 1;
      searchAbortRef.current?.abort();
      searchAbortRef.current = null;
      setSearching(false);
    }
  }, [open]);

  useEffect(() => {
    return () => {
      searchAbortRef.current?.abort();
      searchAbortRef.current = null;
    };
  }, []);

  const executeSearch = useCallback(async (q: string) => {
    const trimmed = q.trim();
    searchAbortRef.current?.abort();
    searchAbortRef.current = null;
    const requestId = ++searchRequestIdRef.current;

    if (!trimmed) {
      setSearchResult(null);
      setSearching(false);
      return;
    }

    const controller = new AbortController();
    searchAbortRef.current = controller;
    setSearching(true);
    try {
      const res = await dahriApi.searchFiles(trimmed, 10, {
        signal: controller.signal,
      });
      if (requestId !== searchRequestIdRef.current || controller.signal.aborted) {
        return;
      }
      setSearchResult(res);
      setActiveIdx(0);
    } catch (err) {
      if (requestId !== searchRequestIdRef.current || controller.signal.aborted) {
        return;
      }
      const friendly = formatApiErrorKo(err);
      setStatusTone("blocked");
      setStatusNote(`${friendly.title}. ${friendly.actionHint}`);
      setSearchResult({
        mode: vectorEnabled ? "hybrid" : "lexical_only",
        latency_ms: 0,
        hits: [],
      });
    } finally {
      if (requestId === searchRequestIdRef.current) {
        if (searchAbortRef.current === controller) {
          searchAbortRef.current = null;
        }
        setSearching(false);
      }
    }
  }, [vectorEnabled]);

  useEffect(() => {
    if (!open) return;
    const trimmed = query.trim();
    if (!trimmed) {
      setSearchResult(null);
      return;
    }
    const timer = window.setTimeout(() => {
      void executeSearch(trimmed);
    }, 120);
    return () => window.clearTimeout(timer);
  }, [query, open, executeSearch]);

  const quickCommands: PaletteCommand[] = useMemo(() => {
    const all: PaletteCommand[] = [
      {
        id: "cmd-scan",
        label: "새 파일 찾기",
        hint: devMode ? "POST /api/v1/scan" : "정리할 파일 찾기",
        keywords: "scan 찾기 새로고침",
        icon: RefreshCw,
        run: () => {
          onClose();
          void onTriggerScan();
        },
      },
      {
        id: "cmd-home",
        label: "홈",
        hint: "단축키 0",
        keywords: "home 홈 대화",
        icon: House,
        run: () => {
          onNavigate("home");
          onClose();
        },
      },
      {
        id: "cmd-inbox",
        label: "정리할 파일",
        hint: "단축키 1",
        keywords: "inbox 정리할 파일",
        icon: Inbox,
        run: () => {
          onNavigate("inbox");
          onClose();
        },
      },
      {
        id: "cmd-ledger",
        label: "정리 내역",
        hint: "단축키 3",
        keywords: "ledger 정리 내역 되돌리기 규칙",
        icon: BookOpenCheck,
        run: () => {
          onNavigate("ledger");
          onClose();
        },
      },
      {
        id: "cmd-storage",
        label: "저장 공간",
        hint: "단축키 4",
        keywords: "storage 저장 공간 캐시 보안 점검",
        icon: HardDrive,
        run: () => {
          onNavigate("storage");
          onClose();
        },
      },
      {
        id: "cmd-storage-maintenance",
        label: "Mac 상태 점검",
        hint: "저장 공간 · 상태",
        keywords: "status mac 상태 점검 cpu 메모리 발열 최적화 유지보수",
        icon: Activity,
        run: () => {
          onNavigate("storage", { storageTab: "maintenance" });
          onClose();
        },
      },
      {
        id: "cmd-storage-uninstall",
        label: "앱 정리",
        hint: "저장 공간 · 앱 관리",
        keywords: "uninstall 앱 정리 삭제 캐시 설정",
        icon: Package,
        run: () => {
          onNavigate("storage", { storageTab: "apps" });
          onClose();
        },
      },
      {
        id: "cmd-storage-remnants",
        label: "지운 앱 남은 파일 찾기",
        hint: "저장 공간 · 앱 관리",
        keywords: "remnants 지운 앱 남은 파일 찌꺼기 정리",
        icon: Trash2,
        run: () => {
          onNavigate("storage", { storageTab: "apps" });
          onClose();
        },
      },
      {
        id: "cmd-storage-slim",
        label: "앱 용량 줄이기",
        hint: "저장 공간 · 앱 관리",
        keywords: "slim 앱 용량 줄이기 intel 절약",
        icon: Cpu,
        run: () => {
          onNavigate("storage", { storageTab: "apps" });
          onClose();
        },
      },
      {
        id: "cmd-storage-clean",
        label: "개발 캐시 비우기",
        hint: "저장 공간 · 캐시 정리",
        keywords: "clean purge 개발 캐시 비우기 빌드 폴더 설치 파일",
        icon: Eraser,
        run: () => {
          onNavigate("storage", { storageTab: "cleanup" });
          onClose();
        },
      },
      {
        id: "cmd-storage-ai-weights",
        label: "중복 모델 하나로 합치기",
        hint: "저장 공간 · AI 모델",
        keywords: "ai weight 중복 모델 하나로 합치기 cow ollama huggingface",
        icon: HardDrive,
        run: () => {
          onNavigate("storage", { storageTab: "cleanup", storageSubTab: "ai_weights" });
          onClose();
        },
      },
      {
        id: "cmd-storage-quarantine",
        label: "복원 대기함 확인",
        hint: "저장 공간 · 한눈에 보기",
        keywords: "quarantine 복원 대기함 비우기 복구",
        icon: FolderOpen,
        run: () => {
          onNavigate("storage", { storageTab: "overview" });
          onClose();
        },
      },
      {
        id: "cmd-insights",
        label: "저장 공간 알림",
        hint: "단축키 5",
        keywords: "insights 저장 공간 알림 용량 변화 정리 루틴",
        icon: Bell,
        run: () => {
          onNavigate("insights");
          onClose();
        },
      },
    ];
    if (devMode) {
      all.push({
        id: "cmd-traces",
        label: "작동 기록",
        hint: "단축키 2",
        keywords: "traces 작동 기록 활동",
        icon: Activity,
        run: () => {
          onNavigate("traces");
          onClose();
        },
      });
    }
    if (onOpenSettings) {
      all.push(
        {
          id: "cmd-settings",
          label: "설정",
          hint: "단축키 ⌘,",
          keywords: "settings 설정 일반 모델 폴더 알림 개발자",
          icon: Settings,
          run: () => {
            onClose();
            onOpenSettings();
          },
        },
        {
          id: "cmd-settings-care",
          label: "내 Mac 관리 설정",
          hint: "설정 · 관리",
          keywords: "care 내 mac 관리 설정 정리 자동",
          icon: Settings,
          run: () => {
            onClose();
            onOpenSettings("care");
          },
        },
        {
          id: "cmd-settings-notifications",
          label: "알림 설정",
          hint: "설정 · 알림",
          keywords: "notifications 알림 설정 예산 주기",
          icon: Bell,
          run: () => {
            onClose();
            onOpenSettings("notifications");
          },
        },
      );
    }
    if (onOpenGovernance) {
      all.push({
        id: "cmd-governance",
        label: "폴더 · 보호 설정",
        hint: "정리할 폴더 · 보호",
        keywords: "governance 폴더 보호 설정 관리",
        icon: SlidersHorizontal,
        run: () => {
          onOpenGovernance();
          onClose();
        },
      });
    }
    if (onOpenOnboarding) {
      all.push({
        id: "cmd-onboarding",
        label: "시작 가이드 보기",
        hint: "샘플로 먼저 써보기",
        keywords: "onboarding 시작 가이드 샘플 체험",
        icon: Compass,
        run: () => {
          onOpenOnboarding();
          onClose();
        },
      });
    }
    const q = query.trim().toLowerCase();
    if (!q) return all;
    return all.filter(
      (c) =>
        c.label.toLowerCase().includes(q) ||
        c.hint.toLowerCase().includes(q) ||
        (c.keywords?.toLowerCase().includes(q) ?? false),
    );
  }, [devMode, query, onClose, onNavigate, onTriggerScan, onOpenGovernance, onOpenOnboarding, onOpenSettings]);

  const matchingBatches = useMemo(() => {
    const q = query.trim().toLowerCase();
    const filtered = q
      ? ledgerBatches.filter(
          (b) =>
            b.batch_id.toLowerCase().includes(q) ||
            b.status.toLowerCase().includes(q) ||
            b.entries.some((e) => e.pre_path.toLowerCase().includes(q)),
        )
      : ledgerBatches;
    return filtered.slice(0, 4);
  }, [ledgerBatches, query]);

  const hits: RecallHit[] = searchResult?.hits ?? [];

  // Flattened keyboard navigable list across all 3 groups
  const navEntries = useMemo(() => {
    const list: Array<
      | { kind: "hit"; hit: RecallHit }
      | { kind: "batch"; batch: LedgerBatchSummary }
      | { kind: "command"; command: PaletteCommand }
    > = [];
    for (const hit of hits) list.push({ kind: "hit", hit });
    for (const batch of matchingBatches) list.push({ kind: "batch", batch });
    for (const command of quickCommands) list.push({ kind: "command", command });
    return list;
  }, [hits, matchingBatches, quickCommands]);

  const handleRevealFile = async (hit: RecallHit) => {
    setBusyFileId(hit.file_id);
    setStatusNote(null);
    try {
      const receipt = await dahriApi.revealFile({ file_id: hit.file_id });
      const msg = receipt.executed
        ? `Finder에서 파일을 열었어요: ${hit.basename_nfc}`
        : `파일 위치를 확인했어요: ${receipt.revealed_path}`;
      setStatusTone("safe");
      setStatusNote(msg);
      onNotify(msg, "safe");
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      const inlineMsg = `${friendly.title}. ${friendly.actionHint} ${friendly.safetyNote}`;
      setStatusTone("blocked");
      setStatusNote(inlineMsg);
      onNotify(`${friendly.title} — ${friendly.actionHint}`, "blocked");
    } finally {
      setBusyFileId(null);
    }
  };

  const handleReindex = async (fileId: string) => {
    setBusyFileId(fileId);
    setStatusNote(null);
    try {
      await dahriApi.reindexFile(fileId, false);
      const msg = devMode
        ? `파일 ${fileId} 정보를 다시 읽었어요.`
        : "파일 정보를 새로 읽었어요.";
      setStatusTone("safe");
      setStatusNote(msg);
      onNotify(msg, "safe");
      if (query.trim()) {
        await executeSearch(query);
      }
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setStatusTone("blocked");
      setStatusNote(`${friendly.title}. ${friendly.actionHint}`);
      onNotify(`${friendly.title} — ${friendly.actionHint}`, "blocked");
    } finally {
      setBusyFileId(null);
    }
  };

  const handlePurgeIndex = async (fileId: string) => {
    setBusyFileId(fileId);
    setStatusNote(null);
    try {
      const receipt = await dahriApi.purgeIndexedFile(fileId);
      setSearchResult((prev) =>
        prev
          ? { ...prev, hits: prev.hits.filter((h) => h.file_id !== fileId) }
          : prev,
      );
      const msg = devMode
        ? `검색 결과에서 숨겼어요 (FTS ${receipt.deleted_fts} · 벡터 ${receipt.deleted_vectors}). 원본 파일은 그대로 있어요.`
        : "검색 결과에서 숨겼어요. 원본 파일은 그대로 있어요.";
      setStatusTone("safe");
      setStatusNote(msg);
      onNotify(msg, "safe");
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setStatusTone("blocked");
      setStatusNote(`${friendly.title}. ${friendly.actionHint}`);
      onNotify(`${friendly.title} — ${friendly.actionHint}`, "blocked");
    } finally {
      setBusyFileId(null);
    }
  };

  const activateEntry = (idx: number) => {
    const item = navEntries[idx];
    if (!item) return;
    if (item.kind === "command") {
      item.command.run();
    } else if (item.kind === "batch") {
      onNavigate("ledger");
      onClose();
    } else if (item.kind === "hit") {
      if (item.hit.stale) {
        setStatusTone("pending");
        setStatusNote("위치가 바뀐 파일이에요. 먼저 '다시 읽기'를 눌러 주세요.");
      } else {
        onNotify(`선택한 파일: ${item.hit.basename_nfc}`, "safe");
        onClose();
      }
    }
  };

  // ArrowUp/ArrowDown/Enter navigation (Escape & Tab trap handled by StewardDialog)
  const handleDialogKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (navEntries.length > 0) {
        setActiveIdx((prev) => (prev + 1) % navEntries.length);
      }
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      if (navEntries.length > 0) {
        setActiveIdx((prev) => (prev - 1 + navEntries.length) % navEntries.length);
      }
      return;
    }
    if (e.key === "Enter" && document.activeElement === inputRef.current) {
      if (navEntries.length > 0) {
        e.preventDefault();
        activateEntry(activeIdx);
      }
    }
  };

  if (!open) return null;

  const effectiveMode = searchResult?.mode ?? (vectorEnabled ? "hybrid" : "lexical_only");
  let runningIdx = 0;

  return (
    <StewardDialog
      ariaLabel="파일 검색 및 빠른 실행"
      onClose={onClose}
      size="custom"
      testId="command-palette"
      backdropClassName="steward-dialog-backdrop fixed inset-0 z-50 flex items-start justify-center pt-[10vh] px-4"
      dialogClassName="w-full max-w-2xl overflow-hidden border flex flex-col max-h-[76vh]"
      dialogStyle={{
        borderColor: "var(--border-strong)",
        boxShadow: "var(--shadow-palette)",
      }}
      onKeyDown={handleDialogKeyDown}
    >
        {/* Search Input Header */}
        <div
          className="flex items-center gap-2.5 px-4 py-3 border-b shrink-0"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          <Search size={16} strokeWidth={1.75} style={{ color: "var(--ink-muted)" }} />
          <input
            ref={inputRef}
            data-initial-focus
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="파일 이름, 태그, 내용으로 찾아보세요…"
            className="flex-1 bg-transparent text-[14px] outline-none"
            style={{ color: "var(--ink-primary)" }}
            aria-label="검색어 입력"
            data-testid="command-palette-input"
          />

          <span
            className="px-2 py-0.5 rounded-[4px] border text-[11.5px] font-mono-tabular font-medium shrink-0"
            style={
              effectiveMode === "hybrid"
                ? {
                    background: "var(--shield-tint)",
                    borderColor: "var(--shield-border)",
                    color: "var(--shield)",
                  }
                : {
                    background: "var(--pending-tint)",
                    borderColor: "var(--pending-border)",
                    color: "var(--pending)",
                  }
            }
            data-testid="search-mode-badge"
          >
            {devMode
              ? effectiveMode === "hybrid"
                ? "hybrid"
                : "lexical_only"
              : effectiveMode === "hybrid"
                ? "의미 검색"
                : "빠른 검색"}
          </span>

          {searchResult && (
            <span
              className="font-mono-tabular text-[11.5px] shrink-0"
              style={{ color: "var(--ink-muted)" }}
              data-testid="search-latency-readout"
            >
              {searchResult.latency_ms} ms
            </span>
          )}

          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded-[4px] hover:bg-[var(--bg-hover)]"
            aria-label="닫기"
          >
            <X size={15} />
          </button>
        </div>

        {statusNote && (
          <div
            role="status"
            className="px-4 py-2 border-b text-[12.5px]"
            style={
              statusTone === "blocked"
                ? {
                    background: "var(--blocked-tint)",
                    borderColor: "var(--blocked-border)",
                    color: "var(--blocked)",
                  }
                : statusTone === "pending"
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
            data-testid="palette-status-note"
          >
            {statusNote}
          </div>
        )}

        {/* 3 Grouped Result Lists */}
        <div className="flex-1 overflow-y-auto divide-y divide-[var(--border-hairline)]">
          {/* Group 1: 찾은 파일 */}
          <div className="p-3 space-y-1.5">
            <div className="px-2 flex items-center justify-between text-[11.5px] font-semibold" style={{ color: "var(--ink-muted)" }}>
              <span>찾은 파일</span>
              {searching && <span>찾는 중…</span>}
            </div>

            {query.trim() === "" ? (
              <p className="px-2 py-1.5 text-[12.5px]" style={{ color: "var(--ink-muted)" }}>
                파일 이름이나 태그, 기억나는 단어를 입력해 보세요.
              </p>
            ) : hits.length === 0 && !searching ? (
              <div
                className="px-2 py-1.5 flex items-center gap-2 text-[12.5px]"
                style={{ color: "var(--ink-muted)" }}
              >
                <DahriMascot
                  size={20}
                  state="question"
                  interactive={false}
                  data-testid="palette-empty-mascot"
                />
                <span>찾는 파일이 없어요.</span>
              </div>
            ) : (
              hits.map((hit) => {
                const idx = runningIdx++;
                const selected = activeIdx === idx;
                const isBusy = busyFileId === hit.file_id;
                return (
                  <div
                    key={hit.file_id}
                    className="rounded-[6px] px-2.5 py-2 space-y-1.5 border"
                    style={{
                      background: selected ? "var(--bg-selected)" : "transparent",
                      borderColor: selected ? "var(--accent-border)" : "transparent",
                    }}
                    data-testid={`search-hit-${hit.file_id}`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <button
                        type="button"
                        onMouseEnter={() => setActiveIdx(idx)}
                        onClick={() => activateEntry(idx)}
                        className="flex items-start gap-2 text-left min-w-0 flex-1"
                      >
                        <FileText
                          size={14}
                          className="shrink-0 mt-0.5"
                          style={{ color: "var(--accent)" }}
                        />
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span
                              className="text-[13px] font-medium truncate"
                              style={{ color: "var(--ink-primary)" }}
                            >
                              {hit.basename_nfc}
                            </span>
                            {hit.stale && (
                              <span
                                className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-[4px] text-[10.5px] font-medium border"
                                style={{
                                  background: "var(--pending-tint)",
                                  borderColor: "var(--pending-border)",
                                  color: "var(--pending)",
                                }}
                              >
                                <AlertTriangle size={10} />
                                {devMode ? "위치 바뀜 (stale)" : "위치 바뀜"}
                              </span>
                            )}
                          </div>
                          <div
                            className="font-mono-tabular text-[11.5px] truncate"
                            style={{ color: "var(--ink-muted)" }}
                          >
                            {hit.path}
                          </div>
                          {hit.snippet && (
                            <p
                              className="text-[12px] mt-0.5 line-clamp-1"
                              style={{ color: "var(--ink-secondary)" }}
                            >
                              {hit.snippet}
                            </p>
                          )}
                        </div>
                      </button>

                      <div className="flex flex-wrap items-center justify-end gap-1 shrink-0">
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleRevealFile(hit)}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-[4px] border text-[12px] font-medium bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)] border-[var(--border-strong)] text-[var(--ink-primary)] disabled:opacity-50"
                          title="Finder에서 파일 위치 열기"
                          data-testid={`reveal-hit-${hit.file_id}`}
                        >
                          <FolderOpen size={12} strokeWidth={1.5} aria-hidden="true" />
                          Finder에서 보기
                        </button>
                        {hit.stale && (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleReindex(hit.file_id)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-[4px] border text-[12px] font-medium disabled:opacity-50"
                            style={{
                              background: "var(--accent-tint)",
                              borderColor: "var(--accent-border)",
                              color: "var(--accent)",
                            }}
                            data-testid={`reindex-hit-${hit.file_id}`}
                          >
                            <RefreshCw
                              size={12}
                              strokeWidth={1.5}
                              className={isBusy ? "animate-spin" : ""}
                              aria-hidden="true"
                            />
                            다시 읽기
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handlePurgeIndex(hit.file_id)}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-[4px] border text-[12px] font-medium disabled:opacity-50"
                          style={{
                            background: "var(--blocked-tint)",
                            borderColor: "var(--blocked-border)",
                            color: "var(--blocked)",
                          }}
                          title="검색 결과에서만 빼고 원본 파일은 그대로 둬요"
                          data-testid={`purge-hit-${hit.file_id}`}
                        >
                          <Trash2 size={12} strokeWidth={1.5} aria-hidden="true" />
                          검색 결과에서 숨기기
                        </button>
                      </div>
                    </div>

                    {devMode && (
                      <div className="flex flex-wrap items-center gap-1.5 pl-6 text-[11px] font-mono-tabular">
                        {hit.match_sources.map((src) => (
                          <span
                            key={src}
                            className="px-1.5 py-0.5 rounded-[4px]"
                            style={{
                              background: "var(--bg-subtle)",
                              color: "var(--ink-secondary)",
                            }}
                          >
                            {src}
                          </span>
                        ))}
                        <span style={{ color: "var(--ink-muted)" }}>
                          RRF {hit.rrf_score.toFixed(4)}
                        </span>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>

          {/* Group 2: 정리 내역 */}
          <div className="p-3 space-y-1">
            <div className="px-2 text-[11.5px] font-semibold" style={{ color: "var(--ink-muted)" }}>
              정리 내역
            </div>
            {matchingBatches.length === 0 ? (
              <p className="px-2 py-1 text-[12px]" style={{ color: "var(--ink-muted)" }}>
                일치하는 정리 내역이 없어요.
              </p>
            ) : (
              matchingBatches.map((batch) => {
                const idx = runningIdx++;
                const selected = activeIdx === idx;
                return (
                  <button
                    key={batch.batch_id}
                    type="button"
                    onMouseEnter={() => setActiveIdx(idx)}
                    onClick={() => activateEntry(idx)}
                    className="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-[6px] text-left text-[12.5px]"
                    style={{
                      background: selected ? "var(--bg-selected)" : "transparent",
                    }}
                  >
                    <span className="flex items-center gap-2 font-mono-tabular">
                      <BookOpenCheck size={13} style={{ color: "var(--shield)" }} />
                      <span style={{ color: "var(--ink-primary)" }}>
                        {devMode ? batch.batch_id : batch.summary_title || batch.batch_id}
                      </span>
                    </span>
                    <span className="font-mono-tabular text-[11.5px]" style={{ color: "var(--ink-muted)" }}>
                      {devMode
                        ? batch.status
                        : (BATCH_STATUS_KO[batch.status] ?? batch.status)}{" "}
                      · {batch.entries.length}건
                    </span>
                  </button>
                );
              })
            )}
          </div>

          {/* Group 3: 빠른 실행 */}
          <div className="p-3 space-y-1">
            <div className="px-2 text-[11.5px] font-semibold" style={{ color: "var(--ink-muted)" }}>
              빠른 실행
            </div>
            {quickCommands.map((cmd) => {
              const Icon = cmd.icon;
              const idx = runningIdx++;
              const selected = activeIdx === idx;
              return (
                <button
                  key={cmd.id}
                  type="button"
                  onMouseEnter={() => setActiveIdx(idx)}
                  onClick={() => activateEntry(idx)}
                  className="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-[6px] text-left text-[12.5px]"
                  style={{
                    background: selected ? "var(--bg-selected)" : "transparent",
                  }}
                  data-testid={`palette-${cmd.id}`}
                >
                  <span className="flex items-center gap-2" style={{ color: "var(--ink-primary)" }}>
                    <Icon size={13} strokeWidth={1.5} style={{ color: "var(--accent)" }} />
                    <span>{cmd.label}</span>
                  </span>
                  <span className="font-mono-tabular text-[11.5px]" style={{ color: "var(--ink-muted)" }}>
                    {cmd.hint}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Footer Hints */}
        <div
          className="px-4 py-2 border-t flex items-center justify-between text-[11.5px] shrink-0"
          style={{
            background: "var(--bg-shell)",
            borderColor: "var(--border-hairline)",
            color: "var(--ink-muted)",
          }}
        >
          <span className="inline-flex items-center gap-1 font-mono-tabular">
            {devMode ? "SQLite FTS5" : null}
          </span>
          <span className="flex items-center gap-2">
            <span>
              <kbd className="kbd-cap">↑</kbd> <kbd className="kbd-cap">↓</kbd> 이동
            </span>
            <span>
              <kbd className="kbd-cap">Enter</kbd> 실행
            </span>
            <span>
              <kbd className="kbd-cap">Esc</kbd> 닫기
            </span>
          </span>
        </div>
    </StewardDialog>
  );
}
