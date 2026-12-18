import CoreServices
import Foundation
import Testing
@testable import DahriHelperCore

struct DahriHelperTests {
    @Test func handleRPCModeGatingRejectsForbiddenOpsWithPolicyDenied() throws {
        let extractApply = handleRPC(
            mode: .extract,
            request: [
                "jsonrpc": "2.0",
                "id": 7,
                "method": "apply_file_op",
                "params": ["op": ["op": "write_tags", "path": "/tmp/nonexistent", "tags": ["a"]]],
            ]
        )
        let applyErr = try #require(extractApply["error"] as? [String: Any])
        #expect(applyErr["code"] as? Int == -32005)
        #expect(extractApply["id"] as? Int == 7)

        let extractTrash = handleRPC(
            mode: .extract,
            request: ["jsonrpc": "2.0", "id": 8, "method": "trash_installer", "params": [:]]
        )
        let trashErr = try #require(extractTrash["error"] as? [String: Any])
        #expect(trashErr["code"] as? Int == -32005)

        let extractApfs = handleRPC(
            mode: .extract,
            request: ["jsonrpc": "2.0", "id": 9, "method": "probe_apfs_space", "params": [:]]
        )
        let apfsErr = try #require(extractApfs["error"] as? [String: Any])
        #expect(apfsErr["code"] as? Int == -32005)

        let mutatorRender = handleRPC(
            mode: .mutator,
            request: ["jsonrpc": "2.0", "id": 10, "method": "render_pdf_page", "params": ["pdf_path": "/tmp/a.pdf"]]
        )
        let renderErr = try #require(mutatorRender["error"] as? [String: Any])
        #expect(renderErr["code"] as? Int == -32005)

        let helloExtract = handleRPC(
            mode: .extract,
            request: ["jsonrpc": "2.0", "id": 11, "method": "hello", "params": [:]]
        )
        let helloResult = try #require(helloExtract["result"] as? [String: Any])
        let caps = try #require(helloResult["capabilities"] as? [String])
        #expect(caps.contains("render_pdf_page"))
        #expect(!caps.contains("apply_file_op"))
    }

    @Test func fileOpsEngineGuardsBundlesPackagesAndSymlinks() throws {
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("dahri-helper-test-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmp) }

        // 1. .app bundle denied even for quarantine_move with -32005
        let appDir = tmp.appendingPathComponent("Sample.app")
        try FileManager.default.createDirectory(at: appDir.appendingPathComponent("Contents"), withIntermediateDirectories: true)
        let qDst = tmp.appendingPathComponent("quarantine/Sample.app")
        do {
            _ = try FileOpsEngine.applyFileOp(params: [
                "op": [
                    "op": "quarantine_move",
                    "src": appDir.path,
                    "quarantine_dst": qDst.path,
                ],
            ])
            Issue.record("Expected .app quarantine_move to throw RPCError.policyDenied")
        } catch let err as RPCError {
            #expect(err.code == -32005)
        }

        // 2. .pkg denied for write_tags with -32005, allowed for quarantine_move
        let pkgFile = tmp.appendingPathComponent("Installer.pkg")
        try Data("pkg".utf8).write(to: pkgFile)
        do {
            _ = try FileOpsEngine.applyFileOp(params: [
                "op": [
                    "op": "write_tags",
                    "path": pkgFile.path,
                    "tags": ["Test"],
                ],
            ])
            Issue.record("Expected .pkg write_tags to throw RPCError.policyDenied")
        } catch let err as RPCError {
            #expect(err.code == -32005)
        }

        let pkgQDst = tmp.appendingPathComponent("quarantine/Installer.pkg")
        let pkgRes = try FileOpsEngine.applyFileOp(params: [
            "op": [
                "op": "quarantine_move",
                "src": pkgFile.path,
                "quarantine_dst": pkgQDst.path,
            ],
        ])
        #expect(pkgRes["ok"] as? Bool == true)
        #expect(FileManager.default.fileExists(atPath: pkgQDst.path))

        // 3. Symlink denied with -32005
        let target = tmp.appendingPathComponent("real.txt")
        try Data("hello".utf8).write(to: target)
        let link = tmp.appendingPathComponent("link.txt")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: target)
        do {
            _ = try FileOpsEngine.applyFileOp(params: [
                "op": [
                    "op": "write_tags",
                    "path": link.path,
                    "tags": ["Nope"],
                ],
            ])
            Issue.record("Expected symlink write_tags to throw RPCError.policyDenied")
        } catch let err as RPCError {
            #expect(err.code == -32005)
        }

        // 4. Destination inside .app denied with -32005
        do {
            _ = try FileOpsEngine.applyFileOp(params: [
                "op": [
                    "op": "move_rename",
                    "src": target.path,
                    "dst": appDir.appendingPathComponent("Contents/sneaky.txt").path,
                ],
            ])
            Issue.record("Expected destination inside .app to throw RPCError.policyDenied")
        } catch let err as RPCError {
            #expect(err.code == -32005)
        }
    }

