import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "../App";

const preview = "maintenance/clean-now/preview";
const run = "maintenance/clean-now/run";
const groups = [
  { label: "Homebrew", count: 2, bytes: 1024 ** 3 },
  { label: "Cargo", count: 1, bytes: 512 * 1024 ** 2 },
];

function home(responses: Record<string, unknown>) {
  const data: Record<string, unknown> = {
    health: { status: "ok" },
    governance: { onboarding_completed: true, w1_managed_roots: [] },
    "conversation/provider": { provider: "off", configured: false },
    "steward/status": { enabled: true, scheduler_running: true, unread_insight_count: 0 },
    "steward/storage-proposals": { items: [] },
    care: { items: [], recent: [], rules: [] },
    ...responses,
  };
  const writes: unknown[] = [];
  const reads: string[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = url.split("?")[0].replace("/api/v1/", "");
    if (init.method !== "GET") writes.push([init.method, path, init.body && JSON.parse(String(init.body))]);
    if (init.method === "GET") reads.push(path);
    const value = await data[path];
    return value instanceof Response ? value.clone() : Response.json(value ?? []);
  });
  render(<App enableSse={false} />);
  return { data, writes, reads };
}

beforeEach(() => { window.history.replaceState({}, "", "/"); });
afterEach(() => { vi.unstubAllGlobals(); });

it("shows the irreversible cache scope before one click and reports skipped files separately from disk change", async () => {
  let finish!: (result: unknown) => void;
  const { writes } = home({
    [preview]: { groups, token: "only-this-preview", partial: false },
    [run]: new Promise(resolve => { finish = resolve; }),
  });
  const clean = await screen.findByRole("button", { name: "캐시 정리하기" });
  const card = within(screen.getByRole("region", { name: "캐시 정리" }));
  expect(card.getByText("1.5 GiB")).toBeVisible();
  fireEvent.click(card.getByText(/정리 항목/));
  expect(card.getByText(/Homebrew/)).toHaveTextContent("2개");
  expect(card.getByText(/Cargo/)).toHaveTextContent("1개");
  expect(clean).toHaveAccessibleDescription(/영구 삭제/);
  expect(writes).toEqual([]);
  fireEvent.click(clean);
  fireEvent.click(clean);
  expect(writes).toEqual([["POST", run, { token: "only-this-preview" }]]);
  expect(screen.getByTestId("nav-insights")).toBeDisabled();
  await act(async () => finish({ deleted_groups: [{label: 'Homebrew', count: 2, bytes: 1024 ** 3}], deleted_count: 2, deleted_bytes: 1024 ** 3, skipped_count: 1, free_delta_bytes: -(1024 ** 2) }));
  expect(card.getByText(/2개 삭제/)).toHaveTextContent("1.0 GiB");
  expect(card.getByText(/1개 건너뜀/)).toBeVisible();
  fireEvent.click(card.getByText("삭제한 캐시 보기"));
  expect(card.getByText(/Homebrew/)).toHaveTextContent("2개 · 1.0 GiB");
  expect(card.queryByText(/Cargo/)).toBeNull();
  expect(card.getByText(/여유 공간 변화/)).toHaveTextContent("−1.0 MiB");
  expect(card.queryByRole("button", { name: "캐시 정리하기" })).toBeNull();
  expect(screen.getByTestId("nav-insights")).toBeEnabled();
});

