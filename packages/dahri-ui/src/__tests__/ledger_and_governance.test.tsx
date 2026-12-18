import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { dahriApi } from "../lib/apiClient";
import { GovernanceScopePanel } from "../components/GovernanceScopePanel";
import type {
  GovernanceResponse,
  LedgerBatchSummary,
  LedgerTimelineResponse,
  MemoryListResponse,
  RulesListResponse,
} from "../lib/types";
import { LedgerRulesView } from "../views/LedgerRulesView";

const MOCK_BATCHES: LedgerBatchSummary[] = [
  {
    batch_id: "B-20261207-ver1",
    plan_id: "P-VER-1",
    run_id: "R-VER-1",
    status: "VERIFIED",
    autonomy_tier: "L2",
    created_at: "2026-12-07T03:00:00Z",
    committed_at: "2026-12-07T03:01:00Z",
    summary_title: "DAS6035_week12_slide.png 정리·이동",
    trigger_kind: "fsevents",
    approved_by: "user",
    planned_action_count: 1,
    is_sandbox: false,
    can_undo: true,
    entries: [
      {
        entry_id: "E-VER-1",
        batch_id: "B-20261207-ver1",
        entry_kind: "file",
        file_id: "F-100",
        op_kind: "tag_and_move_rename",
        state: "VERIFIED",
        pre_path: "/Users/example/Desktop/Screenshot_1207.png",
        pre_volume_uuid: "VOL-APFS-001",
        pre_inode: 901122,
        pre_size_bytes: 245760,
        pre_mtime_ns: 1733540400000000000,
        pre_tags: ["스크린샷"],
        pre_sha256_head64k: "deadbeef1234567890abcdef",
        intended_path: "/Users/example/Documents/Dahri/Courses/DAS6035/DAS6035_week12_slide.png",
        intended_tags: ["DAS6035", "강의노트"],
        post_path: "/Users/example/Documents/Dahri/Courses/DAS6035/DAS6035_week12_slide.png",
        post_volume_uuid: "VOL-APFS-001",
        post_inode: 901122,
        post_size_bytes: 245760,
        post_mtime_ns: 1733540460000000000,
        post_tags: ["DAS6035", "강의노트"],
        post_sha256_head64k: "deadbeef1234567890abcdef",
        can_undo: true,
      },
    ],
  },
  {
    batch_id: "B-20261207-sand1",
    plan_id: "P-SAND-1",
    run_id: "R-SAND-1",
    status: "ROLLED_BACK",
    autonomy_tier: "L1",
    created_at: "2026-12-07T02:30:00Z",
    rolled_back_at: "2026-12-07T02:35:00Z",
    summary_title: "[체험 샘플] PyTorch_CUDA_OOM.png 태그 적용",
    trigger_kind: "manual",
    approved_by: "auto_l1",
    planned_action_count: 1,
    is_sandbox: true,
    can_undo: false,
    entries: [
      {
        entry_id: "E-SAND-1",
        batch_id: "B-20261207-sand1",
        entry_kind: "file",
        file_id: "F-SAND-1",
        op_kind: "write_tags",
        state: "ROLLED_BACK",
        pre_path: "/Users/example/.dahri/sample-inbox/PyTorch_CUDA_OOM.png",
        pre_volume_uuid: "VOL-APFS-001",
        pre_inode: 902233,
        pre_size_bytes: 51200,
        pre_mtime_ns: 1733538600000000000,
        pre_tags: [],
        pre_sha256_head64k: "cafebabe0011223344",
        intended_path: "/Users/example/.dahri/sample-inbox/PyTorch_CUDA_OOM.png",
        intended_tags: ["CUDA", "오류로그"],
        post_path: "/Users/example/.dahri/sample-inbox/PyTorch_CUDA_OOM.png",
        post_tags: ["CUDA", "오류로그"],
        can_undo: false,
      },
    ],
  },
  {
    batch_id: "B-20261207-rev1",
    plan_id: "P-REV-1",
    run_id: "R-REV-1",
    status: "NEEDS_REVIEW",
    autonomy_tier: "L2",
    created_at: "2026-12-07T02:00:00Z",
    summary_title: "Receipt_202612.pdf 정리·이동",
    trigger_kind: "manual",
    approved_by: "graduated_rule",
    planned_action_count: 1,
    is_sandbox: false,
    can_undo: false,
    entries: [],
  },
  {
    batch_id: "B-20261207-pend1",
    plan_id: "P-PEND-1",
    run_id: "R-PEND-1",
    status: "AWAITING_APPROVAL",
    autonomy_tier: "L2",
    created_at: "2026-12-07T03:10:00Z",
    summary_title: "미실행_승인대기_스크린샷.png · 강의·과제",
    trigger_kind: "fsevents",
    approved_by: "pending",
    planned_action_count: 1,
    is_sandbox: false,
    can_undo: false,
    entries: [],
  },
  {
    batch_id: "B-20261207-ans1",
    plan_id: "P-ANS-1",
    run_id: "R-ANS-1",
    status: "AWAITING_ANSWER",
    autonomy_tier: "L2",
    created_at: "2026-12-07T03:12:00Z",
    summary_title: "분류 확인 질문 대기",
    trigger_kind: "manual",
    approved_by: "pending",
    planned_action_count: 0,
    is_sandbox: false,
    can_undo: false,
    entries: [],
  },
];

