import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight } from "lucide-react";
import { dahriApi } from "../../lib/apiClient";
import { formatApiErrorKo } from "../../lib/errorEmpathy";
import type { SeriesWindow, SubjectSeriesResponse, WatchSubjectSummary } from "../../lib/types";
import { formatBytesSummaryKo } from "./Sparkline";
import { selectRootDonutSubjects } from "./storageSeries";
import "./StorageDonutChart.css";

export { selectRootDonutSubjects };

export const CHART_SERIES_COLORS = [
  "var(--chart-1)",
  "var(--chart-2)",
  "var(--chart-3)",
  "var(--chart-4)",
  "var(--chart-5)",
  "var(--chart-6)",
  "var(--chart-7)",
  "var(--chart-8)",
] as const;

export interface DonutSlice {
  id: string;
  label: string;
  bytes: number;
  color: string;
  partial?: boolean;
  isOther?: boolean;
  clickable: boolean;
  subject?: WatchSubjectSummary;
}

export interface StorageDonutChartProps {
  subjects: WatchSubjectSummary[];
  window: SeriesWindow;
  refreshSeq: number;
}

const CX = 112;
const CY = 112;
const OUTER_R = 96;
const INNER_R = 62;

function polarToCartesian(cx: number, cy: number, radius: number, angleDeg: number) {
  const rad = ((angleDeg - 90) * Math.PI) / 180;
  return {
    x: cx + radius * Math.cos(rad),
    y: cy + radius * Math.sin(rad),
  };
}

function buildDonutArcPath(startAngle: number, endAngle: number): string {
  const sweep = endAngle - startAngle;
  if (sweep >= 359.99) {
    // Full circle rendered via two 180-degree arcs to avoid degenerate SVG arc endpoints
    const topOuter = polarToCartesian(CX, CY, OUTER_R, 0);
    const botOuter = polarToCartesian(CX, CY, OUTER_R, 180);
    const topInner = polarToCartesian(CX, CY, INNER_R, 0);
    const botInner = polarToCartesian(CX, CY, INNER_R, 180);
    return [
      `M ${topOuter.x.toFixed(2)} ${topOuter.y.toFixed(2)}`,
      `A ${OUTER_R} ${OUTER_R} 0 1 1 ${botOuter.x.toFixed(2)} ${botOuter.y.toFixed(2)}`,
      `A ${OUTER_R} ${OUTER_R} 0 1 1 ${topOuter.x.toFixed(2)} ${topOuter.y.toFixed(2)}`,
      `M ${topInner.x.toFixed(2)} ${topInner.y.toFixed(2)}`,
      `A ${INNER_R} ${INNER_R} 0 1 0 ${botInner.x.toFixed(2)} ${botInner.y.toFixed(2)}`,
      `A ${INNER_R} ${INNER_R} 0 1 0 ${topInner.x.toFixed(2)} ${topInner.y.toFixed(2)}`,
      "Z",
    ].join(" ");
  }

  // Leave a subtle 1-degree gap between adjacent slices when sweep allows it
  const gap = sweep > 3 ? 0.6 : 0;
  const s = startAngle + gap / 2;
  const e = endAngle - gap / 2;
  const largeArc = e - s > 180 ? 1 : 0;

  const p1 = polarToCartesian(CX, CY, OUTER_R, s);
  const p2 = polarToCartesian(CX, CY, OUTER_R, e);
  const p3 = polarToCartesian(CX, CY, INNER_R, e);
  const p4 = polarToCartesian(CX, CY, INNER_R, s);

  return [
    `M ${p1.x.toFixed(2)} ${p1.y.toFixed(2)}`,
    `A ${OUTER_R} ${OUTER_R} 0 ${largeArc} 1 ${p2.x.toFixed(2)} ${p2.y.toFixed(2)}`,
    `L ${p3.x.toFixed(2)} ${p3.y.toFixed(2)}`,
    `A ${INNER_R} ${INNER_R} 0 ${largeArc} 0 ${p4.x.toFixed(2)} ${p4.y.toFixed(2)}`,
    "Z",
  ].join(" ");
}

function formatSliceBytes(bytes: number, partial?: boolean): string {
  const base = formatBytesSummaryKo(bytes);
  return partial ? `최소 ${base}` : base;
}

