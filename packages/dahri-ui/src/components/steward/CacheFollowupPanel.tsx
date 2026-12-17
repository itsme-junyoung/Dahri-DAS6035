import { useEffect, useState } from "react";
import { dahriApi } from "../../lib/apiClient";
import { DevDetails, useDevMode } from "../../lib/devMode";
import { formatApiErrorKo } from "../../lib/errorEmpathy";
import { cacheReturnNote } from "../../lib/cacheFollowup";
import type { CacheFollowup } from "../../lib/types";
import { formatBytesSummaryKo } from "./Sparkline";

type Followup = CacheFollowup;
const date = (stamp: string) => new Date(stamp).toLocaleString("ko-KR", {
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
});

export function CacheFollowupPanel({ refreshSeq = 0 }: { refreshSeq?: number }) {
  const { devMode } = useDevMode();
  const [rows, setRows] = useState<Followup[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    void dahriApi.listStewardCacheFollowups().then((items) => {
      if (active) { setRows(items); setError(""); }
    }).catch((err: unknown) => {
      if (active) setError(formatApiErrorKo(err).title);
    });
    return () => { active = false; };
  }, [refreshSeq, revision]);

  const toggle = async (row: Followup) => {
    setBusy(true);
    try {
      const result = await dahriApi.pauseStewardCacheFollowup(row.key, !row.paused_until);
      setRows((items) => items?.map((item) => item.key === row.key ? result : item) ?? null);
    } catch (err) {
      setError(formatApiErrorKo(err).title);
    } finally {
      setBusy(false);
    }
  };

  return <section aria-label="안전하게 비운 빌드 캐시" className="steward-panel p-4 min-w-0">
    <h2 className="font-semibold mb-2">안전하게 비운 빌드 캐시</h2>
    {error ? <p role="alert" className="text-[var(--blocked)] text-sm">
      {error} <button type="button" className="steward-link" onClick={() => setRevision(n => n + 1)}>다시 조회</button>
    </p> : !rows?.length ? <p className="steward-secondary text-[13px]">
      {rows ? "연결한 프로젝트의 빌드 캐시를 비우면 7일 동안 다시 쌓이는 양을 살펴볼 수 있어요." : "최근 비우기 기록을 확인하고 있어요…"}
    </p> : <>
      <p className="steward-secondary text-[13px]">복원 대기함에 옮긴 파일은 비우기 전까지 디스크에 남아 있어요. 아래 용량은 원래 폴더에서 측정한 값이에요.</p>
      <ul>{rows.map((row) => <li key={row.key} className="py-3 border-b last:border-b-0 last:pb-0 steward-divider space-y-1 text-[13px]">
        <strong className="break-all">{row.label}</strong>
        <p className="tnum">비우기 전 {formatBytesSummaryKo(row.before_bytes, "iec")} → 최근 {formatBytesSummaryKo(row.current_bytes, "iec")}</p>
        <p className="steward-secondary">{date(row.cleaned_at)} 비움 · {date(row.measured_at)} 확인</p>
        {(row.regenerated_at || (row.churn_score ?? 0) > 0) && (
          <p className="text-[12.5px]" style={{ color: "var(--pending)" }} data-testid={`followup-churn-${row.key}`}>
            {cacheReturnNote(row)}
          </p>
        )}
        {devMode && row.churn_score != null && (
          <DevDetails summary="재생성 점수">
            <span className="font-mono-tabular text-[12px]" data-testid={`followup-churn-score-${row.key}`}>
              {`churn_score: ${row.churn_score.toFixed(2)}`}
            </span>
          </DevDetails>
        )}
        {!row.regenerated_at && <p className="steward-secondary">재생성 확인 기한 {date(row.deadline)}</p>}
        {(row.regrowth_count_30d ?? 0) >= 2 && !row.paused_until && row.regenerated_at &&
          <p>이번에는 그대로 두는 게 좋아요. 이 캐시의 정리 제안만 잠시 쉴 수 있어요.</p>}
        {row.paused_until && <p>{date(row.paused_until)}까지 이 캐시의 빌드 정리 제안을 쉬어요. 용량은 계속 측정해요.</p>}
        {(row.can_pause || row.paused_until) && <button type="button" className="steward-link"
          disabled={busy} onClick={() => void toggle(row)}>
          {row.paused_until ? "제안 다시 받기" : "이 캐시만 30일간 제안에서 제외"}
        </button>}
      </li>)}</ul>
    </>}
  </section>;
}
