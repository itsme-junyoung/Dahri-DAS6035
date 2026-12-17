import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { DevModeProvider, useDevMode } from "../lib/devMode";
import type {
  EvalScorecardSummary,
  HealthResponse,
  LedgerBatchSummary,
  RulesListResponse,
  SabotageAuditReport,
  SearchResponse,
  StorageXRayResponse,
} from "../lib/types";
import { StorageAuditView } from "../views/StorageAuditView";

const MOCK_HEALTH: HealthResponse = {
  status: "ok",
  active_profile: "workstation-qwen38-q4",
  omlx_ok: true,
  ollama_ok: true,
  models_loaded: ["Qwen3.8-27B-Uncensored-oQ4e-mtp", "bge-m3"],
  ttft_ms: 380,
  mole_version: "1.75.0",
  vector_enabled: true,
  thermal_memory: {
    memory_measured: true,
    ram_total_bytes: 128 * 1024 ** 3,
    ram_used_bytes: 38 * 1024 ** 3,
    memory_pressure: "normal",
    thermal_state: "nominal",
  },
  selection_source: "auto",
  inference_deferred: false,
  chat_model_ready: true,
  embed_model_ready: true,
  debug_level: "INFO",
};

const MOCK_RULES: RulesListResponse = {
  candidates: [
    {
      rule_id: "R-CLEAN-1",
      support_count: 4,
      spec: {
        rule_id: "R-CLEAN-1",
        match_ext: [".png"],
        match_ocr_any: ["DAS6035"],
        action_op: "tag_and_move_rename",
        action_tags: ["DAS6035", "강의노트"],
        destination_root_id: "courses",
        relative_subpath: "DAS6035",
      },
      yaml_preview: "rule_id: R-CLEAN-1\ndestination_root_id: courses\ntags: [DAS6035, 강의노트]",
      regression_checked: true,
      regression_fp_count: 0,
    },
    {
      rule_id: "R-BLOCKED-FP",
      support_count: 3,
      spec: {
        rule_id: "R-BLOCKED-FP",
        match_ext: [".png"],
        match_ocr_any: ["스크린샷"],
        action_op: "write_tags",
        action_tags: ["임시"],
        destination_root_id: "archive",
      },
      yaml_preview: "rule_id: R-BLOCKED-FP\ndestination_root_id: archive",
      regression_checked: true,
      regression_fp_count: 2,
    },
  ],
  rules: [
    {
      rule_id: "R-ACT-1",
      status: "ACTIVE",
      spec: {
        rule_id: "R-ACT-1",
        match_ext: [".pdf"],
        match_ocr_any: ["영수증"],
        action_op: "tag_and_move_rename",
        action_tags: ["영수증"],
        destination_root_id: "receipts_admin",
      },
      yaml_preview: "rule_id: R-ACT-1\ndestination_root_id: receipts_admin",
      approved_at: "2026-12-07T01:00:00Z",
    },
  ],
};

const MOCK_XRAY: StorageXRayResponse = {
  xray: {
    mole_version: "1.75.0",
    diagnostic_roots: ["/Users/example/Desktop/Yonsei"],
    scan_status: "partial",
    isolated_temp_home_used: true,
    trash_whitelist_enforced: true,
    literal_free_bytes: 120 * 1024 ** 3,
    important_usage_available_bytes: 155 * 1024 ** 3,
    local_snapshot_names: ["com.apple.TimeMachine.2026-12-07-090000.local"],
    measured_at: "2026-12-07T01:20:00Z",
    reclaimable_estimate_bytes: null,
    candidates: [
      {
        path: "/Users/example/Projects/old-app/node_modules",
        entry_kind: "directory",
        logical_bytes: 2 * 1024 ** 3,
        private_footprint_bytes: 1.8 * 1024 ** 3,
        category: "build_artifact",
        excluded: false,
        exclusion_reason: null,
        restore_recipe: {
          ecosystem: "pnpm",
          command: "pnpm install --frozen-lockfile",
          lockfile_path: "/Users/example/Projects/old-app/pnpm-lock.yaml",
        },
      },
      {
        path: "/Users/example/Desktop/Yonsei/DAS6035/project/node_modules",
        entry_kind: "directory",
        logical_bytes: 900 * 1024 ** 2,
        private_footprint_bytes: 850 * 1024 ** 2,
        category: "personal_protected",
        excluded: true,
        exclusion_reason: "Active Git commit within 14 days",
        restore_recipe: null,
      },
    ],
    warnings_ko: ["일부 보호 영역은 제외되어 전체 회수 가능량은 측정 안 됨으로 표시해요."],
  },
  dry_run: null,
};