it("requires a fresh check after expiry, distinguishing incomplete checks, errors and no eligible files", async () => {
  const { writes, data } = home({
    [preview]: { groups, token: "expired", partial: true },
    [run]: new Response("", { status: 403 }),
  });
  expect(await screen.findByText(/일부 캐시만 점검/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "캐시 정리하기" }));
  expect(await screen.findByText(/다시 점검하세요/)).toBeVisible();
  const check = () => fireEvent.click(screen.getByRole("button", { name: "다시 점검" }));
  data[preview] = new Response("", { status: 503 });
  check();
  expect(await screen.findByText("캐시를 점검하지 못했습니다.")).toBeVisible();
  data[preview] = { groups: [], token: null, partial: true };
  check();
  expect(await screen.findByText(/일부 캐시만 점검/)).toBeVisible();
  data[preview] = { groups: [], token: null, partial: false };
  check();
  expect(await screen.findByText("정리할 캐시가 없습니다.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "캐시 정리하기" })).toBeNull();
  expect(writes).toEqual([["POST", run, { token: "expired" }]]);
});

it("keeps protected growth out of cleanable bytes, hides only this observation and opens storage for review", async () => {
  const storage = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: storage.get.bind(storage), setItem: storage.set.bind(storage) });
  const item = { id: "work-1", kind: "worktrees", destination: "worktrees",
    summary: "Codex 작업 폴더 사용량이 2 GiB 늘었습니다.", evidence: ["12. 15. 2 GiB → 12. 18. 4 GiB"] };
  const { writes, reads } = home({
    [preview]: { groups, token: "for-cache-only", partial: false },
    "steward/storage-proposals": { items: [item, { ...item, id: "work-2", summary: "Claude 작업 폴더" }] },
    "steward/growth": { items: [{ id: "docker", label: "Docker", delta_bytes: 1024 ** 3,
      advice: "빌드 캐시를 검토하세요.", current_bytes: 2 * 1024 ** 3,
      previous_at: "2026-12-15T09:00:00Z", measured_at: "2026-12-18T09:00:00Z" }] },
    "steward/storage-proposals/work-1/worktrees": { counts: { dirty: 2, review: 5 }, partial: true },
  });
  await screen.findByText(/Codex 작업 폴더/);
  const growth = within(screen.getByRole("region", { name: "따리의 제안" }));
  expect(reads.some(x => x.endsWith("/worktrees"))).toBe(false);
  expect(within(screen.getByRole("region", { name: "캐시 정리" })).getByText("1.5 GiB")).toBeVisible();
  fireEvent.click(growth.getByRole("button", { name: "검토하기" }));
  expect(growth.getByText(/12\. 15\./)).toHaveTextContent("12. 18.");
  expect(await growth.findByText(/미커밋 변경 2개/)).toBeVisible();
  expect(growth.getByText(/일부 작업 폴더/)).toBeVisible();
  fireEvent.click(growth.getByRole("button", { name: "나중에" }));
  expect(growth.queryByText(/Codex 작업 폴더/)).toBeNull();
  expect(growth.queryByText(/미커밋/)).toBeNull();
  expect(growth.getByText(/Claude 작업 폴더/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "최근 용량 변화" }));
  expect(window.location.search).toContain("section=developer-activity");
  expect(window.location.pathname).toBe("/storage");
  expect(await screen.findByText("빌드 캐시를 검토하세요.")).toBeVisible();
  expect(writes).toEqual([]);
  fireEvent.click(screen.getByTestId("nav-home"));
  expect(await screen.findByText(/Claude 작업 폴더/)).toBeVisible();
  expect(screen.queryByText(/Codex 작업 폴더/)).toBeNull();
});

it("does not claim success when all files were skipped or the disk change is unknown", async () => {
  home({
    [preview]: { groups, token: "changed", partial: false },
    [run]: { deleted_count: 0, deleted_bytes: 0, skipped_count: 3, free_delta_bytes: null },
  });
  fireEvent.click(await screen.findByRole("button", { name: "캐시 정리하기" }));
  expect(await screen.findByText("3개 모두 건너뛰었습니다.")).toBeVisible();
  expect(screen.getByText("여유 공간 변화 미확인")).toBeVisible();
});

it("retains the active review and lets users inspect growth without deferring another suggestion", async () => {
  const item = { id: "one", summary: "다운로드", kind: "growth", evidence: ["1 GiB 증가"], destination: "usage" };
  const { writes } = home({
    [preview]: { groups, token: "available", partial: false },
    "steward/storage-proposals": { items: [item, { ...item, id: "two", summary: "프로젝트" }] },
    care: { items: [{
      id: "offer", kind: "screenshots", count: 1, title: "스크린샷을 옮길까요?",
      details: ["수업.png"], status: "pending", updated_at: "2026-12-18T09:00:00Z",
    }], recent: [], rules: [] },
  });
  expect(await screen.findByText("스크린샷을 옮길까요?")).toBeVisible();
  fireEvent.click(await screen.findByRole("button", { name: /캐시 정리.*1.5 GiB/ }));
  const growth = within(screen.getByRole("region", { name: "따리의 제안" }));
  fireEvent.click(growth.getByRole("button", { name: /다음 제안/ }));
  expect(growth.getByText("프로젝트")).toBeVisible();
  fireEvent.click(growth.getByRole("button", { name: /다음 제안/ }));
  expect(growth.getByText("다운로드")).toBeVisible();
  expect(writes).toEqual([]);
});

