import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DevModeProvider, useDevMode } from "../lib/devMode";
import type {
  HealthResponse,
  TraceRunDetail,
  TraceRunSummary,
} from "../lib/types";
import { TraceContextView } from "../views/TraceContextView";

const MOCK_HEALTH: HealthResponse = {
  status: "ok",
  active_profile: "workstation-qwen38-q4",
  omlx_ok: true,
  ollama_ok: true,
  models_loaded: ["Qwen3.8-27B-Uncensored-oQ4e-mtp", "bge-m3"],
  ttft_ms: 340,
  mole_version: "1.75.0",
  vector_enabled: true,
  thermal_memory: {
    memory_measured: true,
    ram_total_bytes: 128 * 1024 ** 3,
    ram_used_bytes: 40 * 1024 ** 3,
    memory_pressure: "normal",
    thermal_state: "nominal",
  },
  selection_source: "auto",
  inference_deferred: false,
  chat_model_ready: true,
  embed_model_ready: true,
  debug_level: "INFO",
};

const IDLE_RUN: TraceRunSummary = {
  run_id: "R-WATERFALL-1",
  batch_id: "B-TR-100",
  trigger_kind: "fsevents",
  subject_label: "DAS6035_lecture_week12.png 외 2건",
  status: "VERIFIED",
  routing_pattern: "DIRECT_1TURN",
  recovery_stage: "NONE",
  active_profile: "workstation-qwen38-q4",
  total_latency_ms: 1000,
  span_count: 3,
  prefix_cache_hit_pct: 91.5,
  ttft_ms: 340,
  created_at: "2026-12-07T02:15:00Z",
};

const RECOVERY_RUN: TraceRunSummary = {
  run_id: "R-RECOVER-2",
  batch_id: null,
  trigger_kind: "manual",
  subject_label: "[체험 샘플] PyTorch_CUDA_OOM.png",
  status: "AWAITING_APPROVAL",
  routing_pattern: "REFLECTION",
  recovery_stage: "REPAIR",
  active_profile: "compact-qwen-4b-q4",
  total_latency_ms: 600,
  span_count: 2,
  prefix_cache_hit_pct: 74.0,
  ttft_ms: 210,
  created_at: "2026-12-07T02:20:00Z",
};

const IDLE_DETAIL: TraceRunDetail = {
  run_id: "R-WATERFALL-1",
  batch_id: "B-TR-100",
  trigger_kind: "fsevents",
  subject_label: "DAS6035_lecture_week12.png 외 2건",
  created_at: "2026-12-07T02:15:00Z",
  active_profile: "workstation-qwen38-q4",
  ttft_ms: 340,
  spans: [
    {
      span_id: "SP-OBS",
      run_id: "R-WATERFALL-1",
      batch_id: "B-TR-100",
      step_index: 1,
      phase: "OBSERVE",
      routing_pattern: null,
      recovery_stage: "NONE",
      tokens_instr: 0,
      tokens_tools: 0,
      tokens_retrieve: 0,
      tokens_memory: 0,
      tokens_history: 0,
      tokens_state: 0,
      prefix_cache_hit_pct: 0,
      latency_ms: 150,
      payload_summary: { file_count: 3 },
      created_at: "2026-12-07T02:15:00Z",
      summary_ko: "파일 3건 관찰 완료",
    },
    {
      span_id: "SP-PLAN",
      run_id: "R-WATERFALL-1",
      batch_id: "B-TR-100",
      step_index: 2,
      phase: "PLAN",
      routing_pattern: "DIRECT_1TURN",
      recovery_stage: "NONE",
      tokens_instr: 840,
      tokens_tools: 720,
      tokens_retrieve: 680,
      tokens_memory: 240,
      tokens_history: 410,
      tokens_state: 310,
      prefix_cache_hit_pct: 91.5,
      latency_ms: 650,
      payload_summary: {
        active_profile: "workstation-qwen38-q4",
        cached_tokens: 1428,
        ttft_ms: 340,
        plan_id: "P-TR-100",
        action_count: 3,
      },
      created_at: "2026-12-07T02:15:01Z",
      summary_ko: "로컬 추론 정리 계획 3건 생성",
    },
    {
      span_id: "SP-VAL",
      run_id: "R-WATERFALL-1",
      batch_id: "B-TR-100",
      step_index: 3,
      phase: "POLICY_VALIDATE",
      routing_pattern: null,
      recovery_stage: "NONE",
      tokens_instr: 0,
      tokens_tools: 0,
      tokens_retrieve: 0,
      tokens_memory: 0,
      tokens_history: 0,
      tokens_state: 0,
      prefix_cache_hit_pct: 0,
      latency_ms: 200,
      payload_summary: { decision: "REQUIRE_APPROVAL", effective_tier: "L2" },
      created_at: "2026-12-07T02:15:02Z",
      summary_ko: "결정론적 정책 5단계 검증 완료 (REQUIRE_APPROVAL · L2)",
    },
  ],
};

