import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DeveloperActivityPanel } from "../components/steward/DeveloperActivityPanel";
import { AiWeightDuplicatesCard } from "../components/storage/AiWeightDuplicatesCard";
import { StorageCleanupPanel } from "../components/storage/StorageCleanupPanel";
import type {
  AiWeightCowPlanResponse,
  AiWeightsInventoryResponse,
} from "../lib/types";

const GIB = 1024 ** 3;

const RICH_INVENTORY: AiWeightsInventoryResponse = {
  scan_status: "complete",
  total_bytes: 16 * GIB,
  reclaimable_bytes: 4 * GIB,
  scanned_at: "2026-12-15T10:00:00Z",
  runtimes: [
    {
      runtime: "ollama",
      label: "Ollama",
      root_path: "/Users/test/.ollama/models",
      available: true,
      model_count: 2,
      total_bytes: 8 * GIB,
      scan_status: "complete",
    },
    {
      runtime: "lmstudio",
      label: "LM Studio",
      root_path: "/Users/test/.lmstudio/models",
      available: true,
      model_count: 1,
      total_bytes: 4 * GIB,
      scan_status: "complete",
    },
    {
      runtime: "huggingface",
      label: "Hugging Face",
      root_path: "/Users/test/.cache/huggingface/hub",
      available: true,
      model_count: 1,
      total_bytes: 2 * GIB,
      scan_status: "complete",
    },
    {
      runtime: "comfyui",
      label: "ComfyUI",
      root_path: "/Users/test/ComfyUI/models",
      available: false,
      model_count: 0,
      total_bytes: 0,
      scan_status: "complete",
    },
    {
      runtime: "omlx",
      label: "oMLX",
      root_path: "/Users/test/.omlx/models",
      available: true,
      model_count: 1,
      total_bytes: 2 * GIB,
      scan_status: "complete",
    },
  ],
  duplicate_groups: [
    {
      group_id: "aicow-gguf-1",
      format_family: "gguf",
      size_bytes: 4 * GIB,
      reclaimable_bytes: 4 * GIB,
      already_shared: false,
      badge_ko: null,
      same_volume: true,
      can_deduplicate: true,
      ineligible_reason_ko: null,
      recommended_source_path: "/Users/test/.ollama/models/blobs/sha256-aaaa",
      suggested_targets: ["/Users/test/.lmstudio/models/qwen3.gguf"],
      files: [
        {
          runtime: "ollama",
          runtime_label: "Ollama",
          model_name: "qwen3:8b",
          path: "/Users/test/.ollama/models/blobs/sha256-aaaa",
          format_family: "gguf",
          size_bytes: 4 * GIB,
          private_bytes: 4 * GIB,
          already_shared: false,
          is_primary: true,
        },
        {
          runtime: "lmstudio",
          runtime_label: "LM Studio",
          model_name: "qwen3.gguf",
          path: "/Users/test/.lmstudio/models/qwen3.gguf",
          format_family: "gguf",
          size_bytes: 4 * GIB,
          private_bytes: 4 * GIB,
          already_shared: false,
          is_primary: false,
        },
      ],
    },
    {
      group_id: "aicow-mlx-shared",
      format_family: "mlx_safetensors",
      size_bytes: 2 * GIB,
      reclaimable_bytes: 0,
      already_shared: true,
      badge_ko: "이미 합쳐져 있어요",
      same_volume: true,
      can_deduplicate: false,
      ineligible_reason_ko: "이미 합쳐져 있어 추가로 확보할 공간이 없어요.",
      recommended_source_path: "/Users/test/.cache/huggingface/hub/models--mlx/blobs/1234",
      suggested_targets: [],
      files: [
        {
          runtime: "huggingface",
          runtime_label: "Hugging Face",
          model_name: "mlx/model.safetensors",
          path: "/Users/test/.cache/huggingface/hub/models--mlx/blobs/1234",
          format_family: "mlx_safetensors",
          size_bytes: 2 * GIB,
          private_bytes: 0,
          already_shared: true,
          is_primary: true,
        },
        {
          runtime: "omlx",
          runtime_label: "oMLX",
          model_name: "model.safetensors",
          path: "/Users/test/.omlx/models/model.safetensors",
          format_family: "mlx_safetensors",
          size_bytes: 2 * GIB,
          private_bytes: 0,
          already_shared: true,
          is_primary: false,
        },
      ],
    },
  ],
  ollama_handoffs: [
    {
      action_id: "ollama-rm-llama3-8b",
      title: "Ollama 모델 정리 · llama3:8b",
      reason: "다른 앱과 겹치지 않는 단독 Ollama 모델이에요.",
      command: "ollama rm llama3:8b",
      reversible_note: "나중에 `ollama pull` 명령어로 다시 내려받을 수 있어요.",
      requires_sudo: false,
    },
  ],
};

