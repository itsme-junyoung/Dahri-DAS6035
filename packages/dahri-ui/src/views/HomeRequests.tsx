import { ArrowUpRight, ChevronRight } from "lucide-react";
import { formatBytesSummaryKo } from "../components/steward/Sparkline";
import { parseMeasurementTime } from "../lib/format";
import type { StewardInsightItem } from "../lib/types";
import type { PersonalHomeProps } from "./PersonalHome";

export function growthAmount(item: StewardInsightItem) {
  const delta = item.delta_bytes;
  if (item.measurement_status === "unavailable" || delta == null) return;
  return (delta > 0 ? "+" : delta < 0 ? "−" : "") + formatBytesSummaryKo(delta);
}

export function growthSources(item: StewardInsightItem) {
  const payload = item.payload;
  if (!payload) return [];
  const { growth_started_at, growth_ended_at, growth_sources } = payload;
  if (item.measurement_status !== "complete" || !growth_started_at || !growth_ended_at) return [];
  const sources = item.subject_id === "volume:root" ? growth_sources ?? [] :
    (item.top_children ?? []).map(row => ({ label_ko: row.name, delta_bytes: row.delta_bytes ?? 0 }));
  return sources.filter(row => row.delta_bytes > 0).slice(0, 3);
}

export function isCache(item: StewardInsightItem) {
  return item.kind === "personal_suggestion" &&
    ["build_cache", "mole_growth", "cache_inactive"].includes(item.payload?.personal_topic ?? "");
}

export function requestFor(item: StewardInsightItem) {
  if (item.is_synthetic || item.status === "acted" || item.status === "dismissed") return;
  if (item.kind === "growth_spike") {
    const [lead] = growthSources(item);
    const value = lead ? `${lead.label_ko} +${formatBytesSummaryKo(lead.delta_bytes)}` : growthAmount(item);
    return {
      label: "저장 공간 증가",
      hint: [value, item.measurement_status === "partial" && "일부 측정"].filter(Boolean).join(" "),
    };
  }
  if (item.kind !== "personal_suggestion" || !item.payload) return;
  const { item_count, personal_topic, interval_days, current_bytes, delta_bytes } = item.payload;
  const hint = item_count == null ? "" : item_count + "장";
  switch (personal_topic) {
    case "screenshots_pending":
      return { label: "정리할 스크린샷 보여 줘", hint };
    case "screenshots_last_open":
      return { label: (interval_days ? interval_days + "일 넘게" : "오래") + " 안 연 스크린샷 보여 줘", hint };
    case "mole_growth":
      return { label: "늘어난 캐시", hint: delta_bytes ? "+" + formatBytesSummaryKo(delta_bytes) : "" };
    case "cache_inactive":
    case "build_cache":
      return { label: "빌드 캐시" + (item_count ? ` ${item_count}개` : ""),
        hint: current_bytes == null ? "" : formatBytesSummaryKo(current_bytes, "iec") };
    case "app_remnants":
      return {
        label: `${item.subject_label_ko || "지운 앱"} 남은 파일 정리`,
        hint: current_bytes == null ? "" : formatBytesSummaryKo(current_bytes, "iec"),
      };
  }
}

