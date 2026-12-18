import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DevModeProvider, useDevMode } from "../lib/devMode";
import { ActionInboxView } from "../views/ActionInboxView";
import type { BatchDecideResponse, InboxBatchSummary } from "../lib/types";

const scope = vi.hoisted(() => ({ screenshots: false }));
vi.mock("../lib/productScope", async (importOriginal) => {
  const { productScope } = await importOriginal<typeof import("../lib/productScope")>();
  return { productScope: { ...productScope, get screenshots() { return scope.screenshots; } } };
});

const FIVE_PASSING_PRECHECKS = [
  { check_id: "WRITE_STABILIZED" as const, passed: true, detail_ko: "파일 크기 안정화 완료" },
  { check_id: "ALLOWED_SCOPE_AND_FENCE" as const, passed: true, detail_ko: "허용 범위 내 안전 경로" },
  { check_id: "NO_COLLISION" as const, passed: true, detail_ko: "목적지 충돌 없음" },
  { check_id: "NO_PII_RISK" as const, passed: true, detail_ko: "민감정보 미검출" },
  { check_id: "ANCHOR_UNCHANGED" as const, passed: true, detail_ko: "원본 inode·해시 일치" },
];

const ITEM_CLEAN_IMAGE: InboxBatchSummary = {
  batch_id: "B-IMG-1",
  path_hash: "courses-review",
  plan_id: "P-IMG-1",
  run_id: "R-IMG-1",
  status: "AWAITING_APPROVAL",
  autonomy_tier: "L2",
  created_at: "2026-12-07T02:15:00Z",
  is_sandbox: false,
  file_previews: {
    "F-IMG-1": {
      file_id: "F-IMG-1",
      basename_nfc: "DAS6035_week12_slide.png",
      ext: "png",
      size_bytes: 245760,
      perception_tier: 1,
      contains_pii: false,
      is_dataless: false,
      is_image: true,
      preview_available: true,
      preview_url: "/api/v1/files/F-IMG-1/preview?size=thumb",
      safe_excerpt: "DAS6035 AgentOps Week 12 강의 슬라이드: Prefix Caching 및 WAL 커밋 구조",
      decision_source_ko: "0-토큰 규칙 일치",
    },
  },
  plan: {
    plan_id: "P-IMG-1",
    policy_version: "1.0",
    routing_pattern: "DIRECT_RULE",
    autonomy_tier_requested: "L1",
    ambiguity_question: null,
    actions: [
      {
        action_id: "ACT-IMG-1",
        op: "tag_and_move_rename",
        entry_kind: "file",
        source_file_id: "F-IMG-1",
        source_path:
          "/Users/example/Desktop/very-long-archive-directory-name-for-truncation/DAS6035_week12_slide.png",
        expected_volume_uuid: "VOL-1",
        expected_inode: 2001,
        expected_size_bytes: 245760,
        expected_mtime_ns: 1700000100,
        destination_root_id: "courses",
        relative_subpath: "DAS6035",
        intended_path: "/Volumes/자료/사용자가 설정한 아주 긴 강의 자료 폴더/2026학년도 학부와 대학원 통합 수업/DAS6035/2026-12-07_DAS6035_agentops_week12.png",
        new_basename: "2026-12-07_DAS6035_agentops_week12.png",
        finder_tags: ["DAS6035", "강의노트"],
        evidence_summary: "DAS6035 과목 규칙과 OCR 슬라이드 제목이 일치합니다.",
        rule_match_id: "RULE-DAS6035",
      },
    ],
  },
  verdict: {
    plan_id: "P-IMG-1",
    decision: "REQUIRE_APPROVAL",
    effective_autonomy_tier: "L2",
    additional_confirmation_required: false,
    prechecks: FIVE_PASSING_PRECHECKS,
    denial_codes: [],
  },
};

const ITEM_PII_IMAGE: InboxBatchSummary = {
  batch_id: "B-PII-2",
  plan_id: "P-PII-2",
  run_id: "R-PII-2",
  status: "AWAITING_APPROVAL",
  autonomy_tier: "L2",
  file_previews: {
    "F-PII-2": {
      file_id: "F-PII-2",
      basename_nfc: "student_id_card_scan.png",
      ext: "png",
      size_bytes: 512000,
      perception_tier: 1,
      contains_pii: true,
      is_dataless: false,
      is_image: true,
      preview_available: true,
      preview_url: "/api/v1/files/F-PII-2/preview?size=thumb",
      safe_excerpt: "",
      decision_source_ko: "로컬 추론 제안",
    },
  },
  plan: {
    plan_id: "P-PII-2",
    policy_version: "1.0",
    routing_pattern: "REACT",
    autonomy_tier_requested: "L2",
    ambiguity_question: null,
    actions: [
      {
        action_id: "ACT-PII-2",
        op: "write_tags",
        entry_kind: "file",
        source_file_id: "F-PII-2",
        source_path: "/Users/example/Desktop/student_id_card_scan.png",
        expected_volume_uuid: "VOL-1",
        expected_inode: 2002,
        expected_size_bytes: 512000,
        expected_mtime_ns: 1700000101,
        destination_root_id: "receipts_admin",
        finder_tags: ["신분증", "민감정보"],
        evidence_summary: "민감정보 패턴이 감지되어 위치 이동 없이 태그만 제안합니다.",
      },
    ],
  },
  verdict: {
    plan_id: "P-PII-2",
    decision: "REQUIRE_APPROVAL",
    effective_autonomy_tier: "L2",
    additional_confirmation_required: false,
    prechecks: [
      ...FIVE_PASSING_PRECHECKS.slice(0, 3),
      { check_id: "NO_PII_RISK", passed: false, detail_ko: "주민번호·학번 패턴 감지됨" },
      FIVE_PASSING_PRECHECKS[4],
    ],
    denial_codes: [],
  },
};

