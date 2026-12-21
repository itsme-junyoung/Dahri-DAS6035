import Foundation

// MARK: - Korean error titles and next actions

public struct InlineFeedback: Equatable, Sendable {
    public enum Tone: Equatable, Sendable {
        case safe
        case pending
        case blocked
    }

    public let tone: Tone
    public let title: String
    public let detail: String
    public let actionLabel: String?
    public let actionNextPath: String?

    public init(
        tone: Tone,
        title: String,
        detail: String,
        actionLabel: String? = nil,
        actionNextPath: String? = nil
    ) {
        self.tone = tone
        self.title = title
        self.detail = detail
        self.actionLabel = actionLabel
        self.actionNextPath = actionNextPath
    }
}

public enum LoopbackError: Error, Sendable {
    case invalidURL
    case unreachable(String)
    case api(statusCode: Int, dto: ApiErrorDTO)
    case httpStatus(Int)
    case decodeFailed
}

public enum KoreanErrorEmpathy {
    public static func format(_ error: LoopbackError) -> InlineFeedback {
        switch error {
        case .invalidURL:
            return InlineFeedback(
                tone: .blocked,
                title: "연결 주소가 올바르지 않습니다",
                detail: "따리를 다시 여세요."
            )
        case .unreachable:
            return InlineFeedback(
                tone: .blocked,
                title: "따리에 연결하지 못했습니다",
                detail: "잠시 후 다시 연결하세요."
            )
        case .decodeFailed:
            return InlineFeedback(
                tone: .pending,
                title: "응답을 읽지 못했습니다",
                detail: "따리에서 결과를 확인하세요.",
                actionLabel: "따리 열기",
                actionNextPath: "/"
            )
        case .httpStatus:
            return InlineFeedback(
                tone: .blocked,
                title: "요청 결과를 확인하지 못했습니다",
                detail: "다시 시도하기 전에 정리 내역을 확인하세요."
            )
        case let .api(_, dto):
            return formatApiError(dto)
        }
    }

    public static func formatApiError(_ dto: ApiErrorDTO) -> InlineFeedback {
        let code = dto.resolvedCode
        if let subcode = dto.resolvedSubcode, let subFeedback = formatSubcode(subcode) {
            return subFeedback
        }

        switch code {
        case "E_UNAUTHORIZED":
            return InlineFeedback(
                tone: .pending,
                title: "앱 연결이 끊겼습니다",
                detail: "메뉴 막대에서 따리를 다시 여세요."
            )
        case "E_CSRF_OR_ORIGIN_FORBIDDEN":
            return InlineFeedback(
                tone: .blocked,
                title: "보안 확인에 실패했습니다",
                detail: "따리를 다시 여세요.",
                actionLabel: "따리 열기",
                actionNextPath: "/"
            )
        case "E_VALIDATION_ERROR":
            return InlineFeedback(
                tone: .pending,
                title: "요청을 처리할 수 없습니다",
                detail: "입력한 값과 선택한 항목을 확인하세요."
            )
        case "E_POLICY_DENIED":
            return InlineFeedback(
                tone: .blocked,
                title: "허용되지 않은 작업입니다",
                detail: "대상과 보호 설정을 확인하세요.",
                actionLabel: "자세히 보기",
                actionNextPath: "/inbox"
            )
        case "E_TOCTOU_ANCHOR_DRIFT":
            return InlineFeedback(
                tone: .pending,
                title: "파일이 바뀌어 작업을 멈췄습니다",
                detail: "‘새 파일 찾기’로 다시 확인하세요."
            )
        case "E_BATCH_ALREADY_COMMITTING":
            return InlineFeedback(
                tone: .pending,
                title: "이미 요청한 작업입니다",
                detail: "잠시 후 정리 내역을 확인하세요."
            )
        case "E_UNDO_CONFLICT":
            return InlineFeedback(
                tone: .blocked,
                title: "파일 상태가 달라 복원을 멈췄습니다",
                detail: "정리 내역에서 현재 위치를 확인하세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history"
            )
        case "E_MACOS_TCC_DENIED":
            return InlineFeedback(
                tone: .blocked,
                title: "폴더 접근 권한이 필요합니다",
                detail: "시스템 설정 → 개인정보 보호 및 보안에서 따리의 접근을 허용하세요.",
                actionLabel: "폴더 · 보호 설정",
                actionNextPath: "/ledger?tab=governance"
            )
        case "E_LOCAL_INFERENCE_UNAVAILABLE":
            return InlineFeedback(
                tone: .pending,
                title: "Qwen3.5 4B를 사용할 수 없습니다",
                detail: "설정에서 설치 상태와 응답을 확인하세요.",
                actionLabel: "AI 모델 설정",
                actionNextPath: "/?setup=models"
            )
        case "E_MOLE_UNAVAILABLE":
            return InlineFeedback(
                tone: .pending,
                title: "저장 공간 분석을 마치지 못했습니다",
                detail: "잠시 후 다시 점검하세요."
            )
        default:
            return InlineFeedback(
                tone: .blocked,
                title: "요청 결과를 확인하지 못했습니다",
                detail: "화면을 새로고침해 결과를 확인하세요."
            )
        }
    }

    private static func formatSubcode(_ subcode: String) -> InlineFeedback? {
        switch subcode {
        case "E_SACRED_FENCE":
            return InlineFeedback(
                tone: .blocked,
                title: "보호 대상입니다",
                detail: "‘폴더 · 보호’ 설정에서 제외 항목을 확인하세요.",
                actionLabel: "폴더 · 보호 설정",
                actionNextPath: "/ledger?tab=governance"
            )
        case "E_UNDO_PATH_COLLISION":
            return InlineFeedback(
                tone: .blocked,
                title: "같은 이름의 파일이 있어 복원하지 못했습니다",
                detail: "원래 폴더에서 이름이 겹치는 파일을 확인하세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history"
            )
        case "E_UNDO_HASH_MISMATCH":
            return InlineFeedback(
                tone: .blocked,
                title: "파일 내용이 바뀌어 복원을 멈췄습니다",
                detail: "정리 내역에서 변경된 파일을 확인하세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history"
            )
        case "E_QUARANTINE_BUSY":
            return InlineFeedback(
                tone: .pending,
                title: "복원 대기함 작업 중",
                detail: "작업이 끝난 뒤 다시 시도하세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history"
            )
        case "E_QUARANTINE_STALE":
            return InlineFeedback(
                tone: .pending,
                title: "복원 대기함 목록이 바뀌었습니다",
                detail: "최신 목록을 확인하세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history"
            )
        case "E_INBOX_PATH_CHANGED":
            return InlineFeedback(
                tone: .pending,
                title: "정리할 위치가 바뀌었습니다",
                detail: "새 위치를 확인한 뒤 다시 승인하세요.",
                actionLabel: "검토하기",
                actionNextPath: "/inbox"
            )
        case "E_RECIPE_PREVIEW_MISMATCH":
            return InlineFeedback(
                tone: .pending,
                title: "정리 대상이 미리보기와 다릅니다",
                detail: "다시 점검하세요."
            )
        default:
            return nil
        }
    }
}
