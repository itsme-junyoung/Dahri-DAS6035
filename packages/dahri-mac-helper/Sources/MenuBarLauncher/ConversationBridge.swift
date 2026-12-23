import AppKit
import Foundation
import MenuBarCore
import WebKit

/// Only the bootstrapped app web view can exchange state or request Mac permissions.
/// Incoming operations cannot call the daemon, navigate, or perform file actions.
@MainActor
final class ConversationBridge: NSObject, WKScriptMessageHandlerWithReply {
    static let name = "dahriConversation"
    private static let routes: Set<String> = ["/", "/inbox", "/traces", "/ledger", "/storage", "/insights"]
    private static let parameters: Set<String> = ["plan_id", "plan", "batch_id", "batch", "tab", "subtab", "dev", "logs", "setup", "id"]

    private let client: any DahriDaemonClient
    private let session: ConversationSession
    weak var webView: WKWebView?
    var notificationAccess: ((Bool) async throws -> String)?
    var finishWelcome: (() -> Void)?
    var openDiskSettings: (() -> Bool)?
    var onOrganizingChange: ((Bool) -> Void)?
    var onModelStage: ((MenuBarPopoverStore.ModelStage) -> Void)?
    private var modelRevision = 0
    private var activityRevision = 0
    private var ready = false
    private var document = 0
    private var navigation = 0
    private var pendingPath: String?

    init(client: any DahriDaemonClient, session: ConversationSession) {
        self.client = client
        self.session = session
        super.init()
        session.onNativeChange = { [weak self] in
            guard let self, self.ready else { return }
            let version = self.session.state.version
            Task { await self.publish(version: version) }
        }
    }

    static func allowedRoute(_ path: String) -> Bool {
        guard path.hasPrefix("/"), !path.contains("//"), !path.contains("\\"),
              let parts = URLComponents(string: path), parts.scheme == nil, parts.host == nil,
              parts.fragment == nil, routes.contains(parts.path) else { return false }
        return (parts.queryItems ?? []).allSatisfy {
            parameters.contains($0.name) && ConversationSnapshot.validIdentifier($0.value ?? "")
        }
    }

    static func matches(_ url: URL, host: String, port: Int) -> Bool {
        ["127.0.0.1", "localhost"].contains(host) && url.scheme == "http" && url.host == host &&
            url.port == port && url.user == nil && url.password == nil
    }

    func allowsNavigation(_ url: URL) -> Bool {
        guard let current = client.resolveSession(),
              Self.matches(url, host: current.host, port: current.port) else { return false }
        return url.path == "/api/v1/auth/bootstrap" || Self.routes.contains(url.path)
    }

    private func authenticatedOrigin() async -> String? {
        guard let webView else { return nil }
        let generation = document
        let cookies = await webView.configuration.websiteDataStore.httpCookieStore.allCookies()
        guard generation == document, let url = webView.url, Self.routes.contains(url.path),
              let current = client.resolveSession(), Self.matches(url, host: current.host, port: current.port),
              cookies.contains(where: {
                  $0.name == "dahri_session" && $0.isHTTPOnly && $0.domain == current.host &&
                      $0.path == "/" && $0.value == current.token
              }) else { return nil }
        return "http://\(current.host):\(current.port)"
    }

    func resetDocument(keepPending: Bool = false) {
        ready = false
        onOrganizingChange?(false)
        if !keepPending { pendingPath = nil }
        document += 1
    }

