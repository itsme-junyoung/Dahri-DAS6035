import { ChartColumn, ChevronDown, ChevronRight, HardDrive, TrendingUp } from "lucide-react";
import { useEffect, useState } from "react";
import { DahriApiError, getStorageProposals, previewCleanNow, previewOllamaUpdate, previewTools, removeOllamaUpdate, reviewWorktrees, runCleanNow, runTool } from "../lib/apiClient";
import { formatBytesSummaryKo } from "../lib/format";
import type { CleanNowPreview, CleanNowResult, StorageProposals, ToolPreview, ToolResult, UpdatePreview, WorktreeSummary } from "../lib/types";
import type { PersonalHomeProps } from "./PersonalHome";
import { NotificationOffer } from "../components/steward/MacNotifications";
import { CacheExclusions } from "./CacheExclusions";
import "./HomeStorage.css";

type Props = Pick<PersonalHomeProps, "refreshSeq" | "onOpenStorageTab" | "onHistory"> & {
  disabled: boolean;
  compact: boolean;
  setBusy: (busy: boolean) => void;
};

type State =
  | { phase: "checking" | "running" }
  | { phase: "failed"; message: string; unknownResult?: boolean }
  | { phase: "ready"; preview: CleanNowPreview }
  | { phase: "done"; result: CleanNowResult };

function size(bytes: number) {
  return formatBytesSummaryKo(bytes, "iec");
}

function spaceChange(delta: number | null | undefined) {
  return delta == null || !Number.isFinite(delta) ? "미확인"
    : (delta < 0 ? "−" : delta > 0 ? "+" : "") + size(Math.abs(delta));
}

function CleanResult({ result, installer = false }: { result: CleanNowResult; installer?: boolean }) {
  const { deleted_count, deleted_bytes, skipped_count, free_delta_bytes: delta } = result;
  return <>
    {deleted_count === 0 && !result.unrestored_files && !result.unrestored_stores ? <strong>{skipped_count}개 모두 건너뛰었습니다.</strong> : <>
      <strong>{deleted_count}개 삭제 · {size(deleted_bytes)}</strong>
      {skipped_count > 0 && <span> · {skipped_count}개 건너뜀</span>}
    </>}
    <p>여유 공간 변화 {spaceChange(delta)}</p>
    {!installer && !!result.deleted_groups?.length && <details className="cache-groups">
      <summary>삭제한 캐시 보기</summary>
      {result.deleted_groups.map(row => <span key={row.label}>{row.label} · {row.count}개 · {size(row.bytes)}</span>)}
    </details>}
    {!!result.interrupted_stores && <p className="cache-note">정리 도중 중단된 캐시 저장소 {result.interrupted_stores}개</p>}
    {!!result.unrestored_files && <p className="cache-note">원래 이름으로 복구하지 못한 파일 {result.unrestored_files}개</p>}
    {!!result.unrestored_stores && <p className="cache-note">원래 위치로 복구하지 못한 저장소 {result.unrestored_stores}개</p>}
  </>;
}

function validPreview(preview: CleanNowPreview) {
  if (!Array.isArray(preview?.groups) || typeof preview.partial !== "boolean") return false;
  if (!preview.groups.length) return preview.token === null;
  return typeof preview.token === "string" && !!preview.token.trim() && preview.groups.every(group =>
    group.label?.trim() && Number.isSafeInteger(group.count) && group.count > 0 &&
    Number.isSafeInteger(group.bytes) && group.bytes > 0);
}

function cleanupFailure(error: unknown, stage: "preview" | "run"): State {
  if (error instanceof DahriApiError) {
    if (error.status === 409) {
      return { phase: "failed", message: "다른 정리 작업이 진행 중입니다." };
    }
    if (stage === "run" && error.status === 403) {
      return { phase: "failed", message: "점검 결과가 만료됐습니다. 다시 점검하세요." };
    }
    if (stage === "preview" && error.apiError.details?.subcode === "E_CACHE_OPEN_FILES_INCOMPLETE") {
      return { phase: "failed", message: "열린 파일을 확인하지 못했습니다." };
    }
  }
  return stage === "run"
    ? { phase: "failed", message: "정리 결과를 확인하지 못했습니다.", unknownResult: true }
    : { phase: "failed", message: "캐시를 점검하지 못했습니다." };
}

