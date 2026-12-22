import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { CommandPalette } from "../components/CommandPalette";
import { TrendPanel } from "../components/steward/TrendPanel";
import { DahriApiError, dahriApi } from "../lib/apiClient";
import { DevModeProvider, useDevMode } from "../lib/devMode";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import type {
  CareBoard,
  CareItem,
  EvalScorecardSummary,
  GovernanceResponse,
  HealthResponse,
  LedgerBatchSummary,
  QuarantineStatusResponse,
  SearchResponse,
  StewardConfig,
  StewardStatusResponse,
  SubjectSeriesResponse,
  WatchSubjectSummary,
} from "../lib/types";
import { ConversationLog } from "../views/ConversationLog";
import { StorageAuditView } from "../views/StorageAuditView";

const GIB = 1024 ** 3;

const MOCK_HEALTH: HealthResponse = {
  status: "ok",
  active_profile: "compact-qwen-4b-q4",
  selection_source: "auto",
  inference_deferred: false,
  omlx_ok: true,
  ollama_ok: true,
  models_loaded: ["qwen3.5:4b", "bge-m3"],
  ttft_ms: 250,
  mole_version: "1.75.0",
  vector_enabled: true,
  chat_model_ready: true,
  embed_model_ready: true,
  debug_level: "INFO",
  thermal_memory: {
    memory_measured: true,
    ram_total_bytes: 128 * GIB,
    ram_used_bytes: 32 * GIB,
    memory_pressure: "normal",
    thermal_state: "nominal",
  },
};

const MOCK_GOVERNANCE: GovernanceResponse = {
  w1_managed_roots: [
    { path: "/Users/test/Desktop", exists: true, file_count: 3, screenshots_only: false, organization_paused: false },
  ],
  canonical_destinations: {
    courses: "/Users/test/Documents/Dahri/Courses",
    archive: "/Users/test/Documents/Dahri/Archive",
  },
  sacred_fences: {
    blocked_prefixes: ["~/.ssh"],
    blocked_path_segments: [".git"],
    workspace_marker_files: [".git", "package.json"],
    secret_filename_globs: [".env*"],
  },
  soft_organize_default: false,
  organization_mode: "move_and_rename",
  screenshot_dir_managed: false,
  onboarding_completed: true,
  zero_egress_active: true,
  sample_inbox_path: "/Users/test/.dahri/sample-inbox",
  sample_seeded: false,
};

const MOCK_STEWARD_STATUS: StewardStatusResponse = {
  enabled: true,
  scheduler_running: true,
  low_power_mode: false,
  watched_subject_count: 1,
  unread_insight_count: 0,
  active_routine_count: 0,
  notifications_sent_today: 0,
  daily_notification_cap: 3,
  in_quiet_hours: false,
  has_synthetic_data: false,
  degraded_disk_full: false,
  app_remnants_count: 0,
};

