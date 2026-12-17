import { useId } from "react";
import { formatBytesSummaryKo } from "../../lib/format";
import type { StorageSamplePoint } from "../../lib/types";

export { formatBytesSummaryKo };

export type TrendTone = "accent" | "pending" | "blocked" | "safe";

export interface CompleteTrendPoint extends StorageSamplePoint {
  bytes: number;
}

export interface PreparedTrendSeries {
  valid: CompleteTrendPoint[];
  incompleteLatest: boolean;
  ready: boolean;
  firstPoint: CompleteTrendPoint | null;
  lastPoint: CompleteTrendPoint | null;
  firstVal: number;
  lastVal: number;
  delta: number;
  minVal: number;
  maxVal: number;
  range: number;
  startStr: string;
  endStr: string;
  minStr: string;
  maxStr: string;
  changePhrase: string;
  basis: string;
}

export interface SparklineProps {
  points: StorageSamplePoint[];
  labelKo: string;
  windowLabelKo?: string;
  width?: number;
  height?: number;
  tone?: TrendTone;
  className?: string;
}

export interface TrendAreaChartProps {
  points: StorageSamplePoint[];
  labelKo: string;
  windowLabelKo?: string;
  tone?: TrendTone;
  className?: string;
}

export function resolveStrokeVar(tone: TrendTone): string {
  switch (tone) {
    case "pending":
      return "var(--pending)";
    case "blocked":
      return "var(--blocked)";
    case "safe":
      return "var(--safe)";
    default:
      return "var(--accent)";
  }
}

export function prepareTrendSeries(points: StorageSamplePoint[]): PreparedTrendSeries {
  const valid = points.filter(
    (p): p is CompleteTrendPoint =>
      typeof p.bytes === "number" && Number.isFinite(p.bytes) && p.status === "complete",
  );

  const latest = points.at(-1);
  const incompleteLatest = Boolean(
    latest && (latest.status !== "complete" || latest.bytes == null || !Number.isFinite(latest.bytes)),
  );
  const ready = valid.length >= 2 && !incompleteLatest;

  if (valid.length === 0) {
    return {
      valid,
      incompleteLatest,
      ready: false,
      firstPoint: null,
      lastPoint: null,
      firstVal: 0,
      lastVal: 0,
      delta: 0,
      minVal: 0,
      maxVal: 0,
      range: 0,
      startStr: "0 B",
      endStr: "0 B",
      minStr: "0 B",
      maxStr: "0 B",
      changePhrase: "변화 없음",
      basis: "",
    };
  }

  const values = valid.map((p) => p.bytes);
  const firstPoint = valid[0];
  const lastPoint = valid[valid.length - 1];
  const firstVal = values[0];
  const lastVal = values[values.length - 1];
  const delta = lastVal - firstVal;
  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const range = maxVal - minVal;

  const startStr = formatBytesSummaryKo(firstVal);
  const endStr = formatBytesSummaryKo(lastVal);
  const minStr = formatBytesSummaryKo(minVal);
  const maxStr = formatBytesSummaryKo(maxVal);
  const deltaAbsStr = formatBytesSummaryKo(Math.abs(delta));
  const changePhrase =
    delta > 0
      ? `${deltaAbsStr} 증가`
      : delta < 0
        ? `${deltaAbsStr} 감소`
        : "변화 없음";
  const basis = valid.length < points.length ? " (전체 측정값 기준)" : "";

  return {
    valid,
    incompleteLatest,
    ready,
    firstPoint,
    lastPoint,
    firstVal,
    lastVal,
    delta,
    minVal,
    maxVal,
    range,
    startStr,
    endStr,
    minStr,
    maxStr,
    changePhrase,
    basis,
  };
}

function buildTrendCoords(
  valid: CompleteTrendPoint[],
  minVal: number,
  range: number,
  padLeft: number,
  padTop: number,
  plotW: number,
  plotH: number,
): Array<{ x: number; y: number }> {
  const denom = Math.max(1, valid.length - 1);
  return valid.map((point, idx) => {
    const x = padLeft + (idx / denom) * plotW;
    const normalized = range === 0 ? 0.5 : (point.bytes - minVal) / range;
    const y = padTop + (1 - normalized) * plotH;
    return { x: Number(x.toFixed(2)), y: Number(y.toFixed(2)) };
  });
}

