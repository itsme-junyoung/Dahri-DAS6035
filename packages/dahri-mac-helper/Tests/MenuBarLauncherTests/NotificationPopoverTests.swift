import AppKit
import Testing
@testable import MenuBarLauncher

@Suite(.serialized)
@MainActor
struct NotificationPopoverTests {
    @Test func mainWindowRegainingKeyDoesNotDismissNotification() async throws {
        _ = NSApplication.shared
        let frame = NSRect(x: 160, y: 230, width: 220, height: 100)
        let main = NSWindow(contentRect: frame, styleMask: .titled, backing: .buffered, defer: false)
        let anchor = try #require(main.contentView)
        let popover = MenuBarPopover()
        let content = NSViewController()
        content.view = NSView(frame: frame)
        popover.contentViewController = content
        popover.animates = false
        defer {
            popover.close()
            main.orderOut(nil)
        }

        main.makeKeyAndOrderFront(nil)
        popover.present(relativeTo: anchor, fromNotification: true)
        let window = try #require(content.view.window)
        #expect(popover.isShown)
        // macOS restores the main window during notification activation without a click.
        main.makeKeyAndOrderFront(nil)
        // A command-line test host may not be the active app. Replay the actual AppKit signal.
        NotificationCenter.default.post(name: NSWindow.didResignKeyNotification, object: window)
        await Task.yield()
        #expect(window.isVisible && popover.isShown)

        let escape = try #require(NSEvent.keyEvent(
            with: .keyDown, location: .zero, modifierFlags: [], timestamp: 1,
            windowNumber: main.windowNumber, context: nil, characters: "\u{1b}",
            charactersIgnoringModifiers: "\u{1b}", isARepeat: false, keyCode: 53
        ))
        NSApp.sendEvent(escape)
        #expect(!popover.isShown)
        popover.present(relativeTo: anchor, fromNotification: false)
        #expect(popover.behavior == .transient)
        let reopened = try #require(content.view.window)
        NotificationCenter.default.post(name: NSWindow.didResignKeyNotification, object: reopened)
        #expect(!popover.isShown)
    }

    @Test func notificationReusesOpenMenuAndClosesOnOutsideClick() throws {
        _ = NSApplication.shared
        let frame = NSRect(x: 140, y: 270, width: 180, height: 130)
        let anchor = NSWindow(contentRect: frame, styleMask: .titled, backing: .buffered, defer: false)
        let main = NSWindow(contentRect: frame, styleMask: .titled, backing: .buffered, defer: false)
        let button = try #require(anchor.contentView)
        let popover = MenuBarPopover()
        let content = NSViewController()
        content.view = NSView(frame: frame)
        popover.contentViewController = content
        popover.animates = false
        defer {
            popover.close()
            anchor.orderOut(nil)
            main.orderOut(nil)
        }
        anchor.orderFront(nil)
        popover.present(relativeTo: button, fromNotification: false)
        popover.present(relativeTo: button, fromNotification: true)
        let window = try #require(content.view.window)
        NotificationCenter.default.post(name: NSWindow.didResignKeyNotification, object: window)
        #expect(popover.isShown)
        let click = try #require(NSEvent.mouseEvent(
            with: .leftMouseDown, location: .zero, modifierFlags: [], timestamp: 1,
            windowNumber: main.windowNumber, context: nil, eventNumber: 1, clickCount: 1, pressure: 1
        ))
        NSApp.sendEvent(click)
        #expect(!popover.isShown)
    }
}
