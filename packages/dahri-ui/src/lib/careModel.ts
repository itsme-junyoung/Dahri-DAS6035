import { DahriApiError } from "./apiClient";
import type { BatchUndoResult, CareItem, CareRule } from "./types";

export const CARE_PERIODS = { 1: "매일", 7: "매주", 30: "30일마다" } as const;
export const periods = CARE_PERIODS;

export function ruleFor(item: CareItem, rules: CareRule[]): CareRule | undefined {
  return rules.find((rule) => rule.source_id === item.id || rule.id === item.rule_id);
}

export function choiceLabelFor(item: CareItem): string {
  if (item.status === "skipped") return "아니, 그대로 둬";
  if (item.kind === "project") return item.selected_keys?.length ? `${item.selected_keys.length}개 옮기기` : "응, 비워 줘";
  if (item.kind === "installer") return "응, 휴지통으로 옮겨";
  if (item.kind === "screenshots" && item.naming_order) {
    return item.naming_order === "keep" ? "응, 옮겨" : "응, 이름 바꿔서 옮겨";
  }
  return "응, 옮겨";
}

export function canUndoCareItem(entry: CareItem): boolean {
  return (
    Boolean(entry.batch_id) &&
    entry.kind !== "installer" &&
    entry.status === "done" &&
    entry.count >= 1
  );
}

export function isCareUndoBlocked(entry: CareItem): boolean {
  return entry.purged_at != null || entry.can_undo === false;
}

export function applyUndoOverlay(
  items: CareItem[],
  undoResults: Record<string, CareItem>,
): CareItem[] {
  return items.map((entry) =>
    entry.status === "done" && entry.batch_id
      ? (undoResults[entry.batch_id] ?? entry)
      : entry,
  );
}

export function verifyCareUndo(
  entry: CareItem,
  result: BatchUndoResult | undefined,
  undoError?: unknown,
): CareItem {
  const batch = entry.batch_id;
  const verified =
    Boolean(batch) &&
    result?.batch_id === batch &&
    result.status === "ROLLED_BACK" &&
    result.restored_count === entry.count &&
    (result.conflicts?.length ?? 0) === 0;
  const isProject = entry.kind === "project";
  const successMessage = isProject
    ? "원래 위치로 되돌렸어요."
    : "원래 위치로 되돌렸어요.";
  let failureMessage = "복원 결과를 확인하지 못했어요.";
  if (isProject) {
    if (result?.conflicts?.length) {
      failureMessage = `원래 위치와 충돌이 있어 되돌리지 못했어요(${result.conflicts.join(", ")}). 정리 내역에서 상태를 확인해 주세요.`;
    } else if (result?.status === "NEEDS_REVIEW") {
      failureMessage =
        "되돌리기를 완료하지 못해 확인이 필요해요. 정리 내역에서 원래 위치와 복원 대기함 위치를 확인해 주세요.";
    } else if (
      undoError instanceof DahriApiError &&
      undoError.apiError.message &&
      !undoError.apiError.message.startsWith("잠시 오류가 생겨") &&
      !undoError.apiError.message.startsWith("요청을 처리하지 못했어요")
    ) {
      failureMessage = `${undoError.apiError.message} 정리 내역에서 상태를 확인해 주세요.`;
    } else {
      failureMessage =
        "복원 결과를 확인하지 못했어요. 정리 내역에서 상태를 확인해 주세요.";
    }
  }
  return {
    ...entry,
    status: verified ? "restored" : "review",
    message: verified ? successMessage : failureMessage,
  };
}
