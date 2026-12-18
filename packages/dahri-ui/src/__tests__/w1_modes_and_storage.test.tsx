import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FirstRunOnboardingCard } from "../components/FirstRunOnboardingCard";
import { GovernanceScopePanel } from "../components/GovernanceScopePanel";
import { RulesGraduationPanel } from "../components/RulesGraduationPanel";
import type {
  GovernanceResponse,
  HealthResponse,
  InboxBatchSummary,
  LedgerBatchSummary,
  RulesListResponse,
  StorageXRayResponse,
} from "../lib/types";
import { ActionInboxView } from "../views/ActionInboxView";
import { LedgerRulesView } from "../views/LedgerRulesView";
import { StorageAuditView } from "../views/StorageAuditView";

const MOCK_HEALTH: HealthResponse = {
  status: "ok",
  active_profile: "compact-qwen-4b-q4",
  omlx_ok: true,
  ollama_ok: true,
  models_loaded: ["qwen3.5:4b", "bge-m3"],
  ttft_ms: 280,
  mole_version: "1.75.0",
  vector_enabled: true,
  thermal_memory: {
    memory_measured: true,
    ram_total_bytes: 128 * 1024 ** 3,
    ram_used_bytes: 32 * 1024 ** 3,
    memory_pressure: "normal",
    thermal_state: "nominal",
  },
  selection_source: "auto",
  inference_deferred: false,
  chat_model_ready: true,
  embed_model_ready: true,
  debug_level: "INFO",
};

const BASE_GOVERNANCE: GovernanceResponse = {
  w1_managed_roots: [
    { path: "/Users/example/Downloads", exists: true, file_count: 8, screenshots_only: false, organization_paused: false },
  ],
  canonical_destinations: {
    courses: "/Users/example/Documents/Dahri/Courses",
    dev_errors: "/Users/example/Documents/Dahri/Dev-Errors",
    archive: "/Users/example/Documents/Dahri/Archive",
  },
  sacred_fences: {
    blocked_prefixes: ["~/.ssh"],
    blocked_path_segments: [".git"],
    workspace_marker_files: [".git", "package.json"],
    secret_filename_globs: [".env*"],
  },
  soft_organize_default: false,
  organization_mode: "rename_in_place",
  root_organization_modes: {},
  w3_diagnostic_roots: [],
  recommended_w3_roots: [
    {
      path: "/Users/example/Downloads",
      label_ko: "다운로드",
      reason_ko: "오래된 설치 파일과 압축 해제 빌드 캐시를 점검해요",
      exists: true,
      already_connected: false,
    },
    {
      path: "/Users/example/Library/Developer/Xcode/DerivedData",
      label_ko: "Xcode 빌드 캐시",
      reason_ko: "다시 빌드할 수 있는 Xcode 캐시를 확인해요",
      exists: true,
      already_connected: false,
    },
  ],
  detected_screenshot_dir: "/Users/example/Desktop",
  screenshot_dir_managed: false,
  screenshot_dir_blocked_reason: null,
  onboarding_completed: false,
  zero_egress_active: true,
  sample_inbox_path: "/Users/example/.dahri/sample-inbox",
  sample_seeded: false,
};

