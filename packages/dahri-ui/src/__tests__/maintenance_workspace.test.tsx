import { readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { CommandPalette } from "../components/CommandPalette";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import type {
  CleanPlanResponse,
  InstallerPlanResponse,
  OptimizePlanResponse,
  PurgePlanResponse,
  SlimInventoryResponse,
  SlimPlanResponse,
  SystemStatusSnapshot,
  UninstallInventoryResponse,
  UninstallPlanResponse,
} from "../lib/types";
import { MaintenancePanel } from "../components/storage/MaintenancePanel";
import { StorageCleanupPanel } from "../components/storage/StorageCleanupPanel";
import { DeveloperActivityPanel } from "../components/steward/DeveloperActivityPanel";
import { DisconnectedIdeWorkspacesSection } from "../components/steward/DisconnectedIdeWorkspacesSection";
import { StorageDonutChart } from "../components/steward/StorageDonutChart";
import { DevModeProvider, useDevMode } from "../lib/devMode";
import { StorageAuditView } from "../views/StorageAuditView";
import { DeviceChoices } from "../views/DeviceChoices";

const GIB = 1024 ** 3;
const MIB = 1024 ** 2;

const MOCK_STATUS: SystemStatusSnapshot = {
  cpu_percent: 42.5,
  cpu_per_core: [48, 37, 25, 20],
  p_core_count: 8,
  e_core_count: 4,
  memory_total_bytes: 32 * GIB,
  memory_used_bytes: 21 * GIB,
  memory_wired_bytes: 6 * GIB,
  memory_compressed_bytes: 3 * GIB,
  swap_used_bytes: 512 * MIB,
  memory_pressure: "warn",
  thermal_state: "fair",
  disk_total_bytes: 1000 * GIB,
  disk_free_bytes: 180 * GIB,
  disk_purgeable_bytes: 24 * GIB,
  local_snapshot_count: 2,
  battery_percent: 84,
  battery_charging: true,
  power_source: "ac",
  trash_approx_bytes: 400 * MIB,
  trash_approx_complete: false,
  zombie_count: 1,
  zombie_parents: ["launchd"],
  zombie_parents_complete: true,
  top_cpu_processes: [
    { pid: 402, ppid: 1, command: "SourceKitService", cpu_percent: 68.4, memory_bytes: 1.5 * GIB, is_zombie: false },
  ],
  top_memory_processes: [
    { pid: 402, ppid: 1, command: "SourceKitService", cpu_percent: 68.4, memory_bytes: 1.5 * GIB, is_zombie: false },
  ],
  process_alerts: [
    {
      pid: 402,
      ppid: 1,
      command: "SourceKitService",
      cpu_percent: 68.4,
      consecutive_samples: 4,
      reason_ko: "계속 높은 CPU를 사용하고 있어요",
    },
  ],
  health_score: 74,
  bottleneck_level: "watch",
  bottleneck_summary_ko: "메모리 여유가 적고 CPU를 오래 쓰는 앱이 있어요.",
  launch_agents_complete: true,
  causal_summary_ko: "메모리 사용 상위 앱 묶음은 SourceKitService (1.5 GiB)예요.",
  source: "swift",
  captured_at: "2026-12-15T05:00:00Z",
};

const MOCK_CLEAN_PLAN: CleanPlanResponse = {
  plan_id: "mplan-clean-1",
  scan_status: "partial",
  gross_reclaimable_bytes: 900 * MIB,
  net_reclaimable_bytes: 700 * MIB,
  approval_grant: {
    plan_id: "mplan-clean-1",
    domain: "clean",
    token: "tok-clean-1",
    targets_digest: "dig-1",
    expires_at: "2026-12-15T06:00:00Z",
    item_count: 4,
    total_bytes: 700 * MIB,
  },
  generated_at: "2026-12-15T05:00:00Z",
  items: [
    {
      item_id: "c-0",
      domain: "clean",
      label: "Xcode 파생 빌드 캐시",
      path: "/Users/example/Library/Developer/Xcode/DerivedData",
      category: "개발 도구 캐시",
      size_bytes: 400 * MIB,
      net_size_bytes: 400 * MIB,
      covered_by: null,
      regret_tier: 0,
      selected_by_default: true,
      disposal_mode: "quarantine",
      undoable: true,
      explanation: {
        source_rule: "xcode_derived_data",
        size_bytes: 400 * MIB,
        regret_tier: 0,
        recoverability: "다음 빌드 때 Xcode가 자동으로 다시 만들어요.",
        why_safe: "소스 코드가 아닌 중간 컴파일 결과물만 들어 있어요.",
        why_kept_if_filtered: null,
      },
      expected_stat: null,
      protected_reason: null,
      churn_demoted: false,
      churn_score: 0,
      metadata: {},
    },
    {
      item_id: "c-1",
      domain: "clean",
      label: "pnpm 캐시",
      path: "/Users/example/Library/Caches/pnpm",
      category: "패키지 캐시",
      size_bytes: 200 * MIB,
      net_size_bytes: 0,
      covered_by: "사용자 캐시 묶음",
      regret_tier: 1,
      selected_by_default: false,
      disposal_mode: "quarantine",
      undoable: true,
      explanation: {
        source_rule: "pnpm_cache",
        size_bytes: 200 * MIB,
        regret_tier: 1,
        recoverability: "패키지 설치 때 다시 내려받아요.",
        why_safe: "프로젝트 폴더 밖의 공용 캐시예요.",
        why_kept_if_filtered: null,
      },
      expected_stat: null,
      protected_reason: null,
      churn_demoted: false,
      churn_score: 0,
      metadata: {},
    },
    {
      item_id: "c-2",
      domain: "clean",
      label: "iOS 시뮬레이터 런타임 캐시",
      path: "/Users/example/Library/Developer/CoreSimulator/Caches",
      category: "개발 도구 캐시",
      size_bytes: 200 * MIB,
      net_size_bytes: 200 * MIB,
      covered_by: null,
      regret_tier: 2,
      selected_by_default: true,
      disposal_mode: "quarantine",
      undoable: true,
      explanation: {
        source_rule: "core_sim_cache",
        size_bytes: 200 * MIB,
        regret_tier: 2,
        recoverability: "시뮬레이터를 열 때 다시 내려받아 시간이 조금 걸려요.",
        why_safe: "앱 실행에 필요한 이미지 캐시예요.",
        why_kept_if_filtered: null,
      },
      expected_stat: null,
      protected_reason: null,
      churn_demoted: false,
      churn_score: 0,
      metadata: {},
    },
    {
      item_id: "c-3",
      domain: "clean",
      label: "외장 볼륨 캐시",
      path: "/Volumes/External/Caches/Demo",
      category: "보조 캐시",
      size_bytes: 100 * MIB,
      net_size_bytes: 100 * MIB,
      covered_by: null,
      regret_tier: 3,
      selected_by_default: false,
      disposal_mode: "trash",
      undoable: false,
      explanation: {
        source_rule: "external_cache",
        size_bytes: 100 * MIB,
        regret_tier: 3,
        recoverability: "다시 생성하려면 설정을 다시 맞춰야 해요.",
        why_safe: "외부 볼륨에 있어 Finder 휴지통으로 옮겨요.",
        why_kept_if_filtered: null,
      },
      expected_stat: null,
      protected_reason: null,
      churn_demoted: false,
      churn_score: 0,
      metadata: {},
    },
  ],
  protected_items: [
    {
      item_id: "p-1",
      domain: "clean",
      label: "로컬 AI 모델 가중치",
      path: "/Users/example/.ollama/models",
      category: "AI 모델",
      size_bytes: 4 * GIB,
      net_size_bytes: 0,
      covered_by: null,
      regret_tier: 3,
      selected_by_default: false,
      disposal_mode: "audit_only",
      undoable: false,
      explanation: {
        source_rule: "ml_weights_protected",
        size_bytes: 4 * GIB,
        regret_tier: 3,
        recoverability: "다시 내려받으려면 큰 용량이 필요해요.",
        why_safe: "AI 모델 파일은 자동으로 보호해요.",
        why_kept_if_filtered: "AI 모델 가중치는 삭제하지 않고 그대로 두었어요.",
      },
      expected_stat: null,
      protected_reason: "AI 모델 가중치는 삭제하지 않고 그대로 두었어요.",
      churn_demoted: false,
      churn_score: 0,
      metadata: {},
    },
  ],
};

const MOCK_PURGE_PLAN: PurgePlanResponse = {
  plan_id: "mplan-purge-1",
  scan_status: "complete",
  gross_reclaimable_bytes: 300 * MIB,
  net_reclaimable_bytes: 300 * MIB,
  approval_grant: {
    plan_id: "mplan-purge-1",
    domain: "purge",
    token: "tok-purge-1",
    targets_digest: "dig-p1",
    expires_at: "2026-12-15T06:00:00Z",
    item_count: 1,
    total_bytes: 300 * MIB,
  },
  generated_at: "2026-12-15T05:00:00Z",
  items: [
    {
      item_id: "pg-1",
      domain: "purge",
      label: "SwiftPM 빌드 폴더",
      path: "/Users/example/Projects/demo/.build",
      category: "빌드 산출물",
      size_bytes: 300 * MIB,
      net_size_bytes: 300 * MIB,
      covered_by: null,
      regret_tier: 1,
      selected_by_default: true,
      disposal_mode: "quarantine",
      undoable: true,
      explanation: {
        source_rule: "swiftpm_build",
        size_bytes: 300 * MIB,
        regret_tier: 1,
        recoverability: "swift build로 다시 만들 수 있어요.",
        why_safe: "최근 14일 안에 수정되지 않은 빌드 폴더예요.",
        why_kept_if_filtered: null,
      },
      expected_stat: null,
      protected_reason: null,
      churn_demoted: false,
      churn_score: 0,
      metadata: {},
    },
  ],
  protected_items: [],
};

const MOCK_INSTALLERS_PLAN: InstallerPlanResponse = {
  plan_id: "mplan-inst-1",
  scan_status: "complete",
  total_bytes: 150 * MIB,
  approval_grant: {
    plan_id: "mplan-inst-1",
    domain: "installer",
    token: "tok-inst-1",
    targets_digest: "dig-i1",
    expires_at: "2026-12-15T06:00:00Z",
    item_count: 1,
    total_bytes: 150 * MIB,
  },
  generated_at: "2026-12-15T05:00:00Z",
  items: [
    {
      item_id: "inst-1",
      domain: "installer",
      label: "Raycast.dmg",
      path: "/Users/example/Downloads/Raycast.dmg",
      category: "설치 파일",
      size_bytes: 150 * MIB,
      net_size_bytes: 150 * MIB,
      covered_by: null,
      regret_tier: 0,
      selected_by_default: false,
      disposal_mode: "trash",
      undoable: false,
      explanation: {
        source_rule: "dmg_installer",
        size_bytes: 150 * MIB,
        regret_tier: 0,
        recoverability: "이미 설치가 끝난 디스크 이미지예요.",
        why_safe: "Finder 휴지통으로 옮겨도 설치된 앱은 그대로 남아요.",
        why_kept_if_filtered: null,
      },
      expected_stat: null,
      protected_reason: null,
      churn_demoted: false,
      churn_score: 0,
      metadata: {},
    },
  ],
  protected_items: [],
};

const MOCK_UNINSTALL_INV: UninstallInventoryResponse = {
  scan_status: "complete",
  scanned_at: "2026-12-15T05:00:00Z",
  apps: [
    {
      app_id: "app-adobe-ps",
      name: "Adobe Photoshop",
      bundle_id: "com.adobe.Photoshop",
      bundle_path: "/Applications/Adobe Photoshop.app",
      version: "26.0",
      source: "application",
      cask_token: null,
      size_bytes: 2 * GIB,
      architectures: ["arm64", "x86_64"],
      is_apple_system: false,
      is_critical_protected: false,
      is_data_protected: true,
      official_uninstaller_hint: "Creative Cloud 앱에서 공식 제거 프로그램을 실행하는 방법을 권장해요.",
      last_used_at: null,
    },
    {
      app_id: "app-iterm",
      name: "iTerm",
      bundle_id: "com.googlecode.iterm2",
      bundle_path: "/Applications/iTerm.app",
      version: "3.5.0",
      source: "homebrew_cask",
      cask_token: "iterm2",
      size_bytes: 120 * MIB,
      architectures: ["arm64"],
      is_apple_system: false,
      is_critical_protected: false,
      is_data_protected: false,
      official_uninstaller_hint: null,
      last_used_at: null,
    },
  ],
};

const MOCK_SLIM_INV: SlimInventoryResponse = {
  host_arch: "arm64",
  is_apple_silicon: true,
  scan_status: "complete",
  scanned_at: "2026-12-15T05:00:00Z",
  apps: [
    {
      app_id: "app-adobe-ps",
      name: "Adobe Photoshop",
      bundle_id: "com.adobe.Photoshop",
      bundle_path: "/Applications/Adobe Photoshop.app",
      team_identifier: "JQ525L2MZD",
      total_bytes: 2 * GIB,
      estimated_savings_bytes: 680 * MIB,
      mach_o_targets: 4,
      sealed_excluded_targets: 1,
      arm64e_excluded_targets: 0,
      eligible: true,
      ineligible_reason_ko: null,
    },
  ],
};

const MOCK_UNINSTALL_PLAN: UninstallPlanResponse = {
  plan_id: "mplan-uninst-1",
  app: MOCK_UNINSTALL_INV.apps![0],
  scan_status: "complete",
  sibling_present: true,
  sibling_apps: ["Adobe Illustrator"],
  official_uninstaller_guidance: "Creative Cloud 공식 제거 도구를 먼저 사용해 주세요.",
  brew_nozap_command: null,
  approval_grant: {
    plan_id: "mplan-uninst-1",
    domain: "uninstall",
    token: "tok-uninst-1",
    targets_digest: "dig-u1",
    expires_at: "2026-12-15T06:00:00Z",
    item_count: 2,
    total_bytes: 2.1 * GIB,
  },
  generated_at: "2026-12-15T05:00:00Z",
  buckets: [
    {
      bucket: "own",
      label_ko: "앱 본체",
      total_bytes: 2 * GIB,
      selectable: true,
      items: [
        {
          item_id: "u-own-1",
          domain: "uninstall",
          label: "Adobe Photoshop.app",
          path: "/Applications/Adobe Photoshop.app",
          category: "앱 본체",
          size_bytes: 2 * GIB,
          net_size_bytes: 2 * GIB,
          covered_by: null,
          regret_tier: 2,
          selected_by_default: true,
          disposal_mode: "trash",
          undoable: false,
          explanation: {
            source_rule: "app_bundle",
            size_bytes: 2 * GIB,
            regret_tier: 2,
            recoverability: "Finder 휴지통에서 복원할 수 있어요.",
            why_safe: "선택한 앱 본체예요.",
            why_kept_if_filtered: null,
          },
          expected_stat: null,
          protected_reason: null,
          churn_demoted: false,
          churn_score: 0,
          metadata: {},
        },
      ],
    },
    {
      bucket: "with_data",
      label_ko: "함께 정리할 캐시·설정",
      total_bytes: 80 * MIB,
      selectable: true,
      items: [
        {
          item_id: "u-with-1",
          domain: "uninstall",
          label: "앱 전용 캐시",
          path: "/Users/example/Library/Caches/com.adobe.Photoshop",
          category: "캐시",
          size_bytes: 80 * MIB,
          net_size_bytes: 80 * MIB,
          covered_by: null,
          regret_tier: 0,
          selected_by_default: true,
          disposal_mode: "trash",
          undoable: false,
          explanation: {
            source_rule: "app_cache",
            size_bytes: 80 * MIB,
            regret_tier: 0,
            recoverability: "앱을 다시 쓰면 새로 만들어져요.",
            why_safe: "이 앱 전용 캐시 폴더예요.",
            why_kept_if_filtered: null,
          },
          expected_stat: null,
          protected_reason: null,
          churn_demoted: false,
          churn_score: 0,
          metadata: {},
        },
      ],
    },
    {
      bucket: "keep_data",
      label_ko: "기본 유지 데이터",
      total_bytes: 50 * MIB,
      selectable: false,
      items: [
        {
          item_id: "u-keep-1",
          domain: "uninstall",
          label: "Adobe 공유 설정",
          path: "/Users/example/Library/Group Containers/com.adobe.shared",
          category: "공유 데이터",
          size_bytes: 50 * MIB,
          net_size_bytes: 50 * MIB,
          covered_by: null,
          regret_tier: 3,
          selected_by_default: false,
          disposal_mode: "audit_only",
          undoable: false,
          explanation: {
            source_rule: "sibling_shared",
            size_bytes: 50 * MIB,
            regret_tier: 3,
            recoverability: "다른 앱에서 쓰는 설정이에요.",
            why_safe: "같은 제조사 앱이 남아 있어 보호해요.",
            why_kept_if_filtered: "같은 제조사 앱이 남아 있어 공유 데이터를 지켜요.",
          },
          expected_stat: null,
          protected_reason: "같은 제조사 앱이 남아 있어 공유 데이터를 지켜요.",
          churn_demoted: false,
          churn_score: 0,
          metadata: {},
        },
      ],
    },
    {
      bucket: "review_only_system_files",
      label_ko: "검토 전용 시스템 파일",
      total_bytes: 12 * MIB,
      selectable: false,
      items: [
        {
          item_id: "u-sys-1",
          domain: "uninstall",
          label: "공용 데몬 설정",
          path: "/Library/LaunchDaemons/com.adobe.acc.installer.plist",
          category: "시스템 파일",
          size_bytes: 12 * MIB,
          net_size_bytes: 12 * MIB,
          covered_by: null,
          regret_tier: 3,
          selected_by_default: false,
          disposal_mode: "audit_only",
          undoable: false,
          explanation: {
            source_rule: "system_daemon_review",
            size_bytes: 12 * MIB,
            regret_tier: 3,
            recoverability: "수동 검토 대상이에요.",
            why_safe: "시스템 경로 파일은 따리가 자동으로 지우지 않아요.",
            why_kept_if_filtered: null,
          },
          expected_stat: null,
          protected_reason: null,
          churn_demoted: false,
          churn_score: 0,
          metadata: {},
        },
      ],
    },
  ],
};

const MOCK_SLIM_PLAN: SlimPlanResponse = {
  plan_id: "mplan-slim-1",
  app: MOCK_SLIM_INV.apps![0],
  slim_targets: ["/Applications/Adobe Photoshop.app/Contents/MacOS/Adobe Photoshop"],
  excluded_sealed_targets: [
    "/Applications/Adobe Photoshop.app/Contents/Frameworks/Helper.framework/Resources/data.bin",
  ],
  baseline_codesign_valid: true,
  baseline_spctl_status: "accepted",
  estimated_savings_bytes: 680 * MIB,
  approval_grant: {
    plan_id: "mplan-slim-1",
    domain: "slim",
    token: "tok-slim-1",
    targets_digest: "dig-s1",
    expires_at: "2026-12-15T06:00:00Z",
    item_count: 1,
    total_bytes: 680 * MIB,
  },
  generated_at: "2026-12-15T05:00:00Z",
};

const MOCK_OPTIMIZE_PLAN: OptimizePlanResponse = {
  plan_id: "mplan-opt-1",
  approval_grant: {
    plan_id: "mplan-opt-1",
    domain: "optimize",
    token: "tok-opt-1",
    targets_digest: "dig-o1",
    expires_at: "2026-12-15T06:00:00Z",
    item_count: 2,
    total_bytes: 0,
  },
  generated_at: "2026-12-15T05:00:00Z",
  executable_actions: [
    {
      action_id: "broken_preferences_repair",
      title_ko: "손상된 앱 설정 파일 정리",
      category_ko: "설정 안정성",
      description_ko: "깨진 사용자 설정 파일을 찾아 Finder 휴지통으로 옮겨요.",
      requires_sudo: false,
      outcome: "attention",
      finding_count: 1,
      finding_summary_ko: "손상된 설정 파일 1개를 찾았어요.",
      target_paths: ["/Users/example/Library/Preferences/com.example.broken.plist"],
      selectable: true,
      selected_by_default: true,
      terminal_handoff: null,
    },
    {
      action_id: "launch_agents_cleanup",
      title_ko: "로그인 실행 항목 살펴보기",
      category_ko: "백그라운드 점검",
      description_ko: "삭제된 앱의 남은 실행 항목이 있는지 확인해요.",
      requires_sudo: false,
      outcome: "unchanged",
      finding_count: 0,
      finding_summary_ko: "이상한 항목이 없어요.",
      target_paths: [],
      selectable: true,
      selected_by_default: false,
      terminal_handoff: null,
    },
  ],
  handoff_actions: [
    {
      action_id: "spotlight_index_optimize",
      title_ko: "Spotlight 검색 인덱스 다시 만들기",
      category_ko: "시스템 인덱스",
      description_ko: "관리자 권한이 필요해 터미널에서 직접 실행해야 해요.",
      requires_sudo: true,
      outcome: "skipped",
      finding_count: 0,
      finding_summary_ko: "터미널에서 직접 실행해 주세요.",
      target_paths: [],
      selectable: false,
      selected_by_default: false,
      terminal_handoff: {
        action_id: "spotlight_index_optimize",
        title: "Spotlight 검색 인덱스 다시 만들기",
        reason: "시스템 전체 검색 인덱스를 재구성하려면 관리자 권한이 필요해요.",
        command: "sudo mdutil -E /",
        requires_sudo: true,
        reversible_note: "인덱스 재생성은 시간이 걸리지만 기존 파일은 바뀌지 않아요.",
      },
    },
  ],
};

function installWorkspaceFetchMock(overrides?: Record<string, () => Response>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString();
    const method = (init?.method ?? "GET").toUpperCase();

    if (overrides) {
      for (const [suffix, handler] of Object.entries(overrides)) {
        if (url.endsWith(suffix)) {
          return handler();
        }
      }
    }

    if (url.endsWith("/api/v1/health")) {
      return new Response(
        JSON.stringify({
          status: "ok",
          active_profile: "compact-qwen-4b-q4",
          omlx_ok: true,
          ollama_ok: true,
          models_loaded: [],
          vector_enabled: true,
          thermal_memory: {
            ram_total_bytes: 32 * GIB,
            ram_used_bytes: 16 * GIB,
            memory_pressure: "normal",
            thermal_state: "nominal",
          },
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/governance")) {
      return new Response(
        JSON.stringify({
          w1_managed_roots: [],
          canonical_destinations: {},
          sacred_fences: {
            blocked_prefixes: [],
            blocked_path_segments: [],
            workspace_marker_files: [],
            secret_filename_globs: [],
          },
          soft_organize_default: false,
          w3_diagnostic_roots: [],
          recommended_w3_roots: [],
          onboarding_completed: true,
          zero_egress_active: true,
          sample_inbox_path: "/tmp/sample",
          sample_seeded: false,
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/steward/subjects")) {
      return new Response(
        JSON.stringify([
          {
            subject_id: "volume:root",
            label_ko: "Mac 저장 공간",
            kind: "volume",
            parent_subject_id: null,
            recipe_ids: [],
            muted: false,
            sensitivity_multiplier: 1,
            latest_bytes: 500 * GIB,
            latest_status: "complete",
            delta_7d_bytes: 2 * GIB,
            is_synthetic: false,
            sparkline_points: [
              { measured_at: "2026-12-08T00:00:00Z", bytes: 498 * GIB, status: "complete", method: "statvfs" },
              { measured_at: "2026-12-15T00:00:00Z", bytes: 500 * GIB, status: "complete", method: "statvfs" },
            ],
          },
          {
            subject_id: "path:xcode_derived_data",
            label_ko: "Xcode 빌드 캐시",
            kind: "path",
            parent_subject_id: "volume:root",
            recipe_ids: [],
            muted: false,
            sensitivity_multiplier: 1,
            latest_bytes: 20 * GIB,
            latest_status: "complete",
            delta_7d_bytes: 1 * GIB,
            is_synthetic: false,
            sparkline_points: [
              { measured_at: "2026-12-08T00:00:00Z", bytes: 19 * GIB, status: "complete", method: "path_walk" },
              { measured_at: "2026-12-15T00:00:00Z", bytes: 20 * GIB, status: "complete", method: "path_walk" },
            ],
          },
        ]),
        { status: 200 },
      );
    }
    if (url.includes("/api/v1/steward/subjects/") && url.includes("/series")) {
      return new Response(
        JSON.stringify({
          subject_id: "volume:root",
          label_ko: "Mac 저장 공간",
          window: "7d",
          is_synthetic: false,
          top_children: [],
          points: [
            { measured_at: "2026-12-08T00:00:00Z", bytes: 498 * GIB, status: "complete", method: "statvfs" },
            { measured_at: "2026-12-15T00:00:00Z", bytes: 500 * GIB, status: "complete", method: "statvfs" },
          ],
        }),
        { status: 200 },
      );
    }
    if (
      url.endsWith("/api/v1/inbox") ||
      url.endsWith("/api/v1/ledger") ||
      url.includes("/api/v1/traces") ||
      url.includes("/api/v1/steward/insights") ||
      url.includes("/api/v1/steward/routines")
    ) {
      return new Response(JSON.stringify([]), { status: 200 });
    }
    if (url.endsWith("/api/v1/steward/status")) {
      return new Response(
        JSON.stringify({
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
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/care")) {
      return new Response(JSON.stringify({ items: [], recent: [], rules: [] }), { status: 200 });
    }
    if (url.includes("/api/v1/care/history")) {
      return new Response(JSON.stringify({ items: [], next_before: null }), { status: 200 });
    }
    if (url.endsWith("/api/v1/storage/xray")) {
      return new Response(
        JSON.stringify({
          xray: {
            mole_version: null,
            diagnostic_roots: [],
            scan_status: "complete",
            isolated_temp_home_used: true,
            trash_whitelist_enforced: true,
            literal_free_bytes: 180 * GIB,
            important_usage_available_bytes: 200 * GIB,
            local_snapshot_names: ["com.apple.TimeMachine.2026-12-15"],
            measured_at: "2026-12-15T05:00:00Z",
            reclaimable_estimate_bytes: 700 * MIB,
            candidates: [],
            warnings_ko: [],
          },
          dry_run: null,
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/storage/quarantine/status")) {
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
          gate_outcome: "AUTO_PASS",
          active_profile: "compact-qwen-4b-q4",
          paired_tasks: 0,
          baseline_only_pass: 0,
          candidate_only_pass: 0,
          reference_version: "1.0",
          candidate_version: "1.0",
          systems: {},
          updated_at: "2026-12-15T05:00:00Z",
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/maintenance/status")) {
      return new Response(JSON.stringify(MOCK_STATUS), { status: 200 });
    }
    if (url.endsWith("/api/v1/maintenance/clean/plan") && method === "POST") {
      return new Response(JSON.stringify(MOCK_CLEAN_PLAN), { status: 200 });
    }
    if (url.endsWith("/api/v1/maintenance/clean/execute") && method === "POST") {
      return new Response(
        JSON.stringify({
          plan_id: "mplan-clean-1",
          domain: "clean",
          results: [],
          total_bytes_reclaimed: 600 * MIB,
          quarantine_batch_id: "B-MAINT-1",
          undoable: true,
          restore_guidance_ko: "복원 대기함으로 옮겼어요. 정리 내역에서 되돌릴 수 있어요.",
          audit_ids: ["aud-1"],
          executed_at: "2026-12-15T05:01:00Z",
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/maintenance/purge/plan") && method === "POST") {
      return new Response(JSON.stringify(MOCK_PURGE_PLAN), { status: 200 });
    }
    if (url.endsWith("/api/v1/maintenance/purge/execute") && method === "POST") {
      return Response.json({
        plan_id: "mplan-purge-1", domain: "purge", results: [],
        total_bytes_moved: 300 * MIB, total_bytes_reclaimed: 0,
        quarantine_batch_id: "B-PURGE-1", undoable: true,
        restore_guidance_ko: "복원 대기함으로 옮겼어요.",
        audit_ids: ["aud-purge-1"], executed_at: "2026-12-15T05:01:00Z",
      });
    }
    if (url.endsWith("/api/v1/maintenance/installers/plan") && method === "POST") {
      return new Response(JSON.stringify(MOCK_INSTALLERS_PLAN), { status: 200 });
    }
    if (url.endsWith("/api/v1/maintenance/installers/execute") && method === "POST") {
      return new Response(
        JSON.stringify({
          plan_id: "mplan-inst-1",
          domain: "installer",
          results: [],
          total_bytes_reclaimed: 150 * MIB,
          quarantine_batch_id: null,
          undoable: false,
          restore_guidance_ko: "Finder 휴지통으로 옮겼어요.",
          audit_ids: ["aud-inst-1"],
          executed_at: "2026-12-15T05:01:00Z",
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/maintenance/uninstall/apps")) {
      return new Response(JSON.stringify(MOCK_UNINSTALL_INV), { status: 200 });
    }
    if (url.endsWith("/api/v1/maintenance/slim/apps")) {
      return new Response(JSON.stringify(MOCK_SLIM_INV), { status: 200 });
    }
    if (url.endsWith("/api/v1/maintenance/uninstall/plan") && method === "POST") {
      return new Response(JSON.stringify(MOCK_UNINSTALL_PLAN), { status: 200 });
    }
    if (url.endsWith("/api/v1/maintenance/uninstall/execute") && method === "POST") {
      return new Response(
        JSON.stringify({
          plan_id: "mplan-uninst-1",
          domain: "uninstall",
          results: [],
          total_bytes_reclaimed: 2 * GIB,
          quarantine_batch_id: null,
          undoable: false,
          restore_guidance_ko: "선택한 항목을 Finder 휴지통으로 옮겼어요.",
          audit_ids: ["aud-u-1"],
          executed_at: "2026-12-15T05:01:00Z",
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/maintenance/slim/plan") && method === "POST") {
      return new Response(JSON.stringify(MOCK_SLIM_PLAN), { status: 200 });
    }
    if (url.endsWith("/api/v1/maintenance/slim/execute") && method === "POST") {
      return new Response(
        JSON.stringify({
          plan_id: "mplan-slim-1",
          domain: "slim",
          results: [],
          total_bytes_reclaimed: 680 * MIB,
          quarantine_batch_id: null,
          undoable: false,
          restore_guidance_ko: "경량화를 마쳤고 원본 번들은 Finder 휴지통으로 옮겼어요.",
          audit_ids: ["aud-s-1"],
          executed_at: "2026-12-15T05:01:00Z",
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/maintenance/optimize/plan") && method === "POST") {
      return new Response(JSON.stringify(MOCK_OPTIMIZE_PLAN), { status: 200 });
    }
    if (url.endsWith("/api/v1/maintenance/optimize/execute") && method === "POST") {
      return new Response(
        JSON.stringify({
          plan_id: "mplan-opt-1",
          domain: "optimize",
          results: [
            {
              action_id: "broken_preferences_repair",
              title_ko: "손상된 앱 설정 파일 정리",
              outcome: "applied",
              bytes_reclaimed: 4096,
              affected_paths: ["/Users/example/Library/Preferences/com.example.broken.plist"],
              detail_ko: "손상된 파일 1개를 Finder 휴지통으로 옮겼어요.",
              error_code: null,
            },
          ],
          audit_ids: ["aud-opt-1"],
          executed_at: "2026-12-15T05:01:00Z",
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/conversation") && method === "POST") {
      return new Response(
        JSON.stringify({
          kind: "reply",
          text: "Mac 상태를 확인했어요.",
          follow_up: "status",
          reading: {
            id: "r-status-1",
            metric: "status",
            measured_at: "2026-12-15T05:00:00Z",
            next_step: "maintenance",
            space_intent: false,
            health_score: 74,
            bottleneck_level: "watch",
            bottleneck_summary_ko: "메모리 여유가 적고 CPU를 오래 쓰는 앱이 있어요.",
            process_alerts: ["SourceKitService (CPU 68.4%)"],
            recommended_tab: "maintenance",
          },
        }),
        { status: 200 },
      );
    }
    return new Response(JSON.stringify({}), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("Ticket T6 — Modular 4-Tab Storage & Maintenance Workspace", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("preserves all 11 Overview data-testids, renders SystemStatusStrip, and switches cleanly across all 4 tabs", async () => {
    installWorkspaceFetchMock();
    const user = userEvent.setup();
    render(<StorageAuditView onNotify={vi.fn()} />);

    // All Overview testids must exist on default overview tab
    await waitFor(() => {
      expect(screen.getByTestId("storage-audit-view")).toBeInTheDocument();
      expect(screen.getByTestId("apfs-accounting-bar")).toBeInTheDocument();
      expect(screen.getByTestId("quarantine-status-strip")).toBeInTheDocument();
      expect(screen.getByTestId("empty-quarantine-button")).toBeInTheDocument();
      expect(screen.getByTestId("stage-quarantine-button")).toBeInTheDocument();
      expect(screen.getByTestId("w3-zero-root-card")).toBeInTheDocument();
      expect(screen.getByTestId("sabotage-audit-card")).toBeInTheDocument();
      expect(screen.getByTestId("eval-scorecard-panel")).toBeInTheDocument();
      expect(screen.getByTestId("storage-dev-benchmark")).toBeInTheDocument();
      expect(screen.getByTestId("storage-trend-hero-chart")).toBeInTheDocument();
    });

    await user.click(screen.getByTestId("hero-mode-composition"));
    expect(await screen.findByTestId("storage-donut-chart")).toBeInTheDocument();

    // SystemStatusStrip metrics + jump button
    const strip = screen.getByTestId("system-status-strip");
    expect(within(strip).getByTestId("status-strip-health-score")).toHaveTextContent("74점 · 확인해 보세요");
    expect(within(strip).getByTestId("status-strip-memory-pressure")).toHaveTextContent("여유 적음");
    expect(within(strip).getByTestId("status-strip-thermal")).toHaveTextContent("약간 따뜻함");
    expect(within(strip).getByTestId("status-strip-cpu-alerts")).toHaveTextContent("1건");

    // Jump to 상태 · 유지보수 via strip
    await user.click(screen.getByTestId("status-strip-jump-maintenance"));
    expect(await screen.findByTestId("maintenance-panel")).toBeInTheDocument();

    // Switch to 캐시 · 정리 and 앱 관리
    await user.click(screen.getByTestId("storage-tab-cleanup"));
    expect(await screen.findByTestId("storage-cleanup-panel")).toBeInTheDocument();

    await user.click(screen.getByTestId("storage-tab-apps"));
    expect(await screen.findByTestId("app-manager-panel")).toBeInTheDocument();

    // Back to 개요
    await user.click(screen.getByTestId("storage-tab-overview"));
    expect(await screen.findByTestId("apfs-accounting-bar")).toBeInTheDocument();
  });

  it("supports ?tab= deep links on /storage and /ledger without adding a 7th sidebar view", async () => {
    installWorkspaceFetchMock();
    window.history.replaceState({}, "", "/storage?tab=apps");
    render(<App enableSse={false} />);

    expect(await screen.findByTestId("app-manager-panel")).toBeInTheDocument();
    expect(screen.getByTestId("nav-home")).toBeInTheDocument();
    expect(screen.getByTestId("nav-inbox")).toBeInTheDocument();
    expect(screen.getByTestId("nav-ledger")).toBeInTheDocument();
    expect(screen.getByTestId("nav-storage")).toBeInTheDocument();
    expect(screen.getByTestId("nav-insights")).toBeInTheDocument();
    expect(screen.queryByTestId("nav-maintenance")).not.toBeInTheDocument();
  });

  it("renders StorageCleanupPanel regret_tier badges, covered_by dedup, partial scan banner, 항목 정보, and 2-phase clean vs installer trash", async () => {
    const fetchMock = installWorkspaceFetchMock();
    const user = userEvent.setup();
    render(<StorageAuditView activeTab="cleanup" onNotify={vi.fn()} />);

    expect(await screen.findByTestId("cleanup-partial-scan-banner")).toBeInTheDocument();
    expect(screen.getByTestId("cleanup-dedup-notice")).toHaveTextContent("700.0 MB");
    expect(screen.getByText("정리 후보 크기")).toBeInTheDocument();
    expect(screen.queryByText(/실제 확보/)).toBeNull();
    expect(screen.getByTestId("regret-badge-c-0")).toHaveTextContent("영향 적음");
    expect(screen.getByTestId("regret-badge-c-1")).toHaveTextContent("짧은 지연");
    expect(screen.getByTestId("regret-badge-c-2")).toHaveTextContent("시간 소요");
    expect(screen.getByTestId("regret-badge-c-3")).toHaveTextContent("주의 필요");
    expect(screen.getByTestId("covered-by-c-1")).toHaveTextContent("사용자 캐시 묶음");
    expect(screen.getByTestId("why-safe-c-0")).toHaveTextContent("항목 정보");

    // 2-phase clean -> 복원 대기함
    await user.click(screen.getByTestId("cleanup-preview-button"));
    const confirmPanel = await screen.findByTestId("cleanup-confirm-panel");
    expect(confirmPanel).toHaveTextContent("선택한 항목");
    expect(screen.getByTestId("cleanup-execute-button")).toHaveTextContent("복원 대기함으로 옮기기");
    await user.click(screen.getByTestId("cleanup-execute-button"));

    await waitFor(() => {
      const execCall = fetchMock.mock.calls.find(([u]) =>
        String(u).endsWith("/api/v1/maintenance/clean/execute"),
      );
      expect(execCall).toBeDefined();
      expect(JSON.parse(String(execCall![1]?.body))).toMatchObject({
        plan_id: "mplan-clean-1",
        approval_token: "tok-clean-1",
      });
    });

    expect(await screen.findByTestId("cleanup-result-banner")).toHaveTextContent("옮긴 항목 크기 · 600.0 MB");

    // Switch to 프로젝트 빌드 폴더
    await user.click(screen.getByTestId("cleanup-subtab-purge"));
    expect(await screen.findByText("SwiftPM 빌드 폴더")).toBeInTheDocument();

    await user.click(screen.getByTestId("cleanup-preview-button"));
    await user.click(await screen.findByTestId("cleanup-execute-button"));
    expect(await screen.findByTestId("cleanup-result-banner")).toHaveTextContent("옮긴 항목 크기 · 300.0 MB");

    // Switch to 설치 파일 -> Finder 휴지통으로 옮겨요
    await user.click(screen.getByTestId("cleanup-subtab-installers"));
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/installers/plan"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "설치 파일 찾기" }));
    expect(await screen.findByText("Raycast.dmg")).toBeInTheDocument();
    const installer = within(screen.getByTestId("cleanup-item-inst-1")).getByRole("checkbox");
    expect(installer).not.toBeChecked();
    await user.click(installer);
    await user.click(screen.getByTestId("cleanup-preview-button"));
    expect(screen.getByTestId("cleanup-execute-button")).toHaveTextContent("Finder 휴지통으로 옮기기");
    await user.click(screen.getByTestId("cleanup-execute-button"));

    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([u]) =>
          String(u).endsWith("/api/v1/maintenance/installers/execute"),
        ),
      ).toBe(true);
    });
  });

  it("renders AppManagerPanel 4-bucket uninstall drawer with sibling guard & official uninstaller notice, plus slim drawer", async () => {
    const fetchMock = installWorkspaceFetchMock();
    const user = userEvent.setup();
    render(<StorageAuditView activeTab="apps" onNotify={vi.fn()} />);

    expect(await screen.findByText("Adobe Photoshop")).toBeInTheDocument();
    expect(screen.getByText("iTerm")).toBeInTheDocument();

    // Filter Homebrew 앱
    await user.click(screen.getByTestId("app-filter-homebrew"));
    expect(screen.queryByText("Adobe Photoshop")).not.toBeInTheDocument();
    expect(screen.getByText("iTerm")).toBeInTheDocument();

    // Filter 경량화 가능
    await user.click(screen.getByTestId("app-filter-slimmable"));
    expect(screen.getByText("Adobe Photoshop")).toBeInTheDocument();
    expect(screen.queryByText("iTerm")).not.toBeInTheDocument();

    // Open Uninstall drawer
    await user.click(screen.getByTestId("app-uninstall-btn-app-adobe-ps"));
    const drawer = await screen.findByTestId("uninstall-drawer");
    expect(within(drawer).getByTestId("official-uninstaller-banner")).toHaveTextContent(
      "Creative Cloud 공식 제거 도구를 먼저 사용해 주세요.",
    );
    expect(within(drawer).getByTestId("sibling-guard-banner")).toHaveTextContent(
      "같은 개발사 앱이 남아 있어 공유 데이터를 지켜요",
    );
    expect(within(drawer).getByTestId("uninstall-bucket-own")).toHaveTextContent("앱 본체");
    expect(within(drawer).getByTestId("uninstall-bucket-with_data")).toHaveTextContent("함께 정리할 캐시·설정");
    expect(within(drawer).getByTestId("uninstall-bucket-keep_data")).toHaveTextContent("기본 유지 데이터");
    expect(within(drawer).getByTestId("uninstall-bucket-review_only_system_files")).toHaveTextContent(
      "검토 전용 시스템 파일 — 자동 삭제 안 함",
    );

    // review_only_system_files must have zero checkboxes
    expect(
      within(within(drawer).getByTestId("uninstall-bucket-review_only_system_files")).queryByRole("checkbox"),
    ).toBeNull();

    await user.click(within(drawer).getByTestId("uninstall-confirm-checkbox"));
    await user.click(within(drawer).getByTestId("uninstall-execute-button"));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) =>
        String(u).endsWith("/api/v1/maintenance/uninstall/execute"),
      );
      expect(call).toBeDefined();
      const body = JSON.parse(String(call![1]?.body));
      expect(body.selected_item_ids).not.toContain("u-sys-1");
      expect(body.include_keep_data).toBe(false);
    });

    // Open Slim drawer & execute
    await user.click(screen.getByTestId("app-slim-btn-app-adobe-ps"));
    const slimDrawer = await screen.findByTestId("slim-drawer");
    expect(within(slimDrawer).getByTestId("slim-seal-badge")).toHaveTextContent("앱 서명 보호 확인됨");
    expect(within(slimDrawer).getByTestId("slim-savings-preview")).toHaveTextContent("680.0 MB");
    expect(within(slimDrawer).getByTestId("slim-excluded-sealed")).toBeInTheDocument();

    await user.click(within(slimDrawer).getByTestId("slim-confirm-checkbox"));
    await user.click(within(slimDrawer).getByTestId("slim-execute-button"));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) =>
        String(u).endsWith("/api/v1/maintenance/slim/execute"),
      );
      expect(call).toBeDefined();
      expect(JSON.parse(String(call![1]?.body))).toMatchObject({
        plan_id: "mplan-slim-1",
        approval_token: "tok-slim-1",
      });
    });
  });

  it("keeps diagnostics readable without requesting system changes or offering terminal commands", async () => {
    const fetchMock = installWorkspaceFetchMock();
    render(<StorageAuditView activeTab="maintenance" onNotify={vi.fn()} />);

    expect(await screen.findByTestId("maint-diagnostic-grid")).toBeInTheDocument();
    expect(screen.getByTestId("maint-cpu-alerts")).toHaveTextContent("SourceKitService");
    expect(screen.getByText("휴지통 용량은 대략적인 추정치예요.")).toBeInTheDocument();
    expect(screen.queryByTestId("optimize-executable-section")).toBeNull();
    expect(screen.queryByTestId("optimize-handoff-section")).toBeNull();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/maintenance/optimize/"))).toBe(false);
  });

  it("adds 4 storage maintenance quick actions to CommandPalette and renders slow-Mac native status card in Home DeviceChoices", async () => {
    installWorkspaceFetchMock();
    const onNavigate = vi.fn();
    const onClose = vi.fn();
    const user = userEvent.setup();

    const { unmount } = render(
      <CommandPalette
        open
        onClose={onClose}
        vectorEnabled
        ledgerBatches={[]}
        onNavigate={onNavigate}
        onTriggerScan={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />,
    );

    expect(screen.getByTestId("palette-cmd-storage-maintenance")).toHaveTextContent("Mac 상태 점검");
    expect(screen.getByTestId("palette-cmd-storage-uninstall")).toHaveTextContent("앱 정리");
    expect(screen.getByTestId("palette-cmd-storage-slim")).toHaveTextContent("앱 용량 줄이기");
    expect(screen.getByTestId("palette-cmd-storage-clean")).toHaveTextContent("개발 캐시 비우기");

    await user.click(screen.getByTestId("palette-cmd-storage-maintenance"));
    expect(onNavigate).toHaveBeenCalledWith("storage", { storageTab: "maintenance" });
    unmount();

    // Slow-Mac native status flow in PersonalHome -> DeviceChoices -> /storage?tab=maintenance
    render(<App enableSse={false} />);
    const quickBtn = await screen.findByRole("button", { name: "전체 상태 점검하기" });
    await user.click(quickBtn);

    const statusCard = await screen.findByTestId("device-status-card");
    expect(within(statusCard).getByTestId("device-status-score")).toHaveTextContent("74점 · 확인해 보세요");
    expect(within(statusCard).getByTestId("device-status-summary")).toHaveTextContent(
      "메모리 여유가 적고 CPU를 오래 쓰는 앱이 있어요.",
    );
    expect(within(statusCard).getByTestId("device-status-alerts")).toHaveTextContent("SourceKitService");

    await user.click(screen.getByTestId("device-open-maintenance"));
    expect(await screen.findByTestId("maintenance-panel")).toBeInTheDocument();
  });

  it("gives every maintenance error a next step without unverified safety claims or hardcoded colors", () => {
    const subcodes = [
      "E_FIRMLINK_ESCAPE",
      "E_ACTIVE_HANDLE",
      "E_SCAN_PARTIAL",
      "E_SIBLING_BLOCKED",
      "E_SUDO_HANDOFF_ONLY",
      "E_SLIM_SEAL_PROTECTED",
      "E_APP_RUNNING",
      "E_TOKEN_INVALID",
    ];

    for (const subcode of subcodes) {
      const formatted = formatApiErrorKo({
        code: "E_POLICY_DENIED",
        message: "blocked",
        details: { subcode },
      });
      expect(formatted.subcode).toBe(subcode);
      expect(formatted.title).toBeTruthy();
      expect(formatted.actionHint).toBeTruthy();
      if (subcode === "E_SLIM_SEAL_PROTECTED") expect(formatted.cause).toContain("열리지 않을 수");
      for (const field of [formatted.title, formatted.cause, formatted.actionHint, formatted.safetyNote]) {
        expect(field).not.toMatch(/임시 보관|Mole|원본 파일은 바뀌지|\([A-Za-z]/);
      }
    }
    const unknown = formatApiErrorKo({
      code: "E_POLICY_DENIED",
      message: "unverified",
      details: { subcode: "E_ACTIVE_HANDLE", lsof_status: "unknown" },
    });
    expect(unknown.title).toBe("파일 사용 여부를 확인하지 못했습니다");
    expect(formatApiErrorKo(new Error("internal path")).safetyNote).toBe("");

    const storageDir = resolve(__dirname, "../components/storage");
    const files = readdirSync(storageDir);
    for (const file of files) {
      const content = readFileSync(join(storageDir, file), "utf8");
      expect(content).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
      if (file.endsWith(".tsx")) {
        expect(content).not.toMatch(/임시 보관|Mole|다시 만들 수 있는 캐시|원본 파일은 바뀌지|[가-힣]\s*\([A-Za-z]/);
      }
    }
  });

  it("renders 5-state causal diagnosis card (Loading/Empty/Error/Partial/Success) with DevDetails isolation", async () => {
    const user = userEvent.setup();
    const onRefresh = vi.fn();
    const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          plan_id: "mplan-opt-empty",
          executable_actions: [],
          handoff_actions: [],
          approval_grant: {
            plan_id: "mplan-opt-empty",
            domain: "optimize",
            token: "tok-opt-empty",
            targets_digest: "dig-o0",
            expires_at: "2026-12-15T06:00:00Z",
            item_count: 0,
            total_bytes: 0,
          },
          generated_at: "2026-12-15T05:00:00Z",
        }),
        { status: 200 },
      ),
    );

    // 1. Loading
    const { rerender } = render(
      <MaintenancePanel snapshot={null} statusLoading onRefreshStatus={onRefresh} />,
    );
    expect(screen.getByTestId("causal-diagnosis-card")).toHaveAttribute("data-state", "loading");
    expect(screen.getByTestId("causal-diagnosis-card")).toHaveTextContent("Mac 상태를 확인하고 있어요");

    // 2. Error
    rerender(
      <MaintenancePanel
        snapshot={null}
        statusLoading={false}
        statusError={formatApiErrorKo(new Error("timeout"))}
        onRefreshStatus={onRefresh}
      />,
    );
    expect(screen.getByTestId("causal-diagnosis-card")).toHaveAttribute("data-state", "error");
    expect(screen.getByTestId("causal-diagnosis-card")).toHaveTextContent("상태를 읽지 못했어요");
    await user.click(screen.getByTestId("causal-retry-button"));
    expect(onRefresh).toHaveBeenCalledTimes(1);

    // 3. Empty
    const calmEmpty: SystemStatusSnapshot = {
      ...MOCK_STATUS,
      memory_pressure: "normal",
      top_memory_groups: [],
      os_daemon_flags: [],
      dangling_launch_agents: [],
      launch_agents_complete: true,
      zombie_parents_complete: true,
      source: "swift",
      causal_summary_ko: "",
    };
    rerender(<MaintenancePanel snapshot={calmEmpty} statusLoading={false} onRefreshStatus={onRefresh} />);
    expect(screen.getByTestId("causal-diagnosis-card")).toHaveAttribute("data-state", "empty");
    expect(screen.getByTestId("causal-diagnosis-card")).not.toHaveTextContent(
      "지금은 주의가 필요한 앱이나 백그라운드 항목이 없어요",
    );

    // 4. Partial
    const partialSnap: SystemStatusSnapshot = {
      ...calmEmpty,
      launch_agents_complete: false,
    };
    rerender(<MaintenancePanel snapshot={partialSnap} statusLoading={false} onRefreshStatus={onRefresh} />);
    expect(screen.getByTestId("causal-diagnosis-card")).toHaveAttribute("data-state", "partial");
    expect(screen.getByTestId("causal-partial-notice")).toHaveTextContent(
      "일부 백그라운드 목록은 권한이 필요해요",
    );

    // 5. Success (Top-5 memory groups + OS daemon flags + dangling LaunchAgent TerminalHandoff)
    const richSnap: SystemStatusSnapshot = {
      ...MOCK_STATUS,
      memory_pressure: "critical",
      launch_agents_complete: true,
      causal_summary_ko: "메모리를 가장 많이 쓰는 앱 묶음은 Cursor (4.2 GiB)예요.",
      top_memory_groups: [
        {
          group_name: "Cursor",
          bundle_id: "com.todesktop.cursor",
          process_count: 5,
          memory_bytes: 4.2 * GIB,
          cpu_percent: 18.5,
        },
      ],
      os_daemon_flags: [
        {
          daemon: "mds_stores",
          pid: 321,
          cpu_percent: 64.0,
          memory_bytes: 400 * MIB,
          label_ko: "Spotlight 검색 색인",
        },
      ],
      dangling_launch_agents: [
        {
          label: "com.ghost.agent",
          plist_path: "~/Library/LaunchAgents/com.ghost.agent.plist",
          program_path: "/Applications/Ghost.app/Contents/MacOS/Ghost",
          last_exit_status: 78,
          terminal_handoff: {
            action_id: "bootout-com.ghost.agent",
            title: "유령 배경 항목 정리",
            reason: "앱은 지웠지만 백그라운드 실행 목록에 남아 있어요.",
            command: "launchctl bootout gui/$(id -u)/com.ghost.agent",
            reversible_note: "앱을 다시 설치하면 복구돼요.",
            requires_sudo: false,
          },
        },
      ],
    };
    rerender(<MaintenancePanel snapshot={richSnap} statusLoading={false} onRefreshStatus={onRefresh} />);
    const card = screen.getByTestId("causal-diagnosis-card");
    expect(card).toHaveAttribute("data-state", "success");
    expect(screen.getByTestId("causal-top-memory-groups")).toHaveTextContent("Cursor (5개 프로세스)");
    expect(screen.getByTestId("causal-os-daemons")).toHaveTextContent("Spotlight 검색 색인");
    expect(screen.getByTestId("causal-dangling-agents")).toHaveTextContent(
      "launchctl bootout gui/$(id -u)/com.ghost.agent",
    );

    // Raw technical IDs live inside collapsed <details> (<DevDetails>)
    const detailsEls = card.querySelectorAll("details");
    expect(detailsEls.length).toBeGreaterThanOrEqual(3);
    for (const det of detailsEls) {
      expect(det.open).toBe(false);
    }

    await user.click(screen.getByTestId("copy-dangling-agent-com.ghost.agent"));
    expect(writeText).toHaveBeenCalledWith("launchctl bootout gui/$(id -u)/com.ghost.agent");
  });

  it("shows Q2 expired quarantine banner at >= 1 GiB opening Rule-of-Two dialog and displays APFS snapshot age", async () => {
    const user = userEvent.setup();
    installWorkspaceFetchMock({
      "/api/v1/storage/xray": () =>
        new Response(
          JSON.stringify({
            xray: {
              mole_version: null,
              diagnostic_roots: [],
              scan_status: "complete",
              isolated_temp_home_used: true,
              trash_whitelist_enforced: true,
              literal_free_bytes: 180 * GIB,
              important_usage_available_bytes: 200 * GIB,
              local_snapshot_names: [
                "com.apple.TimeMachine.2026-12-14-000000.local",
                "com.apple.TimeMachine.2026-12-15-030000.local",
              ],
              oldest_snapshot_age_hours: 30,
              measured_at: "2026-12-15T05:00:00Z",
              reclaimable_estimate_bytes: 700 * MIB,
              candidates: [],
              warnings_ko: [],
            },
            dry_run: null,
          }),
          { status: 200 },
        ),
      "/api/v1/storage/quarantine/status": () =>
        new Response(
          JSON.stringify({
            batch_ids: ["B-OLD-1"],
            batch_count: 1,
            item_count: 4,
            staged_bytes: 1.5 * GIB,
            local_snapshots_present: true,
            scan_status: "complete",
            expired_14d_batch_count: 1,
            expired_14d_bytes: 1.5 * GIB,
            oldest_verified_at: "2026-11-28T00:00:00Z",
          }),
          { status: 200 },
        ),
    });

    render(<StorageAuditView activeTab="overview" onNotify={vi.fn()} />);

    expect(await screen.findByTestId("apfs-snapshot-age")).toHaveTextContent("1일 6시간 전");
    expect(screen.getByTestId("apfs-snapshot-explanation")).toHaveTextContent(
      "로컬 복구 스냅샷 2개가 있어 파일을 지워도 바로 쓰는 공간이 천천히 늘 수 있어요.",
    );

    const banner = await screen.findByTestId("quarantine-expired-banner");
    expect(banner).toHaveTextContent("14일 넘게 복원 대기함에 머문 항목이");
    await user.click(screen.getByTestId("quarantine-expired-empty-button"));
    expect(await screen.findByTestId("empty-quarantine-dialog")).toBeInTheDocument();
  });

  it("demotes churn_demoted cleanup candidates to the bottom with 해요체 badge", async () => {
    const churnPlan: CleanPlanResponse = {
      ...MOCK_CLEAN_PLAN,
      items: [
        {
          ...MOCK_CLEAN_PLAN.items![0],
          item_id: "c-churn-big",
          label: "자주 다시 차는 캐시",
          size_bytes: 900 * MIB,
          net_size_bytes: 900 * MIB,
          churn_demoted: true,
          selected_by_default: false,
        },
        {
          ...MOCK_CLEAN_PLAN.items![2],
          item_id: "c-steady-small",
          label: "안정적 정리 캐시",
          size_bytes: 100 * MIB,
          net_size_bytes: 100 * MIB,
          churn_demoted: false,
        },
      ],
    };

    installWorkspaceFetchMock({
      "/api/v1/maintenance/clean/plan": () =>
        new Response(JSON.stringify(churnPlan), { status: 200 }),
    });

    render(<StorageCleanupPanel initialSubTab="clean" onNotify={vi.fn()} />);

    const badge = await screen.findByTestId("churn-demoted-c-churn-big");
    expect(badge).toHaveTextContent("정리한 뒤 다시 쌓인 기록이 있어요");

    const renderedItems = screen.getAllByTestId(/^cleanup-item-/);
    expect(renderedItems[0]).toHaveAttribute("data-testid", "cleanup-item-c-steady-small");
    expect(renderedItems[1]).toHaveAttribute("data-testid", "cleanup-item-c-churn-big");
  });

  it("renders 5-state Trash Sentinel card in AppManagerPanel (Loading, Empty, Error, Partial, Success -> Finder Trash)", async () => {
    const user = userEvent.setup();
    let resolveInsights!: (res: Response) => void;
    let mode: "deferred" | "empty" | "error" | "partial_success" = "deferred";

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/v1/maintenance/uninstall/apps")) {
        return new Response(JSON.stringify(MOCK_UNINSTALL_INV), { status: 200 });
      }
      if (url.endsWith("/api/v1/maintenance/slim/apps")) {
        return new Response(JSON.stringify(MOCK_SLIM_INV), { status: 200 });
      }
      if (url.includes("/api/v1/steward/insights")) {
        if (mode === "deferred") {
          return await new Promise<Response>((res) => {
            resolveInsights = res;
          });
        }
        if (mode === "error") {
          return new Response(
            JSON.stringify({
              error: {
                code: "E_PERMISSION_DENIED",
                message: "Operation not permitted (EPERM)",
              },
            }),
            { status: 403 },
          );
        }
        if (mode === "empty") {
          return new Response(JSON.stringify([]), { status: 200 });
        }
        return new Response(
          JSON.stringify([
            {
              id: "ins-remnant-1",
              kind: "personal_suggestion",
              subject_id: "personal:app_remnants:acme1234",
              subject_label_ko: "Acme Studio",
              severity: "info",
              status: "new",
              created_at: "2026-12-15T05:00:00Z",
              title_ko: "Acme Studio 앱을 지운 뒤 남은 파일이 있어요",
              body_ko: "약 42.0 MiB의 남은 캐시·설정을 Finder 휴지통으로 옮겨 정리할 수 있어요.",
              measurement_status: "partial",
              is_synthetic: false,
              top_children: [],
              sparkline_points: [],
              payload: {
                personal_topic: "app_remnants",
                subject_label_ko: "Acme Studio",
                item_keys: ["uninst-1"],
                item_count: 1,
                current_bytes: 42 * MIB,
                measurement_status: "partial",
                completed_by_user: false,
                top_children: [],
                app_bundle_id: "com.acme.studio",
                app_version: "2.1.0",
                app_bundle_path: "/Applications/Acme Studio.app",
                sibling_held_back: true,
              },
            },
          ]),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/maintenance/uninstall/plan") && method === "POST") {
        return new Response(
          JSON.stringify({
            ...MOCK_UNINSTALL_PLAN,
            buckets: (MOCK_UNINSTALL_PLAN.buckets ?? []).map((b) =>
              b.bucket === "own" ? { ...b, items: [], total_bytes: 0 } : b,
            ),
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/maintenance/uninstall/execute") && method === "POST") {
        return new Response(
          JSON.stringify({
            plan_id: "mplan-uninst-1",
            domain: "uninstall",
            results: [],
            total_bytes_reclaimed: 42 * MIB,
            quarantine_batch_id: null,
            undoable: false,
            restore_guidance_ko: "남은 파일을 Finder 휴지통으로 옮겼어요.",
            audit_ids: ["aud-rem-1"],
            executed_at: "2026-12-15T05:01:00Z",
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    // 1. Loading state
    const { rerender } = render(<StorageAuditView activeTab="apps" onNotify={vi.fn()} />);
    expect(screen.getByTestId("trash-sentinel-loading")).toHaveTextContent(
      "방금 지운 앱의 남은 파일을 확인하고 있어요…",
    );
    expect(screen.getByTestId("trash-sentinel-disclosure")).toHaveTextContent("Finder 휴지통으로 옮겨요");

    // Resolve to Empty state
    mode = "empty";
    resolveInsights(new Response(JSON.stringify([]), { status: 200 }));
    expect(await screen.findByTestId("trash-sentinel-empty")).toHaveTextContent(
      "방금 지운 앱의 남은 파일이 없어요",
    );

    // 2. Error state
    mode = "error";
    await user.click(screen.getByTestId("app-manager-refresh"));
    expect(await screen.findByTestId("trash-sentinel-error")).toHaveTextContent(
      "폴더 접근 권한이 없어 확인하지 못했어요",
    );
    expect(screen.getByTestId("trash-sentinel-error-details")).toBeInTheDocument();

    // 3. Partial + Success state
    mode = "partial_success";
    await user.click(screen.getByTestId("app-manager-refresh"));
    const successEl = await screen.findByTestId("trash-sentinel-success");
    expect(within(successEl).getByText("Acme Studio")).toBeInTheDocument();
    expect(within(successEl).getByTestId("trash-sentinel-partial")).toHaveTextContent(
      "일부 항목은 활성 앱 보호로 제외했어요",
    );
    expect(within(successEl).getByTestId("trash-sentinel-trash-btn-ins-remnant-1")).toHaveTextContent(
      "휴지통으로 옮기기",
    );

    // Click CTA -> plans remnant_only: true and opens uninstall drawer -> executes to Finder Trash
    await user.click(within(successEl).getByTestId("trash-sentinel-trash-btn-ins-remnant-1"));
    const drawer = await screen.findByTestId("uninstall-drawer");
    await user.click(within(drawer).getByTestId("uninstall-confirm-checkbox"));
    mode = "empty";
    await user.click(within(drawer).getByTestId("uninstall-execute-button"));

    await waitFor(() => {
      const planCall = fetchMock.mock.calls.find(([u]) =>
        String(u).endsWith("/api/v1/maintenance/uninstall/plan"),
      );
      expect(planCall).toBeDefined();
      expect(JSON.parse(String(planCall![1]?.body))).toMatchObject({
        bundle_path: "/Applications/Acme Studio.app",
        bundle_id: "com.acme.studio",
        insight_id: "ins-remnant-1",
        remnant_only: true,
      });
      expect(
        fetchMock.mock.calls.some(([u]) =>
          String(u).endsWith("/api/v1/maintenance/uninstall/execute"),
        ),
      ).toBe(true);
    });
    void rerender;
  });

  it("renders Phase 2-2 churn_score followups in StorageCleanupPanel, Top-15 donut drill-down, Historical Orphan Hunter, and Disconnected IDE Workspaces", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/maintenance/clean/plan")) {
        return new Response(
          JSON.stringify({
            ...MOCK_CLEAN_PLAN,
            items: [
              {
                ...MOCK_CLEAN_PLAN.items![0],
                item_id: "c-vel",
                label: "빠른 재성장 캐시",
                churn_demoted: true,
                churn_score: 0.8,
                selected_by_default: false,
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/steward/cache-followups")) {
        return new Response(
          JSON.stringify([
            {
              key: "k-vel",
              label: "proj/node_modules",
              before_bytes: 500 * MIB,
              current_bytes: 480 * MIB,
              cleaned_at: "2026-12-14T00:00:00Z",
              measured_at: "2026-12-14T10:00:00Z",
              deadline: "2026-12-21T00:00:00Z",
              regenerated_at: "2026-12-14T10:00:00Z",
              paused_until: null,
              can_pause: true,
              churn_score: 0.8,
            },
          ]),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/maintenance/uninstall/apps")) {
        return new Response(JSON.stringify(MOCK_UNINSTALL_INV), { status: 200 });
      }
      if (url.endsWith("/api/v1/maintenance/slim/apps")) {
        return new Response(JSON.stringify(MOCK_SLIM_INV), { status: 200 });
      }
      if (url.includes("/api/v1/steward/insights")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes("/api/v1/steward/developer-activity")) {
        return new Response(
          JSON.stringify({
            tools: [],
            worktrees: null,
            git_notice: null,
            disconnected_workspaces: [
              {
                ide: "cursor",
                ide_label: "Cursor",
                workspace_id: "ws-123",
                workspace_name: "사라진프로젝트",
                target_path: "/Users/test/Projects/사라진프로젝트",
                storage_path: "/Users/test/Library/Application Support/Cursor/User/workspaceStorage/ws-123",
                storage_bytes: 48 * MIB,
                last_modified_at: "2026-11-01T00:00:00Z",
              },
            ],
            ide_notice: null,
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/maintenance/uninstall/orphans")) {
        return new Response(
          JSON.stringify({
            scan_status: "complete",
            inactivity_days_threshold: 30,
            orphans: [
              {
                orphan_id: "orphan-legacy-1",
                app_name: "LegacyWidget",
                bundle_id: "com.legacy.widget",
                inferred_bundle_path: "/Applications/LegacyWidget.app",
                team_id: null,
                total_bytes: 120 * MIB,
                last_modified_at: "2026-10-01T00:00:00Z",
                inactive_days: 75,
                items: [
                  {
                    item_id: "uninst-leg-1",
                    label: "com.legacy.widget",
                    path: "/Users/test/Library/Caches/com.legacy.widget",
                    category: "Caches",
                    size_bytes: 120 * MIB,
                    last_modified_at: "2026-10-01T00:00:00Z",
                    inactive_days: 75,
                    bundle_id: "com.legacy.widget",
                  },
                ],
              },
            ],
            protected_items: [],
            total_reclaimable_bytes: 120 * MIB,
            sandbox_profile: "orphan-meta-worker.sbpl",
            scanned_at: "2026-12-15T00:00:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/maintenance/uninstall/plan")) {
        return new Response(JSON.stringify(MOCK_UNINSTALL_PLAN), { status: 200 });
      }
      if (url.includes("/api/v1/steward/subjects/") && url.includes("/series")) {
        return new Response(
          JSON.stringify({
            subject_id: "path:library_caches",
            label_ko: "앱 캐시",
            window: "7d",
            is_synthetic: false,
            points: [],
            top_children: Array.from({ length: 12 }, (_, idx) => ({
              name: `cache_${idx + 1}`,
              path: `/Users/test/Library/Caches/cache_${idx + 1}`,
              bytes: (12 - idx) * MIB,
              display_label_ko: null,
            })),
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    // 1. StorageCleanupPanel churn_score followups + devMode display
    function CleanupHarness() {
      const { setDevMode } = useDevMode();
      return (
        <>
          <button type="button" data-testid="enable-dev-btn" onClick={() => setDevMode(true)}>
            dev
          </button>
          <StorageCleanupPanel initialSubTab="clean" onNotify={vi.fn()} />
        </>
      );
    }
    const { unmount: unmountCleanup } = render(
      <DevModeProvider>
        <CleanupHarness />
      </DevModeProvider>,
    );
    const churnBanner = await screen.findByTestId("cleanup-churn-followups");
    expect(churnBanner).toHaveTextContent("proj/node_modules");
    expect(churnBanner).toHaveTextContent("10시간 안에 이전 용량의 90% 이상");
    expect(churnBanner).not.toHaveTextContent("churn_score=");
    await user.click(screen.getByTestId("enable-dev-btn"));
    expect(screen.getByTestId("cleanup-churn-followups")).toHaveTextContent("churn_score=0.80");
    unmountCleanup();

    // 2. StorageDonutChart Level 1 renders 12 top_children slices (>5)
    const { unmount: unmountDonut } = render(
      <StorageDonutChart
        subjects={[
          {
            subject_id: "path:library_caches",
            label_ko: "앱 캐시",
            kind: "path",
            parent_subject_id: "volume:root",
            path: "/Users/test/Library/Caches",
            recipe_ids: [],
            muted: false,
            sensitivity_multiplier: 1,
            latest_bytes: 200 * MIB,
            latest_status: "complete",
            latest_method: "path_walk",
            latest_measured_at: "2026-12-15T00:00:00Z",
            delta_24h_bytes: null,
            delta_24h_pct: null,
            delta_7d_bytes: null,
            is_synthetic: false,
            sparkline_points: [],
          },
        ]}
        window="7d"
        refreshSeq={0}
      />,
    );
    await user.click(screen.getByTestId("donut-slice-path:library_caches"));
    await waitFor(() => {
      expect(screen.getByTestId("donut-legend")).toHaveTextContent("cache_12");
    });
    unmountDonut();

    // 3. DeveloperActivityPanel renders disconnected IDE workspaces
    const { unmount: unmountDev } = render(<DeveloperActivityPanel refreshSeq={0} />);
    const wsPanel = await screen.findByTestId("disconnected-ide-workspaces");
    expect(wsPanel).toHaveTextContent("Cursor · 사라진프로젝트");
    expect(wsPanel).toHaveTextContent("48.0 MB");
    unmountDev();

    // 4. AppManagerPanel renders Historical Orphan Hunter + single-line IDE workspaces link (deduped)
    render(<StorageAuditView activeTab="apps" onNotify={vi.fn()} />);
    expect(await screen.findByTestId("app-ide-workspaces-link-row")).toBeInTheDocument();
    expect(screen.queryByTestId("app-disconnected-workspaces-card")).toBeNull();
    await user.click(screen.getByTestId("historical-orphans-scan-btn"));
    const orphanCard = await screen.findByTestId("historical-orphan-orphan-legacy-1");
    expect(orphanCard).toHaveTextContent("LegacyWidget");
    expect(orphanCard).toHaveTextContent("75일 이상 사용 안 함");
    await user.click(screen.getByTestId("historical-orphan-clean-orphan-legacy-1"));
    expect(await screen.findByTestId("uninstall-drawer")).toBeInTheDocument();
  });

  it("executes DisconnectedIdeWorkspacesSection Rule-of-Two flow and renders DeviceChoices Tier-1 causal fields", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/maintenance/ide-workspaces/plan")) {
        return Response.json({
          plan_id: "ide-plan-1",
          scan_status: "complete",
          items: [
            {
              item_id: "ide-1",
              category: "ide_workspace",
              path: "/Users/test/Library/Application Support/Cursor/User/workspaceStorage/dead1",
              label_ko: "Cursor · 사라진프로젝트",
              size_bytes: 48 * 1000 * 1000,
              regret_tier: 1,
              selected_by_default: true,
              eligible: true,
              reversible: true,
            },
          ],
          protected_items: [],
          total_bytes: 48 * 1000 * 1000,
          approval_grant: {
            plan_id: "ide-plan-1",
            domain: "ide_workspaces",
            token: "tok-ide-1",
            targets_digest: "dig-ide",
            expires_at: "2099-01-01T00:00:00Z",
            item_count: 1,
            total_bytes: 48 * 1000 * 1000,
          },
          generated_at: "2026-12-15T10:00:00Z",
        });
      }
      if (url.endsWith("/api/v1/maintenance/ide-workspaces/execute")) {
        expect(JSON.parse(String(init?.body ?? "{}"))).toMatchObject({
          plan_id: "ide-plan-1",
          approval_token: "tok-ide-1",
          selected_item_ids: ["ide-1"],
        });
        return Response.json({
          plan_id: "ide-plan-1",
          domain: "ide_workspaces",
          audit_id: "audit-ide-1",
          executed_count: 1,
          skipped_count: 0,
          blocked_count: 0,
          failed_count: 0,
          total_bytes_reclaimed: 48 * 1024 * 1024,
          results: [],
          restore_guidance_ko: "Finder 휴지통으로 옮겼어요.",
          executed_at: "2026-12-15T10:01:00Z",
        });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const onMutated = vi.fn();
    const onNotify = vi.fn();
    const { unmount } = render(
      <DisconnectedIdeWorkspacesSection
        workspaces={[
          {
            ide: "cursor",
            ide_label: "Cursor",
            workspace_id: "dead1",
            workspace_name: "사라진프로젝트",
            storage_path: "/Users/test/Library/Application Support/Cursor/User/workspaceStorage/dead1",
            target_path: "/Users/test/Projects/사라진프로젝트",
            storage_bytes: 48 * 1000 * 1000,
            last_modified_at: "2026-12-15T09:00:00Z",
          },
        ]}
        onMutated={onMutated}
        onNotify={onNotify}
      />,
    );

    await user.click(screen.getByTestId("ide-workspaces-preview-button"));
    const confirmPanel = await screen.findByTestId("ide-workspaces-confirm-panel");
    const execBtn = within(confirmPanel).getByTestId("ide-workspaces-execute-button");
    expect(execBtn).toBeDisabled();
    await user.click(within(confirmPanel).getByTestId("ide-workspaces-confirm-checkbox"));
    await user.click(execBtn);
    expect(await screen.findByTestId("ide-workspaces-result")).toHaveTextContent("48.0 MB");
    expect(onMutated).toHaveBeenCalled();
    expect(onNotify).toHaveBeenCalled();
    unmount();

    // DeviceChoices renders Tier-1 4 causal fields cleanly
    render(
      <DeviceChoices
        composing={false}
        ask={vi.fn()}
        onOpenProposal={vi.fn(async () => true)}
        settings={vi.fn()}
        files={vi.fn()}
        search={vi.fn()}
        message={{
          role: "assistant",
          text: "상태 점검 결과",
          reading: {
            id: "read-1",
            metric: "status",
            measured_at: "2026-12-15T10:00:00Z",
            next_step: "none",
            proposal_id: null,
            space_intent: false,
            health_score: 72,
            bottleneck_level: "watch",
            bottleneck_summary_ko: "메모리가 다소 부족해요.",
            causal_summary_ko: "Cursor가 메모리를 가장 많이 쓰고 있어요.",
            top_memory_groups: ["Cursor (4.2 GB)", "Xcode (2.1 GB)"],
            os_daemon_flags: ["mds_stores CPU 높음"],
            dangling_launch_agents: ["com.removed.helper.plist"],
          },
        }}
      />,
    );
    expect(screen.getByTestId("device-causal-summary")).toHaveTextContent("Cursor가 메모리를 가장 많이 쓰고 있어요.");
    expect(screen.getByTestId("device-top-memory-groups")).toHaveTextContent("Cursor (4.2 GB)");
    expect(screen.getByTestId("device-os-daemon-flags")).toHaveTextContent("mds_stores CPU 높음");
    expect(screen.getByTestId("device-dangling-launch-agents")).toHaveTextContent("com.removed.helper.plist");
  });
});
