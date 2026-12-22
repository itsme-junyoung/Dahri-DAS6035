import { useState } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { RecipePreviewDialog } from "../components/steward/RecipePreviewDialog";
import { PersonalReviewDialog } from "../components/steward/PersonalReviewDialog";
import { MacNotifications, NotificationOffer } from "../components/steward/MacNotifications";
import { InsightCard } from "../components/steward/InsightCard";
import { dahriApi } from "../lib/apiClient";
import type { PersonalTopic, RecipePreviewTarget, StewardConfig, StewardInsightItem, StewardStatusResponse, WatchSubjectSummary } from "../lib/types";
import { InsightsView } from "../views/InsightsView";
import { InsightEvidence } from "../views/InsightEvidence";

const status: StewardStatusResponse = {
  enabled: true, scheduler_running: true, low_power_mode: false, watched_subject_count: 1,
  unread_insight_count: 0, active_routine_count: 0, notifications_sent_today: 1, daily_notification_cap: 3,
  in_quiet_hours: false, has_synthetic_data: false, degraded_disk_full: false, app_remnants_count: 0,
};
const subject: WatchSubjectSummary = {
  subject_id: "app:docker", label_ko: "Docker Desktop", kind: "app", recipe_ids: ["docker_builder_prune"],
  muted: false, sensitivity_multiplier: 1, is_synthetic: false, sparkline_points: [],
};
const insight: StewardInsightItem = {
  id: "ins_test", subject_id: "app:docker", subject_label_ko: "Docker Desktop", kind: "churn_cycle", severity: "info",
  status: "new", created_at: "2026-12-11T01:00:00Z", title_ko: "Docker Desktop 정리 패턴을 찾았어요",
  body_ko: "빌드 캐시가 반복해서 늘고 있어요.", measurement_status: "complete", recommended_interval_days: 7,
  recommended_recipe_id: "docker_builder_prune", is_synthetic: false, top_children: [], sparkline_points: [],
  payload: { measurement_status: "complete", completed_by_user: false, top_children: [] },
};
const config: StewardConfig = {
  enabled: true, inactive_cache_days: 30, sample_interval_minutes: 30, volume_interval_minutes: 5, daily_notification_cap: 3,
  quiet_hours: "22:00-09:00", cooldown_hours: 24, sensitivity_preset: "conservative", proactive_screenshot_care: false,
  trash_sentinel_enabled: true, measure_icloud: false, mac_notifications_enabled: true, mac_notification_topics: ["low", "cache", "storage", "remnants"], trash_sentinel_watch_trash: false,
};
const props = {
  status, focusId: null, refreshSeq: 0, measuring: false, onMeasure: vi.fn(), onOpenStorage: vi.fn(),
  onOpenRecipePreview: vi.fn(), onChanged: vi.fn(), onNotify: vi.fn(),
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue([subject]);
  vi.spyOn(dahriApi, "listStewardInsights").mockResolvedValue([]);
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); window.history.replaceState(null, "", "/"); });