const RENAME_SCREENSHOT_ITEM: InboxBatchSummary = {
  batch_id: "B-REN-1",
  path_hash: "rename-review",
  plan_id: "P-REN-1",
  run_id: "R-REN-1",
  status: "AWAITING_APPROVAL",
  autonomy_tier: "L2",
  resolved_organization_mode: "rename_in_place",
  file_previews: {
    "F-REN-1": {
      file_id: "F-REN-1",
      basename_nfc: "스크린샷 2026-12-08 오후 1.22.10.png",
      ext: ".png",
      size_bytes: 196608,
      perception_tier: 1,
      contains_pii: false,
      is_dataless: false,
      is_image: true,
      preview_available: true,
      preview_url: "/api/v1/files/F-REN-1/preview?size=thumb",
      safe_excerpt: "TypeError: Cannot read properties of undefined",
      decision_source_ko: "로컬 추론 제안",
      screenshot_subtype: "dev_errors",
      burst_group_id: "burst-1",
      burst_group_size: 3,
      ttl_expires_at: "2026-12-01T00:00:00Z",
      ttl_expired: true,
    },
  },
  plan: {
    plan_id: "P-REN-1",
    policy_version: "1.0",
    routing_pattern: "DIRECT_1TURN",
    autonomy_tier_requested: "L2",
    ambiguity_question: null,
    actions: [
      {
        action_id: "ACT-REN-1",
        op: "rename",
        intended_path: "/Users/example/Desktop/2026-12-08_오류캡처_TypeError-undefined.png",
        entry_kind: "file",
        source_file_id: "F-REN-1",
        source_path: "/Users/example/Desktop/스크린샷 2026-12-08 오후 1.22.10.png",
        expected_volume_uuid: "VOL-1",
        expected_inode: 5511,
        expected_size_bytes: 196608,
        expected_mtime_ns: 1733631730000000000,
        destination_root_id: null,
        relative_subpath: null,
        new_basename: "2026-12-08_오류캡처_TypeError-undefined.png",
        finder_tags: ["오류캡처", "개발"],
        evidence_summary: "폴더는 그대로 두고 스크린샷 파일명만 알기 쉽게 다듬어요.",
      },
    ],
  },
  verdict: {
    plan_id: "P-REN-1",
    decision: "REQUIRE_APPROVAL",
    effective_autonomy_tier: "L2",
    additional_confirmation_required: false,
    prechecks: [
      { check_id: "WRITE_STABILIZED", passed: true, detail_ko: "저장 완료" },
      { check_id: "ALLOWED_SCOPE_AND_FENCE", passed: true, detail_ko: "허용 범위" },
      { check_id: "NO_COLLISION", passed: true, detail_ko: "충돌 없음" },
      { check_id: "NO_PII_RISK", passed: true, detail_ko: "개인정보 없음" },
      { check_id: "ANCHOR_UNCHANGED", passed: true, detail_ko: "원본 일치" },
    ],
    denial_codes: [],
  },
};

const EXTENSIONLESS_ACTIVE_TTL_ITEM: InboxBatchSummary = {
  ...RENAME_SCREENSHOT_ITEM,
  batch_id: "B-EXT-2",
  plan_id: "P-EXT-2",
  file_previews: {
    "F-EXT-2": {
      file_id: "F-EXT-2",
      basename_nfc: "README",
      ext: "",
      size_bytes: 1024,
      perception_tier: 1,
      contains_pii: false,
      is_dataless: false,
      is_image: false,
      preview_available: false,
      safe_excerpt: "임시 메모 내용",
      decision_source_ko: "로컬 추론 제안",
      ttl_expires_at: "2026-12-20T00:00:00Z",
      ttl_expired: false,
      burst_group_size: 1,
    },
  },
  plan: {
    ...RENAME_SCREENSHOT_ITEM.plan,
    plan_id: "P-EXT-2",
    actions: [
      {
        ...RENAME_SCREENSHOT_ITEM.plan.actions[0],
        action_id: "ACT-EXT-2",
        op: "write_tags",
        source_file_id: "F-EXT-2",
        source_path: "/Users/example/Desktop/README",
        new_basename: null,
      },
    ],
  },
  verdict: {
    ...RENAME_SCREENSHOT_ITEM.verdict,
    plan_id: "P-EXT-2",
  },
};

