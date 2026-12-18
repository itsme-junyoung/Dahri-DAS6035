import AppKit
import Foundation
import MenuBarCore
import Observation
import ServiceManagement
import SwiftUI
import WebKit

// MARK: - DESIGN.md Warm Stone & Ink Dynamic Palette

enum DahriTheme {
    private static func dynamic(light: UInt32, dark: UInt32) -> Color {
        Color(
            nsColor: NSColor(name: nil) { appearance in
                let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
                let hex = isDark ? dark : light
                let r = CGFloat((hex >> 16) & 0xFF) / 255.0
                let g = CGFloat((hex >> 8) & 0xFF) / 255.0
                let b = CGFloat(hex & 0xFF) / 255.0
                return NSColor(srgbRed: r, green: g, blue: b, alpha: 1.0)
            }
        )
    }

    static let canvas = dynamic(light: 0xF8F7F4, dark: 0x121210)
    static let shell = dynamic(light: 0xF1EFEA, dark: 0x171715)
    static let panel = dynamic(light: 0xFFFFFF, dark: 0x1E1E1B)
    static let subtle = dynamic(light: 0xEAE7E0, dark: 0x262522)
    static let borderHairline = dynamic(light: 0xE2DFD7, dark: 0x2E2D29)
    static let borderStrong = dynamic(light: 0xC9C4B8, dark: 0x42403A)

    static let inkPrimary = dynamic(light: 0x191816, dark: 0xF2F0EC)
    static let inkSecondary = dynamic(light: 0x54514B, dark: 0xB4B0A8)
    static let inkMuted = dynamic(light: 0x625E57, dark: 0x9A958C)

    static let accent = dynamic(light: 0x1B4D7E, dark: 0x6BA4E8)
    static let accentInk = dynamic(light: 0xFFFFFF, dark: 0x0F1722)
    static let accentTint = dynamic(light: 0xEBF2F8, dark: 0x1B293A)
    static let mascotCard = dynamic(light: 0xE07A2F, dark: 0xF0944D)

    static let safe = dynamic(light: 0x157347, dark: 0x34D399)
    static let safeTint = dynamic(light: 0xE9F6EF, dark: 0x122921)
    static let safeBorder = dynamic(light: 0xB7E4CC, dark: 0x1E493A)

    static let pending = dynamic(light: 0x9A4A06, dark: 0xFBBF24)
    static let pendingTint = dynamic(light: 0xFDF3E6, dark: 0x2B2212)
    static let pendingBorder = dynamic(light: 0xF2D1A7, dark: 0x4D3C1A)

    static let blocked = dynamic(light: 0xB42318, dark: 0xF87171)
    static let blockedTint = dynamic(light: 0xFDECEC, dark: 0x2E1717)
    static let blockedBorder = dynamic(light: 0xF5C2BE, dark: 0x592626)

    static let shield = dynamic(light: 0x0F6B64, dark: 0x2DD4BF)
    static let shieldTint = dynamic(light: 0xE7F5F3, dark: 0x112826)
    static let shieldBorder = dynamic(light: 0xB2DFDA, dark: 0x1D4B46)
}

// MARK: - Menu Bar Mascot Template Icon Controller (18pt Monochrome Swish + Wink)

@MainActor
final class MenuBarMascotIconController {
    private weak var button: NSStatusBarButton?
    private let restImage: NSImage?
    private let activeImage: NSImage?
    private let hasSwishFrames: Bool

    private var isBusy: Bool = false
    private var swishTask: Task<Void, Never>? = nil
    private var winkTask: Task<Void, Never>? = nil

    init() {
        if let rest = Self.loadTemplateImage(baseName: "MenuBarRest") {
            let active = Self.loadTemplateImage(baseName: "MenuBarActive")
            self.restImage = rest
            self.activeImage = active ?? rest
            self.hasSwishFrames = active != nil
        } else {
            let fallback = Self.fallbackSymbolImage()
            self.restImage = fallback
            self.activeImage = fallback
            self.hasSwishFrames = false
        }
    }

    func attach(to button: NSStatusBarButton) {
        self.button = button
        applyFrame(active: false)
    }

    func setBusy(_ busy: Bool) {
        guard busy != isBusy else { return }
        isBusy = busy

        if busy {
            winkTask?.cancel()
            winkTask = nil
            swishTask?.cancel()
            swishTask = nil

            guard hasSwishFrames else {
                applyFrame(active: false)
                return
            }

            swishTask = Task { @MainActor [weak self] in
                var showActive = true
                while !Task.isCancelled {
                    guard let self, self.isBusy else { break }
                    if NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
                        self.applyFrame(active: false)
                    } else {
                        self.applyFrame(active: showActive)
                        showActive.toggle()
                    }
                    do {
                        try await Task.sleep(for: .milliseconds(420))
                    } catch {
                        break
                    }
                }
            }
        } else {
            swishTask?.cancel()
            swishTask = nil
            applyFrame(active: false)
        }
    }

    func triggerCompletionWink() {
        guard !isBusy,
              hasSwishFrames,
              !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        else {
            return
        }

        winkTask?.cancel()
        applyFrame(active: true)
        winkTask = Task { @MainActor [weak self] in
            do {
                try await Task.sleep(for: .milliseconds(260))
            } catch {
                return
            }
            guard let self, !self.isBusy, !Task.isCancelled else { return }
            self.applyFrame(active: false)
            self.winkTask = nil
        }
    }

    func stop() {
        swishTask?.cancel()
        swishTask = nil
        winkTask?.cancel()
        winkTask = nil
        isBusy = false
        applyFrame(active: false)
    }

    private func applyFrame(active: Bool) {
        button?.image = active ? activeImage : restImage
    }

    private static func loadTemplateImage(baseName: String) -> NSImage? {
        guard let resourceURL = Bundle.main.resourceURL else { return nil }
        let pointSize = NSSize(width: 18, height: 18)
        let urls = [
            resourceURL.appendingPathComponent("\(baseName).png"),
            resourceURL.appendingPathComponent("\(baseName)@2x.png"),
        ]

        var reps: [NSBitmapImageRep] = []
        for url in urls {
            guard let data = try? Data(contentsOf: url),
                  let rep = NSBitmapImageRep(data: data)
            else {
                continue
            }
            rep.size = pointSize
            reps.append(rep)
        }
        guard !reps.isEmpty else { return nil }

        let image = NSImage(size: pointSize)
        for rep in reps {
            image.addRepresentation(rep)
        }
        image.isTemplate = true
        image.accessibilityDescription = "따리"
        return image
    }

    private static func fallbackSymbolImage() -> NSImage? {
        guard let img = NSImage(
            systemSymbolName: "tray.and.arrow.down.fill",
            accessibilityDescription: "따리"
        ) else {
            return nil
        }
        img.isTemplate = true
        return img
    }
}

// MARK: - SwiftUI Popover Hangul 'ㄷ' Mascot (Tinkerbell Float + Junior Yeti Scratch)

private struct DahriPopoverMascotView: View {
    let isThinking: Bool
    let isOrganizing: Bool
    let hasUnread: Bool
    let isVisible: Bool

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme

    @State private var isScratching: Bool = false
    @State private var scratchStartDate: Date = .distantPast
    @State private var scratchTask: Task<Void, Never>? = nil

    private var effectiveScratching: Bool {
        !isThinking && !isOrganizing && isScratching
    }

    private var shouldAnimate: Bool {
        isVisible && !reduceMotion && (isThinking || isOrganizing || effectiveScratching)
    }

