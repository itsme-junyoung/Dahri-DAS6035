import MenuBarCore
import SwiftUI

struct CacheCleanupRow: View {
    let store: MenuBarPopoverStore
    @State private var expanded = false

    private var blocked: Bool { store.isOrganizing || store.isUndoing || store.isScanning }
    private var visible: Bool { store.isPopoverVisible && !store.windowOrganizing }

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            if let owner = store.cacheOwner {
                Text(owner.rawValue + " 캐시").font(.headline)
            }
            switch store.cachePhase {
            case .idle, .checking:
                HStack {
                    ProgressView().controlSize(.small)
                    Text(blocked ? "다른 작업이 끝나면 점검합니다." : "캐시 점검 중")
                }
            case let .ready(bytes, count, partial):
                HStack(spacing: 8) {
                    VStack(alignment: .leading, spacing: 2) {
                        if partial { Text("일부 점검").font(.caption) }
                        else if store.cacheOwner == nil { Text("정리 가능한 캐시").font(.caption) }
                        Text("\(cacheSize(bytes)) · \(count)개").font(.headline).monospacedDigit()
                    }
                    Spacer(minLength: 0)
                    Button("캐시 정리하기") { Task { await store.cleanCache() } }
                        .buttonStyle(.borderedProminent).tint(DahriTheme.accent)
                        .controlSize(.large).disabled(blocked)
                        .accessibilityHint("\(count)개, \(cacheSize(bytes)) 영구 삭제")
                }
                Text("영구 삭제")
                    .font(.caption).foregroundStyle(DahriTheme.inkSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            case let .empty(partial):
                HStack {
                    Text(partial ? "일부만 점검했습니다." : "정리할 캐시가 없습니다.")
                    Spacer(minLength: 4)
                    recheck
                }
            case .running:
                HStack {
                    ProgressView().controlSize(.small)
                    Text("캐시 정리 중")
                }
            case let .failed(message, unknown):
                Text(message).foregroundStyle(DahriTheme.blocked)
                HStack {
                    if unknown {
                        Button("정리 내역 보기") { store.onOpenControlCenter?("/ledger?tab=history") }
                            .buttonStyle(.link)
                    }
                    Spacer()
                    recheck
                }
            case let .done(result):
                receipt(result)
            }
            if showsExclusions, !store.cacheExclusions.isEmpty {
                DisclosureGroup("제외 이유 · \(store.cacheExclusions.count)건") {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(store.cacheExclusions.indices, id: \.self) { i in
                                Text(store.cacheExclusions[i].summary)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(height: min(92, CGFloat(store.cacheExclusions.count) * 28))
                }
            }
        }
        .font(.system(size: 12))
        .foregroundStyle(DahriTheme.inkPrimary)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 18).padding(.vertical, 10)
        .onChange(of: visible && !blocked, initial: true) { _, active in
            if active { Task { await store.previewCache() } }
        }
    }

    private var showsExclusions: Bool {
        switch store.cachePhase {
        case .ready, .empty: true
        default: false
        }
    }

    private var recheck: some View {
        Button(store.pendingCacheOwner.map { $0.rawValue + " 점검" } ?? "다시 점검") {
            expanded = false
            Task { await store.previewCache(recheck: true) }
        }.disabled(blocked)
    }

    @ViewBuilder
    private func receipt(_ result: CacheReceiptDTO) -> some View {
        HStack {
            Text("캐시 정리 결과").font(.headline)
            Spacer()
            recheck
        }
        if result.deleted_count == 0 && result.skipped_count > 0 {
            Text("\(result.skipped_count)개 건너뜀")
        } else {
            Text("\(result.deleted_count)개 삭제 · \(cacheSize(result.deleted_bytes))"
                 + (result.skipped_count > 0 ? " · \(result.skipped_count)개 건너뜀" : ""))
        }
        Text("여유 공간 변화 \(delta(result.free_delta_bytes))").foregroundStyle(DahriTheme.inkSecondary)
        if (result.interrupted_stores ?? 0) > 0 {
            Text("일부 캐시 정리가 중단됐습니다.").foregroundStyle(DahriTheme.pending)
        }
        if (result.unrestored_files ?? 0) > 0 || (result.unrestored_stores ?? 0) > 0 {
            Button("복구하지 못한 항목이 있습니다. 정리 내역 보기") {
                store.onOpenControlCenter?("/ledger?tab=history")
            }.buttonStyle(.link).foregroundStyle(DahriTheme.blocked)
        }
        if let rows = result.deleted_groups, !rows.isEmpty {
            DisclosureGroup("삭제한 캐시 보기", isExpanded: $expanded) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 3) {
                        ForEach(rows.indices, id: \.self) { index in
                            let row = rows[index]
                            Text("\(row.label) · \(row.count)개 · \(cacheSize(row.bytes))")
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(height: min(84, CGFloat(rows.count) * 21))
            }
        }
    }

    private func delta(_ bytes: Int64?) -> String {
        guard let bytes else { return "미확인" }
        return (bytes > 0 ? "+" : "") + cacheSize(bytes)
    }
}
