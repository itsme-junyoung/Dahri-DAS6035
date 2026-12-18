import { useState } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { CommandPalette } from "../components/CommandPalette";
import { FirstRunOnboardingCard } from "../components/FirstRunOnboardingCard";
import { ModelProfileBadge } from "../components/ModelProfileBadge";
import { dahriApi, DahriApiError } from "../lib/apiClient";
import { DevModeProvider, useDevMode } from "../lib/devMode";
import type {
  GovernanceResponse,
  HealthResponse,
  LedgerBatchSummary,
  SearchResponse,
} from "../lib/types";

const HEALTHY_LOCAL: HealthResponse = {
  status: "ok",
  active_profile: "compact-qwen-4b-q4",
  active_model: "qwen3.5:4b",
  omlx_ok: true,
  ollama_ok: true,
  chat_model_ready: true,
  models_loaded: ["qwen3.5:4b", "bge-m3"],
  ttft_ms: 340,
  mole_version: "1.75.0",
  vector_enabled: true,
  thermal_memory: {
    memory_measured: true,
    ram_total_bytes: 128 * 1024 ** 3,
    ram_used_bytes: 34 * 1024 ** 3,
    memory_pressure: "normal",
    thermal_state: "nominal",
  },
  selection_source: "auto",
  inference_deferred: false,
  embed_model_ready: true,
  debug_level: "INFO",
};

const DEGRADED_LOCAL: HealthResponse = {
  ...HEALTHY_LOCAL,
  status: "degraded",
  omlx_ok: false,
  ollama_ok: false,
  chat_model_ready: false,
  models_loaded: [],
  ttft_ms: null,
};

const BASE_GOVERNANCE: GovernanceResponse = {
  w1_managed_roots: [
    { path: "/Users/example/Desktop", exists: true, file_count: 12, screenshots_only: false, organization_paused: false },
    { path: "/Users/example/Downloads/Screenshots", exists: false, file_count: 0, screenshots_only: false, organization_paused: false },
  ],
  canonical_destinations: {
    courses: "~/Documents/Dahri/Courses",
    dev_errors: "~/Documents/Dahri/Dev-Errors",
  },
  sacred_fences: {
    blocked_prefixes: ["~/.ssh", "~/.aws"],
    blocked_path_segments: [".git"],
    workspace_marker_files: [".git", "package.json"],
    secret_filename_globs: ["*.pem", ".env*"],
  },
  soft_organize_default: false,
  organization_mode: "move_and_rename",
  screenshot_dir_managed: false,
  onboarding_completed: false,
  zero_egress_active: true,
  sample_inbox_path: "/Users/example/.dahri/sample-inbox",
  sample_seeded: false,
};

const MOCK_SEARCH_RESPONSE: SearchResponse = {
  mode: "hybrid",
  latency_ms: 14,
  hits: [
    {
      file_id: "F-201",
      path: "/Users/example/Documents/Dahri/Courses/DAS6035/강의노트_12주차.png",
      basename_nfc: "강의노트_12주차.png",
      snippet: "DAS6035 12주차 AgentOps 평가와 원장 설계",
      tags: ["DAS6035", "강의노트"],
      rrf_score: 0.0412,
      match_sources: ["hangul_2gram", "vector"],
      stale: false,
    },
  ],
};

const MOCK_LEDGER_BATCHES: LedgerBatchSummary[] = [
  {
    batch_id: "B-20261207-001",
    plan_id: "P-001",
    status: "VERIFIED",
    entries: [],
  },
];

