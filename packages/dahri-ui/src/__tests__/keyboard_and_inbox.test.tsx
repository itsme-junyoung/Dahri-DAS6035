import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import type {
  HealthResponse,
  InboxBatchSummary,
  LedgerBatchSummary,
  TraceRunDetail,
  TraceRunSummary,
} from "../lib/types";

const MOCK_HEALTH_WORKSTATION: HealthResponse = {
  status: "ok",
  active_profile: "workstation-qwen38-q4",
  omlx_ok: true,
  ollama_ok: true,
  models_loaded: ["Qwen3.8-27B-Uncensored-oQ4e-mtp", "bge-m3"],
  ttft_ms: 412,
  mole_version: "1.75.0",
  vector_enabled: true,
  thermal_memory: {
    memory_measured: true,
    ram_total_bytes: 128 * 1024 ** 3,
    ram_used_bytes: 42 * 1024 ** 3,
    memory_pressure: "normal",
    thermal_state: "nominal",
  },
  selection_source: "auto",
  inference_deferred: false,
  chat_model_ready: true,
  embed_model_ready: true,
  debug_level: "INFO",
};

const MOCK_INBOX: InboxBatchSummary[] = [
  {
    batch_id: "B-001",
    path_hash: "courses-review",
    plan_id: "P-001",
    run_id: "R-001",
    status: "STAGED",
    autonomy_tier: "L2",
    plan: {
      plan_id: "P-001",
      policy_version: "1.0",
      routing_pattern: "DIRECT_1TURN",
      autonomy_tier_requested: "L2",
      ambiguity_question: null,
      actions: [
        {
          action_id: "ACT-1",
          op: "tag_and_move_rename",
          entry_kind: "file",
          source_file_id: "F-1",
          source_path: "/Users/example/Desktop/Screenshot 2026-12-07.png",
          expected_volume_uuid: "VOL-1",
          expected_inode: 1001,
          expected_sha256_head64k: "abc123",
          expected_size_bytes: 204800,
          expected_mtime_ns: 1700000000,
          destination_root_id: "courses",
          relative_subpath: "DAS6035",
          intended_path: "/공유/수업/DAS6035/2026-12-07_DAS6035_lecture_slide.png",
          new_basename: "2026-12-07_DAS6035_lecture_slide.png",
          finder_tags: ["DAS6035", "강의노트"],
          evidence_summary: "OCR에 DAS6035 강의 제목과 슬라이드 번호가 확인되었습니다.",
        },
      ],
    },
    verdict: {
      plan_id: "P-001",
      decision: "REQUIRE_APPROVAL",
      effective_autonomy_tier: "L2",
      additional_confirmation_required: false,
      prechecks: [
        { check_id: "WRITE_STABILIZED", passed: true, detail_ko: "파일 크기 안정화 완료" },
        { check_id: "ALLOWED_SCOPE_AND_FENCE", passed: true, detail_ko: "허용 범위 내 안전 경로" },
        { check_id: "NO_COLLISION", passed: true, detail_ko: "목적지 충돌 없음" },
        { check_id: "NO_PII_RISK", passed: true, detail_ko: "민감정보 미검출" },
        { check_id: "ANCHOR_UNCHANGED", passed: true, detail_ko: "원본 inode·해시 일치" },
      ],
      denial_codes: [],
    },
  },
  {
    batch_id: "B-002",
    plan_id: "P-002",
    run_id: "R-002",
    status: "STAGED",
    autonomy_tier: "L3",
    plan: {
      plan_id: "P-002",
      policy_version: "1.0",
      routing_pattern: "DIRECT_1TURN",
      autonomy_tier_requested: "L3",
      ambiguity_question: null,
      actions: [
        {
          action_id: "ACT-2",
          op: "move_rename",
          entry_kind: "file",
          source_file_id: "F-2",
          source_path: "/Users/example/.ssh/id_ed25519",
          expected_volume_uuid: "VOL-1",
          expected_inode: 1002,
          expected_size_bytes: 4096,
          expected_mtime_ns: 1700000001,
          destination_root_id: "archive",
          new_basename: "id_ed25519",
          finder_tags: [],
          evidence_summary: "보호 구역 테스트 항목",
        },
      ],
    },
    verdict: {
      plan_id: "P-002",
      decision: "DENY",
      effective_autonomy_tier: "L3",
      additional_confirmation_required: true,
      prechecks: [
        { check_id: "WRITE_STABILIZED", passed: true, detail_ko: "안정화 완료" },
        {
          check_id: "ALLOWED_SCOPE_AND_FENCE",
          passed: false,
          detail_ko: "Sacred Workspace Fence (.ssh) 접근 차단",
        },
      ],
      denial_codes: ["E_POLICY_DENIED"],
    },
  },
];

