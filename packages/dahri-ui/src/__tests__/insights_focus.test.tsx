import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { dahriApi } from "../lib/apiClient";
import type { StewardInsightItem, StewardStatusResponse, WatchSubjectSummary } from "../lib/types";
import { InsightsView } from "../views/InsightsView";

const status: StewardStatusResponse = {
  enabled: true, scheduler_running: true, low_power_mode: false, watched_subject_count: 2,
  unread_insight_count: 1, active_routine_count: 0, notifications_sent_today: 1, daily_notification_cap: 3,
  in_quiet_hours: false, has_synthetic_data: false, degraded_disk_full: false, app_remnants_count: 0,
  last_tick_at: "2026-12-15T10:00:00Z",
};
const subject: WatchSubjectSummary = {
  subject_id: "app:docker", label_ko: "Docker", kind: "app", recipe_ids: ["docker_builder_prune"],
  muted: false, sensitivity_multiplier: 1, is_synthetic: false, sparkline_points: [],
  latest_status: "complete", latest_measured_at: "2026-12-14T01:00:00Z",
};
const item: StewardInsightItem = {
  id: "i1", subject_id: subject.subject_id, subject_label_ko: "Docker", kind: "growth_spike", severity: "info",
  status: "new", created_at: "2026-12-13T01:00:00Z", title_ko: "빌드 캐시가 2 GB 늘었어요",
  body_ko: "", measurement_status: "complete", is_synthetic: false, top_children: [], sparkline_points: [],
};
afterEach(() => vi.restoreAllMocks());

it("separates alert time, completed measurements and attempts, and only inspects a selected alert", async () => {
  const user = userEvent.setup();
  vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue([subject,
    { ...subject, subject_id: "app:other", latest_status: "partial", latest_measured_at: status.last_tick_at },
  ]);
  vi.spyOn(dahriApi, "listStewardInsights").mockImplementation(async p => p?.bucket === "active" ? [item] : []);
  const inspect = vi.spyOn(dahriApi, "applyStewardInsightAction").mockResolvedValue(item);
  const preview = vi.fn();
  render(<InsightsView status={status} focusId={null} refreshSeq={0} measuring={false} onMeasure={vi.fn()}
    onOpenStorage={vi.fn()} onOpenRecipePreview={preview} onChanged={vi.fn()} onNotify={vi.fn()} />);
  const card = await screen.findByRole("article");
  expect(screen.queryByText(/오늘 알림/)).toBeNull();
  expect(screen.getByText(/최근 측정/)).toHaveAttribute("datetime", subject.latest_measured_at);
  expect(screen.getByText(/일부 항목/)).toBeVisible();
  expect(within(card).getByText(/알림 시각/)).toHaveAttribute("datetime", item.created_at);
  expect(inspect).not.toHaveBeenCalled();
  await user.click(within(card).getByRole("button", { name: "정리 미리보기" }));
  expect(preview).toHaveBeenCalledWith(expect.objectContaining({ recipeId: "docker_builder_prune", insightId: item.id }));
  expect(inspect).toHaveBeenCalledWith(item.id, { action: "inspect" });
  screen.getByRole("tab", { name: "확인 필요" }).focus();
  await user.keyboard("{ArrowRight}");
  expect(await screen.findByText("보류 중인 알림이 없어요.")).toBeVisible();
  expect(screen.getByRole("tab", { name: "보류 중" })).toHaveFocus();
});

it("does not call an incomplete check a success or use a sample date", async () => {
  vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue([
    { ...subject, latest_status: "unavailable" },
    { ...subject, subject_id: "demo", is_synthetic: true },
    { ...subject, subject_id: "future", latest_measured_at: "2099-12-31T10:00:00Z" },
  ]);
  vi.spyOn(dahriApi, "listStewardInsights").mockResolvedValue([]);
  render(<InsightsView status={status} focusId={null} refreshSeq={0} measuring={false} onMeasure={vi.fn()}
    onOpenStorage={vi.fn()} onOpenRecipePreview={vi.fn()} onChanged={vi.fn()} onNotify={vi.fn()} />);
  expect(await screen.findByText("점검을 마치지 못했어요")).toBeVisible();
  expect(screen.queryByText(/최근 측정|새로 챙길 알림이 없어요/)).toBeNull();
});
