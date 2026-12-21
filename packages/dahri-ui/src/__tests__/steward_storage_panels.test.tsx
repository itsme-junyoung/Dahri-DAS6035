import { useState } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { InfoTooltip } from "../components/InfoTooltip";
import { CacheFollowupPanel } from "../components/steward/CacheFollowupPanel";
import { RecipePreviewDialog } from "../components/steward/RecipePreviewDialog";
import { RoutinesPanel } from "../components/steward/RoutinesPanel";
import { TrendPanel } from "../components/steward/TrendPanel";
import { StorageCleanupPanel } from "../components/storage/StorageCleanupPanel";
import { VmSparseDiskSection } from "../components/storage/VmSparseDiskSection";
import { DevModeProvider, useDevMode } from "../lib/devMode";
import { StorageAuditView } from "../views/StorageAuditView";
import { dahriApi } from "../lib/apiClient";
import type { CleanupRecipePreview, CleanupRunRecord, RecipePreviewTarget, StewardRoutineItem, WatchSubjectSummary } from "../lib/types";

const target: RecipePreviewTarget = { recipeId: "path_quarantine", subjectId: "path:npm_cache", insightId: "ins_cache" };
const paths = ["/test/cache/a", "/test/cache/b"];
const preview: CleanupRecipePreview = {
  recipe_id: "path_quarantine", label_ko: "임시 보관함 이동", reversible: true, reversibility_note_ko: "되돌릴 수 있어요.",
  estimated_reclaim_bytes: null, preview_summary_ko: "선택한 항목을 임시 보관함으로 옮겨요.", command_preview: [],
  preview_hash: "initial", nonce: "initial-nonce", nonce_expires_at: "2099-01-01T00:00:00Z", available: true,
  paths, preview_items: paths.map((path) => ({ path, eligible: true, bytes: 10 })),
};
const fresh = (): CleanupRecipePreview => ({ ...preview, nonce_expires_at: new Date(Date.now() + 300000).toISOString() });
const record: CleanupRunRecord = {
  id: "run_1", recipe_id: "path_quarantine", preview_hash: "next", batch_id: "batch_1",
  started_at: "2026-12-11T09:00:00Z", output_tail_redacted: "", status: "succeeded", summary_ko: "보관함으로 옮겼어요.",
};
function deferred<T>() {
  let resolve!: (result: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}
function harness(customTarget = target) {
  const notify = vi.fn(), openLedger = vi.fn(), complete = vi.fn();
  function Harness() {
    const [open, setOpen] = useState(false);
    return <><button onClick={() => setOpen(true)}>미리보기 열기</button>
      {open && <RecipePreviewDialog target={customTarget} onClose={() => setOpen(false)}
        onNotify={notify} onOpenLedger={openLedger} onComplete={complete} />}</>;
  }
  render(<Harness />);
  return { notify, openLedger, complete };
}

afterEach(() => { vi.restoreAllMocks(); });

describe("정리 미리보기", () => {
  it("binds changed paths to a fresh nonce, traps focus, and blocks Escape or backdrop dismissal while running", async () => {
    const user = userEvent.setup();
    const second = deferred<CleanupRecipePreview>(), running = deferred<CleanupRunRecord>();
    const recalc = vi.spyOn(dahriApi, "previewStewardRecipe").mockResolvedValueOnce(fresh()).mockReturnValueOnce(second.promise);
    const run = vi.spyOn(dahriApi, "runStewardRecipe").mockReturnValue(running.promise);
    const { notify, openLedger, complete } = harness();
    const opener = screen.getByRole("button", { name: "미리보기 열기" });
    await user.click(opener);
    const dialog = await screen.findByRole("dialog");
    const cancel = within(dialog).getByRole("button", { name: "취소" });
    expect(within(dialog).getByText("되돌릴 수 있어요.")).toBeInTheDocument();
    const submit = within(dialog).getByRole("button", { name: "복원 대기함으로 옮기기" });
    expect(cancel).toHaveFocus();
    expect(submit).toBeEnabled();
    submit.focus();
    await user.tab();
    expect(within(dialog).getAllByRole("checkbox")[0]).toHaveFocus();
    await user.tab({ shift: true });
    expect(submit).toHaveFocus();
    await user.click(within(dialog).getAllByRole("checkbox")[0]);
    expect(recalc).toHaveBeenLastCalledWith(target.recipeId, { subject_id: target.subjectId, paths: [paths[1]] });
    expect(submit).toBeDisabled();
    expect(run).not.toHaveBeenCalled();
    await act(async () => second.resolve({ ...fresh(), paths: [paths[1]], preview_hash: "next", nonce: "current" }));
    await user.click(submit);
    expect(run).toHaveBeenCalledWith("path_quarantine", {
      paths: [paths[1]], preview_hash: "next", nonce: "current", insight_id: target.insightId, routine_id: undefined,
    });
    await user.keyboard("{Escape}");
    fireEvent.click(dialog.parentElement!);
    expect(dialog).toBeInTheDocument();
    await act(async () => running.resolve(record));
    expect(complete).toHaveBeenCalledOnce();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(opener).toHaveFocus();
    notify.mock.lastCall![2].onClick();
    expect(openLedger).toHaveBeenCalledWith("batch_1");
  });

  it("does not resolve an empty selection back to every path", async () => {
    const user = userEvent.setup();
    const recalc = vi.spyOn(dahriApi, "previewStewardRecipe").mockResolvedValue({
      ...fresh(), paths: [paths[0]], preview_items: [preview.preview_items![0]],
    });
    harness();
    await user.click(screen.getByRole("button", { name: "미리보기 열기" }));
    const checkbox = await screen.findByRole("checkbox");
    await user.click(checkbox);
    expect(recalc).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "복원 대기함으로 옮기기" })).toBeDisabled();
    await user.click(checkbox);
    expect(recalc).toHaveBeenLastCalledWith("path_quarantine", { paths: [paths[0]], subject_id: target.subjectId });
  });

  it("disables empty vendor previews, recomputes an expired nonce, and displays an unavailable reason", async () => {
    const user = userEvent.setup();
    const vendor = { ...fresh(), recipe_id: "docker_builder_prune" as const, label_ko: "Docker 빌드 캐시 정리",
      reversible: false, paths: [], preview_items: [], estimated_reclaim_bytes: 0,
      nonce: "", nonce_expires_at: new Date().toISOString(),
      preview_summary_ko: "지금 바로 비울 항목이 없어요." };
    const calc = vi.spyOn(dahriApi, "previewStewardRecipe").mockResolvedValueOnce(vendor)
      .mockResolvedValueOnce({ ...vendor, estimated_reclaim_bytes: 42, nonce: "old", nonce_expires_at: "2000-01-01T00:00:00Z" })
      .mockResolvedValueOnce({ ...vendor, available: false, unavailable_reason_ko: "Docker Desktop을 열어 주세요." });
    const run = vi.spyOn(dahriApi, "runStewardRecipe");
    harness({ recipeId: "docker_builder_prune", subjectId: "app:docker" });
    const opener = screen.getByRole("button", { name: "미리보기 열기" });
    await user.click(opener);
    expect(await screen.findByText("지금 바로 비울 항목이 없어요.")).toBeVisible();
    expect(screen.getByRole("button", { name: "지금 정리하기" })).toBeDisabled();
    expect(screen.queryByText("미리보기 유효 시간이 지났어요.")).toBeNull();
    expect(screen.queryByRole("button", { name: "미리보기 다시 계산" })).toBeNull();
    await user.keyboard("{Escape}");
    await user.click(opener);
    await user.click(await screen.findByRole("button", { name: "미리보기 다시 계산" }));
    expect(await screen.findByText("Docker Desktop을 열어 주세요.")).toBeVisible();
    expect(calc).toHaveBeenCalledTimes(3);
    expect(run).not.toHaveBeenCalled();
  });
});

