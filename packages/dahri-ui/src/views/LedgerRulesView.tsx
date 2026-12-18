import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Fingerprint,
  FlaskConical,
  FolderLock,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  Undo2,
  X,
} from "lucide-react";
import { GovernanceScopePanel } from "../components/GovernanceScopePanel";
import { RulesGraduationPanel } from "../components/RulesGraduationPanel";
import { DahriApiError, dahriApi } from "../lib/apiClient";
import { DevDetails, useDevMode } from "../lib/devMode";
import {
  APPROVED_BY_KO,
  BATCH_STATUS_KO,
  TRIGGER_KIND_KO,
  formatApiErrorKo,
} from "../lib/errorEmpathy";
import { formatLedgerBytes as formatBytes } from "../lib/format";
import type {
  BatchUndoResult,
  FileOpKind,
  GovernanceResponse,
  LedgerBatchSummary,
  LedgerEntry,
  LedgerTimelineCategory,
  LedgerTimelineItem,
} from "../lib/types";

export type LedgerFocusTab = "all" | "history" | "rules" | "governance";
export type LedgerCategoryFilter = "all" | LedgerTimelineCategory;
export type LedgerStatusFilter =
  | "executed"
  | "verified"
  | "rolled_back"
  | "needs_review"
  | "all";

export interface LedgerRulesViewProps {
  batches: LedgerBatchSummary[];
  loading: boolean;
  onRefresh: () => Promise<void>;
  onNotify: (
    message: string,
    tone?: "safe" | "pending" | "blocked",
    action?: { label: string; onClick: () => void },
  ) => void;
  rulesPanelSlot?: ReactNode;
  initialTab?: LedgerFocusTab;
  focusBatchId?: string | null;
  governance?: GovernanceResponse | null;
  onGovernanceChange?: () => Promise<void>;
  onJumpToStorageAudit?: () => void;
}

const EXECUTED_STATUSES = new Set([
  "VERIFIED",
  "ROLLED_BACK",
  "NEEDS_REVIEW",
  "FAILED",
  "EXECUTED",
  "succeeded",
  "applied",
  "partial_failure",
  "attention",
  "skipped",
  "failed",
  "rejected",
  "rolled_back",
  "restored",
]);

const TIMELINE_STATUS_LABELS: Record<string, string> = {
  ...BATCH_STATUS_KO,
  succeeded: "정리 완료",
  applied: "적용 완료",
  partial_failure: "일부 실패",
  attention: "확인 필요",
  skipped: "건너뜀",
  failed: "실행 실패",
  rejected: "건너뜀",
  rolled_back: "되돌림",
  restored: "복원 완료",
};

const CATEGORY_LABELS_KO: Record<LedgerTimelineCategory, string> = {
  files: "파일",
  cache_build: "캐시·빌드",
  apps: "앱",
  system: "시스템",
  dev_tools: "개발 도구",
};

const OP_LABEL_KO: Record<FileOpKind, string> = {
  write_tags: "태그만 붙이기",
  rename: "이름만 다듬기",
  move_rename: "폴더로 옮기고 이름 다듬기",
  tag_and_move_rename: "태그 · 이동",
  quarantine_move: "안전 비우기",
};

function isExecutedTimelineStatus(status: string): boolean {
  return EXECUTED_STATUSES.has(status);
}

function isVerifiedTimelineStatus(status: string): boolean {
  return (
    status === "VERIFIED" ||
    status === "succeeded" ||
    status === "applied" ||
    status === "EXECUTED"
  );
}

function isRolledBackTimelineStatus(status: string): boolean {
  return status === "ROLLED_BACK" || status === "rolled_back" || status === "restored";
}

function isNeedsReviewTimelineStatus(status: string): boolean {
  return (
    status === "NEEDS_REVIEW" ||
    status === "FAILED" ||
    status === "failed" ||
    status === "partial_failure" ||
    status === "attention" ||
    status === "rejected"
  );
}

function getBatchStatusBadge(status: string) {
  const label = TIMELINE_STATUS_LABELS[status] ?? status;
  switch (status) {
    case "VERIFIED":
    case "succeeded":
    case "applied":
      return {
        label,
        bg: "var(--safe-tint)",
        color: "var(--safe)",
      };
    case "ROLLED_BACK":
    case "rolled_back":
    case "restored":
      return {
        label,
        bg: "var(--shield-tint)",
        color: "var(--shield)",
      };
    case "NEEDS_REVIEW":
    case "AWAITING_APPROVAL":
    case "AWAITING_ANSWER":
    case "AUTO_READY":
    case "attention":
    case "partial_failure":
      return {
        label,
        bg: "var(--pending-tint)",
        color: "var(--pending)",
      };
    case "REJECTED":
    case "skipped":
    case "rejected":
      return {
        label,
        bg: "var(--bg-subtle)",
        color: "var(--ink-secondary)",
      };
    case "STAGED":
    case "COMMITTING":
    case "UNDOING":
      return {
        label,
        bg: "var(--accent-tint)",
        color: "var(--accent)",
      };
    default:
      return {
        label,
        bg: "var(--blocked-tint)",
        color: "var(--blocked)",
      };
  }
}

function getReversibilityBadge(item: LedgerTimelineItem): {
  label: string;
  bg: string;
  color: string;
} | null {
  if (isRolledBackTimelineStatus(item.status) || item.status === "skipped" || item.status === "attention") {
    return null;
  }
  switch (item.reversibility) {
    case "undoable":
      return {
        label: item.can_undo ? "원래대로 되돌리기 가능" : "되돌리기 제한됨",
        bg: item.can_undo ? "var(--safe-tint)" : "var(--bg-subtle)",
        color: item.can_undo ? "var(--safe)" : "var(--ink-secondary)",
      };
    case "finder_trash":
      return {
        label: "Finder 휴지통으로 옮김",
        bg: "var(--shield-tint)",
        color: "var(--shield)",
      };
    case "irreversible":
      return {
        label: "삭제 완료",
        bg: "var(--bg-subtle)",
        color: "var(--ink-secondary)",
      };
    case "none":
    default: {
      const advisory =
        item.outcome === "attention" ||
        item.outcome === "unchanged" ||
        item.outcome === "handoff";
      return {
        label: advisory ? "안내 완료" : "적용 완료",
        bg: "var(--bg-subtle)",
        color: "var(--ink-secondary)",
      };
    }
  }
}

function extractFilename(pathStr: string): string {
  const trimmed = pathStr.replace(/\/+$/, "");
  const parts = trimmed.split("/");
  return parts[parts.length - 1] || pathStr;
}

function getBatchHeadline(batch: LedgerBatchSummary): string {
  if (batch.summary_title && batch.summary_title.trim().length > 0) {
    return batch.summary_title.trim();
  }
  if (batch.entries.length > 0) {
    const first = batch.entries[0];
    const name = extractFilename(first.pre_path);
    const verb = OP_LABEL_KO[first.op_kind] ?? "파일 정리";
    return batch.entries.length === 1
      ? `${name} ${verb}`
      : `${name} 외 ${batch.entries.length - 1}건 ${verb}`;
  }
  return `정리 내역 ${batch.batch_id}`;
}