function useCacheCleanup(setBusy: Props["setBusy"]) {
  const [state, setState] = useState<State>({ phase: "checking" });
  useEffect(() => {
    // A menu-bar cleanup invalidates an open Home preview. Keep our own receipt.
    const invalidate = () => setState(current => current.phase === "ready" ? { phase: "checking" } : current);
    window.addEventListener("dahri:cache-changed", invalidate);
    return () => window.removeEventListener("dahri:cache-changed", invalidate);
  }, []);
  useEffect(() => {
    if (state.phase !== "checking") return;
    const controller = new AbortController();
    void previewCleanNow(controller.signal).then(preview => {
      if (controller.signal.aborted) return;
      if (!validPreview(preview)) throw new Error("Invalid cache preview");
      setState({ phase: "ready", preview });
    }).catch(error => {
      if (controller.signal.aborted) return;
      setState(cleanupFailure(error, "preview"));
    });
    return () => controller.abort();
  }, [state.phase]);

  async function run(token: string) {
    if (!preview || preview.token !== token) return;
    setBusy(true);
    setState({ phase: "running" });
    try {
      const result = await runCleanNow(token);
      const { deleted_count, deleted_bytes, skipped_count, unrestored_files = 0 } = result;
      if (![deleted_count, deleted_bytes, skipped_count, unrestored_files].every(n => Number.isSafeInteger(n) && n >= 0)
        || deleted_count + skipped_count + unrestored_files !== preview.groups.reduce((n, group) => n + group.count, 0)
        || deleted_bytes > preview.groups.reduce((n, group) => n + group.bytes, 0)
        || (deleted_count === 0) !== (deleted_bytes === 0)) {
        throw new Error("Unknown cleanup result");
      }
      setState({ phase: "done", result });
    } catch (error) {
      setState(cleanupFailure(error, "run"));
    } finally {
      setBusy(false);
    }
  }

  const preview = state.phase === "ready" ? state.preview : undefined;
  const token = preview?.token;
  const amount = token && preview ? size(preview.groups.reduce((sum, group) => sum + group.bytes, 0)) : undefined;
  return { state, token, preview, amount, run, check: () => setState({ phase: "checking" }) };
}

const categories: Record<string, string> = {
  browser: "브라우저", desktop: "데스크톱 앱", graphics: "그래픽 및 코드",
  package: "패키지 다운로드", compiler: "컴파일 캐시", developer: "개발 도구", system: "시스템 사용자 캐시",
};

function CacheGroups({ groups }: Pick<CleanNowPreview, "groups">) {
  const rows = new Map<string, typeof groups>();
  for (const group of groups) {
    const key = group.category ?? "package";
    if (!rows.has(key)) rows.set(key, []);
    rows.get(key)!.push(group);
  }
  return <details className="cache-groups">
    <summary>정리 항목 · {groups.reduce((n, group) => n + group.count, 0)}개</summary>
    {[...rows].map(([key, items]) => <div key={key}>
      <b>{categories[key] ?? key} · {size(items.reduce((n, item) => n + item.bytes, 0))}</b>
      {items.map(group => <span key={group.label}>{group.label} {group.count}개 · {size(group.bytes)}</span>)}
    </div>)}
  </details>;
}

function CacheCleanup({ cache, disabled, onHistory }: { onHistory: Props["onHistory"]; cache: ReturnType<typeof useCacheCleanup>; disabled: boolean }) {
  const { state, token, preview, amount, run, check } = cache;
  return <section aria-label="캐시 정리" aria-live="polite">
    <HardDrive size={20} aria-hidden="true" />
    <div>
      <h2>{state.phase === "checking" ? "캐시 점검 중" : state.phase === "running" ? "캐시 정리 중"
        : state.phase === "done" ? "캐시 정리 결과" : token ? "정리 가능한 캐시" : "캐시 정리"}</h2>
      {state.phase === "failed" && <p>{state.message}</p>}
      {state.phase === "failed" && state.unknownResult &&
        <button onClick={() => onHistory()} disabled={disabled}>정리 내역 보기</button>}
      {state.phase === "done" && <CleanResult result={state.result} />}
      {preview && (token ? <>
        <strong id="clean-now-amount" className="cache-amount">{amount}</strong>
        <CacheGroups groups={preview.groups} />
        <p id="clean-now-warning">영구 삭제</p>
      </> : !preview.partial && <p>정리할 캐시가 없습니다.</p>)}
      {preview?.partial && <p className="cache-note">일부 캐시만 점검했습니다.</p>}
    </div>
    {token ? <button className="talk-primary" aria-describedby="clean-now-amount clean-now-warning" disabled={disabled}
      onClick={() => void run(token)}>캐시 정리하기</button> :
      state.phase !== "checking" && state.phase !== "running" &&
      <button disabled={disabled} onClick={check}>다시 점검</button>}
    {preview && (token || !!preview.exclusions?.length) && <div className="cache-review">
      <CacheExclusions rows={preview.exclusions} />
      {preview.exclusions?.some(row => row.reason === "busy" && row.action === "recheck" &&
        ["Chrome", "Arc", "Dia", "Brave", "Vivaldi", "Claude", "Cursor", "VS Code", "Codex"].includes(row.label)) &&
        <NotificationOffer topic="cache" />}
      {token && <button disabled={disabled} onClick={check}>다시 점검</button>}
    </div>}
  </section>;
}