const ITEM_DATALESS: InboxBatchSummary = {
  batch_id: "B-CLOUD-3",
  plan_id: "P-CLOUD-3",
  run_id: "R-CLOUD-3",
  status: "AWAITING_APPROVAL",
  autonomy_tier: "L1",
  file_previews: {
    "F-CLOUD-3": {
      file_id: "F-CLOUD-3",
      basename_nfc: "icloud_only_photo.png",
      ext: "png",
      size_bytes: 1048576,
      perception_tier: 0,
      contains_pii: false,
      is_dataless: true,
      is_image: true,
      preview_available: false,
      preview_url: null,
      safe_excerpt: "",
      decision_source_ko: "로컬 추론 제안",
    },
  },
  plan: {
    plan_id: "P-CLOUD-3",
    policy_version: "1.0",
    routing_pattern: "DIRECT_1TURN",
    autonomy_tier_requested: "L1",
    ambiguity_question: null,
    actions: [
      {
        action_id: "ACT-CLOUD-3",
        op: "write_tags",
        entry_kind: "file",
        source_file_id: "F-CLOUD-3",
        source_path: "/Users/example/Desktop/icloud_only_photo.png",
        expected_volume_uuid: "VOL-1",
        expected_inode: 2003,
        expected_size_bytes: 1048576,
        expected_mtime_ns: 1700000102,
        finder_tags: ["보관함"],
        evidence_summary: "iCloud 미다운로드 파일이라 파일 이름 기준으로만 태그를 제안합니다.",
      },
    ],
  },
  verdict: {
    plan_id: "P-CLOUD-3",
    decision: "REQUIRE_APPROVAL",
    effective_autonomy_tier: "L1",
    additional_confirmation_required: false,
    prechecks: FIVE_PASSING_PRECHECKS,
    denial_codes: [],
  },
};

const ITEM_PDF_DOC: InboxBatchSummary = {
  batch_id: "B-PDF-4",
  plan_id: "P-PDF-4",
  run_id: "R-PDF-4",
  status: "AWAITING_APPROVAL",
  autonomy_tier: "L2",
  file_previews: {
    "F-PDF-4": {
      file_id: "F-PDF-4",
      basename_nfc: "Yonsei_AI_Lab_Receipt.pdf",
      ext: "pdf",
      size_bytes: 148480,
      perception_tier: 1,
      contains_pii: false,
      is_dataless: false,
      is_image: false,
      preview_available: false,
      preview_url: null,
      safe_excerpt: "연세대학교 AI 연구실 세미나 다과 영수증 · 합계 48,000원",
      decision_source_ko: "교정 기억 반영",
    },
  },
  plan: {
    plan_id: "P-PDF-4",
    policy_version: "1.0",
    routing_pattern: "DIRECT_1TURN",
    autonomy_tier_requested: "L2",
    ambiguity_question: null,
    actions: [
      {
        action_id: "ACT-PDF-4",
        op: "tag_and_move_rename",
        entry_kind: "file",
        source_file_id: "F-PDF-4",
        source_path: "/Users/example/Downloads/Yonsei_AI_Lab_Receipt.pdf",
        expected_volume_uuid: "VOL-1",
        expected_inode: 2004,
        expected_size_bytes: 148480,
        expected_mtime_ns: 1700000103,
        destination_root_id: "receipts_admin",
        new_basename: "2026-12_Yonsei_AI_Lab_Receipt.pdf",
        finder_tags: ["영수증", "연구실"],
        evidence_summary: "영수증 키워드와 기존 교정 기억이 일치합니다.",
      },
    ],
  },
  verdict: {
    plan_id: "P-PDF-4",
    decision: "REQUIRE_APPROVAL",
    effective_autonomy_tier: "L2",
    additional_confirmation_required: false,
    prechecks: FIVE_PASSING_PRECHECKS,
    denial_codes: [],
  },
};

const ITEM_AMBIGUITY: InboxBatchSummary = {
  batch_id: "B-AMB-5",
  plan_id: "P-AMB-5",
  run_id: "R-AMB-5",
  status: "AWAITING_ANSWER",
  autonomy_tier: "L2",
  plan: {
    plan_id: "P-AMB-5",
    policy_version: "1.0",
    routing_pattern: "REACT",
    autonomy_tier_requested: "L2",
    ambiguity_question: {
      question_id: "Q-5",
      file_id: "F-AMB-5",
      prompt_ko: "이 파일은 '강의·과제'와 '영수증·행정' 양쪽 단서가 함께 보입니다. 어느 쪽으로 정리할까요?",
      options: ["courses", "receipts_admin"],
      reason_code: "MULTI_PROJECT",
    },
    actions: [],
  },
  verdict: {
    plan_id: "P-AMB-5",
    decision: "REQUIRE_APPROVAL",
    effective_autonomy_tier: "L2",
    additional_confirmation_required: false,
    prechecks: FIVE_PASSING_PRECHECKS,
    denial_codes: [],
  },
};

