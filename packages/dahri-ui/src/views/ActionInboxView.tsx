import { productScope } from "../lib/productScope";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
} from "react";
import {
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  CloudOff,
  Edit3,
  Eye,
  EyeOff,
  FileText,
  FolderLock,
  FolderOpen,
  FolderOutput,
  HelpCircle,
  ImageOff,
  Layers,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Tag,
  X,
  XCircle,
  ZoomIn,
} from "lucide-react";
import { DahriMascot } from "../components/DahriMascot";
import { StewardDialog } from "../components/steward/StewardDialog";
import { dahriApi } from "../lib/apiClient";
import { DevDetails, useDevMode } from "../lib/devMode";
import {
  AMBIGUITY_REASON_KO,
  formatApiErrorKo,
  truncateMiddle,
  type FriendlyErrorKo,
} from "../lib/errorEmpathy";
import { formatFileSize } from "../lib/format";
import {
  CANONICAL_DEST_META,
  type BatchDecideResponse,
  type BatchDecideSkipReason,
  type CanonicalDestId,
  type InboxActionEdit,
  type InboxBatchSummary,
  type InboxFileMeta,
  type MemoryScope,
  type OrganizationMode,
  type PrecheckId,
  type ProposedAction,
  type ScreenshotHabits,
} from "../lib/types";

export interface ActionInboxViewProps {
  items: InboxBatchSummary[];
  destinations?: Record<string, string>;
  loading: boolean;
  scanning?: boolean;
  lastScanAt: string | null;
  onRefresh: () => Promise<void>;
  onTriggerScan: () => Promise<void>;
  onNotify: (
    message: string,
    tone?: "safe" | "pending" | "blocked",
    action?: { label: string; onClick: () => void },
  ) => void;
  emptyInboxSlot?: ReactNode;
  forceShowOnboardingSlot?: boolean;
  initialSelectedPlanId?: string | null;
  sampleBannerSlot?: ReactNode;
  onOpenLedger?: (batchId?: string) => void;
}

type InboxFilter = "all" | "pending" | "question" | "blocked";

const PRECHECK_LABELS: Record<PrecheckId, string> = {
  WRITE_STABILIZED: "파일 저장 끝남",
  ALLOWED_SCOPE_AND_FENCE: "보호 폴더 아님",
  NO_COLLISION: "이름 중복 없음",
  NO_PII_RISK: "개인정보 없음",
  ANCHOR_UNCHANGED: "원본 그대로",
};

const SCOPE_OPTIONS: Array<{ id: MemoryScope; label: string; hint: string }> = [
  { id: "file", label: "이번 한 번만", hint: "이 파일에만 적용해요" },
  { id: "folder_project", label: "이 폴더에서 계속", hint: "같은 폴더의 비슷한 파일에 적용해요" },
  { id: "global", label: "앞으로 계속", hint: "3번 이상 쌓이면 자동 규칙으로 추천해요" },
];

const BATCH_SKIP_REASON_KO: Record<BatchDecideSkipReason, string> = {
  NOT_FOUND: "파일을 찾지 못했어요",
  HARD_DENY: "보호 규칙에 따라 막혀 있어 한 번에 정리할 수 없어요",
  AWAITING_ANSWER: "확인 질문에 먼저 답해 주세요",
  L3_REQUIRES_INDIVIDUAL_REVIEW: "한 번 더 확인이 필요해 따로 봐야 해요",
  PII_REQUIRES_INDIVIDUAL_REVIEW: "개인정보가 있어 따로 확인해야 해요",
  INVALID_STATUS: "이미 정리했거나 대기 상태가 아니에요",
  ALREADY_COMMITTING: "다른 요청에서 이미 정리하고 있어요",
  TOCTOU_ANCHOR_DRIFT: "확인하는 사이 파일이 바뀌어 안전하게 건너뛰었어요",
  DESTINATION_CHANGED: "정리할 위치가 달라졌어요. 새 경로를 다시 검토해 주세요.",
  POLICY_DENIED: "안전 기준에 맞지 않아 건너뛰었어요",
};

const CARD_MODE_OPTIONS: Array<{ id: OrganizationMode; label: string }> = [
  { id: "tag_in_place", label: "태그만" },
  { id: "rename_in_place", label: "이름 다듬기" },
  { id: "move_and_rename", label: "폴더 모으기" },
];

const MAX_BULK_ITEMS = 25;

type PreviewSizePreset = "sm" | "md" | "lg";
const PREVIEW_SIZE_STORAGE_KEY = "dahri-inbox-preview-size";
const PREVIEW_SIZE_OPTIONS: Array<{ id: PreviewSizePreset; label: string; heightPx: number }> = [
  { id: "sm", label: "작게", heightPx: 180 },
  { id: "md", label: "기본", heightPx: 320 },
  { id: "lg", label: "크게", heightPx: 460 },
];

function readStoredPreviewSize(): PreviewSizePreset {
  try {
    const storage = typeof window !== "undefined" ? window.localStorage : undefined;
    const stored =
      typeof storage?.getItem === "function" ? storage.getItem(PREVIEW_SIZE_STORAGE_KEY) : null;
    if (stored === "sm" || stored === "md" || stored === "lg") return stored;
  } catch {
    // Ignore storage access failures in restricted environments
  }
  return "md";
}

function writeStoredPreviewSize(size: PreviewSizePreset): void {
  try {
    const storage = typeof window !== "undefined" ? window.localStorage : undefined;
    if (typeof storage?.setItem === "function") {
      storage.setItem(PREVIEW_SIZE_STORAGE_KEY, size);
    }
  } catch {
    // Ignore storage access failures in restricted environments
  }
}

function toFullPreviewUrl(previewUrl: string): string {
  try {
    const parsed = new URL(previewUrl, "http://localhost");
    parsed.searchParams.set("size", "full");
    return `${parsed.pathname}${parsed.search}`;
  } catch {
    if (previewUrl.includes("size=thumb")) {
      return previewUrl.replace("size=thumb", "size=full");
    }
    return previewUrl.includes("?") ? `${previewUrl}&size=full` : `${previewUrl}?size=full`;
  }
}

function splitDirAndFilename(path: string): { dir: string; filename: string } {
  const idx = path.lastIndexOf("/");
  if (idx < 0) return { dir: "", filename: path };
  if (idx === 0) return { dir: "/", filename: path.slice(1) };
  return { dir: path.slice(0, idx), filename: path.slice(idx + 1) };
}

function computeDirSegmentDiff(sourceDir: string, targetDir: string): {
  commonPrefix: string;
  addedSuffix: string;
  changed: boolean;
} {
  if (sourceDir === targetDir) {
    return { commonPrefix: targetDir, addedSuffix: "", changed: false };
  }
  const srcParts = sourceDir.split("/");
  const dstParts = targetDir.split("/");
  let shared = 0;
  while (shared < srcParts.length && shared < dstParts.length && srcParts[shared] === dstParts[shared]) {
    shared += 1;
  }
  if (shared === 0) {
    return { commonPrefix: "", addedSuffix: targetDir, changed: true };
  }
  const prefixBase = dstParts.slice(0, shared).join("/");
  const commonPrefix = prefixBase ? `${prefixBase}/` : "/";
  const addedSuffix = dstParts.slice(shared).join("/");
  return { commonPrefix, addedSuffix, changed: true };
}

export function isKeyboardShortcutBlocked(e: KeyboardEvent): boolean {
  if (e.metaKey || e.ctrlKey || e.altKey) return true;
  if (e.isComposing || e.keyCode === 229) return true;
  const target = e.target as HTMLElement | null;
  if (!target) return false;
  const tag = target.tagName;
  if (tag === "INPUT") {
    const inputType = (target as HTMLInputElement).type;
    if (inputType !== "checkbox" && inputType !== "radio") return true;
  }
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (target.isContentEditable) return true;
  return false;
}

function getBasename(path: string): string {
  const parts = path.split("/");
  return parts[parts.length - 1] || path;
}

function getBatchDisplayTitle(item: InboxBatchSummary): string {
  const firstAct = item.plan.actions[0];
  if (firstAct) return getBasename(firstAct.source_path);
  const firstMeta = item.file_previews
    ? Object.values(item.file_previews)[0]
    : undefined;
  if (firstMeta?.basename_nfc) return firstMeta.basename_nfc;
  const prompt = item.plan.ambiguity_question?.prompt_ko ?? "";
  const quoted = prompt.match(/['"‘“]([^'"’”]+)['"’”]/);
  if (quoted && quoted[1]) return quoted[1];
  return "확인할 파일";
}

function resolvePrimaryFileMeta(
  item: InboxBatchSummary | null,
  action: ProposedAction | null,
): InboxFileMeta | null {
  if (!item?.file_previews) return null;
  const previews = item.file_previews;
  if (action?.source_file_id && previews[action.source_file_id]) {
    return previews[action.source_file_id];
  }
  const firstKey = Object.keys(previews)[0];
  return firstKey ? previews[firstKey] : null;
}

function splitFilenameStemExt(basename: string): { stem: string; ext: string } {
  const trimmed = basename.trim();
  const lastDot = trimmed.lastIndexOf(".");
  if (lastDot <= 0) {
    return { stem: trimmed, ext: "" };
  }
  return {
    stem: trimmed.slice(0, lastDot),
    ext: trimmed.slice(lastDot),
  };
}

function resolveCardOrganizationMode(
  item: InboxBatchSummary,
  action: ProposedAction | null,
): OrganizationMode {
  if (item.resolved_organization_mode) {
    return item.resolved_organization_mode;
  }
  if (action?.op === "write_tags") return "tag_in_place";
  if (action?.op === "rename") return "rename_in_place";
  return "move_and_rename";
}

function moveDestination(action?: ProposedAction | null) {
  return action?.op === "move_rename" || action?.op === "tag_and_move_rename"
    ? action.destination_root_id : null;
}

function formatOpLabel(op: ProposedAction["op"]): string {
  switch (op) {
    case "write_tags":
      return "태그만 붙이기";
    case "rename":
      return "이름만 다듬기";
    case "move_rename":
      return "폴더로 옮기고 이름 다듬기";
    case "tag_and_move_rename":
      return "태그·이동·이름 다듬기";
    case "quarantine_move":
      return "복원 대기함으로 이동";
  }
}

function formatAmbiguityOption(opt: string): string {
  if (Object.prototype.hasOwnProperty.call(CANONICAL_DEST_META, opt)) {
    return CANONICAL_DEST_META[opt as CanonicalDestId].labelKo;
  }
  return opt;
}

function formatTimeShort(iso?: string): string | null {
  if (!iso) return null;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return null;
  return parsed.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" });
}

function isItemPiiFlagged(item: InboxBatchSummary): boolean {
  const previewPii = Object.values(item.file_previews ?? {}).some((m) => m.contains_pii);
  const precheckPii = item.verdict.prechecks.some(
    (p) => p.check_id === "NO_PII_RISK" && !p.passed,
  );
  return previewPii || precheckPii;
}

interface PathReview {
  hash?: string | null;
  rejected?: boolean;
}

function hasDestinations(item: InboxBatchSummary): item is InboxBatchSummary & { path_hash: string } {
  return !!item.path_hash && item.plan.actions.length > 0 &&
    item.plan.actions.every(action => !!action.intended_path);
}

function needsPathReview(item: InboxBatchSummary, review?: PathReview) {
  return !!review && (review.rejected || review.hash !== item.path_hash);
}

function isBulkEligible(item: InboxBatchSummary): boolean {
  if (item.verdict.decision === "DENY") return false;
  if (item.plan.ambiguity_question) return false;
  if (
    item.verdict.effective_autonomy_tier === "L3" ||
    item.verdict.additional_confirmation_required
  ) {
    return false;
  }
  if (isItemPiiFlagged(item)) return false;
  return true;
}

function matchesFilter(item: InboxBatchSummary, filter: InboxFilter): boolean {
  if (filter === "all") return true;
  if (filter === "blocked") return item.verdict.decision === "DENY";
  if (filter === "question") return Boolean(item.plan.ambiguity_question);
  return item.verdict.decision !== "DENY" && !item.plan.ambiguity_question;
}

interface BulkResultSummary {
  decision: "approve" | "reject";
  committedCount: number;
  processedCount: number;
  skipped: Array<{ planId: string; title: string; reasonKo: string }>;
}