const MOCK_RULES: RulesListResponse = {
  candidates: [
    {
      rule_id: "R-CAND-1",
      support_count: 3,
      spec: {
        rule_id: "R-CAND-1",
        match_ext: [".png"],
        match_ocr_any: ["DAS6035"],
        match_source_root: "/Users/example/Desktop/Screenshots",
        action_op: "tag_and_move_rename",
        action_tags: ["DAS6035", "강의노트"],
        destination_root_id: "courses",
        relative_subpath: "DAS6035",
      },
      yaml_preview: "rule_id: R-CAND-1\nmatch_ext: [.png]\ndestination_root_id: courses",
      regression_checked: true,
      regression_fp_count: 0,
    },
  ],
  rules: [
    {
      rule_id: "R-ACTIVE-1",
      status: "ACTIVE",
      spec: {
        rule_id: "R-ACTIVE-1",
        match_ext: [".pdf"],
        match_ocr_any: ["영수증"],
        action_op: "write_tags",
        action_tags: ["영수증", "행정"],
        destination_root_id: "receipts_admin",
      },
      yaml_preview: "rule_id: R-ACTIVE-1\naction_op: write_tags\naction_tags: [영수증, 행정]",
      approved_at: "2026-12-07T01:00:00Z",
    },
  ],
};

const MOCK_MEMORIES: MemoryListResponse = {
  memories: [
    {
      memory_id: "MEM-1",
      scope: "folder_project",
      scope_key: "folder:/Users/example/Desktop/Screenshots",
      correction: {
        scope: "folder_project",
        scope_key: "folder:/Users/example/Desktop/Screenshots",
        file_id: "F-1",
        source_root: "/Users/example/Desktop/Screenshots",
        ext: ".png",
        ocr_keywords: ["DAS6035", "AgentOps"],
        target_dest_id: "courses",
        relative_subpath: "DAS6035",
        tags: ["DAS6035"],
        evidence_note: "강의 슬라이드는 항상 DAS6035 하위 폴더로 정리",
      },
      hit_count: 2,
      created_at: "2026-12-07T01:00:00Z",
      support_progress: 2,
    },
    {
      memory_id: "MEM-2",
      scope: "global",
      scope_key: "global:pdf:receipt",
      correction: {
        scope: "global",
        scope_key: "global:pdf:receipt",
        file_id: "F-2",
        source_root: "/Users/example/Downloads",
        ext: ".pdf",
        ocr_keywords: ["영수증"],
        target_dest_id: "receipts_admin",
        relative_subpath: null,
        tags: ["영수증"],
        evidence_note: "결제 영수증 PDF는 영수증·행정으로 이동",
      },
      hit_count: 4,
      created_at: "2026-12-06T22:00:00Z",
      support_progress: 3,
    },
    {
      memory_id: "MEM-3",
      scope: "file",
      scope_key: "file:F-3",
      correction: {
        scope: "file",
        scope_key: "file:F-3",
        file_id: "F-3",
        source_root: "/Users/example/Desktop",
        ext: ".jpg",
        ocr_keywords: [],
        target_dest_id: "archive",
        relative_subpath: null,
        tags: ["임시보관"],
        evidence_note: "",
      },
      hit_count: 1,
      created_at: "2026-12-06T20:00:00Z",
      support_progress: 1,
    },
  ],
};

const MOCK_GOVERNANCE: GovernanceResponse = {
  w1_managed_roots: [
    { path: "/Users/example/Desktop/Screenshots", exists: true, file_count: 12, screenshots_only: false, organization_paused: false },
    { path: "/Users/example/Downloads/Inbox", exists: false, file_count: 0, screenshots_only: false, organization_paused: false },
  ],
  canonical_destinations: {
    courses: "/Users/example/Documents/Dahri/Courses",
    dev_errors: "/Users/example/Documents/Dahri/Dev-Errors",
    receipts_admin: "/Users/example/Documents/Dahri/Receipts-Admin",
    papers_ref: "/Users/example/Documents/Dahri/Papers-Ref",
    design_ui: "/Users/example/Documents/Dahri/Design-UI",
    projects: "/Users/example/Documents/Dahri/Projects",
    archive: "/Users/example/Documents/Dahri/Archive",
  },
  sacred_fences: {
    blocked_prefixes: ["~/.ssh", "~/.aws", "~/Library/Keychains"],
    blocked_path_segments: [".git", ".claude/worktrees"],
    workspace_marker_files: [".git", "package.json", "pyproject.toml", "Cargo.toml"],
    secret_filename_globs: [".env*", "*.pem", "id_rsa*"],
  },
  soft_organize_default: false,
  organization_mode: "move_and_rename",
  screenshot_dir_managed: false,
  onboarding_completed: true,
  zero_egress_active: true,
  sample_inbox_path: "/Users/example/.dahri/sample-inbox",
  sample_seeded: false,
};

