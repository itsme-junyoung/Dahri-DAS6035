import { canUndoCareItem, isCareUndoBlocked } from "../lib/careModel";
import type { CareItem } from "../lib/types";

export interface RestoreCareProps {
  item: CareItem;
  busy?: boolean;
  label?: string;
  onUndo?: (entry: CareItem) => void;
  onHistory?: (batchId: string) => void;
}

export function RestoreCare({
  item,
  busy = false,
  label = "원래 위치로 되돌리기",
  onUndo,
  onHistory,
}: RestoreCareProps) {
  if (item.kind === "installer" || !item.batch_id) return null;
  if (item.status === "review") {
    if (!onHistory) return null;
    return (
      <button
        type="button"
        disabled={busy}
        onClick={() => onHistory(item.batch_id!)}
      >
        정리 내역 보기
      </button>
    );
  }
  if (!canUndoCareItem(item)) return null;
  if (isCareUndoBlocked(item)) {
    return (
      <>
        <button type="button" disabled aria-description={item.label}>
          {label}
        </button>
        <span className="care-undo-blocked">
          {item.undo_block_reason || "복원 대기함을 비워 되돌릴 수 없어요."}
        </span>
      </>
    );
  }
  if (!onUndo) return null;
  return (
    <button
      type="button"
      disabled={busy}
      aria-description={item.label}
      onClick={() => onUndo(item)}
    >
      {label}
    </button>
  );
}
