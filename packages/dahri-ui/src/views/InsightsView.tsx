import { productScope } from "../lib/productScope";
import { useEffect, useRef, useState } from "react";
import { RefreshCw, SlidersHorizontal } from "lucide-react";
import { DahriMascot } from "../components/DahriMascot";
import { PersonalReviewDialog } from "../components/steward/PersonalReviewDialog";
import { StewardDialog } from "../components/steward/StewardDialog";
import { TrendPanel } from "../components/steward/TrendPanel";
import { InsightCard } from "../components/steward/InsightCard";
import { StewardSettingsPanel } from "../components/steward/StewardSettingsPanel";
import { isScreenshots } from "../lib/conversation";
import { parseMeasurementTime } from "../lib/format";
import { dahriApi } from "../lib/apiClient";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import type { CleanupSubTab, InsightBucket, InsightStatus, NotifyFn, RecipePreviewTarget, StewardInsightItem, StewardStatusResponse, StorageTab, WatchSubjectSummary } from "../lib/types";

const buckets: Record<InsightBucket, string> = { active: "확인 필요", snoozed: "보류 중", history: "지난 알림" };
const bucketOrder = Object.keys(buckets) as InsightBucket[];
function bucketFor(status: InsightStatus): InsightBucket {
  if (status === "snoozed") return "snoozed";
  return status === "dismissed" || status === "acted" ? "history" : "active";
}

interface Props {
  status: StewardStatusResponse | null;
  statusError?: string;
  focusId: string | null;
  refreshSeq: number;
  measuring: boolean;
  onMeasure: () => void;
  onChanged: () => void;
  onOpenStorage: () => void;
  onOpenStorageTab?: (tab: StorageTab, subtab?: CleanupSubTab) => void;
  onOpenNotificationSettings?: () => void;
  onConversation?: (item: StewardInsightItem, deepLink: boolean) => void;
  onOpenPlan?: (id: string) => Promise<boolean>;
  hasFileFolders?: boolean;
  hasDiagnosticFolders?: boolean;
  onOpenSetup?: () => void;
  onFindFiles?: () => void;
  findingFiles?: boolean;
  onOpenRecipePreview: (target: RecipePreviewTarget) => void;
  onNotify: NotifyFn;
}

