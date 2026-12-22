import AppKit
import Foundation
import MenuBarCore
@preconcurrency import UserNotifications

/// Only the signed app bundle owns notifications. The bare Swift executable and headless
/// smoke test still use the same authenticated loopback reads without contacting macOS.
@MainActor
final class StewardNotifier: NSObject, UNUserNotificationCenterDelegate {
    private static let intervals = [1, 3, 7, 14, 30]
    private let center: UNUserNotificationCenter
    private let client: any DahriDaemonClient
    private let ensureDaemonRunning: @MainActor () async -> Bool
    private let refreshStatus: () async -> StewardStatusDTO?
    private let onPermissionDenied: (Bool) -> Void
    private let openInsights: (String) -> Void
    private let openCache: (CacheOwner) -> Void
    private var exitChecks: [CacheOwner: Task<Void, Never>] = [:]
    private var task: Task<Void, Never>?
    private var requestingPermission = false
    private var submitted = Set<String>()
    private var pendingCacheAcks = Set<String>()
    private(set) var handledLaunchAction = false

    init?(
        client: any DahriDaemonClient,
        ensureDaemonRunning: @escaping @MainActor () async -> Bool,
        refreshStatus: @escaping () async -> StewardStatusDTO?,
        onPermissionDenied: @escaping (Bool) -> Void,
        openInsights: @escaping (String) -> Void,
        openCache: @escaping (CacheOwner) -> Void
    ) {
        guard isRunningInsideAppBundle else { return nil }
        self.client = client
        self.ensureDaemonRunning = ensureDaemonRunning
        self.refreshStatus = refreshStatus
        self.onPermissionDenied = onPermissionDenied
        self.openInsights = openInsights
        self.openCache = openCache
        self.center = .current()
        super.init()
        center.delegate = self
        center.setNotificationCategories(Self.categories())
    }

    private static func categories() -> Set<UNNotificationCategory> {
        func action(_ id: String, _ title: String, foreground: Bool = false) -> UNNotificationAction {
            UNNotificationAction(identifier: id, title: title, options: foreground ? [.foreground] : [])
        }
        func category(_ id: String, _ actions: [UNNotificationAction]) -> UNNotificationCategory {
            UNNotificationCategory(identifier: id, actions: actions, intentIdentifiers: [])
        }
        let snooze = action("ACTION_SNOOZE", "나중에")
        var categories: Set = [
            category("CACHE", [action("ACTION_CACHE", "캐시 확인", foreground: true)]),
            category("INSIGHT", [action("ACTION_INSPECT", "점검하기", foreground: true), snooze,
                                 action("ACTION_MUTE", "그만 알리기")]),
            category("ROUTINE_DUE", [action("ACTION_PREVIEW", "미리 보고 정리하기", foreground: true), snooze]),
            category("DIGEST", [action("ACTION_OPEN_INBOX", "알림 보기", foreground: true)]),
        ]
        for days in intervals {
            categories.insert(category("ROUTINE_OFFER_\(days)", [
                action("ACTION_ACCEPT", "\(days)일마다 알림 받기"), action("ACTION_DECLINE", "괜찮아요"),
            ]))
        }
        return categories
    }