describe("Wave 2 #24 (16e) — Human-First Ledger History, Scoped Memories, When→Then Rules & GovernanceScopePanel", () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  let currentMemories: MemoryListResponse;
  let currentGov: GovernanceResponse;

  beforeEach(() => {
    currentMemories = { memories: [...MOCK_MEMORIES.memories] };
    currentGov = {
      ...MOCK_GOVERNANCE,
      w1_managed_roots: MOCK_GOVERNANCE.w1_managed_roots.map((r) => ({ ...r })),
    };

    fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.endsWith("/api/v1/rules") && method === "GET") {
        return new Response(JSON.stringify(MOCK_RULES), { status: 200 });
      }
      if (url.endsWith("/api/v1/memories") && method === "GET") {
        return new Response(JSON.stringify(currentMemories), { status: 200 });
      }
      if (url.includes("/api/v1/memories/") && method === "DELETE") {
        const id = decodeURIComponent(url.split("/api/v1/memories/")[1]);
        currentMemories = {
          memories: currentMemories.memories.filter((m) => m.memory_id !== id),
        };
        return new Response(JSON.stringify({ deleted: true, memory_id: id }), { status: 200 });
      }
      if (url.endsWith("/api/v1/governance") && method === "GET") {
        return new Response(JSON.stringify(currentGov), { status: 200 });
      }
      if (url.endsWith("/api/v1/governance") && method === "PATCH") {
        const body = JSON.parse(String(init?.body ?? "{}")) as {
          w1_managed_roots?: string[];
          soft_organize_default?: boolean;
          organization_mode?: "tag_in_place" | "rename_in_place" | "move_and_rename";
        };
        if (body.w1_managed_roots?.some((p) => p.includes(".ssh") || p.includes(".git"))) {
          return new Response(
            JSON.stringify({
              error: {
                type: "policy_error",
                code: "E_POLICY_DENIED",
                message: "Sacred workspace fence rejected managed root",
                retryable: false,
                fix_hint: "개인 문서 폴더를 선택해 주세요.",
                doc_url: "",
                details: { subcode: "E_SACRED_FENCE" },
              },
            }),
            { status: 403 },
          );
        }
        if (body.w1_managed_roots) {
          currentGov = {
            ...currentGov,
            w1_managed_roots: body.w1_managed_roots.map((p) => ({
              path: p,
              exists: true,
              file_count: 3,
              screenshots_only: false, organization_paused: false,
            })),
          };
        }
        if (body.organization_mode) {
          currentGov = {
            ...currentGov,
            organization_mode: body.organization_mode,
            soft_organize_default: body.organization_mode === "tag_in_place",
          };
        } else if (typeof body.soft_organize_default === "boolean") {
          currentGov = {
            ...currentGov,
            soft_organize_default: body.soft_organize_default,
            organization_mode: body.soft_organize_default ? "tag_in_place" : "move_and_rename",
          };
        }
        return new Response(JSON.stringify(currentGov), { status: 200 });
      }
      if (url.endsWith("/api/v1/files/reveal") && method === "POST") {
        return new Response(
          JSON.stringify({
            revealed_path:
              "/Users/example/Documents/Dahri/Courses/DAS6035/DAS6035_week12_slide.png",
            executed: false,
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/v1/ledger/") && url.endsWith("/undo") && method === "POST") {
        return new Response(
          JSON.stringify({
            batch_id: "B-20261207-ver1",
            status: "ROLLED_BACK",
            restored_count: 1,
            conflicts: [],
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("mounts both Executed Ledger History and RulesGraduationPanel on default 'all' tab, and switches focus across all 4 tabs", async () => {
    const user = userEvent.setup();
    const onRefresh = vi.fn(async () => {});
    const onNotify = vi.fn();
    const onJump = vi.fn();

    render(
      <LedgerRulesView
        batches={MOCK_BATCHES}
        loading={false}
        onRefresh={onRefresh}
        onNotify={onNotify}
        governance={currentGov}
        onJumpToStorageAudit={onJump}
      />,
    );

    // Default 'all' tab mounts both Executed Ledger and RulesGraduationPanel
    expect(screen.getByTestId("ledger-tab-all")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("ledger-tab-all")).toHaveTextContent("전체");
    expect(screen.getByTestId("ledger-tab-history")).toHaveTextContent("정리 내역");
    expect(screen.getByTestId("ledger-tab-rules")).toHaveTextContent("자동 규칙");
    expect(screen.getByTestId("ledger-tab-governance")).toHaveTextContent("폴더 · 보호");
    expect(screen.getByTestId("ledger-history-section")).toBeInTheDocument();
    expect(screen.getByTestId("rules-graduation-panel")).toBeInTheDocument();
    expect(screen.queryByTestId("governance-scope-panel")).not.toBeInTheDocument();

    // Switch to 'history' tab -> only Ledger History
    await user.click(screen.getByTestId("ledger-tab-history"));
    expect(screen.getByTestId("ledger-history-section")).toBeInTheDocument();
    expect(screen.queryByTestId("rules-graduation-panel")).not.toBeInTheDocument();

    // Switch to 'rules' tab -> only RulesGraduationPanel
    await user.click(screen.getByTestId("ledger-tab-rules"));
    expect(screen.queryByTestId("ledger-history-section")).not.toBeInTheDocument();
    expect(screen.getByTestId("rules-graduation-panel")).toBeInTheDocument();

    // Switch to 'governance' tab -> only GovernanceScopePanel
    await user.click(screen.getByTestId("ledger-tab-governance"));
    expect(screen.queryByTestId("ledger-history-section")).not.toBeInTheDocument();
    expect(screen.queryByTestId("rules-graduation-panel")).not.toBeInTheDocument();
    expect(screen.getByTestId("governance-scope-panel")).toBeInTheDocument();
  });

  it("syncs initialTab updates and auto-expands + highlights focusBatchId", async () => {
    const onRefresh = vi.fn(async () => {});
    const onNotify = vi.fn();

    const { rerender } = render(
      <LedgerRulesView
        batches={MOCK_BATCHES}
        loading={false}
        onRefresh={onRefresh}
        onNotify={onNotify}
        initialTab="history"
        focusBatchId="B-20261207-ver1"
      />,
    );

    expect(screen.getByTestId("ledger-tab-history")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("ledger-row-B-20261207-ver1")).toHaveAttribute(
      "data-highlighted",
      "true",
    );
    expect(screen.getByTestId("ledger-expanded-B-20261207-ver1")).toBeInTheDocument();

    rerender(
      <LedgerRulesView
        batches={MOCK_BATCHES}
        loading={false}
        onRefresh={onRefresh}
        onNotify={onNotify}
        initialTab="governance"
        governance={currentGov}
      />,
    );

    expect(screen.getByTestId("ledger-tab-governance")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("governance-scope-panel")).toBeInTheDocument();
  });

  it("defaults Ledger filter to '전체 내역' (hiding uncommitted rows), supports search, shows diffs, revealFile, Undo, and collapsed 5-element anchor proof", async () => {
    const user = userEvent.setup();
    const onRefresh = vi.fn(async () => {});
    const onNotify = vi.fn();

    render(
      <LedgerRulesView
        batches={MOCK_BATCHES}
        loading={false}
        onRefresh={onRefresh}
        onNotify={onNotify}
        initialTab="history"
      />,
    );

    // Filter pills use §3.5 labels
    expect(screen.getByTestId("ledger-filter-executed")).toHaveTextContent("전체 내역");
    expect(screen.getByTestId("ledger-filter-verified")).toHaveTextContent("정리 완료");
    expect(screen.getByTestId("ledger-filter-rolled_back")).toHaveTextContent("되돌림");
    expect(screen.getByTestId("ledger-filter-needs_review")).toHaveTextContent("확인 필요");
    expect(screen.getByTestId("ledger-filter-all")).toHaveTextContent("대기 포함");

    // Default '전체 내역' shows VERIFIED, ROLLED_BACK, NEEDS_REVIEW and hides AWAITING_APPROVAL/AWAITING_ANSWER
    expect(screen.getByTestId("ledger-row-B-20261207-ver1")).toBeInTheDocument();
    expect(screen.getByTestId("ledger-row-B-20261207-sand1")).toBeInTheDocument();
    expect(screen.getByTestId("ledger-row-B-20261207-rev1")).toBeInTheDocument();
    expect(screen.queryByTestId("ledger-row-B-20261207-pend1")).not.toBeInTheDocument();
    expect(screen.queryByTestId("ledger-row-B-20261207-ans1")).not.toBeInTheDocument();

    // Human-first title + Korean trigger/approver/status badges + sandbox badge
    const verRow = screen.getByTestId("ledger-row-B-20261207-ver1");
    expect(verRow).toHaveTextContent("DAS6035_week12_slide.png 정리·이동");
    expect(verRow).toHaveTextContent("정리 완료");
    expect(verRow).toHaveTextContent("자동 감지");
    expect(verRow).toHaveTextContent("직접 확인");
    expect(screen.getByTestId("sandbox-badge-B-20261207-sand1")).toHaveTextContent("샘플 체험");

    // Switching to '대기 포함' reveals pending rows
    await user.click(screen.getByTestId("ledger-filter-all"));
    expect(screen.getByTestId("ledger-row-B-20261207-pend1")).toBeInTheDocument();
    expect(screen.getByTestId("ledger-row-B-20261207-ans1")).toBeInTheDocument();

    // Search filters by filename/title
    await user.click(screen.getByTestId("ledger-filter-executed"));
    const searchInput = screen.getByTestId("ledger-search-input");
    await user.type(searchInput, "PyTorch");
    expect(screen.getByTestId("ledger-row-B-20261207-sand1")).toBeInTheDocument();
    expect(screen.queryByTestId("ledger-row-B-20261207-ver1")).not.toBeInTheDocument();

    await user.clear(searchInput);

    // Expand VERIFIED batch -> check visual Before -> After diff, Finder reveal, collapsed 5-element anchor proof
    await user.click(screen.getByTestId("ledger-toggle-B-20261207-ver1"));
    const expanded = screen.getByTestId("ledger-expanded-B-20261207-ver1");
    expect(expanded).toHaveTextContent("원래 위치");
    expect(expanded).toHaveTextContent("바뀐 위치");
    expect(expanded).toHaveTextContent("Screenshot_1207.png");
    expect(expanded).toHaveTextContent("DAS6035_week12_slide.png");

    // 5-element anchor proof <DevDetails> starts collapsed, opens on click with all 5 elements + batch_id
    const proofDetails = screen.getByTestId("anchor-proof-E-VER-1") as HTMLDetailsElement;
    expect(proofDetails.open).toBe(false);
    expect(screen.getByTestId("anchor-proof-toggle-E-VER-1")).toHaveTextContent("개발자 정보 보기");
    await user.click(screen.getByTestId("anchor-proof-toggle-E-VER-1"));
    expect(proofDetails.open).toBe(true);
    const proofBody = screen.getByTestId("anchor-proof-body-E-VER-1");
    expect(proofBody).toHaveTextContent("B-20261207-ver1");
    expect(proofBody).toHaveTextContent("VOL-APFS-001");
    expect(proofBody).toHaveTextContent("901122");
    expect(proofBody).toHaveTextContent("deadbeef1234567890abcdef");
    expect(proofBody).toHaveTextContent("245760");
    expect(proofBody).toHaveTextContent("1733540400000000000");

    // Finder reveal calls POST /api/v1/files/reveal with entry_id & CSRF header
    await user.click(screen.getByTestId("reveal-entry-E-VER-1"));
    await waitFor(() => {
      const revealCall = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).endsWith("/api/v1/files/reveal") &&
          (init?.method ?? "").toUpperCase() === "POST",
      );
      expect(revealCall).toBeDefined();
      const headers = new Headers(revealCall![1]?.headers);
      expect(headers.get("X-Dahri-CSRF")).toBe("1");
      expect(JSON.parse(String(revealCall![1]?.body))).toEqual({ entry_id: "E-VER-1" });
    });

    // 1-click Undo flow (2-step confirm) calls POST /api/v1/ledger/B-20261207-ver1/undo
    expect(screen.getByTestId("undo-btn-B-20261207-ver1")).toHaveTextContent("원래대로 되돌리기");
    await user.click(screen.getByTestId("undo-btn-B-20261207-ver1"));
    expect(screen.getByText("닫기")).toBeInTheDocument();
    await user.click(screen.getByTestId("confirm-undo-btn-B-20261207-ver1"));
    await waitFor(() => {
      const undoCall = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).includes("/api/v1/ledger/B-20261207-ver1/undo") &&
          (init?.method ?? "").toUpperCase() === "POST",
      );
      expect(undoCall).toBeDefined();
      expect(onRefresh).toHaveBeenCalled();
    });
  });

  it("renders When → Then rule cards with collapsed YAML and manages active scoped memories with N/3 progress and 2-step revoke", async () => {
    const user = userEvent.setup();
    const onRefresh = vi.fn(async () => {});
    const onNotify = vi.fn();

    render(
      <LedgerRulesView
        batches={MOCK_BATCHES}
        loading={false}
        onRefresh={onRefresh}
        onNotify={onNotify}
        initialTab="rules"
      />,
    );

    // Wait for rules & memories to load
    await waitFor(() => {
      expect(screen.getByTestId("rule-when-then-R-CAND-1")).toBeInTheDocument();
      expect(screen.getByTestId("memory-row-MEM-1")).toBeInTheDocument();
    });

    // When -> Then card content in natural Korean
    const candWhenThen = screen.getByTestId("rule-when-then-R-CAND-1");
    expect(candWhenThen).toHaveTextContent("조건");
    expect(candWhenThen).toHaveTextContent("동작");
    expect(candWhenThen).toHaveTextContent("DAS6035");
    expect(candWhenThen).toHaveTextContent("강의·과제");

    // YAML disclosure starts collapsed, opens when clicked
    const yamlDetails = screen.getByTestId("rule-yaml-details-R-CAND-1") as HTMLDetailsElement;
    expect(yamlDetails.open).toBe(false);
    expect(screen.getByTestId("rule-yaml-toggle-R-CAND-1")).toHaveTextContent("규칙 코드 보기");
    await user.click(screen.getByTestId("rule-yaml-toggle-R-CAND-1"));
    expect(yamlDetails.open).toBe(true);
    expect(screen.getByTestId("rule-yaml-content-R-CAND-1")).toHaveTextContent(
      "destination_root_id: courses",
    );

    // Scoped memories: scope pills & N/3 progress bars
    expect(screen.getByTestId("memory-scope-MEM-1")).toHaveTextContent("이 폴더에서 계속");
    expect(screen.getByTestId("memory-progress-MEM-1")).toHaveTextContent("2/3");
    expect(screen.getByTestId("memory-scope-MEM-2")).toHaveTextContent("앞으로 계속");
    expect(screen.getByTestId("memory-progress-MEM-2")).toHaveTextContent("3/3");
    expect(screen.getByTestId("memory-scope-MEM-3")).toHaveTextContent("이번 한 번만");
    expect(screen.getByTestId("memory-progress-MEM-3")).toHaveTextContent("1/3");

    // 2-step delete: '삭제' -> '지우기' / '닫기'
    expect(screen.getByTestId("revoke-memory-MEM-1")).toHaveTextContent("삭제");
    await user.click(screen.getByTestId("revoke-memory-MEM-1"));
    expect(screen.getByTestId("confirm-revoke-memory-MEM-1")).toHaveTextContent("지우기");
    expect(screen.getByTestId("cancel-revoke-memory-MEM-1")).toHaveTextContent("닫기");
    await user.click(screen.getByTestId("cancel-revoke-memory-MEM-1"));
    expect(screen.queryByTestId("confirm-revoke-memory-MEM-1")).not.toBeInTheDocument();
    expect(screen.getByTestId("memory-row-MEM-1")).toBeInTheDocument();

    // 2-step revoke: Confirm sends DELETE /api/v1/memories/MEM-1 with X-Dahri-CSRF: 1
    await user.click(screen.getByTestId("revoke-memory-MEM-1"));
    await user.click(screen.getByTestId("confirm-revoke-memory-MEM-1"));

    await waitFor(() => {
      const delCall = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).endsWith("/api/v1/memories/MEM-1") &&
          (init?.method ?? "").toUpperCase() === "DELETE",
      );
      expect(delCall).toBeDefined();
      const headers = new Headers(delCall![1]?.headers);
      expect(headers.get("X-Dahri-CSRF")).toBe("1");
      expect(screen.queryByTestId("memory-row-MEM-1")).not.toBeInTheDocument();
    });
  });

  it("manages roots (add/remove/guard last root/error empathy), toggles Soft-Organize, displays 7 destinations & Sacred Fences, and jumps to Storage Audit", async () => {
    const user = userEvent.setup();
    const onGovChange = vi.fn(async () => {});
    const onJump = vi.fn();
    const onNotify = vi.fn();

    // Pass governance=null so GovernanceScopePanel exercises self-fetch GET /api/v1/governance
    render(
      <GovernanceScopePanel
        governance={null}
        onGovernanceChange={onGovChange}
        onJumpToStorageAudit={onJump}
        onNotify={onNotify}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("managed-root-row-0")).toHaveTextContent(
        "/Users/example/Desktop/Screenshots",
      );
      expect(screen.getByTestId("managed-root-row-0")).toHaveTextContent("정리 중 · 파일 12개");
      expect(screen.getByTestId("managed-root-row-1")).toHaveTextContent("폴더 없음");
    });

    // Consumer-friendly headings & labels per §3.5 + ADR-0010 3-tier modes
    expect(screen.getByText("정리할 폴더와 방식")).toBeInTheDocument();
    expect(screen.getByText("기본 정리 방식")).toBeInTheDocument();
    expect(screen.getByTestId("governance-mode-tag_in_place")).toHaveTextContent("태그만 붙이기");
    expect(screen.getByTestId("governance-mode-rename_in_place")).toHaveTextContent(
      "이름만 다듬기",
    );
    expect(screen.getByTestId("governance-mode-move_and_rename")).toHaveTextContent(
      "폴더로 옮기고 이름 다듬기",
    );
    expect(screen.getByText("파일을 옮길 폴더")).toBeInTheDocument();
    expect(screen.getByText("항상 보호하는 폴더")).toBeInTheDocument();
    expect(screen.getByTestId("add-root-button")).toHaveTextContent("폴더 추가하기");
    expect(screen.getByTestId("jump-to-storage-audit-button")).toHaveTextContent("보안 점검하기");

    // Canonical destinations & Sacred Fences rendered
    const destPanel = screen.getByTestId("canonical-destinations-panel");
    expect(destPanel).toHaveTextContent("강의·과제");
    expect(destPanel).toHaveTextContent("/Users/example/Documents/Dahri/Courses");

    const fencesPanel = screen.getByTestId("sacred-fences-panel");
    expect(within(fencesPanel).getByText("~/.ssh")).toBeInTheDocument();
    expect(within(fencesPanel).getByText("package.json")).toBeInTheDocument();

    // Jump to Security Check
    await user.click(screen.getByTestId("jump-to-storage-audit-button"));
    expect(onJump).toHaveBeenCalledTimes(1);

    // Adding a blocked path (~/.ssh) surfaces empathetic PolicyBroker error via formatApiErrorKo
    const rootInput = screen.getByTestId("add-root-input");
    await user.type(rootInput, "~/.ssh");
    await user.click(screen.getByTestId("add-root-button"));

    await waitFor(() => {
      const errBanner = screen.getByTestId("governance-error-banner");
      expect(errBanner).toHaveTextContent("보호하는 폴더나 파일은 따리가 건드리지 않아요");
      expect(errBanner).toHaveTextContent("E_SACRED_FENCE");
    });

    // Adding a safe path succeeds via PATCH /api/v1/governance
    await user.clear(rootInput);
    await user.type(rootInput, "/Users/example/Documents/Notes");
    await user.click(screen.getByTestId("add-root-button"));

    await waitFor(() => {
      expect(screen.getByTestId("managed-roots-list")).toHaveTextContent(
        "/Users/example/Documents/Notes",
      );
      expect(onGovChange).toHaveBeenCalled();
    });

    // Remove roots down to 1 -> last remaining root's '빼기' button becomes disabled
    expect(screen.getByTestId("remove-root-2")).toHaveTextContent("빼기");
    await user.click(screen.getByTestId("remove-root-2"));
    await waitFor(() => {
      expect(screen.queryByTestId("managed-root-row-2")).not.toBeInTheDocument();
    });
    await user.click(screen.getByTestId("remove-root-1"));
    await waitFor(() => {
      expect(screen.queryByTestId("managed-root-row-1")).not.toBeInTheDocument();
      expect(screen.getByTestId("remove-root-0")).toBeDisabled();
      expect(screen.getByText("폴더는 최소 1개 이상 남겨둬야 해요.")).toBeInTheDocument();
    });

    // Select 3-tier OrganizationMode radio card -> PATCHes organization_mode: "tag_in_place"
    const tagOnlyCard = screen.getByTestId("governance-mode-tag_in_place");
    expect(tagOnlyCard).toHaveAttribute("aria-checked", "false");
    await user.click(tagOnlyCard);

    await waitFor(() => {
      expect(tagOnlyCard).toHaveAttribute("aria-checked", "true");
      const patchCall = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).endsWith("/api/v1/governance") &&
          (init?.method ?? "").toUpperCase() === "PATCH" &&
          JSON.parse(String(init?.body ?? "{}")).organization_mode === "tag_in_place",
      );
      expect(patchCall).toBeDefined();
      const headers = new Headers(patchCall![1]?.headers);
      expect(headers.get("X-Dahri-CSRF")).toBe("1");
    });
  });

  it("disables Undo and shows undo_block_reason on purged batches, and uses 안전 비우기 copy instead of 임시 보관", async () => {
    const user = userEvent.setup();
    const purgedBatch: LedgerBatchSummary = {
      batch_id: "B-20261214-purged1",
      plan_id: "P-PURGE-1",
      run_id: "R-PURGE-1",
      status: "VERIFIED",
      autonomy_tier: "L2",
      created_at: "2026-12-14T03:00:00Z",
      committed_at: "2026-12-14T03:01:00Z",
      purged_at: "2026-12-14T04:00:00Z",
      can_undo: false,
      undo_block_reason: "복원 대기함을 비워 되돌릴 수 없어요.",
      trigger_kind: "storage_xray",
      approved_by: "user",
      planned_action_count: 1,
      is_sandbox: false,
      entries: [
        {
          entry_id: "E-PURGE-1",
          batch_id: "B-20261214-purged1",
          entry_kind: "directory",
          op_kind: "quarantine_move",
          state: "VERIFIED",
          pre_path: "/Users/example/Library/Developer/Xcode/DerivedData/MyApp",
          pre_volume_uuid: "VOL-APFS-001",
          pre_inode: 555111,
          pre_size_bytes: 1024 * 1024 * 500,
          pre_mtime_ns: 1733540400000000000,
          pre_tags: [],
          intended_path: "/Users/example/.dahri/quarantine/B-20261214-purged1/MyApp",
          intended_tags: [],
          post_path: "/Users/example/.dahri/quarantine/B-20261214-purged1/MyApp",
          post_tags: [],
          can_undo: false,
          undo_block_reason: "복원 대기함을 비워 되돌릴 수 없어요.",
        },
      ],
    };

    render(
      <LedgerRulesView
        batches={[purgedBatch]}
        loading={false}
        onRefresh={vi.fn(async () => {})}
        onNotify={vi.fn()}
        initialTab="history"
      />,
    );

    const row = screen.getByTestId("ledger-row-B-20261214-purged1");
    expect(row).toHaveTextContent("MyApp 안전 비우기");
    expect(row.textContent).not.toContain("임시 보관");

    const undoBtn = screen.getByTestId("undo-btn-B-20261214-purged1");
    expect(undoBtn).toBeDisabled();
    expect(screen.getByTestId("ledger-undo-block-reason-B-20261214-purged1")).toHaveTextContent(
      "복원 대기함을 비워 되돌릴 수 없어요.",
    );

    await user.click(screen.getByTestId("ledger-toggle-B-20261214-purged1"));
    const expanded = screen.getByTestId("ledger-expanded-B-20261214-purged1");
    expect(expanded).toHaveTextContent("안전 비우기");
    expect(expanded.textContent).not.toContain("임시 보관");
    expect(screen.getByTestId("expanded-undo-block-reason-B-20261214-purged1")).toHaveTextContent(
      "복원 대기함을 비워 되돌릴 수 없어요.",
    );
    expect(screen.queryByTestId("expanded-undo-btn-B-20261214-purged1")).not.toBeInTheDocument();
  });

  it("renders unified /ledger/timeline across all sources with category filter, reversibility badges, and truncation footer", async () => {
    const user = userEvent.setup();
    const timelinePayload: Required<Pick<LedgerTimelineResponse, "items">> & LedgerTimelineResponse = {
      items: [
        {
          id: "maint:1",
          source: "maintenance_audit_log",
          category: "dev_tools",
          title_ko: "중복 AI 모델 1개 하나로 합치기",
          status: "succeeded",
          domain: "ai_weights",
          reversibility: "finder_trash",
          can_undo: false,
          bytes_reclaimed: 4 * 1024 ** 3,
          item_count: 1,
          target_paths: ["/Users/test/.lmstudio/model.gguf"],
          trash_paths: ["/Users/test/.Trash/model.gguf"],
          is_sandbox: false,
          created_at: "2026-12-15T09:00:00Z",
          sort_timestamp: "2026-12-15T09:00:00Z",
          entries: [],
        },
        {
          id: "run:sim-1",
          source: "steward_cleanup_runs",
          category: "cache_build",
          title_ko: "Xcode 시뮬레이터 런타임 삭제",
          status: "succeeded",
          reversibility: "irreversible",
          can_undo: false,
          bytes_reclaimed: 2 * 1024 ** 3,
          item_count: 1,
          target_paths: [],
          trash_paths: [],
          is_sandbox: false,
          created_at: "2026-12-15T08:00:00Z",
          sort_timestamp: "2026-12-15T08:00:00Z",
          entries: [],
        },
      ],
      limit: 50,
      has_more: true,
      truncated_sources: ["action_batches"],
    };

    for (const status of ["skipped", "attention"]) {
      timelinePayload.items.push({
        ...timelinePayload.items[0], id: "maint:" + status, category: "cache_build", domain: "clean",
        title_ko: "캐시 정리", status, outcome: status, reversibility: "none", bytes_reclaimed: 0,
        target_paths: [], trash_paths: [],
      });
    }
    const timelineSpy = vi.spyOn(dahriApi, "getLedgerTimeline").mockResolvedValue(timelinePayload);

    render(
      <LedgerRulesView
        batches={[]}
        loading={false}
        onRefresh={vi.fn(async () => {})}
        onNotify={vi.fn()}
        initialTab="history"
      />,
    );

    expect(await screen.findByTestId("ledger-row-maint:1")).toHaveTextContent("중복 AI 모델 1개 하나로 합치기");
    expect(screen.getByTestId("ledger-reversibility-maint:1")).toHaveTextContent("Finder 휴지통으로 옮김");
    expect(screen.getByTestId("ledger-reversibility-run:sim-1")).toHaveTextContent("삭제 완료");
    expect(screen.getByTestId("ledger-timeline-truncation-footer")).toHaveTextContent("최근 50건 기준으로 표시하고 있어요");

    expect(screen.getByTestId("ledger-row-maint:skipped")).toHaveTextContent("건너뜀");
    expect(screen.getByTestId("ledger-row-maint:skipped")).not.toHaveTextContent("적용 완료");
    expect(screen.getByTestId("ledger-row-maint:attention")).toHaveTextContent("확인 필요");
    await user.click(screen.getByTestId("ledger-filter-needs_review"));
    expect(screen.getByTestId("ledger-row-maint:attention")).toBeInTheDocument();
    expect(screen.queryByTestId("ledger-row-maint:skipped")).toBeNull();
    await user.click(screen.getByTestId("ledger-filter-executed"));

    await user.selectOptions(screen.getByTestId("ledger-category-select"), "dev_tools");
    expect(screen.getByTestId("ledger-row-maint:1")).toBeInTheDocument();
    expect(screen.queryByTestId("ledger-row-run:sim-1")).toBeNull();
    timelineSpy.mockRestore();
  });
});
