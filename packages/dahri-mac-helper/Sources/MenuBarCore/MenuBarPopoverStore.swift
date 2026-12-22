import Foundation
import Observation

public struct MenuActivity: Sendable {
    public let title: String
    public let path: String

    static func pending(_ items: [InboxItemDTO]) -> Self? {
        for item in items where item.is_sandbox == false && item.plan_id == item.plan.plan_id &&
            ConversationSnapshot.validIdentifier(item.plan_id) {
            let path = "/inbox?plan_id=\(item.plan_id)"
            switch item.status {
            case "AWAITING_ANSWER" where item.plan.ambiguity_question != nil:
                return Self(title: "파일 정리에 필요한 질문에 답하기", path: path)
            case "AWAITING_APPROVAL" where !item.plan.actions.isEmpty:
                return Self(title: "파일 정리 제안 검토하기", path: path)
            default: continue
            }
        }
        return nil
    }

    static func recent(_ timeline: MenuTimelineDTO?, now: Date = .now) -> Self? {
        let completions = timeline?.items.compactMap { item -> (String, Date)? in
            guard item.confirmed, let date = parseDaemonTimestamp(item.completed_at),
                  (0...86_400).contains(now.timeIntervalSince(date)) else { return nil }
            return (item.category, date)
        }
        guard let (category, date) = completions?.max(by: { $0.1 < $1.1 }) else { return nil }
        let label = switch category {
        case "files": "파일 정리"
        case "cache_build": "캐시 정리"
        case "apps": "앱 관리"
        case "dev_tools": "개발 도구 정리"
        default: "Mac 관리"
        }
        let stamp = date.formatted(.dateTime.month(.defaultDigits).day().hour().minute().locale(Locale(identifier: "ko_KR")))
        return Self(title: "\(label) 완료 · \(stamp)", path: "/ledger?tab=history")
    }
}

// MARK: - Popover State Store (Refresh on Open, Except Active Background Downloads)

@MainActor
@Observable
public final class MenuBarPopoverStore {
    public var isPopoverVisible: Bool = false {
        didSet {
            if !isPopoverVisible {
                discardCachePreview()
                if case .idle = cachePhase { cacheOwner = nil }
            }
        }
    }
    public private(set) var cachePhase = CachePhase.idle {
        didSet { notifyMascotIfChanged() }
    }
    public private(set) var cacheOwner: CacheOwner?
    public private(set) var pendingCacheOwner: CacheOwner?
    public private(set) var cacheExclusions: [CacheExclusionDTO] = []
    private var cacheToken: String?
    private var cacheGeneration = 0
    public var daemonReachable: Bool = false {
        didSet {
            if !daemonReachable {
                discardCachePreview()
                statusGeneration += 1
                stewardStatus = nil
            }
        }
    }
    public var isRefreshing: Bool = false
    public var isReconnecting: Bool = false
    public var isScanning: Bool = false { didSet { notifyMascotIfChanged() } }
    public var windowOrganizing = false {
        didSet {
            if windowOrganizing { discardCachePreview() }
            notifyMascotIfChanged()
        }
    }
    public var isOrganizing: Bool { windowOrganizing || approvingPlanId != nil || cachePhase.running }
    public var approvingPlanId: String? = nil { didSet { notifyMascotIfChanged() } }
    public var confirmingUndoBatchId: String? = nil
    public var isUndoing: Bool = false { didSet { notifyMascotIfChanged() } }

    public var health: HealthDTO? = nil
    public var activeProfileId: String = ""
    public var activeModelName: String = ""
    public var isChatModelMissing: Bool = false
    public var missingModels: [String] = []
    public var debugLoggingEnabled: Bool
    public var inboxItems: [InboxItemDTO] = []
    public private(set) var inboxUnavailable = false
    public private(set) var ledgerUnavailable = false
    public var ledgerBatches: [LedgerBatchDTO] = []
    public private(set) var activity: MenuActivity?
    private var notice: InlineFeedback?
    private var verifiedTagBatchID: String?
    public var feedback: InlineFeedback? {
        get {
            guard let batchID = verifiedTagBatchID else { return notice }
            // The undo control can move to another batch when the menu reopens.
            let latest = latestVerifiedBatch
            let canUndoHere = daemonReachable && !isRefreshing && latest?.batch_id == batchID &&
                quick.conversation(forBatch: batchID) == nil
            return InlineFeedback(
                tone: .safe, title: "파일을 정리했어요",
                detail: canUndoHere ? "빠른 작업에서 방금 붙인 태그를 되돌릴 수 있어요." : "Finder 태그를 붙였어요.",
                actionLabel: canUndoHere ? nil : "정리 내역 보기",
                actionNextPath: canUndoHere ? nil : "/ledger?tab=history&batch_id=\(batchID)"
            )
        }
        set {
            verifiedTagBatchID = nil
            notice = newValue
        }
    }

