import Foundation
import MenuBarCore
import Synchronization

final class FakeDaemonClient: DahriDaemonClient, @unchecked Sendable {
    struct State: Sendable {
        var session: DaemonSession? = DaemonSession(host: "127.0.0.1", port: 47821, token: "fake-token")
        var healthResult: Result<HealthDTO, LoopbackError> = .success(HealthDTO(status: "ok", active_profile: "default", active_model: "qwen3.5:4b"))
        var inboxResult: Result<[InboxItemDTO], LoopbackError> = .success([])
        var timelineResult: Result<MenuTimelineDTO, LoopbackError> = .failure(.decodeFailed)
        var ledgerResult: Result<[LedgerBatchDTO], LoopbackError> = .success([])
        var stewardStatusResult: Result<StewardStatusDTO, LoopbackError> = .success(
            StewardStatusDTO(enabled: true, unread_insight_count: 0, notifications_sent_today: 0, daily_notification_cap: 5)
        )
        var insightsResult: Result<[StewardInsightDTO], LoopbackError> = .success([])
        var reviewKeysResult: Result<[String], LoopbackError> = .success([])
        var scanResult: Result<ScanResponseDTO, LoopbackError> = .success(ScanResponseDTO(status: "OK", queued_count: 0))
        var approveResult: Result<ApprovalReceiptDTO, LoopbackError>?
        var undoResult: Result<BatchUndoResultDTO, LoopbackError> = .success(
            BatchUndoResultDTO(batch_id: "b1", status: "ROLLED_BACK", restored_count: 1)
        )
        var askResults: [Result<ConversationReply, LoopbackError>] = []
        var maintenanceSummaryResult: Result<MaintenanceStatusSummaryDTO?, LoopbackError> = .success(nil)
        var quarantineStatusResult: Result<QuarantineStatusDTO?, LoopbackError> = .success(nil)
        var healthDelay: Duration?
        var statusDelay: Duration?
        var statusCalls = 0
        var actionError: LoopbackError?
        var approvedPlanIds: [String] = []
        var undoneBatchIds: [String] = []
        var fetchHealthCalls = 0
        var askCalls = 0
        var cacheOwners: [CacheOwner?] = []
        var cacheTokens: [String] = []
        var cachePreviewError: LoopbackError?
        var cacheError: LoopbackError?
        var cachePreview = #"{"token":"demo.once","groups":[{"label":"Demo","count":2,"bytes":2048}],"partial":false}"#
    }

    private let state: Mutex<State>

    init(_ configure: (inout State) -> Void = { _ in }) {
        var initial = State()
        configure(&initial)
        self.state = Mutex(initial)
    }

    func update(_ mutate: (inout State) -> Void) {
        state.withLock { mutate(&$0) }
    }

    func snapshot() -> State {
        state.withLock { $0 }
    }

    func resolveSession() -> DaemonSession? {
        state.withLock { $0.session }
    }

    func fetchHealth() async throws -> HealthDTO {
        let (res, delay) = state.withLock { st -> (Result<HealthDTO, LoopbackError>, Duration?) in
            st.fetchHealthCalls += 1
            return (st.healthResult, st.healthDelay)
        }
        if let delay {
            try? await Task.sleep(for: delay)
        }
        return try res.get()
    }

    func checkHealth() async -> Bool {
        (try? await fetchHealth()) != nil
    }

    func setDebugLevel(_ level: String) async -> Bool {
        true
    }

    func fetchInbox() async throws -> [InboxItemDTO] {
        try state.withLock { $0.inboxResult }.get()
    }

    func approvePlan(_ planId: String) async throws -> ApprovalReceiptDTO {
        let result = state.withLock { st in
            st.approvedPlanIds.append(planId)
            return st.approveResult
        }
        return try result?.get() ?? ApprovalReceiptDTO(batch_id: "batch-\(planId)", status: "VERIFIED")
    }

    func fetchExecutedLedger(limit: Int) async throws -> [LedgerBatchDTO] {
        try state.withLock { $0.ledgerResult }.get()
    }

    func fetchMenuTimeline() async throws -> MenuTimelineDTO {
        try state.withLock { $0.timelineResult }.get()
    }

