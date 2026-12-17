import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  BookmarkCheck,
  CheckCircle2,
  ChevronRight,
  Code2,
  PauseCircle,
  PlayCircle,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";
import { dahriApi } from "../lib/apiClient";
import { DevDetails, useDevMode } from "../lib/devMode";
import { formatApiErrorKo, truncateMiddle, type FriendlyErrorKo } from "../lib/errorEmpathy";
import {
  CANONICAL_DEST_META,
  type ActiveYamlRule,
  type GraduatedRuleCandidate,
  type MemoryScope,
  type RuleDecisionAction,
  type RuleSpec,
  type ScopedMemory,
} from "../lib/types";

export interface RulesGraduationPanelProps {
  onRuleChanged?: () => void;
  onNotify?: (
    message: string,
    tone?: "safe" | "pending" | "blocked",
    action?: { label: string; onClick: () => void },
  ) => void;
}

const MEMORY_SCOPE_META: Record<
  MemoryScope,
  { labelKo: string; bg: string; color: string }
> = {
  file: {
    labelKo: "이번 한 번만",
    bg: "var(--bg-subtle)",
    color: "var(--ink-secondary)",
  },
  folder_project: {
    labelKo: "이 폴더에서 계속",
    bg: "var(--accent-tint)",
    color: "var(--accent)",
  },
  global: {
    labelKo: "앞으로 계속",
    bg: "var(--shield-tint)",
    color: "var(--shield)",
  },
};

function getRuleStatusMeta(status: ActiveYamlRule["status"]) {
  switch (status) {
    case "ACTIVE":
      return {
        label: "사용 중",
        bg: "var(--safe-tint)",
        color: "var(--safe)",
      };
    case "DISABLED":
      return {
        label: "잠시 꺼둠",
        bg: "var(--pending-tint)",
        color: "var(--pending)",
      };
    case "REJECTED":
      return {
        label: "사용 안 함",
        bg: "var(--blocked-tint)",
        color: "var(--blocked)",
      };
  }
}

function formatExtLabel(exts: string[]): string {
  const cleaned = exts
    .map((e) => e.replace(/^\./, "").trim().toUpperCase())
    .filter(Boolean);
  if (cleaned.length === 0) return "모든 파일";
  return `${cleaned.join(" · ")} 파일`;
}

function extractFolderName(pathStr?: string | null): string | null {
  if (!pathStr) return null;
  const trimmed = pathStr.replace(/\/+$/, "");
  if (!trimmed) return null;
  const parts = trimmed.split("/");
  return parts[parts.length - 1] || trimmed;
}

function describeRuleWhen(spec: RuleSpec): string {
  const parts: string[] = [];
  const folder = extractFolderName(spec.match_source_root);
  if (folder) {
    parts.push(`'${folder}' 폴더의`);
  }
  parts.push(formatExtLabel(spec.match_ext));
  if (spec.match_ocr_any.length > 0) {
    const keywords = spec.match_ocr_any.map((kw) => `'${kw}'`).join(", ");
    parts.push(`내용에 ${keywords} 단어가 있으면`);
  } else {
    parts.push("같은 조건에 맞으면");
  }
  return parts.join(" ");
}

function describeRuleThen(spec: RuleSpec): string {
  const destMeta = spec.destination_root_id
    ? CANONICAL_DEST_META[spec.destination_root_id]
    : null;
  const destPart = destMeta
    ? spec.relative_subpath
      ? `'${destMeta.labelKo} / ${spec.relative_subpath}' 폴더로 옮겨요`
      : `'${destMeta.labelKo}' 폴더로 옮겨요`
    : null;

  const tagsPart =
    spec.action_tags.length > 0
      ? `태그(${spec.action_tags.map((t) => `#${t}`).join(" ")})를 붙여요`
      : null;

  if (spec.action_op === "write_tags") {
    return tagsPart
      ? `위치는 그대로 두고 ${tagsPart}`
      : "위치는 그대로 두고 태그만 붙여요";
  }

  if (spec.action_op === "rename") {
    return "폴더는 그대로 두고 이름을 다듬고 태그를 붙여요";
  }

  if (tagsPart && destPart) {
    const tagsPrefix = `태그(${spec.action_tags.map((t) => `#${t}`).join(" ")})를 붙이고`;
    return `${tagsPrefix} ${destPart}`;
  }
  return destPart ?? tagsPart ?? "정해진 폴더로 정리해요";
}

