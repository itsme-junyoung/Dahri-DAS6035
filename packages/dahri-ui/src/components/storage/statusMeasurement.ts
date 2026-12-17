import { parseMeasurementTime } from "../../lib/format";
import type { SystemStatusSnapshot } from "../../lib/types";

// A fallback probe substitutes zeros for fields it could not measure.
export function hasMeasurement(snapshot: SystemStatusSnapshot | null): snapshot is SystemStatusSnapshot {
  return snapshot?.source === "swift" &&
    Number.isInteger(snapshot.health_score) && snapshot.health_score >= 0 && snapshot.health_score <= 100 &&
    ["calm", "watch", "urgent"].includes(snapshot.bottleneck_level) &&
    ["normal", "warn", "critical"].includes(snapshot.memory_pressure) &&
    ["nominal", "fair", "serious", "critical"].includes(snapshot.thermal_state) &&
    parseMeasurementTime(snapshot.captured_at) !== null;
}

export const statusLabels = {
  calm: "쾌적해요",
  watch: "확인해 보세요",
  urgent: "바로 확인해 보세요",
} satisfies Record<SystemStatusSnapshot["bottleneck_level"], string>;
