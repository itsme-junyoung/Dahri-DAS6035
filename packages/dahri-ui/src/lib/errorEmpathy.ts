/**
 * SSOT natural Korean error empathy formatter and domain label maps.
 * Every user-facing error explains: Problem + Cause + Actionable recovery + File safety guarantee.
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

const DEFAULT_SAFETY_NOTE = "원본 파일은 바뀌지 않고 그대로 있어요.";

const SUBCODE_MAP: Record<string, Omit<FriendlyErrorKo, "code" | "subcode">> = {
  E_DATALESS: {
    title: "iCloud에만 있는 파일이라 미리보기를 건너뛰었어요",
    cause: "아직 이 Mac에 내려받지 않은 파일은 자동으로 내려받지 않아요.",
    actionHint: "Finder에서 파일을 내려받은 뒤 다시 확인해 주세요.",
    safetyNote: "내려받기 없이 원래 파일 그대로 두었어요.",
  },
  E_UNDO_PATH_COLLISION: {
    title: "원래 자리에 같은 이름의 파일이 있어 되돌리기를 멈췄어요",
    cause: "정리한 뒤 원래 폴더에 같은 이름의 새 파일이 생겼어요.",
    actionHint: "원래 폴더의 파일 이름을 바꾼 뒤 다시 시도해 주세요.",
    safetyNote: "덮어쓰지 않도록 두 파일 모두 그대로 두었어요.",
  },
  E_UNDO_HASH_MISMATCH: {
    title: "정리한 뒤 파일이 바뀌어 자동 되돌리기를 멈췄어요",
    cause: "정리한 뒤 다른 앱이나 사용자가 파일 내용을 바꿨어요.",
    actionHint: "정리 내역에서 현재 파일을 열어 직접 확인해 주세요.",
    safetyNote: "최근에 바꾼 내용이 사라지지 않도록 그대로 두었어요.",
  },
  E_SACRED_FENCE: {
    title: "보호하는 폴더나 파일은 따리가 건드리지 않아요",
    cause: "시스템 폴더, 개발 프로젝트(.git), 비밀번호 파일은 자동으로 보호해요.",
    actionHint: "다운로드 폴더와 스크린샷 전용 폴더를 제외한 개인 폴더를 골라 주세요.",
    safetyNote: "보호하는 폴더와 파일은 전혀 건드리지 않았어요.",
  },
  E_MODEL_PULL_IN_PROGRESS: {
    title: "이미 다른 모델을 내려받고 있어요",
    cause: "한 번에 하나의 모델만 안전하게 내려받을 수 있어요.",
    actionHint: "완료되거나 취소된 뒤 다시 시도해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_RECIPE_NONCE_INVALID: {
    title: "미리보기 유효 시간이 지났어요",
    cause: "안전을 위해 미리보기 확인 토큰은 5분 동안 한 번만 사용할 수 있어요.",
    actionHint: "미리보기를 다시 계산한 뒤 정리를 진행해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_RECIPE_PREVIEW_MISMATCH: {
    title: "선택한 정리 대상이 미리보기와 달라졌어요",
    cause: "미리보기를 계산한 뒤 대상 경로가 바뀌었어요.",
    actionHint: "미리보기를 다시 계산한 뒤 실행해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_RECIPE_ANCHOR_DRIFT: {
    title: "정리 직전에 파일 상태가 바뀌어 작업을 멈췄어요",
    cause: "미리보기 이후 대상 파일의 크기나 수정 시각이 달라졌어요.",
    actionHint: "미리보기를 다시 불러와 최신 상태로 확인해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_STEWARD_BUSY: {
    title: "이미 저장 공간 측정이나 정리가 진행 중이에요",
    cause: "같은 작업이 겹치지 않도록 한 번에 하나씩만 실행해요.",
    actionHint: "진행 중인 작업이 끝난 뒤 잠시 후 다시 시도해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_RECIPE_PATHS_REQUIRED: {
    title: "복원 대기함으로 옮길 항목을 하나 이상 선택해 주세요",
    cause: "선택된 대상 경로가 비어 있어 정리를 시작할 수 없어요.",
    actionHint: "정리할 캐시나 폴더를 체크한 뒤 다시 시도해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_RECIPE_PATHS_FORBIDDEN: {
    title: "이 정리 명령은 개별 경로를 직접 지정할 수 없어요",
    cause: "도구 자체 정리 명령은 정해진 안전 옵션으로만 실행해요.",
    actionHint: "미리보기 화면에서 기본 옵션 그대로 실행해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_INSIGHT_ACTION_INVALID: {
    title: "이 저장 공간 알림에서는 사용할 수 없는 동작이에요",
    cause: "루틴 등록은 반복 패턴이 감지된 저장 공간 알림에서만 바로 수락할 수 있어요.",
    actionHint: "저장 공간 화면의 정리 루틴 영역에서 직접 추가해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_RECIPE_UNAVAILABLE: {
    title: "정리 도구를 지금 사용할 수 없어요",
    cause: "필요한 로컬 도구가 설치되어 있지 않거나 실행 중이 아니에요.",
    actionHint: "해당 도구가 설치되어 있고 실행 중인지 확인한 뒤 다시 시도해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_RECIPE_NOT_ALLOWLISTED: {
    title: "허용되지 않은 정리 명령이라 실행을 막았어요",
    cause: "따리는 사전에 검증된 안전 정리 명령만 실행해요.",
    actionHint: "화면을 새로고침한 뒤 제공되는 정리 버튼을 사용해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_RECIPE_BINARY_UNTRUSTED: {
    title: "정리 도구 파일의 보안 검증을 통과하지 못했어요",
    cause: "실행 파일 경로나 권한이 예상된 안전한 시스템 위치와 달라요.",
    actionHint: "도구 설치 경로와 폴더 권한을 확인한 뒤 다시 시도해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_FIRMLINK_ESCAPE: {
    title: "보호된 시스템 연결 경로를 벗어나려는 시도를 막았어요",
    cause: "macOS 시스템 볼륨 연결 경로 바깥이나 심볼릭 링크 우회 경로는 안전을 위해 열지 않아요.",
    actionHint: "정해진 개인 폴더나 앱 경로를 다시 확인해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_ACTIVE_HANDLE: {
    title: "지금 열려 있거나 사용 중인 파일이라 건드리지 않았어요",
    cause: "Cursor · VS Code · Antigravity 같은 앱이 이 파일이나 작업공간을 열어 두고 있어 지금 옮기면 오류가 날 수 있어요.",
    actionHint: "해결 방법: 관련 앱과 열린 창을 완전히 닫은 뒤 다시 확인해 주세요. 지금 쓰고 있는 파일인지 확실하지 않은 항목은 안전을 위해 건너뛰어요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_SCAN_PARTIAL: {
    title: "전체 목록을 끝까지 확인하지 못해 공유 항목은 건드리지 않았어요",
    cause: "일부 폴더 접근 권한이나 시간 제한 때문에 확인을 모두 마치지 못했어요.",
    actionHint: "권한을 확인하거나 잠시 뒤 다시 스캔해 주세요.",
    safetyNote: "확인되지 않은 파일은 보호를 위해 그대로 두었어요.",
  },
  E_SIBLING_BLOCKED: {
    title: "같은 개발사 앱이 남아 있어 공유 데이터를 지켜요",
    cause: "남아 있는 다른 앱이 같은 설정이나 지원 폴더를 함께 쓰고 있을 수 있어요.",
    actionHint: "앱 본체와 이 앱 전용 캐시만 골라서 정리해 주세요.",
    safetyNote: "공유 데이터와 남아 있는 앱 설정은 그대로 두었어요.",
  },
  E_SUDO_HANDOFF_ONLY: {
    title: "관리자 권한이 필요한 작업이라 따리가 대신 실행하지 않아요",
    cause: "안전을 위해 따리는 비밀번호 입력이나 관리자 권한 요청을 직접 실행하지 않아요.",
    actionHint: "안내된 명령어를 복사해 터미널에서 직접 실행해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_SLIM_SEAL_PROTECTED: {
    title: "앱 서명 무결성 보호 대상이라 용량 줄이기에서 제외했어요",
    cause: "앱 서명 보호 목록에 포함된 파일이라 수정하면 앱이 열리지 않을 수 있어요.",
    actionHint: "보호되지 않은 실행 파일만 선택하거나 그대로 사용해 주세요.",
    safetyNote: "원본 앱 서명과 파일은 손상되지 않도록 그대로 두었어요.",
  },
  E_APP_RUNNING: {
    title: "앱이 지금 실행 중이라 작업을 멈췄어요",
    cause: "실행 중인 앱을 옮기거나 수정하면 작업 중인 내용이 사라질 수 있어요.",
    actionHint: "해당 앱을 완전히 종료한 뒤 다시 시도해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_TOKEN_INVALID: {
    title: "확인 유효 시간이 지났거나 이미 사용한 요청이에요",
    cause: "안전을 위해 미리보기 확인 토큰은 15분 동안 한 번만 사용할 수 있어요.",
    actionHint: "미리보기를 새로 고친 뒤 다시 실행해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_QUARANTINE_BUSY: {
    title: "복원 대기함 작업이 이미 진행 중이에요",
    cause: "복원 대기함에 파일을 옮기거나 되돌리는 작업이 아직 끝나지 않았어요.",
    actionHint: "잠시 후 진행 중인 작업이 끝나면 다시 시도해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_QUARANTINE_STALE: {
    title: "확인하는 사이 복원 대기함 목록이 바뀌었어요",
    cause: "대화를 여는 동안 복원 대기함에 새 항목이 추가되었거나 이미 복원되었어요.",
    actionHint: "창을 닫고 최신 상태를 확인한 뒤 다시 진행해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_INBOX_PATH_CHANGED: {
    title: "정리할 위치가 바뀌어 다시 확인이 필요해요",
    cause: "미리 본 목적지 경로나 이름이 그사이 달라졌어요.",
    actionHint: "새로고침해서 바뀐 정리 위치를 확인한 뒤 다시 승인해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
};

const CODE_MAP: Record<ApiErrorCode, Omit<FriendlyErrorKo, "code" | "subcode">> = {
  E_UNAUTHORIZED: {
    title: "앱 연결이 끊겼어요",
    cause: "보안을 위해 일정 시간이 지나 연결이 자동으로 끊겼어요.",
    actionHint: "메뉴 막대에서 따리를 다시 열어 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_CSRF_OR_ORIGIN_FORBIDDEN: {
    title: "보안 확인이 맞지 않아 작업을 멈췄어요",
    cause: "현재 열린 화면의 보안 확인 정보가 맞지 않아요.",
    actionHint: "화면을 새로고침한 뒤 다시 시도해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_VALIDATION_ERROR: {
    title: "입력한 경로나 설정을 다시 확인해 주세요",
    cause: "필수 항목이 비어 있거나 사용할 수 없는 문자가 들어 있어요.",
    actionHint: "입력한 내용을 고친 뒤 다시 시도해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_POLICY_DENIED: {
    title: "안전 기준에 따라 이 작업을 막았어요",
    cause: "정리할 폴더 밖이거나 이름 중복·보호 규칙에 해당해요.",
    actionHint: "폴더 · 보호 설정에서 정리할 폴더를 확인하거나 태그만 붙이기로 바꿔 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_TOCTOU_ANCHOR_DRIFT: {
    title: "확인하는 사이 파일이 바뀌어 작업을 멈췄어요",
    cause: "처음 확인한 뒤 파일 크기나 내용이 달라졌어요.",
    actionHint: "새 파일 찾기를 눌러 최신 상태로 다시 확인해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_BATCH_ALREADY_COMMITTING: {
    title: "이미 처리 중인 작업이에요",
    cause: "같은 작업을 이미 적용하고 있거나 완료했어요.",
    actionHint: "잠시 뒤 목록이 새로고침되면 결과를 확인해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_UNDO_CONFLICT: {
    title: "파일 상태가 달라져 되돌리기를 멈췄어요",
    cause: "정리한 뒤 파일이 옮겨졌거나 내용이 바뀌었어요.",
    actionHint: "Finder에서 현재 파일 위치를 먼저 확인해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_MACOS_TCC_DENIED: {
    title: "macOS 폴더 접근 권한이 필요해요",
    cause: "이 폴더를 읽거나 정리하려면 macOS 허용이 필요해요.",
    actionHint: "시스템 설정 > 개인정보 보호 및 보안에서 따리를 허용해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_LOCAL_INFERENCE_UNAVAILABLE: {
    title: "Qwen3.5 4B를 사용할 수 없습니다",
    cause: "모델이 설치되지 않았거나 응답을 받지 못했습니다.",
    actionHint: "설정 → AI 모델에서 설치 상태와 응답을 확인해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_MOLE_UNAVAILABLE: {
    title: "저장 공간 분석을 지금 완료하지 못했어요",
    cause: "자체 저장 공간 분석 엔진이 일시적으로 응답하지 않았어요.",
    actionHint: "잠시 뒤 다시 확인하기를 눌러 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
  E_INTERNAL: {
    title: "예상하지 못한 문제가 생겼어요",
    cause: "일시적인 오류로 작업을 마치지 못했어요.",
    actionHint: "잠시 뒤 다시 시도해 주세요.",
    safetyNote: DEFAULT_SAFETY_NOTE,
  },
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
        title: "같은 이름의 파일이 있어 이동을 멈췄어요.",
        cause: "옮길 폴더에 같은 이름이 있거나 선택한 파일끼리 이름이 겹쳐요.",
        actionHint: "파일 이름을 바꾼 뒤 다시 선택해 주세요.",
        safetyNote: DEFAULT_SAFETY_NOTE,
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
          actionHint:
            "해결 방법: Xcode 명령줄 도구인 xcrun simctl이 설치되어 있고 시뮬레이터가 실행 중이 아닌지 확인한 뒤 다시 시도해 주세요.",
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
          ...SUBCODE_MAP[rawSubcode],
          actionHint:
            "해결 방법: 사용 중인 앱을 완전히 종료한 뒤 다시 확인해 주세요. 파일 점유 lsof 확인 결과를 알 수 없어 안전을 위해 건너뛰었어요.",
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

  if (err instanceof Error && err.message) {
    return {
      title: "예상하지 못한 문제가 생겼어요",
      cause: err.message,
      actionHint: "잠시 뒤 다시 시도해 주세요.",
      safetyNote: DEFAULT_SAFETY_NOTE,
      code: "E_INTERNAL",
    };
  }

  return {
    ...CODE_MAP.E_INTERNAL,
    code: "E_INTERNAL",
  };
}
