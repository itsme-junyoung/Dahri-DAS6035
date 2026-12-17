import Foundation
import Testing
@testable import MenuBarCore
@testable import MenuBarLauncher

@MainActor
struct MenuActivityTests {
    @Test func opensFirstRealDecisionWithoutExposingFileDetails() async throws {
        func item(_ id: String, status: String = "AWAITING_APPROVAL", sandbox: Bool = false) -> InboxItemDTO {
            InboxItemDTO(
                batch_id: "batch", plan_id: id, status: status, is_sandbox: sandbox,
                plan: ActionBatchPlanDTO(plan_id: id, actions: [
                    ProposedActionDTO(action_id: "act", op: "rename", source_path: "/private/report.png"),
                ]),
                verdict: PolicyVerdictDTO()
            )
        }
        let client = FakeDaemonClient { state in
            state.inboxResult = .success([
                item("auto", status: "AUTO_READY"), item("sample", sandbox: true), item("bad&dev=1"),
                item("P-1"), item("P-2"),
            ])
        }
        let store = MenuBarPopoverStore(client: client, logsDirectory: FileManager.default.temporaryDirectory)
        await store.refreshAll()
        let activity = try #require(store.activity)
        #expect(activity.path == "/inbox?plan_id=P-1")
        #expect(ConversationBridge.allowedRoute(activity.path))
        #expect(!activity.title.contains("report"))
    }

    @Test func showsOnlyVerifiedRecentWorkAndClearsStaleActivity() async throws {
        let client = FakeDaemonClient()
        let store = MenuBarPopoverStore(client: client, logsDirectory: FileManager.default.temporaryDirectory)
        let now = Date.now
        let recent = now.addingTimeInterval(-100).ISO8601Format(.init(includingFractionalSeconds: true))
        let batch = """
            {"source":"action_batches","category":"files","status":"VERIFIED","is_sandbox":false,
             "title_ko":"report.png","entries":[{"state":"VERIFIED"}],"item_count":1,"completed_at":"\(recent)"}
            """
        try setTimeline([
            batch.replacing("false", with: "true"),
            batch.replacing(#""entries":[{"state":"VERIFIED"}]"#, with: #""entries":[]"#),
            batch.replacing(#""state":"VERIFIED""#, with: #""state":"FAILED""#),
            batch.replacing("VERIFIED", with: "EXECUTED"),
            batch.replacing("VERIFIED", with: "ROLLED_BACK"),
            batch.replacing(recent, with: now.addingTimeInterval(-86401).ISO8601Format()),
            batch.replacing(recent, with: now.addingTimeInterval(120).ISO8601Format()),
            batch.replacing("completed_at", with: "sort_timestamp"),
            batch.replacing(recent, with: "invalid"),
        ], into: client)
        await store.refreshAll()
        #expect(store.activity == nil)
        try setTimeline([batch], into: client)
        await store.refreshAll()
        let completed = try #require(store.activity)
        #expect(completed.title.hasPrefix("파일 정리 완료"))
        #expect(!completed.title.contains("report"))
        #expect(completed.path == "/ledger?tab=history")
        #expect(ConversationBridge.allowedRoute(completed.path))
        client.update { $0.inboxResult = .failure(.decodeFailed) }
        await store.refreshAll()
        #expect(store.activity == nil)
    }

    @Test func decisionWinsOverRecentCleanupAndAmbiguousOutcomesStayHidden() async throws {
        let stamp = Date.now.addingTimeInterval(-120).ISO8601Format()
        let run = """
            {"source":"steward_cleanup_runs","category":"dev_tools","status":"succeeded",
             "is_sandbox":false,"completed_at":"\(stamp)","entries":[],"item_count":1,"bytes_reclaimed":0}
            """
        let audit = run.replacing("steward_cleanup_runs", with: "maintenance_audit_log")
            .replacing(#""succeeded""#, with: #""applied","outcome":"applied""#)
        let rows = [
            run, audit.replacing(#""item_count":1"#, with: #""item_count":2"#),
            audit.replacing("applied", with: "handoff"),
            run.replacing("steward_cleanup_runs", with: "mac_care_items").replacing("succeeded", with: "done"),
        ]
        let client = FakeDaemonClient()
        let store = MenuBarPopoverStore(client: client, logsDirectory: FileManager.default.temporaryDirectory)
        try setTimeline(rows, into: client)
        await store.refreshAll()
        #expect(store.activity == nil)
        try setTimeline([run.replacing(#""bytes_reclaimed":0"#, with: #""bytes_reclaimed":55"#)], into: client)
        await store.refreshAll()
        #expect(store.activity?.title.hasPrefix("개발 도구 정리 완료") == true)
        try setTimeline([audit.replacing("dev_tools", with: "apps")], into: client)
        await store.refreshAll()
        #expect(store.activity?.title.hasPrefix("앱 관리 완료") == true)
        client.update {
            $0.inboxResult = .success([InboxItemDTO(
                batch_id: "batch", plan_id: "P-3", status: "AWAITING_ANSWER", is_sandbox: false,
                plan: ActionBatchPlanDTO(plan_id: "P-3", ambiguity_question: AmbiguityQuestionDTO(
                    question_id: "q", prompt_ko: "private question"
                )), verdict: PolicyVerdictDTO()
            )])
        }
        await store.refreshAll()
        #expect(store.activity?.path == "/inbox?plan_id=P-3")
        client.update {
            $0.inboxResult = .success([])
            $0.timelineResult = .failure(.decodeFailed)
        }
        await store.refreshAll()
        #expect(store.activity == nil)
    }

    private func setTimeline(_ rows: [String], into client: FakeDaemonClient) throws {
        let json = "{\"items\":[\(rows.joined(separator: ","))]}"
        let result = try JSONDecoder().decode(MenuTimelineDTO.self, from: Data(json.utf8))
        client.update { $0.timelineResult = .success(result) }
    }
}
