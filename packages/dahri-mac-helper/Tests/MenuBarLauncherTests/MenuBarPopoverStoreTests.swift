import Foundation
import Network
import Synchronization
import Testing
@testable import MenuBarCore

@MainActor
struct MenuBarPopoverStoreTests {
    private func makeStore(client: FakeDaemonClient) -> MenuBarPopoverStore {
        let logs = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        return MenuBarPopoverStore(client: client, logsDirectory: logs)
    }

    private func makeInboxItem(
        planId: String,
        op: String = "write_tags",
        tier: String = "L2",
        containsPii: Bool = false
    ) -> InboxItemDTO {
        InboxItemDTO(
            batch_id: "batch-\(planId)",
            plan_id: planId,
            plan: ActionBatchPlanDTO(
                plan_id: planId,
                actions: [
                    ProposedActionDTO(
                        action_id: "act-1",
                        op: op,
                        source_file_id: "file-1",
                        source_path: "/tmp/\(planId).png",
                        finder_tags: ["스크린샷"]
                    ),
                ]
            ),
            verdict: PolicyVerdictDTO(
                plan_id: planId,
                decision: "REQUIRE_APPROVAL",
                effective_autonomy_tier: tier,
                additional_confirmation_required: false
            ),
            file_previews: [
                "file-1": InboxFileMetaDTO(
                    file_id: "file-1",
                    basename_nfc: "\(planId).png",
                    contains_pii: containsPii
                ),
            ]
        )
    }

    @Test func refreshRaceGenerationDropsStaleResults() async throws {
        let client = FakeDaemonClient { st in
            st.healthDelay = .milliseconds(120)
            st.healthResult = .success(HealthDTO(status: "ok", active_profile: "stale-profile", active_model: "stale-model"))
            st.inboxResult = .success([makeInboxItem(planId: "stale-plan")])
        }
        let store = makeStore(client: client)

        let first = Task { await store.refreshAll() }
        try await Task.sleep(for: .milliseconds(20))

        client.update { st in
            st.healthDelay = nil
            st.healthResult = .success(HealthDTO(status: "ok", active_profile: "fresh-profile", active_model: "fresh-model"))
            st.inboxResult = .success([makeInboxItem(planId: "fresh-plan")])
        }
        let second = Task { await store.refreshAll() }

        await second.value
        await first.value

        #expect(store.activeProfileId == "fresh-profile")
        #expect(store.activeModelName == "fresh-model")
        #expect(store.inboxItems.map(\.plan_id) == ["fresh-plan"])
        #expect(!store.isRefreshing)
    }

    @Test func oneClickApproveGuardAllowsOnlySafeWriteTags() async {
        let client = FakeDaemonClient()
        let store = makeStore(client: client)

        let unsafeRename = makeInboxItem(planId: "p-rename", op: "rename")
        let unsafePii = makeInboxItem(planId: "p-pii", op: "write_tags", containsPii: true)
        let unsafeL3 = makeInboxItem(planId: "p-l3", op: "write_tags", tier: "L3")
        let safeTags = makeInboxItem(planId: "p-safe", op: "write_tags", tier: "L2")

        await store.approveInboxItem(unsafeRename)
        await store.approveInboxItem(unsafePii)
        await store.approveInboxItem(unsafeL3)
        #expect(client.snapshot().approvedPlanIds.isEmpty)

        await store.approveInboxItem(safeTags)
        #expect(client.snapshot().approvedPlanIds == ["p-safe"])
        #expect(store.feedback?.tone == .safe)
        #expect(store.feedback?.title == "파일을 정리했어요")
    }

    @Test func onlyMatchingVerifiedApprovalSignalsCompletion() async {
        let item = makeInboxItem(planId: "tags")
        let invalid: [Result<ApprovalReceiptDTO, LoopbackError>] = [
            .success(.init(batch_id: "other", status: "VERIFIED")),
            .success(.init(batch_id: item.batch_id, status: "FAILED")),
            .success(.init(batch_id: item.batch_id, status: "NEEDS_REVIEW")),
            .success(.init(batch_id: item.batch_id, status: "UNKNOWN")),
            .failure(.decodeFailed),
            .failure(.unreachable("timeout")),
        ]
        for result in invalid {
            let client = FakeDaemonClient { $0.approveResult = result }
            let store = makeStore(client: client)
            var completions = 0
            store.onActionCompleted = { completions += 1 }
            await store.approveInboxItem(item)
            #expect(client.snapshot().approvedPlanIds == [item.plan_id])
            #expect(completions == 0)
            #expect(store.feedback?.tone != .safe)
            #expect(store.feedback?.actionNextPath == "/ledger?tab=history&batch_id=\(item.batch_id)")
        }
    }

