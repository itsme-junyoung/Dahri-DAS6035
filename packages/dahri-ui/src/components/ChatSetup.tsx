import { useEffect, useState } from "react";
import { ArrowRight, Download, MessageCircle } from "lucide-react";
import { DahriApiError, dahriApi } from "../lib/apiClient";
import type { ChatStatus, ModelPullState } from "../lib/types";
import { SavedProfileCheck } from "./SavedProfileCheck";
import { OllamaConnection } from "./OllamaConnection";
import "./ChatSetup.css";

type Status = ChatStatus;

interface Props {
  welcome?: boolean;
  onModels?: () => void;
  settingsOpen?: boolean;
  profileReady?: boolean;
  busy: boolean;
  setBusy: (value: boolean) => void;
  onReady: () => void;
}

const messages: Record<string, string> = {
  preparing: "Mac이 Apple Intelligence를 준비하고 있어요. 기다리는 동안 기본 기능을 쓸 수 있어요.",
  disabled: "Apple Intelligence가 꺼져 있어요. 시스템 설정에서 켠 뒤 다시 확인할 수 있어요.",
  unsupported: "이 Mac에서는 Apple의 기기 내 대화 모델을 쓸 수 없어요.",
  language: "현재 기기 내 모델은 한국어 대화를 지원하지 않아요.",
  error: "Apple Intelligence 상태를 확인하지 못했어요.",
};

export function ChatSetup({ welcome, onModels, settingsOpen, profileReady, busy, setBusy, onReady }: Props) {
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
    let timer: number | undefined;
    if (settingsOpen) return;
    void dahriApi.getConversationProvider().then(data => {
      if (!live) return;
      setStatus(data);
      setFailed(false);
      setPull(data.pull);
      if (data.apple === "preparing" && !data.pull?.active) timer = window.setTimeout(refresh, 12000);
    }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; window.clearTimeout(timer); };
  }, [revision, settingsOpen]);

  useEffect(() => {
    if (!pull?.active) return;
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
  }, [pull]);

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

  const available = status?.apple === "available";
  const saved = status?.provider === "local" ? "다리가 받은 대화 모델" :
    status?.provider === "profile" || status?.provider === "ollama" ? status.model :
    status?.provider === "off" ? "기본 기능만 사용" : "Apple Intelligence";
  const pulling = !!pull?.active;
  const retry = <button type="button" className="steward-link" disabled={busy}
    onClick={() => { setFailed(false); setError(""); refresh(); }}>다시 확인</button>;
  const basic = <button type="button" className="steward-link" disabled={busy}
    onClick={() => choose("off")}>{welcome ? "기본 기능으로 시작" : "자유 대화 끄기"}</button>;
  if (welcome && status && (status.configured || status.pinned)) {
    return <div className="chat-setup" aria-label="대화 설정" role="group">
      <p>{status.pinned ? "환경변수에서 지정한 모델" : "저장된 설정"} · {saved}</p>
      {status.provider === "profile" && onModels && <SavedProfileCheck onModels={onModels}
        settingsOpen={!!settingsOpen} disabled={busy} />}
      <button type="button" className="steward-button steward-primary" disabled={busy} onClick={onReady}>
        이 설정으로 계속하기
      </button>
    </div>;
  }
  return <div className="chat-setup" aria-label="대화 설정" role="group">
    {!welcome && status && <strong>대화 설정 · {saved}</strong>}
    {failed ? <div role="alert">대화 설정을 읽지 못했어요. {retry}</div> :
      !status ? <p role="status">이 Mac의 Apple Intelligence를 확인하고 있어요…</p> :
      status.pinned ? <>
        <p>환경변수에서 대화 모델을 {status.model}로 지정했어요.</p>
      </> :
      available ? <p>이 Mac에서 Apple Intelligence의 한국어 응답을 확인할 수 있어요.{welcome && " 추가 다운로드가 필요 없어요."}</p> :
      <p>자유 대화에는 이 Mac에서 실행할 AI 모델이 필요해요. {messages[status.apple] ?? messages.error} {retry}</p>}
    {status && !failed && !status.pinned && <>
      {welcome && status && <p>기본 기능으로도 저장 공간과 메모리를 확인하고 파일을 정리할 수 있어요.</p>}
      <div className="chat-start-actions">
        {available && <button type="button" className="steward-button steward-primary" disabled={busy}
          onClick={() => choose("apple")}><MessageCircle size={16} />{welcome ? "대화 시작" : "Apple로 대화하기"}</button>}
        {status?.pack_installed && !pulling && <button type="button" className="steward-button steward-primary"
          disabled={busy} onClick={() => choose("local")}>받은 모델 응답 확인 후 사용</button>}
        {status && !pulling && !confirm && !status.pack_installed &&
          <button type="button" className={available ? "steward-link" : "steward-button steward-primary"}
            disabled={busy} onClick={() => setConfirm(true)}>
            <Download size={16} />추가 대화 모델 알아보기</button>}
        {welcome && basic}
      </div>
      {confirm && status && !pulling && !status.pack_installed && <div className="chat-pack">
        <strong>이 Mac에 대화 모델을 받을까요?</strong>
        <p>다리 전용 폴더에 Ollama와 대화 모델({status.pack_model})을 받아요.
          인터넷에서 약 3.5GB를 받으며 디스크에 4.5GB 이상 여유가 있어야 해요.</p>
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
        <strong>대화를 준비하고 있어요</strong>
        <p>기본 기능을 먼저 써도 다운로드는 계속돼요. 설정에서 진행 상황을 확인하거나 취소할 수 있어요.</p>
        <span role="status">{pull.status === "다리 대화 엔진 준비 중" ? "대화 엔진을 준비하고 있어요…" :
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
      {pull?.phase === "completed" && status?.provider !== "local" && <p role="status">설치를 확인했어요. 응답을 확인한 후 대화에 사용해요.</p>}
      {checking && <p role="status">짧은 한국어 질문으로 응답을 확인하고 있어요…</p>}
      {error && <p role="alert">{error}</p>}
      {!pulling && <OllamaConnection initialUrl={status.ollama_url}
        busy={busy} setBusy={setBusy} onConnected={onReady} />}
      {!welcome && status && <div className="chat-start-actions">
        {profileReady && status.provider !== "profile" &&
          <button type="button" className="steward-link" disabled={busy} onClick={() => choose("profile")}>
            {status.profile_model}로 대화하기 <ArrowRight size={14} /></button>}
        {status.provider !== "off" && basic}
      </div>}
      {!welcome && <p>대화 모델을 바꾸면 현재 대화와 작성 중인 내용이 지워져요.</p>}
    </>}
  </div>;
}
