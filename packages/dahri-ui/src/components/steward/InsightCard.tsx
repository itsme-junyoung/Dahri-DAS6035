import { NotificationOffer } from "./MacNotifications";
import { useState } from "react";
import { Activity, AlarmClock, AlertTriangle, ChevronDown, Clock3, Files, FlaskConical, Repeat2, TrendingUp } from "lucide-react";
import { dahriApi } from "../../lib/apiClient";
import { parseMeasurementTime } from "../../lib/format";
import { formatApiErrorKo } from "../../lib/errorEmpathy";
import { ROUTINE_INTERVAL_DAYS, type CleanupRecipeId, type CleanupSubTab, type InsightActionRequest, type NotifyFn,
  type RecipePreviewTarget, type StewardInsightItem, type StorageTab } from "../../lib/types";
import { formatBytesSummaryKo, Sparkline } from "./Sparkline";

import { personalTopics } from "./PersonalReviewDialog";

const kinds = {
  personal_suggestion: { label: "관리 제안", icon: Files },
  growth_spike: { label: "용량 급증", icon: TrendingUp },
  volume_pressure: { label: "공간 부족", icon: AlertTriangle },
  churn_cycle: { label: "반복 패턴", icon: Repeat2 },
  routine_due: { label: "정리 알림", icon: AlarmClock },
};

interface Props {
  item: StewardInsightItem;
  highlighted?: boolean;
  subjectRecipe?: CleanupRecipeId;
  onOpenRecipePreview: (target: RecipePreviewTarget) => void;
  onOpenStorage: () => void;
  onOpenStorageTab?: (tab: StorageTab, subtab?: CleanupSubTab) => void;
  onOpenPersonalReview?: (item: StewardInsightItem) => void;
  onOpenTrend?: (item: StewardInsightItem) => void;
  onChanged: () => void;
  onNotify: NotifyFn;
}

