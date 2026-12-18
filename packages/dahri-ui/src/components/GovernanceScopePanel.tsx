import { productScope } from "../lib/productScope";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  FolderPlus,
  FolderTree,
  HardDrive,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { dahriApi } from "../lib/apiClient";
import { useDevMode } from "../lib/devMode";
import { formatApiErrorKo, type FriendlyErrorKo } from "../lib/errorEmpathy";
import {
  CANONICAL_DEST_META,
  type CanonicalDestId,
  type GovernanceResponse,
  type OrganizationMode,
} from "../lib/types";

export type GovernanceNotifyFn = (
  message: string,
  tone?: "safe" | "pending" | "blocked",
  action?: { label: string; onClick: () => void },
) => void;

export interface GovernanceScopePanelProps {
  governance: GovernanceResponse | null;
  onGovernanceChange?: () => Promise<void>;
  onJumpToStorageAudit?: () => void;
  onNotify?: GovernanceNotifyFn;
}

const CANONICAL_ORDER: CanonicalDestId[] = [
  "courses",
  "dev_errors",
  "receipts_admin",
  "papers_ref",
  "design_ui",
  "projects",
  "archive",
];

const MAX_W3_DIAGNOSTIC_ROOTS = 5;

const GOVERNANCE_MODE_OPTIONS: Array<{
  id: OrganizationMode;
  title: string;
  shortLabel: string;
  recommended?: boolean;
  description: string;
}> = [
  {
    id: "tag_in_place",
    title: "태그만 붙이기",
    shortLabel: "태그만",
    description:
      "파일 위치와 이름은 그대로 두고 Finder 태그를 달고 검색할 수 있게 정리해요.",
  },
  {
    id: "rename_in_place",
    title: "이름만 다듬기",
    shortLabel: "이름만 다듬기",
    recommended: true,
    description:
      "파일을 옮기지 않고 이름을 알기 쉽게 바꾸고 태그를 붙여요.",
  },
  {
    id: "move_and_rename",
    title: "폴더로 옮기고 이름 다듬기",
    shortLabel: "폴더로 옮기고 이름 다듬기",
    description:
      "주제별 폴더로 모으면서 파일명과 태그를 함께 정리해요.",
  },
];

function resolveGovernanceMode(gov: GovernanceResponse | null): OrganizationMode {
  if (gov?.organization_mode) {
    return gov.organization_mode;
  }
  return gov?.soft_organize_default ? "tag_in_place" : "move_and_rename";
}