    var body: some View {
        Button {
            triggerScratch()
        } label: {
            TimelineView(.animation(minimumInterval: 1.0 / 30.0, paused: !shouldAnimate)) { timeline in
                let _ = colorScheme
                Canvas { context, size in
                    drawMascot(in: &context, size: size, now: timeline.date)
                }
                .frame(width: 30, height: 30)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(isOrganizing ? "따리가 정리하고 있어요" : "따리 마스코트")
        .help("따리 · 누르면 머리를 긁적여요")
        .onChange(of: isThinking || isOrganizing) { _, thinking in
            if thinking {
                cancelScratch()
            }
        }
        .onChange(of: isVisible) { _, visible in
            if !visible {
                cancelScratch()
            }
        }
        .onDisappear {
            cancelScratch()
        }
    }

    private func triggerScratch() {
        guard !isThinking, !isOrganizing else { return }
        scratchTask?.cancel()
        scratchStartDate = Date()
        isScratching = true
        scratchTask = Task { @MainActor in
            do {
                try await Task.sleep(for: .milliseconds(1400))
            } catch {
                return
            }
            isScratching = false
            scratchTask = nil
        }
    }

    private func cancelScratch() {
        scratchTask?.cancel()
        scratchTask = nil
        isScratching = false
    }

    private func drawMascot(in context: inout GraphicsContext, size: CGSize, now: Date) {
        let scale = min(size.width, size.height) / 64.0
        context.scaleBy(x: scale, y: scale)

        let t = now.timeIntervalSinceReferenceDate
        let scratchElapsed = max(0, now.timeIntervalSince(scratchStartDate))
        let animate = isVisible && !reduceMotion

        // Draw 'ㄷ' body, feet, eyes, and optional scratch arm
        var bodyCtx = context
        let bite = isOrganizing && animate ? CGFloat(0.5 + 0.5 * sin(t * 10)) : 0

        // 1. Feet (x=20..28 & x=37..45, y=49..59)
        let leftFoot = Path(roundedRect: CGRect(x: 20, y: 49, width: 8, height: 10), cornerRadius: 4)
        let rightFoot = Path(roundedRect: CGRect(x: 37, y: 49, width: 8, height: 10), cornerRadius: 4)
        bodyCtx.fill(leftFoot, with: .color(DahriTheme.accent))
        bodyCtx.fill(rightFoot, with: .color(DahriTheme.accent))

        // 2. Canonical Hangul 'ㄷ' body (x=13..51, y=18..51)
        // Squeeze the mouth toward the feet without moving their baseline.
        bodyCtx.translateBy(x: 0, y: 5.1 * bite)
        bodyCtx.scaleBy(x: 1, y: 1 - 0.1 * bite)
        let bodyPath = Self.makeDigeutPath()
        bodyCtx.fill(bodyPath, with: .color(DahriTheme.accent))

        // 3. Eyes on top horizontal bar (upright blank two-dot stare during Junior Yeti scratch)
        let eyeY: CGFloat = isThinking ? 22.8 : 23.8
        let eyeRadius: CGFloat = effectiveScratching ? 2.0 : 2.1
        let leftEye = Path(
            ellipseIn: CGRect(
                x: 36.5 - eyeRadius,
                y: eyeY - eyeRadius,
                width: eyeRadius * 2,
                height: eyeRadius * 2
            )
        )
        let rightEye = Path(
            ellipseIn: CGRect(
                x: 44.5 - eyeRadius,
                y: eyeY - eyeRadius,
                width: eyeRadius * 2,
                height: eyeRadius * 2
            )
        )
        bodyCtx.fill(leftEye, with: .color(DahriTheme.accentInk))
        bodyCtx.fill(rightEye, with: .color(DahriTheme.accentInk))

        // Hold an unread note still. Pull it in only during an approved action.
        if !isThinking && (hasUnread || isOrganizing) {
            var paper = bodyCtx
            if isOrganizing {
                paper.translateBy(x: 12 - 10 * bite, y: 10 * bite)
                paper.scaleBy(x: 1, y: 1 - 0.29 * bite)
            }
            let cardRect = CGRect(x: 29, y: 30.2, width: 14.5, height: 8.8)
            let cardPath = Path(roundedRect: cardRect, cornerRadius: 2.6)
            paper.fill(cardPath, with: .color(DahriTheme.mascotCard))

            let line1 = Path(roundedRect: CGRect(x: 31.8, y: 32.8, width: 8.8, height: 1.5), cornerRadius: 0.75)
            let line2 = Path(roundedRect: CGRect(x: 31.8, y: 35.6, width: 6.2, height: 1.5), cornerRadius: 0.75)
            paper.fill(line1, with: .color(DahriTheme.accentInk.opacity(0.45)))
            paper.fill(line2, with: .color(DahriTheme.accentInk.opacity(0.45)))
        }

        // 5. MapleStory Junior Yeti head-scratch arm attached to left spine (16.5, 25.5)
        if effectiveScratching {
            let wiggleX: CGFloat = animate ? CGFloat(sin(scratchElapsed * 22.0) * 2.4) : 0.0
            let wiggleY: CGFloat = animate ? CGFloat(cos(scratchElapsed * 22.0) * 1.0) : 0.0
            let pawCenter = CGPoint(x: 33.4 + wiggleX, y: 15.2 + wiggleY)

            var arm = Path()
            arm.move(to: CGPoint(x: 16.5, y: 25.5))
            arm.addCurve(
                to: pawCenter,
                control1: CGPoint(x: 13.5, y: 16.0),
                control2: CGPoint(x: 19.0, y: 8.2)
            )
            bodyCtx.stroke(
                arm,
                with: .color(DahriTheme.accent),
                style: StrokeStyle(lineWidth: 5.8, lineCap: .round, lineJoin: .round)
            )

            let paw = Path(ellipseIn: CGRect(x: pawCenter.x - 3.2, y: pawCenter.y - 3.0, width: 6.4, height: 6.0))
            bodyCtx.fill(paw, with: .color(DahriTheme.accent))

            if animate {
                let tickAlpha = 0.45 + 0.45 * abs(sin(scratchElapsed * 16.0))
                var tick1 = Path()
                tick1.move(to: CGPoint(x: pawCenter.x + 4.8, y: 9.0))
                tick1.addLine(to: CGPoint(x: pawCenter.x + 7.2, y: 7.0))
                var tick2 = Path()
                tick2.move(to: CGPoint(x: pawCenter.x + 5.8, y: 12.2))
                tick2.addLine(to: CGPoint(x: pawCenter.x + 8.5, y: 11.2))
                bodyCtx.stroke(
                    tick1,
                    with: .color(DahriTheme.mascotCard.opacity(tickAlpha)),
                    style: StrokeStyle(lineWidth: 1.6, lineCap: .round)
                )
                bodyCtx.stroke(
                    tick2,
                    with: .color(DahriTheme.mascotCard.opacity(tickAlpha)),
                    style: StrokeStyle(lineWidth: 1.6, lineCap: .round)
                )
            }
        }

        // 6. Tinkerbell floating ochre card + sparkles above head when scanning or finding an answer
        if isThinking {
            let orbitX: CGFloat = animate ? CGFloat(sin(t * 2.6) * 6.0) : 0.0
            let orbitY: CGFloat = animate ? CGFloat(cos(t * 5.2) * 1.8) : 0.0
            let cardAngle: Double = animate ? (sin(t * 2.6) * 9.0) : -4.0

            var cardCtx = context
            cardCtx.translateBy(x: 33.0 + orbitX, y: 9.2 + orbitY)
            cardCtx.rotate(by: .degrees(cardAngle))
            let floatingCard = Path(
                roundedRect: CGRect(x: -6.5, y: -5.2, width: 13.0, height: 10.4),
                cornerRadius: 2.6
            )
            cardCtx.fill(floatingCard, with: .color(DahriTheme.mascotCard))

            let floatLine = Path(roundedRect: CGRect(x: -3.8, y: -1.4, width: 7.6, height: 1.6), cornerRadius: 0.8)
            cardCtx.fill(floatLine, with: .color(DahriTheme.accentInk.opacity(0.5)))

            // Tiny Tinkerbell sparkles flanking the orbiting card
            let sparkleAlpha1 = animate ? (0.35 + 0.65 * (0.5 + 0.5 * sin(t * 6.0))) : 0.75
            let sparkleAlpha2 = animate ? (0.35 + 0.65 * (0.5 + 0.5 * cos(t * 6.0 + 1.2))) : 0.75
            let s1 = Path(ellipseIn: CGRect(x: 18.0 - orbitX * 0.4, y: 7.0 + orbitY * 0.5, width: 3.2, height: 3.2))
            let s2 = Path(ellipseIn: CGRect(x: 47.0 - orbitX * 0.4, y: 5.5 - orbitY * 0.5, width: 2.8, height: 2.8))
            context.fill(s1, with: .color(DahriTheme.mascotCard.opacity(sparkleAlpha1)))
            context.fill(s2, with: .color(DahriTheme.accent.opacity(sparkleAlpha2)))
        }
    }

    private static func makeDigeutPath() -> Path {
        var path = Path()
        // Outer rounded 'ㄷ' spanning x=13..51, y=18..51
        path.move(to: CGPoint(x: 24, y: 18))
        path.addLine(to: CGPoint(x: 45.5, y: 18))
        path.addArc(
            center: CGPoint(x: 45.5, y: 23.5),
            radius: 5.5,
            startAngle: .degrees(-90),
            endAngle: .degrees(90),
            clockwise: false
        )
        path.addLine(to: CGPoint(x: 27, y: 29))
        path.addQuadCurve(to: CGPoint(x: 24, y: 32), control: CGPoint(x: 24, y: 29))
        path.addLine(to: CGPoint(x: 24, y: 37))
        path.addQuadCurve(to: CGPoint(x: 27, y: 40), control: CGPoint(x: 24, y: 40))
        path.addLine(to: CGPoint(x: 45.5, y: 40))
        path.addArc(
            center: CGPoint(x: 45.5, y: 45.5),
            radius: 5.5,
            startAngle: .degrees(-90),
            endAngle: .degrees(90),
            clockwise: false
        )
        path.addLine(to: CGPoint(x: 24, y: 51))
        path.addQuadCurve(to: CGPoint(x: 13, y: 40), control: CGPoint(x: 13, y: 51))
        path.addLine(to: CGPoint(x: 13, y: 29))
        path.addQuadCurve(to: CGPoint(x: 24, y: 18), control: CGPoint(x: 13, y: 18))
        path.closeSubpath()
        return path
    }
}

// MARK: - SwiftUI Menu Bar Popover

private struct MenuBarPopoverView: View {
    @Bindable var store: MenuBarPopoverStore
    private enum Panel { case conversation, actions, insights }
    @State private var panel = Panel.conversation
    @State private var chatOverride: Bool?

    private var showChat: Bool {
        store.quick.waiting || (chatOverride ?? store.quick.hasConversation)
    }

    var body: some View {
        VStack(spacing: 0) {
            headerSection
            if let feedback = store.feedback {
                feedbackBanner(feedback)
            }

            if !store.daemonReachable {
                if store.isRefreshing {
                    ProgressView("따리에 연결하고 있어요…").frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    daemonDownBody
                }
            } else if panel == .conversation {
                QuickConversationView(
                    model: store.quick, maintenance: store.maintenanceSummary, activity: store.activity,
                    refreshing: store.isRefreshing, visible: store.isPopoverVisible, showChat: showChat,
                    statusMissing: store.stewardStatus == nil, retry: refresh
                )
                if (store.quarantineStatus?.item_count ?? 0) > 0 || store.appRemnantsCount > 0 {
                    popoverCompactSummaryRow
                }
                Divider().padding(.horizontal, 16)
                HStack(spacing: 10) {
                    Button {
                        panel = .actions
                    } label: {
                        Label(store.inboxPendingCount > 0 ? "빠른 작업 (\(store.inboxPendingCount))" : "빠른 작업", systemImage: "tray")
                            .frame(minHeight: 28)
                    }
                    Spacer(minLength: 0)
                    HStack(spacing: 2) {
                        Button {
                            store.onOpenControlCenter?("/storage")
                        } label: {
                            Text("저장 공간").frame(minHeight: 28)
                        }
                        Menu {
                            Button("한눈에 보기") {
                                store.onOpenControlCenter?("/storage?tab=overview")
                            }
                            Button("캐시 · 정리") {
                                store.onOpenControlCenter?("/storage?tab=cleanup")
                            }
                            Button("중복 모델 하나로 합치기") {
                                store.onOpenControlCenter?("/storage?tab=cleanup&subtab=ai_weights")
                            }
                            Button("앱 관리") {
                                store.onOpenControlCenter?("/storage?tab=apps")
                            }
                            Button("상태 · 유지보수") {
                                store.onOpenControlCenter?("/storage?tab=maintenance")
                            }
                        } label: {
                            Image(systemName: "chevron.down")
                                .font(.system(size: 10, weight: .semibold))
                                .frame(width: 22, height: 28)
                        }
                        .menuStyle(.borderlessButton)
                        .menuIndicator(.hidden)
                        .fixedSize()
                        .accessibilityLabel("저장 공간 탭 선택")
                    }
                    Spacer(minLength: 0)
                    Button {
                        chatOverride = !showChat
                    } label: {
                        Label(showChat ? "대화 접기" : "대화", systemImage: showChat ? "chevron.up" : "bubble.left")
                            .frame(minHeight: 28)
                    }
                    .disabled(store.quick.waiting)
                }
                .font(.system(size: 12, weight: .medium))
                .buttonStyle(.plain)
                .foregroundStyle(DahriTheme.inkSecondary)
                .padding(.horizontal, 18)
                .padding(.vertical, 7)
            } else {
                Divider()
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        if panel == .insights {
                            insightsSection
                        } else {
                            profileActions
                            profileSelectionNote
                            if store.isChatModelMissing { missingModelBanner }
                            inboxSection
                            latestVerifiedBatchSection
                        }
                    }
                    .padding(12)
                }
                Divider()
                footerSection
            }
        }
        .frame(width: 360, height: panel != .conversation ? 440 : store.daemonReachable ? nil : 280)
        .fixedSize(horizontal: false, vertical: true)
        .onGeometryChange(for: CGSize.self, of: \.size) { store.onPopoverSizeChanged?($0) }
        .background(DahriTheme.canvas)
        .onChange(of: store.isPopoverVisible) { _, visible in
            if !visible {
                panel = .conversation
                chatOverride = nil
            }
        }
    }

