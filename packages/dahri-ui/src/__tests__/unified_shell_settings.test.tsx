import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

const BASE_HEALTH = {
  status: "ok",
  active_profile: "balanced-qwen-8b-q4",
  configured_profile: "balanced-qwen-8b-q4",
  active_model: "qwen3-vl:8b",
  omlx_ok: false,
  ollama_ok: true,
  models_loaded: ["qwen3-vl:8b", "bge-m3:latest"],
  ttft_ms: 120,
  mole_version: "1.75.0",
  vector_enabled: true,
  chat_model_ready: true,
  embed_model_ready: true,
  missing_models: [],
  debug_level: "INFO",
};

const BASE_GOVERNANCE = {
  w1_managed_roots: [
    { path: "/Users/tester/Desktop", exists: true, file_count: 3 },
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
  onboarding_completed: true,
  zero_egress_active: true,
  sample_inbox_path: "/Users/tester/.dahri/sample-inbox",
  sample_seeded: false,
};

const CARE_OFFER = {
  id: "lecture-1",
  kind: "screenshots",
  label: "스크린샷 1장",
  count: 1,
  title: "스크린샷 1장을 수업 자료로 옮길까요?",
  reason: "수업 자료로 분류했습니다.",
  action: "옮기기",
  details: ["통계 강의.png → 수업 자료"],
  scope_label: "데스크탑에서 수업 자료로 분류한 PNG만 옮깁니다.",
  can_auto: true,
  message: "",
  status: "pending",
  automatic: false,
  updated_at: "2026-12-14T03:00:00Z",
  batch_id: null,
  insight_id: null,
};

const CARE_RULE = {
  id: "rule-1",
  source_id: "done-1",
  label: "스크린샷 자동 정리",
  days: 7 as const,
  mode: "ask" as const,
  next_due: "2026-12-21T03:00:00Z",
  scope_label: "데스크탑 스크린샷",
};

const CARE_RECENT_DONE = {
  ...CARE_OFFER,
  id: "done-1",
  label: "강의 자료 1개",
  status: "done",
  batch_id: "batch-done-1",
  message: "강의 자료를 옮겼습니다.",
};

const EMPTY_CARE = {
  items: [],
  recent: [],
  rules: [],
  projects: [],
  project_notice: "",
};

function stubApi(overrides: Record<string, unknown> = {}) {
  const data: Record<string, unknown> = {
    health: BASE_HEALTH,
    governance: BASE_GOVERNANCE,
    inbox: [],
    ledger: [],
    traces: [],
    "steward/status": {
      enabled: true,
      unread_insight_count: 0,
      daily_notification_cap: 3,
      sensitivity_preset: "normal",
    },
    "steward/insights": [],
    "steward/settings": {
      enabled: true,
      sample_interval_minutes: 30,
      volume_interval_minutes: 15,
      daily_notification_cap: 3,
      sensitivity_preset: "normal",
      quiet_hours: "23:00-08:00",
      cooldown_hours: 24,
      inactive_cache_days: 30,
      proactive_screenshot_care: false,
      trash_sentinel_enabled: true,
      trash_sentinel_watch_trash: false,
    },
    "steward/subjects": [
      {
        subject_id: "personal:screenshots",
        label_ko: "스크린샷 정리",
        muted: false,
        sensitivity_multiplier: 1,
        is_synthetic: false,
      },
    ],
    "debug/logs": { entries: [], server_level: "INFO" },
    care: EMPTY_CARE,
    "care/history": { items: [], next_before: null },
    ...overrides,
  };

  const calls: Array<{ method: string; path: string; body?: unknown }> = [];
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const full = String(url).replace("/api/v1/", "");
    const path = full.split("?")[0];
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path, body });

    const handler = data[full] ?? data[path];
    const resolved =
      typeof handler === "function"
        ? await (handler as (req: { method: string; path: string; body?: unknown }) => unknown)({
            method,
            path,
            body,
          })
        : await handler;
    if (resolved instanceof Response) return resolved.clone();
    return Response.json(resolved ?? []);
  });

  return { data, calls };
}

function createMemoryStorage(): Storage {
  const store = new Map<string, string>();
  return {
    get length() {
      return store.size;
    },
    clear() {
      store.clear();
    },
    getItem(key: string) {
      return store.has(key) ? store.get(key)! : null;
    },
    key(index: number) {
      return Array.from(store.keys())[index] ?? null;
    },
    removeItem(key: string) {
      store.delete(key);
    },
    setItem(key: string, value: string) {
      store.set(key, String(value));
    },
  };
}

