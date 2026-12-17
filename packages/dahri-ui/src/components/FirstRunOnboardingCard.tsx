import { productScope } from "../lib/productScope";
import { useState } from "react";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  FlaskConical,
  FolderCheck,
  FolderMinus,
  FolderSearch,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { useDevMode } from "../lib/devMode";
import { ChatSetup } from "./ChatSetup";
import { DahriMascot } from "./DahriMascot";
import { LocalModelSetupPanel } from "./LocalModelSetupPanel";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import {
  type GovernancePatchRequest,
  type GovernanceResponse,
  type HealthResponse,
  type ModelPullState,
  type OrganizationMode,
  type ProfileSelectPayload,
} from "../lib/types";

export type NotifyFn = (
  message: string,
  tone?: "safe" | "pending" | "blocked",
  action?: { label: string; onClick: () => void },
) => void;

export interface FirstRunOnboardingCardProps {
  health: HealthResponse | null;
  governance: GovernanceResponse | null;
  onSeedSamples: () => Promise<void>;
  onCleanupSamples: () => Promise<void>;
  onTriggerScan: () => Promise<void>;
  onUpdateGovernance: (patch: GovernancePatchRequest) => Promise<void>;
  onDismiss: () => void;
  onStartChat?: () => void;
  onNotify: NotifyFn;
  livePullState?: ModelPullState | null;
  onRefreshHealth?: () => Promise<void>;
  onSelectProfile?: (preset: ProfileSelectPayload) => Promise<void>;
}

type BusyAction = "seed" | "cleanup" | "scan" | "mode" | "screenshot" | null;

const ORGANIZATION_MODE_OPTIONS: Array<{
  id: OrganizationMode;
  title: string;
  recommended?: boolean;
  description: string;
}> = [
  {
    id: "tag_in_place",
    title: "태그만 붙이기",
    description:
      "파일 위치와 이름은 그대로 두고 Finder 태그를 달고 검색할 수 있게 정리해요.",
  },
  {
    id: "rename_in_place",
    title: "이름만 다듬기",
    recommended: true,
    description:
      "현재 폴더에서 파일 이름을 알기 쉽게 바꾸고 태그를 붙여요.",
  },
  {
    id: "move_and_rename",
    title: "폴더로 옮기고 이름 다듬기",
    description:
      "주제별 폴더로 모으면서 파일명과 태그를 함께 정리해요.",
  },
];

function resolveGovernanceMode(governance: GovernanceResponse | null): OrganizationMode {
  if (governance?.organization_mode) {
    return governance.organization_mode;
  }
  return governance?.soft_organize_default ? "tag_in_place" : "move_and_rename";
}

