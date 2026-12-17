import { useEffect, useState } from "react";
import { dahriApi } from "../../lib/apiClient";
import type {
  DeveloperActivity,
  DisconnectedIdeWorkspace,
  NotifyFn,
  StorageSamplePoint,
} from "../../lib/types";
import { AiWeightDuplicatesCard } from "../storage/AiWeightDuplicatesCard";
import { DisconnectedIdeWorkspacesSection } from "./DisconnectedIdeWorkspacesSection";
import { formatBytesSummaryKo as size, Sparkline } from "./Sparkline";

type Activity = DeveloperActivity;
type Tool = Activity["tools"][number];
const reasons = {
  primary: "주 작업 폴더",
  locked: "잠김",
  protected: "보호 경로 또는 연결 범위 밖",
  busy: "Git 작업 진행 중",
  dirty: "변경 사항 있음",
  recent: "최근 21일 안에 커밋",
  unmerged: "기준 브랜치에 미포함",
  review: "검토 가능 · 변경 없음 · 마지막 커밋 21일 초과",
  unknown: "상태 확인 불가",
};
const date = (stamp: string) => new Date(stamp).toLocaleString("ko-KR", {
  month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
});

function ToolTrend({ tool }: { tool: Tool }) {
  const [points, setPoints] = useState<StorageSamplePoint[]>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    void dahriApi.getStewardSubjectSeries(tool.subject_id, "7d", false)
      .then((data) => { if (active) setPoints(data.is_synthetic ? [] : data.points); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [tool.subject_id]);
  if (failed) return <p className="steward-secondary">추세를 확인하지 못했어요.</p>;
  if (!points) return <p className="steward-secondary">추세를 불러오는 중…</p>;
  const complete = points.filter((p) => p.status === "complete" && p.bytes != null);
  return complete.length < 2
    ? <p className="steward-secondary">측정이 두 번 이상 완료되면 추세를 보여 드려요.</p>
    : <Sparkline points={complete} labelKo={tool.label_ko} windowLabelKo="7일" width={220} height={40} />;
}

function GitDetails() {
  const [data, setData] = useState<Activity>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    void dahriApi.getStewardDeveloperActivity(true, { signal: controller.signal })
      .then(setData).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);
  if (failed) return <p role="alert">Git 정보를 가져오지 못했어요. 닫았다가 다시 열어 주세요.</p>;
  if (!data) return <p role="status">작업 폴더를 확인하는 중…</p>;
  const protectedCount = data.worktrees?.filter((t) => t.status === "protected").length ?? 0;
  return <div className="mt-2 text-[13px]">
    <p className="steward-secondary">로컬 기록만 확인해요. 주 작업 폴더는 검토 대상에서 빼고, 폴더를 삭제하지 않아요.</p>
    {data.git_notice ?? (!data.worktrees?.some((t) => t.status !== "primary") &&
      <p>연결한 프로젝트에 추가 작업 폴더가 없어요.</p>)}
    {protectedCount > 0 && <p className="my-1">연결 범위 밖이거나 보호된 작업 폴더 {protectedCount}개는 열지 않았어요.</p>}
    <ul>{data.worktrees?.filter((t) => t.status !== "protected").map((tree, i) =>
      <li key={i} className="py-1.5 border-b last:border-b-0 steward-divider break-all">
        {tree.status === "primary" ? tree.project : `${tree.project} / ${tree.folder}`} · {reasons[tree.status]}
        <small className="block steward-secondary">
          {tree.base ? `기준 ${tree.base}` : "기준 브랜치 미확인"}
          {tree.status !== "primary" && (tree.included == null ? " · 포함 미확인" : tree.included ? " · 커밋 포함" : " · 커밋 미포함")}
        </small>
      </li>)}</ul>
  </div>;
}