    func start() {
        guard task == nil else { return }
        let workspace = NSWorkspace.shared.notificationCenter
        for name in [NSWorkspace.didTerminateApplicationNotification, NSWorkspace.didLaunchApplicationNotification] {
            workspace.addObserver(self, selector: #selector(applicationChanged(_:)), name: name, object: nil)
        }
        task = Task {
            while !Task.isCancelled {
                await poll()
                do { try await Task.sleep(for: .seconds(60)) } catch { return }
            }
        }
    }

    func popoverOpened() async {
        // Surface changes from System Settings without waiting for the next tick.
        _ = await authorization()
    }

    func stop() {
        NSWorkspace.shared.notificationCenter.removeObserver(self)
        for check in exitChecks.values { check.cancel() }
        exitChecks.removeAll()
        task?.cancel()
        task = nil
    }

    // Polling, login, menu opens and app exits can only read the system decision.
    private func authorization() async -> UNAuthorizationStatus {
        let status = await center.notificationSettings().authorizationStatus
        onPermissionDenied(status == .denied)
        return status
    }

    func notificationAccess(request: Bool) async throws -> String {
        if request, await authorization() == .notDetermined, !requestingPermission {
            requestingPermission = true
            defer { requestingPermission = false }
            _ = try await center.requestAuthorization(options: [.alert, .badge])
        }
        switch await authorization() {
        case .notDetermined: return "undecided"
        case .authorized, .provisional: return "allowed"
        default: return "denied"
        }
    }

    @objc private func applicationChanged(_ event: Notification) {
        guard let app = event.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication,
              let owner = CacheOwner.allCases.first(where: { $0.bundleID == app.bundleIdentifier }) else { return }
        exitChecks.removeValue(forKey: owner)?.cancel()
        guard event.name == NSWorkspace.didTerminateApplicationNotification else { return }
        // One task per app. Helpers and profile locks can outlive the main process.
        exitChecks[owner] = Task { [weak self] in
            var delay = 3
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(delay)) } catch { return }
                guard let self, !Task.isCancelled, self.isClosed(owner) else { return }
                if await self.checkAfterExit(owner) { return }
                delay = min(300, delay * 2)
            }
        }
    }

    private func isClosed(_ owner: CacheOwner) -> Bool {
        NSRunningApplication.runningApplications(withBundleIdentifier: owner.bundleID).isEmpty
    }

    private func checkAfterExit(_ owner: CacheOwner) async -> Bool {
        let permission = await authorization()
        let allowed = permission == .authorized || permission == .provisional
        guard !Task.isCancelled else { return true }
        do {
            let check = try await client.recheckCache(owner: owner, notify: allowed)
            if check.retry { return false }
            guard allowed, let id = check.delivery_id, check.bytes > 0,
                  !Task.isCancelled, isClosed(owner) else { return true }
            // A delivery may have reached Notification Center before the daemon
            // recorded it. Recover the same ID without presenting a second banner.
            let delivered = await center.deliveredNotifications()
            let pending = await center.pendingNotificationRequests()
            guard !Task.isCancelled, isClosed(owner) else { return true }
            if pendingCacheAcks.contains(id) || delivered.contains(where: { $0.request.identifier == id })
                || pending.contains(where: { $0.identifier == id }) {
                await acknowledgeCache(id)
                return true
            }
            let content = UNMutableNotificationContent()
            content.title = owner.rawValue
            content.body = "캐시 \(cacheSize(check.bytes))가 확인됐습니다."
            content.categoryIdentifier = "CACHE"
            content.userInfo = ["cacheOwner": owner.rawValue]
            try await center.add(UNNotificationRequest(identifier: id, content: content, trigger: nil))
            await acknowledgeCache(id)
        } catch LoopbackError.httpStatus(409), LoopbackError.api(409, _), LoopbackError.unreachable(_) {
            return false
        } catch { return true }
        return true
    }

    private func acknowledgeCache(_ id: String) async {
        pendingCacheAcks.insert(id)
        do {
            try await client.markNotificationDelivered(id)
        } catch LoopbackError.api(statusCode: 404, _), LoopbackError.httpStatus(404) {
            // The reservation expired. A later scan may issue a new one.
        } catch { return }
        pendingCacheAcks.remove(id)
    }

    private func poll() async {
        for id in pendingCacheAcks { await acknowledgeCache(id) }
        guard let status = await refreshStatus(), status.enabled else { return }
        let permission = await authorization()
        guard permission == .authorized || permission == .provisional, !Task.isCancelled,
              let pending = try? await client.fetchPendingNotifications()
        else { return }

        submitted.formIntersection(pending.map(\.id))
        guard !pending.isEmpty else { return }
        // A process may exit between posting to Notification Center and acknowledging.
        // The persisted delivery ID identifies the same banner across retries and launches.
        let delivered = await center.deliveredNotifications()
        let outstanding = await center.pendingNotificationRequests()
        let known = Set(delivered.map(\.request.identifier)).union(outstanding.map(\.identifier))
        for item in pending {
            guard !Task.isCancelled else { return }
            do {
                if !submitted.contains(item.id) && !known.contains(item.id) {
                    try await present(item)
                    submitted.insert(item.id)
                }
                try await client.markNotificationDelivered(item.id)
            } catch LoopbackError.api(statusCode: 404, _), LoopbackError.httpStatus(404) {
                // An action in Control Center invalidated the delivery while we posted it.
                center.removePendingNotificationRequests(withIdentifiers: [item.id])
                center.removeDeliveredNotifications(withIdentifiers: [item.id])
                submitted.remove(item.id)
            } catch {
                // The daemon still owns this pending row. Retry on the next tick.
                return
            }
        }
    }

    private func present(_ item: StewardDeliveryDTO) async throws {
        let content = UNMutableNotificationContent()
        content.title = item.title_ko
        content.body = item.body_ko
        var info: [String: Any] = {
            var dict: [String: Any] = [:]
            if let id = item.insight_id { dict["insightID"] = id }
            if let topic = item.personal_topic { dict["personalTopic"] = topic }
            dict["category"] = item.category
            return dict
        }()
        if item.is_synthetic {
            content.subtitle = "데모 데이터"
            // Reuse the inbox-only category so demos cannot change real routines or preferences.
            content.categoryIdentifier = "DIGEST"
        } else if item.category == "ROUTINE_OFFER", let days = item.interval_days, Self.intervals.contains(days) {
            content.categoryIdentifier = "ROUTINE_OFFER_\(days)"
            info["intervalDays"] = days
        } else {
            content.categoryIdentifier = item.category == "ROUTINE_OFFER" ? "INSIGHT" : item.category
        }
        content.userInfo = info
        try await center.add(UNNotificationRequest(identifier: item.id, content: content, trigger: nil))
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        [.banner, .list]
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse
    ) async {
        let info = response.notification.request.content.userInfo
        if let name = info["cacheOwner"] as? String, let owner = CacheOwner(rawValue: name) {
            if response.actionIdentifier == UNNotificationDefaultActionIdentifier || response.actionIdentifier == "ACTION_CACHE" {
                await inspectCache(owner)
            }
            return
        }
        await respond(
            to: response.actionIdentifier,
            insightID: info["insightID"] as? String,
            days: info["intervalDays"] as? Int,
            personalTopic: info["personalTopic"] as? String,
            category: info["category"] as? String
        )
    }

    private func inspectCache(_ owner: CacheOwner) async {
        handledLaunchAction = true
        _ = await ensureDaemonRunning()
        openCache(owner)
    }

    private func respond(
        to actionID: String,
        insightID: String?,
        days: Int?,
        personalTopic: String? = nil,
        category: String? = nil
    ) async {
        handledLaunchAction = true
        guard actionID != UNNotificationDismissActionIdentifier else { return }
        guard insightID.map(ConversationSnapshot.validIdentifier) ?? true else { return }
        let fallbackPath = insightID.map { "/insights?id=\($0)" } ?? "/insights"
        let action: StewardNotificationAction
        switch actionID {
        case UNNotificationDefaultActionIdentifier, "ACTION_INSPECT", "ACTION_PREVIEW", "ACTION_OPEN_INBOX":
            if personalTopic == "app_remnants" || category == "APP_REMNANTS" {
                openInsights("/storage?tab=apps")
                return
            }
            if let insightID,
               let insight = try? await client.fetchInsight(insightID),
               insight.isAppRemnants {
                openInsights("/storage?tab=apps")
                return
            }
            openInsights(fallbackPath)
            return
        case "ACTION_ACCEPT":
            guard let days, Self.intervals.contains(days) else { return }
            action = StewardNotificationAction(action: "accept_routine", interval_days: days)
        case "ACTION_DECLINE": action = StewardNotificationAction(action: "decline_routine", interval_days: nil)
        case "ACTION_MUTE": action = StewardNotificationAction(action: "mute_subject", interval_days: nil)
        case "ACTION_SNOOZE": action = StewardNotificationAction(action: "snooze", interval_days: nil)
        default: return
        }
        guard let insightID else { return }
        do {
            // A notification action can cold-launch Dahri before the daemon is ready.
            guard await ensureDaemonRunning() else { throw LoopbackError.unreachable("daemon") }
            _ = try await client.performNotificationAction(action, insightId: insightID)
        } catch {
            openInsights(fallbackPath)
        }
        _ = await refreshStatus()
    }
}
