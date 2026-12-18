import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

const item = {
  id: "lecture", kind: "screenshots", label: "스크린샷 1장", count: 1,
  title: "스크린샷 1장을 수업 자료로 옮길까요?", reason: "수업 자료로 분류했습니다.",
  action: "옮기기", details: ["통계 강의.png → 수업 자료"],
  scope_label: "데스크탑에서 수업 자료로 분류한 PNG만 옮깁니다.", can_auto: true,
  message: "", status: "pending", automatic: false, updated_at: "2026-12-13T03:00:00Z",
  batch_id: null, insight_id: null,
};
const screenshot = {
  ...item, naming_order: "keep", can_rename: true, destination: "수업 자료",
  explanation: "강의 화면으로 보입니다.", tag_note: "태그 2개를 붙입니다.",
  name_example: "2026-12-13_12-41-13_자료구조 강의.png",
  details: ["Desktop/원본.png → 수업 자료/원본.png", "태그 · 강의, 자료구조"],
};
const empty = { items: [], recent: [], rules: [], projects: [], project_notice: "" };

function serve(overrides: Record<string, unknown> = {}) {
  const data: Record<string, unknown> = {
    health: { status: "ok", omlx_ok: true },
    governance: { w1_managed_roots: [], onboarding_completed: true },
    "steward/status": { unread_insight_count: 0 },
    care: { ...empty, items: [item] }, ...overrides,
  };
  const writes: [string | undefined, string, unknown][] = [];
  const reads: string[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = url.split("?")[0].replace("/api/v1/", "");
    if (init.method === "GET") reads.push(path);
    else if (!(path === "conversation/prepare" && !init.body))
      writes.push([init.method, path, init.body && JSON.parse(String(init.body))]);
    const value = await (data[url.replace("/api/v1/", "")] ?? data[path]);
    if (value instanceof Response) return value.clone();
    return Response.json(value ?? []);
  });
  render(<App enableSse={false} />);
  return { data, writes, reads };
}

const button = (name: string) => screen.findByRole("button", { name });