export function FirstRunOnboardingCard({
  health,
  governance,
  onSeedSamples,
  onCleanupSamples,
  onTriggerScan,
  onUpdateGovernance,
  onDismiss,
  onStartChat,
  onNotify,
  livePullState,
  onRefreshHealth,
  onSelectProfile,
}: FirstRunOnboardingCardProps) {
  const { devMode } = useDevMode();
  const [chatBusy, setChatBusy] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  const [busyAction, setBusyAction] = useState<BusyAction>(null);

  const zeroEgressActive = governance ? governance.zero_egress_active : true;
  const organizationMode = resolveGovernanceMode(governance);
  const sampleSeeded = Boolean(governance?.sample_seeded);
  const managedRoots = governance?.w1_managed_roots ?? [];
  const detectedScreenshotDir = governance?.detected_screenshot_dir ?? null;
  const screenshotDirManaged = Boolean(governance?.screenshot_dir_managed);
  const screenshotDirBlockedReason = governance?.screenshot_dir_blocked_reason ?? null;

  const runAction = async (
    kind: Exclude<BusyAction, null>,
    fn: () => Promise<void>,
    onSuccess?: () => void,
  ) => {
    if (busyAction !== null) return;
    setBusyAction(kind);
    try {
      await fn();
      onSuccess?.();
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      onNotify(`${friendly.title} — ${friendly.actionHint}`, "blocked");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSelectMode = (mode: OrganizationMode) => {
    const opt = ORGANIZATION_MODE_OPTIONS.find((m) => m.id === mode);
    void runAction(
      "mode",
      () => onUpdateGovernance({ organization_mode: mode }),
      () => {
        onNotify(
          `기본 정리 방식을 '${opt?.title ?? mode}'로 바꿨어요.`,
          "safe",
        );
      },
    );
  };

  const handleConnectScreenshotDir = () => {
    if (!detectedScreenshotDir || !governance) return;
    const currentPaths = managedRoots.map((r) => r.path);
    const nextPaths = currentPaths.includes(detectedScreenshotDir)
      ? currentPaths
      : [...currentPaths, detectedScreenshotDir];
    void runAction(
      "screenshot",
      () => onUpdateGovernance({ w1_managed_roots: nextPaths }),
      () => {
        onNotify(
          "macOS 스크린샷 폴더를 연결했어요. '이름만 다듬기'와 함께 쓰면 깔끔해요.",
          "safe",
        );
      },
    );
  };

  return (
    <section
      aria-label="다리 시작 가이드"
      data-testid="first-run-onboarding"
      className="w-full max-w-[680px] mx-auto px-6 py-6 text-left"
    >
      <div
        className="rounded-[10px] border overflow-hidden"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
        }}
      >
        {/* Header — Zero-Eyebrow Rule: lead directly with clear Korean heading */}
        <header
          className="px-6 pt-6 pb-4 border-b flex items-center gap-3.5"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          <DahriMascot
            size={48}
            state={busyAction ? "thinking" : sampleSeeded ? "happy" : "idle"}
            interactive
            enableIdleEasterEgg
            data-testid="onboarding-mascot"
          />
          <div className="min-w-0 space-y-1.5">
            <h2
              className="text-[20px] font-semibold leading-[1.3] tracking-[-0.02em]"
              style={{ color: "var(--ink-primary)" }}
            >
              다리 시작하기
            </h2>
            <p
              className="text-[14px] leading-[1.55] max-w-[65ch]"
              style={{ color: "var(--ink-secondary)" }}
            >
              내 파일은 건드리지 않고 먼저 써볼 수 있어요.
            </p>
          </div>
        </header>

        {/* Vertical 3-Step Inline Stepper */}
        <ol
          className="divide-y"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          {/* Step 1: Local Engine & Zero-Egress Shield */}
          <li
            className="px-6 py-5 space-y-3"
            data-testid="onboarding-step-1"
          >
            <div className="flex items-start gap-3">
              <span
                className="w-6 h-6 rounded-full grid place-items-center text-[12px] font-mono-tabular font-semibold shrink-0 mt-0.5"
                style={{
                  background: "var(--bg-subtle)",
                  color: "var(--ink-primary)",
                }}
                aria-hidden="true"
              >
                1
              </span>
              <div className="min-w-0 flex-1 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3
                    className="text-[15px] font-semibold leading-[1.35] tracking-[-0.015em]"
                    style={{ color: "var(--ink-primary)" }}
                  >
                    이 Mac에서만 안전하게 작동해요
                  </h3>
                  <span
                    className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-[4px] border text-[12px] font-medium"
                    style={
                      zeroEgressActive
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
                    data-testid="onboarding-shield-status"
                  >
                    <ShieldCheck size={14} strokeWidth={1.5} aria-hidden="true" />
                    {zeroEgressActive ? "외부 전송 없음" : "보안 상태 확인 중"}
                  </span>
                </div>

                {onStartChat && !advanced ? <>
                  <ChatSetup welcome busy={chatBusy} setBusy={setChatBusy} onReady={onStartChat} />
                  <button className="steward-link" disabled={chatBusy} onClick={() => setAdvanced(true)}>
                    파일 분석 모델 설정 보기
                  </button>
                </> : <>
                  <p>파일 분석 모델은 꼭 켜지 않아도 돼요. Apple Intelligence로 대화할 때는 필요하지 않아요.</p>
                  <LocalModelSetupPanel
                    health={health}
                    livePullState={livePullState}
                    onRefreshParent={onRefreshHealth}
                    onSelectProfile={onSelectProfile}
                    onSkipWithoutAi={() => {
                      onNotify("파일 분석 모델은 나중에 설정할 수 있어요.", "safe");
                      onDismiss();
                    }}
                    onNotify={onNotify}
                  />
                </>}
              </div>
            </div>
          </li>

          {/* Step 2: Managed Roots & Soft-Organize Default */}
          <li
            className="px-6 py-5 space-y-3"
            data-testid="onboarding-step-2"
          >
            <div className="flex items-start gap-3">
              <span
                className="w-6 h-6 rounded-full grid place-items-center text-[12px] font-mono-tabular font-semibold shrink-0 mt-0.5"
                style={{
                  background: "var(--bg-subtle)",
                  color: "var(--ink-primary)",
                }}
                aria-hidden="true"
              >
                2
              </span>
              <div className="min-w-0 flex-1 space-y-3">
                <h3
                  className="text-[15px] font-semibold leading-[1.35] tracking-[-0.015em]"
                  style={{ color: "var(--ink-primary)" }}
                >
                  정리할 폴더를 확인해요
                </h3>

                {/* Managed Roots List */}
                {managedRoots.length > 0 ? (
                  <ul
                    className="rounded-[6px] divide-y overflow-hidden"
                    style={{
                      background: "var(--bg-subtle)",
                      borderColor: "var(--border-hairline)",
                    }}
                    data-testid="onboarding-managed-roots"
                  >
                    {managedRoots.map((root) => (
                      <li
                        key={root.path}
                        className="px-3.5 py-2 flex flex-wrap items-center justify-between gap-2"
                        style={{ borderColor: "var(--border-hairline)" }}
                      >
                        <span
                          className="inline-flex items-center gap-2 font-mono-tabular text-[13px] min-w-0 truncate"
                          style={{ color: "var(--ink-primary)" }}
                          title={root.path}
                        >
                          {root.exists ? (
                            <FolderCheck
                              size={14}
                              strokeWidth={1.5}
                              className="shrink-0"
                              style={{ color: "var(--safe)" }}
                              aria-hidden="true"
                            />
                          ) : (
                            <FolderMinus
                              size={14}
                              strokeWidth={1.5}
                              className="shrink-0"
                              style={{ color: "var(--pending)" }}
                              aria-hidden="true"
                            />
                          )}
                          <span className="truncate">{root.path}</span>
                        </span>

                        <span className="inline-flex items-center gap-2 shrink-0">
                          <span
                            className="px-2 py-0.5 rounded-[4px] border text-[12px] font-medium"
                            style={
                              root.exists
                                ? {
                                    background: "var(--safe-tint)",
                                    borderColor: "var(--safe-border)",
                                    color: "var(--safe)",
                                  }
                                : {
                                    background: "var(--pending-tint)",
                                    borderColor: "var(--pending-border)",
                                    color: "var(--pending)",
                                  }
                            }
                          >
                            {root.exists ? "확인됨" : "폴더 없음"}
                          </span>
                          <span
                            className="font-mono-tabular text-[12.5px] min-w-[64px] text-right"
                            style={{ color: "var(--ink-secondary)" }}
                          >
                            {root.screenshots_only ? "정리 중단 · 파일" : "파일"} {root.file_count.toLocaleString("ko-KR")}개
                          </span>
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p
                    className="rounded-[6px] px-3.5 py-2.5 text-[13px]"
                    style={{
                      background: "var(--bg-subtle)",
                      color: "var(--ink-secondary)",
                    }}
                  >
                    {governance
                      ? "아직 등록한 폴더가 없어요. 폴더 · 보호 설정에서 추가해 주세요."
                      : "정리할 폴더를 불러오고 있어요."}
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
                      data-testid="onboarding-screenshot-blocked"
                    >
                      <div
                        className="flex items-center gap-1.5 font-medium"
                        style={{ color: "var(--pending)" }}
                      >
                        <AlertTriangle size={14} strokeWidth={1.5} aria-hidden="true" />
                        <span>macOS 스크린샷 폴더를 바로 연결할 수 없어요</span>
                      </div>
                      <p
                        className="font-mono-tabular text-[12px] truncate"
                        style={{ color: "var(--ink-secondary)" }}
                        title={detectedScreenshotDir}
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
                      data-testid="onboarding-screenshot-connect-banner"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex items-center gap-1.5 text-[13px] font-medium" style={{ color: "var(--ink-primary)" }}>
                          <Camera
                            size={14}
                            strokeWidth={1.5}
                            style={{ color: "var(--accent)" }}
                            aria-hidden="true"
                          />
                          <span>macOS 스크린샷 폴더를 바로 연결할 수 있어요</span>
                        </div>
                        <p
                          className="font-mono-tabular text-[12px] truncate"
                          style={{ color: "var(--ink-muted)" }}
                          title={detectedScreenshotDir}
                        >
                          {detectedScreenshotDir}
                        </p>
                      </div>
                      <button
                        type="button"
                        disabled={busyAction !== null || !governance}
                        onClick={handleConnectScreenshotDir}
                        data-testid="onboarding-connect-screenshot-button"
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium shrink-0 transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
                        style={{
                          background: "var(--bg-panel)",
                          borderColor: "var(--accent-border)",
                          color: "var(--accent)",
                        }}
                      >
                        <Camera size={13} strokeWidth={1.5} aria-hidden="true" />
                        <span>
                          {busyAction === "screenshot"
                            ? "연결하는 중…"
                            : "스크린샷 폴더 연결"}
                        </span>
                      </button>
                    </div>
                  )
                )}

                {/* 3-Tier OrganizationMode Radio Cards */}
                <div className="space-y-2">
                  <div className="flex items-center gap-1.5">
                    <SlidersHorizontal
                      size={14}
                      strokeWidth={1.5}
                      style={{ color: "var(--accent)" }}
                      aria-hidden="true"
                    />
                    <span
                      className="text-[13.5px] font-medium"
                      style={{ color: "var(--ink-primary)" }}
                    >
                      기본 정리 방식
                    </span>
                  </div>

                  <div
                    role="radiogroup"
                    aria-label="기본 정리 방식"
                    className="grid grid-cols-1 gap-2"
                    data-testid="onboarding-org-mode-group"
                  >
                    {ORGANIZATION_MODE_OPTIONS.map((opt) => {
                      const selected = organizationMode === opt.id;
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          role="radio"
                          aria-checked={selected}
                          disabled={busyAction !== null || !governance}
                          onClick={() => handleSelectMode(opt.id)}
                          data-testid={`onboarding-mode-${opt.id}`}
                          className="w-full text-left rounded-[8px] border px-3.5 py-2.5 flex items-start gap-3 transition-colors disabled:opacity-50"
                          style={{
                            background: selected ? "var(--accent-tint)" : "var(--bg-canvas)",
                            borderColor: selected ? "var(--accent)" : "var(--border-hairline)",
                          }}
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
                          <div className="min-w-0 flex-1 space-y-0.5">
                            <div className="flex flex-wrap items-center gap-2">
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
            </div>
          </li>

          {/* Step 3: Safe Sandbox Tryout or Immediate Scan */}
          <li
            className="px-6 py-5 space-y-3"
            data-testid="onboarding-step-3"
          >
            <div className="flex items-start gap-3">
              <span
                className="w-6 h-6 rounded-full grid place-items-center text-[12px] font-mono-tabular font-semibold shrink-0 mt-0.5"
                style={{
                  background: "var(--accent-tint)",
                  color: "var(--accent)",
                }}
                aria-hidden="true"
              >
                3
              </span>
              <div className="min-w-0 flex-1 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3
                    className="text-[15px] font-semibold leading-[1.35] tracking-[-0.015em]"
                    style={{ color: "var(--ink-primary)" }}
                  >
                    샘플 파일로 먼저 써봐요
                  </h3>
                  {sampleSeeded && (
                    <span
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] border text-[12px] font-medium"
                      style={{
                        background: "var(--safe-tint)",
                        borderColor: "var(--safe-border)",
                        color: "var(--safe)",
                      }}
                      data-testid="onboarding-sample-seeded-badge"
                    >
                      <CheckCircle2 size={13} strokeWidth={1.5} aria-hidden="true" />
                      샘플 체험 중
                    </span>
                  )}
                </div>

                <p
                  className="text-[13.5px] leading-[1.55] max-w-[65ch]"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  샘플 3개로 태그 정리와 되돌리기를 바로 체험해 보세요. 내 폴더는 건드리지 않아요.
                </p>
                <p className="text-[13px] leading-relaxed steward-secondary max-w-[65ch]">
                  내 문서를 검토하려면 ‘내 폴더 파일 찾기’를 누르세요.
                </p>

                {devMode && governance?.sample_inbox_path && (
                  <div
                    className="rounded-[6px] px-3 py-2 flex items-center justify-between gap-2 text-[12.5px]"
                    style={{ background: "var(--bg-subtle)" }}
                  >
                    <span className="shrink-0 whitespace-nowrap" style={{ color: "var(--ink-secondary)" }}>
                      샘플 경로
                    </span>
                    <span
                      className="font-mono-tabular truncate"
                      style={{ color: "var(--ink-primary)" }}
                      title={governance.sample_inbox_path}
                      data-testid="onboarding-sandbox-path"
                    >
                      {governance.sample_inbox_path}
                    </span>
                  </div>
                )}

                {/* Action Controls */}
                <div className="flex flex-wrap items-center gap-2.5 pt-1">
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => void runAction("seed", onSeedSamples)}
                    data-testid="onboarding-seed-samples-button"
                    className="inline-flex items-center gap-2 px-3.5 py-2 rounded-[6px] text-[13.5px] font-medium transition-colors bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-[var(--accent-ink)] disabled:opacity-50"
                  >
                    <FlaskConical size={15} strokeWidth={1.5} aria-hidden="true" />
                    <span>
                      {busyAction === "seed"
                        ? "샘플 만드는 중…"
                        : "샘플 3개로 써보기"}
                    </span>
                  </button>

                  {sampleSeeded && (
                    <button
                      type="button"
                      disabled={busyAction !== null}
                      onClick={() => void runAction("cleanup", onCleanupSamples)}
                      data-testid="onboarding-cleanup-samples-button"
                      className="inline-flex items-center gap-1.5 px-3 py-2 rounded-[6px] border text-[13px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)] border-[var(--border-strong)] text-[var(--ink-primary)] disabled:opacity-50"
                    >
                      <Trash2 size={14} strokeWidth={1.5} aria-hidden="true" />
                      <span>
                        {busyAction === "cleanup" ? "지우는 중…" : "샘플 지우기"}
                      </span>
                    </button>
                  )}

                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => void runAction("scan", onTriggerScan)}
                    data-testid="onboarding-trigger-scan-button"
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-[6px] border text-[13px] font-medium transition-colors bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)] border-[var(--border-strong)] text-[var(--ink-primary)] disabled:opacity-50"
                  >
                    {busyAction === "scan" ? (
                      <RefreshCw
                        size={14}
                        strokeWidth={1.5}
                        className="animate-spin"
                        aria-hidden="true"
                      />
                    ) : (
                      <FolderSearch size={14} strokeWidth={1.5} aria-hidden="true" />
                    )}
                    <span>
                      {busyAction === "scan" ? "찾는 중…" : "내 폴더 파일 찾기"}
                    </span>
                  </button>

                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={onDismiss}
                    data-testid="onboarding-dismiss-button"
                    className="ml-auto px-2.5 py-2 rounded-[6px] text-[13px] font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
                    style={{ color: "var(--ink-secondary)" }}
                  >
                    닫기
                  </button>
                </div>
              </div>
            </div>
          </li>
        </ol>
      </div>
    </section>
  );
}
