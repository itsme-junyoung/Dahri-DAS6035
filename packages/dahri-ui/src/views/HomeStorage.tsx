import { ChevronDown, ChevronRight, HardDrive, TrendingUp } from "lucide-react";
import { useEffect, useState } from "react";
import { DahriApiError, getGrowthSuggestions, previewCleanNow, runCleanNow } from "../lib/apiClient";
import { formatBytesSummaryKo } from "../lib/format";
import type { CleanNowPreview, CleanNowResult, GrowthSuggestions } from "../lib/types";
import type { PersonalHomeProps } from "./PersonalHome";
import "./HomeStorage.css";

type Props = Pick<PersonalHomeProps, "refreshSeq" | "onOpenStorageTab"> & {
  disabled: boolean;
  compact: boolean;
  setBusy: (busy: boolean) => void;
};

type State =
  | { phase: "checking" | "running" }
  | { phase: "failed"; message: string }
  | { phase: "ready"; preview: CleanNowPreview }
  | { phase: "done"; result: CleanNowResult };

function size(bytes: number) {
  return formatBytesSummaryKo(bytes, "iec");
}

function CleanResult({ result }: { result: CleanNowResult }) {
  const { deleted_count, deleted_bytes, skipped_count, free_delta_bytes: delta } = result;
  return <>
    {deleted_count === 0 ? <strong>{skipped_count}개 모두 건너뛰었습니다.</strong> : <>
      <strong>{deleted_count}개 삭제 · {size(deleted_bytes)}</strong>
      {skipped_count > 0 && <span> · {skipped_count}개 건너뜀</span>}
    </>}
    <p>여유 공간 변화 {delta == null || !Number.isFinite(delta) ? "미확인" : (delta < 0 ? "−" : delta > 0 ? "+" : "") + size(Math.abs(delta))}</p>
  </>;
}

function validPreview(preview: CleanNowPreview) {
  if (!Array.isArray(preview?.groups) || typeof preview.partial !== "boolean") return false;
  if (!preview.groups.length) return preview.token === null;
  return typeof preview.token === "string" && !!preview.token.trim() && preview.groups.every(group =>
    group.label?.trim() && Number.isSafeInteger(group.count) && group.count > 0 &&
    Number.isSafeInteger(group.bytes) && group.bytes > 0);
}

function useCacheCleanup(setBusy: Props["setBusy"]) {
  const [state, setState] = useState<State>({ phase: "checking" });
  useEffect(() => {
    if (state.phase !== "checking") return;
    const controller = new AbortController();
    void previewCleanNow(controller.signal).then(preview => {
      if (controller.signal.aborted) return;
      if (!validPreview(preview)) throw new Error("Invalid cache preview");
      setState({ phase: "ready", preview });
    }).catch(() => {
      if (!controller.signal.aborted) setState({ phase: "failed", message: "캐시를 점검하지 못했습니다." });
    });
    return () => controller.abort();
  }, [state.phase]);

  async function run(token: string) {
    setBusy(true);
    setState({ phase: "running" });
    try {
      const result = await runCleanNow(token);
      if (![result.deleted_count, result.deleted_bytes, result.skipped_count].every(n => Number.isSafeInteger(n) && n >= 0)) {
        throw new Error("Unknown cleanup result");
      }
      setState({ phase: "done", result });
    } catch (error) {
      setState({ phase: "failed", message: error instanceof DahriApiError && error.status === 403
        ? "정리 요청이 만료되었거나 유효하지 않습니다. 다시 점검해 주세요."
        : "정리 결과를 확인하지 못했습니다." });
    } finally {
      setBusy(false);
    }
  }

  const preview = state.phase === "ready" ? state.preview : undefined;
  const token = preview?.token;
  const amount = token && preview ? size(preview.groups.reduce((sum, group) => sum + group.bytes, 0)) : undefined;
  return { state, token, preview, amount, run, check: () => setState({ phase: "checking" }) };
}

function CacheCleanup({ cache, disabled }: { cache: ReturnType<typeof useCacheCleanup>; disabled: boolean }) {
  const { state, token, preview, amount, run, check } = cache;
  return <section aria-label="캐시 정리" aria-live="polite">
    <HardDrive size={20} aria-hidden="true" />
    <div>
      {state.phase === "checking" && <p>캐시를 점검합니다.</p>}
      {state.phase === "running" && <p>캐시를 정리합니다.</p>}
      {state.phase === "failed" && <p>{state.message}</p>}
      {state.phase === "done" && <CleanResult result={state.result} />}
      {preview && (token ? <>
        <strong className="cache-amount">{amount}</strong> 캐시 정리 가능
        <p className="cache-groups">{preview.groups.map(group => <span key={group.label}>{group.label} {group.count}개</span>)}</p>
        <p id="clean-now-warning">다시 만들 수 있는 캐시만 삭제합니다. 되돌릴 수 없습니다.</p>
      </> : <p>{preview.partial ? "확인한 범위에 정리할 캐시가 없습니다." : "지금 정리할 캐시가 없습니다."}</p>)}
      {preview?.partial && <p className="cache-note">일부 캐시만 점검했습니다.</p>}
    </div>
    {token ? <button className="talk-primary" aria-describedby="clean-now-warning" disabled={disabled}
      onClick={() => void run(token)}>지금 정리</button> :
      state.phase !== "checking" && state.phase !== "running" &&
      <button disabled={disabled} onClick={check}>다시 점검</button>}
  </section>;
}