function WhenThenBlock({
  spec,
  yamlPreview,
  ruleId,
}: {
  spec: RuleSpec;
  yamlPreview: string;
  ruleId: string;
}) {
  const { devMode } = useDevMode();
  const whenSummary = describeRuleWhen(spec);
  const thenSummary = describeRuleThen(spec);
  const destMeta = spec.destination_root_id
    ? CANONICAL_DEST_META[spec.destination_root_id]
    : null;

  return (
    <div className="space-y-2.5">
      <div
        className="grid grid-cols-1 md:grid-cols-[1fr_auto_1fr] items-stretch gap-2.5"
        data-testid={`rule-when-then-${ruleId}`}
      >
        {/* When */}
        <div
          className="rounded-[8px] px-3.5 py-2.5 space-y-1.5"
          style={{ background: "var(--bg-canvas)" }}
        >
          <div className="flex items-center gap-1.5 text-[12px] font-semibold" style={{ color: "var(--ink-muted)" }}>
            <span>조건</span>
            {devMode && <span className="font-mono-tabular opacity-75">When</span>}
          </div>
          <p className="text-[13.5px] font-medium leading-[1.45]" style={{ color: "var(--ink-primary)" }}>
            {whenSummary}
          </p>
          <div className="flex flex-wrap gap-1.5 pt-0.5">
            {spec.match_ext.map((ext) => (
              <span
                key={ext}
                className="px-2 py-0.5 rounded-[4px] font-mono-tabular text-[12px]"
                style={{
                  background: "var(--bg-subtle)",
                  color: "var(--ink-secondary)",
                }}
              >
                {ext.startsWith(".") ? ext : `.${ext}`}
              </span>
            ))}
            {spec.match_ocr_any.map((kw) => (
              <span
                key={kw}
                className="px-2 py-0.5 rounded-[4px] text-[12px]"
                style={{
                  background: "var(--accent-tint)",
                  color: "var(--accent)",
                }}
              >
                {kw}
              </span>
            ))}
          </div>
        </div>

        {/* Arrow Connector */}
        <div
          className="hidden md:flex items-center justify-center px-0.5"
          style={{ color: "var(--ink-muted)" }}
          aria-hidden="true"
        >
          <ArrowRight size={15} strokeWidth={1.7} />
        </div>

        {/* Then */}
        <div
          className="rounded-[8px] px-3.5 py-2.5 space-y-1.5"
          style={{ background: "var(--bg-canvas)" }}
        >
          <div className="flex items-center gap-1.5 text-[12px] font-semibold" style={{ color: "var(--ink-muted)" }}>
            <span>동작</span>
            {devMode && <span className="font-mono-tabular opacity-75">Then</span>}
          </div>
          <p className="text-[13.5px] font-medium leading-[1.45]" style={{ color: "var(--ink-primary)" }}>
            {thenSummary}
          </p>
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            {destMeta && (
              <span
                className="px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                style={{
                  background: "var(--safe-tint)",
                  color: "var(--safe)",
                }}
              >
                {destMeta.labelKo}
                {spec.relative_subpath ? ` / ${spec.relative_subpath}` : ""}
              </span>
            )}
            {spec.action_tags.map((tag) => (
              <span
                key={tag}
                className="px-2 py-0.5 rounded-[4px] text-[12px]"
                style={{
                  background: "var(--bg-subtle)",
                  color: "var(--ink-secondary)",
                }}
              >
                #{tag}
              </span>
            ))}
            {spec.rename_template && (
              <span
                className="px-2 py-0.5 rounded-[4px] font-mono-tabular text-[12px]"
                style={{
                  background: "var(--bg-subtle)",
                  color: "var(--ink-muted)",
                }}
              >
                {spec.rename_template}
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Collapsed YAML Disclosure */}
      <DevDetails
        className="group rounded-[6px]"
        style={{ background: "var(--bg-canvas)" }}
        testId={`rule-yaml-details-${ruleId}`}
        summaryTestId={`rule-yaml-toggle-${ruleId}`}
        summaryClassName="cursor-pointer select-none px-3 py-1.5 flex items-center gap-1.5 text-[12px] font-medium list-none [&::-webkit-details-marker]:hidden"
        summary={
          <span
            className="flex items-center gap-1.5 w-full"
            style={{ color: "var(--ink-secondary)" }}
          >
            <ChevronRight
              size={13}
              className="transition-transform group-open:rotate-90 shrink-0"
              aria-hidden="true"
            />
            <Code2 size={13} strokeWidth={1.7} aria-hidden="true" />
            <span>규칙 코드 보기</span>
            {devMode && (
              <span
                className="ml-auto font-mono-tabular text-[12px]"
                style={{ color: "var(--ink-muted)" }}
              >
                {ruleId}
              </span>
            )}
          </span>
        }
      >
        <pre
          className="px-3 pb-3 pt-1 font-mono-tabular text-[12px] leading-[1.5] overflow-x-auto"
          style={{ color: "var(--ink-primary)" }}
          data-testid={`rule-yaml-content-${ruleId}`}
        >
          {yamlPreview}
        </pre>
      </DevDetails>
    </div>
  );
}

