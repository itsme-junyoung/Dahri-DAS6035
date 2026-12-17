import Foundation
import Observation

// Shared with the app window. No disk cache, URL parameters or notification payloads.
public struct ConversationHit: Codable, Sendable, Equatable {
    public let file_id: String
    public let basename_nfc: String
    public let path: String

    public init(file_id: String, basename_nfc: String, path: String) {
        self.file_id = file_id
        self.basename_nfc = basename_nfc
        self.path = path
    }
}

// Retain the server reference across window handoffs. Values and times are already
// rendered in the reply. Neither client sends measurements back to the server.
public struct ConversationReading: Codable, Sendable, Equatable {
    public let id: String
    public let metric: String
    public let measured_at: String
    public let next_step: String
    public let proposal_id: String?
    public var space_intent: Bool? = nil
    public var health_score: Int? = nil
    public var bottleneck_level: String? = nil
    public var bottleneck_summary_ko: String? = nil
    public var causal_summary_ko: String? = nil
    public var top_memory_groups: [String]? = nil
    public var os_daemon_flags: [String]? = nil
    public var dangling_launch_agents: [String]? = nil
    public var process_alerts: [String]? = nil
    public var recommended_tab: String? = nil

    public init(
        id: String,
        metric: String,
        measured_at: String,
        next_step: String,
        proposal_id: String?,
        space_intent: Bool? = nil,
        health_score: Int? = nil,
        bottleneck_level: String? = nil,
        bottleneck_summary_ko: String? = nil,
        causal_summary_ko: String? = nil,
        top_memory_groups: [String]? = nil,
        os_daemon_flags: [String]? = nil,
        dangling_launch_agents: [String]? = nil,
        process_alerts: [String]? = nil,
        recommended_tab: String? = nil
    ) {
        self.id = id
        self.metric = metric
        self.measured_at = measured_at
        self.next_step = next_step
        self.proposal_id = proposal_id
        self.space_intent = space_intent
        self.health_score = health_score
        self.bottleneck_level = bottleneck_level
        self.bottleneck_summary_ko = bottleneck_summary_ko
        self.causal_summary_ko = causal_summary_ko
        self.top_memory_groups = top_memory_groups
        self.os_daemon_flags = os_daemon_flags
        self.dangling_launch_agents = dangling_launch_agents
        self.process_alerts = process_alerts
        self.recommended_tab = recommended_tab
    }
}

public struct ConversationMessage: Codable, Sendable, Equatable {
    public enum Role: String, Codable, Sendable { case user, assistant }

    public let role: Role
    public let text: String
    public var hits: [ConversationHit]?
    public var sentAt: String?
    public var reading: ConversationReading?
    public var follow_up: String?

    public init(
        role: Role,
        text: String,
        hits: [ConversationHit]? = nil,
        sentAt: String? = nil,
        reading: ConversationReading? = nil,
        follow_up: String? = nil
    ) {
        self.role = role
        self.text = text
        self.hits = hits
        self.sentAt = sentAt
        self.reading = reading
        self.follow_up = follow_up
    }
}

public struct ConversationThread: Codable, Sendable, Equatable, Identifiable {
    public let id: String
    public var insightId: String?
    public var title: String
    public var draft = ""
    public var messages: [ConversationMessage] = []
    // Only the window can establish numbered rows. The menu's key list alone has no numbers.
    public var displayedKeys: [String]?
    public var selectedKeys: [String]?
    public var keepOriginalName: Bool?
    public var destination: String?
    public var review = false
    public var batchId: String?
    public var resultText: String?
    public var careItemId: String?
    public var careDetailOpen: Bool?

    public init(
        id: String,
        insightId: String? = nil,
        title: String,
        draft: String = "",
        messages: [ConversationMessage] = [],
        displayedKeys: [String]? = nil,
        selectedKeys: [String]? = nil,
        keepOriginalName: Bool? = nil,
        destination: String? = nil,
        review: Bool = false,
        batchId: String? = nil,
        resultText: String? = nil,
        careItemId: String? = nil,
        careDetailOpen: Bool? = nil
    ) {
        self.id = id
        self.insightId = insightId
        self.title = title
        self.draft = draft
        self.messages = messages
        self.displayedKeys = displayedKeys
        self.selectedKeys = selectedKeys
        self.keepOriginalName = keepOriginalName
        self.destination = destination
        self.review = review
        self.batchId = batchId
        self.resultText = resultText
        self.careItemId = careItemId
        self.careDetailOpen = careDetailOpen
    }

    public var hasWork: Bool {
        insightId != nil || !draft.isEmpty || !messages.isEmpty || batchId != nil || careItemId != nil
    }

    // A separate ledger undo can change the outcome. The window rechecks this batch.
    public var resultPrompt: String? { batchId != nil && resultText != nil ? "사진 정리 결과 확인" : nil }