const storageKey = "dahri-deferred-growth";
function readDeferred(): string[] {
  try {
    const ids = JSON.parse(window.localStorage.getItem(storageKey) ?? "[]");
    if (Array.isArray(ids)) return ids.filter(id => typeof id === "string");
  } catch { /* Local storage may be restricted. */ }
  return [];
}

const measured = new Intl.DateTimeFormat("ko-KR", {
  month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

function useGrowth(refreshSeq: number) {
  const [growth, setGrowth] = useState<GrowthSuggestions | null>();
  const [attempt, setAttempt] = useState(0);
  const [deferred, setDeferred] = useState(readDeferred);
  const [selected, setSelected] = useState<string>();
  useEffect(() => {
    const controller = new AbortController();
    void getGrowthSuggestions(controller.signal).then(data => {
      if (controller.signal.aborted) return;
      if (!Array.isArray(data?.items) || data.items.some(row =>
        !Number.isFinite(Date.parse(row.previous_at)) || !Number.isFinite(Date.parse(row.measured_at)))) {
        throw new Error("Invalid growth measurements");
      }
      setGrowth(data);
    }).catch(() => {
      if (!controller.signal.aborted) setGrowth(null);
    });
    return () => controller.abort();
  }, [refreshSeq, attempt]);

  const items = growth?.items?.filter(row => !deferred.includes(row.id)) ?? [];
  const index = Math.max(0, items.findIndex(row => row.id === selected));
  const item = items[index];
  const defer = () => {
    const ids = [...deferred.slice(-99), item.id];
    setDeferred(ids);
    try { window.localStorage.setItem(storageKey, JSON.stringify(ids)); }
    catch { /* Keep this session's selection. */ }
  };
  const retry = () => { setGrowth(undefined); setAttempt(value => value + 1); };
  const next = () => setSelected(items[(index + 1) % items.length].id);
  return { item, defer, index, total: items.length, next, retry, failed: growth === null };
}

export function HomeStorage({ compact, disabled, refreshSeq, setBusy, onOpenStorageTab }: Props) {
  const cache = useCacheCleanup(setBusy);
  const { item, defer, next, index, total, failed, retry } = useGrowth(refreshSeq);
  const [expanded, setExpanded] = useState(false);
  const open = !compact || expanded;
  return <div className="home-storage">
    {compact && <button className="storage-toggle" disabled={disabled} aria-expanded={open}
      onClick={() => setExpanded(!expanded)}>
      <HardDrive size={16} aria-hidden="true" />캐시 정리 {cache.amount}
      {item && <span>{item.label} +{size(item.delta_bytes)}</span>}
      <ChevronDown size={16} aria-hidden="true" />
    </button>}
    {open && <CacheCleanup cache={cache} disabled={disabled} />}
    {open && failed && <section aria-label="따리의 제안">
      <TrendingUp size={20} aria-hidden="true" />
      <p>사용량 변화를 확인하지 못했습니다.</p>
      <button disabled={disabled} onClick={retry}>사용량 다시 확인</button>
    </section>}
    {open && item && <section aria-label="따리의 제안">
      <TrendingUp size={20} aria-hidden="true" />
      <div>
        <strong>{item.label}</strong> <span className="growth-delta">+{size(item.delta_bytes)}</span>
        <p>{measured.format(new Date(item.previous_at))} – {measured.format(new Date(item.measured_at))} · 현재 {size(item.current_bytes)}</p>
        <p>{item.advice}</p>
        {total > 1 && <button className="growth-next" disabled={disabled} onClick={next}>
          다음 제안 ({index + 1}/{total})<ChevronRight size={13} aria-hidden="true" />
        </button>}
      </div>
      <div className="growth-actions">
        {onOpenStorageTab && <button disabled={disabled} onClick={() => onOpenStorageTab("overview")}>
          저장 공간 분석<ChevronRight size={14} aria-hidden="true" />
        </button>}
        <button disabled={disabled} onClick={defer}>이번 제안 보류</button>
      </div>
    </section>}
  </div>;
}
