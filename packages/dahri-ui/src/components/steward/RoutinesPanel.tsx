import { useEffect, useState } from "react";
import { dahriApi } from "../../lib/apiClient";
import { formatApiErrorKo } from "../../lib/errorEmpathy";
import { ROUTINE_INTERVAL_DAYS, type NotifyFn, type RecipePreviewTarget, type RoutinePatchRequest, type StewardRoutineItem } from "../../lib/types";
import { formatBytesSummaryKo } from "./Sparkline";

interface Props {
  refreshSeq: number;
  onOpenRecipePreview: (target: RecipePreviewTarget) => void;
  onNotify: NotifyFn;
}

export function RoutinesPanel({ refreshSeq, onOpenRecipePreview, onNotify }: Props) {
  const [routines, setRoutines] = useState<StewardRoutineItem[]>([]);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void dahriApi.listStewardRoutines().then((items) => {
      if (active) { setRoutines(items); setError(""); }
    }).catch((err: unknown) => { if (active) setError(formatApiErrorKo(err).title); })
      .finally(() => { if (active) setLoaded(true); });
    return () => { active = false; };
  }, [refreshSeq, revision]);

  const change = async (id: string, patch: RoutinePatchRequest | "delete") => {
    if (busyId) return;
    setBusyId(id);
    try {
      if (patch === "delete") {
        await dahriApi.deleteStewardRoutine(id);
        onNotify("정리 루틴을 삭제했어요.");
      } else {
        await dahriApi.patchStewardRoutine(id, patch);
      }
      setRevision((n) => n + 1);
    } catch (err) {
      onNotify(formatApiErrorKo(err).title, "blocked");
    } finally {
      setBusyId(null);
    }
  };
  return <section aria-label="정리 루틴" className="steward-panel p-4 min-h-[76px] min-w-0">
    <h2 className="font-semibold mb-2">정리 루틴</h2>
    {error && <p role="alert" className="text-[var(--blocked)]">{error}</p>}
    {!error && !routines.length && <p className="steward-secondary text-[13px]">
      {loaded ? "반복되는 변화가 보이면 다리가 정리 알림을 제안해요." : "정리 루틴을 불러오고 있어요…"}
    </p>}
    <ul>{routines.map((routine) => {
      const recipeId = routine.recipe_id;
      const intervals = Array.from(new Set<number>([...ROUTINE_INTERVAL_DAYS, routine.interval_days])).sort((a, b) => a - b);
      return <li key={routine.id} className="py-2 border-b last:border-b-0 last:pb-0 steward-divider space-y-2">
        <div className="flex gap-2 items-center justify-between">
          <strong className="font-medium break-all">{routine.subject_label_ko}</strong>
          <label className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs">
            <input type="checkbox" role="switch" aria-label={`${routine.subject_label_ko} 루틴`}
              checked={routine.enabled} disabled={busyId !== null}
              onChange={(event) => void change(routine.id, { enabled: event.target.checked })} />
            {routine.enabled ? "켜짐" : "꺼짐"}
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2 steward-secondary tnum text-xs">
          <select className="steward-input" aria-label={`${routine.subject_label_ko} 알림 주기`}
            value={routine.interval_days} disabled={busyId !== null}
            onChange={(event) => void change(routine.id, { interval_days: Number(event.target.value) })}>
            {intervals.map((d) => <option value={d} key={d}>{d === 1 ? "매일" : `${d}일마다`}</option>)}
          </select>
          {routine.enabled && <span>다음 알림 {new Date(routine.next_due_at).toLocaleDateString("ko-KR")}</span>}
          {routine.last_reclaimed_bytes != null && <span>지난번 확보 {formatBytesSummaryKo(routine.last_reclaimed_bytes)}</span>}
        </div>
        <div className="flex gap-3">
          {recipeId && <button type="button" className="steward-link" onClick={() =>
            onOpenRecipePreview({ recipeId, subjectId: routine.subject_id, routineId: routine.id })}>미리 보고 정리하기</button>}
          <button type="button" className="text-xs steward-secondary underline-offset-2 hover:underline"
            disabled={busyId !== null} aria-label={`${routine.subject_label_ko} 루틴 삭제`}
            onClick={() => void change(routine.id, "delete")}>삭제</button>
        </div>
      </li>;
    })}</ul>
  </section>;
}
