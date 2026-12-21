/**
 * SSOT natural Korean error empathy formatter and domain label maps.
 * State the failure and next action. Never assume the outcome of an interrupted request.
 */

import { DahriApiError } from "./apiClient";
import type { ApiError, ApiErrorCode } from "./types";

export interface FriendlyErrorKo {
  title: string;
  cause: string;
  actionHint: string;
  safetyNote: string;
  code: string;
  subcode?: string;
}

export const AMBIGUITY_REASON_KO: Record<
  "MULTI_PROJECT" | "LOW_OCR_SIGNAL" | "PII_CONFIRM",
  string
> = {
  MULTI_PROJECT: "폴더 선택",
  LOW_OCR_SIGNAL: "내용 확인",
  PII_CONFIRM: "개인정보 포함",
};

export const BATCH_STATUS_KO: Record<string, string> = {
  VERIFIED: "정리 완료",
  ROLLED_BACK: "되돌림",
  NEEDS_REVIEW: "확인 필요",
  AWAITING_APPROVAL: "정리 대기",
  AWAITING_ANSWER: "답변 대기",
  AUTO_READY: "자동 정리 대기",
  COMMITTING: "정리 중",
  UNDOING: "되돌리는 중",
  REJECTED: "건너뜀",
  STAGED: "준비됨",
  FAILED: "실패",
};

export const TRIGGER_KIND_KO: Record<string, string> = {
  fsevents: "자동 감지",
  manual: "직접 찾기",
  storage_xray: "저장 공간 점검",
};

export const APPROVED_BY_KO: Record<string, string> = {
  pending: "확인 전",
  user: "직접 확인",
  graduated_rule: "자동 규칙",
  auto_l1: "자동 정리",
};

export function truncateMiddle(text: string, maxLen: number): string {
  if (maxLen <= 0) return "";
  if (text.length <= maxLen) return text;
  if (maxLen <= 3) return text.slice(0, maxLen);
  const keep = maxLen - 1;
  const front = Math.ceil(keep * 0.55);
  const back = keep - front;
  return `${text.slice(0, front)}…${text.slice(text.length - back)}`;
}

type ErrorCopy = Omit<FriendlyErrorKo, "code" | "subcode">;

function feedback(title: string, actionHint: string, cause = ""): ErrorCopy {
  return { title, cause, actionHint, safetyNote: "" };
}

const SUBCODE_MAP: Record<string, ErrorCopy> = {
  E_DATALESS: feedback("iCloud 파일을 미리 볼 수 없습니다", "Finder에서 파일을 먼저 내려받으세요."),
  E_UNDO_PATH_COLLISION: feedback(
    "같은 이름의 파일이 있어 복원하지 못했습니다",
    "원래 폴더에서 이름이 겹치는 파일을 확인하세요.",
  ),
  E_UNDO_HASH_MISMATCH: feedback(
    "파일 내용이 바뀌어 복원을 멈췄습니다",
    "정리 내역에서 변경된 파일을 확인하세요.",
  ),
  E_SACRED_FENCE: feedback("보호 대상입니다", "‘폴더 · 보호’ 설정에서 제외 항목을 확인하세요."),
  E_MODEL_PULL_IN_PROGRESS: feedback("모델 다운로드 중", "다운로드가 끝난 뒤 다시 시도하세요."),
  E_RECIPE_NONCE_INVALID: feedback("미리보기를 사용할 수 없습니다", "새 미리보기를 불러오세요."),
  E_RECIPE_PREVIEW_MISMATCH: feedback("정리 대상이 미리보기와 다릅니다", "다시 점검하세요."),
  E_RECIPE_ANCHOR_DRIFT: feedback("파일이 바뀌어 정리를 멈췄습니다", "다시 점검하세요."),
  E_STEWARD_BUSY: feedback("저장 공간 점검 또는 정리 중", "작업이 끝난 뒤 다시 시도하세요."),
  E_RECIPE_PATHS_REQUIRED: feedback("복원 대기함으로 옮길 항목이 없습니다", "항목을 하나 이상 선택하세요."),
  E_RECIPE_PATHS_FORBIDDEN: feedback("경로를 따로 지정할 수 없습니다", "미리보기의 기본 설정을 사용하세요."),
  E_INSIGHT_ACTION_INVALID: feedback("이 알림에서는 루틴을 등록할 수 없습니다", "저장 공간에서 루틴을 추가하세요."),
  E_RECIPE_UNAVAILABLE: feedback("정리 도구를 사용할 수 없습니다", "도구의 설치와 실행 상태를 확인하세요."),
  E_RECIPE_NOT_ALLOWLISTED: feedback("허용되지 않은 정리 명령입니다", "화면을 새로고침한 뒤 다시 선택하세요."),
  E_RECIPE_BINARY_UNTRUSTED: feedback("정리 도구를 검증하지 못했습니다", "설치 경로와 폴더 권한을 확인하세요."),
  E_FIRMLINK_ESCAPE: feedback("허용된 경로를 벗어났습니다", "연결된 폴더의 실제 위치를 확인하세요."),
  E_ACTIVE_HANDLE: feedback("파일 사용 중", "파일을 연 앱을 종료한 뒤 다시 점검하세요."),
  E_SCAN_PARTIAL: feedback("일부만 점검해 공유 항목을 제외했습니다", "폴더 권한을 확인한 뒤 다시 점검하세요."),
  E_SIBLING_BLOCKED: feedback(
    "다른 앱과 공유하는 항목은 제외했습니다",
    "이 앱 전용 항목만 선택하세요.",
  ),
  E_SUDO_HANDOFF_ONLY: feedback(
    "관리자 권한이 필요합니다",
    "명령 내용을 확인한 뒤 터미널에서 직접 실행하세요.",
  ),
  E_SLIM_SEAL_PROTECTED: feedback(
    "서명된 앱을 제외했습니다",
    "다른 항목을 선택하세요.",
    "서명이 바뀌면 앱이 열리지 않을 수 있습니다.",
  ),
  E_APP_RUNNING: feedback("앱 실행 중", "작업을 저장하고 앱을 종료한 뒤 다시 시도하세요."),
  E_TOKEN_INVALID: feedback("사용했거나 만료된 요청입니다", "다시 점검하세요."),
  E_QUARANTINE_BUSY: feedback("복원 대기함 작업 중", "작업이 끝난 뒤 다시 시도하세요."),
  E_QUARANTINE_STALE: feedback("복원 대기함 목록이 바뀌었습니다", "최신 목록을 확인하세요."),
  E_INBOX_PATH_CHANGED: feedback("정리할 위치가 바뀌었습니다", "새 위치를 확인한 뒤 다시 승인하세요."),
};