export function GovernanceScopePanel({
  governance,
  onGovernanceChange,
  onJumpToStorageAudit,
  onNotify,
}: GovernanceScopePanelProps) {
  const { devMode } = useDevMode();
  const [localGov, setLocalGov] = useState<GovernanceResponse | null>(governance);
  const [loading, setLoading] = useState<boolean>(governance === null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [newRootPath, setNewRootPath] = useState("");
  const [newW3RootPath, setNewW3RootPath] = useState("");
  const [errorInfo, setErrorInfo] = useState<FriendlyErrorKo | null>(null);

  useEffect(() => {
    if (governance !== null) {
      setLocalGov(governance);
      setLoading(false);
    }
  }, [governance]);

  const fetchGovernance = useCallback(async () => {
    setLoading(true);
    setErrorInfo(null);
    try {
      const data = await dahriApi.getGovernance();
      setLocalGov(data);
    } catch (err) {
      setErrorInfo(formatApiErrorKo(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (governance === null) {
      void fetchGovernance();
    }
  }, [governance, fetchGovernance]);

  const activeGov = localGov ?? governance;
  const managedRoots = activeGov?.w1_managed_roots ?? [];
  const canRemoveRoot = managedRoots.length > 1;
  const organizationMode = resolveGovernanceMode(activeGov);
  const rootModes = activeGov?.root_organization_modes ?? {};
  const w3Roots = activeGov?.w3_diagnostic_roots ?? [];
  const recommendedW3Roots = activeGov?.recommended_w3_roots ?? [];
  const connectedW3Set = new Set(w3Roots.map((r) => r.path));
  const unconnectedRecommendedW3 = recommendedW3Roots.filter(
    (r) => !r.already_connected && !connectedW3Set.has(r.path),
  );
  const detectedScreenshotDir = activeGov?.detected_screenshot_dir ?? null;
  const screenshotDirManaged = Boolean(activeGov?.screenshot_dir_managed);
  const screenshotDirBlockedReason = activeGov?.screenshot_dir_blocked_reason ?? null;

  const handleAddRoot = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = newRootPath.trim();
    if (!trimmed || !activeGov || busyAction !== null) return;

    setBusyAction("add-root");
    setErrorInfo(null);
    try {
      const currentPaths = activeGov.w1_managed_roots.map((r) => r.path);
      const updated = await dahriApi.patchGovernance({
        w1_managed_roots: [...currentPaths, trimmed],
      });
      setLocalGov(updated);
      setNewRootPath("");
      onNotify?.("정리할 폴더를 추가했어요.", "safe");
      await onGovernanceChange?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      onNotify?.(friendly.title, "blocked");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRemoveRoot = async (targetPath: string) => {
    if (!activeGov || !canRemoveRoot || busyAction !== null) return;

    setBusyAction(`remove:${targetPath}`);
    setErrorInfo(null);
    try {
      const remaining = activeGov.w1_managed_roots
        .map((r) => r.path)
        .filter((p) => p !== targetPath);
      const updated = await dahriApi.patchGovernance({
        w1_managed_roots: remaining,
      });
      setLocalGov(updated);
      onNotify?.("정리할 폴더에서 뺐어요. 원래 파일은 그대로 있어요.", "pending");
      await onGovernanceChange?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      onNotify?.(friendly.title, "blocked");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSelectOrganizationMode = async (mode: OrganizationMode) => {
    if (!activeGov || busyAction !== null) return;
    const opt = GOVERNANCE_MODE_OPTIONS.find((m) => m.id === mode);

    setBusyAction(`org-mode:${mode}`);
    setErrorInfo(null);
    try {
      const updated = await dahriApi.patchGovernance({
        organization_mode: mode,
      });
      setLocalGov(updated);
      onNotify?.(
        `기본 정리 방식을 '${opt?.title ?? mode}'로 바꿨어요.`,
        "safe",
      );
      await onGovernanceChange?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      onNotify?.(friendly.title, "blocked");
    } finally {
      setBusyAction(null);
    }
  };

  const handleChangeRootMode = async (
    rootPath: string,
    nextValue: OrganizationMode | "",
  ) => {
    if (!activeGov || busyAction !== null) return;
    const nextMap: Record<string, OrganizationMode> = { ...rootModes };
    if (nextValue === "") {
      delete nextMap[rootPath];
    } else {
      nextMap[rootPath] = nextValue;
    }

    setBusyAction(`root-mode:${rootPath}`);
    setErrorInfo(null);
    try {
      const updated = await dahriApi.patchGovernance({
        root_organization_modes: nextMap,
      });
      setLocalGov(updated);
      onNotify?.(
        nextValue === ""
          ? "이 폴더는 기본 정리 방식을 따르도록 바꿨어요."
          : `이 폴더의 정리 방식을 '${GOVERNANCE_MODE_OPTIONS.find((m) => m.id === nextValue)?.shortLabel ?? nextValue}'으로 저장했어요.`,
        "safe",
      );
      await onGovernanceChange?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      onNotify?.(friendly.title, "blocked");
    } finally {
      setBusyAction(null);
    }
  };

  const handleConnectScreenshotDir = async () => {
    if (!activeGov || !detectedScreenshotDir || busyAction !== null) return;
    const currentPaths = activeGov.w1_managed_roots.map((r) => r.path);
    const nextPaths = currentPaths.includes(detectedScreenshotDir)
      ? currentPaths
      : [...currentPaths, detectedScreenshotDir];

    setBusyAction("connect-screenshot");
    setErrorInfo(null);
    try {
      const updated = await dahriApi.patchGovernance({
        w1_managed_roots: nextPaths,
      });
      setLocalGov(updated);
      onNotify?.("macOS 스크린샷 폴더를 연결했어요.", "safe");
      await onGovernanceChange?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      onNotify?.(friendly.title, "blocked");
    } finally {
      setBusyAction(null);
    }
  };

  const handleAddW3RootPath = async (targetPath: string) => {
    const trimmed = targetPath.trim();
    if (!trimmed || !activeGov || busyAction !== null) return;
    const currentPaths = w3Roots.map((r) => r.path);
    if (currentPaths.includes(trimmed) || currentPaths.length >= MAX_W3_DIAGNOSTIC_ROOTS) {
      return;
    }

    setBusyAction(`add-w3:${trimmed}`);
    setErrorInfo(null);
    try {
      const updated = await dahriApi.patchGovernance({
        w3_diagnostic_roots: [...currentPaths, trimmed],
      });
      setLocalGov(updated);
      setNewW3RootPath("");
      onNotify?.("저장 공간 진단 폴더를 추가했어요.", "safe");
      await onGovernanceChange?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      onNotify?.(friendly.title, "blocked");
    } finally {
      setBusyAction(null);
    }
  };

  const handleAddW3RootSubmit = async (e: FormEvent) => {
    e.preventDefault();
    await handleAddW3RootPath(newW3RootPath);
  };

  const handleRemoveW3Root = async (targetPath: string) => {
    if (!activeGov || busyAction !== null) return;
    const remaining = w3Roots.map((r) => r.path).filter((p) => p !== targetPath);

    setBusyAction(`remove-w3:${targetPath}`);
    setErrorInfo(null);
    try {
      const updated = await dahriApi.patchGovernance({
        w3_diagnostic_roots: remaining,
      });
      setLocalGov(updated);
      onNotify?.("저장 공간 진단 폴더에서 뺐어요.", "pending");
      await onGovernanceChange?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      setErrorInfo(friendly);
      onNotify?.(friendly.title, "blocked");
    } finally {
      setBusyAction(null);
    }
  };

  const destinationRows = (() => {
    const map = activeGov?.canonical_destinations ?? {};
    const orderedKeys: string[] = [];
    for (const key of CANONICAL_ORDER) {
      if (key in map) {
        orderedKeys.push(key);
      }
    }
    for (const key of Object.keys(map)) {
      if (!orderedKeys.includes(key)) {
        orderedKeys.push(key);
      }
    }
    return orderedKeys.map((key) => {
      const meta = CANONICAL_DEST_META[key as CanonicalDestId];
      return {
        key,
        labelKo: meta?.labelKo ?? key,
        path: map[key],
      };
    });
  })();

  const fences = activeGov?.sacred_fences;

  return (
    <section
      aria-label="폴더와 보호 설정"
      className="space-y-6"
      data-testid="governance-scope-panel"
    >
      {/* Error Empathy Banner */}
      {errorInfo && (
        <div
          role="alert"
          className="rounded-[10px] border p-4 space-y-1.5 text-[13px]"
          style={{
            background: "var(--blocked-tint)",
            borderColor: "var(--blocked-border)",
            color: "var(--blocked)",
          }}
          data-testid="governance-error-banner"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-semibold">
              <ShieldAlert size={15} strokeWidth={1.7} aria-hidden="true" />
              <span>{errorInfo.title}</span>
            </div>
            <span className="font-mono-tabular text-[12px] opacity-85">
              {errorInfo.subcode ? `${errorInfo.code} · ${errorInfo.subcode}` : errorInfo.code}
            </span>
          </div>
          <p style={{ color: "var(--ink-primary)" }}>{errorInfo.cause}</p>
          <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
            해결 방법: {errorInfo.actionHint}
          </p>
          <p className="text-[12px] font-medium" style={{ color: "var(--blocked)" }}>
            {errorInfo.safetyNote}
          </p>
        </div>
      )}

      {/* Top Panel: Managed Roots & Soft-Organize Default */}
      <div
        className="rounded-[10px] border overflow-hidden"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
        }}
      >
        <div
          className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-2"
          style={{
            background: "var(--bg-shell)",
            borderColor: "var(--border-hairline)",
          }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <SlidersHorizontal size={15} strokeWidth={1.7} style={{ color: "var(--accent)" }} aria-hidden="true" />
            <h2 className="text-[15px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              정리할 폴더와 방식
            </h2>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void fetchGovernance()}
              disabled={loading || busyAction !== null}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium disabled:opacity-50"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-hairline)",
                color: "var(--ink-secondary)",
              }}
            >
              <RefreshCw size={12} className={loading ? "animate-spin" : ""} aria-hidden="true" />
              <span>새로고침</span>
            </button>
          </div>
        </div>

        {loading && !activeGov ? (
          <div className="p-6 text-[13px]" style={{ color: "var(--ink-muted)" }}>
            폴더와 보호 설정을 불러오고 있어요…
          </div>
        ) : (
          <div className="divide-y divide-[var(--border-hairline)]" style={{ borderColor: "var(--border-hairline)" }}>
            {/* Managed Roots List + Inline Add */}
            <div className="p-4 space-y-4">
              <div className="space-y-1">
                <h3 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                  정리할 폴더
                </h3>
                <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                  따리가 새 파일을 찾아 정리를 추천하는 폴더예요. 시스템 폴더와 개발
                  프로젝트(.git)는 자동으로 보호해요.
                </p>
              </div>

              {managedRoots.length === 0 ? (
                <p className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                  아직 등록한 폴더가 없어요. 아래에서 폴더 경로를 추가해 주세요.
                </p>
              ) : (
                <ul
                  className="divide-y divide-[var(--border-hairline)] rounded-[8px] overflow-hidden"
                  style={{
                    background: "var(--bg-canvas)",
                    borderColor: "var(--border-hairline)",
                  }}
                  data-testid="managed-roots-list"
                >
                  {managedRoots.map((root, idx) => {
                    const isRemoving = busyAction === `remove:${root.path}`;
                    return (
                      <li
                        key={root.path}
                        className="px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-3"
                        style={{ borderColor: "var(--border-hairline)" }}
                        data-testid={`managed-root-row-${idx}`}
                      >
                        <div className="flex flex-wrap items-center gap-2.5 min-w-0 flex-1">
                          <span
                            className="font-mono-tabular text-[13px] break-all"
                            style={{ color: "var(--ink-primary)" }}
                          >
                            {root.path}
                          </span>

                          {root.exists ? (
                            <span
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[12px] font-medium font-mono-tabular"
                              style={{
                                background: "var(--safe-tint)",
                                color: "var(--safe)",
                              }}
                            >
                              <CheckCircle2 size={12} aria-hidden="true" />
                              <span>{root.organization_paused ? "정리 중단 · 파일" : "정리 중 · 파일"} {root.file_count}개</span>
                            </span>
                          ) : (
                            <span
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                              style={{
                                background: "var(--pending-tint)",
                                color: "var(--pending)",
                              }}
                            >
                              <AlertTriangle size={12} aria-hidden="true" />
                              <span>폴더 없음</span>
                            </span>
                          )}
                        </div>

                        <div className="flex items-center gap-2 shrink-0">
                          <select
                            aria-label={`${root.path} 정리 방식`}
                            value={rootModes[root.path] ?? ""}
                            disabled={busyAction !== null}
                            onChange={(e) =>
                              void handleChangeRootMode(
                                root.path,
                                e.target.value as OrganizationMode | "",
                              )
                            }
                            className="h-[28px] px-2 rounded-[6px] border text-[12px] font-medium disabled:opacity-45"
                            style={{
                              background: rootModes[root.path]
                                ? "var(--accent-tint)"
                                : "var(--bg-panel)",
                              borderColor: rootModes[root.path]
                                ? "var(--accent-border)"
                                : "var(--border-strong)",
                              color: rootModes[root.path]
                                ? "var(--accent)"
                                : "var(--ink-secondary)",
                            }}
                            data-testid={`root-mode-select-${idx}`}
                          >
                            <option value="">기본 설정</option>
                            <option value="tag_in_place">태그만 붙이기</option>
                            <option value="rename_in_place">이름만 다듬기</option>
                            <option value="move_and_rename">폴더로 옮기고 이름 다듬기</option>
                          </select>

                          <button
                            type="button"
                            disabled={!canRemoveRoot || busyAction !== null}
                            onClick={() => void handleRemoveRoot(root.path)}
                            aria-label={`${root.path} 폴더 빼기`}
                            title={
                              canRemoveRoot
                                ? "정리할 폴더에서 빼기"
                                : "폴더는 최소 1개 이상 남겨둬야 해요."
                            }
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium disabled:opacity-40 disabled:cursor-not-allowed shrink-0"
                            style={{
                              background: "var(--bg-panel)",
                              borderColor: "var(--border-strong)",
                              color: canRemoveRoot ? "var(--blocked)" : "var(--ink-muted)",
                            }}
                            data-testid={`remove-root-${idx}`}
                          >
                            <Trash2 size={12} strokeWidth={1.5} aria-hidden="true" />
                            <span>{isRemoving ? "빼는 중…" : "빼기"}</span>
                          </button>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}

              {!canRemoveRoot && managedRoots.length === 1 && (
                <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                  폴더는 최소 1개 이상 남겨둬야 해요.
                </p>
              )}

              {/* macOS Screenshot Folder 1-Click Connect */}
              {productScope.screenshots && detectedScreenshotDir && !screenshotDirManaged && (
                screenshotDirBlockedReason ? (
                  <div
                    className="rounded-[8px] border px-3.5 py-2.5 space-y-1 text-[12.5px]"
                    style={{
                      background: "var(--pending-tint)",
                      borderColor: "var(--pending-border)",
                    }}
                    data-testid="governance-screenshot-blocked"
                  >
                    <div
                      className="flex items-center gap-1.5 font-medium"
                      style={{ color: "var(--pending)" }}
                    >
                      <AlertTriangle size={14} strokeWidth={1.5} aria-hidden="true" />
                      <span>macOS 스크린샷 폴더를 바로 연결할 수 없어요</span>
                    </div>
                    <p
                      className="font-mono-tabular text-[12px] break-all"
                      style={{ color: "var(--ink-secondary)" }}
                    >
                      {detectedScreenshotDir}
                    </p>
                    <p style={{ color: "var(--ink-secondary)" }}>
                      {screenshotDirBlockedReason}
                    </p>
                  </div>
                ) : (
                  <div
                    className="rounded-[8px] border px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-3"
                    style={{
                      background: "var(--bg-canvas)",
                      borderColor: "var(--border-hairline)",
                    }}
                    data-testid="governance-screenshot-connect-banner"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div
                        className="flex items-center gap-1.5 text-[13px] font-medium"
                        style={{ color: "var(--ink-primary)" }}
                      >
                        <Camera
                          size={14}
                          strokeWidth={1.5}
                          style={{ color: "var(--accent)" }}
                          aria-hidden="true"
                        />
                        <span>macOS 스크린샷 폴더를 바로 연결할 수 있어요</span>
                      </div>
                      <p
                        className="font-mono-tabular text-[12px] break-all"
                        style={{ color: "var(--ink-muted)" }}
                      >
                        {detectedScreenshotDir}
                      </p>
                    </div>
                    <button
                      type="button"
                      disabled={busyAction !== null}
                      onClick={() => void handleConnectScreenshotDir()}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium shrink-0 transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
                      style={{
                        background: "var(--bg-panel)",
                        borderColor: "var(--accent-border)",
                        color: "var(--accent)",
                      }}
                      data-testid="governance-connect-screenshot-button"
                    >
                      <Camera size={13} strokeWidth={1.5} aria-hidden="true" />
                      <span>
                        {busyAction === "connect-screenshot"
                          ? "연결하는 중…"
                          : "스크린샷 폴더 연결"}
                      </span>
                    </button>
                  </div>
                )
              )}

              <form onSubmit={(e) => void handleAddRoot(e)} className="flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={newRootPath}
                  onChange={(e) => setNewRootPath(e.target.value)}
                  placeholder="예: ~/Documents/Inbox"
                  aria-label="추가할 폴더 경로"
                  disabled={busyAction !== null}
                  className="flex-1 min-w-[220px] h-[34px] px-3 rounded-[6px] border font-mono-tabular text-[13px]"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-primary)",
                  }}
                  data-testid="add-root-input"
                />
                <button
                  type="submit"
                  disabled={!newRootPath.trim() || busyAction !== null}
                  className="inline-flex items-center gap-1.5 h-[34px] px-3.5 rounded-[6px] text-[13px] font-medium disabled:opacity-45 disabled:cursor-not-allowed"
                  style={{
                    background: "var(--accent)",
                    color: "var(--accent-ink)",
                  }}
                  data-testid="add-root-button"
                >
                  <FolderPlus size={14} strokeWidth={1.7} aria-hidden="true" />
                  <span>{busyAction === "add-root" ? "확인 중…" : "폴더 추가하기"}</span>
                </button>
              </form>
            </div>

            {/* 3-Tier OrganizationMode Radio Cards */}
            <div className="p-4 space-y-3">
              <div className="space-y-1">
                <h3 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                  기본 정리 방식
                </h3>
                <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                  폴더별 설정이 없는 폴더에 적용하는 기본 정리 방식이에요.
                </p>
              </div>

              <div
                role="radiogroup"
                aria-label="기본 정리 방식"
                className="grid grid-cols-1 md:grid-cols-3 gap-2.5"
                data-testid="governance-org-mode-group"
              >
                {GOVERNANCE_MODE_OPTIONS.map((opt) => {
                  const selected = organizationMode === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      disabled={busyAction !== null || !activeGov}
                      onClick={() => void handleSelectOrganizationMode(opt.id)}
                      className="text-left rounded-[8px] border p-3.5 flex items-start gap-2.5 transition-colors disabled:opacity-50"
                      style={{
                        background: selected ? "var(--accent-tint)" : "var(--bg-canvas)",
                        borderColor: selected ? "var(--accent)" : "var(--border-hairline)",
                      }}
                      data-testid={`governance-mode-${opt.id}`}
                    >
                      <span
                        className="mt-0.5 w-4 h-4 rounded-full border grid place-items-center shrink-0"
                        style={{
                          borderColor: selected ? "var(--accent)" : "var(--border-strong)",
                          background: "var(--bg-panel)",
                        }}
                        aria-hidden="true"
                      >
                        {selected && (
                          <span
                            className="w-2 h-2 rounded-full"
                            style={{ background: "var(--accent)" }}
                          />
                        )}
                      </span>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span
                            className="text-[13.5px] font-semibold"
                            style={{
                              color: selected ? "var(--accent)" : "var(--ink-primary)",
                            }}
                          >
                            {opt.title}
                          </span>
                          {opt.recommended && (
                            <span
                              className="px-1.5 py-0.5 rounded-[4px] text-[11px] font-medium"
                              style={{
                                background: "var(--accent-tint)",
                                color: "var(--accent)",
                                border: "1px solid var(--accent-border)",
                              }}
                            >
                              추천
                            </span>
                          )}
                        </div>
                        <p
                          className="text-[12.5px] leading-[1.45]"
                          style={{ color: "var(--ink-secondary)" }}
                        >
                          {opt.description}
                        </p>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* W3 Storage Diagnostic Roots Management Panel */}
      <div
        className="rounded-[10px] border overflow-hidden"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
        }}
        data-testid="w3-diagnostic-roots-panel"
      >
        <div
          className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-2"
          style={{
            background: "var(--bg-shell)",
            borderColor: "var(--border-hairline)",
          }}
        >
          <div className="flex items-center gap-2">
            <HardDrive size={15} strokeWidth={1.5} style={{ color: "var(--accent)" }} aria-hidden="true" />
            <h2 className="text-[15px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              {devMode ? "저장 공간 점검 폴더 (W3)" : "저장 공간 점검 폴더"}
            </h2>
          </div>
          <span
            className="font-mono-tabular text-[12px]"
            style={{ color: "var(--ink-muted)" }}
            data-testid="w3-roots-count"
          >
            {w3Roots.length}/{MAX_W3_DIAGNOSTIC_ROOTS}개
          </span>
        </div>

        <div className="p-4 space-y-4">
          <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
            저장 공간 탭에서 묵은 빌드 캐시와 설치 파일만 골라 살필 폴더예요. 최대{" "}
            <span className="font-mono-tabular">{MAX_W3_DIAGNOSTIC_ROOTS}</span>개까지 연결할 수
            있어요.
          </p>

          {w3Roots.length === 0 ? (
            <p className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
              아직 연결한 진단 폴더가 없어요. 아래 추천 폴더를 누르거나 경로를 직접 추가해 주세요.
            </p>
          ) : (
            <ul
              className="divide-y divide-[var(--border-hairline)] rounded-[8px] overflow-hidden"
              style={{
                background: "var(--bg-canvas)",
                borderColor: "var(--border-hairline)",
              }}
              data-testid="w3-roots-list"
            >
              {w3Roots.map((root, idx) => {
                const isRemovingW3 = busyAction === `remove-w3:${root.path}`;
                return (
                  <li
                    key={root.path}
                    className="px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-3"
                    style={{ borderColor: "var(--border-hairline)" }}
                    data-testid={`w3-root-row-${idx}`}
                  >
                    <div className="flex flex-wrap items-center gap-2 min-w-0 flex-1">
                      <span
                        className="font-mono-tabular text-[13px] break-all"
                        style={{ color: "var(--ink-primary)" }}
                      >
                        {root.path}
                      </span>
                      <span
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                        style={
                          root.exists
                            ? {
                                background: "var(--safe-tint)",
                                color: "var(--safe)",
                              }
                            : {
                                background: "var(--pending-tint)",
                                color: "var(--pending)",
                              }
                        }
                      >
                        {root.exists ? (
                          <>
                            <CheckCircle2 size={12} strokeWidth={1.5} aria-hidden="true" />
                            <span>확인됨</span>
                          </>
                        ) : (
                          <>
                            <AlertTriangle size={12} strokeWidth={1.5} aria-hidden="true" />
                            <span>폴더 없음</span>
                          </>
                        )}
                      </span>
                    </div>

                    <button
                      type="button"
                      disabled={busyAction !== null}
                      onClick={() => void handleRemoveW3Root(root.path)}
                      aria-label={`${root.path} 진단 폴더 빼기`}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium disabled:opacity-40 shrink-0"
                      style={{
                        background: "var(--bg-panel)",
                        borderColor: "var(--border-strong)",
                        color: "var(--blocked)",
                      }}
                      data-testid={`remove-w3-root-${idx}`}
                    >
                      <Trash2 size={12} strokeWidth={1.5} aria-hidden="true" />
                      <span>{isRemovingW3 ? "빼는 중…" : "빼기"}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}

          {unconnectedRecommendedW3.length > 0 && (
            <div className="space-y-1.5">
              <span className="text-[12px] font-medium" style={{ color: "var(--ink-muted)" }}>
                추천 진단 폴더
              </span>
              <div className="flex flex-wrap gap-2" data-testid="governance-w3-recommend-chips">
                {unconnectedRecommendedW3.map((rec, idx) => (
                  <button
                    key={rec.path}
                    type="button"
                    disabled={
                      busyAction !== null ||
                      !rec.exists ||
                      w3Roots.length >= MAX_W3_DIAGNOSTIC_ROOTS
                    }
                    onClick={() => void handleAddW3RootPath(rec.path)}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] border text-[12.5px] transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-45"
                    style={{
                      background: "var(--bg-canvas)",
                      borderColor: "var(--border-strong)",
                      color: "var(--ink-primary)",
                    }}
                    title={rec.reason_ko}
                    data-testid={`governance-w3-recommend-${idx}`}
                  >
                    <Plus size={12} strokeWidth={1.5} style={{ color: "var(--accent)" }} aria-hidden="true" />
                    <span className="font-medium">{rec.label_ko}</span>
                    <span className="font-mono-tabular text-[11.5px]" style={{ color: "var(--ink-muted)" }}>
                      {rec.path}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}

          <form
            onSubmit={(e) => void handleAddW3RootSubmit(e)}
            className="flex flex-wrap items-center gap-2"
          >
            <input
              type="text"
              value={newW3RootPath}
              onChange={(e) => setNewW3RootPath(e.target.value)}
              placeholder="예: ~/Downloads 또는 ~/Projects"
              aria-label="추가할 저장 공간 진단 폴더 경로"
              disabled={busyAction !== null || w3Roots.length >= MAX_W3_DIAGNOSTIC_ROOTS}
              className="flex-1 min-w-[220px] h-[34px] px-3 rounded-[6px] border font-mono-tabular text-[13px] disabled:opacity-50"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-strong)",
                color: "var(--ink-primary)",
              }}
              data-testid="add-w3-root-input"
            />
            <button
              type="submit"
              disabled={
                !newW3RootPath.trim() ||
                busyAction !== null ||
                w3Roots.length >= MAX_W3_DIAGNOSTIC_ROOTS
              }
              className="inline-flex items-center gap-1.5 h-[34px] px-3.5 rounded-[6px] text-[13px] font-medium disabled:opacity-45 disabled:cursor-not-allowed"
              style={{
                background: "var(--accent)",
                color: "var(--accent-ink)",
              }}
              data-testid="add-w3-root-button"
            >
              <FolderPlus size={14} strokeWidth={1.5} aria-hidden="true" />
              <span>진단 폴더 추가</span>
            </button>
          </form>

          {w3Roots.length >= MAX_W3_DIAGNOSTIC_ROOTS && (
            <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              진단 폴더는 최대 {MAX_W3_DIAGNOSTIC_ROOTS}개까지 연결할 수 있어요.
            </p>
          )}
        </div>
      </div>

      {/* 7 Canonical Destinations */}
      <div
        className="rounded-[10px] border overflow-hidden"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
        }}
        data-testid="canonical-destinations-panel"
      >
        <div
          className="px-4 py-3 border-b flex items-center justify-between gap-2"
          style={{
            background: "var(--bg-shell)",
            borderColor: "var(--border-hairline)",
          }}
        >
          <div className="flex items-center gap-2">
            <FolderTree size={15} strokeWidth={1.7} style={{ color: "var(--accent)" }} aria-hidden="true" />
            <h2 className="text-[15px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              파일을 옮길 폴더
            </h2>
          </div>
          <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
            {destinationRows.length}개 폴더
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr
                className="border-b text-[12px]"
                style={{
                  background: "var(--bg-canvas)",
                  borderColor: "var(--border-hairline)",
                  color: "var(--ink-muted)",
                }}
              >
                <th className="py-2 px-4 font-medium w-[210px]">분류</th>
                <th className="py-2 px-4 font-medium">폴더 위치</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-hairline)]" style={{ borderColor: "var(--border-hairline)" }}>
              {destinationRows.map((row) => (
                <tr key={row.key} className="hover:bg-[var(--bg-hover)]">
                  <td className="py-2.5 px-4 text-[13px]">
                    <span className="font-medium" style={{ color: "var(--ink-primary)" }}>
                      {row.labelKo}
                    </span>
                    {devMode && (
                      <span
                        className="ml-2 font-mono-tabular text-[12px]"
                        style={{ color: "var(--ink-muted)" }}
                      >
                        {row.key}
                      </span>
                    )}
                  </td>
                  <td
                    className="py-2.5 px-4 font-mono-tabular text-[12.5px] break-all"
                    style={{ color: "var(--ink-secondary)" }}
                  >
                    {row.path}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Sacred Workspace Fences */}
      <div
        className="rounded-[10px] border overflow-hidden"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
        }}
        data-testid="sacred-fences-panel"
      >
        <div
          className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-2"
          style={{
            background: "var(--bg-shell)",
            borderColor: "var(--border-hairline)",
          }}
        >
          <div className="flex items-center gap-2">
            <Lock size={15} strokeWidth={1.7} style={{ color: "var(--shield)" }} aria-hidden="true" />
            <h2 className="text-[15px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              항상 보호하는 폴더
            </h2>
          </div>

          <button
            type="button"
            disabled={!onJumpToStorageAudit}
            onClick={() => onJumpToStorageAudit?.()}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium disabled:opacity-45 disabled:cursor-not-allowed"
            style={{
              background: "var(--shield-tint)",
              borderColor: "var(--shield-border)",
              color: "var(--shield)",
            }}
            data-testid="jump-to-storage-audit-button"
          >
            <ShieldCheck size={14} strokeWidth={1.7} aria-hidden="true" />
            <span>보안 점검하기</span>
          </button>
        </div>

        <div className="p-4 space-y-4">
          <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
            아래 폴더와 파일은 따리가 읽거나 옮기지 않고 항상 보호해요.
          </p>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Blocked Prefixes */}
            <div
              className="rounded-[8px] p-3.5 space-y-2"
              style={{ background: "var(--bg-canvas)" }}
            >
              <h3 className="text-[13px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                보호하는 시스템 · 보안 폴더
              </h3>
              <div className="flex flex-wrap gap-1.5">
                {(fences?.blocked_prefixes ?? []).length === 0 ? (
                  <span className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                    없음
                  </span>
                ) : (
                  fences!.blocked_prefixes.map((prefix) => (
                    <span
                      key={prefix}
                      className="px-2 py-0.5 rounded-[4px] font-mono-tabular text-[12px]"
                      style={{
                        background: "var(--blocked-tint)",
                        color: "var(--blocked)",
                      }}
                    >
                      {prefix}
                    </span>
                  ))
                )}
              </div>
            </div>

            {/* Workspace Markers */}
            <div
              className="rounded-[8px] p-3.5 space-y-2"
              style={{ background: "var(--bg-canvas)" }}
            >
              <h3 className="text-[13px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                개발 프로젝트 보호 기준
              </h3>
              <div className="flex flex-wrap gap-1.5">
                {(fences?.workspace_marker_files ?? []).length === 0 ? (
                  <span className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                    없음
                  </span>
                ) : (
                  fences!.workspace_marker_files.map((marker) => (
                    <span
                      key={marker}
                      className="px-2 py-0.5 rounded-[4px] font-mono-tabular text-[12px]"
                      style={{
                        background: "var(--bg-subtle)",
                        color: "var(--ink-primary)",
                      }}
                    >
                      {marker}
                    </span>
                  ))
                )}
              </div>
            </div>
          </div>

          {((fences?.blocked_path_segments?.length ?? 0) > 0 ||
            (fences?.secret_filename_globs?.length ?? 0) > 0) && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {(fences?.blocked_path_segments?.length ?? 0) > 0 && (
                <div
                  className="rounded-[8px] p-3.5 space-y-2"
                  style={{ background: "var(--bg-canvas)" }}
                >
                  <h3 className="text-[13px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                    보호하는 폴더 이름
                  </h3>
                  <div className="flex flex-wrap gap-1.5">
                    {fences!.blocked_path_segments.map((seg) => (
                      <span
                        key={seg}
                        className="px-2 py-0.5 rounded-[4px] font-mono-tabular text-[12px]"
                        style={{
                          background: "var(--bg-subtle)",
                          color: "var(--ink-secondary)",
                        }}
                      >
                        {seg}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {(fences?.secret_filename_globs?.length ?? 0) > 0 && (
                <div
                  className="rounded-[8px] p-3.5 space-y-2"
                  style={{ background: "var(--bg-canvas)" }}
                >
                  <h3 className="text-[13px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                    보호하는 민감 파일
                  </h3>
                  <div className="flex flex-wrap gap-1.5">
                    {fences!.secret_filename_globs.map((glob) => (
                      <span
                        key={glob}
                        className="px-2 py-0.5 rounded-[4px] font-mono-tabular text-[12px]"
                        style={{
                          background: "var(--pending-tint)",
                          color: "var(--pending)",
                        }}
                      >
                        {glob}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
