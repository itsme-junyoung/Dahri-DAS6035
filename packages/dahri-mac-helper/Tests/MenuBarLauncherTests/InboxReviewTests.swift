import Foundation
import Testing
@testable import MenuBarCore

struct InboxReviewTests {
    @Test func indexedFilesAreNotEmptyScans() throws {
        let body = #"{"status":"INDEXED_ONLY","queued_count":0,"indexed_count":3,"pending_count":1}"#
        let feedback = try JSONDecoder().decode(ScanResponseDTO.self, from: Data(body.utf8)).feedback
        #expect(feedback.title.contains("파일 3개"))
        #expect(feedback.title.contains("검색"))
        #expect(feedback.detail.contains("새 제안"))
        #expect(feedback.detail.contains("파일 1개는 이미 검토 중"))
    }

    @Test func onlyPureTagsAllowQuickApproval() throws {
        func canApprove(_ operations: [String]) throws -> Bool {
            let actions = operations.enumerated().map { index, op in
                #"{"action_id":"a\#(index)","op":"\#(op)","source_path":"/test/\#(index)"}"#
            }.joined(separator: ",")
            let body = #"""
            {"batch_id":"b","plan_id":"p","status":"AWAITING_APPROVAL",
             "plan":{"plan_id":"p","actions":[\#(actions)]},
             "verdict":{"decision":"REQUIRE_APPROVAL","effective_autonomy_tier":"L2",
                        "additional_confirmation_required":false,"prechecks":[]}}
            """#
            return try JSONDecoder().decode(InboxItemDTO.self, from: Data(body.utf8)).canOneClickApprove
        }

        #expect(try canApprove(["write_tags"]))
        #expect(try !canApprove(["write_tags", "rename"]))
        #expect(try !canApprove(["move_rename"]))
        #expect(try !canApprove([]))
    }
}