    private let client: any DahriDaemonClient
    private let logsDirectory: URL
    private let reconnectHandler: @MainActor () async -> Bool
    private let debugLoggingHandler: @MainActor (Bool) async -> Void
    private var refreshGeneration: Int = 0
    private var lastMascotActivity: Bool = false

    public var inboxPendingCount = 0 { didSet { onCountsChanged?() } }
    private var statusGeneration = 0
    public private(set) var stewardStatus: StewardStatusDTO? { didSet { onCountsChanged?() } }
    public var maintenanceSummary: MaintenanceStatusSummaryDTO? = nil
    public var quarantineStatus: QuarantineStatusDTO? = nil
    public var statusPresentation: StatusBarPresentation {
        .make(inboxCount: daemonReachable ? inboxPendingCount : 0, newsCount: stewardStatus?.unread_insight_count)
    }
    public var appRemnantsCount: Int { stewardStatus?.app_remnants_count ?? 0 }
    public let quick: QuickConversation
    public var notificationPermissionDenied = false

    @ObservationIgnored public var onCountsChanged: (() -> Void)?
    @ObservationIgnored public var onMascotActivityChange: ((Bool) -> Void)?
    @ObservationIgnored public var onActionCompleted: (() -> Void)?
    @ObservationIgnored public var onDebugLoggingChanged: ((Bool) -> Void)?
    @ObservationIgnored public var onOpenControlCenter: ((String) -> Void)?
    @ObservationIgnored public var onPopoverSizeChanged: ((NSSize) -> Void)?
    @ObservationIgnored public var onOpenLogsFolder: ((URL) -> Void)?
    @ObservationIgnored public var onQuitApp: (() -> Void)?

    public init(
        client: any DahriDaemonClient,
        logsDirectory: URL,
        initialDebugLogging: Bool = false,
        reconnectHandler: @escaping @MainActor () async -> Bool = { false },
        debugLoggingHandler: @escaping @MainActor (Bool) async -> Void = { _ in }
    ) {
        self.client = client
        self.logsDirectory = logsDirectory
        self.debugLoggingEnabled = initialDebugLogging
        self.reconnectHandler = reconnectHandler
        self.debugLoggingHandler = debugLoggingHandler
        self.quick = QuickConversation(client: client)
        quick.open = { [weak self] path in self?.onOpenControlCenter?(path) }
        quick.refreshStatus = { [weak self] in _ = await self?.refreshStewardStatus() }
    }

    public convenience init(client: any DahriDaemonClient, processManager: DaemonProcessManager) {
        self.init(
            client: client,
            logsDirectory: processManager.logsDirectory,
            initialDebugLogging: processManager.debugLoggingEnabled,
            reconnectHandler: { await processManager.ensureDaemonRunning() },
            debugLoggingHandler: { enabled in await processManager.applyDebugLogging(enabled) }
        )
    }

    // Polling, popover refreshes and personal actions can finish in any order.
    @discardableResult
    public func refreshStewardStatus() async -> StewardStatusDTO? {
        statusGeneration += 1
        let request = statusGeneration
        let fresh = try? await client.fetchStewardStatus()
        guard request == statusGeneration else { return nil }
        stewardStatus = fresh.flatMap { $0.unread_insight_count >= 0 ? $0 : nil }
        return stewardStatus
    }

    private func notifyMascotIfChanged() {
        let current = isScanning || isOrganizing || isUndoing
        guard current != lastMascotActivity else { return }
        lastMascotActivity = current
        onMascotActivityChange?(current)
    }

