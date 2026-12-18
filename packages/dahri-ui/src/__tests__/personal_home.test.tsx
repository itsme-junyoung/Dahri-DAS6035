import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import type { InboxBatchSummary } from "../lib/types";

function proposal(id: string, isSample = false): InboxBatchSummary {
  return {
    batch_id: id, plan_id: id, run_id: id, status: "AWAITING_APPROVAL", autonomy_tier: "L2",
    is_sandbox: isSample,
    plan: {
      plan_id: id, policy_version: "1.0", routing_pattern: "DIRECT_1TURN",
      autonomy_tier_requested: "L2", actions: [],
    },
    verdict: {
      plan_id: id, decision: "REQUIRE_APPROVAL", effective_autonomy_tier: "L2",
      additional_confirmation_required: false, prechecks: [], denial_codes: [],
    },
  };
}

// Null marks a failed read. Tests can change the next answer before refreshing.
function serve(overrides: Record<string, unknown> = {}) {
  const data: Record<string, unknown> = {
    "conversation/provider": { configured: true, provider: "profile", model: "test:4b", apple: "disabled" },
    inbox: [], ledger: [], traces: [], health: { status: "ok", omlx_ok: true },
    governance: { w1_managed_roots: [], onboarding_completed: true },
    "steward/status": { unread_insight_count: 0 }, scan: { queued_count: 0 },
    ...overrides,
  };
  const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
    const url = new URL(String(input), window.location.href);
    const path = url.pathname.replace("/api/v1/", "");
    const value = await data[path + url.search in data ? path + url.search : path];
    if (value instanceof Response) return value.clone();
    return value === null
      ? new Response("Unavailable", { status: 503 })
      : Response.json(value ?? []);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { data, fetchMock };
}

const installed = {
  profile_id: "compact-qwen-4b-q4", chat_model: "test:4b", is_active: true,
  backend: "ollama_local", base_url: "http://localhost:11434", reachable: true,
  chat_model_ready: true, embed_model_ready: false,
};

function modelStatus(model = installed) {
  return {
    active_profile: model.profile_id, active_model: model.chat_model, active_chat_model_ready: model.chat_model_ready,
    active_embed_model_ready: false, recommended_model: "unreleased:4b", profiles: [model],
  };
}

async function homeButton(name: string) {
  return within(await screen.findByTestId("personal-home")).findByRole("button", { name });
}

