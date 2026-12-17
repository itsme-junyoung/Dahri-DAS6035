import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { DahriMascot, type DahriMascotState } from "../components/DahriMascot";
import type { GovernanceResponse, HealthResponse } from "../lib/types";

const MOCK_HEALTH: HealthResponse = {
  status: "ok",
  active_profile: "workstation-qwen38-q4",
  active_model: "Qwen3.8-27B-Uncensored-oQ4e-mtp",
  omlx_ok: true,
  ollama_ok: true,
  models_loaded: ["Qwen3.8-27B-Uncensored-oQ4e-mtp", "bge-m3"],
  ttft_ms: 280,
  mole_version: "1.75.0",
  vector_enabled: true,
  thermal_memory: {
    memory_measured: true,
    ram_total_bytes: 128 * 1024 ** 3,
    ram_used_bytes: 32 * 1024 ** 3,
    memory_pressure: "normal",
    thermal_state: "nominal",
  },
  selection_source: "auto",
  inference_deferred: false,
  chat_model_ready: true,
  embed_model_ready: true,
  debug_level: "INFO",
};

const MOCK_GOVERNANCE: GovernanceResponse = {
  w1_managed_roots: [{ path: "/Users/example/Desktop", exists: true, file_count: 4, screenshots_only: false }],
  canonical_destinations: {
    courses: "~/Documents/Dahri/Courses",
    dev_errors: "~/Documents/Dahri/Dev-Errors",
  },
  sacred_fences: {
    blocked_prefixes: ["~/.ssh"],
    blocked_path_segments: [".git"],
    workspace_marker_files: [".git"],
    secret_filename_globs: ["*.pem"],
  },
  soft_organize_default: false,
  organization_mode: "move_and_rename",
  screenshot_dir_managed: false,
  onboarding_completed: true,
  zero_egress_active: true,
  sample_inbox_path: "/Users/example/.dahri/sample-inbox",
  sample_seeded: false,
};

function stubMatchMedia(reducedMotion: boolean) {
  const mql: MediaQueryList = {
    matches: reducedMotion,
    media: "(prefers-reduced-motion: reduce)",
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  };
  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockReturnValue(mql),
  );
  return mql;
}

