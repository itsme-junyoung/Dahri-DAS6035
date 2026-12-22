import { getBridge } from "../lib/conversation";
import { productScope } from "../lib/productScope";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Bell,
  CheckCircle2,
  Code2,
  Compass,
  Cpu,
  Folder,
  Moon,
  Repeat2,
  SlidersHorizontal,
  Sun,
  Terminal,
  X,
} from "lucide-react";
import { GovernanceScopePanel } from "./GovernanceScopePanel";
import { ModelSettingsContent } from "./ModelProfileBadge";
import { RestoreCare } from "./RestoreCare";
import { StewardDialog } from "./steward/StewardDialog";
import { StewardSettingsPanel } from "./steward/StewardSettingsPanel";
import { dahriApi } from "../lib/apiClient";
import {
  applyUndoOverlay,
  canUndoCareItem,
  periods,
  ruleFor,
  verifyCareUndo,
} from "../lib/careModel";
import { useDevMode } from "../lib/devMode";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import type {
  CareBoard,
  CareItem,
  GovernanceResponse,
  NotifyFn,
  StewardConfig,
  WatchSubjectSummary,
} from "../lib/types";

export type SettingsTab =
  | "general"
  | "models"
  | "governance"
  | "care"
  | "notifications"
  | "developer";

interface TabMeta {
  id: SettingsTab;
  label: string;
  icon: typeof SlidersHorizontal;
}

const SETTINGS_TABS: TabMeta[] = [
  { id: "general", label: "일반", icon: SlidersHorizontal },
  { id: "models", label: "AI 모델", icon: Cpu },
  { id: "governance", label: "폴더 · 보호", icon: Folder },
  { id: "care", label: "내 Mac 관리", icon: Repeat2 },
  { id: "notifications", label: "알림 설정", icon: Bell },
  { id: "developer", label: "개발자", icon: Code2 },
];

export interface SettingsDialogProps {
  activeTab: SettingsTab;
  onSelectTab: (tab: SettingsTab) => void;
  onClose: () => void;
  theme: "light" | "dark";
  onThemeChange: (next: "light" | "dark") => void;
  showPhotos: boolean;
  onTogglePhotos: () => void;
  onOpenGuide: () => void;
  governance: GovernanceResponse | null;
  onGovernanceChange: () => Promise<void>;
  onJumpToStorageAudit: () => void;
  stewardRefreshSeq: number;
  notificationCountToday?: number;
  onChanged: () => void;
  onRefresh?: () => void;
  onNotify: NotifyFn;
  onOpenCareOffer: () => void;
  onOpenHistory: (batchId?: string) => void;
  debugConsoleOpen: boolean;
  onToggleDebugConsole: (next: boolean) => void;
}