    private func refresh() {
        Task { await store.refreshAll(clearFeedback: true) }
    }

    private var headerSection: some View {
        let badge = store.statusPresentation.badgeLabel
        let organizing = store.isOrganizing
        let continuing = showChat && store.quick.hasConversation && panel == .conversation
        return HStack(spacing: 8) {
            DahriPopoverMascotView(
                isThinking: !organizing && (store.isScanning || store.quick.waiting),
                isOrganizing: organizing, hasUnread: badge != nil, isVisible: store.isPopoverVisible
            )
            Button {
                if continuing { store.quick.continueInWindow() }
                else { store.quick.openControlCenter("/") }
            } label: {
                Text(continuing ? "대화창에서 계속" : "따리 열기")
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(DahriTheme.inkPrimary)
                    .frame(minHeight: 28)
            }
            .disabled(store.quick.busy || !store.daemonReachable)
            Spacer(minLength: 2)
            if panel == .conversation {
                Button { panel = .insights } label: {
                    Label(badge.map { "알림 \($0)" } ?? "알림", systemImage: badge == nil ? "bell" : "bell.fill")
                        .foregroundStyle(badge == nil ? DahriTheme.inkSecondary : DahriTheme.accent)
                        .font(.system(size: 13, weight: .semibold).monospacedDigit())
                        .frame(minHeight: 28)
                }
                .accessibilityLabel(store.statusPresentation.alertLabel)
                .disabled(!store.daemonReachable)
            } else {
                Button { panel = .conversation } label: {
                    Label("돌아가기", systemImage: "chevron.left").frame(minHeight: 28)
                }
            }
            Button(action: refresh) {
                Image(systemName: "arrow.clockwise").frame(width: 28, height: 28)
            }
            .disabled(store.isRefreshing || store.quick.actionPending)
            .help("새로고침")
            .accessibilityLabel("새로고침")
        }
        .foregroundStyle(DahriTheme.inkSecondary)
        .buttonStyle(.plain)
        .padding(.horizontal, 14)
        .padding(.top, 10)
        .padding(.bottom, 4)
    }

