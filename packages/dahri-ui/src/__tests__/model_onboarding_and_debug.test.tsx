import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { DebugLogConsole } from "../components/DebugLogConsole";
import { ModelSettingsContent } from "../components/ModelProfileBadge";
import { LocalModelSetupPanel } from "../components/LocalModelSetupPanel";
import { DahriApiError } from "../lib/apiClient";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import type {
  ConnectionVerifyResult,
  DebugLogEntry,
  GovernanceResponse,
  HealthResponse,
  InboxBatchSummary,
  ModelOnboardingStatus,
  ModelPullState,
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
    { path: "/Users/tester/Desktop", exists: true, file_count: 5, screenshots_only: false },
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

function makeModelStatus(
  overrides: Partial<ModelOnboardingStatus> = {},
): ModelOnboardingStatus {
  return {
    configured_profile: "balanced-qwen-8b-q4",
    active_profile: "balanced-qwen-8b-q4",
    selection_source: "auto",
    active_model: "qwen3-vl:8b",
    recommended_profile: "balanced-qwen-8b-q4",
    recommended_model: "qwen3-vl:8b",
    recommendation_reason: "기본",
    host_ram_gib: 32,
    omlx_base_url: "http://127.0.0.1:8000/v1",
    ollama_base_url: "http://127.0.0.1:11434",
    omlx_reachable: false,
    ollama_reachable: true,
    omlx_latency_ms: null,
    ollama_latency_ms: 14,
    omlx_binary_path: null,
    ollama_binary_path: "/opt/homebrew/bin/ollama",
    omlx_models: [],
    ollama_models: ["bge-m3:latest"],
    active_chat_model_ready: false,
    active_embed_model_ready: true,
    active_overall_ready: false,
    active_missing_models: ["qwen3-vl:8b"],
    profiles: [
      {
        profile_id: "workstation-qwen38-q4",
        backend: "openai_compat_local",
        base_url: "http://127.0.0.1:8000/v1",
        reachable: false,
        chat_model: "Qwen3.8-27B-Uncensored-oQ4e-mtp",
        embed_model: "bge-m3",
        description_ko: "워크스테이션",
        is_active: false,
        is_recommended: false,
        chat_model_ready: false,
        embed_model_ready: true,
        overall_ready: false,
        missing_models: ["Qwen3.8-27B-Uncensored-oQ4e-mtp"],
        can_auto_pull: false,
      },
      {
        profile_id: "balanced-qwen-8b-q4",
        backend: "ollama_local",
        base_url: "http://127.0.0.1:11434",
        reachable: true,
        chat_model: "qwen3-vl:8b",
        embed_model: "bge-m3",
        description_ko: "균형형",
        is_active: true,
        is_recommended: true,
        chat_model_ready: false,
        embed_model_ready: true,
        overall_ready: false,
        missing_models: ["qwen3-vl:8b"],
        can_auto_pull: true,
      },
    ],
    active_pull: null,
    install_commands: {
      brew_ollama: "brew install ollama",
      ollama_serve: "OLLAMA_NO_CLOUD=1 ollama serve",
      ollama_pull: "ollama pull qwen3-vl:8b",
      omlx_serve: "omlx serve --port 8000",
    },
    ...overrides,
  };
}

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
    message: "Qwen3.8 extract complete",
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

describe("Issue #38 — LocalModelSetupPanel, ?setup=models & DebugLogConsole", () => {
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

  it("shows honest missing-model readiness (never false-positive ready) and supports sequential pull + live progress + cancel", async () => {
    const user = userEvent.setup();
    const statusMissingBoth = makeModelStatus({
      ollama_models: [],
      active_embed_model_ready: false,
      active_missing_models: ["qwen3-vl:8b", "bge-m3"],
      profiles: [
        {
          profile_id: "balanced-qwen-8b-q4",
          backend: "ollama_local",
          base_url: "http://127.0.0.1:11434",
          reachable: true,
          chat_model: "qwen3-vl:8b",
          embed_model: "bge-m3",
          description_ko: "균형형",
          is_active: true,
          is_recommended: true,
          chat_model_ready: false,
          embed_model_ready: false,
          overall_ready: false,
          missing_models: ["qwen3-vl:8b", "bge-m3"],
          can_auto_pull: true,
        },
      ],
    });

    const pullStarted: ModelPullState = {
      active: true,
      conversation_pack: false,
      model_count: 1,
      model: "qwen3-vl:8b",
      queue: ["qwen3-vl:8b", "bge-m3"],
      status: "pulling manifest",
      phase: "manifest",
      completed_bytes: 0,
      total_bytes: 0,
      percent: 0,
      error: null,
      started_at: "2026-12-07T16:10:00Z",
      updated_at: "2026-12-07T16:10:00Z",
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/v1/models/status")) {
        return new Response(JSON.stringify(statusMissingBoth), { status: 200 });
      }
      if (url.endsWith("/api/v1/models/pull") && method === "POST") {
        return new Response(JSON.stringify(pullStarted), { status: 202 });
      }
      if (url.endsWith("/api/v1/models/pull/cancel") && method === "POST") {
        return new Response(
          JSON.stringify({ cancelled: true, model: "qwen3-vl:8b" }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const onNotify = vi.fn();
    const { rerender } = render(
      <LocalModelSetupPanel
        health={BASE_HEALTH_MISSING_MODEL}
        onNotify={onNotify}
      />,
    );

    // Honest missing-model state (NO false-positive "AI 준비 완료")
    const badge = await screen.findByTestId("model-readiness-badge");
    await waitFor(() => {
      expect(badge).toHaveTextContent("모델 내려받기 필요");
    });
    expect(screen.queryByText("AI 준비 완료")).not.toBeInTheDocument();
    expect(screen.getByText(/대화에 쓸 모델을 이 Mac에 내려받을까요/)).toBeVisible();
    expect(screen.getByTestId("model-missing-list")).not.toHaveTextContent("bge-m3");
    await user.click(screen.getByRole("checkbox", { name: /검색 모델도/ }));
    expect(screen.getByTestId("model-missing-list")).toHaveTextContent(
      "qwen3-vl:8b, bge-m3",
    );
    expect(screen.getByTestId("model-ram-recommendation-badge")).toHaveTextContent(
      "이 Mac (32GB) 기준",
    );

    // Trigger sequential pull for chat + embed
    await user.click(screen.getByTestId("model-pull-button"));
    await waitFor(() => {
      const pullCall = fetchMock.mock.calls.find(
        ([u, init]) =>
          String(u).endsWith("/api/v1/models/pull") &&
          (init?.method ?? "").toUpperCase() === "POST",
      );
      expect(pullCall).toBeDefined();
      expect(JSON.parse(String(pullCall![1]?.body))).toEqual({
        model: "qwen3-vl:8b",
        additional_models: ["bge-m3"],
      });
    });

    expect(screen.queryByTestId("model-pull-percent")).not.toBeInTheDocument();

    // Live SSE pull progress update with Korean phase, progressbar & MiB/GiB counter
    const downloadingState: ModelPullState = {
      ...pullStarted,
      status: "downloading",
      phase: "downloading",
      completed_bytes: 1536 * 1024 * 1024,
      total_bytes: 4096 * 1024 * 1024,
      percent: 37.5,
      updated_at: "2026-12-07T16:10:05Z",
    };
    rerender(
      <LocalModelSetupPanel
        health={BASE_HEALTH_MISSING_MODEL}
        livePullState={downloadingState}
        onSkipWithoutAi={vi.fn()}
        onNotify={onNotify}
      />,
    );

    const progressSection = await screen.findByTestId("model-pull-progress");
    expect(progressSection).toHaveTextContent("모델 내려받는 중");
    expect(screen.getByRole("button", { name: "AI 없이 먼저 시작하기" })).toBeEnabled();
    expect(progressSection).toHaveTextContent("qwen3-vl:8b 외 1개");
    const bar = screen.getByRole("progressbar", { name: "모델 내려받기 진행률" });
    expect(bar).toHaveAttribute("aria-valuenow", "38");
    expect(screen.getByTestId("model-pull-bytes")).toHaveTextContent(
      "1.50 GiB / 4.00 GiB",
    );

    // A previous request can finish late. Its receipt must never replace this transfer.
    rerender(
      <LocalModelSetupPanel
        health={BASE_HEALTH_MISSING_MODEL}
        livePullState={{ ...pullStarted, active: false, phase: "completed",
          started_at: "2026-12-07T16:09:00Z", updated_at: "2026-12-07T16:10:09Z" }}
        onNotify={onNotify}
      />,
    );
    expect(screen.getByTestId("model-pull-percent")).toHaveTextContent("현재 파일 37.5%");
    // Cancel active pull
    await user.click(screen.getByTestId("model-pull-cancel-button"));
    await waitFor(() => {
      const cancelCall = fetchMock.mock.calls.find(
        ([u, init]) =>
          String(u).endsWith("/api/v1/models/pull/cancel") &&
          (init?.method ?? "").toUpperCase() === "POST",
      );
      expect(JSON.parse(String(cancelCall?.[1]?.body))).toEqual({ started_at: pullStarted.started_at });
      expect(screen.getByTestId("model-setup-feedback")).toHaveTextContent(
        "모델 내려받기를 취소했어요.",
      );
    });
  });

  it("keeps the option to start without AI when installation status is unavailable", async () => {
    const onSkipWithoutAi = vi.fn();
    const status = makeModelStatus({ active_chat_model_ready: true, active_overall_ready: true });
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(status)))
      .mockResolvedValueOnce(new Response(null, { status: 503 })));
    const props = { onSkipWithoutAi, onNotify: vi.fn() };
    const { rerender } = render(<LocalModelSetupPanel {...props}
      health={{ ...BASE_HEALTH_MISSING_MODEL, chat_model_ready: true }} />);
    await screen.findByTestId("model-ram-recommendation-badge");
    expect(screen.queryByRole("button", { name: "AI 없이 먼저 시작하기" })).toBeNull();
    rerender(<LocalModelSetupPanel {...props} health={BASE_HEALTH_MISSING_MODEL} />);
    await waitFor(() => expect(screen.getByTestId("model-readiness-badge")).toHaveTextContent("모델 확인 필요"));
    await userEvent.click(screen.getByRole("button", { name: "AI 없이 먼저 시작하기" }));
    expect(onSkipWithoutAi).toHaveBeenCalledTimes(1);
  });

  it("keeps a custom endpoint from downloading to the default server", async () => {
    const status = makeModelStatus();
    const active = status.profiles!.find((p) => p.is_active)!;
    active.base_url = "http://127.0.0.1:11439";
    const writes: unknown[] = [];
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      if (init.body) writes.push([url, JSON.parse(String(init.body))]);
      return Response.json(status);
    });
    render(<LocalModelSetupPanel health={BASE_HEALTH_MISSING_MODEL} onNotify={vi.fn()} />);
    expect(await screen.findByText(/직접 설정한 Ollama/)).toBeInTheDocument();
    expect(screen.queryByTestId("model-pull-button")).not.toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByTestId("advanced-endpoints-summary"));
    expect(screen.getByLabelText("Ollama 서버 주소")).toHaveValue(active.base_url);
    const search = screen.getByLabelText("검색용 Ollama 기본 주소");
    expect(search).toHaveValue(status.ollama_base_url);
    await user.clear(search);
    await user.type(search, "http://localhost:11444");
    await user.click(screen.getByLabelText(/기본 주소 변경에 동의/));
    await user.click(screen.getByRole("button", { name: "Ollama 기본 주소 저장" }));
    expect(writes).toEqual([["/api/v1/models/endpoints", { ollama_base_url: "http://localhost:11444" }]]);
  });

  it("confirms global search changes separately and checks any affected chat before saving", async () => {
    const user = userEvent.setup();
    const status = makeModelStatus();
    const requests: unknown[] = [];
    let verified = false;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      if (url.endsWith("/models/status")) return Response.json(status);
      const body = JSON.parse(String(init.body));
      requests.push([url, body]);
      return Response.json({ ...body, verified, message_ko: "응답 확인 실패" });
    });
    render(<LocalModelSetupPanel health={BASE_HEALTH_MISSING_MODEL} onNotify={vi.fn()} />);
    await user.click(await screen.findByTestId("advanced-endpoints-summary"));
    await user.click(screen.getByText("이미 쓰는 Ollama 연결하기"));
    await user.type(screen.getByLabelText("Ollama 서버 주소"), "9");
    const address = screen.getByLabelText("검색용 Ollama 기본 주소");
    expect(address).toHaveValue(status.ollama_base_url);
    const save = screen.getByRole("button", { name: "Ollama 기본 주소 저장" });
    const base_url = "http://127.0.0.1:11439";
    await user.clear(address);
    await user.type(address, base_url);
    expect(save).toBeDisabled();
    await user.click(screen.getByLabelText(/기본 주소 변경에 동의/));
    await user.click(save);
    expect(await screen.findByTestId("endpoints-error")).toHaveTextContent("응답");
    expect(requests).toEqual([["/api/v1/models/ollama", { base_url, chat_model: "qwen3-vl:8b", apply: false }]]);
    verified = true;
    await user.click(save);
    expect(await screen.findByTestId("endpoints-saved-note")).toHaveTextContent("기본 주소");
    expect(requests.at(-1)).toEqual(["/api/v1/models/endpoints", { ollama_base_url: base_url }]);
  });

  it("tests advanced Ollama before applying the same pair and warns from reported size", async () => {
    const user = userEvent.setup();
    const requests: unknown[] = [];
    const pair = { base_url: "http://127.0.0.1:11447", chat_model: "local:exact", expected_digest: "a".repeat(64) };
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      if (url.endsWith("/models/status")) return Response.json(makeModelStatus());
      if (url.endsWith("/inspect")) return Response.json({ base_url: pair.base_url, version: "0.40.22",
        models: [{ name: pair.chat_model, digest: pair.expected_digest, parameter_size: "3.8B" }] });
      const body = JSON.parse(String(init.body));
      requests.push([url, init.method, body]);
      return Response.json({ ...body, verified: true, applied: body.apply,
        message_ko: body.apply ? "모델을 적용했습니다." : "설치 목록과 대화 응답을 확인했습니다." });
    });
    const refreshed = vi.fn();
    render(<LocalModelSetupPanel health={BASE_HEALTH_MISSING_MODEL} onNotify={vi.fn()} onRefreshParent={refreshed} />);
    await user.click(await screen.findByText("이미 쓰는 Ollama 연결하기"));
    const address = screen.getByLabelText("Ollama 서버 주소");
    await user.clear(address);
    await user.type(address, pair.base_url);
    await user.click(screen.getByRole("button", { name: "서버 확인" }));
    expect(screen.queryByText("이 모델 적용")).not.toBeInTheDocument();
    expect((await screen.findByText(/3.8B.*복잡한/)).querySelector("svg")).toHaveAttribute("width", "14");
    await user.click(screen.getByRole("button", { name: "Ollama 응답 확인" }));
    expect(screen.getByText(/적용하면.*대화와 작성 중인 내용/)).toBeInTheDocument();
    expect(requests).toEqual([["/api/v1/models/ollama", "POST", { ...pair, apply: false }]]);
    expect(refreshed).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "이 모델 적용" }));
    expect(await screen.findByText("모델을 적용했습니다.")).toBeInTheDocument();
    expect(requests.at(-1)).toEqual(["/api/v1/models/ollama", "POST", { ...pair, apply: true }]);
    expect(refreshed).toHaveBeenCalledTimes(1);
  });

  it("discards stale advanced Ollama results when editing in model settings", async () => {
    const user = userEvent.setup();
    let sendReply!: () => void;
    let delay = true;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      if (url.endsWith("/provider")) return Response.json({ provider: "off", apple: "available" });
      if (url.endsWith("/inspect")) return Response.json({ base_url: "http://127.0.0.1:11434", version: "0.40.22",
        models: ["trial:4b", "model:1b"].map(name => ({ name, digest: "a".repeat(64), parameter_size: null })) });
      if (delay) await new Promise<void>(resolve => { sendReply = resolve; });
      return Response.json({
        ...JSON.parse(String(init.body)), parameter_size: null, verified: true, applied: false,
        message_ko: "설치 목록과 대화 응답을 확인했습니다.",
      });
    });
    render(<ModelSettingsContent health={{ ...BASE_HEALTH_MISSING_MODEL, selection_source: "auto",
      recommended_model: "qwen3-vl:4b", recommendation_reason: "경량 모델을 추천합니다." }}
      checking={false} onRetry={vi.fn()} onClose={vi.fn()} onSetup={vi.fn()} onSelectPreset={vi.fn()} />);
    expect(screen.queryAllByText(/추천 모델|추천합니다/)).toHaveLength(0);
    await user.click(await screen.findByText("이미 쓰는 Ollama 연결하기"));
    const address = await screen.findByLabelText("Ollama 서버 주소");
    await user.click(screen.getByText("서버 확인"));
    const input = screen.getByLabelText("설치된 모델");
    expect(input).toHaveValue("");
    await user.selectOptions(input, "trial:4b");
    await user.click(screen.getByRole("button", { name: "Ollama 응답 확인" }));
    await user.type(address, "0");
    await user.type(address, "{Backspace}");
    delay = false;
    sendReply();
    await waitFor(() => expect(screen.getByText("서버 확인")).toBeEnabled());
    expect(screen.queryByText("이 모델 적용")).not.toBeInTheDocument();
    await user.click(screen.getByText("서버 확인"));
    const tag = screen.getByLabelText("설치된 모델");
    await user.selectOptions(tag, "model:1b");
    await user.click(screen.getByText("Ollama 응답 확인"));
    expect(await screen.findByText("이 모델 적용")).toBeInTheDocument();
    expect(screen.queryByText(/작은 모델/)).not.toBeInTheDocument();
    await user.selectOptions(tag, "trial:4b");
    expect(screen.queryByText("이 모델 적용")).not.toBeInTheDocument();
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
    expect(friendly.title).toContain("이미 다른 모델을 내려받고 있어요");
    expect(friendly.actionHint).toContain("완료되거나 취소된 뒤 다시 시도해 주세요");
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
    expect(nativeStorageErr.cause).toContain("자체 저장 공간 분석 엔진");
    expect(nativeStorageErr.cause).not.toContain("(mo)");
  });

  it("handles Journey 1 (Ollama not installed): brew copy feedback, Ollama.app guidance, recheck, and skip without AI", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const missingBinaryStatus = makeModelStatus({
      ollama_reachable: false,
      ollama_binary_path: null,
      ollama_models: [],
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/models/status")) {
        return new Response(JSON.stringify(missingBinaryStatus), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const onSkipWithoutAi = vi.fn();
    render(
      <LocalModelSetupPanel
        health={BASE_HEALTH_MISSING_MODEL}
        onSkipWithoutAi={onSkipWithoutAi}
        onNotify={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("model-readiness-badge")).toHaveTextContent(
        "로컬 엔진 미설치",
      );
    });
    expect(screen.getByText(/자유롭게 대화하려면/)).toBeVisible();
    expect(screen.getByTestId("brew-ollama-command")).toHaveTextContent(
      "brew install ollama",
    );
    expect(screen.getByTestId("onboarding-offline-notice")).toHaveTextContent(
      "Ollama.app",
    );

    await user.click(screen.getByTestId("copy-brew-ollama-button"));
    expect(writeText).toHaveBeenCalledWith("brew install ollama");
    expect(screen.getByTestId("copy-brew-ollama-button")).toHaveTextContent(
      "복사했어요",
    );

    await user.click(screen.getByTestId("model-skip-without-ai-button"));
    expect(onSkipWithoutAi).toHaveBeenCalledTimes(1);
  });

  it("handles Journey 2 (Ollama stopped): starts local runtime and auto-refreshes", async () => {
    const user = userEvent.setup();
    let started = false;

    const stoppedStatus = makeModelStatus({
      ollama_reachable: false,
      ollama_binary_path: "/opt/homebrew/bin/ollama",
    });
    const runningStatus = makeModelStatus({
      ollama_reachable: true,
      ollama_binary_path: "/opt/homebrew/bin/ollama",
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/v1/models/status")) {
        return new Response(
          JSON.stringify(started ? runningStatus : stoppedStatus),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/models/runtime/start") && method === "POST") {
        started = true;
        return new Response(
          JSON.stringify({
            runtime: "ollama",
            started: true,
            already_running: false,
            reachable: true,
            binary_path: "/opt/homebrew/bin/ollama",
            host: "127.0.0.1:11434",
            message_ko: "로컬 AI 엔진을 켰어요.",
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const onRefreshParent = vi.fn().mockResolvedValue(undefined);
    render(
      <LocalModelSetupPanel
        health={BASE_HEALTH_MISSING_MODEL}
        onRefreshParent={onRefreshParent}
        onNotify={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("model-readiness-badge")).toHaveTextContent(
        "로컬 엔진 꺼짐",
      );
    });

    await user.click(screen.getByTestId("model-start-runtime-button"));
    await waitFor(() => {
      expect(screen.getByTestId("model-readiness-badge")).toHaveTextContent(
        "모델 내려받기 필요",
      );
      expect(onRefreshParent).toHaveBeenCalled();
    });
  });

  it("handles Journey 4 (oMLX offline): confirms the recommended saved profile before switching", async () => {
    const user = userEvent.setup();
    const omlxOfflineStatus = makeModelStatus({
      active_profile: "workstation-qwen38-q4",
      omlx_reachable: false,
      selection_source: "saved",
      recommended_profile: "compact-qwen-4b-q4",
      recommended_model: "saved:4b",
      recommendation_reason: "메모리 18 GiB · 다른 앱과 함께 쓰기 위해 경량 모델을 추천합니다.",
      active_chat_model_ready: false,
      active_overall_ready: false,
      active_missing_models: ["Qwen3.8-27B-Uncensored-oQ4e-mtp"],
      profiles: [
        {
          profile_id: "workstation-qwen38-q4",
          backend: "openai_compat_local",
          base_url: "http://127.0.0.1:8000/v1",
          reachable: false,
          chat_model: "Qwen3.8-27B-Uncensored-oQ4e-mtp",
          embed_model: "bge-m3",
          description_ko: "워크스테이션",
          is_active: true,
          is_recommended: false,
          chat_model_ready: false,
          embed_model_ready: true,
          overall_ready: false,
          missing_models: ["Qwen3.8-27B-Uncensored-oQ4e-mtp"],
          can_auto_pull: false,
        },
        {
          profile_id: "compact-qwen-4b-q4",
          backend: "ollama_local",
          base_url: "http://127.0.0.1:11434",
          reachable: true,
          chat_model: "saved:4b",
          embed_model: "bge-m3",
          description_ko: "균형형",
          is_active: false,
          is_recommended: true,
          chat_model_ready: true,
          embed_model_ready: true,
          overall_ready: true,
          missing_models: [],
          can_auto_pull: false,
        },
      ],
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/models/status")) {
        return new Response(JSON.stringify(omlxOfflineStatus), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const onSelectProfile = vi.fn().mockResolvedValue(undefined);
    render(
      <LocalModelSetupPanel
        health={BASE_HEALTH_MISSING_MODEL}
        onSelectProfile={onSelectProfile}
        onNotify={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("model-readiness-badge")).toHaveTextContent(
        "로컬 고속 AI 엔진 연결 필요",
      );
    });
    expect(screen.getByTestId("omlx-serve-command")).toHaveTextContent(
      "omlx serve --port 8000",
    );

    expect(screen.getByText(/메모리 18 GiB/)).toBeVisible();
    await user.click(screen.getByTestId("model-switch-ollama-button"));
    expect(onSelectProfile).not.toHaveBeenCalled();
    expect(screen.getByText(/대화와 작성 중인 내용이 지워져요/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "취소" }));
    expect(onSelectProfile).not.toHaveBeenCalled();
    await user.click(screen.getByTestId("profile-pill-compact-qwen-4b-q4"));
    await user.click(screen.getByRole("button", { name: "변경 적용" }));
    expect(onSelectProfile).toHaveBeenCalledWith({ profile_id: "compact-qwen-4b-q4" });
  });

  it("offers a saved server before installation when the default port is offline", async () => {
    const user = userEvent.setup();
    const status = makeModelStatus({ ollama_binary_path: null, ollama_reachable: false });
    status.profiles!.push({
      ...status.profiles![1], profile_id: "ollama-custom", chat_model: "local:latest",
      is_active: false, is_recommended: false, reachable: true, chat_model_ready: true,
      overall_ready: true, missing_models: [], can_auto_pull: false,
    });
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(status)));
    const onSelectProfile = vi.fn();
    render(<LocalModelSetupPanel health={null} onNotify={vi.fn()} onSelectProfile={onSelectProfile} />);
    const useSaved = await screen.findByRole("button", { name: "기존 모델 선택" });
    expect(screen.queryByTestId("brew-ollama-command")).toBeNull();
    await user.click(screen.getByRole("button", { name: "기본 서버 설정 보기" }));
    expect(screen.getByTestId("brew-ollama-command")).toBeVisible();
    await user.click(useSaved);
    expect(onSelectProfile).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "전환 전 응답 확인" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "응답 확인 후 연결" }));
    expect(onSelectProfile).toHaveBeenCalledWith({ profile_id: "ollama-custom" });
  });

  it("checks a separate Ollama URL, warns on small weights and only applies an explicit choice", async () => {
    const user = userEvent.setup();
    const url = "http://127.0.0.1:12000";
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const route = String(input);
      if (route.endsWith("/models/status")) return Response.json(makeModelStatus());
      if (route.endsWith("/models/ollama/inspect")) {
        expect(JSON.parse(String(init?.body))).toEqual({ base_url: url });
        return Response.json({ base_url: url, version: "0.40.22", models: [
          { name: "tiny:latest", parameter_size: "950M", digest: "a".repeat(64) },
          { name: "local:latest", parameter_size: "4.2B", digest: "b".repeat(64) },
        ] });
      }
      if (route.endsWith("/models/ollama")) {
        return Response.json({ error: { message: "응답 미확인", code: "E_LOCAL_INFERENCE_UNAVAILABLE" } },
          { status: 503 });
      }
      throw new Error(route);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<LocalModelSetupPanel health={null} onNotify={vi.fn()} />);
    await user.click(await screen.findByText("이미 쓰는 Ollama 연결하기"));
    const input = screen.getByLabelText("Ollama 서버 주소");
    await user.clear(input);
    await user.type(input, url);
    await user.click(screen.getByRole("button", { name: "서버 확인" }));
    const choices = await screen.findByLabelText("설치된 모델");
    const apply = screen.getByRole("button", { name: "Ollama 응답 확인" });
    expect(apply).toBeDisabled();
    await user.selectOptions(choices, "tiny:latest");
    expect(screen.getByText(/4B 미만/)).toBeVisible();
    expect(apply).toBeEnabled();
    await user.selectOptions(choices, "local:latest");
    expect(screen.queryByText(/4B 미만/)).toBeNull();
    expect(fetchMock.mock.calls.some(([path]) => String(path).endsWith("/models/ollama"))).toBe(false);
    await user.click(apply);
    expect(await screen.findByText("응답 미확인")).toBeVisible();
    expect(JSON.parse(String(fetchMock.mock.calls.at(-1)?.[1]?.body))).toEqual({
      apply: false, base_url: url, chat_model: "local:latest", expected_digest: "b".repeat(64),
    });
    await user.clear(input);
    expect(screen.queryByLabelText("설치된 모델")).toBeNull();
    expect(fetchMock.mock.calls.some(([path]) => String(path).includes("/pull"))).toBe(false);
  });

  it("handles Journey 5 (Ready): connection verify latency, optional embed download, and advanced loopback endpoint 400 error", async () => {
    const user = userEvent.setup();
    const readyMissingEmbed = makeModelStatus({
      active_profile: "workstation-qwen38-q4",
      omlx_reachable: true,
      omlx_latency_ms: 18,
      ollama_reachable: true,
      ollama_models: [],
      omlx_models: ["Qwen3.8-27B-Uncensored-oQ4e-mtp"],
      active_chat_model_ready: true,
      active_embed_model_ready: false,
      active_overall_ready: true,
      active_missing_models: ["bge-m3"],
      profiles: [
        {
          profile_id: "workstation-qwen38-q4",
          backend: "openai_compat_local",
          base_url: "http://127.0.0.1:8000/v1",
          reachable: true,
          chat_model: "Qwen3.8-27B-Uncensored-oQ4e-mtp",
          embed_model: "bge-m3",
          description_ko: "워크스테이션",
          is_active: true,
          is_recommended: true,
          chat_model_ready: true,
          embed_model_ready: false,
          overall_ready: true,
          missing_models: ["bge-m3"],
          can_auto_pull: true,
        },
      ],
    });

    const verifyResp: ConnectionVerifyResult = {
      capability: "chat", verified: true,
      profile_id: "workstation-qwen38-q4",
      backend: "openai_compat_local",
      base_url: "http://127.0.0.1:8000/v1",
      reachable: true,
      chat_model: "Qwen3.8-27B-Uncensored-oQ4e-mtp",
      chat_model_ready: true,
      embed_model: "bge-m3",
      embed_model_ready: false,
      overall_ready: true,
      missing_models: ["bge-m3"],
      latency_ms: 18,
      message_ko: "대화 모델 응답을 확인했습니다 (18ms).",
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/v1/models/status")) {
        return new Response(JSON.stringify(readyMissingEmbed), { status: 200 });
      }
      if (url.endsWith("/api/v1/models/verify") && method === "POST") {
        return new Response(JSON.stringify(verifyResp), { status: 200 });
      }
      if (url.endsWith("/api/v1/models/endpoints") && method === "PATCH") {
        return new Response(
          JSON.stringify({
            error: {
              type: "validation_error",
              code: "E_VALIDATION_ERROR",
              message: "Loopback only",
              retryable: false,
              fix_hint: "use 127.0.0.1",
              doc_url: "",
              details: {},
            },
          }),
          { status: 400 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const onNotify = vi.fn();
    render(
      <LocalModelSetupPanel
        health={{ ...BASE_HEALTH_MISSING_MODEL, status: "ok", chat_model_ready: true }}
        onNotify={onNotify}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("model-readiness-badge")).toHaveTextContent(
        "대화 모델 설치 확인",
      );
    });

    // Optional embed download button is offered
    expect(screen.getByTestId("model-pull-embed-button")).toHaveTextContent(
      "검색 모델 내려받기",
    );

    // Connection verify displays latency
    await user.click(screen.getByTestId("model-verify-button"));
    await waitFor(() => {
      expect(screen.getByTestId("model-verify-result")).toHaveTextContent(
        "대화 모델 응답을 확인했습니다 (18ms).",
      );
    });

    verifyResp.verified = false;
    verifyResp.message_ko = "대화 모델 응답을 확인하지 못했습니다.";
    await user.click(screen.getByTestId("model-verify-button"));
    await waitFor(() => {
      expect(screen.getByTestId("model-verify-result")).toHaveTextContent(verifyResp.message_ko);
    });
    expect(onNotify).toHaveBeenLastCalledWith(verifyResp.message_ko, "pending");
    expect(screen.getByTestId("model-readiness-badge")).toHaveTextContent("대화 모델 설치 확인");

    // Advanced endpoints hidden until summary clicked
    expect(screen.queryByTestId("input-omlx-url")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("advanced-endpoints-summary"));
    const omlxInput = await screen.findByTestId("input-omlx-url");
    await user.clear(omlxInput);
    await user.type(omlxInput, "https://evil.example.com/v1");
    await user.click(screen.getByTestId("save-endpoints-button"));

    await waitFor(() => {
      expect(screen.getByTestId("endpoints-error")).toHaveTextContent(
        "보안을 위해 이 Mac 내부 주소(http://127.0.0.1 또는 http://localhost, 포트 1024~65535)만 입력할 수 있어요.",
      );
    });
  });

  it("opens onboarding via ?setup=models even with non-empty inbox and strips ?setup=models on dismiss", async () => {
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
      if (url.endsWith("/api/v1/models/status")) {
        return new Response(JSON.stringify(makeModelStatus()), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App enableSse={false} />);

    // Even though inbox has 1 item and onboarding_completed=true, ?setup=models opens onboarding
    await screen.findByTestId("inbox-row-P-001");
    await screen.findByTestId("first-run-onboarding");
    expect(screen.getByTestId("model-readiness-badge")).toHaveTextContent(
      "모델 내려받기 필요",
    );

    // Dismissing strips ?setup=models from URL via replaceState and hides onboarding
    await user.click(screen.getByTestId("onboarding-dismiss-button"));
    await waitFor(() => {
      expect(
        screen.queryByTestId("first-run-onboarding"),
      ).not.toBeInTheDocument();
      expect(window.location.pathname).toBe("/inbox");
      expect(window.location.search).toBe("");
    });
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
