import MenuBarCore
import SwiftUI

struct MacGlance {
    let title: String?
    let memoryUsage: String
    let measuredAt: Date

    struct Storage {
        let free: String
        let usedFraction: Double

        var usage: String {
            let percent = Int((usedFraction * 100).rounded())
            if percent == 0 && usedFraction > 0 { return "1% 미만 사용" }
            if percent == 100 && usedFraction < 1 { return "99% 초과 사용" }
            return "\(percent)% 사용"
        }

        init?(_ summary: MaintenanceStatusSummaryDTO) {
            guard let free = summary.disk_free_bytes, let total = summary.disk_total_bytes,
                  total > 0, (0...total).contains(free) else { return nil }
            self.free = free.formatted(.byteCount(style: .file, spellsOutZero: false).locale(Locale(identifier: "ko_KR")))
            usedFraction = Double(total - free) / Double(total)
        }
    }

    let storage: Storage?

    func relativeTime(at now: Date) -> String {
        let seconds = Int(now.timeIntervalSince(measuredAt))
        if seconds >= 604800 { return "\(seconds / 604800)주 전" }
        if seconds >= 86400 { return "\(seconds / 86400)일 전" }
        if seconds >= 3600 { return "\(seconds / 3600)시간 전" }
        if seconds >= 60 { return "\(seconds / 60)분 전" }
        return "방금"
    }

    init?(_ summary: MaintenanceStatusSummaryDTO?, now: Date = .now) {
        guard let summary, summary.source == "swift",
              let score = summary.health_score, (0...100).contains(score),
              let level = summary.bottleneck_level, ["calm", "watch", "urgent"].contains(level),
              let date = parseDaemonTimestamp(summary.captured_at), date <= now
        else { return nil }
        measuredAt = date
        storage = Storage(summary)
        if let used = summary.memory_used_bytes, let total = summary.memory_total_bytes,
           total > 0, (0...total).contains(used) {
            func gib(_ bytes: Int64) -> String {
                (Double(bytes) / 1_073_741_824).formatted(.number.precision(.fractionLength(0...1))) + "GiB"
            }
            memoryUsage = "메모리 사용량 \(gib(used)) / \(gib(total))"
        } else {
            memoryUsage = "메모리 사용량 미확인"
        }

        // Server summaries may contain process names. Only surface structured observations.
        if summary.memory_pressure == "critical" {
            title = "메모리 여유가 거의 없었어요"
        } else if summary.thermal_state == "critical" {
            title = "Mac이 매우 뜨거웠어요"
        } else if level == "urgent" {
            title = "Mac 상태를 바로 확인해 주세요"
        } else if summary.thermal_state == "serious" {
            title = "Mac이 많이 뜨거웠어요"
        } else if summary.memory_pressure == "warn" {
            title = "메모리 여유가 적었어요"
        } else if level == "watch" {
            title = "Mac 상태를 살펴보세요"
        } else if storage != nil {
            title = nil // The usage bar already names the measured amount.
        } else if summary.memory_pressure == "normal" {
            title = "저장 공간 미확인"
        } else {
            return nil
        }
    }
}

/// A single suggestion and the latest answer. Longer history and all file review
/// belong to the same conversation in the app window.
struct QuickConversationView: View {
    let model: QuickConversation
    let maintenance: MaintenanceStatusSummaryDTO?
    let activity: MenuActivity?
    let refreshing: Bool
    let visible: Bool
    let showChat: Bool
    let statusMissing: Bool
    let retry: () -> Void
    @State private var more = false
    @State private var showingSuggestion = false
    @State private var contentHeight: CGFloat = 106
    @FocusState private var composing: Bool

