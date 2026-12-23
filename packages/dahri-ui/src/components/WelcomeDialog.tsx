import { useEffect, useRef, useState, type ReactNode } from "react";
import { Bell, CircleCheck, HardDrive, PieChart, Trash2, type LucideIcon } from "lucide-react";
import { dahriApi } from "../lib/apiClient";
import { getBridge } from "../lib/conversation";
import { useTrashAccess } from "../lib/useTrashAccess";
import { useNotifications } from "./steward/MacNotifications";
import { StewardDialog } from "./steward/StewardDialog";

function Feature({ icon: Icon, name, detail, children }: {
  icon: LucideIcon; name: string; detail: string; children: ReactNode;
}) {
  return <div className="flex items-center gap-3 py-3" role="group" aria-label={name}>
    <Icon className="shrink-0 text-[var(--ink-secondary)]" size={21} strokeWidth={1.7} aria-hidden="true" />
    <div className="flex-1 min-w-0">
      <h3 className="text-[14px] font-semibold">{name}</h3>
      <p className="text-[13px] leading-[1.5] text-[var(--ink-secondary)] mt-0.5 break-keep">{detail}</p>
    </div>
    {children}
  </div>;
}

function Done({ children }: { children: ReactNode }) {
  return <span className="inline-flex items-center gap-1 text-[13px] text-[var(--safe)]">
    <CircleCheck size={15} aria-hidden="true" />{children}
  </span>;
}

export function WelcomeDialog({ onFinish }: { onFinish: (saved: boolean) => void }) {
  const notifications = useNotifications();
  const { config, setConfig } = notifications;
  const canWatch = Boolean(config?.enabled && config.trash_sentinel_enabled);
  const watching = canWatch && !!config?.trash_sentinel_watch_trash;
  const { access, manual, open, check } = useTrashAccess(watching);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [finishing, setFinishing] = useState(false);
  const busy = saving || notifications.busy || finishing;
  const requested = useRef(false);

  // A click can lead straight to the drag guide, but restoring a saved
  // preference after relaunch must never reopen System Settings.
  useEffect(() => {
    if (!requested.current || !watching || access === undefined) return;
    requested.current = false;
    if (access === false) void open();
  }, [access, watching, open]);

  const requestTrash = async () => {
    if (watching) return access === null ? check() : open();
    setSaving(true);
    setError("");
    try {
      const updated = await dahriApi.updateStewardSettings({ trash_sentinel_watch_trash: true });
      requested.current = true;
      setConfig(updated);
    } catch {
      setError("휴지통 확인을 켜지 못했습니다. 다시 시도해 주세요.");
    } finally {
      setSaving(false);
    }
  };

  const finish = async () => {
    if (busy) return;
    setFinishing(true);
    const saved = await getBridge()?.postMessage({ op: "finishWelcome" }).catch(() => false);
    onFinish(saved === true);
  };

  const notified = notifications.access === "allowed" && config?.enabled &&
    config.mac_notifications_enabled && !!config.mac_notification_topics?.length;
  const checking = saving || (watching && access === undefined);
  const trashDetail = !config ? "휴지통에 버린 앱의 남은 파일을 찾습니다."
    : !canWatch ? "설정에서 자동 점검과 남은 파일 안내를 먼저 켜세요."
    : manual ? "시스템 설정의 전체 디스크 접근 권한에서 Dahri를 켜세요."
    : watching && access === null ? "휴지통을 읽을 수 있는지 확인하지 못했습니다."
    : watching && access === false ? "Dahri를 허용하고 다시 열면 이 화면에서 이어집니다."
    : watching && access === true ? "휴지통에 버린 앱의 남은 파일을 찾습니다."
    : "버린 앱의 남은 파일을 찾습니다. 전체 디스크 접근 권한은 다른 앱의 데이터에도 적용됩니다.";

  return <StewardDialog titleId="welcome-title" testId="welcome-dialog" size="custom"
    dialogClassName="w-full max-w-[510px] max-h-[94vh] overflow-y-auto px-7 py-6"
    busy={busy} onClose={() => void finish()}>
    <header className="text-center">
      <img src="/apple-touch-icon.png" alt="" className="mx-auto mb-3 size-[56px] rounded-[13px]" />
      <h2 id="welcome-title" className="text-[22px] font-semibold tracking-tight">따리로 Mac 관리하기</h2>
      <p className="mt-1 text-[14px] text-[var(--ink-secondary)]">추가 권한 없이도 캐시와 저장 공간을 확인할 수 있습니다.</p>
    </header>
    <div className="mt-4 divide-y divide-[var(--border-hairline)]">
      <Feature icon={HardDrive} name="캐시 정리" detail="다시 만들 수 있는 캐시를 찾아 정리합니다.">
        <Done>사용 가능</Done>
      </Feature>
      <Feature icon={PieChart} name="저장 공간 분석" detail="공간을 많이 쓰는 앱과 폴더를 확인합니다.">
        <Done>사용 가능</Done>
      </Feature>
    </div>
    <h3 className="mt-2 pt-4 border-t border-[var(--border-hairline)] text-[13px] text-[var(--ink-secondary)] font-medium">
      선택 기능 · 나중에 설정에서 변경할 수 있습니다
    </h3>
    <div className="divide-y divide-[var(--border-hairline)]" aria-live="polite">
      <Feature icon={Bell} name="Mac 알림" detail={config && !config.enabled
        ? "설정에서 자동 점검을 먼저 켜세요." : "공간이 부족하거나 정리할 항목이 생기면 알립니다."}>
        {notified ? <Done>알림 켜짐</Done> : notifications.access === "denied" ?
          <span className="text-[13px] text-[var(--ink-secondary)]">알림 꺼짐</span> :
          <button type="button" className="steward-button" disabled={busy || !config?.enabled || !notifications.access}
            onClick={() => void notifications.save(true, config?.mac_notification_topics?.length ? undefined : ["low", "cache"])}>
            {notifications.busy ? "확인 중…" : "알림 받기"}
          </button>}
      </Feature>
      <Feature icon={Trash2} name="휴지통 확인" detail={trashDetail}>
        {watching && access === true ? <Done>접근 가능</Done> :
          <button type="button" className="steward-button" disabled={busy || checking || !canWatch}
            onClick={() => void requestTrash()}>
            {checking ? "확인 중…" : !watching ? "설정하기" : access === null ? "다시 확인" : "설정 열기"}
          </button>}
      </Feature>
    </div>
    {(error || notifications.error) && <p role="alert" className="text-[13px] text-[var(--blocked)]">{error || notifications.error}</p>}
    <button type="button" className="steward-button steward-primary w-full mt-3 min-h-[40px]"
      data-initial-focus disabled={busy} onClick={() => void finish()}>따리 시작하기</button>
  </StewardDialog>;
}