function formatTabularTimestamp(iso?: string | null): {
  display: string;
  full: string;
} | null {
  if (!iso) return null;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return { display: iso, full: iso };
  }
  const pad = (n: number) => String(n).padStart(2, "0");
  const mm = pad(parsed.getMonth() + 1);
  const dd = pad(parsed.getDate());
  const hh = pad(parsed.getHours());
  const min = pad(parsed.getMinutes());
  const full = `${parsed.getFullYear()}-${mm}-${dd} ${hh}:${min}:${pad(parsed.getSeconds())}`;

  const diffMs = Date.now() - parsed.getTime();
  if (diffMs >= 0 && diffMs < 60_000) {
    return { display: `방금 전 · ${hh}:${min}`, full };
  }
  if (diffMs >= 60_000 && diffMs < 3_600_000) {
    const mins = Math.floor(diffMs / 60_000);
    return { display: `${mins}분 전 · ${hh}:${min}`, full };
  }
  if (diffMs >= 3_600_000 && diffMs < 86_400_000) {
    const hours = Math.floor(diffMs / 3_600_000);
    return { display: `${hours}시간 전 · ${hh}:${min}`, full };
  }
  return { display: `${mm}/${dd} ${hh}:${min}`, full };
}

function splitPathDiff(prePath: string, postPath: string): {
  same: boolean;
  commonPrefix: string;
  preTail: string;
  postTail: string;
} {
  if (prePath === postPath) {
    return { same: true, commonPrefix: prePath, preTail: "", postTail: "" };
  }
  const preParts = prePath.split("/");
  const postParts = postPath.split("/");
  let i = 0;
  const limit = Math.min(preParts.length, postParts.length);
  while (i < limit && preParts[i] === postParts[i]) {
    i += 1;
  }
  const prefix = i > 0 ? `${preParts.slice(0, i).join("/")}/` : "";
  return {
    same: false,
    commonPrefix: prefix,
    preTail: preParts.slice(i).join("/"),
    postTail: postParts.slice(i).join("/"),
  };
}

function batchToTimelineItem(batch: LedgerBatchSummary): LedgerTimelineItem {
  const isPurged = batch.purged_at != null && batch.purged_at !== "";
  const canUndo =
    batch.status === "VERIFIED" &&
    !isPurged &&
    batch.can_undo !== false &&
    (batch.can_undo === true || batch.entries.some((e) => e.can_undo));
  const quarantineEntry = batch.entries.find((e) => e.op_kind === "quarantine_move");
  const quarantinePath = batch.quarantine_path ?? quarantineEntry?.post_path ?? null;
  const targetPaths = batch.entries.map((e) => e.pre_path).filter(Boolean);
  const trashPaths = quarantinePath ? [quarantinePath] : [];
  const bytesReclaimed = 0;
  const sortTs = batch.rolled_back_at ?? batch.committed_at ?? batch.created_at ?? "";
  return {
    id: `batch:${batch.batch_id}`,
    source: "action_batches",
    category: quarantineEntry ? "cache_build" : "files",
    title_ko: getBatchHeadline(batch),
    status: batch.status,
    domain: null,
    batch_id: batch.batch_id,
    plan_id: batch.plan_id ?? null,
    run_id: batch.run_id ?? null,
    recipe_id: null,
    care_item_id: null,
    trigger_kind: batch.trigger_kind ?? null,
    autonomy_tier: null,
    approved_by: batch.approved_by ?? null,
    outcome: null,
    reversibility: quarantineEntry ? "finder_trash" : "undoable",
    can_undo: canUndo,
    undo_block_reason:
      batch.undo_block_reason ??
      (isPurged ? "복원 대기함을 비워 되돌릴 수 없어요." : null),
    purged_at: batch.purged_at ?? null,
    bytes_reclaimed: bytesReclaimed,
    item_count: batch.entries.length || batch.planned_action_count || 0,
    target_paths: targetPaths,
    trash_paths: trashPaths,
    is_sandbox: Boolean(batch.is_sandbox),
    created_at: batch.created_at ?? "",
    completed_at: batch.committed_at ?? null,
    rolled_back_at: batch.rolled_back_at ?? null,
    sort_timestamp: sortTs,
    entries: batch.entries,
    detail_ko: null,
  };
}

function matchesTimelineSearch(item: LedgerTimelineItem, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  if (item.id.toLowerCase().includes(q)) return true;
  if (item.title_ko.toLowerCase().includes(q)) return true;
  if (item.detail_ko && item.detail_ko.toLowerCase().includes(q)) return true;
  if (item.batch_id && item.batch_id.toLowerCase().includes(q)) return true;
  if (item.plan_id && item.plan_id.toLowerCase().includes(q)) return true;
  if (item.recipe_id && item.recipe_id.toLowerCase().includes(q)) return true;
  if ((item.target_paths ?? []).some((p) => p.toLowerCase().includes(q))) return true;
  if ((item.trash_paths ?? []).some((p) => p.toLowerCase().includes(q))) return true;
  for (const entry of item.entries ?? []) {
    if (entry.pre_path.toLowerCase().includes(q)) return true;
    if (entry.intended_path.toLowerCase().includes(q)) return true;
    if (entry.post_path && entry.post_path.toLowerCase().includes(q)) return true;
    if ((entry.pre_tags ?? []).some((t) => t.toLowerCase().includes(q))) return true;
    if ((entry.post_tags ?? []).some((t) => t.toLowerCase().includes(q))) return true;
    if (entry.intended_tags.some((t) => t.toLowerCase().includes(q))) return true;
  }
  return false;
}