    private var profileActions: some View {
        HStack(spacing: 8) {
            profilePickerControl
            Spacer(minLength: 4)
            Button {
                Task { await store.triggerScan() }
            } label: {
                HStack(spacing: 4) {
                    if store.isScanning {
                        ProgressView()
                            .controlSize(.mini)
                            .scaleEffect(0.75)
                    } else {
                        Image(systemName: "doc.text.magnifyingglass")
                            .font(.system(size: 11, weight: .medium))
                    }
                    Text(store.isScanning ? "찾는 중…" : "새 파일 찾기")
                        .font(.system(size: 11.5, weight: .medium))
                }
                .foregroundStyle(DahriTheme.inkPrimary)
                .padding(.horizontal, 9)
                .frame(height: 28)
                .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 6))
                .overlay(
                    RoundedRectangle(cornerRadius: 6)
                        .strokeBorder(DahriTheme.borderStrong, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .disabled(!store.daemonReachable || store.isScanning)
        }
    }

    @ViewBuilder
    private var popoverCompactSummaryRow: some View {
        HStack(spacing: 8) {
            if let quarantine = store.quarantineStatus, quarantine.item_count > 0 {
                Button {
                    store.onOpenControlCenter?("/storage?tab=overview")
                } label: {
                    Text("복원 대기함 \(quarantine.item_count)건")
                        .font(.system(size: 11, weight: .medium).monospacedDigit())
                        .foregroundStyle(DahriTheme.inkSecondary)
                }
                .buttonStyle(.plain)
            }
            if store.appRemnantsCount > 0 {
                Button {
                    store.onOpenControlCenter?("/storage?tab=apps")
                } label: {
                    Text("남은 파일 \(store.appRemnantsCount)건")
                        .font(.system(size: 11, weight: .medium).monospacedDigit())
                        .foregroundStyle(DahriTheme.pending)
                }
                .buttonStyle(.plain)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16)
        .padding(.bottom, 8)
    }

    private var insightsSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("알림").font(.headline)
            if store.isRefreshing {
                ProgressView("알림을 불러오고 있어요")
            } else if store.quick.readFailed || store.stewardStatus == nil {
                Text("알림을 모두 확인하지 못했어요.")
                Button("다시 시도", action: refresh)
            } else if store.quick.items.isEmpty, store.statusPresentation.badgeLabel != nil {
                Text("읽지 않은 알림은 전체 목록에서 확인해 주세요.")
            } else if store.quick.items.isEmpty {
                Text(store.stewardStatus?.enabled == false ? "자동 저장 공간 점검이 꺼져 있어요" : "새로 챙길 알림이 없어요")
            }
            ForEach(store.quick.items) { item in
                Button {
                    store.onOpenControlCenter?(item.isAppRemnants ? "/storage?tab=apps" : "/insights?id=\(item.id)")
                } label: {
                    HStack {
                        VStack(alignment: .leading, spacing: 3) {
                            if item.is_synthetic {
                                Text("데모 데이터")
                                    .font(.caption)
                                    .foregroundStyle(DahriTheme.inkMuted)
                            }
                            Text(item.title_ko)
                                .font(.headline)
                                .lineLimit(2)
                            Text(item.body_ko)
                                .font(.callout)
                                .foregroundStyle(DahriTheme.inkSecondary)
                                .lineLimit(2)
                        }
                        Spacer()
                        Image(systemName: "chevron.right").font(.caption)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                Divider()
            }
            Button("알림 전체 보기") { store.onOpenControlCenter?("/insights") }
            Divider()
            if store.notificationPermissionDenied {
                Label("macOS 알림이 꺼져 있어요", systemImage: "bell.slash")
                    .font(.headline)
                Button("알림 설정 열기") {
                    if let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") {
                        NSWorkspace.shared.open(url)
                    }
                }
            }
            if let status = store.stewardStatus {
                Text("오늘 보낸 알림 \(status.notifications_sent_today)/\(status.daily_notification_cap)")
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(DahriTheme.inkMuted)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .foregroundStyle(DahriTheme.inkPrimary)
    }

    @ViewBuilder private var profileSelectionNote: some View {
        if store.health?.inference_deferred == true {
            Text("지금 Mac이 바빠서 AI 분석을 잠시 미뤄 둘게요. 검색과 검토는 계속할 수 있어요.")
                .font(.caption)
        }
        if store.health?.selection_source == "environment" {
            Text("환경변수 DAHRI_MODEL_PROFILE로 모델을 고정했어요.")
                .font(.caption)
        } else if let target = store.pendingProfileId {
            let name = target == "auto" ? "자동 선택" : store.profiles.first { $0.id == target }?.chat_model ?? target
            VStack(alignment: .leading, spacing: 6) {
                Text("\(name) · 모델을 바꾸면 대화와 작성 중인 내용이 지워져요.")
                    .font(.caption)
                HStack {
                    Button("취소") { store.pendingProfileId = nil }
                    Button("변경 적용") { Task { await store.selectProfile(target) } }
                }
            }
        }
    }
    private var profilePickerControl: some View {
        Menu {
            if store.profiles.isEmpty {
                Text("연결되면 AI 모드를 불러와요")
            } else {
                ForEach(store.profiles) { profile in
                    Button {
                        store.pendingProfileId = profile.profile_id
                    } label: {
                        let installed = profile.backend_ready == true ? "설치 확인" : "설치 미확인"
                        Text("\(profile.chat_model) · \(installed)")
                        if profile.profile_id == store.health?.configured_profile {
                            Image(systemName: "checkmark")
                        }
                    }
                    .disabled(profile.profile_id == store.health?.configured_profile)
                }
                Divider()
                Button {
                    store.pendingProfileId = "auto"
                } label: {
                    Text("자동 선택 · \(store.health?.recommended_model ?? "추천 모델")")
                    if store.health?.selection_source == "auto" { Image(systemName: "checkmark") }
                }
                .disabled(store.health?.selection_source == "auto" && store.activeModelName == store.health?.recommended_model)
                if let reason = store.health?.recommendation_reason { Text(reason) }
            }
        } label: {
            HStack(spacing: 5) {
                Image(systemName: "cpu")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(DahriTheme.inkSecondary)
                Text(currentProfileDisplayText)
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(DahriTheme.inkPrimary)
                    .lineLimit(1)
                    .truncationMode(.tail)
                if store.isSwitchingProfile {
                    ProgressView()
                        .controlSize(.mini)
                        .scaleEffect(0.7)
                } else {
                    Image(systemName: "chevron.up.chevron.down")
                        .font(.system(size: 9.5, weight: .medium))
                        .foregroundStyle(DahriTheme.inkMuted)
                }
            }
            .padding(.horizontal, 8)
            .frame(height: 28)
            .frame(maxWidth: 218, alignment: .leading)
            .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 6))
            .overlay(
                RoundedRectangle(cornerRadius: 6)
                    .strokeBorder(DahriTheme.borderHairline, lineWidth: 1)
            )
        }
        .menuStyle(.borderlessButton)
        .disabled(!store.daemonReachable || store.profiles.isEmpty || store.isSwitchingProfile
            || store.health?.selection_source == "environment")
    }

    private var currentProfileDisplayText: String {
        if !store.daemonReachable {
            return "AI 연결 대기"
        }
        if store.activeProfileId.isEmpty {
            return "AI 불러오는 중"
        }
        return store.activeModelName.isEmpty ? store.activeProfileId : store.activeModelName
    }

    // MARK: Missing Model Amber Status Banner

    private var missingModelBanner: some View {
        let reachable = store.isActiveEngineReachable
        let title = reachable ? "파일 분석 모델 설치 확인" : "파일 분석 모델 연결 확인"
        let missingSummary = store.missingModels.isEmpty
            ? store.activeModelName
            : store.missingModels.joined(separator: ", ")
        let detail: String = {
            if reachable {
                if !missingSummary.isEmpty {
                    return "\(missingSummary) 모델을 설치 목록에서 찾지 못했어요."
                }
                return "선택한 AI 모델을 설치 목록에서 찾지 못했어요."
            }
            return "로컬 AI 엔진의 실행 상태와 주소를 확인해 주세요."
        }()

        return VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .top, spacing: 7) {
                Image(systemName: reachable ? "arrow.down.circle.fill" : "exclamationmark.triangle.fill")
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(DahriTheme.pending)
                    .padding(.top, 1)

                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundStyle(DahriTheme.inkPrimary)
                    Text(detail)
                        .font(.system(size: 10.5))
                        .foregroundStyle(DahriTheme.inkSecondary)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                }

                Spacer(minLength: 0)
            }