const RECOVERY_DETAIL: TraceRunDetail = {
  run_id: "R-RECOVER-2",
  batch_id: null,
  trigger_kind: "manual",
  subject_label: "[체험 샘플] PyTorch_CUDA_OOM.png",
  created_at: "2026-12-07T02:20:00Z",
  active_profile: "compact-qwen-4b-q4",
  ttft_ms: 210,
  spans: [
    {
      span_id: "SP-REC-1",
      run_id: "R-RECOVER-2",
      batch_id: null,
      step_index: 1,
      phase: "RECOVER",
      routing_pattern: "REFLECTION",
      recovery_stage: "REPAIR",
      tokens_instr: 420,
      tokens_tools: 360,
      tokens_retrieve: 200,
      tokens_memory: 110,
      tokens_history: 150,
      tokens_state: 90,
      prefix_cache_hit_pct: 74.0,
      latency_ms: 420,
      payload_summary: {
        active_profile: "compact-qwen-4b-q4",
        cached_tokens: 577,
        demo_fallback: true,
      },
      created_at: "2026-12-07T02:20:01Z",
      summary_ko: "오프라인 안전 체험 소프트 정리 계획 1건 생성",
    },
    {
      span_id: "SP-REC-2",
      run_id: "R-RECOVER-2",
      batch_id: null,
      step_index: 2,
      phase: "POLICY_VALIDATE",
      routing_pattern: null,
      recovery_stage: "NONE",
      tokens_instr: 0,
      tokens_tools: 0,
      tokens_retrieve: 0,
      tokens_memory: 0,
      tokens_history: 0,
      tokens_state: 0,
      prefix_cache_hit_pct: 0,
      latency_ms: 180,
      payload_summary: { decision: "REQUIRE_APPROVAL", effective_tier: "L1" },
      created_at: "2026-12-07T02:20:02Z",
      summary_ko: "결정론적 정책 5단계 검증 완료 (REQUIRE_APPROVAL · L1)",
    },
  ],
};

const ERROR_RUN: TraceRunSummary = {
  run_id: "R-ERROR-3",
  batch_id: null,
  trigger_kind: "manual",
  subject_label: "secret_key.pem 차단됨",
  status: "FAILED",
  routing_pattern: "DIRECT_1TURN",
  recovery_stage: "ESCALATE",
  active_profile: "workstation-qwen38-q4",
  total_latency_ms: 250,
  span_count: 1,
  prefix_cache_hit_pct: 0,
  ttft_ms: null,
  created_at: "2026-12-07T02:25:00Z",
};

const ERROR_DETAIL: TraceRunDetail = {
  run_id: "R-ERROR-3",
  batch_id: null,
  trigger_kind: "manual",
  subject_label: "secret_key.pem 차단됨",
  created_at: "2026-12-07T02:25:00Z",
  active_profile: "workstation-qwen38-q4",
  ttft_ms: null,
  spans: [
    {
      span_id: "SP-ERR-1",
      run_id: "R-ERROR-3",
      batch_id: null,
      step_index: 1,
      phase: "POLICY_VALIDATE",
      routing_pattern: null,
      recovery_stage: "ESCALATE",
      tokens_instr: 0,
      tokens_tools: 0,
      tokens_retrieve: 0,
      tokens_memory: 0,
      tokens_history: 0,
      tokens_state: 0,
      prefix_cache_hit_pct: 0,
      latency_ms: 250,
      payload_summary: { decision: "DENY" },
      created_at: "2026-12-07T02:25:01Z",
      summary_ko: "보호 규칙으로 작업이 차단됐어요.",
    },
  ],
};

