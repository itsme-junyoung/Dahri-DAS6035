import Foundation

/// Single loopback HTTP transport owning all timeout profiles, session.json reading,
/// and central 401 token-rotation retry for repeatable requests.
public final class LoopbackDaemonClient: DahriDaemonClient, Sendable {
    public enum TimeoutProfile: Sendable {
        case read
        case mutation
        case conversation, cache
    }

    public let dataDir: URL
    public let explicitPort: Int?
    public let defaultHost: String

    private let readSession: URLSession
    private let mutationSession: URLSession
    private let conversationSession: URLSession
    private let cacheSession: URLSession

    public init(
        dataDir: URL,
        explicitPort: Int? = nil,
        defaultHost: String = "127.0.0.1"
    ) {
        self.dataDir = dataDir
        self.explicitPort = explicitPort
        self.defaultHost = defaultHost

        let readCfg = URLSessionConfiguration.ephemeral
        readCfg.connectionProxyDictionary = [:]
        readCfg.timeoutIntervalForRequest = 2.5
        readCfg.timeoutIntervalForResource = 5.0
        self.readSession = URLSession(configuration: readCfg)

        let mutationCfg = URLSessionConfiguration.ephemeral
        mutationCfg.connectionProxyDictionary = [:]
        mutationCfg.timeoutIntervalForRequest = 15.0
        mutationCfg.timeoutIntervalForResource = 30.0
        self.mutationSession = URLSession(configuration: mutationCfg)

        let convCfg = URLSessionConfiguration.ephemeral
        convCfg.connectionProxyDictionary = [:]
        convCfg.timeoutIntervalForRequest = 65.0
        convCfg.timeoutIntervalForResource = 70.0
        self.conversationSession = URLSession(configuration: convCfg)

        // A full-store recheck and removal can span multiple large profiles.
        let cacheCfg = URLSessionConfiguration.ephemeral
        cacheCfg.connectionProxyDictionary = [:]
        cacheCfg.timeoutIntervalForRequest = 240
        cacheCfg.timeoutIntervalForResource = 300
        self.cacheSession = URLSession(configuration: cacheCfg)
    }