            HStack {
                Spacer(minLength: 0)
                Button {
                    store.onOpenControlCenter?("/?setup=models")
                } label: {
                    Text("파일 분석 설정 ↗")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(DahriTheme.pending)
                        .padding(.horizontal, 9)
                        .frame(height: 28)
                        .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 5))
                        .overlay(
                            RoundedRectangle(cornerRadius: 5)
                                .strokeBorder(DahriTheme.pendingBorder, lineWidth: 1)
                        )
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(DahriTheme.pendingTint, in: RoundedRectangle(cornerRadius: 8))
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(DahriTheme.pendingBorder, lineWidth: 1)
        )
    }

    // MARK: Inline Feedback Banner

    private func feedbackBanner(_ fb: InlineFeedback) -> some View {
        let fg: Color
        let bg: Color
        let icon: String
        switch fb.tone {
        case .safe:
            fg = DahriTheme.safe
            bg = DahriTheme.safeTint
            icon = "checkmark.circle.fill"
        case .pending:
            fg = DahriTheme.pending
            bg = DahriTheme.pendingTint
            icon = "exclamationmark.circle.fill"
        case .blocked:
            fg = DahriTheme.blocked
            bg = DahriTheme.blockedTint
            icon = "xmark.octagon.fill"
        }

        return HStack(alignment: .top, spacing: 7) {
            Image(systemName: icon)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(fg)
                .padding(.top, 1)

            VStack(alignment: .leading, spacing: 2) {
                Text(fb.title)
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(DahriTheme.inkPrimary)
                Text(fb.detail)
                    .font(.system(size: 11))
                    .foregroundStyle(DahriTheme.inkSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                if let actionLabel = fb.actionLabel, let nextPath = fb.actionNextPath {
                    Button {
                        store.onOpenControlCenter?(nextPath)
                    } label: {
                        Text(actionLabel)
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundStyle(DahriTheme.accent)
                    }
                    .buttonStyle(.plain)
                    .padding(.top, 1)
                }
            }

            Spacer(minLength: 4)

            Button {
                store.dismissFeedback()
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(DahriTheme.inkMuted)
                    .frame(width: 18, height: 18)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(bg)
    }

    // MARK: Daemon-Down Calm Card

    private var daemonDownBody: some View {
        VStack(spacing: 14) {
            Spacer(minLength: 8)
            VStack(spacing: 10) {
                Image(systemName: "bolt.slash.circle")
                    .font(.system(size: 26, weight: .regular))
                    .foregroundStyle(DahriTheme.blocked)

                Text("따리에 연결할 수 없어요")
                    .font(.system(size: 13.5, weight: .semibold))
                    .foregroundStyle(DahriTheme.inkPrimary)

                Text("백그라운드 서비스가 멈춰 있어 정리할 파일을 불러오지 못했어요. 원본 파일은 바뀌지 않고 그대로 있어요.")
                    .font(.system(size: 12))
                    .foregroundStyle(DahriTheme.inkSecondary)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)

                HStack(spacing: 8) {
                    Button {
                        Task { await store.reconnectDaemon() }
                    } label: {
                        HStack(spacing: 5) {
                            if store.isReconnecting {
                                ProgressView()
                                    .controlSize(.mini)
                                    .scaleEffect(0.75)
                            } else {
                                Image(systemName: "arrow.trianglehead.2.clockwise")
                                    .font(.system(size: 11.5, weight: .medium))
                            }
                            Text(store.isReconnecting ? "연결하는 중…" : "다시 연결하기")
                                .font(.system(size: 12, weight: .medium))
                        }
                        .foregroundStyle(DahriTheme.accentInk)
                        .padding(.horizontal, 12)
                        .frame(height: 28)
                        .background(DahriTheme.accent, in: RoundedRectangle(cornerRadius: 6))
                    }
                    .buttonStyle(.plain)
                    .disabled(store.isReconnecting)

                    Button {
                        store.openLogsFolder()
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "doc.text")
                                .font(.system(size: 11.5, weight: .medium))
                            Text("로그 폴더 열기")
                                .font(.system(size: 12, weight: .medium))
                        }
                        .foregroundStyle(DahriTheme.inkPrimary)
                        .padding(.horizontal, 12)
                        .frame(height: 28)
                        .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 6))
                        .overlay(
                            RoundedRectangle(cornerRadius: 6)
                                .strokeBorder(DahriTheme.borderStrong, lineWidth: 1)
                        )
                    }
                    .buttonStyle(.plain)
                }
                .padding(.top, 4)
            }
            .padding(16)
            .frame(maxWidth: .infinity)
            .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 10))
            .overlay(
                RoundedRectangle(cornerRadius: 10)
                    .strokeBorder(DahriTheme.borderHairline, lineWidth: 1)
            )
            .padding(.horizontal, 14)
            Spacer(minLength: 8)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(DahriTheme.canvas)
    }

    // MARK: Top-3 Clamped Inbox Mini-Diffs

    private func unavailableRow(_ message: String) -> some View {
        HStack {
            Label(message, systemImage: "exclamationmark.triangle")
                .foregroundStyle(DahriTheme.pending)
            Spacer()
            Button("다시 시도", action: refresh).disabled(store.isRefreshing)
        }
        .font(.system(size: 12))
    }

    private var inboxSection: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 6) {
                Text("정리할 파일")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(DahriTheme.inkPrimary)

                if !store.inboxUnavailable && !store.isRefreshing {
                    Text("\(store.inboxItems.count)")
                        .font(.system(size: 11, weight: .semibold).monospacedDigit())
                        .foregroundStyle(store.inboxItems.isEmpty ? DahriTheme.inkMuted : DahriTheme.accent)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1)
                        .background(
                            store.inboxItems.isEmpty ? DahriTheme.subtle : DahriTheme.accentTint,
                            in: Capsule()
                        )
                }

                Spacer()

                if store.overflowInboxCount > 0 {
                    Button {
                        store.onOpenControlCenter?("/inbox")
                    } label: {
                        HStack(spacing: 2) {
                            Text("+\(store.overflowInboxCount)개 더 보기")
                                .font(.system(size: 11, weight: .medium).monospacedDigit())
                            Image(systemName: "chevron.right")
                                .font(.system(size: 9.5, weight: .semibold))
                        }
                        .foregroundStyle(DahriTheme.accent)
                    }
                    .buttonStyle(.plain)
                }
            }

            if store.isRefreshing && store.topThreeInbox.isEmpty {
                ProgressView("정리 제안을 불러오고 있어요")
            } else if store.inboxUnavailable {
                unavailableRow("정리 제안을 불러오지 못했어요.")
            } else if store.topThreeInbox.isEmpty {
                HStack(spacing: 10) {
                    Image(systemName: "tray")
                        .font(.system(size: 15, weight: .regular))
                        .foregroundStyle(DahriTheme.inkMuted)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("정리할 파일이 없어요")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(DahriTheme.inkPrimary)
                        Text("지정한 폴더에 새 파일이 생기면 여기에 정리 추천이 나타나요.")
                            .font(.system(size: 11))
                            .foregroundStyle(DahriTheme.inkSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 0)
                }
                .padding(10)
                .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                .overlay(
                    RoundedRectangle(cornerRadius: 8)
                        .strokeBorder(DahriTheme.borderHairline, lineWidth: 1)
                )
            } else {
                VStack(spacing: 6) {
                    ForEach(store.topThreeInbox) { item in
                        inboxRowCard(item)
                    }
                }
            }
        }
    }

    private func inboxRowCard(_ item: InboxItemDTO) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .center, spacing: 6) {
                Image(systemName: item.isImageFile ? "photo" : "doc.text")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(DahriTheme.inkSecondary)

                Text(item.primaryBasename)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(DahriTheme.inkPrimary)
                    .lineLimit(1)
                    .truncationMode(.middle)

                if item.plan.actions.count > 1 {
                    Text("외 \(item.plan.actions.count - 1)개")
                        .font(.system(size: 10.5, weight: .medium).monospacedDigit())
                        .foregroundStyle(DahriTheme.inkMuted)
                        .lineLimit(1)
                }

                Spacer(minLength: 4)

                if item.canOneClickApprove {
                    Button {
                        Task { await store.approveInboxItem(item) }
                    } label: {
                        HStack(spacing: 4) {
                            if store.approvingPlanId == item.plan_id {
                                ProgressView()
                                    .controlSize(.mini)
                                    .scaleEffect(0.7)
                            } else {
                                Image(systemName: "checkmark")
                                    .font(.system(size: 10, weight: .bold))
                            }
                            Text(store.approvingPlanId == item.plan_id ? "정리 중…" : "정리하기")
                                .font(.system(size: 11, weight: .semibold))
                        }
                        .foregroundStyle(DahriTheme.accentInk)
                        .padding(.horizontal, 9)
                        .frame(height: 28)
                        .background(DahriTheme.accent, in: RoundedRectangle(cornerRadius: 5))
                    }
                    .buttonStyle(.plain)
                    .disabled(store.approvingPlanId != nil || store.isUndoing || store.isRefreshing)
                } else {
                    Button {
                        store.onOpenControlCenter?("/?plan_id=\(item.plan_id)")
                    } label: {
                        Text("자세히 보기")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(
                                item.verdict.decision == "DENY" ? DahriTheme.blocked : DahriTheme.pending
                            )
                            .padding(.horizontal, 8)
                            .frame(height: 28)
                            .background(
                                item.verdict.decision == "DENY" ? DahriTheme.blockedTint : DahriTheme.pendingTint,
                                in: RoundedRectangle(cornerRadius: 5)
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 5)
                                    .strokeBorder(
                                        item.verdict.decision == "DENY" ? DahriTheme.blockedBorder : DahriTheme.pendingBorder,
                                        lineWidth: 1
                                    )
                            )
                    }
                    .buttonStyle(.plain)
                }
            }

            HStack(spacing: 5) {
                Image(systemName: "arrow.right")
                    .font(.system(size: 9.5, weight: .semibold))
                    .foregroundStyle(DahriTheme.inkMuted)

                Text(item.destinationSummaryKo)
                    .font(.system(size: 11))
                    .foregroundStyle(DahriTheme.inkSecondary)
                    .lineLimit(1)
                    .truncationMode(.tail)

                if let guarded = item.guardedBadgeLabel {
                    Text(guarded)
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(
                            item.verdict.decision == "DENY" ? DahriTheme.blocked : DahriTheme.pending
                        )
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1)
                        .background(
                            item.verdict.decision == "DENY" ? DahriTheme.blockedTint : DahriTheme.pendingTint,
                            in: RoundedRectangle(cornerRadius: 4)
                        )
                        .lineLimit(1)
                } else {
                    ForEach(item.previewTags, id: \.self) { tag in
                        Text("#\(tag)")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(DahriTheme.inkSecondary)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1)
                            .background(DahriTheme.subtle, in: RoundedRectangle(cornerRadius: 4))
                            .lineLimit(1)
                    }
                }

                Spacer(minLength: 0)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 8))
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(DahriTheme.borderHairline, lineWidth: 1)
        )
    }

    // MARK: Latest Verified Batch Inline 2-Step Undo

    private var latestVerifiedBatchSection: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack {
                Text("되돌릴 수 있는 최근 작업")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(DahriTheme.inkPrimary)
                Spacer()
                if let batch = store.latestVerifiedBatch {
                    Button {
                        store.onOpenControlCenter?("/ledger?tab=history&batch_id=\(batch.batch_id)")
                    } label: {
                        Text("정리 내역 보기")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(DahriTheme.inkSecondary)
                    }
                    .buttonStyle(.plain)
                }
            }

            if let batch = store.latestVerifiedBatch {
                let conversation = store.quick.conversation(forBatch: batch.batch_id)
                let isConfirming = conversation == nil && store.confirmingUndoBatchId == batch.batch_id

                VStack(alignment: .leading, spacing: 8) {
                    HStack(alignment: .center, spacing: 8) {
                        Image(systemName: "checkmark.seal.fill")
                            .font(.system(size: 13))
                            .foregroundStyle(DahriTheme.safe)

                        VStack(alignment: .leading, spacing: 2) {
                            Text(batch.displayTitle)
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(DahriTheme.inkPrimary)
                                .lineLimit(1)
                                .truncationMode(.tail)

                            HStack(spacing: 5) {
                                if batch.fileCount > 0 {
                                    Text("\(batch.fileCount)개 정리 완료")
                                        .font(.system(size: 10.5).monospacedDigit())
                                        .foregroundStyle(DahriTheme.inkSecondary)
                                } else {
                                    Text("정리 완료")
                                        .font(.system(size: 10.5))
                                        .foregroundStyle(DahriTheme.inkSecondary)
                                }
                                if let ts = batch.shortTimestampKo {
                                    Text("· \(ts)")
                                        .font(.system(size: 10.5).monospacedDigit())
                                        .foregroundStyle(DahriTheme.inkMuted)
                                }
                            }
                        }

                        Spacer(minLength: 4)

                        if let conversation {
                            Button("대화에서 확인") { store.quick.openResult(conversation) }
                                .disabled(store.quick.busy)
                        } else if !isConfirming {
                            Button {
                                store.confirmingUndoBatchId = batch.batch_id
                            } label: {
                                HStack(spacing: 4) {
                                    Image(systemName: "arrow.uturn.backward")
                                        .font(.system(size: 10.5, weight: .semibold))
                                    Text("되돌리기")
                                        .font(.system(size: 11, weight: .medium))
                                }
                                .foregroundStyle(DahriTheme.inkPrimary)
                                .padding(.horizontal, 8)
                                .frame(height: 28)
                                .background(DahriTheme.subtle, in: RoundedRectangle(cornerRadius: 6))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 6)
                                        .strokeBorder(DahriTheme.borderStrong, lineWidth: 1)
                                )
                            }
                            .buttonStyle(.plain)
                            .disabled(store.isUndoing || store.approvingPlanId != nil || store.isRefreshing)
                        }
                    }

                    if isConfirming {
                        HStack(spacing: 6) {
                            Text("원래 위치와 태그로 되돌릴까요?")
                                .font(.system(size: 11, weight: .medium))
                                .foregroundStyle(DahriTheme.inkPrimary)
                                .lineLimit(1)
                            Spacer(minLength: 4)
                            Button {
                                store.confirmingUndoBatchId = nil
                            } label: {
                                Text("닫기")
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(DahriTheme.inkSecondary)
                                    .padding(.horizontal, 8)
                                    .frame(height: 28)
                                    .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 5))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 5)
                                            .strokeBorder(DahriTheme.borderHairline, lineWidth: 1)
                                    )
                            }
                            .buttonStyle(.plain)
                            .disabled(store.isUndoing || store.approvingPlanId != nil || store.isRefreshing)

                            Button {
                                Task { await store.confirmUndo(batch) }
                            } label: {
                                HStack(spacing: 4) {
                                    if store.isUndoing {
                                        ProgressView()
                                            .controlSize(.mini)
                                            .scaleEffect(0.7)
                                    }
                                    Text("되돌리기")
                                        .font(.system(size: 11, weight: .semibold))
                                }
                                .foregroundStyle(DahriTheme.blocked)
                                .padding(.horizontal, 8)
                                .frame(height: 28)
                                .background(DahriTheme.blockedTint, in: RoundedRectangle(cornerRadius: 5))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 5)
                                        .strokeBorder(DahriTheme.blockedBorder, lineWidth: 1)
                                )
                            }
                            .buttonStyle(.plain)
                            .disabled(store.isUndoing || store.approvingPlanId != nil || store.isRefreshing)
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 6)
                        .background(DahriTheme.canvas, in: RoundedRectangle(cornerRadius: 6))
                        .overlay(
                            RoundedRectangle(cornerRadius: 6)
                                .strokeBorder(DahriTheme.blockedBorder, lineWidth: 1)
                        )
                    }
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 9)
                .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                .overlay(
                    RoundedRectangle(cornerRadius: 8)
                        .strokeBorder(DahriTheme.borderHairline, lineWidth: 1)
                )
            } else if store.isRefreshing {
                ProgressView("정리 내역을 불러오고 있어요")
            } else if store.ledgerUnavailable {
                unavailableRow("정리 내역을 불러오지 못했어요.")
            } else {
                HStack(spacing: 8) {
                    Image(systemName: "clock.arrow.circlepath")
                        .font(.system(size: 13))
                        .foregroundStyle(DahriTheme.inkMuted)
                    Text("아직 되돌릴 수 있는 정리 내역이 없어요.")
                        .font(.system(size: 11.5))
                        .foregroundStyle(DahriTheme.inkSecondary)
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 9)
                .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                .overlay(
                    RoundedRectangle(cornerRadius: 8)
                        .strokeBorder(DahriTheme.borderHairline, lineWidth: 1)
                )
            }
        }
    }

    // MARK: Footer

    private var footerSection: some View {
        HStack(spacing: 8) {
            Button {
                store.onOpenControlCenter?("/ledger?tab=governance")
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "slider.horizontal.3")
                        .font(.system(size: 11, weight: .medium))
                    Text("폴더 · 보호 설정")
                        .font(.system(size: 11.5, weight: .medium))
                }
                .foregroundStyle(DahriTheme.inkSecondary)
            }
            .buttonStyle(.plain)

            Spacer()

            Button {
                store.onQuitApp?()
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "power")
                        .font(.system(size: 10.5, weight: .medium))
                    Text("따리 종료")
                        .font(.system(size: 11.5, weight: .medium))
                }
                .foregroundStyle(DahriTheme.inkMuted)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 12)
        .frame(height: 36)
        .background(DahriTheme.shell)
    }
}

