import { formatBytesSummaryKo } from "../lib/format";
import type { CleanNowPreview } from "../lib/types";

type Row = NonNullable<CleanNowPreview["exclusions"]>[number];

const reasons: Record<Row["reason"], string> = {
  busy: "사용 중",
  locked: "잠김",
  protected: "보호 대상",
  format: "형식 미확인",
  incomplete: "점검 미완료",
  unsupported: "미지원 버전",
  unverified: "정리 조건 미확인",
  recent: "보관 중",
  update: "업데이트 설치 파일",
  settings: "설정 파일",
};

function describe(row: Row) {
  const bytes = row.occupied_bytes;
  const amount = bytes != null && Number.isSafeInteger(bytes) && bytes > 0
    ? " · " + formatBytesSummaryKo(bytes, "iec") + " 점유" : "";
  return row.label + " " + reasons[row.reason] + amount;
}

export function CacheExclusions({ rows }: { rows: CleanNowPreview["exclusions"] }) {
  if (!Array.isArray(rows)) return null;
  const valid = rows.filter(row => row && typeof row.label === "string" && Object.hasOwn(reasons, row.reason));
  const conditional = valid.filter(row => row.action === "recheck")
    .sort((a, b) => (b.occupied_bytes ?? 0) - (a.occupied_bytes ?? 0));
  const details = valid.filter(row => row.action !== "recheck");
  const lines = (items: Row[]) => items.map(row =>
    <p key={row.label + row.reason}>{describe(row)}</p>);
  return <>
    {conditional.length > 0 && <div className="cache-conditional">
      {lines(conditional)}
    </div>}
    {details.length > 0 && <details className="cache-groups">
      <summary>제외 이유 · {details.length}건</summary>
      <div>{lines(details)}</div>
      {details.some(row => row.action === "retry") && <p>잠시 후 다시 점검하세요.</p>}
    </details>}
  </>;
}
