import { useState } from "react";
import { Download } from "lucide-react";
import { DahriApiError, dahriApi } from "../lib/apiClient";
import { useModelSetup } from "../lib/modelSetup";
import type { ChatStatus } from "../lib/types";
import "./ChatSetup.css";

interface Props {
  busy: boolean;
  setBusy: (value: boolean) => void;
  onReady: () => void;
}

function volume(bytes: number) {
  if (bytes < 1000) return bytes + "B";
  if (bytes < 1e6) return Math.round(bytes / 1000) + "KB";
  return bytes >= 1e9 ? (bytes / 1e9).toFixed(2) + "GB" : Math.round(bytes / 1e6) + "MB";
}

export function ChatSetup({ busy, setBusy, onReady }: Props) {
  const { status, enabled, refresh, started, failed, label } = useModelSetup();
  const [confirm, setConfirm] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const pull = status?.pull;
  const installed = status?.pack_installed;

  async function run(work: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try { await work(); }
    catch (e) {
      setError(e instanceof DahriApiError && [400, 409, 503].includes(e.status)
        ? e.apiError.message : "연결을 확인하지 못했습니다. 다시 시도하세요.");
      if (e instanceof DahriApiError && e.status === 409) void refresh();
    } finally { setBusy(false); setChecking(false); }
  }

  function choose(provider: ChatStatus["provider"]) {
    void run(async () => {
      setChecking(provider === "local");
      await dahriApi.setConversationProvider(provider);
      void refresh();
      onReady();
    });
  }

  return <div className="chat-setup" aria-label="AI 모델 설정" role="group">
    {failed ? <div role="alert">설치 상태를 확인하지 못했습니다. <button className="steward-link"
      onClick={() => void refresh()}>다시 확인</button></div> :
      !status ? <p role="status">설치 상태 확인 중…</p> : <>
        <strong role="status" data-testid="model-readiness-badge">Qwen3.5 4B · {pull?.active ? "다운로드 중" :
          enabled ? "사용 중" : installed ? "설치됨" : "선택 사항"}</strong>
        {!enabled && <p>자유 대화와 AI 파일 분석에 사용합니다. 캐시 정리와 저장 공간 분석은 바로 쓸 수 있습니다.</p>}
        {pull?.phase === "error" && !error && <p role="alert">
          {installed ? "설치 파일이 있습니다. 모델 응답을 다시 확인해 주세요." : pull.error || "모델을 받지 못했습니다."}
        </p>}
        {pull?.active ? <div className="chat-pack">
          <span role="status">{label}</span>
          {pull.phase === "downloading" && pull.total_bytes > 0 &&
            <span>현재 파일 {volume(pull.completed_bytes)} / {volume(pull.total_bytes)}</span>}
          <p>창을 닫아도 다운로드는 계속됩니다. 완료되면 여기에서 AI를 켜세요.</p>
          <button type="button" className="steward-link" disabled={busy} onClick={() => void run(async () => {
            await dahriApi.cancelModelPull(pull.started_at);
            await refresh();
          })}>내려받기 취소</button>
        </div> : installed ? <>
          <p>AI 설정을 바꾸면 현재 대화와 작성 중인 내용이 지워질 수 있습니다.</p>
          <div className="chat-start-actions">
            {enabled ? <button className="steward-link" disabled={busy}
              onClick={() => choose("off")}>AI 기능 끄기</button> :
              <button className="steward-button steward-primary" disabled={busy}
                onClick={() => choose("local")}>응답 확인 후 사용</button>}
            {checking && <span role="status">모델 응답 확인 중…</span>}
          </div>
        </> : <>
          {pull?.phase === "cancelled" && <p role="status">다운로드를 취소했습니다.</p>}
          {!confirm ? <div className="chat-start-actions">
            <button type="button" className="steward-button steward-primary" disabled={busy}
              onClick={() => setConfirm(true)}><Download size={16} />AI 모델 받기 · 약 3.5GB</button>
          </div> : <div className="chat-pack">
            <strong>이 Mac에 AI 모델을 설치할까요?</strong>
            <p>따리가 전용 폴더에 실행 도구(Ollama)도 함께 설치합니다. 별도 설치는 필요 없습니다.</p>
            <p>여유 공간이 4.5GB 이상 필요합니다. 취소하면 일부 파일이 남을 수 있습니다.</p>
            <div className="chat-start-actions">
              <button type="button" className="steward-button steward-primary" disabled={busy} onClick={() => void run(async () => {
                started(await dahriApi.pullLocalModel({ model: status.pack_model, conversation_pack: true }));
                setConfirm(false);
              })}>약 3.5GB 받기</button>
              <button type="button" className="steward-link" disabled={busy} onClick={() => setConfirm(false)}>나중에</button>
            </div>
          </div>}
        </>}
      </>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
