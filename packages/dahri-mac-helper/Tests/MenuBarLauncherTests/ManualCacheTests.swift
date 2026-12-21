import Foundation
import Testing
@testable import MenuBarCore

@MainActor
struct ManualCacheTests {
    @Test func previewOnlyUntilClickAndReceiptSurvivesReopen() async throws {
        let client = FakeDaemonClient()
        let store = MenuBarPopoverStore(client: client, logsDirectory: FileManager.default.temporaryDirectory)
        store.isPopoverVisible = true
        store.daemonReachable = true
        await store.previewCache()
        guard case let .ready(amount, count, partial) = store.cachePhase else {
            Issue.record("Expected preview"); return
        }
        #expect(amount == 2048 && count == 2 && !partial)
        #expect(client.snapshot().cacheTokens.isEmpty)
        async let first: Void = store.cleanCache()
        for _ in 0..<100 where client.snapshot().cacheTokens.isEmpty {
            try await Task.sleep(for: .milliseconds(1))
        }
        await store.cleanCache()
        store.isPopoverVisible = false
        await first
        store.isPopoverVisible = true
        await store.previewCache()
        guard case let .done(result) = store.cachePhase else {
            Issue.record("Missing receipt"); return
        }
        #expect(result.deleted_count == 1 && result.skipped_count == 1)
        #expect(result.deleted_groups?.first?.bytes == 1024)
        #expect(result.free_delta_bytes == -512)
        #expect(client.snapshot().cacheTokens == ["demo.once"])
    }

    @Test func notificationKeepsOneOwnerUntilClosedAndRejectsMixedScopes() async {
        let client = FakeDaemonClient()
        let store = MenuBarPopoverStore(client: client, logsDirectory: FileManager.default.temporaryDirectory)
        store.daemonReachable = true
        store.isPopoverVisible = true
        await store.previewCache()
        store.focusCache(.chrome)
        await store.cleanCache()
        await store.previewCache()
        guard case .failed = store.cachePhase else { Issue.record("Unexpected owner"); return }
        client.update { $0.cachePreview = #"{"token":"chrome.once","groups":[{"label":"Chrome · HTTP","count":2,"bytes":2048}],"partial":false}"# }
        await store.previewCache(recheck: true)
        #expect(client.snapshot().cacheTokens.isEmpty)
        #expect(client.snapshot().cacheOwners == [nil, .chrome, .chrome])
        await store.cleanCache()
        #expect(client.snapshot().cacheTokens == ["chrome.once"])
        store.isPopoverVisible = false
        store.isPopoverVisible = true
        await store.previewCache(recheck: true)
        #expect(store.cacheOwner == .chrome)
        store.isPopoverVisible = false
        #expect(store.cacheOwner == nil)
    }

    @Test func busyPreviewRequiresAnotherCheck() async {
        let client = FakeDaemonClient()
        let store = MenuBarPopoverStore(client: client, logsDirectory: FileManager.default.temporaryDirectory)
        store.isPopoverVisible = true
        store.daemonReachable = true
        client.update { $0.cachePreviewError = .httpStatus(409) }
        await store.previewCache()
        await store.cleanCache()
        guard case let .failed(message, false) = store.cachePhase else {
            Issue.record("Expected busy preview"); return
        }
        #expect(message.contains("다른 정리 작업"))
        #expect(client.snapshot().cacheTokens.isEmpty)
        client.update { $0.cachePreviewError = nil }
        await store.previewCache(recheck: true)
        guard case .ready = store.cachePhase else {
            Issue.record("Could not recheck"); return
        }
    }

    @Test func emptyPreviewAndUnknownReceiptCannotRunAgain() async {
        let client = FakeDaemonClient()
        let store = MenuBarPopoverStore(client: client, logsDirectory: FileManager.default.temporaryDirectory)
        store.isPopoverVisible = true
        store.daemonReachable = true
        let original = client.snapshot().cachePreview
        client.update { $0.cachePreview = #"{"token":null,"groups":[],"partial":true}"# }
        await store.previewCache()
        await store.cleanCache()
        #expect(client.snapshot().cacheTokens.isEmpty)
        client.update { $0.cachePreview = original; $0.cacheError = .unreachable("lost") }
        await store.previewCache(recheck: true)
        await store.cleanCache()
        await store.cleanCache()
        guard case .failed(_, true) = store.cachePhase else {
            Issue.record("Unconfirmed deletion must not be a success"); return
        }
        store.focusCache(.code)
        await store.previewCache()
        guard case .failed(_, true) = store.cachePhase else {
            Issue.record("A notification hid the unconfirmed result"); return
        }
        await store.previewCache(recheck: true)
        #expect(store.cacheOwner == .code)
        #expect(client.snapshot().cacheTokens.count == 1)
    }
}
