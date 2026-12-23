import AppKit
import SwiftUI

/// The native welcome belongs to this Mac. Keep it independent of AI setup,
/// WebKit's loopback origin and the short-lived System Settings handoff.
struct WelcomeSetup {
    let defaults: UserDefaults
    private let key = "dahri.welcomeCompleted"
    static let route = "/?setup=welcome"

    func destination(for path: String) -> String {
        guard !defaults.bool(forKey: key), path == "/" || path == TrashSetupReturn.route else { return path }
        return Self.route
    }

    func finish() { defaults.set(true, forKey: key) }
}

/// A short-lived return address, never a cached permission or a request to relaunch.
struct TrashSetupReturn {
    let defaults: UserDefaults
    private let key = "dahri.trashSetupStarted"
    static let route = "/?setup=trash"

    func begin(now: Date = Date()) { defaults.set(now, forKey: key) }
    func clear() { defaults.removeObject(forKey: key) }

    func takeRoute(now: Date = Date()) -> String {
        defer { clear() }
        guard let started = defaults.object(forKey: key) as? Date,
              (0..<600).contains(now.timeIntervalSince(started)) else { return "/" }
        return Self.route
    }
}

/// The source is the running application, never a path supplied by web content.
final class AppBundleDragView: NSView, NSDraggingSource {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func mouseDown(with event: NSEvent) { NSApp.preventWindowOrdering() }
    override func shouldDelayWindowOrdering(for event: NSEvent) -> Bool { true }

    static func dragItem(for url: URL) -> NSDraggingItem? {
        guard url.isFileURL, url.pathExtension == "app" else { return nil }
        return NSDraggingItem(pasteboardWriter: url as NSURL)
    }

    override func mouseDragged(with event: NSEvent) {
        guard let item = Self.dragItem(for: Bundle.main.bundleURL) else { return }
        let point = convert(event.locationInWindow, from: nil)
        item.setDraggingFrame(
            NSRect(x: point.x - 18, y: point.y - 18, width: 36, height: 36),
            contents: NSApp.applicationIconImage
        )
        beginDraggingSession(with: [item], event: event, source: self)
    }

    func draggingSession(_ session: NSDraggingSession, sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation {
        context == .outsideApplication ? [.copy, .link, .generic] : []
    }
}

private struct DragSource: NSViewRepresentable {
    func makeNSView(context: Context) -> AppBundleDragView { AppBundleDragView() }
    func updateNSView(_ nsView: AppBundleDragView, context: Context) {}
}

struct TrashGuideView: View {
    let app: URL
    let accessible: Bool
    let back: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 9) {
                Image(systemName: accessible ? "checkmark.circle.fill" : "hand.draw")
                    .foregroundStyle(accessible ? DahriTheme.safe : DahriTheme.accent)
                    .font(.system(size: 17)).accessibilityHidden(true)
                Text(accessible ? "휴지통 접근을 확인했습니다" : "아래 앱을 ‘전체 디스크 접근 권한’ 목록으로 드래그하세요")
                    .font(.system(size: 13, weight: .semibold))
                Spacer(minLength: 0)
                Button(action: back) {
                    Image(systemName: "chevron.backward").fontWeight(.medium)
                        .frame(width: 26, height: 26).background(DahriTheme.subtle, in: Circle())
                }
                .buttonStyle(.plain).help("따리로 돌아가기").accessibilityLabel("따리로 돌아가기")
            }
            if !accessible {
                HStack(spacing: 9) {
                    Image(nsImage: NSWorkspace.shared.icon(forFile: app.path))
                        .resizable().frame(width: 26, height: 26)
                    Text(app.lastPathComponent).font(.system(size: 14, weight: .medium)).lineLimit(1)
                    Spacer()
                    Image(systemName: "line.3.horizontal").foregroundStyle(DahriTheme.inkMuted)
                }
                .padding(.horizontal, 12).padding(.vertical, 7)
                .background(DahriTheme.accentTint, in: RoundedRectangle(cornerRadius: 10))
                .overlay(DragSource())
                .accessibilityElement(children: .combine)
                .accessibilityHint("드래그하거나 시스템 설정에서 추가 버튼으로 앱을 선택하세요.")
            }
            Text(accessible ? "macOS가 요청하면 ‘종료 후 다시 열기’를 선택하세요."
                 : "이미 목록에 있으면 스위치를 켜세요. 드래그가 안 되면 + 버튼으로 추가하세요.")
                .font(.system(size: 12)).foregroundStyle(DahriTheme.inkSecondary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .foregroundStyle(DahriTheme.inkPrimary)
        .padding(14).frame(width: 480)
        .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 14))
    }
}

/// Only visible beside System Settings. Do not activate Dahri over a system
/// authentication or Quit & Reopen sheet, including when the probe succeeds.
@MainActor
final class TrashAccessGuide {
    private var panel: NSPanel?
    private var observation: Task<Void, Never>?
    private let resume: TrashSetupReturn
    private let probe: () async throws -> Bool?
    private var accessible = false
    var onVerified: (() -> Void)?
    var returnToApp: (() -> Void)?

