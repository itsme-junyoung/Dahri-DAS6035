/// Keep the 18 pt template intact. The menu and Dock show the same unread count.
public struct StatusBarPresentation: Equatable, Sendable {
    public let title: String
    public let toolTip: String
    public let alertLabel: String
    public var accessibilityLabel: String { toolTip }
    public var badgeLabel: String? { title.isEmpty ? nil : title }

    public static func make(inboxCount: Int, newsCount: Int?) -> StatusBarPresentation {
        let count = newsCount.flatMap { $0 >= 0 ? $0 : nil }
        let title = count.map { $0 == 0 ? "" : $0 > 99 ? "99+" : String($0) } ?? ""
        let alerts = count.map { "읽지 않은 알림 \($0)건" } ?? "알림 수 확인 불가"
        let proposals = inboxCount > 0 ? " · 정리 제안 \(inboxCount)건" : ""
        return .init(title: title, toolTip: "다리 · \(alerts)\(proposals)", alertLabel: alerts)
    }
}
