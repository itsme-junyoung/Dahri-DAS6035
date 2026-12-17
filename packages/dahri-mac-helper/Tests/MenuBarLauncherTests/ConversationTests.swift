import Foundation
import Network
import Synchronization
import Testing
import WebKit
@testable import MenuBarCore
@testable import MenuBarLauncher

@MainActor
struct ConversationTests {
    @Test func statusBarPresentation() {
        for (inbox, unread, label) in [(0, 0, ""), (2, 0, ""), (0, 1, "1"), (3, 2, "2"), (1, 99, "99"), (0, 123, "99+")] {
            let result = StatusBarPresentation.make(inboxCount: inbox, newsCount: unread)
            #expect(result.title == label)
            #expect(result.badgeLabel == (label.isEmpty ? nil : label))
            #expect(result.toolTip.contains("읽지 않은 알림 \(unread)건"))
            #expect(result.accessibilityLabel == result.toolTip)
            if inbox > 0 { #expect(result.toolTip.contains("정리 제안 \(inbox)건")) }
        }
    }

    @Test func statusBarClearsOnFailureAndDisconnect() async {
        let client = FakeDaemonClient()
        let store = MenuBarPopoverStore(client: client, logsDirectory: FileManager.default.temporaryDirectory)
        let unread = StewardStatusDTO(enabled: true, unread_insight_count: 7, notifications_sent_today: 0, daily_notification_cap: 5)
        client.update { $0.stewardStatusResult = .success(unread) }
        await store.refreshAll()
        #expect(store.statusPresentation.badgeLabel == "7")
        client.update { $0.stewardStatusResult = .failure(.decodeFailed) }
        await store.refreshStewardStatus()
        #expect(store.statusPresentation.badgeLabel == nil)
        #expect(store.statusPresentation.toolTip.contains("확인 불가"))
        client.update { $0.stewardStatusResult = .success(unread) }
        await store.refreshStewardStatus()
        store.daemonReachable = false
        #expect(store.statusPresentation.badgeLabel == nil)
    }

    @Test func statusBarIgnoresAnOlderPollAndRechecksLostSnooze() async throws {
        let client = FakeDaemonClient {
            $0.statusDelay = .milliseconds(100)
            $0.stewardStatusResult = .success(.init(enabled: true, unread_insight_count: 5,
                                                     notifications_sent_today: 1, daily_notification_cap: 3))
        }
        let store = MenuBarPopoverStore(client: client, logsDirectory: FileManager.default.temporaryDirectory)
        async let earlier = store.refreshStewardStatus()
        while client.snapshot().statusCalls == 0 { await Task.yield() }
        client.update {
            $0.statusDelay = nil
            $0.stewardStatusResult = .success(.init(enabled: true, unread_insight_count: 1,
                                                     notifications_sent_today: 1, daily_notification_cap: 3))
            $0.insightsResult = .success([.init(id: "s", title_ko: "", body_ko: "", is_synthetic: false,
                                                kind: "personal_suggestion", severity: "info", status: "new",
                                                payload: .init(personal_topic: "screenshots_pending", item_count: 1, item_keys: ["a"]))])
        }
        await store.refreshAll()
        _ = await earlier
        #expect(store.statusPresentation.badgeLabel == "1")
        let item = try #require(store.quick.insight)
        #expect(!store.quick.hasConversation)
        store.quick.edit("초안 보존")
        #expect(store.quick.hasConversation)
        client.update {
            $0.actionError = .unreachable("timeout")
            $0.stewardStatusResult = .failure(.decodeFailed)
        }
        await store.quick.changeSnooze(item)
        #expect(store.statusPresentation.badgeLabel == nil)
        #expect(store.quick.thread.draft == "초안 보존")
    }

    @Test func currentSuggestionAndWarnings() {
        func item(_ id: String, _ severity: String = "info", status: String = "new") -> StewardInsightDTO {
            .init(id: id, title_ko: "", body_ko: "", is_synthetic: false,
                  kind: "personal_suggestion", severity: severity, status: status,
                  payload: .init(personal_topic: "screenshots_pending", item_count: 1, item_keys: ["a"]))
        }
        let active = [item("new")]
        #expect(StewardInsightDTO.preferred(active: active, pinned: item("current"))?.id == "current")
        #expect(StewardInsightDTO.preferred(active: active, pinned: item("deferred", status: "snoozed"))?.snoozed == true)
        #expect(StewardInsightDTO.preferred(active: active, pinned: item("done", status: "acted"))?.id == "new")
        #expect(StewardInsightDTO.preferred(active: active + [item("disk", "urgent")], pinned: item("current"))?.id == "disk")
    }

    @Test func timestampedConversationLimits() throws {
        let legacy = Data(#"{"role":"user","text":"이전 질문"}"#.utf8)
        let message = try JSONDecoder().decode(ConversationMessage.self, from: legacy)
        #expect(message.sentAt == nil)

        let session = ConversationSession()
        for index in 0..<16 {
            session.update(.init(id: "chat:\(index)", title: "대화"))
        }
        var thread = ConversationThread(id: "chat:latest", title: "새 대화")
        for index in 0...12 {
            thread.append(question: "질문 \(index)", answer: .init(role: .assistant, text: "답변"))
        }
        session.update(thread)
        #expect(session.state.isValid)
        #expect(session.state.threads.count == 16)
        #expect(thread.messages.count == 24)
        #expect(thread.messages.first?.text == "질문 1")
        let sentAt = try #require(thread.messages.last?.sentAt)
        _ = try Date.ISO8601FormatStyle(includingFractionalSeconds: true).parse(sentAt)
        #expect(thread.messages.dropLast().last?.sentAt == sentAt)
    }

    private func loopback(_ reply: @escaping @Sendable () -> String) throws -> NWListener {
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: .any)
        let server = try NWListener(using: parameters)
        server.newConnectionHandler = { connection in
            connection.start(queue: .main)
            connection.receive(minimumIncompleteLength: 1, maximumLength: 4096) { _, _, _, _ in
                let response = "HTTP/1.1 200 OK\r\nConnection: close\r\n" + reply()
                connection.send(content: Data(response.utf8), completion: .contentProcessed { _ in connection.cancel() })
            }
        }
        server.start(queue: .main)
        return server
    }

    private func runtime(for server: NWListener, in local: URL) async throws -> LoopbackDaemonClient {
        try FileManager.default.createDirectory(at: local.appendingPathComponent("run"), withIntermediateDirectories: true)
        for _ in 0..<100 where server.port?.rawValue ?? 0 == 0 { try await Task.sleep(for: .milliseconds(20)) }
        let port = try #require(server.port?.rawValue)
        try #require(port > 0)
        let auth = local.appendingPathComponent("run/session.json")
        try Data(#"{"token":"test","host":"127.0.0.1","port":\#(port)}"#.utf8).write(to: auth)
        return LoopbackDaemonClient(dataDir: local)
    }

    @Test func unavailablePreservesReviewUntilManualRetry() async throws {
        let client = FakeDaemonClient { st in
            st.askResults = [
                .success(ConversationReply(kind: .unavailable, text: "자료를 확인할 수 없습니다. 다시 시도해 주세요.")),
                .success(ConversationReply(kind: .reply, text: "수업 사진입니다.")),
            ]
        }
        let quick = QuickConversation(client: client)
        quick.session.observeProfile("first")
        var sample = ConversationThread(id: "insight:photos", insightId: "photos", title: "사진",
                                        displayedKeys: ["a", "b"], selectedKeys: ["a"], keepOriginalName: true,
                                        destination: "courses", review: true)
        sample.append(question: "첫 장만", answer: .init(role: .assistant, text: "첫 장을 골랐습니다."))
        sample.draft = " 선택한 사진 설명해 줘 "
        quick.session.update(sample)
        let original = quick.session.state
        quick.send()
        quick.send()
        #expect(quick.waiting)
        for _ in 0..<100 where quick.waiting { try await Task.sleep(for: .milliseconds(20)) }
        #expect(!quick.waiting)
        #expect(quick.errorText == "자료를 확인할 수 없습니다. 다시 시도해 주세요.")
        #expect(quick.session.state == original)
        #expect(client.snapshot().askCalls == 1)

        quick.send()
        for _ in 0..<100 where quick.waiting { try await Task.sleep(for: .milliseconds(20)) }
        #expect(!quick.waiting)
        #expect(quick.errorText == nil)
        #expect(quick.thread.draft.isEmpty)
        #expect(quick.thread.messages.map(\.text) == ["첫 장만", "첫 장을 골랐습니다.", "선택한 사진 설명해 줘", "수업 사진입니다."])
        #expect(client.snapshot().askCalls == 2)
        quick.edit("후속 질문")
        quick.send()
        quick.session.observeProfile("second")
        #expect(!quick.waiting)
        #expect(quick.session.state.threads.isEmpty)
    }

    @Test(.enabled(if: ProcessInfo.processInfo.environment["CI"] == nil, "Requires macOS WindowServer / WKWebView runtime"))
    func isolatedWebKitHandoff() async throws {
        // One loopback page with the same HttpOnly session contract. No installed
        // daemon, app window, real browser storage, or user data is involved.
        let local = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: local) }
        let server = try loopback {
            "Content-Type: text/html\r\nSet-Cookie: dahri_session=test; HttpOnly; SameSite=Strict; Path=/\r\n\r\n<title>Test</title>"
        }
        defer { server.cancel() }
        let client = try await runtime(for: server, in: local)
        let auth = local.appendingPathComponent("run/session.json")
        let port = try #require(client.resolveSession()?.port)
        let quick = QuickConversation(client: client)
        let bridge = ConversationBridge(client: client, session: quick.session)
        var activity: [Bool] = []
        bridge.onOrganizingChange = { activity.append($0) }
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.addScriptMessageHandler(bridge, contentWorld: .page, name: ConversationBridge.name)
        let view = WKWebView(frame: .zero, configuration: config)
        bridge.webView = view
        let url = try #require(URL(string: "http://127.0.0.1:\(port)/"))
        #expect(bridge.allowsNavigation(url))
        #expect(!bridge.allowsNavigation(URL(string: "http://127.0.0.1:\(port == 80 ? 81 : 80)/")!))
        #expect(!bridge.allowsNavigation(URL(string: "https://127.0.0.1:\(port)/")!))
        #expect(!bridge.allowsNavigation(URL(string: "http://localhost:\(port)/")!))

        quick.session.observeProfile("first")
        var sample = ConversationThread(id: "insight:sample", insightId: "sample", title: "사진",
                                        selectedKeys: ["a", "b", "c", "d"], review: true)
        sample.append(question: "최근 두 장은 빼 줘",
                      answer: .init(role: .assistant, text: "네 장을 골랐습니다.", sentAt: "2026-12-13T14:59:59.000Z"))
        quick.session.update(sample)
        quick.edit("왜 이 폴더야?")
        view.load(URLRequest(url: url))
        for _ in 0..<300 where view.isLoading || view.url == nil { try await Task.sleep(for: .milliseconds(20)) }
        #expect(view.url == url)
        let cookies = await view.configuration.websiteDataStore.httpCookieStore.allCookies()
        let cookie = try #require(cookies.first { $0.name == "dahri_session" })
        #expect(cookie.domain == "127.0.0.1")
        #expect(cookie.path == "/")
        #expect(cookie.isHTTPOnly)
        #expect(cookie.value == "test")
        let saved = try await view.callAsyncJavaScript("""
            const bridge = window.webkit.messageHandlers.dahriConversation;
            const first = await bridge.postMessage({op:'ready'});
            await bridge.postMessage({op:'organizing', active:true});
            await bridge.postMessage({op:'organizing', active:false});
            const chat = first.threads[0];
            if (!chat.review || chat.draft !== '왜 이 폴더야?' || chat.messages.length !== 2 ||
                chat.selectedKeys.length !== 4 || chat.messages[1].sentAt !== '2026-12-13T14:59:59.000Z') return false;
            chat.messages[0].sentAt = '2026-12-13T14:59:58.000Z';
            chat.destination = 'documents';
            chat.displayedKeys = ['z', 'a', 'b', 'c', 'd'];
            chat.keepOriginalName = true;
            chat.selectedKeys = [];
            const current = await bridge.postMessage({op:'save', state:first});
            chat.draft = 'stale';
            const stale = await bridge.postMessage({op:'save', state:first});
            window.addEventListener('dahri-session', event => { window.received = event.detail; });
            return stale.conflict && stale.version === current.version && stale.threads[0].draft !== 'stale';
            """, arguments: [:], in: nil, contentWorld: .page)
        #expect(saved as? Bool == true)
        #expect(activity == [true, false])
        #expect(quick.thread.destination == "documents")
        #expect(quick.thread.selectedKeys == [])
        #expect(quick.thread.messages.first?.sentAt == "2026-12-13T14:59:58.000Z")
        #expect(quick.thread.messages.last?.sentAt == "2026-12-13T14:59:59.000Z")
        quick.continueInWindow()
        #expect(await bridge.reuse(path: "/ledger?tab=history"))
        let continued = try await view.evaluateJavaScript("""
            location.pathname === '/ledger' && location.search === '?tab=history' &&
            received.threads[0].draft === '왜 이 폴더야?' && !received.threads[0].review &&
            received.threads[0].displayedKeys?.join(',') === 'z,a,b,c,d' && received.threads[0].keepOriginalName &&
            received.threads[0].destination === 'documents' && received.threads[0].messages.length === 2
            """)
        #expect(continued as? Bool == true)
        var completed = quick.thread
        completed.batchId = "B-sample"
        completed.resultText = "4장을 옮겼습니다."
        #expect(completed.resultPrompt == "사진 정리 결과 확인")
        completed.append(question: "자료 찾아 줘", answer: .init(role: .assistant, text: "검색 결과"))
        #expect(completed.resultPrompt == nil)
        #expect(completed.batchId == "B-sample")
        quick.session.observeProfile("second")
        #expect(quick.session.state.threads.isEmpty)
        try Data(#"{"token":"rotated","host":"127.0.0.1","port":\#(port)}"#.utf8).write(to: auth)
        #expect(await !bridge.reuse(path: "/"))
        let denied = try await view.callAsyncJavaScript("""
            try { await window.webkit.messageHandlers.dahriConversation.postMessage({op:'ready'}); }
            catch { return true; }
            return false;
            """, arguments: [:], in: nil, contentWorld: .page)
        #expect(denied as? Bool == true)
        bridge.resetDocument()
        #expect(activity == [true, false, false])
    }

    @Test func careProposalMenuBarHandoffWithoutQuickApprove() async throws {
        // Legacy reading without space_intent decodes cleanly
        let legacyReading = Data(#"{"id":"r0","metric":"storage","measured_at":"2026-12-14T09:00:00Z","next_step":"detail","proposal_id":"proj-1"}"#.utf8)
        let decodedLegacy = try JSONDecoder().decode(ConversationReading.self, from: legacyReading)
        #expect(decodedLegacy.space_intent == nil)
        #expect(decodedLegacy.proposal_id == "proj-1")

        let local = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: local) }
        let capturedRequests = Mutex<[String]>([])
        let replyIndex = Mutex(0)
        let server = try NWListener(using: {
            let params = NWParameters.tcp
            params.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: .any)
            return params
        }())
        server.newConnectionHandler = { connection in
            connection.start(queue: .main)
            @Sendable func readMore(_ accumulated: Data) {
                connection.receive(minimumIncompleteLength: 1, maximumLength: 8192) { data, _, isComplete, _ in
                    var buffer = accumulated
                    if let data { buffer.append(data) }
                    let raw = String(data: buffer, encoding: .utf8) ?? ""
                    let ready: Bool
                    if let headerEnd = raw.range(of: "\r\n\r\n") {
                        let headers = String(raw[..<headerEnd.lowerBound])
                        let bodyBytes = raw[headerEnd.upperBound...].utf8.count
                        let expected = headers.split(separator: "\r\n")
                            .first { $0.lowercased().hasPrefix("content-length:") }
                            .flatMap { Int($0.split(separator: ":").last?.trimmingCharacters(in: .whitespaces) ?? "") } ?? 0
                        ready = bodyBytes >= expected || isComplete
                    } else {
                        ready = isComplete
                    }
                    if !ready {
                        readMore(buffer)
                        return
                    }
                    capturedRequests.withLock { $0.append(raw) }
                    let idx = replyIndex.withLock { $0 += 1; return $0 }
                    let body: String
                    if idx == 1 {
                        body = #"{"kind":"reply","text":"Alpha의 빌드 캐시 2개가 있습니다.","hits":[],"follow_up":"storage","reading":{"id":"r1","metric":"storage","measured_at":"2026-12-14T09:00:00Z","next_step":"detail","proposal_id":"proj-alpha","space_intent":true}}"#
                    } else {
                        body = #"{"kind":"reply","text":"메인 창에서 확인한 뒤 버튼을 눌러 주세요.","hits":[],"proposal_id":"proj-alpha"}"#
                    }
                    let response = "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/json\r\n\r\n" + body
                    connection.send(content: Data(response.utf8), completion: .contentProcessed { _ in connection.cancel() })
                }
            }
            readMore(Data())
        }
        server.start(queue: .main)
        defer { server.cancel() }

