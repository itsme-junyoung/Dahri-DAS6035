import type { CacheFollowup } from "./types";
import { parseMeasurementTime } from "./format";

// A high score can mean several slow returns. Only timestamps establish elapsed time.
export function cacheReturnNote(row: CacheFollowup): string {
  const count = row.regrowth_count_30d ?? 0;
  const cleaned = parseMeasurementTime(row.cleaned_at);
  const seen = row.regenerated_at && parseMeasurementTime(row.regenerated_at);
  const elapsed = cleaned && seen ? seen.getTime() - cleaned.getTime() : 0;
  const history = count >= 2 ? `최근 30일 동안 ${count}번 다시 쌓였어요. ` : "";
  if (elapsed <= 0 || elapsed > 7 * 86_400_000) {
    return history.trim() || "이전에 다시 쌓인 기록이 있어요.";
  }
  const hours = Math.ceil(elapsed / 3_600_000);
  const timing = elapsed < 48 * 3_600_000 ? `${hours}시간 안에` : `${Math.ceil(hours / 24)}일 안에`;
  return `${history}정리 후 ${timing} 이전 용량의 90% 이상으로 돌아온 걸 확인했어요.`;
}
