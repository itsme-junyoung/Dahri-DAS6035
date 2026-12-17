import { useEffect, useState } from "react";
import { dahriApi, DahriApiError } from "../../lib/apiClient";
import { formatApiErrorKo } from "../../lib/errorEmpathy";
import type { CleanupSubTab, NotifyFn, PersonalReviewItem, PersonalReviewResponse, PersonalTopic, RecipePreviewTarget, StewardInsightItem, StorageTab } from "../../lib/types";
import { formatBytesSummaryKo } from "./Sparkline";
import { StewardDialog } from "./StewardDialog";

export const personalTopics: Record<PersonalTopic, { source: string; action: string; heading: string }> = {
  screenshots_pending: { source: "분류 대기 목록", action: "분류 미리보기", heading: "분류를 기다리는 스크린샷" },
  screenshots_last_open: { source: "macOS 열기 기록", action: "스크린샷 보기", heading: "마지막으로 연 지 오래된 스크린샷" },
  mole_growth: { source: "시스템·앱 캐시", action: "늘어난 항목 보기", heading: "용량이 늘어난 정리 후보" },
  build_cache: { source: "빌드 캐시", action: "캐시 검토", heading: "정리할 수 있는 빌드 캐시" },
  cache_inactive: { source: "Docker 빌드 캐시 사용 기록", action: "오래된 캐시 보기", heading: "마지막으로 쓴 지 오래된 캐시" },
  memory_pressure: { source: "시스템 메모리 여유", action: "원인 보기", heading: "메모리 여유가 계속 부족해요" },
  app_remnants: { source: "앱 정리 감시", action: "남은 파일 확인하기", heading: "지운 앱의 남은 파일" },
};

function reviewError(err: unknown) {
  return err instanceof DahriApiError && err.status === 404
    ? "이 저장 공간 알림을 찾을 수 없어요. 알림에서 최신 목록을 확인해 주세요."
    : formatApiErrorKo(err).title;
}

interface Props {
  insight: StewardInsightItem;
  onClose: () => void;
  onOpenPlan: (id: string) => Promise<boolean>;
  onOpenRecipePreview: (target: RecipePreviewTarget) => void;
  onOpenStorageTab?: (tab: StorageTab, subtab?: CleanupSubTab) => void;
  onNotify: NotifyFn;
}