export function DeveloperActivityPanel({
  refreshSeq = 0,
  onNotify,
  onMutated,
}: {
  refreshSeq?: number;
  onNotify?: NotifyFn;
  onMutated?: () => Promise<void> | void;
}) {
  const [tools, setTools] = useState<Tool[]>();
  const [disconnectedWorkspaces, setDisconnectedWorkspaces] = useState<DisconnectedIdeWorkspace[]>([]);
  const [ideNotice, setIdeNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState("");
  const [showGit, setShowGit] = useState(false);
  const [showAiWeights, setShowAiWeights] = useState(false);
  const [failed, setFailed] = useState(false);
  const [localRefreshSeq, setLocalRefreshSeq] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    void dahriApi.getStewardDeveloperActivity(false, { signal: controller.signal })
      .then((data) => {
        setTools(data.tools);
        setDisconnectedWorkspaces(
          Array.isArray(data.disconnected_workspaces) ? data.disconnected_workspaces : [],
        );
        setIdeNotice(data.ide_notice ?? null);
        setFailed(false);
      })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [refreshSeq, localRefreshSeq]);

  const handleChildMutated = async () => {
    setLocalRefreshSeq((n) => n + 1);
    await onMutated?.();
  };

  const top = tools?.[0];
  const compared = tools?.filter((t) => t.delta_bytes != null).length ?? 0;
  const summary = failed ? "도구별 측정 기록을 불러오지 못했어요."
    : !tools ? "측정 기록을 불러오는 중…"
    : !top ? "연결한 AI 도구가 없어요."
    : !compared ? "최근 2시간과 7일 전 측정이 모두 완료되면 증가량을 비교해요."
    : !top.growth_share ? `비교 가능한 도구 ${compared}개에서 용량 증가가 없었어요.`
    : `${top.label_ko}의 용량이 가장 많이 늘었어요. 비중은 비교 가능한 도구 ${compared}개의 증가량 합계 기준이에요.`;
  return <section className="steward-panel p-4 min-w-0" aria-label="개발 환경">
    <h2 className="font-semibold">AI 도구의 7일간 용량 변화</h2>
    <p className="steward-secondary my-1 text-[13px]" role="status">{summary}</p>
    {!failed && <ul>{tools?.map((tool) => {
      const delta = tool.delta_bytes;
      const open = selected === tool.subject_id;
      return <li key={tool.subject_id} className="border-b last:border-b-0 steward-divider py-2 text-[13px]">
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="steward-link mr-auto" aria-expanded={open}
            onClick={() => setSelected(open ? "" : tool.subject_id)}>
            {tool.label_ko} {open ? "추세 닫기" : "추세 보기"}
          </button>
          {tool.current_bytes == null ? "최근 2시간 내 완료 기록 없음" : size(tool.current_bytes)}
          {delta != null && <span className="tnum">
            {delta === 0 ? "변화 없음" : (delta < 0 ? "−" : "+") + size(delta)}
            {!!tool.growth_share && ` (${(100 * tool.growth_share).toFixed(1)}%)`}
          </span>}
        </div>
        {tool.measured_at && <small className="steward-secondary">
          {tool.previous_at ? `${date(tool.previous_at)} → ${date(tool.measured_at)}`
            : `${date(tool.measured_at)} 측정 · 7일 전 비교 기록 없음`}
        </small>}
        {open && <ToolTrend key={refreshSeq} tool={tool} />}
      </li>;
    })}</ul>}
    <div className="flex flex-wrap gap-2 mt-3">
      <button type="button" className="steward-button" aria-expanded={showGit}
        onClick={() => setShowGit(!showGit)}>Git 작업 폴더 {showGit ? "닫기" : "확인"}</button>
      <button type="button" className="steward-button" aria-expanded={showAiWeights}
        data-testid="developer-ai-weights-toggle"
        onClick={() => setShowAiWeights(!showAiWeights)}>AI 모델 중복 {showAiWeights ? "닫기" : "확인"}</button>
    </div>
    {showGit && <GitDetails />}
    <DisconnectedIdeWorkspacesSection
      workspaces={disconnectedWorkspaces}
      ideNotice={ideNotice}
      onMutated={handleChildMutated}
      onNotify={onNotify}
    />
    {showAiWeights && (
      <div className="mt-3">
        <AiWeightDuplicatesCard onNotify={onNotify} onMutated={handleChildMutated} />
      </div>
    )}
  </section>;
}