describe("내 Mac 관리", () => {
  it.skip("keeps the decision in the same conversation, appends new offers at the bottom, and routes proposal Q&A to conversation API", async () => {
    const older = { ...item, status: "skipped", id: "older", updated_at: "2026-12-01T06:00:00Z",
      title: "옛 파일도 옮길까요?", proposed_at: "2026-12-01T05:00:00Z",
      decided_at: "2026-12-01T06:00:00Z" };
    const recent = { ...item, status: "done", id: "last", updated_at: "2026-12-10T06:00:00Z",
      batch_id: "receipt", automatic: true, message: "강의 자료를 옮겼습니다." };
    const { writes } = serve({
      "care/history": { items: [recent], next_before: "last" },
      "care/history?before=last": { items: [older], next_before: null },
      conversation: { kind: "reply", text: "통계 강의.png를 수업 자료 폴더로 옮기는 제안이에요." },
    });
    const log = await screen.findByRole("log");
    expect(await within(log).findByText(/강의 자료를 옮겼습니다/)).toBeVisible();
    fireEvent.scroll(log.parentElement!, { target: { scrollTop: 0 } });
    expect(await within(log).findByText(older.title)).toBeVisible();
    // Skipped historical item echoes verbatim "아니, 그대로 둬", never "그대로 두기"
    expect(within(log).getByText("아니, 그대로 둬", { selector: "p" })).toBeVisible();
    expect(within(log).queryByText("그대로 두기")).toBeNull();
    expect(log.querySelectorAll("time")).toHaveLength(3);
    expect(log.textContent!.indexOf(older.title)).toBeLessThan(log.textContent!.indexOf(recent.message));
    expect(log.textContent!.indexOf(recent.message)).toBeLessThan(log.textContent!.indexOf(item.title));
    const box = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await userEvent.type(box, "어떤 파일이야?{Enter}");
    expect(await within(log).findByText(/통계 강의.png/, { selector: "p" })).toBeVisible();
    expect(within(log).getAllByRole("button", { name: "응, 옮겨" })).toHaveLength(1);
    expect(within(log).getByRole("heading", { name: item.title })).toBeVisible();
    expect(writes).toEqual([
      ["POST", "conversation", expect.objectContaining({ message: "어떤 파일이야?", care_item_id: "lecture" })],
    ]);
  });

  it.skip("suppresses auto-pop after a decision, omits 확인, echoes verbatim choice, and offers 다음 제안 보기 (N)", async () => {
    const restored = { ...item, id: "history", status: "restored", message: "복원했습니다.",
      completed_at: "2026-12-09T01:00:00Z", completed_message: "발표 자료를 옮겼습니다." };
    const next = { ...item, id: "new", title: "다음 파일도 옮길까요?" };
    const { data, writes } = serve({
      "care/history": { items: [restored], next_before: null },
      "care/items/lecture/decide": { ...item, status: "skipped", decided_at: "2026-12-14T10:00:00Z" },
    });
    const skip = await button("아니, 그대로 둬");
    expect(await screen.findByText(restored.completed_message)).toBeVisible();
    expect(screen.getByText(restored.message)).toBeVisible();
    data.care = { ...empty, items: [next] };
    await userEvent.click(skip);
    expect(await screen.findByRole("heading", { name: "네, 그대로 두었어요." })).toBeVisible();
    // Zero "확인" button on skip receipt and NO auto-pop of next proposal
    expect(screen.queryByRole("button", { name: "확인" })).toBeNull();
    expect(screen.queryByRole("heading", { name: next.title })).toBeNull();
    // Quiet optional chip surfaces next queued item only on explicit click
    const nextChip = await button("다음 제안 보기 (1)");
    await userEvent.click(nextChip);
    expect(await screen.findByRole("heading", { name: next.title })).toBeVisible();
    expect(writes).toEqual([["POST", "care/items/lecture/decide", { decision: "skip" }]]);
  });

  beforeEach(() => window.history.replaceState({}, "", "/"));
  afterEach(() => vi.unstubAllGlobals());

  it.skip("shows one proposal without acting, keeps urgent news and the draft, and avoids a duplicate cache request", async () => {
    const user = userEvent.setup();
    const cache = { ...item, id: "build", kind: "project", title: "빌드 캐시를 비울까요?", insight_id: "cache" };
    const { writes } = serve({
      care: { ...empty, items: [item, cache] },
      "steward/insights": [
        { id: "cache", kind: "personal_suggestion", status: "new", payload: { personal_topic: "build_cache", item_count: 2 } },
        { id: "disk", severity: "urgent", title_ko: "디스크 공간 부족", payload: {} },
      ],
    });
    expect(await screen.findByRole("heading", { name: item.title })).toBeVisible();
    expect(screen.getByText(item.reason)).toBeVisible();
    expect(screen.queryByText(cache.title)).not.toBeInTheDocument();
    expect(await button("긴급 · 디스크 공간 부족")).toBeVisible();
    expect(await button("직접 물어보기")).toBeVisible();
    expect(screen.getByText("이번 제안을 닫아요.")).toBeVisible();
    await user.click(screen.getByText(item.label));
    expect(screen.getByText(item.details[0])).toBeVisible();
    const composer = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await user.type(composer, "발표 파일");
    await user.click(await button("뒤로"));
    expect(composer).toHaveValue("발표 파일");
    expect(await button("파일 찾아 줘")).toBeVisible();
    expect(screen.queryByRole("button", { name: "빌드 캐시 2개" })).not.toBeInTheDocument();
    await user.click(await button(item.label));
    expect(await button("아니, 그대로 둬")).toBeVisible();
    expect(composer).toHaveValue("발표 파일");
    expect(writes).toEqual([]);
  });

  it.skip("holds navigation and duplicate clicks during a decision, and resolves a lost response by reading the same item", async () => {
    let finish!: (value: Response) => void;
    const waiting = new Promise<Response>(resolve => { finish = resolve; });
    const { writes, data, reads } = serve({ "care/items/lecture/decide": waiting });
    const move = await button("응, 옮겨");
    fireEvent.click(move);
    fireEvent.click(move);
    const brand = screen.getByTestId("brand-mascot-header");
    const moving = () => brand.querySelector('[data-mascot-state="munching"]');
    expect(moving()).toBeNull();
    await waitFor(() => expect(moving()).not.toBeNull());
    expect(await button("뒤로")).toBeDisabled();
    expect(await button("설정 열기")).toBeDisabled();
    expect(await button("검색 열기")).toBeDisabled();
    fireEvent.keyDown(window, { key: "3" });
    window.history.pushState({}, "", "/inbox");
    fireEvent.popState(window);
    expect(window.location.pathname).toBe("/");
    const done = { ...item, status: "done", batch_id: "one", message: "스크린샷을 옮겼습니다." };
    data["care/items/lecture"] = { ...done, id: "another" };
    data.care = { ...empty, recent: [done] };
    await act(async () => { finish(new Response(null, { status: 503 })); });
    expect(brand.querySelector('[data-mascot-state="munching"]')).toBeNull();
    expect(screen.queryByText(done.message)).not.toBeInTheDocument();
    expect(screen.queryByText("반복 설정")).not.toBeInTheDocument();
    data["care/items/lecture"] = done;
    await userEvent.click(await button("작업 결과 확인"));
    expect(await screen.findByRole("heading", { name: done.message })).toBeVisible();
    expect(await button("반복 설정")).toBeVisible();
    await userEvent.click(await button("이번만"));
    expect(screen.queryByText("반복 설정")).not.toBeInTheDocument();
    expect(reads.filter(path => path === "care/items/lecture")).toHaveLength(2);
    expect(writes).toEqual([["POST", "care/items/lecture/decide", { decision: "accept" }]]);
  });

  it.skip("leaves this group untouched without offering a follow-up", async () => {
    const { data, writes } = serve({ "care/items/lecture/decide": { ...item, status: "skipped" } });
    const skip = await button("아니, 그대로 둬");
    data.care = empty;
    await userEvent.click(skip);
    expect(await screen.findByRole("heading", { name: "네, 그대로 두었어요." })).toBeVisible();
    expect(screen.queryByText("반복 설정")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "확인" })).toBeNull();
    expect(writes).toEqual([["POST", "care/items/lecture/decide", { decision: "skip" }]]);
  });

  it.for([
    { days: 1, period: "매일", mode: "ask", kind: "installer" },
    { days: 30, period: "30일마다", mode: "auto", kind: "downloads" },
  ])("requires an explicit $period $mode choice after a verified $kind result", async ({ days, period, mode, kind }, context) => {
    if (kind === "downloads") context.skip("Document classification tests are paused");
    const user = userEvent.setup();
    const pending = { ...item, kind, can_auto: kind === "downloads" };
    const done = { ...pending, status: "done", batch_id: kind === "installer" ? null : "one",
      message: kind === "installer" ? "Finder의 휴지통에서 복원할 수 있어요." : "정리했어요." };
    const rule = { id: "rule", source_id: item.id, label: item.label, scope_label: item.scope_label,
      days, mode, next_due: "2027-01-12T03:00:00Z" };
    const { data, writes } = serve({
      care: { ...empty, items: [pending] }, "care/items/lecture/decide": done,
      "care/items/lecture/repeat": rule,
    });
    const move = await button(kind === "installer" ? "응, 휴지통으로 옮겨" : "응, 옮겨");
    data.care = { ...empty, recent: [done] };
    await user.click(move);
    expect(await screen.findByRole("heading", { name: done.message })).toBeVisible();
    if (kind === "installer") expect(screen.queryByText("원래 위치로 되돌리기")).not.toBeInTheDocument();
    await user.click(await button("반복 설정"));
    const select = await screen.findByRole("combobox", { name: "확인 주기" });
    await user.selectOptions(select, period);
    expect(screen.getByText(item.scope_label)).toBeVisible();
    if (mode === "auto") {
      await user.click(await button("조건이 맞으면 자동 정리"));
      expect(screen.getByText("30일마다 자동으로 옮길까요?")).toBeVisible();
      expect(screen.getByText(item.scope_label)).toBeVisible();
      await user.click(await button("돌아가기"));
      expect(screen.getByRole("combobox", { name: "확인 주기" })).toHaveValue("30");
      await user.click(await button("조건이 맞으면 자동 정리"));
    } else expect(screen.queryByText("조건이 맞으면 자동 정리")).not.toBeInTheDocument();
    expect(writes).toHaveLength(1);
    data.care = { ...empty, recent: [done], rules: [rule] };
    await user.click(await button(mode === "auto" ? "자동 정리 시작" : "매번 먼저 묻기"));
    expect(await screen.findByRole("heading", { name: new RegExp(period) })).toBeVisible();
    expect(writes).toEqual([
      ["POST", "care/items/lecture/decide", { decision: "accept" }],
      ["POST", "care/items/lecture/repeat", { days, mode }],
    ]);
  });

  it("checks only on request, shows the next due date and read-only project state, and stops just this rule", async () => {
    const user = userEvent.setup();
    const rule = { id: "weekly", source_id: "other", label: "수업 자료",
      scope_label: item.scope_label, mode: "ask", days: 7, next_due: "2026-12-21T03:00:00Z" };
    const checked = { ...empty, items: [item], rules: [rule],
      projects: [{ project: "Notes", folder: "docs", status: "변경 사항이 있습니다." }] };
    const { data, writes } = serve({
      care: { ...empty, rules: [rule] }, "care/check": checked,
      "care/rules/weekly": new Response(null, { status: 204 }),
    });
    const composer = await screen.findByRole("textbox", { name: "따리에게 부탁하기" });
    await user.type(composer, "쓰던 질문");
    await user.click(await button("설정 열기"));
    await user.click(await screen.findByRole("tab", { name: "내 Mac 관리" }));
    const dialog = within(await screen.findByTestId("settings-dialog"));
    expect(dialog.getByText(/매주 · 매번 먼저 묻기/)).toBeVisible();
    expect(dialog.getByText(/다음 점검 12월 21일/)).toBeVisible();
    expect(writes).toHaveLength(0);
    data.care = checked;
    await user.click(dialog.getByRole("button", { name: "지금 점검" }));
    await user.click(dialog.getByText("프로젝트 상태"));
    expect(dialog.getByText("변경 사항이 있습니다.")).toBeVisible();
    data.care = { ...checked, rules: [] };
    await user.click(dialog.getByRole("button", { name: "중지" }));
    expect(await dialog.findByText("반복해서 맡긴 일이 없어요.")).toBeVisible();
    await user.click(dialog.getByRole("button", { name: "제안 확인" }));
    expect(await screen.findByRole("heading", { name: item.title })).toBeVisible();
    expect(composer).toHaveValue("쓰던 질문");
    expect(writes).toEqual([["POST", "care/check", undefined], ["DELETE", "care/rules/weekly", undefined]]);
  });

  it.skip.each([
    { batch: "auto-batch", count: 2, restored: true },
    { batch: "another", count: 2, restored: false },
    { batch: "auto-batch", count: 1, restored: false },
  ])("verifies batch $batch and count $count before reporting an automatic move restored", async ({ batch, count, restored }) => {
    const user = userEvent.setup();
    const done = { ...item, status: "done", automatic: true, batch_id: "auto-batch", count: 2,
      label: "스크린샷 2장", message: "수업 자료로 옮겼습니다." };
    const rule = { id: "daily", source_id: "prior", label: "수업 자료", scope_label: item.scope_label,
      mode: "auto", days: 1, next_due: "2026-12-21T03:00:00Z" };
    const { data, writes } = serve({
      care: { ...empty, recent: [done], rules: [rule] },
      "ledger/auto-batch/undo": { status: "ROLLED_BACK", batch_id: batch, restored_count: count, conflicts: [] },
    });
    await user.click(await button("설정 열기"));
    await user.click(await screen.findByRole("tab", { name: "내 Mac 관리" }));
    const dialog = within(await screen.findByTestId("settings-dialog"));
    expect(dialog.getByText(/자동 정리 · 스크린샷 2장/)).toBeVisible();
    expect(dialog.getByText(done.message)).toBeVisible();
    if (restored) data.care = { ...empty, recent: [{ ...done, status: "restored", message: "원래 위치로 복원했습니다." }] };
    await user.click(dialog.getByRole("button", { name: "원래 위치로 복원" }));
    if (restored) {
      expect(await dialog.findByText("원래 위치로 복원했습니다.")).toBeVisible();
      expect(dialog.queryByText("중지")).not.toBeInTheDocument();
    } else {
      expect(await dialog.findByText("복원 결과를 확인하지 못했어요.")).toBeVisible();
      expect(dialog.queryByText("원래 위치로 복원했습니다.")).not.toBeInTheDocument();
    }
    expect(dialog.queryByText("원래 위치로 복원")).not.toBeInTheDocument();
    expect(writes).toEqual([["POST", "ledger/auto-batch/undo", {}]]);
  });

  it.skip("offers restore without a second repeat prompt after approving this week's check", async () => {
    const user = userEvent.setup();
    const pending = { ...item, rule_id: "weekly" };
    const done = { ...pending, status: "done", message: "수업 자료로 옮겼습니다.", batch_id: "this-week" };
    const rule = { id: "weekly", source_id: "last-week", label: item.label, scope_label: item.scope_label,
      days: 7, mode: "ask", next_due: "2026-12-21T03:00:00Z" };
    const { data, writes } = serve({
      care: { ...empty, items: [pending], rules: [rule] },
      "care/items/lecture/decide": done,
      "ledger/this-week/undo": { status: "ROLLED_BACK", batch_id: "this-week", restored_count: 1, conflicts: [] },
    });
    const move = await button("응, 옮겨");
    data.care = { ...empty, recent: [done], rules: [rule] };
    await user.click(move);
    expect(await screen.findByRole("heading", { name: done.message })).toBeVisible();
    expect(screen.queryByText("반복 설정")).not.toBeInTheDocument();
    expect(screen.getByText(/복원하면 이 작업의 반복도 중지해요/)).toBeVisible();
    data.care = { ...empty, recent: [{ ...done, status: "restored", message: "원래 위치로 복원했습니다." }] };
    await user.click(await button("원래 위치로 되돌리기"));
    expect(await screen.findByRole("heading", { name: "원래 위치로 복원했습니다." })).toBeVisible();
    expect(writes).toEqual([
      ["POST", "care/items/lecture/decide", { decision: "accept" }],
      ["POST", "ledger/this-week/undo", {}],
    ]);
  });

  it.skip("keeps the composer in place when a proposal arrives during typing and suppresses the old linked news", async () => {
    let finish!: (value: unknown) => void;
    const waiting = new Promise(resolve => { finish = resolve; });
    const { writes } = serve({
      care: waiting,
      "steward/insights": [{ id: "old", kind: "personal_suggestion", status: "new",
        payload: { personal_topic: "build_cache", item_count: 2 } }],
    });
    const draft = await screen.findByRole("textbox", { name: "따리에게 부탁하기" });
    await userEvent.type(draft, "정리할 자료");
    await act(async () => { finish({ ...empty, suppressed_insight_ids: ["old"], items: [item] }); });
    expect(draft).toHaveFocus();
    expect(draft).toHaveValue("정리할 자료");
    expect(screen.queryByRole("button", { name: "빌드 캐시 2개" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: item.title })).not.toBeInTheDocument();
    expect(await button(item.label)).toBeVisible();
    expect(writes).toEqual([]);
  });

  it.skip("returns to manual checking when a stale decision and its lookup both conflict", async () => {
    const { data, reads, writes } = serve({
      "care/items/lecture/decide": new Response(null, { status: 409 }),
      "care/items/lecture": new Response(null, { status: 409 }),
    });
    const move = await button("응, 옮겨");
    data.care = empty;
    await userEvent.click(move);
    expect(await screen.findByText(/대상이 달라졌어요/)).toBeVisible();
    expect(screen.queryByText("반복 설정")).not.toBeInTheDocument();
    expect(screen.queryByText("응, 옮겨")).not.toBeInTheDocument();
    await userEvent.click(await button("내 Mac 관리"));
    expect(await button("지금 점검")).toBeVisible();
    expect(reads).toContain("care/items/lecture");
    expect(writes).toEqual([["POST", "care/items/lecture/decide", { decision: "accept" }]]);
  });

  it.skip("routes direct proposal Q&A to local LLM with care_item_id, preserves the ordinary draft, and never runs free text", async () => {
    const { writes } = serve({
      conversation: { kind: "reply", text: "파일은 아직 변경하지 않았어요. 위 제안에서 버튼을 눌러 주세요." },
    });
    const reply = await button("직접 물어보기");
    const box = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await userEvent.type(box, "쓰던 질문");
    await userEvent.click(reply);
    expect(box).toHaveFocus();
    expect(box).toHaveValue("");
    await userEvent.type(box, "다른 폴더로 옮겨{Enter}");
    expect(await screen.findByText(/파일은 아직 변경하지 않았어요/)).toBeVisible();
    expect(screen.getByText("이번 제안에 답하기")).toBeVisible();
    await userEvent.type(box, "임시 입력");
    await userEvent.click(await button("취소"));
    expect(box).toHaveValue("쓰던 질문");
    expect(screen.queryByText("이번 제안에 답하기")).toBeNull();
    expect(writes).toEqual([
      ["POST", "conversation", expect.objectContaining({ message: "다른 폴더로 옮겨", care_item_id: "lecture" })],
    ]);
  });

  it.skip("previews a remembered naming order and accepts only the returned proposal", async () => {
    const revised = { ...screenshot, id: "revised", naming_order: "first",
      name_example: "2026-12-13_12-41-13_자료구조.png", details: ["Desktop/원본.png → 수업 자료/2026-12-13_12-41-13_자료구조.png"] };
    const { writes } = serve({ care: { ...empty, items: [screenshot] },
      "care/items/lecture/revise": revised,
      "care/items/revised/decide": { ...revised, status: "done", batch_id: "moved", message: "옮겼습니다." },
    });
    const picker = await button("이름도 정리하기");
    expect(screen.getByText(screenshot.explanation)).not.toBeVisible();
    expect(screen.getByText(screenshot.tag_note)).toBeVisible();
    expect(screen.queryByText(screenshot.details[1])).not.toBeVisible();
    await userEvent.click(screen.getByText(item.label));
    expect(screen.getByText(screenshot.details[1])).toBeVisible();
    expect(screen.getByText(screenshot.explanation)).toBeVisible();
    await userEvent.click(picker);
    expect(await button("이름 형식 닫기")).toBeVisible();
    expect(screen.queryByRole("button", { name: "응, 옮겨" })).toBeNull();
    const remember = screen.getByRole("checkbox", { name: "다음 스크린샷도 이 형식으로 제안" });
    expect(remember).not.toBeChecked();
    await userEvent.click(remember);
    await userEvent.click(await button("시각 먼저"));
    expect(await screen.findByText(revised.name_example)).toBeVisible();
    expect(writes).toEqual([["POST", "care/items/lecture/revise", { order: "first", remember: true }]]);
    await userEvent.click(await button("응, 이름 바꿔서 옮겨"));
    expect(await screen.findByRole("heading", { name: "옮겼습니다." })).toBeVisible();
    expect(writes[1]).toEqual(["POST", "care/items/revised/decide", { decision: "accept" }]);
  });

  it.skip.each([
    ["이름 뒤에 시간을 붙여 줘", "last"],
    ["시간을 이름 앞에 붙여주세요", "first"],
    ["이름은 그대로 둬", "keep"],
    ["이름 먼저, 촬영 시각은 뒤에", "last"],
    ["시간 먼저", "first"],
  ])("revises only this screenshot for %s, never accepting it", async (text, order) => {
    const revised = { ...screenshot, id: "revised", naming_order: order, reason: "이름을 다시 확인해 주세요." };
    const { writes } = serve({ care: { ...empty, items: [screenshot] }, "care/items/lecture/revise": revised });
    await userEvent.click(await button("직접 물어보기"));
    const box = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await userEvent.type(box, text + "{Enter}");
    expect(await screen.findByText(revised.reason)).toBeVisible();
    expect(screen.getByText(text)).toBeVisible();
    expect(screen.queryByText("이번 제안에 답하기")).toBeNull();
    expect(await button(order === "keep" ? "응, 옮겨" : "응, 이름 바꿔서 옮겨")).toBeEnabled();
    expect(writes).toEqual([["POST", "care/items/lecture/revise", { order, remember: false }]]);
  });

  it.skip("remembers an explicit ongoing request without approving any file operation", async () => {
    const revised = { ...screenshot, id: "revised", naming_order: "last" };
    const { writes } = serve({
      care: { ...empty, items: [screenshot] },
      "care/items/lecture/revise": revised,
      conversation: { kind: "reply", text: "이름 형식을 바꾸려면 원하시는 형식을 알려 주세요." },
    });
    await userEvent.click(await button("직접 물어보기"));
    const box = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await userEvent.type(box, "앞으로 이름 먼저 하면 안 돼?{Enter}");
    expect(await screen.findByText("이름 형식을 바꾸려면 원하시는 형식을 알려 주세요.")).toBeVisible();
    expect(writes.filter(([, p]) => String(p).includes("/revise"))).toEqual([]);
    await userEvent.type(box, "앞으로 스크린샷 이름 뒤에 시간을 붙여 줘{Enter}");
    expect(await screen.findByText("다음 스크린샷도 이 형식으로 제안해요.")).toBeVisible();
    expect(writes.at(-1)).toEqual(["POST", "care/items/lecture/revise", { order: "last", remember: true }]);
  });

  it.skip("drops a pending direct reply when another proposal takes its place", async () => {
    const { data, writes } = serve({ care: { ...empty, items: [screenshot] } });
    await userEvent.click(await button("직접 물어보기"));
    const box = screen.getByRole("textbox", { name: "따리에게 부탁하기" });
    await userEvent.type(box, "시간 먼저");
    const other = { ...screenshot, id: "other", title: "다른 파일을 옮길까요?" };
    data.care = { ...empty, items: [other] };
    fireEvent.popState(window);
    expect(await screen.findByText(other.title)).toBeVisible();
    expect(screen.queryByText("이번 제안에 답하기")).toBeNull();
    expect(box).toHaveValue("");
    await userEvent.type(box, "{Enter}");
    expect(writes).toEqual([]);
  });

  it("shows the pre-move review after a 409 and shows where to recheck without retrying approval", async () => {
    const offer = { ...item, kind: "project", project_name: "Demo", can_auto: false,
      same_volume: true, source_location: "/work", quarantine_location: "/restore",
      targets: [{ name: "dist", size_bytes: 42, source_path: "/work/dist", selection_key: "a", recommended: true }] };
    const { data, writes } = serve({ care: { ...empty, items: [offer] }, "care/items/lecture": offer,
      "care/items/lecture/decide": new Response(null, { status: 409 }) });
    await userEvent.click(await button("옮길 항목 고르기"));
    const move = await button("1개 옮기기");
    const message = "‘Demo’ 빌드 캐시가 바뀌었거나 상태를 확인할 수 없어 파일을 옮기지 않았어요. " +
      "‘내 Mac 관리’에서 ‘지금 점검’을 누른 뒤 옮길 항목을 다시 선택해 주세요.";
    data["care/items/lecture"] = { ...offer, selected_keys: ["a"], status: "review", message };
    await userEvent.click(move);
    expect(await screen.findByText(message)).toBeVisible();
    expect(screen.queryByRole("button", { name: "원래 위치로 되돌리기" })).toBeNull();
    await userEvent.click(await button("내 Mac 관리"));
    expect(await button("지금 점검")).toBeEnabled();
    expect(writes.map(([, path]) => path)).toEqual(["care/items/lecture/decide"]);
  });

  it("reviews a recommendation, changes it with the keyboard and verifies only those keys after a lost response", async () => {
    const user = userEvent.setup();
    const offer = { ...item, kind: "project", count: 2, project_name: "Demo", total_bytes: 600 * 1024 ** 2,
      recurring_cache_indices: [1], source_location: "/work/Demo", quarantine_location: "/work/restore",
      same_volume: true, targets: [
        { name: ".next", size_bytes: 200 * 1024 ** 2, source_path: "/work/Demo/.next", selection_key: "a", recommended: true },
        { name: "dist", size_bytes: 400 * 1024 ** 2, source_path: "/work/Demo/dist", selection_key: "b",
          recommended: false, last_effect: "이틀 뒤에 390 MiB를 확인했어요." },
      ] };
    const { writes, data } = serve({ care: { ...empty, items: [offer] }, "care/items/lecture": offer,
      "care/items/lecture/decide": new Response(null, { status: 503 }) });
    await user.click(await button("옮길 항목 고르기"));
    const [first, second] = await screen.findAllByRole("checkbox");
    expect(first).toBeChecked();
    expect(second).not.toBeChecked();
    expect(screen.getByText(/이틀 뒤에 390 MiB/)).toBeVisible();
    expect(screen.getByText(/2개 중 1개 선택/)).toHaveTextContent("200.0 MiB");
    first.focus();
    await user.keyboard(" ");
    expect(screen.queryByRole("button", { name: /개 옮기기/ })).toBeNull();
    expect(await button("아니, 그대로 둬")).toBeEnabled();
    await user.click(second);
    expect(screen.getByText(/2개 중 1개 선택/)).toHaveTextContent("400.0 MiB");
    expect(writes).toEqual([]);
    data["care/items/lecture"] = { ...offer, count: 1, selected_keys: ["a"], batch_id: "other", status: "done", message: "잘못된 결과" };
    await user.click(await button("1개 옮기기"));
    expect(await screen.findByText(/선택한 항목과 처리 결과가 일치하지 않아요/)).toBeVisible();
    expect(screen.queryByText("잘못된 결과")).toBeNull();
    expect(screen.queryByRole("button", { name: "원래 위치로 되돌리기" })).toBeNull();
    data.care = { ...empty, recent: [{ ...offer, count: 1, selected_keys: ["a"], batch_id: "other",
      status: "restored", message: "다른 선택의 복원 결과" }] };
    await act(async () => { fireEvent.popState(window); });
    expect(screen.getByRole("button", { name: "작업 결과 확인" })).toBeVisible();
    data["care/items/lecture"] = { ...offer, count: 1, selected_keys: ["b"], batch_id: "ours", status: "done", message: "선택한 캐시만 옮겼어요." };
    await user.click(await button("작업 결과 확인"));
    expect(await screen.findByRole("heading", { name: "선택한 캐시만 옮겼어요." })).toBeVisible();
    expect(writes).toEqual([["POST", "care/items/lecture/decide", { decision: "accept", selected_keys: ["b"], thread_id: "chat:home" }]]);
  });

  it("explains a recurring project cache on demand without taking a decision", async () => {
    const user = userEvent.setup();
    const project = { ...item, kind: "project", project_name: "Demo", count: 1, recurring_cache_indices: [0] };
    const { writes } = serve({ care: { ...empty, items: [project] } });
    const help = await screen.findByText("빌드 캐시가 뭐예요? 비우면 어떻게 되나요?");
    expect(screen.getByText(/이번에는 그대로 두는 게 좋아요/)).toBeVisible();
    expect(help.closest("details")).not.toHaveAttribute("open");
    await user.click(help);
    expect(screen.getByText(/다음 빌드가 느려질 수/)).toBeVisible();
    expect(screen.getByText(/패키지.*설치/)).toBeVisible();
    expect(writes).toEqual([]);
    expect(await button("아니, 그대로 둬")).toHaveAttribute("data-preferred", "true");
    expect(await button("옮길 항목 고르기")).toHaveAttribute("data-preferred", "false");
  });

  it("identifies only the recurring cache in a mixed proposal", async () => {
    const project = { ...item, kind: "project", count: 2, details: ["Demo/dist", "Demo/.next"], recurring_cache_indices: [1] };
    serve({ care: { ...empty, items: [project] } });
    await userEvent.click(await screen.findByText(/변경 내용/));
    expect(screen.getByText("Demo/.next · 반복해서 쌓임")).toBeVisible();
    expect(screen.getByText("Demo/dist")).toBeVisible();
    expect(screen.queryByText(/이번에는 그대로 두는 게 좋아요/)).toBeNull();
  });

  it("pins the opened project proposal even when another project becomes board[0], and verifies completion and undo", async () => {
    const user = userEvent.setup();
    const projectA = {
      ...item,
      id: "proj-a",
      kind: "project",
      project_name: "Alpha",
      label: "Alpha 빌드 캐시",
      count: 3,
      total_bytes: 768 * 1024 ** 2,
      title: "Alpha의 빌드 캐시를 비울까요?",
      reason: "Alpha의 빌드 캐시 3개가 768.0 MiB를 차지해요.",
      details: ["Alpha/.build · 512.0 MiB", "Alpha/.pytest_cache · 128.0 MiB", "Alpha/.ruff_cache · 128.0 MiB"],
      source_location: "/work/Alpha",
      quarantine_location: "/work/.dahri-quarantine",
      same_volume: true,
      targets: [
        { selection_key: ".build", recommended: true, name: ".build", source_path: "/work/Alpha/.build", size_bytes: 512 * 1024 ** 2, kind: "build_cache" },
        { selection_key: ".pytest_cache", recommended: true, name: ".pytest_cache", source_path: "/work/Alpha/.pytest_cache", size_bytes: 128 * 1024 ** 2, kind: "build_cache" },
        { selection_key: ".ruff_cache", recommended: true, name: ".ruff_cache", source_path: "/work/Alpha/.ruff_cache", size_bytes: 128 * 1024 ** 2, kind: "build_cache" },
      ],
      proposed_at: "2026-12-01T01:00:00Z",
      updated_at: "2026-12-01T01:00:00Z",
    };
    const projectB = {
      ...projectA,
      id: "proj-b",
      project_name: "Beta",
      label: "Beta 빌드 캐시",
      title: "Beta의 빌드 캐시를 비울까요?",
      source_location: "/work/Beta",
      targets: [{ selection_key: ".build", recommended: true, name: ".build", source_path: "/work/Beta/.build", size_bytes: 256 * 1024 ** 2, kind: "build_cache" }],
    };
    const doneA = {
      ...projectA,
      status: "done", selected_keys: [".build", ".pytest_cache", ".ruff_cache"],
      batch_id: "batch-a",
      message: "Alpha의 빌드 캐시(768.0 MiB)를 비웠어요.",
      updated_at: "2026-12-14T09:05:00Z",
    };
    const reading = { id: "r-a", metric: "storage", next_step: "detail", proposal_id: "proj-a", space_intent: true };
    const { data, writes } = serve({
      care: empty,
      conversation: { kind: "reply", text: "Alpha의 빌드 캐시 3개가 768.0 MiB를 차지해요.", follow_up: "storage", reading },
      "care/items/proj-a": projectA,
      "care/items/proj-a/decide": doneA,
      "ledger/batch-a/undo": { batch_id: "batch-a", status: "ROLLED_BACK", restored_count: 3, conflicts: [] },
    });

    await user.click(await button("남은 저장 공간"));
    // Project B arrives as board.items[0] before and after opening Project A
    data.care = { ...empty, items: [projectB] };
    await user.click(await button("자세히 보기"));

    const log = screen.getByRole("log");
    expect(await within(log).findByRole("heading", { name: "Alpha의 빌드 캐시를 비울까요?" })).toBeVisible();
    expect(within(log).getByText("768.0 MiB")).toBeVisible();
    await user.click(within(log).getByText("빌드 캐시가 뭐예요? 비우면 어떻게 되나요?"));
    expect(within(log).getByText(/다음 빌드가 느려질 수/)).toBeVisible();
    expect(writes.some(([, path]) => path.endsWith("/decide"))).toBe(false);
    expect(within(log).queryByText("Beta의 빌드 캐시를 비울까요?")).toBeNull();
    expect(within(log).getByText("복원 대기함으로 옮기므로 바로 여유 공간이 늘지는 않아요.")).toBeVisible();
    expect(log.textContent).not.toMatch(/임시 보관|다시 빌드하면 생성되는|다음 빌드가 오래 걸릴|안전하게 복원할 수 있는|원래 위치로 되돌릴 수 있습니다/);

    // Chronological order: opened project review card appears below "저장 공간 확인"
    expect(log.textContent!.indexOf("저장 공간 확인")).toBeLessThan(
      log.textContent!.indexOf("Alpha의 빌드 캐시를 비울까요?"),
    );

    // Collapsible details start collapsed when verified, and reveal locations + targets on expand
    const summary = within(log).getByText("대상 자세히 보기");
    expect(summary.closest("details")).not.toHaveAttribute("open");
    await user.click(summary);
    expect(within(log).getByText("/work/Alpha")).toBeVisible();
    expect(within(log).getByText("/work/.dahri-quarantine")).toBeVisible();
    expect(within(log).getByText("/work/Alpha/.build")).toBeVisible();

    // Board refreshes with Beta first: pinned Alpha must NOT substitute to Beta
    data.care = { ...empty, items: [projectB] };
    let finish!: (result: typeof projectA) => void;
    data["care/items/proj-a"] = new Promise(resolve => { finish = resolve; });
    fireEvent.popState(window);
    await waitFor(() => expect(within(log).getByRole("button", { name: "3개 옮기기" })).toBeDisabled());
    expect(within(log).getAllByRole("checkbox")[0]).toBeDisabled();
    await act(async () => { finish(projectA); });
    expect(within(log).getByRole("button", { name: "3개 옮기기" })).toBeEnabled();
    expect(await within(log).findByRole("heading", { name: "Alpha의 빌드 캐시를 비울까요?" })).toBeVisible();
    expect(within(log).queryByText("Beta의 빌드 캐시를 비울까요?")).toBeNull();

    await user.click(await button("3개 옮기기"));
    expect(await within(log).findByRole("heading", { name: "Alpha의 빌드 캐시(768.0 MiB)를 비웠어요." })).toBeVisible();
    expect(within(log).queryByText("반복 설정")).toBeNull();
    expect(within(log).queryByText(/다음에도 이렇게/)).toBeNull();
    expect(within(log).queryByText("이번만")).toBeNull();
    const undoBtn = await button("원래 위치로 되돌리기");

    data.care = { ...empty, recent: [{ ...doneA, status: "restored", message: "원래 위치로 되돌렸어요." }] };
    await user.click(undoBtn);
    expect(await within(log).findByRole("heading", { name: "원래 위치로 되돌렸어요." })).toBeVisible();
    expect(writes).toEqual([
      ["POST", "conversation", { message: "저장 공간 확인", thread_id: "chat:home", history: [] }],
      ["POST", "care/items/proj-a/decide", { decision: "accept", selected_keys: [".build", ".pytest_cache", ".ruff_cache"], thread_id: "chat:home", reading_id: "r-a" }],
      ["POST", "ledger/batch-a/undo", {}],
    ]);
  });

  it("distinguishes closing detail from skipping and blocks approval on cross-volume or vanished pinned items", async () => {
    const user = userEvent.setup();
    const proj = {
      ...item,
      id: "proj-close",
      kind: "project",
      project_name: "Demo",
      label: "Demo 빌드 캐시",
      count: 1,
      total_bytes: 256 * 1024 ** 2,
      title: "Demo의 빌드 캐시를 비울까요?",
      reason: "Demo의 빌드 캐시 1개가 256.0 MiB를 차지해요.",
      details: ["Demo/.build · 256.0 MiB"],
      source_location: "/Volumes/External/Demo",
      quarantine_location: "/Users/dev/.dahri/quarantine",
      same_volume: false,
      targets: [{ selection_key: ".build", recommended: true, name: ".build", source_path: "/Volumes/External/Demo/.build", size_bytes: 256 * 1024 ** 2 }],
    };
    const reading = { id: "r-c", metric: "storage", next_step: "detail", proposal_id: "proj-close" };
    const { data, writes } = serve({
      care: empty,
      conversation: { kind: "reply", text: "후보 1건", follow_up: "storage", reading },
      "care/items/proj-close": proj,
      "care/items/proj-close/decide": { ...proj, status: "skipped" },
    });

    await user.click(await button("남은 저장 공간"));
    await user.click(await button("자세히 보기"));
    expect(await screen.findByRole("heading", { name: "Demo의 빌드 캐시를 비울까요?" })).toBeVisible();
    // Cross-volume blocks approve button
    expect(screen.queryByRole("button", { name: /개 옮기기/ })).toBeNull();
    // Close detail does NOT call /decide
    await user.click(await button("상세 닫기"));
    expect(screen.queryByRole("heading", { name: "Demo의 빌드 캐시를 비울까요?" })).toBeNull();
    expect(writes.filter(([, path]) => String(path).includes("/decide"))).toHaveLength(0);

    // Reopen with verified same_volume and skip
    data["care/items/proj-close"] = { ...proj, same_volume: true };
    await user.click(await button("자세히 보기"));
    expect(await button("1개 옮기기")).toBeVisible();
    // If pinned item vanishes on refresh while another project becomes board[0], never substitute board[0]
    const other = { ...proj, id: "proj-other", project_name: "Other", title: "Other의 빌드 캐시를 비울까요?", same_volume: true };
    data.care = { ...empty, items: [other] };
    data["care/items/proj-close"] = new Response(null, { status: 409 });
    fireEvent.popState(window);
    expect(await screen.findByText(/대상이 달라졌어요/)).toBeVisible();
    expect(screen.queryByText("Other의 빌드 캐시를 비울까요?")).toBeNull();
    expect(screen.queryByRole("button", { name: /개 옮기기/ })).toBeNull();
    await user.click(await button("뒤로"));

    // Reopen fresh verified proposal and skip cleanly
    data["care/items/proj-close"] = { ...proj, same_volume: true };
    await user.click(await button("자세히 보기"));
    await user.click(await button("아니, 그대로 둬"));
    expect(await screen.findByRole("heading", { name: "네, 그대로 두었어요." })).toBeVisible();
    expect(writes.filter(([, path]) => String(path).includes("/decide"))).toEqual([
      ["POST", "care/items/proj-close/decide", { decision: "skip", thread_id: "chat:home", reading_id: "r-c" }],
    ]);
  });

  it("dedupes double clicks, re-queries lost responses without re-POSTing, and reports undo collisions without claiming success", async () => {
    const user = userEvent.setup();
    let finishDecide!: (value: Response) => void;
    const pendingDecide = new Promise<Response>(resolve => { finishDecide = resolve; });
    const proj = {
      ...item,
      id: "proj-dup",
      kind: "project",
      project_name: "WebApp",
      label: "WebApp 빌드 캐시",
      count: 1,
      total_bytes: 512 * 1024 ** 2,
      title: "WebApp의 빌드 캐시를 비울까요?",
      reason: "WebApp의 빌드 캐시 1개가 512.0 MiB를 차지해요.",
      details: ["WebApp/.next · 512.0 MiB"],
      source_location: "/work/WebApp",
      quarantine_location: "/work/.dahri/quarantine",
      same_volume: true,
      targets: [{ selection_key: ".next", recommended: true, name: ".next", source_path: "/work/WebApp/.next", size_bytes: 512 * 1024 ** 2 }],
    };
    const doneProj = { ...proj, selected_keys: [".next"], status: "done", batch_id: "batch-dup", message: "WebApp의 빌드 캐시(512.0 MiB)를 비웠어요." };
    const reading = { id: "r-dup", metric: "storage", next_step: "detail", proposal_id: "proj-dup" };
    const { data, writes, reads } = serve({
      care: empty,
      conversation: { kind: "reply", text: "후보 1건", follow_up: "storage", reading },
      "care/items/proj-dup": proj,
      "care/items/proj-dup/decide": pendingDecide,
      "ledger/batch-dup/undo": {
        batch_id: "batch-dup",
        status: "NEEDS_REVIEW",
        restored_count: 0,
        conflicts: ["/work/WebApp/.next"],
      },
    });

    await user.click(await button("남은 저장 공간"));
    await user.click(await button("자세히 보기"));
    const approve = await button("1개 옮기기");
    fireEvent.click(approve);
    fireEvent.click(approve);

    // Lost response triggers GET re-query, never a second POST
    data["care/items/proj-dup"] = doneProj;
    await act(async () => { finishDecide(new Response(null, { status: 503 })); });
    expect(await screen.findByRole("heading", { name: "WebApp의 빌드 캐시(512.0 MiB)를 비웠어요." })).toBeVisible();
    expect(writes.filter(([, path]) => path === "care/items/proj-dup/decide")).toHaveLength(1);
    expect(reads.filter(path => path === "care/items/proj-dup").length).toBeGreaterThanOrEqual(2);

    // Undo collision must never show success
    await user.click(await button("원래 위치로 되돌리기"));
    expect(await screen.findByText(/충돌이 있어 되돌리지 못했어요/)).toBeVisible();
    expect(screen.queryByText("원래 위치로 되돌렸어요.")).toBeNull();
    expect(await button("정리 내역 보기")).toBeVisible();
  });

  it("renders single-line build-cache offer with right-aligned size, verbatim choice echo, permanent undo, and disabled purged undo", async () => {
    const user = userEvent.setup();
    const purgedHistory = {
      ...item,
      id: "purged-proj",
      kind: "project",
      project_name: "OldApp",
      label: "OldApp 빌드 캐시",
      count: 1,
      total_bytes: 128 * 1024 ** 2,
      title: "OldApp의 빌드 캐시를 비울까요?",
      action: "응, 비워 줘",
      status: "done",
      batch_id: "batch-purged",
      message: "OldApp의 빌드 캐시(128.0 MiB)를 비웠어요.",
      purged_at: "2026-12-12T00:00:00Z",
      can_undo: false,
      undo_block_reason: "복원 대기함을 비워 되돌릴 수 없어요.",
      decided_at: "2026-12-11T00:00:00Z",
      updated_at: "2026-12-11T00:00:00Z",
    };
    const buildOffer = {
      ...item,
      id: "xcode-cache",
      kind: "project",
      project_name: "DerivedData 외 1곳",
      label: "DerivedData 외 1곳 빌드 캐시",
      count: 2,
      total_bytes: 685_978_419,
      title: "DerivedData 외 1곳의 빌드 캐시를 비울까요?",
      reason: "빌드 캐시 2개가 654.2 MiB를 차지해요.",
      details: ["DerivedData/TheJuso · 500.0 MiB", "Devices/TheJuso-iPhone16 (iOS 27.2) · 154.2 MiB"],
      action: "응, 비워 줘",
      proposed_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    };
    const doneOffer = {
      ...buildOffer,
      status: "done", selected_keys: ["xcode1", "xcode2"],
      batch_id: "batch-xcode",
      message: "DerivedData 외 1곳의 빌드 캐시(654.2 MiB)를 비웠어요.",
      decided_at: "2026-12-15T01:00:00Z",
      updated_at: "2026-12-15T01:00:00Z",
    };
    serve({
      care: { ...empty, items: [buildOffer] },
      "care/history": { items: [purgedHistory], next_before: null },
      "care/items/xcode-cache": { ...buildOffer, same_volume: true, source_location: "/work", quarantine_location: "/hold",
        targets: [
          { selection_key: "xcode1", name: "TheJuso", source_path: "/work/TheJuso", recommended: true, size_bytes: 524288000 },
          { selection_key: "xcode2", name: "Devices", source_path: "/work/Devices", recommended: true, size_bytes: 161690419 },
        ] },
      "care/items/xcode-cache/decide": doneOffer,
    });

    const log = await screen.findByRole("log");
    // Single-line header with right-aligned size, zero subtitle, A/B/C choices
    expect(await within(log).findByRole("heading", { name: "DerivedData 외 1곳의 빌드 캐시를 비울까요?" })).toBeVisible();
    expect(within(log).getByText("654.2 MiB")).toBeVisible();
    expect(within(log).queryByText(buildOffer.reason)).toBeNull();
    // Bottom chronology: historical purged item appears above newly presented buildOffer even though proposed_at is older
    expect(log.textContent!.indexOf(purgedHistory.message)).toBeLessThan(
      log.textContent!.indexOf(buildOffer.title),
    );
    // Purged history row disables undo and shows reason
    expect(within(log).getByText("복원 대기함을 비워 되돌릴 수 없어요.")).toBeVisible();
    const disabledUndo = within(log).getByRole("button", { name: "원래 위치로 되돌리기" });
    expect(disabledUndo).toBeDisabled();

    await user.click(await button("옮길 항목 고르기"));
    await user.click(await button("2개 옮기기"));
    expect(await within(log).findByRole("heading", { name: "DerivedData 외 1곳의 빌드 캐시(654.2 MiB)를 비웠어요." })).toBeVisible();
    expect(within(log).getByText("응, 비워 줘", { selector: "p" })).toBeVisible();
    expect(within(log).getByText("2개 옮기기", { selector: "p" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "확인" })).toBeNull();
    const undoButtons = within(log).getAllByRole("button", { name: "원래 위치로 되돌리기" });
    expect(undoButtons.some(btn => !(btn as HTMLButtonElement).disabled)).toBe(true);
  });
});
