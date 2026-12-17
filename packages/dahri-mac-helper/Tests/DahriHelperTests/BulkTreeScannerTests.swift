import Darwin
import Foundation
import Testing
@testable import DahriHelperCore

private func makeTempDir() throws -> URL {
    let dir = FileManager.default.temporaryDirectory
        .appendingPathComponent("BulkTreeScannerTests-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    return dir
}

private func canonicalPath(_ path: String) -> String {
    guard let resolved = realpath(path, nil) else { return path }
    defer { free(resolved) }
    return String(cString: resolved)
}

private func writeExactFile(at path: String, byteCount: Int, fill: UInt8 = 0x5A) throws {
    let data = Data(repeating: fill, count: byteCount)
    try data.write(to: URL(fileURLWithPath: path), options: .atomic)
}

struct BulkTreeScannerTests {
    @Test func apfsClonesDetectedViaPrivateSize() throws {
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)

        let orig = root + "/orig.bin"
        let clone = root + "/clone.bin"
        let uncloned = root + "/uncloned.bin"

        try writeExactFile(at: orig, byteCount: 65_536, fill: 0x41)
        try writeExactFile(at: uncloned, byteCount: 16_384, fill: 0x42)

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/cp")
        proc.arguments = ["-c", orig, clone]
        try proc.run()
        proc.waitUntilExit()
        #expect(proc.terminationStatus == 0)

        let result = BulkTreeScanner.scan(options: BulkScanOptions(root: root, maxWorkers: 2))
        #expect(result.status == .complete)
        let alloc = try #require(result.allocatedBytes)
        let priv = try #require(result.privateFootprintBytes)
        #expect(alloc >= 65_536 * 2 + 16_384)
        #expect(priv < alloc)
        #expect(priv >= 16_384)
        #expect(priv <= 16_384 + 4_096)
    }

    @Test func hardlinksCountedOnce() throws {
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)

        let fileA = root + "/a.bin"
        let sub = root + "/sub"
        let fileB = sub + "/b.bin"
        try FileManager.default.createDirectory(atPath: sub, withIntermediateDirectories: true)
        try writeExactFile(at: fileA, byteCount: 65_536, fill: 0x33)
        #expect(link(fileA, fileB) == 0)

        let result = BulkTreeScanner.scan(options: BulkScanOptions(root: root, maxWorkers: 2))
        #expect(result.status == .complete)
        let alloc = try #require(result.allocatedBytes)
        let priv = try #require(result.privateFootprintBytes)
        #expect(alloc >= 65_536)
        #expect(alloc < 65_536 * 2)
        #expect(priv == alloc)
    }

    @Test func symlinksNeverFollowed() throws {
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)

        let outside = root + "/outside"
        let scanRoot = root + "/scan_root"
        try FileManager.default.createDirectory(atPath: outside, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: scanRoot, withIntermediateDirectories: true)

        let bigOutsideFile = outside + "/huge.bin"
        try writeExactFile(at: bigOutsideFile, byteCount: 131_072, fill: 0x77)
        try writeExactFile(at: scanRoot + "/inside.bin", byteCount: 8_192, fill: 0x11)

        #expect(symlink(outside, scanRoot + "/sym_dir") == 0)
        #expect(symlink(bigOutsideFile, scanRoot + "/sym_file") == 0)

        let result = BulkTreeScanner.scan(options: BulkScanOptions(root: scanRoot, maxWorkers: 2))
        #expect(result.status == .complete)
        let alloc = try #require(result.allocatedBytes)
        #expect(alloc >= 8_192)
        #expect(alloc < 32_768)
    }

    @Test func datalessFirmlinkAndMountPointSkippedInBulkRecord() throws {
        func makeRecord(
            name: String,
            objType: UInt32,
            flags: UInt32,
            mountStatus: UInt32,
            allocSize: Int64 = 1_048_576,
            extFlags: UInt64 = 0
        ) -> Data {
            let nameBytes = Array(name.utf8) + [0]
            let fixedSize = 4 + 20 + 4 + 8 + 4 + 4 + 4 + 8 + 4 + 4 + 8 + 8
            let paddedNameLen = (nameBytes.count + 3) & ~3
            let totalLen = fixedSize + paddedNameLen
            var data = Data(count: totalLen)
            data.withUnsafeMutableBytes { raw in
                let base = raw.baseAddress!
                var off = 0
                func write<T>(_ value: T) {
                    var v = value
                    withUnsafeBytes(of: &v) { src in
                        base.advanced(by: off).copyMemory(from: src.baseAddress!, byteCount: src.count)
                    }
                    off += MemoryLayout<T>.size
                }
                write(UInt32(totalLen))
                let returned = attribute_set_t(
                    commonattr: attrgroup_t(ATTR_CMN_RETURNED_ATTRS)
                        | attrgroup_t(ATTR_CMN_ERROR)
                        | attrgroup_t(ATTR_CMN_NAME)
                        | attrgroup_t(ATTR_CMN_DEVID)
                        | attrgroup_t(ATTR_CMN_OBJTYPE)
                        | attrgroup_t(ATTR_CMN_FLAGS)
                        | attrgroup_t(ATTR_CMN_FILEID),
                    volattr: 0,
                    dirattr: attrgroup_t(ATTR_DIR_MOUNTSTATUS),
                    fileattr: attrgroup_t(ATTR_FILE_LINKCOUNT)
                        | attrgroup_t(ATTR_FILE_ALLOCSIZE),
                    forkattr: attrgroup_t(ATTR_CMNEXT_EXT_FLAGS)
                )
                write(returned)
                write(UInt32(0)) // entryErr
                let nameOffsetFromRef = Int32(fixedSize - off)
                write(attrreference_t(attr_dataoffset: nameOffsetFromRef, attr_length: UInt32(nameBytes.count)))
                write(Int32(16777234)) // dev
                write(objType)
                write(flags)
                write(UInt64(9999)) // fileid
                write(mountStatus)
                write(UInt32(1)) // linkcount
                write(allocSize)
                write(extFlags)
                nameBytes.withUnsafeBytes { src in
                    base.advanced(by: fixedSize).copyMemory(from: src.baseAddress!, byteCount: src.count)
                }
            }
            return data
        }

        let datalessRec = makeRecord(name: "icloud.bin", objType: UInt32(VREG.rawValue), flags: UInt32(SF_DATALESS), mountStatus: 0)
        let datalessParsed = try #require(datalessRec.withUnsafeBytes {
            BulkTreeScanner.parseBulkRecord(at: $0.baseAddress!, maxBytes: $0.count)
        })
        #expect(datalessParsed.name == "icloud.bin")
        #expect(datalessParsed.allocSize == 1_048_576)
        #expect(BulkTreeScanner.shouldSkipEntry(datalessParsed, rootDev: 16777234) == true)

        let firmlinkRec = makeRecord(name: "firm", objType: UInt32(VDIR.rawValue), flags: UInt32(SF_FIRMLINK), mountStatus: 0)
        let firmlinkParsed = try #require(firmlinkRec.withUnsafeBytes {
            BulkTreeScanner.parseBulkRecord(at: $0.baseAddress!, maxBytes: $0.count)
        })
        #expect(BulkTreeScanner.shouldSkipEntry(firmlinkParsed, rootDev: 16777234) == true)

        let mountRec = makeRecord(name: "mnt", objType: UInt32(VDIR.rawValue), flags: 0, mountStatus: UInt32(DIR_MNTSTATUS_MNTPOINT))
        let mountParsed = try #require(mountRec.withUnsafeBytes {
            BulkTreeScanner.parseBulkRecord(at: $0.baseAddress!, maxBytes: $0.count)
        })
        #expect(BulkTreeScanner.shouldSkipEntry(mountParsed, rootDev: 16777234) == true)

        let normalRec = makeRecord(name: "real.bin", objType: UInt32(VREG.rawValue), flags: 0, mountStatus: 0)
        let normalParsed = try #require(normalRec.withUnsafeBytes {
            BulkTreeScanner.parseBulkRecord(at: $0.baseAddress!, maxBytes: $0.count)
        })
        #expect(BulkTreeScanner.shouldSkipEntry(normalParsed, rootDev: 16777234) == false)
    }

    @Test func exclusionsBlockedSuffixesAndCaseInsensitiveSecretGlobs() throws {
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)

        let excludedDir = root + "/excluded_zone"
        let nodeModules = root + "/proj/node_modules"
        let keepDir = root + "/keep"
        try FileManager.default.createDirectory(atPath: excludedDir, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: nodeModules, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: keepDir, withIntermediateDirectories: true)

        try writeExactFile(at: excludedDir + "/big1.bin", byteCount: 65_536)
        try writeExactFile(at: nodeModules + "/big2.bin", byteCount: 65_536)
        try writeExactFile(at: keepDir + "/MySecret.PEM", byteCount: 65_536)
        try writeExactFile(at: keepDir + "/normal.dat", byteCount: 16_384)

        let result = BulkTreeScanner.scan(options: BulkScanOptions(
            root: root,
            excludedPrefixes: [excludedDir],
            blockedSuffixes: ["node_modules"],
            secretGlobs: ["*.pem"],
            maxWorkers: 2
        ))
        #expect(result.status == .complete)
        let alloc = try #require(result.allocatedBytes)
        #expect(alloc >= 16_384)
        #expect(alloc < 40_000)
    }

    @Test func maxEntriesAndTimeoutProducePartialStatus() throws {
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)

        for i in 0..<40 {
            try writeExactFile(at: root + "/file_\(i).dat", byteCount: 4_096)
        }

        let limited = BulkTreeScanner.scan(options: BulkScanOptions(
            root: root,
            maxEntries: 10,
            maxWorkers: 2
        ))
        #expect(limited.status == .partial)
        #expect(limited.truncatedReason == "max_entries")
        #expect(limited.entries <= 10)
        #expect(limited.entries > 0)

        let timedOut = BulkTreeScanner.scan(options: BulkScanOptions(
            root: root,
            timeoutMs: 0,
            maxWorkers: 2
        ))
        #expect(timedOut.status == .partial)
        #expect(timedOut.truncatedReason == "timeout")
    }

    @Test func topChildrenTop15SortedDescendingBytesThenPath() throws {
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)

        var specs: [(String, Bool, Int)] = [
            ("dir_a", true, 65_536),
            ("dir_b", true, 32_768),
            ("dir_c", true, 32_768),
            ("file_d", false, 16_384),
            ("dir_e", true, 8_192),
        ]
        for idx in 1...12 {
            specs.append((String(format: "extra_%02d", idx), false, 4_096))
        }
        for (name, isDir, sz) in specs {
            if isDir {
                let d = root + "/" + name
                try FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
                try writeExactFile(at: d + "/payload.bin", byteCount: sz)
            } else {
                try writeExactFile(at: root + "/" + name, byteCount: sz)
            }
        }

        let detailed = BulkTreeScanner.scan(options: BulkScanOptions(
            root: root,
            aggregateOnly: false,
            maxWorkers: 2
        ))
        #expect(detailed.status == .complete)
        try #require(detailed.topChildren.count == 15)
        #expect(detailed.topChildren.prefix(5).map(\.name) == ["dir_a", "dir_b", "dir_c", "file_d", "dir_e"])
        #expect(detailed.topChildren[0].bytes >= 65_536)
        #expect(detailed.topChildren[1].bytes == detailed.topChildren[2].bytes)
        #expect(detailed.topChildren[1].path < detailed.topChildren[2].path)

        let agg = BulkTreeScanner.scan(options: BulkScanOptions(
            root: root,
            aggregateOnly: true,
            maxWorkers: 2
        ))
        #expect(agg.status == .complete)
        #expect(agg.topChildren.isEmpty)
    }

    @Test func openNoFollowAnyRejectsSymlinkInPath() throws {
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)

        let target = root + "/real_dir"
        let nested = target + "/child"
        let sym = root + "/sym_dir"
        try FileManager.default.createDirectory(atPath: nested, withIntermediateDirectories: true)
        #expect(symlink(target, sym) == 0)

        let fd0 = BulkTreeScanner.openDirectoryNoFollowAny(path: target)
        #expect(fd0 >= 0)
        if fd0 >= 0 { close(fd0) }

        let fd1 = BulkTreeScanner.openDirectoryNoFollowAny(path: sym)
        #expect(fd1 < 0)
        if fd1 >= 0 { close(fd1) }

        let fd2 = BulkTreeScanner.openDirectoryNoFollowAny(path: sym + "/child")
        #expect(fd2 < 0)
        if fd2 >= 0 { close(fd2) }

        let canonicalRejected = BulkTreeScanner.scan(options: BulkScanOptions(
            root: sym,
            requireCanonicalRoot: true
        ))
        #expect(canonicalRejected.status == .unavailable)
        #expect(canonicalRejected.allocatedBytes == nil)
    }

    @Test func rpcAndAPFSProbeIntegration() throws {
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)
        let f = root + "/sample.bin"
        try writeExactFile(at: f, byteCount: 32_768)

        let hello = handleRPC(mode: .mutator, request: ["method": "hello", "id": 1])
        let helloResult = try #require(hello["result"] as? [String: Any])
        let caps = try #require(helloResult["capabilities"] as? [String])
        #expect(caps.contains("scan_path_tree"))

        let denied = handleRPC(mode: .extract, request: [
            "method": "scan_path_tree",
            "id": 2,
            "params": ["root": root],
        ])
        let errObj = try #require(denied["error"] as? [String: Any])
        #expect(errObj["code"] as? Int == -32005)

        let scanResp = handleRPC(mode: .mutator, request: [
            "method": "scan_path_tree",
            "id": 3,
            "params": ["root": root, "aggregate_only": false],
        ])
        let scanRes = try #require(scanResp["result"] as? [String: Any])
        #expect(scanRes["status"] as? String == "complete")
        #expect((scanRes["allocated_bytes"] as? Int64 ?? 0) >= 32_768)
        #expect((scanRes["private_footprint_bytes"] as? Int64 ?? 0) >= 32_768)

        let noPrivResp = handleRPC(mode: .mutator, request: [
            "method": "scan_path_tree",
            "id": 4,
            "params": ["root": root, "include_private_size": false],
        ])
        let noPrivRes = try #require(noPrivResp["result"] as? [String: Any])
        #expect(noPrivRes["status"] as? String == "complete")
        #expect((noPrivRes["allocated_bytes"] as? Int64 ?? 0) >= 32_768)
        #expect(noPrivRes["private_footprint_bytes"] is NSNull)

        let apfsRes = APFSProbe.probeAPFSSpace(params: [
            "volume_path": "/",
            "candidate_paths": [root, f],
        ])
        let allocMap = try #require(apfsRes["allocated_sizes_by_path"] as? [String: Int64])
        let privMap = try #require(apfsRes["private_sizes_by_path"] as? [String: Int64])
        let statusMap = try #require(apfsRes["scan_statuses_by_path"] as? [String: String])
        #expect((allocMap[root] ?? 0) >= 32_768)
        #expect((privMap[f] ?? 0) >= 32_768)
        #expect(statusMap[root] == "complete")
        #expect(statusMap[f] == "complete")

        let apfsRefreshed = APFSProbe.probeAPFSSpace(params: [
            "volume_path": "/",
            "candidate_paths": [f],
            "force_refresh_snapshots": true,
        ])
        let privMap2 = try #require(apfsRefreshed["private_sizes_by_path"] as? [String: Int64])
        #expect((privMap2[f] ?? 0) >= 32_768)
    }

    @Test func skippedPermissionDirAffectsAggregateOnlyStatus() throws {
        guard geteuid() != 0 else { return }
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)

        let locked = root + "/locked"
        let openDir = root + "/open"
        try FileManager.default.createDirectory(atPath: locked, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: openDir, withIntermediateDirectories: true)
        try writeExactFile(at: openDir + "/ok.bin", byteCount: 8_192)
        #expect(chmod(locked, 0o000) == 0)
        defer { _ = chmod(locked, 0o755) }

        let agg = BulkTreeScanner.scan(options: BulkScanOptions(
            root: root,
            aggregateOnly: true,
            maxWorkers: 2
        ))
        #expect(agg.skippedPermissionDirs == 1)
        #expect(agg.status == .partial)
        #expect(agg.truncatedReason == nil)

        let detailed = BulkTreeScanner.scan(options: BulkScanOptions(
            root: root,
            aggregateOnly: false,
            maxWorkers: 2
        ))
        #expect(detailed.skippedPermissionDirs == 1)
        #expect(detailed.status == .complete)
    }

    @Test func partialCloneExactPrivateSize() throws {
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)

        let orig = root + "/orig.bin"
        let partialClone = root + "/partial_clone.bin"
        try writeExactFile(at: orig, byteCount: 131_072, fill: 0x41)

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/cp")
        proc.arguments = ["-c", orig, partialClone]
        try proc.run()
        proc.waitUntilExit()
        #expect(proc.terminationStatus == 0)

        let handle = try #require(FileHandle(forUpdatingAtPath: partialClone))
        try handle.seek(toOffset: 0)
        try handle.write(contentsOf: Data(repeating: 0x99, count: 4_096))
        try handle.close()

        let origPriv = try #require(BulkTreeScanner.querySingleFilePrivateSize(path: orig))
        let clonePriv = try #require(BulkTreeScanner.querySingleFilePrivateSize(path: partialClone))

        var rootSt = stat()
        #expect(lstat(root, &rootSt) == 0)
        let expectedPriv = Int64(rootSt.st_blocks) * 512 + origPriv + clonePriv

        let result = BulkTreeScanner.scan(options: BulkScanOptions(root: root, maxWorkers: 2))
        #expect(result.status == .complete)
        let alloc = try #require(result.allocatedBytes)
        let priv = try #require(result.privateFootprintBytes)
        #expect(alloc >= 131_072 * 2)
        #expect(priv > 0)
        #expect(priv < alloc)
        #expect(priv == expectedPriv)
    }

    @Test func measureCandidatePathsSharedPool() throws {
        let tmp = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: tmp) }
        let root = canonicalPath(tmp.path)

        let dir1 = root + "/cand1"
        let dir1Sub = dir1 + "/nested"
        let dir2 = root + "/cand2"
        let partialDir = root + "/partial_dir"
        let lockedChild = partialDir + "/locked"
        let lockedRoot = root + "/locked_root"
        let singleFile = root + "/single.bin"
        let missingPath = root + "/does_not_exist"

        try FileManager.default.createDirectory(atPath: dir1Sub, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: dir2, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: lockedChild, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: lockedRoot, withIntermediateDirectories: true)

        try writeExactFile(at: dir1 + "/a.bin", byteCount: 32_768)
        try writeExactFile(at: dir1Sub + "/b.bin", byteCount: 16_384)
        try writeExactFile(at: dir2 + "/c.bin", byteCount: 65_536)
        try writeExactFile(at: partialDir + "/ok.bin", byteCount: 8_192)
        try writeExactFile(at: singleFile, byteCount: 12_288)

        if geteuid() != 0 {
            #expect(chmod(lockedChild, 0o000) == 0)
            #expect(chmod(lockedRoot, 0o000) == 0)
        }
        defer {
            _ = chmod(lockedChild, 0o755)
            _ = chmod(lockedRoot, 0o755)
        }

        let res = BulkTreeScanner.measureCandidatePaths(
            [dir1, dir2, partialDir, lockedRoot, singleFile, missingPath],
            maxWorkers: 4
        )
        #expect(res.scanStatusesByPath[dir1] == "complete")
        #expect(res.scanStatusesByPath[dir2] == "complete")
        #expect(res.scanStatusesByPath[singleFile] == "complete")
        #expect(res.scanStatusesByPath[missingPath] == "unavailable")
        #expect((res.allocatedSizesByPath[dir1] ?? 0) >= 49_152)
        #expect((res.privateSizesByPath[dir1] ?? 0) >= 49_152)
        #expect((res.allocatedSizesByPath[dir2] ?? 0) >= 65_536)
        #expect((res.allocatedSizesByPath[singleFile] ?? 0) >= 12_288)
        #expect(res.allocatedSizesByPath[missingPath] == nil)

        if geteuid() != 0 {
            #expect(res.scanStatusesByPath[partialDir] == "partial")
            #expect((res.allocatedSizesByPath[partialDir] ?? 0) >= 8_192)
            #expect(res.scanStatusesByPath[lockedRoot] == "unavailable")
            #expect(res.allocatedSizesByPath[lockedRoot] == nil)
        }
    }
}
