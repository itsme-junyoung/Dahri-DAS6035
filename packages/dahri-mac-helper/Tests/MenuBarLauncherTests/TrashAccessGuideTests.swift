import AppKit
import SwiftUI
import Testing
@testable import MenuBarLauncher

@Suite(.serialized)
@MainActor
struct TrashAccessGuideTests {
    @Test func welcomeSurvivesRestartUntilDismissedAndPreservesExplicitDestinations() throws {
        let suite = "welcome-\(UUID().uuidString)"
        let defaults = try #require(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let welcome = WelcomeSetup(defaults: defaults)
        #expect(welcome.destination(for: "/") == "/?setup=welcome")
        #expect(ConversationBridge.allowedRoute(WelcomeSetup.route))
        #expect(welcome.destination(for: "/?setup=models") == "/?setup=models")
        #expect(welcome.destination(for: "/insights?id=notification") == "/insights?id=notification")
        let handoff = TrashSetupReturn(defaults: defaults)
        handoff.begin()
        let restarted = WelcomeSetup(defaults: defaults)
        #expect(restarted.destination(for: handoff.takeRoute()) == WelcomeSetup.route)
        restarted.finish()
        #expect(welcome.destination(for: "/") == "/")
        handoff.begin()
        #expect(welcome.destination(for: handoff.takeRoute()) == TrashSetupReturn.route)
    }

    @Test func restartReturnsOnceAndOnlyWhileRecent() throws {
        let suite = "trash-guide-\(UUID().uuidString)"
        let defaults = try #require(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let original = TrashSetupReturn(defaults: defaults)
        let now = Date()
        #expect(original.takeRoute(now: now) == "/")
        original.begin(now: now)
        let reopened = TrashAccessGuide(defaults: defaults) { Issue.record("No startup probe"); return nil }
        reopened.returned()
        let route = reopened.launchRoute()
        #expect(route == "/?setup=trash")
        #expect(ConversationBridge.allowedRoute(route))
        #expect(reopened.launchRoute() == "/")
        original.begin(now: now)
        original.clear()
        #expect(original.takeRoute(now: now) == "/")
        original.begin(now: now)
        #expect(original.takeRoute(now: now.addingTimeInterval(601)) == "/")
    }

    @Test func openingSettingsIsNotProofAndFailureDoesNotLeaveAResumeMarker() async throws {
        let suite = "trash-guide-\(UUID().uuidString)"
        let defaults = try #require(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        var result: Bool? = false
        var confirmations = 0
        let guide = TrashAccessGuide(defaults: defaults) { result }
        guide.onVerified = { confirmations += 1 }
        let opened = guide.open { url in
            #expect(url.absoluteString == "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles")
            return false
        }
        #expect(!opened)
        #expect(guide.launchRoute() == "/")
        #expect(guide.open { _ in true })
        defer { guide.stop() }
        await guide.refresh()
        #expect(confirmations == 0)
        result = true
        await guide.refresh()
        await guide.refresh()
        #expect(confirmations == 1)
        // Allow a system restart even if a running process already reports access.
        #expect(TrashSetupReturn(defaults: defaults).takeRoute() == "/?setup=trash")
        guide.returned()
        #expect(guide.launchRoute() == "/")
    }

    @Test func unknownAccessDoesNotLoseThePendingSettingsReturn() async throws {
        let suite = "trash-guide-unknown-\(UUID().uuidString)"
        let defaults = try #require(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let guide = TrashAccessGuide(defaults: defaults) { nil }
        guide.onVerified = { Issue.record("Unknown access is not a grant") }
        #expect(guide.open { _ in true })
        defer { guide.stop() }
        await guide.refresh()
        #expect(TrashSetupReturn(defaults: defaults).takeRoute() == TrashSetupReturn.route)
    }

    @Test func dragContainsRealFileURLAndNoWebURL() throws {
        _ = NSApplication.shared
        let bundle = URL(fileURLWithPath: "/Applications/Sample App.app", isDirectory: true)
        let item = try #require(AppBundleDragView.dragItem(for: bundle))
        let writer = try #require(item.item as? NSPasteboardWriting)
        let board = NSPasteboard.withUniqueName()
        defer { board.releaseGlobally() }
        #expect(board.writeObjects([writer]))
        let path = try #require(board.string(forType: .fileURL))
        #expect(URL(string: path)?.standardizedFileURL == bundle.standardizedFileURL)
        #expect(AppBundleDragView.dragItem(for: URL(fileURLWithPath: "/tmp/helper")) == nil)
        #expect(AppBundleDragView.dragItem(for: try #require(URL(string: "https://example.org/test.app"))) == nil)
    }

    @Test func fitsBelowSettingsAndOnShortSecondaryScreen() {
        _ = NSApplication.shared
        let guide = NSHostingView(rootView: TrashGuideView(app: Bundle.main.bundleURL, accessible: false, back: {}))
        let size = guide.fittingSize
        #expect(size.width == 480 && size.height > 90 && size.height < 170)
        let screen = NSRect(x: 0, y: 0, width: 1600, height: 1024)
        let settings = NSRect(x: 360, y: 240, width: 720, height: 570)
        let below = TrashAccessGuide.origin(size: size, settings: settings, screen: screen)
        #expect(below.x + size.width == settings.maxX)
        #expect(below.y + size.height < settings.minY)
        let small = NSRect(x: -1280, y: 64, width: 1280, height: 690)
        let frame = NSRect(x: -1000, y: 110, width: 720, height: 610)
        for target in [frame, nil] {
            let origin = TrashAccessGuide.origin(size: size, settings: target, screen: small)
            #expect(small.contains(NSRect(origin: origin, size: size)))
        }
    }
}