const POPULATED_XRAY: StorageXRayResponse = {
  xray: {
    mole_version: "1.75.0",
    diagnostic_roots: ["/Users/example/Downloads"],
    configured_roots: ["/Users/example/Downloads"],
    scan_status: "complete",
    isolated_temp_home_used: true,
    trash_whitelist_enforced: true,
    literal_free_bytes: 200 * 1024 ** 3,
    important_usage_available_bytes: 240 * 1024 ** 3,
    local_snapshot_names: [],
    measured_at: "2026-12-08T04:00:00Z",
    reclaimable_estimate_bytes: 1_500_000_000,
    w1_handoff_file_count: 7,
    expired_ephemeral_count: 1,
    candidates: [
      {
        path: "/Users/example/Downloads/old-proj/node_modules",
        entry_kind: "directory",
        logical_bytes: 900 * 1024 ** 2,
        private_footprint_bytes: 820 * 1024 ** 2,
        category: "build_artifact",
        excluded: false,
        exclusion_reason: null,
        restore_recipe: {
          ecosystem: "pnpm",
          command: "pnpm install --frozen-lockfile",
          lockfile_path: "/Users/example/Downloads/old-proj/pnpm-lock.yaml",
        },
      },
      {
        path: "/Users/example/Downloads/Docker.dmg",
        entry_kind: "file",
        logical_bytes: 600 * 1024 ** 2,
        private_footprint_bytes: 600 * 1024 ** 2,
        category: "installer",
        excluded: false,
        exclusion_reason: null,
        restore_recipe: {
          ecosystem: "dmg",
          command: "brew install --cask docker",
          lockfile_path: null,
        },
      },
      {
        path: "/Users/example/Desktop/otp_capture.png",
        entry_kind: "file",
        logical_bytes: 256 * 1024,
        private_footprint_bytes: 256 * 1024,
        category: "ephemeral_expired",
        excluded: false,
        exclusion_reason: null,
        restore_recipe: null,
      },
      {
        path: "/Users/example/Downloads/active-repo/node_modules",
        entry_kind: "directory",
        logical_bytes: 500 * 1024 ** 2,
        private_footprint_bytes: 500 * 1024 ** 2,
        category: "build_artifact",
        excluded: true,
        exclusion_reason: "Active Git commit within 14 days",
        restore_recipe: null,
      },
    ],
    warnings_ko: [],
  },
  dry_run: {
    advisory_only: true,
    item_count: 4,
    estimated_bytes: 420 * 1024 ** 2,
    paths: ["/Users/example/Downloads/Docker.dmg"],
  },
};

const EMPTY_XRAY: StorageXRayResponse = {
  xray: {
    ...POPULATED_XRAY.xray,
    diagnostic_roots: [],
    configured_roots: [],
    reclaimable_estimate_bytes: 0,
    w1_handoff_file_count: 0,
    candidates: [],
  },
  dry_run: null,
};