export function RulesGraduationPanel({
  onRuleChanged,
  onNotify,
}: RulesGraduationPanelProps) {
  const { devMode } = useDevMode();
  const [candidates, setCandidates] = useState<GraduatedRuleCandidate[]>([]);
  const [rules, setRules] = useState<ActiveYamlRule[]>([]);
  const [memories, setMemories] = useState<ScopedMemory[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyRuleId, setBusyRuleId] = useState<string | null>(null);
  const [confirmRevokeMemoryId, setConfirmRevokeMemoryId] = useState<string | null>(null);
  const [revokingMemoryId, setRevokingMemoryId] = useState<string | null>(null);
  const [errorInfo, setErrorInfo] = useState<FriendlyErrorKo | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setErrorInfo(null);
    const [rulesRes, memRes] = await Promise.allSettled([
      dahriApi.getRules(),
      dahriApi.getMemories(),
    ]);

    if (rulesRes.status === "fulfilled") {
      setCandidates(Array.isArray(rulesRes.value?.candidates) ? rulesRes.value.candidates : []);
      setRules(Array.isArray(rulesRes.value?.rules) ? rulesRes.value.rules : []);
    } else {
      setErrorInfo(formatApiErrorKo(rulesRes.reason));
    }

    if (memRes.status === "fulfilled") {
      setMemories(Array.isArray(memRes.value?.memories) ? memRes.value.memories : []);
    } else if (rulesRes.status === "fulfilled") {
      // Only surface memory error if rules succeeded; never block rule display
      setMemories([]);
    }

    setLoading(false);
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleRuleDecision = async (ruleId: string, action: RuleDecisionAction) => {
    setBusyRuleId(ruleId);
    setErrorInfo(null);
    try {
      await dahriApi.decideRule(ruleId, action);
      const actionMessages: Record<RuleDecisionAction, string> = {
        approve: "자동 정리 규칙을 켰어요.",
        reject: "새 규칙 추천을 숨겼어요.",
        disable: "자동 정리 규칙을 잠시 껐어요.",
        enable: "자동 정리 규칙을 다시 켰어요.",
      };
      onNotify?.(
        actionMessages[action],
        action === "reject" ? "pending" : "safe",
      );
      await loadAll();
      onRuleChanged?.();
    } catch (err) {
      setErrorInfo(formatApiErrorKo(err));
    } finally {
      setBusyRuleId(null);
    }
  };

  const handleConfirmRevokeMemory = async (memoryId: string) => {
    setRevokingMemoryId(memoryId);
    setErrorInfo(null);
    try {
      await dahriApi.deleteMemory(memoryId);
      setConfirmRevokeMemoryId(null);
      setMemories((prev) => prev.filter((m) => m.memory_id !== memoryId));
      onNotify?.(
        "기억한 정리 방식을 지웠어요. 앞으로는 이 방식을 자동으로 적용하지 않아요.",
        "pending",
      );
      await loadAll();
      onRuleChanged?.();
    } catch (err) {
      setConfirmRevokeMemoryId(null);
      setErrorInfo(formatApiErrorKo(err));
    } finally {
      setRevokingMemoryId(null);
    }
  };

  return (
    <section
      aria-label="자동 정리 규칙과 기억한 정리 방식"
      className="space-y-6"
      data-testid="rules-graduation-panel"
    >
      {errorInfo && (
        <div
          role="alert"
          className="rounded-[10px] border p-4 space-y-1 text-[13px]"
          style={{
            background: "var(--blocked-tint)",
            borderColor: "var(--blocked-border)",
            color: "var(--blocked)",
          }}
        >
          <div className="flex items-center gap-2 font-semibold">
            <ShieldAlert size={15} aria-hidden="true" />
            <span>{errorInfo.title}</span>
          </div>
          <p style={{ color: "var(--ink-primary)" }}>{errorInfo.cause}</p>
          <p className="text-[12px]" style={{ color: "var(--ink-secondary)" }}>
            {errorInfo.actionHint}
          </p>
        </div>
      )}

      {/* 1. Candidate & Active Rules */}
      <div
        className="rounded-[10px] border overflow-hidden"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
        }}
      >
        <div
          className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-2"
          style={{
            background: "var(--bg-shell)",
            borderColor: "var(--border-hairline)",
          }}
        >
          <div className="flex items-center gap-2">
            <Sparkles size={15} strokeWidth={1.7} style={{ color: "var(--accent)" }} aria-hidden="true" />
            <h2 className="text-[15px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              자동 정리 규칙
            </h2>
          </div>

          <div className="flex items-center gap-2 text-[12px] font-mono-tabular">
            <span style={{ color: "var(--ink-muted)" }}>
              추천 {candidates.length} · 사용 중 {rules.length}
            </span>
            <button
              type="button"
              onClick={() => void loadAll()}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px]"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-hairline)",
                color: "var(--ink-secondary)",
              }}
            >
              <RefreshCw size={12} className={loading ? "animate-spin" : ""} aria-hidden="true" />
              <span>새로고침</span>
            </button>
          </div>
        </div>

        <div className="divide-y divide-[var(--border-hairline)]" style={{ borderColor: "var(--border-hairline)" }}>
          {/* Candidates Section */}
          <div className="p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-[13.5px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                새 규칙 추천
              </h3>
              <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
                {candidates.length}개
              </span>
            </div>

            {loading && candidates.length === 0 ? (
              <p className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                새 규칙 추천을 불러오고 있어요…
              </p>
            ) : candidates.length === 0 ? (
              <p className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                비슷하게 3번 수정하면 자동 규칙으로 추천해요.
              </p>
            ) : (
              <div className="divide-y divide-[var(--border-hairline)]" style={{ borderColor: "var(--border-hairline)" }}>
                {candidates.map((cand) => {
                  const hasRegressionFp = cand.regression_fp_count > 0;
                  const isBusy = busyRuleId === cand.rule_id;

                  return (
                    <div
                      key={cand.rule_id}
                      className="py-4 first:pt-1 last:pb-1 space-y-3"
                      style={{ borderColor: "var(--border-hairline)" }}
                      data-testid={`rule-candidate-${cand.rule_id}`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className="px-2 py-0.5 rounded-[4px] text-[12px] font-mono-tabular font-medium"
                            style={{
                              background: "var(--accent-tint)",
                              color: "var(--accent)",
                            }}
                          >
                            비슷한 수정 {cand.support_count}번
                          </span>
                          <span
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[12px] font-mono-tabular font-medium"
                            style={
                              hasRegressionFp
                                ? {
                                    background: "var(--blocked-tint)",
                                    color: "var(--blocked)",
                                  }
                                : {
                                    background: "var(--safe-tint)",
                                    color: "var(--safe)",
                                  }
                            }
                          >
                            {hasRegressionFp ? (
                              <AlertTriangle size={12} aria-hidden="true" />
                            ) : (
                              <CheckCircle2 size={12} aria-hidden="true" />
                            )}
                            <span>
                              {hasRegressionFp
                                ? `이전에 건너뛴 파일 ${cand.regression_fp_count}개와 겹침`
                                : "충돌 없음"}
                            </span>
                          </span>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            disabled={hasRegressionFp || isBusy}
                            onClick={() => void handleRuleDecision(cand.rule_id, "approve")}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] text-[12.5px] font-medium disabled:opacity-45 disabled:cursor-not-allowed"
                            style={{
                              background: "var(--accent)",
                              color: "var(--accent-ink)",
                            }}
                            data-testid={`approve-rule-${cand.rule_id}`}
                          >
                            <CheckCircle2 size={13} aria-hidden="true" />
                            <span>규칙 사용하기</span>
                          </button>

                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleRuleDecision(cand.rule_id, "reject")}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border text-[12.5px] font-medium disabled:opacity-45"
                            style={{
                              background: "var(--blocked-tint)",
                              borderColor: "var(--blocked-border)",
                              color: "var(--blocked)",
                            }}
                            data-testid={`reject-rule-${cand.rule_id}`}
                          >
                            <XCircle size={13} aria-hidden="true" />
                            <span>건너뛰기</span>
                          </button>
                        </div>
                      </div>

                      {hasRegressionFp && (
                        <p
                          className="text-[12.5px] px-3 py-2 rounded-[6px]"
                          style={{
                            background: "var(--blocked-tint)",
                            color: "var(--blocked)",
                          }}
                        >
                          이전에 건너뛴 파일 {cand.regression_fp_count}개가 이 규칙 조건과 겹쳐
                          바로 켤 수 없어요. 이 추천을 건너뛰거나 조건을 더 좁혀 주세요.
                        </p>
                      )}

                      <WhenThenBlock
                        spec={cand.spec}
                        yamlPreview={cand.yaml_preview}
                        ruleId={cand.rule_id}
                      />
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Registered Rules Section */}
          <div className="p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-[13.5px] font-semibold" style={{ color: "var(--ink-primary)" }}>
                사용 중인 규칙
              </h3>
              <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
                {rules.length}개
              </span>
            </div>

            {rules.length === 0 ? (
              <p className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                아직 사용 중인 자동 규칙이 없어요.
              </p>
            ) : (
              <div className="divide-y divide-[var(--border-hairline)]" style={{ borderColor: "var(--border-hairline)" }}>
                {rules.map((rule) => {
                  const badge = getRuleStatusMeta(rule.status);
                  const isBusy = busyRuleId === rule.rule_id;

                  return (
                    <div
                      key={rule.rule_id}
                      className="py-4 first:pt-1 last:pb-1 space-y-3"
                      style={{ borderColor: "var(--border-hairline)" }}
                      data-testid={`registered-rule-${rule.rule_id}`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                            style={{
                              background: badge.bg,
                              color: badge.color,
                            }}
                          >
                            {rule.status === "ACTIVE" ? (
                              <CheckCircle2 size={12} aria-hidden="true" />
                            ) : rule.status === "DISABLED" ? (
                              <PauseCircle size={12} aria-hidden="true" />
                            ) : (
                              <XCircle size={12} aria-hidden="true" />
                            )}
                            <span>{badge.label}</span>
                          </span>
                          {devMode && (
                            <span
                              className="font-mono-tabular text-[12px]"
                              style={{ color: "var(--ink-muted)" }}
                            >
                              {rule.rule_id}
                            </span>
                          )}
                        </div>

                        <div className="flex items-center gap-1.5">
                          {rule.status === "ACTIVE" && (
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => void handleRuleDecision(rule.rule_id, "disable")}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium"
                              style={{
                                background: "var(--bg-panel)",
                                borderColor: "var(--border-strong)",
                                color: "var(--ink-primary)",
                              }}
                              data-testid={`disable-rule-${rule.rule_id}`}
                            >
                              <PauseCircle size={13} aria-hidden="true" />
                              <span>잠시 끄기</span>
                            </button>
                          )}
                          {rule.status === "DISABLED" && (
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => void handleRuleDecision(rule.rule_id, "enable")}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium"
                              style={{
                                background: "var(--safe-tint)",
                                borderColor: "var(--safe-border)",
                                color: "var(--safe)",
                              }}
                              data-testid={`enable-rule-${rule.rule_id}`}
                            >
                              <PlayCircle size={13} aria-hidden="true" />
                              <span>다시 켜기</span>
                            </button>
                          )}
                        </div>
                      </div>

                      <WhenThenBlock
                        spec={rule.spec}
                        yamlPreview={rule.yaml_preview}
                        ruleId={rule.rule_id}
                      />
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* 2. Integrated Active Scoped Memories Section */}
      <div
        className="rounded-[10px] border overflow-hidden"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border-hairline)",
        }}
        data-testid="scoped-memories-section"
      >
        <div
          className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-2"
          style={{
            background: "var(--bg-shell)",
            borderColor: "var(--border-hairline)",
          }}
        >
          <div className="flex items-center gap-2">
            <BookmarkCheck size={15} strokeWidth={1.7} style={{ color: "var(--shield)" }} aria-hidden="true" />
            <h2 className="text-[15px] font-semibold" style={{ color: "var(--ink-primary)" }}>
              기억한 정리 방식
            </h2>
          </div>
          <span className="font-mono-tabular text-[12px]" style={{ color: "var(--ink-muted)" }}>
            {memories.length}개
          </span>
        </div>

        {loading && memories.length === 0 ? (
          <div className="p-4 text-[13px]" style={{ color: "var(--ink-muted)" }}>
            기억한 정리 방식을 불러오고 있어요…
          </div>
        ) : memories.length === 0 ? (
          <div className="p-4 text-[13px]" style={{ color: "var(--ink-muted)" }}>
            아직 기억한 정리 방식이 없어요. 정리할 파일에서 직접 수정하면 여기에 쌓이고,
            비슷하게 3번 수정하면 자동 규칙으로 추천해요.
          </div>
        ) : (
          <div className="divide-y divide-[var(--border-hairline)]" style={{ borderColor: "var(--border-hairline)" }}>
            {memories.map((mem) => {
              const scopeMeta = MEMORY_SCOPE_META[mem.scope] ?? MEMORY_SCOPE_META.file;
              const progress = Math.max(1, Math.min(3, mem.support_progress ?? 1));
              const isReady = progress >= 3;
              const destMeta = mem.correction.target_dest_id
                ? CANONICAL_DEST_META[mem.correction.target_dest_id]
                : null;
              const folderLabel = extractFolderName(mem.correction.source_root);
              const extClean = mem.correction.ext.replace(/^\./, "").toUpperCase();
              const isConfirming = confirmRevokeMemoryId === mem.memory_id;
              const isRevoking = revokingMemoryId === mem.memory_id;

              return (
                <div
                  key={mem.memory_id}
                  className="p-4 flex flex-col gap-3"
                  data-testid={`memory-row-${mem.memory_id}`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1.5 min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className="px-2 py-0.5 rounded-[4px] text-[12px] font-medium"
                          style={{
                            background: scopeMeta.bg,
                            color: scopeMeta.color,
                          }}
                          data-testid={`memory-scope-${mem.memory_id}`}
                        >
                          {scopeMeta.labelKo}
                        </span>

                        {extClean && (
                          <span
                            className="px-2 py-0.5 rounded-[4px] font-mono-tabular text-[12px]"
                            style={{
                              background: "var(--bg-subtle)",
                              color: "var(--ink-secondary)",
                            }}
                          >
                            .{extClean.toLowerCase()}
                          </span>
                        )}

                        {folderLabel && (
                          <span
                            className="text-[12.5px] font-medium"
                            style={{ color: "var(--ink-primary)" }}
                            title={mem.correction.source_root}
                          >
                            {truncateMiddle(folderLabel, 28)} 폴더
                          </span>
                        )}

                        {destMeta && (
                          <span
                            className="inline-flex items-center gap-1 text-[12.5px]"
                            style={{ color: "var(--safe)" }}
                          >
                            <ArrowRight size={12} aria-hidden="true" />
                            <span>
                              {destMeta.labelKo}
                              {mem.correction.relative_subpath
                                ? ` / ${mem.correction.relative_subpath}`
                                : ""}
                            </span>
                          </span>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5">
                        {(mem.correction.ocr_keywords ?? []).map((kw) => (
                          <span
                            key={kw}
                            className="px-2 py-0.5 rounded-[4px] text-[12px]"
                            style={{
                              background: "var(--accent-tint)",
                              color: "var(--accent)",
                            }}
                          >
                            단어: {kw}
                          </span>
                        ))}
                        {(mem.correction.tags ?? []).map((tag) => (
                          <span
                            key={tag}
                            className="px-2 py-0.5 rounded-[4px] text-[12px]"
                            style={{
                              background: "var(--bg-subtle)",
                              color: "var(--ink-secondary)",
                            }}
                          >
                            #{tag}
                          </span>
                        ))}
                      </div>

                      {mem.correction.evidence_note && (
                        <p className="text-[12.5px]" style={{ color: "var(--ink-secondary)" }}>
                          {mem.correction.evidence_note}
                        </p>
                      )}
                    </div>

                    {/* Right side: Progress & 2-step Revoke */}
                    <div className="flex flex-wrap items-center gap-3 shrink-0">
                      <div className="flex flex-col items-end gap-1 min-w-[116px]">
                        <div className="flex items-center gap-1.5 text-[12px] font-mono-tabular">
                          <span style={{ color: "var(--ink-muted)" }}>자동 규칙 추천</span>
                          <span
                            className="font-semibold"
                            style={{ color: isReady ? "var(--safe)" : "var(--accent)" }}
                            data-testid={`memory-progress-${mem.memory_id}`}
                          >
                            {progress}/3
                          </span>
                        </div>
                        <div
                          role="progressbar"
                          aria-label={`자동 규칙 추천 진행 ${progress}/3`}
                          aria-valuemin={0}
                          aria-valuemax={3}
                          aria-valuenow={progress}
                          className="w-[116px] grid grid-cols-3 gap-1"
                        >
                          {[1, 2, 3].map((step) => (
                            <span
                              key={step}
                              className="h-[6px] rounded-[3px]"
                              style={{
                                background:
                                  step <= progress
                                    ? isReady
                                      ? "var(--safe)"
                                      : "var(--accent)"
                                    : "var(--bg-subtle)",
                              }}
                            />
                          ))}
                        </div>
                      </div>

                      {isConfirming ? (
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={isRevoking}
                            onClick={() => void handleConfirmRevokeMemory(mem.memory_id)}
                            className="px-2.5 py-1 rounded-[6px] border text-[12px] font-medium disabled:opacity-50"
                            style={{
                              background: "var(--blocked-tint)",
                              borderColor: "var(--blocked-border)",
                              color: "var(--blocked)",
                            }}
                            data-testid={`confirm-revoke-memory-${mem.memory_id}`}
                          >
                            {isRevoking ? "지우는 중…" : "지우기"}
                          </button>
                          <button
                            type="button"
                            disabled={isRevoking}
                            onClick={() => setConfirmRevokeMemoryId(null)}
                            className="px-2 py-1 rounded-[6px] border text-[12px]"
                            style={{
                              background: "var(--bg-panel)",
                              borderColor: "var(--border-strong)",
                              color: "var(--ink-secondary)",
                            }}
                            data-testid={`cancel-revoke-memory-${mem.memory_id}`}
                          >
                            닫기
                          </button>
                        </div>
                      ) : (
                        <button
                          type="button"
                          disabled={revokingMemoryId !== null}
                          onClick={() => setConfirmRevokeMemoryId(mem.memory_id)}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium disabled:opacity-45"
                          style={{
                            background: "var(--bg-panel)",
                            borderColor: "var(--border-strong)",
                            color: "var(--blocked)",
                          }}
                          data-testid={`revoke-memory-${mem.memory_id}`}
                        >
                          <Trash2 size={12} aria-hidden="true" />
                          <span>삭제</span>
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
