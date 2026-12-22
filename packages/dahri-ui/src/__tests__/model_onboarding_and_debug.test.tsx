import { ModelProvider } from "../lib/modelSetup";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { DebugLogConsole } from "../components/DebugLogConsole";
import { ModelSettingsContent } from "../components/ModelProfileBadge";
import { DahriApiError } from "../lib/apiClient";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import type {
  DebugLogEntry,
  GovernanceResponse,
  HealthResponse,
  InboxBatchSummary,
} from "../lib/types";

const BASE_HEALTH_MISSING_MODEL: HealthResponse = {
  status: "degraded",
  active_profile: "balanced-qwen-8b-q4",
  active_model: "qwen3-vl:8b",
  omlx_ok: false,
  ollama_ok: true,
  models_loaded: ["bge-m3:latest"],
  ttft_ms: null,
  mole_version: "1.75.0",
  vector_enabled: true,
  chat_model_ready: false,
  embed_model_ready: true,
  missing_models: ["qwen3-vl:8b"],
  debug_level: "INFO",
  thermal_memory: {
    memory_measured: true,
    ram_total_bytes: 32 * 1024 ** 3,
    ram_used_bytes: 12 * 1024 ** 3,
    memory_pressure: "normal",
    thermal_state: "nominal",
  },
  selection_source: "auto",
  inference_deferred: false,
};

const BASE_GOVERNANCE: GovernanceResponse = {
  w1_managed_roots: [
    { path: "/Users/tester/Desktop", exists: true, file_count: 5, screenshots_only: false, organization_paused: false },
  ],
  canonical_destinations: {
    courses: "~/Documents/Dahri/Courses",
  },
  sacred_fences: {
    blocked_prefixes: ["~/.ssh"],
    blocked_path_segments: [".git"],
    workspace_marker_files: [".git"],
    secret_filename_globs: [".env*"],
  },
  soft_organize_default: false,
  organization_mode: "move_and_rename",
  screenshot_dir_managed: false,
  onboarding_completed: true,
  zero_egress_active: true,
  sample_inbox_path: "/Users/tester/.dahri/sample-inbox",
  sample_seeded: false,
};

const NON_EMPTY_INBOX: InboxBatchSummary[] = [
  {
    batch_id: "B-001",
    plan_id: "P-001",
    run_id: "R-001",
    status: "AWAITING_APPROVAL",
    autonomy_tier: "L2",
    plan: {
      plan_id: "P-001",
      policy_version: "1.0",
      routing_pattern: "DIRECT_1TURN",
      autonomy_tier_requested: "L2",
      actions: [
        {
          action_id: "A-1",
          op: "write_tags",
          entry_kind: "file",
          source_file_id: "F-1",
          source_path: "/Users/tester/Desktop/report.pdf",
          expected_volume_uuid: "VOL-1",
          expected_inode: 101,
          expected_size_bytes: 2048,
          expected_mtime_ns: 1000,
          finder_tags: ["보고서"],
          evidence_summary: "보고서 PDF",
        },
      ],
    },
    verdict: {
      plan_id: "P-001",
      decision: "REQUIRE_APPROVAL",
      effective_autonomy_tier: "L2",
      additional_confirmation_required: false,
      prechecks: [],
      denial_codes: [],
    },
  },
];

const SAMPLE_DEBUG_ENTRIES: DebugLogEntry[] = [
  {
    seq: 1,
    ts: "2026-12-07T16:10:01.120Z",
    level: "DEBUG",
    subsystem: "http",
    event: "http_request",
    message: "GET /api/v1/health 200",
    duration_ms: 4.2,
    fields: {},
  },
  {
    seq: 2,
    ts: "2026-12-07T16:10:02.450Z",
    level: "INFO",
    subsystem: "inference",
    event: "extract_done",
    message: "Qwen3.5 extract complete",
    duration_ms: 1996.0,
    fields: { prefix_cache_hit_pct: 59.75 },
  },
  {
    seq: 3,
    ts: "2026-12-07T16:10:03.780Z",
    level: "WARNING",
    subsystem: "models",
    event: "verify_connection",
    message: "qwen3-vl:8b missing on loopback",
    duration_ms: 12.0,
    fields: {},
  },
  {
    seq: 4,
    ts: "2026-12-07T16:10:04.900Z",
    level: "ERROR",
    subsystem: "w1",
    event: "scan_error",
    message: "Failed to read root path",
    duration_ms: 8.0,
    fields: {},
  },
];