// MARK: - AppKit Delegate (NSStatusItem + NSPopover + Native WKWebView Control Center)

@MainActor
final class DahriAppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSPopoverDelegate, WKNavigationDelegate {
    private var statusItem: NSStatusItem?
    private var popover: NSPopover?
    private var outsideClickMonitor: Any?
    private var secondaryMenu: NSMenu?
    private var debugLoggingMenuItem: NSMenuItem?
    private var loginItem: NSMenuItem?
    private var stewardNotifier: StewardNotifier?
    private var navigationGeneration = 0
    private var mainWindow: NSWindow?
    private var webView: WKWebView?

    private let client: LoopbackDaemonClient
    private let processManager: DaemonProcessManager
    private let popoverStore: MenuBarPopoverStore
    private let bridge: ConversationBridge
    private let mascotIconController: MenuBarMascotIconController
    private let backgroundOnly: Bool

    override init() {
        let env = ProcessInfo.processInfo.environment
        let client = LoopbackDaemonClient(environment: env)
        let processManager = DaemonProcessManager(client: client, smokeTestMode: false, environment: env)
        let store = MenuBarPopoverStore(client: client, processManager: processManager)
        self.client = client
        self.processManager = processManager
        self.popoverStore = store
        self.bridge = ConversationBridge(client: client, session: store.quick.session)
        self.mascotIconController = MenuBarMascotIconController()
        self.backgroundOnly = env["DAHRI_BACKGROUND_ONLY"] == "1"
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMainMenu()
        setupPopover()
        setupSecondaryMenu()
        setupStatusBar()

        popoverStore.onCountsChanged = { [weak self] in self?.updateStatusItemTitle() }
        updateStatusItemTitle()
        bridge.onOrganizingChange = { [weak self] active in
            self?.popoverStore.windowOrganizing = active
        }
        popoverStore.onMascotActivityChange = { [weak self] busy in
            self?.mascotIconController.setBusy(busy)
        }
        popoverStore.onActionCompleted = { [weak self] in
            self?.mascotIconController.triggerCompletionWink()
        }
        popoverStore.onDebugLoggingChanged = { [weak self] _ in
            self?.syncDebugLoggingMenuState()
        }
        popoverStore.onOpenLogsFolder = { url in
            NSWorkspace.shared.open(url)
        }
        popoverStore.onOpenControlCenter = { [weak self] nextPath in
            self?.openControlCenter(nextPath: nextPath)
        }
        popoverStore.onQuitApp = {
            NSApp.terminate(nil)
        }

        // Install the notification delegate before returning from launch, including cold actions.
        stewardNotifier = StewardNotifier(
            client: client,
            ensureDaemonRunning: { [weak self] in
                guard let self else { return false }
                return await self.processManager.ensureDaemonRunning()
            },
            refreshStatus: { [weak self] in await self?.popoverStore.refreshStewardStatus() },
            onPermissionDenied: { [weak self] denied in self?.popoverStore.notificationPermissionDenied = denied },
            openInsights: { [weak self] path in self?.popoverStore.onOpenControlCenter?(path) }
        )
        let launchEvent = NSAppleEventManager.shared().currentAppleEvent
        let isLoginLaunch = launchEvent?.eventID == kAEOpenApplication &&
            launchEvent?.paramDescriptor(forKeyword: AEKeyword(keyAEPropData))?.enumCodeValue == keyAELaunchedAsLogInItem
        let silent = backgroundOnly || isLoginLaunch || notification.userInfo?[NSApplication.launchUserNotificationUserInfoKey] != nil
        Task { @MainActor in
            let ready = await self.processManager.ensureDaemonRunning()
            let openWindow = !silent && self.stewardNotifier?.handledLaunchAction != true
            self.stewardNotifier?.start(allowPermissionPrompt: openWindow)
            if ready && openWindow && navigationGeneration == 0 {
                self.openControlCenter(nextPath: "/")
            }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return false
    }

    func applicationWillTerminate(_ notification: Notification) {
        stopMonitoringPopover()
        popoverStore.quick.cancel()
        stewardNotifier?.stop()
        mascotIconController.stop()
        processManager.terminateSpawnedDaemon()
    }

    func windowWillClose(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
    }

    func applicationDidResignActive(_ notification: Notification) {
        popover?.performClose(nil)
    }

    @objc private func activeApplicationChanged(_ notification: Notification) {
        guard let app = notification.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication,
              app.processIdentifier != ProcessInfo.processInfo.processIdentifier else { return }
        popover?.performClose(nil)
    }

    @objc private func popoverLostFocus(_ notification: Notification) {
        guard let window = notification.object as? NSWindow,
              window === popover?.contentViewController?.view.window else { return }
        popover?.performClose(nil)
    }

    func popoverWillShow(_ notification: Notification) {
        NotificationCenter.default.addObserver(
            self, selector: #selector(popoverLostFocus(_:)), name: NSWindow.didResignKeyNotification, object: nil
        )
        // When another app stays active, Dahri won't receive a resign-active event.
        NSWorkspace.shared.notificationCenter.addObserver(
            self, selector: #selector(activeApplicationChanged(_:)),
            name: NSWorkspace.didActivateApplicationNotification, object: nil
        )
        outsideClickMonitor = NSEvent.addGlobalMonitorForEvents(
            matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown]
        ) { [weak self] _ in
            // A system-hosted menu bar may send mouse-down before our button's mouse-up.
            // Let the button handle that click once, or the popover will reopen.
            if let button = self?.statusItem?.button, let window = button.window,
               window.convertToScreen(button.convert(button.bounds, to: nil)).contains(NSEvent.mouseLocation) {
                return
            }
            self?.popover?.performClose(nil)
        }
        popoverStore.isPopoverVisible = true
        popoverStore.resetTransientConfirmations()
        Task { await stewardNotifier?.popoverOpened() }
        Task { @MainActor in
            await self.popoverStore.refreshAll()
        }
    }