export function PersonalReviewDialog({ insight, onClose, onOpenPlan, onOpenRecipePreview, onOpenStorageTab, onNotify }: Props) {
  const [review, setReview] = useState<PersonalReviewResponse | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const topic = insight.payload?.personal_topic;
  const recipeId = insight.recommended_recipe_id;
  const items = review?.items ?? [];
  const chosen = items.filter((item) => selected.includes(item.key));
  const pending = topic === "screenshots_pending";
  const finder = topic === "screenshots_last_open";
  const remnants = topic === "app_remnants";
  const cleanup = !pending && !finder && !remnants && !!recipeId;
  const canSelect = (item: PersonalReviewItem) => cleanup && (recipeId === "path_quarantine" ? !!item.path : !!item.cache_id);
  useEffect(() => {
    let current = true;
    setReview(null); setError(""); setSelected([]);
    void dahriApi.getStewardPersonalReview(insight.id).then((data) => {
      if (current) setReview(data);
    }).catch((err: unknown) => { if (current) setError(reviewError(err)); });
    return () => { current = false; };
  }, [insight.id, revision]);

  const openPlan = async (planId: string) => {
    setBusy(true); setError("");
    try {
      const fresh = await dahriApi.getStewardPersonalReview(insight.id);
      setReview(fresh);
      if (!fresh.items.some((item) => item.plan_id === planId) || !await onOpenPlan(planId)) {
        setError("이 분류 계획은 대기 목록에서 빠졌어요. 항목을 다시 확인해 주세요.");
        return;
      }
      onClose();
    } catch (err) { setError(reviewError(err)); }
    finally { setBusy(false); }
  };
  const reveal = async (item: PersonalReviewItem) => {
    setBusy(true); setError("");
    try {
      const result = await dahriApi.revealStewardPersonalItem(insight.id, item.key);
      if (result.executed) onNotify("Finder에서 파일을 표시했어요.");
      else setError("Finder에서 파일을 열 수 없어요. 항목을 다시 확인해 주세요.");
    } catch (err) { setError(reviewError(err)); }
    finally { setBusy(false); }
  };
  const preview = () => {
    if (!recipeId || !chosen.length) return;
    onClose();
    onOpenRecipePreview({ recipeId, insightId: insight.id, subjectId: insight.subject_id, personalItems: chosen });
  };
  const groups = new Map<string, PersonalReviewItem[]>();
  if (pending) for (const item of items) {
    const id = item.plan_id ?? "";
    const group = groups.get(id);
    if (group) group.push(item); else groups.set(id, [item]);
  }
  const singlePlan = groups.size === 1 ? Array.from(groups.keys())[0] : undefined;
  const details = (item: PersonalReviewItem) => <span className="min-w-0 flex-1">
    <span className="block break-all text-sm font-medium">{item.label}</span>
    <span className="block mt-0.5 text-xs leading-relaxed steward-secondary">{item.evidence_ko}</span>
  </span>;

  return <StewardDialog titleId="personal-review-title" insightId={insight.id} onClose={onClose} busy={busy}>
    <header>
      <h2 id="personal-review-title" className="text-lg font-semibold">{topic ? personalTopics[topic].heading : "항목 검토"}</h2>
      {review && items.length > 0 && <p className="text-[13px] mt-1 steward-secondary">
        {pending ? "분류 계획을 열면 함께 처리할 다른 파일도 보여요. 승인하면 그 계획에 있는 파일 전체에 적용돼요."
          : finder ? "macOS가 기록한 마지막 열기 날짜예요. Finder에서 파일을 확인할 수 있어요."
          : remnants ? "지운 앱의 남은 캐시·설정 파일을 앱 관리 화면에서 확인하고 Finder 휴지통으로 옮길 수 있어요."
          : cleanup ? "정리하고 싶은 항목을 고르세요. 다음 화면에서 범위와 효과를 확인할 수 있어요."
          : topic === "cache_inactive" ? "마지막 사용 기록은 확인했어요. 현재 Docker에서는 선택한 항목만 정리할 수 없어 목록만 보여 드려요."
          : "최근 측정에서 확인한 항목이에요. 지금은 이 범위로 실행할 수 있는 정리 방법이 없어요."}
      </p>}
    </header>
    {!review && !error && <p role="status" className="steward-secondary">현재 항목을 확인하고 있어요…</p>}
    {review?.reason_ko && <p role="status" className="text-sm steward-secondary">{review.reason_ko}</p>}
    {review && !items.length && !review.reason_ko && <p role="status" className="text-sm steward-secondary">지금 확인할 항목이 없어요. 다음 측정에서 다시 살펴볼게요.</p>}
    {pending && Array.from(groups, ([id, rows]) => <section key={id} className="space-y-2">
      <ul className="divide-y divide-[var(--border-hairline)] steward-divider border-y">{rows.map((item) => <li key={item.key} className="flex items-center gap-3 py-2">{details(item)}</li>)}</ul>
      {id && !singlePlan && <button type="button" className="steward-button" disabled={busy}
        onClick={() => void openPlan(id)}>스크린샷 {rows.length}장 분류 계획 보기</button>}
    </section>)}
    {!pending && items.length > 0 && <ul aria-label="확인할 항목" className="border-y divide-y divide-[var(--border-hairline)] steward-divider">
      {items.map((item) => {
        const selectable = canSelect(item);
        return <li key={item.key} className="flex items-center gap-3 py-2.5">
          {selectable ? <label className="min-w-0 flex-1 flex items-start gap-2.5 cursor-pointer">
            <input className="mt-1 accent-[var(--accent)]" type="checkbox" disabled={busy} checked={selected.includes(item.key)}
              aria-label={item.label} onChange={(event) => setSelected((keys) => event.target.checked
                ? [...keys, item.key] : keys.filter((key) => key !== item.key))} />{details(item)}
          </label> : details(item)}
          {item.bytes != null && <span className="tnum text-xs steward-secondary whitespace-nowrap">{formatBytesSummaryKo(item.bytes, "iec")}</span>}
          {finder && <button type="button" disabled={busy} className="steward-button shrink-0"
            aria-label={`${item.label} Finder에서 보기`} onClick={() => void reveal(item)}>Finder에서 보기</button>}
        </li>;
      })}
    </ul>}
    {error && <div role="alert" className="space-y-1 text-[13px]"><p className="text-[var(--blocked)]">{error}</p>
      <button type="button" className="steward-link" disabled={busy} onClick={() => setRevision((n) => n + 1)}>항목 다시 확인</button>
    </div>}
    <footer className="flex flex-wrap items-center justify-end gap-2">
      {cleanup && items.length > 0 && <span aria-live="polite" className="mr-auto text-xs steward-secondary tnum">{chosen.length}개 선택</span>}
      <button type="button" data-initial-focus disabled={busy} className="steward-button" onClick={onClose}>닫기</button>
      {singlePlan && <button type="button" className="steward-button steward-primary" disabled={busy}
        onClick={() => void openPlan(singlePlan)}>분류 계획 보기</button>}
      {remnants && onOpenStorageTab && (
        <button
          type="button"
          className="steward-button steward-primary"
          disabled={busy}
          onClick={() => {
            onClose();
            onOpenStorageTab("apps");
          }}
          data-testid="remnants-open-apps-btn"
        >
          앱 관리에서 정리하기
        </button>
      )}
      {items.some(canSelect) &&
        <button type="button" disabled={busy || !chosen.length} className="steward-button steward-primary" onClick={preview}>선택한 항목 미리보기</button>}
    </footer>
  </StewardDialog>;
}