const MOCK_LEDGER: LedgerBatchSummary[] = [];

const MOCK_TRACES: TraceRunSummary[] = [
  {
    run_id: "R-001",
    batch_id: "B-001",
    status: "VERIFIED",
    routing_pattern: "DIRECT_1TURN",
    recovery_stage: "NONE",
    active_profile: "workstation-qwen38-q4",
    total_latency_ms: 820,
    span_count: 2,
    prefix_cache_hit_pct: 94.2,
    ttft_ms: 412,
    created_at: "2026-12-07T01:00:00Z",
  },
];

const MOCK_TRACE_DETAIL: TraceRunDetail = {
  run_id: "R-001",
  active_profile: "workstation-qwen38-q4",
  ttft_ms: 412,
  spans: [
    {
      span_id: "SP-1",
      run_id: "R-001",
      batch_id: "B-001",
      step_index: 1,
      phase: "PLAN",
      routing_pattern: "DIRECT_1TURN",
      recovery_stage: "NONE",
      tokens_instr: 860,
      tokens_tools: 740,
      tokens_retrieve: 700,
      tokens_memory: 220,
      tokens_history: 600,
      tokens_state: 500,
      prefix_cache_hit_pct: 94.2,
      latency_ms: 510,
      payload_summary: {
        active_profile: "workstation-qwen38-q4",
        cached_tokens: 1507,
        ttft_ms: 412,
      },
      created_at: "2026-12-07T01:00:01Z",
    },
  ],
};

function createMockFetch(overrides?: {
  health?: HealthResponse;
  selectProfile?: () => Promise<Response>;
  inbox?: InboxBatchSummary[];
  traces?: TraceRunSummary[];
  traceDetail?: TraceRunDetail;
}) {
  const health = overrides?.health ?? MOCK_HEALTH_WORKSTATION;
  const inbox = overrides?.inbox ?? MOCK_INBOX;
  const traces = overrides?.traces ?? MOCK_TRACES;
  const traceDetail = overrides?.traceDetail ?? MOCK_TRACE_DETAIL;

  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString();
    const method = (init?.method ?? "GET").toUpperCase();

    if (url.endsWith("/api/v1/profiles/select") && method === "POST" && overrides?.selectProfile) {
      return overrides.selectProfile();
    }
    if (url.endsWith("/api/v1/health")) {
      return new Response(JSON.stringify(health), { status: 200 });
    }
    if (url.endsWith("/api/v1/inbox") && method === "GET") {
      return new Response(JSON.stringify(inbox), { status: 200 });
    }
    if (url.includes("/api/v1/inbox/") && url.endsWith("/decide") && method === "POST") {
      return new Response(
        JSON.stringify({ batch_id: "B-001", status: "VERIFIED", entries: [] }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/ledger") && method === "GET") {
      return new Response(JSON.stringify(MOCK_LEDGER), { status: 200 });
    }
    if (url.endsWith("/api/v1/rules") && method === "GET") {
      return new Response(JSON.stringify({ candidates: [], rules: [] }), { status: 200 });
    }
    if (url.includes("/api/v1/traces?limit=")) {
      return new Response(JSON.stringify(traces), { status: 200 });
    }
    if (url.includes("/api/v1/traces/")) {
      return new Response(JSON.stringify(traceDetail), { status: 200 });
    }
    return new Response(JSON.stringify({}), { status: 200 });
  });
}