    public convenience init(environment env: [String: String] = ProcessInfo.processInfo.environment) {
        let explicitPort: Int? = if let rawPort = env["DAHRI_PORT"], let parsed = Int(rawPort), parsed > 0 {
            parsed
        } else {
            nil
        }
        let dataDir: URL = if let rawDir = env["DAHRI_DATA_DIR"], !rawDir.isEmpty {
            URL(fileURLWithPath: (rawDir as NSString).expandingTildeInPath)
        } else {
            FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".dahri")
        }
        self.init(dataDir: dataDir, explicitPort: explicitPort)
    }

    public static func readSessionFile(dataDir: URL) -> DahriSessionFile? {
        let path = dataDir.appendingPathComponent("run/session.json")
        guard let raw = try? Data(contentsOf: path) else { return nil }
        return try? JSONDecoder().decode(DahriSessionFile.self, from: raw)
    }

    public func resolveSession() -> DaemonSession? {
        guard let sess = Self.readSessionFile(dataDir: dataDir), !sess.token.isEmpty else {
            return nil
        }
        let allowedHosts: Set<String> = ["127.0.0.1", "localhost"]
        let resolvedHost: String
        if let rawHost = sess.host?.lowercased(), allowedHosts.contains(rawHost) {
            resolvedHost = rawHost
        } else {
            resolvedHost = defaultHost
        }
        let resolvedPort = explicitPort ?? sess.port ?? 47821
        return DaemonSession(host: resolvedHost, port: resolvedPort, token: sess.token)
    }

    public static func makeURL(
        host: String,
        port: Int,
        path: String,
        queryItems: [URLQueryItem] = []
    ) -> URL? {
        var components = URLComponents()
        components.scheme = "http"
        components.host = host
        components.port = port
        components.path = path
        if !queryItems.isEmpty {
            components.queryItems = queryItems
        }
        return components.url
    }

    private func urlSession(for profile: TimeoutProfile) -> URLSession {
        switch profile {
        case .read: return readSession
        case .mutation: return mutationSession
        case .conversation: return conversationSession
        case .cache: return cacheSession
        }
    }

    private func sendOnce<Response: Decodable>(
        profile: TimeoutProfile,
        endpoint: DaemonSession,
        method: String,
        path: String,
        queryItems: [URLQueryItem] = [],
        bodyData: Data? = nil,
        as type: Response.Type
    ) async throws -> Response {
        guard let url = Self.makeURL(host: endpoint.host, port: endpoint.port, path: path, queryItems: queryItems) else {
            throw LoopbackError.invalidURL
        }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.setValue("Bearer \(endpoint.token)", forHTTPHeaderField: "Authorization")
        if let bodyData {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = bodyData
        }

        let data: Data
        let resp: URLResponse
        do {
            (data, resp) = try await urlSession(for: profile).data(for: req)
        } catch {
            throw LoopbackError.unreachable(error.localizedDescription)
        }

        guard let http = resp as? HTTPURLResponse else {
            throw LoopbackError.unreachable("Non-HTTP response")
        }

        guard (200...299).contains(http.statusCode) else {
            if let apiErr = try? JSONDecoder().decode(ApiErrorDTO.self, from: data),
               apiErr.error != nil || apiErr.code != nil
            {
                throw LoopbackError.api(statusCode: http.statusCode, dto: apiErr)
            }
            throw LoopbackError.httpStatus(http.statusCode)
        }

        do {
            return try JSONDecoder().decode(Response.self, from: data)
        } catch {
            throw LoopbackError.decodeFailed
        }
    }

    /// Re-reads `session.json` and performs a single retry on 401.
    public func send<Response: Decodable>(
        profile: TimeoutProfile,
        method: String,
        path: String,
        queryItems: [URLQueryItem] = [],
        bodyData: Data? = nil,
        as type: Response.Type
    ) async throws -> Response {
        for attempt in 0...1 {
            guard let endpoint = resolveSession() else {
                throw LoopbackError.unreachable("session.json")
            }
            do {
                return try await sendOnce(
                    profile: profile,
                    endpoint: endpoint,
                    method: method,
                    path: path,
                    queryItems: queryItems,
                    bodyData: bodyData,
                    as: type
                )
            } catch let error as LoopbackError {
                switch error {
                case .httpStatus(401), .api(statusCode: 401, _):
                    if attempt == 0 { continue }
                default:
                    break
                }
                throw error
            }
        }
        throw LoopbackError.httpStatus(401)
    }

    // MARK: - Core Daemon Endpoints

    public func fetchHealth() async throws -> HealthDTO {
        try await send(profile: .read, method: "GET", path: "/api/v1/health", as: HealthDTO.self)
    }

    public func checkHealth() async -> Bool {
        (try? await fetchHealth()) != nil
    }

    public func setDebugLevel(_ level: String) async -> Bool {
        guard let encoded = try? JSONEncoder().encode(DebugLevelBody(level: level)) else {
            return false
        }
        let res = try? await send(
            profile: .read,
            method: "POST",
            path: "/api/v1/debug/level",
            bodyData: encoded,
            as: DebugLevelResponseDTO.self
        )
        return res != nil
    }

    public func fetchInbox() async throws -> [InboxItemDTO] {
        try await send(profile: .read, method: "GET", path: "/api/v1/inbox", as: [InboxItemDTO].self)
    }

    public func approvePlan(_ planId: String) async throws -> ApprovalReceiptDTO {
        guard let endpoint = resolveSession() else { throw LoopbackError.unreachable("session.json") }
        let encoded = try JSONEncoder().encode(
            InboxDecideBody(decision: "approve", edits: [], second_factor_checked: false)
        )
        // The user approved this batch once. Never replay it against a rotated session.
        return try await sendOnce(
            profile: .mutation,
            endpoint: endpoint,
            method: "POST",
            path: "/api/v1/inbox/\(planId)/decide",
            bodyData: encoded,
            as: ApprovalReceiptDTO.self
        )
    }

    public func fetchExecutedLedger(limit: Int = 5) async throws -> [LedgerBatchDTO] {
        try await send(
            profile: .read,
            method: "GET",
            path: "/api/v1/ledger",
            queryItems: [
                URLQueryItem(name: "scope", value: "executed"),
                URLQueryItem(name: "limit", value: "\(limit)"),
            ],
            as: [LedgerBatchDTO].self
        )
    }

    public func fetchMenuTimeline() async throws -> MenuTimelineDTO {
        try await send(
            profile: .read,
            method: "GET",
            path: "/api/v1/ledger/timeline",
            queryItems: [URLQueryItem(name: "limit", value: "20")],
            as: MenuTimelineDTO.self
        )
    }

    public func undoBatch(_ batchId: String) async throws -> BatchUndoResultDTO {
        try await send(
            profile: .mutation,
            method: "POST",
            path: "/api/v1/ledger/\(batchId)/undo",
            as: BatchUndoResultDTO.self
        )
    }

    // Cache scans can exceed the short status timeout. Never replay a destructive request.
    public func previewCache(owner: CacheOwner? = nil) async throws -> CachePreviewDTO {
        try await send(profile: .cache, method: "GET", path: "/api/v1/maintenance/clean-now/preview",
                       queryItems: owner.map { [URLQueryItem(name: "app", value: $0.rawValue)] } ?? [],
                       as: CachePreviewDTO.self)
    }

    public func recheckCache(owner: CacheOwner, notify: Bool) async throws -> CacheRecheckDTO {
        try await send(profile: .cache, method: "POST", path: "/api/v1/maintenance/clean-now/recheck",
                       queryItems: [URLQueryItem(name: "app", value: owner.rawValue),
                                    URLQueryItem(name: "notify", value: String(notify))],
                       as: CacheRecheckDTO.self)
    }

    public func cleanCache(token: String) async throws -> CacheReceiptDTO {
        guard let endpoint = resolveSession() else { throw LoopbackError.unreachable("session.json") }
        return try await sendOnce(
            profile: .cache, endpoint: endpoint, method: "POST",
            path: "/api/v1/maintenance/clean-now/run",
            bodyData: JSONEncoder().encode(["token": token]), as: CacheReceiptDTO.self
        )
    }

    public func triggerScan() async throws -> ScanResponseDTO {
        try await send(
            profile: .mutation,
            method: "POST",
            path: "/api/v1/scan",
            bodyData: Data("{}".utf8),
            as: ScanResponseDTO.self
        )
    }

    public func mintNonce() async -> String? {
        let res = try? await send(
            profile: .read,
            method: "POST",
            path: "/api/v1/auth/nonce",
            as: NonceResponse.self
        )
        return res?.nonce
    }

    public func buildBootstrapURL(nonce: String, nextPath: String) -> URL? {
        guard let session = resolveSession() else { return nil }
        let normalizedNext = nextPath.hasPrefix("/") ? nextPath : "/"
        return Self.makeURL(
            host: session.host,
            port: session.port,
            path: "/api/v1/auth/bootstrap",
            queryItems: [
                URLQueryItem(name: "nonce", value: nonce),
                URLQueryItem(name: "next", value: normalizedNext),
            ]
        )
    }

    // MARK: - Steward Endpoints

    public func fetchStewardStatus() async throws -> StewardStatusDTO {
        try await send(
            profile: .read,
            method: "GET",
            path: "/api/v1/steward/status",
            as: StewardStatusDTO.self
        )
    }

    public func fetchPopoverInsights(limit: Int = 3) async throws -> [StewardInsightDTO] {
        try await send(
            profile: .read,
            method: "GET",
            path: "/api/v1/steward/insights",
            queryItems: [
                URLQueryItem(name: "bucket", value: "active"),
                URLQueryItem(name: "limit", value: "\(limit)"),
            ],
            as: [StewardInsightDTO].self
        )
    }

    public func fetchInsight(_ id: String) async throws -> StewardInsightDTO? {
        let items = try await send(
            profile: .read,
            method: "GET",
            path: "/api/v1/steward/insights",
            queryItems: [URLQueryItem(name: "id", value: id)],
            as: [StewardInsightDTO].self
        )
        return items.first { $0.id == id }
    }

    public func applyPersonalAction(_ action: PersonalAction, id: String) async throws -> StewardInsightDTO {
        struct Body: Encodable {
            let action: PersonalAction
            let snooze_hours: Int?
        }
        guard ConversationSnapshot.validIdentifier(id) else { throw LoopbackError.invalidURL }
        let body = Body(action: action, snooze_hours: action == .snooze ? 24 : nil)
        let item = try await send(
            profile: .mutation,
            method: "POST",
            path: "/api/v1/steward/insights/\(id)/action",
            bodyData: try JSONEncoder().encode(body),
            as: StewardInsightDTO.self
        )
        guard item.id == id, item.personal, action == .inspect ||
            (action == .snooze ? item.snoozed : item.status == "seen")
        else {
            throw LoopbackError.decodeFailed
        }
        return item
    }

    public func reviewKeys(_ item: StewardInsightDTO) async throws -> [String] {
        struct Review: Decodable, Sendable {
            struct Row: Decodable {
                let key: String
                let eligible: Bool
            }
            let items: [Row]
        }
        guard item.screenshots, ConversationSnapshot.validIdentifier(item.id) else { return [] }
        let review = try await send(
            profile: .read,
            method: "GET",
            path: "/api/v1/steward/insights/\(item.id)/review",
            as: Review.self
        )
        return review.items.compactMap { row in
            row.eligible && item.payload.item_keys.contains(row.key) ? row.key : nil
        }
    }

    public func fetchPendingNotifications() async throws -> [StewardDeliveryDTO] {
        try await send(
            profile: .read,
            method: "GET",
            path: "/api/v1/steward/notifications/pending",
            as: [StewardDeliveryDTO].self
        )
    }

    public func markNotificationDelivered(_ deliveryId: String) async throws {
        struct Receipt: Decodable, Sendable { let status: String }
        _ = try await send(
            profile: .mutation,
            method: "POST",
            path: "/api/v1/steward/notifications/\(deliveryId)/delivered",
            as: Receipt.self
        )
    }

    public func performNotificationAction(
        _ action: StewardNotificationAction,
        insightId: String
    ) async throws -> StewardInsightDTO {
        try await send(
            profile: .mutation,
            method: "POST",
            path: "/api/v1/steward/insights/\(insightId)/action",
            bodyData: try JSONEncoder().encode(action),
            as: StewardInsightDTO.self
        )
    }

    // MARK: - Maintenance & Quarantine Summary

    public func fetchCachedMaintenanceStatus() async throws -> MaintenanceStatusSummaryDTO? {
        try await send(
            profile: .read,
            method: "GET",
            path: "/api/v1/maintenance/status",
            queryItems: [URLQueryItem(name: "cached", value: "1")],
            as: MaintenanceStatusSummaryDTO.self
        )
    }

    public func fetchQuarantineStatus() async throws -> QuarantineStatusDTO? {
        try await send(
            profile: .read,
            method: "GET",
            path: "/api/v1/storage/quarantine/status",
            as: QuarantineStatusDTO.self
        )
    }

    // MARK: - Conversation Endpoints

    public func prepareChat() async {
        _ = try? await send(
            profile: .conversation,
            method: "POST",
            path: "/api/v1/conversation/prepare",
            as: [String: Bool].self
        )
    }

    public func ask(
        _ question: String,
        thread: ConversationThread,
        fileID: String?
    ) async throws -> ConversationReply {
        struct Request: Encodable {
            let message: String
            let thread_id: String
            let reading_id: String?
            let history: [ConversationMessage]
            let insight_id: String?
            let batch_id: String?
            let care_item_id: String?
            let displayed_keys: [String]?
            let selected_keys: [String]?
            let destination: String?
            let file_id: String?
        }
        let history = thread.messages.suffix(8).map { ConversationMessage(role: $0.role, text: $0.text) }
        let body = Request(
            message: question,
            thread_id: thread.id,
            reading_id: thread.messages.last?.reading?.id,
            history: history,
            insight_id: thread.insightId,
            batch_id: thread.batchId,
            care_item_id: thread.careItemId,
            displayed_keys: thread.review ? thread.displayedKeys : nil,
            selected_keys: thread.selectedKeys,
            destination: thread.destination,
            file_id: fileID
        )
        return try await send(
            profile: .conversation,
            method: "POST",
            path: "/api/v1/conversation",
            bodyData: try JSONEncoder().encode(body),
            as: ConversationReply.self
        )
    }
}