describe("Issue #38 — Qwen3.5 4B, ?setup=models & DebugLogConsole", () => {
  afterEach(() => {
    window.history.replaceState({}, "", "/");
    try {
      if (typeof window.localStorage?.removeItem === "function") {
        window.localStorage.removeItem("dahri-dev-mode");
      }
    } catch {
      // ignore storage errors in test environment
    }
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("shows only the active pack and allows switching to basic mode", async () => {
    const user = userEvent.setup();
    const close = vi.fn();
    const fetchMock = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) =>
      Response.json(init?.method === "POST" ? { provider: "off" } :
        { provider: "local", model_setup_stage: "enabled", pack_model: "qwen3.5:4b", pack_installed: true }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ModelProvider><ModelSettingsContent onClose={close} onBusyChange={vi.fn()} /></ModelProvider>);
    expect(await screen.findByTestId("model-readiness-badge")).toHaveTextContent("Qwen3.5 4B · 사용 중");
    expect(screen.queryByRole("combobox")).toBeNull();
    await user.click(screen.getByRole("button", { name: "AI 기능 끄기" }));
    await waitFor(() => expect(close).toHaveBeenCalledOnce());
    expect(JSON.parse(String(fetchMock.mock.calls.find(([, init]) => init?.method === "POST")?.[1]?.body))).toEqual({ provider: "off" });
  });

  it("keeps a failed download retryable without activating a model", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async () => Response.json({
      provider: "off", model_setup_stage: "error", pack_installed: false, pack_model: "qwen3.5:4b",
      pull: { active: false, phase: "error", error: "디스크 공간이 부족합니다." },
    }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ModelProvider><ModelSettingsContent onClose={vi.fn()} onBusyChange={vi.fn()} /></ModelProvider>);
    expect(await screen.findByRole("alert")).toHaveTextContent("디스크 공간");
    await user.click(screen.getByRole("button", { name: "AI 모델 받기 · 약 3.5GB" }));
    await user.click(screen.getByRole("button", { name: "나중에" }));
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(screen.queryByRole("button", { name: "응답 확인 후 사용" })).toBeNull();
  });

  it("rechecks the installed pack after a verification error without requesting another download", async () => {
    const close = vi.fn();
    const fetchMock = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) =>
      Response.json(init?.method === "POST" ? { provider: "local" } : {
        provider: "off", model_setup_stage: "error", pack_installed: true, pack_model: "qwen3.5:4b",
        pull: { active: false, phase: "error" },
      }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ModelProvider><ModelSettingsContent onClose={close} onBusyChange={vi.fn()} /></ModelProvider>);
    expect(await screen.findByRole("alert")).toHaveTextContent("모델 응답을 다시 확인");
    expect(screen.queryByRole("button", { name: /AI 모델 받기/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "응답 확인 후 사용" }));
    await waitFor(() => expect(close).toHaveBeenCalledOnce());
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("models/pull"))).toBe(false);
    expect(JSON.parse(String(fetchMock.mock.calls.find(([, init]) => init?.method === "POST")?.[1]?.body))).toEqual({ provider: "local" });
  });

  it("maps E_MODEL_PULL_IN_PROGRESS 409 subcode to natural Korean empathy copy", () => {
    const err = new DahriApiError(409, {
      type: "conflict_error",
      code: "E_BATCH_ALREADY_COMMITTING",
      message: "pull already in progress",
      retryable: true,
      fix_hint: "wait",
      doc_url: "",
      details: { subcode: "E_MODEL_PULL_IN_PROGRESS" },
    });
    const friendly = formatApiErrorKo(err);
    expect(friendly.subcode).toBe("E_MODEL_PULL_IN_PROGRESS");
    expect(friendly.title).toContain("모델 다운로드 중");
    expect(friendly.actionHint).toContain("다운로드가 끝난 뒤 다시 시도하세요");
  });

  it("formats E_RECIPE_PATHS_REQUIRED and E_MOLE_UNAVAILABLE with clean Korean copy (zero 임시 보관 / (mo))", () => {
    const pathsReq = formatApiErrorKo(
      new DahriApiError(400, {
        type: "validation_error",
        code: "E_VALIDATION_ERROR",
        message: "paths required",
        retryable: false,
        fix_hint: "select paths",
        doc_url: "",
        details: { subcode: "E_RECIPE_PATHS_REQUIRED" },
      }),
    );
    expect(pathsReq.title).toContain("복원 대기함");
    expect(pathsReq.title).not.toContain("임시 보관");

    const nativeStorageErr = formatApiErrorKo(
      new DahriApiError(503, {
        type: "service_unavailable",
        code: "E_MOLE_UNAVAILABLE",
        message: "storage unavailable",
        retryable: true,
        fix_hint: "retry",
        doc_url: "",
        details: {},
      }),
    );
    expect(nativeStorageErr.title).toBe("저장 공간 분석을 마치지 못했습니다");
    expect(nativeStorageErr.actionHint).toBe("잠시 후 다시 점검하세요.");
    expect(nativeStorageErr.safetyNote).toBe("");
  });

  it("distinguishes an undo conflict from an unknown request outcome", () => {
    const conflict = formatApiErrorKo({
      code: "E_UNDO_CONFLICT",
      message: "changed",
      details: { subcode: "E_UNDO_HASH_MISMATCH" },
    });
    expect(conflict.title).toBe("파일 내용이 바뀌어 복원을 멈췄습니다");
    expect(conflict.actionHint).toContain("정리 내역");
    const unknown = formatApiErrorKo(new Error("private file detail"));
    expect(unknown.title).toBe("요청 결과를 확인하지 못했습니다");
    expect(unknown.safetyNote).toBe("");
    expect(unknown.cause).not.toContain("private file detail");
  });

  it("opens only AI settings from the menu link, even with a pending inbox", async () => {
    const user = userEvent.setup();
    window.history.replaceState({}, "", "/?setup=models");

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/health")) {
        return new Response(JSON.stringify(BASE_HEALTH_MISSING_MODEL), {
          status: 200,
        });
      }
      if (url.endsWith("/api/v1/governance")) {
        return new Response(JSON.stringify(BASE_GOVERNANCE), { status: 200 });
      }
      if (url.endsWith("/api/v1/inbox")) {
        return new Response(JSON.stringify(NON_EMPTY_INBOX), { status: 200 });
      }
      if (url.endsWith("/api/v1/ledger") || url.includes("/api/v1/traces")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.endsWith("/api/v1/conversation/provider")) {
        return new Response(JSON.stringify({ provider: "off", pack_installed: false }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App enableSse={false} />);

    expect(await screen.findByTestId("model-readiness-badge")).toHaveTextContent("Qwen3.5 4B · 선택 사항");
    expect(screen.queryByTestId("first-run-onboarding")).toBeNull();
    expect(screen.queryByTestId("inbox-row-P-001")).toBeNull();
    await user.keyboard("{Escape}");
    expect(screen.queryByTestId("model-readiness-badge")).toBeNull();
    expect(window.location.pathname + window.location.search).toBe("/");
  });

  it("honors ?dev=1&logs=1 in App, separates UI display filter from server DEBUG toggle, and collapses on Escape", async () => {
    const user = userEvent.setup();
    window.history.replaceState({}, "", "/?dev=1&logs=1");

    const levelPosts: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/v1/health")) {
        return new Response(JSON.stringify(BASE_HEALTH_MISSING_MODEL), {
          status: 200,
        });
      }
      if (url.endsWith("/api/v1/governance")) {
        return new Response(JSON.stringify(BASE_GOVERNANCE), { status: 200 });
      }
      if (
        url.endsWith("/api/v1/inbox") ||
        url.endsWith("/api/v1/ledger") ||
        url.includes("/api/v1/traces")
      ) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes("/api/v1/debug/logs")) {
        return new Response(
          JSON.stringify({
            level: "INFO",
            log_path: "/Users/tester/.dahri/logs/dahri-debug.jsonl",
            total_in_ring: SAMPLE_DEBUG_ENTRIES.length,
            entries: SAMPLE_DEBUG_ENTRIES,
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/debug/level") && method === "POST") {
        const parsed = JSON.parse(String(init?.body)) as { level: string };
        levelPosts.push(parsed.level);
        return new Response(JSON.stringify({ level: parsed.level }), {
          status: 200,
        });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App enableSse={false} />);

    // ?dev=1&logs=1 turns devMode ON and expands DebugLogConsole
    const consoleEl = await screen.findByTestId("debug-log-console");
    expect(consoleEl).toHaveAttribute("data-open", "true");
    await screen.findByTestId("debug-log-row-2");
    expect(screen.getByTestId("debug-log-row-2")).toHaveTextContent("KV 59.8%");

    // Changing UI display level filter filters rows ONLY — zero POST /api/v1/debug/level calls
    const filterSelect = screen.getByTestId("debug-display-level-filter");
    await user.selectOptions(filterSelect, "ERROR");
    expect(screen.queryByTestId("debug-log-row-2")).not.toBeInTheDocument();
    expect(screen.getByTestId("debug-log-row-4")).toBeInTheDocument();
    expect(levelPosts).toEqual([]);

    // Reset filter to ALL and test subsystem chip
    await user.selectOptions(filterSelect, "ALL");
    await user.click(screen.getByTestId("debug-subsystem-chip-models"));
    expect(screen.getByTestId("debug-log-row-3")).toBeInTheDocument();
    expect(screen.queryByTestId("debug-log-row-4")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("debug-subsystem-chip-all"));

    // Explicit server toggle calls POST /api/v1/debug/level
    const serverToggle = screen.getByTestId("debug-server-level-toggle");
    expect(serverToggle).toHaveAttribute("aria-checked", "false");
    await user.click(serverToggle);
    await waitFor(() => {
      expect(levelPosts).toEqual(["DEBUG"]);
      expect(serverToggle).toHaveAttribute("aria-checked", "true");
    });

    // Pause/resume badge vs button labels
    expect(screen.getByTestId("debug-console-stream-badge")).toHaveTextContent(
      "실시간 수신 중",
    );
    await user.click(screen.getByTestId("debug-stream-pause-button"));
    expect(screen.getByTestId("debug-console-stream-badge")).toHaveTextContent(
      "일시 정지됨",
    );
    expect(screen.getByTestId("debug-stream-pause-button")).toHaveTextContent(
      "다시 받기",
    );

    // Client clear displays natural Korean empty state
    await user.click(screen.getByTestId("debug-clear-button"));
    expect(screen.getByTestId("debug-log-empty")).toHaveTextContent(
      "아직 기록된 활동이 없어요. 폴더 스캔이나 연결 테스트를 실행하면 여기에 실시간으로 표시돼요.",
    );

    // Escape collapses DebugLogConsole
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.getByTestId("debug-log-console")).toHaveAttribute(
        "data-open",
        "false",
      );
    });
  });

  it("copies filtered logs as JSONL with 복사했어요 feedback and exposes all 7 subsystem chips", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/debug/logs")) {
        return new Response(
          JSON.stringify({
            level: "INFO",
            log_path: "/tmp/dahri-debug.jsonl",
            total_in_ring: SAMPLE_DEBUG_ENTRIES.length,
            entries: SAMPLE_DEBUG_ENTRIES,
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <DebugLogConsole open onToggleOpen={vi.fn()} latestEvent={null} />,
    );

    await screen.findByTestId("debug-log-row-1");
    for (const sub of [
      "all",
      "http",
      "inference",
      "w1",
      "models",
      "ledger",
      "daemon",
      "governance",
    ]) {
      expect(
        screen.getByTestId(`debug-subsystem-chip-${sub}`),
      ).toBeInTheDocument();
    }

    await user.click(screen.getByTestId("debug-copy-jsonl-button"));
    expect(writeText).toHaveBeenCalledTimes(1);
    const copiedLines = writeText.mock.calls[0][0].split("\n");
    expect(copiedLines).toHaveLength(4);
    expect(JSON.parse(copiedLines[1]).subsystem).toBe("inference");
    expect(screen.getByTestId("debug-copy-jsonl-button")).toHaveTextContent(
      "복사했어요",
    );
  });
});