const MOCK_STEWARD_CONFIG: StewardConfig = {
  enabled: true,
  inactive_cache_days: 30,
  sample_interval_minutes: 30,
  volume_interval_minutes: 5,
  daily_notification_cap: 3,
  quiet_hours: "22:00-09:00",
  cooldown_hours: 24,
  sensitivity_preset: "conservative",
  proactive_screenshot_care: false,
  trash_sentinel_enabled: true,
  measure_icloud: false, mac_notifications_enabled: true, mac_notification_topics: ["low", "cache", "storage", "remnants"], trash_sentinel_watch_trash: false,
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

afterEach(() => {
  try {
    window.localStorage.removeItem("dahri-dev-mode");
  } catch {
    // ignore
  }
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("Phase 4 regression suite", () => {
  it("preserves undoError message in CareSettingsPanel and refreshes both Steward and Ledger after undo", async () => {
    const user = userEvent.setup();
    const projectEntry: CareItem = {
      id: "care-proj-1",
      kind: "project",
      label: "Alpha 빌드 캐시",
      title: "Alpha의 빌드 캐시를 비울까요?",
      reason: "오래된 빌드 캐시",
      details: ["/work/Alpha/.build"],
      action: "move_to_quarantine",
      scope_label: "Alpha",
      can_auto: false,
      insight_id: null,
      count: 2,
      can_rename: false,
      status: "done",
      message: "캐시 2개를 비웠어요.",
      batch_id: "B-PROJ-1",
      automatic: false,
      updated_at: "2026-12-14T10:00:00Z",
    };
    const careBoard: CareBoard = {
      check_notice: "",
      items: [],
      recent: [projectEntry],
      rules: [],
      projects: [],
      project_notice: "",
    };
    let ledgerFetches = 0;
    const ledgerBatch: LedgerBatchSummary = {
      batch_id: "B-PROJ-1",
      status: "VERIFIED",
      entries: [],
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        const method = (init?.method ?? "GET").toUpperCase();
        if (url.endsWith("/api/v1/health")) return Response.json(MOCK_HEALTH);
        if (url.endsWith("/api/v1/governance")) return Response.json(MOCK_GOVERNANCE);
        if (url.endsWith("/api/v1/inbox")) return Response.json([]);
        if (url.endsWith("/api/v1/ledger")) {
          ledgerFetches += 1;
          return Response.json([ledgerBatch]);
        }
        if (url.endsWith("/api/v1/ledger/B-PROJ-1/undo") && method === "POST") {
          return new Response(
            JSON.stringify({
              error: {
                type: "conflict_error",
                code: "E_UNDO_CONFLICT",
                message: "원본 폴더가 이동되어 복원할 수 없어요.",
                retryable: false,
                fix_hint: "정리 내역에서 확인해 주세요.",
                doc_url: "",
                details: {},
              },
            }),
            { status: 409 },
          );
        }
        if (url.endsWith("/api/v1/steward/status")) return Response.json(MOCK_STEWARD_STATUS);
        if (url.endsWith("/api/v1/steward/settings")) return Response.json(MOCK_STEWARD_CONFIG);
        if (url.endsWith("/api/v1/steward/insights?bucket=active&limit=20")) return Response.json([]);
        if (url.endsWith("/api/v1/care")) return Response.json(careBoard);
        if (url.endsWith("/api/v1/care/history")) return Response.json({ items: [], next_before: null });
        if (url.endsWith("/api/v1/conversation/provider")) {
          return Response.json({
            provider: "off",
            apple: "unavailable",
            configured: true,
            pinned: false,
            model: "",
            profile_model: "",
            pack_installed: false,
            pack_model: "",
            ollama_url: "http://127.0.0.1:11434",
            pull: null,
          });
        }
        return Response.json({});
      }),
    );

    render(<App initialView="home" enableSse={false} />);
    await user.click(await screen.findByTestId("sidebar-settings-button"));
    const dialog = await screen.findByTestId("settings-dialog");
    await user.click(within(dialog).getByTestId("settings-tab-care"));
    await within(dialog).findByText("Alpha 빌드 캐시");

    const ledgerBeforeUndo = ledgerFetches;
    await user.click(within(dialog).getByRole("button", { name: "원래 위치로 복원" }));

    expect(
      await within(dialog).findByText(
        "원본 폴더가 이동되어 복원할 수 없어요. 정리 내역에서 상태를 확인해 주세요.",
      ),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "정리 내역 보기" })).toBeInTheDocument();
    await waitFor(() => {
      expect(ledgerFetches).toBeGreaterThan(ledgerBeforeUndo);
    });
  });

  it("aborts superseded CommandPalette searches and ignores out-of-order stale responses", async () => {
    const user = userEvent.setup();
    const firstDeferred = deferred<SearchResponse>();
    const secondDeferred = deferred<SearchResponse>();
    const signals: AbortSignal[] = [];

    const searchSpy = vi
      .spyOn(dahriApi, "searchFiles")
      .mockImplementation(async (query, _limit, opts) => {
        if (opts?.signal) signals.push(opts.signal);
        if (query === "first") return firstDeferred.promise;
        return secondDeferred.promise;
      });

    render(
      <CommandPalette
        open
        onClose={vi.fn()}
        vectorEnabled
        ledgerBatches={[]}
        onNavigate={vi.fn()}
        onTriggerScan={vi.fn(async () => {})}
        onNotify={vi.fn()}
      />,
    );

    const input = screen.getByTestId("command-palette-input");
    await user.type(input, "first");
    await waitFor(() => expect(searchSpy).toHaveBeenCalledTimes(1));
    expect(signals[0]?.aborted).toBe(false);

    await user.clear(input);
    await user.type(input, "second");
    await waitFor(() => expect(searchSpy).toHaveBeenCalledTimes(2));

    // Previous search request must have been aborted when superseded
    expect(signals[0]?.aborted).toBe(true);
    expect(signals[1]?.aborted).toBe(false);

    // Resolve newer query first, then stale query later -> newer hits must stay intact
    await act(async () => {
      secondDeferred.resolve({
        mode: "hybrid",
        latency_ms: 11,
        hits: [
          {
            file_id: "F-NEW",
            path: "/Users/test/second.pdf",
            basename_nfc: "second.pdf",
            snippet: "최신 검색 결과",
            tags: [],
            rrf_score: 0.9,
            match_sources: ["vector"],
            stale: false,
          },
        ],
      });
    });
    expect(await screen.findByTestId("search-hit-F-NEW")).toBeInTheDocument();

    await act(async () => {
      firstDeferred.resolve({
        mode: "lexical_only",
        latency_ms: 99,
        hits: [
          {
            file_id: "F-STALE",
            path: "/Users/test/first.pdf",
            basename_nfc: "first.pdf",
            snippet: "오래된 결과",
            tags: [],
            rrf_score: 0.1,
            match_sources: ["trigram"],
            stale: false,
          },
        ],
      });
    });

    expect(screen.getByTestId("search-hit-F-NEW")).toBeInTheDocument();
    expect(screen.queryByTestId("search-hit-F-STALE")).not.toBeInTheDocument();
  });

  it("renders surviving series and warning via Promise.allSettled on partial TrendPanel failure and forwards AbortSignal", async () => {
    const user = userEvent.setup();
    const subjects: WatchSubjectSummary[] = [
      {
        subject_id: "volume:root",
        label_ko: "Mac 저장 공간",
        kind: "volume",
        recipe_ids: [],
        muted: false,
        sensitivity_multiplier: 1,
        latest_bytes: 400 * GIB,
        latest_status: "complete",
        is_synthetic: false,
        sparkline_points: [
          { measured_at: "2026-12-07T00:00:00Z", bytes: 390 * GIB, method: "statvfs", status: "complete" },
          { measured_at: "2026-12-14T00:00:00Z", bytes: 400 * GIB, method: "statvfs", status: "complete" },
        ],
      },
      {
        subject_id: "app:docker",
        label_ko: "Docker Desktop",
        kind: "app",
        recipe_ids: [],
        muted: false,
        sensitivity_multiplier: 1,
        latest_bytes: 20 * GIB,
        latest_status: "complete",
        is_synthetic: false,
        sparkline_points: [
          { measured_at: "2026-12-07T00:00:00Z", bytes: 18 * GIB, method: "docker_df", status: "complete" },
          { measured_at: "2026-12-14T00:00:00Z", bytes: 20 * GIB, method: "docker_df", status: "complete" },
        ],
      },
    ];

    vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue(subjects);
    const receivedSignals: AbortSignal[] = [];
    vi.spyOn(dahriApi, "getStewardSubjectSeries").mockImplementation(
      async (sid, win, syn, opts): Promise<SubjectSeriesResponse> => {
        if (opts?.signal) receivedSignals.push(opts.signal);
        if (sid === "app:docker") {
          throw new DahriApiError(503, {
            type: "service_unavailable",
            code: "E_MOLE_UNAVAILABLE",
            message: "Docker series failed",
            retryable: true,
            fix_hint: "다시 확인해 주세요.",
            doc_url: "",
            details: {},
          });
        }
        return {
          subject_id: sid,
          label_ko: "Mac 저장 공간",
          window: win!,
          is_synthetic: Boolean(syn),
          top_children: [],
          points: [
            { measured_at: "2026-12-13T00:00:00Z", bytes: 395 * GIB, method: "statvfs", status: "complete" },
            { measured_at: "2026-12-14T00:00:00Z", bytes: 400 * GIB, method: "statvfs", status: "complete" },
          ],
        };
      },
    );

    const { unmount } = render(<TrendPanel refreshSeq={0} measuring={false} onMeasure={vi.fn()} />);
    await screen.findByTestId("storage-trend-hero-chart");

    await user.click(screen.getByRole("button", { name: "24시간" }));

    // Surviving volume:root hero chart still renders alongside the partial-failure alert
    await waitFor(() => {
      expect(screen.getByTestId("storage-trend-hero-chart")).toBeInTheDocument();
      expect(screen.getByRole("alert")).toHaveTextContent(
        "저장 공간 분석을 마치지 못했습니다",
      );
    });
    expect(receivedSignals.length).toBeGreaterThanOrEqual(2);
    expect(receivedSignals.every((sig) => !sig.aborted)).toBe(true);

    unmount();
    expect(receivedSignals.every((sig) => sig.aborted)).toBe(true);
  });

  it("migrates empty-quarantine-dialog onto StewardDialog with focus trap, IME Escape guard, and no leaked recipe attr", async () => {
    const user = userEvent.setup();
    const status: QuarantineStatusResponse = {
      batch_ids: ["B-Q-1"],
      batch_count: 1,
      item_count: 2,
      staged_bytes: 512 * 1024 ** 2,
      local_snapshots_present: false,
      scan_status: "complete",
      expired_14d_batch_count: 0,
      expired_14d_bytes: 0,
      oldest_verified_at: null,
    };

    vi.spyOn(dahriApi, "getStorageXRay").mockResolvedValue(null);
    vi.spyOn(dahriApi, "getQuarantineStatus").mockResolvedValue(status);
    vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue([]);
    vi.spyOn(dahriApi, "listStewardRoutines").mockResolvedValue([]);
    vi.spyOn(dahriApi, "listStewardCacheFollowups").mockResolvedValue([]);
    vi.spyOn(dahriApi, "getStewardDeveloperActivity").mockResolvedValue({
      tools: [],
      worktrees: null,
      git_notice: null,
    });

    render(
      <div id="root">
        <StorageAuditView health={MOCK_HEALTH} governance={MOCK_GOVERNANCE} onNotify={vi.fn()} />
      </div>,
    );

    const openBtn = await screen.findByTestId("empty-quarantine-button");
    openBtn.focus();
    await user.click(openBtn);

    const dialog = await screen.findByTestId("empty-quarantine-dialog");
    expect(dialog).not.toHaveAttribute("data-recipe-dialog");
    expect(document.getElementById("root")?.inert).toBe(true);

    const checkbox = within(dialog).getByTestId("empty-quarantine-confirm-checkbox");
    const cancelBtn = within(dialog).getByTestId("empty-quarantine-cancel");
    expect(cancelBtn).toHaveFocus();

    // Tab wraps from last enabled button (cancel) -> first (checkbox), and Shift+Tab wraps back
    await user.tab();
    expect(checkbox).toHaveFocus();
    await user.tab({ shift: true });
    expect(cancelBtn).toHaveFocus();

    // IME composing Escape must NOT dismiss the dialog
    fireEvent.keyDown(window, { key: "Escape", isComposing: true, keyCode: 229 });
    expect(screen.getByTestId("empty-quarantine-dialog")).toBeInTheDocument();

    // Non-composing Escape closes dialog and restores opener focus + removes root inert
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByTestId("empty-quarantine-dialog")).not.toBeInTheDocument();
    });
    expect(document.getElementById("root")?.inert).toBe(false);
    expect(openBtn).toHaveFocus();
  });

  it("skips getTraces and eval/scorecard on mount when !devMode, and loads them when devMode turns on", async () => {
    const user = userEvent.setup();
    const scorecard: EvalScorecardSummary = {
      split: "holdout-40",
      k_trials: 3,
      gate_outcome: "AUTO_PASS",
      active_profile: "compact-qwen-4b-q4",
      paired_tasks: 20,
      baseline_only_pass: 0,
      candidate_only_pass: 3,
      reference_version: "ref",
      candidate_version: "cand",
      systems: {},
      updated_at: "2026-12-14T10:00:00Z",
    };

    const fetchedUrls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        fetchedUrls.push(url);
        if (url.endsWith("/api/v1/health")) return Response.json(MOCK_HEALTH);
        if (url.endsWith("/api/v1/governance")) return Response.json(MOCK_GOVERNANCE);
        if (url.endsWith("/api/v1/inbox")) return Response.json([]);
        if (url.endsWith("/api/v1/ledger")) return Response.json([]);
        if (url.endsWith("/api/v1/traces?limit=24")) return Response.json([]);
        if (url.endsWith("/api/v1/steward/status")) return Response.json(MOCK_STEWARD_STATUS);
        if (url.endsWith("/api/v1/steward/subjects")) return Response.json([]);
        if (url.endsWith("/api/v1/steward/routines")) return Response.json([]);
        if (url.endsWith("/api/v1/steward/cache-followups")) return Response.json([]);
        if (url.endsWith("/api/v1/steward/developer-activity")) {
          return Response.json({ tools: [], worktrees: null, git_notice: null });
        }
        if (url.endsWith("/api/v1/storage/quarantine/status")) {
          return Response.json({
            batch_ids: [],
            batch_count: 0,
            item_count: 0,
            staged_bytes: 0,
            local_snapshots_present: false,
            scan_status: "complete",
          });
        }
        if (url.includes("/api/v1/eval/scorecard")) return Response.json(scorecard);
        return Response.json({});
      }),
    );

    render(<App initialView="storage" enableSse={false} />);
    await screen.findByTestId("storage-audit-view");

    expect(fetchedUrls.some((u) => u.includes("/api/v1/traces"))).toBe(false);
    expect(fetchedUrls.some((u) => u.includes("/api/v1/eval/scorecard"))).toBe(false);

    // Enable devMode via Settings -> Developer tab -> both traces & scorecard load on demand
    await user.click(screen.getByTestId("sidebar-settings-button"));
    const dialog = await screen.findByTestId("settings-dialog");
    await user.click(within(dialog).getByTestId("settings-tab-developer"));
    await user.click(within(dialog).getByTestId("dev-mode-toggle"));

    await waitFor(() => {
      expect(fetchedUrls.some((u) => u.includes("/api/v1/traces"))).toBe(true);
      expect(fetchedUrls.some((u) => u.includes("/api/v1/eval/scorecard"))).toBe(true);
    });
  });

  it("renders '정리 내역 보기' for review items in ConversationLog and formats new quarantine/inbox subcodes", () => {
    const onHistory = vi.fn();
    const reviewItem: CareItem = {
      id: "care-review-1",
      kind: "project",
      label: "Beta 빌드 캐시",
      title: "Beta의 빌드 캐시를 비울까요?",
      reason: "오래된 빌드 캐시",
      details: [],
      action: "move_to_quarantine",
      scope_label: "Beta",
      can_auto: false,
      insight_id: null,
      count: 1,
      can_rename: false,
      status: "review",
      message: "복원 결과를 확인하지 못했어요.",
      batch_id: "B-REVIEW-1",
      automatic: false,
      updated_at: "2026-12-14T10:00:00Z",
    };

    render(
      <ConversationLog
        messages={[]}
        history={[reviewItem]}
        onHistory={onHistory}
        renderMessage={(m) => <p>{m.text}</p>}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "정리 내역 보기" }));
    expect(onHistory).toHaveBeenCalledWith("B-REVIEW-1");

    expect(
      formatApiErrorKo({
        code: "E_BATCH_ALREADY_COMMITTING",
        message: "busy",
        retryable: true,
        fix_hint: "",
        doc_url: "",
        details: { subcode: "E_QUARANTINE_BUSY" },
      }).title,
    ).toBe("복원 대기함 작업 중");

    expect(
      formatApiErrorKo({
        code: "E_UNDO_CONFLICT",
        message: "stale",
        retryable: false,
        fix_hint: "",
        doc_url: "",
        details: { subcode: "E_QUARANTINE_STALE" },
      }).title,
    ).toBe("복원 대기함 목록이 바뀌었습니다");

    expect(
      formatApiErrorKo({
        code: "E_TOCTOU_ANCHOR_DRIFT",
        message: "changed",
        retryable: false,
        fix_hint: "",
        doc_url: "",
        details: { subcode: "E_INBOX_PATH_CHANGED" },
      }).title,
    ).toBe("정리할 위치가 바뀌었습니다");
  });

  it("defers StorageAuditView eval/scorecard fetch until devMode turns on in standalone render", async () => {
    const scorecardSpy = vi.spyOn(dahriApi, "getEvalScorecard").mockResolvedValue({
      split: "holdout-40",
      k_trials: 3,
      gate_outcome: "NOT_RUN",
      active_profile: "compact-qwen-4b-q4",
      paired_tasks: 0,
      baseline_only_pass: 0,
      candidate_only_pass: 0,
      reference_version: "v1",
      candidate_version: "v1",
      systems: {},
      updated_at: "2026-12-14T10:00:00Z",
    });
    vi.spyOn(dahriApi, "getStorageXRay").mockResolvedValue(null);
    vi.spyOn(dahriApi, "getQuarantineStatus").mockResolvedValue({
      batch_ids: [],
      batch_count: 0,
      item_count: 0,
      staged_bytes: 0,
      local_snapshots_present: false,
      scan_status: "complete",
      expired_14d_batch_count: 0,
      expired_14d_bytes: 0,
      oldest_verified_at: null,
    });
    vi.spyOn(dahriApi, "listStewardSubjects").mockResolvedValue([]);
    vi.spyOn(dahriApi, "listStewardRoutines").mockResolvedValue([]);
    vi.spyOn(dahriApi, "listStewardCacheFollowups").mockResolvedValue([]);
    vi.spyOn(dahriApi, "getStewardDeveloperActivity").mockResolvedValue({
      tools: [],
      worktrees: null,
      git_notice: null,
    });

    function Harness() {
      const { setDevMode } = useDevMode();
      return (
        <>
          <button type="button" onClick={() => setDevMode(true)}>
            enable-dev
          </button>
          <StorageAuditView health={MOCK_HEALTH} governance={MOCK_GOVERNANCE} onNotify={vi.fn()} />
        </>
      );
    }

    const user = userEvent.setup();
    render(
      <DevModeProvider>
        <Harness />
      </DevModeProvider>,
    );

    await screen.findByTestId("storage-audit-view");
    expect(scorecardSpy).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "enable-dev" }));
    await waitFor(() => expect(scorecardSpy).toHaveBeenCalledWith("holdout-40"));
  });
});