export function ActionInboxView({
  items,
  destinations = {},
  loading,
  scanning = false,
  lastScanAt,
  onRefresh,
  onTriggerScan,
  onNotify,
  emptyInboxSlot,
  forceShowOnboardingSlot = false,
  initialSelectedPlanId,
  sampleBannerSlot,
  onOpenLedger,
}: ActionInboxViewProps) {
  const { devMode } = useDevMode();
  const [filter, setFilter] = useState<InboxFilter>("all");
  const [selectedPlanId, setSelectedPlanId] = useState<string | null>(
    () => initialSelectedPlanId ?? null,
  );
  const [bulkSelectedIds, setBulkSelectedIds] = useState<Set<string>>(() => new Set());
  // A refresh can change destinations without changing the immutable plan ID.
  const [reviews, setReviews] = useState(() => new Map<string, PathReview>());
  useEffect(() => {
    setReviews(previous => new Map(items.map(item => {
      const prior = previous.get(item.plan_id);
      // A rejected destination needs a fresh confirmation even if it was restored.
      return [item.plan_id, prior?.rejected ? { hash: null } : prior ?? { hash: item.path_hash }];
    })));
  }, [items]);
  const [habits, setHabits] = useState<ScreenshotHabits | null>(null);
  const [savingHabits, setSavingHabits] = useState(false);
  const [editAction, setEditAction] = useState<ProposedAction | null>(null);
  const editingOpen = editAction !== null;
  const drawerRef = useRef<HTMLDivElement>(null);
  const [editDestRoot, setEditDestRoot] = useState<CanonicalDestId | "">("");
  const missingEditRoot = Boolean(editDestRoot && !destinations[editDestRoot]);
  const [editSubpath, setEditSubpath] = useState("");
  const [editStem, setEditStem] = useState("");
  const [editExt, setEditExt] = useState("");
  const [editTagsText, setEditTagsText] = useState("");
  const [memoryScope, setMemoryScope] = useState<MemoryScope>("file");
  const [secondFactorChecked, setSecondFactorChecked] = useState(false);
  const [submittingPlanId, setSubmittingPlanId] = useState<string | null>(null);
  const [bulkSubmitting, setBulkSubmitting] = useState(false);
  const [revealing, setRevealing] = useState(false);
  const [piiRevealed, setPiiRevealed] = useState(false);
  const [imgError, setImgError] = useState(false);
  const [previewSize, setPreviewSize] = useState<PreviewSizePreset>(() => readStoredPreviewSize());
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const [lightboxImgError, setLightboxImgError] = useState(false);
  const previewTriggerRef = useRef<HTMLButtonElement>(null);
  const [prechecksExpanded, setPrechecksExpanded] = useState(false);
  const [errorBanner, setErrorBanner] = useState<FriendlyErrorKo | null>(null);
  const [bulkResultBanner, setBulkResultBanner] = useState<BulkResultSummary | null>(null);

  const appliedInitialPlanRef = useRef<string | null>(null);
  const lastCheckedIndexRef = useRef<number | null>(null);

  useEffect(() => {
    if (!productScope.screenshots) return;
    let active = true;
    dahriApi
      .getScreenshotHabits()
      .then((data) => {
        if (active && typeof data?.enabled === "boolean") setHabits(data);
      })
      .catch(() => { if (active) setHabits(null); });
    return () => { active = false; };
  }, [items]);

  async function toggleHabits() {
    if (!habits || savingHabits) return;
    setSavingHabits(true);
    try {
      setHabits(await dahriApi.updateScreenshotHabits(!habits.enabled));
    } catch {
      onNotify("스크린샷 추천 설정을 저장하지 못했어요.", "blocked");
    } finally {
      setSavingHabits(false);
    }
  }

  const filterCounts = useMemo(
    () => ({
      all: items.length,
      pending: items.filter((it) => matchesFilter(it, "pending")).length,
      question: items.filter((it) => matchesFilter(it, "question")).length,
      blocked: items.filter((it) => matchesFilter(it, "blocked")).length,
    }),
    [items],
  );

  const filteredItems = useMemo(
    () => items.filter((it) => matchesFilter(it, filter)),
    [items, filter],
  );

  // Prune stale bulk selection IDs when items update
  useEffect(() => {
    setBulkSelectedIds((prev) => {
      if (prev.size === 0) return prev;
      const validIds = new Set(items.map((it) => it.plan_id));
      let changed = false;
      const next = new Set<string>();
      for (const id of prev) {
        if (validIds.has(id)) {
          next.add(id);
        } else {
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [items]);

  const missingLinkedPlan = !!initialSelectedPlanId && selectedPlanId === initialSelectedPlanId &&
    !items.some((item) => item.plan_id === initialSelectedPlanId);
  const selectedIndex = useMemo(() => {
    if (filteredItems.length === 0) return -1;
    const idx = filteredItems.findIndex((it) => it.plan_id === selectedPlanId);
    if (idx < 0 && missingLinkedPlan) return -1;
    return idx >= 0 ? idx : 0;
  }, [filteredItems, selectedPlanId, missingLinkedPlan]);

  const selectedItem = selectedIndex >= 0 ? filteredItems[selectedIndex] : null;
  const primaryAction = selectedItem?.plan.actions[0] ?? null;
  const primaryDestination = moveDestination(primaryAction);
  const primaryFileMeta = useMemo(
    () => resolvePrimaryFileMeta(selectedItem, primaryAction),
    [selectedItem, primaryAction],
  );

  // Single authoritative effect for initialSelectedPlanId deep-link & fallback selection sync
  useEffect(() => {
    if (
      initialSelectedPlanId &&
      appliedInitialPlanRef.current !== initialSelectedPlanId
    ) {
      const match = items.find((it) => it.plan_id === initialSelectedPlanId);
      if (match) {
        appliedInitialPlanRef.current = initialSelectedPlanId;
        setSelectedPlanId(match.plan_id);
        if (!matchesFilter(match, filter)) {
          setFilter("all");
        }
        return;
      }
    }
    if (!initialSelectedPlanId) {
      appliedInitialPlanRef.current = null;
    }
    if (selectedItem && selectedItem.plan_id !== selectedPlanId) {
      setSelectedPlanId(selectedItem.plan_id);
    }
  }, [initialSelectedPlanId, items, filter, selectedItem, selectedPlanId]);

  // Drafts belong to one action, even when the plan contains several files.
  const openEdit = useCallback((action: ProposedAction, hint?: CanonicalDestId) => {
    const name = getBasename(action.source_path);
    setEditAction(action);
    setEditDestRoot(hint ?? moveDestination(action) ?? "");
    setEditSubpath(hint ? "" : action.relative_subpath ?? "");
    setEditStem(splitFilenameStemExt(action.new_basename ?? name).stem);
    setEditExt(splitFilenameStemExt(name).ext);
    setEditTagsText(action.finder_tags.join(", "));
    setMemoryScope("file");
  }, []);

  useEffect(() => {
    if (editAction) drawerRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [editAction]);

  // Keep the selected file and its draft across background refreshes of the same plan.
  const activePlanId = selectedItem?.plan_id ?? null;
  useEffect(() => {
    setEditAction(null);
    setSecondFactorChecked(false);
    setErrorBanner(null);
    setPiiRevealed(false);
    setImgError(false);
    setLightboxOpen(false);
    setLightboxImgError(false);
    setPrechecksExpanded(false);
  }, [activePlanId]);

  const handleSelectPreviewSize = useCallback((next: PreviewSizePreset) => {
    setPreviewSize(next);
    writeStoredPreviewSize(next);
  }, []);

  const activePreviewHeightPx =
    PREVIEW_SIZE_OPTIONS.find((opt) => opt.id === previewSize)?.heightPx ?? 320;

  const canFetchPreviewImage = Boolean(
    primaryFileMeta &&
      !primaryFileMeta.is_dataless &&
      primaryFileMeta.is_image &&
      primaryFileMeta.preview_available &&
      primaryFileMeta.preview_url &&
      (!primaryFileMeta.contains_pii || piiRevealed),
  );

  const isDenied = selectedItem?.verdict.decision === "DENY";
  const hasQuestion = Boolean(selectedItem?.plan.ambiguity_question);
  const needsSecondFactor = Boolean(
    selectedItem &&
      (selectedItem.verdict.additional_confirmation_required ||
        selectedItem.verdict.effective_autonomy_tier === "L3"),
  );
  const isBusy = Boolean(
    bulkSubmitting || (selectedItem && submittingPlanId === selectedItem.plan_id),
  );
  const isBulkActive = bulkSelectedIds.size >= 1;
  const review = selectedItem ? reviews.get(selectedItem.plan_id) : undefined;
  const pathChanged = selectedItem && hasDestinations(selectedItem) && needsPathReview(selectedItem, review);
  const canApprove = Boolean(
    selectedItem &&
      hasDestinations(selectedItem) &&
      !pathChanged &&
      !isDenied &&
      !hasQuestion &&
      !editingOpen &&
      !isBusy &&
      (!needsSecondFactor || secondFactorChecked),
  );

  const prechecks = selectedItem?.verdict.prechecks ?? [];
  const passedPrecheckCount = prechecks.filter((p) => p.passed).length;
  const allPrechecksPassed =
    prechecks.length > 0 &&
    passedPrecheckCount === prechecks.length &&
    selectedItem?.verdict.decision !== "DENY";
  const showPrecheckList = !allPrechecksPassed || prechecksExpanded;

  const bulk = useMemo(() => {
    const planIds = Array.from(bulkSelectedIds).slice(0, MAX_BULK_ITEMS);
    const eligible = items.filter(item => planIds.includes(item.plan_id) && isBulkEligible(item));
    const ready = eligible.filter(hasDestinations)
      .filter(item => !needsPathReview(item, reviews.get(item.plan_id)));
    return {
      planIds,
      hashes: Object.fromEntries(ready.map(item => [item.plan_id, item.path_hash])),
      count: ready.length,
      needsReview: ready.length !== eligible.length,
    };
  }, [items, bulkSelectedIds, reviews]);

  const handleApiFailure = useCallback((err: unknown) => {
    setErrorBanner(formatApiErrorKo(err));
  }, []);

  const toggleBulkSelect = useCallback(
    (planId: string, rowIndex: number, shiftKey: boolean) => {
      const anchorIdx = lastCheckedIndexRef.current;
      lastCheckedIndexRef.current = rowIndex;
      setBulkSelectedIds((prev) => {
        const next = new Set(prev);
        if (
          shiftKey &&
          anchorIdx !== null &&
          anchorIdx >= 0 &&
          anchorIdx < filteredItems.length
        ) {
          const start = Math.min(anchorIdx, rowIndex);
          const end = Math.max(anchorIdx, rowIndex);
          for (let i = start; i <= end; i += 1) {
            next.add(filteredItems[i].plan_id);
          }
        } else if (next.has(planId)) {
          next.delete(planId);
        } else {
          next.add(planId);
        }
        return next;
      });
    },
    [filteredItems],
  );

  const handleCheckboxClick = useCallback(
    (e: MouseEvent<HTMLInputElement>, planId: string, rowIndex: number) => {
      e.stopPropagation();
      toggleBulkSelect(planId, rowIndex, e.shiftKey);
    },
    [toggleBulkSelect],
  );

  const handleRevealInFinder = useCallback(async () => {
    if (!selectedItem || revealing) return;
    const fileId = primaryAction?.source_file_id || primaryFileMeta?.file_id || null;
    setRevealing(true);
    setErrorBanner(null);
    try {
      const res = await dahriApi.revealFile(
        fileId ? { file_id: fileId } : { batch_id: selectedItem.batch_id },
      );
      onNotify(
        res.executed
          ? "Finder에서 파일을 열었어요."
          : `파일 위치를 확인했어요: ${truncateMiddle(res.revealed_path, 48)}`,
        "safe",
      );
    } catch (err) {
      handleApiFailure(err);
    } finally {
      setRevealing(false);
    }
  }, [selectedItem, primaryAction, primaryFileMeta, revealing, onNotify, handleApiFailure]);

  const handleApprove = useCallback(async () => {
    if (!selectedItem || !canApprove) return;
    setSubmittingPlanId(selectedItem.plan_id);
    setErrorBanner(null);
    try {
      const result = await dahriApi.decideInbox(selectedItem.plan_id, {
        decision: "approve",
        reviewed_path_hash: selectedItem.path_hash,
        edits: [],
        scope_override: null,
        second_factor_checked: needsSecondFactor ? secondFactorChecked : false,
      });
      if (result.status !== "VERIFIED" || result.batch_id !== selectedItem.batch_id) {
        onNotify("정리 결과를 확인하지 못했어요. 정리 내역을 확인해 주세요.", "pending",
          onOpenLedger ? { label: "정리 내역 보기", onClick: () => onOpenLedger(selectedItem.batch_id) } : undefined);
        await onRefresh();
        return;
      }
      onNotify(
        "파일을 정리했어요. 원래대로 되돌리거나 정리 내역에서 볼 수 있어요.",
        "safe",
        onOpenLedger
          ? {
              label: "정리 내역 보기 · ⌘Z",
              onClick: () => onOpenLedger(selectedItem.batch_id),
            }
          : undefined,
      );
      await onRefresh();
    } catch (err) {
      if (formatApiErrorKo(err).subcode === "E_INBOX_PATH_CHANGED") {
        setReviews(prev => new Map(prev).set(selectedItem.plan_id, { hash: selectedItem.path_hash, rejected: true }));
        await onRefresh();
      } else {
        handleApiFailure(err);
      }
    } finally {
      setSubmittingPlanId(null);
    }
  }, [
    selectedItem,
    canApprove,
    needsSecondFactor,
    secondFactorChecked,
    onNotify,
    onOpenLedger,
    onRefresh,
    handleApiFailure,
  ]);

  const handleReject = useCallback(async () => {
    if (!selectedItem || isBusy) return;
    setSubmittingPlanId(selectedItem.plan_id);
    setErrorBanner(null);
    try {
      await dahriApi.decideInbox(selectedItem.plan_id, {
        decision: "reject",
        edits: [],
        scope_override: null,
        second_factor_checked: false,
      });
      onNotify("이 파일은 건너뛰었어요. 원본 파일은 그대로 두었어요.", "pending");
      await onRefresh();
    } catch (err) {
      handleApiFailure(err);
    } finally {
      setSubmittingPlanId(null);
    }
  }, [selectedItem, isBusy, onNotify, onRefresh, handleApiFailure]);

  const handleBulkDecide = useCallback(
    async (decision: "approve" | "reject") => {
      if (bulkSelectedIds.size === 0 || bulkSubmitting) return;
      if (decision === "approve" && (editingOpen || !bulk.count || bulk.needsReview)) return;
      const titleByPlanId = new Map(
        items.map((it) => [it.plan_id, getBatchDisplayTitle(it)]),
      );

      setBulkSubmitting(true);
      setErrorBanner(null);
      try {
        const res: BatchDecideResponse = await dahriApi.batchDecideInbox({
          plan_ids: bulk.planIds,
          decision,
          reviewed_path_hashes: decision === "approve" ? bulk.hashes : undefined,
        });

        const stale = res.skipped.filter(sk => sk.reason === "DESTINATION_CHANGED");
        if (stale.length) {
          setReviews(prev => {
            const next = new Map(prev);
            for (const { plan_id } of stale) next.set(plan_id, { hash: bulk.hashes[plan_id], rejected: true });
            return next;
          });
        }
        const skippedFormatted = res.skipped.map((sk) => ({
          planId: sk.plan_id,
          title: titleByPlanId.get(sk.plan_id) ?? sk.plan_id,
          reasonKo: BATCH_SKIP_REASON_KO[sk.reason] ?? sk.reason,
        }));

        setBulkResultBanner({
          decision,
          committedCount: res.committed_count,
          processedCount: res.processed_count,
          skipped: skippedFormatted,
        });
        setBulkSelectedIds(new Set());
        lastCheckedIndexRef.current = null;

        if (decision === "approve") {
          const msg =
            res.committed_count > 0
              ? skippedFormatted.length > 0
                ? `${res.committed_count}개를 정리했어요. ${skippedFormatted.length}개는 따로 확인하도록 건너뛰었어요.`
                : `${res.committed_count}개를 정리했어요. 원래대로 되돌리거나 정리 내역에서 볼 수 있어요.`
              : `한 번에 정리할 수 있는 파일이 없어 ${skippedFormatted.length}개를 건너뛰었어요.`;
          onNotify(
            msg,
            res.committed_count > 0 && skippedFormatted.length === 0 ? "safe" : "pending",
            res.committed_count > 0 && onOpenLedger
              ? { label: "정리 내역 보기", onClick: () => onOpenLedger() }
              : undefined,
          );
        } else {
          const msg =
            res.processed_count > 0
              ? `${res.processed_count}개를 건너뛰었어요. 원본 파일은 그대로 두었어요.`
              : `건너뛸 수 있는 파일이 없어 ${skippedFormatted.length}개를 그대로 두었어요.`;
          onNotify(msg, "pending");
        }

        await onRefresh();
      } catch (err) {
        handleApiFailure(err);
      } finally {
        setBulkSubmitting(false);
      }
    },
    [bulkSelectedIds, bulkSubmitting, editingOpen, bulk, items, onNotify, onOpenLedger, onRefresh, handleApiFailure],
  );

  const handleApplyEdit = useCallback(async () => {
    const trimmedStem = editStem.trim();
    if (!selectedItem || !editAction || isBusy || missingEditRoot || trimmedStem.length === 0) return;
    setSubmittingPlanId(selectedItem.plan_id);
    setErrorBanner(null);
    const parsedTags = editTagsText
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    const fullName = `${trimmedStem}${editExt}`;
    const edit: InboxActionEdit = {
      action_id: editAction.action_id,
      destination_root_id: editDestRoot || null,
      relative_subpath: editDestRoot ? editSubpath.trim() || null : null,
      new_basename: fullName,
      finder_tags: parsedTags,
      keep_in_current_folder: !editDestRoot,
    };
    try {
      const staged = await dahriApi.decideInbox(selectedItem.plan_id, {
        decision: "edit",
        edits: [edit],
        scope_override: memoryScope,
        second_factor_checked: needsSecondFactor ? secondFactorChecked : false,
      });
      setEditAction(null);
      onNotify(
        `수정안을 확인한 뒤 정리하기를 눌러 주세요. (${SCOPE_OPTIONS.find((s) => s.id === memoryScope)?.label})`,
        "safe",
      );
      await onRefresh();
      if (staged && "plan_id" in staged) setSelectedPlanId(staged.plan_id);
    } catch (err) {
      handleApiFailure(err);
    } finally {
      setSubmittingPlanId(null);
    }
  }, [
    selectedItem,
    editAction,
    isBusy,
    editDestRoot,
    missingEditRoot,
    editSubpath,
    editStem,
    editExt,
    editTagsText,
    memoryScope,
    needsSecondFactor,
    secondFactorChecked,
    onNotify,
    onRefresh,
    handleApiFailure,
  ]);

  const handleAnswerQuestion = useCallback(
    async (questionId: string, option: string) => {
      if (!selectedItem || isBusy) return;
      setSubmittingPlanId(selectedItem.plan_id);
      setErrorBanner(null);
      try {
        await dahriApi.answerQuestion(selectedItem.plan_id, {
          question_id: questionId,
          selected_option: option,
        });
        onNotify(
          `"${formatAmbiguityOption(option)}" 선택을 반영해 새 추천을 만들었어요. 확인한 뒤 정리하기를 눌러 주세요.`,
          "safe",
        );
        await onRefresh();
      } catch (err) {
        handleApiFailure(err);
      } finally {
        setSubmittingPlanId(null);
      }
    },
    [selectedItem, isBusy, onNotify, onRefresh, handleApiFailure],
  );

  const handleReplan = useCallback(async () => {
    if (!selectedItem || isBusy) return;
    setSubmittingPlanId(selectedItem.plan_id);
    setErrorBanner(null);
    try {
      await dahriApi.replanInbox(selectedItem.plan_id, {
        reason_note: "사용자 요청 다시 추천",
      });
      onNotify("파일을 다시 확인해 새 추천을 준비했어요.", "safe");
      await onRefresh();
    } catch (err) {
      handleApiFailure(err);
    } finally {
      setSubmittingPlanId(null);
    }
  }, [selectedItem, isBusy, onNotify, onRefresh, handleApiFailure]);

  const handleSwitchCardMode = useCallback(
    async (nextMode: OrganizationMode) => {
      if (!selectedItem || isBusy) return;
      setSubmittingPlanId(selectedItem.plan_id);
      setErrorBanner(null);
      try {
        await dahriApi.replanInbox(selectedItem.plan_id, {
          organization_mode: nextMode,
        });
        const modeLabel =
          CARD_MODE_OPTIONS.find((m) => m.id === nextMode)?.label ?? nextMode;
        onNotify(`정리 방식을 '${modeLabel}'으로 바꿔서 다시 추천했어요.`, "safe");
        await onRefresh();
      } catch (err) {
        handleApiFailure(err);
      } finally {
        setSubmittingPlanId(null);
      }
    },
    [selectedItem, isBusy, onNotify, onRefresh, handleApiFailure],
  );

  const handleQuarantineExpiredTtl = useCallback(async () => {
    if (!selectedItem || !primaryAction || isBusy) return;
    setSubmittingPlanId(selectedItem.plan_id);
    setErrorBanner(null);
    try {
      await dahriApi.createQuarantinePlan(
        [primaryAction.source_path],
        "만료 임시 캡처 정리",
      );
      onNotify(
        "만료된 임시 캡처를 복원 대기함으로 옮길 준비를 마쳤어요.",
        "safe",
      );
      await onRefresh();
    } catch (err) {
      handleApiFailure(err);
    } finally {
      setSubmittingPlanId(null);
    }
  }, [selectedItem, primaryAction, isBusy, onNotify, onRefresh, handleApiFailure]);

  // Keyboard shortcuts guarded against Cmd/Ctrl/Alt, Korean IME isComposing, input focus, and bulk selection
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (document.querySelector('[aria-modal="true"], [data-recipe-dialog]')) return;
      if (e.defaultPrevented) return;
      if (e.key === "Escape" && !e.isComposing && e.keyCode !== 229) {
        if (editingOpen) {
          e.preventDefault();
          setEditAction(null);
          return;
        }
        if (isBulkActive) {
          e.preventDefault();
          setBulkSelectedIds(new Set());
          lastCheckedIndexRef.current = null;
          return;
        }
      }

      if (isKeyboardShortcutBlocked(e)) return;

      const key = e.key.toLowerCase();
      if (key === "j" || e.key === "ArrowDown") {
        if (filteredItems.length === 0) return;
        e.preventDefault();
        const nextIdx = Math.min(filteredItems.length - 1, selectedIndex + 1);
        setSelectedPlanId(filteredItems[nextIdx].plan_id);
      } else if (key === "k" || e.key === "ArrowUp") {
        if (filteredItems.length === 0) return;
        e.preventDefault();
        const prevIdx = Math.max(0, selectedIndex - 1);
        setSelectedPlanId(filteredItems[prevIdx].plan_id);
      } else if (key === "x") {
        if (!selectedItem) return;
        e.preventDefault();
        toggleBulkSelect(selectedItem.plan_id, selectedIndex, false);
      } else if (key === "a") {
        if (!isBulkActive && canApprove) {
          e.preventDefault();
          void handleApprove();
        }
      } else if (key === "e") {
        if (!isBulkActive && selectedItem && !isDenied) {
          e.preventDefault();
          if (editingOpen) setEditAction(null);
          else if (primaryAction) openEdit(primaryAction);
        }
      } else if (key === "r") {
        if (!isBulkActive && selectedItem && !isBusy) {
          e.preventDefault();
          void handleReject();
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    filteredItems,
    selectedIndex,
    canApprove,
    selectedItem,
    isDenied,
    isBusy,
    isBulkActive,
    editingOpen,
    primaryAction,
    openEdit,
    toggleBulkSelect,
    handleApprove,
    handleReject,
  ]);

  const filterTabs: Array<{ id: InboxFilter; label: string; count: number }> = [
    { id: "all", label: "전체", count: filterCounts.all },
    { id: "pending", label: "정리 대기", count: filterCounts.pending },
    { id: "question", label: "확인 필요", count: filterCounts.question },
    { id: "blocked", label: "차단", count: filterCounts.blocked },
  ];

  const renderPreviewVisual = (meta: InboxFileMeta) => {
    // 1. DATALESS_PLACEHOLDER — ZERO <img> mounted
    if (meta.is_dataless) {
      return (
        <div
          className="w-full min-h-[140px] rounded-[8px] border flex flex-col items-center justify-center gap-1.5 px-4 py-6 text-center"
          style={{
            background: "var(--bg-subtle)",
            borderColor: "var(--border-hairline)",
            color: "var(--ink-secondary)",
          }}
          data-testid="preview-dataless"
        >
          <CloudOff size={22} strokeWidth={1.5} style={{ color: "var(--ink-muted)" }} />
          <span className="text-[13px] font-medium leading-tight" style={{ color: "var(--ink-primary)" }}>
            iCloud에만 있는 파일이에요
          </span>
          <span className="text-[12px] leading-tight" style={{ color: "var(--ink-muted)" }}>
            자동으로 내려받지 않아요
          </span>
        </div>
      );
    }

    // 2. IMAGE_PII_GATED — ZERO <img> mounted until user explicitly clicks "잠깐 보기"
    if (meta.is_image && meta.contains_pii && !piiRevealed) {
      return (
        <div
          className="w-full min-h-[156px] rounded-[8px] border flex flex-col items-center justify-center gap-2 px-4 py-6 text-center"
          style={{
            background: "var(--pending-tint)",
            borderColor: "var(--pending-border)",
          }}
          data-testid="preview-pii-gated"
        >
          <EyeOff size={20} strokeWidth={1.5} style={{ color: "var(--pending)" }} />
          <span className="text-[13px] font-medium leading-tight" style={{ color: "var(--pending)" }}>
            개인정보가 들어 있어 가렸어요
          </span>
          <button
            type="button"
            onClick={() => setPiiRevealed(true)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium transition-colors"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--pending-border)",
              color: "var(--ink-primary)",
            }}
            data-testid="pii-reveal-button"
          >
            <Eye size={13} />
            <span>잠깐 보기</span>
          </button>
        </div>
      );
    }

    // 3. IMAGE_CLEAN (or revealed PII image) — inline thumb with uncropped object-contain + click to open Lightbox
    if (meta.is_image && meta.preview_available && meta.preview_url && !imgError) {
      return (
        <button
          ref={previewTriggerRef}
          type="button"
          onClick={() => {
            setLightboxImgError(false);
            setLightboxOpen(true);
          }}
          aria-label={`${meta.basename_nfc} 크게 보기`}
          className="group relative w-full rounded-[8px] border flex items-center justify-center overflow-hidden p-2 cursor-zoom-in transition-colors hover:border-[var(--border-strong)]"
          style={{
            height: `${activePreviewHeightPx}px`,
            background: "var(--bg-subtle)",
            borderColor: "var(--border-hairline)",
          }}
          data-preview-size={previewSize}
          data-testid="preview-image-trigger"
        >
          <img
            src={meta.preview_url}
            alt={meta.basename_nfc}
            onError={() => setImgError(true)}
            className="max-w-full max-h-full object-contain rounded-[4px]"
            style={{ maxHeight: `${activePreviewHeightPx - 16}px` }}
            data-testid="preview-image"
          />
          <span
            className="pointer-events-none absolute bottom-2 right-2 inline-flex items-center gap-1 px-2 py-1 rounded-[5px] border text-[11.5px] font-medium opacity-85 group-hover:opacity-100 transition-opacity"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border-hairline)",
              color: "var(--ink-secondary)",
            }}
          >
            <ZoomIn size={12} aria-hidden="true" />
            <span>크게 보기</span>
          </span>
        </button>
      );
    }

    // 4. IMAGE_ERROR fallback
    if (meta.is_image) {
      return (
        <div
          className="w-full min-h-[140px] rounded-[8px] border flex flex-col items-center justify-center gap-1.5 px-4 py-6 text-center"
          style={{
            background: "var(--bg-subtle)",
            borderColor: "var(--border-hairline)",
            color: "var(--ink-muted)",
          }}
          data-testid="preview-image-error"
        >
          <ImageOff size={22} strokeWidth={1.5} />
          <span className="text-[12.5px] leading-tight">
            미리보기를 불러오지 못했어요
          </span>
        </div>
      );
    }

    // 5. DOCUMENT_FALLBACK (!meta.is_image)
    const extBadge = (meta.ext || "FILE").replace(/^\./, "").toUpperCase();
    return (
      <div
        className="w-full min-h-[116px] rounded-[8px] border flex items-center justify-center gap-3 px-4 py-5 text-center"
        style={{
          background: "var(--bg-subtle)",
          borderColor: "var(--border-hairline)",
        }}
        data-testid="preview-document-fallback"
      >
        <FileText size={22} strokeWidth={1.5} style={{ color: "var(--accent)" }} />
        <span
          className="px-2 py-0.5 rounded-[4px] font-mono-tabular text-[12px] font-semibold"
          style={{
            background: "var(--bg-panel)",
            color: "var(--ink-primary)",
          }}
        >
          {extBadge}
        </span>
        <span className="font-mono-tabular text-[12.5px]" style={{ color: "var(--ink-muted)" }}>
          {formatFileSize(meta.size_bytes)}
        </span>
      </div>
    );
  };

  return (
    <div className="flex h-full overflow-hidden" data-testid="action-inbox-view">
      {/* Left Queue Rail (264px at 960–1279px, 320px at >=1280px) */}
      <section
        aria-label="정리할 파일 목록"
        className="w-[264px] xl:w-[320px] shrink-0 flex flex-col border-r overflow-hidden"
        style={{
          background: "var(--bg-shell)",
          borderColor: "var(--border-hairline)",
        }}
      >
        <div
          className="px-3 py-3 border-b"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          <div className="flex items-center justify-between gap-2 mb-1">
            <h1
              className="text-[18px] xl:text-[20px] font-semibold tracking-[-0.02em] whitespace-nowrap"
              style={{ color: "var(--ink-primary)" }}
            >
              정리할 파일
            </h1>
            <button
              type="button"
              data-testid="scan-trigger-button"
              disabled={scanning}
              onClick={() => void onTriggerScan()}
              className="shrink-0 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium whitespace-nowrap transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-55"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-strong)",
                color: "var(--ink-primary)",
              }}
            >
              <RefreshCw
                size={12}
                strokeWidth={1.75}
                className={scanning ? "animate-spin" : ""}
                aria-hidden="true"
              />
              <span>새 파일 찾기</span>
            </button>
          </div>
          <div className="mb-2.5">
            <span className="text-[11.5px] font-mono-tabular" style={{ color: "var(--ink-muted)" }}>
              J/K · X 선택
            </span>
          </div>

          <div className="flex items-center justify-between gap-0.5" role="tablist" aria-label="파일 상태 필터">
            {filterTabs.map((tab) => {
              const active = filter === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setFilter(tab.id)}
                  className="shrink-0 inline-flex items-center justify-center gap-1 px-1.5 py-1.5 rounded-[6px] text-[12px] font-medium transition-colors whitespace-nowrap"
                  style={{
                    background: active ? "var(--bg-panel)" : "transparent",
                    color: active ? "var(--ink-primary)" : "var(--ink-secondary)",
                    border: active
                      ? "1px solid var(--border-hairline)"
                      : "1px solid transparent",
                  }}
                >
                  <span className="truncate">{tab.label}</span>
                  <span className="font-mono-tabular text-[12px] opacity-80">
                    {tab.count}
                  </span>
                </button>
              );
            })}
          </div>
          {habits && (
            <label className="flex items-center gap-2 mt-3 text-[12px] text-[var(--ink-secondary)]">
              <input
                type="checkbox"
                checked={habits.enabled}
                disabled={savingHabits}
                onChange={() => void toggleHabits()}
              />
              승인 기록으로 스크린샷 폴더 추천
            </label>
          )}
        </div>

        <div className="flex-1 overflow-y-auto" role="listbox" aria-label="추천 목록">
          {loading && items.length === 0 ? (
            <div className="p-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
              정리할 파일을 불러오는 중이에요…
            </div>
          ) : filteredItems.length === 0 ? (
            <div
              className="p-6 text-center space-y-3"
              data-testid="inbox-empty-state"
            >
              <p className="text-[13.5px] font-medium" style={{ color: "var(--ink-primary)" }}>
                {items.length === 0
                  ? "정리할 파일이 없어요."
                  : "해당하는 파일이 없어요."}
              </p>
              <p className="text-[12.5px]" style={{ color: "var(--ink-muted)" }}>
                {items.length === 0
                  ? lastScanAt
                    ? `마지막으로 찾은 시각: ${new Date(lastScanAt).toLocaleTimeString("ko-KR")}`
                    : "위쪽 ‘새 파일 찾기’를 누르면 정리할 문서를 찾아요."
                  : "다른 탭을 고르거나 전체 목록으로 돌아가 보세요."}
              </p>
              {items.length === 0 ? (
                lastScanAt ? (
                  <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                    위쪽 ‘새 파일 찾기’를 눌러 새 파일을 다시 확인할 수 있어요.
                  </p>
                ) : null
              ) : (
                <button
                  type="button"
                  onClick={() => setFilter("all")}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] text-[12.5px] font-medium border"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-primary)",
                  }}
                >
                  전체 보기
                </button>
              )}
            </div>
          ) : (
            filteredItems.map((item, idx) => {
              const isSelected = selectedItem?.plan_id === item.plan_id;
              const isChecked = bulkSelectedIds.has(item.plan_id);
              const firstAct = item.plan.actions[0];
              const fileTitle = getBatchDisplayTitle(item);
              const denied = item.verdict.decision === "DENY";
              const question = Boolean(item.plan.ambiguity_question);
              const checkPath = !question && !denied &&
                (!hasDestinations(item) || needsPathReview(item, reviews.get(item.plan_id)));
              const rowMeta = resolvePrimaryFileMeta(item, firstAct ?? null);
              const destination = moveDestination(firstAct);
              const destLabel = destination ? CANONICAL_DEST_META[destination]?.labelKo : null;

              return (
                <div
                  key={item.plan_id}
                  role="option"
                  tabIndex={0}
                  aria-selected={isSelected}
                  onClick={() => setSelectedPlanId(item.plan_id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      setSelectedPlanId(item.plan_id);
                    }
                  }}
                  className={`queue-row w-full text-left px-3 py-3 cursor-pointer flex items-start gap-2.5 ${
                    isSelected ? "queue-row-selected" : ""
                  }`}
                  data-testid={`inbox-row-${item.plan_id}`}
                >
                  <input
                    type="checkbox"
                    checked={isChecked}
                    onClick={(e) => handleCheckboxClick(e, item.plan_id, idx)}
                    onChange={() => {
                      // Controlled via onClick so Shift+Click range selection works reliably
                    }}
                    aria-label={`${fileTitle} 선택`}
                    className="mt-1 w-4 h-4 shrink-0 rounded-[4px] accent-[var(--accent)] cursor-pointer"
                    data-testid={`inbox-checkbox-${item.plan_id}`}
                  />

                  <div className="min-w-0 flex-1">
                    <div className="flex items-start justify-between gap-2 mb-1">
                      <span
                        className="text-[13.5px] font-medium truncate"
                        style={{ color: "var(--ink-primary)" }}
                        title={fileTitle}
                      >
                        {fileTitle}
                      </span>
                      <span
                        className="shrink-0 inline-flex items-center gap-1 px-1.5 py-0.5 rounded-[4px] text-[12px] font-medium"
                        style={
                          denied
                            ? {
                                background: "var(--blocked-tint)",
                                color: "var(--blocked)",
                              }
                            : question || checkPath
                              ? {
                                  background: "var(--pending-tint)",
                                  color: "var(--pending)",
                                }
                              : {
                                  background: "var(--safe-tint)",
                                  color: "var(--safe)",
                                }
                        }
                      >
                        {denied ? (
                          <>
                            <XCircle size={12} />
                            차단
                          </>
                        ) : question || checkPath ? (
                          <>
                            <HelpCircle size={12} />
                            {checkPath ? "위치 확인" : "확인 필요"}
                          </>
                        ) : (
                          <>
                            <CheckCircle2 size={12} />
                            정리 대기
                          </>
                        )}
                      </span>
                    </div>

                    <div
                      className="flex items-center justify-between gap-2 text-[12px]"
                      style={{ color: "var(--ink-secondary)" }}
                    >
                      <span className="truncate">
                        {firstAct
                          ? formatOpLabel(firstAct.op)
                          : question
                            ? "확인 필요"
                            : "내용 확인"}
                        {item.plan.actions.length > 1
                          ? ` 외 ${item.plan.actions.length - 1}개`
                          : ""}
                      </span>
                      <span className="shrink-0 truncate max-w-[116px] font-mono-tabular" style={{ color: "var(--ink-muted)" }}>
                        {item.is_sandbox
                          ? "샘플 체험"
                          : rowMeta?.ttl_expired
                            ? "보관 기간 만료"
                            : rowMeta?.burst_group_size && rowMeta.burst_group_size >= 2
                              ? `연속 캡처 ${rowMeta.burst_group_size}장`
                              : destLabel
                                ? destLabel
                                : rowMeta?.decision_source_ko || ""}
                      </span>
                    </div>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </section>

      {/* Right Detail Inspector + Sticky Single / Bulk Footer */}
      <section className="flex-1 flex flex-col min-w-0 overflow-hidden bg-[var(--bg-canvas)]">
        {sampleBannerSlot && (
          <div className="shrink-0" data-testid="inbox-sample-banner-slot">
            {sampleBannerSlot}
          </div>
        )}

        {/* Bulk Result / Skip Reporting Banner (remains visible even if bulk action empties inbox) */}
        {bulkResultBanner && (
          <div className="shrink-0 px-6 pt-4">
            <div
              role="status"
              className="rounded-[10px] border p-4 space-y-2.5"
              style={{
                background:
                  bulkResultBanner.skipped.length > 0
                    ? "var(--pending-tint)"
                    : "var(--safe-tint)",
                borderColor:
                  bulkResultBanner.skipped.length > 0
                    ? "var(--pending-border)"
                    : "var(--safe-border)",
              }}
              data-testid="bulk-result-banner"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="space-y-1 min-w-0">
                  <p
                    className="text-[13.5px] font-semibold"
                    style={{
                      color:
                        bulkResultBanner.skipped.length > 0
                          ? "var(--pending)"
                          : "var(--safe)",
                    }}
                  >
                    {bulkResultBanner.decision === "approve"
                      ? bulkResultBanner.committedCount > 0
                        ? `${bulkResultBanner.committedCount}개를 정리했어요. 원래대로 되돌리거나 정리 내역에서 볼 수 있어요.`
                        : "한 번에 정리할 수 있는 파일이 없었어요."
                      : bulkResultBanner.processedCount > 0
                        ? `${bulkResultBanner.processedCount}개를 건너뛰었어요. 원본 파일은 그대로 두었어요.`
                        : "건너뛸 수 있는 파일이 없었어요."}
                  </p>
                  {bulkResultBanner.skipped.length > 0 && (
                    <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                      아래 {bulkResultBanner.skipped.length}개는 안전을 위해 건너뛰었어요. 원본 파일은 그대로예요.
                    </p>
                  )}
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  {bulkResultBanner.decision === "approve" &&
                    bulkResultBanner.committedCount > 0 &&
                    onOpenLedger && (
                      <button
                        type="button"
                        onClick={() => onOpenLedger()}
                        className="px-2.5 py-1 rounded-[6px] border text-[12px] font-medium"
                        style={{
                          background: "var(--bg-panel)",
                          borderColor: "var(--safe-border)",
                          color: "var(--safe)",
                        }}
                        data-testid="bulk-open-ledger-button"
                      >
                        정리 내역 보기
                      </button>
                    )}
                  <button
                    type="button"
                    onClick={() => setBulkResultBanner(null)}
                    aria-label="알림 닫기"
                    className="p-1 rounded-[4px]"
                    style={{ color: "var(--ink-secondary)" }}
                  >
                    <X size={14} />
                  </button>
                </div>
              </div>

              {bulkResultBanner.skipped.length > 0 && (
                <ul className="space-y-1 text-[12.5px]" data-testid="bulk-skipped-list">
                  {bulkResultBanner.skipped.map((sk) => (
                    <li
                      key={`${sk.planId}-${sk.reasonKo}`}
                      className="flex flex-wrap items-baseline gap-1.5"
                      style={{ color: "var(--ink-primary)" }}
                    >
                      <span className="font-medium">{sk.title}</span>
                      <span style={{ color: "var(--ink-secondary)" }}>— {sk.reasonKo}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        )}

        {(items.length === 0 || forceShowOnboardingSlot) && emptyInboxSlot ? (
          <div
            className="flex-1 overflow-y-auto p-6"
            data-testid="inbox-empty-slot"
          >
            {emptyInboxSlot}
          </div>
        ) : !selectedItem ? (
          <div className="flex-1 grid place-items-center p-8 text-center">
            <div className="max-w-sm space-y-2">
              {items.length === 0 ? (
                <DahriMascot
                  size={56}
                  state="happy"
                  interactive
                  enableIdleEasterEgg
                  className="mx-auto"
                  data-testid="inbox-empty-mascot"
                />
              ) : (
                <FileText
                  size={24}
                  strokeWidth={1.5}
                  className="mx-auto"
                  style={{ color: "var(--ink-muted)" }}
                />
              )}
              <p className="text-[14px] font-medium" style={{ color: "var(--ink-primary)" }}>
                {missingLinkedPlan
                  ? "이 분류 계획은 대기 목록에서 빠졌어요" : "확인할 파일을 골라 주세요"}
              </p>
              <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                바뀔 위치와 태그, 안전 확인 결과를 본 뒤에만 파일을 정리해요.
              </p>
            </div>
          </div>
        ) : (
          <>
            <div className="flex-1 overflow-y-auto p-6 space-y-5">
              {/* Calm Tier-1 Header */}
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2
                      className="text-[19px] font-semibold tracking-[-0.02em] truncate"
                      style={{ color: "var(--ink-primary)" }}
                    >
                      {getBatchDisplayTitle(selectedItem)}
                    </h2>
                    {selectedItem.is_sandbox && (
                      <span
                        className="inline-flex items-center px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                        style={{
                          background: "var(--shield-tint)",
                          color: "var(--shield)",
                        }}
                      >
                        샘플 체험
                      </span>
                    )}
                    {primaryFileMeta?.burst_group_size &&
                      primaryFileMeta.burst_group_size >= 2 && (
                        <span
                          className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[12px] font-medium font-mono-tabular"
                          style={{
                            background: "var(--bg-subtle)",
                            color: "var(--ink-secondary)",
                          }}
                          data-testid="burst-group-badge"
                        >
                          <Layers size={12} strokeWidth={1.5} aria-hidden="true" />
                          <span>연속 캡처 {primaryFileMeta.burst_group_size}장</span>
                        </span>
                      )}
                    {(primaryFileMeta?.ttl_expired || primaryFileMeta?.ttl_expires_at) && (
                      <span
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                        style={
                          primaryFileMeta.ttl_expired
                            ? {
                                background: "var(--pending-tint)",
                                color: "var(--pending)",
                              }
                            : {
                                background: "var(--bg-subtle)",
                                color: "var(--ink-secondary)",
                              }
                        }
                        data-testid="ttl-status-chip"
                      >
                        <Clock size={12} strokeWidth={1.5} aria-hidden="true" />
                        <span>
                          {primaryFileMeta.ttl_expired
                            ? "보관 기간이 지난 임시 캡처예요"
                            : "임시 캡처"}
                        </span>
                      </span>
                    )}
                  </div>
                  <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                    {primaryAction ? formatOpLabel(primaryAction.op) : "확인 필요"}
                    {primaryDestination
                      ? ` · ${CANONICAL_DEST_META[primaryDestination].labelKo}`
                      : primaryAction?.op === "write_tags"
                        ? " · 태그만 붙이기"
                        : primaryAction?.op === "rename"
                          ? " · 폴더 그대로"
                          : ""}
                    {formatTimeShort(selectedItem.created_at)
                      ? ` · ${formatTimeShort(selectedItem.created_at)}`
                      : ""}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {primaryFileMeta?.decision_source_ko && (
                    <span
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[4px] text-[12px] font-medium"
                      style={{
                        background: "var(--shield-tint)",
                        color: "var(--shield)",
                      }}
                      data-testid="decision-source-pill"
                    >
                      <ShieldCheck size={13} />
                      <span>{primaryFileMeta.decision_source_ko}</span>
                    </span>
                  )}
                  {!primaryFileMeta?.decision_source_ko && primaryAction?.rule_match_id && (
                    <span
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[4px] text-[12px] font-medium"
                      style={{
                        background: "var(--shield-tint)",
                        color: "var(--shield)",
                      }}
                    >
                      자동 규칙
                    </span>
                  )}
                  {!primaryFileMeta && (
                    <button
                      type="button"
                      disabled={revealing}
                      onClick={() => void handleRevealInFinder()}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium"
                      style={{
                        background: "var(--bg-panel)",
                        borderColor: "var(--border-strong)",
                        color: "var(--ink-primary)",
                      }}
                      data-testid="reveal-in-finder-button"
                    >
                      <FolderOpen size={13} />
                      <span>Finder에서 보기</span>
                    </button>
                  )}
                </div>
              </div>

              {selectedItem.planner_fallback_reason && (
                <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                  {selectedItem.planner_fallback_reason === "unavailable"
                    ? "로컬 AI에 연결할 수 없어 기본 규칙으로 정리안을 만들었어요."
                    : "AI의 제안을 적용할 수 없어 기본 규칙으로 정리안을 만들었어요."}
                </p>
              )}

              {/* Large Uncropped Preview Panel + Size Controls */}
              {primaryFileMeta && (
                <div
                  className="rounded-[10px] border p-4 space-y-3"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-hairline)",
                  }}
                  data-testid="inbox-preview-panel"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-[12px]">
                      <span
                        className="font-mono-tabular px-1.5 py-0.5 rounded-[4px]"
                        style={{
                          background: "var(--bg-subtle)",
                          color: "var(--ink-secondary)",
                        }}
                      >
                        {(primaryFileMeta.ext || "file").replace(/^\./, "").toUpperCase()}
                      </span>
                      <span
                        className="font-mono-tabular"
                        style={{ color: "var(--ink-muted)" }}
                      >
                        {formatFileSize(primaryFileMeta.size_bytes)}
                      </span>
                      {primaryFileMeta.is_dataless && (
                        <span
                          className="text-[12px] font-medium"
                          style={{ color: "var(--pending)" }}
                        >
                          iCloud에만 있는 파일이에요 · 자동으로 내려받지 않아요
                        </span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {primaryFileMeta.is_image && !primaryFileMeta.is_dataless && (
                        <div
                          role="radiogroup"
                          aria-label="미리보기 크기"
                          className="inline-flex items-center gap-0.5 p-0.5 rounded-[6px]"
                          style={{ background: "var(--bg-subtle)" }}
                          data-testid="preview-size-switcher"
                        >
                          {PREVIEW_SIZE_OPTIONS.map((opt) => {
                            const active = previewSize === opt.id;
                            return (
                              <button
                                key={opt.id}
                                type="button"
                                role="radio"
                                aria-checked={active}
                                onClick={() => handleSelectPreviewSize(opt.id)}
                                className="px-2 py-0.5 rounded-[5px] text-[12px] font-medium transition-colors whitespace-nowrap"
                                style={{
                                  background: active ? "var(--bg-panel)" : "transparent",
                                  color: active ? "var(--accent)" : "var(--ink-secondary)",
                                }}
                                data-testid={`preview-size-${opt.id}`}
                              >
                                {opt.label}
                              </button>
                            );
                          })}
                        </div>
                      )}
                      {primaryFileMeta.is_image &&
                        primaryFileMeta.contains_pii &&
                        piiRevealed && (
                          <button
                            type="button"
                            onClick={() => {
                              setPiiRevealed(false);
                              setLightboxOpen(false);
                            }}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium"
                            style={{
                              background: "var(--bg-panel)",
                              borderColor: "var(--border-strong)",
                              color: "var(--ink-secondary)",
                            }}
                            data-testid="pii-hide-button"
                          >
                            <EyeOff size={13} />
                            <span>다시 가리기</span>
                          </button>
                        )}
                      <button
                        type="button"
                        disabled={revealing}
                        onClick={() => void handleRevealInFinder()}
                        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium"
                        style={{
                          background: "var(--bg-panel)",
                          borderColor: "var(--border-strong)",
                          color: "var(--ink-primary)",
                        }}
                        data-testid="reveal-in-finder-button"
                      >
                        <FolderOpen size={13} />
                        <span>Finder에서 보기</span>
                      </button>
                    </div>
                  </div>

                  {renderPreviewVisual(primaryFileMeta)}
                </div>
              )}

              {pathChanged && (
                <div role="alert" className="rounded-[6px] p-3 bg-[var(--accent-tint)] text-[13px]">
                  <AlertTriangle size={14} aria-hidden="true" className="inline mr-1" />
                  정리할 위치가 달라졌어요. 아래 경로를 다시 검토해 주세요.
                  {review?.rejected ? (
                    <button className="ml-2 underline" onClick={() => void onRefresh()}>다시 불러오기</button>
                  ) : (
                    <button className="ml-2 underline" onClick={() => {
                      setSecondFactorChecked(false);
                      setReviews(prev => new Map(prev).set(selectedItem.plan_id, { hash: selectedItem.path_hash }));
                    }}>새 경로 확인</button>
                  )}
                </div>
              )}
              {!hasQuestion && !selectedItem.path_hash && selectedItem.plan.actions.every(a => a.intended_path) && (
                <p role="alert">
                  <AlertTriangle size={14} aria-hidden="true" className="inline mr-1" />
                  정리할 위치를 다시 확인해야 해요. 검토함을 새로고침해 주세요.
                </p>
              )}
              {/* Error Empathy Banner */}
              {errorBanner && (
                <div
                  role="alert"
                  className="rounded-[10px] border p-4 text-[13px] space-y-1.5"
                  style={{
                    background: "var(--blocked-tint)",
                    borderColor: "var(--blocked-border)",
                  }}
                  data-testid="inbox-error-banner"
                >
                  <div
                    className="flex items-center justify-between gap-2 font-semibold"
                    style={{ color: "var(--blocked)" }}
                  >
                    <div className="flex items-center gap-2">
                      <ShieldAlert size={15} />
                      <span>{errorBanner.title}</span>
                    </div>
                    {devMode && (
                      <span className="font-mono-tabular text-[12px] opacity-80">
                        {errorBanner.code}
                      </span>
                    )}
                  </div>
                  <p style={{ color: "var(--ink-primary)" }}>{errorBanner.cause}</p>
                  <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                    {errorBanner.actionHint}
                  </p>
                  <p className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                    {errorBanner.safetyNote}
                  </p>
                </div>
              )}

              {/* Hard-Deny Banner */}
              {isDenied && (
                <div
                  role="alert"
                  className="rounded-[10px] border p-4 text-[13px] space-y-1.5"
                  style={{
                    background: "var(--blocked-tint)",
                    borderColor: "var(--blocked-border)",
                    color: "var(--blocked)",
                  }}
                  data-testid="hard-deny-banner"
                >
                  <div className="flex items-center gap-2 font-semibold">
                    <XCircle size={15} />
                    <span>보호 규칙에 따라 정리할 수 없어요</span>
                  </div>
                  <p style={{ color: "var(--ink-primary)" }}>
                    정리할 폴더 밖이거나 보호하는 폴더에 있는 파일이에요. 안전을 위해 정리 버튼을
                    막아 두었어요.
                  </p>
                  {devMode && selectedItem.verdict.denial_codes.length > 0 && (
                    <p className="font-mono-tabular text-[12px]">
                      차단 코드: {selectedItem.verdict.denial_codes.join(", ")}
                    </p>
                  )}
                </div>
              )}

              {/* Inline 1-Question Ambiguity Card */}
              {selectedItem.plan.ambiguity_question && (
                <div
                  className="rounded-[10px] border p-4 space-y-3"
                  style={{
                    background: "var(--pending-tint)",
                    borderColor: "var(--pending-border)",
                  }}
                  data-testid="ambiguity-question-card"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div
                      className="flex items-center gap-2 text-[13.5px] font-semibold"
                      style={{ color: "var(--pending)" }}
                    >
                      <DahriMascot
                        size={22}
                        state="question"
                        interactive={false}
                        data-testid="inbox-ambiguity-mascot"
                      />
                      <span>확인이 필요해요</span>
                    </div>
                    <span
                      className="text-[12px] font-medium px-2 py-0.5 rounded-[4px]"
                      style={{
                        background: "var(--bg-panel)",
                        color: "var(--pending)",
                      }}
                      data-testid="ambiguity-reason-badge"
                    >
                      {AMBIGUITY_REASON_KO[selectedItem.plan.ambiguity_question.reason_code] ??
                        "확인 필요"}
                    </span>
                  </div>
                  <p className="text-[14px] font-medium" style={{ color: "var(--ink-primary)" }}>
                    {selectedItem.plan.ambiguity_question.prompt_ko}
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {selectedItem.plan.ambiguity_question.options.map((opt) => (
                      <button
                        key={opt}
                        type="button"
                        disabled={isBusy}
                        onClick={() =>
                          void handleAnswerQuestion(
                            selectedItem.plan.ambiguity_question!.question_id,
                            opt,
                          )
                        }
                        className="px-3 py-1.5 rounded-[6px] border text-[13px] font-medium transition-colors"
                        style={{
                          background: "var(--bg-panel)",
                          borderColor: "var(--border-strong)",
                          color: "var(--ink-primary)",
                        }}
                      >
                        {formatAmbiguityOption(opt)}
                      </button>
                    ))}
                  </div>
                  <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
                    선택해도 파일은 바로 바뀌지 않아요. 바뀐 추천을 보고 나서 정리할 수 있어요.
                  </p>
                </div>
              )}

              {/* TTL Expired Ephemeral Capture Action Banner */}
              {primaryFileMeta?.ttl_expired &&
                primaryAction &&
                primaryAction.op !== "quarantine_move" && (
                  <div
                    className="rounded-[10px] border p-4 flex flex-wrap items-center justify-between gap-3"
                    style={{
                      background: "var(--pending-tint)",
                      borderColor: "var(--pending-border)",
                    }}
                    data-testid="ttl-expired-banner"
                  >
                    <div className="space-y-0.5 min-w-0 flex-1">
                      <div
                        className="flex items-center gap-2 text-[13.5px] font-semibold"
                        style={{ color: "var(--pending)" }}
                      >
                        <Clock size={15} strokeWidth={1.5} aria-hidden="true" />
                        <span>보관 기간이 지난 임시 캡처예요</span>
                      </div>
                      <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                        인증번호나 오류 화면처럼 잠깐 쓰는 캡처는 바로 지우지 않고 복원 대기함으로
                        안전하게 옮길 수 있어요.
                      </p>
                    </div>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => void handleQuarantineExpiredTtl()}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium shrink-0 disabled:opacity-45"
                      style={{
                        background: "var(--bg-panel)",
                        borderColor: "var(--pending-border)",
                        color: "var(--pending)",
                      }}
                      data-testid="ttl-quarantine-button"
                    >
                      <FolderLock size={14} strokeWidth={1.5} aria-hidden="true" />
                      <span>복원 대기함으로 옮기기</span>
                    </button>
                  </div>
                )}

              {/* Segment-Highlighted Before -> After Diff Preview */}
              <div
                className="rounded-[10px] border overflow-hidden"
                style={{
                  background: "var(--bg-panel)",
                  borderColor: "var(--border-hairline)",
                }}
              >
                <div
                  className="px-4 py-2.5 border-b flex flex-wrap items-center justify-between gap-2"
                  style={{
                    background: "var(--bg-shell)",
                    borderColor: "var(--border-hairline)",
                  }}
                >
                  <div className="flex items-center gap-2 text-[13px] font-semibold">
                    <FolderOutput size={15} strokeWidth={1.5} style={{ color: "var(--accent)" }} />
                    <span>이렇게 정리할게요</span>
                    <span className="text-[12px] font-normal font-mono-tabular" style={{ color: "var(--ink-muted)" }}>
                      {selectedItem.plan.actions.length}개
                    </span>
                  </div>

                  {!isDenied && primaryAction?.op !== "quarantine_move" && (
                    <div
                      role="radiogroup"
                      aria-label="이 파일 정리 방식"
                      className="inline-flex items-center gap-0.5 p-0.5 rounded-[6px]"
                      style={{ background: "var(--bg-subtle)" }}
                      data-testid="inbox-mode-switcher"
                    >
                      {CARD_MODE_OPTIONS.map((opt) => {
                        const activeMode = resolveCardOrganizationMode(
                          selectedItem,
                          primaryAction,
                        );
                        const isActive = activeMode === opt.id;
                        return (
                          <button
                            key={opt.id}
                            type="button"
                            role="radio"
                            aria-checked={isActive}
                            disabled={isBusy}
                            onClick={() => void handleSwitchCardMode(opt.id)}
                            className="px-2.5 py-1 rounded-[5px] text-[12px] font-medium transition-colors disabled:opacity-50 whitespace-nowrap"
                            style={{
                              background: isActive ? "var(--bg-panel)" : "transparent",
                              color: isActive ? "var(--accent)" : "var(--ink-secondary)",
                            }}
                            data-testid={`inbox-mode-${opt.id}`}
                          >
                            {opt.label}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="divide-y divide-[var(--border-hairline)]">
                  {selectedItem.plan.actions.length === 0 ? (
                    <div className="p-4 text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                      질문에 답하면 바뀔 위치와 태그를 여기에서 보여줘요.
                    </div>
                  ) : (
                    selectedItem.plan.actions.map((action) => {
                      const hint = habits?.enabled && !selectedItem.is_sandbox
                        ? habits.suggestions.find((h) =>
                            h.plan_id === selectedItem.plan_id && h.action_id === action.action_id)
                        : undefined;
                      const proposedPath = action.intended_path;
                      const srcParts = splitDirAndFilename(action.source_path);
                      const dstParts = proposedPath
                        ? splitDirAndFilename(proposedPath)
                        : { dir: "", filename: action.new_basename || srcParts.filename };
                      const dirDiff = proposedPath
                        ? computeDirSegmentDiff(srcParts.dir, dstParts.dir)
                        : null;
                      const fileChanged = srcParts.filename !== dstParts.filename;
                      const hasTags =
                        (action.existing_tags?.length ?? 0) > 0 || action.finder_tags.length > 0;

                      return (
                        <div key={action.action_id} className="p-4 space-y-3">
                          <div className="flex items-center justify-between gap-2">
                            <span
                              className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                              style={{
                                background: "var(--accent-tint)",
                                color: "var(--accent)",
                              }}
                            >
                              {formatOpLabel(action.op)}
                            </span>
                            <span
                              className="text-[12px] font-mono-tabular"
                              style={{ color: "var(--ink-muted)" }}
                            >
                              {formatFileSize(action.expected_size_bytes)}
                            </span>
                          </div>

                          {hint && destinations[hint.destination_root_id] && (
                            <div className="rounded-[6px] p-3 bg-[var(--accent-tint)] text-[13px]">
                              <strong>{CANONICAL_DEST_META[hint.destination_root_id].labelKo} 추천</strong>
                              <p className="mt-1 text-[var(--ink-secondary)]">
                                최근 30일 중 3일 동안 이 폴더의 스크린샷을 같은 곳으로 옮겼어요.
                                {" "}{hint.approval_dates.map((day) => day.slice(5).replace("-", "/")).join(" · ")}
                              </p>
                              {hint.destination_root_id !== action.destination_root_id && (
                                <button
                                  type="button"
                                  className="mt-2 text-[var(--accent)] font-medium disabled:opacity-45"
                                  disabled={isBusy || isDenied || isBulkActive || editingOpen}
                                  onClick={() => openEdit(action, hint.destination_root_id)}
                                >
                                  이 폴더로 수정안 보기
                                </button>
                              )}
                            </div>
                          )}

                          <div
                            className="grid grid-cols-[44px_minmax(0,1fr)] gap-y-2 gap-x-3 text-[13px] items-start"
                            data-testid="inbox-two-row-diff"
                          >
                            <span className="font-medium pt-1.5" style={{ color: "var(--ink-muted)" }}>
                              위치
                            </span>
                            <div
                              className="font-mono-tabular px-2.5 py-1.5 rounded-[6px] whitespace-pre-wrap break-all leading-relaxed"
                              style={{
                                background: "var(--bg-subtle)",
                                color: "var(--ink-secondary)",
                              }}
                              title={proposedPath ?? undefined}
                              data-testid="diff-after-path"
                            >
                              {!proposedPath || !dirDiff ? (
                                <span role="alert" style={{ color: "var(--blocked)" }}>
                                  <AlertTriangle size={14} aria-hidden="true" className="inline mr-1" />
                                  정리할 위치를 확인할 수 없어요. 폴더 설정을 확인한 뒤 다시 검토해 주세요.
                                </span>
                              ) : !dirDiff.changed ? (
                                <div className="flex flex-wrap items-center gap-2">
                                  <span data-diff="unchanged">{dstParts.dir}</span>
                                  <span
                                    className="font-sans text-[12px] px-1.5 py-0.5 rounded-[4px]"
                                    style={{
                                      background: "var(--safe-tint)",
                                      color: "var(--safe)",
                                    }}
                                  >
                                    {action.op === "write_tags" ? "태그만 붙이기" : "현재 폴더 유지"}
                                  </span>
                                </div>
                              ) : (
                                <>
                                  {dirDiff.commonPrefix && (
                                    <span data-diff="unchanged">{dirDiff.commonPrefix}</span>
                                  )}
                                  {dirDiff.addedSuffix && (
                                    <span
                                      className="px-1 py-0.5 rounded-[4px]"
                                      style={{
                                        background: "var(--safe-tint)",
                                        color: "var(--safe)",
                                      }}
                                      data-diff="added"
                                    >
                                      {dirDiff.addedSuffix}
                                    </span>
                                  )}
                                </>
                              )}
                            </div>

                            <span className="font-medium pt-1.5" style={{ color: "var(--ink-muted)" }}>
                              이름
                            </span>
                            <div
                              className="font-mono-tabular px-2.5 py-1.5 rounded-[6px] flex flex-wrap items-center gap-1.5 break-all leading-relaxed"
                              style={{
                                background: "var(--bg-subtle)",
                                color: "var(--ink-primary)",
                              }}
                              data-testid="diff-filename"
                            >
                              {fileChanged ? (
                                <>
                                  <span
                                    className="line-through opacity-75"
                                    style={{ color: "var(--ink-muted)" }}
                                    data-diff="removed"
                                  >
                                    {srcParts.filename}
                                  </span>
                                  <ArrowRight
                                    size={13}
                                    aria-hidden="true"
                                    className="shrink-0"
                                    style={{ color: "var(--ink-muted)" }}
                                  />
                                  <span
                                    className="px-1.5 py-0.5 rounded-[4px] font-medium"
                                    style={{
                                      background: "var(--safe-tint)",
                                      color: "var(--safe)",
                                    }}
                                    data-diff="added"
                                  >
                                    {dstParts.filename}
                                  </span>
                                </>
                              ) : (
                                <>
                                  <span data-diff="unchanged">{dstParts.filename}</span>
                                  <span
                                    className="font-sans text-[12px] px-1.5 py-0.5 rounded-[4px]"
                                    style={{
                                      background: "var(--bg-panel)",
                                      color: "var(--ink-muted)",
                                    }}
                                  >
                                    이름 그대로
                                  </span>
                                </>
                              )}
                            </div>
                          </div>

                          {hasTags && (
                            <div
                              className="flex flex-wrap items-center gap-1.5 pt-1"
                              data-testid="diff-finder-tags"
                            >
                              {action.existing_tags && action.existing_tags.length > 0 && (
                                <>
                                  {action.existing_tags.map((tag) => (
                                    <span
                                      key={`old-${tag}`}
                                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[12px]"
                                      style={{
                                        background: "var(--bg-subtle)",
                                        color: "var(--ink-secondary)",
                                      }}
                                    >
                                      <Tag size={11} />
                                      {tag}
                                    </span>
                                  ))}
                                  <ArrowRight size={13} style={{ color: "var(--ink-muted)" }} />
                                </>
                              )}
                              {action.finder_tags.map((tag) => (
                                <span
                                  key={`new-${tag}`}
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                                  style={{
                                    background: "var(--safe-tint)",
                                    color: "var(--safe)",
                                  }}
                                >
                                  <Tag size={11} />
                                  +{tag}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      );
                    })
                  )}
                </div>
              </div>

              {/* Progressive Policy Prechecks: 40px collapsed bar when all pass, auto-expanded on any failure or DENY */}
              <div
                className="rounded-[10px] border overflow-hidden"
                style={{
                  background: "var(--bg-panel)",
                  borderColor: allPrechecksPassed
                    ? "var(--safe-border)"
                    : isDenied
                      ? "var(--blocked-border)"
                      : "var(--pending-border)",
                }}
                data-testid="prechecks-panel"
              >
                {allPrechecksPassed ? (
                  <button
                    type="button"
                    aria-expanded={prechecksExpanded}
                    onClick={() => setPrechecksExpanded((prev) => !prev)}
                    className="w-full min-h-[40px] px-4 py-2 flex items-center justify-between gap-2 text-left transition-colors"
                    style={{
                      background: "var(--safe-tint)",
                      color: "var(--safe)",
                    }}
                    data-testid="prechecks-toggle"
                  >
                    <div className="flex items-center gap-2 text-[13px] font-medium">
                      <CheckCircle2 size={15} className="shrink-0" />
                      <span className="tnum">
                        안전 확인됨
                        {devMode ? ` (${passedPrecheckCount}/${prechecks.length})` : ""} ·{" "}
                        {prechecksExpanded ? "접기" : "자세히"}
                      </span>
                    </div>
                    {prechecksExpanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                  </button>
                ) : (
                  <div
                    className="min-h-[40px] px-4 py-2 flex items-center justify-between gap-2"
                    style={{
                      background: isDenied ? "var(--blocked-tint)" : "var(--pending-tint)",
                      color: isDenied ? "var(--blocked)" : "var(--pending)",
                    }}
                    data-testid="prechecks-alert-header"
                  >
                    <div className="flex items-center gap-2 text-[13px] font-semibold">
                      {isDenied ? (
                        <XCircle size={15} className="shrink-0" />
                      ) : (
                        <AlertTriangle size={15} className="shrink-0" />
                      )}
                      <span className="tnum">
                        {prechecks.length > 0
                          ? `안전 확인 ${passedPrecheckCount}/${prechecks.length} 통과 · 확인이 필요해요`
                          : "안전 확인을 준비하고 있어요"}
                      </span>
                    </div>
                  </div>
                )}

                {showPrecheckList && prechecks.length > 0 && (
                  <ul
                    className="p-3 space-y-1.5 border-t"
                    style={{ borderColor: "var(--border-hairline)" }}
                    data-testid="prechecks-list"
                  >
                    {prechecks.map((chk) => {
                      const isPiiAmber = !chk.passed && chk.check_id === "NO_PII_RISK";
                      const isHardBlock = !chk.passed && !isPiiAmber;
                      const rowStyle = chk.passed
                        ? {
                            background: "var(--safe-tint)",
                            color: "var(--safe)",
                          }
                        : isPiiAmber
                          ? {
                              background: "var(--pending-tint)",
                              color: "var(--pending)",
                            }
                          : {
                              background: "var(--blocked-tint)",
                              color: "var(--blocked)",
                            };

                      return (
                        <li
                          key={chk.check_id}
                          className="flex items-center justify-between gap-3 px-3 py-2 rounded-[6px] text-[13px]"
                          style={rowStyle}
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            {chk.passed ? (
                              <CheckCircle2 size={14} className="shrink-0" />
                            ) : isPiiAmber ? (
                              <AlertTriangle size={14} className="shrink-0" />
                            ) : (
                              <XCircle size={14} className="shrink-0" />
                            )}
                            <span className="font-medium shrink-0">
                              {PRECHECK_LABELS[chk.check_id] ?? chk.check_id}
                            </span>
                            {devMode && (
                              <span
                                className="font-mono-tabular text-[11px] opacity-75 shrink-0"
                                data-testid={`precheck-id-${chk.check_id}`}
                              >
                                {chk.check_id}
                              </span>
                            )}
                            <span
                              className="truncate text-[12.5px]"
                              style={{ color: "var(--ink-primary)" }}
                            >
                              {chk.detail_ko}
                            </span>
                          </div>
                          <span className="font-mono-tabular text-[12px] shrink-0">
                            {chk.passed
                              ? "통과"
                              : isPiiAmber
                                ? "따로 확인"
                                : isHardBlock
                                  ? "차단"
                                  : "확인 필요"}
                          </span>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>

              {/* Inline Edit + Memory Scope Drawer (E) */}
              {editAction && (
                <div
                  ref={drawerRef}
                  className="rounded-[10px] border p-4 space-y-4"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--accent-border)",
                  }}
                  data-testid="inline-edit-drawer"
                >
                  <div className="flex items-center justify-between">
                    <h3 className="text-[14px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                      직접 수정하기 · {truncateMiddle(getBasename(editAction.source_path), 44)}
                    </h3>
                    <button
                      type="button"
                      onClick={() => setEditAction(null)}
                      className="text-[12px] px-2 py-1 rounded-[4px] hover:bg-[var(--bg-hover)]"
                      style={{ color: "var(--ink-secondary)" }}
                    >
                      닫기 <kbd className="kbd-cap ml-1">Esc</kbd>
                    </button>
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <label className="block space-y-1">
                      <span className="text-[12.5px] font-medium" style={{ color: "var(--ink-secondary)" }}>
                        옮길 폴더
                      </span>
                      <select
                        value={editDestRoot}
                        onChange={(e) => setEditDestRoot(e.target.value as CanonicalDestId | "")}
                        className="w-full px-3 py-2 rounded-[6px] border text-[13px]"
                        style={{
                          background: "var(--bg-canvas)",
                          borderColor: "var(--border-strong)",
                          color: "var(--ink-primary)",
                        }}
                        data-testid="edit-dest-root-select"
                      >
                        <option value="">현재 폴더 유지</option>
                        {missingEditRoot && <option disabled value={editDestRoot}>폴더를 다시 선택해 주세요</option>}
                        {(Object.keys(CANONICAL_DEST_META) as CanonicalDestId[]).filter(id => destinations[id]).map((id) => (
                          <option key={id} value={id}>
                            {CANONICAL_DEST_META[id].labelKo} ({destinations[id]})
                          </option>
                        ))}
                      </select>
                    </label>

                    <label className="block space-y-1">
                      <span className="text-[12.5px] font-medium" style={{ color: "var(--ink-secondary)" }}>
                        하위 폴더 (선택)
                      </span>
                      <input
                        type="text"
                        value={editSubpath}
                        disabled={!editDestRoot}
                        onChange={(e) => setEditSubpath(e.target.value)}
                        placeholder="예: DAS6035"
                        className="w-full px-3 py-2 rounded-[6px] border text-[13px] font-mono-tabular disabled:opacity-50"
                        style={{
                          background: "var(--bg-canvas)",
                          borderColor: "var(--border-strong)",
                          color: "var(--ink-primary)",
                        }}
                      />
                    </label>

                    <div className="block space-y-1">
                      <label
                        htmlFor="dahri-edit-filename-stem"
                        className="block text-[12.5px] font-medium"
                        style={{ color: "var(--ink-secondary)" }}
                      >
                        새 파일 이름
                      </label>
                      <div
                        className="flex items-stretch rounded-[6px] border overflow-hidden focus-within:ring-2 focus-within:ring-[var(--accent)]"
                        style={{
                          background: "var(--bg-canvas)",
                          borderColor:
                            editStem.trim().length === 0
                              ? "var(--blocked)"
                              : "var(--border-strong)",
                        }}
                      >
                        <input
                          id="dahri-edit-filename-stem"
                          type="text"
                          value={editStem}
                          onChange={(e) => setEditStem(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" && !e.nativeEvent.isComposing && editStem.trim().length > 0 && !isBusy) {
                              e.preventDefault();
                              void handleApplyEdit();
                            }
                          }}
                          className="flex-1 min-w-0 px-3 py-2 bg-transparent text-[13px] font-mono-tabular outline-none"
                          style={{ color: "var(--ink-primary)" }}
                          data-testid="edit-filename-stem-input"
                        />
                        {editExt && (
                          <span
                            className="inline-flex items-center px-2.5 border-l font-mono-tabular text-[12.5px] select-none shrink-0"
                            style={{
                              background: "var(--bg-subtle)",
                              borderColor: "var(--border-hairline)",
                              color: "var(--ink-muted)",
                            }}
                            aria-label="유지되는 확장자"
                            data-testid="edit-filename-ext-suffix"
                          >
                            {editExt}
                          </span>
                        )}
                      </div>
                      {editStem.trim().length === 0 ? (
                        <p
                          className="text-[12px]"
                          style={{ color: "var(--blocked)" }}
                          data-testid="edit-filename-error"
                        >
                          파일 이름은 비워 둘 수 없어요.
                        </p>
                      ) : (
                        <p
                          className="text-[12px]"
                          style={{ color: "var(--ink-muted)" }}
                          data-testid="edit-filename-helper"
                        >
                          {editExt
                            ? `폴더는 그대로 두고 이름만 바꿀 수 있어요. 확장자(${editExt})는 그대로 유지돼요.`
                            : "폴더는 그대로 두고 이름만 바꿀 수 있어요."}
                        </p>
                      )}
                    </div>

                    <label className="block space-y-1">
                      <span className="text-[12.5px] font-medium" style={{ color: "var(--ink-secondary)" }}>
                        Finder 태그 (쉼표로 구분)
                      </span>
                      <input
                        type="text"
                        value={editTagsText}
                        onChange={(e) => setEditTagsText(e.target.value)}
                        placeholder="예: DAS6035, 강의노트"
                        className="w-full px-3 py-2 rounded-[6px] border text-[13px]"
                        style={{
                          background: "var(--bg-canvas)",
                          borderColor: "var(--border-strong)",
                          color: "var(--ink-primary)",
                        }}
                      />
                    </label>
                  </div>

                  {/* Scope Selector */}
                  <div className="space-y-1.5">
                    <span className="text-[12.5px] font-medium" style={{ color: "var(--ink-secondary)" }}>
                      다음에도 이렇게 정리할까요?
                    </span>
                    <div
                      className="grid grid-cols-3 gap-2"
                      role="radiogroup"
                      aria-label="정리 방식 기억 범위"
                    >
                      {SCOPE_OPTIONS.map((opt) => {
                        const selected = memoryScope === opt.id;
                        return (
                          <button
                            key={opt.id}
                            type="button"
                            role="radio"
                            aria-checked={selected}
                            onClick={() => setMemoryScope(opt.id)}
                            className="p-2.5 rounded-[6px] border text-left transition-colors"
                            style={{
                              background: selected ? "var(--accent-tint)" : "var(--bg-canvas)",
                              borderColor: selected ? "var(--accent)" : "var(--border-hairline)",
                            }}
                          >
                            <div
                              className="text-[13px] font-semibold"
                              style={{ color: selected ? "var(--accent)" : "var(--ink-primary)" }}
                            >
                              {opt.label}
                            </div>
                            <div className="text-[12px] mt-0.5" style={{ color: "var(--ink-muted)" }}>
                              {opt.hint}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setEditAction(null)}
                      className="px-3.5 py-2 rounded-[6px] border text-[13px] font-medium"
                      style={{
                        background: "var(--bg-panel)",
                        borderColor: "var(--border-strong)",
                        color: "var(--ink-primary)",
                      }}
                    >
                      닫기
                    </button>
                    <button
                      type="button"
                      disabled={isBusy || missingEditRoot || editStem.trim().length === 0}
                      onClick={() => void handleApplyEdit()}
                      className="px-4 py-2 rounded-[6px] text-[13px] font-medium disabled:opacity-45 disabled:cursor-not-allowed"
                      style={{
                        background: "var(--accent)",
                        color: "var(--accent-ink)",
                      }}
                      data-testid="apply-edit-button"
                    >
                      수정 내용 적용하기
                    </button>
                  </div>
                </div>
              )}

              {/* L3 Second-factor Confirmation */}
              {needsSecondFactor && !isDenied && (
                <label
                  className="flex items-center gap-2.5 p-3 rounded-[8px] border cursor-pointer text-[13px]"
                  style={{
                    background: "var(--pending-tint)",
                    borderColor: "var(--pending-border)",
                    color: "var(--ink-primary)",
                  }}
                >
                  <input
                    type="checkbox"
                    checked={secondFactorChecked}
                    onChange={(e) => setSecondFactorChecked(e.target.checked)}
                    className="w-4 h-4 accent-[var(--accent)]"
                  />
                  <span>
                    옮길 위치와 되돌릴 수 있는지 직접 확인했어요.
                  </span>
                </label>
              )}

              {/* DevMode-only collapsed-by-default rationale & OCR disclosure */}
              {devMode &&
                (selectedItem.plan.actions.some((a) => Boolean(a.evidence_summary)) ||
                  Boolean(primaryFileMeta?.safe_excerpt) ||
                  Boolean(primaryFileMeta?.contains_pii)) && (
                  <details
                    key={`rationale-${selectedItem.plan_id}`}
                    data-testid="rationale-disclosure"
                    className="rounded-[10px] border"
                    style={{
                      background: "var(--bg-panel)",
                      borderColor: "var(--border-hairline)",
                    }}
                  >
                    <summary className="px-4 py-2.5 text-[12.5px] font-medium cursor-pointer select-none text-[var(--ink-secondary)]">
                      판단 근거 보기
                    </summary>
                    <div
                      className="px-4 pb-3.5 pt-2.5 border-t space-y-2.5 text-[12.5px]"
                      style={{
                        borderColor: "var(--border-hairline)",
                        color: "var(--ink-secondary)",
                      }}
                    >
                      {selectedItem.plan.actions
                        .filter((a) => Boolean(a.evidence_summary))
                        .map((a) => (
                          <p key={`ev-${a.action_id}`} data-testid="dev-evidence-summary">
                            <strong style={{ color: "var(--ink-primary)" }}>추천 이유:</strong>{" "}
                            {a.evidence_summary}
                          </p>
                        ))}
                      {primaryFileMeta?.contains_pii ? (
                        <p>개인정보가 있어 본문 내용은 가렸어요.</p>
                      ) : primaryFileMeta?.safe_excerpt ? (
                        <div className="space-y-1">
                          <span
                            className="block text-[11.5px] font-medium"
                            style={{ color: "var(--ink-muted)" }}
                          >
                            사진에서 읽은 글자 · 본문 요약
                          </span>
                          <p
                            className="leading-relaxed whitespace-pre-wrap break-words"
                            data-testid="preview-safe-excerpt"
                          >
                            {primaryFileMeta.safe_excerpt}
                          </p>
                        </div>
                      ) : null}
                    </div>
                  </details>
                )}

              {/* Tier-2 Collapsible Forensic Technical Details */}
              <DevDetails
                testId="technical-details-disclosure"
                summary="개발자 정보 보기"
                className="rounded-[10px] border"
                style={{
                  background: "var(--bg-panel)",
                  borderColor: "var(--border-hairline)",
                }}
                summaryClassName="px-4 py-2.5 text-[12.5px] font-medium cursor-pointer select-none text-[var(--ink-secondary)]"
              >
                <dl
                  className="px-4 pb-3.5 pt-2 border-t grid grid-cols-2 sm:grid-cols-3 gap-x-4 gap-y-2 text-[12px] font-mono-tabular"
                  style={{ borderColor: "var(--border-hairline)" }}
                >
                  <div>
                    <dt style={{ color: "var(--ink-muted)" }}>plan_id</dt>
                    <dd className="break-all" style={{ color: "var(--ink-primary)" }}>
                      {selectedItem.plan_id}
                    </dd>
                  </div>
                  <div>
                    <dt style={{ color: "var(--ink-muted)" }}>batch_id</dt>
                    <dd className="break-all" style={{ color: "var(--ink-primary)" }}>
                      {selectedItem.batch_id}
                    </dd>
                  </div>
                  <div>
                    <dt style={{ color: "var(--ink-muted)" }}>routing_pattern</dt>
                    <dd style={{ color: "var(--ink-primary)" }}>
                      {selectedItem.plan.routing_pattern}
                    </dd>
                  </div>
                  <div>
                    <dt style={{ color: "var(--ink-muted)" }}>effective_autonomy_tier</dt>
                    <dd style={{ color: "var(--ink-primary)" }}>
                      {selectedItem.verdict.effective_autonomy_tier}
                    </dd>
                  </div>
                  {primaryAction && (
                    <div>
                      <dt style={{ color: "var(--ink-muted)" }}>expected_inode</dt>
                      <dd style={{ color: "var(--ink-primary)" }}>
                        {primaryAction.expected_inode}
                      </dd>
                    </div>
                  )}
                  {primaryAction?.rule_match_id && (
                    <div>
                      <dt style={{ color: "var(--ink-muted)" }}>rule_match_id</dt>
                      <dd style={{ color: "var(--ink-primary)" }}>
                        {primaryAction.rule_match_id}
                      </dd>
                    </div>
                  )}
                </dl>
              </DevDetails>
            </div>

            {/* Mutually Exclusive Sticky Footer: Bulk Action Bar OR Single-Item Action Footer */}
            {isBulkActive ? (
              <footer
                className="px-6 py-3 border-t flex flex-wrap items-center justify-between gap-3 shrink-0"
                style={{
                  background: "var(--accent-tint)",
                  borderColor: "var(--accent-border)",
                }}
                data-testid="bulk-action-bar"
              >
                <div className="flex flex-wrap items-center gap-2.5">
                  <span
                    className="text-[13.5px] font-semibold tnum"
                    style={{ color: "var(--accent)" }}
                  >
                    {bulkSelectedIds.size}개 선택됨
                  </span>
                  <span className="text-[12.5px] tnum" style={{ color: "var(--ink-secondary)" }}>
                    바로 정리 가능 {bulk.count}개
                    {bulk.needsReview && " · 위치를 다시 확인하거나 해당 항목의 선택을 해제해 주세요."}
                    {bulkSelectedIds.size > MAX_BULK_ITEMS
                      ? ` · 한 번에 최대 ${MAX_BULK_ITEMS}개`
                      : ""}
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={bulkSubmitting || editingOpen || !bulk.count || bulk.needsReview}
                    onClick={() => void handleBulkDecide("approve")}
                    className="inline-flex items-center gap-2 px-4 py-2 rounded-[6px] text-[13px] font-medium disabled:opacity-45"
                    style={{
                      background: "var(--accent)",
                      color: "var(--accent-ink)",
                    }}
                    data-testid="bulk-approve-button"
                  >
                    <Check size={14} strokeWidth={2} />
                    <span>{bulkSubmitting ? "정리하는 중…" : "한 번에 정리하기"}</span>
                  </button>

                  <button
                    type="button"
                    disabled={bulkSubmitting}
                    onClick={() => void handleBulkDecide("reject")}
                    className="inline-flex items-center gap-2 px-3.5 py-2 rounded-[6px] border text-[13px] font-medium disabled:opacity-45"
                    style={{
                      background: "var(--blocked-tint)",
                      borderColor: "var(--blocked-border)",
                      color: "var(--blocked)",
                    }}
                    data-testid="bulk-reject-button"
                  >
                    <XCircle size={14} />
                    <span>건너뛰기</span>
                  </button>

                  <button
                    type="button"
                    disabled={bulkSubmitting}
                    onClick={() => {
                      setBulkSelectedIds(new Set());
                      lastCheckedIndexRef.current = null;
                    }}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-[6px] border text-[12.5px] font-medium"
                    style={{
                      background: "var(--bg-panel)",
                      borderColor: "var(--border-strong)",
                      color: "var(--ink-primary)",
                    }}
                    data-testid="bulk-clear-button"
                  >
                    <span>선택 풀기</span>
                    <kbd className="kbd-cap">Esc</kbd>
                  </button>
                </div>
              </footer>
            ) : (
              <footer
                className="px-6 py-3 border-t flex flex-wrap items-center justify-between gap-3 shrink-0"
                style={{
                  background: "var(--bg-panel)",
                  borderColor: "var(--border-hairline)",
                }}
                data-testid="single-action-footer"
              >
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={!canApprove}
                    onClick={() => void handleApprove()}
                    className="inline-flex items-center gap-2 px-4 py-2 rounded-[6px] text-[13.5px] font-medium transition-opacity disabled:opacity-45 disabled:cursor-not-allowed"
                    style={{
                      background: "var(--accent)",
                      color: "var(--accent-ink)",
                    }}
                    data-testid="approve-button"
                  >
                    <Check size={15} strokeWidth={2} />
                    <span>{isBusy ? "정리하는 중…" : "정리하기"}</span>
                    <kbd className="kbd-cap kbd-cap-accent">A</kbd>
                  </button>

                  <button
                    type="button"
                    disabled={isDenied || isBusy}
                    onClick={() => editingOpen ? setEditAction(null) : primaryAction && openEdit(primaryAction)}
                    className="inline-flex items-center gap-2 px-3.5 py-2 rounded-[6px] border text-[13px] font-medium disabled:opacity-45"
                    style={{
                      background: editingOpen ? "var(--accent-tint)" : "var(--bg-panel)",
                      borderColor: editingOpen ? "var(--accent)" : "var(--border-strong)",
                      color: editingOpen ? "var(--accent)" : "var(--ink-primary)",
                    }}
                    data-testid="edit-button"
                  >
                    <Edit3 size={14} />
                    <span>수정하기</span>
                    <kbd className="kbd-cap">E</kbd>
                  </button>

                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleReject()}
                    className="inline-flex items-center gap-2 px-3.5 py-2 rounded-[6px] border text-[13px] font-medium disabled:opacity-45"
                    style={{
                      background: "var(--blocked-tint)",
                      borderColor: "var(--blocked-border)",
                      color: "var(--blocked)",
                    }}
                    data-testid="reject-button"
                  >
                    <XCircle size={14} />
                    <span>건너뛰기</span>
                    <kbd className="kbd-cap">R</kbd>
                  </button>
                </div>

                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => void handleReplan()}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium disabled:opacity-45"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-hairline)",
                    color: "var(--ink-secondary)",
                  }}
                >
                  <RefreshCw size={13} />
                  <span>다시 추천받기</span>
                </button>
              </footer>
            )}
          </>
        )}
      </section>

      {/* Zero-Fetch Safe Full-Size Preview Lightbox */}
      {lightboxOpen && canFetchPreviewImage && primaryFileMeta?.preview_url && (
        <StewardDialog
          ariaLabel={`${primaryFileMeta.basename_nfc} 크게 보기`}
          onClose={() => setLightboxOpen(false)}
          size="custom"
          testId="preview-lightbox"
          backdropTestId="preview-lightbox-backdrop"
          backdropClassName="fixed inset-0 z-50 flex items-center justify-center p-6 steward-dialog-backdrop"
          dialogClassName="relative max-w-[92vw] max-h-[90vh] flex flex-col border overflow-hidden"
          dialogStyle={{ borderColor: "var(--border-strong)" }}
        >
            <header
              className="flex items-center justify-between gap-4 px-4 py-2.5 border-b"
              style={{
                background: "var(--bg-shell)",
                borderColor: "var(--border-hairline)",
              }}
            >
              <div className="min-w-0 flex items-center gap-2">
                <span
                  className="text-[13px] font-semibold truncate"
                  style={{ color: "var(--ink-primary)" }}
                >
                  {primaryFileMeta.basename_nfc}
                </span>
                <span
                  className="text-[12px] font-mono-tabular shrink-0"
                  style={{ color: "var(--ink-muted)" }}
                >
                  {formatFileSize(primaryFileMeta.size_bytes)}
                </span>
              </div>
              <button
                data-initial-focus
                type="button"
                onClick={() => setLightboxOpen(false)}
                aria-label="미리보기 닫기"
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium hover:bg-[var(--bg-hover)]"
                style={{
                  background: "var(--bg-panel)",
                  borderColor: "var(--border-strong)",
                  color: "var(--ink-primary)",
                }}
                data-testid="preview-lightbox-close"
              >
                <X size={13} aria-hidden="true" />
                <span>닫기</span>
                <kbd className="kbd-cap ml-0.5">Esc</kbd>
              </button>
            </header>
            <div
              className="p-4 flex items-center justify-center overflow-auto"
              style={{ background: "var(--bg-canvas)" }}
            >
              {lightboxImgError ? (
                <div
                  className="py-12 px-8 flex flex-col items-center gap-2 text-[13px]"
                  style={{ color: "var(--ink-muted)" }}
                  data-testid="preview-lightbox-error"
                >
                  <ImageOff size={24} strokeWidth={1.5} />
                  <span>원본 미리보기를 불러오지 못했어요</span>
                </div>
              ) : (
                <img
                  src={toFullPreviewUrl(primaryFileMeta.preview_url)}
                  alt={primaryFileMeta.basename_nfc}
                  onError={() => setLightboxImgError(true)}
                  className="max-w-[86vw] max-h-[78vh] object-contain rounded-[6px]"
                  data-testid="preview-lightbox-image"
                />
              )}
            </div>
        </StewardDialog>
      )}
    </div>
  );
}