const ITEM_DENY: InboxBatchSummary = {
  batch_id: "B-DENY-6",
  plan_id: "P-DENY-6",
  run_id: "R-DENY-6",
  status: "AWAITING_APPROVAL",
  autonomy_tier: "L3",
  plan: {
    plan_id: "P-DENY-6",
    policy_version: "1.0",
    routing_pattern: "DIRECT_1TURN",
    autonomy_tier_requested: "L3",
    ambiguity_question: null,
    actions: [
      {
        action_id: "ACT-DENY-6",
        op: "move_rename",
        entry_kind: "file",
        source_file_id: "F-DENY-6",
        source_path: "/Users/example/.ssh/config",
        expected_volume_uuid: "VOL-1",
        expected_inode: 2006,
        expected_size_bytes: 1024,
        expected_mtime_ns: 1700000106,
        destination_root_id: "archive",
        new_basename: "ssh_config",
        finder_tags: [],
        evidence_summary: "보호 구역 파일",
      },
    ],
  },
  verdict: {
    plan_id: "P-DENY-6",
    decision: "DENY",
    effective_autonomy_tier: "L3",
    additional_confirmation_required: true,
    prechecks: [
      FIVE_PASSING_PRECHECKS[0],
      {
        check_id: "ALLOWED_SCOPE_AND_FENCE",
        passed: false,
        detail_ko: "신성 작업공간 울타리(.ssh) 접근 차단",
      },
    ],
    denial_codes: ["E_POLICY_DENIED"],
  },
};