    public var topThreeInbox: [InboxItemDTO] {
        Array(inboxItems.prefix(3))
    }

    public var overflowInboxCount: Int {
        max(0, inboxItems.count - 3)
    }

    public var latestVerifiedBatch: LedgerBatchDTO? {
        ledgerBatches.first(where: \.isUndoable)
    }

    public enum ModelStage: String {
        case starting, manifest, downloading, verifying, finalizing, installed, enabled, error, off, unknown

        public var active: Bool {
            switch self {
            case .starting, .manifest, .downloading, .verifying, .finalizing: true
            default: false
            }
        }
        public var notice: String? {
            switch self {
            case .starting: "AI 실행 도구 준비 중"
            case .manifest, .downloading: "AI 모델 받는 중"
            case .verifying, .finalizing: "AI 모델 확인 중"
            case .installed: "AI 모델 설치됨 · 켜기"
            case .error: "다운로드 실패 · 다시 시도"
            default: nil
            }
        }
    }

    public var modelStage: ModelStage = .unknown {
        didSet {
            guard oldValue != modelStage else { return }
            onCountsChanged?()
            syncDownloadWatch()
        }
    }

    // A closed window can suspend WebKit. Only follow a known active transfer.
    public var controlWindowClosed = false {
        didSet { syncDownloadWatch() }
    }
    @ObservationIgnored private var downloadWatch: Task<Void, Never>?

    private func syncDownloadWatch() {
        guard controlWindowClosed, modelStage.active else {
            downloadWatch?.cancel()
            downloadWatch = nil
            return
        }
        guard downloadWatch == nil else { return }
        downloadWatch = Task { [weak self] in
            var misses = 0
            while !Task.isCancelled {
                guard let self else { return }
                let prior = self.modelStage
                let status = try? await self.client.fetchHealth()
                guard !Task.isCancelled else { return }
                if prior == self.modelStage {
                    if let stage = status?.model_setup_stage.flatMap(ModelStage.init(rawValue:)) {
                        misses = 0
                        self.modelStage = stage
                    } else {
                        misses += 1
                        if misses >= 3 { self.modelStage = .unknown }
                    }
                }
                do { try await Task.sleep(for: .seconds(3)) } catch { return }
            }
        }
    }

    public var modelSetupLabel: String {
        if let notice = modelStage.notice { return notice }
        if modelStage == .enabled { return "Qwen3.5 4B · 사용 중" }
        if !missingModels.isEmpty { return "AI 모델 설정" }
        return isChatModelMissing ? "Qwen3.5 4B · 사용 안 함" : "Qwen3.5 4B · 사용 중"
    }

    public func openModelSetup() {
        onOpenControlCenter?("/?setup=models")
    }

    public func toggleDebugLogging() {
        let next = !debugLoggingEnabled
        debugLoggingEnabled = next
        onDebugLoggingChanged?(next)
        Task { @MainActor in
            await debugLoggingHandler(next)
        }
    }

    public func resetTransientConfirmations() {
        confirmingUndoBatchId = nil
    }

    public func dismissFeedback() {
        feedback = nil
    }

