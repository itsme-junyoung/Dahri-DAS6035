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
    "steward/growth": { items: [] },
    care: { items: [], recent: [], rules: [] },
    ...responses,
  };
  const writes: unknown[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = url.split("?")[0].replace("/api/v1/", "");
    if (init.method !== "GET") writes.push([init.method, path, init.body && JSON.parse(String(init.body))]);
    const value = await data[path];
    return value instanceof Response ? value.clone() : Response.json(value ?? []);
  });
  render(<App enableSse={false} />);
  return { data, writes };
}

beforeEach(() => { window.history.replaceState({}, "", "/"); });
afterEach(() => { vi.unstubAllGlobals(); });

it("shows the irreversible cache scope before one click and reports skipped files separately from disk change", async () => {
  let finish!: (result: unknown) => void;
  const { writes } = home({
    [preview]: { groups, token: "only-this-preview", partial: false },
    [run]: new Promise(resolve => { finish = resolve; }),
  });
  const clean = await screen.findByRole("button", { name: "지금 정리" });
  const card = within(screen.getByRole("region", { name: "캐시 정리" }));
  expect(card.getByText("1.5 GiB")).toBeVisible();
  expect(card.getByText(/Homebrew/)).toHaveTextContent("2개");
  expect(card.getByText(/Cargo/)).toHaveTextContent("1개");
  expect(clean).toHaveAccessibleDescription(/되돌릴 수 없습니다/);
  expect(writes).toEqual([]);
  fireEvent.click(clean);
  fireEvent.click(clean);
  expect(writes).toEqual([["POST", run, { token: "only-this-preview" }]]);
  expect(screen.getByTestId("nav-insights")).toBeDisabled();
  await act(async () => finish({ deleted_count: 2, deleted_bytes: 1024 ** 3, skipped_count: 1, free_delta_bytes: -(1024 ** 2) }));
  expect(card.getByText(/2개 삭제/)).toHaveTextContent("1.0 GiB");
  expect(card.getByText(/1개 건너뜀/)).toBeVisible();
  expect(card.getByText(/여유 공간 변화/)).toHaveTextContent("−1.0 MiB");
  expect(card.queryByRole("button", { name: "지금 정리" })).toBeNull();
  expect(screen.getByTestId("nav-insights")).toBeEnabled();
});

it("requires a fresh check after expiry, distinguishing incomplete checks, errors and no eligible files", async () => {
  const { writes, data } = home({
    [preview]: { groups, token: "expired", partial: true },
    [run]: new Response("", { status: 403 }),
  });
  expect(await screen.findByText(/일부 캐시만 점검/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "지금 정리" }));
  expect(await screen.findByText(/다시 점검해 주세요/)).toBeVisible();
  const check = () => fireEvent.click(screen.getByRole("button", { name: "다시 점검" }));
  data[preview] = new Response("", { status: 503 });
  check();
  expect(await screen.findByText("캐시를 점검하지 못했습니다.")).toBeVisible();
  data[preview] = { groups: [], token: null, partial: true };
  check();
  expect(await screen.findByText(/일부 캐시만 점검/)).toBeVisible();
  data[preview] = { groups: [], token: null, partial: false };
  check();
  expect(await screen.findByText("지금 정리할 캐시가 없습니다.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "지금 정리" })).toBeNull();
  expect(writes).toEqual([["POST", run, { token: "expired" }]]);
});

it("keeps protected growth out of cleanable bytes, hides only this observation and opens storage for review", async () => {
  const storage = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: storage.get.bind(storage), setItem: storage.set.bind(storage) });
  const item = {
    id: "work-1", kind: "worktrees", label: "Codex 작업 폴더",
    previous_at: "2026-12-15T09:00:00Z", measured_at: "2026-12-18T09:00:00Z",
    current_bytes: 4 * 1024 ** 3, delta_bytes: 2 * 1024 ** 3,
    advice: "작업 폴더는 보호합니다. 변경 사항과 병합 여부를 확인하세요.",
  };
  const { writes } = home({
    [preview]: { groups, token: "for-cache-only", partial: false },
    "steward/growth": { items: [item, { ...item, id: "work-2", label: "Claude 작업 폴더" }] },
  });
  const growth = within(await screen.findByRole("region", { name: "따리의 제안" }));
  expect(growth.getByText(/Codex 작업 폴더/)).toBeVisible();
  expect(growth.getByText(/12\. 15\./)).toHaveTextContent("12. 18.");
  expect(growth.getByText(/현재 4.0 GiB/)).toBeVisible();
  expect(growth.getByText("+2.0 GiB")).toBeVisible();
  expect(growth.getByText(item.advice)).toBeVisible();
  expect(within(screen.getByRole("region", { name: "캐시 정리" })).getByText("1.5 GiB")).toBeVisible();
  fireEvent.click(growth.getByRole("button", { name: "이번 제안 보류" }));
  expect(growth.queryByText(/Codex 작업 폴더/)).toBeNull();
  expect(growth.getByText(/Claude 작업 폴더/)).toBeVisible();
  fireEvent.click(growth.getByRole("button", { name: "저장 공간 분석" }));
  expect(window.location.pathname).toBe("/storage");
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
  fireEvent.click(await screen.findByRole("button", { name: "지금 정리" }));
  expect(await screen.findByText("3개 모두 건너뛰었습니다.")).toBeVisible();
  expect(screen.getByText("여유 공간 변화 미확인")).toBeVisible();
});

it("retains the active review and lets users inspect growth without deferring another suggestion", async () => {
  const item = {
    id: "one", label: "다운로드", kind: "storage",
    previous_at: "2026-12-15T09:00:00Z", measured_at: "2026-12-18T09:00:00Z",
    current_bytes: 4 * 1024 ** 3, delta_bytes: 2 * 1024 ** 3,
    advice: "저장 공간 분석에서 늘어난 항목을 확인하세요.",
  };
  const { writes } = home({
    [preview]: { groups, token: "available", partial: false },
    "steward/growth": { items: [item, { ...item, id: "two", label: "프로젝트" }] },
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
    "steward/growth": new Response("", { status: 503 }),
    conversation: { kind: "reply", text: "확인했습니다." },
  });
  expect(await screen.findByText("사용량 변화를 확인하지 못했습니다.")).toBeVisible();
  data["steward/growth"] = { items: [] };
  fireEvent.click(screen.getByRole("button", { name: "사용량 다시 확인" }));
  fireEvent.click(screen.getByRole("button", { name: "지금 정리" }));
  expect(await screen.findByText("정리 결과를 확인하지 못했습니다.")).toBeVisible();
  expect(screen.queryByText("사용량 변화를 확인하지 못했습니다.")).toBeNull();
  expect(screen.queryByRole("button", { name: "지금 정리" })).toBeNull();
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
  expect(screen.queryByRole("button", { name: "지금 정리" })).toBeNull();
  expect(writes).toEqual([]);
});