function InstallerProposal({ disabled, setBusy, onHistory, refreshSeq }: Pick<Props, "disabled" | "setBusy" | "onHistory" | "refreshSeq">) {
  const [item, setItem] = useState<UpdatePreview>();
  const [review, setReview] = useState(false);
  const [state, setState] = useState<State>();
  useEffect(() => {
    if (state) return;
    const controller = new AbortController();
    setItem(undefined);
    setReview(false);
    void previewOllamaUpdate(controller.signal).then(data => {
      if (!controller.signal.aborted && data?.token && data.version && Number.isSafeInteger(data.bytes) && data.bytes > 0) {
        setItem(data);
      }
    }).catch(() => { /* No evidence, no proposal. */ });
    return () => controller.abort();
  }, [refreshSeq, state]);

  async function remove(proposal: UpdatePreview) {
    setBusy(true);
    setState({ phase: "running" });
    try {
      const result = await removeOllamaUpdate(proposal.token);
      if (!((result.deleted_count === 1 && result.deleted_bytes === proposal.bytes && !result.skipped_count)
        || (result.deleted_count === 0 && result.deleted_bytes === 0 && (result.skipped_count === 1 || result.unrestored_files === 1)))) {
        throw new Error("Invalid installer receipt");
      }
      setState({ phase: "done", result });
    } catch (error) {
      setState(cleanupFailure(error, "run"));
    } finally { setBusy(false); }
  }

  if (!item) return null;
  return <section aria-label="Ollama 설치 파일" aria-live="polite">
    <HardDrive size={20} aria-hidden="true" />
    <div>
      <h2>Ollama 설치 파일</h2>
      {!state && <p>{item.version} · {size(item.bytes)}{review && " · Ollama-darwin.zip"}</p>}
      {state?.phase === "running" && <p>설치 파일 삭제 중</p>}
      {state?.phase === "done" && <CleanResult result={state.result} installer />}
      {state?.phase === "failed" && <p>{state.message}</p>}
    </div>
    {!state ? <div className="growth-actions">
      {review ? <button disabled={disabled} onClick={() => void remove(item)}>ZIP 영구 삭제</button>
        : <button disabled={disabled} onClick={() => setReview(true)}>검토하기</button>}
      <button disabled={disabled} onClick={() => review ? setReview(false) : setItem(undefined)}>{review ? "취소" : "나중에"}</button>
    </div> : state.phase === "failed" && (state.unknownResult ?
      <button disabled={disabled} onClick={() => onHistory()}>정리 내역 보기</button> :
      <button disabled={disabled} onClick={() => setState(undefined)}>다시 점검</button>)}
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

function useProposals(refreshSeq: number) {
  const [proposals, setProposals] = useState<StorageProposals | null>();
  const [attempt, setAttempt] = useState(0);
  const [deferred, setDeferred] = useState(readDeferred);
  const [selected, setSelected] = useState<string>();
  useEffect(() => {
    const controller = new AbortController();
    void getStorageProposals(controller.signal).then(data => {
      if (controller.signal.aborted) return;
      if (!Array.isArray(data?.items) || data.items.some(row =>
        !row.id || !row.summary || !Array.isArray(row.evidence))) {
        throw new Error("Invalid proposal");
      }
      setProposals(data);
    }).catch(() => {
      if (!controller.signal.aborted) setProposals(null);
    });
    return () => controller.abort();
  }, [refreshSeq, attempt]);

  const items = proposals?.items?.filter(row => !deferred.includes(row.id)) ?? [];
  const index = Math.max(0, items.findIndex(row => row.id === selected));
  const item = items[index];
  const defer = () => {
    const ids = [...deferred, item.id];
    setDeferred(ids);
    try { window.localStorage.setItem(storageKey, JSON.stringify(ids)); }
    catch { /* Keep this session's selection. */ }
  };
  const retry = () => { setProposals(undefined); setAttempt(value => value + 1); };
  const next = () => setSelected(items[(index + 1) % items.length].id);
  return { item, defer, index, total: items.length, next, retry, loading: proposals === undefined, failed: proposals === null };
}

const toolScope = {
  npm: "다운로드 캐시 전체",
  go: "빌드 캐시 전체 · 다음 빌드가 느려질 수 있습니다.",
  uv: "미사용 캐시",
  pnpm: "미참조 패키지",
};

function ToolCleanup({ disabled, setBusy, onChecking }: Pick<Props, "disabled" | "setBusy"> & { onChecking: (active: boolean) => void }) {
  const [preview, setPreview] = useState<ToolPreview | null>();
  const [result, setResult] = useState<ToolResult | null>();
  const [running, setRunning] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    onChecking(true);
    void previewTools(controller.signal).then(data => {
      if (controller.signal.aborted) return;
      if (!Array.isArray(data.items) || data.items.some(row => !Object.hasOwn(toolScope, row.tool)
          || !row.token || !Number.isSafeInteger(row.bytes) || row.bytes <= 0)) throw new Error();
      setPreview(data);
    }).catch(() => { if (!controller.signal.aborted) setPreview(null); })
      .finally(() => { if (!controller.signal.aborted) onChecking(false); });
    return () => { controller.abort(); onChecking(false); };
  }, [revision, onChecking]);

  async function run({ tool, token }: ToolPreview["items"][number]) {
    setBusy(true);
    setRunning(tool);
    try {
      const data = await runTool(token);
      setResult(data?.tool === tool ? data : null);
    } catch { setResult(null); }
    finally { setBusy(false); setRunning(""); }
  }

  const retry = () => { setPreview(undefined); setResult(undefined); setRevision(n => n + 1); };
  if (running) return <p role="status">{running} 캐시 정리 중</p>;
  if (result !== undefined || !preview?.items.length) return <div role="status">
    <p>{result !== undefined
      ? result?.outcome === "completed" ? `${result.tool} 명령 완료 · 여유 공간 변화 ${spaceChange(result.free_delta_bytes)}`
        : result?.outcome === "skipped" ? "사용 중이거나 점검한 범위가 달라 건너뛰었습니다." : "도구 실행 결과를 확인하지 못했습니다."
      : preview === undefined ? "도구 캐시 점검 중" : !preview ? "점검하지 못했습니다."
        : preview.partial ? "일부 도구를 제외했습니다." : "정리할 도구 캐시가 없습니다."}</p>
    {result === undefined && <CacheExclusions rows={preview?.exclusions} />}
    {preview !== undefined && <button disabled={disabled} onClick={retry}>도구 다시 점검</button>}
  </div>;
  return <>
    <p>도구별 명령으로 영구 삭제합니다.</p>
    {preview.items.map(item => <div key={item.tool} className="tool-row">
      <div><b>{item.tool} · {size(item.occupied_bytes ?? item.bytes)} 사용 중</b><p id={"scope-" + item.tool}>{toolScope[item.tool]}</p></div>
      <button disabled={disabled} aria-describedby={"scope-" + item.tool} onClick={() => void run(item)}>{item.tool} 정리</button>
    </div>)}
    <CacheExclusions rows={preview.exclusions} />
    {preview.partial && !preview.exclusions?.length && <p>일부 도구를 제외했습니다.</p>}
    <button disabled={disabled} onClick={retry}>도구 다시 점검</button>
  </>;
}

