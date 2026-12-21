import Foundation

public struct ApprovalReceiptDTO: Decodable, Sendable {
    public let batch_id: String
    public let status: String

    public init(batch_id: String, status: String) {
        self.batch_id = batch_id
        self.status = status
    }
}

public protocol DahriDaemonClient: Sendable {
    func resolveSession() -> DaemonSession?
    func fetchHealth() async throws -> HealthDTO
    func checkHealth() async -> Bool
    func setDebugLevel(_ level: String) async -> Bool
    func fetchInbox() async throws -> [InboxItemDTO]
    func approvePlan(_ planId: String) async throws -> ApprovalReceiptDTO
    func fetchExecutedLedger(limit: Int) async throws -> [LedgerBatchDTO]
    func fetchMenuTimeline() async throws -> MenuTimelineDTO
    func undoBatch(_ batchId: String) async throws -> BatchUndoResultDTO
    func previewCache(owner: CacheOwner?) async throws -> CachePreviewDTO
    func recheckCache(owner: CacheOwner, notify: Bool) async throws -> CacheRecheckDTO
    func cleanCache(token: String) async throws -> CacheReceiptDTO
    func triggerScan() async throws -> ScanResponseDTO
    func mintNonce() async -> String?
    func buildBootstrapURL(nonce: String, nextPath: String) -> URL?
    func fetchStewardStatus() async throws -> StewardStatusDTO
    func fetchPopoverInsights(limit: Int) async throws -> [StewardInsightDTO]
    func fetchInsight(_ id: String) async throws -> StewardInsightDTO?
    func applyPersonalAction(_ action: PersonalAction, id: String) async throws -> StewardInsightDTO
    func reviewKeys(_ item: StewardInsightDTO) async throws -> [String]
    func fetchPendingNotifications() async throws -> [StewardDeliveryDTO]
    func markNotificationDelivered(_ deliveryId: String) async throws
    func performNotificationAction(_ action: StewardNotificationAction, insightId: String) async throws -> StewardInsightDTO
    func prepareChat() async
    func ask(_ question: String, thread: ConversationThread, fileID: String?) async throws -> ConversationReply
    func fetchCachedMaintenanceStatus() async throws -> MaintenanceStatusSummaryDTO?
    func fetchQuarantineStatus() async throws -> QuarantineStatusDTO?
}

public extension DahriDaemonClient {
    func fetchExecutedLedger() async throws -> [LedgerBatchDTO] {
        try await fetchExecutedLedger(limit: 5)
    }

    func fetchPopoverInsights() async throws -> [StewardInsightDTO] {
        try await fetchPopoverInsights(limit: 3)
    }

    func fetchCachedMaintenanceStatus() async throws -> MaintenanceStatusSummaryDTO? {
        nil
    }

    func fetchQuarantineStatus() async throws -> QuarantineStatusDTO? {
        nil
    }
}
