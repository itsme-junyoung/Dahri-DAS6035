export type ByteUnitStyle = "short" | "iec";

export interface FormatBytesOptions {
  unitStyle?: ByteUnitStyle;
  nullLabel?: string;
  kbDecimals?: number;
  mbDecimals?: number;
  gbDecimals?: number;
}

function unitSuffix(unit: "K" | "M" | "G" | "T", unitStyle: ByteUnitStyle): string {
  return `${unit}${unitStyle === "iec" ? "iB" : "B"}`;
}

/**
 * Shared byte formatter supporting short (`KB/MB/GB/TB`) and IEC (`KiB/MiB/GiB/TiB`) units.
 */
export function formatBytes(
  bytes: number | null | undefined,
  options: FormatBytesOptions = {},
): string {
  const {
    unitStyle = "short",
    nullLabel = "측정 안 됨",
    kbDecimals = 1,
    mbDecimals = 1,
    gbDecimals = 2,
  } = options;
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) {
    return nullLabel;
  }
  const abs = Math.abs(bytes);
  if (abs >= 1024 ** 4) {
    return `${(abs / 1024 ** 4).toFixed(gbDecimals)} ${unitSuffix("T", unitStyle)}`;
  }
  if (abs >= 1024 ** 3) {
    return `${(abs / 1024 ** 3).toFixed(gbDecimals)} ${unitSuffix("G", unitStyle)}`;
  }
  if (abs >= 1024 ** 2) {
    return `${(abs / 1024 ** 2).toFixed(mbDecimals)} ${unitSuffix("M", unitStyle)}`;
  }
  if (abs >= 1024) {
    return `${(abs / 1024).toFixed(kbDecimals)} ${unitSuffix("K", unitStyle)}`;
  }
  return `${Math.round(abs)} B`;
}

export function formatBytesSummaryKo(
  bytes: number,
  unitStyle: ByteUnitStyle = "short",
): string {
  return formatBytes(bytes, {
    unitStyle,
    nullLabel: "0 B",
    kbDecimals: 1,
    mbDecimals: 1,
    gbDecimals: 1,
  });
}

export const memoryHeadroom = {
  normal: "충분",
  warn: "적음",
  critical: "거의 없음",
} as const;

export function formatMemoryUsage(used: number, total: number): string {
  if (!Number.isSafeInteger(used) || !Number.isSafeInteger(total) || total <= 0 || used < 0 || used > total) {
    return "미확인";
  }
  return `${formatBytesSummaryKo(used, "iec")} / ${formatBytesSummaryKo(total, "iec")}`;
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
  return formatBytes(bytes, {
    nullLabel: "0 B",
    kbDecimals: 1,
    mbDecimals: 1,
    gbDecimals: 2,
  });
}

export function formatLedgerBytes(bytes?: number | null): string {
  return formatBytes(bytes, {
    nullLabel: "-",
    kbDecimals: 1,
    mbDecimals: 2,
    gbDecimals: 2,
  });
}

export function formatGbRounded(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 GB";
  return `${Math.round(bytes / 1024 ** 3)} GB`;
}

export function formatBinaryProgressBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 MiB";
  const mib = bytes / (1024 * 1024);
  if (mib < 1024) {
    return `${mib >= 100 ? Math.round(mib) : mib.toFixed(1)} MiB`;
  }
  return `${(bytes / 1024 ** 3).toFixed(2)} GiB`;
}

// Require a time zone and reject calendar dates that Date.parse silently rolls forward.
export function parseMeasurementTime(value: string): Date | null {
  if (!/^\d{4}-\d{2}-\d{2}T([01]\d|2[0-3]):\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return null;
  const date = new Date(value);
  const day = value.slice(0, 10);
  return Number.isFinite(date.getTime()) && new Date(day).toISOString().slice(0, 10) === day ? date : null;
}