const COW_PLAN: AiWeightCowPlanResponse = {
  plan_id: "mplan-slim-cow1",
  scan_status: "complete",
  total_reclaimable_bytes: 4 * GIB,
  generated_at: "2026-12-15T10:01:00Z",
  skipped_items: [],
  approval_grant: {
    plan_id: "mplan-slim-cow1",
    domain: "slim",
    token: "tok-cow-1",
    targets_digest: "dig-cow-1",
    expires_at: "2026-12-15T10:16:00Z",
    item_count: 1,
    total_bytes: 4 * GIB,
  },
  pairs: [
    {
      pair_id: "cowpair-1",
      group_id: "aicow-gguf-1",
      format_family: "gguf",
      source_path: "/Users/test/.ollama/models/blobs/sha256-aaaa",
      source_runtime: "ollama",
      target_path: "/Users/test/.lmstudio/models/qwen3.gguf",
      target_runtime: "lmstudio",
      size_bytes: 4 * GIB,
      reclaimable_bytes: 4 * GIB,
      sha256_full: "abcd".repeat(16),
      expected_source: { dev: 1, ino: 100, mtime_ns: 1000, size_bytes: 4 * GIB, link_count: 1 },
      expected_target: { dev: 1, ino: 200, mtime_ns: 2000, size_bytes: 4 * GIB, link_count: 1 },
    },
  ],
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("AI Weight Duplicate Card & CoW Flow", () => {
  it("renders all 5 states (Loading, Empty, Error, Partial, Success), badges, Rule-of-Two CoW confirm, and ollama rm handoff", async () => {
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);

    let mode: "deferred" | "empty" | "error" | "partial" | "success" = "deferred";
    let resolveDeferred!: (resp: Response) => void;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/v1/maintenance/ai-weights") && method === "GET") {
        if (mode === "deferred") {
          return await new Promise<Response>((res) => {
            resolveDeferred = res;
          });
        }
        if (mode === "error") {
          return new Response(
            JSON.stringify({
              error: {
                code: "E_MACOS_TCC_DENIED",
                message: "권한이 없어요",
              },
            }),
            { status: 403 },
          );
        }
        if (mode === "empty") {
          return Response.json({
            ...RICH_INVENTORY,
            duplicate_groups: [],
            ollama_handoffs: [],
            reclaimable_bytes: 0,
          });
        }
        if (mode === "partial") {
          return Response.json({
            ...RICH_INVENTORY,
            scan_status: "partial",
          });
        }
        return Response.json(RICH_INVENTORY);
      }
      if (url.endsWith("/api/v1/maintenance/ai-weights/plan") && method === "POST") {
        return Response.json(COW_PLAN);
      }
      if (url.endsWith("/api/v1/maintenance/ai-weights/execute") && method === "POST") {
        return Response.json({
          plan_id: "mplan-slim-cow1",
          domain: "slim",
          results: [
            {
              item_id: "cowpair-1",
              path: "/Users/test/.lmstudio/models/qwen3.gguf",
              outcome: "swapped",
              bytes_reclaimed: 4 * GIB,
              trash_path: "/Users/test/.Trash/qwen3.gguf",
              detail_ko: "APFS 블록 공유 복제본으로 교체하고 기존 중복 파일은 Finder 휴지통으로 옮겼어요.",
            },
          ],
          total_bytes_reclaimed: 4 * GIB,
          quarantine_batch_id: null,
          undoable: false,
          restore_guidance_ko:
            "기존 중복 파일은 Finder 휴지통으로 옮겨요. 휴지통을 비우면 물리 여유 공간이 늘어나요.",
          audit_ids: ["aud-cow-1"],
          executed_at: "2026-12-15T10:02:00Z",
        });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchMock);

    // 1. Loading
    render(<AiWeightDuplicatesCard onNotify={vi.fn()} />);
    const card = screen.getByTestId("ai-weight-duplicates-card");
    expect(card).toHaveAttribute("data-state", "loading");
    expect(screen.getByTestId("ai-weights-loading")).toHaveTextContent(
      "로컬 AI 모델 중복을 확인하고 있어요",
    );

    // 2. Empty
    mode = "empty";
    resolveDeferred(
      Response.json({
        ...RICH_INVENTORY,
        duplicate_groups: [],
        ollama_handoffs: [],
        reclaimable_bytes: 0,
      }),
    );
    await waitFor(() => expect(card).toHaveAttribute("data-state", "empty"));
    expect(screen.getByTestId("ai-weights-empty")).toHaveTextContent("중복 저장된 AI 모델이 없어요");

    // 3. Error
    mode = "error";
    await user.click(screen.getByTestId("ai-weights-refresh-button"));
    await waitFor(() => expect(card).toHaveAttribute("data-state", "error"));
    expect(screen.getByTestId("ai-weights-error")).toBeInTheDocument();

    // 4. Partial
    mode = "partial";
    await user.click(screen.getByTestId("ai-weights-retry-button"));
    await waitFor(() => expect(card).toHaveAttribute("data-state", "partial"));
    expect(screen.getByTestId("ai-weights-partial-banner")).toHaveTextContent(
      "일부 AI 모델 폴더를 끝까지 확인하지 못했어요",
    );

    // 5. Success
    mode = "success";
    await user.click(screen.getByTestId("ai-weights-refresh-button"));
    await waitFor(() => expect(card).toHaveAttribute("data-state", "success"));

    // All 5 runtime badges
    for (const rt of ["ollama", "lmstudio", "huggingface", "comfyui", "omlx"]) {
      expect(screen.getByTestId(`ai-runtime-badge-${rt}`)).toBeInTheDocument();
    }
    expect(screen.getByTestId("ai-weights-reclaimable-bytes")).toHaveTextContent("4.00 GB");
    expect(screen.getByTestId("ai-weight-shared-badge-aicow-mlx-shared")).toHaveTextContent(
      "이미 합쳐져 있어요",
    );

    // Already-shared group checkbox is disabled
    const sharedGroup = screen.getByTestId("ai-weight-group-aicow-mlx-shared");
    expect(within(sharedGroup).getByRole("checkbox")).toBeDisabled();

    // Rule-of-Two flow
    const previewBtn = screen.getByTestId("ai-weights-preview-button");
    expect(previewBtn).toHaveTextContent("하나로 합치기");
    await user.click(previewBtn);

    const confirmPanel = await screen.findByTestId("ai-weights-confirm-panel");
    expect(confirmPanel).toHaveTextContent(
      "기존 중복 파일은 Finder 휴지통으로 옮겨요. 휴지통을 비우면 물리 여유 공간이 늘어나요.",
    );
    const execBtn = within(confirmPanel).getByTestId("ai-weights-execute-button");
    expect(execBtn).toBeDisabled();
    await user.click(within(confirmPanel).getByTestId("ai-weights-confirm-checkbox"));
    expect(execBtn).toBeEnabled();

    await user.click(execBtn);
    const resultBanner = await screen.findByTestId("ai-weights-result-banner");
    expect(resultBanner).toHaveTextContent(
      "기존 중복 파일은 Finder 휴지통으로 옮겨요. 휴지통을 비우면 물리 여유 공간이 늘어나요.",
    );

    // Static read-only `ollama rm <model>` TerminalHandoff (0 checkboxes)
    const handoffSection = screen.getByTestId("ai-weights-ollama-handoffs");
    expect(within(handoffSection).queryByRole("checkbox")).toBeNull();
    expect(handoffSection).toHaveTextContent("ollama rm llama3:8b");
    await user.click(screen.getByTestId("copy-ollama-handoff-ollama-rm-llama3-8b"));
    expect(writeText).toHaveBeenCalledWith("ollama rm llama3:8b");
  });

  it("wires AiWeightDuplicatesCard into StorageCleanupPanel sub-tab and DeveloperActivityPanel toggle", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.endsWith("/api/v1/maintenance/ai-weights")) {
          return Response.json(RICH_INVENTORY);
        }
        if (url.includes("/api/v1/steward/developer-activity")) {
          return Response.json({ tools: [], worktrees: null, git_notice: null });
        }
        return Response.json({
          plan_id: "mplan-clean-empty",
          scan_status: "complete",
          items: [],
          protected_items: [],
          gross_reclaimable_bytes: 0,
          net_reclaimable_bytes: 0,
          approval_grant: {
            plan_id: "mplan-clean-empty",
            domain: "clean",
            token: "tok",
            targets_digest: "dig",
            expires_at: "2026-12-15T10:15:00Z",
            item_count: 0,
            total_bytes: 0,
          },
          generated_at: "2026-12-15T10:00:00Z",
        });
      }),
    );

    const { unmount } = render(<StorageCleanupPanel onNotify={vi.fn()} />);
    await user.click(await screen.findByTestId("cleanup-subtab-ai_weights"));
    expect(await screen.findByTestId("ai-weight-duplicates-card")).toBeInTheDocument();
    unmount();

    render(<DeveloperActivityPanel />);
    await user.click(await screen.findByTestId("developer-ai-weights-toggle"));
    expect(await screen.findByTestId("ai-weight-duplicates-card")).toBeInTheDocument();
  });
});