    public func refreshAll(clearFeedback: Bool = false) async {
        refreshGeneration += 1
        let gen = refreshGeneration
        isRefreshing = true
        activity = nil
        if clearFeedback {
            feedback = nil
        }

        defer {
            if gen == refreshGeneration {
                if !daemonReachable { modelStage = .unknown }
                isRefreshing = false
            }
        }

        let priorStage = modelStage
        guard client.resolveSession() != nil else {
            if gen == refreshGeneration {
                daemonReachable = false
                health = nil
                isChatModelMissing = false
                missingModels = []
                inboxPendingCount = 0
            }
            return
        }

        do {
            let healthResp = try await client.fetchHealth()
            guard gen == refreshGeneration else { return }
            daemonReachable = true
            health = healthResp
            activeProfileId = healthResp.active_profile
            activeModelName = healthResp.active_model ?? ""
            if let chatReady = healthResp.chat_model_ready {
                isChatModelMissing = !chatReady
            } else {
                isChatModelMissing = (healthResp.status == "degraded")
            }
            missingModels = healthResp.missing_models ?? []
            // A reopened popover can recover status even if WebKit was suspended.
            if modelStage == priorStage {
                modelStage = healthResp.model_setup_stage.flatMap(ModelStage.init(rawValue:))
                    ?? (isChatModelMissing ? .off : .enabled)
            }
            quick.session.observeProfile("\(activeProfileId)|\(activeModelName)|\(!isChatModelMissing)")
            if let serverLevel = healthResp.debug_level {
                let serverEnabled = serverLevel.uppercased() == "DEBUG"
                if debugLoggingEnabled != serverEnabled {
                    debugLoggingEnabled = serverEnabled
                    onDebugLoggingChanged?(serverEnabled)
                }
            }
        } catch let err as LoopbackError {
            guard gen == refreshGeneration else { return }
            switch err {
            case .unreachable, .invalidURL:
                daemonReachable = false
                health = nil
                maintenanceSummary = nil
                quarantineStatus = nil
                isChatModelMissing = false
                missingModels = []
                inboxPendingCount = 0
                return
            default:
                daemonReachable = false
                health = nil
                maintenanceSummary = nil
                quarantineStatus = nil
                isChatModelMissing = false
                missingModels = []
                feedback = KoreanErrorEmpathy.format(err)
                inboxPendingCount = 0
                return
            }
        } catch {
            guard gen == refreshGeneration else { return }
            daemonReachable = false
            health = nil
            maintenanceSummary = nil
            quarantineStatus = nil
            isChatModelMissing = false
            missingModels = []
            inboxPendingCount = 0
            return
        }

        async let inboxResult: Result<[InboxItemDTO], LoopbackError> = Self.capture {
            try await client.fetchInbox()
        }
        async let ledgerResult: Result<[LedgerBatchDTO], LoopbackError> = Self.capture {
            try await client.fetchExecutedLedger()
        }

        async let timeline = try? client.fetchMenuTimeline()
        async let status = refreshStewardStatus()
        async let maintenance = try? client.fetchCachedMaintenanceStatus()
        async let quarantine = try? client.fetchQuarantineStatus()
        async let insights: Void = quick.refresh()
        let (iRes, lRes, freshTimeline, _, freshMaintenance, freshQuarantine, _) = await (
            inboxResult, ledgerResult, timeline, status, maintenance, quarantine, insights
        )
        guard gen == refreshGeneration else { return }

        maintenanceSummary = freshMaintenance
        quarantineStatus = freshQuarantine

        var firstError: LoopbackError? = nil

        switch iRes {
        case let .success(items):
            inboxUnavailable = false
            inboxItems = items
            inboxPendingCount = items.count
            activity = MenuActivity.pending(items) ?? MenuActivity.recent(freshTimeline)
        case let .failure(err):
            inboxUnavailable = true
            inboxItems = []
            inboxPendingCount = 0
            firstError = firstError ?? err
        }

        switch lRes {
        case let .success(batches):
            ledgerUnavailable = false
            ledgerBatches = batches
            if confirmingUndoBatchId != latestVerifiedBatch?.batch_id {
                confirmingUndoBatchId = nil
            }
        case let .failure(err):
            ledgerUnavailable = true
            ledgerBatches = []
            confirmingUndoBatchId = nil
            firstError = firstError ?? err
        }

        if let firstError {
            feedback = KoreanErrorEmpathy.format(firstError)
        }
    }

