import type { ScanResponse } from "./types";

export function indexedOnlyMessage(result: ScanResponse) {
  const found = result.indexed_count ? `파일 ${result.indexed_count}개를 검색할 수 있어요.`
    : "이번에 검색에 추가된 파일이 없어요.";
  const pending = result.pending_count ? ` 파일 ${result.pending_count}개는 이미 검토 중이에요.` : "";
  const missing = result.missing_roots?.length ? ` 폴더 ${result.missing_roots.length}곳을 찾지 못했어요.` : "";
  return `${found} 모델을 사용할 수 없어 새 정리 제안은 없어요.${pending}${missing}`;
}