function formatPointTimeLabel(measuredAt: string, windowLabelKo: string): string {
  const date = new Date(measuredAt);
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

export function Sparkline({
  points,
  labelKo,
  windowLabelKo = "24시간",
  width = 144,
  height = 36,
  tone = "accent",
  className,
}: SparklineProps) {
  const prepared = prepareTrendSeries(points);
  if (!prepared.ready) {
    return (
      <span
        role="status"
        data-testid="sparkline-placeholder"
        className={className}
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          minWidth: `${width}px`,
          height: `${height}px`,
          fontSize: "12px",
          color: "var(--ink-muted)",
          fontVariantNumeric: "tabular-nums",
        }}
      >
        {prepared.incompleteLatest ? "전체 측정 대기 중" : "기록 모으는 중"}
      </span>
    );
  }

  const padX = 4;
  const padY = 5;
  const plotW = Math.max(1, width - padX * 2);
  const plotH = Math.max(1, height - padY * 2);

  const coords = buildTrendCoords(
    prepared.valid,
    prepared.minVal,
    prepared.range,
    padX,
    padY,
    plotW,
    plotH,
  );

  const polylinePoints = coords.map((c) => `${c.x},${c.y}`).join(" ");
  const startCoord = coords[0];
  const endCoord = coords[coords.length - 1];
  const strokeVar = resolveStrokeVar(tone);

  const ariaLabel = `${labelKo} 최근 ${windowLabelKo} 추세${prepared.basis}: ${prepared.startStr}에서 ${prepared.endStr}로 ${prepared.changePhrase}`;

  return (
    <svg
      role="img"
      aria-label={ariaLabel}
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className={className}
      style={{ display: "block", overflow: "visible" }}
    >
      <line
        x1={padX}
        y1={height - padY}
        x2={width - padX}
        y2={height - padY}
        stroke="var(--border-hairline)"
        strokeWidth={1}
        strokeDasharray="2 2"
      />
      <polyline
        fill="none"
        stroke={strokeVar}
        strokeWidth={1.75}
        strokeLinecap="round"
        strokeLinejoin="round"
        points={polylinePoints}
      />
      <circle
        cx={startCoord.x}
        cy={startCoord.y}
        r={2}
        fill="var(--bg-panel)"
        stroke={strokeVar}
        strokeWidth={1.5}
      />
      <circle
        cx={endCoord.x}
        cy={endCoord.y}
        r={2.5}
        fill={strokeVar}
      />
    </svg>
  );
}

export function TrendAreaChart({
  points,
  labelKo,
  windowLabelKo = "7일",
  tone = "accent",
  className,
}: TrendAreaChartProps) {
  const rawId = useId();
  const prepared = prepareTrendSeries(points);
  if (!prepared.ready || !prepared.firstPoint || !prepared.lastPoint) {
    return null;
  }

  const width = 640;
  const height = 164;
  const padLeft = 8;
  const padRight = 68;
  const padTop = 18;
  const padBottom = 26;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;
  const topY = padTop;
  const midY = padTop + plotH / 2;
  const baseY = padTop + plotH;

  const coords = buildTrendCoords(
    prepared.valid,
    prepared.minVal,
    prepared.range,
    padLeft,
    padTop,
    plotW,
    plotH,
  );

  const polylinePoints = coords.map((c) => `${c.x},${c.y}`).join(" ");
  const startCoord = coords[0];
  const endCoord = coords[coords.length - 1];
  const areaPath = [
    `M ${startCoord.x} ${baseY}`,
    ...coords.map((c) => `L ${c.x} ${c.y}`),
    `L ${endCoord.x} ${baseY}`,
    "Z",
  ].join(" ");

  const strokeVar = resolveStrokeVar(tone);
  const gradientId = `trend-area-${rawId.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const startDate = formatPointTimeLabel(prepared.firstPoint.measured_at, windowLabelKo);
  const endDate = formatPointTimeLabel(prepared.lastPoint.measured_at, windowLabelKo);
  const ariaLabel = `${labelKo} 저장 공간 추세 그래프 (${windowLabelKo}${prepared.basis}): ${prepared.startStr}에서 ${prepared.endStr}로 ${prepared.changePhrase}`;

  return (
    <svg
      role="img"
      aria-label={ariaLabel}
      width="100%"
      viewBox={`0 0 ${width} ${height}`}
      className={className ? `block w-full h-auto ${className}` : "block w-full h-auto"}
      style={{ overflow: "visible" }}
    >
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={strokeVar} stopOpacity={0.2} />
          <stop offset="100%" stopColor={strokeVar} stopOpacity={0.01} />
        </linearGradient>
      </defs>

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

      <path d={areaPath} fill={`url(#${gradientId})`} />

      <polyline
        fill="none"
        stroke={strokeVar}
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
        points={polylinePoints}
      />

      <circle
        cx={startCoord.x}
        cy={startCoord.y}
        r={3.5}
        fill="var(--bg-panel)"
        stroke={strokeVar}
        strokeWidth={2}
      />
      <circle
        cx={endCoord.x}
        cy={endCoord.y}
        r={6}
        fill={strokeVar}
        fillOpacity={0.16}
      />
      <circle
        cx={endCoord.x}
        cy={endCoord.y}
        r={3.5}
        fill={strokeVar}
      />

      <text
        x={width - 4}
        y={topY + 4}
        textAnchor="end"
        fill="var(--ink-muted)"
        fontSize={11}
        style={{ fontFamily: "var(--font-mono)", fontVariantNumeric: "tabular-nums" }}
      >
        {prepared.maxStr}
      </text>
      <text
        x={width - 4}
        y={baseY + 4}
        textAnchor="end"
        fill="var(--ink-muted)"
        fontSize={11}
        style={{ fontFamily: "var(--font-mono)", fontVariantNumeric: "tabular-nums" }}
      >
        {prepared.minStr}
      </text>

      {startDate && (
        <text
          x={padLeft}
          y={height - 6}
          textAnchor="start"
          fill="var(--ink-muted)"
          fontSize={11}
          style={{ fontFamily: "var(--font-mono)", fontVariantNumeric: "tabular-nums" }}
        >
          {startDate}
        </text>
      )}
      {endDate && (
        <text
          x={padLeft + plotW}
          y={height - 6}
          textAnchor="end"
          fill="var(--ink-muted)"
          fontSize={11}
          style={{ fontFamily: "var(--font-mono)", fontVariantNumeric: "tabular-nums" }}
        >
          {endDate}
        </text>
      )}
    </svg>
  );
}