describe("따리 소식", () => {
  it("keeps disabled, initial observation, clear and historical buckets distinct", async () => {
    const user = userEvent.setup();
    const { rerender } = render(<InsightsView {...props} status={{ ...status, enabled: false }} />);
    expect(await screen.findByRole("button", { name: "자동 점검 켜기" })).toBeVisible();
    rerender(<InsightsView {...props} />);
    await user.click(await screen.findByRole("button", { name: "지금 한 번 측정하기" }));
    expect(props.onMeasure).toHaveBeenCalledOnce();
    vi.mocked(dahriApi.listStewardSubjects).mockResolvedValue([{ ...subject, sparkline_points: [
      { measured_at: "2026-12-10T00:00:00Z", bytes: 10, method: "docker_df", status: "complete" },
      { measured_at: "2026-12-11T00:00:00Z", bytes: 22, method: "docker_df", status: "complete" },
    ] }]);
    rerender(<InsightsView {...props} refreshSeq={1} />);
    expect(await screen.findByRole("heading", { name: "새로 챙길 알림이 없어요" })).toBeVisible();
    await user.click(screen.getByRole("tab", { name: "보류 중" }));
    expect(await screen.findByText("보류 중인 알림이 없어요.")).toBeVisible();
    await user.keyboard("{ArrowRight}");
    expect(await screen.findByText("지난 알림이 아직 없어요.")).toBeVisible();
  });

  it("opens an archived deep link beyond the visible page, then respects a manually selected filter", async () => {
    const user = userEvent.setup();
    const archived = { ...insight, status: "acted" as const };
    vi.mocked(dahriApi.listStewardInsights).mockImplementation(async (params) => params?.id === insight.id ? [archived] : []);
    render(<InsightsView {...props} focusId={insight.id} />);
    const card = await screen.findByRole("article", { name: insight.title_ko });
    await waitFor(() => expect(card).toHaveFocus());
    expect(screen.getByRole("tab", { name: "지난 알림" })).toHaveAttribute("aria-selected", "true");
    await user.click(screen.getByRole("tab", { name: "확인 필요" }));
    expect(await screen.findByText("아직 지켜본 시간이 짧아요")).toBeVisible();
  });

  it("applies the chosen repeat interval and keeps demo insights read-only", async () => {
    const user = userEvent.setup();
    const apply = vi.spyOn(dahriApi, "applyStewardInsightAction").mockResolvedValue({ ...insight, status: "acted" });
    const { rerender } = render(<InsightCard {...props} item={insight} />);
    await user.selectOptions(screen.getByRole("combobox", { name: "알림 주기" }), "14");
    await user.click(screen.getByRole("button", { name: "14일마다 알림 받기" }));
    expect(apply).toHaveBeenCalledWith(insight.id, { action: "accept_routine", interval_days: 14 });
    rerender(<InsightCard {...props} item={{ ...insight, is_synthetic: true }} />);
    expect(screen.getByText("데모 데이터")).toBeVisible();
    expect(screen.queryByRole("button", { name: /알림 받기/ })).toBeNull();
    await user.click(screen.getByRole("button", { name: "추세 보기" }));
    expect(props.onOpenStorage).toHaveBeenCalledOnce();
    expect(apply).toHaveBeenCalledOnce();
  });

  it("puts measured child increases first, labels current totals and never plots partial readings as dips", () => {
    const item: StewardInsightItem = { ...insight, kind: "growth_spike", measurement_status: "partial",
      top_children: [
        { name: "기존 항목", path: "/existing", bytes: 9000 },
        { name: "증가한 항목", path: "/changed", bytes: 250, delta_bytes: 100 },
        { name: "덜 읽은 항목", path: "/incomplete", bytes: 25, delta_bytes: -400 },
      ],
      sparkline_points: [
        { measured_at: "2026-12-08T00:00:00Z", bytes: 500, method: "path_walk", status: "complete" },
        { measured_at: "2026-12-09T00:00:00Z", bytes: 200, method: "path_walk", status: "partial" },
        { measured_at: "2026-12-10T00:00:00Z", bytes: 600, method: "path_walk", status: "complete" },
      ],
    };
    const { rerender } = render(<InsightCard {...props} item={item} />);
    const rows = screen.getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("증가한 항목최소 +100 B");
    expect(rows[1]).toHaveTextContent("기존 항목현재 최소 8.8 KB");
    expect(rows[2]).toHaveTextContent("덜 읽은 항목현재 최소 25 B");
    const chart = screen.getByRole("img", { name: /전체 측정값 기준.*500 B.*600 B.*100 B 증가/ });
    expect(chart.querySelector("polyline")?.getAttribute("points")?.split(" ")).toHaveLength(2);
    rerender(<InsightCard {...props} item={{ ...item, sparkline_points: item.sparkline_points!.slice(0, 2) }} />);
    expect(screen.getByText("전체 측정 대기 중")).toBeVisible();
    expect(screen.queryByRole("img", { name: /추세/ })).toBeNull();
  });

  it("re-enables notifications from the mute toast and submits labeled quiet-hour settings", async () => {
    const user = userEvent.setup();
    vi.spyOn(dahriApi, "getStewardSettings").mockResolvedValue(config);
    const update = vi.spyOn(dahriApi, "updateStewardSettings").mockResolvedValue({ ...config, daily_notification_cap: 6 });
    vi.spyOn(dahriApi, "applyStewardInsightAction").mockResolvedValue({ ...insight, status: "dismissed" });
    const unmute = vi.spyOn(dahriApi, "patchStewardSubjectPrefs").mockResolvedValue(subject);
    vi.mocked(dahriApi.listStewardSubjects).mockResolvedValue([subject, {
      ...subject, subject_id: "personal:cache_inactive:docker:local", label_ko: "Docker 빌드 캐시", muted: true,
    }]);
    vi.mocked(dahriApi.listStewardInsights).mockResolvedValue([{ ...insight, kind: "growth_spike" }]);
    render(<InsightsView {...props} />);
    await user.click(await screen.findByRole("button", { name: "그만 알리기" }));
    const [, , undo] = props.onNotify.mock.lastCall!;
    await undo.onClick();
    expect(unmute).toHaveBeenCalledWith(subject.subject_id, { muted: false });
    await user.click(screen.getByRole("button", { name: "알림 설정" }));
    const settings = await screen.findByRole("region", { name: "알림 설정" });
    await user.selectOptions(await within(settings).findByLabelText("하루 최대 알림 수"), "6");
    expect(within(settings).getByText("오늘 알림 1 / 3건")).toBeVisible();
    expect(within(settings).getByLabelText("조용한 시간 시작")).toHaveValue("22:00");
    expect(within(settings).getByLabelText("조용한 시간 종료")).toHaveValue("09:00");
    const days = within(settings).getByLabelText("오래된 빌드 캐시 기준 (일)");
    expect(days).toHaveValue(30);
    await user.clear(days); await user.type(days, "366");
    await user.click(within(settings).getByRole("button", { name: "설정 저장" }));
    expect(update).not.toHaveBeenCalled();
    await user.clear(days); await user.type(days, "21");
    await user.click(within(settings).getByRole("button", { name: "설정 저장" }));
    expect(update).toHaveBeenCalledWith(expect.objectContaining({ daily_notification_cap: 6, inactive_cache_days: 21 }));
    expect(update.mock.calls[0][0]).not.toHaveProperty("mac_notification_topics");
    await user.click(within(settings).getByRole("button", { name: "다시 알림 받기" }));
    expect(unmute).toHaveBeenCalledWith("personal:cache_inactive:docker:local", { muted: false });
  });

  function personal(topic: PersonalTopic): StewardInsightItem {
    return { ...insight, id: "ins_personal", subject_id: "personal:test", kind: "personal_suggestion",
      recommended_recipe_id: topic === "build_cache" ? "path_quarantine" : null,
      payload: { ...insight.payload!, personal_topic: topic } };
  }

  it.skip("revalidates the exact screenshot plan, discloses its mixed scope, and returns keyboard focus on cancel", async () => {
    const user = userEvent.setup();
    vi.mocked(dahriApi.listStewardInsights).mockResolvedValue([personal("screenshots_pending")]);
    vi.spyOn(dahriApi, "applyStewardInsightAction").mockResolvedValue(insight);
    const item = { key: "opaque", eligible: false, label: "스크린샷.png", evidence_ko: "4일째 분류 대기", plan_id: "specific-plan", churn_demoted: false };
    const get = vi.spyOn(dahriApi, "getStewardPersonalReview").mockResolvedValue({ items: [item] });
    const open = vi.fn().mockResolvedValue(true);
    render(<InsightsView {...props} onOpenPlan={open} />);
    const trigger = await screen.findByRole("button", { name: "분류 미리보기" });
    await user.click(trigger);
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText(/그 계획에 있는 파일 전체/)).toBeVisible();
    expect(within(dialog).getByRole("button", { name: "닫기" })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(trigger).toHaveFocus();
    await user.click(trigger);
    get.mockResolvedValueOnce({ items: [], reason_ko: "이미 처리한 계획이에요." });
    await user.click(await screen.findByRole("button", { name: /분류 계획 보기/ }));
    expect(await screen.findByText("이미 처리한 계획이에요.")).toBeVisible();
    expect(open).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "항목 다시 확인" }));
    await user.click(await screen.findByRole("button", { name: /분류 계획 보기/ }));
    expect(open).toHaveBeenCalledWith("specific-plan");
    expect(props.onOpenRecipePreview).not.toHaveBeenCalled();
  });

  it.skip("opens last-open evidence only in Finder and never starts a cleanup preview", async () => {
    const user = userEvent.setup();
    const row = personal("screenshots_last_open");
    vi.mocked(dahriApi.listStewardInsights).mockResolvedValue([row]);
    vi.spyOn(dahriApi, "applyStewardInsightAction").mockResolvedValue(row);
    vi.spyOn(dahriApi, "getStewardPersonalReview").mockResolvedValue({
      items: [{ key: "opaque-file", eligible: false, label: "수업.png", evidence_ko: "마지막 열기 2026년 10월 9일", churn_demoted: false }],
    });
    const reveal = vi.spyOn(dahriApi, "revealStewardPersonalItem").mockResolvedValue({ revealed_path: "/local", executed: true });
    render(<InsightsView {...props} />);
    await user.click(await screen.findByRole("button", { name: "스크린샷 보기" }));
    await user.click(await screen.findByRole("button", { name: "수업.png Finder에서 보기" }));
    expect(reveal).toHaveBeenCalledWith(row.id, "opaque-file");
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(props.onOpenRecipePreview).not.toHaveBeenCalled();
  });

  it("requires an explicit cache selection and sends only its opaque keys through confirmation", async () => {
    const user = userEvent.setup();
    const row = personal("build_cache");
    vi.mocked(dahriApi.listStewardInsights).mockResolvedValue([row]);
    vi.spyOn(dahriApi, "applyStewardInsightAction").mockResolvedValue(row);
    vi.spyOn(dahriApi, "getStewardPersonalReview").mockResolvedValue({ items: [
      { key: "chosen", eligible: false, label: "테스트 빌드", evidence_ko: "다음 빌드 때 다시 생성", path: "/local/one", bytes: 800, churn_demoted: false },
      { key: "other", eligible: false, label: "앱 빌드", evidence_ko: "다음 빌드 때 다시 생성", path: "/local/two", bytes: 300, churn_demoted: false },
    ] });
    const preview = vi.spyOn(dahriApi, "previewStewardRecipe").mockResolvedValue({
      recipe_id: "path_quarantine", label_ko: "안전 비우기", reversible: true, reversibility_note_ko: "정리 내역에서 되돌릴 수 있어요.",
      estimated_reclaim_bytes: null, preview_summary_ko: "선택한 항목을 복원 대기함으로 옮겨요.", command_preview: [],
      preview_hash: "hash", nonce: "nonce", nonce_expires_at: new Date(Date.now() + 60000).toISOString(),
      available: true, paths: ["/server/resolved/path"], preview_items: [],
    });
    const run = vi.spyOn(dahriApi, "runStewardRecipe").mockResolvedValue({
      id: "run", recipe_id: "path_quarantine", preview_hash: "hash", started_at: "", status: "succeeded",
      summary_ko: "옮겼어요.", output_tail_redacted: "",
    });
    function Harness() {
      const [target, setTarget] = useState<RecipePreviewTarget | null>(null);
      return <><InsightsView {...props} onOpenRecipePreview={setTarget} />
        {target && <RecipePreviewDialog target={target} onClose={() => setTarget(null)} onNotify={props.onNotify} onComplete={vi.fn()} />}</>;
    }
    render(<Harness />);
    expect(await screen.findByText(/알림 당시의 디스크 사용량/)).toBeVisible();
    await user.click(await screen.findByRole("button", { name: "캐시 검토" }));
    const next = await screen.findByRole("button", { name: "선택한 항목 미리보기" });
    expect(next).toBeDisabled(); expect(preview).not.toHaveBeenCalled();
    await user.click(screen.getByRole("checkbox", { name: "테스트 빌드" }));
    await user.click(next);
    expect(preview).toHaveBeenCalledWith("path_quarantine", { insight_id: row.id, item_keys: ["chosen"] });
    expect(within(screen.getByRole("dialog")).queryByText("앱 빌드")).toBeNull();
    expect(run).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "복원 대기함으로 옮기기" }));
    expect(run).toHaveBeenCalledWith("path_quarantine", { insight_id: row.id, item_keys: ["chosen"], nonce: "nonce", preview_hash: "hash" });
  });

  it("routes the fifth navigation shortcut and preserves IME composition", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })));
    vi.spyOn(dahriApi, "getStewardStatus").mockResolvedValue({ ...status, unread_insight_count: 2 });
    render(<App enableSse={false} initialView="storage" storageViewSlot={<p>진단 화면</p>} />);
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "5", isComposing: true }));
    expect(screen.getByText("진단 화면")).toBeVisible();
    await user.keyboard("5");
    expect(await screen.findByRole("heading", { name: "저장 공간 알림" })).toBeVisible();
    expect(window.location.pathname).toBe("/insights");
    const link = screen.getByTestId("nav-insights");
    expect(link).toHaveAttribute("aria-current", "page");
    expect(within(link).getByText("2")).toBeInTheDocument();
  });

  it("renders plist-resolved Xcode labels, omits empty build-cache body copy, and aligns InsightCard footer controls", () => {
    const xcodeItem: StewardInsightItem = {
      ...insight,
      id: "ins_xcode",
      subject_id: "path:core_simulator",
      subject_label_ko: "Xcode 시뮬레이터",
      kind: "growth_spike",
      title_ko: "Xcode 시뮬레이터 · 24시간 기준 +2.1 GB",
      body_ko: "‘TheJuso-iPhone16 (iOS 27.2)’에서 2.1 GB 늘었습니다.",
      top_children: [
        {
          name: "EE036134-D151-4D2A-B572-49D82F574942",
          display_label_ko: "TheJuso-iPhone16 (iOS 27.2)",
          path: "/Users/example/Library/Developer/CoreSimulator/Devices/EE036134-D151-4D2A-B572-49D82F574942",
          bytes: 3_200_000_000,
          delta_bytes: 2_100_000_000,
        },
      ],
    };
    const { rerender } = render(<InsightCard {...props} item={xcodeItem} />);
    expect(screen.getByText("TheJuso-iPhone16 (iOS 27.2)")).toBeVisible();
    expect(screen.queryByText("EE036134-D151-4D2A-B572-49D82F574942")).toBeNull();
    expect(screen.getByRole("button", { name: "정리 미리보기" })).toHaveClass("steward-button", "steward-primary");
    expect(screen.getByRole("button", { name: /나중에/ })).toHaveClass("steward-footer-action");
    expect(screen.getByRole("button", { name: "그만 알리기" })).toHaveClass("steward-muted-action", "steward-footer-action");

    // Recurring churn_cycle select uses custom steward-select inside steward-select-wrap
    rerender(<InsightCard {...props} item={insight} />);
    const select = screen.getByRole("combobox", { name: "알림 주기" });
    expect(select).toHaveClass("steward-input", "steward-select");
    expect(select.parentElement).toHaveClass("steward-select-wrap");

    // Build-cache card omits redundant rebuild sentence when body_ko is empty
    const buildCacheCard: StewardInsightItem = {
      ...personal("build_cache"),
      title_ko: "빌드 캐시 2개 · 654.2 MiB",
      body_ko: "",
    };
    rerender(<InsightCard {...props} item={buildCacheCard} />);
    expect(screen.getByRole("heading", { name: "빌드 캐시 2개 · 654.2 MiB" })).toBeVisible();
    expect(screen.queryByText(/다음 빌드에서/)).toBeNull();

    // mole_growth badge shows canonical "시스템·앱 캐시" (never "Mole Clean")
    rerender(<InsightCard {...props} item={personal("mole_growth")} />);
    expect(screen.getByText("시스템·앱 캐시")).toBeVisible();
    expect(screen.queryByText(/Mole/)).toBeNull();
  });

  it("routes app_remnants in InsightCard, PersonalReviewDialog, and InsightEvidence directly to /storage?tab=apps", async () => {
    const user = userEvent.setup();
    const onOpenStorageTab = vi.fn();
    const remnantsInsight: StewardInsightItem = {
      ...personal("app_remnants"),
      id: "ins_remnants",
      subject_id: "app:oldapp",
      subject_label_ko: "OldApp",
      title_ko: "지운 앱 OldApp의 남은 파일이 있어요",
    };

    const { unmount } = render(
      <InsightCard
        {...props}
        item={remnantsInsight}
        onOpenStorageTab={onOpenStorageTab}
      />,
    );
    await user.click(screen.getByTestId("insight-remnants-apps-ins_remnants"));
    expect(onOpenStorageTab).toHaveBeenCalledWith("apps");
    unmount();

    vi.spyOn(dahriApi, "getStewardPersonalReview").mockResolvedValue({
      reason_ko: null,
      items: [
        {
          key: "rem-1",
          label: "~/Library/Caches/com.old.app",
          evidence_ko: "실제 앱 번들이 삭제됐어요",
          bytes: 50 * 1024 ** 2,
          eligible: true,
          churn_demoted: false,
        },
      ],
    });
    const onClose = vi.fn();
    render(
      <PersonalReviewDialog
        insight={remnantsInsight}
        onClose={onClose}
        onOpenPlan={vi.fn(async () => false)}
        onOpenRecipePreview={vi.fn()}
        onOpenStorageTab={onOpenStorageTab}
        onNotify={vi.fn()}
      />,
    );
    const reviewAppsBtn = await screen.findByTestId("remnants-open-apps-btn");
    await user.click(reviewAppsBtn);
    expect(onOpenStorageTab).toHaveBeenCalledWith("apps");

    render(
      <InsightEvidence
        item={remnantsInsight}
        review={{
          items: [
            {
              key: "rem-1",
              label: "~/Library/Caches/com.old.app",
              evidence_ko: "앱 삭제 후 남은 캐시",
              bytes: 1024 ** 2,
              eligible: true,
              churn_demoted: false,
            },
          ],
        }}
        busy={false}
        onClose={vi.fn()}
        onOpenStorageTab={onOpenStorageTab}
      />,
    );
    expect(screen.queryByText("마지막으로 연 기록")).toBeNull();
    await user.click(screen.getByTestId("evidence-open-apps-btn"));
    expect(onOpenStorageTab).toHaveBeenCalledWith("apps");
  });
});