    private var hasResults: Bool {
        model.thread.resultPrompt == nil && model.thread.messages.last?.hits?.isEmpty == false
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if let item = model.insight, item.urgent { suggestion(item) }
                    if let error = model.errorText {
                        Text(error).foregroundStyle(DahriTheme.blocked)
                    }
                    if model.readFailed || (!refreshing && statusMissing) {
                        HStack {
                            Text("알림을 모두 확인하지 못했어요.").foregroundStyle(DahriTheme.pending)
                            Spacer()
                            Button("다시 시도", action: retry).disabled(refreshing)
                        }
                    }
                    if let prompt = model.thread.resultPrompt {
                        Button(prompt) { model.openResult(model.thread) }
                    }
                    if showChat, !showingSuggestion, model.thread.resultPrompt == nil,
                       let message = model.thread.messages.last, message.role == .assistant {
                        answer(message)
                    }
                    if let item = model.insight, !item.urgent,
                       (item.id != model.thread.insightId || model.thread.resultPrompt == nil),
                       !showChat || !hasResults || showingSuggestion {
                        suggestion(item)
                    }
                    if !model.waiting, model.insight?.urgent != true,
                       !showChat || model.thread.messages.isEmpty {
                        if model.insight != nil || model.thread.resultPrompt != nil { Divider() }
                        macStatus
                        if let activity, model.insight == nil, !refreshing, !model.readFailed, !statusMissing {
                            Button {
                                model.openControlCenter(activity.path)
                            } label: {
                                Text(activity.title)
                            }
                            .buttonStyle(.link)
                            .foregroundStyle(DahriTheme.accent)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 2)
                .onGeometryChange(for: CGFloat.self, of: { $0.size.height }) { contentHeight = $0 }
            }
            .frame(height: min(228, max(48, contentHeight.rounded(.up) + 4)))
            .onChange(of: model.thread.messages) {
                more = false
                showingSuggestion = false
            }
            if showChat {
                Divider()
                if model.waiting {
                    HStack {
                        ProgressView().controlSize(.small)
                        Text("답을 찾고 있어요…")
                        Spacer()
                        Button("중지") { model.cancel() }.disabled(model.actionPending)
                    }
                } else if model.hasConversation, model.insight?.id != model.thread.insightId {
                    Text("\(model.thread.title)에서 이어 쓰기").lineLimit(1).foregroundStyle(DahriTheme.inkSecondary).font(.caption)
                }
                composer
                    .onAppear { composing = true }
            }
        }
        .padding(.horizontal, 16)
        .padding(.top, 10)
        .padding(.bottom, showChat ? 12 : 5)
        .foregroundStyle(DahriTheme.inkPrimary)
    }

    @ViewBuilder
    private var macStatus: some View {
        if refreshing && maintenance == nil {
            HStack {
                ProgressView().controlSize(.small)
                Text("최근 Mac 상태를 불러오고 있어요").foregroundStyle(DahriTheme.inkSecondary)
            }
        } else {
            let glance = MacGlance(maintenance)
            VStack(alignment: .leading, spacing: 7) {
                if let storage = glance?.storage {
                    if let title = glance?.title {
                        Label(title, systemImage: "exclamationmark.triangle").font(.headline).foregroundStyle(DahriTheme.pending)
                    }
                    HStack {
                        Text("저장 공간").fontWeight(.semibold)
                        Text(storage.usage)
                        Spacer()
                        Text("\(storage.free) 남음").foregroundStyle(DahriTheme.inkSecondary)
                    }
                    .font(.system(size: 13).monospacedDigit())
                    .accessibilityElement(children: .combine)
                    GeometryReader { proxy in
                        Capsule().fill(DahriTheme.borderHairline)
                        Capsule().fill(DahriTheme.accent)
                            .frame(width: proxy.size.width * storage.usedFraction)
                    }
                    .frame(height: 6)
                    .accessibilityHidden(true)
                } else {
                    Text(glance?.title ?? "Mac 상태를 확인하지 못했어요")
                        .font(.system(size: 14, weight: .semibold))
                }
                if let glance {
                    Text(glance.memoryUsage)
                        .font(.callout.monospacedDigit())
                        .foregroundStyle(DahriTheme.inkSecondary)
                }
                HStack {
                    if let glance, visible {
                        TimelineView(.periodic(from: glance.measuredAt, by: 60)) { tick in
                            Text("마지막 점검: \(glance.relativeTime(at: tick.date))")
                                .font(.system(size: 12).monospacedDigit())
                                .foregroundStyle(DahriTheme.inkSecondary)
                                .help(glance.measuredAt.formatted(date: .long, time: .shortened))
                        }
                    }
                    Spacer(minLength: 6)
                    Button {
                        model.openControlCenter("/storage?tab=maintenance")
                    } label: {
                        Text(glance == nil ? "상태 점검 열기" : "Mac 상태 보기")
                            .frame(minHeight: 28)
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(DahriTheme.accent)
                    .fixedSize()
                }
            }
        }
    }

    @ViewBuilder
    private func suggestion(_ item: StewardInsightDTO) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            if item.urgent {
                Label("긴급", systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(DahriTheme.blocked).font(.headline)
            } else if item.is_synthetic {
                Text("예시 알림").foregroundStyle(DahriTheme.inkSecondary).font(.caption)
            }
            if !item.urgent, !item.snoozed, !showingSuggestion,
               item.id == model.thread.insightId, !model.thread.messages.isEmpty,
               let count = model.choiceCount, let total = item.payload.item_count {
                Text("스크린샷 \(total)장 중 \(count)장 선택").foregroundStyle(DahriTheme.inkSecondary)
            } else {
                Text(verbatim: item.title_ko)
                    .font(.system(size: 16, weight: .semibold))
                    .lineSpacing(3)
                Text(verbatim: item.snoozed ? "하루 미뤘어요. 그때도 필요한지 다시 확인할게요." : item.body_ko)
                    .font(.system(size: 13)).foregroundStyle(DahriTheme.inkSecondary).lineSpacing(3)
            }
            HStack(spacing: 8) {
                if item.personal && !item.urgent {
                    Button {
                        Task { await model.changeSnooze(item) }
                    } label: {
                        Label(item.snoozed ? "보류 취소" : "하루 미루기", systemImage: item.snoozed ? "arrow.uturn.backward" : "clock")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.bordered)
                }
                Button {
                    model.continueInWindow(review: item)
                } label: {
                    Text(reviewLabel(item))
                        .foregroundStyle(DahriTheme.accentInk)
                        .frame(maxWidth: .infinity, minHeight: 28)
                        .background(DahriTheme.accent, in: RoundedRectangle(cornerRadius: 6))
                }
                .buttonStyle(.plain)
            }
            .disabled(model.busy || refreshing)
            .controlSize(.large)
            .padding(.top, 5)
        }
    }

    private func reviewLabel(_ item: StewardInsightDTO) -> String {
        if item.isAppRemnants { return "앱 관리에서 정리하기" }
        guard item.screenshots else { return "알림 확인" }
        guard let count = model.choiceCount else { return "사진 확인" }
        return count == 0 ? "사진 고르기" : "\(count)장 확인"
    }

    private func readingStatusLabel(_ level: String?) -> String {
        switch level {
        case "urgent": return "바로 확인해 주세요"
        case "watch": return "확인 필요"
        case "calm": return "쾌적"
        default: return "상태 확인"
        }
    }

    private func recommendedTabTitle(_ tab: String) -> String {
        switch tab {
        case "cleanup": return "캐시 · 정리 열기"
        case "apps": return "앱 관리 열기"
        case "maintenance": return "상태 점검 열기"
        default: return "저장 공간 보기"
        }
    }

    private func answer(_ message: ConversationMessage) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(verbatim: message.text).font(.system(size: 14, weight: .medium))
                .lineSpacing(3).textSelection(.enabled)
            if let reading = message.reading {
                if let score = reading.health_score, reading.bottleneck_level != "calm",
                   message.text.range(of: "(^|[^0-9])\(score)점", options: .regularExpression) == nil {
                    Text("\(score)점 · \(readingStatusLabel(reading.bottleneck_level))")
                        .font(.system(size: 11.5, weight: .semibold).monospacedDigit())
                        .foregroundStyle(
                            reading.bottleneck_level == "urgent" ? DahriTheme.blocked :
                                reading.bottleneck_level == "calm" ? DahriTheme.safe : DahriTheme.pending
                        )
                }
                if let causal = reading.causal_summary_ko, !causal.isEmpty, !message.text.contains(causal) {
                    Text(verbatim: causal)
                        .font(.system(size: 12))
                        .foregroundStyle(DahriTheme.inkSecondary)
                        .lineSpacing(2)
                }
            }
            if let hits = message.hits, !hits.isEmpty {
                ForEach(hits.prefix(more ? hits.count : 2), id: \.file_id) { hit in
                    Divider()
                    HStack {
                        Text(verbatim: hit.basename_nfc)
                            .font(.headline).lineLimit(1).truncationMode(.middle)
                        Spacer()
                        Button("찾은 이유") { model.send("왜 이 자료야?", fileID: hit.file_id) }
                            .buttonStyle(.link).foregroundStyle(DahriTheme.accent).disabled(model.busy)
                    }
                    Text(verbatim: hit.path).font(.caption).foregroundStyle(DahriTheme.inkSecondary)
                        .textSelection(.enabled)
                }
                if hits.count > 2 {
                    Button(more ? "접기" : "\(hits.count - 2)개 더 보기") { more.toggle() }
                        .buttonStyle(.link).foregroundStyle(DahriTheme.accent)
                }
            }
        }
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                TextField("짧게 물어보거나 조건 바꾸기", text: Binding(
                    get: { model.thread.draft }, set: { model.edit($0) }
                ))
                .textFieldStyle(.plain)
                .focused($composing)
                .autocorrectionDisabled()
                .onSubmit { model.send() }
                Button { model.send() } label: {
                    Image(systemName: "arrow.up.circle.fill").font(.system(size: 25))
                        .foregroundStyle(DahriTheme.accent)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("보내기")
                .disabled(model.thread.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            .padding(.leading, 11).padding(.trailing, 6).padding(.vertical, 6)
            .background(DahriTheme.panel, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10)
                .strokeBorder(composing ? DahriTheme.accent : DahriTheme.borderStrong, lineWidth: composing ? 2 : 1))

            if model.thread.draft.isEmpty {
                HStack(spacing: 12) {
                    if let reading = model.thread.messages.last?.reading {
                        if let tab = reading.recommended_tab, !tab.isEmpty {
                            Button(recommendedTabTitle(tab)) {
                                model.openControlCenter("/storage?tab=\(tab)")
                            }
                        }
                        if reading.metric == "storage", reading.next_step == "detail",
                           let proposalId = reading.proposal_id, !proposalId.isEmpty {
                            Button("자세히 보기") { model.openCareProposal(proposalId) }
                        }
                        if reading.next_step != "retry" {
                            Button("왜?") { model.send("왜?") }
                        }
                        Button("다시 측정") {
                            model.send(
                                reading.metric == "status" ? "전체 상태 점검하기" :
                                    reading.metric == "memory" ? "메모리 상태" : "저장 공간 확인"
                            )
                        }
                        if reading.metric == "memory" {
                            Button("남은 저장 공간") { model.send("저장 공간 확인") }
                        } else if reading.metric != "status" {
                            Button("메모리 보기") { model.send("메모리 상태") }
                        }
                    } else if hasResults {
                        if let item = model.insight, !item.urgent {
                            Button(showingSuggestion ? "검색 결과 보기" : "알림으로 돌아가기") { showingSuggestion.toggle() }
                        }
                    } else {
                        if let item = model.insight, item.id == model.thread.insightId, item.screenshots,
                           !item.snoozed, let count = model.choiceCount, count > 2 {
                            if let all = model.eligibleKeys?.count, count < all {
                                Button("모두 선택해 줘") { model.send("모두 선택해 줘") }
                            } else {
                                Button("최근 두 장은 빼 줘") { model.send("최근 두 장은 빼 줘") }
                            }
                        }
                    }
                }
                .buttonStyle(.link).foregroundStyle(DahriTheme.accent).font(.system(size: 12))
            }
        }
        .disabled(model.busy)
    }
}