describe("따리 홈", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/");
  });
  afterEach(() => vi.unstubAllGlobals());

  it("previews only the chosen files beside the chat and keeps the draft without approving", async () => {
    const user = userEvent.setup();
    const { data, fetchMock } = serve({
      governance: { onboarding_completed: true, w1_managed_roots: [
        { path: "/notes", exists: true }, { path: "/photos", exists: true },
      ] },
      "scan/candidates": ["class.txt", "other.txt"],
      scan: { plan_id: "direct", queued_count: 1 },
    });
    render(<App enableSse={false} />);
    const input = await screen.findByRole("textbox", { name: "따리에게 부탁하기" });
    await user.type(input, "파일 직접 정리해 줘{Enter}");
    const folder = await screen.findByLabelText("정리할 폴더");
    await user.selectOptions(folder, "/photos");
    await user.click(await screen.findByLabelText("other.txt"));
    await user.selectOptions(folder, "/notes");
    expect(await homeButton("파일을 골라 주세요")).toBeDisabled();
    await user.type(input, "이어서 물어볼 내용");
    await user.click(await screen.findByLabelText("class.txt"));
    const batch = proposal("direct");
    data.inbox = [{ ...batch, plan: { ...batch.plan, actions: [
      { action_id: "a", op: "move_rename", source_path: "/notes/class.txt", destination_root_id: "courses",
        intended_path: "/공유/과제/겨울/강의.txt", relative_subpath: "겨울", new_basename: "강의.txt", finder_tags: [] },
    ] } }];
    await user.click(await homeButton("1개 미리보기"));
    expect(await screen.findByText("이동할 위치 · /공유/과제/겨울/강의.txt")).toBeVisible();
    const prepare = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/conversation/prepare"));
    expect(prepare).toHaveLength(1);
    expect(prepare[0][1]?.body).toBeUndefined();
    const posts = fetchMock.mock.calls.filter(([url, init]) => init?.method === "POST" && !String(url).endsWith("/prepare"));
    expect(posts.map(([url]) => url)).toEqual(["/api/v1/scan/candidates", "/api/v1/scan/candidates", "/api/v1/scan"]);
    expect(JSON.parse(String(posts[2][1]?.body))).toEqual({ paths: ["/notes/class.txt"] });
    await user.click(await homeButton("직접 정리 닫기"));
    expect(input).toHaveValue("이어서 물어볼 내용");
    await user.click(await homeButton("파일 직접 정리"));
    expect(await screen.findByLabelText("정리할 폴더")).toHaveValue("");
  });

  it("opens search without offering a proposal when only file contents were indexed", async () => {
    const user = userEvent.setup();
    serve({
      governance: { onboarding_completed: true, w1_managed_roots: [{ path: "/notes", exists: true }] },
      "scan/candidates": ["class.txt", "pending.txt"],
      scan: { status: "INDEXED_ONLY", batch_id: null, indexed_count: 1, queued_count: 0, pending_count: 1 },
    });
    render(<App enableSse={false} />);
    await user.click(await homeButton("파일 직접 정리"));
    await user.selectOptions(await screen.findByLabelText("정리할 폴더"), "/notes");
    await user.click(await screen.findByLabelText("전체 선택 (2개)"));
    await user.click(await homeButton("2개 미리보기"));
    const panel = within(screen.getByRole("complementary", { name: "직접 정리" }));
    expect(panel.getByRole("status")).toHaveTextContent("파일 1개를 검색할 수 있어요");
    expect(panel.getByText(/파일 1개는 이미 검토 중이에요/)).toBeVisible();
    expect(panel.queryByRole("button", { name: /제안 검토하기|기존 제안 보기/ })).toBeNull();
    await user.click(panel.getByRole("button", { name: "파일 검색하기" }));
    expect(await screen.findByLabelText("검색어 입력")).toBeVisible();
  });

  it("shows a name conflict without offering approval for the blocked files", async () => {
    const user = userEvent.setup();
    serve({
      governance: { onboarding_completed: true, w1_managed_roots: [{ path: "/notes", exists: true }] },
      "scan/candidates": ["class.txt"],
      scan: Response.json({
        code: "E_POLICY_DENIED", message: "Blocked", details: { denial_codes: ["E_POLICY_DENIED", "E_PATH_COLLISION"] },
      }, { status: 403 }),
    });
    render(<App enableSse={false} />);
    await user.click(await homeButton("파일 직접 정리"));
    await user.selectOptions(await screen.findByLabelText("정리할 폴더"), "/notes");
    await user.click(await screen.findByLabelText("class.txt"));
    await user.click(await homeButton("1개 미리보기"));
    expect(await screen.findByRole("alert")).toHaveTextContent("같은 이름");
    expect(screen.queryByText("제안 검토하기")).not.toBeInTheDocument();
  });

  it("opens sample proposals even when news fails, then restores home and inbox through browser history", async () => {
    const { fetchMock } = serve({ inbox: [proposal("sample", true)], "steward/status": null });
    const user = userEvent.setup();
    render(<App enableSse={false} />);

    const review = await homeButton("제안 살펴보기");
    expect(screen.getByTestId("personal-home")).toHaveTextContent(/샘플|연습/);
    await user.click(review);
    expect(await screen.findByTestId("inbox-row-sample")).toBeVisible();
    expect(window.location.pathname).toBe("/inbox");
    expect(fetchMock.mock.calls.every(([, init]) => (init?.method ?? "GET") === "GET")).toBe(true);

    window.history.back();
    expect(await homeButton("제안 살펴보기")).toBeVisible();
    expect(window.location.pathname).toBe("/");
    window.history.forward();
    expect(await screen.findByTestId("inbox-row-sample")).toBeVisible();
  });

  it("distinguishes samples from real proposals in a mixed inbox", async () => {
    serve({ inbox: [proposal("real"), proposal("example", true)] });
    render(<App enableSse={false} />);
    expect(await screen.findByText("정리 제안 1건 · 샘플 1건")).toBeVisible();
  });

  it("discards a cleanup preview when returning home through history", async () => {
    serve({
      "steward/status": { enabled: true, unread_insight_count: 1 },
      "steward/insights": [{
        id: "cache", subject_id: "app:docker", kind: "growth_spike", status: "seen",
        title_ko: "캐시 증가", created_at: "2026-12-11T01:00:00Z", top_children: [],
        recommended_recipe_id: "docker_builder_prune", sparkline_points: [], payload: {},
      }],
      "steward/recipes/docker_builder_prune/preview": null,
    });
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    await user.click(await homeButton("알림 보기"));
    await user.click(await screen.findByRole("button", { name: "정리 미리보기" }));
    expect(await screen.findByRole("dialog")).toBeVisible();
    window.history.back();
    await user.click(screen.getByTestId("sidebar-settings-button"));
    await user.click(await screen.findByTestId("settings-tab-governance"));
    expect(await screen.findByTestId("governance-scope-panel")).toBeVisible();
    expect(screen.getByTestId("settings-dialog")).toBeVisible();
    expect(screen.queryByRole("heading", { name: /정리 미리보기/ })).not.toBeInTheDocument();
  });

  it("waits for the inbox before offering news and gives a pending proposal priority", async () => {
    let finishInbox!: (items: InboxBatchSummary[]) => void;
    const inbox = new Promise<InboxBatchSummary[]>((resolve) => { finishInbox = resolve; });
    serve({ inbox, "steward/status": { unread_insight_count: 1 } });

    // Let every immediate response settle while the inbox is still pending.
    await act(async () => { render(<App enableSse={false} />); });
    const main = within(screen.getByRole("main"));
    expect(main.queryByRole("button")).not.toBeInTheDocument();

    await act(async () => { finishInbox([proposal("report")]); });
    expect(main.getByRole("button", { name: "제안 살펴보기" })).toBeVisible();
    const insightsNav = screen.getByTestId("nav-insights");
    expect(within(insightsNav).getByText("1")).toBeInTheDocument();
    await userEvent.click(insightsNav);
    expect(window.location.pathname).toBe("/insights");
  });

  it("shows confirmed news when the inbox is unavailable", async () => {
    serve({ inbox: null, "steward/status": { unread_insight_count: 2 } });
    render(<App enableSse={false} />);
    await userEvent.click(await homeButton("알림 보기"));
    expect(await screen.findByRole("heading", { name: "저장 공간 알림" })).toBeVisible();
    expect(window.location.pathname).toBe("/insights");
  });

  it("distinguishes searchable files from pending proposals after a folder scan", async () => {
    serve({ scan: { status: "INDEXED_ONLY", indexed_count: 2, queued_count: 0, pending_count: 1 } });
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    await user.click(await homeButton("새 파일 찾기"));
    const toast = await screen.findByTestId("app-toast");
    expect(toast).toHaveTextContent("파일 2개를 검색할 수 있어요");
    expect(toast).toHaveTextContent("1개는 이미 검토 중이에요");
    await user.click(within(toast).getByRole("button", { name: "파일 검색하기" }));
    expect(await screen.findByLabelText("검색어 입력")).toBeVisible();
  });

  it("links a repeated scan back to pending proposals", async () => {
    serve({ inbox: [proposal("pending")], scan: { queued_count: 0, pending_count: 4 } });
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    await user.click(await homeButton("제안 살펴보기"));
    await screen.findByTestId("inbox-row-pending");
    await user.click(screen.getByRole("button", { name: "새 파일 찾기" }));
    expect(await screen.findByText(/파일 4개는 이미 검토/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "검토하기" }));
    expect(await screen.findByTestId("inbox-row-pending")).toBeVisible();
  });

  it("replaces a stale proposal count after a failed refresh and retries the missing data", async () => {
    const { data } = serve({ inbox: [proposal("report")] });
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    await user.click(await homeButton("제안 살펴보기"));
    await screen.findByTestId("inbox-row-report");

    data.inbox = null;
    await user.click(screen.getByRole("button", { name: "새 파일 찾기" }));
    window.history.back();
    const retry = await homeButton("다시 불러오기");
    expect(screen.getByTestId("personal-home")).not.toHaveTextContent("제안 살펴보기");
    data.inbox = [];
    data["steward/status"] = { unread_insight_count: 1 };
    await user.click(retry);
    expect(await homeButton("알림 보기")).toBeVisible();
  });

  it("keeps trailing conditions visible instead of sending a truncated request", async () => {
    const { fetchMock } = serve();
    render(<App enableSse={false} />);
    const input = await screen.findByRole("textbox", { name: "따리에게 부탁하기" });
    const request = "가".repeat(2000) + " 파일 이름은 바꾸지 마";
    fireEvent.change(input, { target: { value: request } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(input).toHaveValue(request);
    expect(screen.getByText(/2,000자를 넘었어요/)).toBeVisible();
    expect(await homeButton("보내기")).toBeDisabled();
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/conversation"))).toBe(false);
  });

  it("waits for explicit download consent while Apple prepares and can cancel into basic mode", async () => {
    const user = userEvent.setup();
    const status = { provider: "apple", apple: "preparing", pack_model: "qwen3.5:4b", pull: null };
    const { fetchMock } = serve({
      governance: { w1_managed_roots: [], onboarding_completed: false },
      "conversation/provider": status,
      "models/pull": { active: true, conversation_pack: true, started_at: "trial", phase: "starting" },
    });
    const posts = (path: string) => fetchMock.mock.calls.filter(([url, init]) =>
      String(url).endsWith("/" + path) && init?.method === "POST").map(([, init]) => JSON.parse(String(init?.body)));
    render(<App enableSse={false} />);
    expect(await screen.findByText(/Apple Intelligence를 준비/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "대화 시작" })).toBeNull();
    await user.click(await homeButton("추가 대화 모델 알아보기"));
    expect(posts("models/pull")).toEqual([]);
    await user.click(await homeButton("약 3.5GB 받기"));
    expect(posts("models/pull")).toEqual([{ model: "qwen3.5:4b", conversation_pack: true, additional_models: [] }]);
    expect(posts("conversation/provider")).toEqual([]);
    await user.click(await homeButton("내려받기 취소"));
    expect(posts("models/pull/cancel")).toEqual([{ started_at: "trial" }]);
    await user.click(await homeButton("기본 기능으로 시작"));
    expect(posts("conversation/provider")).toEqual([{ provider: "off" }]);
    expect(await homeButton("남은 저장 공간")).toBeVisible();
  });

  it.each([
    [false, "폴더 연결"],
    [true, "새 파일 찾기"],
  ] as const)("offers the next step for an empty inbox (onboarding complete %s)", async (completed, name) => {
    serve({ governance: { w1_managed_roots: [], onboarding_completed: completed } });
    render(<App enableSse={false} />);
    expect(await homeButton(name)).toBeVisible();
  });

  it("offers folder setup and existing models on first use without a runtime or a download", async () => {
    const user = userEvent.setup();
    const { fetchMock } = serve({
      governance: { w1_managed_roots: [], onboarding_completed: false },
      health: { status: "degraded", active_profile: "compact-qwen-4b-q4", chat_model_ready: false },
      "models/status": modelStatus({ ...installed, reachable: false, chat_model_ready: false }),
    });
    render(<App enableSse={false} />);
    expect(await screen.findByText(/대화 모델에 연결할 수 없어요/)).toBeVisible();
    expect(screen.getByTestId("personal-home")).not.toHaveTextContent(/unreleased|터미널|모델 받기|모델 선택/);
    expect(screen.getByText(/이 Mac에서 대화하려면/)).toBeVisible();
    expect(screen.getByText(/파일부터 살펴볼 수 있어요/)).toBeVisible();
    const connection = await homeButton("AI 연결 설정");
    const sample = await homeButton("샘플로 둘러보기");
    expect(connection).toAppearBefore(sample);
    await user.click(connection);
    const dialog = await screen.findByRole("dialog", { name: "설정" });
    expect(within(dialog).getByRole("tab", { name: "AI 모델", selected: true })).toBeVisible();
    expect(within(dialog).getByRole("button", { name: "시작 가이드 열기" })).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "설정 닫기" }));
    await user.click(await homeButton("폴더 연결"));
    expect(await screen.findByRole("tab", { name: "폴더 · 보호", selected: true })).toBeVisible();
    expect(fetchMock.mock.calls.every(([, init]) => (init?.method ?? "GET") === "GET")).toBe(true);
  });

  it("checks chat only on request, keeps the draft and opens a folder while retrying", async () => {
    const user = userEvent.setup();
    let finish!: (reply: unknown) => void;
    const { fetchMock, data } = serve({
      governance: { w1_managed_roots: [{ path: "/notes", exists: true }], onboarding_completed: false },
      health: { status: "ok", active_profile: installed.profile_id, active_model: installed.chat_model, chat_model_ready: true },
      "models/status": modelStatus(),
      "models/verify": { ...installed, capability: "chat", verified: false },
      "scan/candidates": ["lecture.txt"],
    });
    render(<App enableSse={false} />);
    const check = await homeButton("대화 응답 확인");
    expect(screen.getByText(/대화 모델이 설치되어 있어요/)).toBeVisible();
    const input = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await user.type(input, "수업 자료 찾아 줘");
    const posts = () => fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")
      .map(([url, init]) => [url, JSON.parse(String(init?.body))]);
    expect(posts()).toEqual([]);
    await user.click(check);
    expect(await screen.findByText(/응답을 확인하지 못했어요/)).toBeVisible();

    data["models/verify"] = new Promise(resolve => { finish = resolve; });
    await user.click(await homeButton("다시 확인"));
    expect(await homeButton("응답 확인 중…")).toBeDisabled();
    await user.click(await homeButton("폴더 선택"));
    const folder = await screen.findByLabelText("정리할 폴더");
    expect(posts()).toHaveLength(2);
    await user.selectOptions(folder, "/notes");
    await user.click(await screen.findByLabelText("lecture.txt"));
    await act(async () => finish({ ...installed, capability: "chat", verified: true }));
    expect(await screen.findByText(/대화 모델의 응답을 확인했어요/)).toBeVisible();
    expect(screen.getByLabelText("lecture.txt")).toBeChecked();
    expect(input).toHaveValue("수업 자료 찾아 줘");
    const verify = ["/api/v1/models/verify", { profile_id: installed.profile_id, capability: "chat" }];
    expect(posts()).toEqual([verify, verify, ["/api/v1/scan/candidates", { roots: ["/notes"] }]]);
    await user.click(await homeButton("AI 연결 설정"));
    const dialog = await screen.findByRole("dialog", { name: "설정" });
    expect(within(dialog).getByRole("tab", { name: "AI 모델", selected: true })).toBeVisible();
    expect(within(dialog).getByRole("button", { name: "시작 가이드 열기" })).toBeVisible();
  });

  it("ignores an earlier check and a reply from another connection with the same model tag", async () => {
    const user = userEvent.setup();
    let first!: (reply: unknown) => void;
    let second!: (reply: unknown) => void;
    const { data } = serve({
      governance: { w1_managed_roots: [], onboarding_completed: false },
      "models/status": modelStatus(),
      "models/verify": new Promise(resolve => { first = resolve; }),
    });
    render(<App enableSse={false} />);
    await user.click(await homeButton("대화 응답 확인"));
    await user.click(await homeButton("AI 연결 설정"));
    data["models/status"] = modelStatus({ ...installed, base_url: "http://localhost:12500" });
    await user.click(await screen.findByRole("button", { name: "설정 닫기" }));
    data["models/verify"] = new Promise(resolve => { second = resolve; });
    await user.click(await homeButton("대화 응답 확인"));
    const oldResult = { ...installed, capability: "chat", verified: true };
    await act(async () => first(oldResult));
    expect(await homeButton("응답 확인 중…")).toBeDisabled();
    await act(async () => second(oldResult));
    expect(await screen.findByText(/응답을 확인하지 못했어요/)).toBeVisible();
    expect(screen.queryByText(/대화 모델의 응답을 확인했어요/)).toBeNull();
  });

  it("lets a returning user scan and review the result while unrelated reads are pending", async () => {
    const delayed = new Promise<never>(() => {});
    const { data } = serve({ ledger: delayed, health: delayed });
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    const scan = await homeButton("새 파일 찾기");
    data.scan = { queued_count: 1 };
    let finishScanRead!: (items: InboxBatchSummary[]) => void;
    data.inbox = new Promise<InboxBatchSummary[]>((resolve) => { finishScanRead = resolve; });
    await user.click(scan);
    await screen.findByTestId("app-toast");
    expect(screen.queryByRole("button", { name: "새 파일 찾기" })).not.toBeInTheDocument();
    await act(async () => { finishScanRead([proposal("new")]); });
    const review = await homeButton("제안 살펴보기");
    expect(review).toBeEnabled();
    await user.click(review);
    expect(await screen.findByTestId("inbox-row-new")).toBeVisible();
  });

  it("opens the default ledger tab from the home shortcut after visiting settings", async () => {
    serve();
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    const settings = screen.getByTestId("sidebar-settings-button");
    settings.focus();
    await user.keyboard("{Enter}");
    await user.click(await screen.findByTestId("settings-tab-governance"));
    expect(await screen.findByTestId("governance-scope-panel")).toBeVisible();
    await user.keyboard("{Escape}");
    expect(settings).toHaveFocus();
    await user.click(screen.getByTestId("nav-home"));
    await screen.findByTestId("personal-home");
    await user.keyboard("3");
    expect(await screen.findByRole("tab", { name: "전체", selected: true })).toBeVisible();
    expect(window.location.pathname + window.location.search).toBe("/ledger");
  });

  it("closes the model guide when a returning user opens the ordinary inbox", async () => {
    window.history.replaceState({}, "", "/?setup=models");
    serve({ inbox: [proposal("report")], "models/status": null });
    render(<App enableSse={false} />);
    expect(await screen.findByTestId("first-run-onboarding")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "정리할 파일" }));
    expect(await screen.findByTestId("inbox-row-report")).toBeVisible();
    expect(screen.queryByTestId("first-run-onboarding")).not.toBeInTheDocument();
    expect(window.location.pathname + window.location.search).toBe("/inbox");
  });

  it.each(["plan_id", "plan"])("opens the requested proposal from a legacy %s link", async (key) => {
    window.history.replaceState({}, "", `/?${key}=older`);
    serve({ inbox: [proposal("newest"), proposal("older")] });
    render(<App enableSse={false} />);
    const row = await screen.findByTestId("inbox-row-older");
    await waitFor(() => expect(row).toHaveAttribute("aria-selected", "true"));

    await userEvent.click(screen.getByRole("button", { name: "홈" }));
    await userEvent.click(await homeButton("제안 살펴보기"));
    expect(await screen.findByTestId("inbox-row-newest")).toHaveAttribute("aria-selected", "true");
  });

  it("shows at most three distinct requests before search and history, without opening a notification", async () => {
    const growth = { id: "first", subject_id: "docs", subject_label_ko: "문서", kind: "growth_spike",
      severity: "info", status: "new", payload: {}, window_label_ko: "1시간 기준", delta_bytes: 1024 ** 3,
      measurement_status: "partial", created_at: "2026-12-13T02:31:00Z", sparkline_points: [] };
    const { fetchMock, data } = serve({
      "steward/status": { unread_insight_count: 5 },
      "steward/insights": [{ ...growth, id: "sample", is_synthetic: true },
        { ...growth, id: "later", status: "snoozed" }, growth, { ...growth, id: "dup" },
        { ...growth, id: "downloads", subject_id: "download", subject_label_ko: "다운로드", delta_bytes: 2 * 1024 ** 3 },
        { ...growth, id: "screen", kind: "personal_suggestion", payload: { personal_topic: "screenshots_pending" } },
        { ...growth, id: "overflow", subject_id: "archive" }],
      "steward/insights?id=first": null,
    });
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    const requests = within(await screen.findByRole("group", { name: "바로 부탁하기" }));
    expect(requests.getAllByRole("button")).toHaveLength(5);
    expect(requests.getByText(/2.0 GB/)).toBeVisible();
    expect(requests.getByText("정리할 스크린샷 보여 줘")).toBeVisible();
    expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "POST" || String(url).includes("?id="))).toBe(false);
    const draft = () => screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await user.type(draft(), "초안");
    await user.click(requests.getAllByRole("button")[0]);
    expect(await screen.findByText(/최신 자료를/)).toBeVisible();
    expect(screen.queryByRole("complementary", { name: "저장 공간 변화" })).toBeNull();
    data["steward/insights?id=first"] = [growth];
    await user.click(await homeButton("다시 확인"));
    const panel = within(await screen.findByRole("complementary", { name: "저장 공간 변화" }));
    expect(panel.getByText("+1.0 GB")).toBeVisible();
    expect(panel.getByText(/일부만 측정/)).toBeVisible();
    expect(window.location.pathname).toBe("/");
    await user.keyboard("{Escape}");
    expect(draft()).toHaveValue("초안");
    await user.click(await homeButton("파일 찾아 줘"));
    expect(await screen.findByRole("dialog")).toBeVisible();
    await user.keyboard("{Escape}");
    await user.click(await homeButton("최근 정리 내역 보여 줘"));
    expect(window.location.pathname + window.location.search).toBe("/ledger?tab=history");
  });

  it("opens last-open evidence on request and restores the snoozed tab and draft", async () => {
    const insight = { id: "last", kind: "personal_suggestion", payload: { personal_topic: "screenshots_last_open" },
      status: "snoozed", title_ko: "스크린샷 한 장", created_at: "2026-12-11T01:00:00Z" };
    const { fetchMock } = serve({
      "steward/insights": [insight],
      "steward/insights/last/review": { items: [{ key: "photo", label: "자료.png", evidence_ko: "11월 2일에 열었습니다." }] },
    });
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    await user.type(await screen.findByRole("textbox", { name: "따리에게 부탁하기" }), "쓰던 말");
    await user.click(screen.getByTestId("nav-insights"));
    await user.click(await screen.findByRole("tab", { name: "보류 중" }));
    await user.click(await screen.findByRole("button", { name: "스크린샷 보기" }));
    const panel = within(await screen.findByRole("complementary", { name: "마지막으로 연 기록" }));
    expect(panel.getByText("11월 2일에 열었습니다.")).toBeVisible();
    expect(panel.getByRole("button", { name: "자료.png Finder에서 보기" })).toBeEnabled();
    expect(panel.queryByRole("img")).toBeNull();
    await user.click(panel.getByRole("button", { name: "상세 닫기" }));
    expect(screen.getByRole("textbox", { name: "따리에게 부탁하기" })).toHaveValue("쓰던 말");
    expect(fetchMock.mock.calls.some(([url, init]) =>
      init?.method === "POST" && !(String(url).endsWith("/conversation/prepare") && !init?.body))).toBe(false);
  });

  it("changes only the preview destination of the selected photos and refuses ambiguous names", async () => {
    const prefix = "steward/insights/photos";
    const items = ["a", "b"].map(key => ({ key, file_id: key, label: key + ".png", eligible: true }));
    const insight = { id: "photos", kind: "personal_suggestion", status: "new", severity: "info",
      payload: { personal_topic: "screenshots_pending" }, created_at: "2026-12-13T01:00:00Z" };
    const { fetchMock, data } = serve({
      governance: { onboarding_completed: true, canonical_destinations: {
        courses: "/자료/Courses", projects: "/자료/공유", archive: "/보관/공유",
      } },
      "steward/status": { unread_insight_count: 1 },
      "steward/insights": [insight],
      [prefix + "/review"]: { items },
      [prefix + "/selection/preview"]: { batch_id: "batch", preview_token: "first",
        items: [{ key: "a", source: "/a.png", target: "/자료/공유/a.png", tags: [] }] },
    });
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    await user.click(await homeButton("정리할 스크린샷 보여 줘"));
    await user.click(await homeButton("b.png 선택"));
    await waitFor(() => expect(screen.getByRole("button", { name: "1장 옮기기" })).toBeEnabled());
    const input = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    const previews = () => fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/selection/preview"));
    const before = previews().length;
    await user.type(input, "이번엔 공유로{Enter}");
    expect(await screen.findByText(/폴더 목록에서/)).toBeVisible();
    expect(previews()).toHaveLength(before);
    await user.clear(input);
    let finish!: (body: unknown) => void;
    data[prefix + "/selection/preview"] = new Promise(resolve => { finish = resolve; });
    await user.type(input, "이번엔 수업 자료로{Enter}");
    expect(screen.getByTestId("personal-home").querySelector('[data-mascot-state="munching"]')).toBeNull();
    expect(screen.getByRole("button", { name: "1장 옮기기" })).toBeDisabled();
    expect(screen.getByRole("combobox", { name: "옮길 곳" })).toHaveValue("courses");
    expect(JSON.parse(String(previews().at(-1)?.[1]?.body))).toEqual({ item_keys: ["a"], displayed_keys: ["a", "b"], destination_root_id: "courses" });
    await act(async () => finish({ batch_id: "new", preview_token: "second",
      items: [{ key: "a", source: "/a.png", target: "/자료/Courses/a.png", tags: [] }] }));
    expect(screen.getByRole("button", { name: "1장 옮기기" })).toBeEnabled();
    const keep = screen.getByRole("checkbox", { name: "원래 이름 유지" });
    data[prefix + "/selection/preview"] = { batch_id: "wrong", preview_token: "stale",
      items: [{ key: "a", source: "/a.png", target: "/자료/Courses/new.png", tags: [] }] };
    await user.click(keep);
    expect(await screen.findByText(/선택한 사진과 미리보기가 달라요/)).toBeVisible();
    expect(await homeButton("1장 옮기기")).toBeDisabled();
    await user.click(keep);
    data[prefix + "/selection/preview"] = { batch_id: "kept", preview_token: "current",
      items: [{ key: "a", source: "/a.png", target: "/자료/Courses/a.png", tags: [] }] };
    await user.click(keep);
    expect(await screen.findByRole("list", { name: "옮길 파일 이름과 태그" })).toHaveTextContent("a.png");
    data[prefix + "/action"] = new Promise(resolve => { finish = resolve; });
    await user.click(await homeButton("하루 미루기"));
    expect(await homeButton("1장 옮기기")).toBeDisabled();
    expect(screen.getByTestId("personal-home").querySelector('[data-mascot-state="munching"]')).toBeNull();
    expect(screen.queryByText(/옮기는 중|정리 결과를 확인/)).toBeNull();
    await act(async () => finish({ ...insight, status: "snoozed" }));
    expect(fetchMock.mock.calls.some(([url]) => /\/(commit|conversation)$/.test(String(url)))).toBe(false);
  });

  it("blocks a reordered photo preview and ignores a late choice until the user confirms the new order", async () => {
    const prefix = "steward/insights/photos";
    const items = ["z", "a", "b"].map(key => ({ key, file_id: key, label: key + ".png", eligible: true }));
    let finish!: (answer: unknown) => void;
    const { data, fetchMock } = serve({
      "steward/insights": [{ id: "photos", kind: "personal_suggestion", status: "new", severity: "info",
        payload: { personal_topic: "screenshots_pending" }, created_at: "2026-12-13T01:00:00Z" }],
      [prefix + "/review"]: { items },
      [prefix + "/selection/preview"]: { batch_id: "batch", preview_token: "token",
        items: items.slice(1).map(i => ({ key: i.key, source: "/" + i.label, target: "/to/" + i.label, tags: [] })) },
      conversation: new Promise(resolve => { finish = resolve; }),
    });
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    await user.click(await homeButton("정리할 스크린샷 보여 줘"));
    await user.click(await homeButton("z.png 선택"));
    await waitFor(() => expect(screen.getByRole("button", { name: "2장 옮기기" })).toBeEnabled());
    await user.type(screen.getByRole("textbox", { name: "따리에게 부탁하기" }), "두 번째만{Enter}");
    await homeButton("답변 중지");
    data[prefix + "/review"] = { items: [items[1], items[0], items[2]] };
    await act(async () => { window.dispatchEvent(new PopStateEvent("popstate")); });
    await waitFor(() => expect(screen.getByRole("button", { name: "a.png 선택" })).toHaveTextContent("1번"));
    await act(async () => finish({ kind: "selection", selected_keys: ["a"], text: "늦은 선택" }));
    expect(screen.queryByText("늦은 선택")).toBeNull();
    expect(await homeButton("2장 옮기기")).toBeDisabled();
    expect(await homeButton("z.png 선택")).toHaveAttribute("aria-pressed", "false");
    await user.click(await homeButton("현재 번호 확인"));
    await waitFor(() => expect(screen.getByRole("button", { name: "2장 옮기기" })).toBeEnabled());
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/commit"))).toBe(false);
  });

  it("keeps the first setup draft and distinguishes basic mode from a connection failure", async () => {
    let stream!: EventTarget;
    vi.stubGlobal("EventSource", class extends EventTarget {
      constructor() { super(); stream = this; }
      close() {}
    });
    const user = userEvent.setup();
    const { fetchMock, data } = serve({
      governance: { onboarding_completed: false, w1_managed_roots: [] },
      "conversation/provider": { provider: "apple", apple: "available", configured: false },
      conversation: { kind: "reply", text: "자유 대화는 꺼져 있습니다.", follow_up: "device" },
    });
    render(<App enableSse />);
    const start = await homeButton("대화 시작");
    const input = screen.getByLabelText("따리에게 부탁하기");
    await user.type(input, "쓰던 초안");
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0);
    expect(start).toBeEnabled();
    await user.click(await homeButton("기본 기능으로 시작"));
    await act(async () => stream.dispatchEvent(new MessageEvent("profile_changed", {
      data: JSON.stringify({ event_type: "profile_changed", data: { initial_setup: true, chat_provider: "off" } }),
    })));
    expect(input).toHaveValue("쓰던 초안");
    await user.click(await homeButton("보내기"));
    expect(await screen.findByText("자유 대화는 꺼져 있습니다.")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(await homeButton("메모리부터 보기")).toBeVisible();
    data.conversation = { kind: "unavailable", text: "연결 실패" };
    await user.type(input, "다른 문장{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("연결 실패");
    expect(input).toHaveValue("다른 문장");
    expect(await homeButton("다시 보내기")).toBeVisible();
  });

  it("binds device choices to the last reading and opens only a pending read-only detail", async () => {
    const user = userEvent.setup();
    const reading = { id: "m", metric: "memory", next_step: "apps", pressure: "warn" };
    const { data, fetchMock } = serve({
      conversation: { kind: "reply", text: "주의", follow_up: "memory", reading },
      "care/items/c1": { id: "c1", status: "pending", kind: "project", label: "빌드 캐시",
        reason: "다시 만들 수 있습니다.", details: ["합성 프로젝트"] },
    });
    render(<App enableSse={false} />);
    await user.click(await homeButton("메모리부터 보기"));
    await user.click(await homeButton("앱 사용량 보는 법"));
    expect(screen.getByText(/활성 상태 보기/)).toBeVisible();
    await user.click(await homeButton("왜?"));
    await screen.findAllByText("주의");
    const turns = () => fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/conversation"))
      .map(([, init]) => JSON.parse(String(init?.body)));
    expect(turns().at(-1)).toMatchObject({ message: "왜?", thread_id: "chat:home", reading_id: "m" });
    const disk = { id: "d", metric: "storage", next_step: "detail", proposal_id: "c1" };
    data.conversation = { kind: "reply", text: "후보 한 건", follow_up: "storage", reading: disk };
    await user.click(await homeButton("남은 저장 공간"));
    expect(screen.queryByText("앱 사용량 보는 법")).toBeNull();
    await user.click(await homeButton("자세히 보기"));
    expect(await screen.findByText("합성 프로젝트")).toBeVisible();
    expect(screen.queryByText("응, 비워 줘")).toBeNull();
    const input = screen.getByLabelText("따리에게 부탁하기");
    data.conversation = { kind: "unavailable", text: "초안을 남겼습니다." };
    await user.type(input, "이 제안 설명해 줘{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("초안을 남겼습니다.");
    expect(input).toHaveValue("이 제안 설명해 줘");
    expect(screen.getByText("합성 프로젝트")).toBeVisible();
    await user.clear(input);
    data.conversation = { kind: "reply", text: "측정 실패", follow_up: "storage",
      reading: { id: "next", metric: "storage", next_step: "retry" } };
    await user.click(await homeButton("왜?"));
    expect(await screen.findByText("측정 실패")).toBeVisible();
    expect(turns().at(-1).reading_id).toBe("d");
    expect(screen.queryByText("자세히 보기")).toBeNull();
    expect(screen.queryByText("지금 점검")).toBeNull();
    expect(await homeButton("다시 측정")).toBeVisible();
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")
      .every(([url, init]) => String(url).endsWith("/conversation") ||
        (String(url).endsWith("/conversation/prepare") && !init?.body))).toBe(true);
  });

  it("never replaces a draft or changes threads when an explicit storage check returns late", async () => {
    const user = userEvent.setup();
    let finish!: (reply: unknown) => void;
    const { fetchMock } = serve({
      conversation: { kind: "reply", text: "점검 기록 없음", follow_up: "storage",
        reading: { id: "d", metric: "storage", next_step: "check" } },
      "storage/xray/refresh": new Promise(resolve => { finish = resolve; }),
    });
    render(<App enableSse={false} />);
    await user.click(await homeButton("남은 저장 공간"));
    const check = await homeButton("지금 점검");
    const scans = () => fetchMock.mock.calls.filter(([url]) => String(url).includes("/xray/refresh"));
    expect(scans()).toHaveLength(0);
    await user.click(check);
    expect(scans().map(([url]) => url)).toEqual(["/api/v1/storage/xray/refresh?reading_id=d"]);
    const input = screen.getByLabelText("따리에게 부탁하기");
    await user.type(input, "다음 질문");
    await act(async () => finish({ xray: { scan_status: "complete" }}));
    expect(input).toHaveValue("다음 질문");
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/conversation"))).toHaveLength(1);
  });

  it("keeps the draft and photo preview on unavailable until one manual retry succeeds", async () => {
    const thread = {
      id: "insight:photos", insightId: "photos", title: "사진", draft: " 선택한 사진 설명해 줘 ",
      messages: [{ role: "user", text: "첫 장만" }, { role: "assistant", text: "첫 장을 골랐습니다." }],
      review: true, displayedKeys: ["a", "b"], selectedKeys: ["a"], keepOriginalName: true, destination: "courses",
    };
    const postMessage = vi.fn(async ({ op, state }) => op === "ready"
      ? { version: 1, activeId: thread.id, threads: [thread] } : { ...state, version: state.version + 1 });
    vi.stubGlobal("webkit", { messageHandlers: { dahriConversation: { postMessage } } });
    let finish!: (answer: unknown) => void;
    const { data, fetchMock } = serve({
      governance: { onboarding_completed: true, canonical_destinations: { courses: "/자료/수업" } },
      "steward/insights": [{ id: "photos", kind: "personal_suggestion", status: "seen", severity: "info",
        payload: { personal_topic: "screenshots_pending" }, created_at: "2026-12-13T01:00:00Z" }],
      "steward/insights/photos/review": { items: ["a", "b"].map(key => ({ key, label: key + ".png", eligible: true })) },
      "steward/insights/photos/selection/preview": { batch_id: "batch", preview_token: "token",
        items: [{ key: "a", source: "/a.png", target: "/자료/수업/a.png", tags: [] }] },
      conversation: new Promise(resolve => { finish = resolve; }),
    });
    const calls = (suffix: string) => fetchMock.mock.calls.filter(([url]) => String(url).endsWith(suffix));
    render(<App enableSse={false} />);
    const move = await homeButton("1장 옮기기");
    await waitFor(() => expect(move).toBeEnabled());
    const input = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await userEvent.click(await homeButton("보내기"));
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByTestId("thinking-indicator")).toHaveTextContent("살펴보는 중…");
    expect(move).toBeDisabled();
    const reason = "Mac의 부하가 줄어들 때까지 답변을 미룹니다.";
    await act(async () => finish({ kind: "unavailable", text: reason, hits: [] }));
    expect(input).toHaveValue(thread.draft);
    expect(screen.getByRole("alert")).toHaveTextContent(reason);
    expect(screen.queryByText("AI 모델 설정 열기")).toBeNull();
    expect(move).toBeEnabled();
    expect(await homeButton("b.png 선택")).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByLabelText("원래 이름 유지")).toBeChecked();
    expect(screen.getByRole("combobox", { name: "옮길 곳" })).toHaveValue("courses");
    expect(calls("/conversation")).toHaveLength(1);
    expect(postMessage).toHaveBeenCalledTimes(1);

    data.conversation = { kind: "reply", text: "수업 사진입니다.", hits: [] };
    await userEvent.click(await homeButton("다시 보내기"));
    expect(await screen.findByText("수업 사진입니다.")).toBeVisible();
    expect(screen.getAllByText(thread.draft.trim())).toHaveLength(1);
    expect(screen.queryByText(reason)).toBeNull();
    expect(input).toHaveValue("");
    const body = { message: thread.draft.trim(), thread_id: thread.id, history: thread.messages, insight_id: "photos",
      displayed_keys: ["a", "b"], selected_keys: ["a"], destination: "courses" };
    expect(calls("/conversation").map(([, init]) => JSON.parse(String(init?.body)))).toEqual([body, body]);
    expect(calls("/selection/preview")).toHaveLength(1);
    expect(calls("/commit")).toHaveLength(0);
  });

  it("drops a pending manual retry when the active profile changes", async () => {
    let stream!: EventTarget;
    vi.stubGlobal("EventSource", class extends EventTarget {
      constructor() { super(); stream = this; }
      close() {}
    });
    const { data } = serve({ conversation: { kind: "unavailable", text: "로컬 모델에 연결할 수 없습니다.", hits: [] } });
    render(<App enableSse />);
    const input = await screen.findByRole("textbox", { name: "따리에게 부탁하기" });
    await userEvent.type(input, "이전 요청{Enter}");
    const retry = await homeButton("다시 보내기");
    let finish!: (answer: unknown) => void;
    data.conversation = new Promise(resolve => { finish = resolve; });
    await userEvent.click(retry);
    await homeButton("답변 중지");
    await act(async () => { stream.dispatchEvent(new MessageEvent("profile_changed",
      { data: JSON.stringify({ event_type: "profile_changed", data: {} }) })); });
    await act(async () => finish({ kind: "reply", text: "이전 모델의 답", hits: [] }));
    expect(input).toHaveValue("");
    expect(await homeButton("보내기")).toBeDisabled();
    expect(screen.queryByText(/이전 요청|이전 모델의 답/)).toBeNull();
  });

  it("keeps the unsent draft when a native handoff supersedes a delayed reply", async () => {
    let finish!: (reply: unknown) => void;
    const response = new Promise(resolve => { finish = resolve; });
    const { fetchMock } = serve({ conversation: response });
    const thread = { id: "chat:home", title: "새 대화", draft: "발표 자료 찾아 줘", messages: [], review: false };
    const initial = { version: 7, activeId: thread.id, threads: [thread] };
    const postMessage = vi.fn(async () => initial);
    vi.stubGlobal("webkit", { messageHandlers: { dahriConversation: { postMessage } } });
    render(<App enableSse={false} />);
    const input = () => screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await waitFor(() => expect(input()).toHaveValue(thread.draft));
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0);
    await userEvent.click(await homeButton("보내기"));
    await screen.findByRole("button", { name: "답변 중지" });
    await act(async () => {
      const next = { ...thread, draft: "새로운 질문" };
      window.dispatchEvent(new CustomEvent("dahri-session", { detail: { ...initial, version: 8, threads: [next] } }));
    });
    await act(async () => finish({ kind: "reply", text: "늦은 응답", hits: [] }));
    expect(input()).toHaveValue("새로운 질문");
    expect(screen.queryByText("늦은 응답")).toBeNull();
    expect(postMessage).toHaveBeenCalledTimes(1);
  });

  it("keeps a failed thumbnail identifiable and removable before approval", async () => {
    const id = "ins-thumbnail";
    const file = { key: "a", file_id: "a", plan_id: "p", label: "강의 013.png", eligible: true,
      captured_at: "2026-12-12T12:00:00Z" };
    const prefix = "steward/insights/" + id;
    const { fetchMock } = serve({
      inbox: [{ ...proposal("p"), file_previews: { a: { is_image: true, preview_available: true,
        contains_pii: false, preview_url: "/api/v1/files/a/preview?size=thumb" } } }],
      "steward/insights": [{ id, title_ko: "강의 사진", severity: "info", kind: "personal_suggestion",
        status: "snoozed", created_at: file.captured_at, payload: { personal_topic: "screenshots_pending" } }],
      [prefix + "/review"]: { items: [file] },
      conversation: { kind: "selection", selected_keys: ["a"], text: "한 장을 선택했어요." },
      [prefix + "/selection/preview"]: { batch_id: "chosen", preview_token: "token",
        items: [{ key: "a", file_id: "a", source: "/tmp/a.png", target: "/tmp/d/a.png", tags: [] }] },
    });
    const user = userEvent.setup();
    render(<App enableSse={false} />);
    await user.click(screen.getByTestId("nav-insights"));
    await user.click(await screen.findByRole("tab", { name: "보류 중" }));
    await user.click(await screen.findByRole("button", { name: "분류 미리보기" }));
    await user.type(screen.getByRole("textbox", { name: "따리에게 부탁하기" }), "한 장 선택해 줘{Enter}");
    const tile = await homeButton("강의 013.png 선택");
    fireEvent.error(tile.querySelector("img")!);
    expect(tile).toHaveTextContent(file.label);
    expect(tile).toHaveAttribute("aria-pressed", "true");
    await user.click(tile);
    expect(await homeButton("0장 옮기기")).toBeDisabled();
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/commit"))).toBe(false);
  });

  it.each([
    ["ROLLED_BACK", "chosen", "처리 기록상 사진은 원래 위치에 있어요."],
    ["FAILED", "chosen", "사진을 옮기지 못했어요."],
    ["COMMITTING", "chosen", "승인한 사진을 옮기는 중이에요."],
    ["NEEDS_REVIEW", "chosen", "사진별 처리 결과를 정리 내역에서 확인해 주세요."],
    ["VERIFIED", "other", "아직 결과를 확인하지 못했어요."],
  ])("does not celebrate a stale success for %s on batch %s", async (status, batch_id, text) => {
    const thread = { id: "insight:photos", insightId: "photos", title: "사진 정리", draft: "", messages: [],
      review: false, batchId: "chosen", resultText: "사진을 옮겼어요." };
    const postMessage = vi.fn(async () => ({ version: 1, activeId: thread.id, threads: [thread] }));
    vi.stubGlobal("webkit", { messageHandlers: { dahriConversation: { postMessage } } });
    serve({ "steward/insights/photos/selection/chosen": { status, batch_id } });
    render(<App enableSse={false} />);
    expect(await screen.findByText(text)).toBeVisible();
    expect(screen.getByTestId("personal-home").querySelector('[data-mascot-state="happy"], [data-mascot-state="munching"]')).toBeNull();
    expect(await homeButton("정리 내역")).toBeEnabled();
    expect(screen.queryByText(/옮겼어요|돌려놓았어요/)).toBeNull();
  });

  it("keeps a snoozed notification and its selection across chats, recovers a lost receipt and undoes only it", async () => {
    const id = "ins-1";
    const prefix = "steward/insights/" + id;
    let finish!: (value: null) => void;
    let verified!: (value: unknown) => void;
    let restore!: (value: unknown) => void;
    let menu: { batchId?: string; resultText?: string } | undefined;
    const postMessage = vi.fn(async ({ op, state }) => {
      if (op === "ready") return { version: 0, activeId: "", threads: [] };
      if (op === "organizing") return true;
      menu = state.threads[0];
      return { ...state, version: state.version + 1 };
    });
    vi.stubGlobal("webkit", { messageHandlers: { dahriConversation: { postMessage } } });
    const files = ["z", "private", "a", "b"].map(key => ({ key, file_id: key, label: key + ".png", eligible: key !== "private" }));
    const insight = { id, title_ko: "스크린샷 세 장", severity: "info", kind: "personal_suggestion",
      status: "snoozed", created_at: "2026-12-12T12:00:00Z", payload: { personal_topic: "screenshots_pending" } };
    const { fetchMock, data } = serve({
      "steward/insights": [insight], [prefix + "/review"]: { items: files },
      conversation: { kind: "selection", selected_keys: ["a"], keep_original_name: true, text: "2번 사진을 골랐습니다." },
      [prefix + "/selection/preview"]: {
        batch_id: "chosen", preview_token: "token",
        items: [{ key: "a", file_id: "a", source: "/tmp/a.png", target: "/tmp/d/a.png", tags: ["발표"] }],
      },
      [prefix + "/selection/commit"]: new Promise<null>(resolve => { finish = resolve; }),
      [prefix + "/selection/chosen"]: new Promise(resolve => { verified = resolve; }),
      "ledger/chosen/undo": new Promise(resolve => { restore = resolve; }),
    });
    const user = userEvent.setup();
    const requests = (suffix: string) => fetchMock.mock.calls.filter(([url]) => String(url).endsWith(suffix));
    render(<App enableSse={false} />);
    await user.click(screen.getByTestId("nav-insights"));
    await user.click(await screen.findByRole("tab", { name: "보류 중" }));
    await user.click(await screen.findByRole("button", { name: "분류 미리보기" }));
    const input = () => screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    const order = ["z", "a", "b"];
    const tile = await homeButton("a.png 선택");
    expect(tile).toHaveTextContent("2번");
    await user.click(await homeButton("z.png 선택"));
    await user.type(input(), "두 번째만, 이름 그대로{Enter}");
    expect(JSON.parse(String(requests("/conversation")[0][1]?.body))).toMatchObject({
      displayed_keys: order, selected_keys: ["a", "b"], insight_id: id,
    });
    await screen.findByText("태그 · 발표");
    expect(screen.getByRole("checkbox", { name: "원래 이름 유지" })).toBeChecked();
    expect(tile).toHaveAttribute("aria-pressed", "true");
    expect(await homeButton("b.png 선택")).toHaveAttribute("aria-pressed", "false");
    await user.type(input(), "왜 이 폴더야?");
    await user.click(await homeButton("새 대화"));
    expect(input()).toHaveValue("");
    await user.click(screen.getByTestId("nav-insights"));
    await user.click(await screen.findByRole("tab", { name: "보류 중" }));
    await user.click(await screen.findByRole("button", { name: "분류 미리보기" }));
    expect(input()).toHaveValue("왜 이 폴더야?");
    await screen.findByText("태그 · 발표");
    expect(await homeButton("보류 취소")).toBeEnabled();
    expect(requests("/action")).toHaveLength(0);
    expect(requests("/commit")).toHaveLength(0);
    expect(screen.getByRole("checkbox", { name: "원래 이름 유지" })).toBeChecked();
    const home = screen.getByTestId("personal-home");
    const moving = () => home.querySelector('[data-mascot-state="munching"]');
    const happy = () => home.querySelector('[data-mascot-state="happy"]');
    expect(moving()).toBeNull();
    const avatar = home.querySelector(".talk-summary .dahri-mascot");
    data[prefix + "/review"] = { items: files.filter(row => row.key !== "a") };
    await user.click(await homeButton("1장 옮기기"));
    await waitFor(() => expect(postMessage).toHaveBeenCalledWith({ op: "organizing", active: true }));
    expect(moving()).toBe(avatar);
    expect(moving()).toHaveClass("dahri-mascot--anim-munching");
    expect(screen.getByText("선택한 사진을 옮기는 중이에요.")).toBeVisible();
    expect(happy()).toBeNull();
    expect(menu?.batchId).toBe("chosen");
    expect(menu?.resultText).toBeUndefined();
    await act(async () => finish(null));
    expect(await screen.findByText("정리 결과를 확인하고 있어요.")).toBeVisible();
    expect(postMessage).toHaveBeenCalledWith({ op: "organizing", active: false });
    expect(moving()).toBeNull();
    expect(happy()).toBeNull();
    await act(async () => verified({ status: "VERIFIED", batch_id: "chosen" }));
    const undo = await homeButton("되돌리기");
    expect(undo.closest(".talk-turn")?.querySelectorAll(".dahri-mascot")).toHaveLength(1);
    expect(happy()).toBe(undo.closest(".talk-turn")?.querySelector(".dahri-mascot"));
    data.conversation = { kind: "reply", text: "승인한 사진 1장을 옮겼습니다." };
    await user.clear(input());
    await user.type(input(), "아까 다 옮겼지?{Enter}");
    await screen.findByText("승인한 사진 1장을 옮겼습니다.");
    expect(JSON.parse(String(requests("/conversation").at(-1)?.[1]?.body))).toMatchObject({
      insight_id: id, batch_id: "chosen",
    });
    data[prefix + "/selection/chosen"] = { status: "ROLLED_BACK", batch_id: "chosen" };
    await user.click(undo);
    expect(screen.getByText("사진을 원래 위치로 되돌리는 중이에요.")).toBeVisible();
    expect(moving()).toBeNull();
    expect(happy()).toBeNull();
    await act(async () => restore({ status: "ROLLED_BACK", batch_id: "chosen", restored_count: 1, conflicts: [] }));
    expect(requests("/commit")).toHaveLength(1);
    expect(JSON.parse(String(requests("/commit")[0][1]?.body))).toEqual({
      item_keys: ["a"], displayed_keys: order, keep_original_name: true, batch_id: "chosen", preview_token: "token",
    });
    expect(requests("/ledger/chosen/undo")).toHaveLength(1);
    expect(await screen.findByText(/원래 위치로 돌려놓았어요/)).toBeVisible();
    expect(happy()).toBeNull();
  });
});