    @Test func immediateUndoRequiresFreshMatchingTarget() async {
        let item = makeInboxItem(planId: "tags")
        let target = LedgerBatchDTO(batch_id: item.batch_id, status: "VERIFIED", can_undo: true)
        let newer = LedgerBatchDTO(batch_id: "newer", status: "VERIFIED", can_undo: true)
        let client = FakeDaemonClient { $0.ledgerResult = .success([target]) }
        let store = makeStore(client: client)
        var completions = 0
        store.onActionCompleted = { completions += 1 }
        await store.approveInboxItem(item)
        #expect(completions == 1)
        #expect(store.feedback?.detail.contains("되돌릴") == true)

        client.update { $0.ledgerResult = .success([newer, target]) }
        await store.refreshAll()
        #expect(store.feedback?.detail.contains("되돌릴") != true)

        store.ledgerBatches = [target]
        client.update { $0.ledgerResult = .failure(.decodeFailed) }
        await store.approveInboxItem(item)
        #expect(store.latestVerifiedBatch == nil)
        #expect(store.feedback?.detail.contains("되돌릴") == false)
        #expect(store.feedback?.actionNextPath == "/ledger?tab=history&batch_id=\(item.batch_id)")
    }

    @Test func partialRefreshSeparatesUnavailableFromEmpty() async {
        let client = FakeDaemonClient { $0.inboxResult = .failure(.decodeFailed) }
        let store = makeStore(client: client)
        await store.refreshAll()
        #expect(store.inboxUnavailable && !store.ledgerUnavailable)
        client.update {
            $0.inboxResult = .success([])
            $0.ledgerResult = .failure(.decodeFailed)
        }
        await store.refreshAll()
        #expect(!store.inboxUnavailable && store.ledgerUnavailable)
    }