describe("Issue #21 (16b) — FirstRunOnboardingCard & CommandPalette Upgrades", () => {
  afterEach(() => {
    try {
      if (typeof window.localStorage?.removeItem === "function") {
        window.localStorage.removeItem("dahri-dev-mode");
      }
    } catch {
      // ignore restricted localStorage in test environment
    }
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("refreshes the first-run model state after closing settings", async () => {
    const status = { provider: "off" as const, configured: false, model: "qwen3.5:4b",
      pack_installed: false, pack_model: "qwen3.5:4b", pull: null };
    vi.spyOn(dahriApi, "getConversationProvider").mockResolvedValueOnce(status)
      .mockResolvedValue({ ...status, pack_installed: true, configured: true, provider: "local" });
    const card = (settingsOpen: boolean) => <FirstRunOnboardingCard
      health={HEALTHY_LOCAL} governance={BASE_GOVERNANCE} settingsOpen={settingsOpen}
      onSeedSamples={vi.fn()} onCleanupSamples={vi.fn()} onTriggerScan={vi.fn()}
      onUpdateGovernance={vi.fn()} onDismiss={vi.fn()} onNotify={vi.fn()} />;
    const view = render(card(false));
    expect(await screen.findByText("Qwen3.5 4B 다운로드")).toBeVisible();
    view.rerender(card(true));
    view.rerender(card(false));
    expect(await screen.findByText("이 설정으로 계속하기")).toBeVisible();
    expect(screen.queryByText("Qwen3.5 4B 다운로드")).toBeNull();
  });

  it("renders the non-blocking vertical 3-step stepper with consumer copy and hides dev sandbox path by default", () => {
    const onSeedSamples = vi.fn().mockResolvedValue(undefined);
    const onCleanupSamples = vi.fn().mockResolvedValue(undefined);
    const onTriggerScan = vi.fn().mockResolvedValue(undefined);
    const onUpdateGovernance = vi.fn().mockResolvedValue(undefined);
    const onDismiss = vi.fn();
    const onNotify = vi.fn();

    render(
      <FirstRunOnboardingCard
        health={HEALTHY_LOCAL}
        governance={BASE_GOVERNANCE}
        onSeedSamples={onSeedSamples}
        onCleanupSamples={onCleanupSamples}
        onTriggerScan={onTriggerScan}
        onUpdateGovernance={onUpdateGovernance}
        onDismiss={onDismiss}
        onNotify={onNotify}
      />,
    );

    const card = screen.getByTestId("first-run-onboarding");
    expect(card).toBeInTheDocument();
    expect(card).toHaveTextContent("따리 시작하기");
    expect(card).toHaveTextContent("내 파일은 건드리지 않고 먼저 써볼 수 있어요.");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByTestId("onboarding-step-1")).toBeInTheDocument();
    expect(screen.getByTestId("onboarding-step-2")).toBeInTheDocument();
    expect(screen.getByTestId("onboarding-step-3")).toBeInTheDocument();

    // Step 1: Zero-Egress shield & healthy local engine in consumer copy
    expect(screen.getByTestId("onboarding-step-1")).toHaveTextContent(
      "이 Mac에서만 안전하게 작동해요",
    );
    expect(screen.getByTestId("onboarding-shield-status")).toHaveTextContent("외부 전송 없음");
    expect(screen.getByRole("button", { name: "기본 기능으로 시작" })).toBeEnabled();
    expect(screen.queryByText("AI 준비 완료")).not.toBeInTheDocument();
    expect(screen.getByTestId("onboarding-step-1")).not.toHaveTextContent("oMLX :8000");
    expect(screen.queryByTestId("onboarding-offline-notice")).not.toBeInTheDocument();

    // Step 2: Managed roots with exists badges & tabular file counts
    const rootsList = screen.getByTestId("onboarding-managed-roots");
    expect(screen.getByTestId("onboarding-step-2")).toHaveTextContent("정리할 폴더를 확인해요");
    expect(rootsList).toHaveTextContent("/Users/example/Desktop");
    expect(rootsList).toHaveTextContent("확인됨");
    expect(rootsList).toHaveTextContent("파일 12개");
    expect(rootsList).toHaveTextContent("/Users/example/Downloads/Screenshots");
    expect(rootsList).toHaveTextContent("폴더 없음");
    expect(rootsList).toHaveTextContent("파일 0개");
    expect(screen.getByTestId("onboarding-step-2")).toHaveTextContent("기본 정리 방식");
    expect(screen.getByTestId("onboarding-mode-tag_in_place")).toHaveTextContent("태그만 붙이기");
    expect(screen.getByTestId("onboarding-mode-rename_in_place")).toHaveTextContent(
      "이름만 다듬기",
    );
    expect(screen.getByTestId("onboarding-mode-move_and_rename")).toHaveTextContent(
      "폴더로 옮기고 이름 다듬기",
    );

    // Step 3: Consumer copy hides soft_only=True and raw sandbox path by default
    const step3 = screen.getByTestId("onboarding-step-3");
    expect(step3).toHaveTextContent("샘플 파일로 먼저 써봐요");
    expect(step3).toHaveTextContent(
      "샘플 3개로 태그 정리와 되돌리기를 바로 체험해 보세요. 내 폴더는 건드리지 않아요.",
    );
    expect(step3).not.toHaveTextContent("soft_only=True");
    expect(screen.queryByTestId("onboarding-sandbox-path")).not.toBeInTheDocument();
    expect(screen.getByTestId("onboarding-seed-samples-button")).toHaveTextContent(
      "샘플 3개로 써보기",
    );
    expect(screen.getByTestId("onboarding-trigger-scan-button")).toHaveTextContent(
      "내 폴더 파일 찾기",
    );
    expect(screen.getByTestId("onboarding-dismiss-button")).toHaveTextContent("닫기");
    expect(screen.queryByTestId("onboarding-cleanup-samples-button")).not.toBeInTheDocument();
  });

  it("shows calm Korean offline degraded notice when local inference is unavailable", () => {
    render(
      <FirstRunOnboardingCard
        health={DEGRADED_LOCAL}
        governance={BASE_GOVERNANCE}
        onSeedSamples={vi.fn().mockResolvedValue(undefined)}
        onCleanupSamples={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onUpdateGovernance={vi.fn().mockResolvedValue(undefined)}
        onDismiss={vi.fn()}
        onNotify={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: "기본 기능으로 시작" })).toBeEnabled();
    expect(screen.getByTestId("onboarding-shield-status")).toHaveTextContent("외부 전송 없음");
  });

  it.skip("switches 3-tier OrganizationMode via onUpdateGovernance and handles errors with empathetic Korean feedback", async () => {
    const user = userEvent.setup();
    const onUpdateGovernance = vi.fn().mockResolvedValue(undefined);
    const onNotify = vi.fn();

    const { rerender } = render(
      <FirstRunOnboardingCard
        health={HEALTHY_LOCAL}
        governance={BASE_GOVERNANCE}
        onSeedSamples={vi.fn().mockResolvedValue(undefined)}
        onCleanupSamples={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onUpdateGovernance={onUpdateGovernance}
        onDismiss={vi.fn()}
        onNotify={onNotify}
      />,
    );

    const renameCard = screen.getByTestId("onboarding-mode-rename_in_place");
    const moveCard = screen.getByTestId("onboarding-mode-move_and_rename");
    expect(moveCard).toHaveAttribute("aria-checked", "true");
    expect(renameCard).toHaveAttribute("aria-checked", "false");

    await user.click(renameCard);
    await waitFor(() => {
      expect(onUpdateGovernance).toHaveBeenCalledWith({ organization_mode: "rename_in_place" });
      expect(onNotify).toHaveBeenCalledWith(
        expect.stringContaining("이름만 다듬기"),
        "safe",
      );
    });

    // Error empathy path when governance update fails
    const failingUpdate = vi.fn().mockRejectedValue(
      new DahriApiError(403, {
        type: "policy_error",
        code: "E_POLICY_DENIED",
        message: "blocked",
        retryable: false,
        fix_hint: "check policy",
        doc_url: "",
        details: {},
      }),
    );

    rerender(
      <FirstRunOnboardingCard
        health={HEALTHY_LOCAL}
        governance={{ ...BASE_GOVERNANCE, organization_mode: "tag_in_place", soft_organize_default: true }}
        onSeedSamples={vi.fn().mockResolvedValue(undefined)}
        onCleanupSamples={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onUpdateGovernance={failingUpdate}
        onDismiss={vi.fn()}
        onNotify={onNotify}
      />,
    );

    expect(screen.getByTestId("onboarding-mode-tag_in_place")).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await user.click(screen.getByTestId("onboarding-mode-move_and_rename"));

    await waitFor(() => {
      expect(failingUpdate).toHaveBeenCalledWith({ organization_mode: "move_and_rename" });
      expect(onNotify).toHaveBeenCalledWith(
        expect.stringContaining("안전 기준에 따라 이 작업을 막았어요"),
        "blocked",
      );
    });
  });

  it.skip("triggers 1-click sample seed, sample cleanup when seeded, immediate scan, and dismiss/reopen toggle", async () => {
    const user = userEvent.setup();
    const onSeedSamples = vi.fn().mockResolvedValue(undefined);
    const onCleanupSamples = vi.fn().mockResolvedValue(undefined);
    const onTriggerScan = vi.fn().mockResolvedValue(undefined);
    const onDismissSpy = vi.fn();

    function OnboardingHarness() {
      const [dismissed, setDismissed] = useState(false);
      const [sampleSeeded, setSampleSeeded] = useState(false);

      if (dismissed) {
        return (
          <button
            type="button"
            data-testid="reopen-onboarding-button"
            onClick={() => setDismissed(false)}
          >
            시작 가이드 다시 열기
          </button>
        );
      }

      return (
        <FirstRunOnboardingCard
          health={HEALTHY_LOCAL}
          governance={{ ...BASE_GOVERNANCE, sample_seeded: sampleSeeded }}
          onSeedSamples={async () => {
            await onSeedSamples();
            setSampleSeeded(true);
          }}
          onCleanupSamples={async () => {
            await onCleanupSamples();
            setSampleSeeded(false);
          }}
          onTriggerScan={onTriggerScan}
          onUpdateGovernance={vi.fn().mockResolvedValue(undefined)}
          onDismiss={() => {
            onDismissSpy();
            setDismissed(true);
          }}
          onNotify={vi.fn()}
        />
      );
    }

    render(<OnboardingHarness />);

    // 1-click sample seed reveals cleanup button
    await user.click(screen.getByTestId("onboarding-seed-samples-button"));
    await waitFor(() => {
      expect(onSeedSamples).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId("onboarding-cleanup-samples-button")).toHaveTextContent(
        "샘플 지우기",
      );
      expect(screen.getByTestId("onboarding-sample-seeded-badge")).toHaveTextContent(
        "샘플 체험 중",
      );
    });

    // 1-click sample cleanup hides cleanup button again
    await user.click(screen.getByTestId("onboarding-cleanup-samples-button"));
    await waitFor(() => {
      expect(onCleanupSamples).toHaveBeenCalledTimes(1);
      expect(screen.queryByTestId("onboarding-cleanup-samples-button")).not.toBeInTheDocument();
    });

    // Secondary CTA: immediate scan
    await user.click(screen.getByTestId("onboarding-trigger-scan-button"));
    await waitFor(() => {
      expect(onTriggerScan).toHaveBeenCalledTimes(1);
    });

    // Dismiss & reopen toggle
    await user.click(screen.getByTestId("onboarding-dismiss-button"));
    expect(onDismissSpy).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("first-run-onboarding")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("reopen-onboarding-button"));
    expect(screen.getByTestId("first-run-onboarding")).toBeInTheDocument();
  });

  it("gates raw sandbox path, model telemetry, and raw search mode behind DevModeProvider", async () => {
    const user = userEvent.setup();

    function DevModeHarness() {
      const { devMode, toggleDevMode } = useDevMode();
      return (
        <div>
          <button
            type="button"
            data-testid="harness-dev-toggle"
            aria-pressed={devMode}
            onClick={toggleDevMode}
          >
            {devMode ? "개발자 정보 켬" : "개발자 정보 끔"}
          </button>
          <ModelProfileBadge
            health={HEALTHY_LOCAL}
            variant="compact"
          />
          <FirstRunOnboardingCard
            health={HEALTHY_LOCAL}
            governance={BASE_GOVERNANCE}
            onSeedSamples={vi.fn().mockResolvedValue(undefined)}
            onCleanupSamples={vi.fn().mockResolvedValue(undefined)}
            onTriggerScan={vi.fn().mockResolvedValue(undefined)}
            onUpdateGovernance={vi.fn().mockResolvedValue(undefined)}
            onDismiss={vi.fn()}
            onNotify={vi.fn()}
          />
          <CommandPalette
            open
            onClose={vi.fn()}
            vectorEnabled
            ledgerBatches={MOCK_LEDGER_BATCHES}
            onNavigate={vi.fn()}
            onTriggerScan={vi.fn().mockResolvedValue(undefined)}
            onNotify={vi.fn()}
          />
        </div>
      );
    }

    render(
      <DevModeProvider>
        <DevModeHarness />
      </DevModeProvider>,
    );

    // Consumer defaults
    expect(screen.queryByTestId("onboarding-sandbox-path")).not.toBeInTheDocument();
    const badge = screen.getByTestId("model-profile-badge");
    expect(badge).toHaveTextContent("Qwen3.5 4B");
    expect(badge).not.toHaveTextContent(/고성능|:8000|num_ctx=4096/);
    expect(screen.queryByTestId("model-profile-selector")).not.toBeInTheDocument();
    expect(screen.getByTestId("search-mode-badge")).toHaveTextContent("의미 검색");
    expect(screen.queryByTestId("palette-cmd-traces")).not.toBeInTheDocument();

    // Toggle devMode ON
    await user.click(screen.getByTestId("harness-dev-toggle"));

    expect(screen.getByTestId("onboarding-sandbox-path")).toHaveTextContent(
      "/Users/example/.dahri/sample-inbox",
    );
    expect(badge).toHaveTextContent("compact-qwen-4b-q4 · num_ctx=4096");
    expect(badge).toHaveTextContent("Qwen3.5 4B");
    expect(screen.getByTestId("search-mode-badge")).toHaveTextContent("hybrid");
    expect(screen.getByTestId("palette-cmd-traces")).toHaveTextContent("작동 기록");
  });

  it("renders App shell with §3.1 consumer copy and reveals developer telemetry via dev-mode-toggle", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/health")) {
        return new Response(JSON.stringify(HEALTHY_LOCAL), { status: 200 });
      }
      if (url.endsWith("/api/v1/governance")) {
        return new Response(JSON.stringify(BASE_GOVERNANCE), { status: 200 });
      }
      if (url.endsWith("/api/v1/inbox") || url.endsWith("/api/v1/ledger") || url.includes("/api/v1/traces")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App initialView="inbox" enableSse={false} />);

    // Navigation labels (everyday sidebar hides 작동 기록 until devMode === true)
    expect(screen.getByTestId("nav-home")).toHaveTextContent("홈");
    expect(screen.getByTestId("nav-inbox")).toHaveTextContent("정리할 파일");
    expect(screen.queryByTestId("nav-traces")).not.toBeInTheDocument();
    expect(screen.getByTestId("nav-ledger")).toHaveTextContent("정리 내역");
    expect(screen.getByTestId("nav-storage")).toHaveTextContent("저장 공간");
    expect(screen.getByTestId("nav-insights")).toHaveTextContent("알림");

    // Removed legacy top-bar chrome & marketing badges; contextual scan button lives in Inbox
    expect(screen.queryByTestId("top-status-strip")).not.toBeInTheDocument();
    expect(screen.queryByTestId("zero-egress-badge")).not.toBeInTheDocument();
    expect(screen.queryByText(/이 Mac에서만 작동 중/)).not.toBeInTheDocument();
    expect(screen.queryByText(/외부 통신 0건/)).not.toBeInTheDocument();
    expect(screen.getByTestId("scan-trigger-button")).toHaveTextContent("새 파일 찾기");

    // Sidebar footer consumer defaults (dev-mode-toggle lives in SettingsDialog -> 개발자)
    expect(await screen.findByTestId("sidebar-onboarding-pill")).toHaveTextContent("시작 가이드");
    expect(screen.queryByTestId("dev-mode-toggle")).not.toBeInTheDocument();
    expect(screen.queryByText(/Loopback/)).not.toBeInTheDocument();

    // Onboarding renders inside empty inbox without raw sandbox path
    await screen.findByTestId("first-run-onboarding");
    expect(screen.queryByTestId("onboarding-sandbox-path")).not.toBeInTheDocument();

    // Toggle devMode ON from SettingsDialog -> 개발자 tab
    await user.click(screen.getByTestId("sidebar-settings-button"));
    await user.click(await screen.findByTestId("settings-tab-developer"));
    const devToggle = await screen.findByTestId("dev-mode-toggle");
    expect(devToggle).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByText(/Loopback/)).toBeInTheDocument();

    await user.click(devToggle);
    expect(devToggle).toHaveAttribute("aria-pressed", "true");
    await user.keyboard("{Escape}");
    expect(screen.getByTestId("nav-traces")).toHaveTextContent("작동 기록");
    expect(screen.getByTestId("onboarding-sandbox-path")).toHaveTextContent(
      "/Users/example/.dahri/sample-inbox",
    );
  });

  it("adds Governance & Onboarding quick actions in CommandPalette and omits them when optional callbacks are absent", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const onOpenGovernance = vi.fn();
    const onOpenOnboarding = vi.fn();

    const { rerender } = render(
      <CommandPalette
        open
        onClose={onClose}
        vectorEnabled
        ledgerBatches={MOCK_LEDGER_BATCHES}
        onNavigate={vi.fn()}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
        onOpenGovernance={onOpenGovernance}
        onOpenOnboarding={onOpenOnboarding}
      />,
    );

    const palette = screen.getByTestId("command-palette");
    expect(palette).toHaveTextContent("찾은 파일");
    expect(palette).toHaveTextContent("정리 내역");
    expect(palette).toHaveTextContent("빠른 실행");
    expect(palette).not.toHaveTextContent("이 Mac 안에서만 검색해요");
    expect(screen.getByTestId("palette-cmd-scan")).toHaveTextContent("새 파일 찾기");

    const govBtn = screen.getByTestId("palette-cmd-governance");
    const onboardBtn = screen.getByTestId("palette-cmd-onboarding");
    expect(govBtn).toHaveTextContent("폴더 · 보호 설정");
    expect(onboardBtn).toHaveTextContent("시작 가이드 보기");

    await user.click(govBtn);
    expect(onOpenGovernance).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);

    await user.click(onboardBtn);
    expect(onOpenOnboarding).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(2);

    // Backward-compatible mode without optional callbacks
    rerender(
      <CommandPalette
        open
        onClose={onClose}
        vectorEnabled
        ledgerBatches={MOCK_LEDGER_BATCHES}
        onNavigate={vi.fn()}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />,
    );
    expect(screen.queryByTestId("palette-cmd-governance")).not.toBeInTheDocument();
    expect(screen.queryByTestId("palette-cmd-onboarding")).not.toBeInTheDocument();
  });

  it("reveals W2 recall hits in Finder via POST /api/v1/files/reveal and formats failures via formatApiErrorKo", async () => {
    const user = userEvent.setup();
    const onNotify = vi.fn();
    let failReveal = false;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.includes("/api/v1/search?")) {
        return new Response(JSON.stringify(MOCK_SEARCH_RESPONSE), { status: 200 });
      }
      if (url.endsWith("/api/v1/files/reveal") && method === "POST") {
        if (failReveal) {
          return new Response(
            JSON.stringify({
              error: {
                type: "policy_error",
                code: "E_POLICY_DENIED",
                message: "Sacred fence blocked",
                retryable: false,
                fix_hint: "choose managed folder",
                doc_url: "",
                details: { subcode: "E_SACRED_FENCE" },
              },
            }),
            { status: 403 },
          );
        }
        return new Response(
          JSON.stringify({
            revealed_path:
              "/Users/example/Documents/Dahri/Courses/DAS6035/강의노트_12주차.png",
            executed: true,
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <CommandPalette
        open
        onClose={vi.fn()}
        vectorEnabled
        ledgerBatches={MOCK_LEDGER_BATCHES}
        onNavigate={vi.fn()}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={onNotify}
      />,
    );

    const input = screen.getByTestId("command-palette-input");
    await user.type(input, "강의노트");

    const revealBtn = await screen.findByTestId("reveal-hit-F-201");
    expect(revealBtn).toHaveTextContent("Finder에서 보기");
    expect(screen.getByTestId("purge-hit-F-201")).toHaveTextContent("검색 결과에서 숨기기");
    expect(screen.getByTestId("search-latency-readout")).toHaveTextContent("14 ms");

    // Success path
    await user.click(revealBtn);
    await waitFor(() => {
      const revealCall = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).endsWith("/api/v1/files/reveal") &&
          (init?.method ?? "").toUpperCase() === "POST",
      );
      expect(revealCall).toBeDefined();
      const headers = new Headers(revealCall![1]?.headers);
      expect(headers.get("X-Dahri-CSRF")).toBe("1");
      expect(JSON.parse(String(revealCall![1]?.body))).toEqual({ file_id: "F-201" });
      expect(screen.getByTestId("palette-status-note")).toHaveTextContent(
        "Finder에서 파일을 열었어요: 강의노트_12주차.png",
      );
      expect(onNotify).toHaveBeenCalledWith(
        expect.stringContaining("강의노트_12주차.png"),
        "safe",
      );
    });

    // Error empathy path (403 E_SACRED_FENCE)
    failReveal = true;
    await user.click(revealBtn);
    await waitFor(() => {
      expect(screen.getByTestId("palette-status-note")).toHaveTextContent(
        "보호하는 폴더나 파일은 따리가 건드리지 않아요",
      );
      expect(onNotify).toHaveBeenCalledWith(
        expect.stringContaining("보호하는 폴더나 파일은 따리가 건드리지 않아요"),
        "blocked",
      );
    });
  });

  it("deep-links storageSubTab ai_weights, app_remnants, quarantine, and settings tabs from CommandPalette", async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    const onOpenSettings = vi.fn();

    render(
      <CommandPalette
        open
        onClose={vi.fn()}
        vectorEnabled={false}
        ledgerBatches={[]}
        onNavigate={onNavigate}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
        onOpenSettings={onOpenSettings}
      />,
    );

    await user.click(screen.getByTestId("palette-cmd-storage-ai-weights"));
    expect(onNavigate).toHaveBeenCalledWith("storage", {
      storageTab: "cleanup",
      storageSubTab: "ai_weights",
    });

    await user.click(screen.getByTestId("palette-cmd-storage-remnants"));
    expect(onNavigate).toHaveBeenCalledWith("storage", { storageTab: "apps" });

    await user.click(screen.getByTestId("palette-cmd-storage-quarantine"));
    expect(onNavigate).toHaveBeenCalledWith("storage", { storageTab: "overview" });

    await user.click(screen.getByTestId("palette-cmd-settings-care"));
    expect(onOpenSettings).toHaveBeenCalledWith("care");

    await user.click(screen.getByTestId("palette-cmd-settings-notifications"));
    expect(onOpenSettings).toHaveBeenCalledWith("notifications");
  });
});
