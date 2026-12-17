import Foundation

// MARK: - Calm Korean Error Empathy (Problem + Cause + Recovery)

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
                title: "연결 주소를 확인해 주세요",
                detail: "연결 주소가 맞지 않아 요청을 보내지 못했어요. 다리를 다시 열어 시도해 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        case .unreachable:
            return InlineFeedback(
                tone: .blocked,
                title: "다리 연결이 끊겼어요",
                detail: "백그라운드 서비스가 멈췄거나 응답이 늦어지고 있어요. '다시 연결하기'를 누르거나 로그 폴더를 확인해 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        case .decodeFailed:
            return InlineFeedback(
                tone: .pending,
                title: "응답을 읽지 못했어요",
                detail: "앱과 서비스 형식이 잠시 맞지 않을 수 있어요. 새로고침하거나 다리에서 확인해 주세요.",
                actionLabel: "다리 열기",
                actionNextPath: "/"
            )
        case .httpStatus:
            return InlineFeedback(
                tone: .blocked,
                title: "잠시 오류가 생겨 요청을 마치지 못했어요",
                detail: "일시적인 오류로 요청을 마치지 못했어요. 원본 파일은 바뀌지 않았으니 잠시 뒤 다시 시도해 주세요.",
                actionLabel: nil,
                actionNextPath: nil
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
                title: "앱 연결이 끊겼어요",
                detail: "보안을 위해 일정 시간이 지나 연결이 자동으로 끊겼어요. 새로고침하거나 다시 연결해 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        case "E_CSRF_OR_ORIGIN_FORBIDDEN":
            return InlineFeedback(
                tone: .blocked,
                title: "보안 확인이 맞지 않아 작업을 멈췄어요",
                detail: "현재 열린 화면의 보안 확인 정보가 맞지 않아요. 다리를 다시 열어 시도해 주세요.",
                actionLabel: "다리 열기",
                actionNextPath: "/"
            )
        case "E_VALIDATION_ERROR":
            return InlineFeedback(
                tone: .pending,
                title: "입력한 경로나 설정을 다시 확인해 주세요",
                detail: "이미 처리된 항목이거나 요청 값이 맞지 않아요. 새로고침해서 최신 목록을 불러와 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        case "E_POLICY_DENIED":
            return InlineFeedback(
                tone: .blocked,
                title: "안전 기준에 따라 이 작업을 막았어요",
                detail: "정리할 폴더 밖이거나 이름 중복·보호 규칙에 해당해요. 원본 파일은 바뀌지 않고 그대로 있어요.",
                actionLabel: "자세히 보기",
                actionNextPath: "/inbox"
            )
        case "E_TOCTOU_ANCHOR_DRIFT":
            return InlineFeedback(
                tone: .pending,
                title: "확인하는 사이 파일이 바뀌어 작업을 멈췄어요",
                detail: "처음 확인한 뒤 파일 크기나 내용이 달라졌어요. '새 파일 찾기'를 눌러 최신 상태로 다시 확인해 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        case "E_BATCH_ALREADY_COMMITTING":
            return InlineFeedback(
                tone: .pending,
                title: "이미 처리 중인 작업이에요",
                detail: "같은 작업을 이미 적용하고 있거나 완료했어요. 잠시 뒤 새로고침해서 결과를 확인해 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        case "E_UNDO_CONFLICT":
            return InlineFeedback(
                tone: .blocked,
                title: "파일 상태가 달라져 되돌리기를 멈췄어요",
                detail: "정리한 뒤 파일이 옮겨졌거나 내용이 바뀌었어요. 정리 내역에서 현재 위치를 확인해 주세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history"
            )
        case "E_MACOS_TCC_DENIED":
            return InlineFeedback(
                tone: .blocked,
                title: "macOS 폴더 접근 권한이 필요해요",
                detail: "시스템 설정 > 개인정보 보호 및 보안에서 다리의 폴더 접근을 허용한 뒤 다시 시도해 주세요.",
                actionLabel: "폴더 · 보호 설정",
                actionNextPath: "/ledger?tab=governance"
            )
        case "E_LOCAL_INFERENCE_UNAVAILABLE":
            return InlineFeedback(
                tone: .pending,
                title: "AI가 아직 꺼져 있어요",
                detail: "이 Mac의 AI 서버가 실행 중이 아니거나 아직 준비 중이에요. 잠시 뒤 다시 시도하거나 AI 모드를 바꿔 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        case "E_MOLE_UNAVAILABLE":
            return InlineFeedback(
                tone: .pending,
                title: "저장 공간 분석을 지금 완료하지 못했어요",
                detail: "자체 저장 공간 분석 엔진이 일시적으로 응답하지 않았어요. 잠시 뒤 다시 시도해 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        default:
            return InlineFeedback(
                tone: .blocked,
                title: "예상하지 못한 문제가 생겼어요",
                detail: "원본 파일은 바뀌지 않고 그대로 있어요. 잠시 뒤 다시 시도하거나 로그 폴더를 확인해 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        }
    }

    private static func formatSubcode(_ subcode: String) -> InlineFeedback? {
        switch subcode {
        case "E_SACRED_FENCE":
            return InlineFeedback(
                tone: .blocked,
                title: "보호하는 폴더나 파일은 다리가 건드리지 않아요",
                detail: "시스템 폴더, 개발 프로젝트(.git), 비밀번호 파일은 자동으로 보호해요. 원본 파일은 그대로 있어요.",
                actionLabel: "폴더 · 보호 설정",
                actionNextPath: "/ledger?tab=governance"
            )
        case "E_UNDO_PATH_COLLISION":
            return InlineFeedback(
                tone: .blocked,
                title: "원래 자리에 같은 이름의 파일이 있어 되돌리기를 멈췄어요",
                detail: "덮어쓰지 않도록 두 파일 모두 그대로 두었어요. 정리 내역에서 파일 위치를 확인해 주세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history"
            )
        case "E_UNDO_HASH_MISMATCH":
            return InlineFeedback(
                tone: .blocked,
                title: "정리한 뒤 파일이 바뀌어 자동 되돌리기를 멈췄어요",
                detail: "최근에 바꾼 내용이 사라지지 않도록 그대로 두었어요. 정리 내역에서 현재 파일을 확인해 주세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history"
            )
        case "E_QUARANTINE_BUSY":
            return InlineFeedback(
                tone: .pending,
                title: "복원 대기함 작업이 진행 중이에요",
                detail: "다른 복원 대기함 정리나 비우기 작업이 끝나면 다시 시도해 주세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history"
            )
        case "E_QUARANTINE_STALE":
            return InlineFeedback(
                tone: .pending,
                title: "복원 대기함 목록이 바뀌었어요",
                detail: "최신 복원 대기함 상태를 확인한 뒤 다시 시도해 주세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history"
            )
        case "E_INBOX_PATH_CHANGED":
            return InlineFeedback(
                tone: .pending,
                title: "정리할 위치가 바뀌어 다시 확인이 필요해요",
                detail: "처음 추천한 뒤 대상 경로나 위치가 달라졌어요. 목록에서 정리할 위치를 다시 확인해 주세요.",
                actionLabel: "검토하기",
                actionNextPath: "/inbox"
            )
        case "E_RECIPE_PREVIEW_MISMATCH":
            return InlineFeedback(
                tone: .pending,
                title: "선택한 정리 대상이 미리보기와 달라졌어요",
                detail: "미리보기를 계산한 뒤 대상 경로가 바뀌었어요. 미리보기를 다시 계산한 뒤 실행해 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        default:
            return nil
        }
    }
}
