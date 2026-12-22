import { useState } from "react";
import { AlertTriangle, X } from "lucide-react";
import { indexedOnlyMessage } from "../lib/scanFeedback";
import { dahriApi } from "../lib/apiClient";
import { formatApiErrorKo } from "../lib/errorEmpathy";
import type { ScanResponse } from "../lib/types";
import type { PersonalHomeProps } from "./PersonalHome";

type Props = Pick<PersonalHomeProps, "roots" | "inbox" | "onOpenSettings" | "onSearch" | "onInbox" | "onRefresh"> & {
  busy: boolean;
  setBusy: (value: boolean) => void;
  onClose: () => void;
};

export function DirectReview({ roots, inbox, busy, setBusy, onClose, onInbox, onOpenSettings, onSearch, onRefresh }: Props) {
  const [root, setRoot] = useState("");
  const [files, setFiles] = useState<string[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [result, setResult] = useState<ScanResponse>();
  const [error, setError] = useState("");
  const paths = selected.map(name => root.replace(/\/+$/, "") + "/" + name);
  // A previous batch may include files the user didn't select this time.
  const indexedOnly = result?.status === "INDEXED_ONLY";
  const existing = !indexedOnly && result?.pending_count && !result.plan_id ? inbox.filter(item =>
    item.status === "AWAITING_APPROVAL" && !item.is_sandbox &&
    item.plan.actions.length === paths.length &&
    paths.every(path => item.plan.actions.some(action => action.source_path === path)),
  ) : [];
  const plan = result?.plan_id ? inbox.find(item => item.plan_id === result.plan_id)
    : existing.length === 1 ? existing[0] : undefined;
  const choose = async (path: string) => {
    setRoot(path);
    setSelected([]);
    setFiles([]);
    setResult(undefined);
    setError("");
    if (!path) return;
    setBusy(true);
    try {
      setFiles(await dahriApi.getScanCandidates([path]));
    } catch {
      setError("파일 목록을 읽지 못했어요. 폴더와 접근 권한을 확인해 주세요.");
    } finally { setBusy(false); }
  };
  const preview = async () => {
    if (busy || !root || !selected.length) return;
    setBusy(true);
    setError("");
    try {
      const scan = await dahriApi.triggerScanPaths(paths);
      setResult(scan);
      onRefresh();
    } catch (err) {
      const failure = formatApiErrorKo(err);
      setError(failure.subcode === "E_PATH_COLLISION"
        ? [failure.title, failure.actionHint].join(" ")
        : "정리안을 확인하지 못했어요. 검토함에 제안이 있는지 확인해 주세요.");
    } finally { setBusy(false); }
  };
  const current = roots.find(r => r.path === root && r.exists);
  return <aside className="photo-review direct-review" aria-label="직접 정리">
    <div className="review-title">
      <h2>{indexedOnly ? "파일 확인 결과" : result ? "정리 미리보기" : "어떤 파일을 정리할까요?"}</h2>
      <button className="talk-icon" aria-label="직접 정리 닫기" disabled={busy} onClick={onClose}><X size={17} /></button>
    </div>
    <div className="review-scroll">
      {result ? <>
        {indexedOnly ? <>
          <p role="status"><AlertTriangle size={14} aria-hidden="true" className="inline mr-1" />
            {indexedOnlyMessage(result)}</p>
          <button className="steward-link" onClick={() => onOpenSettings("models")}>AI 모델 설정</button>
        </> : <p role="status">아직 파일을 변경하지 않았어요.</p>}
        {!indexedOnly && !!result.pending_count && <p>이미 검토 중인 파일 {result.pending_count}개는 기존 제안에 남겨 뒀어요.</p>}
        {!indexedOnly && !!result.pending_count && !plan && !result.plan_id &&
          <p>기존 제안에는 다른 파일도 포함될 수 있어요. 승인 전에 전체 목록을 확인해 주세요.</p>}
        {plan && <>
          {plan.planner_fallback_reason && <p>기본 규칙으로 만든 제안이에요.</p>}
          {plan.plan.ambiguity_question && <p>{plan.plan.ambiguity_question.prompt_ko}</p>}
          {plan.plan.actions.map(action => <div key={action.action_id} className="direct-file">
            <strong>{action.source_path.split("/").pop()}</strong>
            {action.intended_path ? <p className="whitespace-pre-wrap">
              {action.op === "write_tags" ? "현재 폴더 유지" : action.op === "rename" ? "같은 폴더에서 이름 변경" : "이동할 위치"}
              {" · "}{action.intended_path}
            </p> : <p><AlertTriangle size={14} aria-hidden="true" className="inline mr-1" />
              정리할 위치를 확인할 수 없어요. 검토함에서 폴더를 다시 선택해 주세요.</p>}
            {action.finder_tags.length > 0 && <p>태그 · {action.finder_tags.join(", ")}</p>}
          </div>)}
        </>}
        {!plan && result.plan_id && <p>검토함에서 최신 제안을 확인해 주세요.</p>}
      </> : roots.some(r => r.exists) ? <>
        <select aria-label="정리할 폴더" className="steward-input" value={root} disabled={busy}
          onChange={event => void choose(event.target.value)}>
          <option value="">등록한 폴더 선택</option>
          {roots.map(r => <option key={r.path} disabled={!r.exists} value={r.path}>{r.path}</option>)}
        </select>
        <p>선택한 폴더 바로 아래의 지원 파일만 표시해요. 다운로드 폴더와 스크린샷은 제외해요.</p>
        {root && !busy && !files.length && !error && <p>정리할 파일이 없어요.</p>}
        {!!files.length && <label className="direct-file"><input type="checkbox" disabled={busy}
          checked={selected.length === files.length} onChange={e => setSelected(e.target.checked ? files : [])} />
          전체 선택 ({files.length}개)</label>}
        {files.map(name => <label className="direct-file" key={name}>
          <input type="checkbox" disabled={busy} checked={selected.includes(name)}
            onChange={e => setSelected(e.target.checked ? [...selected, name] : selected.filter(n => n !== name))} />
          {name}
        </label>)}
      </> : <p>먼저 설정에서 정리할 폴더를 연결해 주세요.</p>}
      {error && <p role="alert">{error} <button onClick={() => void choose(root)}>다시 확인</button></p>}
    </div>
    <footer>
      {indexedOnly ? <button className="talk-primary" onClick={result.indexed_count ? onSearch : onClose}>
        {result.indexed_count ? "파일 검색하기" : "닫기"}</button> :
        result ? <button className="talk-primary" onClick={() => onInbox(plan?.plan_id ?? result.plan_id ?? undefined)}>
        {result.plan_id ? "제안 검토하기" : "기존 제안 보기"}</button> :
        roots.some(r => r.exists) ? <>
          <p>정리 제안은 검토함에서 확인할 수 있어요.</p>
          <button className="talk-primary" disabled={busy || !current || !selected.length} onClick={preview}>
            {busy ? "확인 중…" : selected.length ? selected.length + "개 미리보기" : "파일을 골라 주세요"}</button>
        </> : <button className="talk-primary" onClick={() => onOpenSettings("governance")}>폴더 설정 열기</button>}
    </footer>
  </aside>;
}