export function StorageDonutChart({ subjects, window, refreshSeq }: StorageDonutChartProps) {
  const [selectedSubject, setSelectedSubject] = useState<WatchSubjectSummary | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [drillLoading, setDrillLoading] = useState(false);
  const [drillError, setDrillError] = useState<string | null>(null);
  const [drillSeries, setDrillSeries] = useState<SubjectSeriesResponse | null>(null);

  const cacheRef = useRef<Map<string, SubjectSeriesResponse>>(new Map());
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    cacheRef.current.clear();
  }, [refreshSeq]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  const rootSubjects = useMemo(() => selectRootDonutSubjects(subjects), [subjects]);

  // Keep selectedSubject synced if subjects list refreshes
  const activeSubject = useMemo(() => {
    if (!selectedSubject) return null;
    return rootSubjects.find((s) => s.subject_id === selectedSubject.subject_id) ?? selectedSubject;
  }, [rootSubjects, selectedSubject]);

  const loadDrillDown = useCallback(
    async (subject: WatchSubjectSummary) => {
      const cacheKey = `${subject.subject_id}|${window}`;
      const cached = cacheRef.current.get(cacheKey);
      if (cached) {
        setDrillSeries(cached);
        setDrillError(null);
        setDrillLoading(false);
        return;
      }

      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      setDrillLoading(true);
      setDrillError(null);
      try {
        const res = await dahriApi.getStewardSubjectSeries(
          subject.subject_id,
          window,
          false,
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        cacheRef.current.set(cacheKey, res);
        setDrillSeries(res);
      } catch (err: unknown) {
        if (controller.signal.aborted) return;
        setDrillError(formatApiErrorKo(err).title);
        setDrillSeries(null);
      } finally {
        if (!controller.signal.aborted) {
          setDrillLoading(false);
        }
      }
    },
    [window],
  );

  useEffect(() => {
    if (!activeSubject) return;
    void loadDrillDown(activeSubject);
  }, [activeSubject, loadDrillDown, refreshSeq]);

  const handleDrillIn = (subject: WatchSubjectSummary) => {
    setHoveredId(null);
    setSelectedSubject(subject);
  };

  const handleBackToRoot = () => {
    abortRef.current?.abort();
    setHoveredId(null);
    setSelectedSubject(null);
    setDrillSeries(null);
    setDrillError(null);
    setDrillLoading(false);
  };

  // Level 0 slices
  const level0Slices = useMemo<DonutSlice[]>(() => {
    return rootSubjects.map((s, idx) => ({
      id: s.subject_id,
      label: s.label_ko,
      bytes: s.latest_bytes ?? 0,
      color: CHART_SERIES_COLORS[idx % CHART_SERIES_COLORS.length],
      partial: s.latest_status === "partial",
      clickable: true,
      subject: s,
    }));
  }, [rootSubjects]);

  // Level 1 slices (top_children + computed "기타" remainder)
  const level1State = useMemo(() => {
    if (!activeSubject || !drillSeries) {
      return { slices: [] as DonutSlice[], isLeaf: false, totalBytes: activeSubject?.latest_bytes ?? 0 };
    }
    const validChildren = (drillSeries.top_children ?? []).filter((c) => c.bytes > 0);
    const parentBytes = activeSubject.latest_bytes ?? 0;
    if (validChildren.length === 0) {
      return { slices: [] as DonutSlice[], isLeaf: true, totalBytes: parentBytes };
    }

    const sortedChildren = [...validChildren].sort((a, b) => b.bytes - a.bytes);
    const childrenSum = sortedChildren.reduce((acc, c) => acc + c.bytes, 0);
    const remainder = Math.max(0, parentBytes - childrenSum);

    const slices: DonutSlice[] = sortedChildren.map((child, idx) => ({
      id: child.path || child.name,
      label: child.display_label_ko || child.name,
      bytes: child.bytes,
      color: CHART_SERIES_COLORS[idx % (CHART_SERIES_COLORS.length - 1)],
      partial: activeSubject.latest_status === "partial",
      clickable: false,
    }));

    if (remainder > 0) {
      slices.push({
        id: "__other__",
        label: "기타",
        bytes: remainder,
        color: "var(--chart-8)",
        partial: activeSubject.latest_status === "partial",
        isOther: true,
        clickable: false,
      });
    }

    return {
      slices,
      isLeaf: false,
      totalBytes: Math.max(parentBytes, childrenSum),
    };
  }, [activeSubject, drillSeries]);

  const isLevel1 = activeSubject !== null;
  const activeSlices = isLevel1 ? level1State.slices : level0Slices;
  const totalBytes = isLevel1
    ? level1State.totalBytes
    : level0Slices.reduce((acc, s) => acc + s.bytes, 0);
  const anyPartial = isLevel1
    ? activeSubject?.latest_status === "partial"
    : level0Slices.some((s) => s.partial);

  const arcs = useMemo(() => {
    if (totalBytes <= 0 || activeSlices.length === 0) return [];
    let angle = 0;
    return activeSlices.map((slice) => {
      const pct = (slice.bytes / totalBytes) * 100;
      const sweep = (slice.bytes / totalBytes) * 360;
      const start = angle;
      const end = angle + sweep;
      angle = end;
      return {
        slice,
        pct,
        path: buildDonutArcPath(start, end),
      };
    });
  }, [activeSlices, totalBytes]);

  const hoveredSlice = useMemo(
    () => arcs.find((a) => a.slice.id === hoveredId) ?? null,
    [arcs, hoveredId],
  );

  if (rootSubjects.length === 0) {
    return (
      <div className="storage-donut-root" data-testid="storage-donut-empty">
        <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
          공간 구성을 표시할 측정 항목이 아직 없어요. 위의 ‘추세 측정’을 눌러 각 폴더 용량을 확인해 보세요.
        </p>
      </div>
    );
  }

  return (
    <div className="storage-donut-root" data-testid="storage-donut-chart">
      {/* Breadcrumb */}
      <nav aria-label="공간 구성 경로" className="storage-donut-breadcrumb" data-testid="donut-breadcrumb">
        {isLevel1 ? (
          <>
            <button
              type="button"
              className="storage-donut-crumb-btn"
              onClick={handleBackToRoot}
              data-testid="donut-breadcrumb-root"
            >
              전체
            </button>
            <ChevronRight size={13} aria-hidden="true" />
            <span className="storage-donut-crumb-current">{activeSubject.label_ko}</span>
          </>
        ) : (
          <span className="storage-donut-crumb-current">전체 ({rootSubjects.length}개 항목)</span>
        )}
      </nav>

      {isLevel1 && drillLoading ? (
        <div className="storage-donut-leaf-card" data-testid="donut-loading">
          <p className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
            {activeSubject.label_ko} 하위 항목을 불러오고 있어요…
          </p>
        </div>
      ) : isLevel1 && drillError ? (
        <div className="storage-donut-leaf-card" role="alert">
          <p className="text-[13px]" style={{ color: "var(--blocked)" }}>
            {drillError}
          </p>
          <div>
            <button
              type="button"
              className="storage-donut-back-btn"
              onClick={handleBackToRoot}
            >
              ← 상위 항목
            </button>
          </div>
        </div>
      ) : isLevel1 && level1State.isLeaf ? (
        <div className="storage-donut-leaf-card" data-testid="donut-leaf-summary">
          <div className="storage-donut-leaf-header">
            <span className="storage-donut-leaf-title">{activeSubject.label_ko}</span>
            <span className="storage-donut-leaf-size">
              {formatSliceBytes(level1State.totalBytes, activeSubject.latest_status === "partial")}
            </span>
          </div>
          <p className="storage-donut-leaf-note">
            {activeSubject.subject_id.startsWith("path:agent_")
              ? "개인 작업 내용이 포함된 도구는 안전을 위해 하위 파일명 없이 합계 용량만 측정해요."
              : "하위 폴더 세부 내역이 없거나 단일 항목으로 측정됐어요."}
          </p>
          <div>
            <button
              type="button"
              className="storage-donut-back-btn"
              onClick={handleBackToRoot}
              data-testid="donut-back-button"
            >
              ← 상위 항목
            </button>
          </div>
        </div>
      ) : (
        <div className="storage-donut-layout">
          <div className="storage-donut-ring-wrap">
            <svg
              role="img"
              aria-label={
                isLevel1
                  ? `${activeSubject.label_ko} 하위 공간 구성 도넛 그래프`
                  : `전체 저장 공간 구성 도넛 그래프 (${rootSubjects.length}개 항목)`
              }
              viewBox="0 0 224 224"
              className="storage-donut-svg"
            >
              {arcs.map(({ slice, pct, path }) => {
                const isActive = hoveredId === slice.id;
                const isDimmed = hoveredId !== null && !isActive;
                return (
                  <path
                    key={slice.id}
                    d={path}
                    fill={slice.color}
                    fillRule="evenodd"
                    className="storage-donut-slice"
                    data-testid={`donut-slice-${slice.id}`}
                    data-clickable={slice.clickable ? "true" : "false"}
                    data-active={isActive ? "true" : "false"}
                    data-dimmed={isDimmed ? "true" : "false"}
                    tabIndex={slice.clickable ? 0 : -1}
                    role={slice.clickable ? "button" : undefined}
                    aria-label={`${slice.label} ${formatSliceBytes(slice.bytes, slice.partial)} (${pct.toFixed(1)}%)`}
                    onMouseEnter={() => setHoveredId(slice.id)}
                    onMouseLeave={() => setHoveredId(null)}
                    onFocus={() => setHoveredId(slice.id)}
                    onBlur={() => setHoveredId(null)}
                    onClick={() => {
                      if (slice.clickable && slice.subject) {
                        handleDrillIn(slice.subject);
                      }
                    }}
                    onKeyDown={(e) => {
                      if (slice.clickable && slice.subject && (e.key === "Enter" || e.key === " ")) {
                        e.preventDefault();
                        handleDrillIn(slice.subject);
                      }
                    }}
                  />
                );
              })}
            </svg>

            <div
              className={`storage-donut-center${isLevel1 ? " storage-donut-center--interactive" : ""}`}
              data-testid="donut-center-readout"
            >
              {hoveredSlice ? (
                <>
                  <span className="storage-donut-center-label" title={hoveredSlice.slice.label}>
                    {hoveredSlice.slice.label}
                  </span>
                  <span className="storage-donut-center-bytes">
                    {formatSliceBytes(hoveredSlice.slice.bytes, hoveredSlice.slice.partial)}
                  </span>
                  <span className="storage-donut-center-sub">{hoveredSlice.pct.toFixed(1)}%</span>
                </>
              ) : (
                <>
                  <span className="storage-donut-center-label" title={isLevel1 ? activeSubject.label_ko : "측정된 항목 합계"}>
                    {isLevel1 ? activeSubject.label_ko : "측정된 항목 합계"}
                  </span>
                  <span className="storage-donut-center-bytes">
                    {formatSliceBytes(totalBytes, anyPartial)}
                  </span>
                  {!isLevel1 && (
                    <span className="storage-donut-center-sub">클릭해 상세 보기</span>
                  )}
                </>
              )}
              {isLevel1 && (
                <button
                  type="button"
                  className="storage-donut-back-btn"
                  onClick={handleBackToRoot}
                  data-testid="donut-back-button"
                >
                  ← 상위 항목
                </button>
              )}
            </div>
          </div>

          <ul className="storage-donut-legend" data-testid="donut-legend">
            {arcs.map(({ slice, pct }) => {
              const isActive = hoveredId === slice.id;
              return (
                <li key={slice.id}>
                  <button
                    type="button"
                    className="storage-donut-legend-row"
                    data-testid={`donut-legend-${slice.id}`}
                    data-clickable={slice.clickable ? "true" : "false"}
                    data-active={isActive ? "true" : "false"}
                    onMouseEnter={() => setHoveredId(slice.id)}
                    onMouseLeave={() => setHoveredId(null)}
                    onFocus={() => setHoveredId(slice.id)}
                    onBlur={() => setHoveredId(null)}
                    onClick={() => {
                      if (slice.clickable && slice.subject) {
                        handleDrillIn(slice.subject);
                      }
                    }}
                  >
                    <span
                      className="storage-donut-swatch"
                      style={{ background: slice.color }}
                      aria-hidden="true"
                    />
                    <span className="storage-donut-legend-name" title={slice.label}>
                      {slice.label}
                    </span>
                    <span className="storage-donut-legend-meta">
                      <span>{formatSliceBytes(slice.bytes, slice.partial)}</span>
                      <span className="storage-donut-legend-pct">{pct.toFixed(1)}%</span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
