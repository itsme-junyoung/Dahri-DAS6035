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
