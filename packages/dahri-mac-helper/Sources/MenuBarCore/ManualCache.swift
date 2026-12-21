import Foundation

public struct CacheGroupDTO: Decodable, Sendable {
    public let label: String
    public let count: Int
    public let bytes: Int64
}

public struct CachePreviewDTO: Decodable, Sendable {
    let token: String?
    let groups: [CacheGroupDTO]
    let partial: Bool
    let exclusions: [CacheExclusionDTO]?
}

public struct CacheExclusionDTO: Decodable, Sendable {
    public let label: String
    public let reason: String
    public let occupied_bytes: Int64?

    public var summary: String {
        let reasonText = switch reason {
        case "busy": "사용 중"
        case "locked": "잠김"
        case "format": "형식 미확인"
        case "incomplete": "점검 미완료"
        case "unsupported": "미지원 버전"
        case "unverified": "원본 미확인"
        case "recent": "보관 중"
        case "update": "업데이트 설치 파일"
        case "settings": "설정 파일"
        default: "보호 대상"
        }
        return label + " " + reasonText + (occupied_bytes.map { " · " + cacheSize($0) + " 점유" } ?? "")
    }
}

public struct CacheReceiptDTO: Decodable, Sendable {
    public let deleted_count: Int
    public let deleted_bytes: Int64
    public let deleted_groups: [CacheGroupDTO]?
    public let skipped_count: Int
    public let free_delta_bytes: Int64?
    public let interrupted_stores: Int?
    public let unrestored_files: Int?
    public let unrestored_stores: Int?
}

public enum CachePhase: Sendable {
    case idle, checking, running
    case ready(bytes: Int64, count: Int, partial: Bool)
    case empty(partial: Bool)
    case done(CacheReceiptDTO)
    case failed(String, unknown: Bool)

    public var running: Bool {
        if case .running = self { return true }
        return false
    }
}

public struct CacheRecheckDTO: Decodable, Sendable {
    public let retry: Bool
    public let delivery_id: String?
    public let bytes: Int64
}

public enum CacheOwner: String, CaseIterable, Sendable {
    case chrome = "Chrome", arc = "Arc", dia = "Dia", brave = "Brave", vivaldi = "Vivaldi"
    case claude = "Claude", cursor = "Cursor", code = "VS Code", codex = "Codex"

    public var bundleID: String {
        switch self {
        case .chrome: "com.google.Chrome"
        case .arc: "company.thebrowser.Browser"
        case .dia: "company.thebrowser.dia"
        case .brave: "com.brave.Browser"
        case .vivaldi: "com.vivaldi.Vivaldi"
        case .claude: "com.anthropic.claudefordesktop"
        case .cursor: "com.todesktop.230313mzl4w4u92"
        case .code: "com.microsoft.VSCode"
        case .codex: "com.openai.codex"
        }
    }
}

public func cacheSize(_ bytes: Int64) -> String {
    var value = Double(bytes)
    for unit in ["B", "KiB", "MiB", "GiB", "TiB"] {
        if abs(value) < 1024 || unit == "TiB" {
            return value.formatted(.number.precision(.fractionLength(unit == "B" ? 0 : 1))) + " " + unit
        }
        value /= 1024
    }
    return "미확인"
}