export function InsightsView({ status, statusError, focusId, refreshSeq, measuring, onMeasure,
  onChanged, onOpenStorage, onOpenStorageTab, onOpenNotificationSettings, onConversation, onOpenPlan, hasFileFolders, hasDiagnosticFolders, onOpenSetup, onFindFiles, findingFiles, onOpenRecipePreview, onNotify }: Props) {
  const [review, setReview] = useState<StewardInsightItem | null>(null);
  const [trend, setTrend] = useState<StewardInsightItem | null>(null);
  const [bucket, setBucket] = useState<InsightBucket>("active");
  const [openSettings, setOpenSettings] = useState(false);
  const [items, setItems] = useState<StewardInsightItem[]>([]);
  const [subjects, setSubjects] = useState<WatchSubjectSummary[]>([]);
  const [subjectsLoaded, setSubjectsLoaded] = useState(false);
  const [subjectError, setSubjectError] = useState("");
  const [enabling, setEnabling] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [missingFocus, setMissingFocus] = useState(false);
  const resolved = useRef<string | null>(null);
  const scrolled = useRef<string | null>(null);

  useEffect(() => {
    let active = true;
    void dahriApi.listStewardSubjects().then((rows) => {
      if (active) { setSubjects(rows); setSubjectsLoaded(true); setSubjectError(""); }
    }).catch((err: unknown) => { if (active) { setSubjects([]); setSubjectError(formatApiErrorKo(err).title); } });
    return () => { active = false; };
  }, [refreshSeq]);

  useEffect(() => {
    let active = true;
    if (!focusId) { resolved.current = null; scrolled.current = null; }
    void Promise.all([
      dahriApi.listStewardInsights({ bucket }),
      focusId ? dahriApi.listStewardInsights({ id: focusId }) : Promise.resolve([]),
    ]).then(([list, exact]) => {
      if (!active) return;
      setError("");
      const item = exact[0];
      setMissingFocus(!!focusId && !item);
      if (focusId && item) {
        if (onConversation && isScreenshots(item) && item.id === focusId) {
          onConversation(item, true);
          return;
        }
        const actual = bucketFor(item.status);
        if (resolved.current !== focusId) {
          resolved.current = focusId;
          scrolled.current = null;
          if (bucket !== actual) { setBucket(actual); return; }
        }
        if (bucket === actual && !list.some((row) => row.id === item.id)) list = [item, ...list];
      }
      setItems(list);
      setLoading(false);
    }).catch((err: unknown) => { if (active) { setItems([]); setError(formatApiErrorKo(err).title); setLoading(false); } });
    return () => { active = false; };
  }, [bucket, focusId, refreshSeq]);

  useEffect(() => {
    if (!focusId || scrolled.current === focusId) return;
    const element = document.getElementById(`steward-insight-${focusId}`);
    if (!element) return;
    element.focus({ preventScroll: true });
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    element.scrollIntoView?.({ behavior: reduced ? "auto" : "smooth", block: "nearest" });
    scrolled.current = focusId;
  }, [focusId, items]);
  const enable = async () => {
    setEnabling(true);
    try {
      const config = await dahriApi.getStewardSettings();
      await dahriApi.updateStewardSettings({ ...config, enabled: true });
      setOpenSettings(false); onChanged(); onNotify("자동 저장 공간 점검을 켰어요.");
    } catch (err) { onNotify(formatApiErrorKo(err).title, "blocked"); }
    finally { setEnabling(false); }
  };
  const observing = status && status.watched_subject_count > 0 && subjectsLoaded &&
    !subjects.some((s) => !s.is_synthetic && (s.sparkline_points ?? []).filter((p) => p.status === "complete").length >= 2);
  const observed = subjects.filter((s) => !s.is_synthetic);
  const now = Date.now();
  const latestMeasurement = observed
    .flatMap((s) => {
      if (s.latest_status !== "complete" || !s.latest_measured_at) return [];
      const time = parseMeasurementTime(s.latest_measured_at);
      return time && time.getTime() <= now ? [s.latest_measured_at] : [];
    })
    .sort((a, b) => Date.parse(b) - Date.parse(a))[0];
  const incomplete = observed.some((s) => s.latest_status === "partial" || s.latest_status === "unavailable");
  const selectBucket = (next: InsightBucket) => {
    if (next !== bucket) { setLoading(true); setBucket(next); }
  };
  const empty = () => {
    if (bucket !== "active") return <p className="py-5 steward-secondary">
      {bucket === "snoozed" ? "보류 중인 알림이 없어요." : "지난 알림이 아직 없어요."}
    </p>;
    if (!status || (!subjectsLoaded && !statusError)) return <p className="py-5 steward-secondary">
      {status ? "점검 항목을 확인하고 있어요…" : "점검 상태를 확인하고 있어요…"}
    </p>;
    if (!status.enabled) return <div className="steward-panel p-5 space-y-2">
      <h2 className="font-semibold">자동 저장 공간 점검이 꺼져 있어요</h2>
      <p className="steward-secondary">용량이 갑자기 늘거나 정리할 때가 되면 알림을 받아 보세요.</p>
      <button type="button" className="steward-button" disabled={enabling} onClick={() => void enable()}>자동 점검 켜기</button>
    </div>;
    const setup = <div className="space-y-2">
      {productScope.screenshots && hasFileFolders === false && onOpenSetup && <p className="text-[13px] steward-secondary">스크린샷을 점검하려면 저장하는 폴더를 연결해 주세요.{" "}
        <button type="button" className="steward-link" onClick={onOpenSetup}>시작 가이드 열기</button></p>}
      {hasFileFolders && onFindFiles && <p className="text-[13px] steward-secondary">연결한 폴더의 기존 파일도 찾을 수 있어요.{" "}
        <button type="button" className="steward-link" disabled={findingFiles} onClick={onFindFiles}>{findingFiles ? "찾는 중…" : "새 파일 찾기"}</button></p>}
      {hasDiagnosticFolders === false && <p className="text-[13px] steward-secondary">빌드 폴더를 연결하면 정리 후보가 얼마나 늘었는지 확인해 드려요.{" "}
        <button type="button" className="steward-link" onClick={onOpenStorage}>저장 공간에서 폴더 연결</button></p>}
    </div>;
    if (incomplete) return <div className="steward-panel p-5 space-y-2">
      <h2 className="font-semibold">점검을 마치지 못했어요</h2>
      <p className="steward-secondary">‘지금 측정’을 눌러 다시 확인해 주세요.</p>
      {setup}
    </div>;
    if (observing) return <div className="steward-panel p-5 space-y-2">
      <h2 className="font-semibold">아직 지켜본 시간이 짧아요</h2>
      <p className="steward-secondary">기록이 쌓이면 어느 폴더나 앱이 빠르게 커지는지 알려 드릴게요.</p>
      {setup}
      <div className="flex flex-wrap gap-3 pt-1">
        <button type="button" className="steward-button" disabled={measuring} onClick={onMeasure}>지금 한 번 측정하기</button>
        <button type="button" className="steward-link" onClick={onOpenStorage}>저장 공간 추세 보기</button>
      </div>
    </div>;
    return <div className="steward-panel flex items-center gap-4 p-5">
      <DahriMascot size={44} state="happy" interactive={false} />
      <div className="space-y-2"><h2 className="font-semibold">새로 챙길 알림이 없어요</h2>{setup}</div>
    </div>;
  };

  return <div className="h-full overflow-y-auto p-6" data-testid="insights-view">
    <div className="mx-auto max-w-[1160px] space-y-4">
      <header className="flex items-center justify-between gap-3">
        <h1 className="text-[20px] font-semibold tracking-[-0.02em]">저장 공간 알림</h1>
        <div className="flex items-center gap-2">
          <button type="button" className="steward-button" disabled={measuring} onClick={onMeasure}>
            <RefreshCw size={13} className={measuring ? "animate-spin" : ""} />{measuring ? "측정 중…" : "지금 측정"}
          </button>
          <button
            type="button"
            className="steward-button"
            {...(onOpenNotificationSettings ? {} : { "aria-expanded": openSettings, "aria-controls": "steward-settings" })}
            onClick={() => (onOpenNotificationSettings ? onOpenNotificationSettings() : setOpenSettings(!openSettings))}
          >
            <SlidersHorizontal size={14} /> 알림 설정
          </button>
        </div>
      </header>
      {!onOpenNotificationSettings && openSettings && <StewardSettingsPanel subjects={subjects} notificationCountToday={status?.notifications_sent_today} onNotify={onNotify} onChanged={onChanged} />}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="tablist" aria-label="저장 공간 알림 필터" className="steward-segments">
          {bucketOrder.map((b, index) => <button key={b} type="button" role="tab" id={`steward-tab-${b}`}
            aria-selected={b === bucket} tabIndex={b === bucket ? 0 : -1} aria-controls="steward-feed"
            onKeyDown={(event) => {
              const next = event.key === "ArrowRight" ? bucketOrder[(index + 1) % bucketOrder.length]
                : event.key === "ArrowLeft" ? bucketOrder[(index + bucketOrder.length - 1) % bucketOrder.length]
                : event.key === "Home" ? "active" : event.key === "End" ? "history" : null;
              if (next) { event.preventDefault(); selectBucket(next); document.getElementById(`steward-tab-${next}`)?.focus(); }
            }} onClick={() => selectBucket(b)}>{buckets[b]}</button>)}
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs steward-secondary tnum">
          {latestMeasurement && <time dateTime={latestMeasurement}>
            최근 측정 {new Date(latestMeasurement).toLocaleString("ko-KR", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}
          </time>}
          {incomplete && (items.length > 0 || bucket !== "active") && <span className="text-[var(--pending)]">일부 항목 측정 미완료</span>}
          {status && (!status.enabled || !status.scheduler_running) && <span className="text-[var(--pending)]">
            {status.enabled ? "자동 측정 중지" : "자동 점검 꺼짐"}
          </span>}
        </div>
      </div>
      {missingFocus && <p className="steward-secondary">이 알림을 찾지 못했어요.</p>}
      {(error || statusError || subjectError) && <div role="alert" className="flex items-center gap-3 text-[var(--blocked)]">
        {error || statusError || subjectError}<button type="button" className="steward-link" onClick={onChanged}>다시 불러오기</button>
      </div>}
      <div role="tabpanel" id="steward-feed" aria-labelledby={`steward-tab-${bucket}`} aria-busy={loading}>
      {loading ? <p className="steward-secondary">알림을 불러오고 있어요…</p> :
        items.length ? <div className="grid gap-3">{items.map((item) => <InsightCard key={item.id} item={item}
          highlighted={item.id === focusId} subjectRecipe={subjects.find((s) => s.subject_id === item.subject_id && !s.is_synthetic)?.recipe_ids?.[0]}
          onOpenPersonalReview={item => onConversation && (isScreenshots(item) || (item.kind === "personal_suggestion" && item.payload?.personal_topic === "screenshots_last_open" && !item.is_synthetic)) ? onConversation(item, false) : setReview(item)} onOpenTrend={setTrend} onOpenRecipePreview={onOpenRecipePreview} onOpenStorage={onOpenStorage} onOpenStorageTab={onOpenStorageTab} onChanged={onChanged} onNotify={onNotify} />)}</div>
          : !error && !statusError && !subjectError && empty()}
      </div>
    </div>
    {review && !review.is_synthetic && <PersonalReviewDialog insight={review} onClose={() => setReview(null)}
      onOpenPlan={onOpenPlan ?? (async () => false)} onOpenRecipePreview={onOpenRecipePreview} onOpenStorageTab={onOpenStorageTab} onNotify={onNotify} />}
    {trend && <StewardDialog titleId="subject-trend-title" insightId={trend.id} onClose={() => setTrend(null)}>
      <TrendPanel subjectId={trend.subject_id} refreshSeq={refreshSeq} measuring={measuring} onMeasure={onMeasure} />
      <footer className="flex justify-end"><button type="button" className="steward-button" data-initial-focus onClick={() => setTrend(null)}>닫기</button></footer>
    </StewardDialog>}
  </div>;
}
