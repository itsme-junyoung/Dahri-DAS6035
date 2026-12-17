import { useEffect, useMemo, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { dahriApi } from "../../lib/apiClient";
import { formatApiErrorKo } from "../../lib/errorEmpathy";
import type { SeriesWindow, StorageSamplePoint, WatchSubjectSummary } from "../../lib/types";
import {
  formatBytesSummaryKo,
  prepareTrendSeries,
  Sparkline,
  TrendAreaChart,
  type PreparedTrendSeries,
} from "./Sparkline";
import { CHART_SERIES_COLORS, StorageDonutChart } from "./StorageDonutChart";
import { selectRootDonutSubjects } from "./storageSeries";

const windows: Record<SeriesWindow, string> = { "24h": "24시간", "7d": "7일", "30d": "30일" };
const MAX_MULTI_SERIES = 8;

type HeroViewMode = "trend" | "composition";
type TrendSubMode = "total" | "by_category";

function keyFor(subject: WatchSubjectSummary) {
  return `${subject.is_synthetic ? "demo" : "real"}:${subject.subject_id}`;
}

interface HeroTrendCandidate {
  subject: WatchSubjectSummary;
  points: StorageSamplePoint[];
  prepared: PreparedTrendSeries;
}

interface MultiSeriesEntry {
  subject: WatchSubjectSummary;
  color: string;
  validPoints: Array<{ ts: number; measured_at: string; bytes: number }>;
}

function formatAxisTime(ts: number, windowLabelKo: string): string {
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return "";
  if (windowLabelKo === "24시간") {
    const hh = String(date.getHours()).padStart(2, "0");
    const mm = String(date.getMinutes()).padStart(2, "0");
    return `${hh}:${mm}`;
  }
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${month}/${day}`;
}

function formatTooltipTime(ts: number): string {
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return "";
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  return `${month}/${day} ${hh}:${mm}`;
}

function MultiSeriesLineChart({
  entries,
  windowLabelKo,
}: {
  entries: MultiSeriesEntry[];
  windowLabelKo: string;
}) {
  const [hiddenIds, setHiddenIds] = useState<Set<string>>(() => new Set());
  const [hoveredTs, setHoveredTs] = useState<number | null>(null);

  const toggleSeries = (id: string) => {
    setHiddenIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const activeEntries = useMemo(
    () => entries.filter((e) => !hiddenIds.has(e.subject.subject_id)),
    [entries, hiddenIds],
  );

  const drawableEntries = useMemo(
    () => activeEntries.filter((e) => e.validPoints.length >= 2),
    [activeEntries],
  );

  const width = 640;
  const height = 180;
  const padLeft = 8;
  const padRight = 68;
  const padTop = 18;
  const padBottom = 26;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;
  const topY = padTop;
  const midY = padTop + plotH / 2;
  const baseY = padTop + plotH;

  const domain = useMemo(() => {
    const allPts = drawableEntries.flatMap((e) => e.validPoints);
    if (allPts.length === 0) return null;
    const times = allPts.map((p) => p.ts);
    const bytes = allPts.map((p) => p.bytes);
    const minTs = Math.min(...times);
    const maxTs = Math.max(...times);
    const maxBytes = Math.max(1, ...bytes);
    const uniqueTimes = Array.from(new Set(times)).sort((a, b) => a - b);
    return {
      minTs,
      maxTs,
      timeSpan: Math.max(1, maxTs - minTs),
      minBytes: 0,
      maxBytes,
      uniqueTimes,
    };
  }, [drawableEntries]);

  const toX = (ts: number) => {
    if (!domain) return padLeft;
    if (domain.maxTs === domain.minTs) return padLeft + plotW / 2;
    return Number((padLeft + ((ts - domain.minTs) / domain.timeSpan) * plotW).toFixed(2));
  };

  const toY = (bytes: number) => {
    if (!domain) return baseY;
    const norm = bytes / domain.maxBytes;
    return Number((padTop + (1 - norm) * plotH).toFixed(2));
  };

  const hoveredRows = useMemo(() => {
    if (hoveredTs === null) return [];
    return drawableEntries
      .map((entry) => {
        let nearest = entry.validPoints[0];
        let bestDiff = Math.abs(nearest.ts - hoveredTs);
        for (const pt of entry.validPoints) {
          const diff = Math.abs(pt.ts - hoveredTs);
          if (diff < bestDiff) {
            bestDiff = diff;
            nearest = pt;
          }
        }
        return {
          id: entry.subject.subject_id,
          label: entry.subject.label_ko,
          color: entry.color,
          bytes: nearest.bytes,
          x: toX(nearest.ts),
          y: toY(nearest.bytes),
        };
      })
      .sort((a, b) => b.bytes - a.bytes);
  }, [drawableEntries, hoveredTs, domain]);

  return (
    <div className="space-y-3" data-testid="storage-multi-series-chart">
      {!domain ? (
        <p className="text-[12.5px] py-4" style={{ color: "var(--ink-secondary)" }}>
          {entries.length === 0
            ? "항목별 추이를 표시할 측정 항목이 아직 없어요."
            : activeEntries.length === 0
              ? "표시할 항목을 아래 범례에서 하나 이상 선택해 주세요."
              : "항목별 추이를 그리려면 기록이 2개 이상 필요해요."}
        </p>
      ) : (
        <div className="relative">
          <svg
            role="img"
            aria-label={`항목별 저장 공간 추이 (${windowLabelKo}, ${drawableEntries.length}개 항목)`}
            width="100%"
            viewBox={`0 0 ${width} ${height}`}
            className="block w-full h-auto"
            style={{ overflow: "visible" }}
            onMouseLeave={() => setHoveredTs(null)}
          >
            <line
              x1={padLeft}
              y1={topY}
              x2={padLeft + plotW}
              y2={topY}
              stroke="var(--border-hairline)"
              strokeWidth={1}
              strokeDasharray="3 3"
            />
            <line
              x1={padLeft}
              y1={midY}
              x2={padLeft + plotW}
              y2={midY}
              stroke="var(--border-hairline)"
              strokeWidth={1}
              strokeDasharray="3 3"
            />
            <line
              x1={padLeft}
              y1={baseY}
              x2={padLeft + plotW}
              y2={baseY}
              stroke="var(--border-hairline)"
              strokeWidth={1}
            />

            {drawableEntries.map((entry) => {
              const pts = entry.validPoints.map((p) => `${toX(p.ts)},${toY(p.bytes)}`).join(" ");
              return (
                <polyline
                  key={entry.subject.subject_id}
                  fill="none"
                  stroke={entry.color}
                  strokeWidth={1.75}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  points={pts}
                  data-testid={`multi-series-line-${entry.subject.subject_id}`}
                />
              );
            })}

            {hoveredTs !== null && (
              <>
                <line
                  x1={toX(hoveredTs)}
                  y1={topY}
                  x2={toX(hoveredTs)}
                  y2={baseY}
                  stroke="var(--border-strong)"
                  strokeWidth={1}
                  strokeDasharray="2 2"
                />
                {hoveredRows.map((row) => (
                  <circle
                    key={row.id}
                    cx={row.x}
                    cy={row.y}
                    r={3.5}
                    fill={row.color}
                    stroke="var(--bg-panel)"
                    strokeWidth={1.5}
                  />
                ))}
              </>
            )}

            {/* Interactive hover hit bands per unique timestamp */}
            {domain.uniqueTimes.map((ts, idx) => {
              const x = toX(ts);
              const prevX = idx > 0 ? toX(domain.uniqueTimes[idx - 1]) : padLeft;
              const nextX =
                idx < domain.uniqueTimes.length - 1
                  ? toX(domain.uniqueTimes[idx + 1])
                  : padLeft + plotW;
              const bandStart = idx === 0 ? padLeft : (prevX + x) / 2;
              const bandEnd = idx === domain.uniqueTimes.length - 1 ? padLeft + plotW : (x + nextX) / 2;
              return (
                <rect
                  key={ts}
                  x={bandStart}
                  y={topY}
                  width={Math.max(4, bandEnd - bandStart)}
                  height={plotH}
                  fill="transparent"
                  data-testid={`multi-series-hover-band-${idx}`}
                  onMouseEnter={() => setHoveredTs(ts)}
                />
              );
            })}

            <text
              x={width - 4}
              y={topY + 4}
              textAnchor="end"
              fill="var(--ink-muted)"
              fontSize={11}
              style={{ fontFamily: "var(--font-mono)", fontVariantNumeric: "tabular-nums" }}
            >
              {formatBytesSummaryKo(domain.maxBytes)}
            </text>
            <text
              x={width - 4}
              y={midY + 4}
              textAnchor="end"
              fill="var(--ink-muted)"
              fontSize={11}
              style={{ fontFamily: "var(--font-mono)", fontVariantNumeric: "tabular-nums" }}
            >
              {formatBytesSummaryKo(domain.maxBytes / 2)}
            </text>
            <text
              x={width - 4}
              y={baseY + 4}
              textAnchor="end"
              fill="var(--ink-muted)"
              fontSize={11}
              style={{ fontFamily: "var(--font-mono)", fontVariantNumeric: "tabular-nums" }}
            >
              0 B
            </text>

            <text
              x={padLeft}
              y={height - 6}
              textAnchor="start"
              fill="var(--ink-muted)"
              fontSize={11}
              style={{ fontFamily: "var(--font-mono)", fontVariantNumeric: "tabular-nums" }}
            >
              {formatAxisTime(domain.minTs, windowLabelKo)}
            </text>
            <text
              x={padLeft + plotW}
              y={height - 6}
              textAnchor="end"
              fill="var(--ink-muted)"
              fontSize={11}
              style={{ fontFamily: "var(--font-mono)", fontVariantNumeric: "tabular-nums" }}
            >
              {formatAxisTime(domain.maxTs, windowLabelKo)}
            </text>
          </svg>

          {hoveredTs !== null && hoveredRows.length > 0 && (
            <div
              data-testid="multi-series-tooltip"
              className="mt-2 rounded-[6px] border px-3 py-2 text-[12px] space-y-1"
              style={{
                background: "var(--bg-panel)",
                borderColor: "var(--border-hairline)",
              }}
            >
              <div className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                {formatTooltipTime(hoveredTs)}
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1">
                {hoveredRows.map((row) => (
                  <div key={row.id} className="flex items-center justify-between gap-2 min-w-0">
                    <span className="inline-flex items-center gap-1.5 min-w-0">
                      <span
                        className="w-2 h-2 rounded-full shrink-0"
                        style={{ background: row.color }}
                        aria-hidden="true"
                      />
                      <span className="truncate" style={{ color: "var(--ink-primary)" }}>
                        {row.label}
                      </span>
                    </span>
                    <span className="font-mono-tabular shrink-0" style={{ color: "var(--ink-secondary)" }}>
                      {formatBytesSummaryKo(row.bytes)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Interactive Legend Visibility Toggles */}
      {entries.length > 0 && (
        <div
          className="flex flex-wrap gap-1.5"
          role="group"
          aria-label="항목별 추이 범례"
          data-testid="multi-series-legend"
        >
          {entries.map((entry) => {
            const visible = !hiddenIds.has(entry.subject.subject_id);
            const partial = entry.subject.latest_status === "partial";
            return (
              <button
                key={entry.subject.subject_id}
                type="button"
                aria-pressed={visible}
                onClick={() => toggleSeries(entry.subject.subject_id)}
                data-testid={`multi-series-toggle-${entry.subject.subject_id}`}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border text-[12px] transition-opacity"
                style={{
                  background: visible ? "var(--bg-panel)" : "transparent",
                  borderColor: visible ? "var(--border-hairline)" : "var(--border-hairline)",
                  color: visible ? "var(--ink-primary)" : "var(--ink-muted)",
                  opacity: visible ? 1 : 0.5,
                }}
              >
                <span
                  className="w-2.5 h-2.5 rounded-[3px] shrink-0"
                  style={{ background: entry.color }}
                  aria-hidden="true"
                />
                <span className="truncate max-w-[140px]">{entry.subject.label_ko}</span>
                <span className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                  {partial ? "최소 " : ""}
                  {formatBytesSummaryKo(entry.subject.latest_bytes ?? 0)}
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

interface Props {
  subjectId?: string;
  refreshSeq: number;
  measuring: boolean;
  onMeasure: () => void;
}

export function TrendPanel({ subjectId, refreshSeq, measuring, onMeasure }: Props) {
  const [subjects, setSubjects] = useState<WatchSubjectSummary[]>([]);
  const [range, setRange] = useState<SeriesWindow>("7d");
  const [viewMode, setViewMode] = useState<HeroViewMode>("trend");
  const [trendSubMode, setTrendSubMode] = useState<TrendSubMode>("total");
  const [expanded, setExpanded] = useState(false);
  const [series, setSeries] = useState<Record<string, StorageSamplePoint[]>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [seriesError, setSeriesError] = useState("");

  const seriesCacheRef = useRef<Map<string, StorageSamplePoint[]>>(new Map());

  useEffect(() => {
    seriesCacheRef.current.clear();
  }, [refreshSeq]);

  useEffect(() => {
    let active = true;
    void dahriApi
      .listStewardSubjects()
      .then((items) => {
        if (active) {
          setSubjects(
            items
              .filter((item) =>
                subjectId
                  ? item.subject_id === subjectId && !item.is_synthetic
                  : !item.subject_id.startsWith("personal:"),
              )
              .sort((a, b) => (b.latest_bytes ?? -1) - (a.latest_bytes ?? -1)),
          );
          setError("");
        }
      })
      .catch((err: unknown) => {
        if (active) setError(formatApiErrorKo(err).title);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [refreshSeq, subjectId]);

  const visible = useMemo(() => (expanded ? subjects : subjects.slice(0, 5)), [expanded, subjects]);

  const topRootCategories = useMemo(() => {
    if (subjectId) return [];
    return selectRootDonutSubjects(subjects).slice(0, MAX_MULTI_SERIES);
  }, [subjectId, subjects]);

  const fetchTargets = useMemo(() => {
    const map = new Map<string, WatchSubjectSummary>();
    for (const subject of visible) {
      map.set(keyFor(subject), subject);
    }
    if (!subjectId) {
      const realVolumeRoot = subjects.find(
        (s) => !s.is_synthetic && s.subject_id === "volume:root" && s.latest_status === "complete",
      );
      if (realVolumeRoot) {
        map.set(keyFor(realVolumeRoot), realVolumeRoot);
      }
      const firstRealComplete = subjects.find(
        (s) => !s.is_synthetic && s.subject_id !== "volume:root" && s.latest_status === "complete",
      );
      if (firstRealComplete) {
        map.set(keyFor(firstRealComplete), firstRealComplete);
      }
      if (trendSubMode === "by_category") {
        for (const cat of topRootCategories) {
          map.set(keyFor(cat), cat);
        }
      }
    }
    return Array.from(map.values());
  }, [subjectId, subjects, visible, trendSubMode, topRootCategories]);

  useEffect(() => {
    setSeriesError("");
    if (range === "7d") return;
    const controller = new AbortController();
    void Promise.allSettled(
      fetchTargets.map(async (subject) => {
        const key = keyFor(subject);
        const cacheKey = `${key}|${range}`;
        const cached = seriesCacheRef.current.get(cacheKey);
        if (cached) {
          return [key, cached] as const;
        }
        const data = await dahriApi.getStewardSubjectSeries(
          subject.subject_id,
          range,
          subject.is_synthetic,
          { signal: controller.signal },
        );
        const pts = data.is_synthetic === subject.is_synthetic ? data.points : [];
        if (!controller.signal.aborted) {
          seriesCacheRef.current.set(cacheKey, pts);
        }
        return [key, pts] as const;
      }),
    ).then((results) => {
      if (controller.signal.aborted) return;
      const entries: Array<readonly [string, StorageSamplePoint[]]> = [];
      let firstError: unknown = null;
      for (const result of results) {
        if (result.status === "fulfilled") {
          entries.push(result.value);
        } else if (firstError === null) {
          firstError = result.reason;
        }
      }
      setSeries(Object.fromEntries(entries));
      if (firstError !== null) {
        setSeriesError(formatApiErrorKo(firstError).title);
      }
    });
    return () => {
      controller.abort();
    };
  }, [range, fetchTargets]);

  const heroCandidate = useMemo<HeroTrendCandidate | null>(() => {
    if (subjectId) return null;

    const toCandidate = (subject: WatchSubjectSummary): HeroTrendCandidate | null => {
      if (subject.is_synthetic || subject.latest_status !== "complete") return null;
      const points = range === "7d" ? subject.sparkline_points : series[keyFor(subject)];
      if (!points) return null;
      const prepared = prepareTrendSeries(points);
      if (!prepared.ready) return null;
      return { subject, points, prepared };
    };

    const volumeRoot = subjects.find(
      (s) => !s.is_synthetic && s.subject_id === "volume:root" && s.latest_status === "complete",
    );
    if (volumeRoot) {
      const candidate = toCandidate(volumeRoot);
      if (candidate) return candidate;
    }

    for (const subject of subjects) {
      if (subject.subject_id === "volume:root") continue;
      const candidate = toCandidate(subject);
      if (candidate) return candidate;
    }

    return null;
  }, [range, series, subjectId, subjects]);

  const multiSeriesEntries = useMemo<MultiSeriesEntry[]>(() => {
    if (subjectId) return [];
    return topRootCategories.map((subject, idx) => {
      const rawPoints = (range === "7d" ? subject.sparkline_points : series[keyFor(subject)]) ?? [];
      const validPoints = rawPoints
        .filter(
          (p): p is StorageSamplePoint & { bytes: number } =>
            typeof p.bytes === "number" && Number.isFinite(p.bytes) && p.status === "complete",
        )
        .map((p) => ({
          ts: Date.parse(p.measured_at),
          measured_at: p.measured_at,
          bytes: p.bytes,
        }))
        .filter((p) => Number.isFinite(p.ts))
        .sort((a, b) => a.ts - b.ts);
      return {
        subject,
        color: CHART_SERIES_COLORS[idx % CHART_SERIES_COLORS.length],
        validPoints,
      };
    });
  }, [range, series, subjectId, topRootCategories]);

  const heroDelta = useMemo(() => {
    if (!heroCandidate) return null;
    if (range === "7d") {
      return heroCandidate.subject.delta_7d_bytes ?? heroCandidate.prepared.delta;
    }
    if (range === "24h") {
      return heroCandidate.subject.delta_24h_bytes ?? heroCandidate.prepared.delta;
    }
    return heroCandidate.prepared.delta;
  }, [heroCandidate, range]);

  const heroTone = heroDelta != null && heroDelta > 0 ? "pending" : "accent";
  const heroLatestText = heroCandidate
    ? formatBytesSummaryKo(heroCandidate.subject.latest_bytes ?? heroCandidate.prepared.lastVal)
    : "";

  return (
    <section
      className={subjectId ? "min-w-0 py-1" : "min-w-0 steward-panel p-4"}
      aria-label="저장 공간 추세"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2
            id={subjectId ? "subject-trend-title" : undefined}
            className="text-[15px] font-semibold"
            style={{ color: "var(--ink-primary)" }}
          >
            {subjectId ? `${subjects[0]?.label_ko ?? "이 도구"} 용량 추세` : "저장 공간 추세"}
          </h2>

          {!subjectId && (
            <div
              className="steward-segments"
              aria-label="저장 공간 분석 보기"
              role="group"
              data-testid="storage-hero-mode-switcher"
            >
              <button
                type="button"
                aria-pressed={viewMode === "trend"}
                onClick={() => setViewMode("trend")}
                data-testid="hero-mode-trend"
              >
                시간별 추세
              </button>
              <button
                type="button"
                aria-pressed={viewMode === "composition"}
                onClick={() => setViewMode("composition")}
                data-testid="hero-mode-composition"
              >
                공간 구성
              </button>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {!subjectId && viewMode === "trend" && (
            <div
              className="steward-segments"
              aria-label="추세 비교 방식"
              role="group"
              data-testid="trend-submode-switcher"
            >
              <button
                type="button"
                aria-pressed={trendSubMode === "total"}
                onClick={() => setTrendSubMode("total")}
                data-testid="trend-submode-total"
              >
                전체 용량
              </button>
              <button
                type="button"
                aria-pressed={trendSubMode === "by_category"}
                onClick={() => setTrendSubMode("by_category")}
                data-testid="trend-submode-category"
              >
                항목별 추이
              </button>
            </div>
          )}

          <div className="steward-segments" aria-label="추세 기간" role="group">
            {(Object.keys(windows) as SeriesWindow[]).map((value) => (
              <button
                type="button"
                key={value}
                aria-pressed={value === range}
                onClick={() => {
                  if (range !== value) {
                    setSeries({});
                    setRange(value);
                  }
                }}
              >
                {windows[value]}
              </button>
            ))}
          </div>
          <button type="button" disabled={measuring} className="steward-button" onClick={onMeasure}>
            <RefreshCw size={13} className={measuring ? "animate-spin" : ""} />
            {measuring ? "측정 중…" : "추세 측정"}
          </button>
        </div>
      </div>

      {(error || seriesError) && (
        <p role="alert" className="text-[var(--blocked)] my-2">
          {error || seriesError}
        </p>
      )}

      {!error && !visible.length && (
        <p className="steward-secondary py-2">
          {loading
            ? "추세를 불러오고 있어요…"
            : subjectId
              ? "이 도구의 측정 기록을 찾지 못했어요."
              : "아직 측정한 대상이 없어요."}
        </p>
      )}

      {!error && !subjectId && viewMode === "composition" && (
        <div className="mt-3 mb-2">
          <StorageDonutChart subjects={subjects} window={range} refreshSeq={refreshSeq} />
        </div>
      )}

      {!error && !subjectId && viewMode === "trend" && trendSubMode === "by_category" && (
        <div
          className="mt-3 mb-2 rounded-[6px] p-3.5"
          style={{ background: "var(--bg-canvas)" }}
        >
          <MultiSeriesLineChart entries={multiSeriesEntries} windowLabelKo={windows[range]} />
        </div>
      )}

      {!error && !subjectId && viewMode === "trend" && trendSubMode === "total" && heroCandidate && (
        <div
          data-testid="storage-trend-hero-chart"
          className="mt-3 mb-2 rounded-[6px] p-3.5 space-y-2"
          style={{
            background: "var(--bg-canvas)",
          }}
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <div className="flex flex-wrap items-baseline gap-2 min-w-0">
              <span
                className="text-[13.5px] font-semibold truncate"
                style={{ color: "var(--ink-primary)" }}
              >
                {heroCandidate.subject.label_ko}
              </span>
              <span
                className="font-mono-tabular text-[15px] font-semibold"
                style={{ color: "var(--ink-primary)" }}
              >
                {heroLatestText}
              </span>
            </div>
            {heroDelta != null && (
              <span
                className="font-mono-tabular text-[12px] font-medium"
                style={{
                  color:
                    heroDelta > 0
                      ? "var(--pending)"
                      : heroDelta < 0
                        ? "var(--safe)"
                        : "var(--ink-secondary)",
                }}
              >
                {heroDelta === 0
                  ? `변화 없음 · ${windows[range]}`
                  : `${heroDelta < 0 ? "−" : "+"}${formatBytesSummaryKo(heroDelta)} · ${windows[range]}`}
              </span>
            )}
          </div>
          <TrendAreaChart
            points={heroCandidate.points}
            labelKo={heroCandidate.subject.label_ko}
            windowLabelKo={windows[range]}
            tone={heroTone}
          />
        </div>
      )}

      {visible.length > 0 && (
        <ul className="mt-1">
          {visible.map((subject) => {
            const key = keyFor(subject);
            const points = range === "7d" ? subject.sparkline_points : series[key];
            const unavailable = subject.latest_status === "unavailable";
            const partial = subject.latest_status === "partial";
            const latestText = unavailable
              ? "측정 불가"
              : subject.latest_bytes == null
                ? "측정 전"
                : `${partial ? "최소 " : ""}${formatBytesSummaryKo(subject.latest_bytes)}`;
            const first = points?.[0];
            const last = points?.at(-1);
            const delta =
              range === "7d"
                ? subject.delta_7d_bytes
                : range === "24h"
                  ? subject.delta_24h_bytes
                  : first?.status === "complete" &&
                      last?.status === "complete" &&
                      first !== last &&
                      first.bytes != null &&
                      last.bytes != null
                    ? last.bytes - first.bytes
                    : null;
            return (
              <li
                key={key}
                className="py-1.5 flex items-center gap-3 border-b steward-divider min-w-0 last:border-b-0"
              >
                <div className="flex-1 min-w-0 text-[13px]">
                  <span className="break-all">{subject.label_ko}</span>{" "}
                  {subject.is_synthetic && <span className="steward-demo">데모 데이터</span>}
                  {subject.latest_status === "partial" && (
                    <small className="ml-1 steward-secondary">부분 측정</small>
                  )}
                </div>
                <div className="shrink-0 hidden sm:block">
                  {partial ? (
                    <span className="steward-secondary text-xs">전체 측정 대기 중</span>
                  ) : (
                    !unavailable &&
                    (points ? (
                      <Sparkline
                        points={points}
                        labelKo={subject.label_ko}
                        windowLabelKo={windows[range]}
                        width={88}
                        height={25}
                      />
                    ) : (
                      <span className="steward-secondary text-xs">
                        {seriesError ? "추세 확인 불가" : "불러오는 중…"}
                      </span>
                    ))
                  )}
                </div>
                <div className="shrink-0 text-right tnum text-[13px] min-w-[66px]">
                  <span>{latestText}</span>
                  {subject.latest_status === "complete" && delta != null && (
                    <small className="steward-secondary block text-[11px]">
                      {delta < 0 ? "−" : "+"}
                      {formatBytesSummaryKo(delta)}
                    </small>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {subjects.length > 5 && (
        <button
          className="steward-link mt-1.5"
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "접기" : `나머지 ${subjects.length - 5}개 더 보기`}
        </button>
      )}
    </section>
  );
}