    public func reconnectDaemon() async {
        guard !isReconnecting else { return }
        isReconnecting = true
        feedback = nil
        let ready = await reconnectHandler()
        isReconnecting = false
        if ready {
            await refreshAll(clearFeedback: true)
            feedback = InlineFeedback(
                tone: .safe,
                title: "따리에 다시 연결했어요",
                detail: "정리할 파일과 알림을 최신 상태로 불러왔어요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        } else {
            daemonReachable = false
            feedback = InlineFeedback(
                tone: .blocked,
                title: "따리 서비스를 시작하지 못했어요",
                detail: "실행 경로를 찾지 못했거나 시작하지 못했어요. 로그 폴더에서 원인을 확인해 주세요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        }
    }

    public func openLogsFolder() {
        try? FileManager.default.createDirectory(at: logsDirectory, withIntermediateDirectories: true)
        onOpenLogsFolder?(logsDirectory)
    }

    public func triggerScan() async {
        guard !isScanning else { return }
        guard client.resolveSession() != nil else {
            daemonReachable = false
            return
        }
        isScanning = true
        feedback = nil

        do {
            let res = try await client.triggerScan()
            await refreshAll()
            feedback = res.feedback
        } catch let err as LoopbackError {
            feedback = KoreanErrorEmpathy.format(err)
        } catch {
            feedback = KoreanErrorEmpathy.format(.unreachable(error.localizedDescription))
        }

        isScanning = false
    }

    public func approveInboxItem(_ item: InboxItemDTO) async {
        guard !cachePhase.running, item.canOneClickApprove, approvingPlanId == nil, !isUndoing, !isRefreshing,
              ConversationSnapshot.validIdentifier(item.batch_id),
              ConversationSnapshot.validIdentifier(item.plan_id) else { return }
        guard client.resolveSession() != nil else {
            daemonReachable = false
            return
        }
        approvingPlanId = item.plan_id
        confirmingUndoBatchId = nil
        feedback = nil

        let result = await Self.capture { try await client.approvePlan(item.plan_id) }
        approvingPlanId = nil
        await refreshAll()

        switch result {
        case .success(let receipt) where receipt.batch_id == item.batch_id && receipt.status == "VERIFIED":
            verifiedTagBatchID = item.batch_id
            onActionCompleted?()
        case .failure(.api(let code, let error)) where (400..<500).contains(code):
            feedback = KoreanErrorEmpathy.formatApiError(error)
        default:
            let receipt = try? result.get()
            let failed = receipt?.batch_id == item.batch_id && receipt?.status == "FAILED"
            feedback = InlineFeedback(
                tone: failed ? .blocked : .pending,
                title: failed ? "태그를 붙이지 못했어요" : "태그 변경 결과를 확인해 주세요",
                detail: "정리 내역에서 파일별 결과를 확인해 주세요.",
                actionLabel: "정리 내역 보기",
                actionNextPath: "/ledger?tab=history&batch_id=\(item.batch_id)"
            )
        }
    }

    public func confirmUndo(_ batch: LedgerBatchDTO) async {
        guard !cachePhase.running, !isUndoing, !isRefreshing, approvingPlanId == nil, confirmingUndoBatchId == batch.batch_id,
              latestVerifiedBatch?.batch_id == batch.batch_id else { return }
        guard client.resolveSession() != nil else {
            daemonReachable = false
            return
        }
        isUndoing = true
        feedback = nil

        var succeeded = false
        do {
            let res = try await client.undoBatch(batch.batch_id)
            await refreshAll()
            if res.batch_id == batch.batch_id, res.status == "ROLLED_BACK",
               res.restored_count > 0, res.conflicts?.isEmpty != false {
                feedback = InlineFeedback(
                    tone: .safe,
                    title: "방금 정리한 내역을 되돌렸어요",
                    detail: "파일 \(res.restored_count)개를 원래 위치와 태그로 돌려놨어요.",
                    actionLabel: nil,
                    actionNextPath: nil
                )
                succeeded = true
            } else {
                feedback = InlineFeedback(
                    tone: .pending,
                    title: "되돌린 결과를 확인해 주세요",
                    detail: "모든 파일을 되돌렸는지 확인하지 못했어요.",
                    actionLabel: "정리 내역 보기",
                    actionNextPath: "/ledger?tab=history&batch_id=\(batch.batch_id)"
                )
            }
        } catch let err as LoopbackError {
            feedback = KoreanErrorEmpathy.format(err)
        } catch {
            feedback = KoreanErrorEmpathy.format(.unreachable(error.localizedDescription))
        }

        isUndoing = false
        confirmingUndoBatchId = nil
        if succeeded {
            onActionCompleted?()
        }
    }

    private static func capture<T: Sendable>(_ work: () async throws -> T) async -> Result<T, LoopbackError> {
        do {
            return .success(try await work())
        } catch let err as LoopbackError {
            return .failure(err)
        } catch {
            return .failure(.unreachable(error.localizedDescription))
        }
    }
}

// The store outlives the transient popover. Closing it invalidates a preview,
// while an in-flight run and its receipt survive until an explicit recheck.
extension MenuBarPopoverStore {
    private func discardCachePreview() {
        cacheGeneration += 1
        cacheToken = nil
        switch cachePhase {
        case .running, .done, .failed(_, true): break
        default: cachePhase = .idle
        }
    }

    public func focusCache(_ owner: CacheOwner) {
        // A notification must not dismiss an unresolved receipt.
        switch cachePhase {
        case .running, .failed(_, true):
            pendingCacheOwner = owner
            return
        case let .done(result) where (result.unrestored_files ?? 0) > 0 ||
            (result.unrestored_stores ?? 0) > 0 || (result.interrupted_stores ?? 0) > 0:
            pendingCacheOwner = owner
            return
        default: break
        }
        discardCachePreview()
        pendingCacheOwner = nil
        cacheOwner = owner
        cachePhase = .idle
    }

    public func previewCache(recheck: Bool = false) async {
        guard isPopoverVisible, daemonReachable, !isOrganizing, !isUndoing else { return }
        switch cachePhase {
        case .checking, .running: return
        case .idle: break
        default: guard recheck else { return }
        }
        if recheck, let owner = pendingCacheOwner {
            pendingCacheOwner = nil
            cacheOwner = owner
        }
        cacheGeneration += 1
        let generation = cacheGeneration
        cacheToken = nil
        cacheExclusions = []
        cachePhase = .checking
        do {
            let data = try await client.previewCache(owner: cacheOwner)
            guard generation == cacheGeneration else { return }
            if let owner = cacheOwner, !data.groups.allSatisfy({ $0.label.hasPrefix(owner.rawValue + " · ") }) {
                throw LoopbackError.decodeFailed
            }
            cacheExclusions = data.exclusions ?? []
            if data.groups.isEmpty && data.token == nil {
                cachePhase = .empty(partial: data.partial)
                return
            }
            guard let token = data.token, !token.isEmpty, !data.groups.isEmpty else {
                throw LoopbackError.decodeFailed
            }
            var bytes: Int64 = 0
            var count = 0
            for group in data.groups {
                guard group.count > 0, group.bytes > 0, group.count <= Int.max - count,
                      group.bytes <= Int64.max - bytes else { throw LoopbackError.decodeFailed }
                count += group.count
                bytes += group.bytes
            }
            cacheToken = token
            cachePhase = .ready(bytes: bytes, count: count, partial: data.partial)
        } catch LoopbackError.httpStatus(409), LoopbackError.api(409, _) {
            guard generation == cacheGeneration else { return }
            cachePhase = .failed("다른 정리 작업이 진행 중입니다.", unknown: false)
        } catch {
            guard generation == cacheGeneration else { return }
            cachePhase = .failed("캐시를 점검하지 못했습니다.", unknown: false)
        }
    }

    public func cleanCache() async {
        guard isPopoverVisible, daemonReachable, !isOrganizing, !isUndoing, !isScanning,
              case let .ready(bytes, count, _) = cachePhase, let token = cacheToken else { return }
        cacheToken = nil
        cachePhase = .running
        do {
            let receipt = try await client.cleanCache(token: token)
            guard (0...count).contains(receipt.deleted_count),
                  (0...bytes).contains(receipt.deleted_bytes),
                  (0...(count - receipt.deleted_count)).contains(receipt.skipped_count),
                  (receipt.unrestored_files ?? 0) == count - receipt.deleted_count - receipt.skipped_count,
                  (receipt.deleted_count == 0) == (receipt.deleted_bytes == 0)
            else { throw LoopbackError.decodeFailed }
            cachePhase = .done(receipt)
            if receipt.deleted_count > 0 { onActionCompleted?() }
        } catch LoopbackError.httpStatus(403), LoopbackError.api(403, _) {
            cachePhase = .failed("점검 결과가 만료됐습니다.", unknown: false)
        } catch LoopbackError.httpStatus(409), LoopbackError.api(409, _) {
            cachePhase = .failed("다른 정리 작업이 진행 중입니다.", unknown: false)
        } catch {
            cachePhase = .failed("정리 결과를 확인하지 못했습니다.", unknown: true)
        }
    }
}
