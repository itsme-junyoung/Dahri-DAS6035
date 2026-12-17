import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StorageDonutChart } from "../components/steward/StorageDonutChart";
import { TrendPanel } from "../components/steward/TrendPanel";
import { dahriApi } from "../lib/apiClient";
import { DevModeProvider, useDevMode } from "../lib/devMode";
import type {
  QuarantineEmptyResponse,
  QuarantineStatusResponse,
  StorageXRayResponse,
  SubjectSeriesResponse,
  WatchSubjectSummary,
} from "../lib/types";
import { StorageAuditView } from "../views/StorageAuditView";

const GIB = 1024 ** 3;
const MIB = 1024 ** 2;

function makePoints(b1: number, b2: number) {
  return [
    { measured_at: "2026-12-07T00:00:00Z", bytes: b1, method: "path_walk" as const, status: "complete" as const },
    { measured_at: "2026-12-14T00:00:00Z", bytes: b2, method: "path_walk" as const, status: "complete" as const },
  ];
}

function makeSubject(
  id: string,
  label: string,
  bytes: number | null,
  overrides: Partial<WatchSubjectSummary> = {},
): WatchSubjectSummary {
  return {
    subject_id: id,
    label_ko: label,
    kind: id === "volume:root" ? "volume" : id === "app:docker" ? "app" : "path",
    parent_subject_id: id === "volume:root" ? null : "volume:root",
    recipe_ids: [],
    muted: false,
    sensitivity_multiplier: 1,
    latest_bytes: bytes,
    latest_status: bytes === null ? "unavailable" : "complete",
    delta_7d_bytes: bytes ? Math.round(bytes * 0.1) : null,
    is_synthetic: false,
    sparkline_points: bytes && bytes > 0 ? makePoints(Math.round(bytes * 0.8), bytes) : [],
    ...overrides,
  };
}

