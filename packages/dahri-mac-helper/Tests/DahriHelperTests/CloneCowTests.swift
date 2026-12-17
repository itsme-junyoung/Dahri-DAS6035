import Darwin
import Foundation
import Testing
@testable import DahriHelperCore

struct CloneCowTests {
    private static func statIdentityDict(for url: URL) throws -> [String: Any] {
        var st = stat()
        guard lstat(url.path, &st) == 0 else {
            throw RPCError.internalError("lstat failed for \(url.path)")
        }
        let mtimeNs = Int64(st.st_mtimespec.tv_sec) &* 1_000_000_000 &+ Int64(st.st_mtimespec.tv_nsec)
        return [
            "dev": Int64(st.st_dev),
            "ino": Int64(st.st_ino),
            "mtime_ns": mtimeNs,
            "size_bytes": Int64(st.st_size),
            "link_count": Int(st.st_nlink),
        ]
    }

    @Test func cloneFileCowToTrashPreservesIndependentInodeIdenticalBytesAndDropsPrivateSize() throws {
        // Use a real directory on the user APFS volume (~/Library/Caches or home temp) or temp dir
        let baseTmp = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".dahri-swift-cow-test-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: baseTmp, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: baseTmp) }

        let srcURL = baseTmp.appendingPathComponent("ollama-blob.gguf")
        let dstURL = baseTmp.appendingPathComponent("lmstudio-copy.gguf")

        // 1 MiB deterministic non-zero payload so APFS allocates real extents
        var payload = Data(count: 1_048_576)
        payload.withUnsafeMutableBytes { raw in
            guard let ptr = raw.baseAddress?.assumingMemoryBound(to: UInt8.self) else { return }
            for i in 0..<1_048_576 {
                ptr[i] = UInt8((i * 31 + 7) & 0xFF)
            }
        }
        try payload.write(to: srcURL, options: .atomic)
        try payload.write(to: dstURL, options: .atomic)
        try FileManager.default.setAttributes([.posixPermissions: 0o640], ofItemAtPath: dstURL.path)

        let expSource = try Self.statIdentityDict(for: srcURL)
        let expTarget = try Self.statIdentityDict(for: dstURL)
        let oldTargetInode = try #require(expTarget["ino"] as? Int64)
        let sourceInode = try #require(expSource["ino"] as? Int64)

        let prePrivateSize = APFSProbe.queryPrivateSize(dstURL.path)
        let preSize = try #require(prePrivateSize)
        #expect(preSize > 0)

        let rpcRes = handleRPC(
            mode: .mutator,
            request: [
                "jsonrpc": "2.0",
                "id": 42,
                "method": "clone_file_cow_to_trash",
                "params": [
                    "source_path": srcURL.path,
                    "target_path": dstURL.path,
                    "expected_source": expSource,
                    "expected_target": expTarget,
                ],
            ]
        )
        let result = try #require(rpcRes["result"] as? [String: Any])
        #expect(result["cloned"] as? Bool == true)

        let trashPath = try #require(result["trash_path"] as? String)
        defer { try? FileManager.default.removeItem(atPath: trashPath) }

        #expect(FileManager.default.fileExists(atPath: trashPath))
        let trashedBytes = try Data(contentsOf: URL(fileURLWithPath: trashPath))
        #expect(trashedBytes == payload)

        // Independent inodes: target got a fresh cloned inode distinct from source and old target
        var newTargetSt = stat()
        #expect(lstat(dstURL.path, &newTargetSt) == 0)
        #expect(Int64(newTargetSt.st_ino) != sourceInode)
        #expect(Int64(newTargetSt.st_ino) != oldTargetInode)
        #expect((newTargetSt.st_mode & 0o7777) == 0o640)

        // Identical bytes at target_path
        let newTargetBytes = try Data(contentsOf: dstURL)
        #expect(newTargetBytes == payload)

        // APFSProbe private size drops to 0 after CoW clone swap
        let postPrivateSize = try #require(APFSProbe.queryPrivateSize(dstURL.path))
        #expect(postPrivateSize == 0)

        // No leftover .dahri-cow-* temp siblings
        let siblings = try FileManager.default.contentsOfDirectory(atPath: baseTmp.path)
        #expect(siblings.filter { $0.contains(".dahri-cow-") }.isEmpty)
    }

    @Test func cloneFileCowRejectsExtractModeSymlinksAndToctouDriftWithNoTempLeaks() throws {
        let extractRes = handleRPC(
            mode: .extract,
            request: [
                "jsonrpc": "2.0",
                "id": 99,
                "method": "clone_file_cow_to_trash",
                "params": [:],
            ]
        )
        let extractErr = try #require(extractRes["error"] as? [String: Any])
        #expect(extractErr["code"] as? Int == -32005)

        let baseTmp = FileManager.default.temporaryDirectory
            .appendingPathComponent("dahri-cow-guard-test-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: baseTmp, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: baseTmp) }

        let srcURL = baseTmp.appendingPathComponent("src.gguf")
        let dstURL = baseTmp.appendingPathComponent("dst.gguf")
        let linkURL = baseTmp.appendingPathComponent("link.gguf")
        let bytes = Data(repeating: 0xAB, count: 65_536)
        try bytes.write(to: srcURL)
        try bytes.write(to: dstURL)
        try FileManager.default.createSymbolicLink(at: linkURL, withDestinationURL: dstURL)

        let expSource = try Self.statIdentityDict(for: srcURL)
        let expTarget = try Self.statIdentityDict(for: dstURL)

        // Symlink target rejected
        do {
            _ = try FileOpsEngine.cloneFileCowToTrash(params: [
                "source_path": srcURL.path,
                "target_path": linkURL.path,
                "expected_source": expSource,
                "expected_target": expTarget,
            ])
            Issue.record("Expected symlink target to be rejected")
        } catch let err as RPCError {
            #expect(err.code == -32005)
        }

        // TOCTOU drift rejected (wrong size_bytes)
        var driftedTarget = expTarget
        driftedTarget["size_bytes"] = 1234
        do {
            _ = try FileOpsEngine.cloneFileCowToTrash(params: [
                "source_path": srcURL.path,
                "target_path": dstURL.path,
                "expected_source": expSource,
                "expected_target": driftedTarget,
            ])
            Issue.record("Expected TOCTOU drift to throw RPCError.toctou")
        } catch let err as RPCError {
            #expect(err.code == -32004)
        }

        let siblings = try FileManager.default.contentsOfDirectory(atPath: baseTmp.path)
        #expect(siblings.filter { $0.contains(".dahri-cow-") }.isEmpty)
    }
}