export function InsightCard({ item, highlighted, subjectRecipe, onOpenRecipePreview, onOpenStorage, onOpenStorageTab, onOpenPersonalReview, onOpenTrend, onChanged, onNotify }: Props) {
  const [busy, setBusy] = useState(false);
  const [days, setDays] = useState(item.recommended_interval_days ?? 7);
  const { icon: Icon, label } = kinds[item.kind];
  const personal = item.kind === "personal_suggestion";
  const payload = item.payload;
  const topic = payload?.personal_topic;
  const projectCache = topic === "build_cache" && item.recommended_recipe_id === "path_quarantine";
  const agent = item.kind === "growth_spike" && item.subject_id.startsWith("path:agent_");
  const recipeId = item.recommended_recipe_id ?? (item.kind === "growth_spike" ? subjectRecipe : null);
  const archived = item.status === "dismissed" || item.status === "acted";
  const demo = item.is_synthetic;
  const mutedUndo = async () => {
    try {
      await dahriApi.patchStewardSubjectPrefs(item.subject_id, { muted: false });
      onChanged(); onNotify("이 대상의 알림을 다시 켰어요.");
    } catch (err) { onNotify(formatApiErrorKo(err).title, "blocked"); }
  };
  const act = async (req: InsightActionRequest) => {
    if (busy) return;
    setBusy(true);
    try {
      await dahriApi.applyStewardInsightAction(item.id, req);
      if (req.action === "mute_subject") {
        onNotify("이 대상의 알림을 껐어요.", "safe", { label: "알림 다시 켜기", onClick: () => void mutedUndo() });
      } else if (req.action === "accept_routine") {
        onNotify(`${req.interval_days}일마다 정리할 때를 알려 드릴게요.`);
      } else if (req.action === "snooze") {
        onNotify(req.snooze_hours === 168 ? "일주일 뒤에 다시 확인할게요." :
          personal ? "하루 뒤에 다시 확인할게요." : "이 저장 공간 알림을 하루 동안 보류해요.");
      } else if (req.action === "complete") {
        onNotify("처리 완료로 표시했어요. 같은 항목은 다시 제안하지 않아요.");
      }
      onChanged();
    } catch (err) { onNotify(formatApiErrorKo(err).title, "blocked"); }
    finally { setBusy(false); }
  };
  const inspect = () => {
    if (demo) return;
    if (personal) onOpenPersonalReview?.(item);
    else if (agent) onOpenTrend?.(item);
    else if (recipeId && item.kind !== "volume_pressure") {
      onOpenRecipePreview({ recipeId, subjectId: item.subject_id, insightId: item.id, routineId: payload?.routine_id ?? undefined });
    } else {
      onOpenStorage();
    }
    if (["new", "queued", "notified"].includes(item.status)) {
      void dahriApi.applyStewardInsightAction(item.id, { action: "inspect" }).then(onChanged)
        .catch((err: unknown) => onNotify(formatApiErrorKo(err).title, "blocked"));
    }
  };
  const sortedChildren = [...(item.top_children ?? [])].sort((a, b) =>
    Math.max(0, b.delta_bytes ?? 0) - Math.max(0, a.delta_bytes ?? 0) || b.bytes - a.bytes).slice(0, 3);
  return <article id={`steward-insight-${item.id}`} tabIndex={-1} aria-label={item.title_ko}
    className={`steward-panel p-4 space-y-2.5 ${highlighted ? "steward-selected-card" : ""}`}>
    <header className="flex items-center gap-2.5 flex-wrap">
      <span className={`steward-badge ${item.severity === "urgent" ? "!text-[var(--blocked)]" : ""}`}>
        <Icon size={14} /> {item.severity === "urgent" ? "긴급 · " : ""}{personal && topic ? personalTopics[topic].source : label}
      </span>
      {demo ? <span className="steward-badge steward-demo"><FlaskConical size={12} /> 데모 데이터</span> :
        item.measurement_status === "partial" && <span className="steward-badge"><Activity size={12} /> 부분 측정</span>}
      {payload?.completed_by_user && <span className="steward-badge">직접 처리 완료</span>}
      {!demo && item.measurement_status === "unavailable" && <span className="steward-badge">측정 불가</span>}
      {parseMeasurementTime(item.created_at) && <time className="ml-auto steward-secondary text-xs tnum" dateTime={item.created_at}>
        알림 시각{" "}
        {new Date(item.created_at).toLocaleString("ko-KR", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}
      </time>}
    </header>
    <div>
      {payload?.followup_count != null && <p className="text-xs steward-secondary mb-1">
        보류 후 다시 확인 · 보류 당시 {payload.followup_count}개 → 현재 {payload.item_count}개
      </p>}
      <h2 className="text-[16px] font-semibold tnum break-words">{item.title_ko}</h2>
      {projectCache &&
        <p className="mt-1 text-[13px] steward-secondary">알림 당시의 디스크 사용량이에요. 미리보기에는 파일 크기의 합을 표시해요.</p>}
      {Boolean(item.body_ko?.trim()) && <p className="mt-1 text-[14px] steward-secondary max-w-[68ch]">{item.body_ko}</p>}
    </div>
    {!personal && <div className="flex items-center flex-wrap gap-x-4 gap-y-1 text-xs steward-secondary">
      {item.window_label_ko && <span className="tnum">{item.window_label_ko}</span>}
      <Sparkline points={item.sparkline_points ?? []} labelKo={item.subject_label_ko} windowLabelKo="24시간" width={112} height={25} />
    </div>}
    {topic === "mole_growth" && payload?.baseline_bytes != null && payload?.current_bytes != null &&
      <p className="tnum text-[13px] steward-secondary">이전 {formatBytesSummaryKo(payload.baseline_bytes, "iec")} → 현재 {formatBytesSummaryKo(payload.current_bytes, "iec")}</p>}
    {!agent && !personal && sortedChildren.length > 0 && item.measurement_status !== "unavailable" && <ul className="border-t steward-divider pt-1 text-[13px]">
      {sortedChildren.map((child) => <li key={child.path} className="flex items-baseline justify-between gap-3 py-0.5">
        <span className="truncate" title={child.path}>{child.display_label_ko || child.name}</span>
        <span className="tnum shrink-0 steward-secondary">{child.delta_bytes != null && child.delta_bytes > 0
          ? `${item.measurement_status === "partial" ? "최소 " : ""}+${formatBytesSummaryKo(child.delta_bytes)}`
          : `${item.measurement_status === "partial" ? "현재 최소" : "현재"} ${formatBytesSummaryKo(child.bytes)}`}</span>
      </li>)}
    </ul>}
    {item.status === "snoozed" && item.snooze_until && <p className="steward-secondary text-xs">
      {personal && Date.parse(item.snooze_until) <= Date.now()
        ? "다시 확인할 예정이에요. 측정이 끝날 때까지 보류해요."
        : new Date(item.snooze_until).toLocaleString("ko-KR") + "까지 보류 중"}
    </p>}
    {!archived && !demo && item.kind === "volume_pressure" && <NotificationOffer topic="low" />}
    {!archived && <footer className="steward-card-footer flex flex-wrap items-center gap-x-3 gap-y-2 pt-1">
      {demo ? personal ? <span className="text-xs steward-secondary">예시 알림</span> : <button className="steward-button" type="button" onClick={onOpenStorage}>추세 보기</button>
        : item.kind === "churn_cycle" ? <>
          <span className="steward-select-wrap">
            <select aria-label="알림 주기" className="steward-input steward-select" value={days} disabled={busy}
              onChange={(event) => setDays(Number(event.target.value))}>
              {Array.from(new Set<number>([...ROUTINE_INTERVAL_DAYS, days])).sort((a, b) => a - b)
                .map((d) => <option key={d} value={d}>{d === 1 ? "매일" : `${d}일마다`}</option>)}
            </select>
            <ChevronDown size={14} strokeWidth={1.75} aria-hidden="true" className="steward-select-chevron" />
          </span>
          <button className="steward-button steward-primary" type="button" disabled={busy}
            onClick={() => void act({ action: "accept_routine", interval_days: days })}>{days}일마다 알림 받기</button>
          <button className="steward-link steward-footer-action" type="button" disabled={busy}
            onClick={() => void act({ action: "decline_routine" })}>괜찮아요</button>
        </> : <>
          {personal && topic === "app_remnants" && onOpenStorageTab ? (
            <>
              <button
                className="steward-button steward-primary"
                disabled={busy}
                type="button"
                onClick={() => {
                  onOpenStorageTab("apps");
                  if (["new", "queued", "notified"].includes(item.status)) {
                    void dahriApi.applyStewardInsightAction(item.id, { action: "inspect" }).then(onChanged)
                      .catch((err: unknown) => onNotify(formatApiErrorKo(err).title, "blocked"));
                  }
                }}
                data-testid={`insight-remnants-apps-${item.id}`}
              >
                앱 관리에서 정리하기
              </button>
              <button
                className="steward-button"
                disabled={busy}
                type="button"
                onClick={inspect}
              >
                남은 파일 확인하기
              </button>
            </>
          ) : (
            <button className="steward-button steward-primary" disabled={busy} type="button" onClick={() =>
              item.kind === "routine_due" && !recipeId
                ? void act({ action: "dismiss" })
                : inspect()}>
              {personal ? topic ? personalTopics[topic].action : "항목 검토" : agent ? "이 도구의 용량 추세 보기" : item.kind === "routine_due" ? recipeId ? "미리 보고 정리하기" : "이번 알림 마치기" :
                recipeId && item.kind !== "volume_pressure" ? "정리 미리보기" : "저장 공간 보기"}
            </button>
          )}
          {item.severity !== "urgent" && item.status !== "snoozed" && <button type="button" disabled={busy}
            className="steward-link steward-footer-action" onClick={() => void act({ action: "snooze" })}>
            <Clock3 size={13} aria-hidden="true" /> {personal ? "하루 뒤" : "나중에"}
          </button>}
          {personal && item.status === "snoozed" && <button type="button" disabled={busy}
            className="steward-link steward-footer-action" onClick={() => void act({ action: "unsnooze" })}>보류 취소</button>}
          {personal && item.status !== "snoozed" && <button type="button" disabled={busy}
            className="steward-link steward-footer-action" onClick={() => void act({ action: "snooze", snooze_hours: 168 })}>
            일주일 뒤
          </button>}
          {personal && <button type="button" disabled={busy} className="steward-link steward-footer-action"
            title="파일은 그대로 두고 이 항목을 다시 제안하지 않아요."
            onClick={() => void act({ action: "complete" })}>처리 완료</button>}
          {item.kind === "routine_due" && recipeId && <button type="button" disabled={busy}
            className="steward-link steward-footer-action" onClick={() => void act({ action: "dismiss" })}>이번에는 건너뛰기</button>}
          {item.kind !== "routine_due" && item.severity !== "urgent" && <button type="button" disabled={busy}
            className="steward-muted-action steward-footer-action" onClick={() => void act({ action: "mute_subject" })}>그만 알리기</button>}
          {!personal && item.status === "seen" && item.kind !== "routine_due" && <button type="button" disabled={busy}
            className="steward-muted-action steward-footer-action" onClick={() => void act({ action: "dismiss" })}>확인 마치기</button>}
        </>}
    </footer>}
  </article>;
}