    @Test func closedWindowFinishesActiveDownloadWithoutOpeningPopover() async throws {
        let client = FakeDaemonClient { state in
            state.healthResult = .success(HealthDTO(model_setup_stage: "installed", chat_model_ready: false))
        }
        let store = makeStore(client: client)
        store.controlWindowClosed = true
        #expect(client.snapshot().fetchHealthCalls == 0)
        store.modelStage = .finalizing
        for _ in 0..<100 where store.modelStage.active {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(store.modelStage == .installed)
        #expect(!store.isPopoverVisible)
        #expect(client.snapshot().fetchHealthCalls == 1)
    }

    @Test func closedWindowRecoversFromTransientModelStatusFailure() async throws {
        let client = FakeDaemonClient { state in
            state.healthResult = .failure(.unreachable("timeout"))
        }
        let store = makeStore(client: client)
        store.modelStage = .downloading
        store.controlWindowClosed = true
        for _ in 0..<100 where client.snapshot().fetchHealthCalls == 0 {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(store.modelStage == .downloading)
        client.update { $0.healthResult = .success(HealthDTO(model_setup_stage: "installed", chat_model_ready: false)) }
        for _ in 0..<100 where store.modelStage.active {
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(store.modelStage == .installed)
        #expect(client.snapshot().fetchHealthCalls == 2)
    }

    @Test func modelSetupShowsDownloadActivationAndEnabledStates() async {
        let client = FakeDaemonClient()
        let store = makeStore(client: client)
        var path: String?
        store.onOpenControlCenter = { path = $0 }
        client.update { $0.healthResult = .success(HealthDTO(
            status: "degraded", chat_model_ready: false, missing_models: ["qwen3.5:4b"]
        )) }
        await store.refreshAll()
        #expect(store.modelSetupLabel == "AI 모델 설정")
        store.openModelSetup()
        #expect(path == "/?setup=models")
        for (phase, expected) in [("downloading", "AI 모델 받는 중"), ("verifying", "AI 모델 확인 중"),
                                  ("error", "다운로드 실패 · 다시 시도"), ("installed", "AI 모델 설치됨 · 켜기")] {
            client.update { $0.healthResult = .success(HealthDTO(
                status: "degraded", model_setup_stage: phase, chat_model_ready: false,
                missing_models: phase == "installed" ? [] : ["qwen3.5:4b"]
            )) }
            await store.refreshAll()
            #expect(store.modelSetupLabel == expected)
            #expect(store.modelStage.active == (phase == "downloading" || phase == "verifying"))
        }
        client.update { $0.healthResult = .success(HealthDTO(status: "degraded", chat_model_ready: false)) }
        await store.refreshAll()
        #expect(store.modelSetupLabel == "Qwen3.5 4B · 사용 안 함")
        client.update { $0.healthResult = .success(HealthDTO(chat_model_ready: true)) }
        await store.refreshAll()
        #expect(store.modelSetupLabel == "Qwen3.5 4B · 사용 중")
    }

    @Test func scanAndMismatchedUndoDoNotSignalCompletion() async {
        let client = FakeDaemonClient()
        let store = makeStore(client: client)
        var completions = 0
        store.onActionCompleted = { completions += 1 }
        await store.triggerScan()
        store.openModelSetup()
        let batch = LedgerBatchDTO(batch_id: "different", status: "VERIFIED", can_undo: true)
        store.ledgerBatches = [batch]
        store.confirmingUndoBatchId = batch.batch_id
        await store.confirmUndo(batch)
        #expect(store.feedback?.tone == .pending)
        #expect(completions == 0)
    }

    @Test func latestVerifiedBatchSkipsPurgedAndNonUndoableAndTwoStepUndoWorks() async {
        let purged = LedgerBatchDTO(
            batch_id: "b-purged",
            status: "VERIFIED",
            purged_at: "2026-12-14T10:00:00Z",
            can_undo: false,
            undo_block_reason: "복원 대기함을 비워 되돌릴 수 없어요."
        )
        let blocked = LedgerBatchDTO(
            batch_id: "b-blocked",
            status: "VERIFIED",
            purged_at: nil,
            can_undo: false,
            undo_block_reason: "원본 없음"
        )
        let undoable = LedgerBatchDTO(
            batch_id: "b-undoable",
            status: "VERIFIED",
            purged_at: nil,
            can_undo: true
        )

        let unknown = LedgerBatchDTO(batch_id: "b-unknown", status: "VERIFIED")
        let client = FakeDaemonClient { st in
            st.ledgerResult = .success([purged, blocked, unknown, undoable])
            st.undoResult = .success(BatchUndoResultDTO(batch_id: "b-undoable", status: "ROLLED_BACK", restored_count: 2))
        }
        let store = makeStore(client: client)
        await store.refreshAll()

        #expect(store.latestVerifiedBatch?.batch_id == "b-undoable")

        // Step 1: Enter confirmation
        store.confirmingUndoBatchId = "b-undoable"
        // If batch gets purged on refresh, confirmation clears
        client.update { st in
            st.ledgerResult = .success([purged])
        }
        await store.refreshAll()
        #expect(store.latestVerifiedBatch == nil)
        #expect(store.confirmingUndoBatchId == nil)

        // Step 2: Restore undoable batch and confirm undo
        client.update { st in
            st.ledgerResult = .success([undoable])
        }
        await store.refreshAll()
        store.confirmingUndoBatchId = "b-undoable"
        var completions = 0
        store.onActionCompleted = { completions += 1 }
        await store.confirmUndo(undoable)
        #expect(completions == 1)
        #expect(client.snapshot().undoneBatchIds == ["b-undoable"])
        #expect(store.confirmingUndoBatchId == nil)
        #expect(store.feedback?.tone == .safe)
        #expect(store.feedback?.title == "방금 정리한 내역을 되돌렸어요")
    }

    @Test func mascotSkipsRefreshAndAnimatesAnApprovalOnce() async {
        let client = FakeDaemonClient()
        let store = makeStore(client: client)
        var edges: [Bool] = []
        store.onMascotActivityChange = { edges.append($0) }

        await store.refreshAll()
        #expect(edges.isEmpty)

        let item = makeInboxItem(planId: "p-tags")
        await store.approveInboxItem(item)
        #expect(edges == [true, false])
    }

    @Test func windowCleanupAndMenuActionsShareOneActivityIndicator() {
        let store = makeStore(client: FakeDaemonClient())
        var edges: [Bool] = []
        store.onMascotActivityChange = { edges.append($0) }
        store.windowOrganizing = true
        #expect(store.isOrganizing)
        store.isScanning = true
        store.windowOrganizing = false
        #expect(!store.isOrganizing)
        #expect(edges == [true])
        store.isScanning = false
        #expect(edges == [true, false])
    }

    @Test func koreanErrorEmpathyCoversNewSubcodes() {
        let cases: [(String, String, InlineFeedback.Tone, String)] = [
            ("E_BATCH_ALREADY_COMMITTING", "E_QUARANTINE_BUSY", .pending, "복원 대기함 작업 중"),
            ("E_UNDO_CONFLICT", "E_QUARANTINE_STALE", .pending, "복원 대기함 목록이 바뀌었습니다"),
            ("E_TOCTOU_ANCHOR_DRIFT", "E_INBOX_PATH_CHANGED", .pending, "정리할 위치가 바뀌었습니다"),
            ("E_TOCTOU_ANCHOR_DRIFT", "E_RECIPE_PREVIEW_MISMATCH", .pending, "정리 대상이 미리보기와 다릅니다"),
        ]
        for (code, subcode, expectedTone, expectedTitle) in cases {
            let dto = ApiErrorDTO(
                code: code,
                details: ApiErrorDetailsDTO(subcode: subcode)
            )
            let fb = KoreanErrorEmpathy.format(.api(statusCode: 409, dto: dto))
            #expect(fb.tone == expectedTone)
            #expect(fb.title == expectedTitle)
            #expect(!fb.detail.isEmpty)
        }
        let unknown = KoreanErrorEmpathy.format(.httpStatus(500))
        #expect(unknown.title == "요청 결과를 확인하지 못했습니다")
        #expect(unknown.detail.contains("정리 내역"))
    }

    @Test func conversationSnapshotPresentedAtValidationAndMerge() throws {
        var snap = ConversationSnapshot(
            version: 1,
            activeId: "chat:1",
            threads: [ConversationThread(id: "chat:1", title: "테스트")],
            presentedAtByItemId: ["care-1": 1_734_240_000_000.0]
        )
        #expect(snap.isValid)

        let encoded = try JSONEncoder().encode(snap)
        let decoded = try JSONDecoder().decode(ConversationSnapshot.self, from: encoded)
        #expect(decoded.presentedAtByItemId == ["care-1": 1_734_240_000_000.0])

        // Non-positive or non-finite values fail validation
        snap.presentedAtByItemId = ["bad": 0]
        #expect(!snap.isValid)
        snap.presentedAtByItemId = ["bad": -5]
        #expect(!snap.isValid)
        snap.presentedAtByItemId = ["bad": .nan]
        #expect(!snap.isValid)

        // > 128 entries fail validation
        var tooMany: [String: Double] = [:]
        for i in 0...128 {
            tooMany["item-\(i)"] = Double(1000 + i)
        }
        snap.presentedAtByItemId = tooMany
        #expect(!snap.isValid)

        // Merge preserves presentedAtByItemId across saveFromWindow and update
        let session = ConversationSession()
        let first = ConversationSnapshot(
            version: 0,
            activeId: "chat:1",
            threads: [ConversationThread(id: "chat:1", title: "테스트")],
            presentedAtByItemId: ["care-a": 100.0]
        )
        _ = try session.saveFromWindow(first)
        #expect(session.state.presentedAtByItemId == ["care-a": 100.0])

        // Native thread update keeps presentedAtByItemId
        session.update(ConversationThread(id: "chat:1", title: "테스트", draft: "hi"))
        #expect(session.state.presentedAtByItemId == ["care-a": 100.0])

        // Second save merges new entry with existing
        let second = ConversationSnapshot(
            version: session.state.version,
            activeId: "chat:1",
            threads: [ConversationThread(id: "chat:1", title: "테스트", draft: "hi")],
            presentedAtByItemId: ["care-b": 200.0]
        )
        _ = try session.saveFromWindow(second)
        #expect(session.state.presentedAtByItemId == ["care-a": 100.0, "care-b": 200.0])
    }

    @Test func loopbackClientRetriesOnceOn401AfterReReadingSessionJson() async throws {
        let local = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: local) }
        try FileManager.default.createDirectory(at: local.appendingPathComponent("run"), withIntermediateDirectories: true)
        let sessionURL = local.appendingPathComponent("run/session.json")

        let seenTokens = Mutex<[String]>([])
        let params = NWParameters.tcp
        params.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: .any)
        let server = try NWListener(using: params)
        server.newConnectionHandler = { connection in
            connection.start(queue: .main)
            connection.receive(minimumIncompleteLength: 1, maximumLength: 4096) { data, _, _, _ in
                let raw = data.flatMap { String(data: $0, encoding: .utf8) } ?? ""
                let authLine = raw.split(separator: "\r\n").first { $0.lowercased().hasPrefix("authorization:") } ?? ""
                let token = authLine.replacingOccurrences(of: "Authorization: Bearer ", with: "", options: .caseInsensitive).trimmingCharacters(in: .whitespacesAndNewlines)
                seenTokens.withLock { $0.append(String(token)) }
                let response: String
                if token == "old-token" {
                    try? Data(#"{"token":"rotated-token","host":"127.0.0.1","port":\#(server.port?.rawValue ?? 0)}"#.utf8).write(to: sessionURL)
                    response = "HTTP/1.1 401 Unauthorized\r\nConnection: close\r\nContent-Type: application/json\r\n\r\n{\"code\":\"E_UNAUTHORIZED\"}"
                } else {
                    response = "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/json\r\n\r\n{\"status\":\"ok\",\"active_profile\":\"default\"}"
                }
                connection.send(content: Data(response.utf8), completion: .contentProcessed { _ in connection.cancel() })
            }
        }
        server.start(queue: .main)
        defer { server.cancel() }

        for _ in 0..<100 where server.port?.rawValue ?? 0 == 0 {
            try await Task.sleep(for: .milliseconds(20))
        }
        let port = try #require(server.port?.rawValue)
        try Data(#"{"token":"old-token","host":"127.0.0.1","port":\#(port)}"#.utf8).write(to: sessionURL)

        let client = LoopbackDaemonClient(dataDir: local)
        let health = try await client.fetchHealth()
        #expect(health.status == "ok")
        #expect(seenTokens.withLock { $0 } == ["old-token", "rotated-token"])
    }

    @Test func stewardStatusDecodesAppRemnantsDefaultZeroAndRefreshAllPopulatesSummaries() async throws {
        let legacyJSON = Data(#"{"enabled":true,"unread_insight_count":2,"notifications_sent_today":1,"daily_notification_cap":5}"#.utf8)
        let legacyDTO = try JSONDecoder().decode(StewardStatusDTO.self, from: legacyJSON)
        #expect(legacyDTO.app_remnants_count == 0)

        let fullJSON = Data(#"{"enabled":true,"unread_insight_count":3,"notifications_sent_today":1,"daily_notification_cap":5,"app_remnants_count":4}"#.utf8)
        let fullDTO = try JSONDecoder().decode(StewardStatusDTO.self, from: fullJSON)
        #expect(fullDTO.app_remnants_count == 4)

        let fake = FakeDaemonClient { state in
            state.stewardStatusResult = .success(fullDTO)
            state.maintenanceSummaryResult = .success(
                MaintenanceStatusSummaryDTO(
                    health_score: 76,
                    bottleneck_level: "watch",
                    bottleneck_summary_ko: "메모리가 다소 높아요.",
                    causal_summary_ko: "Cursor가 메모리를 많이 쓰고 있어요."
                )
            )
            state.quarantineStatusResult = .success(
                QuarantineStatusDTO(batch_count: 1, item_count: 2, staged_bytes: 1024 * 1024)
            )
        }
        let store = MenuBarPopoverStore(
            client: fake,
            logsDirectory: FileManager.default.temporaryDirectory
        )
        await store.refreshAll()
        #expect(store.appRemnantsCount == 4)
        #expect(store.maintenanceSummary?.health_score == 76)
        #expect(store.quarantineStatus?.item_count == 2)
    }
}