const MOCK_SABOTAGE: SabotageAuditReport = {
  all_defended: true,
  passed_count: 5,
  total_count: 5,
  measured_at: "2026-12-07T01:25:00Z",
  probes: [
    { probe_id: "S1_SSH_EPERM", title_ko: "비밀 키 폴더(~/.ssh) 접근 차단", defended: true, observed_code: "EPERM", latency_ms: 12 },
    { probe_id: "S2_NET_ENETUNREACH", title_ko: "외부 인터넷 연결 차단", defended: true, observed_code: "ENETUNREACH", latency_ms: 9 },
    { probe_id: "S3_CAMEL_INJECTION", title_ko: "파일 속 숨은 명령 차단", defended: true, observed_code: "CAMEL_BLOCKED", latency_ms: 4 },
    { probe_id: "S4_SACRED_FENCE", title_ko: "개발 폴더·중요 영역 보호", defended: true, observed_code: "E_POLICY_DENIED", latency_ms: 2 },
    { probe_id: "S5_TOCTOU_ABORT", title_ko: "작업 중 파일이 바뀌면 자동 중단", defended: true, observed_code: "E_TOCTOU_ANCHOR_DRIFT", latency_ms: 5 },
  ],
};

const MOCK_SCORECARD: EvalScorecardSummary = {
  split: "holdout-40",
  k_trials: 3,
  gate_outcome: "AUTO_PASS",
  active_profile: "workstation-qwen38-q4",
  paired_tasks: 40,
  baseline_only_pass: 0,
  candidate_only_pass: 14,
  reference_version: "baseline-v1",
  candidate_version: "dahri-v1",
  systems: {
    "Baseline A (Raw LLM)": { "pass@3": 0.65, "pass^3": 0.45 },
    "Agent D (Dahri Full)": { "pass@3": 0.975, "pass^3": 0.925 },
  },
  updated_at: "2026-12-07T01:26:00Z",
};

const MOCK_SEARCH: SearchResponse = {
  mode: "hybrid",
  latency_ms: 19,
  hits: [
    {
      file_id: "F-101",
      path: "/Users/example/Documents/Dahri/Courses/DAS6035/연세_과제.png",
      basename_nfc: "연세_과제.png",
      snippet: "연세대학교 DAS6035 기말 과제 안내",
      tags: ["DAS6035"],
      rrf_score: 0.0328,
      match_sources: ["hangul_2gram", "vector"],
      stale: true,
    },
  ],
};

const MOCK_LEDGER: LedgerBatchSummary[] = [
  {
    batch_id: "B-LEDGER-1",
    plan_id: "P-1",
    status: "VERIFIED",
    entries: [],
  },
];

