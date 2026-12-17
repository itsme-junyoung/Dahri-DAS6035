import { useEffect, useRef, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { DahriApiError, dahriApi } from "../lib/apiClient";
import type { OllamaInventory } from "../lib/types";

interface Props {
  initialUrl?: string;
  busy: boolean;
  setBusy: (value: boolean) => void;
  onConnected: () => void;
}

function smallModel(size: string | null) {
  if (!size) return false;
  const count = Number(size.slice(0, -1));
  return (size.endsWith("B") && count < 4) || (size.endsWith("M") && count < 4000);
}

export function OllamaConnection({ initialUrl, busy, setBusy, onConnected }: Props) {
  const [draft, setDraft] = useState<string>();
  const url = draft ?? initialUrl ?? "http://127.0.0.1:11434";
  const [inventory, setInventory] = useState<OllamaInventory>();
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [pending, setPending] = useState("");
  const [testing, setTesting] = useState(false);
  const generation = useRef(0);
  const [verified, setVerified] = useState(false);
  useEffect(() => () => { generation.current++; }, []);
  function reset() {
    generation.current++;
    setError("");
    setNote("");
    setVerified(false);
  }
  const selected = inventory?.models.find(model => model.name === name);

  async function check(stage: "list" | "test" | "apply") {
    if (busy) return;
    const apply = stage === "apply";
    if (apply && !verified) return;
    reset();
    const current = generation.current;
    setDraft(url);
    setTesting(stage === "test");
    setPending(apply ? "저장 전에 모델을 다시 확인해요…" :
      stage === "test" ? "응답을 확인하고 있어요…" : "서버와 모델 목록을 확인하고 있어요…");
    setBusy(true);
    try {
      if (stage === "list") {
        setInventory(undefined);
        setName("");
        const result = await dahriApi.inspectOllama(url.trim());
        if (current !== generation.current) return;
        if (result.base_url !== url.trim().replace(/\/+$/, "").toLowerCase()) {
          setError("입력한 서버 주소와 일치하지 않아요. 다시 확인해 주세요.");
          return;
        }
        setInventory(result);
        if (result.models.length === 1) setName(result.models[0].name);
        return;
      }
      if (!inventory || !selected) return;
      const result = await dahriApi.checkOllama({
        apply,
        base_url: inventory.base_url,
        chat_model: selected.name,
        expected_digest: selected.digest,
      });
      if (current !== generation.current) return;
      if (result.base_url !== inventory.base_url || result.chat_model !== selected.name) {
        setError("확인한 모델이 바뀌었어요. 다시 확인해 주세요.");
        return;
      }
      if (!result.verified || (apply && !result.applied)) {
        setError(result.message_ko || "모델의 응답을 다시 확인해 주세요.");
        return;
      }
      setNote(result.message_ko);
      if (!apply) { setVerified(true); return; }
      setInventory(undefined);
      onConnected();
    } catch (e) {
      if (current !== generation.current) return;
      setError(e instanceof DahriApiError && [400, 409, 503].includes(e.status)
        ? e.apiError.message : "연결 상태를 확인할 수 없어요. 다시 시도해 주세요.");
    } finally {
      setPending("");
      setTesting(false);
      setBusy(false);
    }
  }

  return (
    <details className="space-y-2 text-[13px] [word-break:keep-all]">
      <summary className="cursor-pointer font-medium text-[var(--accent)]">이미 쓰는 Ollama 연결하기</summary>
      <p>이 Mac에서 실행 중인 서버에 연결해요. 모델을 새로 받지 않아요.</p>
      <div className="flex flex-wrap items-end gap-2">
        <label className="min-w-0 flex-1">Ollama 서버 주소
          <input className="steward-input mt-1 w-full" value={url} disabled={busy && !testing} spellCheck={false}
            onChange={e => { setDraft(e.target.value); setInventory(undefined); reset(); }} />
        </label>
        <button type="button" className="steward-button" disabled={busy || !url.trim()}
          onClick={() => void check("list")}>서버 확인</button>
      </div>
      {inventory && (
        <>
          <p role="status">Ollama {inventory.version} 연결 확인 · 연결 가능한 Ollama 모델 {inventory.models.length}개</p>
          {inventory.models.length === 0 ? <p>사용할 수 있는 Ollama 모델이 없어요.</p> : (
            <>
              <label className="block">설치된 모델
                <select className="steward-input mt-1 w-full" value={name} disabled={busy}
                  onChange={e => { setName(e.target.value); reset(); }}>
                  <option value="" disabled>대화에 쓸 모델 선택</option>
                  {inventory.models.map(model => (
                    <option key={model.name} value={model.name}>
                      {model.name} · {model.parameter_size ?? "크기 미확인"}
                    </option>
                  ))}
                </select>
              </label>
              {selected && smallModel(selected.parameter_size) && (
                <p role="status" className="text-[var(--pending)]">
                  <AlertTriangle size={14} aria-hidden="true" className="inline mr-1" />
                  {selected.parameter_size} · 4B 미만의 작은 모델은 복잡한 요청에서 조건을 놓칠 수 있어요.
                </p>
              )}
              <p>대화에만 연결해요. 파일 분석, 이미지와 검색 설정은 그대로예요.</p>
              <p>확인할 때는 짧은 예문만 보내요. 적용하면 응답을 다시 확인해요. 기존 모델을 바꾸면 대화와 작성 중인 내용이 지워져요.</p>
              <button type="button" className="steward-button steward-primary" disabled={busy || !selected}
                onClick={() => void check(verified ? "apply" : "test")}>{verified ? "이 모델 적용" : "Ollama 응답 확인"}</button>
            </>
          )}
        </>
      )}
      {pending && <p role="status">{pending}</p>}
      {note && <p role="status" className="break-all text-[var(--safe)]">{note}</p>}
      {error && <p role="alert" className="text-[var(--blocked)]">{error}</p>}
    </details>
  );
}