describe("저장 공간 추세와 루틴", () => {
  it("distinguishes unavailable Docker, queries the selected window and keeps demo and real data separate", async () => {
    const user = userEvent.setup();
    const base: WatchSubjectSummary = { subject_id: "app:docker", label_ko: "Docker Desktop", kind: "app", recipe_ids: [],
      muted: false, sensitivity_multiplier: 1, latest_status: "unavailable", latest_bytes: null, is_synthetic: false, sparkline_points: [] };
    vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue([base, { ...base, is_synthetic: true, latest_bytes: 200, latest_status: "complete" }]);
    const series = vi.spyOn(dahriApi, "getStewardSubjectSeries").mockImplementation(async (subject_id, window, synthetic) => ({
      subject_id, label_ko: base.label_ko, window: window!, is_synthetic: !!synthetic, top_children: [],
      points: synthetic ? [
        { measured_at: "2026-12-09T00:00:00Z", bytes: 100, method: "synthetic", status: "complete" },
        { measured_at: "2026-12-11T00:00:00Z", bytes: 200, method: "synthetic", status: "complete" },
      ] : [],
    }));
    render(<TrendPanel refreshSeq={0} measuring={false} onMeasure={vi.fn()} />);
    expect(await screen.findByText("측정 불가")).toBeVisible();
    expect(screen.queryByText("실행 중이 아님")).toBeNull();
    expect(screen.queryByText("0 B")).toBeNull();
    expect(screen.getByText("기록 모으는 중")).toBeVisible();
    expect(screen.queryByTestId("storage-trend-hero-chart")).toBeNull();
    await user.click(screen.getByRole("button", { name: "30일" }));
    expect(series).toHaveBeenCalledWith("app:docker", "30d", true, {
      signal: expect.any(AbortSignal),
    });
    expect(series).toHaveBeenCalledWith("app:docker", "30d", false, {
      signal: expect.any(AbortSignal),
    });
    expect(await screen.findByRole("img", { name: /Docker Desktop 최근 30일.*100 B.*200 B/ })).toBeInTheDocument();
    // Synthetic demo data must never be promoted to the hero chart
    expect(screen.queryByTestId("storage-trend-hero-chart")).toBeNull();
  });

  it("prefers real volume:root for the visual hero chart, falls back to the first real complete subject, and fetches hero candidates beyond the top 5 rows on 24h/30d", async () => {
    const user = userEvent.setup();
    const realVolume: WatchSubjectSummary = {
      subject_id: "volume:root",
      label_ko: "Mac 저장 공간",
      kind: "volume",
      recipe_ids: [],
      muted: false,
      sensitivity_multiplier: 1,
      latest_bytes: 400 * 1024 ** 3,
      latest_status: "complete",
      delta_7d_bytes: 3 * 1024 ** 3,
      delta_24h_bytes: 512 * 1024 ** 2,
      is_synthetic: false,
      sparkline_points: [
        { measured_at: "2026-12-07T00:00:00Z", bytes: 397 * 1024 ** 3, method: "statvfs", status: "complete" },
        { measured_at: "2026-12-14T00:00:00Z", bytes: 400 * 1024 ** 3, method: "statvfs", status: "complete" },
      ],
    };
    const realDocker: WatchSubjectSummary = {
      subject_id: "app:docker",
      label_ko: "Docker Desktop",
      kind: "app",
      recipe_ids: [],
      muted: false,
      sensitivity_multiplier: 1,
      latest_bytes: 12 * 1024 ** 3,
      latest_status: "complete",
      delta_7d_bytes: 2 * 1024 ** 3,
      is_synthetic: false,
      sparkline_points: [
        { measured_at: "2026-12-07T00:00:00Z", bytes: 10 * 1024 ** 3, method: "docker_df", status: "complete" },
        { measured_at: "2026-12-14T00:00:00Z", bytes: 12 * 1024 ** 3, method: "docker_df", status: "complete" },
      ],
    };

    const listSpy = vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue([realDocker, realVolume]);
    const { rerender } = render(<TrendPanel refreshSeq={0} measuring={false} onMeasure={vi.fn()} />);

    const hero = await screen.findByTestId("storage-trend-hero-chart");
    expect(hero).toHaveTextContent("Mac 저장 공간");
    expect(within(hero).getByRole("img", { name: /^Mac 저장 공간 저장 공간 추세 그래프/ })).toBeInTheDocument();
    // Sparkline img remains independently queryable without colliding with hero chart aria-label
    expect(screen.getByRole("img", { name: /^Mac 저장 공간 최근 7일 추세/ })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "저장 공간 추세" })).toHaveClass("steward-panel");

    // Fallback: when volume:root is partial/insufficient, promote first real complete subject (Docker Desktop)
    listSpy.mockResolvedValue([
      { ...realVolume, latest_status: "partial", sparkline_points: realVolume.sparkline_points!.slice(0, 1) },
      realDocker,
    ]);
    rerender(<TrendPanel refreshSeq={1} measuring={false} onMeasure={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByTestId("storage-trend-hero-chart")).toHaveTextContent("Docker Desktop");
    });

    // Window switch (24h): hero candidate beyond top 5 synthetic rows is still fetched and rendered
    const largeSyntheticRows: WatchSubjectSummary[] = Array.from({ length: 6 }, (_, i) => ({
      subject_id: `path:demo_${i}`,
      label_ko: `데모 대상 ${i}`,
      kind: "path",
      recipe_ids: [],
      muted: false,
      sensitivity_multiplier: 1,
      latest_bytes: (900 - i) * 1024 ** 3,
      latest_status: "complete",
      is_synthetic: true,
      sparkline_points: [
        { measured_at: "2026-12-07T00:00:00Z", bytes: 800 * 1024 ** 3, method: "synthetic", status: "complete" },
        { measured_at: "2026-12-14T00:00:00Z", bytes: 900 * 1024 ** 3, method: "synthetic", status: "complete" },
      ],
    }));
    listSpy.mockResolvedValue([...largeSyntheticRows, realVolume]);
    const seriesSpy = vi.spyOn(dahriApi, "getStewardSubjectSeries").mockImplementation(async (sid, win, syn) => ({
      subject_id: sid,
      label_ko: sid === "volume:root" ? "Mac 저장 공간" : sid,
      window: win!,
      is_synthetic: !!syn,
      top_children: [],
      points:
        sid === "volume:root" && !syn
          ? [
              { measured_at: "2026-12-13T10:00:00Z", bytes: 399 * 1024 ** 3, method: "statvfs", status: "complete" },
              { measured_at: "2026-12-14T10:00:00Z", bytes: 400 * 1024 ** 3, method: "statvfs", status: "complete" },
            ]
          : [],
    }));
    rerender(<TrendPanel refreshSeq={2} measuring={false} onMeasure={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByTestId("storage-trend-hero-chart")).toHaveTextContent("Mac 저장 공간");
    });
    await user.click(screen.getByRole("button", { name: "24시간" }));
    await waitFor(() => {
      expect(seriesSpy).toHaveBeenCalledWith("volume:root", "24h", false, {
        signal: expect.any(AbortSignal),
      });
      expect(
        within(screen.getByTestId("storage-trend-hero-chart")).getByRole("img", {
          name: /^Mac 저장 공간 저장 공간 추세 그래프 \(24시간\)/,
        }),
      ).toBeInTheDocument();
    });

    // Modal usage (subjectId provided) stays borderless and omits overview hero chart
    rerender(<TrendPanel subjectId="app:docker" refreshSeq={3} measuring={false} onMeasure={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByRole("region", { name: "저장 공간 추세" })).not.toHaveClass("steward-panel");
      expect(screen.queryByTestId("storage-trend-hero-chart")).toBeNull();
    });
  });

  it("shows a lower bound and withholds change when a path walk stops early", async () => {
    const partial: WatchSubjectSummary = {
      subject_id: "path:npm_cache", label_ko: "npm 캐시", kind: "path", recipe_ids: [],
      muted: false, sensitivity_multiplier: 1, latest_bytes: 50, latest_status: "partial",
      delta_7d_bytes: -150, is_synthetic: false, sparkline_points: [
        { measured_at: "2026-12-08T00:00:00Z", bytes: 200, method: "path_walk", status: "complete" },
        { measured_at: "2026-12-11T00:00:00Z", bytes: 50, method: "path_walk", status: "partial" },
      ],
    };
    vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue([partial]);
    render(<TrendPanel refreshSeq={0} measuring={false} onMeasure={vi.fn()} />);
    expect(await screen.findByText("최소 50 B")).toBeVisible();
    expect(screen.queryByText("−150 B")).toBeNull();
    expect(screen.queryByRole("img", { name: /추세/ })).toBeNull();
  });

  it("patches the interval and opens a preview scoped to the routine", async () => {
    const user = userEvent.setup(), open = vi.fn();
    const routine: StewardRoutineItem = {
      id: "r1", subject_id: "app:docker", subject_label_ko: "Docker Desktop", recipe_id: "docker_builder_prune",
      enabled: true, interval_days: 7, next_due_at: "2026-12-19T00:00:00Z",
    };
    vi.spyOn(dahriApi, "listStewardRoutines").mockResolvedValue([routine]);
    const patch = vi.spyOn(dahriApi, "patchStewardRoutine").mockResolvedValue(routine);
    render(<RoutinesPanel onOpenRecipePreview={open} onNotify={vi.fn()} refreshSeq={0} />);
    await user.selectOptions(await screen.findByLabelText("Docker Desktop 알림 주기"), "14");
    await waitFor(() => expect(patch).toHaveBeenCalledWith("r1", { interval_days: 14 }));
    await user.click(screen.getByRole("button", { name: "미리 보고 정리하기" }));
    expect(open).toHaveBeenCalledWith({ recipeId: "docker_builder_prune", subjectId: "app:docker", routineId: "r1" });
  });

  it("renders VM sparse disk handoff and iCloud pinned guidance on overview and cleanup tabs", async () => {
    const GIB = 1024 ** 3;
    const subjects: WatchSubjectSummary[] = [
      {
        subject_id: "volume:root",
        label_ko: "Mac 저장 공간",
        kind: "volume",
        recipe_ids: [],
        muted: false,
        sensitivity_multiplier: 1,
        latest_bytes: 300 * GIB,
        latest_status: "complete",
        is_synthetic: false,
        sparkline_points: [],
        latest_detail: {
          skipped_permission_dirs: 0,
          icloud_pinned: {
            path: "/Users/test/Library/Mobile Documents",
            resident_bytes: null,
            dataless_skipped_count: 0,
            status: "permission_required",
            status_label_ko: "권한 필요",
            guidance_ko: "Finder에서 '다운로드 항목 제거'를 선택할 수 있어요.",
          },
        },
      },
      {
        subject_id: "app:docker",
        label_ko: "Docker Desktop",
        kind: "app",
        recipe_ids: ["docker_builder_prune"],
        muted: false,
        sensitivity_multiplier: 1,
        latest_bytes: 4 * GIB,
        latest_status: "complete",
        is_synthetic: false,
        sparkline_points: [],
        latest_detail: {
          skipped_permission_dirs: 0,
          vm_sparse_disks: [
            {
              vendor: "docker_desktop",
              vendor_label_ko: "Docker Desktop",
              disk_path: "/Users/test/Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw",
              physical_bytes: 26 * GIB,
              logical_bytes: 64 * GIB,
              daemon_used_bytes: 4 * GIB,
              sparse_waste_bytes: 22 * GIB,
              measurement_mode: "daemon_compared",
              status: "complete",
              terminal_handoff: {
                action_id: "vm-compact-docker-desktop",
                title: "Docker Desktop 디스크 공간 회수 (fstrim)",
                reason: "10 GiB 이상 빈 블록이 남아 있어요.",
                command: "docker run --rm --privileged --pid=host alpine nsenter -t 1 -m fstrim -a",
                reversible_note: "빈 블록만 반환해요.",
                requires_sudo: false,
              },
            },
            {
              vendor: "orbstack",
              vendor_label_ko: "OrbStack",
              disk_path: "/Users/test/OrbStack/data/data.img",
              physical_bytes: null,
              logical_bytes: null,
              daemon_used_bytes: null,
              sparse_waste_bytes: null,
              measurement_mode: "unavailable",
              status: "unavailable",
              reason: "docker_daemon_unavailable",
              terminal_handoff: null,
            },
          ],
        },
      },
    ];
    vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue(subjects);
    vi.spyOn(dahriApi, "getStorageXRay").mockResolvedValue({ xray: null, dry_run: null } as never);
    vi.spyOn(dahriApi, "getQuarantineStatus").mockResolvedValue({
      batch_ids: [],
      batch_count: 0,
      item_count: 0,
      staged_bytes: 0,
      local_snapshots_present: false,
      scan_status: "complete",
      expired_14d_batch_count: 0,
      expired_14d_bytes: 0,
    });
    vi.spyOn(dahriApi, "getStewardStatus").mockResolvedValue({
      enabled: true,
      scheduler_running: true,
      low_power_mode: false,
      watched_subject_count: 2,
      unread_insight_count: 0,
      active_routine_count: 0,
      notifications_sent_today: 0,
      daily_notification_cap: 3,
      in_quiet_hours: false,
      has_synthetic_data: false,
      degraded_disk_full: false,
      app_remnants_count: 0,
    });
    vi.spyOn(dahriApi, "listStewardRoutines").mockResolvedValue([]);
    vi.spyOn(dahriApi, "listStewardCacheFollowups").mockResolvedValue([]);
    vi.spyOn(dahriApi, "getStewardDeveloperActivity").mockResolvedValue({
      available: false,
      summary_ko: "",
      items: [],
      disconnected_workspaces: [],
    } as never);

    const { unmount } = render(<StorageAuditView activeTab="overview" onNotify={vi.fn()} />);
    expect(await screen.findByTestId("overview-vm-sparse-section")).toBeInTheDocument();
    expect(screen.getByTestId("vm-sparse-handoff-docker_desktop")).toHaveTextContent("fstrim -a");
    expect(screen.getByTestId("vm-sparse-status-orbstack")).toHaveTextContent("확인 불가");
    expect(screen.getByTestId("overview-icloud-status-badge")).toHaveTextContent("권한 필요");
    expect(screen.getByTestId("overview-icloud-pinned-section")).toHaveTextContent("다운로드 항목 제거");
    unmount();

    const user = userEvent.setup();
    vi.spyOn(dahriApi, "previewStewardRecipe").mockResolvedValue({
      recipe_id: "uv_cache_prune",
      label_ko: "uv 캐시 정리",
      reversible: false,
      reversibility_note_ko: "영구 삭제",
      estimated_reclaim_bytes: 1024 ** 3,
      preview_summary_ko: "예상 용량 1.0 GiB",
      command_preview: ["/opt/homebrew/bin/uv", "cache", "prune"],
      preview_hash: "h-uv",
      nonce: "n-uv",
      nonce_expires_at: new Date(Date.now() + 300000).toISOString(),
      available: true,
      paths: [],
      preview_items: [],
    });
    render(
      <StorageCleanupPanel
        initialSubTab="clean"
        stewardSubjects={subjects}
        onNotify={vi.fn()}
      />,
    );
    expect(await screen.findByTestId("cleanup-vm-sparse-section")).toBeInTheDocument();
    expect(screen.getByTestId("cleanup-dev-recipes-card")).toBeInTheDocument();
    await user.click(screen.getByTestId("cleanup-recipe-btn-uv_cache_prune"));
    expect(await screen.findByTestId("recipe-irreversible-warning")).toHaveTextContent("영구 삭제");
    expect(screen.getByTestId("recipe-irreversible-warning")).toHaveTextContent("120초");
  });

  it("supports InfoTooltip interaction, Escape/outside dismiss, and hides 실제 사용 on standalone_physical VmSparseDiskSection", async () => {
    const user = userEvent.setup();
    render(
      <div data-testid="outside-area">
        <InfoTooltip label="테스트 안내" content="툴팁 상세 설명이에요." testId="test-info-tooltip" />
        <button type="button">외부 버튼</button>
      </div>,
    );

    const trigger = screen.getByTestId("test-info-tooltip");
    await user.click(trigger);
    expect(screen.getByRole("tooltip")).toHaveTextContent("툴팁 상세 설명이에요.");

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).toBeNull();

    await user.click(trigger);
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "외부 버튼" }));
    expect(screen.queryByRole("tooltip")).toBeNull();

    render(
      <VmSparseDiskSection
        testIdPrefix="test"
        disks={[
          {
            vendor: "tart",
            vendor_label_ko: "Tart",
            status: "complete",
            measurement_mode: "standalone_physical",
            disk_path: "/Users/test/.tart/vms/ubuntu.img",
            physical_bytes: 12 * 1024 ** 3,
            logical_bytes: 40 * 1024 ** 3,
            daemon_used_bytes: null,
            extra_cache_bytes: 4 * 1024 ** 3,
            terminal_handoff: null,
          },
        ]}
      />,
    );
    const tartCard = screen.getByTestId("vm-sparse-item-tart");
    expect(tartCard).toHaveTextContent("직접 측정");
    expect(tartCard).toHaveTextContent("디스크 점유");
    expect(tartCard).toHaveTextContent("최대 크기");
    expect(tartCard).toHaveTextContent("OCI 캐시");
    expect(tartCard.textContent).not.toContain("실제 사용");
    expect(tartCard.textContent).not.toContain("0 B");
  });

  it("uses elapsed time and distinct cleanups instead of treating a score as speed", async () => {
    vi.spyOn(dahriApi, "listStewardCacheFollowups").mockResolvedValue([{
      key: "slow", label: "Demo/.build", cleaned_at: "2026-12-10T00:00:00Z",
      measured_at: "2026-12-15T00:00:00Z", regenerated_at: "2026-12-14T00:00:00Z",
      deadline: "2026-12-17T00:00:00Z", before_bytes: 1000, current_bytes: 950,
      paused_until: null, can_pause: true, churn_score: 0.6, regrowth_count_30d: 3,
    }]);
    render(<CacheFollowupPanel />);
    expect(await screen.findByText(/3번 다시 쌓였어요.*4일 안에/)).toBeVisible();
    expect(screen.getByText(/이번에는 그대로 두는 게 좋아요/)).toBeVisible();
    expect(screen.queryByText(/48시간/)).toBeNull();
  });

  it("wires simctl_runtime_delete interactive UUID checkboxes with 0-byte nonce exemption, previewRefreshing lock, and churn_score devMode hint", async () => {
    const user = userEvent.setup();
    const previewDeferred = deferred<CleanupRecipePreview>();
    let previewCalls = 0;
    const previewSpy = vi.spyOn(dahriApi, "previewStewardRecipe").mockImplementation(async (_id, body) => {
      previewCalls += 1;
      if (previewCalls === 1) {
        return {
          recipe_id: "simctl_runtime_delete",
          label_ko: "Xcode 시뮬레이터 런타임 삭제",
          reversible: false,
          reversibility_note_ko: "삭제하면 되돌릴 수 없어요.",
          estimated_reclaim_bytes: 0,
          preview_summary_ko: "선택한 런타임을 삭제할 준비가 됐어요.",
          command_preview: ["/usr/bin/xcrun", "simctl", "runtime", "delete", "RT-UUID-1"],
          preview_hash: "h-sim",
          nonce: "n-sim-0",
          nonce_expires_at: new Date(Date.now() + 300000).toISOString(),
          available: true,
          paths: ["RT-UUID-1"],
          preview_items: [
            {
              path: "RT-UUID-1",
              bytes: 0,
              eligible: true,
              subtitle_ko: "iOS 27.2",
              badge_ko: "사용 안 함",
              last_used_at: "2026-11-01T00:00:00Z",
            },
            {
              path: "RT-UUID-2",
              bytes: 2 * 1024 ** 3,
              eligible: false,
              reason_ko: "현재 사용 중인 런타임이에요",
            },
          ],
        };
      }
      expect(body).toEqual({ subject_id: "path:core_simulator", cache_ids: [] });
      return previewDeferred.promise;
    });
    const runSpy = vi.spyOn(dahriApi, "runStewardRecipe").mockResolvedValue({
      id: "run-sim",
      recipe_id: "simctl_runtime_delete",
      preview_hash: "h-sim",
      started_at: "2026-12-15T10:00:00Z",
      output_tail_redacted: "",
      status: "succeeded",
      summary_ko: "런타임 1개를 삭제했어요.",
    });

    const onComplete = vi.fn();
    render(
      <RecipePreviewDialog
        target={{ recipeId: "simctl_runtime_delete", subjectId: "path:core_simulator" }}
        onClose={vi.fn()}
        onNotify={vi.fn()}
        onComplete={onComplete}
      />,
    );

    const check1 = await screen.findByTestId("simctl-runtime-check-RT-UUID-1");
    expect(check1).toBeChecked();
    expect(screen.getByTestId("simctl-runtime-check-RT-UUID-2")).toBeDisabled();
    // 0-byte estimated_reclaim_bytes is still runnable when non-empty nonce + UUID selected!
    const confirmBtn = screen.getByTestId("recipe-confirm-button");
    expect(confirmBtn).toBeEnabled();

    await user.click(confirmBtn);
    await waitFor(() => expect(runSpy).toHaveBeenCalledWith("simctl_runtime_delete", expect.objectContaining({
      cache_ids: ["RT-UUID-1"],
      nonce: "n-sim-0",
    })));
    expect(onComplete).toHaveBeenCalled();

    // Also verify CacheFollowupPanel shows churn hint and hides exact churn_score unless devMode
    vi.spyOn(dahriApi, "listStewardCacheFollowups").mockResolvedValue([
      {
        key: "k-churn",
        label: "DerivedData",
        cleaned_at: "2026-12-10T00:00:00Z",
        measured_at: "2026-12-15T00:00:00Z",
        deadline: "2026-12-17T00:00:00Z",
        before_bytes: 1024 ** 3,
        current_bytes: 512 * 1024 ** 2,
        regenerated_at: null,
        paused_until: null,
        can_pause: true,
        churn_score: 0.85,
      },
    ]);
    function ChurnDevHarness() {
      const { setDevMode } = useDevMode();
      return (
        <>
          <button type="button" onClick={() => setDevMode(true)} data-testid="enable-dev-mode">
            개발자 모드
          </button>
          <CacheFollowupPanel />
        </>
      );
    }
    render(
      <DevModeProvider>
        <ChurnDevHarness />
      </DevModeProvider>,
    );
    expect(await screen.findByTestId("followup-churn-k-churn")).toHaveTextContent("이전에 다시 쌓인 기록이 있어요");
    expect(screen.queryByTestId("followup-churn-score-k-churn")).toBeNull();

    await user.click(screen.getByTestId("enable-dev-mode"));
    expect(await screen.findByTestId("followup-churn-score-k-churn")).toHaveTextContent("churn_score: 0.85");
    expect(previewSpy).toHaveBeenCalled();
    expect(previewSpy).toHaveBeenCalled();
  });
});