const attemptFormat = new Intl.DateTimeFormat("ko-KR", {
  month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

function storageCheck(status: PersonalHomeProps["stewardStatus"], error: string) {
  if (error) return "저장 공간 점검 상태를 불러오지 못했어요";
  if (!status) return "저장 공간 점검 상태를 확인하고 있어요";
  if (status.degraded_disk_full) return "자동 저장 공간 점검 · 디스크 공간이 부족해요";
  if (status.enabled === false) return "자동 저장 공간 점검이 꺼져 있어요";
  if (status.scheduler_running === false) return "자동 저장 공간 점검이 잠시 멈췄어요";
  if (!status.enabled || !status.scheduler_running) return "저장 공간 점검 상태를 확인할 수 없어요";

  // Both manual and scheduled attempts update last_tick_at.
  const tick = status.last_tick_at;
  if (tick == null) return "자동 저장 공간 점검 · 첫 점검을 기다리고 있어요";
  const date = parseMeasurementTime(tick);
  if (!date) return "자동 저장 공간 점검 · 점검 시각을 확인할 수 없어요";
  return `자동 저장 공간 점검 켜짐 · 최근 점검 시도 ${attemptFormat.format(date)}`;
}

interface GlanceProps extends Pick<PersonalHomeProps, "state" | "roots" | "count" | "sampleCount" | "onPrimary" | "onNews" |
  "onChanged" | "stewardStatus" | "stewardStatusError"> {
  noPendingRequests: boolean;
}

export function HomeGlance({ state, roots, count, sampleCount, onPrimary, onNews, onChanged,
  noPendingRequests, stewardStatus, stewardStatusError }: GlanceProps) {
  const unread = !stewardStatusError && stewardStatus?.unread_insight_count;
  const review = state === "review";
  const proposals = [count > sampleCount && `정리 제안 ${count - sampleCount}건`, sampleCount > 0 && `샘플 ${sampleCount}건`]
    .filter(Boolean).join(" · ");
  const news = unread ? `읽지 않은 알림 ${unread}건` : undefined;
  const quiet = state === "quiet" && noPendingRequests && !stewardStatusError;
  if (quiet && !roots.length) {
    const checkNeeded = !stewardStatus?.enabled || !stewardStatus.scheduler_running || stewardStatus.degraded_disk_full;
    return <div className="home-glance">
      <h1>Mac에서 무엇을 확인할까요?</h1>
      {checkNeeded && <p role="status">{storageCheck(stewardStatus, stewardStatusError)}</p>}
    </div>;
  }
  return <div className="home-glance">
    <h1>{review ? <><span>{proposals}</span>을 검토해 주세요</> : news ? news + "이 있어요" :
      quiet ? "검토할 파일이 없습니다" : "무엇을 도와드릴까요?"}</h1>
    <p role="status">{storageCheck(stewardStatus, stewardStatusError)}</p>
    <div className="home-links">
      {review && <button className="talk-primary" onClick={onPrimary}>제안 살펴보기</button>}
      {stewardStatusError && <button onClick={onChanged}>점검 상태 다시 확인</button>}
      <button onClick={() => onNews()} aria-label="알림 보기" aria-description={news}>
        {review && news && <small>{news}</small>}알림 보기<ChevronRight size={15} aria-hidden="true" />
      </button>
    </div>
  </div>;
}

interface Props extends Pick<PersonalHomeProps, "state" | "onSearch" | "onHistory"> {
  items: StewardInsightItem[];
  onModelSetup?: () => void;
  careRequest?: { label: string; open: () => void };
  select: (item: StewardInsightItem) => void;
}

export function HomeRequests({ state, onSearch, onHistory, items, select, careRequest, onModelSetup }: Props) {
  const rows: { label: string; hint?: string; subject?: string; open: () => void }[] = [];
  if (careRequest) rows.push({ ...careRequest, hint: "내용 보기" });
  const seen = new Set<string>();
  for (const item of items) {
    if (rows.length === (state === "review" ? 2 : 3)) break;
    if (item.severity === "urgent" || !["new", "queued", "notified"].includes(item.status)) continue;
    const request = requestFor(item);
    if (!request) continue;
    const key = (item.payload?.personal_topic ?? item.kind) + ":" + (item.subject_id || item.id);
    if (seen.has(key)) continue;
    seen.add(key);
    rows.push({ ...request, subject: item.subject_label_ko, open: () => select(item) });
  }
  return <div className="home-requests" role="group" aria-label="바로 부탁하기">
    {rows.map(({ label, hint, subject, open }, i) => {
      const duplicate = rows.some((row, j) => j !== i && row.label === label);
      const detail = [duplicate && subject, hint].filter(Boolean).join(" · ");
      return <button key={i} onClick={open} aria-label={label} aria-description={detail || undefined}>
        <ArrowUpRight size={16} aria-hidden="true" />{label}{detail && <small>{detail}</small>}
      </button>;
    })}
    <div className="home-shortcuts">
      <button onClick={onSearch}>파일 찾아 줘</button>
      <button onClick={() => onHistory()}>최근 정리 내역 보여 줘</button>
      {!rows.length && onModelSetup && <button onClick={onModelSetup}>자유 대화와 파일 분석용 AI 설정</button>}
    </div>
  </div>;
}