    func userContentController(
        _ userContentController: WKUserContentController, didReceive message: WKScriptMessage,
        replyHandler: @escaping @MainActor (Any?, String?) -> Void
    ) {
        let origin = message.frameInfo.securityOrigin
        guard message.name == Self.name, message.frameInfo.isMainFrame,
              let view = message.webView, view === webView,
              let body = message.body as? [String: Any], let op = body["op"] as? String else {
            replyHandler(nil, "허용되지 않은 요청이에요.")
            return
        }
        // Cookie checks can finish out of order. A late start must never
        // restart the icon after the matching stop or a document change.
        if op == "organizing" { activityRevision += 1 }
        if op == "modelStage" { modelRevision += 1 }
        let currentModelRevision = modelRevision
        let revision = activityRevision
        let generation = document
        Task {
            guard generation == document, let expected = await authenticatedOrigin(),
                  expected == "\(origin.protocol)://\(origin.host):\(origin.port)" else {
                if op == "organizing", generation == document, revision == activityRevision {
                    onOrganizingChange?(false)
                }
                replyHandler(nil, "따리에 다시 연결해 주세요.")
                return
            }
            do {
                switch op {
                case "ready":
                    ready = true
                    replyHandler(try session.state.object(), nil)
                    if pendingPath != nil { await publish() }
                case "notificationStatus", "requestNotifications":
                    let request = op == "requestNotifications"
                    guard let notificationAccess, !request || view.window?.isKeyWindow == true else {
                        throw LoopbackError.decodeFailed
                    }
                    replyHandler(try await notificationAccess(request), nil)
                case "finishWelcome":
                    guard view.window?.isKeyWindow == true, let finishWelcome else {
                        throw LoopbackError.decodeFailed
                    }
                    finishWelcome()
                    replyHandler(true, nil)
                case "openDiskSettings":
                    guard view.window?.isKeyWindow == true, let openDiskSettings else {
                        throw LoopbackError.decodeFailed
                    }
                    replyHandler(openDiskSettings(), nil)
                case "openNotificationSettings":
                    guard view.window?.isKeyWindow == true,
                          let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") else {
                        throw LoopbackError.decodeFailed
                    }
                    replyHandler(NSWorkspace.shared.open(url), nil)
                case "modelStage" where ready:
                    guard let raw = body["stage"] as? String,
                          let stage = MenuBarPopoverStore.ModelStage(rawValue: raw) else { throw LoopbackError.decodeFailed }
                    if currentModelRevision == modelRevision { onModelStage?(stage) }
                    replyHandler(true, nil)
                case "organizing" where ready:
                    guard let active = body["active"] as? Bool else { throw LoopbackError.decodeFailed }
                    if revision == activityRevision { onOrganizingChange?(active) }
                    replyHandler(true, nil)
                case "save" where ready:
                    guard let raw = body["state"] as? [String: Any], JSONSerialization.isValidJSONObject(raw) else {
                        throw LoopbackError.decodeFailed
                    }
                    let data = try JSONSerialization.data(withJSONObject: raw)
                    let incoming = try JSONDecoder().decode(ConversationSnapshot.self, from: data)
                    replyHandler(try session.saveFromWindow(incoming), nil)
                default:
                    replyHandler(nil, "지원하지 않는 요청이에요.")
                }
            } catch {
                replyHandler(nil, "대화 상태를 확인해 주세요.")
            }
        }
    }

    /// A second click while the page starts replaces the pending destination. Do
    /// not load a second nonce URL or lose browser state during SPA navigation.
    func reuse(path: String) async -> Bool {
        navigation += 1
        let generation = navigation
        guard Self.allowedRoute(path), let webView, let url = webView.url, allowsNavigation(url) else { return false }
        if !ready && webView.isLoading {
            pendingPath = path
            return true
        }
        guard ready, let origin = await authenticatedOrigin() else { return false }
        guard generation == navigation else { return false }
        pendingPath = path
        return await dispatch(origin: origin)
    }

    // Re-read from the daemon even if WebKit has not regained focus yet.
    func refreshTrashAccess() async {
        guard ready, let origin = await authenticatedOrigin(), let webView else { return }
        _ = try? await webView.callAsyncJavaScript("""
            if (location.origin === origin) window.dispatchEvent(new Event("dahri-trash-access"));
            """, arguments: ["origin": origin], in: nil, contentWorld: .page)
    }

    private func publish(version: Int? = nil) async {
        guard ready, let origin = await authenticatedOrigin(),
              version == nil || version == session.state.version else { return }
        _ = await dispatch(origin: origin)
    }

    private func dispatch(origin: String) async -> Bool {
        guard let webView, ready, let snapshot = try? session.state.object() else { return false }
        let path = pendingPath ?? ""
        pendingPath = nil
        // Values are structured WebKit arguments. Never interpolate a draft into script source.
        let result = try? await webView.callAsyncJavaScript("""
            if (location.origin !== origin) return false;
            if (path) {
                if (location.pathname + location.search !== path) history.pushState({}, "", path);
                window.dispatchEvent(new PopStateEvent("popstate"));
            }
            window.dispatchEvent(new CustomEvent("dahri-session", { detail: snapshot }));
            return true;
            """, arguments: ["origin": origin, "path": path, "snapshot": snapshot], in: nil, contentWorld: .page)
        return result as? Bool == true
    }
}