function stubAppFetch() {
  const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
    const url = String(input);
    const json = (body: unknown) =>
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });

    if (url.includes("/health")) return json(MOCK_HEALTH);
    if (url.includes("/governance")) return json(MOCK_GOVERNANCE);
    if (url.includes("/inbox")) return json({ items: [] });
    if (url.includes("/ledger")) return json({ batches: [] });
    if (url.includes("/traces")) return json({ runs: [] });
    return json({});
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("Issue #33 (Brand-C) — <DahriMascot /> & Control Center integration", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  const ALL_STATES: DahriMascotState[] = [
    "idle",
    "thinking",
    "munching",
    "question",
    "happy",
    "shield",
    "scratch",
  ];

  it.each(ALL_STATES)(
    "renders crisp geometric SVG for state=%s with expected data-mascot-part hooks and zero feTurbulence",
    (state) => {
      stubMatchMedia(false);
      render(<DahriMascot state={state} size={48} data-testid="mascot" />);

      const root = screen.getByTestId("mascot");
      expect(root).toHaveAttribute("data-mascot-state", state);
      expect(root.querySelector('[data-mascot-part="body"]')).not.toBeNull();
      expect(root.querySelector('[data-mascot-part="eyes"]')).not.toBeNull();
      expect(root.querySelector('[data-mascot-part="doc-card"]')).not.toBeNull();
      expect(root.querySelector("feTurbulence")).toBeNull();

      if (state === "thinking") {
        expect(root.querySelector('[data-mascot-part="sparkles"]')).not.toBeNull();
      } else {
        expect(root.querySelector('[data-mascot-part="sparkles"]')).toBeNull();
      }

      if (state === "scratch") {
        expect(root.querySelector('[data-mascot-part="scratch-arm"]')).not.toBeNull();
      } else {
        expect(root.querySelector('[data-mascot-part="scratch-arm"]')).toBeNull();
      }
    },
  );

  it("renders native <button> when interactive and returns to idle/happy 1400ms after click-to-scratch", () => {
    stubMatchMedia(false);
    vi.useFakeTimers();
    const onEasterEgg = vi.fn();

    const { rerender } = render(
      <DahriMascot
        state="idle"
        interactive
        onEasterEgg={onEasterEgg}
        data-testid="mascot"
      />,
    );

    const btn = screen.getByTestId("mascot");
    expect(btn.tagName).toBe("BUTTON");
    expect(btn).toHaveAttribute("type", "button");
    expect(btn).toHaveAttribute("aria-label", "다리 마스코트 (누르면 머리를 긁적여요)");
    expect(btn).toHaveAttribute("data-mascot-state", "idle");

    fireEvent.click(btn);
    expect(btn).toHaveAttribute("data-mascot-state", "scratch");
    expect(btn.querySelector('[data-mascot-part="scratch-arm"]')).not.toBeNull();
    expect(onEasterEgg).toHaveBeenCalledTimes(1);

    // Re-click mid-scratch resets the 1400ms timer
    act(() => {
      vi.advanceTimersByTime(900);
    });
    expect(btn).toHaveAttribute("data-mascot-state", "scratch");
    fireEvent.click(btn);
    expect(onEasterEgg).toHaveBeenCalledTimes(2);

    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(btn).toHaveAttribute("data-mascot-state", "scratch");

    act(() => {
      vi.advanceTimersByTime(450);
    });
    expect(btn).toHaveAttribute("data-mascot-state", "idle");
    expect(btn.querySelector('[data-mascot-part="scratch-arm"]')).toBeNull();

    // Also returns cleanly to "happy"
    rerender(
      <DahriMascot
        state="happy"
        interactive
        onEasterEgg={onEasterEgg}
        data-testid="mascot"
      />,
    );
    expect(btn).toHaveAttribute("data-mascot-state", "happy");
    fireEvent.click(btn);
    expect(btn).toHaveAttribute("data-mascot-state", "scratch");
    act(() => {
      vi.advanceTimersByTime(1400);
    });
    expect(btn).toHaveAttribute("data-mascot-state", "happy");
  });

  it("preempts active scratch immediately when state switches to thinking, question, or shield", () => {
    stubMatchMedia(false);
    vi.useFakeTimers();

    const { rerender } = render(
      <DahriMascot state="idle" interactive data-testid="mascot" />,
    );
    const root = screen.getByTestId("mascot");

    fireEvent.click(root);
    expect(root).toHaveAttribute("data-mascot-state", "scratch");

    // Busy state immediately preempts scratch
    rerender(<DahriMascot state="thinking" interactive data-testid="mascot" />);
    expect(root).toHaveAttribute("data-mascot-state", "thinking");
    expect(root.querySelector('[data-mascot-part="sparkles"]')).not.toBeNull();
    expect(root.querySelector('[data-mascot-part="scratch-arm"]')).toBeNull();

    // Clicking while thinking does not override thinking
    fireEvent.click(root);
    expect(root).toHaveAttribute("data-mascot-state", "thinking");

    // Returning to idle after preemption stays idle (prior scratch timer was cancelled)
    rerender(<DahriMascot state="idle" interactive data-testid="mascot" />);
    expect(root).toHaveAttribute("data-mascot-state", "idle");
  });

  it("keeps the moving document still and the smile distinct with reduced motion", () => {
    stubMatchMedia(true);
    const { rerender } = render(<DahriMascot state="munching" data-testid="mascot" />);
    const root = screen.getByTestId("mascot");
    expect(root.className).not.toMatch(/dahri-mascot--anim-/);
    expect(root.querySelector('[data-mascot-part="doc-card"]')).toHaveAttribute("transform", expect.stringContaining("rotate"));
    rerender(<DahriMascot state="happy" data-testid="mascot" />);
    expect(root.className).not.toMatch(/dahri-mascot--anim-/);
    expect(root.querySelectorAll('[data-mascot-part="eyes"] path')).toHaveLength(2);
  });

  it("renders non-interactive <span> with aria-hidden by default or img role when label is provided", () => {
    stubMatchMedia(false);
    const { rerender } = render(
      <DahriMascot state="idle" interactive={false} data-testid="mascot" />,
    );

    const span = screen.getByTestId("mascot");
    expect(span.tagName).toBe("SPAN");
    expect(span).toHaveAttribute("aria-hidden", "true");
    expect(screen.queryByRole("button")).not.toBeInTheDocument();

    rerender(
      <DahriMascot
        state="question"
        interactive={false}
        label="확인이 필요한 다리 마스코트"
        data-testid="mascot"
      />,
    );
    expect(span).toHaveAttribute("role", "img");
    expect(span).toHaveAttribute("aria-label", "확인이 필요한 다리 마스코트");
    expect(span).not.toHaveAttribute("aria-hidden");
  });

  it("respects prefers-reduced-motion: omits animation classes, keeps static scratch pose on click, and suppresses idle timer", () => {
    stubMatchMedia(true);
    vi.useFakeTimers();
    const onEasterEgg = vi.fn();

    render(
      <DahriMascot
        state="idle"
        interactive
        enableIdleEasterEgg
        forceEnableIdleTimerForTest
        onEasterEgg={onEasterEgg}
        data-testid="mascot"
      />,
    );

    const root = screen.getByTestId("mascot");
    expect(root.className).not.toMatch(/dahri-mascot--anim-/);

    // Idle timer must stay suppressed under reduced motion
    act(() => {
      vi.advanceTimersByTime(90_000);
    });
    expect(onEasterEgg).not.toHaveBeenCalled();
    expect(root).toHaveAttribute("data-mascot-state", "idle");

    // Deliberate click still shows static scratch pose without animation class
    fireEvent.click(root);
    expect(root).toHaveAttribute("data-mascot-state", "scratch");
    expect(root.className).not.toMatch(/dahri-mascot--anim-/);
    expect(root.querySelector('[data-mascot-part="scratch-arm"]')).not.toBeNull();
    expect(onEasterEgg).toHaveBeenCalledTimes(1);

    act(() => {
      vi.advanceTimersByTime(1400);
    });
    expect(root).toHaveAttribute("data-mascot-state", "idle");
  });

  it("schedules idle Easter egg timer when forceEnableIdleTimerForTest is enabled without reduced motion", () => {
    stubMatchMedia(false);
    vi.useFakeTimers();
    vi.spyOn(Math, "random").mockReturnValue(0);
    const onEasterEgg = vi.fn();

    render(
      <DahriMascot
        state="idle"
        enableIdleEasterEgg
        forceEnableIdleTimerForTest
        onEasterEgg={onEasterEgg}
        data-testid="mascot"
      />,
    );

    const root = screen.getByTestId("mascot");
    expect(root).toHaveAttribute("data-mascot-state", "idle");

    act(() => {
      vi.advanceTimersByTime(45_000);
    });
    expect(onEasterEgg).toHaveBeenCalledTimes(1);
    expect(root).toHaveAttribute("data-mascot-state", "scratch");

    act(() => {
      vi.advanceTimersByTime(1400);
    });
    expect(root).toHaveAttribute("data-mascot-state", "idle");
  });

  it("renders the inbox header mascot and triggers scratch on click without breaking badges", async () => {
    stubMatchMedia(false);
    stubAppFetch();

    render(<App initialView="inbox" enableSse={false} />);

    const headerButton = await screen.findByTestId("brand-mascot-header");
    expect(headerButton.tagName).toBe("BUTTON");
    expect(headerButton).toHaveTextContent("다리");

    // Global top-status-strip and zero-egress marketing badge are removed; scan button lives contextually in Inbox
    expect(screen.queryByTestId("top-status-strip")).not.toBeInTheDocument();
    expect(screen.queryByTestId("zero-egress-badge")).not.toBeInTheDocument();
    expect(screen.getByTestId("scan-trigger-button")).toBeInTheDocument();

    // Wait for initial health fetch to settle so mascot is in healthy idle state
    await waitFor(() => {
      expect(headerButton.querySelector('[data-mascot-state="idle"]')).not.toBeNull();
    });

    expect(headerButton).toHaveAttribute("title", "다리 홈으로 이동");
    fireEvent.click(screen.getByTestId("scan-trigger-button"));
    expect(headerButton).toHaveAttribute("title", "다리가 파일을 점검하고 있어요");
    await waitFor(() => expect(headerButton).toHaveAttribute("title", "다리 홈으로 이동"));

    // Click triggers scratch state in header mascot
    fireEvent.click(headerButton);
    expect(headerButton.querySelector('[data-mascot-state="scratch"]')).not.toBeNull();
    expect(headerButton.querySelector('[data-mascot-part="scratch-arm"]')).not.toBeNull();
  });
});
