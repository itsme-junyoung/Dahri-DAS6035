import AppKit

@MainActor
final class MenuBarPopover: NSPopover {
    private var localMonitor: Any?

    func present(relativeTo button: NSView, fromNotification: Bool) {
        // Activating Dahri from a notification can restore the main window's key
        // status after the popover appears. Both transient behavior and our normal
        // resign-key handler would dismiss it without any user interaction.
        stopMonitoring()
        behavior = fromNotification ? .applicationDefined : .transient
        if !isShown {
            show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        }
        guard isShown, let window = contentViewController?.view.window else { return }
        window.makeKey()
        let center = NotificationCenter.default
        center.addObserver(self, selector: #selector(stopMonitoring), name: NSPopover.willCloseNotification, object: self)
        if fromNotification {
            localMonitor = NSEvent.addLocalMonitorForEvents(
                matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown, .keyDown]
            ) { [weak self, weak button] event in
                guard let self else { return event }
                if event.type == .keyDown { // Escape also works if the main window regained key status.
                    guard event.keyCode == 53 else { return event }
                    self.performClose(nil)
                    return nil
                }
                // The status button toggles once on mouse-up.
                if event.window !== button?.window && event.window !== self.contentViewController?.view.window {
                    self.performClose(nil)
                }
                return event
            }
        } else {
            center.addObserver(self, selector: #selector(lostFocus), name: NSWindow.didResignKeyNotification, object: window)
        }
    }

    @objc private func lostFocus() {
        performClose(nil)
    }

    @objc private func stopMonitoring() {
        NotificationCenter.default.removeObserver(self, name: NSWindow.didResignKeyNotification, object: nil)
        NotificationCenter.default.removeObserver(self, name: NSPopover.willCloseNotification, object: self)
        if let localMonitor {
            NSEvent.removeMonitor(localMonitor)
            self.localMonitor = nil
        }
    }
}