it("keeps a lost result unknown, retries only the growth read and never sends the token to chat", async () => {
  const { writes, data } = home({
    [preview]: { groups, token: "one-use", partial: false },
    [run]: new Response("", { status: 503 }),
    "steward/storage-proposals": new Response("", { status: 503 }),
    conversation: { kind: "reply", text: "확인했습니다." },
  });
  expect(await screen.findByText("제안을 불러오지 못했습니다.")).toBeVisible();
  data["steward/storage-proposals"] = { items: [] };
  fireEvent.click(screen.getByRole("button", { name: "제안 다시 확인" }));
  fireEvent.click(screen.getByRole("button", { name: "캐시 정리하기" }));
  expect(await screen.findByText("정리 결과를 확인하지 못했습니다.")).toBeVisible();
  expect(screen.queryByText("제안을 불러오지 못했습니다.")).toBeNull();
  expect(screen.queryByRole("button", { name: "캐시 정리하기" })).toBeNull();
  fireEvent.change(screen.getByRole("textbox", { name: "따리에게 부탁하기" }), { target: { value: "안녕" } });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  expect(await screen.findByText("확인했습니다.")).toBeVisible();
  expect(writes).toEqual([
    ["POST", run, { token: "one-use" }],
    ["POST", "conversation", { message: "안녕", thread_id: "chat:home", history: [] }],
  ]);
});