    init(defaults: UserDefaults = .standard, probe: @escaping () async throws -> Bool?) {
        resume = TrashSetupReturn(defaults: defaults)
        self.probe = probe
    }

    func launchRoute() -> String { resume.takeRoute() }

    func open(using openURL: (URL) -> Bool = { NSWorkspace.shared.open($0) }) -> Bool {
        guard let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles")
        else { return false }
        stop()
        resume.begin()
        guard openURL(url) else { stop(); return false }
        accessible = false
        observation = Task { [weak self] in
            let deadline = ContinuousClock.now + .seconds(120)
            while !Task.isCancelled, ContinuousClock.now < deadline {
                guard let self else { return }
                if let settings = NSWorkspace.shared.frontmostApplication,
                   settings.bundleIdentifier == "com.apple.systempreferences" {
                    self.position(near: settings.processIdentifier)
                    if !self.accessible {
                        await self.refresh()
                    }
                } else {
                    self.panel?.orderOut(nil)
                }
                try? await Task.sleep(for: .seconds(1))
            }
            if !Task.isCancelled { self?.stop(keepReturn: true) }
        }
        return true
    }

    func refresh() async {
        do {
            let result = try await probe()
            // A transient unknown result must not cancel the pending restart.
            guard !Task.isCancelled, result == true, !accessible else { return }
            accessible = true
            let previous = panel
            panel = nil
            if let settings = NSWorkspace.shared.frontmostApplication,
               settings.bundleIdentifier == "com.apple.systempreferences", previous?.isVisible == true {
                position(near: settings.processIdentifier)
            }
            previous?.orderOut(nil)
            onVerified?()
        } catch { /* A transient daemon failure is not a permission decision. */ }
    }

    func returned() {
        // During cold startup the return marker must survive until bootstrap.
        if observation != nil { stop() }
    }

    func stop(keepReturn: Bool = false) {
        observation?.cancel()
        observation = nil
        panel?.orderOut(nil)
        panel = nil
        if !keepReturn { resume.clear() }
    }

    private func position(near pid: pid_t) {
        guard let screen = NSScreen.main else { return }
        let target = Self.settingsFrame(pid: pid)
        let center = target.map { NSPoint(x: $0.midX, y: $0.midY) } ?? NSEvent.mouseLocation
        let visible = NSScreen.screens.first { $0.frame.contains(center) } ?? screen
        let panel = panel ?? makePanel()
        self.panel = panel
        panel.setFrameOrigin(Self.origin(size: panel.frame.size, settings: target, screen: visible.visibleFrame))
        if !panel.isVisible { panel.orderFrontRegardless() }
    }

    // Window geometry only. No window names, screen capture or Accessibility access.
    private static func settingsFrame(pid: pid_t) -> NSRect? {
        guard let top = NSScreen.screens.first?.frame.maxY,
              let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]] else { return nil }
        return info.compactMap { row -> CGRect? in
            guard row[kCGWindowOwnerPID as String] as? pid_t == pid,
                  row[kCGWindowLayer as String] as? Int == 0,
                  let values = row[kCGWindowBounds as String] as? [String: Any],
                  var frame = CGRect(dictionaryRepresentation: values as CFDictionary) else { return nil }
            frame.origin.y = top - frame.maxY
            return frame
        }.max { $0.width * $0.height < $1.width * $1.height }
    }

    static func origin(size: CGSize, settings: NSRect?, screen: NSRect) -> NSPoint {
        let bounds = screen.insetBy(dx: 10, dy: 10)
        guard let rect = settings else { return NSPoint(x: screen.midX - size.width / 2, y: bounds.minY) }
        let x = min(max(rect.maxX - size.width, bounds.minX), bounds.maxX - size.width)
        let below = rect.minY - size.height - 10
        if below >= bounds.minY { return NSPoint(x: x, y: min(below, bounds.maxY - size.height)) }
        if rect.maxY + size.height + 10 <= bounds.maxY {
            return NSPoint(x: x, y: max(bounds.minY, rect.maxY + 10))
        }
        // Keep the list's add button and switches clear on short displays.
        let side = rect.maxX + 10
        if side + size.width <= bounds.maxX { return NSPoint(x: max(bounds.minX, side), y: bounds.minY) }
        return NSPoint(x: max(bounds.minX, rect.minX - size.width - 10), y: bounds.minY)
    }

    private func makePanel() -> NSPanel {
        let content = NSHostingView(rootView: TrashGuideView(app: Bundle.main.bundleURL, accessible: accessible) {
            [weak self] in
            self?.stop()
            self?.returnToApp?()
        })
        let window = NSPanel(contentRect: NSRect(origin: .zero, size: content.fittingSize),
                             styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = true
        window.level = .floating
        window.hidesOnDeactivate = false
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary, .transient]
        window.contentView = content
        return window
    }
}
