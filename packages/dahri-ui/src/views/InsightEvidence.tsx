import { useState } from "react";
import { FolderSearch, X } from "lucide-react";
import { formatBytesSummaryKo } from "../components/steward/Sparkline";
import { dahriApi } from "../lib/apiClient";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import type { CleanupSubTab, PersonalReviewResponse, StewardInsightItem, StorageTab } from "../lib/types";
import { growthAmount, growthSources } from "./HomeRequests";

interface Props {
  item: StewardInsightItem;
  review?: PersonalReviewResponse;
  busy: boolean;
  onClose: () => void;
  onOpenStorageTab?: (tab: StorageTab, subtab?: CleanupSubTab) => void;
}

export function InsightSummary({ item, review }: Pick<Props, "item" | "review">) {
  const count = review?.items.length;
  const days = item.payload?.interval_days;
  if (item.kind === "growth_spike") {
    const amount = growthAmount(item);
    const measured = amount && amount.startsWith("+");
    const sources = growthSources(item);
    const scope = item.subject_id === "volume:root" ? "Mac 저장 공간" : item.subject_label_ko;
    const qualifier = item.measurement_status === "partial" ? "최소 " : "";
    const later = Date.parse(item.payload?.growth_ended_at ?? "") > Date.parse(item.created_at);
    return <>
      <h2>{measured ? `${scope} 사용량이 ${qualifier}${amount.slice(1)} 늘었어요.`
        : "저장 공간의 변화를 확인했어요."}</h2>
      {later && <p>이후 측정한 기록으로 다시 비교했어요.</p>}
      {sources.length ? <p>{sources.slice(0, 2).map(row =>
        `${row.label_ko}에서 ${formatBytesSummaryKo(row.delta_bytes)}`).join(", ")} 늘었어요.</p>
        : <p>{item.subject_id.startsWith("path:agent_") ? "코딩 도구의 전체 사용량만 비교했어요."
          : "다음 측정 때 폴더별로 다시 비교할게요."}</p>}
    </>;
  }
  if (item.kind === "personal_suggestion" && item.payload?.personal_topic === "app_remnants") {
    return <>
      <h2>{count ? `지운 앱의 남은 파일이 ${count}개 확인됐어요.` : `${item.subject_label_ko || "지운 앱"}의 남은 파일을 확인했어요.`}</h2>
      <p>앱 관리 화면에서 항목을 선택해 Finder 휴지통으로 옮길 수 있어요.</p>
    </>;
  }
  if (!count) return <h2>목록을 다시 확인했어요.</h2>;
  return <>
    <h2>{days ? `${days}일 넘게 열지 않은 스크린샷이 ${count}장이에요.` : `스크린샷 ${count}장의 열기 기록이에요.`}</h2>
    <p>폴더 아이콘을 누르면 Finder에서 파일 위치를 볼 수 있어요.</p>
  </>;
}

export function Measurement({ item }: { item: StewardInsightItem }) {
  const amount = growthAmount(item);
  const { growth_started_at: from, growth_ended_at: to } = item.payload ?? {};
  const format = (date: string) => new Date(date).toLocaleString("ko-KR", {
    month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit",
  });
  const sources = growthSources(item);
  return <>
    <dl>
      <div><dt>측정 대상</dt><dd>{item.subject_label_ko}</dd></div>
      {from && to ? <div><dt>비교 시각</dt><dd>{format(from)} – {format(to)}</dd></div> :
        item.window_label_ko && <div><dt>측정 기간</dt><dd>{item.window_label_ko}</dd></div>}
      <div><dt>사용량 변화</dt><dd><strong>{amount ?? "미확인"}</strong></dd></div>
    </dl>
    {sources.length > 0 && <>
      <h3>같은 시간에 늘어난 곳</h3>
      <ul>{sources.map(({ label_ko, delta_bytes }, index) =>
        <li key={index}><strong>{label_ko}</strong><span>+{formatBytesSummaryKo(delta_bytes)}</span></li>)}</ul>
    </>}
    {item.measurement_status === "partial" && <p>일부만 측정한 값이에요.</p>}
  </>;
}

export function InsightEvidence({ item, review, busy, onClose, onOpenStorageTab }: Props) {
  const [revealing, setRevealing] = useState(false);
  const [error, setError] = useState("");
  const growth = item.kind === "growth_spike";
  const remnants = item.kind === "personal_suggestion" && item.payload?.personal_topic === "app_remnants";
  const title = growth ? "저장 공간 변화" : remnants ? "지운 앱의 남은 파일" : "마지막으로 연 기록";
  async function reveal(key: string) {
    setRevealing(true);
    setError("");
    try {
      const result = await dahriApi.revealStewardPersonalItem(item.id, key);
      if (!result.executed) setError("Finder에서 파일을 표시하지 못했어요.");
    } catch (err) {
      setError(formatApiErrorKo(err).title);
    } finally {
      setRevealing(false);
    }
  }
  return <aside className="photo-review evidence" aria-label={title}>
    <div className="review-title">
      <h2>{title}</h2>
      <button className="talk-icon" aria-label="상세 닫기" disabled={busy} onClick={onClose}><X /></button>
    </div>
    <div className="review-scroll">
      {growth ? <Measurement item={item} /> : remnants ? <>
        {!review?.items.length && <p>{review?.reason_ko || "지운 앱의 남은 파일을 앱 관리 화면에서 확인할 수 있어요."}</p>}
        {!!review?.items.length && (
          <ul>{review.items.map(row => <li key={row.key}>
            <div><strong>{row.label}</strong><p>{row.evidence_ko}</p></div>
            {row.bytes != null && <span className="tnum text-xs steward-secondary whitespace-nowrap">{formatBytesSummaryKo(row.bytes, "iec")}</span>}
          </li>)}</ul>
        )}
        {onOpenStorageTab && (
          <div className="pt-3">
            <button
              type="button"
              className="steward-button steward-primary"
              disabled={busy}
              onClick={() => onOpenStorageTab("apps")}
              data-testid="evidence-open-apps-btn"
            >
              앱 관리에서 정리하기
            </button>
          </div>
        )}
      </> : <>
        {!review?.items.length && <p>{review?.reason_ko || "지금 확인할 수 있는 항목이 없어요."}</p>}
        {error && <p role="alert">{error}</p>}
        <ul>{review?.items.map(row => <li key={row.key}>
          <div><strong>{row.label}</strong><p>{row.evidence_ko}</p></div>
          <button disabled={busy || revealing} aria-label={row.label + " Finder에서 보기"}
            title="Finder에서 보기" className="talk-icon" onClick={() => void reveal(row.key)}><FolderSearch /></button>
        </li>)}</ul>
      </>}
    </div>
  </aside>;
}