describe("Issue #47 (Wave 2D) — 3-Tier Organization Modes, Stem-Safe Inline Rename, W3 Setup & W1 Handoff", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn(async () => new Response(JSON.stringify({}), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders 3-tier OrganizationMode radio cards and hides paused folder suggestions in FirstRunOnboardingCard", async () => {
    const user = userEvent.setup();
    const onUpdateGovernance = vi.fn().mockResolvedValue(undefined);
    const onNotify = vi.fn();

    const { rerender } = render(
      <FirstRunOnboardingCard
        health={MOCK_HEALTH}
        governance={BASE_GOVERNANCE}
        onSeedSamples={vi.fn().mockResolvedValue(undefined)}
        onCleanupSamples={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onUpdateGovernance={onUpdateGovernance}
        onDismiss={vi.fn()}
        onNotify={onNotify}
      />,
    );

    // 3 selectable radio cards with 추천 pill on rename_in_place
    expect(screen.getByTestId("onboarding-mode-tag_in_place")).toHaveTextContent("태그만 붙이기");
    expect(screen.getByTestId("onboarding-mode-rename_in_place")).toHaveTextContent(
      "이름만 다듬기",
    );
    expect(screen.getByTestId("onboarding-mode-rename_in_place")).toHaveTextContent("추천");
    expect(screen.getByTestId("onboarding-mode-rename_in_place")).toHaveAttribute(
      "aria-checked",
      "true",
    );
    expect(screen.getByTestId("onboarding-mode-move_and_rename")).toHaveTextContent(
      "폴더로 옮기고 이름 다듬기",
    );

    // Click tag_in_place card -> sends organization_mode
    await user.click(screen.getByTestId("onboarding-mode-tag_in_place"));
    await waitFor(() => {
      expect(onUpdateGovernance).toHaveBeenCalledWith({ organization_mode: "tag_in_place" });
    });

    expect(screen.queryByTestId("onboarding-screenshot-connect-banner")).toBeNull();
    expect(screen.queryByTestId("onboarding-connect-screenshot-button")).toBeNull();

    rerender(
      <FirstRunOnboardingCard
        health={MOCK_HEALTH}
        governance={{
          ...BASE_GOVERNANCE,
          screenshot_dir_blocked_reason: "보호하는 시스템 폴더 안에 있어 자동으로 연결할 수 없어요.",
        }}
        onSeedSamples={vi.fn().mockResolvedValue(undefined)}
        onCleanupSamples={vi.fn().mockResolvedValue(undefined)}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onUpdateGovernance={onUpdateGovernance}
        onDismiss={vi.fn()}
        onNotify={onNotify}
      />,
    );
    expect(screen.queryByTestId("onboarding-screenshot-blocked")).toBeNull();
  });

  it("supports per-managed-root mode overrides and W3 diagnostic root management in GovernanceScopePanel", async () => {
    const user = userEvent.setup();
    let currentGov: GovernanceResponse = { ...BASE_GOVERNANCE };

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/v1/governance") && method === "PATCH") {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        if (body.root_organization_modes) {
          currentGov = {
            ...currentGov,
            root_organization_modes: body.root_organization_modes as Record<
              string,
              "tag_in_place" | "rename_in_place" | "move_and_rename"
            >,
          };
        }
        if (Array.isArray(body.w3_diagnostic_roots)) {
          currentGov = {
            ...currentGov,
            w3_diagnostic_roots: (body.w3_diagnostic_roots as string[]).map((p) => ({
              path: p,
              exists: true,
              file_count: 5,
              screenshots_only: false, organization_paused: false,
            })),
          };
        }
        return new Response(JSON.stringify(currentGov), { status: 200 });
      }
      return new Response(JSON.stringify(currentGov), { status: 200 });
    });

    render(<GovernanceScopePanel governance={currentGov} onNotify={vi.fn()} />);

    expect(screen.queryByTestId("governance-connect-screenshot-button")).toBeNull();

    // Per-managed-root mode selector pill
    const rootModeSelect = screen.getByTestId("root-mode-select-0");
    await user.selectOptions(rootModeSelect, "rename_in_place");
    await waitFor(() => {
      const patchCall = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).endsWith("/api/v1/governance") &&
          (init?.method ?? "").toUpperCase() === "PATCH" &&
          JSON.parse(String(init?.body ?? "{}")).root_organization_modes?.[
            "/Users/example/Downloads"
          ] === "rename_in_place",
      );
      expect(patchCall).toBeDefined();
    });

    // W3 Diagnostic Roots section: 1-click recommended chip + remove
    expect(screen.getByTestId("w3-diagnostic-roots-panel")).toHaveTextContent(
      "저장 공간 점검 폴더",
    );
    expect(screen.getByTestId("w3-roots-count")).toHaveTextContent("0/5개");
    await user.click(screen.getByTestId("governance-w3-recommend-0"));

    await waitFor(() => {
      expect(screen.getByTestId("w3-roots-count")).toHaveTextContent("1/5개");
      expect(screen.getByTestId("w3-root-row-0")).toHaveTextContent(
        "/Users/example/Downloads",
      );
    });

    await user.click(screen.getByTestId("remove-w3-root-0"));
    await waitFor(() => {
      expect(screen.getByTestId("w3-roots-count")).toHaveTextContent("0/5개");
    });
  });

  it.skip("renders same-folder rename diff, per-card mode switcher, stem-safe same-folder inline rename, burst badge & TTL expiry quarantine in ActionInboxView", async () => {
    const user = userEvent.setup();
    const onRefresh = vi.fn().mockResolvedValue(undefined);
    const onNotify = vi.fn();

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/replan") && method === "POST") {
        return new Response(JSON.stringify(RENAME_SCREENSHOT_ITEM), { status: 200 });
      }
      if (url.includes("/decide") && method === "POST") {
        return new Response(JSON.stringify({ batch_id: "B-REN-1", status: "VERIFIED", entries: [] }), {
          status: 200,
        });
      }
      if (url.endsWith("/api/v1/storage/quarantine-plan") && method === "POST") {
        return new Response(JSON.stringify({ plan_id: "P-Q-TTL", batch_id: "B-Q-TTL" }), {
          status: 200,
        });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    render(
      <ActionInboxView
        items={[RENAME_SCREENSHOT_ITEM, EXTENSIONLESS_ACTIVE_TTL_ITEM]}
        loading={false}
        lastScanAt={null}
        onRefresh={onRefresh}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={onNotify}
      />,
    );

    // Same-folder diff: proposed path stays in /Users/example/Desktop, never ~/Documents/Dahri
    const afterPath = screen.getByTestId("diff-after-path");
    expect(afterPath.getAttribute("title")).toBe(
      "/Users/example/Desktop/2026-12-08_오류캡처_TypeError-undefined.png",
    );
    expect(afterPath.textContent).not.toContain("~/Documents/Dahri");

    // Burst capture badge & TTL expired status chip + 1-click quarantine banner
    expect(screen.getByTestId("burst-group-badge")).toHaveTextContent("연속 캡처 3장");
    expect(screen.getByTestId("ttl-status-chip")).toHaveTextContent(
      "보관 기간이 지난 임시 캡처예요",
    );
    expect(screen.getByTestId("ttl-expired-banner")).toBeInTheDocument();

    // Clicking "임시 보관함으로 옮기기" calls POST /api/v1/storage/quarantine-plan
    await user.click(screen.getByTestId("ttl-quarantine-button"));
    await waitFor(() => {
      const qCall = fetchMock.mock.calls.find(([url]) =>
        String(url).endsWith("/api/v1/storage/quarantine-plan"),
      );
      expect(qCall).toBeDefined();
      expect(JSON.parse(String(qCall![1]?.body))).toEqual({
        candidate_paths: ["/Users/example/Desktop/스크린샷 2026-12-08 오후 1.22.10.png"],
        reason_note: "만료 임시 캡처 정리",
      });
    });

    // Per-card mode switcher calls replanInbox with organization_mode
    expect(screen.getByTestId("inbox-mode-rename_in_place")).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await user.click(screen.getByTestId("inbox-mode-tag_in_place"));
    await waitFor(() => {
      const replanCall = fetchMock.mock.calls.find(([url]) =>
        String(url).includes("/api/v1/inbox/P-REN-1/replan"),
      );
      expect(replanCall).toBeDefined();
      expect(JSON.parse(String(replanCall![1]?.body))).toEqual({
        organization_mode: "tag_in_place",
      });
    });

    // Stem-safe inline rename when keeping current folder (editDestRoot === "")
    await user.click(screen.getByTestId("edit-button"));
    expect(screen.getByTestId("edit-filename-ext-suffix")).toHaveTextContent(".png");
    expect(screen.getByTestId("edit-filename-helper")).toHaveTextContent(
      "폴더는 그대로 두고 이름만 바꿀 수 있어요. 확장자(.png)는 그대로 유지돼요.",
    );

    const stemInput = screen.getByTestId("edit-filename-stem-input");
    await user.clear(stemInput);
    expect(screen.getByTestId("edit-filename-error")).toHaveTextContent(
      "파일 이름은 비워 둘 수 없어요.",
    );
    expect(screen.getByTestId("apply-edit-button")).toBeDisabled();

    await user.type(stemInput, "2026-12-08_리액트_오류정리");
    expect(screen.getByTestId("apply-edit-button")).not.toBeDisabled();
    await user.click(screen.getByTestId("apply-edit-button"));

    await waitFor(() => {
      const editCall = fetchMock.mock.calls.find(([url]) =>
        String(url).includes("/api/v1/inbox/P-REN-1/decide"),
      );
      expect(editCall).toBeDefined();
      const body = JSON.parse(String(editCall![1]?.body));
      expect(body.decision).toBe("edit");
      expect(body.edits[0]).toMatchObject({
        action_id: "ACT-REN-1",
        destination_root_id: null,
        keep_in_current_folder: true,
        new_basename: "2026-12-08_리액트_오류정리.png",
      });
    });

    // Extensionless file with active (non-expired) TTL
    await user.click(screen.getByTestId("inbox-row-P-EXT-2"));
    expect(screen.getByTestId("ttl-status-chip")).toHaveTextContent("임시 캡처");
    expect(screen.queryByTestId("ttl-expired-banner")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("edit-button"));
    expect(screen.queryByTestId("edit-filename-ext-suffix")).not.toBeInTheDocument();
  });

  it("renders StorageAuditView with zero props, supports zero-root 1-click connect + auto-refresh, category filters & W1 handoff banner", async () => {
    const user = userEvent.setup();
    const onNavigateToInbox = vi.fn();
    const onGovernanceUpdated = vi.fn();
    let connected = false;

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/v1/storage/xray") && method === "GET") {
        return new Response(JSON.stringify(connected ? POPULATED_XRAY : EMPTY_XRAY), {
          status: 200,
        });
      }
      if (url.endsWith("/api/v1/storage/xray/refresh") && method === "POST") {
        connected = true;
        return new Response(JSON.stringify(POPULATED_XRAY), { status: 200 });
      }
      if (url.endsWith("/api/v1/governance") && method === "PATCH") {
        return new Response(
          JSON.stringify({
            ...BASE_GOVERNANCE,
            w3_diagnostic_roots: [
              { path: "/Users/example/Downloads", exists: true, file_count: 12 },
            ],
          }),
          { status: 200 },
        );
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
      if (url.includes("/api/v1/eval/scorecard")) {
        return new Response(JSON.stringify({ split: "holdout-40", k_trials: 3, gate_outcome: "NOT_RUN", active_profile: "compact-qwen-4b-q4", paired_tasks: 0, baseline_only_pass: 0, candidate_only_pass: 0, reference_version: "v1", candidate_version: "v1", systems: {}, updated_at: "2026-12-08T00:00:00Z" }), { status: 200 });
      }
      return new Response(JSON.stringify(BASE_GOVERNANCE), { status: 200 });
    });

    // Zero-props smoke render must not crash
    const { unmount } = render(<StorageAuditView />);
    await waitFor(() => {
      expect(screen.getByTestId("storage-audit-view")).toBeInTheDocument();
    });
    unmount();

    // Full interactive zero-root -> 1-click connect -> auto-refresh -> category filters & W1 handoff
    render(
      <StorageAuditView
        health={MOCK_HEALTH}
        governance={BASE_GOVERNANCE}
        onGovernanceUpdated={onGovernanceUpdated}
        onNavigateToInbox={onNavigateToInbox}
        onNotify={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("w3-zero-root-card")).toHaveTextContent(
        "저장공간을 살필 폴더를 아직 연결하지 않았어요.",
      );
    });

    // Click recommended ~/Downloads chip -> patches governance AND triggers refreshStorageXRay
    await user.click(screen.getByTestId("w3-zero-root-chip-0"));

    await waitFor(() => {
      expect(onGovernanceUpdated).toHaveBeenCalled();
      expect(screen.getByTestId("w3-w1-handoff-banner")).toHaveTextContent(
        "이 폴더의 개인 파일 7개는 정리 후보에서 빼두었어요.",
      );
      expect(screen.getByTestId("native-dry-run-strip")).toBeInTheDocument();
      expect(screen.getByTestId("native-dry-run-strip")).not.toHaveTextContent("Mole");
    });

    // W1 handoff CTA navigates to Action Inbox
    await user.click(screen.getByTestId("w3-handoff-inbox-button"));
    expect(onNavigateToInbox).toHaveBeenCalledTimes(1);

    // Category filter pills filter candidates accurately
    expect(screen.getByTestId("storage-filter-all")).toHaveTextContent("전체4");
    expect(screen.getByTestId("storage-filter-build_artifact")).toHaveTextContent("빌드 캐시1");
    expect(screen.getByTestId("storage-filter-installer")).toHaveTextContent("설치 파일1");
    expect(screen.getByTestId("storage-filter-ephemeral_expired")).toHaveTextContent(
      "만료 임시 캡처1",
    );
    expect(screen.getByTestId("storage-filter-protected")).toHaveTextContent("자동 보호됨1");

    await user.click(screen.getByTestId("storage-filter-installer"));
    expect(
      screen.getByTestId("storage-candidate-/Users/example/Downloads/Docker.dmg"),
    ).toBeInTheDocument();
    expect(
      screen.queryByTestId("storage-candidate-/Users/example/Downloads/old-proj/node_modules"),
    ).not.toBeInTheDocument();

    await user.click(screen.getByTestId("storage-filter-protected"));
    expect(
      screen.getByTestId("excluded-detail-/Users/example/Downloads/active-repo/node_modules"),
    ).toHaveTextContent(
      "최근 14일 안에 작업했거나 커밋하지 않은 변경 사항이 있는 프로젝트라 자동으로 보호했어요.",
    );
  });

  it("renders TrendPanel visual hero directly below Mac storage overview even when xray is null, with a single inline empty CTA", async () => {
    const user = userEvent.setup();
    let refreshed = false;

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/v1/storage/xray") && method === "GET") {
        return new Response(JSON.stringify(refreshed ? POPULATED_XRAY : { xray: null, dry_run: null }), {
          status: 200,
        });
      }
      if (url.endsWith("/api/v1/storage/xray/refresh") && method === "POST") {
        refreshed = true;
        return new Response(JSON.stringify(POPULATED_XRAY), { status: 200 });
      }
      if (url.endsWith("/api/v1/steward/subjects") && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              subject_id: "volume:root",
              label_ko: "Mac 저장 공간",
              kind: "volume",
              recipe_ids: [],
              muted: false,
              sensitivity_multiplier: 1,
              latest_bytes: 412 * 1024 ** 3,
              latest_status: "complete",
              delta_7d_bytes: 3 * 1024 ** 3,
              is_synthetic: false,
              sparkline_points: [
                { measured_at: "2026-12-07T00:00:00Z", bytes: 409 * 1024 ** 3, method: "statvfs", status: "complete" },
                { measured_at: "2026-12-14T00:00:00Z", bytes: 412 * 1024 ** 3, method: "statvfs", status: "complete" },
              ],
            },
          ]),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/steward/routines")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.endsWith("/api/v1/steward/cache-followups")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes("/api/v1/steward/developer-activity")) {
        return new Response(JSON.stringify({ tools: [] }), { status: 200 });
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
      if (url.includes("/api/v1/eval/scorecard")) {
        return new Response(
          JSON.stringify({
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
            updated_at: "2026-12-08T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify(BASE_GOVERNANCE), { status: 200 });
    });

    render(<StorageAuditView health={MOCK_HEALTH} governance={BASE_GOVERNANCE} onNotify={vi.fn()} />);

    expect(
      screen.queryByText("내 Mac 저장 공간 추세와 비울 수 있는 캐시를 한눈에 살펴요."),
    ).not.toBeInTheDocument();

    const emptyRefreshBtn = await screen.findByTestId("empty-xray-refresh-button");
    expect(emptyRefreshBtn).toHaveTextContent("지금 확인하기");
    expect(screen.getByText("아직 캐시 상세 진단을 실행하지 않았어요.")).toBeInTheDocument();
    // Header button is hidden when xray is null to avoid duplicate scan CTAs
    expect(screen.queryByTestId("refresh-xray-button")).not.toBeInTheDocument();

    // Visual hero trend chart is rendered directly below Mac storage overview even when xray is null
    const heroChart = await screen.findByTestId("storage-trend-hero-chart");
    expect(heroChart).toHaveTextContent("Mac 저장 공간");

    const apfsSection = screen.getByTestId("apfs-accounting-bar");
    const trendSection = screen.getByRole("region", { name: "저장 공간 추세" });
    expect(apfsSection.nextElementSibling).toBe(trendSection);

    // Clicking the single inline CTA runs Mole X-Ray and switches to the header refresh button
    await user.click(emptyRefreshBtn);
    await waitFor(() => {
      expect(screen.queryByTestId("empty-xray-refresh-button")).not.toBeInTheDocument();
      expect(screen.getByTestId("refresh-xray-button")).toBeInTheDocument();
    });
  });

  it("renders rename op labels in LedgerRulesView and RulesGraduationPanel", async () => {
    const renameRules: RulesListResponse = {
      candidates: [
        {
          rule_id: "R-RENAME-1",
          support_count: 3,
          spec: {
            rule_id: "R-RENAME-1",
            match_ext: [".png"],
            match_ocr_any: ["TypeError"],
            match_source_root: "/Users/example/Desktop",
            action_op: "rename",
            action_tags: ["오류캡처"],
            destination_root_id: null,
            relative_subpath: null,
            rename_template: "{YYYY-MM-DD}_{주제}_{핵심요약}",
          },
          yaml_preview: "action_op: rename\nrename_template: '{YYYY-MM-DD}_{주제}_{핵심요약}'",
          regression_checked: true,
          regression_fp_count: 0,
        },
      ],
      rules: [],
    };

    const renameBatches: LedgerBatchSummary[] = [
      {
        batch_id: "B-LED-REN-1",
        status: "VERIFIED",
        created_at: "2026-12-08T04:10:00Z",
        entries: [
          {
            entry_id: "E-LED-REN-1",
            batch_id: "B-LED-REN-1",
            entry_kind: "file",
            op_kind: "rename",
            state: "VERIFIED",
            pre_path: "/Users/example/Desktop/스크린샷 2026-12-08.png",
            pre_volume_uuid: "VOL-1",
            pre_inode: 777,
            pre_size_bytes: 2048,
            pre_mtime_ns: 1733631730000000000,
            pre_tags: [],
            intended_path: "/Users/example/Desktop/2026-12-08_오류캡처_로그.png",
            intended_tags: ["오류캡처"],
            post_path: "/Users/example/Desktop/2026-12-08_오류캡처_로그.png",
            post_tags: ["오류캡처"],
            can_undo: true,
          },
        ],
      },
    ];

    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/rules")) {
        return new Response(JSON.stringify(renameRules), { status: 200 });
      }
      if (url.endsWith("/api/v1/memories")) {
        return new Response(JSON.stringify({ memories: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const { unmount } = render(<RulesGraduationPanel />);
    await waitFor(() => {
      expect(screen.getByTestId("rule-when-then-R-RENAME-1")).toHaveTextContent(
        "폴더는 그대로 두고 이름을 다듬고 태그를 붙여요",
      );
    });
    unmount();

    render(
      <LedgerRulesView
        batches={renameBatches}
        loading={false}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
        initialTab="history"
        focusBatchId="B-LED-REN-1"
      />,
    );

    expect(screen.getByTestId("ledger-row-B-LED-REN-1")).toHaveTextContent("이름만 다듬기");
    expect(screen.getByTestId("ledger-entry-E-LED-REN-1")).toHaveTextContent("이름만 다듬기");
  });
});
