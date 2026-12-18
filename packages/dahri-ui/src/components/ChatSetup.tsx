import { useEffect, useState } from "react";
import { Download } from "lucide-react";
import { DahriApiError, dahriApi } from "../lib/apiClient";
import type { ChatStatus, ModelPullState } from "../lib/types";
import "./ChatSetup.css";

type Status = ChatStatus;

interface Props {
  welcome?: boolean;
  settingsOpen?: boolean;
  busy: boolean;
  setBusy: (value: boolean) => void;
  onReady: () => void;
}

export function ChatSetup({ welcome, settingsOpen, busy, setBusy, onReady }: Props) {
  const [status, setStatus] = useState<Status>();
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  const [confirm, setConfirm] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const [pull, setPull] = useState<ModelPullState | Status["pull"]>(null);
  const refresh = () => setRevision(n => n + 1);

  useEffect(() => {
    let live = true;
    if (settingsOpen) return;
    void dahriApi.getConversationProvider().then(data => {
      if (!live) return;
      setStatus(data);
      setFailed(false);
      setPull(data.pull);
    }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [revision, settingsOpen]);

  useEffect(() => {
    if (!pull?.active || settingsOpen) return;
    let live = true;
    const timer = window.setTimeout(async () => {
      try {
        const next = (await dahriApi.getModelsStatus()).active_pull;
        if (!live) return;
        if (next?.started_at !== pull.started_at) { refresh(); return; }
        setPull(next);
        if (!next.active) refresh();
      } catch { if (live) setFailed(true); }
    }, 1400);
    return () => { live = false; window.clearTimeout(timer); };
  }, [pull, settingsOpen]);

  async function run(work: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try { await work(); }
    catch (e) {
      setError(e instanceof DahriApiError && [400, 409, 503].includes(e.status)
        ? e.apiError.message : "연결을 확인하지 못했어요. 다시 시도해 주세요.");
    } finally { setBusy(false); setChecking(false); }
  }

  function choose(provider: Status["provider"]) {
    void run(async () => {
      setChecking(provider !== "off");
      await dahriApi.setConversationProvider(provider);
      onReady();
    });
  }

  const enabled = status?.provider === "local" && status.pack_installed;
  const pulling = !!pull?.active;
  const retry = <button type="button" className="steward-link" disabled={busy}
    onClick={() => { setFailed(false); setError(""); refresh(); }}>다시 확인</button>;
  return <div className="chat-setup" aria-label="AI 모델 설정" role="group">
    {failed ? <div role="alert">설치 상태를 확인하지 못했습니다. {retry}</div> :
      !status ? <p role="status">설치 상태를 확인하고 있습니다…</p> : <>
        <strong data-testid="model-readiness-badge">Qwen3.5 4B · {enabled ? "사용 중" :
          status.pack_installed ? "설치됨" : pulling ? "다운로드 중" : "다운로드 필요"}</strong>
        {!enabled && <p>자유 대화와 파일 분석에는 Qwen3.5 4B가 필요합니다. 캐시 점검과 이동, 복원은 모델 없이도 가능합니다.</p>}
        <div className="chat-start-actions">
          {!pulling && !confirm && !status.pack_installed &&
            <button type="button" className="steward-button steward-primary" disabled={busy}
              onClick={() => setConfirm(true)}><Download size={16} />Qwen3.5 4B 다운로드</button>}
          {!pulling && status.pack_installed && !enabled &&
            <button type="button" className="steward-button steward-primary" disabled={busy}
              onClick={() => choose("local")}>응답 확인 후 사용</button>}
          {enabled && welcome && <button type="button" className="steward-button steward-primary"
            disabled={busy} onClick={onReady}>이 설정으로 계속하기</button>}
          {enabled && !welcome && <button type="button" className="steward-link" disabled={busy}
            onClick={() => choose("off")}>AI 기능 끄기</button>}
        </div>
      {confirm && status && !pulling && !status.pack_installed && <div className="chat-pack">
        <strong>이 Mac에 Qwen3.5 4B를 다운로드할까요?</strong>
        <p>따리 전용 폴더에 Ollama와 Qwen3.5 4B를 설치합니다.
          약 3.5GB를 다운로드합니다. 디스크에 4.5GB 이상 여유가 필요합니다.</p>
        <p>받는 동안 ‘내려받기 취소’를 누르면 중단돼요. 일부 파일이 남을 수 있어요.</p>
        <div className="chat-start-actions">
          <button type="button" className="steward-button steward-primary" disabled={busy} onClick={() => void run(async () => {
            setPull(await dahriApi.pullLocalModel({ model: status.pack_model, conversation_pack: true }));
            setConfirm(false);
          })}>약 3.5GB 받기</button>
          <button type="button" className="steward-link" disabled={busy} onClick={() => setConfirm(false)}>나중에</button>
        </div>
      </div>}
      {pull?.active && <div className="chat-pack">
        <strong>Qwen3.5 4B를 준비하고 있습니다</strong>
        <p>기본 기능을 먼저 써도 다운로드는 계속돼요. 설정에서 진행 상황을 확인하거나 취소할 수 있어요.</p>
        <span role="status">{pull.status === "따리 대화 엔진 준비 중" ? "대화 엔진을 준비하고 있어요…" :
          pull.total_bytes ? "대화 모델을 받고 있어요. 현재 파일 " + Math.round(pull.percent) + "%" :
          pull.phase === "verifying" ? "받은 파일을 확인하고 있어요…" : "모델을 준비하고 있어요…"}</span>
        <progress aria-label="현재 파일 내려받기" max={100} value={pull.total_bytes ? pull.percent : undefined} />
        <button type="button" className="steward-link" disabled={busy} onClick={() => void run(async () => {
          await dahriApi.cancelModelPull(pull.started_at);
          refresh();
        })}>내려받기 취소</button>
      </div>}
      {pull?.phase === "error" && <p role="alert">{pull.error || "모델을 받지 못했어요."}</p>}
      {pull?.phase === "cancelled" && <p role="status">내려받기를 취소했어요.</p>}
      {pull?.phase === "completed" && status.pack_installed && !enabled && <p role="status">설치가 끝났습니다. 응답을 확인한 후 사용할 수 있습니다.</p>}
      {checking && <p role="status">짧은 한국어 질문으로 응답을 확인하고 있어요…</p>}
      {!welcome && (enabled || status.pack_installed) && <p>AI 기능을 켜거나 끄면 현재 대화와 작성 중인 내용이 지워집니다.</p>}
    </>}
    {welcome && !enabled && <button type="button" className="steward-link" disabled={busy}
      onClick={() => choose("off")}>기본 기능으로 시작</button>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