const statuses: Record<string, string> = {
  dirty: "미커밋 변경", busy: "사용 중", locked: "잠김", protected: "보호됨",
  unknown: "미확인", unmerged: "미병합", recent: "병합된 최근 커밋", review: "기준 브랜치에 반영된 검토 대상",
};

function WorktreeCounts({ id }: { id: string }) {
  const [data, setData] = useState<WorktreeSummary | null>();
  useEffect(() => {
    const controller = new AbortController();
    void reviewWorktrees(id, controller.signal).then(summary => {
      if (!controller.signal.aborted) setData(summary);
    }).catch(() => { if (!controller.signal.aborted) setData(null); });
    return () => controller.abort();
  }, [id]);
  if (data === undefined) return <p>연결한 작업 폴더를 확인합니다.</p>;
  if (!data?.counts) return <p>Git 상태를 확인하지 못해 용량만 표시합니다.</p>;
  const counts = Object.entries(data.counts).filter(([, count]) => count > 0);
  return <>
    <p>{counts.length ? counts.map(([key, count]) => `${statuses[key] ?? "미확인"} ${count}개`).join(" · ")
      : "연결을 확인한 작업 폴더가 없습니다."}</p>
    {data.partial && <p>일부 작업 폴더만 확인했습니다.</p>}
    <p>Git 기록만 확인했습니다. 작업 종료 여부는 알 수 없습니다.</p>
  </>;
}

type Proposal = StorageProposals["items"][number];