    func popoverWillClose(_ notification: Notification) {
        stopMonitoringPopover()
    }

    func popoverDidClose(_ notification: Notification) {
        popoverStore.isPopoverVisible = false
        popoverStore.resetTransientConfirmations()
    }

    private func stopMonitoringPopover() {
        NotificationCenter.default.removeObserver(self, name: NSWindow.didResignKeyNotification, object: nil)
        NSWorkspace.shared.notificationCenter.removeObserver(
            self, name: NSWorkspace.didActivateApplicationNotification, object: nil
        )
        if let outsideClickMonitor {
            NSEvent.removeMonitor(outsideClickMonitor)
            self.outsideClickMonitor = nil
        }
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url, webView === self.webView,
              navigationAction.targetFrame?.isMainFrame == true, bridge.allowsNavigation(url) else {
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        bridge.resetDocument()
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        bridge.resetDocument(keepPending: true)
    }

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(
            NSMenuItem(title: "따리 열기", action: #selector(handleOpenControlCenter), keyEquivalent: "o")
        )
        appMenu.addItem(.separator())
        appMenu.addItem(
            NSMenuItem(title: "따리 종료", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        )
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(NSMenuItem(title: "Undo", action: Selector(("undo:")), keyEquivalent: "z"))
        editMenu.addItem(.separator())
        editMenu.addItem(NSMenuItem(title: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x"))
        editMenu.addItem(NSMenuItem(title: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c"))
        editMenu.addItem(NSMenuItem(title: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v"))
        editMenu.addItem(NSMenuItem(title: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"))
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        let windowMenuItem = NSMenuItem()
        let windowMenu = NSMenu(title: "Window")
        windowMenu.addItem(NSMenuItem(title: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"))
        windowMenu.addItem(NSMenuItem(title: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m"))
        windowMenuItem.submenu = windowMenu
        mainMenu.addItem(windowMenuItem)

        NSApp.mainMenu = mainMenu
    }

    private func setupPopover() {
        let pop = NSPopover()
        pop.contentSize = NSSize(width: 360, height: 280)
        pop.behavior = .transient
        pop.animates = true
        pop.delegate = self
        let hosting = NSHostingController(
            rootView: MenuBarPopoverView(store: popoverStore)
        )
        popoverStore.onPopoverSizeChanged = { [weak pop] size in
            if pop?.contentSize != size { pop?.contentSize = size }
        }
        pop.contentViewController = hosting
        self.popover = pop
    }

    private func setupSecondaryMenu() {
        let menu = NSMenu()

        let openItem = NSMenuItem(
            title: "따리 열기",
            action: #selector(handleOpenControlCenter),
            keyEquivalent: "o"
        )
        openItem.target = self
        menu.addItem(openItem)

        let govItem = NSMenuItem(
            title: "폴더 · 보호 설정",
            action: #selector(handleOpenGovernance),
            keyEquivalent: ""
        )
        govItem.target = self
        menu.addItem(govItem)

        let browserItem = NSMenuItem(
            title: "브라우저에서 열기",
            action: #selector(handleOpenInBrowser),
            keyEquivalent: "b"
        )
        browserItem.target = self
        menu.addItem(browserItem)

        if isRunningInsideAppBundle {
            let toggle = NSMenuItem(title: "로그인 시 따리 열기", action: #selector(toggleLoginItem), keyEquivalent: "")
            toggle.target = self
            menu.addItem(toggle)
            loginItem = toggle
            syncLoginItem()
        }

        menu.addItem(.separator())
        menu.addItem(.sectionHeader(title: "개발자"))

        let debugLoggingItem = NSMenuItem(
            title: "개발자 디버그 로깅",
            action: #selector(handleToggleDebugLogging),
            keyEquivalent: ""
        )
        debugLoggingItem.target = self
        debugLoggingItem.state = processManager.debugLoggingEnabled ? .on : .off
        menu.addItem(debugLoggingItem)
        self.debugLoggingMenuItem = debugLoggingItem

        let liveLogsItem = NSMenuItem(
            title: "실시간 디버그 로그 열기",
            action: #selector(handleOpenLiveDebugLogs),
            keyEquivalent: ""
        )
        liveLogsItem.target = self
        menu.addItem(liveLogsItem)

        let revealLogFileItem = NSMenuItem(
            title: "Finder에서 로그 파일 보기",
            action: #selector(handleRevealDebugLogInFinder),
            keyEquivalent: ""
        )
        revealLogFileItem.target = self
        menu.addItem(revealLogFileItem)

        menu.addItem(.separator())

        let quitItem = NSMenuItem(
            title: "따리 종료",
            action: #selector(NSApplication.terminate(_:)),
            keyEquivalent: "q"
        )
        menu.addItem(quitItem)

        self.secondaryMenu = menu
    }

    private func applyStatusBarPresentation(_ presentation: StatusBarPresentation, to btn: NSStatusBarButton) {
        btn.imagePosition = presentation.title.isEmpty ? .imageOnly : .imageLeading
        btn.font = .monospacedDigitSystemFont(ofSize: 12, weight: .semibold)
        btn.title = presentation.title
        btn.toolTip = presentation.toolTip
        btn.setAccessibilityLabel(presentation.accessibilityLabel)
        NSApp.dockTile.badgeLabel = presentation.badgeLabel
    }

    private func setupStatusBar() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let btn = item.button {
            mascotIconController.attach(to: btn)
            btn.target = self
            btn.action = #selector(handleStatusItemClick(_:))
            btn.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
        self.statusItem = item
    }

    private func updateStatusItemTitle() {
        guard let btn = statusItem?.button else { return }
        applyStatusBarPresentation(popoverStore.statusPresentation, to: btn)
    }

    private func syncLoginItem() {
        guard isRunningInsideAppBundle, let loginItem else { return }
        let status = SMAppService.mainApp.status
        loginItem.state = status == .enabled ? .on : (status == .requiresApproval ? .mixed : .off)
        loginItem.title = status == .requiresApproval ? "로그인 시 따리 열기 · 승인 필요" : "로그인 시 따리 열기"
    }

    @objc private func toggleLoginItem() {
        guard isRunningInsideAppBundle else { return }
        let service = SMAppService.mainApp
        do {
            switch service.status {
            case .enabled: try service.unregister()
            case .requiresApproval: SMAppService.openSystemSettingsLoginItems()
            default:
                try service.register()
                if service.status == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
            }
        } catch {
            let alert = NSAlert()
            alert.messageText = "로그인 항목을 바꾸지 못했어요"
            alert.informativeText = "시스템 설정의 일반 > 로그인 항목에서 따리의 상태를 확인해 주세요."
            alert.addButton(withTitle: "확인")
            alert.runModal()
        }
        syncLoginItem()
    }

    @objc private func handleStatusItemClick(_ sender: AnyObject?) {
        guard let btn = statusItem?.button else { return }
        // Supersede launch-time auto-open and any pending window bootstrap.
        navigationGeneration += 1
        if let event = NSApp.currentEvent,
           event.type == .rightMouseUp
           || (event.type == .leftMouseUp && event.modifierFlags.contains(.control))
        {
            popover?.performClose(nil)
            syncDebugLoggingMenuState()
            syncLoginItem()
            secondaryMenu?.popUp(
                positioning: nil,
                at: NSPoint(x: 0, y: btn.bounds.height + 4),
                in: btn
            )
            return
        }
        togglePopover(relativeTo: btn)
    }

    private func togglePopover(relativeTo button: NSStatusBarButton) {
        guard let popover else { return }
        if popover.isShown {
            popover.performClose(nil)
        } else {
            popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
            popover.contentViewController?.view.window?.makeKey()
        }
    }

    private func openControlCenter(nextPath: String) {
        popover?.performClose(nil)
        navigationGeneration += 1
        let generation = navigationGeneration
        Task { @MainActor in
            guard generation == self.navigationGeneration else { return }
            await self.showNativeControlCenter(nextPath: nextPath, generation: generation)
        }
    }

    private func showNativeControlCenter(nextPath: String, generation: Int) async {
        let path = ConversationBridge.allowedRoute(nextPath) ? nextPath : "/"
        if await bridge.reuse(path: path) {
            if generation == navigationGeneration { presentWindow() }
            return
        }
        guard generation == navigationGeneration else { return }
        guard let url = await processManager.bootstrapURL(nextPath: path) else {
            if generation == navigationGeneration { popoverStore.daemonReachable = false }
            return
        }

        guard generation == navigationGeneration else { return }
        if mainWindow == nil {
            let config = WKWebViewConfiguration()
            config.websiteDataStore = .default()
            config.userContentController.addScriptMessageHandler(bridge, contentWorld: .page, name: ConversationBridge.name)
            let wv = WKWebView(frame: .zero, configuration: config)
            bridge.webView = wv
            wv.navigationDelegate = self

            let win = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1360, height: 860),
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered,
                defer: false
            )
            win.minSize = NSSize(width: 960, height: 680)
            win.title = "따리 (Dahri)"
            win.isReleasedWhenClosed = false
            win.delegate = self
            win.contentView = wv
            win.center()

            self.webView = wv
            self.mainWindow = win
        }

        bridge.resetDocument()
        webView?.load(URLRequest(url: url))
        presentWindow()
    }

    private func presentWindow() {
        NSApp.setActivationPolicy(.regular)
        updateStatusItemTitle()
        mainWindow?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func handleOpenControlCenter() {
        openControlCenter(nextPath: "/")
    }

    @objc private func handleOpenGovernance() {
        openControlCenter(nextPath: "/ledger?tab=governance")
    }

    @objc private func handleOpenInBrowser() {
        popover?.performClose(nil)
        Task { @MainActor in
            if let url = await self.processManager.bootstrapURL(nextPath: "/") {
                NSWorkspace.shared.open(url)
            }
        }
    }

    private func syncDebugLoggingMenuState() {
        debugLoggingMenuItem?.state = popoverStore.debugLoggingEnabled ? .on : .off
    }

    @objc private func handleToggleDebugLogging() {
        popoverStore.toggleDebugLogging()
    }

    @objc private func handleOpenLiveDebugLogs() {
        openControlCenter(nextPath: "/?dev=1&logs=1")
    }

    @objc private func handleRevealDebugLogInFinder() {
        popover?.performClose(nil)
        let logURL = processManager.debugLogFileURL
        if FileManager.default.fileExists(atPath: logURL.path) {
            NSWorkspace.shared.activateFileViewerSelecting([logURL])
        } else {
            let logsDir = processManager.logsDirectory
            try? FileManager.default.createDirectory(at: logsDir, withIntermediateDirectories: true)
            NSWorkspace.shared.open(logsDir)
        }
    }
}

// MARK: - Entry Point (Headless --smoke-test Safe Before Any AppKit/WindowServer Call)

@main
enum MenuBarLauncherMain {
    @MainActor static func main() {
        let env = ProcessInfo.processInfo.environment
        let isSmokeTest = CommandLine.arguments.contains("--smoke-test") || env["DAHRI_SMOKE_TEST"] == "1"
        if isSmokeTest {
            let client = LoopbackDaemonClient(environment: env)
            let manager = DaemonProcessManager(client: client, smokeTestMode: true, environment: env)
            Task { @MainActor in
                await manager.runSmokeTestAndExit()
            }
            dispatchMain()
        }

        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let delegate = DahriAppDelegate()
        app.delegate = delegate
        app.run()
    }
}