        let quick = QuickConversation(client: try await runtime(for: server, in: local))
        var openedRoutes: [String] = []
        quick.open = { openedRoutes.append($0) }

        quick.send("저장 공간 확인")
        for _ in 0..<100 where quick.waiting { try await Task.sleep(for: .milliseconds(20)) }
        #expect(quick.thread.careItemId == "proj-alpha")
        #expect(quick.thread.careDetailOpen == nil)
        #expect(quick.thread.messages.last?.reading?.space_intent == true)
        #expect(openedRoutes.isEmpty)

        // Clicking "자세히 보기" hands off exact careItemId + careDetailOpen = true to main window
        quick.openCareProposal("proj-alpha")
        #expect(openedRoutes == ["/"])
        #expect(quick.thread.careItemId == "proj-alpha")
        #expect(quick.thread.careDetailOpen == true)
        #expect(quick.session.state.isValid)
        let serialized = try quick.session.state.object()
        let threads = try #require(serialized["threads"] as? [[String: Any]])
        #expect(threads.first?["careItemId"] as? String == "proj-alpha")
        #expect(threads.first?["careDetailOpen"] as? Bool == true)

        // Natural-language approval in menu bar hands off proposal_id to main window without calling /decide
        quick.send("응 해 줘")
        for _ in 0..<100 where quick.waiting { try await Task.sleep(for: .milliseconds(20)) }
        #expect(openedRoutes == ["/", "/"])
        #expect(quick.thread.careItemId == "proj-alpha")
        #expect(quick.thread.careDetailOpen == true)