function Evidence({ item, disabled, onOpenStorageTab, onHistory }: { item: Proposal }
  & Pick<Props, "disabled" | "onOpenStorageTab" | "onHistory">) {
  const { destination, kind } = item;
  const [action, open] = (() : [string, () => void] => {
    if (destination === "history") return ["정리 내역 보기", () => onHistory()];
    if (destination === "installers") return ["설치 파일 보기", () => onOpenStorageTab?.("cleanup", "installers")];
    if (kind === "large") return ["AI 모델 보기", () => onOpenStorageTab?.("cleanup", "ai_weights")];
    if (kind === "project") return ["진단 결과 보기", () => onOpenStorageTab?.("overview", undefined, "candidates")];
    return [kind === "growth" ? "용량 변화 보기" : "개발 활동 보기",
      () => onOpenStorageTab?.("overview", undefined, "developer-activity")];
  })();
  return <div className="storage-evidence">
    {item.evidence.map((text, i) => <p key={i}>{text}</p>)}
    {destination === "worktrees" && <WorktreeCounts id={item.id} />}
    <button disabled={disabled} onClick={open}>{action}<ChevronRight size={13} /></button>
  </div>;
}

export function HomeStorage(props: Props) {
  const { compact, disabled, refreshSeq, setBusy, onOpenStorageTab, onHistory } = props;
  const cache = useCacheCleanup(setBusy);
  const { item, defer, next, index, total, loading, failed, retry } = useProposals(refreshSeq);
  const [expanded, setExpanded] = useState(false);
  const [tools, setTools] = useState(false);
  const [checkingTools, setCheckingTools] = useState(false);
  const [review, setReview] = useState<string>();
  const open = !compact || expanded;
  return <div className="home-storage">
    {compact && <button className="storage-toggle" disabled={disabled} aria-expanded={open}
      onClick={() => setExpanded(!expanded)}>
      <HardDrive size={16} aria-hidden="true" />캐시 정리 {cache.amount}
      {item && <span>제안 {total}건</span>}
      <ChevronDown size={16} aria-hidden="true" />
    </button>}
    {open && <>
      <CacheCleanup cache={cache} onHistory={onHistory} disabled={disabled || checkingTools} />
      <div className="storage-tools">
        <button disabled={disabled || cache.state.phase === "checking"} aria-expanded={tools} onClick={() => setTools(!tools)}>
          개발 도구 캐시<ChevronDown size={14} aria-hidden="true" />
        </button>
        {tools && <ToolCleanup disabled={disabled || cache.state.phase === "checking"} setBusy={setBusy} onChecking={setCheckingTools} />}
      </div>
      <InstallerProposal {...props} disabled={disabled || checkingTools || cache.state.phase === "checking"} />
      {(item || failed || loading) && <section aria-label="따리의 제안">
        <TrendingUp size={20} aria-hidden="true" />
        <div>
          <h2>따리의 제안</h2>
          {failed ? <><p>제안을 불러오지 못했습니다.</p><button disabled={disabled} onClick={retry}>제안 다시 확인</button></>
            : loading ? <p>제안 확인 중</p> : item && <>
              <strong>{item.summary}</strong>
              {review === item.id && <Evidence key={item.id} {...props} item={item} />}
              {total > 1 && <button className="growth-next" disabled={disabled} onClick={() => { setReview(undefined); next(); }}>
                다음 제안 ({index + 1}/{total})<ChevronRight size={13} aria-hidden="true" />
              </button>}
            </>}
        </div>
        {item && <div className="growth-actions">
          <button disabled={disabled} aria-expanded={review === item.id}
            onClick={() => setReview(review === item.id ? undefined : item.id)}>{review === item.id ? "접기" : "검토하기"}</button>
          <button disabled={disabled} onClick={() => { setReview(undefined); defer(); }}>나중에</button>
        </div>}
      </section>}
      <section aria-label="저장 공간 분석">
        <ChartColumn size={20} aria-hidden="true" />
        <div className="storage-links">
          <h2>저장 공간 분석</h2>
          {onOpenStorageTab && <>
            <button disabled={disabled} onClick={() => onOpenStorageTab("overview", undefined, "candidates")}>큰 파일과 폴더</button>
            <button disabled={disabled} onClick={() => onOpenStorageTab("overview", undefined, "developer-activity")}>최근 용량 변화</button>
            <button disabled={disabled} onClick={() => onOpenStorageTab("apps")}>앱별 저장 공간</button>
          </>}
          <button disabled={disabled} onClick={() => onHistory()}>정리 내역과 복원</button>
        </div>
      </section>
    </>}
  </div>;
}
