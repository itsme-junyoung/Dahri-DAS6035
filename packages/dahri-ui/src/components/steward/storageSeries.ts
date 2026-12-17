import type { WatchSubjectSummary } from "../../lib/types";

export function selectRootDonutSubjects(
  subjects: WatchSubjectSummary[],
): WatchSubjectSummary[] {
  return subjects
    .filter(
      (s) =>
        !s.is_synthetic &&
        s.subject_id !== "volume:root" &&
        s.parent_subject_id === "volume:root" &&
        s.latest_status !== "unavailable" &&
        (s.latest_bytes ?? 0) > 0,
    )
    .sort((a, b) => (b.latest_bytes ?? 0) - (a.latest_bytes ?? 0));
}