describe("Mac notification consent", () => {
  it.each(["cache", "low"] as const)("only enables %s after an explicit choice", async topic => {
    const user = userEvent.setup();
    let access = "undecided";
    const postMessage = vi.fn(async ({ op }) => {
      if (op === "requestNotifications") access = "allowed";
      return access;
    });
    vi.stubGlobal("webkit", { messageHandlers: { dahriConversation: { postMessage } } });
    vi.spyOn(dahriApi, "getStewardSettings").mockResolvedValue(config);
    const update = vi.spyOn(dahriApi, "updateStewardSettings").mockResolvedValue(config);
    render(<NotificationOffer topic={topic} />);
    const button = await screen.findByRole("button", { name: /알림 받기/ });
    expect(postMessage.mock.calls.every(([msg]) => msg.op === "notificationStatus")).toBe(true);
    expect(update).not.toHaveBeenCalled();
    await user.click(button);
    expect(update).toHaveBeenCalledWith({ mac_notifications_enabled: true, mac_notification_topics: [topic] });
    expect(postMessage.mock.calls.filter(([msg]) => msg.op === "requestNotifications")).toHaveLength(1);
    await waitFor(() => expect(button).not.toBeInTheDocument());
  });

  it("pauses and restores only the selected topics", async () => {
    const user = userEvent.setup();
    const postMessage = vi.fn(async () => "allowed");
    vi.stubGlobal("webkit", { messageHandlers: { dahriConversation: { postMessage } } });
    let saved: StewardConfig = { ...config, mac_notification_topics: ["cache"] };
    vi.spyOn(dahriApi, "getStewardSettings").mockImplementation(async () => saved);
    vi.spyOn(dahriApi, "updateStewardSettings").mockImplementation(async patch => {
      saved = { ...saved, ...patch };
      return saved;
    });
    render(<MacNotifications enabled>알림 한도</MacNotifications>);
    await user.click(await screen.findByText("Mac 알림 끄기"));
    expect(saved.mac_notifications_enabled).toBe(false);
    await user.click(await screen.findByText("Mac 알림 켜기"));
    expect(await screen.findByRole("switch", { name: "앱 종료 후 캐시 정리" })).toBeChecked();
    expect(saved.mac_notification_topics).toEqual(["cache"]);
    expect(postMessage).not.toHaveBeenCalledWith({ op: "requestNotifications" });
  });

  it("does not nag or request again after denial", async () => {
    const postMessage = vi.fn(async ({ op }) => op === "notificationStatus" ? "denied" : true);
    vi.stubGlobal("webkit", { messageHandlers: { dahriConversation: { postMessage } } });
    vi.spyOn(dahriApi, "getStewardSettings").mockResolvedValue(config);
    render(<><NotificationOffer topic="cache" /><MacNotifications enabled>알림 한도</MacNotifications></>);
    await userEvent.click(await screen.findByText("시스템 설정 열기"));
    expect(screen.queryByText("알림 한도")).toBeNull();
    expect(screen.queryByText("종료 후 알림 받기")).toBeNull();
    expect(postMessage).toHaveBeenCalledWith({ op: "openNotificationSettings" });
    expect(postMessage).not.toHaveBeenCalledWith({ op: "requestNotifications" });
  });
});