    func undoBatch(_ batchId: String) async throws -> BatchUndoResultDTO {
        let res: Result<BatchUndoResultDTO, LoopbackError> = state.withLock { st in
            st.undoneBatchIds.append(batchId)
            return st.undoResult
        }
        return try res.get()
    }

    func recheckCache(owner: CacheOwner, notify: Bool) async throws -> CacheRecheckDTO {
        throw LoopbackError.unreachable("test")
    }

    func previewCache(owner: CacheOwner?) async throws -> CachePreviewDTO {
        update { $0.cacheOwners.append(owner) }
        let state = snapshot()
        if let error = state.cachePreviewError { throw error }
        return try JSONDecoder().decode(CachePreviewDTO.self, from: Data(state.cachePreview.utf8))
    }

    func cleanCache(token: String) async throws -> CacheReceiptDTO {
        update { $0.cacheTokens.append(token) }
        try await Task.sleep(for: .milliseconds(20))
        if let error = snapshot().cacheError { throw error }
        let json = #"{"deleted_count":1,"deleted_bytes":1024,"free_delta_bytes":-512,"skipped_count":1,"deleted_groups":[{"label":"Demo","count":1,"bytes":1024}]}"#
        return try JSONDecoder().decode(CacheReceiptDTO.self, from: Data(json.utf8))
    }

    func triggerScan() async throws -> ScanResponseDTO {
        try state.withLock { $0.scanResult }.get()
    }

    func mintNonce() async -> String? {
        "fake-nonce"
    }

    func buildBootstrapURL(nonce: String, nextPath: String) -> URL? {
        URL(string: "http://127.0.0.1:47821/api/v1/auth/bootstrap?nonce=\(nonce)&next=\(nextPath)")
    }

    func fetchStewardStatus() async throws -> StewardStatusDTO {
        let (result, delay) = state.withLock {
            $0.statusCalls += 1
            return ($0.stewardStatusResult, $0.statusDelay)
        }
        if let delay { try await Task.sleep(for: delay) }
        return try result.get()
    }

    func fetchPopoverInsights(limit: Int) async throws -> [StewardInsightDTO] {
        try state.withLock { $0.insightsResult }.get()
    }

    func fetchInsight(_ id: String) async throws -> StewardInsightDTO? {
        try state.withLock { $0.insightsResult }.get().first { $0.id == id }
    }

    func applyPersonalAction(_ action: PersonalAction, id: String) async throws -> StewardInsightDTO {
        if let error = state.withLock({ $0.actionError }) { throw error }
        return StewardInsightDTO(
            id: id,
            title_ko: "테스트",
            body_ko: "내용",
            is_synthetic: false,
            kind: "personal_suggestion",
            severity: "info",
            status: action == .snooze ? "snoozed" : "seen",
            payload: .init(personal_topic: "screenshots_pending", item_count: 1, item_keys: ["a"])
        )
    }

    func reviewKeys(_ item: StewardInsightDTO) async throws -> [String] {
        try state.withLock { $0.reviewKeysResult }.get()
    }

    func fetchPendingNotifications() async throws -> [StewardDeliveryDTO] {
        []
    }

    func markNotificationDelivered(_ deliveryId: String) async throws {}

    func performNotificationAction(_ action: StewardNotificationAction, insightId: String) async throws -> StewardInsightDTO {
        try await applyPersonalAction(.inspect, id: insightId)
    }

    func prepareChat() async {}

    func fetchCachedMaintenanceStatus() async throws -> MaintenanceStatusSummaryDTO? {
        try state.withLock { $0.maintenanceSummaryResult }.get()
    }

    func fetchQuarantineStatus() async throws -> QuarantineStatusDTO? {
        try state.withLock { $0.quarantineStatusResult }.get()
    }

    func ask(_ question: String, thread: ConversationThread, fileID: String?) async throws -> ConversationReply {
        let res: Result<ConversationReply, LoopbackError> = state.withLock { st in
            st.askCalls += 1
            if st.askResults.isEmpty {
                return .success(ConversationReply(kind: .reply, text: "기본 응답"))
            }
            return st.askResults.removeFirst()
        }
        return try res.get()
    }
}
