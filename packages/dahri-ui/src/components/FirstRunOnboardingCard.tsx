import { useState } from "react";
import { FlaskConical } from "lucide-react";
import { useDevMode } from "../lib/devMode";
import type { GovernanceResponse } from "../lib/types";

export type { NotifyFn } from "../lib/types";

interface Props {
  governance: GovernanceResponse | null;
  onSeedSamples: () => Promise<void>;
  onCleanupSamples: () => Promise<void>;
  onOpenFolders: () => void;
  onDismiss: () => void;
}

// Optional practice only. The real folder list and its policies live in Settings.
export function FirstRunOnboardingCard({
  governance, onSeedSamples, onCleanupSamples, onOpenFolders, onDismiss,
}: Props) {
  const { devMode } = useDevMode();
  const [busy, setBusy] = useState(false);
  const seeded = Boolean(governance?.sample_seeded);
  async function practice() {
    if (busy) return;
    setBusy(true);
    try { await (seeded ? onCleanupSamples() : onSeedSamples()); }
    finally { setBusy(false); }
  }
  return <section aria-label="따리 시작 가이드" data-testid="first-run-onboarding"
    className="mx-auto w-full max-w-[560px] p-6 text-left">
    <div className="space-y-4 rounded-[10px] border border-[var(--border-hairline)] bg-[var(--bg-panel)] p-6">
      <h2 className="text-[18px] font-semibold">{seeded ? "샘플 체험 중" : "샘플로 파일 정리 연습하기"}</h2>
      <p className="text-[14px] text-[var(--ink-secondary)]">
        {seeded ? "정리할 파일에서 샘플을 검토하세요. 샘플을 지우면 체험 기록도 지워집니다."
          : "샘플 파일 3개에 태그를 붙이고 되돌려 보세요. 내 파일은 바뀌지 않습니다."}
      </p>
      {devMode && governance?.sample_inbox_path &&
        <code className="block break-all text-xs" data-testid="onboarding-sandbox-path">{governance.sample_inbox_path}</code>}
      <div className="flex flex-wrap items-center gap-4">
        <button className="steward-button steward-primary" disabled={busy} onClick={() => void practice()}>
          <FlaskConical size={15} aria-hidden="true" />
          {busy ? "처리 중…" : seeded ? "샘플 지우기" : "샘플 3개로 써보기"}
        </button>
        <button className="steward-link" disabled={busy} onClick={onOpenFolders}>내 폴더 설정</button>
        <button className="steward-link ml-auto" disabled={busy} onClick={onDismiss}>닫기</button>
      </div>
    </div>
  </section>;
}
