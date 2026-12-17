import { useEffect, useState } from "react";
import { dahriApi } from "../../lib/apiClient";
import { formatApiErrorKo } from "../../lib/errorEmpathy";
import type { NotifyFn, StewardConfig, SubjectPrefsPatchRequest, WatchSubjectSummary } from "../../lib/types";

interface Props {
  subjects: WatchSubjectSummary[];
  refreshSeq?: number;
  notificationCountToday?: number;
  onChanged: () => void;
  onNotify: NotifyFn;
}

export function StewardSettingsPanel({ subjects, notificationCountToday, refreshSeq = 0, onChanged, onNotify }: Props) {
  const [saved, setSaved] = useState<StewardConfig | null>(null);
  const [draft, setDraft] = useState<StewardConfig | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    void dahriApi.getStewardSettings().then((config) => {
      if (!current) return;
      setSaved(config);
      setDraft((prev) =>
        prev
          ? {
              ...config,
              enabled: prev.enabled,
              daily_notification_cap: prev.daily_notification_cap,
              sensitivity_preset: prev.sensitivity_preset,
              inactive_cache_days: prev.inactive_cache_days,
              quiet_hours: prev.quiet_hours,
            }
          : config,
      );
    }).catch((err: unknown) => { if (current) setError(formatApiErrorKo(err).title); });
    return () => { current = false; };
  }, [refreshSeq]);
  const groups = new Map<string, WatchSubjectSummary[]>();
  for (const source of subjects) {
    if (source.is_synthetic) continue;
    const personal = source.subject_id.startsWith("personal:") || source.subject_id.startsWith("path:agent_");
    if (!personal && !source.muted && source.sensitivity_multiplier === 1) continue;
    const label = source.subject_id.startsWith("personal:cache_inactive:") ? `${source.label_ko} · 마지막 사용 기록`
      : source.label_ko;
    const group = groups.get(label);
    if (group) group.push(source); else groups.set(label, [source]);
  }
  const updatePref = async (sources: WatchSubjectSummary[], patch: SubjectPrefsPatchRequest) => {
    setBusy(true);
    try {
      const results = await Promise.allSettled(sources.map((source) => dahriApi.patchStewardSubjectPrefs(source.subject_id, patch)));
      onChanged();
      const failed = results.find((result) => result.status === "rejected");
      if (failed?.status === "rejected") throw failed.reason;
      onNotify(patch.reset_sensitivity ? "알림 기준을 처음 값으로 돌렸어요." : patch.muted ? "이 대상의 알림을 껐어요." : "이 대상의 알림을 다시 켰어요.");
    } catch (err) { onNotify(formatApiErrorKo(err).title, "blocked"); }
    finally { setBusy(false); }
  };
  const save = async () => {
    if (!draft || busy) return;
    setBusy(true);
    try {
      const latest = await dahriApi.getStewardSettings().catch(() => null);
      const base = latest ?? saved ?? draft;
      const payload: Partial<StewardConfig> = {
        ...base,
        enabled: draft.enabled,
        daily_notification_cap: draft.daily_notification_cap,
        sensitivity_preset: draft.sensitivity_preset,
        inactive_cache_days: draft.inactive_cache_days,
        quiet_hours: draft.quiet_hours,
      };
      if (latest === null) {
        delete payload.proactive_screenshot_care;
        delete payload.trash_sentinel_enabled;
        delete payload.trash_sentinel_watch_trash;
      }
      const next = await dahriApi.updateStewardSettings(payload);
      setSaved(next); setDraft(next); setError("");
      onChanged(); onNotify("알림 설정을 저장했어요.");
    } catch (err) { setError(formatApiErrorKo(err).title); }
    finally { setBusy(false); }
  };
  const isDirty = Boolean(
    draft &&
      saved &&
      (draft.enabled !== saved.enabled ||
        draft.daily_notification_cap !== saved.daily_notification_cap ||
        draft.sensitivity_preset !== saved.sensitivity_preset ||
        draft.inactive_cache_days !== saved.inactive_cache_days ||
        draft.quiet_hours !== saved.quiet_hours),
  );
  const [start, end] = draft?.quiet_hours.split("-") ?? ["", ""];
  return <section id="steward-settings" aria-label="알림 설정" className="steward-panel p-4 space-y-3">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h2 className="font-semibold">알림 설정</h2>
      {notificationCountToday != null && saved && <p className="steward-secondary text-[13px] tnum">
        <span>오늘 알림 {notificationCountToday} / {saved.daily_notification_cap}건</span> · 전송 대기 중인 알림을 포함해요. 긴급 알림은 한도를 넘어도 보내요.
      </p>}
    </div>
    {error && <p role="alert" className="text-[var(--blocked)]">{error}</p>}
    {!draft && !error && <p className="steward-secondary">설정을 불러오고 있어요…</p>}
    {draft && <form onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <fieldset disabled={busy} className="space-y-3">
        <label className="inline-flex items-center gap-2 font-medium">
          <input type="checkbox" role="switch" checked={draft.enabled}
            onChange={(event) => setDraft({ ...draft, enabled: event.target.checked })} /> 자동 저장 공간 점검
        </label>
        <div className="grid sm:grid-cols-2 gap-3 text-[13px]">
          <label className="grid gap-1">하루 최대 알림 수
            <select className="steward-input" value={draft.daily_notification_cap}
              onChange={(event) => setDraft({ ...draft, daily_notification_cap: Number(event.target.value) })}>
              {Array.from({ length: 10 }, (_, index) => <option key={index} value={index + 1}>{index + 1}건</option>)}
            </select>
          </label>
          <label className="grid gap-1">변화에 반응하는 정도
            <select className="steward-input" value={draft.sensitivity_preset} onChange={(event) =>
              setDraft({ ...draft, sensitivity_preset: event.target.value as StewardConfig["sensitivity_preset"] })}>
              <option value="conservative">차분하게</option><option value="normal">보통</option><option value="sensitive">민감하게</option>
            </select>
          </label>
          <label className="grid gap-1">오래된 빌드 캐시 기준 (일)
            <input type="number" min={1} max={365} step={1} required className="steward-input"
              value={Number.isNaN(draft.inactive_cache_days) ? "" : draft.inactive_cache_days ?? 30}
              onChange={(event) => setDraft({ ...draft, inactive_cache_days: event.currentTarget.valueAsNumber })} />
          </label>
          <label className="grid gap-1">조용한 시간 시작
            <input type="time" required className="steward-input" value={start}
              onChange={(event) => setDraft({ ...draft, quiet_hours: `${event.target.value}-${end}` })} />
          </label>
          <label className="grid gap-1">조용한 시간 종료
            <input type="time" required className="steward-input" value={end}
              onChange={(event) => setDraft({ ...draft, quiet_hours: `${start}-${event.target.value}` })} />
          </label>
        </div>
        <button type="submit" className="steward-button" disabled={!isDirty}>설정 저장</button>
      </fieldset>
    </form>}
    {groups.size > 0 && <section className="pt-3 border-t steward-divider">
      <h3 className="text-[13px] font-medium">대상별 알림</h3>
      {Array.from(groups, ([label, sources]) => {
        const muted = sources.filter((s) => s.muted);
        const on = sources.filter((s) => !s.muted && (s.subject_id.startsWith("personal:") || s.subject_id.startsWith("path:agent_")));
        const sensitive = sources.filter((s) => s.sensitivity_multiplier !== 1);
        return <div key={label} className="flex flex-wrap items-center gap-3 mt-2 text-[13px]">
          <span>{label}{sources.length > 1 && <small className="ml-1 steward-secondary">대상 {sources.length}개</small>}</span>
          {on.length > 0 && <button type="button" className="steward-link" disabled={busy}
            onClick={() => void updatePref(on, { muted: true })}>알림 끄기</button>}
          {muted.length > 0 && <button type="button" className="steward-link" disabled={busy}
            onClick={() => void updatePref(muted, { muted: false })}>다시 알림 받기</button>}
          {sensitive.length > 0 && <button type="button" className="steward-link" disabled={busy}
            onClick={() => void updatePref(sensitive, { reset_sensitivity: true })}>민감도 초기화</button>}
        </div>;
      })}
    </section>}
  </section>;
}