describe("ActionInboxView — Wave 2 Safe Thumbnails, Segment Diff, Prechecks & Bulk Triage", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.endsWith("/api/v1/files/reveal") && method === "POST") {
        return new Response(
          JSON.stringify({ revealed_path: "/Users/example/Desktop/file.png", executed: true }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/inbox/batch-decide") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}")) as {
          plan_ids: string[];
          decision: "approve" | "reject";
        };
        const resp: BatchDecideResponse =
          body.decision === "approve"
            ? {
                decision: "approve",
                processed_count: 1,
                committed_count: 1,
                skipped: [
                  { plan_id: "P-PII-2", reason: "PII_REQUIRES_INDIVIDUAL_REVIEW" },
                  { plan_id: "P-DENY-6", reason: "HARD_DENY" },
                ],
                results: [],
              }
            : {
                decision: "reject",
                processed_count: body.plan_ids.length,
                committed_count: 0,
                skipped: [],
                results: [],
              };
        return new Response(JSON.stringify(resp), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    scope.screenshots = false;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("sends the displayed review on approval and stops after a stale destination error", async () => {
    const user = userEvent.setup();
    const onRefresh = vi.fn();
    fetchMock.mockResolvedValueOnce(Response.json({
      code: "E_TOCTOU_ANCHOR_DRIFT", message: "Changed", details: { subcode: "E_INBOX_PATH_CHANGED" },
    }, { status: 409 }));
    const props = { loading: false, lastScanAt: null, onRefresh, onTriggerScan: vi.fn(), onNotify: vi.fn() };
    const { rerender } = render(<ActionInboxView {...props} items={[ITEM_CLEAN_IMAGE]} />);
    await user.click(screen.getByTestId("approve-button"));
    const request = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/decide"));
    expect(JSON.parse(request![1].body)).toMatchObject({ decision: "approve", reviewed_path_hash: "courses-review" });
    expect(onRefresh).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "다시 불러오기" })).toBeVisible();
    expect(screen.getByTestId("approve-button")).toBeDisabled();

    // The destination was restored before the refresh returned.
    rerender(<ActionInboxView {...props} items={[{ ...ITEM_CLEAN_IMAGE }]} />);
    expect(screen.getByTestId("approve-button")).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "새 경로 확인" }));
    expect(screen.getByTestId("approve-button")).toBeEnabled();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/decide"))).toHaveLength(1);
  });

  it("requires a fresh review after a background update and pins it to the bulk decision", async () => {
    const user = userEvent.setup();
    const props = { loading: false, lastScanAt: null, onRefresh: vi.fn(), onTriggerScan: vi.fn(), onNotify: vi.fn() };
    const { rerender } = render(<ActionInboxView {...props} items={[ITEM_CLEAN_IMAGE]} />);
    await user.click(screen.getByTestId("inbox-checkbox-P-IMG-1"));
    const updated = {
      ...ITEM_CLEAN_IMAGE, path_hash: "new-review",
      plan: { ...ITEM_CLEAN_IMAGE.plan, actions: [
        { ...ITEM_CLEAN_IMAGE.plan.actions[0], intended_path: "/새 폴더/DAS6035/수업.png" },
      ] },
    };
    rerender(<ActionInboxView {...props} items={[updated]} />);
    expect(screen.getByTestId("bulk-approve-button")).toBeDisabled();
    expect(screen.getByTestId("diff-after-path")).toHaveTextContent("/새 폴더/DAS6035");
    expect(screen.getByTestId("diff-filename")).toHaveTextContent("수업.png");
    await user.click(screen.getByRole("button", { name: "새 경로 확인" }));
    fetchMock.mockResolvedValueOnce(Response.json({
      decision: "approve", processed_count: 0, committed_count: 0, results: [],
      skipped: [{ plan_id: updated.plan_id, reason: "DESTINATION_CHANGED" }],
    }));
    await user.click(screen.getByTestId("bulk-approve-button"));
    const request = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/batch-decide"));
    expect(JSON.parse(request![1].body).reviewed_path_hashes).toEqual({ "P-IMG-1": "new-review" });
    expect(screen.getByTestId("bulk-skipped-list")).toHaveTextContent("다시 검토해 주세요");
    expect(screen.getByTestId("approve-button")).toBeDisabled();
  });

  it("blocks keyboard, individual and bulk approval if any destination is unknown", async () => {
    const user = userEvent.setup();
    const item = {
      ...ITEM_CLEAN_IMAGE,
      path_hash: null,
      plan: { ...ITEM_CLEAN_IMAGE.plan, actions: [
        ...ITEM_CLEAN_IMAGE.plan.actions,
        { ...ITEM_CLEAN_IMAGE.plan.actions[0], action_id: "unknown", intended_path: null },
      ] },
    };
    render(<ActionInboxView items={[item]} loading={false} lastScanAt={null}
      onRefresh={vi.fn()} onTriggerScan={vi.fn()} onNotify={vi.fn()} />);
    expect(screen.getByTestId("approve-button")).toBeDisabled();
    expect(screen.getByText(/정리할 위치를 확인할 수 없어요/)).toBeVisible();
    fireEvent.keyDown(window, { key: "a" });
    await user.click(screen.getByTestId("inbox-checkbox-P-IMG-1"));
    expect(screen.getByTestId("bulk-approve-button")).toBeDisabled();
    expect(screen.getByTestId("bulk-reject-button")).toBeEnabled();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("decide"))).toBe(false);
  });

  it.skip("previews a screenshot habit for just the matching action and requires another approval", async () => {
    scope.screenshots = true;
    const user = userEvent.setup();
    const item = {
      ...ITEM_CLEAN_IMAGE,
      plan: {
        ...ITEM_CLEAN_IMAGE.plan,
        actions: [
          ...ITEM_CLEAN_IMAGE.plan.actions,
          {
            ...ITEM_CLEAN_IMAGE.plan.actions[0],
            action_id: "second", source_file_id: "second",
            source_path: "/inbox/Screenshot 2.png", new_basename: "second.png",
          },
        ],
      },
    };
    fetchMock.mockResolvedValueOnce(Response.json({
      enabled: true,
      suggestions: [{
        plan_id: item.plan_id, action_id: "second", destination_root_id: "design_ui",
        approval_dates: ["2026-12-10", "2026-12-09", "2026-12-08"],
      }],
    }));
    render(
      <ActionInboxView items={[item]} loading={false} lastScanAt={null}
        destinations={{ design_ui: "/Volumes/공유/디자인 시안" }}
        onRefresh={vi.fn()} onTriggerScan={vi.fn()} onNotify={vi.fn()} />,
    );
    await user.click(await screen.findByRole("button", { name: "이 폴더로 수정안 보기" }));
    expect(screen.getByTestId("edit-dest-root-select")).toHaveValue("design_ui");
    expect(screen.getByRole("option", { name: "디자인·UI (/Volumes/공유/디자인 시안)" })).toBeVisible();
    expect(screen.queryByRole("option", { name: /보관함/ })).toBeNull();
    expect(screen.getByTestId("edit-filename-stem-input")).toHaveValue("second");
    expect(screen.getByTestId("approve-button")).toBeDisabled();
    await user.keyboard("a");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await user.click(screen.getByTestId("apply-edit-button"));
    const decisions = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/decide"));
    expect(decisions).toHaveLength(1);
    expect(JSON.parse(decisions[0][1].body)).toMatchObject({
      decision: "edit", edits: [{ action_id: "second", destination_root_id: "design_ui", relative_subpath: null }],
    });
  });

  it("renders all 5 thumbnail states with zero-fetch invariants on PII and dataless, resets PII reveal on switch, and handles onError", async () => {
    const user = userEvent.setup();
    const onNotify = vi.fn();

    render(
      <ActionInboxView
        items={[ITEM_CLEAN_IMAGE, ITEM_PII_IMAGE, ITEM_DATALESS, ITEM_PDF_DOC]}
        loading={false}
        lastScanAt={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={onNotify}
      />,
    );

    // 1. IMAGE_CLEAN
    const cleanImg = screen.getByTestId("preview-image");
    expect(cleanImg).toHaveAttribute("src", "/api/v1/files/F-IMG-1/preview?size=thumb");
    expect(cleanImg).toHaveAttribute("alt", "DAS6035_week12_slide.png");
    expect(cleanImg.className).toContain("object-contain");
    expect(screen.getByTestId("decision-source-pill")).toHaveTextContent("0-토큰 규칙 일치");
    // Raw OCR excerpt and rationale are hidden when devMode === false
    expect(screen.queryByTestId("preview-safe-excerpt")).not.toBeInTheDocument();
    expect(screen.queryByText(/추천 이유/)).not.toBeInTheDocument();
    expect(screen.queryByTestId("rationale-disclosure")).not.toBeInTheDocument();

    // Finder reveal button calls POST /api/v1/files/reveal with file_id
    await user.click(screen.getByTestId("reveal-in-finder-button"));
    await waitFor(() => {
      const revealCall = fetchMock.mock.calls.find(([url]) =>
        String(url).endsWith("/api/v1/files/reveal"),
      );
      expect(revealCall).toBeDefined();
      expect(JSON.parse(String(revealCall![1]?.body))).toEqual({ file_id: "F-IMG-1" });
    });

    // 5. IMAGE_ERROR fallback when <img> fires onError
    fireEvent.error(cleanImg);
    expect(screen.queryByTestId("preview-image")).not.toBeInTheDocument();
    expect(screen.getByTestId("preview-image-error")).toHaveTextContent(
      "미리보기를 불러오지 못했어요",
    );

    // 2. IMAGE_PII_GATED — ZERO <img> mounted before explicit click
    await user.click(screen.getByTestId("inbox-row-P-PII-2"));
    expect(screen.getByTestId("preview-pii-gated")).toHaveTextContent(
      "개인정보가 들어 있어 가렸어요",
    );
    expect(screen.getByTestId("pii-reveal-button")).toHaveTextContent("잠깐 보기");
    expect(screen.queryByRole("img")).not.toBeInTheDocument();

    // Clicking "잠깐 보기" mounts the <img>
    await user.click(screen.getByTestId("pii-reveal-button"));
    const revealedImg = screen.getByTestId("preview-image");
    expect(revealedImg).toHaveAttribute("src", "/api/v1/files/F-PII-2/preview?size=thumb");
    expect(screen.getByTestId("pii-hide-button")).toHaveTextContent("다시 가리기");

    // Switching away and back MUST reset piiRevealed = false (zero <img> mounted again!)
    await user.click(screen.getByTestId("inbox-row-P-CLOUD-3"));

    // 3. DATALESS_PLACEHOLDER — ZERO <img> mounted
    expect(screen.getByTestId("preview-dataless")).toBeInTheDocument();
    expect(
      screen.getByText(/iCloud에만 있는 파일이에요 · 자동으로 내려받지 않아요/),
    ).toBeInTheDocument();
    expect(screen.getByTestId("reveal-in-finder-button")).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();

    // Switch back to PII item -> must be re-locked with zero <img>
    await user.click(screen.getByTestId("inbox-row-P-PII-2"));
    expect(screen.getByTestId("preview-pii-gated")).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();

    // 4. DOCUMENT_FALLBACK — PDF badge + size, zero <img>, OCR hidden when devMode === false
    await user.click(screen.getByTestId("inbox-row-P-PDF-4"));
    const docCard = screen.getByTestId("preview-document-fallback");
    expect(docCard).toHaveTextContent("PDF");
    expect(docCard).toHaveTextContent("145.0 KB");
    expect(screen.queryByTestId("preview-safe-excerpt")).not.toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it.skip("explains a rule-based fallback before approval", () => {
    render(
      <ActionInboxView
        items={[{ ...ITEM_CLEAN_IMAGE, planner_fallback_reason: "unavailable" }]}
        loading={false}
        lastScanAt={null}
        onRefresh={vi.fn()}
        onTriggerScan={vi.fn()}
        onNotify={vi.fn()}
      />,
    );
    expect(screen.getByText(/로컬 AI에 연결할 수 없어 기본 규칙/)).toBeVisible();
  });

  it("collapses 5/5 passing prechecks into 40px expandable bar and auto-expands on failure or DENY", async () => {
    const user = userEvent.setup();

    render(
      <ActionInboxView
        items={[ITEM_CLEAN_IMAGE, ITEM_PII_IMAGE, ITEM_DENY]}
        loading={false}
        lastScanAt={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />,
    );

    // 5/5 passing -> collapsed by default
    const toggle = screen.getByTestId("prechecks-toggle");
    expect(toggle).toHaveTextContent("안전 확인됨 · 자세히");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByTestId("prechecks-list")).not.toBeInTheDocument();

    // Expand on click
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("prechecks-list")).toBeInTheDocument();
    expect(screen.getByText("파일 저장 끝남")).toBeInTheDocument();
    expect(screen.queryByText("WRITE_STABILIZED")).not.toBeInTheDocument();

    // Failing precheck (PII) -> auto-expanded immediately
    await user.click(screen.getByTestId("inbox-row-P-PII-2"));
    expect(screen.getByTestId("prechecks-list")).toBeInTheDocument();
    expect(screen.getByText("주민번호·학번 패턴 감지됨")).toBeInTheDocument();

    // DENY item -> auto-expanded immediately
    await user.click(screen.getByTestId("inbox-row-P-DENY-6"));
    expect(screen.getByTestId("prechecks-list")).toBeInTheDocument();
    expect(screen.getByText("신성 작업공간 울타리(.ssh) 접근 차단")).toBeInTheDocument();
  });

  it.skip("renders natural Korean ambiguity labels (never raw reason codes) and collapses internal IDs inside Tier-2 disclosure", () => {
    render(
      <ActionInboxView
        items={[ITEM_AMBIGUITY, ITEM_CLEAN_IMAGE]}
        loading={false}
        lastScanAt={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />,
    );

    // Natural Korean reason badge; raw enum code NEVER shown
    expect(screen.getByTestId("ambiguity-reason-badge")).toHaveTextContent("폴더 선택");
    expect(screen.queryByText("MULTI_PROJECT")).not.toBeInTheDocument();
    // Canonical destination slugs formatted in Korean on option buttons
    expect(screen.getByRole("button", { name: "강의·과제" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "영수증·행정" })).toBeInTheDocument();

    // Tier-2 disclosure starts collapsed
    const disclosure = screen.getByTestId("technical-details-disclosure") as HTMLDetailsElement;
    expect(disclosure.open).toBe(false);
    expect(disclosure).toHaveTextContent("개발자 정보 보기");

    // Crisp 2-row diff (위치 destination folder + 이름 filename) + inline Finder tags when present
    fireEvent.click(screen.getByTestId("inbox-row-P-IMG-1"));
    const afterPath = screen.getByTestId("diff-after-path");
    const filenameRow = screen.getByTestId("diff-filename");
    expect(afterPath.querySelector('[data-diff="added"]')).not.toBeNull();
    expect(afterPath).toHaveTextContent(
      "/Volumes/자료/사용자가 설정한 아주 긴 강의 자료 폴더/2026학년도 학부와 대학원 통합 수업/DAS6035",
    );
    expect(filenameRow.querySelector('[data-diff="removed"]')).toHaveTextContent(
      "DAS6035_week12_slide.png",
    );
    expect(filenameRow.querySelector('[data-diff="added"]')).toHaveTextContent(
      "2026-12-07_DAS6035_agentops_week12.png",
    );
    expect(screen.getByTestId("diff-finder-tags")).toHaveTextContent("+DAS6035");
    expect(screen.getByTestId("diff-finder-tags")).toHaveTextContent("+강의노트");
  });

  it("supports X/checkbox/Shift+Click bulk triage, replaces single footer, disables A/E/R, handles 2-step Esc, and reports skipped reasons", async () => {
    const user = userEvent.setup();
    const onOpenLedger = vi.fn();
    const onRefresh = vi.fn().mockResolvedValue(undefined);

    render(
      <ActionInboxView
        items={[ITEM_CLEAN_IMAGE, ITEM_PII_IMAGE, ITEM_DENY]}
        loading={false}
        lastScanAt={null}
        onRefresh={onRefresh}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
        onOpenLedger={onOpenLedger}
      />,
    );

    // Initially single-item sticky footer is shown
    expect(screen.getByTestId("approve-button")).toBeInTheDocument();
    expect(screen.queryByTestId("bulk-action-bar")).not.toBeInTheDocument();

    // Open inline edit drawer first (to test 2-step Esc: drawer first, then bulk selection)
    fireEvent.keyDown(window, { key: "e" });
    expect(screen.getByTestId("inline-edit-drawer")).toBeInTheDocument();

    // Press X to select focused item (P-IMG-1) -> replaces single footer with Bulk Action Bar
    fireEvent.keyDown(window, { key: "x" });
    expect(screen.getByTestId("bulk-action-bar")).toHaveTextContent("1개 선택됨");
    expect(screen.queryByTestId("approve-button")).not.toBeInTheDocument();
    expect(screen.queryByTestId("edit-button")).not.toBeInTheDocument();
    expect(screen.queryByTestId("reject-button")).not.toBeInTheDocument();

    // While bulk selection is active, A / E / R MUST NOT trigger single-item actions
    fireEvent.keyDown(window, { key: "a" });
    fireEvent.keyDown(window, { key: "r" });
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("/decide"))).toHaveLength(0);

    // First Esc closes inline edit drawer ONLY; bulk selection stays active
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("inline-edit-drawer")).not.toBeInTheDocument();
    expect(screen.getByTestId("bulk-action-bar")).toBeInTheDocument();

    // Pressing E while bulk active must NOT reopen edit drawer
    fireEvent.keyDown(window, { key: "e" });
    expect(screen.queryByTestId("inline-edit-drawer")).not.toBeInTheDocument();

    // Second Esc clears bulk selection and restores single footer
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("bulk-action-bar")).not.toBeInTheDocument();
    expect(screen.getByTestId("approve-button")).toBeInTheDocument();

    // Checkbox click on row 0 + Shift+Click on row 2 selects all 3 items (range select)
    await user.click(screen.getByTestId("inbox-checkbox-P-IMG-1"));
    fireEvent.click(screen.getByTestId("inbox-checkbox-P-DENY-6"), { shiftKey: true });
    expect(screen.getByTestId("bulk-action-bar")).toHaveTextContent("3개 선택됨");

    // Click "한 번에 정리하기" -> calls POST /api/v1/inbox/batch-decide and reports skips
    await user.click(screen.getByTestId("bulk-approve-button"));

    await waitFor(() => {
      const batchCall = fetchMock.mock.calls.find(([url]) =>
        String(url).endsWith("/api/v1/inbox/batch-decide"),
      );
      expect(batchCall).toBeDefined();
      const [, init] = batchCall!;
      expect(new Headers(init?.headers).get("X-Dahri-CSRF")).toBe("1");
      const payload = JSON.parse(String(init?.body));
      expect(payload.decision).toBe("approve");
      expect(payload.plan_ids).toEqual(
        expect.arrayContaining(["P-IMG-1", "P-PII-2", "P-DENY-6"]),
      );
    });

    // Skip reasons displayed in natural Korean + "정리 내역 보기" calls onOpenLedger
    expect(screen.getByTestId("bulk-result-banner")).toHaveTextContent(
      "1개를 정리했어요. 원래대로 되돌리거나 정리 내역에서 볼 수 있어요.",
    );
    const skippedList = screen.getByTestId("bulk-skipped-list");
    expect(skippedList).toHaveTextContent("개인정보가 있어 따로 확인해야 해요");
    expect(skippedList).toHaveTextContent(
      "보호 규칙에 따라 막혀 있어 한 번에 정리할 수 없어요",
    );

    await user.click(screen.getByTestId("bulk-open-ledger-button"));
    expect(onOpenLedger).toHaveBeenCalledTimes(1);
    expect(onRefresh).toHaveBeenCalled();

    // Bulk reject flow
    await user.click(screen.getByTestId("inbox-checkbox-P-PII-2"));
    await user.click(screen.getByTestId("bulk-reject-button"));
    await waitFor(() => {
      const rejectCall = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).endsWith("/api/v1/inbox/batch-decide") &&
          JSON.parse(String(init?.body ?? "{}")).decision === "reject",
      );
      expect(rejectCall).toBeDefined();
    });
    expect(screen.getByTestId("bulk-result-banner")).toHaveTextContent(
      "1개를 건너뛰었어요. 원본 파일은 그대로 두었어요.",
    );
  });

  it("renders emptyInboxSlot only when items.length === 0, syncs initialSelectedPlanId, and renders sampleBannerSlot", async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <ActionInboxView
        items={[]}
        loading={false}
        lastScanAt={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
        emptyInboxSlot={<div data-testid="custom-onboarding-stepper">온보딩 스텝</div>}
        sampleBannerSlot={<div data-testid="custom-sample-banner">샘플 배너</div>}
      />,
    );

    expect(screen.getByTestId("custom-onboarding-stepper")).toBeInTheDocument();
    expect(screen.getByTestId("custom-sample-banner")).toBeInTheDocument();

    // Once items arrive with initialSelectedPlanId, emptyInboxSlot disappears and target plan is selected
    rerender(
      <ActionInboxView
        items={[ITEM_CLEAN_IMAGE, ITEM_PDF_DOC]}
        loading={false}
        lastScanAt={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
        emptyInboxSlot={<div data-testid="custom-onboarding-stepper">온보딩 스텝</div>}
        sampleBannerSlot={<div data-testid="custom-sample-banner">샘플 배너</div>}
        initialSelectedPlanId="P-PDF-4"
      />,
    );

    expect(screen.queryByTestId("custom-onboarding-stepper")).not.toBeInTheDocument();
    expect(screen.getByTestId("custom-sample-banner")).toBeInTheDocument();
    expect(screen.getByTestId("preview-document-fallback")).toHaveTextContent("PDF");

    // Switching to an empty filter tab when items.length > 0 must NOT render emptyInboxSlot
    await user.click(screen.getByRole("tab", { name: /차단/ }));
    expect(screen.queryByTestId("custom-onboarding-stepper")).not.toBeInTheDocument();
    expect(screen.getByText("해당하는 파일이 없어요.")).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /전체/ }));
    rerender(<ActionInboxView items={[ITEM_CLEAN_IMAGE]} initialSelectedPlanId="P-PDF-4"
      loading={false} lastScanAt={null} onRefresh={vi.fn()} onTriggerScan={vi.fn()} onNotify={vi.fn()} />);
    expect(screen.getByText("이 분류 계획은 대기 목록에서 빠졌어요")).toBeVisible();
    expect(screen.queryByTestId("approve-button")).toBeNull();
  });

  it("renders Toss consumer copy in inline edit drawer and reveals precheck IDs + DevDetails only in devMode", async () => {
    const user = userEvent.setup();

    function Harness() {
      const { toggleDevMode } = useDevMode();
      return (
        <>
          <button type="button" onClick={toggleDevMode} data-testid="test-dev-toggle">
            toggle
          </button>
          <ActionInboxView
            items={[ITEM_CLEAN_IMAGE]}
            loading={false}
            lastScanAt={null}
            onRefresh={vi.fn().mockResolvedValue(undefined)}
            onTriggerScan={vi.fn().mockResolvedValue(undefined)}
            onNotify={vi.fn()}
          />
        </>
      );
    }

    render(
      <DevModeProvider>
        <Harness />
      </DevModeProvider>,
    );

    const disclosure = screen.getByTestId("technical-details-disclosure") as HTMLDetailsElement;
    expect(disclosure.open).toBe(false);
    // Rationale & OCR are completely absent when devMode === false
    expect(screen.queryByTestId("rationale-disclosure")).not.toBeInTheDocument();
    expect(screen.queryByTestId("preview-safe-excerpt")).not.toBeInTheDocument();
    expect(screen.queryByText(/DAS6035 과목 규칙과 OCR/)).not.toBeInTheDocument();

    // Enable devMode -> Technical details DevDetails opens automatically, while 판단 근거 보기 stays collapsed by default
    await user.click(screen.getByTestId("test-dev-toggle"));
    expect(disclosure.open).toBe(true);
    const rationale = screen.getByTestId("rationale-disclosure") as HTMLDetailsElement;
    expect(rationale.open).toBe(false);
    expect(rationale).toHaveTextContent("판단 근거 보기");
    expect(screen.getByTestId("dev-evidence-summary")).toHaveTextContent(
      "DAS6035 과목 규칙과 OCR 슬라이드 제목이 일치합니다.",
    );
    expect(screen.getByTestId("preview-safe-excerpt")).toHaveTextContent("Prefix Caching");

    // Expanding prechecks in devMode reveals raw check IDs alongside consumer labels
    await user.click(screen.getByTestId("prechecks-toggle"));
    expect(screen.getByText("파일 저장 끝남")).toBeInTheDocument();
    expect(screen.getByTestId("precheck-id-WRITE_STABILIZED")).toHaveTextContent(
      "WRITE_STABILIZED",
    );

    // Inline edit drawer consumer copy
    await user.click(screen.getByTestId("edit-button"));
    const drawer = screen.getByTestId("inline-edit-drawer");
    expect(drawer).toHaveTextContent("직접 수정하기");
    expect(drawer).toHaveTextContent("옮길 폴더");
    expect(drawer).toHaveTextContent("다음에도 이렇게 정리할까요?");
    expect(drawer).toHaveTextContent("이번 한 번만");
    expect(drawer).toHaveTextContent("이 폴더에서 계속");
    expect(drawer).toHaveTextContent("앞으로 계속");
    expect(drawer).toHaveTextContent("수정 내용 적용하기");
    expect(drawer).not.toHaveTextContent("취소");
  });

  it("supports preview size presets persisted in localStorage, lazy size=full Lightbox, modal shortcut blocking, and zero-fetch PII/dataless safety", async () => {
    const store = new Map<string, string>();
    Object.defineProperty(window, "localStorage", {
      value: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => { store.set(k, String(v)); },
        removeItem: (k: string) => { store.delete(k); },
        clear: () => { store.clear(); },
      },
      configurable: true,
      writable: true,
    });
    const user = userEvent.setup();
    const { unmount } = render(
      <ActionInboxView
        items={[ITEM_CLEAN_IMAGE, ITEM_PII_IMAGE, ITEM_DATALESS, ITEM_DENY]}
        loading={false}
        lastScanAt={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />,
    );

    // Default size is 기본 (320px), inline preview uses size=thumb
    const trigger = screen.getByTestId("preview-image-trigger");
    expect(trigger).toHaveAttribute("data-preview-size", "md");
    expect(trigger).toHaveStyle({ height: "320px" });
    expect(screen.getByTestId("preview-image")).toHaveAttribute(
      "src",
      "/api/v1/files/F-IMG-1/preview?size=thumb",
    );

    // Switch to 작게 (180px) and 크게 (460px) and verify localStorage persistence
    await user.click(screen.getByTestId("preview-size-sm"));
    expect(trigger).toHaveStyle({ height: "180px" });
    expect(window.localStorage.getItem("dahri-inbox-preview-size")).toBe("sm");

    await user.click(screen.getByTestId("preview-size-lg"));
    expect(trigger).toHaveStyle({ height: "460px" });
    expect(window.localStorage.getItem("dahri-inbox-preview-size")).toBe("lg");

    // Clicking preview opens accessible Lightbox lazily fetching size=full
    await user.click(trigger);
    const lightbox = screen.getByTestId("preview-lightbox");
    expect(lightbox).toHaveAttribute("role", "dialog");
    expect(lightbox).toHaveAttribute("aria-modal", "true");
    expect(screen.getByTestId("preview-lightbox-image")).toHaveAttribute(
      "src",
      "/api/v1/files/F-IMG-1/preview?size=full",
    );

    // While Lightbox is open, single-key shortcuts a/e/r/x MUST be blocked
    fireEvent.keyDown(window, { key: "a" });
    fireEvent.keyDown(window, { key: "r" });
    fireEvent.keyDown(window, { key: "e" });
    fireEvent.keyDown(window, { key: "x" });
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("/decide"))).toHaveLength(0);
    expect(screen.queryByTestId("inline-edit-drawer")).not.toBeInTheDocument();
    expect(screen.queryByTestId("bulk-action-bar")).not.toBeInTheDocument();

    // Escape closes Lightbox
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("preview-lightbox")).not.toBeInTheDocument();

    // Reopen and close via backdrop click
    await user.click(screen.getByTestId("preview-image-trigger"));
    expect(screen.getByTestId("preview-lightbox")).toBeInTheDocument();
    await user.click(screen.getByTestId("preview-lightbox-backdrop"));
    expect(screen.queryByTestId("preview-lightbox")).not.toBeInTheDocument();

    // Reopen and verify switching batch resets Lightbox
    await user.click(screen.getByTestId("preview-image-trigger"));
    expect(screen.getByTestId("preview-lightbox")).toBeInTheDocument();
    await user.click(screen.getByTestId("inbox-row-P-PII-2"));
    expect(screen.queryByTestId("preview-lightbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();

    // Reveal PII -> inline thumb mounts, then clicking opens size=full Lightbox, hiding closes Lightbox & unmounts img
    await user.click(screen.getByTestId("pii-reveal-button"));
    expect(screen.getByTestId("preview-image")).toHaveAttribute(
      "src",
      "/api/v1/files/F-PII-2/preview?size=thumb",
    );
    await user.click(screen.getByTestId("preview-image-trigger"));
    expect(screen.getByTestId("preview-lightbox-image")).toHaveAttribute(
      "src",
      "/api/v1/files/F-PII-2/preview?size=full",
    );
    await user.click(screen.getByTestId("preview-lightbox-close"));
    expect(screen.queryByTestId("preview-lightbox")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("pii-hide-button"));
    expect(screen.queryByRole("img")).not.toBeInTheDocument();

    // DENY item with empty finder_tags omits Finder tags row below 2-row diff
    await user.click(screen.getByTestId("inbox-row-P-DENY-6"));
    expect(screen.getByTestId("inbox-two-row-diff")).toBeInTheDocument();
    expect(screen.queryByTestId("diff-finder-tags")).not.toBeInTheDocument();

    unmount();

    // Remounting preserves localStorage size ("lg" -> 460px)
    render(
      <ActionInboxView
        items={[ITEM_CLEAN_IMAGE]}
        loading={false}
        lastScanAt={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />,
    );
    expect(screen.getByTestId("preview-image-trigger")).toHaveStyle({ height: "460px" });
    window.localStorage.removeItem("dahri-inbox-preview-size");
  });
});
