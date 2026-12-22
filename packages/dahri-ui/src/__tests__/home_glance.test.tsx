import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { dahriApi } from "../lib/apiClient";

function home(status: Record<string, unknown> | null, review = false, connected = true) {
  window.history.replaceState({}, "", "/");
  const data: Record<string, unknown> = {
    "conversation/provider": { configured: true, provider: "profile", model: "test:4b" },
    inbox: review ? [{ batch_id: "demo", plan_id: "demo", is_sandbox: true, status: "AWAITING_APPROVAL" }] : [],
    governance: { w1_managed_roots: connected ? [{ path: "/Notes" }] : [], onboarding_completed: true },
    care: { items: [], recent: [], rules: [] },
    health: { status: "ok", omlx_ok: true },
    "steward/status": status && { enabled: true, scheduler_running: true, unread_insight_count: 0, ...status },
  };
  vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
    const path = new URL(String(input), window.location.href).pathname.replace("/api/v1/", "");
    return data[path] === null ? new Response("", { status: 503 }) : Response.json(data[path] ?? []);
  });
  render(<App enableSse={false} />);
  return within(screen.getByTestId("personal-home"));
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("puts review before unread news and the composer, keeping both links and the last attempt after 나중에", async () => {
  const user = userEvent.setup();
  const tick = "2026-12-10T04:07:00.000000Z";
  const view = home({ last_tick_at: tick, unread_insight_count: 2 }, true);
  const review = await view.findByRole("button", { name: "제안 살펴보기" });
  const news = view.getByRole("button", { name: "알림 보기" });
  expect(view.getByRole("heading", { level: 1 })).toHaveTextContent("샘플 1건");
  expect(news).toHaveTextContent("읽지 않은 알림 2건");
  expect(review).toAppearBefore(news);
  expect(news).toAppearBefore(view.getByRole("textbox"));
  await user.click(view.getByRole("button", { name: "나중에" }));
  const local = new Date(tick).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  expect(view.getByText(/최근 점검 시도/)).toHaveTextContent(local);
  expect(review).toBeEnabled();
  await user.click(news);
  expect(window.location.pathname).toBe("/insights");
});

it("discards the last attempt and unread count if a subsequent status lookup fails", async () => {
  const view = home({ last_tick_at: "2026-12-10T04:07:00Z", unread_insight_count: 2 });
  expect(await view.findByText(/최근 점검 시도/)).toBeVisible();
  expect(view.getByRole("heading", { level: 1 })).toHaveTextContent("읽지 않은 알림 2건");
  vi.spyOn(dahriApi, "getStewardStatus").mockRejectedValueOnce(new Error("offline"));
  fireEvent(window, new PopStateEvent("popstate"));
  expect(await view.findByText("저장 공간 점검 상태를 불러오지 못했어요")).toBeVisible();
  expect(view.queryByText(/최근 점검 시도|읽지 않은 알림/)).toBeNull();
  expect(view.getByRole("button", { name: "알림 보기" })).toBeEnabled();
  await userEvent.click(view.getByRole("button", { name: "점검 상태 다시 확인" }));
  expect(await view.findByText(/최근 점검 시도/)).toBeVisible();
});

it("opens on useful Mac checks without an empty folder or notification prompt", async () => {
  const view = home({}, false, false);
  expect(await view.findByRole("heading", { name: "Mac에서 무엇을 확인할까요?" })).toBeVisible();
  expect(view.getByRole("button", { name: "남은 저장 공간" })).toBeEnabled();
  expect(view.queryByRole("button", { name: "알림 보기" })).toBeNull();
  expect(view.queryByRole("button", { name: "나중에" })).toBeNull();
});

it("only states there are no proposals after the relevant reads have succeeded", async () => {
  const view = home({});
  expect(await view.findByRole("heading", { name: "검토할 파일이 없습니다" })).toBeVisible();
  expect(view.getByRole("button", { name: "알림 보기" })).toBeEnabled();
});

it.each([
  [{ degraded_disk_full: true, enabled: false }, "디스크 공간이 부족해요"],
  [{ enabled: false, scheduler_running: false }, "자동 저장 공간 점검이 꺼져 있어요"],
  [{ scheduler_running: false }, "자동 저장 공간 점검이 잠시 멈췄어요"],
  [{}, "첫 점검을 기다리고 있어요"],
  [{ last_tick_at: "2026-02-30T00:00:00Z" }, "점검 시각을 확인할 수 없어요"],
  [null, "저장 공간 점검 상태를 불러오지 못했어요"],
] as const)("shows the appropriate storage check state for %j", async (status, message) => {
  const view = home(status, true);
  expect(await view.findByText(message, { exact: false })).toBeVisible();
  expect(view.queryByText(/최근 점검 시도|Invalid Date/)).toBeNull();
  expect(view.getByRole("button", { name: "제안 살펴보기" })).toBeEnabled();
});