    @Test func fsEventsWatcherMapsEventKinds() {
        #expect(FSEventsWatcher.mapEventKind(flags: FSEventStreamEventFlags(kFSEventStreamEventFlagMustScanSubDirs)) == "rescan_required")
        #expect(FSEventsWatcher.mapEventKind(flags: FSEventStreamEventFlags(kFSEventStreamEventFlagUserDropped)) == "rescan_required")
        #expect(FSEventsWatcher.mapEventKind(flags: FSEventStreamEventFlags(kFSEventStreamEventFlagKernelDropped)) == "rescan_required")
        #expect(FSEventsWatcher.mapEventKind(flags: FSEventStreamEventFlags(kFSEventStreamEventFlagRootChanged)) == "rescan_required")
        #expect(FSEventsWatcher.mapEventKind(flags: FSEventStreamEventFlags(kFSEventStreamEventFlagItemRenamed)) == "renamed")
        #expect(FSEventsWatcher.mapEventKind(flags: FSEventStreamEventFlags(kFSEventStreamEventFlagItemRemoved)) == "removed")
        #expect(FSEventsWatcher.mapEventKind(flags: FSEventStreamEventFlags(kFSEventStreamEventFlagItemCreated)) == "created")
        #expect(FSEventsWatcher.mapEventKind(flags: FSEventStreamEventFlags(kFSEventStreamEventFlagItemModified)) == "modified")
    }

    @Test func fsEventsWatcherFiltersAppsAndTrashToTopLevelBundlesWhilePreservingW1() {
        let w1 = ["/Users/test/Desktop"]
        let apps = ["/Applications", "/Users/test/Applications"]
        let trash = ["/Users/test/.Trash"]

        #expect(FSEventsWatcher.isTopLevelAppBundlePath("/Applications/Sample.app"))
        #expect(FSEventsWatcher.isTopLevelAppBundlePath("/Applications/Utilities/Sample.app"))
        #expect(!FSEventsWatcher.isTopLevelAppBundlePath("/Applications/Sample.app/Contents/Info.plist"))
        #expect(!FSEventsWatcher.isTopLevelAppBundlePath("/Applications/Sample.app/Contents/Frameworks/Helper.app"))
        #expect(!FSEventsWatcher.isTopLevelAppBundlePath("/Applications/.DS_Store"))

        #expect(FSEventsWatcher.classifyStreamTag(path: "/Applications/Sample.app", w1Roots: w1, appsRoots: apps, trashRoots: trash) == "apps")
        #expect(FSEventsWatcher.classifyStreamTag(path: "/System/Volumes/Data/Applications/Sample.app", w1Roots: w1, appsRoots: apps, trashRoots: trash) == "apps")
        #expect(FSEventsWatcher.classifyStreamTag(path: "/Users/test/.Trash/Sample.app", w1Roots: w1, appsRoots: apps, trashRoots: trash) == "trash")
        #expect(FSEventsWatcher.classifyStreamTag(path: "/Users/test/Desktop/My.app/Contents/Info.plist", w1Roots: w1, appsRoots: apps, trashRoots: trash) == "w1")

        let dirCreated = FSEventStreamEventFlags(kFSEventStreamEventFlagItemIsDir | kFSEventStreamEventFlagItemCreated)
        let dirRenamed = FSEventStreamEventFlags(kFSEventStreamEventFlagItemIsDir | kFSEventStreamEventFlagItemRenamed)
        let dirRemoved = FSEventStreamEventFlags(kFSEventStreamEventFlagItemIsDir | kFSEventStreamEventFlagItemRemoved)
        let dirModified = FSEventStreamEventFlags(kFSEventStreamEventFlagItemIsDir | kFSEventStreamEventFlagItemModified)
        let fileCreated = FSEventStreamEventFlags(kFSEventStreamEventFlagItemIsFile | kFSEventStreamEventFlagItemCreated)

        // Top-level .app created/renamed/removed preserved under apps & trash
        #expect(FSEventsWatcher.shouldEmitEvent(path: "/Applications/Sample.app", flags: dirCreated, streamTag: "apps"))
        #expect(FSEventsWatcher.shouldEmitEvent(path: "/Applications/Sample.app", flags: dirRenamed, streamTag: "apps"))
        #expect(FSEventsWatcher.shouldEmitEvent(path: "/Applications/Sample.app", flags: dirRemoved, streamTag: "apps"))
        #expect(FSEventsWatcher.shouldEmitEvent(path: "/Users/test/.Trash/Sample.app", flags: dirRenamed, streamTag: "trash"))

        // Descendant .app/Contents/** and non-bundle files suppressed under apps & trash
        #expect(!FSEventsWatcher.shouldEmitEvent(path: "/Applications/Sample.app/Contents/Info.plist", flags: fileCreated, streamTag: "apps"))
        #expect(!FSEventsWatcher.shouldEmitEvent(path: "/Applications/Sample.app/Contents/MacOS", flags: dirCreated, streamTag: "apps"))
        #expect(!FSEventsWatcher.shouldEmitEvent(path: "/Applications/Sample.app", flags: dirModified, streamTag: "apps"))
        #expect(!FSEventsWatcher.shouldEmitEvent(path: "/Applications/Sample.app", flags: fileCreated, streamTag: "apps"))
        #expect(!FSEventsWatcher.shouldEmitEvent(path: "/Applications/.DS_Store", flags: fileCreated, streamTag: "apps"))

        // rescan_required preserved under apps
        #expect(FSEventsWatcher.shouldEmitEvent(path: "/Applications", flags: FSEventStreamEventFlags(kFSEventStreamEventFlagMustScanSubDirs), streamTag: "apps"))

        // W1 root preserves descendant events
        #expect(FSEventsWatcher.shouldEmitEvent(path: "/Users/test/Desktop/My.app/Contents/Info.plist", flags: fileCreated, streamTag: "w1"))
    }