it("does not offer deletion when the preview cannot establish the amount and file count", async () => {
  const { writes } = home({
    [preview]: { groups: [{ label: "Cargo", count: 1, bytes: null }], token: "invalid", partial: false },
  });
  expect(await screen.findByText("캐시를 점검하지 못했습니다.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "캐시 정리하기" })).toBeNull();
  expect(writes).toEqual([]);
});

it("keeps tool occupancy and execution independent of one-click files", async () => {
  const path = "maintenance/clean-now/tools";
  const { writes, reads } = home({
    [preview]: { groups, token: "file-only", partial: false },
    [path]: { items: [{ tool: "npm", token: "npm-only", bytes: 8 * 1024 ** 3 }], partial: false },
    [path + "/run"]: { tool: "npm", outcome: "completed", free_delta_bytes: null },
  });
  expect(await screen.findByText("1.5 GiB")).toBeVisible();
  expect(reads).not.toContain(path);
  fireEvent.click(screen.getByRole("button", { name: "개발 도구 캐시" }));
  const clean = await screen.findByRole("button", { name: "npm 정리" });
  expect(screen.getByText(/8.0 GiB 사용 중/)).toBeVisible();
  expect(writes).toEqual([]);
  fireEvent.click(clean);
  fireEvent.click(clean);
  expect(await screen.findByText(/npm 명령 완료/)).toHaveTextContent("여유 공간 변화 미확인");
  expect(writes).toEqual([["POST", path + "/run", { token: "npm-only" }]]);
});

it("opens the proposal's destination and exposes restoration separately", async () => {
  home({
    [preview]: { groups: [], token: null, partial: false },
    "steward/storage-proposals": { items: [{ id: "i", kind: "large", destination: "installers",
      summary: "설치 파일", evidence: ["측정한 크기 1 GiB"] }] },
  });
  fireEvent.click(await screen.findByRole("button", { name: "검토하기" }));
  expect(screen.getByRole("button", { name: "정리 내역과 복원" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "설치 파일 보기" }));
  expect(window.location.search).toContain("subtab=installers");
});

it("distinguishes a failed restore from skipping an untouched cache", async () => {
  home({
    [preview]: { groups, token: "restore", partial: false },
    [run]: { deleted_count: 0, deleted_bytes: 0, skipped_count: 2, unrestored_files: 1, free_delta_bytes: 0 },
  });
  fireEvent.click(await screen.findByRole("button", { name: "캐시 정리하기" }));
  expect(await screen.findByText(/원래 이름으로 복구하지 못한 파일 1개/)).toBeVisible();
  expect(screen.queryByText(/모두 건너뛰었습니다/)).toBeNull();
});

it("separates occupied bytes from the action and rechecks when a running app exits", async () => {
  const { data, writes } = home({ [preview]: {
    groups: [], token: null, partial: false,
    exclusions: [
      { label: "Chrome", reason: "busy", action: "recheck", occupied_bytes: 4 * 1024 ** 3 },
      { label: "Ollama", reason: "update", action: "keep", occupied_bytes: 238000000 },
      { label: "Claude", reason: "format", action: "keep", occupied_bytes: null },
    ],
  } });
  const card = within(await screen.findByRole("region", { name: "캐시 정리" }));
  expect(await card.findByText(/Chrome.*4.0 GiB/)).toBeVisible();
  expect(card.queryByRole("button", { name: "캐시 정리하기" })).toBeNull();
  fireEvent.click(card.getByText(/제외 이유/));
  expect(card.getByText(/Ollama.*업데이트/)).toBeVisible();
  expect(card.getByText(/Claude.*형식/)).not.toHaveTextContent("0 B");
  data[preview] = { groups, token: "fresh", partial: false,
    exclusions: [{ label: "Clang", reason: "busy", action: "recheck", occupied_bytes: 1024 ** 3 }] };
  fireEvent.click(card.getByRole("button", { name: "다시 점검" }));
  expect(await card.findByText("1.5 GiB")).toBeVisible();
  expect(card.getByText(/Clang.*1.0 GiB/)).toBeVisible();
  expect(card.queryByText(/Chrome/)).toBeNull();
  expect(writes).toEqual([]);
});

it("explains an incomplete open-file check and offers only recheck", async () => {
  home({[preview]: new Response(JSON.stringify({code: "E_VALIDATION_ERROR", message:"failed",
    details: {subcode:"E_CACHE_OPEN_FILES_INCOMPLETE"}}), {status:400, headers:{"content-type":"application/json"}})});
  expect(await screen.findByText(/열린 파일을 확인하지 못했습니다/)).toBeVisible();
  expect(screen.queryByRole("button", {name:"캐시 정리하기"})).toBeNull();
  expect(screen.getByRole("button", {name:"다시 점검"})).toBeEnabled();
});

it("shows tool-specific reasons even when no command can run", async () => {
  const { writes } = home({
    [preview]: { groups: [], token: null, partial: false },
    "maintenance/clean-now/tools": { items: [], partial: true, exclusions: [
      { label: "pnpm v10", reason: "unsupported", action: "keep", occupied_bytes: 1024 ** 3 },
      { label: "uv", reason: "protected", action: "keep", occupied_bytes: null },
      { label: "npm", reason: "busy", action: "recheck", occupied_bytes: 1024 },
    ] },
  });
  await screen.findByText("정리할 캐시가 없습니다.");
  fireEvent.click(screen.getByRole("button", {name: "개발 도구 캐시"}));
  expect(await screen.findByText(/npm.*1.0 KiB/)).toBeVisible();
  fireEvent.click(screen.getByText(/제외 이유/));
  expect(screen.getByText(/pnpm v10.*미지원 버전/)).toBeVisible();
  expect(screen.getByText(/uv.*보호 대상/)).not.toHaveTextContent("0 B");
  expect(screen.getByRole("button", {name: "도구 다시 점검"})).toBeEnabled();
  expect(writes).toEqual([]);
});

it("confirms one installer separately and never adds it to the cache amount", async () => {
  const path = "maintenance/clean-now/ollama";
  const { writes } = home({
    [preview]: { groups, token: "cache-only", partial: false },
    [path]: { version: "0.40.25", bytes: 200 * 1024 ** 2, token: "zip-only" },
    [path + "/run"]: { deleted_count: 1, deleted_bytes: 200 * 1024 ** 2, skipped_count: 0, free_delta_bytes: null },
  });
  const section = within(await screen.findByRole("region", { name: "Ollama 설치 파일" }));
  expect(screen.queryByText(/검토할 제안이 없습니다/)).toBeNull();
  expect(section.getByText(/0.40.25/)).toHaveTextContent("200.0 MiB");
  expect(await screen.findByText("1.5 GiB")).toBeVisible();
  fireEvent.click(section.getByRole("button", { name: "검토하기" }));
  expect(writes).toEqual([]);
  fireEvent.click(section.getByRole("button", { name: "ZIP 영구 삭제" }));
  expect(await section.findByText(/1개 삭제/)).toHaveTextContent("200.0 MiB");
  expect(section.queryByRole("button", { name: "ZIP 영구 삭제" })).toBeNull();
  expect(writes).toEqual([["POST", path + "/run", { token: "zip-only" }]]);
});
