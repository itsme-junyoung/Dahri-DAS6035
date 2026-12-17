import Foundation
import Observation

@MainActor
@Observable
public final class QuickConversation {
    public let session = ConversationSession()
    private let client: any DahriDaemonClient
    private var refreshGeneration = 0
    private var request: Task<Void, Never>?
    public private(set) var items: [StewardInsightDTO] = []
    public private(set) var insight: StewardInsightDTO?
    public private(set) var eligibleKeys: [String]?
    public private(set) var readFailed = false
    public private(set) var actionPending = false
    public private(set) var errorText: String?
    @ObservationIgnored public var open: ((String) -> Void)?
    @ObservationIgnored public var refreshStatus: (() async -> Void)?

    public init(client: any DahriDaemonClient) {
        self.client = client
        session.onSessionReplaced = { [weak self] in
            self?.cancel()
            self?.errorText = nil
        }
    }

    public var waiting: Bool { request != nil }
    public var hasConversation: Bool { !thread.draft.isEmpty || !thread.messages.isEmpty }
    public var busy: Bool { waiting || actionPending }

    // An arriving suggestion never creates a conversation or replaces a draft.
    public var thread: ConversationThread {
        let state = session.state
        if let active = state.active, active.hasWork || active.id != "chat:home" { return active }
        if let insight, insight.personal { return state.thread(for: insight) }
        return state.active ?? ConversationThread(id: "chat:home", title: "새 대화")
    }

    public func conversation(forBatch id: String) -> ConversationThread? {
        session.state.threads.first { $0.batchId == id }
    }

    public var choiceCount: Int? {
        guard let insight, insight.screenshots, let eligibleKeys else { return nil }
        let selected = session.state.thread(for: insight).selectedKeys
        return selected.map { Set($0).intersection(eligibleKeys).count } ?? eligibleKeys.count
    }

    public func edit(_ value: String) {
        var current = thread
        guard current.draft != value else { return }
        if current.insightId == nil && current.draft.isEmpty && (1...2).contains(value.count) {
            Task { await client.prepareChat() }
        }
        current.draft = value
        errorText = nil
        session.update(current)
    }

    public func refresh() async {
        refreshGeneration += 1
        let generation = refreshGeneration
        let pinnedID = session.state.active?.insightId ?? insight?.id
        var failed = false
        var active: [StewardInsightDTO] = []
        do { active = try await client.fetchPopoverInsights() }
        catch { failed = true }
        var pinned = active.first { $0.id == pinnedID }
        if let pinnedID, pinned == nil {
            do { pinned = try await client.fetchInsight(pinnedID) }
            catch { failed = true }
        }
        guard generation == refreshGeneration else { return }
        items = active
        readFailed = failed
        insight = StewardInsightDTO.preferred(active: active, pinned: pinned)
        eligibleKeys = nil
        if let insight, insight.screenshots {
            let keys = try? await client.reviewKeys(insight)
            guard generation == refreshGeneration else { return }
            eligibleKeys = keys
            if keys == nil { readFailed = true }
        }
    }

    public func changeSnooze(_ item: StewardInsightDTO) async {
        guard item.personal, !item.urgent, item.id == insight?.id, !busy else { return }
        await applySnooze(item)
    }

    @discardableResult
    private func applySnooze(_ item: StewardInsightDTO) async -> Bool {
        actionPending = true
        defer { actionPending = false }
        refreshGeneration += 1
        errorText = nil
        do {
            let changed = try await client.applyPersonalAction(item.snoozed ? .unsnooze : .snooze, id: item.id)
            refreshGeneration += 1
            if insight?.id == changed.id { insight = changed }
            if changed.snoozed {
                items.removeAll { $0.id == changed.id }
            } else if !items.contains(where: { $0.id == changed.id }) {
                items.insert(changed, at: 0)
            }
            await refreshStatus?()
            return true
        } catch {
            if item.snoozed, case LoopbackError.api(_, let dto) = error,
               dto.resolvedSubcode == "E_RECIPE_PREVIEW_MISMATCH"
            {
                errorText = "이전 항목을 모두 확인할 수 없어 보류를 유지해요. 폴더 연결을 확인해 주세요."
            } else {
                errorText = "보류 상태를 확인하지 못했어요. 알림을 다시 확인해 주세요."
            }
            await refreshStatus?()
            await refresh()
            return false
        }
    }

