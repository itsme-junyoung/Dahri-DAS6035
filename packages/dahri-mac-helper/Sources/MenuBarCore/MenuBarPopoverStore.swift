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

// MARK: - Popover State Store (Refresh on Open Only — Zero Polling Timers)

@MainActor
@Observable
public final class MenuBarPopoverStore {
    public var isPopoverVisible: Bool = false
    public var daemonReachable: Bool = false {
        didSet {
            if !daemonReachable {
                statusGeneration += 1
                stewardStatus = nil
            }
        }
    }
    public var isRefreshing: Bool = false
    public var isReconnecting: Bool = false
    public var isScanning: Bool = false { didSet { notifyMascotIfChanged() } }
    public var isSwitchingProfile: Bool = false
    public var pendingProfileId: String?
    public var windowOrganizing = false { didSet { notifyMascotIfChanged() } }
    public var isOrganizing: Bool { windowOrganizing || approvingPlanId != nil }
    public var approvingPlanId: String? = nil { didSet { notifyMascotIfChanged() } }
    public var confirmingUndoBatchId: String? = nil
    public var isUndoing: Bool = false { didSet { notifyMascotIfChanged() } }

    public var health: HealthDTO? = nil
    public var profiles: [ProfileItemDTO] = []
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

    public var activeProfileItem: ProfileItemDTO? {
        profiles.first(where: { $0.profile_id == activeProfileId })
    }

    public func isEngineReachable(forBackend backend: String?, profileId: String) -> Bool {
        let resolvedBackend = backend ?? (profileId == "workstation-qwen38-q4" ? "openai_compat_local" : "ollama_local")
        if resolvedBackend == "openai_compat_local" {
            return health?.omlx_ok == true
        }
        return health?.ollama_ok == true
    }

    public var isActiveEngineReachable: Bool {
        activeProfileItem?.reachable ?? isEngineReachable(forBackend: activeProfileItem?.backend, profileId: activeProfileId)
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
        pendingProfileId = nil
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
                isRefreshing = false
            }
        }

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
            quick.session.observeProfile("\(activeProfileId)|\(activeModelName)")
            if let chatReady = healthResp.chat_model_ready {
                isChatModelMissing = !chatReady
            } else {
                isChatModelMissing = (healthResp.status == "degraded")
            }
            missingModels = healthResp.missing_models ?? []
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

        async let profilesResult: Result<ProfilesResponseDTO, LoopbackError> = Self.capture {
            try await client.fetchProfiles()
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
        let (pRes, iRes, lRes, freshTimeline, _, freshMaintenance, freshQuarantine, _) = await (
            profilesResult, inboxResult, ledgerResult, timeline, status, maintenance, quarantine, insights
        )
        guard gen == refreshGeneration else { return }

        maintenanceSummary = freshMaintenance
        quarantineStatus = freshQuarantine

        var firstError: LoopbackError? = nil

        switch pRes {
        case let .success(prof):
            profiles = prof.profiles
            activeProfileId = prof.active_profile
            if let spec = prof.active_spec {
                activeModelName = spec.chat_model
            }
        case let .failure(err):
            firstError = firstError ?? err
        }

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

    public func selectProfile(_ profileId: String) async {
        guard !isSwitchingProfile, health?.selection_source != "environment" else { return }
        pendingProfileId = nil
        guard client.resolveSession() != nil else {
            daemonReachable = false
            return
        }
        isSwitchingProfile = true
        feedback = nil

        do {
            let res = try await client.selectProfile(profileId)
            activeProfileId = res.active_spec.profile_id
            activeModelName = res.active_spec.chat_model
            quick.session.observeProfile("\(activeProfileId)|\(activeModelName)")
            await refreshAll()
            feedback = InlineFeedback(
                tone: .safe,
                title: "AI 설정을 저장했어요",
                detail: res.active_spec.chat_model,
                actionLabel: nil,
                actionNextPath: nil
            )
        } catch let err as LoopbackError {
            feedback = KoreanErrorEmpathy.format(err)
        } catch {
            feedback = KoreanErrorEmpathy.format(.unreachable(error.localizedDescription))
        }

        isSwitchingProfile = false
    }

    public func approveInboxItem(_ item: InboxItemDTO) async {
        guard item.canOneClickApprove, approvingPlanId == nil, !isUndoing, !isRefreshing,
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
        guard !isUndoing, !isRefreshing, approvingPlanId == nil, confirmingUndoBatchId == batch.batch_id,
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
