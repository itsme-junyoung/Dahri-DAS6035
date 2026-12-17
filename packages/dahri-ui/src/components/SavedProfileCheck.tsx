import { useEffect, useRef, useState } from "react";
import { dahriApi } from "../lib/apiClient";
import type { ProfileReadinessItem } from "../lib/types";

async function activeModel() {
  const status = await dahriApi.getModelsStatus();
  const model = (status.profiles ?? []).find(item => item.is_active && item.profile_id === status.active_profile);
  if (!model?.profile_id || !model.chat_model || !model.base_url || !model.backend ||
      typeof model.reachable !== "boolean" ||
      model.chat_model !== status.active_model || typeof model.chat_model_ready !== "boolean" ||
      model.chat_model_ready !== status.active_chat_model_ready) return null;
  return model;
}

function sameModel(a: ProfileReadinessItem, b: Pick<ProfileReadinessItem, "profile_id" | "backend" | "base_url" | "chat_model">) {
  return a.profile_id === b.profile_id && a.backend === b.backend &&
    a.base_url === b.base_url && a.chat_model === b.chat_model;
}

interface Readiness {
  model: ProfileReadinessItem | null;
  check?: "checking" | "failed" | "verified";
}

interface Props {
  onModels: () => void;
  settingsOpen: boolean;
  disabled: boolean;
}

export function SavedProfileCheck({ onModels, settingsOpen, disabled }: Props) {
  const [state, setState] = useState<Readiness>();
  const request = useRef(0);

  async function inspect(target?: ProfileReadinessItem) {
    const version = ++request.current;
    setState(target ? { model: target, check: "checking" } : undefined);
    // Only an explicit click supplies a target. Reading installation status never starts inference.
    const result = target && await dahriApi.verifyModelConnection(target.profile_id, "chat").catch(() => null);
    if (version !== request.current) return;
    const model = await activeModel().catch(() => null);
    if (version !== request.current) return;
    if (!target || !model?.chat_model_ready || !model.reachable || !sameModel(model, target)) {
      setState({ model });
      return;
    }
    const verified = result?.verified === true && result.capability === "chat" &&
      result.reachable && result.chat_model_ready && sameModel(model, result);
    setState({ model, check: verified ? "verified" : "failed" });
  }

  useEffect(() => {
    if (!settingsOpen) void inspect();
    return () => { request.current++; };
  }, [settingsOpen]);

  const model = state?.model;
  const installed = model?.reachable && model.chat_model_ready;
  const check = state?.check;
  return <section aria-label="저장된 모델 확인" className="first-conversation">
    <p role="status">{model === undefined ? "대화 모델 설치 상태를 확인하고 있어요." :
      !model ? "대화 모델 상태를 확인하지 못했어요." :
      !model.reachable ? "대화 모델에 연결할 수 없어요." :
      !model.chat_model_ready ? "선택한 대화 모델이 설치되어 있지 않아요." :
      check === "verified" ? "대화 모델의 응답을 확인했어요." :
      check === "failed" ? "모델은 설치됐지만 응답을 확인하지 못했어요." :
      check === "checking" ? "예시 문장으로 응답을 확인하고 있어요." :
      "대화 모델이 설치되어 있어요. 예시 문장만 보내 응답을 확인해요."}</p>
    {model !== undefined && !installed && <p>이 Mac에서 대화하려면 이미 설치한 모델을 연결해 주세요.</p>}
    <div className="talk-actions">
      {installed && check !== "verified" &&
        <button className="talk-primary" onClick={() => void inspect(model)} disabled={disabled || check === "checking"}>
          {check === "checking" ? "응답 확인 중…" : check === "failed" ? "다시 확인" : "대화 응답 확인"}
        </button>}
      <button className={!installed ? "talk-primary" : undefined} disabled={disabled} onClick={onModels}>AI 연결 설정</button>
      {model !== undefined && !installed &&
        <button onClick={() => void inspect()}>설치 상태 다시 확인</button>}
    </div>
  </section>;
}
