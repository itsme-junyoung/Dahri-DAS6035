import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { dahriApi } from "./apiClient";
import type { ChatStatus, ModelPullState, ModelSetupStage } from "./types";

const notices: Partial<Record<ModelSetupStage, string>> = {
  starting: "AI 실행 도구 준비 중",
  manifest: "AI 모델 받는 중",
  downloading: "AI 모델 받는 중",
  verifying: "AI 모델 확인 중",
  finalizing: "AI 모델 확인 중",
  installed: "AI 모델 설치됨 · 켜기",
  error: "다운로드 실패 · 다시 시도",
};

// Settings, the sidebar and the menu bar share one download. Closing a dialog
// must not discard progress or transfer consent to a different download.
function useModelState() {
  const [status, setStatus] = useState<ChatStatus>();
  const [failed, setFailed] = useState(false);
  const version = useRef(0);
  const refresh = useCallback(async () => {
    const current = ++version.current;
    try {
      const next = await dahriApi.getConversationProvider();
      if (current !== version.current) return;
      setStatus(next);
      setFailed(false);
    } catch {
      if (current === version.current) setFailed(true);
    }
  }, []);
  useEffect(() => {
    void refresh();
    window.addEventListener("focus", refresh);
    return () => { version.current++; window.removeEventListener("focus", refresh); };
  }, [refresh]);

  const pull = status?.pull;
  useEffect(() => {
    if (!pull?.active) return;
    // The daemon also emits a terminal event. Keep a fallback for dropped SSE.
    let live = true;
    let timer: number;
    const tick = async () => {
      await refresh();
      if (live) timer = window.setTimeout(tick, 1800);
    };
    timer = window.setTimeout(tick, 1800);
    return () => { live = false; window.clearTimeout(timer); };
  }, [pull?.active, refresh]);

  const started = (next: ModelPullState) => {
    version.current++;
    setFailed(false);
    setStatus(previous => previous && { ...previous, model_setup_stage: "starting", pull: next });
  };
  const stage: ModelSetupStage = failed ? "unknown" : status?.model_setup_stage ?? "unknown";
  const enabled = stage === "enabled";
  const label = failed && pull?.active ? "다운로드 상태 다시 확인" : notices[stage] ?? "";
  return { status, failed, refresh, started, enabled, stage, label };
}

const ModelContext = createContext<ReturnType<typeof useModelState> | null>(null);

export function ModelProvider({ children }: { children: ReactNode }) {
  const model = useModelState();
  return <ModelContext.Provider value={model}>{children}</ModelContext.Provider>;
}

export function useModelSetup() {
  const model = useContext(ModelContext);
  if (!model) throw new Error("ModelProvider is missing");
  return model;
}