describe("Wave 2 16d — TraceContextView Waterfall, 3-Tab Inspector & Dark WCAG / 960px Fixes", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/traces/R-WATERFALL-1")) {
        return new Response(JSON.stringify(IDLE_DETAIL), { status: 200 });
      }
      if (url.includes("/api/v1/traces/R-RECOVER-2")) {
        return new Response(JSON.stringify(RECOVERY_DETAIL), { status: 200 });
      }
      if (url.includes("/api/v1/traces/R-ERROR-3")) {
        return new Response(JSON.stringify(ERROR_DETAIL), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders subject + trigger + duration + cross-link bar and invokes onNavigateToBatch", async () => {
    const user = userEvent.setup();
    const onNavigateToBatch = vi.fn();

    render(
      <TraceContextView
        runs={[IDLE_RUN, RECOVERY_RUN]}
        health={MOCK_HEALTH}
        sseStatus="connected"
        lastEventAt="2026-12-07T02:15:05Z"
        onNavigateToBatch={onNavigateToBatch}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("trace-run-subject-bar")).toBeInTheDocument();
      expect(screen.getByTestId("trace-run-subject-label")).toHaveTextContent(
        "DAS6035_lecture_week12.png 외 2건",
      );
      expect(screen.getByTestId("trace-run-trigger-badge")).toHaveTextContent("자동 감지");
      expect(screen.getByTestId("trace-run-total-duration")).toHaveTextContent("1,000 ms");
      expect(screen.getByTestId("trace-run-start-time")).toBeInTheDocument();
    });

    // Preserved developer diagnostics inside collapsible DevDetails (mounted in DOM)
    const devDiag = screen.getByTestId("trace-dev-diagnostics") as HTMLDetailsElement;
    expect(devDiag.open).toBe(false);
    expect(devDiag).toHaveTextContent("개발자 진단 정보 보기");
    expect(screen.getByTestId("trace-model-profile-header")).toBeInTheDocument();
    expect(screen.getByTestId("context-budget-strip")).toBeInTheDocument();
    expect(screen.getByTestId("kv-cache-hit-badge")).toHaveTextContent("91.5%");
    expect(screen.getByTestId("run-pulse-strip")).toBeInTheDocument();
    expect(screen.getByTestId("recovery-state-machine")).toBeInTheDocument();

    // Cross-link buttons call onNavigateToBatch with view, batchId & planId
    expect(screen.getByTestId("trace-link-inbox")).toHaveTextContent("정리할 파일에서 보기");
    expect(screen.getByTestId("trace-link-ledger")).toHaveTextContent("정리 내역에서 보기");
    await user.click(screen.getByTestId("trace-link-inbox"));
    expect(onNavigateToBatch).toHaveBeenCalledWith({
      view: "inbox",
      batchId: "B-TR-100",
      planId: "P-TR-100",
    });

    await user.click(screen.getByTestId("trace-link-ledger"));
    expect(onNavigateToBatch).toHaveBeenCalledWith({
      view: "ledger",
      batchId: "B-TR-100",
      planId: "P-TR-100",
    });
  });

  it("renders proportional waterfall bars, highlights >= 50% bottleneck spans in --pending / --pending-tint, and displays summary_ko", async () => {
    render(
      <TraceContextView
        runs={[IDLE_RUN]}
        health={MOCK_HEALTH}
        sseStatus="connected"
        lastEventAt={null}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("waterfall-bar-SP-PLAN")).toBeInTheDocument();
    });

    // SP-PLAN is 650/1000 ms = 65% (>= 50% bottleneck)
    const planBar = screen.getByTestId("waterfall-bar-SP-PLAN");
    const planTrack = screen.getByTestId("waterfall-track-SP-PLAN");
    expect(planBar).toHaveAttribute("data-bottleneck", "true");
    expect(planBar).toHaveStyle({ background: "var(--pending)", width: "65%" });
    expect(planTrack).toHaveStyle({ background: "var(--pending-tint)" });
    expect(screen.getByTestId("bottleneck-badge-SP-PLAN")).toHaveTextContent("오래 걸림");
    expect(screen.getByTestId("span-latency-SP-PLAN")).toHaveTextContent("650 ms");

    // SP-OBS is 150/1000 ms = 15% (< 50% normal)
    const obsBar = screen.getByTestId("waterfall-bar-SP-OBS");
    expect(obsBar).toHaveAttribute("data-bottleneck", "false");
    expect(obsBar).toHaveStyle({ background: "var(--accent)", width: "15%" });
    expect(screen.queryByTestId("bottleneck-badge-SP-OBS")).not.toBeInTheDocument();

    // Clean Korean summary_ko displayed on rows
    expect(screen.getByText("파일 3건 관찰 완료")).toBeInTheDocument();
    expect(
      screen.getByText("결정론적 정책 5단계 검증 완료 (REQUIRE_APPROVAL · L2)"),
    ).toBeInTheDocument();
  });

  it("collapses idle recovery to a 36px strip with toggle, and auto-expands when recovery was triggered", async () => {
    const user = userEvent.setup();

    render(
      <TraceContextView
        runs={[IDLE_RUN, RECOVERY_RUN]}
        health={MOCK_HEALTH}
        sseStatus="connected"
        lastEventAt={null}
      />,
    );

    // Idle run starts collapsed as a 36px (h-9) single-line strip inside trace-dev-diagnostics
    await waitFor(() => {
      const strip = screen.getByTestId("recovery-state-machine");
      expect(strip).toHaveAttribute("data-recovery-state", "idle");
      expect(strip).toHaveAttribute("data-expanded", "false");
      expect(strip).toHaveTextContent("문제 자동 복구 · 이상 없음 · 5단계 보기");
    });

    const toggleBtn = screen.getByTestId("recovery-toggle-button");
    expect(toggleBtn.className).toContain("h-9");
    expect(screen.queryByTestId("recovery-stage-RETRY")).not.toBeInTheDocument();

    // Expanding shows all 5 stages
    await user.click(toggleBtn);
    expect(screen.getByTestId("recovery-state-machine")).toHaveAttribute(
      "data-expanded",
      "true",
    );
    expect(screen.getByTestId("recovery-stage-RETRY")).toBeInTheDocument();
    expect(screen.getByTestId("recovery-stage-ESCALATE")).toBeInTheDocument();

    // Switch to 전체 로그 so both completed and recovery runs appear in the 24-run pulse strip
    await user.click(screen.getByTestId("trace-filter-all"));
    const pulseButtons = screen.getByTestId("run-pulse-strip").querySelectorAll("button");
    expect(pulseButtons.length).toBe(2);
    await user.click(pulseButtons[1]);

    await waitFor(() => {
      const strip = screen.getByTestId("recovery-state-machine");
      expect(strip).toHaveAttribute("data-recovery-state", "active");
      expect(strip).toHaveAttribute("data-expanded", "true");
      expect(screen.getByTestId("recovery-stage-REPAIR")).toHaveAttribute(
        "data-active",
        "true",
      );
      // batch_id is null on RECOVERY_RUN so cross-link buttons stay hidden
      expect(screen.queryByTestId("trace-link-inbox")).not.toBeInTheDocument();
    });

    // Clicking the demo_fallback span displays the sample demo badge in 쉽게 보기 tab
    await user.click(screen.getByTestId("trace-span-row-SP-REC-1"));
    expect(screen.getByTestId("demo-fallback-badge")).toHaveTextContent("샘플 체험");
  });

  it("switches 3-tab right inspector (쉽게 보기 default -> AI가 본 내용 -> 원본 데이터 + copy feedback)", async () => {
    const user = userEvent.setup();
    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: writeTextMock },
      configurable: true,
    });

    render(
      <TraceContextView
        runs={[IDLE_RUN]}
        health={MOCK_HEALTH}
        sseStatus="connected"
        lastEventAt={null}
      />,
    );

    // 1. Default tab is 쉽게 보기 (no raw JSON wall)
    await waitFor(() => {
      expect(screen.getByTestId("inspector-tab-easy")).toHaveAttribute(
        "aria-selected",
        "true",
      );
      expect(screen.getByTestId("inspector-panel-easy")).toBeInTheDocument();
      expect(screen.getByTestId("easy-summary-ko")).toHaveTextContent(
        "로컬 추론 정리 계획 3건 생성",
      );
    });
    expect(screen.queryByTestId("raw-json-block")).not.toBeInTheDocument();
    expect(screen.getByTestId("inspector-tab-budget")).toHaveTextContent("AI가 본 내용");
    expect(screen.getByTestId("inspector-tab-json")).toHaveTextContent("원본 데이터");

    // 2. Switch to AI가 본 내용
    await user.click(screen.getByTestId("inspector-tab-budget"));
    expect(screen.getByTestId("inspector-panel-budget")).toBeInTheDocument();
    expect(screen.getByTestId("budget-row-instr")).toHaveTextContent("840 / 900");
    expect(screen.getByTestId("budget-row-tools")).toHaveTextContent("720 / 800");
    expect(screen.getByTestId("budget-row-retrieve")).toHaveTextContent("680 / 1,200");
    expect(screen.getByTestId("budget-row-memory")).toHaveTextContent("240 / 600");
    expect(screen.getByTestId("budget-row-history")).toHaveTextContent("410 / 1,500");
    expect(screen.getByTestId("budget-row-state")).toHaveTextContent("310 / 800");
    expect(screen.getByTestId("budget-row-reserve")).toHaveTextContent("2,392");
    expect(screen.getByTestId("budget-cached-tokens")).toHaveTextContent(
      "재사용 캐시: 1,428 토큰 (91.5%)",
    );

    // 3. Switch to 원본 데이터 & trigger 1-click 복사하기
    await user.click(screen.getByTestId("inspector-tab-json"));
    expect(screen.getByTestId("inspector-panel-json")).toBeInTheDocument();
    const rawJsonBlock = screen.getByTestId("raw-json-block");
    expect(rawJsonBlock).toHaveTextContent('"span_id": "SP-PLAN"');
    expect(rawJsonBlock).toHaveTextContent('"cached_tokens": 1428');

    const copyBtn = screen.getByTestId("copy-json-button");
    expect(copyBtn).toHaveTextContent("복사하기");
    await user.click(copyBtn);

    await waitFor(() => {
      expect(writeTextMock).toHaveBeenCalledTimes(1);
      expect(writeTextMock.mock.calls[0][0]).toContain('"span_id": "SP-PLAN"');
      expect(screen.getByTestId("copy-json-button")).toHaveTextContent("복사했어요");
    });
  });

  it("defaults log filter to 완료, filters warning/error/all runs, and renders 7-item Korean context usage legend with zero 6-Part copy", async () => {
    const user = userEvent.setup();

    render(
      <TraceContextView
        runs={[IDLE_RUN, RECOVERY_RUN, ERROR_RUN]}
        health={MOCK_HEALTH}
        sseStatus="connected"
        lastEventAt={null}
      />,
    );

    // Default filter is 완료
    expect(screen.getByTestId("trace-filter-completed")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("trace-filter-completed")).toHaveTextContent("완료1");
    expect(screen.getByTestId("trace-filter-warning")).toHaveTextContent("주의 · 복구1");
    expect(screen.getByTestId("trace-filter-error")).toHaveTextContent("오류 · 차단1");
    expect(screen.getByTestId("trace-filter-all")).toHaveTextContent("전체 로그3");

    await waitFor(() => {
      expect(screen.getByTestId("trace-run-subject-label")).toHaveTextContent(
        "DAS6035_lecture_week12.png 외 2건",
      );
    });

    // Context Usage heading & zero "6-Part" strings anywhere
    const budgetStrip = screen.getByTestId("context-budget-strip");
    expect(budgetStrip).toHaveTextContent("컨텍스트 사용량 (프롬프트 캐시)");
    expect(screen.getByTestId("trace-context-view").textContent).not.toContain("6-Part");

    // Clean stacked bar has zero crammed English abbreviations inside
    const bar = screen.getByTestId("context-budget-bar");
    expect(bar.textContent?.trim()).toBe("");

    // 7-item color-coded Korean legend grid with token counts and percentages
    const legend = screen.getByTestId("context-budget-legend");
    const expectedLegend = [
      ["instr", "시스템 지침", "840", "10.3%"],
      ["tools", "도구 정의", "720", "8.8%"],
      ["retrieve", "검색 자료", "680", "8.3%"],
      ["memory", "장기 기억", "240", "2.9%"],
      ["history", "대화 기록", "410", "5.0%"],
      ["state", "현재 상태", "310", "3.8%"],
      ["reserve", "응답 여유", "2,392", "29.2%"],
    ] as const;
    for (const [key, label, tokens, pct] of expectedLegend) {
      const item = screen.getByTestId(`budget-legend-${key}`);
      expect(legend).toContainElement(item);
      expect(item).toHaveTextContent(label);
      expect(item).toHaveTextContent(tokens);
      expect(item).toHaveTextContent(pct);
    }

    // Clicking a legend item shows its detail callout
    await user.click(screen.getByTestId("budget-legend-instr"));
    expect(screen.getByTestId("context-budget-inspected")).toHaveTextContent("시스템 지침");
    expect(screen.getByTestId("context-budget-inspected")).toHaveTextContent("840 / 900 토큰");

    // Filter: 주의 · 복구
    await user.click(screen.getByTestId("trace-filter-warning"));
    await waitFor(() => {
      expect(screen.getByTestId("trace-run-subject-label")).toHaveTextContent(
        "[체험 샘플] PyTorch_CUDA_OOM.png",
      );
    });

    // Filter: 오류 · 차단
    await user.click(screen.getByTestId("trace-filter-error"));
    await waitFor(() => {
      expect(screen.getByTestId("trace-run-subject-label")).toHaveTextContent(
        "secret_key.pem 차단됨",
      );
    });
  });

  it("uses var(--accent-ink), var(--seg-memory), var(--seg-state) on context segments (zero #FFFFFF) and overflow-y-auto lg:overflow-hidden for 960x800", async () => {
    const { container } = render(
      <TraceContextView
        runs={[IDLE_RUN]}
        health={MOCK_HEALTH}
        sseStatus="connected"
        lastEventAt={null}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("budget-segment-instr")).toBeInTheDocument();
    });

    const sixParts = ["instr", "tools", "retrieve", "memory", "history", "state"] as const;
    for (const part of sixParts) {
      const segEl = screen.getByTestId(`budget-segment-${part}`);
      expect(segEl.style.color).toBe("var(--accent-ink)");
      expect(segEl.style.color.toLowerCase()).not.toBe("#ffffff");
      expect(segEl.style.color.toLowerCase()).not.toBe("rgb(255, 255, 255)");
    }

    expect(screen.getByTestId("budget-segment-memory").style.background).toBe(
      "var(--seg-memory)",
    );
    expect(screen.getByTestId("budget-segment-state").style.background).toBe(
      "var(--seg-state)",
    );

    // Outer & inner split containers never hard-clip on 960x800 stacked viewports
    const outer = screen.getByTestId("trace-context-view");
    expect(outer.className).toContain("overflow-y-auto");
    expect(outer.className).toContain("lg:overflow-hidden");

    const splitGrid = container.querySelector(".grid.grid-cols-1.lg\\:grid-cols-12");
    expect(splitGrid).not.toBeNull();
    expect(splitGrid!.className).toContain("overflow-y-auto");
    expect(splitGrid!.className).toContain("lg:overflow-hidden");
  });

  it("keeps trace-dev-diagnostics collapsed by default even when devMode is enabled and shows JSON tab suffix", async () => {
    const user = userEvent.setup();

    function Harness() {
      const { toggleDevMode } = useDevMode();
      return (
        <>
          <button type="button" onClick={toggleDevMode} data-testid="test-dev-toggle">
            toggle
          </button>
          <TraceContextView
            runs={[IDLE_RUN]}
            health={MOCK_HEALTH}
            sseStatus="connected"
            lastEventAt={null}
          />
        </>
      );
    }

    render(
      <DevModeProvider>
        <Harness />
      </DevModeProvider>,
    );

    const devDiag = screen.getByTestId("trace-dev-diagnostics") as HTMLDetailsElement;
    expect(devDiag.open).toBe(false);
    expect(screen.getByTestId("inspector-tab-json")).toHaveTextContent("원본 데이터");

    await user.click(screen.getByTestId("test-dev-toggle"));

    await waitFor(() => {
      // Developer diagnostics stays collapsed by default even in devMode
      expect(devDiag.open).toBe(false);
      expect(screen.getByTestId("inspector-tab-json")).toHaveTextContent("원본 데이터 (JSON)");
    });
  });
});