function EntryDiffDetail({
  entry,
  batchId,
  revealingId,
  onRevealEntry,
}: {
  entry: LedgerEntry;
  batchId: string;
  revealingId: string | null;
  onRevealEntry: (entryId: string) => void;
}) {
  const afterPath = entry.post_path ?? entry.intended_path;
  const preTags = entry.pre_tags ?? [];
  const postTags = entry.post_tags ?? [];
  const afterTags = postTags.length > 0 ? postTags : entry.intended_tags;
  const preTagSet = new Set(preTags);
  const afterTagSet = new Set(afterTags);
  const diff = splitPathDiff(entry.pre_path, afterPath);
  const stateBadge = getBatchStatusBadge(entry.state);
  const opLabel = OP_LABEL_KO[entry.op_kind] ?? entry.op_kind;
  const isRevealing = revealingId === entry.entry_id;

  return (
    <div
      className="py-3.5 first:pt-1 last:pb-1 space-y-2.5"
      data-testid={`ledger-entry-${entry.entry_id}`}
    >
      {/* Entry Top Line */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[13px] font-semibold" style={{ color: "var(--ink-primary)" }}>
            {extractFilename(entry.pre_path)}
          </span>
          <span
            className="px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
            style={{
              background: "var(--bg-subtle)",
              color: "var(--ink-secondary)",
            }}
          >
            {opLabel}
          </span>
          <span
            className="px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
            style={{
              background: stateBadge.bg,
              color: stateBadge.color,
            }}
            title={entry.state}
          >
            {stateBadge.label}
          </span>
        </div>

        <button
          type="button"
          disabled={isRevealing}
          onClick={() => onRevealEntry(entry.entry_id)}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium disabled:opacity-45"
          style={{
            background: "var(--bg-panel)",
            borderColor: "var(--border-strong)",
            color: "var(--ink-primary)",
          }}
          data-testid={`reveal-entry-${entry.entry_id}`}
        >
          <ExternalLink size={12} strokeWidth={1.7} aria-hidden="true" />
          <span>{isRevealing ? "여는 중…" : "Finder에서 보기"}</span>
        </button>
      </div>

      {/* Visual Before -> After Path & Tag Diff */}
      <div
        className="rounded-[8px] px-3.5 py-2.5 space-y-2 text-[12.5px]"
        style={{ background: "var(--bg-panel)" }}
        data-testid={`entry-diff-${entry.entry_id}`}
      >
        {/* Before Row */}
        <div className="grid grid-cols-1 sm:grid-cols-[64px_1fr] gap-1 sm:gap-2.5 items-start">
          <span className="text-[12px] font-semibold pt-0.5" style={{ color: "var(--ink-muted)" }}>
            원래 위치
          </span>
          <div className="space-y-1.5 min-w-0">
            <div className="font-mono-tabular break-all" style={{ color: "var(--ink-secondary)" }}>
              <span>{diff.commonPrefix}</span>
              {!diff.same && diff.preTail && (
                <span
                  className="px-1 py-0.5 rounded-[3px]"
                  style={{
                    background: "var(--blocked-tint)",
                    color: "var(--blocked)",
                  }}
                >
                  {diff.preTail}
                </span>
              )}
            </div>
            {preTags.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {preTags.map((tag) => {
                  const removed = !afterTagSet.has(tag);
                  return (
                    <span
                      key={`pre-${tag}`}
                      className="px-2 py-0.5 rounded-[4px] text-[12px]"
                      style={
                        removed
                          ? { background: "var(--blocked-tint)", color: "var(--blocked)" }
                          : { background: "var(--bg-subtle)", color: "var(--ink-secondary)" }
                      }
                    >
                      #{tag}
                    </span>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {/* After Row */}
        <div
          className="grid grid-cols-1 sm:grid-cols-[64px_1fr] gap-1 sm:gap-2.5 items-start pt-2 border-t"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          <span
            className="inline-flex items-center gap-1 text-[12px] font-semibold pt-0.5"
            style={{ color: "var(--safe)" }}
          >
            <ArrowRight size={12} aria-hidden="true" />
            <span>바뀐 위치</span>
          </span>
          <div className="space-y-1.5 min-w-0">
            <div className="font-mono-tabular break-all" style={{ color: "var(--ink-primary)" }}>
              {diff.same ? (
                <span>
                  {afterPath}{" "}
                  <span className="text-[12px] font-sans" style={{ color: "var(--ink-muted)" }}>
                    (현재 폴더 유지 · 태그만 붙이기)
                  </span>
                </span>
              ) : (
                <>
                  <span style={{ color: "var(--ink-secondary)" }}>{diff.commonPrefix}</span>
                  {diff.postTail && (
                    <span
                      className="px-1 py-0.5 rounded-[3px] font-medium"
                      style={{
                        background: "var(--safe-tint)",
                        color: "var(--safe)",
                      }}
                    >
                      {diff.postTail}
                    </span>
                  )}
                </>
              )}
            </div>
            {afterTags.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {afterTags.map((tag) => {
                  const added = !preTagSet.has(tag);
                  return (
                    <span
                      key={`post-${tag}`}
                      className="px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                      style={
                        added
                          ? { background: "var(--safe-tint)", color: "var(--safe)" }
                          : { background: "var(--bg-subtle)", color: "var(--ink-secondary)" }
                      }
                    >
                      {added ? `+ #${tag}` : `#${tag}`}
                    </span>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>

      {entry.undo_block_reason && (
        <div
          className="flex items-center gap-1.5 text-[12.5px] font-medium px-3 py-1.5 rounded-[6px]"
          style={{
            background: "var(--pending-tint)",
            color: "var(--pending)",
          }}
        >
          <AlertTriangle size={13} aria-hidden="true" />
          <span>되돌릴 수 없는 이유: {entry.undo_block_reason}</span>
        </div>
      )}

      {/* Collapsed 5-Element File Anchor Proof */}
      <DevDetails
        className="group rounded-[6px]"
        style={{ background: "var(--bg-panel)" }}
        testId={`anchor-proof-${entry.entry_id}`}
        summaryTestId={`anchor-proof-toggle-${entry.entry_id}`}
        summaryClassName="cursor-pointer select-none px-3 py-1.5 flex items-center gap-1.5 text-[12px] font-medium list-none [&::-webkit-details-marker]:hidden"
        summary={
          <span
            className="inline-flex items-center gap-1.5"
            style={{ color: "var(--ink-secondary)" }}
          >
            <ChevronRight
              size={13}
              className="transition-transform group-open:rotate-90 shrink-0"
              aria-hidden="true"
            />
            <Fingerprint size={13} strokeWidth={1.7} aria-hidden="true" />
            <span>개발자 정보 보기</span>
          </span>
        }
      >
        <dl
          className="px-3 pb-3 pt-1.5 grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1.5 font-mono-tabular text-[12px] border-t"
          style={{ borderColor: "var(--border-hairline)" }}
          data-testid={`anchor-proof-body-${entry.entry_id}`}
        >
          <div>
            <dt className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              batch_id / entry_id
            </dt>
            <dd className="break-all" style={{ color: "var(--ink-primary)" }}>
              {batchId} · {entry.entry_id}
            </dd>
          </div>
          <div>
            <dt className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              volume_uuid
            </dt>
            <dd className="break-all" style={{ color: "var(--ink-primary)" }}>
              {entry.pre_volume_uuid} &rarr; {entry.post_volume_uuid ?? "-"}
            </dd>
          </div>
          <div>
            <dt className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              inode
            </dt>
            <dd style={{ color: "var(--ink-primary)" }}>
              {entry.pre_inode} &rarr; {entry.post_inode ?? "-"}
            </dd>
          </div>
          <div>
            <dt className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              sha256_head64k
            </dt>
            <dd className="break-all" style={{ color: "var(--ink-primary)" }}>
              {entry.pre_sha256_head64k ?? "-"} &rarr; {entry.post_sha256_head64k ?? "-"}
            </dd>
          </div>
          <div>
            <dt className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              size_bytes
            </dt>
            <dd style={{ color: "var(--ink-primary)" }}>
              {formatBytes(entry.pre_size_bytes)} ({entry.pre_size_bytes}) &rarr;{" "}
              {entry.post_size_bytes != null
                ? `${formatBytes(entry.post_size_bytes)} (${entry.post_size_bytes})`
                : "-"}
            </dd>
          </div>
          <div>
            <dt className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
              mtime_ns
            </dt>
            <dd className="break-all" style={{ color: "var(--ink-primary)" }}>
              {entry.pre_mtime_ns} &rarr; {entry.post_mtime_ns ?? "-"}
            </dd>
          </div>
        </dl>
      </DevDetails>
    </div>
  );
}

export function LedgerRulesView({
  batches,
  loading,
  onRefresh,
  onNotify,
  rulesPanelSlot,
  initialTab,
  focusBatchId,
  governance = null,
  onGovernanceChange,
  onJumpToStorageAudit,
}: LedgerRulesViewProps) {
  const { devMode } = useDevMode();
  const [activeTab, setActiveTab] = useState<LedgerFocusTab>(initialTab ?? "all");
  const [categoryFilter, setCategoryFilter] = useState<LedgerCategoryFilter>("all");
  const [statusFilter, setStatusFilter] = useState<LedgerStatusFilter>("executed");
  const [searchQuery, setSearchQuery] = useState("");
  const [expandedRowKey, setExpandedRowKey] = useState<string | null>(
    focusBatchId ?? null,
  );
  const [highlightedRowKey, setHighlightedRowKey] = useState<string | null>(
    focusBatchId ?? null,
  );
  const [timelineRows, setTimelineRows] = useState<LedgerTimelineItem[]>(() =>
    batches.map(batchToTimelineItem),
  );
  const [timelineLoading, setTimelineLoading] = useState(false);
  const [timelineRevision, setTimelineRevision] = useState(0);
  const [timelineTruncated, setTimelineTruncated] = useState(false);
  const [confirmUndoId, setConfirmUndoId] = useState<string | null>(null);
  const [undoingId, setUndoingId] = useState<string | null>(null);
  const [revealingId, setRevealingId] = useState<string | null>(null);
  const [conflictBanner, setConflictBanner] = useState<{
    batchId: string;
    title: string;
    cause: string;
    actionHint: string;
    safetyNote: string;
    conflicts: string[];
  } | null>(null);

  const lastFocusedRef = useRef<string | null>(null);
  const adjustedFilterForFocusRef = useRef<string | null>(null);

  useEffect(() => {
    let active = true;
    const batchById = new Map(batches.map((b) => [b.batch_id, b]));
    setTimelineLoading(true);
    void dahriApi
      .getLedgerTimeline(50)
      .then((res) => {
        if (!active) return;
        const apiItems = Array.isArray(res?.items) ? res.items : null;
        if (!apiItems || (apiItems.length === 0 && batches.length > 0)) {
          setTimelineRows(batches.map(batchToTimelineItem));
          setTimelineTruncated(false);
          return;
        }
        const merged = apiItems.map((item) => {
          if (item.source === "action_batches" && item.batch_id) {
            const matched = batchById.get(item.batch_id);
            if (matched) {
              const fallback = batchToTimelineItem(matched);
              return {
                ...item,
                entries: item.entries && item.entries.length > 0 ? item.entries : fallback.entries,
                trash_paths:
                  item.trash_paths && item.trash_paths.length > 0
                    ? item.trash_paths
                    : fallback.trash_paths,
                trigger_kind: item.trigger_kind ?? fallback.trigger_kind,
                approved_by: item.approved_by ?? fallback.approved_by,
              };
            }
          }
          return item;
        });
        setTimelineRows(merged);
        setTimelineTruncated(
          Boolean(
            res.has_more ||
              (res.truncated_sources && res.truncated_sources.length > 0) ||
              merged.length >= 50,
          ),
        );
      })
      .catch(() => {
        if (!active) return;
        setTimelineRows(batches.map(batchToTimelineItem));
        setTimelineTruncated(false);
      })
      .finally(() => {
        if (active) setTimelineLoading(false);
      });
    return () => {
      active = false;
    };
  }, [batches, timelineRevision]);

  useEffect(() => {
    if (initialTab) {
      setActiveTab(initialTab);
    }
  }, [initialTab]);

  useEffect(() => {
    if (!focusBatchId) {
      lastFocusedRef.current = null;
      adjustedFilterForFocusRef.current = null;
      return;
    }
    if (lastFocusedRef.current !== focusBatchId) {
      lastFocusedRef.current = focusBatchId;
      setExpandedRowKey(focusBatchId);
      setHighlightedRowKey(focusBatchId);
      if (initialTab !== "rules" && initialTab !== "governance") {
        setActiveTab((prev) =>
          prev === "rules" || prev === "governance" ? "history" : prev,
        );
      }
    }
    if (adjustedFilterForFocusRef.current !== focusBatchId) {
      const target =
        timelineRows.find((r) => (r.batch_id ?? r.id) === focusBatchId) ??
        batches.find((b) => b.batch_id === focusBatchId);
      if (target) {
        adjustedFilterForFocusRef.current = focusBatchId;
        if (!isExecutedTimelineStatus(target.status)) {
          setStatusFilter("all");
        }
      }
    }
  }, [focusBatchId, timelineRows, batches, initialTab]);

  const categoryFilteredRows = useMemo(() => {
    if (categoryFilter === "all") return timelineRows;
    return timelineRows.filter((item) => item.category === categoryFilter);
  }, [timelineRows, categoryFilter]);

  const counts = useMemo(() => {
    let executed = 0;
    let verified = 0;
    let rolledBack = 0;
    let needsReview = 0;
    for (const item of categoryFilteredRows) {
      if (isExecutedTimelineStatus(item.status)) executed += 1;
      if (isVerifiedTimelineStatus(item.status)) verified += 1;
      if (isRolledBackTimelineStatus(item.status)) rolledBack += 1;
      if (isNeedsReviewTimelineStatus(item.status)) needsReview += 1;
    }
    return { executed, verified, rolledBack, needsReview, all: categoryFilteredRows.length };
  }, [categoryFilteredRows]);

  const filteredItems = useMemo(() => {
    return categoryFilteredRows.filter((item) => {
      if (statusFilter === "executed" && !isExecutedTimelineStatus(item.status)) return false;
      if (statusFilter === "verified" && !isVerifiedTimelineStatus(item.status)) return false;
      if (statusFilter === "rolled_back" && !isRolledBackTimelineStatus(item.status)) return false;
      if (statusFilter === "needs_review" && !isNeedsReviewTimelineStatus(item.status)) {
        return false;
      }
      return matchesTimelineSearch(item, searchQuery);
    });
  }, [categoryFilteredRows, statusFilter, searchQuery]);

  const handleConfirmUndo = async (batchId: string) => {
    setUndoingId(batchId);
    setConflictBanner(null);
    try {
      const result: BatchUndoResult = await dahriApi.undoBatch(batchId);
      setConfirmUndoId(null);
      const conflicts = result.conflicts ?? [];
      if (conflicts.length > 0 || result.status === "NEEDS_REVIEW") {
        setConflictBanner({
          batchId,
          title: "원래 자리에 다른 파일이 있어 되돌리기를 멈췄어요",
          cause: "정리한 뒤 파일 위치나 내용이 달라져 일부 파일은 자동으로 되돌리지 않았어요.",
          actionHint: "Finder에서 현재 파일 위치를 확인한 뒤 필요한 파일만 정리해 주세요.",
          safetyNote: "파일을 덮어쓰지 않도록 현재 상태를 그대로 두었어요.",
          conflicts,
        });
        onNotify("충돌이 생겨 되돌리기를 안전하게 멈췄어요.", "pending");
      } else {
        onNotify(
          `${result.restored_count}개 파일을 원래 위치와 태그로 되돌렸어요.`,
          "safe",
        );
      }
      await onRefresh();
    } catch (err) {
      setConfirmUndoId(null);
      const friendly = formatApiErrorKo(err);
      const conflicts =
        err instanceof DahriApiError && Array.isArray(err.apiError.details?.conflicts)
          ? (err.apiError.details.conflicts as string[])
          : [];
      setConflictBanner({
        batchId,
        title: friendly.title,
        cause: friendly.cause,
        actionHint: friendly.actionHint,
        safetyNote: friendly.safetyNote,
        conflicts,
      });
      onNotify(friendly.title, "blocked");
    } finally {
      setUndoingId(null);
    }
  };

  const handleRevealEntry = async (entryId: string) => {
    setRevealingId(entryId);
    try {
      const res = await dahriApi.revealFile({ entry_id: entryId });
      onNotify(
        `Finder에서 파일 위치를 열었어요 (${extractFilename(res.revealed_path)}).`,
        "safe",
      );
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      onNotify(friendly.title, "blocked");
    } finally {
      setRevealingId(null);
    }
  };

  const handleRevealBatch = async (batchId: string) => {
    setRevealingId(batchId);
    try {
      const res = await dahriApi.revealFile({ batch_id: batchId });
      onNotify(
        `Finder에서 파일 위치를 열었어요 (${extractFilename(res.revealed_path)}).`,
        "safe",
      );
    } catch (err) {
      const friendly = formatApiErrorKo(err);
      onNotify(friendly.title, "blocked");
    } finally {
      setRevealingId(null);
    }
  };

  const focusTabs: Array<{ id: LedgerFocusTab; label: string }> = [
    { id: "all", label: "전체" },
    { id: "history", label: "정리 내역" },
    { id: "rules", label: "자동 규칙" },
    { id: "governance", label: "폴더 · 보호" },
  ];

  const filterPills: Array<{ id: LedgerStatusFilter; label: string; count: number }> = [
    { id: "executed", label: "전체 내역", count: counts.executed },
    { id: "verified", label: "정리 완료", count: counts.verified },
    { id: "rolled_back", label: "되돌림", count: counts.rolledBack },
    { id: "needs_review", label: "확인 필요", count: counts.needsReview },
    { id: "all", label: "대기 포함", count: counts.all },
  ];

  const showHistory = activeTab === "all" || activeTab === "history";
  const showRules = activeTab === "all" || activeTab === "rules";
  const showGovernance = activeTab === "governance";

  return (
    <div
      className="h-full overflow-y-auto p-6"
      data-testid="ledger-rules-view"
    >
      <div className="mx-auto max-w-[1160px] space-y-6">
        {/* View Header & 4-Tab Segmented Focus Bar */}
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-1">
            <h1
              className="text-[20px] font-semibold tracking-[-0.02em]"
              style={{ color: "var(--ink-primary)" }}
            >
              정리 내역
            </h1>
            <p className="text-[13.5px]" style={{ color: "var(--ink-secondary)" }}>
              정리한 파일을 확인하고 원래대로 되돌릴 수 있어요.
            </p>
          </div>

          {/* 4-Tab Segmented Focus Bar */}
          <div
            role="tablist"
            aria-label="정리 내역 보기 전환"
            className="steward-segments flex-wrap"
            data-testid="ledger-focus-tabs"
          >
            {focusTabs.map((tab) => {
              const active = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setActiveTab(tab.id)}
                  data-testid={`ledger-tab-${tab.id}`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>
        </div>

      {/* Undo Conflict Alert */}
      {conflictBanner && showHistory && (
        <div
          role="alert"
          className="rounded-[10px] border p-4 space-y-1.5 text-[13px]"
          style={{
            background: "var(--blocked-tint)",
            borderColor: "var(--blocked-border)",
            color: "var(--blocked)",
          }}
          data-testid="undo-conflict-banner"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-semibold">
              <ShieldAlert size={16} aria-hidden="true" />
              <span>{conflictBanner.title}</span>
            </div>
            {devMode && (
              <span className="font-mono-tabular text-[12px] opacity-85">
                {conflictBanner.batchId}
              </span>
            )}
          </div>
          <p style={{ color: "var(--ink-primary)" }}>{conflictBanner.cause}</p>
          <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
            해결 방법: {conflictBanner.actionHint}
          </p>
          <p className="text-[12px] font-medium" style={{ color: "var(--blocked)" }}>
            {conflictBanner.safetyNote}
          </p>
          {conflictBanner.conflicts.length > 0 && (
            <ul className="list-disc pl-5 pt-1 space-y-0.5 font-mono-tabular text-[12px]">
              {conflictBanner.conflicts.map((c, idx) => (
                <li key={idx}>{c}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Executed Ledger History */}
      {showHistory && (
        <section
          aria-label="정리 내역 목록"
          className="rounded-[10px] border overflow-hidden"
          style={{
            background: "var(--bg-panel)",
            borderColor: "var(--border-hairline)",
          }}
          data-testid="ledger-history-section"
        >
          {/* Toolbar: Status Filters + Filename/Title Search */}
          <div
            className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-3"
            style={{
              background: "var(--bg-shell)",
              borderColor: "var(--border-hairline)",
            }}
          >
            <div
              role="group"
              aria-label="정리 상태 필터"
              className="flex flex-wrap items-center gap-1.5"
              data-testid="ledger-status-filters"
            >
              {filterPills.map((pill) => {
                const active = statusFilter === pill.id;
                return (
                  <button
                    key={pill.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setStatusFilter(pill.id)}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border text-[12.5px] font-medium transition-colors"
                    style={{
                      background: active ? "var(--accent-tint)" : "var(--bg-panel)",
                      borderColor: active ? "var(--accent-border)" : "var(--border-hairline)",
                      color: active ? "var(--accent)" : "var(--ink-secondary)",
                    }}
                    data-testid={`ledger-filter-${pill.id}`}
                  >
                    <span>{pill.label}</span>
                    <span className="font-mono-tabular text-[12px] opacity-85">
                      {pill.count}
                    </span>
                  </button>
                );
              })}
            </div>

            <div className="flex flex-wrap items-center gap-2 flex-1 justify-end min-w-[260px]">
              <select
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value as LedgerCategoryFilter)}
                aria-label="유형 필터"
                className="h-[32px] px-2.5 rounded-[6px] border text-[12.5px]"
                style={{
                  background: "var(--bg-panel)",
                  borderColor: "var(--border-strong)",
                  color: "var(--ink-primary)",
                }}
                data-testid="ledger-category-select"
              >
                <option value="all">모든 유형</option>
                <option value="files">파일</option>
                <option value="cache_build">캐시·빌드</option>
                <option value="apps">앱</option>
                <option value="system">시스템</option>
                <option value="dev_tools">개발 도구</option>
              </select>

              <div className="relative flex-1 min-w-[180px] max-w-[280px]">
                <Search
                  size={14}
                  className="absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
                  style={{ color: "var(--ink-muted)" }}
                  aria-hidden="true"
                />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="파일 이름, 작업, 경로로 찾기"
                  aria-label="정리 내역 검색"
                  className="w-full h-[32px] pl-8 pr-7 rounded-[6px] border text-[13px]"
                  style={{
                    background: "var(--bg-panel)",
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-primary)",
                  }}
                  data-testid="ledger-search-input"
                />
                {searchQuery && (
                  <button
                    type="button"
                    onClick={() => setSearchQuery("")}
                    aria-label="검색어 지우기"
                    className="absolute right-2 top-1/2 -translate-y-1/2"
                    style={{ color: "var(--ink-muted)" }}
                  >
                    <X size={13} />
                  </button>
                )}
              </div>

              <button
                type="button"
                disabled={loading || timelineLoading}
                onClick={() => {
                  setTimelineRevision((n) => n + 1);
                  void onRefresh();
                }}
                className="inline-flex items-center gap-1.5 h-[32px] px-2.5 rounded-[6px] border text-[12.5px] font-medium disabled:opacity-45"
                style={{
                  background: "var(--bg-panel)",
                  borderColor: "var(--border-strong)",
                  color: "var(--ink-secondary)",
                }}
                data-testid="ledger-refresh-btn"
              >
                <RefreshCw
                  size={13}
                  className={loading || timelineLoading ? "animate-spin" : ""}
                  aria-hidden="true"
                />
                <span>새로고침</span>
              </button>
            </div>
          </div>

          {(loading || timelineLoading) && timelineRows.length === 0 ? (
            <div className="p-6 text-[13px]" style={{ color: "var(--ink-muted)" }}>
              정리 내역을 불러오고 있어요…
            </div>
          ) : filteredItems.length === 0 ? (
            <div
              className="p-6 text-[13.5px] space-y-2"
              style={{ color: "var(--ink-secondary)" }}
              data-testid="ledger-empty-state"
            >
              {timelineRows.length === 0 ? (
                <p>
                  아직 정리한 기록이 없어요. 파일이나 저장 공간을 정리하면 여기에 기록돼요.
                </p>
              ) : searchQuery.trim() ? (
                <p>
                  &lsquo;{searchQuery.trim()}&rsquo;에 맞는 정리 내역이 없어요.
                </p>
              ) : statusFilter === "executed" && counts.all > 0 ? (
                <div className="flex flex-wrap items-center gap-3">
                  <span>
                    아직 정리를 마친 내역이 없어요. (대기 중 {counts.all}개)
                  </span>
                  <button
                    type="button"
                    onClick={() => setStatusFilter("all")}
                    className="px-2.5 py-1 rounded-[6px] border text-[12.5px] font-medium"
                    style={{
                      background: "var(--bg-panel)",
                      borderColor: "var(--border-strong)",
                      color: "var(--accent)",
                    }}
                  >
                    대기 포함해서 보기
                  </button>
                </div>
              ) : (
                <p>선택한 조건에 맞는 정리 내역이 없어요.</p>
              )}
            </div>
          ) : (
            <>
              <div
                className="divide-y divide-[var(--border-hairline)]"
                style={{ borderColor: "var(--border-hairline)" }}
              >
                {filteredItems.map((item) => {
                  const rowKey = item.batch_id ?? item.id;
                  const batchId = item.batch_id ?? null;
                  const expanded = expandedRowKey === rowKey;
                  const isHighlighted = highlightedRowKey === rowKey;
                  const badge = getBatchStatusBadge(item.status);
                  const revBadge = getReversibilityBadge(item);
                  const categoryLabel = CATEGORY_LABELS_KO[item.category] ?? item.category;
                  const ts = formatTabularTimestamp(
                    item.rolled_back_at ??
                      item.completed_at ??
                      item.sort_timestamp ??
                      item.created_at,
                  );
                  const triggerLabel = item.trigger_kind
                    ? (TRIGGER_KIND_KO[item.trigger_kind] ?? item.trigger_kind)
                    : null;
                  const approverLabel = item.approved_by
                    ? (APPROVED_BY_KO[item.approved_by] ?? item.approved_by)
                    : null;
                  const quarantinePath = item.trash_paths?.[0] ?? null;
                  const isPurged = item.purged_at != null && item.purged_at !== "";
                  const isBatchUndoEligible =
                    item.source === "action_batches" &&
                    batchId !== null &&
                    item.status === "VERIFIED";
                  const canUndo =
                    isBatchUndoEligible &&
                    !isPurged &&
                    Boolean(item.can_undo);
                  const undoBlockReason =
                    item.undo_block_reason ??
                    (isPurged ? "복원 대기함을 비워 되돌릴 수 없어요." : null);
                  const entries = item.entries ?? [];
                  const countLabel =
                    item.item_count > 0
                      ? `${item.item_count}건`
                      : entries.length > 0
                        ? `${entries.length}개 파일`
                        : null;
                  const size = item.bytes_moved ?? item.bytes_reclaimed;
                  const sizeLabel = size > 0 ? formatBytes(size) : null;

                  return (
                    <div
                      key={rowKey}
                      data-testid={`ledger-row-${rowKey}`}
                      data-highlighted={isHighlighted ? "true" : undefined}
                      style={
                        isHighlighted
                          ? { background: "var(--accent-tint)" }
                          : undefined
                      }
                    >
                      <div className="px-4 py-3.5 flex flex-wrap items-center justify-between gap-3 hover:bg-[var(--bg-hover)] transition-colors">
                        <button
                          type="button"
                          onClick={() => {
                            setExpandedRowKey((prev) => (prev === rowKey ? null : rowKey));
                            if (highlightedRowKey === rowKey) {
                              setHighlightedRowKey(null);
                            }
                          }}
                          className="flex items-start gap-2.5 text-left min-w-0 flex-1"
                          aria-expanded={expanded}
                          data-testid={`ledger-toggle-${rowKey}`}
                        >
                          <span className="pt-0.5 shrink-0" style={{ color: "var(--ink-muted)" }}>
                            {expanded ? (
                              <ChevronDown size={15} aria-hidden="true" />
                            ) : (
                              <ChevronRight size={15} aria-hidden="true" />
                            )}
                          </span>

                          <div className="min-w-0 flex-1 space-y-1.5">
                            <div className="flex flex-wrap items-center gap-2">
                              <span
                                className="text-[14px] font-semibold leading-[1.35] truncate"
                                style={{ color: "var(--ink-primary)" }}
                              >
                                {item.title_ko}
                              </span>

                              {item.is_sandbox && (
                                <span
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                                  style={{
                                    background: "var(--shield-tint)",
                                    color: "var(--shield)",
                                  }}
                                  data-testid={`sandbox-badge-${rowKey}`}
                                >
                                  <FlaskConical size={12} aria-hidden="true" />
                                  <span>샘플 체험</span>
                                </span>
                              )}
                            </div>

                            <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
                              <span
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] font-medium"
                                style={{
                                  background: badge.bg,
                                  color: badge.color,
                                }}
                                title={item.status}
                                data-testid={`ledger-status-${rowKey}`}
                              >
                                {isVerifiedTimelineStatus(item.status) ? (
                                  <CheckCircle2 size={12} aria-hidden="true" />
                                ) : isRolledBackTimelineStatus(item.status) ? (
                                  <Undo2 size={12} aria-hidden="true" />
                                ) : isNeedsReviewTimelineStatus(item.status) ? (
                                  <AlertTriangle size={12} aria-hidden="true" />
                                ) : null}
                                <span>{badge.label}</span>
                              </span>

                              <span
                                className="px-2 py-0.5 rounded-[4px]"
                                style={{
                                  background: "var(--bg-subtle)",
                                  color: "var(--ink-secondary)",
                                }}
                              >
                                {categoryLabel}
                              </span>

                              {revBadge && (
                                <span
                                  className="px-2 py-0.5 rounded-[4px] font-medium"
                                  style={{
                                    background: revBadge.bg,
                                    color: revBadge.color,
                                  }}
                                  data-testid={`ledger-reversibility-${rowKey}`}
                                >
                                  {revBadge.label}
                                </span>
                              )}

                              {sizeLabel && (
                                <span
                                  className="font-mono-tabular font-medium"
                                  style={{ color: "var(--ink-primary)" }}
                                >
                                  {sizeLabel}
                                </span>
                              )}

                              {triggerLabel && (
                                <span
                                  className="px-2 py-0.5 rounded-[4px]"
                                  style={{
                                    background: "var(--bg-subtle)",
                                    color: "var(--ink-secondary)",
                                  }}
                                >
                                  {triggerLabel}
                                </span>
                              )}

                              {approverLabel && (
                                <span
                                  className="px-2 py-0.5 rounded-[4px]"
                                  style={{
                                    background: "var(--bg-subtle)",
                                    color: "var(--ink-secondary)",
                                  }}
                                >
                                  {approverLabel}
                                </span>
                              )}

                              {countLabel && (
                                <span
                                  className="font-mono-tabular"
                                  style={{ color: "var(--ink-muted)" }}
                                >
                                  {countLabel}
                                </span>
                              )}

                              {ts && (
                                <span
                                  className="font-mono-tabular"
                                  style={{ color: "var(--ink-muted)" }}
                                  title={ts.full}
                                >
                                  {ts.display}
                                </span>
                              )}

                              {quarantinePath && (
                                <span
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] font-mono-tabular truncate max-w-[260px]"
                                  style={{
                                    background: "var(--bg-subtle)",
                                    color: "var(--ink-secondary)",
                                  }}
                                  title={quarantinePath}
                                >
                                  <FolderLock size={12} aria-hidden="true" />
                                  <span className="truncate">{quarantinePath}</span>
                                </span>
                              )}
                            </div>
                          </div>
                        </button>

                        {/* Row-level Undo Action (for undoable action_batches) */}
                        {isBatchUndoEligible && batchId && (
                          <div className="flex items-center gap-2 shrink-0">
                            {confirmUndoId === batchId ? (
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span
                                  className="text-[12px]"
                                  style={{ color: "var(--ink-secondary)" }}
                                >
                                  원래 위치와 태그로 되돌릴까요?
                                </span>
                                <button
                                  type="button"
                                  disabled={undoingId === batchId}
                                  onClick={() => void handleConfirmUndo(batchId)}
                                  className="px-2.5 py-1 rounded-[6px] text-[12px] font-medium border"
                                  style={{
                                    background: "var(--blocked-tint)",
                                    borderColor: "var(--blocked-border)",
                                    color: "var(--blocked)",
                                  }}
                                  data-testid={`confirm-undo-btn-${batchId}`}
                                >
                                  {undoingId === batchId ? "되돌리는 중…" : "원래대로 되돌리기"}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setConfirmUndoId(null)}
                                  className="px-2 py-1 rounded-[6px] text-[12px] border"
                                  style={{
                                    background: "var(--bg-panel)",
                                    borderColor: "var(--border-strong)",
                                    color: "var(--ink-secondary)",
                                  }}
                                >
                                  닫기
                                </button>
                              </div>
                            ) : (
                              <div className="flex flex-col items-end gap-1">
                                <button
                                  type="button"
                                  disabled={!canUndo || undoingId !== null}
                                  onClick={() => setConfirmUndoId(batchId)}
                                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium disabled:opacity-40 disabled:cursor-not-allowed"
                                  style={{
                                    background: canUndo ? "var(--blocked-tint)" : "var(--bg-subtle)",
                                    borderColor: canUndo
                                      ? "var(--blocked-border)"
                                      : "var(--border-hairline)",
                                    color: canUndo ? "var(--blocked)" : "var(--ink-muted)",
                                  }}
                                  title={!canUndo && undoBlockReason ? undoBlockReason : undefined}
                                  data-testid={`undo-btn-${batchId}`}
                                >
                                  <RotateCcw size={13} aria-hidden="true" />
                                  <span>원래대로 되돌리기</span>
                                </button>
                                {!canUndo && undoBlockReason && (
                                  <span
                                    className="text-[11.5px] font-medium"
                                    style={{ color: "var(--ink-muted)" }}
                                    data-testid={`ledger-undo-block-reason-${batchId}`}
                                  >
                                    {undoBlockReason}
                                  </span>
                                )}
                              </div>
                            )}
                          </div>
                        )}
                      </div>

                      {/* Expanded Details */}
                      {expanded && (
                        <div
                          className="px-5 py-4 border-t space-y-3"
                          style={{
                            background: "var(--bg-canvas)",
                            borderColor: "var(--border-hairline)",
                          }}
                          data-testid={`ledger-expanded-${rowKey}`}
                        >
                          {entries.length > 0 ? (
                            <div
                              className="divide-y divide-[var(--border-hairline)]"
                              style={{ borderColor: "var(--border-hairline)" }}
                            >
                              {entries.map((entry) => (
                                <EntryDiffDetail
                                  key={entry.entry_id}
                                  entry={entry}
                                  batchId={batchId ?? rowKey}
                                  revealingId={revealingId}
                                  onRevealEntry={(eid) => void handleRevealEntry(eid)}
                                />
                              ))}
                            </div>
                          ) : (
                            <div className="space-y-2.5 text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                              {item.detail_ko && (
                                <p style={{ color: "var(--ink-primary)" }}>{item.detail_ko}</p>
                              )}

                              {(item.target_paths?.length ?? 0) > 0 && (
                                <div className="space-y-1">
                                  <span className="text-[12px] font-medium" style={{ color: "var(--ink-muted)" }}>
                                    대상 경로
                                  </span>
                                  <ul className="space-y-0.5 font-mono-tabular text-[12px] break-all">
                                    {item.target_paths!.slice(0, 8).map((p, idx) => (
                                      <li key={`${p}-${idx}`}>{p}</li>
                                    ))}
                                  </ul>
                                </div>
                              )}

                              {(item.trash_paths?.length ?? 0) > 0 && (
                                <div className="space-y-1">
                                  <span className="text-[12px] font-medium" style={{ color: "var(--ink-muted)" }}>
                                    휴지통·대기 경로
                                  </span>
                                  <ul className="space-y-0.5 font-mono-tabular text-[12px] break-all">
                                    {item.trash_paths!.slice(0, 8).map((p, idx) => (
                                      <li key={`${p}-${idx}`}>{p}</li>
                                    ))}
                                  </ul>
                                </div>
                              )}

                              {!item.detail_ko && (item.target_paths?.length ?? 0) === 0 && (
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <span>기록된 파일 세부 내역이 없어요.</span>
                                  {batchId && item.item_count > 0 && (
                                    <button
                                      type="button"
                                      disabled={revealingId === batchId}
                                      onClick={() => void handleRevealBatch(batchId)}
                                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium"
                                      style={{
                                        background: "var(--bg-panel)",
                                        borderColor: "var(--border-strong)",
                                        color: "var(--ink-primary)",
                                      }}
                                    >
                                      <ExternalLink size={12} aria-hidden="true" />
                                      <span>Finder에서 보기</span>
                                    </button>
                                  )}
                                </div>
                              )}

                              <DevDetails
                                className="group rounded-[6px]"
                                style={{ background: "var(--bg-panel)" }}
                                testId={`anchor-proof-batch-${rowKey}`}
                                summaryClassName="cursor-pointer select-none px-3 py-1.5 flex items-center gap-1.5 text-[12px] font-medium list-none [&::-webkit-details-marker]:hidden"
                                summary={
                                  <span
                                    className="inline-flex items-center gap-1.5"
                                    style={{ color: "var(--ink-secondary)" }}
                                  >
                                    <ChevronRight
                                      size={13}
                                      className="transition-transform group-open:rotate-90 shrink-0"
                                      aria-hidden="true"
                                    />
                                    <Fingerprint size={13} aria-hidden="true" />
                                    <span>개발자 정보 보기</span>
                                  </span>
                                }
                              >
                                <div
                                  className="px-3 pb-2.5 pt-1 font-mono-tabular text-[12px] space-y-1 border-t"
                                  style={{
                                    borderColor: "var(--border-hairline)",
                                    color: "var(--ink-primary)",
                                  }}
                                >
                                  <div>id: {item.id}</div>
                                  <div>source: {item.source}</div>
                                  {batchId && <div>batch_id: {batchId}</div>}
                                  {item.plan_id && <div>plan_id: {item.plan_id}</div>}
                                  {item.run_id && <div>run_id: {item.run_id}</div>}
                                  {item.recipe_id && <div>recipe_id: {item.recipe_id}</div>}
                                </div>
                              </DevDetails>
                            </div>
                          )}

                          {isBatchUndoEligible && batchId && !canUndo && undoBlockReason && (
                            <div
                              className="flex items-center gap-1.5 text-[12.5px] font-medium px-3 py-2 rounded-[6px]"
                              style={{
                                background: "var(--bg-subtle)",
                                color: "var(--ink-secondary)",
                              }}
                              data-testid={`expanded-undo-block-reason-${batchId}`}
                            >
                              <AlertTriangle size={13} aria-hidden="true" />
                              <span>{undoBlockReason}</span>
                            </div>
                          )}

                          {isBatchUndoEligible &&
                            batchId &&
                            canUndo &&
                            confirmUndoId !== batchId && (
                              <div
                                className="pt-2.5 border-t flex flex-wrap items-center justify-between gap-2"
                                style={{ borderColor: "var(--border-hairline)" }}
                              >
                                {devMode ? (
                                  <span className="text-[12px]" style={{ color: "var(--ink-muted)" }}>
                                    ID:{" "}
                                    <span className="font-mono-tabular">{batchId}</span>
                                  </span>
                                ) : (
                                  <span />
                                )}
                                <button
                                  type="button"
                                  disabled={undoingId !== null}
                                  onClick={() => setConfirmUndoId(batchId)}
                                  className="inline-flex items-center gap-1.5 px-3 py-1 rounded-[6px] border text-[12px] font-medium"
                                  style={{
                                    background: "var(--blocked-tint)",
                                    borderColor: "var(--blocked-border)",
                                    color: "var(--blocked)",
                                  }}
                                  data-testid={`expanded-undo-btn-${batchId}`}
                                >
                                  <RotateCcw size={12} aria-hidden="true" />
                                  <span>원래대로 되돌리기</span>
                                </button>
                              </div>
                            )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
              {timelineTruncated && (
                <div
                  className="px-4 py-2.5 border-t text-[12px]"
                  style={{
                    borderColor: "var(--border-hairline)",
                    color: "var(--ink-muted)",
                    background: "var(--bg-shell)",
                  }}
                  data-testid="ledger-timeline-truncation-footer"
                >
                  최근 50건 기준으로 표시하고 있어요
                </div>
              )}
            </>
          )}
        </section>
      )}

      {/* Rules & Scoped Memories Panel */}
      {showRules &&
        (rulesPanelSlot ?? (
          <RulesGraduationPanel
            onRuleChanged={() => void onRefresh()}
            onNotify={onNotify}
          />
        ))}

      {/* Governance Scope & Sacred Fences Panel */}
      {showGovernance && (
        <GovernanceScopePanel
          governance={governance}
          onGovernanceChange={onGovernanceChange}
          onJumpToStorageAudit={onJumpToStorageAudit}
          onNotify={onNotify}
        />
      )}
      </div>
    </div>
  );
}