function deferred<T>() {
  let resolve!: (val: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("T3 Multi-Series TrendPanel", () => {
  it("switches between 전체 용량 and 항목별 추이, limits to <=8 non-overlapping root categories omitting 0B/nested/synthetic, uses fill=none lines, toggles legend, shows hover tooltip, and ignores stale responses", async () => {
    const user = userEvent.setup();

    const subjects: WatchSubjectSummary[] = [
      makeSubject("volume:root", "Mac 저장 공간", 420 * GIB),
      makeSubject("path:xcode_derived_data", "Xcode 빌드 캐시", 20 * GIB),
      makeSubject("path:core_simulator", "iOS 시뮬레이터", 16 * GIB),
      makeSubject("path:library_caches", "앱 캐시", 12 * GIB),
      // Nested under path:library_caches -> MUST be excluded to avoid double-counting
      makeSubject("path:brew_cache", "Homebrew 캐시", 4 * GIB, {
        parent_subject_id: "path:library_caches",
      }),
      makeSubject("app:docker", "Docker Desktop", 10 * GIB),
      makeSubject("path:npm_cache", "npm 캐시", 6 * GIB),
      makeSubject("path:pnpm_store", "pnpm 저장소", 5 * GIB),
      makeSubject("path:uv_cache", "uv 캐시", 3 * GIB),
      makeSubject("path:ollama_models", "Ollama 모델", 2 * GIB),
      // 9th real root category -> ranked below top 8, omitted
      makeSubject("path:user_extra9", "9번째 폴더", 1 * GIB),
      // 0 B series -> omitted
      makeSubject("path:user_empty", "빈 폴더", 0),
      // Unavailable -> omitted
      makeSubject("path:user_unavail", "접근 불가", null, { latest_status: "unavailable" }),
      // Synthetic -> omitted
      makeSubject("path:demo_syn", "데모 항목", 99 * GIB, { is_synthetic: true }),
    ];

    vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue(subjects);
    const slow24h = deferred<SubjectSeriesResponse>();
    const seriesSpy = vi
      .spyOn(dahriApi, "getStewardSubjectSeries")
      .mockImplementation(async (sid, win, syn) => {
        if (win === "24h" && sid === "path:xcode_derived_data") {
          return slow24h.promise;
        }
        return {
          subject_id: sid,
          label_ko: sid,
          window: win!,
          is_synthetic: !!syn,
          top_children: [],
          points: makePoints(1 * GIB, 2 * GIB),
        };
      });

    render(<TrendPanel refreshSeq={0} measuring={false} onMeasure={vi.fn()} />);

    // Default: 시간별 추세 -> 전체 용량 area chart
    expect(await screen.findByTestId("storage-trend-hero-chart")).toBeInTheDocument();
    expect(screen.getByTestId("hero-mode-trend")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("trend-submode-total")).toHaveAttribute("aria-pressed", "true");

    // Switch to 항목별 추이
    await user.click(screen.getByTestId("trend-submode-category"));
    const multiChart = await screen.findByTestId("storage-multi-series-chart");
    expect(screen.queryByTestId("storage-trend-hero-chart")).toBeNull();

    // Exactly 8 root categories rendered, excluding brew_cache, 9th, 0B, unavailable, synthetic
    const lines = multiChart.querySelectorAll("polyline");
    expect(lines).toHaveLength(8);
    lines.forEach((line) => {
      expect(line.getAttribute("fill")).toBe("none");
      expect(line.getAttribute("stroke-width")).toBe("1.75");
      expect(line.getAttribute("stroke")).toMatch(/^var\(--chart-[1-8]\)$/);
    });
    expect(screen.queryByTestId("multi-series-line-path:brew_cache")).toBeNull();
    expect(screen.queryByTestId("multi-series-line-path:user_extra9")).toBeNull();
    expect(screen.queryByTestId("multi-series-line-path:user_empty")).toBeNull();
    expect(screen.queryByTestId("multi-series-line-path:demo_syn")).toBeNull();

    // Interactive legend toggle hides a series
    const xcodeToggle = screen.getByTestId("multi-series-toggle-path:xcode_derived_data");
    expect(xcodeToggle).toHaveAttribute("aria-pressed", "true");
    await user.click(xcodeToggle);
    expect(xcodeToggle).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByTestId("multi-series-line-path:xcode_derived_data")).toBeNull();
    await user.click(xcodeToggle);
    expect(screen.getByTestId("multi-series-line-path:xcode_derived_data")).toBeInTheDocument();

    // Hover tooltip shows per-series values
    fireEvent.mouseEnter(screen.getByTestId("multi-series-hover-band-1"));
    const tooltip = await screen.findByTestId("multi-series-tooltip");
    expect(tooltip).toHaveTextContent("Xcode 빌드 캐시");
    expect(tooltip).toHaveTextContent("20.0 GB");

    // Stale request cancellation via AbortController on rapid window switch (24h -> 30d)
    await user.click(screen.getByRole("button", { name: "24시간" }));
    await user.click(screen.getByRole("button", { name: "30일" }));
    await waitFor(() => {
      expect(seriesSpy).toHaveBeenCalledWith("path:xcode_derived_data", "30d", false, {
        signal: expect.any(AbortSignal),
      });
    });
    // Resolve stale 24h promise after switching to 30d: must not overwrite 30d chart or throw
    await act(async () => {
      slow24h.resolve({
        subject_id: "path:xcode_derived_data",
        label_ko: "Xcode 빌드 캐시",
        window: "24h",
        is_synthetic: false,
        top_children: [],
        points: makePoints(999 * GIB, 999 * GIB),
      });
    });
    expect(screen.getByRole("button", { name: "30일" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("storage-multi-series-chart")).toBeInTheDocument();
  });
});

describe("T3 DaisyDisk-Inspired StorageDonutChart (Level 0 -> Level 1 -> Level 0)", () => {
  it("renders non-overlapping root slices with partial lower-bound tag, drills down via /series with .plist labels + 기타 remainder, handles leaf/redacted subjects, and navigates back", async () => {
    const user = userEvent.setup();
    const subjects: WatchSubjectSummary[] = [
      makeSubject("volume:root", "Mac 저장 공간", 400 * GIB),
      makeSubject("path:core_simulator", "iOS 시뮬레이터", 10 * GIB),
      makeSubject("path:library_caches", "앱 캐시", 6 * GIB, { latest_status: "partial" }),
      // Nested under path:library_caches -> MUST NOT double-count at Level 0
      makeSubject("path:brew_cache", "Homebrew 캐시", 2 * GIB, {
        parent_subject_id: "path:library_caches",
      }),
      // Redacted agent directory -> leaf summary on drill-down
      makeSubject("path:agent_claude", "Claude 데이터", 4 * GIB),
    ];

    const seriesSpy = vi
      .spyOn(dahriApi, "getStewardSubjectSeries")
      .mockImplementation(async (sid, win) => {
        if (sid === "path:core_simulator") {
          return {
            subject_id: sid,
            label_ko: "iOS 시뮬레이터",
            window: win!,
            is_synthetic: false,
            points: [],
            top_children: [
              {
                name: "A1B2C3D4-UUID",
                path: "/Users/test/Library/Developer/CoreSimulator/Devices/A1B2C3D4-UUID",
                bytes: 6 * GIB,
                display_label_ko: "TheJuso-iPhone16 (iOS 27.2)",
              },
              {
                name: "B2C3D4E5-UUID",
                path: "/Users/test/Library/Developer/CoreSimulator/Devices/B2C3D4E5-UUID",
                bytes: 2 * GIB,
                display_label_ko: null,
              },
            ],
          };
        }
        return {
          subject_id: sid,
          label_ko: "Claude 데이터",
          window: win!,
          is_synthetic: false,
          points: [],
          top_children: [],
        };
      });

    render(<StorageDonutChart subjects={subjects} window="7d" refreshSeq={0} />);

    // Level 0: excludes brew_cache and volume:root
    expect(screen.getByTestId("donut-slice-path:core_simulator")).toBeInTheDocument();
    expect(screen.getByTestId("donut-slice-path:library_caches")).toBeInTheDocument();
    expect(screen.getByTestId("donut-slice-path:agent_claude")).toBeInTheDocument();
    expect(screen.queryByTestId("donut-slice-path:brew_cache")).toBeNull();
    expect(screen.queryByTestId("donut-slice-volume:root")).toBeNull();

    // Partial slice explicitly tagged with "최소 …"
    expect(screen.getByTestId("donut-legend-path:library_caches")).toHaveTextContent("최소 6.0 GB");

    // Hover highlights slice and updates center readout
    fireEvent.mouseEnter(screen.getByTestId("donut-slice-path:core_simulator"));
    expect(screen.getByTestId("donut-center-readout")).toHaveTextContent("iOS 시뮬레이터");
    expect(screen.getByTestId("donut-center-readout")).toHaveTextContent("10.0 GB");
    expect(screen.getByTestId("donut-center-readout")).toHaveTextContent("50.0%");

    // Click drills down to Level 1 via /series
    await user.click(screen.getByTestId("donut-slice-path:core_simulator"));
    await waitFor(() => {
      expect(seriesSpy).toHaveBeenCalledWith("path:core_simulator", "7d", false, {
        signal: expect.any(AbortSignal),
      });
      expect(screen.getByTestId("donut-breadcrumb")).toHaveTextContent("전체");
      expect(screen.getByTestId("donut-breadcrumb")).toHaveTextContent("iOS 시뮬레이터");
    });

    // Level 1 shows resolved .plist display_label_ko, fallback name, AND computed "기타" remainder (10 - 6 - 2 = 2 GB)
    const legend = screen.getByTestId("donut-legend");
    expect(legend).toHaveTextContent("TheJuso-iPhone16 (iOS 27.2)");
    expect(legend).toHaveTextContent("6.0 GB");
    expect(legend).toHaveTextContent("60.0%");
    expect(legend).toHaveTextContent("B2C3D4E5-UUID");
    expect(legend).toHaveTextContent("기타");
    expect(screen.getByTestId("donut-legend-__other__")).toHaveTextContent("2.0 GB");
    expect(screen.getByTestId("donut-legend-__other__")).toHaveTextContent("20.0%");

    // Center back button returns to Level 0
    await user.click(screen.getByTestId("donut-back-button"));
    expect(screen.getByTestId("donut-slice-path:core_simulator")).toBeInTheDocument();

    // Drill into redacted leaf subject (top_children: []) -> inline detail summary instead of empty ring
    await user.click(screen.getByTestId("donut-slice-path:agent_claude"));
    const leaf = await screen.findByTestId("donut-leaf-summary");
    expect(leaf).toHaveTextContent("Claude 데이터");
    expect(leaf).toHaveTextContent("4.0 GB");
    expect(leaf).toHaveTextContent("합계 용량만 측정해요");

    // Breadcrumb "전체" returns to Level 0
    await user.click(screen.getByTestId("donut-breadcrumb-root"));
    expect(screen.getByTestId("donut-slice-path:core_simulator")).toBeInTheDocument();
  });
});

describe("T3 StorageAuditView Clean Copy & Rule-of-Two 복원 대기함 비우기", () => {
  it("disables 복원 대기함 비우기 at 0 B, enforces Rule-of-Two dialog with initial focus on 취소, calls emptyQuarantine, and shows APFS snapshot note", async () => {
    const user = userEvent.setup();

    let statusState: QuarantineStatusResponse = {
      batch_ids: ["B-Q-1", "B-Q-2"],
      batch_count: 2,
      item_count: 3,
      staged_bytes: 512 * MIB,
      local_snapshots_present: true,
      scan_status: "complete",
      expired_14d_batch_count: 0,
      expired_14d_bytes: 0,
      oldest_verified_at: null,
    };

    const emptyResp: QuarantineEmptyResponse = {
      purged_batch_ids: ["B-Q-1", "B-Q-2"],
      purged_item_count: 3,
      purged_bytes: 512 * MIB,
      apfs_literal_free_delta_bytes: 0,
      local_snapshots_present: true,
      message_ko: "복원 대기함을 비웠어요. 로컬 스냅샷 때문에 macOS 여유 공간 반영에 시간이 걸릴 수 있어요.",
    };

    const xray: StorageXRayResponse = {
      xray: {
        mole_version: null,
        diagnostic_roots: ["/Users/test/Downloads"],
        configured_roots: ["/Users/test/Downloads"],
        scan_status: "complete",
        isolated_temp_home_used: true,
        trash_whitelist_enforced: true,
        literal_free_bytes: 180 * GIB,
        important_usage_available_bytes: 210 * GIB,
        local_snapshot_names: ["com.apple.TimeMachine.2026-12-14.local"],
        measured_at: "2026-12-14T10:00:00Z",
        reclaimable_estimate_bytes: 256 * MIB,
        quarantine_staged_bytes: 512 * MIB,
        quarantine_staged_batch_count: 2,
        candidates: [],
        warnings_ko: [],
      },
      dry_run: null,
    };

    const emptySpy = vi.fn(async () => {
      statusState = {
        batch_ids: [],
        batch_count: 0,
        item_count: 0,
        staged_bytes: 0,
        local_snapshots_present: true,
        scan_status: "complete",
        expired_14d_batch_count: 0,
        expired_14d_bytes: 0,
        oldest_verified_at: null,
      };
      return emptyResp;
    });

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        const method = (init?.method ?? "GET").toUpperCase();
        if (url.endsWith("/api/v1/storage/xray")) {
          return new Response(JSON.stringify(xray), { status: 200 });
        }
        if (url.endsWith("/api/v1/storage/quarantine/status")) {
          return new Response(JSON.stringify(statusState), { status: 200 });
        }
        if (url.endsWith("/api/v1/storage/quarantine/empty") && method === "POST") {
          const body = JSON.parse(String(init?.body ?? "{}"));
          expect(body).toEqual({
            confirm: true,
            expected_batch_ids: ["B-Q-1", "B-Q-2"],
          });
          const res = await emptySpy();
          return new Response(JSON.stringify(res), { status: 200 });
        }
        if (url.includes("/api/v1/steward/subjects")) {
          return new Response(JSON.stringify([]), { status: 200 });
        }
        if (url.includes("/api/v1/steward/routines")) {
          return new Response(JSON.stringify([]), { status: 200 });
        }
        if (url.includes("/api/v1/steward/cache-followups")) {
          return new Response(JSON.stringify([]), { status: 200 });
        }
        if (url.includes("/api/v1/steward/developer-activity")) {
          return new Response(JSON.stringify({ tools: [] }), { status: 200 });
        }
        if (url.includes("/api/v1/eval/scorecard")) {
          return new Response(
            JSON.stringify({
              split: "holdout-40",
              k_trials: 3,
              gate_outcome: "NOT_RUN",
              active_profile: "workstation-qwen38-q4",
              paired_tasks: 0,
              baseline_only_pass: 0,
              candidate_only_pass: 0,
              reference_version: "v1",
              candidate_version: "v1",
              systems: {},
              updated_at: "2026-12-14T00:00:00Z",
            }),
            { status: 200 },
          );
        }
        return new Response(JSON.stringify({}), { status: 200 });
      }),
    );

    function Harness() {
      const { setDevMode } = useDevMode();
      return (
        <>
          <button type="button" data-testid="toggle-dev" onClick={() => setDevMode(true)}>
            dev
          </button>
          <StorageAuditView onNotify={vi.fn()} />
        </>
      );
    }

    render(
      <DevModeProvider>
        <Harness />
      </DevModeProvider>,
    );

    // Enable devMode too and confirm ZERO Mole / English parentheticals / redundant subtitle
    await user.click(screen.getByTestId("toggle-dev"));
    await waitFor(() => {
      expect(screen.getByTestId("quarantine-status-strip")).toHaveTextContent("512.0 MB");
    });
    expect(screen.queryByText(/Mole|Literal Free|Purgeable|Snapshots|Reclaimable/i)).toBeNull();
    expect(screen.queryByText(/임시 보관/)).toBeNull();
    expect(screen.getByTestId("native-scan-status-badge")).toHaveTextContent("전체 스캔");

    // Click 복원 대기함 비우기 -> Rule-of-Two modal opens with initial focus on 취소
    const emptyBtn = screen.getByTestId("empty-quarantine-button");
    expect(emptyBtn).toBeEnabled();
    await user.click(emptyBtn);

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(within(dialog).getByTestId("empty-quarantine-cancel")).toHaveFocus();
    expect(dialog).toHaveTextContent("영구 삭제");
    expect(within(dialog).getByTestId("empty-quarantine-submit")).toBeDisabled();

    // Check confirmation checkbox -> submit enabled -> calls API
    await user.click(within(dialog).getByTestId("empty-quarantine-confirm-checkbox"));
    expect(within(dialog).getByTestId("empty-quarantine-submit")).toBeEnabled();
    await user.click(within(dialog).getByTestId("empty-quarantine-submit"));

    await waitFor(() => {
      expect(emptySpy).toHaveBeenCalledOnce();
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    // Surfaces message_ko + APFS local snapshot note, and disables button at 0 B
    const result = await screen.findByTestId("quarantine-empty-result");
    expect(result).toHaveTextContent("복원 대기함을 비웠어요");
    expect(result).toHaveTextContent("여유 공간 변화 미확인");
    expect(result).toHaveTextContent("로컬 스냅샷");
    await waitFor(() => {
      expect(screen.getByTestId("quarantine-status-strip")).toHaveTextContent("비울 수 있는 항목 없음");
      expect(screen.getByTestId("empty-quarantine-button")).toBeDisabled();
    });
  });
});

describe("복원 대기함 비우기 결과", () => {
  const emptyStatus: QuarantineStatusResponse = {
    batch_ids: [], batch_count: 0, item_count: 0, staged_bytes: 0,
    local_snapshots_present: false, scan_status: "complete",
    expired_14d_batch_count: 0, expired_14d_bytes: 0,
  };
  const stagedStatus: QuarantineStatusResponse = {
    ...emptyStatus, batch_ids: ["B-1"], batch_count: 1, item_count: 2, staged_bytes: 512 * MIB,
  };
  const effect: NonNullable<QuarantineEmptyResponse["effect"]> = {
    status: "complete", purged_item_count: 2, failed_item_count: 0, purged_bytes: 512 * MIB,
    started_at: "2026-12-14T10:00:00Z", finished_at: "2026-12-14T10:00:01Z",
    before_free_bytes: GIB, after_free_bytes: GIB + 128 * MIB,
    delta_bytes: 128 * MIB, local_snapshots_present: true,
  };

  function setup(status: QuarantineStatusResponse) {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 404 })));
    const statusSpy = vi.spyOn(dahriApi, "getQuarantineStatus").mockResolvedValue(status);
    const notify = vi.fn();
    const view = render(<StorageAuditView onNotify={notify} />);
    return { statusSpy, notify, ...view };
  }

  it.each([
    [128 * MIB, "128.0 MB 증가"],
    [-64 * MIB, "64.0 MB 감소"],
    [0, "변화 없음"],
    [null, "변화 미확인"],
  ] as const)("shows the last measurement on reopen, delta %s", async (delta, label) => {
    setup({
      ...emptyStatus,
      last_effect: {
        ...effect, delta_bytes: delta, after_free_bytes: delta === null ? null : GIB + delta,
      },
    });
    const result = await screen.findByTestId("quarantine-empty-result");
    expect(result).toHaveTextContent("영구 삭제 2개 (512.0 MB)");
    expect(result).toHaveTextContent(`여유 공간 ${label}`);
    expect(result).toHaveTextContent("다른 앱");
    expect(result).toHaveTextContent("로컬 스냅샷");
    expect(result.querySelector("time")).toHaveAttribute("datetime", effect.finished_at);
    fireEvent.click(within(result).getByText("여유 공간 측정값 보기"));
    expect(result).toHaveTextContent("비우기 전 1,073,741,824 B");
    expect(result).toHaveTextContent(delta === null ? "직후 미확인" : `직후 ${(GIB + delta).toLocaleString("ko-KR")} B`);
  });

  async function confirmEmpty() {
    const user = userEvent.setup();
    await waitFor(() => expect(screen.getByTestId("empty-quarantine-button")).toBeEnabled());
    await user.click(screen.getByTestId("empty-quarantine-button"));
    await user.click(screen.getByTestId("empty-quarantine-confirm-checkbox"));
    await user.click(screen.getByTestId("empty-quarantine-submit"));
  }

  it("shows the completed attempt immediately and preserves it when a later request finds no work", async () => {
    const { statusSpy } = setup(stagedStatus);
    const empty = vi.spyOn(dahriApi, "emptyQuarantine")
      .mockResolvedValueOnce({
        ...effect, effect, apfs_literal_free_delta_bytes: 0, message_ko: "복원 대기함을 비웠어요.",
      })
      .mockResolvedValueOnce({
        purged_item_count: 0, purged_bytes: 0, local_snapshots_present: false,
        apfs_literal_free_delta_bytes: 0, message_ko: "복원 대기함이 이미 비어 있어요.", effect: null,
      });
    statusSpy.mockResolvedValue({ ...stagedStatus, batch_ids: ["B-2"] });
    await confirmEmpty();
    const result = await screen.findByTestId("quarantine-empty-result");
    expect(result).toHaveTextContent("최근 비우기 · 완료");
    expect(result).toHaveTextContent("여유 공간 128.0 MB 증가");
    statusSpy.mockResolvedValue(emptyStatus);
    await confirmEmpty();
    expect(empty).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(screen.getByTestId("quarantine-status-strip")).toHaveTextContent("비울 수 있는 항목 없음"));
    expect(screen.getByTestId("quarantine-empty-result")).toHaveTextContent("여유 공간 128.0 MB 증가");
  });

  it.each([
    ["partial", 1, "일부 실패", "pending"],
    ["failed", 0, "실패", "blocked"],
  ] as const)("keeps %s visible through an older status refresh and points to 작업 기록", async (status, count, label, tone) => {
    const { statusSpy, notify } = setup(stagedStatus);
    const attempt = {
      ...effect, status, purged_item_count: count, failed_item_count: 2 - count,
      purged_bytes: count * 256 * MIB, delta_bytes: null, before_free_bytes: null,
    };
    vi.spyOn(dahriApi, "emptyQuarantine").mockResolvedValue({
      ...attempt, effect: attempt, apfs_literal_free_delta_bytes: 0, message_ko: "작업 기록을 확인하세요.",
    });
    await waitFor(() => expect(screen.getByTestId("empty-quarantine-button")).toBeEnabled());
    expect(screen.queryByTestId("quarantine-empty-result")).toBeNull();
    statusSpy.mockResolvedValue({
      ...emptyStatus,
      last_effect: { ...effect, started_at: "2026-12-13T10:00:00Z", finished_at: "2026-12-13T10:00:01Z" },
    });
    await confirmEmpty();
    await waitFor(() => expect(statusSpy.mock.calls.length).toBeGreaterThan(1));
    const result = await screen.findByTestId("quarantine-empty-result");
    expect(result).toHaveTextContent(label);
    expect(result).toHaveTextContent(`실패 ${2 - count}개`);
    expect(result).toHaveTextContent("작업 기록");
    expect(result).toHaveTextContent("여유 공간 변화 미확인");
    expect(result).not.toHaveTextContent(/완료|변화 없음|증가/);
    expect(notify).toHaveBeenCalledWith(expect.any(String), tone, undefined);
    expect(screen.getByTestId("quarantine-status-strip")).not.toHaveTextContent("비어 있어요");
    expect(screen.getByTestId("empty-quarantine-button")).toBeDisabled();
  });

  it("keeps an unavailable status separate from an empty queue", async () => {
    setup({ ...emptyStatus, scan_status: "unavailable" });
    expect(await screen.findByText("대기함 상태 미확인")).toBeInTheDocument();
    expect(screen.getByTestId("quarantine-status-strip")).not.toHaveTextContent("0 B");
    expect(screen.getByTestId("empty-quarantine-button")).toBeDisabled();
    expect(screen.queryByTestId("quarantine-empty-result")).toBeNull();
  });
});