function careDate(iso: string) {
  return new Date(iso).toLocaleString("ko-KR", {
    month: "long",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

interface CareSettingsPanelProps {
  refreshSeq: number;
  onChanged: () => void;
  onRefresh?: () => void;
  onNotify: NotifyFn;
  onOpenCareOffer: () => void;
  onOpenHistory: (batchId?: string) => void;
  onBusyChange: (busy: boolean) => void;
}

// Mounted only while the user has opted into all three settings. A fresh
// read on mount also covers Quit & Reopen, where there is no prior window.
function TrashAccessStatus() {
  const [access, setAccess] = useState<boolean | null>();
  const [manual, setManual] = useState(false);
  const revision = useRef(0);
  const check = useCallback(async () => {
    const current = ++revision.current;
    const result = await dahriApi.getTrashAccess().catch(() => null);
    if (current === revision.current) setAccess(typeof result === "boolean" ? result : null);
  }, []);

  useEffect(() => {
    void check();
    window.addEventListener("focus", check);
    window.addEventListener("dahri-trash-access", check);
    return () => {
      ++revision.current;
      window.removeEventListener("focus", check);
      window.removeEventListener("dahri-trash-access", check);
    };
  }, [check]);

  const bridge = getBridge();
  const open = async () => {
    const opened = await bridge?.postMessage({ op: "openDiskSettings" }).catch(() => false);
    setManual(!opened);
  };

  return <div className="mt-2 space-y-1 text-[13px]">
    <div role="status">
      {access === true ? (
        <span className="inline-flex items-center gap-1.5" style={{ color: "var(--safe)" }}>
          <CheckCircle2 size={15} aria-hidden="true" />휴지통 접근 가능
        </span>
      ) : access === false ? (
        manual || !bridge
          ? "시스템 설정 → 개인정보 보호 및 보안 → 전체 디스크 접근 권한에서 Dahri를 켜세요."
          : "휴지통을 읽을 수 없습니다. macOS가 요청하면 ‘종료 후 다시 열기’를 선택하세요."
      ) : access === null ? "접근 상태를 확인하지 못했습니다." : "휴지통 접근 확인 중…"}
    </div>
    {access === false && bridge &&
      <button type="button" className="steward-link mr-3" onClick={() => void open()}>시스템 설정 열기</button>}
    {(access === false || access === null) &&
      <button type="button" className="steward-link" onClick={() => void check()}>다시 확인</button>}
  </div>;
}

function CareSettingsPanel({
  refreshSeq,
  onChanged,
  onRefresh,
  onNotify,
  onOpenCareOffer,
  onOpenHistory,
  onBusyChange,
}: CareSettingsPanelProps) {
  const [board, setBoard] = useState<CareBoard | null | undefined>(undefined);
  const [stewardConfig, setStewardConfig] = useState<StewardConfig | null>(null);
  const [screenshotCareError, setScreenshotCareError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [undoResults, setUndoResults] = useState<Record<string, CareItem>>({});
  const [reloadSeq, setReloadSeq] = useState(0);
  const working = useRef(false);
  const skipRefreshOnce = useRef(false);

  useEffect(() => {
    onBusyChange(busy);
    return () => onBusyChange(false);
  }, [busy, onBusyChange]);

  useEffect(() => {
    let active = true;
    void dahriApi
      .getStewardSettings()
      .then((config) => {
        if (active) {
          setStewardConfig(config);
          setScreenshotCareError("");
        }
      })
      .catch(() => {
        if (active) setStewardConfig((prev) => prev ?? null);
      });
    return () => {
      active = false;
    };
  }, [refreshSeq, reloadSeq]);

  useEffect(() => {
    if (skipRefreshOnce.current) {
      skipRefreshOnce.current = false;
      return;
    }
    let active = true;
    void dahriApi
      .getCare()
      .then((value) => {
        if (!active) return;
        setBoard(Array.isArray(value?.items) ? value : null);
      })
      .catch(() => {
        if (active) setBoard(null);
      });
    return () => {
      active = false;
    };
  }, [refreshSeq, reloadSeq]);

  const run = useCallback(async (action: () => Promise<void>) => {
    if (working.current) return;
    working.current = true;
    setBusy(true);
    try {
      await action();
    } finally {
      working.current = false;
      setBusy(false);
    }
  }, []);

  const offer = board?.items.find(
    (row) => row.status === "pending" || row.status === "running",
  );
  const recent = applyUndoOverlay(board?.recent ?? [], undoResults);

  const check = () => {
    void run(async () => {
      setNotice("연결한 폴더 점검 중…");
      try {
        const next = await dahriApi.checkCare();
        if (!Array.isArray(next?.items)) throw new Error("Missing care board");
        setBoard(next);
        setNotice(
          next.check_notice || next.project_notice || next.items.length
            ? ""
            : "새 제안이 없습니다.",
        );
        skipRefreshOnce.current = true;
        onChanged();
      } catch {
        setNotice("점검 결과를 확인하지 못했습니다.");
      }
    });
  };

  const stop = (id: string) => {
    void run(async () => {
      try {
        await dahriApi.stopCareRule(id);
        setNotice("반복을 중지했습니다.");
      } catch {
        setNotice("반복 중지 여부를 확인하지 못했습니다.");
      }
      onChanged();
    });
  };

  const undo = (entry: CareItem) => {
    const batch = entry.batch_id;
    if (!batch || !canUndoCareItem(entry)) {
      return;
    }
    void run(async () => {
      let undoError: unknown;
      const result = await dahriApi.undoBatch(batch).catch((error) => {
        undoError = error;
        return undefined;
      });
      setUndoResults((previous) => ({
        ...previous,
        [batch]: verifyCareUndo(entry, result, undoError),
      }));
      if (onRefresh) {
        onRefresh();
      } else {
        onChanged();
      }
    });
  };

  const proactiveScreenshotCare = Boolean(
    stewardConfig?.proactive_screenshot_care ?? false,
  );
  const trashSentinelEnabled = Boolean(
    stewardConfig?.trash_sentinel_enabled ?? true,
  );
  const trashSentinelWatchTrash = Boolean(
    stewardConfig?.trash_sentinel_watch_trash ?? false,
  );

  const watchTrash = Boolean(stewardConfig?.enabled && trashSentinelEnabled && trashSentinelWatchTrash);
  const updateStewardToggle = (
    patch: Partial<StewardConfig>,
    notifyMessage: string,
  ) => {
    if (!stewardConfig) return;
    void run(async () => {
      setScreenshotCareError("");
      try {
        const updated = await dahriApi.updateStewardSettings(patch);
        setStewardConfig(updated);
        onChanged();
        onNotify(notifyMessage, "safe");
      } catch (err) {
        const msg = formatApiErrorKo(err).title;
        setScreenshotCareError(msg);
        onNotify(msg, "blocked");
      }
    });
  };

  const toggleScreenshotCare = () => {
    const nextValue = !proactiveScreenshotCare;
    updateStewardToggle(
      { proactive_screenshot_care: nextValue },
      nextValue
        ? "스크린샷 정리 제안을 켰습니다."
        : "스크린샷 정리 제안을 껐습니다.",
    );
  };

  const toggleTrashSentinelEnabled = () => {
    const nextValue = !trashSentinelEnabled;
    updateStewardToggle(
      { trash_sentinel_enabled: nextValue },
      nextValue
        ? "남은 파일 안내를 켰습니다."
        : "남은 파일 안내를 껐습니다.",
    );
  };

  const toggleTrashSentinelWatchTrash = () => {
    const nextValue = !trashSentinelWatchTrash;
    updateStewardToggle(
      { trash_sentinel_watch_trash: nextValue },
      nextValue
        ? "휴지통 확인을 켰습니다."
        : "휴지통 확인을 껐습니다.",
    );
  };

  return (
    <div className="space-y-4" data-testid="care-settings-panel">
      {productScope.screenshots && <div
        className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b"
        style={{ borderColor: "var(--border-hairline)" }}
        data-testid="care-proactive-screenshot-section"
      >
        <div className="space-y-0.5 min-w-0 flex-1">
          <div className="text-[14px] font-medium" style={{ color: "var(--ink-primary)" }}>
            스크린샷 정리 제안
          </div>
          <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
            미정리 스크린샷이 10장 이상이면 홈에서 제안합니다. 거절하면 24시간 동안 다시 묻지 않습니다.
          </p>
          {screenshotCareError && (
            <p role="alert" className="text-[12px]" style={{ color: "var(--blocked)" }}>
              {screenshotCareError}
            </p>
          )}
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={proactiveScreenshotCare}
          aria-label="스크린샷 정리 제안"
          disabled={busy || !stewardConfig}
          onClick={toggleScreenshotCare}
          className="steward-button min-w-[72px]"
          style={
            proactiveScreenshotCare
              ? {
                  background: "var(--accent-tint)",
                  borderColor: "var(--accent-border)",
                  color: "var(--accent)",
                }
              : undefined
          }
          data-testid="settings-proactive-screenshot-care-switch"
        >
          {proactiveScreenshotCare ? "켬" : "끔"}
        </button>
      </div>}

      {/* Trash Sentinel Toggle (Default ON, no FDA needed) */}
      <div
        className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b"
        style={{ borderColor: "var(--border-hairline)" }}
        data-testid="care-trash-sentinel-enabled-section"
      >
        <div className="space-y-0.5 min-w-0 flex-1">
          <div className="text-[14px] font-medium" style={{ color: "var(--ink-primary)" }}>
            앱 삭제 후 남은 파일 안내
          </div>
          <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
            남은 캐시와 설정 파일을 휴지통으로 옮길지 묻습니다.
          </p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={trashSentinelEnabled}
          aria-label="앱 삭제 후 남은 파일 안내"
          disabled={busy || !stewardConfig}
          onClick={toggleTrashSentinelEnabled}
          className="steward-button min-w-[72px]"
          style={
            trashSentinelEnabled
              ? {
                  background: "var(--accent-tint)",
                  borderColor: "var(--accent-border)",
                  color: "var(--accent)",
                }
              : undefined
          }
          data-testid="settings-trash-sentinel-enabled-switch"
        >
          {trashSentinelEnabled ? "켬" : "끔"}
        </button>
      </div>

      <label className="flex items-center gap-3 text-[14px]">
        <input type="checkbox" role="switch" checked={!!stewardConfig?.measure_icloud}
          disabled={busy || !stewardConfig}
          onChange={event => updateStewardToggle({ measure_icloud: event.target.checked }, "iCloud 점검 설정을 저장했습니다.")} />
        이 Mac에 저장된 iCloud Drive 파일의 용량도 점검
      </label>

      {/* Trash Sentinel Auxiliary ~/.Trash Watch Toggle (Default OFF, FDA required) */}
      <div
        className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b"
        style={{ borderColor: "var(--border-hairline)" }}
        data-testid="care-trash-sentinel-watch-trash-section"
      >
        <div className="space-y-0.5 min-w-0 flex-1">
          <div className="text-[14px] font-medium" style={{ color: "var(--ink-primary)" }}>
            휴지통도 확인
          </div>
          <p id="trash-access-hint" className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
            휴지통에 버린 앱을 찾습니다. 전체 디스크 접근 권한은 다른 앱의 데이터에도 적용됩니다.
          </p>
          {trashSentinelWatchTrash && (watchTrash ? <TrashAccessStatus /> : (
            <p role="status" className="text-[13px]">자동 점검과 남은 파일 안내를 켜야 확인할 수 있습니다.</p>
          ))}
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={trashSentinelWatchTrash}
          aria-label="휴지통도 확인"
          aria-describedby="trash-access-hint"
          disabled={busy || !stewardConfig || !trashSentinelEnabled}
          onClick={toggleTrashSentinelWatchTrash}
          className="steward-button min-w-[72px]"
          style={
            trashSentinelWatchTrash
              ? {
                  background: "var(--accent-tint)",
                  borderColor: "var(--accent-border)",
                  color: "var(--accent)",
                }
              : undefined
          }
          data-testid="settings-trash-sentinel-watch-trash-switch"
        >
          {trashSentinelWatchTrash ? "켬" : "끔"}
        </button>
      </div>

      <div className="care-settings">
        {board === undefined ? (
        <p>정리 내역 확인 중…</p>
      ) : board === null ? (
        <p role="alert">
          정리 내역을 불러오지 못했습니다.{" "}
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setBoard(undefined);
              setReloadSeq((n) => n + 1);
            }}
          >
            다시 확인
          </button>
        </p>
      ) : (
        <>
          <div className="care-row">
            <span>
              {offer ? offer.label : "연결한 폴더"}
            </span>
            {offer && (
              <button
                type="button"
                disabled={busy}
                onClick={onOpenCareOffer}
              >
                제안 확인
              </button>
            )}
            <button type="button" disabled={busy} onClick={check}>
              지금 점검
            </button>
          </div>
          {notice && <p role="status">{notice}</p>}
          <h3>반복해서 맡긴 일</h3>
          {!board.rules.length && <p>등록된 작업이 없습니다.</p>}
          {board.rules.map((rule) => (
            <div key={rule.id} className="care-row">
              <div>
                <strong>{rule.label}</strong>
                <p>
                  {periods[rule.days]} ·{" "}
                  {rule.mode === "auto" ? "자동 정리" : "매번 먼저 묻기"}
                </p>
                <p>다음 점검 {careDate(rule.next_due)}</p>
                <p>{rule.scope_label}</p>
              </div>
              <button
                type="button"
                disabled={busy}
                aria-description={rule.label}
                onClick={() => stop(rule.id)}
              >
                중지
              </button>
            </div>
          ))}
          {!!recent.length && (
            <>
              <h3>최근 결과</h3>
              {recent.map((entry) => (
                <div key={entry.id} className="care-row">
                  <div>
                    <strong>
                      {entry.automatic && "자동 정리 · "}
                      {entry.label}
                    </strong>
                    <p>{entry.message}</p>
                    <p>{careDate(entry.updated_at)}</p>
                    {entry.status === "done" &&
                      entry.batch_id &&
                      ruleFor(entry, board.rules) && (
                        <p>복원하면 반복도 중지됩니다.</p>
                      )}
                  </div>
                  <RestoreCare
                    item={entry}
                    busy={busy}
                    label="원래 위치로 복원"
                    onUndo={undo}
                    onHistory={onOpenHistory}
                  />
                </div>
              ))}
            </>
          )}
          {board.check_notice && <p role="status">{board.check_notice}</p>}
          {board.project_notice &&
            board.check_notice !== board.project_notice && (
              <p>{board.project_notice}</p>
            )}
          {!!board.projects.length && (
            <details>
              <summary>프로젝트 상태</summary>
              {board.projects.map((row, i) => (
                <div key={i} className="care-row">
                  <span>
                    {row.project} · {row.folder}
                  </span>
                  <p>{row.status}</p>
                </div>
              ))}
            </details>
          )}
        </>
      )}
      </div>
    </div>
  );
}

function NotificationSettingsTab({
  stewardRefreshSeq,
  notificationCountToday,
  onChanged,
  onNotify,
}: {
  stewardRefreshSeq: number;
  notificationCountToday?: number;
  onChanged: () => void;
  onNotify: NotifyFn;
}) {
  const [subjects, setSubjects] = useState<WatchSubjectSummary[]>([]);
  useEffect(() => {
    let active = true;
    void dahriApi
      .listStewardSubjects()
      .then((value) => {
        if (active) setSubjects(value);
      })
      .catch(() => {
        if (active) onNotify("점검 항목을 불러오지 못했습니다.", "pending");
      });
    return () => {
      active = false;
    };
  }, [stewardRefreshSeq, onNotify]);

  return (
    <StewardSettingsPanel
      subjects={subjects}
      notificationCountToday={notificationCountToday}
      refreshSeq={stewardRefreshSeq}
      onChanged={onChanged}
      onNotify={onNotify}
    />
  );
}

export function SettingsDialog({
  activeTab,
  onSelectTab,
  onClose,
  theme,
  onThemeChange,
  showPhotos,
  onTogglePhotos,
  onOpenGuide,
  governance,
  onGovernanceChange,
  onJumpToStorageAudit,
  stewardRefreshSeq,
  notificationCountToday,
  onChanged,
  onRefresh,
  onNotify,
  onOpenCareOffer,
  onOpenHistory,
  debugConsoleOpen,
  onToggleDebugConsole,
}: SettingsDialogProps) {
  const { devMode, toggleDevMode } = useDevMode();
  const [dialogBusy, setDialogBusy] = useState(false);

  const activeMeta =
    SETTINGS_TABS.find((t) => t.id === activeTab) ?? SETTINGS_TABS[0];

  return (
    <StewardDialog
      size="lg"
      titleId="settings-dialog-title"
      testId="settings-dialog"
      onClose={onClose}
      busy={dialogBusy}
    >
      {/* Left Tab Rail */}
      <div
        className="sm:w-[208px] shrink-0 border-b sm:border-b-0 sm:border-r p-3 flex flex-col gap-2"
        style={{
          background: "var(--bg-shell)",
          borderColor: "var(--border-hairline)",
        }}
      >
        <div className="px-2 py-1 flex items-center justify-between">
          <h2
            id="settings-dialog-title"
            className="text-[15px] font-semibold tracking-[-0.015em]"
            style={{ color: "var(--ink-primary)" }}
          >
            설정
          </h2>
        </div>
        <div
          role="tablist"
          aria-label="설정 분류"
          className="flex sm:flex-col gap-1 overflow-x-auto sm:overflow-visible"
        >
          {SETTINGS_TABS.map((tab) => {
            const Icon = tab.icon;
            const selected = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                id={`settings-tab-${tab.id}`}
                aria-selected={selected}
                aria-controls={`settings-panel-${tab.id}`}
                disabled={dialogBusy}
                onClick={() => {
                  if (!dialogBusy) onSelectTab(tab.id);
                }}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-[6px] text-[13px] font-medium whitespace-nowrap transition-colors disabled:opacity-50 text-left cursor-pointer"
                style={{
                  background: selected ? "var(--accent-tint)" : "transparent",
                  color: selected ? "var(--accent)" : "var(--ink-primary)",
                }}
                data-testid={`settings-tab-${tab.id}`}
              >
                <Icon size={15} strokeWidth={1.7} className="shrink-0" aria-hidden="true" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Right Scrollable Content Pane */}
      <div className="flex-1 min-w-0 min-h-0 flex flex-col">
        <div
          className="px-5 py-3.5 border-b flex items-center justify-between gap-2 shrink-0"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          <h3
            className="text-[16px] font-semibold tracking-[-0.015em]"
            style={{ color: "var(--ink-primary)" }}
          >
            {activeMeta.label}
          </h3>
          <button
            type="button"
            aria-label="설정 닫기"
            disabled={dialogBusy}
            data-initial-focus
            onClick={onClose}
            className="grid size-8 place-items-center rounded-[6px] text-[var(--ink-secondary)] hover:bg-[var(--bg-hover)] disabled:opacity-45 cursor-pointer"
          >
            <X size={17} />
          </button>
        </div>

        <div
          role="tabpanel"
          id={`settings-panel-${activeTab}`}
          aria-labelledby={`settings-tab-${activeTab}`}
          className="flex-1 min-h-0 overflow-y-auto p-5"
        >
          {activeTab === "general" && (
            <div className="space-y-5">
              {/* Theme */}
              <div
                className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b"
                style={{ borderColor: "var(--border-hairline)" }}
              >
                <div className="space-y-0.5">
                  <div className="text-[14px] font-medium" style={{ color: "var(--ink-primary)" }}>
                    화면 테마
                  </div>
                </div>
                <div className="steward-segments" role="group" aria-label="화면 테마 선택">
                  <button
                    type="button"
                    aria-pressed={theme === "light"}
                    onClick={() => onThemeChange("light")}
                    className="inline-flex items-center gap-1.5"
                  >
                    <Sun size={13} aria-hidden="true" />
                    <span>라이트</span>
                  </button>
                  <button
                    type="button"
                    aria-pressed={theme === "dark"}
                    onClick={() => onThemeChange("dark")}
                    className="inline-flex items-center gap-1.5"
                  >
                    <Moon size={13} aria-hidden="true" />
                    <span>다크</span>
                  </button>
                </div>
              </div>

              {/* Photo Preview */}
              <div
                className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b"
                style={{ borderColor: "var(--border-hairline)" }}
              >
                <div className="space-y-0.5">
                  <div className="text-[14px] font-medium" style={{ color: "var(--ink-primary)" }}>
                    사진 미리보기
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={showPhotos}
                  aria-label="사진 미리보기"
                  onClick={onTogglePhotos}
                  className="steward-button min-w-[72px]"
                  style={
                    showPhotos
                      ? {
                          background: "var(--accent-tint)",
                          borderColor: "var(--accent-border)",
                          color: "var(--accent)",
                        }
                      : undefined
                  }
                  data-testid="settings-photo-preview-switch"
                >
                  {showPhotos ? "켬" : "끔"}
                </button>
              </div>

              {/* Onboarding Guide */}
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-0.5">
                  <div className="text-[14px] font-medium" style={{ color: "var(--ink-primary)" }}>
                    시작 가이드
                  </div>
                  <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                    샘플로 파일 정리와 복원을 연습합니다.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={onOpenGuide}
                  className="steward-button"
                  data-testid="settings-open-guide-button"
                >
                  <Compass size={14} aria-hidden="true" />
                  <span>시작 가이드 열기</span>
                </button>
              </div>
            </div>
          )}

          {activeTab === "models" && (
            <ModelSettingsContent
              onClose={onClose}
              onBusyChange={setDialogBusy}
            />
          )}

          {activeTab === "governance" && (
            <GovernanceScopePanel
              governance={governance}
              onGovernanceChange={onGovernanceChange}
              onJumpToStorageAudit={onJumpToStorageAudit}
              onNotify={onNotify}
            />
          )}

          {activeTab === "care" && (
            <CareSettingsPanel
              refreshSeq={stewardRefreshSeq}
              onChanged={onChanged}
              onRefresh={onRefresh}
              onNotify={onNotify}
              onOpenCareOffer={onOpenCareOffer}
              onOpenHistory={onOpenHistory}
              onBusyChange={setDialogBusy}
            />
          )}

          {activeTab === "notifications" && (
            <NotificationSettingsTab
              notificationCountToday={notificationCountToday}
              stewardRefreshSeq={stewardRefreshSeq}
              onChanged={onChanged}
              onNotify={onNotify}
            />
          )}

          {activeTab === "developer" && (
            <div className="space-y-5">
              {/* Developer Mode Toggle */}
              <div
                className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b"
                style={{ borderColor: "var(--border-hairline)" }}
              >
                <div className="space-y-0.5 min-w-0 flex-1">
                  <div className="text-[14px] font-medium" style={{ color: "var(--ink-primary)" }}>
                    개발자 정보
                  </div>
                  <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                    모델 ID, API 경로, SQLite FTS5 상태와 로그를 표시합니다.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={toggleDevMode}
                  aria-pressed={devMode}
                  aria-label={devMode ? "개발자 정보 켬" : "개발자 정보 끔"}
                  className="steward-button min-w-[78px]"
                  style={
                    devMode
                      ? {
                          background: "var(--accent-tint)",
                          borderColor: "var(--accent-border)",
                          color: "var(--accent)",
                        }
                      : undefined
                  }
                  data-testid="dev-mode-toggle"
                >
                  <Code2 size={14} aria-hidden="true" />
                  <span>{devMode ? "켬" : "끔"}</span>
                </button>
              </div>

              {/* Live Debug Log Console Toggle */}
              <div
                className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b"
                style={{ borderColor: "var(--border-hairline)" }}
              >
                <div className="space-y-0.5 min-w-0 flex-1">
                  <div className="text-[14px] font-medium" style={{ color: "var(--ink-primary)" }}>
                    실시간 로그
                  </div>
                  {!devMode && <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                    먼저 ‘개발자 정보’를 켜세요.
                  </p>}
                </div>
                <button
                  type="button"
                  disabled={!devMode}
                  aria-pressed={devMode && debugConsoleOpen}
                  onClick={() => onToggleDebugConsole(!debugConsoleOpen)}
                  className="steward-button min-w-[78px]"
                  style={
                    devMode && debugConsoleOpen
                      ? {
                          background: "var(--accent-tint)",
                          borderColor: "var(--accent-border)",
                          color: "var(--accent)",
                        }
                      : undefined
                  }
                  data-testid="settings-debug-console-toggle"
                >
                  <Terminal size={14} aria-hidden="true" />
                  <span>{devMode && debugConsoleOpen ? "펼침" : "접힘"}</span>
                </button>
              </div>

              {/* Loopback Diagnostic Summary */}
              <div
                className="rounded-[6px] p-3.5 space-y-1"
                style={{
                  background: "var(--bg-canvas)",
                }}
              >
                <div className="text-[12.5px] font-medium" style={{ color: "var(--ink-secondary)" }}>
                  로컬 백엔드 연결
                </div>
                <p
                  className="font-mono-tabular text-[13px]"
                  style={{ color: "var(--ink-primary)" }}
                  data-testid="settings-loopback-summary"
                >
                  {window.location.host || "127.0.0.1:47821"} · Loopback
                </p>
              </div>
            </div>
          )}
        </div>
      </div>
    </StewardDialog>
  );
}