    @Test func appleChatPromptAnd600CharContextFraming() {
        #expect(AppleChatPromptBuilder.boundedProposalContext(nil) == nil)
        #expect(AppleChatPromptBuilder.boundedProposalContext("   \n\t ") == nil)

        let longContext = "  " + String(repeating: "가", count: 750) + "  "
        let bounded = AppleChatPromptBuilder.boundedProposalContext(longContext)
        #expect(bounded?.count == 600)
        #expect(bounded == String(repeating: "가", count: 600))

        let current = AppleChatPromptBuilder.currentPrompt(
            message: "이 캐시 지워도 돼?",
            proposalContext: longContext
        )
        #expect(current.contains("현재 제안 정보 (읽기 전용)"))
        #expect(current.contains(String(repeating: "가", count: 600)))
        #expect(!current.contains(String(repeating: "가", count: 601)))
        #expect(current.hasSuffix("현재 질문\n이 캐시 지워도 돼?"))

        let full = AppleChatPromptBuilder.fullPrompt(
            message: "왜?",
            history: ["사용자 안녕", "따리 안녕하세요"],
            proposalContext: nil
        )
        #expect(full == "이전 대화\n사용자 안녕\n따리 안녕하세요\n현재 질문\n왜?")
    }

    @Test func apfsProbeSnapshotAgeAndBoundedTraversal() throws {
        #expect(APFSProbe.defaultPrivateSizeMaxEntries == 10_000)
        #expect(APFSProbe.defaultPrivateSizeTimeoutSeconds == 2.0)

        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone.current
        formatter.dateFormat = "yyyy-MM-dd-HHmmss"
        let now = try #require(formatter.date(from: "2026-12-15-120000"))

        let snaps = [
            "com.apple.TimeMachine.2026-12-15-060000.local",
            "com.apple.TimeMachine.2026-12-14-000000.local",
            "com.apple.os.update-MSU123456",
        ]
        let age = APFSProbe.oldestSnapshotAgeHours(from: snaps, now: now)
        #expect(age == 36)
        #expect(APFSProbe.oldestSnapshotAgeHours(from: ["com.apple.os.update-MSU123456"], now: now) == nil)
        #expect(APFSProbe.oldestSnapshotAgeHours(from: nil, now: now) == nil)

        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("apfs-bound-test-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmp) }
        for idx in 0..<12 {
            try Data("abc".utf8).write(to: tmp.appendingPathComponent("file-\(idx).txt"))
        }

        let bounded = APFSProbe.probeAPFSSpace(params: [
            "volume_path": "/",
            "candidate_paths": [tmp.path],
            "max_entries": 5,
            "timeout_ms": 2_000,
        ])
        let statuses = try #require(bounded["scan_statuses_by_path"] as? [String: String])
        #expect(statuses[tmp.path] == "partial")
    }
}