const CODE_MAP: Record<ApiErrorCode, ErrorCopy> = {
  E_UNAUTHORIZED: feedback("앱 연결이 끊겼습니다", "메뉴 막대에서 따리를 다시 여세요."),
  E_CSRF_OR_ORIGIN_FORBIDDEN: feedback("보안 확인에 실패했습니다", "따리를 다시 여세요."),
  E_VALIDATION_ERROR: feedback("요청을 처리할 수 없습니다", "입력한 값과 선택한 항목을 확인하세요."),
  E_POLICY_DENIED: feedback("허용되지 않은 작업입니다", "대상과 보호 설정을 확인하세요."),
  E_TOCTOU_ANCHOR_DRIFT: feedback("파일이 바뀌어 작업을 멈췄습니다", "‘새 파일 찾기’로 다시 확인하세요."),
  E_BATCH_ALREADY_COMMITTING: feedback("이미 요청한 작업입니다", "잠시 후 정리 내역을 확인하세요."),
  E_UNDO_CONFLICT: feedback("파일 상태가 달라 복원을 멈췄습니다", "정리 내역에서 현재 위치를 확인하세요."),
  E_MACOS_TCC_DENIED: feedback(
    "폴더 접근 권한이 필요합니다",
    "시스템 설정 → 개인정보 보호 및 보안에서 따리의 접근을 허용하세요.",
  ),
  E_LOCAL_INFERENCE_UNAVAILABLE: feedback(
    "Qwen3.5 4B를 사용할 수 없습니다",
    "설정 → AI 모델에서 설치 상태와 응답을 확인하세요.",
  ),
  E_MOLE_UNAVAILABLE: feedback("저장 공간 분석을 마치지 못했습니다", "잠시 후 다시 점검하세요."),
  E_INTERNAL: feedback("요청 결과를 확인하지 못했습니다", "화면을 새로고침해 결과를 확인하세요."),
};

function extractApiError(err: unknown): ApiError | null {
  if (err instanceof DahriApiError) {
    return err.apiError;
  }
  if (err && typeof err === "object") {
    const rec = err as Record<string, unknown>;
    if (typeof rec.code === "string" && typeof rec.message === "string") {
      return rec as unknown as ApiError;
    }
    if (rec.apiError && typeof rec.apiError === "object") {
      const inner = rec.apiError as Record<string, unknown>;
      if (typeof inner.code === "string") {
        return inner as unknown as ApiError;
      }
    }
  }
  return null;
}

export function formatApiErrorKo(err: unknown): FriendlyErrorKo {
  const apiErr = extractApiError(err);
  if (apiErr) {
    const denials = apiErr.details?.denial_codes;
    if (apiErr.code === "E_POLICY_DENIED" && Array.isArray(denials) && denials.includes("E_PATH_COLLISION")) {
      return {
        ...feedback("같은 이름의 파일이 있어 이동을 멈췄습니다", "파일 이름을 바꾼 뒤 다시 선택하세요."),
        code: apiErr.code,
        subcode: "E_PATH_COLLISION",
      };
    }
    const rawSubcode =
      apiErr.details && typeof apiErr.details.subcode === "string"
        ? apiErr.details.subcode
        : undefined;
    if (rawSubcode && SUBCODE_MAP[rawSubcode]) {
      const recipeId =
        apiErr.details && typeof apiErr.details.recipe_id === "string"
          ? apiErr.details.recipe_id
          : undefined;
      if (rawSubcode === "E_RECIPE_UNAVAILABLE" && recipeId === "simctl_runtime_delete") {
        return {
          ...SUBCODE_MAP[rawSubcode],
          actionHint: "시뮬레이터를 종료하고 Xcode 명령줄 도구 설치를 확인하세요.",
          code: apiErr.code,
          subcode: rawSubcode,
        };
      }
      if (
        rawSubcode === "E_ACTIVE_HANDLE" &&
        apiErr.details &&
        apiErr.details.lsof_status === "unknown"
      ) {
        return {
          ...feedback("파일 사용 여부를 확인하지 못했습니다", "잠시 후 다시 점검하세요."),
          code: apiErr.code,
          subcode: rawSubcode,
        };
      }
      return {
        ...SUBCODE_MAP[rawSubcode],
        code: apiErr.code,
        subcode: rawSubcode,
      };
    }
    const mapped = CODE_MAP[apiErr.code] ?? CODE_MAP.E_INTERNAL;
    return {
      ...mapped,
      code: apiErr.code,
      subcode: rawSubcode,
    };
  }

  return {
    ...CODE_MAP.E_INTERNAL,
    code: "E_INTERNAL",
  };
}