describe("Unified Persistent Left Sidebar Shell & 6-Tab SettingsDialog (#132)", () => {
  beforeEach(() => {
    const storage = createMemoryStorage();
    Object.defineProperty(window, "localStorage", {
      value: storage,
      configurable: true,
      writable: true,
    });
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("mounts persistent 2-column .dahri-shell on Home with clean signals and no nested <main>", async () => {
    stubApi({
      inbox: [
        {
          batch_id: "B-1",
          plan_id: "P-1",
          run_id: "R-1",
          status: "AWAITING_APPROVAL",
          autonomy_tier: "L2",
          plan: { plan_id: "P-1", actions: [] },
          verdict: { plan_id: "P-1", decision: "REQUIRE_APPROVAL", prechecks: [], denial_codes: [] },
        },
      ],
      "steward/status": { enabled: true, unread_insight_count: 3 },
    });

    const { container } = render(<App enableSse={false} />);

    expect(await screen.findByTestId("personal-home")).toBeInTheDocument();
    expect(container.querySelector(".dahri-shell")).toBeInTheDocument();
    expect(container.querySelectorAll("main")).toHaveLength(1);
    expect(container.querySelector("main#dahri-main")).toBeInTheDocument();

    const sidebar = screen.getByRole("complementary", { name: "주요 메뉴" });
    expect(sidebar).toBeInTheDocument();

    const brand = within(sidebar).getByTestId("brand-mascot-header");
    expect(brand).toHaveTextContent("따리");
    expect(brand).toHaveAttribute("title", "따리 홈으로 이동");

    // 5 everyday nav items when devMode === false (작동 기록 is hidden)
    const navButtons = Array.from(sidebar.querySelectorAll("nav button"));
    expect(navButtons.map((b) => b.getAttribute("data-testid"))).toEqual([
      "nav-home",
      "nav-inbox",
      "nav-ledger",
      "nav-storage",
      "nav-insights",
    ]);
    expect(within(sidebar).getByTestId("nav-home")).toHaveAttribute("aria-current", "page");
    expect(within(sidebar).getByTestId("nav-inbox")).toHaveTextContent("정리할 파일");
    expect(within(sidebar).queryByTestId("nav-traces")).not.toBeInTheDocument();
    expect(within(sidebar).getByTestId("nav-ledger")).toHaveTextContent("정리 내역");
    expect(within(sidebar).getByTestId("nav-storage")).toHaveTextContent("저장 공간");
    expect(within(sidebar).getByTestId("nav-insights")).toHaveTextContent("알림");
    expect(within(sidebar).queryByText("따리 소식")).not.toBeInTheDocument();

    // Pending count & unread badges + compact collapsed dots on inbox & insights
    await waitFor(() => {
      expect(within(sidebar).getByTestId("nav-inbox")).toHaveTextContent("1");
      expect(within(sidebar).getByTestId("nav-insights")).toHaveTextContent("3");
    });
    expect(within(sidebar).getByTestId("nav-inbox").querySelector(".sidebar-unread-dot")).toBeInTheDocument();
    expect(within(sidebar).getByTestId("nav-insights").querySelector(".sidebar-unread-dot")).toBeInTheDocument();

    // Removed legacy top bar, local-only marketing chrome, unclickable pending counter, sidebar dev toggle
    expect(screen.queryByTestId("top-status-strip")).not.toBeInTheDocument();
    expect(screen.queryByTestId("zero-egress-badge")).not.toBeInTheDocument();
    expect(screen.queryByText(/이 Mac에서만 작동 중/)).not.toBeInTheDocument();
    expect(screen.queryByText(/외부 통신 0건/)).not.toBeInTheDocument();
    expect(screen.queryByText(/대기 \d+개/)).not.toBeInTheDocument();
    expect(within(sidebar).queryByTestId("dev-mode-toggle")).not.toBeInTheDocument();

    // Home header has no duplicate Search, Bell, or Settings buttons
    const talkHeader = container.querySelector(".talk-header")!;
    expect(within(talkHeader as HTMLElement).queryByRole("button", { name: "검색 열기" })).not.toBeInTheDocument();
    expect(within(talkHeader as HTMLElement).queryByRole("button", { name: "설정 열기" })).not.toBeInTheDocument();
    expect(within(talkHeader as HTMLElement).queryByRole("button", { name: /알림|따리 소식/ })).not.toBeInTheDocument();

    // Conditional onboarding pill hidden when onboarding_completed=true and sample_seeded=false
    expect(within(sidebar).queryByTestId("sidebar-onboarding-pill")).not.toBeInTheDocument();
  });

  it("collapses and expands the persistent sidebar with localStorage persistence", async () => {
    const user = userEvent.setup();
    stubApi();

    const { container, unmount } = render(<App enableSse={false} />);
    const shell = container.querySelector(".dahri-shell")!;
    const toggle = screen.getByTestId("sidebar-collapse-toggle");

    expect(shell).not.toHaveAttribute("data-collapsed");
    expect(toggle).toHaveAttribute("aria-label", "사이드바 접기");

    await user.click(toggle);
    expect(shell).toHaveAttribute("data-collapsed", "true");
    expect(toggle).toHaveAttribute("aria-label", "사이드바 펼치기");
    expect(window.localStorage.getItem("dahri-sidebar-collapsed")).toBe("true");

    // Re-mounting restores collapsed preference from localStorage
    unmount();
    const remounted = render(<App enableSse={false} />);
    expect(remounted.container.querySelector(".dahri-shell")).toHaveAttribute("data-collapsed", "true");

    await user.click(screen.getByTestId("sidebar-collapse-toggle"));
    expect(remounted.container.querySelector(".dahri-shell")).not.toHaveAttribute("data-collapsed");
    expect(window.localStorage.getItem("dahri-sidebar-collapsed")).toBe("false");
  });

  it("shows the sidebar shortcut only for an active sample", async () => {
    stubApi({
      governance: { ...BASE_GOVERNANCE, onboarding_completed: false, sample_seeded: true },
    });

    render(<App enableSse={false} />);
    const pill = await screen.findByTestId("sidebar-onboarding-pill");
    expect(pill).toHaveTextContent("샘플 체험 중");
  });

  it("supports all 6 SettingsDialog tabs, dev-mode DebugLogConsole on Home, and subject loading", async () => {
    const user = userEvent.setup();
    const { calls } = stubApi({
      care: { ...EMPTY_CARE, rules: [CARE_RULE], recent: [CARE_RECENT_DONE] },
      "steward/subjects": [
        {
          subject_id: "personal:screenshots",
          label_ko: "스크린샷 정리",
          muted: false,
          sensitivity_multiplier: 1,
          is_synthetic: false,
        },
      ],
      "care/rules/rule-1": { ok: true },
      "care/check": { ...EMPTY_CARE, rules: [CARE_RULE], recent: [CARE_RECENT_DONE] },
      "ledger/batch-done-1/undo": {
        batch_id: "batch-done-1",
        status: "ROLLED_BACK",
        restored_count: 1,
        conflicts: [],
      },
    });

    render(<App enableSse={false} />);
    const composer = await screen.findByRole("textbox", { name: "따리에게 부탁하기" });
    await user.type(composer, "초안 유지 확인");

    // Open SettingsDialog from sidebar footer
    await user.click(screen.getByTestId("sidebar-settings-button"));
    const dialog = await screen.findByTestId("settings-dialog");
    expect(within(dialog).getByRole("heading", { name: "설정" })).toBeInTheDocument();

    // 1. 일반 tab: theme + photo preview
    expect(within(dialog).getByTestId("settings-photo-preview-switch")).toHaveAttribute("aria-checked", "true");
    await user.click(within(dialog).getByTestId("settings-photo-preview-switch"));
    expect(within(dialog).getByTestId("settings-photo-preview-switch")).toHaveAttribute("aria-checked", "false");
    await user.click(within(dialog).getByRole("button", { name: "다크" }));
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");

    // 2. AI 모델 tab
    await user.click(within(dialog).getByTestId("settings-tab-models"));
    expect(await within(dialog).findByTestId("model-readiness-badge")).toHaveTextContent("Qwen3.5 4B");
    expect(within(dialog).queryByTestId("model-profile-selector")).toBeNull();

    // 3. 폴더 · 보호 tab (no "이 Mac에서만 작동 중")
    await user.click(within(dialog).getByTestId("settings-tab-governance"));
    expect(await within(dialog).findByTestId("governance-scope-panel")).toBeInTheDocument();
    expect(within(dialog).queryByText(/이 Mac에서만 작동 중/)).not.toBeInTheDocument();

    // 4. 내 Mac 관리 tab: checkCare, stop rule & undo batch
    await user.click(within(dialog).getByTestId("settings-tab-care"));
    expect(await within(dialog).findByText("스크린샷 자동 정리")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "지금 점검" }));
    expect(await within(dialog).findByText("새 제안이 없습니다.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST" && c.path === "care/check")).toBe(true);

    await user.click(within(dialog).getByRole("button", { name: "중지" }));
    expect(await within(dialog).findByText("반복을 중지했습니다.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "DELETE" && c.path === "care/rules/rule-1")).toBe(true);

    await user.click(within(dialog).getByRole("button", { name: "원래 위치로 복원" }));
    expect(await within(dialog).findByText("원래 위치로 되돌렸어요.")).toBeInTheDocument();

    // 5. 알림 설정 tab: fetches steward/subjects & renders StewardSettingsPanel
    await user.click(within(dialog).getByTestId("settings-tab-notifications"));
    expect(await within(dialog).findByText("스크린샷 정리")).toBeInTheDocument();
    expect(calls.some((c) => c.path === "steward/subjects")).toBe(true);

    // 6. 개발자 tab: dev-mode-toggle mounts DebugLogConsole on Home and enables console toggle
    await user.click(within(dialog).getByTestId("settings-tab-developer"));
    const devToggle = within(dialog).getByTestId("dev-mode-toggle");
    const consoleToggle = within(dialog).getByTestId("settings-debug-console-toggle");
    expect(devToggle).toHaveAttribute("aria-pressed", "false");
    expect(consoleToggle).toBeDisabled();
    expect(screen.queryByTestId("debug-log-console")).not.toBeInTheDocument();

    await user.click(devToggle);
    expect(devToggle).toHaveAttribute("aria-pressed", "true");
    expect(consoleToggle).toBeEnabled();
    expect(await screen.findByTestId("debug-log-console")).toBeInTheDocument();
    expect(screen.getByTestId("sidebar-dev-badge")).toHaveTextContent("DEV");

    await user.click(consoleToggle);
    expect(screen.getByTestId("debug-log-console")).toHaveAttribute("data-open", "true");
    expect(within(dialog).getByTestId("settings-loopback-summary")).toHaveTextContent(/Loopback/);

    // Close SettingsDialog → Home draft is preserved
    await user.click(within(dialog).getByRole("button", { name: "설정 닫기" }));
    expect(screen.queryByTestId("settings-dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "따리에게 부탁하기" })).toHaveValue("초안 유지 확인");
  });

  it("opens active care offer from 내 Mac 관리 '제안 확인' while preserving Home draft", async () => {
    const user = userEvent.setup();
    stubApi({
      care: { ...EMPTY_CARE, items: [CARE_OFFER] },
    });

    render(<App enableSse={false} />);
    expect(await screen.findByRole("heading", { name: CARE_OFFER.title })).toBeVisible();

    // Type a draft, close the care offer with '뒤로', then navigate to Storage
    const composer = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await user.type(composer, "중요한 초안");
    await user.click(screen.getByRole("button", { name: "뒤로" }));
    expect(screen.queryByRole("heading", { name: CARE_OFFER.title })).not.toBeInTheDocument();

    // Open Settings → 내 Mac 관리 → 제안 확인
    await user.click(screen.getByTestId("sidebar-settings-button"));
    const dialog = await screen.findByTestId("settings-dialog");
    await user.click(within(dialog).getByTestId("settings-tab-care"));
    await user.click(await within(dialog).findByRole("button", { name: "제안 확인" }));

    expect(screen.queryByTestId("settings-dialog")).not.toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: CARE_OFFER.title })).toBeVisible();
    expect(screen.getByRole("textbox", { name: "따리에게 부탁하기" })).toHaveValue("중요한 초안");
  });

  it("updates CommandPalette commands/footer and switches from Palette to Settings via Cmd+,", async () => {
    const user = userEvent.setup();
    stubApi();

    render(<App enableSse={false} />);
    await screen.findByTestId("personal-home");

    // Open CommandPalette (작동 기록 hidden when devMode === false)
    await user.click(screen.getByRole("button", { name: "검색 열기" }));
    const palette = await screen.findByTestId("command-palette");
    expect(within(palette).getByTestId("palette-cmd-home")).toHaveTextContent("홈");
    expect(within(palette).getByTestId("palette-cmd-insights")).toHaveTextContent("저장 공간 알림");
    expect(within(palette).queryByTestId("palette-cmd-traces")).not.toBeInTheDocument();
    expect(within(palette).getByTestId("palette-cmd-settings")).toHaveTextContent("설정");
    expect(within(palette).queryByText(/따리 소식/)).not.toBeInTheDocument();
    expect(within(palette).queryByText(/이 Mac 안에서만 검색해요/)).not.toBeInTheDocument();
    expect(within(palette).queryByText(/SQLite FTS5/)).not.toBeInTheDocument();

    // Pressing Cmd+, closes CommandPalette and opens SettingsDialog without overlap
    fireEvent.keyDown(window, { key: ",", metaKey: true });
    expect(screen.queryByTestId("command-palette")).not.toBeInTheDocument();
    expect(await screen.findByTestId("settings-dialog")).toBeInTheDocument();

    // Number shortcuts (1-5) are blocked while SettingsDialog is open
    fireEvent.keyDown(window, { key: "4" });
    expect(window.location.pathname).toBe("/");
  });

  it("blocks sidebar, settings, keyboard shortcuts, and popstate while Home is committing (homeBusy)", async () => {
    const user = userEvent.setup();
    let resolveDecide!: (value: unknown) => void;
    const pendingDecide = new Promise((resolve) => {
      resolveDecide = resolve;
    });

    stubApi({
      care: { ...EMPTY_CARE, items: [CARE_OFFER] },
      "care/items/lecture-1/decide": () => pendingDecide,
    });

    render(<App enableSse={false} />);
    const acceptButton = await screen.findByRole("button", { name: "응, 옮겨" });

    // Start in-flight care decision -> sets committing=true -> homeBusy=true
    await user.click(acceptButton);

    await waitFor(() => {
      expect(screen.getByTestId("personal-home")).toHaveAttribute("aria-busy", "true");
    });

    // Sidebar controls are disabled
    expect(screen.getByTestId("nav-inbox")).toBeDisabled();
    expect(screen.getByTestId("nav-storage")).toBeDisabled();
    expect(screen.getByTestId("brand-mascot-header")).toBeDisabled();
    expect(screen.getByTestId("sidebar-settings-button")).toBeDisabled();
    expect(screen.getByRole("button", { name: "검색 열기" })).toBeDisabled();

    // Keyboard shortcuts (0-5, /, Cmd+K, Cmd+Z, Cmd+,) are blocked
    fireEvent.keyDown(window, { key: "4" });
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    fireEvent.keyDown(window, { key: ",", metaKey: true });
    fireEvent.keyDown(window, { key: "z", metaKey: true });
    fireEvent.keyDown(window, { key: "/" });
    expect(screen.queryByTestId("command-palette")).not.toBeInTheDocument();
    expect(screen.queryByTestId("settings-dialog")).not.toBeInTheDocument();
    expect(window.location.pathname).toBe("/");

    // popstate is blocked and restores URL to /
    window.history.pushState({}, "", "/storage");
    act(() => {
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(window.location.pathname).toBe("/");
    expect(screen.getByTestId("personal-home")).toBeInTheDocument();

    // Resolve decision -> homeBusy unlocks
    resolveDecide({ ...CARE_OFFER, status: "done", batch_id: "B-9", message: "옮겼습니다." });
    await waitFor(() => {
      expect(screen.getByTestId("personal-home")).toHaveAttribute("aria-busy", "false");
      expect(screen.getByTestId("nav-inbox")).toBeEnabled();
      expect(screen.getByTestId("sidebar-settings-button")).toBeEnabled();
    });
  });

  it("keeps /?dev=1&logs=1 deep link landing on inbox with devMode and expanded DebugLogConsole", async () => {
    window.history.replaceState({}, "", "/?dev=1&logs=1");
    stubApi();

    render(<App enableSse={false} />);
    expect(await screen.findByTestId("nav-inbox")).toHaveAttribute("aria-current", "page");
    const consoleEl = await screen.findByTestId("debug-log-console");
    expect(consoleEl).toHaveAttribute("data-open", "true");
    expect(screen.getByTestId("sidebar-dev-badge")).toHaveTextContent("DEV");
  });

  it("auto-closes SettingsDialog if URL switches to /ledger?tab=governance", async () => {
    const user = userEvent.setup();
    stubApi();

    render(<App enableSse={false} />);
    await screen.findByTestId("personal-home");

    await user.click(screen.getByTestId("sidebar-settings-button"));
    expect(await screen.findByTestId("settings-dialog")).toBeInTheDocument();

    window.history.pushState({}, "", "/ledger?tab=governance");
    act(() => {
      window.dispatchEvent(new PopStateEvent("popstate"));
    });

    await waitFor(() => {
      expect(screen.queryByTestId("settings-dialog")).not.toBeInTheDocument();
    });
    expect(screen.getByTestId("nav-ledger")).toHaveAttribute("aria-current", "page");
  });

  it("gates 작동 기록 in sidebar (below 소식), shortcut 2, and CommandPalette behind devMode, and redirects /traces to / when disabling devMode", async () => {
    const user = userEvent.setup();
    stubApi();

    render(<App enableSse={false} />);
    await screen.findByTestId("personal-home");

    const sidebar = screen.getByRole("complementary", { name: "주요 메뉴" });

    // Shortcut '2' does nothing when devMode === false
    fireEvent.keyDown(window, { key: "2" });
    expect(window.location.pathname).toBe("/");
    expect(screen.queryByTestId("trace-context-view")).not.toBeInTheDocument();

    // Enable devMode in SettingsDialog -> 개발자
    await user.click(screen.getByTestId("sidebar-settings-button"));
    const dialog = await screen.findByTestId("settings-dialog");
    await user.click(within(dialog).getByTestId("settings-tab-developer"));
    await user.click(within(dialog).getByTestId("dev-mode-toggle"));
    await user.click(within(dialog).getByRole("button", { name: "설정 닫기" }));

    // 작동 기록 now appears at the bottom of the nav list BELOW 소식
    const navButtons = Array.from(sidebar.querySelectorAll("nav button"));
    expect(navButtons.map((b) => b.getAttribute("data-testid"))).toEqual([
      "nav-home",
      "nav-inbox",
      "nav-ledger",
      "nav-storage",
      "nav-insights",
      "nav-traces",
    ]);

    // CommandPalette now exposes 작동 기록
    await user.click(screen.getByRole("button", { name: "검색 열기" }));
    const palette = await screen.findByTestId("command-palette");
    expect(within(palette).getByTestId("palette-cmd-traces")).toHaveTextContent("작동 기록");
    await user.keyboard("{Escape}");

    // Shortcut '2' now navigates to /traces
    fireEvent.keyDown(window, { key: "2" });
    expect(await screen.findByTestId("trace-context-view")).toBeInTheDocument();
    expect(window.location.pathname).toBe("/traces");

    // Turning devMode OFF while on /traces redirects cleanly to / (홈)
    await user.click(screen.getByTestId("sidebar-settings-button"));
    const dialog2 = await screen.findByTestId("settings-dialog");
    await user.click(within(dialog2).getByTestId("settings-tab-developer"));
    await user.click(within(dialog2).getByTestId("dev-mode-toggle"));

    await waitFor(() => {
      expect(window.location.pathname).toBe("/");
      expect(screen.getByTestId("personal-home")).toBeInTheDocument();
    });
    expect(within(sidebar).queryByTestId("nav-traces")).not.toBeInTheDocument();
  });

  it("still mounts TraceContextView on direct /traces URL even when devMode === false", async () => {
    window.history.replaceState({}, "", "/traces");
    stubApi();

    render(<App enableSse={false} />);
    expect(await screen.findByTestId("trace-context-view")).toBeInTheDocument();
    expect(screen.queryByTestId("nav-traces")).not.toBeInTheDocument();
  });

  it("hides paused capture controls and preserves the saved preference on notification changes", async () => {
    const user = userEvent.setup();
    let stewardConfig = {
      enabled: true,
      sample_interval_minutes: 30,
      volume_interval_minutes: 15,
      daily_notification_cap: 3,
      sensitivity_preset: "normal" as const,
      quiet_hours: "23:00-08:00",
      cooldown_hours: 24,
      inactive_cache_days: 30,
      proactive_screenshot_care: true,
      trash_sentinel_enabled: true,
      trash_sentinel_watch_trash: false,
    };

    const { calls } = stubApi({
      "steward/settings": ({ method, body }: { method: string; body?: Record<string, unknown> }) => {
        if (method === "PUT" && body) {
          stewardConfig = { ...stewardConfig, ...body };
        }
        return stewardConfig;
      },
    });

    render(<App enableSse={false} />);
    await screen.findByTestId("personal-home");

    // Open Settings -> 내 Mac 관리
    await user.click(screen.getByTestId("sidebar-settings-button"));
    const dialog = await screen.findByTestId("settings-dialog");
    await user.click(within(dialog).getByTestId("settings-tab-care"));

    expect(within(dialog).queryByTestId("care-proactive-screenshot-section")).toBeNull();

    // Switch to 알림 설정 (StewardSettingsPanel), change cap and save
    await user.click(within(dialog).getByTestId("settings-tab-notifications"));
    const capSelect = await within(dialog).findByLabelText("하루 최대 알림 수");
    await user.selectOptions(capSelect, "5");
    await user.click(within(dialog).getByRole("button", { name: "설정 저장" }));

    await waitFor(() => {
      const putCalls = calls.filter((c) => c.method === "PUT" && c.path === "steward/settings");
      expect(putCalls).toHaveLength(1);
      const lastBody = putCalls[putCalls.length - 1].body as Record<string, unknown>;
      expect(lastBody.daily_notification_cap).toBe(5);
      expect(lastBody).not.toHaveProperty("proactive_screenshot_care");
    });
    expect(stewardConfig.proactive_screenshot_care).toBe(true);
  });

  function welcomeFixture({ denyNotifications = false, diskSettingsOpen = true } = {}) {
    let config = {
      enabled: true, trash_sentinel_enabled: true, trash_sentinel_watch_trash: false,
      mac_notifications_enabled: false, mac_notification_topics: ["low"],
    };
    let readable = false;
    let allowed = false;
    const native = vi.fn(async ({ op }: { op: string }) => {
      if (op === "ready") return { version: 0, activeId: "", threads: [] };
      if (op === "openDiskSettings") return diskSettingsOpen;
      if (op === "requestNotifications") allowed = !denyNotifications;
      if (op === "notificationStatus" || op === "requestNotifications") {
        return denyNotifications ? "denied" : allowed ? "allowed" : "undecided";
      }
      return true;
    });
    vi.stubGlobal("webkit", { messageHandlers: { dahriConversation: { postMessage: native } } });
    const { calls } = stubApi({
      "steward/settings": ({ method, body }: { method: string; body?: object }) => {
        if (method === "PUT") config = { ...config, ...body };
        return config;
      },
      "steward/trash-access": () => readable,
    });
    window.history.replaceState({}, "", "/?setup=welcome");
    return { native, calls, grant: () => { readable = true; } };
  }

  it("allows skipping the welcome without permissions, probes or settings writes", async () => {
    const user = userEvent.setup();
    const { native, calls } = welcomeFixture();
    render(<App enableSse={false} />);
    const dialog = within(await screen.findByTestId("welcome-dialog"));
    expect(dialog.getAllByText("사용 가능")).toHaveLength(2);
    await waitFor(() => expect(dialog.getByText("설정하기")).toBeEnabled());
    await user.click(dialog.getByText("따리 시작하기"));
    expect(native).toHaveBeenCalledWith({ op: "finishWelcome" });
    expect(native).not.toHaveBeenCalledWith({ op: "requestNotifications" });
    expect(native).not.toHaveBeenCalledWith({ op: "openDiskSettings" });
    expect(calls.some(c => c.path === "steward/trash-access" || c.method === "PUT")).toBe(false);
    expect(screen.queryByTestId("welcome-dialog")).toBeNull();
    expect(window.location.search).toBe("");
    expect(screen.getByTestId("personal-home")).toBeVisible();
  });

  it("returns to welcome after Trash opt-in, verifies real access, and never reopens Settings automatically", async () => {
    const user = userEvent.setup();
    const { native, calls, grant } = welcomeFixture();
    const first = render(<App enableSse={false} />);
    const dialog = within(await screen.findByTestId("welcome-dialog"));
    await waitFor(() => expect(dialog.getByText("설정하기")).toBeEnabled());
    await user.click(dialog.getByText("설정하기"));
    await waitFor(() => expect(native).toHaveBeenCalledWith({ op: "openDiskSettings" }));
    expect(calls.filter(c => c.method === "PUT").map(c => c.body)).toEqual([{ trash_sentinel_watch_trash: true }]);
    expect(native).not.toHaveBeenCalledWith({ op: "finishWelcome" });
    expect(native).not.toHaveBeenCalledWith({ op: "requestNotifications" });
    first.unmount();
    native.mockClear();
    render(<App enableSse={false} />);
    const resumed = within(await screen.findByTestId("welcome-dialog"));
    expect(await resumed.findByText("설정 열기")).toBeVisible();
    expect(native).not.toHaveBeenCalledWith({ op: "openDiskSettings" });
    grant();
    fireEvent(window, new Event("dahri-trash-access"));
    expect(await resumed.findByText("접근 가능")).toBeVisible();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByTestId("welcome-dialog")).toBeNull());
    expect(native).toHaveBeenCalledWith({ op: "finishWelcome" });
  });

  it("chooses Mac notifications independently and preserves existing topics in welcome", async () => {
    const user = userEvent.setup();
    const { native, calls } = welcomeFixture();
    render(<App enableSse={false} />);
    const dialog = within(await screen.findByTestId("welcome-dialog"));
    await waitFor(() => expect(dialog.getByText("알림 받기")).toBeEnabled());
    await user.click(dialog.getByText("알림 받기"));
    expect(await dialog.findByText("알림 켜짐")).toBeVisible();
    expect(native).toHaveBeenCalledWith({ op: "requestNotifications" });
    expect(calls.filter(c => c.method === "PUT").map(c => c.body)).toEqual([{ mac_notifications_enabled: true }]);
    expect(calls.some(c => c.path === "steward/trash-access")).toBe(false);
  });

  it("clears the manual welcome instructions when a later Trash check succeeds", async () => {
    const user = userEvent.setup();
    const { grant } = welcomeFixture({ diskSettingsOpen: false });
    render(<App enableSse={false} />);
    const dialog = within(await screen.findByTestId("welcome-dialog"));
    await waitFor(() => expect(dialog.getByText("설정하기")).toBeEnabled());
    await user.click(dialog.getByText("설정하기"));
    expect(await dialog.findByText(/Dahri를 켜세요/)).toBeVisible();
    grant();
    fireEvent(window, new Event("focus"));
    expect(await dialog.findByText("접근 가능")).toBeVisible();
    expect(dialog.queryByText(/Dahri를 켜세요/)).toBeNull();
  });

  it("leaves denied notifications alone in welcome", async () => {
    const { native, calls } = welcomeFixture({ denyNotifications: true });
    render(<App enableSse={false} />);
    const dialog = within(await screen.findByTestId("welcome-dialog"));
    await waitFor(() => expect(dialog.getByText("설정하기")).toBeEnabled());
    expect(dialog.queryByRole("button", { name: /알림 받기|설정 열기/ })).toBeNull();
    expect(dialog.getByText("알림 꺼짐")).toBeVisible();
    expect(native).not.toHaveBeenCalledWith({ op: "requestNotifications" });
    expect(calls.some(c => c.method === "PUT")).toBe(false);
  });

  it.each(["/insights?id=storage-alert", "/storage?tab=apps"])(
    "dismisses the resumed Trash settings when a notification opens %s",
    async (path) => {
      stubApi({
        "steward/settings": { enabled: true, trash_sentinel_enabled: true, trash_sentinel_watch_trash: true },
        "steward/trash-access": true,
      });
      window.history.replaceState({}, "", "/?setup=trash");
      render(<App enableSse={false} />);
      expect(await screen.findByText("휴지통 접근 가능")).toBeVisible();
      act(() => {
        window.history.pushState({}, "", path);
        window.dispatchEvent(new PopStateEvent("popstate"));
      });
      expect(screen.queryByTestId("settings-dialog")).toBeNull();
      expect(window.location.pathname + window.location.search).toBe(path);
      expect(screen.getByTestId(path.startsWith("/insights") ? "nav-insights" : "nav-storage"))
        .toHaveAttribute("aria-current", "page");
    },
  );

  it("resumes at Trash once and rechecks effective access without opening Settings or changing preferences", async () => {
    const user = userEvent.setup();
    const native = vi.fn(async ({ op }: { op: string }) =>
      op === "ready" ? { version: 0, activeId: "", threads: [] } : true);
    vi.stubGlobal("webkit", { messageHandlers: { dahriConversation: { postMessage: native } } });
    let readable = false;
    const { calls } = stubApi({
      "steward/settings": { enabled: true, trash_sentinel_enabled: true, trash_sentinel_watch_trash: true },
      "steward/trash-access": () => readable,
    });
    window.history.replaceState({}, "", "/?setup=trash");
    const first = render(<App enableSse={false} />);
    const open = await screen.findByRole("button", { name: "시스템 설정 열기" });
    expect(screen.getByTestId("settings-tab-care")).toHaveAttribute("aria-selected", "true");
    expect(native).not.toHaveBeenCalledWith({ op: "openDiskSettings" });
    await user.click(open);
    expect(native).toHaveBeenCalledWith({ op: "openDiskSettings" });
    fireEvent(window, new Event("focus"));
    expect(screen.queryByText("휴지통 접근 가능")).toBeNull();
    readable = true;
    fireEvent(window, new Event("dahri-trash-access"));
    expect(await screen.findByText("휴지통 접근 가능")).toBeVisible();
    expect(screen.queryByText("시스템 설정 열기")).toBeNull();
    first.unmount();

    native.mockClear();
    window.history.replaceState({}, "", "/?setup=trash");
    render(<App enableSse={false} />);
    expect(await screen.findByText("휴지통 접근 가능")).toBeVisible();
    expect(native).not.toHaveBeenCalledWith({ op: "openDiskSettings" });
    expect(calls.some(c => c.path === "steward/settings" && c.method === "PUT")).toBe(false);
    await user.keyboard("{Escape}");
    expect(window.location.search).toBe("");
  });

  it("keeps Trash opt-in and uncertain results separate from a permission denial", async () => {
    const user = userEvent.setup();
    window.history.replaceState({}, "", "/?setup=trash");
    const { calls } = stubApi({
      "steward/trash-access": Response.json(null),
      "steward/settings": { enabled: true, trash_sentinel_enabled: true, trash_sentinel_watch_trash: false },
    });
    const first = render(<App enableSse={false} />);
    await waitFor(() => expect(screen.getByRole("switch", { name: "휴지통도 확인" })).toBeEnabled());
    expect(calls.some(c => c.path === "steward/trash-access")).toBe(false);
    first.unmount();
    let readable = false;
    stubApi({
      "steward/settings": { enabled: true, trash_sentinel_enabled: true, trash_sentinel_watch_trash: true },
      "steward/trash-access": () => readable ? true : Response.json(null),
    });
    render(<App enableSse={false} />);
    expect(await screen.findByText("접근 상태를 확인하지 못했습니다.")).toBeVisible();
    expect(screen.queryByText(/개인정보 보호 및 보안/)).toBeNull();
    readable = true;
    await user.click(screen.getByRole("button", { name: "다시 확인" }));
    expect(await screen.findByText("휴지통 접근 가능")).toBeVisible();
  });

  it("exposes Trash Sentinel toggles (enabled default ON, watch_trash default OFF) in 내 Mac 관리", async () => {
    const user = userEvent.setup();
    let stewardConfig = {
      enabled: true,
      sample_interval_minutes: 30,
      volume_interval_minutes: 15,
      daily_notification_cap: 3,
      sensitivity_preset: "normal" as const,
      quiet_hours: "23:00-08:00",
      cooldown_hours: 24,
      inactive_cache_days: 30,
      proactive_screenshot_care: false,
      trash_sentinel_enabled: true,
      trash_sentinel_watch_trash: false,
    };

    stubApi({
      "steward/settings": ({ method, body }: { method: string; body?: Record<string, unknown> }) => {
        if (method === "PUT" && body) {
          stewardConfig = { ...stewardConfig, ...body };
        }
        return stewardConfig;
      },
    });

    render(<App enableSse={false} />);
    await screen.findByTestId("personal-home");

    await user.click(screen.getByTestId("sidebar-settings-button"));
    const dialog = await screen.findByTestId("settings-dialog");
    await user.click(within(dialog).getByTestId("settings-tab-care"));

    const enabledToggle = await within(dialog).findByTestId("settings-trash-sentinel-enabled-switch");
    const watchTrashToggle = await within(dialog).findByTestId("settings-trash-sentinel-watch-trash-switch");

    expect(enabledToggle).toHaveAttribute("aria-checked", "true");
    expect(enabledToggle).toHaveTextContent("켬");
    expect(within(dialog).getByTestId("care-trash-sentinel-enabled-section")).toHaveTextContent(
      "앱 삭제 후 남은 파일 안내",
    );

    expect(watchTrashToggle).toHaveAttribute("aria-checked", "false");
    expect(watchTrashToggle).toHaveTextContent("끔");
    expect(within(dialog).getByTestId("care-trash-sentinel-watch-trash-section")).toHaveTextContent(
      "휴지통도 확인",
    );
    expect(watchTrashToggle).toHaveAccessibleDescription(/전체 디스크 접근 권한/);

    // Toggle watch_trash ON -> persists true
    await waitFor(() => expect(watchTrashToggle).toBeEnabled());
    await user.click(watchTrashToggle);
    await waitFor(() => {
      expect(watchTrashToggle).toHaveAttribute("aria-checked", "true");
      expect(watchTrashToggle).toHaveTextContent("켬");
    });
    expect(stewardConfig.trash_sentinel_watch_trash).toBe(true);

    // Toggle trash_sentinel_enabled OFF -> disables watch_trash sub-toggle
    await user.click(enabledToggle);
    await waitFor(() => {
      expect(enabledToggle).toHaveAttribute("aria-checked", "false");
      expect(watchTrashToggle).toBeDisabled();
    });
    expect(stewardConfig.trash_sentinel_enabled).toBe(false);
  });
});