describe("따리가 준비한 저장 공간 소식", () => {
  beforeEach(() => window.history.replaceState({}, "", "/"));
  afterEach(() => vi.unstubAllGlobals());

  const cache = { id: "cache", kind: "personal_suggestion", status: "new", subject_label_ko: "프로젝트",
    recommended_recipe_id: "path_quarantine", payload: { personal_topic: "build_cache", item_count: 1 } };
  const preview = { available: true, recipe_id: "path_quarantine", preview_hash: "proof", run_id: "cln-demo",
    nonce: "once", nonce_expires_at: new Date(Date.now() + 300_000).toISOString(), reversible: true,
    preview_items: [{ path: "/project/.build", bytes: 512 * 1024 ** 2, eligible: true }] };
  const plan = { insight_id: "cache", items: [{ key: "only", label: "dahri · .build", path: "/project/.build", bytes: 1024 ** 3 }], preview };
  const growth = { id: "g", subject_id: "volume:root", subject_label_ko: "Mac 전체", kind: "growth_spike",
    measurement_status: "complete", status: "new", window_label_ko: "1시간 기준", delta_bytes: Math.round(8.6 * 1024 ** 3),
    payload: { growth_started_at: "2026-12-13T01:00:00Z", growth_ended_at: "2026-12-13T02:00:00Z",
      growth_sources: [{ label_ko: "빌드 캐시", delta_bytes: 6 * 1024 ** 3 }] } };
  it("reports only the matched change, with no unrelated decision", async () => {
    serve({ "steward/insights": [growth], "steward/insights/g/prepare": Response.json(null) });
    render(<App enableSse={false} />);
    await userEvent.click(await homeButton("저장 공간 증가"));
    expect(await screen.findByRole("heading", { name: /8.6 GB/ })).toBeVisible();
    expect(await screen.findByText(/빌드 캐시.*6.0 GB/)).toBeVisible();
    expect(screen.queryByText("그대로 두기")).toBeNull();
  });

  it("keeps the selected receipt when completion arrives before the run responds and restores just that batch", async () => {
    let stream!: EventTarget;
    vi.stubGlobal("EventSource", class extends EventTarget {
      constructor() { super(); stream = this; }
      close() {}
    });
    let finish!: (value: unknown) => void;
    const run = new Promise(resolve => { finish = resolve; });
    const { data, fetchMock } = serve({ "steward/insights": [cache], "steward/insights/cache/prepare": plan,
      "steward/recipes/path_quarantine/run": run, "ledger/b1/undo": { batch_id: "b1", status: "ROLLED_BACK",
        restored_count: 1, conflicts: [] } });
    const calls = (suffix: string) => fetchMock.mock.calls.filter(([url]) => String(url).endsWith(suffix));
    render(<App enableSse />);
    const open = await homeButton("빌드 캐시 1개");
    expect(calls("/prepare")).toHaveLength(0);
    await userEvent.click(open);
    const confirm = await homeButton("비우기");
    expect(screen.getByText(/dahri · .build.*512.0 MiB/)).toBeVisible();
    expect(calls("/run")).toHaveLength(0);
    expect(screen.queryByText(/다음 빌드|실제로 비는 공간|소식에서 정리/)).toBeNull();
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    fireEvent.keyDown(window, { key: "3" });
    expect(window.location.pathname).toBe("/");
    expect(calls("/run")).toHaveLength(1);
    expect(JSON.parse(String(calls("/run")[0][1]?.body))).toEqual({
      insight_id: "cache", item_keys: ["only"], nonce: "once", preview_hash: "proof" });
    data["steward/insights"] = [{ ...cache, status: "acted" }];
    await act(async () => { stream.dispatchEvent(new MessageEvent("steward_cleanup_completed",
      { data: JSON.stringify({ event_type: "steward_cleanup_completed", data: { batch_id: "b1" } }) })); });
    await act(async () => { finish({ ...preview, id: preview.run_id, status: "succeeded", batch_id: "b1", reclaimed_bytes: 0 }); });
    await userEvent.click(await homeButton("원래 위치로 복원"));
    expect(await screen.findByText(/1개를 원래 위치로 되돌렸어요/)).toBeVisible();
    expect(calls("/prepare")).toHaveLength(1);
    expect(calls("/ledger/b1/undo")).toHaveLength(1);
  });

  it("opens the exact project detail without mutating when natural-language approval returns proposal_id", async () => {
    const user = userEvent.setup();
    const reading = { id: "d-nl", metric: "storage", next_step: "detail", proposal_id: "proj-nl", space_intent: false };
    const projectItem = {
      id: "proj-nl",
      status: "pending",
      kind: "project",
      project_name: "Studio",
      label: "Studio 빌드 캐시",
      count: 1,
      total_bytes: 300 * 1024 ** 2,
      title: "Studio의 빌드 캐시를 비울까요?",
      reason: "Studio의 빌드 캐시 1개가 300.0 MiB를 차지해요.",
      details: ["Studio/.build · 300.0 MiB"],
      source_location: "/work/Studio",
      quarantine_location: "/work/.dahri/quarantine",
      same_volume: true,
      targets: [{ selection_key: "cache", recommended: true, name: ".build", source_path: "/work/Studio/.build", size_bytes: 300 * 1024 ** 2 }],
      automatic: false,
      batch_id: null,
      insight_id: null,
      action: "응, 비워 줘",
      scope_label: "Studio",
      can_auto: false,
      can_rename: false,
      message: "",
      updated_at: "2026-12-14T01:00:00Z",
    };
    const { data, fetchMock } = serve({
      conversation: { kind: "reply", text: "Studio의 빌드 캐시 1개가 있습니다.", follow_up: "storage", reading },
      "care/items/proj-nl": projectItem,
    });
    render(<App enableSse={false} />);
    await user.click(await homeButton("남은 저장 공간"));
    expect(await screen.findByText("Studio의 빌드 캐시 1개가 있습니다.")).toBeVisible();

    data.conversation = {
      kind: "reply",
      text: "아래 내용을 확인한 뒤 버튼을 눌러 진행해 주세요.",
      proposal_id: "proj-nl",
    };
    const input = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await user.type(input, "응 해 줘{Enter}");
    expect(await screen.findByRole("heading", { name: "Studio의 빌드 캐시를 비울까요?" })).toBeVisible();
    expect(await homeButton("1개 옮기기")).toBeVisible();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/decide"))).toBe(false);
    const convBodies = fetchMock.mock.calls
      .filter(([url]) => String(url).endsWith("/conversation"))
      .map(([, init]) => JSON.parse(String(init?.body)));
    expect(convBodies.at(-1)).toMatchObject({ message: "응 해 줘", reading_id: "d-nl", care_item_id: "proj-nl" });
  });

  it("opens a handed-off menu-bar project proposal and supports button-only flow when free chat is off", async () => {
    const user = userEvent.setup();
    const projectItem = {
      id: "proj-handoff",
      status: "pending",
      kind: "project",
      project_name: "MacApp",
      label: "MacApp 빌드 캐시",
      count: 1,
      total_bytes: 400 * 1024 ** 2,
      title: "MacApp의 빌드 캐시를 비울까요?",
      reason: "MacApp의 빌드 캐시 1개가 400.0 MiB를 차지해요.",
      details: ["MacApp/.build · 400.0 MiB"],
      source_location: "/work/MacApp",
      quarantine_location: "/work/.dahri/quarantine",
      same_volume: true,
      targets: [{ selection_key: "cache", recommended: true, name: ".build", source_path: "/work/MacApp/.build", size_bytes: 400 * 1024 ** 2 }],
      automatic: false,
      batch_id: null,
      insight_id: null,
      action: "응, 비워 줘",
      scope_label: "MacApp",
      can_auto: false,
      can_rename: false,
      message: "",
      updated_at: "2026-12-14T01:00:00Z",
    };
    const doneItem = { ...projectItem, selected_keys: ["cache"], status: "done", batch_id: "b-ho", message: "MacApp의 빌드 캐시(400.0 MiB)를 비웠어요." };
    const thread = {
      id: "chat:home",
      title: "저장 공간 확인",
      draft: "나중에 물어볼 질문",
      messages: [
        { role: "user", text: "저장 공간 확인", sentAt: "2026-12-14T09:00:00Z" },
        {
          role: "assistant",
          text: "MacApp의 빌드 캐시 1개가 있습니다.",
          sentAt: "2026-12-14T09:00:01Z",
          follow_up: "storage",
          reading: { id: "r-ho", metric: "storage", next_step: "detail", proposal_id: "proj-handoff", space_intent: false },
        },
      ],
      review: false,
      careItemId: "proj-handoff",
      careDetailOpen: true,
    };
    const postMessage = vi.fn(async ({ op, state }) => op === "ready"
      ? { version: 3, activeId: thread.id, threads: [thread] }
      : { ...state, version: state.version + 1 });
    vi.stubGlobal("webkit", { messageHandlers: { dahriConversation: { postMessage } } });

    const { data, fetchMock } = serve({
      "conversation/provider": { configured: true, provider: "off", apple: "disabled" },
      conversation: { kind: "unavailable", text: "자유 대화는 꺼져 있습니다." },
      "care/items/proj-handoff": projectItem,
      "care/items/proj-handoff/decide": doneItem,
      "ledger/b-ho/undo": { batch_id: "b-ho", status: "ROLLED_BACK", restored_count: 1, conflicts: [] },
    });

    render(<App enableSse={false} />);
    expect(await screen.findByRole("heading", { name: "MacApp의 빌드 캐시를 비울까요?" })).toBeVisible();

    // Model unavailable preserves draft and open detail without executing /decide
    const input = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    expect(input).toHaveValue("나중에 물어볼 질문");
    await user.click(await homeButton("보내기"));
    expect(await screen.findByRole("alert")).toHaveTextContent("자유 대화는 꺼져 있습니다.");
    expect(input).toHaveValue("나중에 물어볼 질문");
    expect(screen.getByRole("heading", { name: "MacApp의 빌드 캐시를 비울까요?" })).toBeVisible();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/decide"))).toBe(false);

    // Button-only approve -> undo works completely with free chat off
    await user.click(await homeButton("1개 옮기기"));
    expect(await screen.findByRole("heading", { name: "MacApp의 빌드 캐시(400.0 MiB)를 비웠어요." })).toBeVisible();
    data.care = { items: [], recent: [{ ...doneItem, status: "restored", message: "원래 위치로 되돌렸어요." }], rules: [], projects: [], project_notice: "" };
    await user.click(await homeButton("원래 위치로 되돌리기"));
    expect(await screen.findByRole("heading", { name: "원래 위치로 되돌렸어요." })).toBeVisible();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).includes("/decide"))).toHaveLength(1);
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/ledger/b-ho/undo"))).toHaveLength(1);
  });

  it("declines only the related cache suggestion, without executing or dismissing the growth report", async () => {
    const { fetchMock } = serve({ "steward/insights": [{ ...growth, subject_id: "path:p",
      payload: { ...growth.payload, growth_sources: [] }, top_children: [{ name: ".build", delta_bytes: 123456 }] }],
      "steward/insights/g/prepare": plan, "steward/insights/cache/action": { ...cache, status: "dismissed" } });
    render(<App enableSse={false} />);
    await userEvent.click(await homeButton("저장 공간 증가"));
    await userEvent.click(await homeButton("그대로 두기"));
    expect(await screen.findByText(/그대로 뒀어요/)).toBeVisible();
    expect(fetchMock.mock.calls.filter(([, init]) => String(init?.body).includes("dismiss"))
      .map(([url]) => url)).toEqual(["/api/v1/steward/insights/cache/action"]);
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/run"))).toBe(false);
  });

  it("requires a fresh decision after expiry and never retries a lost Docker result", async () => {
    const docker = { ...cache, recommended_recipe_id: "docker_builder_prune_selected" };
    const { data, fetchMock } = serve({ "steward/insights": [docker],
      "steward/insights/cache/prepare": { ...plan, preview: { ...preview, nonce_expires_at: "2000-01-01T00:00:00Z" } },
      "steward/recipes/docker_builder_prune_selected/run": null });
    render(<App enableSse={false} />);
    await userEvent.click(await homeButton("빌드 캐시 1개"));
    const refresh = await homeButton("다시 확인");
    expect(screen.queryByText("임시 보관")).toBeNull();
    data["steward/insights/cache/prepare"] = { ...plan, preview: { ...preview, reversible: false, recipe_id: docker.recommended_recipe_id } };
    await userEvent.click(refresh);
    await userEvent.click(await homeButton("캐시 1개 삭제"));
    const read = await homeButton("작업 결과 확인");
    data["steward/cleanup-runs/cln-demo"] = { id: preview.run_id, preview_hash: preview.preview_hash,
      recipe_id: docker.recommended_recipe_id, status: "succeeded" };
    await userEvent.click(read);
    expect(await screen.findByText("Docker 빌드 캐시 1개를 삭제했어요.")).toBeVisible();
    expect(screen.queryByText("원래 위치로 복원")).toBeNull();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/run"))).toHaveLength(1);
  });
});