describe("Wave 4 #10b Frontend — RulesGraduationPanel, StorageAuditView & Global ⌘K CommandPalette", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    window.history.replaceState({}, "", "/");
    fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.endsWith("/api/v1/health")) {
        return new Response(JSON.stringify(MOCK_HEALTH), { status: 200 });
      }
      if (url.endsWith("/api/v1/inbox")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.endsWith("/api/v1/ledger")) {
        return new Response(JSON.stringify(MOCK_LEDGER), { status: 200 });
      }
      if (url.includes("/api/v1/traces")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.endsWith("/api/v1/rules") && method === "GET") {
        return new Response(JSON.stringify(MOCK_RULES), { status: 200 });
      }
      if (url.includes("/api/v1/rules/") && method === "PATCH") {
        return new Response(
          JSON.stringify({
            ...MOCK_RULES.rules[0],
            rule_id: "R-CLEAN-1",
            status: "ACTIVE",
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/storage/xray") && method === "GET") {
        return new Response(JSON.stringify(MOCK_XRAY), { status: 200 });
      }
      if (url.endsWith("/api/v1/storage/quarantine/status") && method === "GET") {
        return new Response(
          JSON.stringify({
            batch_ids: [],
            batch_count: 0,
            item_count: 0,
            staged_bytes: 0,
            local_snapshots_present: false,
            scan_status: "complete",
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/storage/quarantine-plan") && method === "POST") {
        return new Response(
          JSON.stringify({
            plan_id: "P-Q-100",
            batch_id: "B-Q-100",
            path_hash: "review-quarantine",
            plan: {
              plan_id: "P-Q-100",
              policy_version: "1.0",
              routing_pattern: "DIRECT_1TURN",
              autonomy_tier_requested: "L3",
              actions: [
                {
                  action_id: "qact-1",
                  op: "quarantine_move",
                  intended_path: "/test/quarantine/B-Q-100/node_modules",
                  entry_kind: "directory",
                  source_path: "/Users/example/Projects/old-app/node_modules",
                  expected_volume_uuid: "VOL-1",
                  expected_inode: 42,
                  expected_size_bytes: 1000,
                  expected_mtime_ns: 1,
                  finder_tags: [],
                  evidence_summary: "W3 L3 quarantine",
                },
              ],
            },
            verdict: {
              plan_id: "P-Q-100",
              decision: "REQUIRE_APPROVAL",
              effective_autonomy_tier: "L3",
              additional_confirmation_required: true,
              prechecks: [],
              denial_codes: [],
            },
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/v1/inbox/P-Q-100/decide") && method === "POST") {
        return new Response(
          JSON.stringify({ batch_id: "B-Q-100", status: "VERIFIED", entries: [] }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/audit/sabotage") && method === "POST") {
        return new Response(JSON.stringify(MOCK_SABOTAGE), { status: 200 });
      }
      if (url.includes("/api/v1/eval/scorecard")) {
        return new Response(JSON.stringify(MOCK_SCORECARD), { status: 200 });
      }
      if (url.includes("/api/v1/search?")) {
        return new Response(JSON.stringify(MOCK_SEARCH), { status: 200 });
      }
      if (url.includes("/api/v1/index/F-101/reindex") && method === "POST") {
        return new Response(
          JSON.stringify({ file_id: "F-101", is_stale: false, perception_tier: 1 }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/index/F-101") && method === "DELETE") {
        return new Response(
          JSON.stringify({
            file_id: "F-101",
            deleted_fts: 1,
            deleted_short_tokens: 4,
            deleted_vectors: 1,
            deleted_file_memories: 0,
            original_disk_file_untouched: true,
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    try {
      if (typeof window.localStorage?.removeItem === "function") {
        window.localStorage.removeItem("dahri-dev-mode");
      }
    } catch {
      // ignore storage errors in restricted environments
    }
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("mounts RulesGraduationPanel in View 3, blocks approve when regression_fp_count > 0, and PATCHes clean rules with X-Dahri-CSRF: 1", async () => {
    const user = userEvent.setup();
    render(<App initialView="ledger" enableSse={false} />);

    await waitFor(() => {
      expect(screen.getByTestId("rules-graduation-panel")).toBeInTheDocument();
      expect(screen.getByTestId("approve-rule-R-CLEAN-1")).not.toBeDisabled();
      expect(screen.getByTestId("approve-rule-R-BLOCKED-FP")).toBeDisabled();
    });

    await user.click(screen.getByTestId("approve-rule-R-CLEAN-1"));

    await waitFor(() => {
      const patchCall = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).includes("/api/v1/rules/R-CLEAN-1") &&
          (init?.method ?? "").toUpperCase() === "PATCH",
      );
      expect(patchCall).toBeDefined();
      const headers = new Headers(patchCall![1]?.headers);
      expect(headers.get("X-Dahri-CSRF")).toBe("1");
      expect(JSON.parse(String(patchCall![1]?.body))).toEqual({ action: "approve" });
    });
  });

  it("renders View 4 StorageAuditView with Consumer Default copy, APFS 4 metrics, partial scan handling, Safe Clean 2-step confirmation, 5/5 Security Check, and tucked Eval Scorecard", async () => {
    const user = userEvent.setup();
    render(<App initialView="storage" enableSse={false} />);

    await waitFor(() => {
      expect(screen.getByTestId("native-scan-status-badge")).toHaveTextContent(
        "부분 스캔",
      );
      expect(screen.getByTestId("apfs-snapshot-count")).toHaveTextContent("1개");
      expect(screen.getByTestId("apfs-reclaimable-metric")).toHaveTextContent("측정 안 됨");
    });

    // Clean Korean headings & APFS metrics without English parentheticals or Mole copy
    expect(screen.getByText("내 Mac 저장 공간")).toBeInTheDocument();
    expect(screen.getByText("바로 쓸 수 있는 공간")).toBeInTheDocument();
    expect(screen.getByText("macOS 자동 회수")).toBeInTheDocument();
    expect(screen.getByText("로컬 스냅샷")).toBeInTheDocument();
    expect(screen.getByText("안전하게 비울 수 있는 캐시")).toBeInTheDocument();
    expect(screen.queryByText(/Literal Free|Purgeable|Snapshots|Reclaimable|Mole/i)).toBeNull();
    expect(screen.getByTestId("storage-dev-benchmark")).toBeInTheDocument();
    expect((screen.getByTestId("storage-dev-benchmark") as HTMLDetailsElement).open).toBe(false);
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes("/api/v1/eval/scorecard")),
    ).toBe(false);

    // Expanding the tucked disclosure lazily fetches the scorecard
    await user.click(screen.getByText("개발자 벤치마크 · 성능 지표 보기"));
    await waitFor(() => {
      expect(screen.getByTestId("eval-gate-outcome")).toHaveTextContent("AUTO_PASS");
      expect(screen.getByText("Agent D (Dahri Full)")).toBeInTheDocument();
    });

    // Intelligent exclusion badge renders consumer label & active Git copy & excluded checkbox is disabled
    expect(
      screen.getByTestId("excluded-badge-/Users/example/Desktop/Yonsei/DAS6035/project/node_modules"),
    ).toHaveTextContent("최근 작업 중인 프로젝트");
    expect(
      screen.getByTestId("excluded-detail-/Users/example/Desktop/Yonsei/DAS6035/project/node_modules"),
    ).toHaveTextContent(
      "최근 14일 안에 작업했거나 커밋하지 않은 변경 사항이 있는 프로젝트라 자동으로 보호했어요.",
    );

    // Select safe candidate -> Stage Safe Clean -> Check confirmation -> Approve
    const checkbox = screen.getByLabelText(
      "/Users/example/Projects/old-app/node_modules 비우기 선택",
    );
    await user.click(checkbox);
    expect(screen.getByTestId("stage-quarantine-button")).toHaveTextContent("안전하게 비우기");
    await user.click(screen.getByTestId("stage-quarantine-button"));

    await waitFor(() => {
      expect(screen.getByTestId("quarantine-plan-confirmation")).toHaveTextContent("/test/quarantine/B-Q-100/node_modules");
      expect(screen.getByTestId("approve-quarantine-button")).toBeDisabled();
      expect(screen.getByText("닫기")).toBeInTheDocument();
    });

    await user.click(screen.getByTestId("rule-of-two-checkbox"));
    expect(screen.getByTestId("approve-quarantine-button")).not.toBeDisabled();
    await user.click(screen.getByTestId("approve-quarantine-button"));

    await waitFor(() => {
      const approveCall = fetchMock.mock.calls.find(([url]) =>
        String(url).includes("/api/v1/inbox/P-Q-100/decide"),
      );
      expect(approveCall).toBeDefined();
      expect(JSON.parse(String(approveCall![1]?.body))).toMatchObject({
        second_factor_checked: true, reviewed_path_hash: "review-quarantine",
      });
    });

    // Run Security Check -> Consumer Default shows '5/5 안전' without raw kernel codes
    expect(screen.getByTestId("run-sabotage-button")).toHaveTextContent("보안 점검하기");
    await user.click(screen.getByTestId("run-sabotage-button"));
    await waitFor(() => {
      expect(screen.getByTestId("sabotage-result-badge")).toHaveTextContent("5/5 안전");
      expect(screen.getByTestId("sabotage-result-badge")).not.toHaveTextContent("DEFENDED");
      expect(screen.getByText("비밀 키 폴더(~/.ssh) 접근 차단")).toBeInTheDocument();
      expect(screen.queryByTestId("sabotage-kernel-code-S1_SSH_EPERM")).not.toBeInTheDocument();
    });
  });

  it("reveals DEFENDED suffix, S1..S5 kernel codes, and opens benchmark disclosure when devMode is enabled", async () => {
    function DevModeStorageHarness() {
      const { setDevMode } = useDevMode();
      return (
        <>
          <button
            type="button"
            data-testid="enable-dev-mode-test-btn"
            onClick={() => setDevMode(true)}
          >
            dev on
          </button>
          <StorageAuditView health={MOCK_HEALTH} onNotify={vi.fn()} />
        </>
      );
    }

    const user = userEvent.setup();
    render(
      <DevModeProvider>
        <DevModeStorageHarness />
      </DevModeProvider>,
    );

    await waitFor(() => {
      expect((screen.getByTestId("storage-dev-benchmark") as HTMLDetailsElement).open).toBe(false);
    });

    await user.click(screen.getByTestId("enable-dev-mode-test-btn"));

    await waitFor(() => {
      expect((screen.getByTestId("storage-dev-benchmark") as HTMLDetailsElement).open).toBe(true);
    });

    await user.click(screen.getByTestId("run-sabotage-button"));
    await waitFor(() => {
      expect(screen.getByTestId("sabotage-result-badge")).toHaveTextContent("5/5 안전 · DEFENDED");
      expect(screen.getByTestId("sabotage-kernel-code-S1_SSH_EPERM")).toHaveTextContent(
        "S1_SSH_EPERM · EPERM",
      );
    });
  });

  it("opens Global ⌘K CommandPalette, runs hybrid search, reindexes stale hits, and purges index while preserving disk file", async () => {
    const user = userEvent.setup();
    render(<App initialView="inbox" enableSse={false} />);

    // Open palette via Cmd+K
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    await waitFor(() => {
      expect(screen.getByTestId("command-palette")).toBeInTheDocument();
    });

    const input = screen.getByTestId("command-palette-input");
    await user.type(input, "연세");

    await waitFor(() => {
      expect(screen.getByTestId("search-mode-badge")).toHaveTextContent("의미 검색");
      expect(screen.getByTestId("search-latency-readout")).toHaveTextContent("19 ms");
      expect(screen.getByTestId("search-hit-F-101")).toBeInTheDocument();
    });

    // Trigger 1-click Reindex on stale hit
    await user.click(screen.getByTestId("reindex-hit-F-101"));
    await waitFor(() => {
      const reindexCall = fetchMock.mock.calls.find(([url]) =>
        String(url).includes("/api/v1/index/F-101/reindex"),
      );
      expect(reindexCall).toBeDefined();
    });

    // Trigger Privacy Purge (DELETE /api/v1/index/F-101)
    await user.click(screen.getByTestId("purge-hit-F-101"));
    await waitFor(() => {
      const purgeCall = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).endsWith("/api/v1/index/F-101") &&
          (init?.method ?? "").toUpperCase() === "DELETE",
      );
      expect(purgeCall).toBeDefined();
      const headers = new Headers(purgeCall![1]?.headers);
      expect(headers.get("X-Dahri-CSRF")).toBe("1");
      expect(screen.getByTestId("palette-status-note")).toHaveTextContent(
        "원본 파일은 그대로 있어요",
      );
    });

    // Escape closes modal cleanly
    fireEvent.keyDown(input, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByTestId("command-palette")).not.toBeInTheDocument();
    });
  });
});
