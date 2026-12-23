import { useEffect, useState, type ReactNode } from "react";
import { dahriApi } from "../../lib/apiClient";
import { getBridge, type MacAccess } from "../../lib/conversation";
import type { StewardConfig } from "../../lib/types";

type Topic = StewardConfig["mac_notification_topics"][number];
const labels: Record<Topic, string> = {
  low: "저장 공간 부족", cache: "앱 종료 후 캐시 정리", remnants: "삭제한 앱의 남은 파일", storage: "용량 변화와 정리 제안",
};
const all = Object.keys(labels) as Topic[];
const changed = "dahri:notification-change";

export function useNotifications() {
  const bridge = getBridge();
  const [access, setAccess] = useState<MacAccess>();
  const [config, setConfig] = useState<StewardConfig>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!bridge) return;
    let generation = 0;
    const read = async () => {
      const current = ++generation;
      try {
        const [status, settings] = await Promise.all([
          bridge.postMessage({ op: "notificationStatus" }).catch(() => undefined), dahriApi.getStewardSettings(),
        ]);
        if (current !== generation) return;
        setAccess(status);
        setConfig(settings);
        setError(status ? "" : "Mac 알림 상태를 확인하지 못했습니다.");
      } catch {
        if (current === generation) setError("Mac 알림 상태를 확인하지 못했습니다.");
      }
    };
    void read();
    window.addEventListener("focus", read);
    window.addEventListener(changed, read);
    return () => {
      ++generation;
      window.removeEventListener("focus", read);
      window.removeEventListener(changed, read);
    };
  }, [bridge]);

  const save = async (active: boolean, topics?: Topic[]) => {
    if (!bridge || busy || !access) return;
    setBusy(true);
    setError("");
    try {
      if (access === "denied") {
        if (!await bridge.postMessage({ op: "openNotificationSettings" })) throw new Error();
        return;
      }
      // Persist scope first. A poll can run as soon as macOS grants permission.
      setConfig(await dahriApi.updateStewardSettings({
        mac_notifications_enabled: active,
        ...(topics ? { mac_notification_topics: topics } : {}),
      }));
      if (active && access === "undecided") {
        const status = await bridge.postMessage({ op: "requestNotifications" });
        if (status === "undecided") throw new Error();
        setAccess(status);
      }
      window.dispatchEvent(new Event(changed));
    } catch {
      setError("Mac 알림 설정을 변경하지 못했습니다. 다시 시도해 주세요.");
    } finally {
      setBusy(false);
    }
  };
  return { access, busy, error, config, save, setConfig };
}

export function NotificationOffer({ topic }: { topic: "cache" | "low" }) {
  const { access, config, busy, save, error } = useNotifications();
  const key = "dahri-dismiss-" + topic;
  const [hidden, setHidden] = useState(() => {
    try { return window.localStorage.getItem(key) === "1"; }
    catch { return false; }
  });
  if (hidden || !config?.enabled || access !== "undecided") return null;
  return <div className="text-[13px] mt-2">
    <p>{topic === "cache" ? "사용 중인 앱을 종료하면 정리할 캐시가 있는지 다시 확인합니다."
      : "저장 공간이 부족할 때 Mac 알림으로 알려드립니다."}</p>
    <button type="button" className="steward-link" disabled={busy} onClick={() => void save(true, [topic])}>
      {topic === "cache" ? "종료 후 알림 받기" : "공간 부족 알림 받기"}</button>
    <button type="button" className="steward-link ml-2" disabled={busy}
      onClick={() => {
        setHidden(true);
        try { window.localStorage.setItem(key, "1"); } catch { /* Session only. */ }
      }}>나중에</button>
    {error && <p role="alert">{error}</p>}
  </div>;
}

export function MacNotifications({ children, enabled }: { children: ReactNode; enabled: boolean }) {
  const { access, config, busy, save, error } = useNotifications();
  if (!getBridge()) return <>{children}</>;
  const topics = config?.mac_notification_topics ?? [];
  const on = access === "allowed" && config?.mac_notifications_enabled;
  return <div className="border-t steward-divider pt-3 space-y-3 text-[13px]">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h3 className="font-medium text-[14px]">Mac 알림</h3>
        <p className="steward-secondary">{access === "denied" ? "시스템 설정에서 따리의 알림이 꺼져 있습니다."
          : !enabled ? "자동 점검을 켜고 저장하면 알림을 받을 수 있습니다."
          : topics.length ? topics.map(topic => labels[topic]).join(" · ") : "받을 알림을 선택해 주세요."}</p>
      </div>
      <button type="button" className="steward-button" disabled={!access || busy || (!enabled && !on)}
        onClick={() => void save(!on)}>
        {busy ? "확인 중…" : access === "denied" ? "시스템 설정 열기" : on ? "Mac 알림 끄기" : "Mac 알림 켜기"}
      </button>
    </div>
    {error && <p role="alert">{error}</p>}
    {on && <>
      <div className="grid sm:grid-cols-2 gap-2">
        {all.map(topic => <label key={topic} className="inline-flex items-center gap-2">
          <input type="checkbox" role="switch" disabled={busy} checked={topics.includes(topic)}
            onChange={e => void save(true, e.target.checked ? [...topics, topic] : topics.filter(t => t !== topic))} />
          {labels[topic]}
        </label>)}
      </div>
      {children}
    </>}
  </div>;
}
