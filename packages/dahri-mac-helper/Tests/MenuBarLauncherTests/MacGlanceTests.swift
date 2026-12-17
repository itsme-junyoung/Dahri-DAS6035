import Foundation
import Testing
import MenuBarCore
@testable import MenuBarLauncher

struct MacGlanceTests {
    private let now = Date(timeIntervalSince1970: 1_800_000_000)

    private func decode(_ json: String) throws -> MaintenanceStatusSummaryDTO {
        try JSONDecoder().decode(MaintenanceStatusSummaryDTO.self, from: Data(json.utf8))
    }

    @Test func missingValuesAreNotPerfectHealth() throws {
        let empty = try decode("{}")
        #expect(empty.health_score == nil)
        #expect(empty.bottleneck_level == nil)
    }

    @Test func observedPressureOutweighsCalmAndOmitsPrivateDetails() throws {
        let status = try decode("""
            {"source":"swift","captured_at":"2026-12-15T15:17:53.123+09:00","health_score":92,
             "bottleneck_level":"calm","memory_pressure":"warn","bottleneck_summary_ko":"Private.app"}
            """)
        let glance = try #require(MacGlance(status, now: now))
        #expect(glance.title == "메모리 여유가 적었어요")
        #expect(glance.measuredAt.ISO8601Format() == "2026-12-15T06:17:53Z")
    }

    @Test func memoryUsageIsSeparateFromAlertsAndRequiresMeasuredBytes() throws {
        func glance(_ fields: String) throws -> MacGlance {
            let status = try decode("""
                {"source":"swift","captured_at":"2026-12-15T06:17:53Z","health_score":87,
                 "bottleneck_level":"urgent","memory_pressure":"warn",\(fields)}
                """)
            return try #require(MacGlance(status, now: now))
        }
        let measured = try glance(#""memory_used_bytes":12884901888,"memory_total_bytes":17179869184"#)
        #expect(measured.title == "Mac 상태를 바로 확인해 주세요")
        #expect(measured.memoryUsage == "메모리 사용량 12GiB / 16GiB")
        for fields in [
            #""memory_total_bytes":17179869184"#,
            #""memory_used_bytes":2,"memory_total_bytes":1"#,
            #""memory_used_bytes":0,"memory_total_bytes":0"#
        ] {
            #expect(try glance(fields).memoryUsage == "메모리 사용량 미확인")
        }
    }

    @Test func fallbackOrInvalidRecordsNeverProduceAHeadline() throws {
        let valid = #"{"source":"swift","captured_at":"2026-12-15T06:17:53Z","health_score":100,"memory_pressure":"normal","bottleneck_level":"calm"}"#
        #expect(MacGlance(try decode(valid), now: now)?.title == "저장 공간 미확인")
        #expect(MacGlance(nil) == nil)
        for (token, invalid) in [
            ("swift", "fallback"), ("swift", ""), ("100", "-1"), ("100", "101"),
            ("calm", "unknown"), ("53Z", "53"), ("12-15", "02-30"), ("53Z", "53Zextra"),
            ("53Z", "53UTC"), ("12-15", "1-5"),
            (#""health_score":100,"#, ""), (#","bottleneck_level":"calm""#, "")
        ] {
            let status = try decode(valid.replacingOccurrences(of: token, with: invalid))
            #expect(MacGlance(status, now: now) == nil)
        }
    }

    @Test func reportsOneMeasuredFactWithoutGuessingAnUrgentCause() throws {
        func glance(_ level: String, _ fields: String) throws -> MacGlance? {
            let status = try decode("""
                {"source":"swift","captured_at":"2026-12-15T06:17:53Z","health_score":87,
                 "bottleneck_level":"\(level)",\(fields)}
                """)
            return MacGlance(status, now: now)
        }
        #expect(try glance("calm", #""disk_free_bytes":38000000000,"disk_total_bytes":512000000000"#)?.storage?.free == "38GB")
        #expect(try glance("calm", #""disk_free_bytes":5,"disk_total_bytes":0"#) == nil)
        #expect(try glance("watch", #""thermal_state":"serious""#)?.title == "Mac이 많이 뜨거웠어요")
        #expect(try glance("urgent", #""memory_pressure":"warn""#)?.title == "Mac 상태를 바로 확인해 주세요")
    }

    @Test func relativeTimeAndFutureData() throws {
        let status = try decode(#"{"source":"swift","captured_at":"2026-12-15T06:17:53Z","health_score":90,"memory_pressure":"normal","bottleneck_level":"calm"}"#)
        let glance = try #require(MacGlance(status, now: now))
        #expect(MacGlance(status, now: glance.measuredAt.addingTimeInterval(-1)) == nil)
        for (seconds, label) in [(0, "방금"), (59, "방금"), (60, "1분 전"), (3599, "59분 전"),
                                 (3600, "1시간 전"), (86399, "23시간 전"), (86400, "1일 전"),
                                 (604799, "6일 전"), (604800, "1주 전"), (1300000, "2주 전")] {
            #expect(glance.relativeTime(at: glance.measuredAt.addingTimeInterval(Double(seconds))) == label)
        }
    }

    @Test func usageOnlyFromConsistentSamples() throws {
        for (free, total, expected) in [(100, 100, 0.0), (25, 100, 0.75), (0, 100, 1.0),
                                        (1, 0, nil), (-1, 100, nil), (101, 100, nil)] {
            let status = try decode("""
                {"source":"swift","captured_at":"2026-12-15T06:17:53Z","health_score":90,
                 "bottleneck_level":"watch","disk_free_bytes":\(free),"disk_total_bytes":\(total)}
                """)
            let glance = try #require(MacGlance(status, now: now))
            #expect(glance.storage?.usedFraction == expected)
            #expect(glance.title == "Mac 상태를 살펴보세요")
        }
    }
}