    public mutating func append(question: String, answer: ConversationMessage) {
        if messages.isEmpty && insightId == nil { title = String(question.prefix(32)) }
        // A newer answer takes the compact receipt's place. Keep the exact
        // batch reference so the full window can still check it and offer undo.
        resultText = nil
        var answer = answer
        if answer.sentAt == nil {
            answer.sentAt = Date.now.ISO8601Format(.init(includingFractionalSeconds: true))
        }
        messages.append(.init(role: .user, text: question, sentAt: answer.sentAt))
        messages.append(answer)
        messages = Array(messages.suffix(24))
    }
}

public struct ConversationSnapshot: Codable, Sendable, Equatable {
    public var version = 0
    public var activeId = ""
    public var threads: [ConversationThread] = []
    public var presentedAtByItemId: [String: Double]?
    public var settings: Bool?

    public init(
        version: Int = 0,
        activeId: String = "",
        threads: [ConversationThread] = [],
        presentedAtByItemId: [String: Double]? = nil,
        settings: Bool? = nil
    ) {
        self.version = version
        self.activeId = activeId
        self.threads = threads
        self.presentedAtByItemId = presentedAtByItemId
        self.settings = settings
    }

    public var active: ConversationThread? { threads.first { $0.id == activeId } }

    public func thread(for insight: StewardInsightDTO) -> ConversationThread {
        threads.first { $0.insightId == insight.id }
            ?? ConversationThread(id: "insight:" + insight.id, insightId: insight.id, title: insight.screenshots ? "스크린샷 정리" : insight.title_ko)
    }

    public var isValid: Bool {
        guard threads.count <= 16, Set(threads.map(\.id)).count == threads.count,
              threads.isEmpty ? activeId.isEmpty : active != nil else { return false }
        if let presented = presentedAtByItemId {
            guard presented.count <= 128,
                  presented.values.allSatisfy({ $0.isFinite && $0 > 0 })
            else {
                return false
            }
        }
        return threads.allSatisfy { thread in
            guard thread.messages.count <= 24 else { return false }
            if let careId = thread.careItemId, !Self.validIdentifier(careId) { return false }
            if let id = thread.insightId {
                return thread.id == "insight:" + id && Self.validIdentifier(id)
            }
            return thread.id.hasPrefix("chat:") && Self.validIdentifier(String(thread.id.dropFirst(5)))
        }
    }

    public static func validIdentifier(_ id: String) -> Bool {
        id.wholeMatch(of: /[A-Za-z0-9._-]{1,64}/) != nil && !id.contains("..") && id != "."
    }

    public func object(conflict: Bool = false) throws -> [String: Any] {
        let json = try JSONEncoder().encode(self)
        guard var value = try JSONSerialization.jsonObject(with: json) as? [String: Any] else {
            throw LoopbackError.decodeFailed
        }
        if conflict { value["conflict"] = true }
        return value
    }
}

@MainActor
@Observable
public final class ConversationSession {
    public private(set) var state = ConversationSnapshot()
    private var profile: String?
    @ObservationIgnored public var onNativeChange: (() -> Void)?
    @ObservationIgnored public var onSessionReplaced: (() -> Void)?

    public init() {}

    // A save is an atomic compare-and-swap across the two views. Never replay an old
    // draft or a late selection over the authoritative version.
    public func saveFromWindow(_ incoming: ConversationSnapshot) throws -> [String: Any] {
        guard incoming.version == state.version else { return try state.object(conflict: true) }
        guard incoming.isValid else { throw LoopbackError.decodeFailed }
        var next = incoming
        next.version += 1
        next.settings = nil
        if !(next.threads.isEmpty && (next.presentedAtByItemId?.isEmpty ?? true)),
           let existing = state.presentedAtByItemId, !existing.isEmpty
        {
            var merged = existing
            if let incomingPresented = next.presentedAtByItemId {
                merged.merge(incomingPresented) { _, new in new }
            }
            if merged.count <= 128 {
                next.presentedAtByItemId = merged
            }
        }
        // The window also hears profile_changed directly. Its reset precedes
        // the next popover health read, which must not clear a new draft again.
        if next.threads.isEmpty { profile = nil }
        state = next
        onSessionReplaced?()
        return try next.object()
    }

    public func update(_ thread: ConversationThread, settings: Bool = false, handoff: Bool = false) {
        var next = state
        next.threads.removeAll { $0.id == thread.id }
        next.threads.insert(thread, at: 0)
        next.threads = Array(next.threads.prefix(16))
        next.activeId = thread.id
        next.settings = settings ? true : nil
        next.version += 1
        state = next
        // An explicit handoff sends state once, together with SPA navigation.
        if !handoff { onNativeChange?() }
    }

    public func observeProfile(_ id: String) {
        defer { profile = id }
        guard let profile, profile != id else { return }
        state = ConversationSnapshot(version: state.version + 1)
        onSessionReplaced?()
        onNativeChange?()
    }
}