        let requests = capturedRequests.withLock { $0 }
        #expect(requests.count == 2)
        #expect(requests[1].contains(#""care_item_id":"proj-alpha""#))
        #expect(requests.allSatisfy { !$0.contains("/decide") })
    }

    @Test func conversationBridgeAllowsSubtabAppRemnantsRoutesToAppsAndReadingDecodesCausalFields() throws {
        #expect(ConversationBridge.allowedRoute("/storage?tab=cleanup&subtab=ai_weights"))
        #expect(ConversationBridge.allowedRoute("/storage?tab=apps"))

        let client = FakeDaemonClient()
        let quick = QuickConversation(client: client)
        var opened: [String] = []
        quick.open = { opened.append($0) }

        let remnants = StewardInsightDTO(
            id: "ins-rem-1",
            title_ko: "지운 앱의 남은 파일",
            body_ko: "OldApp 캐시가 남아 있어요.",
            is_synthetic: false,
            kind: "personal_suggestion",
            severity: "info",
            status: "new",
            payload: .init(personal_topic: "app_remnants", item_count: 2, item_keys: ["k1", "k2"])
        )
        #expect(remnants.isAppRemnants)
        quick.continueInWindow(review: remnants)
        #expect(opened == ["/storage?tab=apps"])

        let readingJSON = Data(#"{"id":"r-stat","metric":"status","measured_at":"2026-12-15T10:00:00Z","next_step":"none","proposal_id":null,"health_score":72,"bottleneck_level":"watch","causal_summary_ko":"Cursor 메모리 사용량이 높아요.","top_memory_groups":["Cursor (4.2 GB)"],"os_daemon_flags":["mds_stores"],"dangling_launch_agents":["com.old.plist"],"recommended_tab":"cleanup"}"#.utf8)
        let decoded = try JSONDecoder().decode(ConversationReading.self, from: readingJSON)
        #expect(decoded.health_score == 72)
        #expect(decoded.causal_summary_ko == "Cursor 메모리 사용량이 높아요.")
        #expect(decoded.top_memory_groups == ["Cursor (4.2 GB)"])
        #expect(decoded.recommended_tab == "cleanup")
    }
}
