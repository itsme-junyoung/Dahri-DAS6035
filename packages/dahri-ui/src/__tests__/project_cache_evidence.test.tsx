import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { MacCare, type Care } from "../views/MacCare";

it.each([false, true])("distinguishes observed disk growth from files awaiting approval (detail=%s)", isPinned => {
  const explanation = "12월 15일 10:00부터 10:30까지 빌드 캐시 2개의 디스크 사용량이 40.0 MiB 늘었어요.";
  const decide = vi.fn<Care["decide"]>();
  const care: Partial<Care> = {
    isPinned, decide,
    item: {
      id: "cache", kind: "project", status: "pending", project_name: "Demo", count: 2,
      label: "Demo 빌드 캐시", title: "Demo의 빌드 캐시를 비울까요?", reason: "", action: "응, 비워 줘",
      scope_label: "Demo", can_auto: false, insight_id: "project", can_rename: false, automatic: false,
      batch_id: null, message: "", updated_at: "2026-12-15T01:30:00Z",
      total_bytes: Math.round(654.2 * 1024 ** 2), explanation, details: [], same_volume: true,
      source_location: "/work/Demo", quarantine_location: "/work/restore",
    },
  };
  render(<MacCare care={care as Care} manage={vi.fn()} waiting={false} onReply={vi.fn()} />);
  expect(screen.getByText(explanation)).toBeVisible();
  expect(screen.getByText("파일 크기")).toBeVisible();
  expect(screen.getByText("654.2 MiB")).toBeVisible();
  expect(screen.getByText(/복원 대기함.*바로 여유 공간이 늘지는 않아요/)).toBeVisible();
  expect(screen.queryByRole("button", { name: /개 옮기기/ })).toBeNull();
  if (isPinned) expect(screen.getByText(/옮길 항목을 확인하지 못했어요/)).toBeVisible();
  else expect(screen.getByRole("button", { name: "옮길 항목 고르기" })).toBeEnabled();
  expect(decide).not.toHaveBeenCalled();
});

it("leaves every cache unchecked on repeated regrowth and never widens a selection on refresh", () => {
  const item: NonNullable<Care["item"]> = {
    id: "all", kind: "project", status: "pending", count: 2,
    label: "Demo 빌드 캐시", title: "Demo", reason: "", action: "", scope_label: "Demo",
    can_auto: false, can_rename: false, insight_id: "demo", automatic: false, batch_id: null, message: "", updated_at: "",
    details: [], same_volume: true, recurring_cache_indices: [0, 1],
    source_location: "/work/Demo", quarantine_location: "/work/restore",
    targets: ["a", "b"].map(name => ({
      name, kind: "build_cache", source_path: "/work/Demo/" + name, size_bytes: 128, selection_key: name, recommended: false,
    })),
  };
  const view = (row: typeof item) => <MacCare care={{ item: row, isPinned: true } as Care}
    manage={vi.fn()} waiting={false} onReply={vi.fn()} />;
  const { rerender } = render(view(item));
  expect(screen.getAllByRole("checkbox", { checked: false })).toHaveLength(2);
  expect(screen.queryByRole("button", { name: /개 옮기기/ })).toBeNull();
  expect(screen.getByRole("button", { name: "아니, 그대로 둬" })).toHaveClass("talk-primary");
  rerender(view({ ...item, recurring_cache_indices: [], targets: item.targets?.map(t => ({
    ...t, recommended: true, selection_key: t.selection_key + "-updated",
  })) }));
  expect(screen.queryByRole("button", { name: /개 옮기기/ })).toBeNull();
  expect(screen.getByText(/목록이 달라졌어요/)).toBeVisible();
});