    public func continueInWindow(review item: StewardInsightDTO? = nil) {
        if let item, item.isAppRemnants {
            open?("/storage?tab=apps")
            return
        }
        if let item, !item.screenshots {
            open?("/insights?id=\(item.id)")
            return
        }
        var current = item.map { session.state.thread(for: $0) } ?? thread
        current.review = item != nil
        if item != nil, current.selectedKeys == nil { current.selectedKeys = eligibleKeys }
        session.update(current, handoff: true)
        inspectIfNeeded(current.insightId)
        open?("/")
    }

    public func openControlCenter(_ path: String) {
        open?(path)
    }

    public func openCareProposal(_ proposalId: String) {
        guard !busy, !proposalId.isEmpty else { return }
        var current = thread
        current.careItemId = proposalId
        current.careDetailOpen = true
        session.update(current, handoff: true)
        open?("/")
    }

    public func openResult(_ thread: ConversationThread) {
        guard thread.batchId != nil else { return }
        var result = thread
        result.review = false
        session.update(result, handoff: true)
        open?("/")
    }

    private func inspectIfNeeded(_ id: String?) {
        if let insight, insight.id == id, insight.personal,
           !insight.snoozed, insight.status != "seen"
        {
            Task {
                guard let changed = try? await client.applyPersonalAction(.inspect, id: insight.id) else {
                    if self.insight?.id == id { readFailed = true }
                    await refreshStatus?()
                    return
                }
                if self.insight?.id == changed.id, !actionPending, self.insight?.snoozed != true {
                    self.insight = changed
                }
                await refreshStatus?()
            }
        }
    }

    public func cancel() {
        request?.cancel()
        request = nil
    }

    public func send(_ prompt: String? = nil, fileID: String? = nil) {
        let current = thread
        let question = (prompt ?? current.draft).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !busy, !question.isEmpty else { return }
        guard question.unicodeScalars.count <= 2000 else {
            errorText = "질문을 2,000자 이내로 줄여 주세요."
            return
        }
        let version = session.state.version
        let order = eligibleKeys
        errorText = nil
        request = Task {
            defer { if !Task.isCancelled { request = nil } }
            guard !Task.isCancelled else { return }
            do {
                let reply = try await client.ask(question, thread: current, fileID: fileID)
                guard !Task.isCancelled, session.state.version == version, thread.id == current.id else { return }
                if reply.kind == .unavailable {
                    errorText = reply.text
                    return
                }
                var updated = current
                var text = reply.text
                if reply.kind == .snooze {
                    guard let insight, insight.personal, !insight.urgent, insight.id == current.insightId, !insight.snoozed else {
                        errorText = "현재 알림의 보류 상태를 다시 확인해 주세요."
                        return
                    }
                    guard await applySnooze(insight), !Task.isCancelled, session.state.version == version else { return }
                    text = "이 저장 공간 알림을 하루 미뤘어요."
                }
                if reply.kind == .search, current.displayedKeys != nil { updated.displayedKeys = [] }
                if reply.kind == .selection {
                    guard let insight, current.insightId == insight.id, insight.screenshots,
                          let order, order == eligibleKeys,
                          current.displayedKeys == nil || current.displayedKeys == order,
                          let keys = reply.selected_keys, Set(keys).isSubset(of: order) else {
                        errorText = "사진 목록이 바뀌었어요. 다시 확인해 주세요."
                        return
                    }
                    updated.selectedKeys = keys
                    updated.keepOriginalName = reply.keep_original_name ?? current.keepOriginalName
                }
                var handoff = reply.kind == .settings
                if let proposalId = reply.proposal_id, !proposalId.isEmpty {
                    updated.careItemId = proposalId
                    updated.careDetailOpen = true
                    handoff = true
                } else if let proposalId = reply.reading?.proposal_id, !proposalId.isEmpty {
                    updated.careItemId = proposalId
                }
                if reply.kind == .review {
                    if let insight, insight.id == current.insightId, insight.screenshots {
                        updated.review = true
                        if updated.selectedKeys == nil { updated.selectedKeys = eligibleKeys }
                        inspectIfNeeded(insight.id)
                        handoff = true
                    } else {
                        text = "사이드바의 ‘알림’에서 옮길 사진을 먼저 골라 주세요."
                    }
                }
                if prompt == nil { updated.draft = "" }
                updated.append(question: question, answer: .init(role: .assistant, text: text, hits: reply.hits,
                                                                reading: reply.reading, follow_up: reply.follow_up))
                session.update(updated, settings: reply.kind == .settings, handoff: handoff)
                if handoff { open?("/") }
            } catch {
                guard !Task.isCancelled, session.state.version == version else { return }
                errorText = "답을 받지 못했어요. 연결을 확인하고 다시 보내 주세요."
            }
        }
    }
}
