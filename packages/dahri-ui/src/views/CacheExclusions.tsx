import { formatBytesSummaryKo } from "../lib/format";
import type { CleanNowPreview } from "../lib/types";

type Row = NonNullable<CleanNowPreview["exclusions"]>[number];

const reasons: Record<Row["reason"], string> = {
  busy: "사용 중",
  locked: "잠금이 남아 있습니다",
  protected: "보호 대상이 포함되어 있습니다",
  format: "저장소 형식을 확인하지 못했습니다",
  incomplete: "점검을 완료하지 못했습니다",
  unsupported: "지원하지 않는 버전입니다",
  unverified: "안전하게 다시 만들 수 있는지 확인하지 못했습니다",
  recent: "보관 기간이 지나지 않았습니다",
  update: "업데이트가 완료됐는지 확인할 수 없어 보관합니다",
  settings: "설정과 등록 정보를 보존합니다",
};

function describe(row: Row) {
  const bytes = row.occupied_bytes;
  const amount = bytes != null && Number.isSafeInteger(bytes) && bytes > 0
    ? " · " + formatBytesSummaryKo(bytes, "iec") + " 점유" : "";
  return row.label + amount + " · " + reasons[row.reason];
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
      <p>사용 중인 앱이나 작업을 종료한 뒤 다시 점검하세요.</p>
    </div>}
    {details.length > 0 && <details className="cache-groups">
      <summary>제외 이유 · {details.length}건</summary>
      <div>{lines(details)}</div>
      {details.some(row => row.action === "retry") && <p>잠시 후 다시 점검하세요.</p>}
    </details>}
  </>;
}