describe("Dahri Control Center — Keyboard Guards, Inbox CSRF & Qwen ModelProfile Badge", () => {
  let fetchMock: ReturnType<typeof createMockFetch>;

  beforeEach(() => {
    window.history.replaceState({}, "", "/");
    fetchMock = createMockFetch();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("blocks Cmd+A, Ctrl+A, Cmd+R, Ctrl+R, and Korean IME isComposing from triggering Approve/Reject", async () => {
    render(<App initialView="inbox" enableSse={false} />);

    await waitFor(() => {
      expect(screen.getByTestId("inbox-row-P-001")).toBeInTheDocument();
    });

    // Cmd+A and Ctrl+A must NEVER trigger Approve
    fireEvent.keyDown(window, { key: "a", metaKey: true });
    fireEvent.keyDown(window, { key: "a", ctrlKey: true });

    // Cmd+R and Ctrl+R must NEVER trigger Reject
    fireEvent.keyDown(window, { key: "r", metaKey: true });
    fireEvent.keyDown(window, { key: "r", ctrlKey: true });

    // Korean IME composition (isComposing=true or keyCode=229) must NEVER misfire
    fireEvent.keyDown(window, { key: "a", isComposing: true });
    fireEvent.keyDown(window, { key: "r", isComposing: true });
    fireEvent.keyDown(window, { key: "e", isComposing: true });
    fireEvent.keyDown(window, { key: "a", keyCode: 229 });

    const decideCalls = fetchMock.mock.calls.filter(([url]) =>
      String(url).includes("/decide"),
    );
    expect(decideCalls).toHaveLength(0);
    expect(screen.queryByTestId("inline-edit-drawer")).not.toBeInTheDocument();
  });

  it("triggers Approve with X-Dahri-CSRF: 1 and credentials: include on unfocused A, opens Edit on E, and navigates with J/K", async () => {
    render(<App initialView="inbox" enableSse={false} />);

    await waitFor(() => {
      expect(screen.getByTestId("inbox-row-P-001")).toBeInTheDocument();
    });

    // Pressing E opens inline Edit + Memory Scope drawer
    fireEvent.keyDown(window, { key: "e" });
    expect(screen.getByTestId("inline-edit-drawer")).toBeInTheDocument();

    // Typing 'a' or 'r' inside an input in the Edit drawer must NOT trigger shortcuts
    const subpathInput = screen.getByPlaceholderText("예: DAS6035");
    subpathInput.focus();
    fireEvent.keyDown(subpathInput, { key: "a" });
    fireEvent.keyDown(subpathInput, { key: "r" });
    expect(
      fetchMock.mock.calls.filter(([url]) => String(url).includes("/decide")),
    ).toHaveLength(0);

    // Close drawer with Escape (unfocused)
    subpathInput.blur();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("inline-edit-drawer")).not.toBeInTheDocument();

    // Unfocused A triggers POST /api/v1/inbox/P-001/decide with X-Dahri-CSRF: 1
    fireEvent.keyDown(window, { key: "a" });

    await waitFor(() => {
      const decideCall = fetchMock.mock.calls.find(([url]) =>
        String(url).includes("/api/v1/inbox/P-001/decide"),
      );
      expect(decideCall).toBeDefined();
      const [, init] = decideCall!;
      expect(init?.credentials).toBe("include");
      const headers = new Headers(init?.headers);
      expect(headers.get("X-Dahri-CSRF")).toBe("1");
      expect(JSON.parse(String(init?.body)).decision).toBe("approve");
    });

    // J moves selection to P-002 (DENY item), where Approve is disabled and 'a' does nothing
    fireEvent.keyDown(window, { key: "j" });
    await waitFor(() => {
      expect(screen.getByTestId("hard-deny-banner")).toBeInTheDocument();
      expect(screen.getByTestId("approve-button")).toBeDisabled();
    });

    const countBefore = fetchMock.mock.calls.filter(([url]) =>
      String(url).includes("/decide"),
    ).length;
    fireEvent.keyDown(window, { key: "a" });
    expect(
      fetchMock.mock.calls.filter(([url]) => String(url).includes("/decide")).length,
    ).toBe(countBefore);

    // K moves back to P-001, and R triggers reject with X-Dahri-CSRF: 1
    fireEvent.keyDown(window, { key: "k" });
    await waitFor(() => {
      expect(screen.getByTestId("approve-button")).not.toBeDisabled();
    });
    fireEvent.keyDown(window, { key: "r" });

    await waitFor(() => {
      const rejectCall = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).includes("/api/v1/inbox/P-001/decide") &&
          JSON.parse(String(init?.body)).decision === "reject",
      );
      expect(rejectCall).toBeDefined();
      const headers = new Headers(rejectCall![1]?.headers);
      expect(headers.get("X-Dahri-CSRF")).toBe("1");
    });
  });

  it("renders empty filter state gracefully when no items match the selected filter", async () => {
    const user = userEvent.setup();
    render(<App initialView="inbox" enableSse={false} />);

    await waitFor(() => {
      expect(screen.getByTestId("inbox-row-P-001")).toBeInTheDocument();
    });

    // Filter to '확인 필요' (0 items in MOCK_INBOX)
    await user.click(screen.getByRole("tab", { name: /확인 필요/ }));
    expect(screen.getByTestId("inbox-empty-state")).toBeInTheDocument();
    expect(screen.getByText("해당하는 파일이 없어요.")).toBeInTheDocument();

    // Clicking '전체 보기' restores the list
    await user.click(screen.getByRole("button", { name: "전체 보기" }));
    expect(screen.getByTestId("inbox-row-P-001")).toBeInTheDocument();
  });

  it("keeps per-profile values when selecting the recommended compact model", async () => {
    const health: HealthResponse = {
      ...MOCK_HEALTH_WORKSTATION,
      configured_profile: "workstation-qwen38-q4", selection_source: "saved",
      active_model: "private-27b", recommended_model: "saved:4b",
      profile_models: { "compact-qwen-4b-q4": "saved:4b" },
      recommendation_reason: "메모리 18 GiB · 경량 모델을 추천합니다.",
    };
    const requests = createMockFetch({ health, selectProfile: async () => Response.json({}) });
    vi.stubGlobal("fetch", requests);
    const user = userEvent.setup();
    render(<App initialView="inbox" enableSse={false} />);
    await user.click(screen.getByRole("button", { name: "설정 열기" }));
    await user.click(screen.getByRole("tab", { name: "AI 모델" }));
    expect(await screen.findByText(/추천 모델 saved:4b/)).toBeVisible();
    expect(screen.getByTestId("current-model")).toHaveTextContent("private-27b");
    expect(screen.getByRole("option", { name: "saved:4b" })).toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox", { name: "모델 선택" }), "compact-4b");
    expect(screen.getByText(/대화와 작성 중인 내용이 지워져요/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "변경 적용" }));
    const changes = requests.mock.calls.filter(([url]) => String(url).endsWith("/profiles/select"));
    expect(JSON.parse(String(changes[0][1]?.body))).toEqual({ profile_id: "compact-qwen-4b-q4" });
  });

  it("explains an environment pin and keeps the saved selection visible", async () => {
    vi.stubGlobal("fetch", createMockFetch({ health: {
      ...MOCK_HEALTH_WORKSTATION, configured_profile: "compact-qwen-4b-q4",
      active_model: "private-27b", selection_source: "environment", inference_deferred: true,
    } }));
    const user = userEvent.setup();
    render(<App initialView="inbox" enableSse={false} />);
    await user.click(screen.getByRole("button", { name: "설정 열기" }));
    await user.click(screen.getByRole("tab", { name: "AI 모델" }));
    expect(await screen.findByText(/DAHRI_MODEL_PROFILE/)).toBeVisible();
    expect(screen.getByText(/잠시 미뤄 둘게요/)).toBeVisible();
    expect(screen.getByTestId("model-profile-selector")).toBeDisabled();
    expect(screen.getByTestId("model-profile-selector")).toHaveValue("compact-4b");
    expect(screen.getByTestId("current-model")).toHaveTextContent("private-27b");
  });

  it("changes a model only on apply, blocks duplicate writes and reports a failed request in settings", async () => {
    let finish!: (response: Response) => void;
    const result = new Promise<Response>(resolve => { finish = resolve; });
    const health: HealthResponse = { ...MOCK_HEALTH_WORKSTATION, configured_profile: null };
    const selectProfile = vi.fn().mockReturnValueOnce(result);
    const requests = createMockFetch({ health, selectProfile });
    vi.stubGlobal("fetch", requests);
    const changes = () => requests.mock.calls.filter(([url]) => String(url).endsWith("/profiles/select"));
    const user = userEvent.setup();
    render(<App initialView="home" enableSse={false} />);
    const trigger = screen.getByRole("button", { name: "설정 열기" });
    await user.click(trigger);
    await user.click(screen.getByRole("tab", { name: "AI 모델" }));
    const select = screen.getByRole("combobox", { name: "모델 선택" });
    await waitFor(() => expect(select).toHaveValue("auto"));
    expect(select).toHaveTextContent("Qwen3-VL 8B · Ollama");
    expect(select).toHaveTextContent("Qwen3-VL 8B · oMLX");
    expect(select).not.toHaveTextContent(/빠름|고성능|가벼운|8192/);
    await user.selectOptions(select, "balanced-omlx");
    expect(changes()).toHaveLength(0);
    const apply = screen.getByRole("button", { name: "변경 적용" });
    await user.dblClick(apply);
    expect(select).toBeDisabled();
    expect(apply).toBeDisabled();
    expect(changes()).toHaveLength(1);
    expect(JSON.parse(String(changes()[0][1]?.body))).toEqual({
      profile_id: "balanced-qwen-8b-q4", backend: "openai_compat_local",
      chat_model: "mlx-community/Qwen3-VL-8B-Instruct-4bit",
      vlm_model: "mlx-community/Qwen3-VL-8B-Instruct-4bit", num_ctx: 8192, keep_alive: "5m",
    });
    finish(new Response("Unavailable", { status: 503 }));
    expect(await screen.findByRole("alert")).toHaveTextContent("모델 설정을 바꾸지 못했어요");
    expect(apply).toBeEnabled();
    selectProfile.mockImplementationOnce(async () => Response.json({
      code: "E_VALIDATION_ERROR", message: "address", param: "base_url",
    }, { status: 400 }));
    await user.click(apply);
    expect(await screen.findByRole("alert")).toHaveTextContent("기존 주소를 유지했어요");
    selectProfile.mockImplementationOnce(async () => {
      health.configured_profile = health.active_profile = "balanced-qwen-8b-q4";
      health.active_model = "mlx-community/Qwen3-VL-8B-Instruct-4bit";
      return Response.json({ active_profile: health.active_profile });
    });
    await user.click(apply);
    await waitFor(() => expect(screen.getByTestId("current-model")).toHaveTextContent("Qwen3-VL 8B · oMLX"));
    expect(select).toHaveValue("balanced-omlx");
    expect(apply).not.toBeInTheDocument();
    expect(changes()).toHaveLength(3);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("distinguishes an unknown runtime from auto and drops stale health when the next read fails", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("fetch", createMockFetch({ health: {
      ...MOCK_HEALTH_WORKSTATION, configured_profile: "balanced-qwen-8b-q4",
      active_profile: "balanced-qwen-8b-q4", chat_model_ready: false,
    } }));
    render(<App initialView="inbox" enableSse={false} />);
    await user.click(screen.getByRole("button", { name: "설정 열기" }));
    await user.click(await screen.findByRole("tab", { name: "AI 모델" }));
    expect(await screen.findByText("이 모델을 사용할 수 없어요.")).toBeVisible();
    const select = screen.getByRole("combobox", { name: "모델 선택" });
    expect(select).toHaveValue("");
    expect(screen.getByTestId("current-model")).toHaveTextContent("Qwen3-VL 8B");
    vi.stubGlobal("fetch", vi.fn(async () => new Response("Unavailable", { status: 503 })));
    await user.click(
      within(screen.getByText("이 모델을 사용할 수 없어요.").parentElement!).getByRole("button", {
        name: "다시 확인",
      }),
    );
    expect(await screen.findByText("모델 상태를 확인하지 못했어요.")).toBeVisible();
    expect(screen.getByTestId("current-model")).toHaveTextContent("미확인");
    expect(select).toBeDisabled();
  });

  it("shows actual model profiles in settings and scales the diagnostic context budget", async () => {
    const user = userEvent.setup();
    const openSettings = async () => {
      expect(screen.queryByTestId("model-profile-selector")).not.toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "설정 열기" }));
      await user.click(await screen.findByRole("tab", { name: "AI 모델" }));
    };
    const toggleDevMode = async () => {
      await user.click(screen.getByRole("button", { name: "설정 열기" }));
      await user.click(await screen.findByRole("tab", { name: "개발자" }));
      await user.click(await screen.findByTestId("dev-mode-toggle"));
      await user.keyboard("{Escape}");
    };
    // 1. Default workstation-qwen38-q4 (num_ctx=8192): Consumer label by default, raw model in devMode
    try {
      window.localStorage.removeItem("dahri-dev-mode");
    } catch {
      // ignore
    }
    const { unmount } = render(<App initialView="traces" enableSse={false} />);
    await openSettings();
    await waitFor(() => {
      expect(screen.getByTestId("current-model")).toHaveAttribute(
        "data-profile-id",
        "workstation-qwen38-q4",
      );
      expect(screen.getByTestId("current-model")).toHaveTextContent("Qwen3.8 27B");
      expect(screen.getByTestId("model-profile-selector")).toHaveValue("");
      expect(screen.getByTestId("context-budget-strip")).toHaveAttribute(
        "data-num-ctx",
        "8192",
      );
      expect(screen.getByTestId("kv-cache-hit-badge")).toHaveTextContent("94.2%");
    });

    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: "설정 열기" })).toHaveFocus();
    await toggleDevMode();
    await openSettings();
    await user.click(await screen.findByText("진단 정보"));
    await waitFor(() => {
      expect(screen.getByTestId("model-profile-badge")).toHaveTextContent(
        "Qwen3.8-27B-oQ4e · oMLX :8000",
      );
    });
    await user.keyboard("{Escape}");
    // Reset devMode to consumer default for next renders
    await toggleDevMode();
    unmount();

    // 2. Low-RAM compact-qwen-4b-q4 (num_ctx=4096)
    const compactFetch = createMockFetch({
      health: {
        ...MOCK_HEALTH_WORKSTATION,
        active_profile: "compact-qwen-4b-q4",
      },
      traces: [
        {
          ...MOCK_TRACES[0],
          active_profile: "compact-qwen-4b-q4",
        },
      ],
      traceDetail: {
        ...MOCK_TRACE_DETAIL,
        active_profile: "compact-qwen-4b-q4",
        spans: [
          {
            ...MOCK_TRACE_DETAIL.spans[0],
            payload_summary: { active_profile: "compact-qwen-4b-q4" },
          },
        ],
      },
    });
    vi.stubGlobal("fetch", compactFetch);

    const compactRender = render(<App initialView="traces" enableSse={false} />);
    await openSettings();
    await waitFor(() => {
      expect(screen.getByTestId("current-model")).toHaveAttribute(
        "data-profile-id",
        "compact-qwen-4b-q4",
      );
      expect(screen.getByTestId("current-model")).toHaveTextContent("Qwen3-VL 4B");
      expect(screen.getByTestId("context-budget-strip")).toHaveAttribute(
        "data-num-ctx",
        "4096",
      );
    });
    compactRender.unmount();

    // 3. Edge edge-qwen-2b-q4 (ANE OCR + lexical_only)
    const edgeFetch = createMockFetch({
      health: {
        ...MOCK_HEALTH_WORKSTATION,
        active_profile: "edge-qwen-2b-q4",
        vector_enabled: false,
      },
      traces: [{ ...MOCK_TRACES[0], active_profile: "edge-qwen-2b-q4" }],
      traceDetail: {
        ...MOCK_TRACE_DETAIL,
        active_profile: "edge-qwen-2b-q4",
        spans: [
          {
            ...MOCK_TRACE_DETAIL.spans[0],
            payload_summary: { active_profile: "edge-qwen-2b-q4" },
          },
        ],
      },
    });
    vi.stubGlobal("fetch", edgeFetch);

    render(<App initialView="traces" enableSse={false} />);
    await openSettings();
    await waitFor(() => {
      expect(screen.getByTestId("current-model")).toHaveAttribute(
        "data-profile-id",
        "edge-qwen-2b-q4",
      );
      expect(screen.getByTestId("current-model")).toHaveTextContent("Qwen3 1.7B");
      expect(
        screen.getByText("VLM 건너뜀 · ANE OCR + lexical_only"),
      ).toBeInTheDocument();
    });
  });

  it("omits legacy zero-egress badge, opens palette on '/', and jumps to Ledger Undo on Cmd+Z", async () => {
    render(<App initialView="inbox" enableSse={false} />);

    await waitFor(() => {
      expect(screen.getByTestId("action-inbox-view")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("zero-egress-badge")).not.toBeInTheDocument();
    expect(screen.queryByText("이 Mac에서만 작동 중")).not.toBeInTheDocument();

    // Unfocused '/' opens Command Palette
    fireEvent.keyDown(window, { key: "/" });
    await waitFor(() => {
      expect(screen.getByTestId("command-palette")).toBeInTheDocument();
    });
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByTestId("command-palette")).not.toBeInTheDocument();
    });

    // Unfocused Cmd+Z navigates directly to View 3 Ledger Undo
    fireEvent.keyDown(window, { key: "z", metaKey: true });
    await waitFor(() => {
      expect(screen.getByTestId("ledger-rules-view")).toBeInTheDocument();
    });
  });

  it("blocks ActionInboxView approve/reject/navigation shortcuts while SettingsDialog is open (DES-01)", async () => {
    const mockFetch = createMockFetch({});
    vi.stubGlobal("fetch", mockFetch);
    const user = userEvent.setup();
    render(<App initialView="inbox" enableSse={false} />);

    const firstRow = await screen.findByTestId("inbox-row-P-001");
    await waitFor(() => expect(firstRow).toHaveAttribute("aria-selected", "true"));

    await user.click(screen.getByTestId("sidebar-settings-button"));
    const dialog = await screen.findByTestId("settings-dialog");
    expect(dialog).toBeVisible();

    const generalTab = screen.getByTestId("settings-tab-general");
    generalTab.focus();
    fireEvent.keyDown(generalTab, { key: "a", bubbles: true });
    fireEvent.keyDown(generalTab, { key: "r", bubbles: true });
    fireEvent.keyDown(generalTab, { key: "j", bubbles: true });
    fireEvent.keyDown(generalTab, { key: "k", bubbles: true });
    fireEvent.keyDown(generalTab, { key: "ArrowDown", bubbles: true });

    const decideCalls = mockFetch.mock.calls.filter(([url]) => String(url).includes("/decide"));
    expect(decideCalls).toHaveLength(0);
    expect(firstRow).toHaveAttribute("aria-selected", "true");
  });

  it("blocks ActionInboxView a/e/r/x shortcuts while the preview Lightbox modal is open", async () => {
    const inboxWithImage: InboxBatchSummary[] = [
      {
        ...MOCK_INBOX[0],
        file_previews: {
          "F-1": {
            file_id: "F-1",
            basename_nfc: "Screenshot 2026-12-07.png",
            ext: "png",
            size_bytes: 204800,
            perception_tier: 1,
            contains_pii: false,
            is_dataless: false,
            is_image: true,
            preview_available: true,
            preview_url: "/api/v1/files/F-1/preview?size=thumb",
            safe_excerpt: "강의 슬라이드",
            decision_source_ko: "로컬 추론 제안",
          },
        },
      },
      MOCK_INBOX[1],
    ];
    const mockFetch = createMockFetch({ inbox: inboxWithImage });
    vi.stubGlobal("fetch", mockFetch);
    const user = userEvent.setup();
    render(<App initialView="inbox" enableSse={false} />);

    const trigger = await screen.findByTestId("preview-image-trigger");
    await user.click(trigger);
    expect(screen.getByTestId("preview-lightbox")).toHaveAttribute("aria-modal", "true");

    fireEvent.keyDown(window, { key: "a" });
    fireEvent.keyDown(window, { key: "e" });
    fireEvent.keyDown(window, { key: "r" });
    fireEvent.keyDown(window, { key: "x" });

    expect(mockFetch.mock.calls.filter(([url]) => String(url).includes("/decide"))).toHaveLength(0);
    expect(screen.queryByTestId("inline-edit-drawer")).not.toBeInTheDocument();
    expect(screen.queryByTestId("bulk-action-bar")).not.toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("preview-lightbox")).not.toBeInTheDocument();
  });
});
