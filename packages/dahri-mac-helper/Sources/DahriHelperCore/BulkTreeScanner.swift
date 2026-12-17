import Darwin
import Foundation
import os

public enum ScanStatus: String, Sendable, Equatable {
    case complete
    case partial
    case unavailable
}

public struct ChildSizeEntry: Sendable, Equatable {
    public let name: String
    public let path: String
    public let bytes: Int64

    public init(name: String, path: String, bytes: Int64) {
        self.name = name
        self.path = path
        self.bytes = bytes
    }

    public func toJSONDict() -> [String: Any] {
        [
            "name": name,
            "path": path,
            "bytes": bytes,
        ]
    }
}

public struct BulkScanOptions: Sendable {
    public let root: String
    public let timeoutMs: Int
    public let maxEntries: Int
    public let excludedPrefixes: [String]
    public let blockedSuffixes: [String]
    public let secretGlobs: [String]
    public let aggregateOnly: Bool
    public let requireCanonicalRoot: Bool
    public let maxWorkers: Int?
    public let includePrivateSize: Bool

    public init(
        root: String,
        timeoutMs: Int = 30_000,
        maxEntries: Int = 300_000,
        excludedPrefixes: [String] = [],
        blockedSuffixes: [String] = [],
        secretGlobs: [String] = [],
        aggregateOnly: Bool = false,
        requireCanonicalRoot: Bool = false,
        maxWorkers: Int? = nil,
        includePrivateSize: Bool = true
    ) {
        self.root = root
        self.timeoutMs = timeoutMs
        self.maxEntries = maxEntries
        self.excludedPrefixes = excludedPrefixes
        self.blockedSuffixes = blockedSuffixes
        self.secretGlobs = secretGlobs
        self.aggregateOnly = aggregateOnly
        self.requireCanonicalRoot = requireCanonicalRoot
        self.maxWorkers = maxWorkers
        self.includePrivateSize = includePrivateSize
    }
}

public struct BulkScanResult: Sendable, Equatable {
    public let allocatedBytes: Int64?
    public let privateFootprintBytes: Int64?
    public let status: ScanStatus
    public let entries: Int
    public let skippedPermissionDirs: Int
    public let topChildren: [ChildSizeEntry]
    public let truncatedReason: String?

    public init(
        allocatedBytes: Int64?,
        privateFootprintBytes: Int64?,
        status: ScanStatus,
        entries: Int = 0,
        skippedPermissionDirs: Int = 0,
        topChildren: [ChildSizeEntry] = [],
        truncatedReason: String? = nil
    ) {
        self.allocatedBytes = allocatedBytes
        self.privateFootprintBytes = privateFootprintBytes
        self.status = status
        self.entries = entries
        self.skippedPermissionDirs = skippedPermissionDirs
        self.topChildren = topChildren
        self.truncatedReason = truncatedReason
    }

    public func toJSONDict() -> [String: Any] {
        [
            "allocated_bytes": allocatedBytes ?? NSNull(),
            "private_footprint_bytes": privateFootprintBytes ?? NSNull(),
            "status": status.rawValue,
            "entries": entries,
            "skipped_permission_dirs": skippedPermissionDirs,
            "top_children": topChildren.map { $0.toJSONDict() },
            "truncated_reason": truncatedReason ?? NSNull(),
        ]
    }
}

public struct CandidateMeasurementResult: Sendable, Equatable {
    public let allocatedSizesByPath: [String: Int64]
    public let privateSizesByPath: [String: Int64]
    public let scanStatusesByPath: [String: String]

    public init(
        allocatedSizesByPath: [String: Int64],
        privateSizesByPath: [String: Int64],
        scanStatusesByPath: [String: String]
    ) {
        self.allocatedSizesByPath = allocatedSizesByPath
        self.privateSizesByPath = privateSizesByPath
        self.scanStatusesByPath = scanStatusesByPath
    }
}

struct ParsedBulkEntry: Sendable, Equatable {
    let name: String
    let entryError: UInt32
    let hasDevID: Bool
    let devID: Int32
    let hasObjType: Bool
    let objType: UInt32
    let hasFlags: Bool
    let flags: UInt32
    let hasFileID: Bool
    let fileID: UInt64
    let hasMountStatus: Bool
    let mountStatus: UInt32
    let hasLinkCount: Bool
    let linkCount: UInt32
    let hasAllocSize: Bool
    let allocSize: Int64
    let hasExtFlags: Bool
    let extFlags: UInt64
    let recordLength: UInt32
}

private struct InodeKey: Hashable, Sendable {
    let dev: Int32
    let fileID: UInt64
}

private struct PendingHardlink: Sendable {
    let key: InodeKey
    let allocatedBytes: Int64
    let privateBytes: Int64
    let topChildPath: String?
}

private struct DirTask: Sendable {
    let targetIndex: Int
    let path: String
    let topChildPath: String?
    let expectedInode: UInt64
    let preopenedFD: Int32?
    let isRoot: Bool
}

private struct ScanFilter: Sendable {
    let excludedPrefixes: [String]
    let blockedSuffixes: [String]
    let secretGlobsLower: [String]
    let hasPathFilters: Bool

    static let empty = ScanFilter(excludedPrefixes: [], blockedSuffixes: [], secretGlobs: [])

    init(excludedPrefixes: [String], blockedSuffixes: [String], secretGlobs: [String]) {
        var normalizedPrefixes: [String] = []
        var seenPrefixes: Set<String> = []
        for raw in excludedPrefixes where !raw.isEmpty {
            let expanded = (raw as NSString).expandingTildeInPath
            let trimmed = Self.trimTrailingSlashes(expanded)
            if seenPrefixes.insert(trimmed).inserted {
                normalizedPrefixes.append(trimmed)
            }
            if let resolved = Self.resolvePath(trimmed) {
                let resolvedTrimmed = Self.trimTrailingSlashes(resolved)
                if seenPrefixes.insert(resolvedTrimmed).inserted {
                    normalizedPrefixes.append(resolvedTrimmed)
                }
            }
        }
        self.excludedPrefixes = normalizedPrefixes

        var normalizedSuffixes: [String] = []
        for raw in blockedSuffixes where !raw.isEmpty {
            let trimmed = Self.trimTrailingSlashes(raw)
            guard !trimmed.isEmpty, trimmed != "/" else { continue }
            normalizedSuffixes.append(trimmed.hasPrefix("/") ? trimmed : "/" + trimmed)
        }
        self.blockedSuffixes = normalizedSuffixes

        self.secretGlobsLower = secretGlobs
            .filter { !$0.isEmpty }
            .map { $0.lowercased() }
        self.hasPathFilters = !normalizedPrefixes.isEmpty || !normalizedSuffixes.isEmpty
    }

    private static func trimTrailingSlashes(_ path: String) -> String {
        if path == "/" { return "/" }
        var p = path
        while p.count > 1 && p.hasSuffix("/") {
            p.removeLast()
        }
        return p
    }

    private static func resolvePath(_ path: String) -> String? {
        guard let cStr = realpath(path, nil) else { return nil }
        defer { free(cStr) }
        return String(cString: cStr)
    }

    func isExcludedPrefix(_ path: String) -> Bool {
        for prefix in excludedPrefixes {
            if prefix == "/" || path == prefix { return true }
            if path.hasPrefix(prefix + "/") { return true }
        }
        return false
    }

    func hasBlockedSuffix(_ path: String) -> Bool {
        for suffix in blockedSuffixes where path.hasSuffix(suffix) {
            return true
        }
        return false
    }

    func matchesSecretGlob(_ name: String) -> Bool {
        guard !secretGlobsLower.isEmpty else { return false }
        let lowerName = name.lowercased()
        return lowerName.withCString { namePtr in
            for pattern in secretGlobsLower {
                let matched = pattern.withCString { patPtr in
                    fnmatch(patPtr, namePtr, 0) == 0
                }
                if matched { return true }
            }
            return false
        }
    }
}

private final class TargetScanState: @unchecked Sendable {
    private struct EntryState {
        var entries: Int = 0
        var truncatedReason: String? = nil
        var deadlineNs: UInt64? = nil
    }

    private let entryLock: OSAllocatedUnfairLock<EntryState>
    private let totalsLock = NSLock()

    let rawPath: String
    let rootDev: Int32
    let expectedRootInode: UInt64
    let timeoutMs: Int
    let maxEntries: Int
    let aggregateOnly: Bool
    let includePrivateSize: Bool
    let filter: ScanFilter

    private var rootUnavailable: Bool = false
    private var allocatedBytes: Int64
    private var privateFootprintBytes: Int64
    private var skippedPermissionDirs: Int = 0
    private var seenInodes: Set<InodeKey> = []
    private var childBytes: [String: Int64] = [:]

    init(
        rawPath: String,
        rootDev: Int32,
        expectedRootInode: UInt64,
        rootSelfBytes: Int64,
        timeoutMs: Int,
        maxEntries: Int,
        aggregateOnly: Bool,
        includePrivateSize: Bool,
        filter: ScanFilter,
        prestartedDeadlineNs: UInt64?
    ) {
        self.rawPath = rawPath
        self.rootDev = rootDev
        self.expectedRootInode = expectedRootInode
        self.allocatedBytes = rootSelfBytes
        self.privateFootprintBytes = rootSelfBytes
        self.timeoutMs = timeoutMs
        self.maxEntries = max(0, maxEntries)
        self.aggregateOnly = aggregateOnly
        self.includePrivateSize = includePrivateSize
        self.filter = filter
        self.entryLock = OSAllocatedUnfairLock(
            initialState: EntryState(entries: 0, truncatedReason: nil, deadlineNs: prestartedDeadlineNs)
        )
    }

    func ensureDeadlineStarted() -> UInt64 {
        entryLock.withLock { state in
            if let existing = state.deadlineNs {
                return existing
            }
            let now = DispatchTime.now().uptimeNanoseconds
            let deadline = now &+ (UInt64(max(0, timeoutMs)) &* 1_000_000)
            state.deadlineNs = deadline
            return deadline
        }
    }

    var isTruncated: Bool {
        entryLock.withLock { $0.truncatedReason != nil }
    }

    func isTimedOut() -> Bool {
        let deadline = ensureDeadlineStarted()
        if timeoutMs <= 0 || DispatchTime.now().uptimeNanoseconds >= deadline {
            markTruncated("timeout")
            return true
        }
        return false
    }

    func markTruncated(_ reason: String) {
        entryLock.withLock { state in
            if state.truncatedReason == nil {
                state.truncatedReason = reason
            }
        }
    }

    func claimEntries(upTo count: Int) -> Int {
        guard count > 0 else { return 0 }
        return entryLock.withLock { state in
            if state.truncatedReason != nil {
                return 0
            }
            let remaining = maxEntries - state.entries
            if remaining <= 0 {
                state.truncatedReason = "max_entries"
                return 0
            }
            if count <= remaining {
                state.entries += count
                return count
            } else {
                state.entries += remaining
                state.truncatedReason = "max_entries"
                return remaining
            }
        }
    }

    func markRootUnavailable() {
        totalsLock.lock()
        rootUnavailable = true
        totalsLock.unlock()
    }

    func addRootSelfBytes(_ bytes: Int64) {
        totalsLock.lock()
        allocatedBytes += bytes
        privateFootprintBytes += bytes
        totalsLock.unlock()
    }

    func mergeDeltas(
        allocatedDelta: Int64,
        privateDelta: Int64,
        skippedDelta: Int,
        topChildDelta: [String: Int64],
        hardlinks: [PendingHardlink]
    ) {
        totalsLock.lock()
        allocatedBytes += allocatedDelta
        privateFootprintBytes += privateDelta
        skippedPermissionDirs += skippedDelta

        if !aggregateOnly {
            for (k, v) in topChildDelta {
                childBytes[k, default: 0] += v
            }
        }

        for hl in hardlinks {
            if seenInodes.insert(hl.key).inserted {
                allocatedBytes += hl.allocatedBytes
                privateFootprintBytes += hl.privateBytes
                if !aggregateOnly, let topPath = hl.topChildPath {
                    childBytes[topPath, default: 0] += hl.allocatedBytes
                }
            }
        }
        totalsLock.unlock()
    }

    func finalizeResult() -> BulkScanResult {
        totalsLock.lock()
        let unavailable = rootUnavailable
        let alloc = allocatedBytes
        let priv = privateFootprintBytes
        let skipped = skippedPermissionDirs
        let children = childBytes
        totalsLock.unlock()

        if unavailable {
            return BulkScanResult(allocatedBytes: nil, privateFootprintBytes: nil, status: .unavailable)
        }

        let (totalEntries, truncated) = entryLock.withLock { state in
            (min(state.entries, maxEntries), state.truncatedReason)
        }

        let status: ScanStatus
        if truncated != nil || (aggregateOnly && skipped > 0) {
            status = .partial
        } else {
            status = .complete
        }

        let topChildren: [ChildSizeEntry]
        if aggregateOnly {
            topChildren = []
        } else {
            topChildren = children
                .sorted { lhs, rhs in
                    if lhs.value != rhs.value { return lhs.value > rhs.value }
                    return lhs.key < rhs.key
                }
                .prefix(15)
                .map { path, bytes in
                    ChildSizeEntry(
                        name: URL(fileURLWithPath: path).lastPathComponent,
                        path: path,
                        bytes: bytes
                    )
                }
        }

        return BulkScanResult(
            allocatedBytes: alloc,
            privateFootprintBytes: includePrivateSize ? priv : nil,
            status: status,
            entries: totalEntries,
            skippedPermissionDirs: skipped,
            topChildren: topChildren,
            truncatedReason: truncated
        )
    }
}

private final class SharedWorkPool: @unchecked Sendable {
    private let condition = NSCondition()
    private var stack: [DirTask]
    private var activeWorkers: Int = 0
    private var done: Bool = false
    let targets: [TargetScanState]

    init(initialTasks: [DirTask], targets: [TargetScanState]) {
        self.stack = initialTasks
        self.targets = targets
        if initialTasks.isEmpty {
            self.done = true
        }
    }

    func nextTask() -> DirTask? {
        condition.lock()
        defer { condition.unlock() }
        while true {
            while stack.isEmpty && !done {
                if activeWorkers == 0 {
                    done = true
                    condition.broadcast()
                    return nil
                }
                condition.wait()
            }
            if done {
                return nil
            }
            let task = stack.removeLast()
            if targets[task.targetIndex].isTruncated {
                if let preFD = task.preopenedFD { close(preFD) }
                continue
            }
            activeWorkers += 1
            return task
        }
    }

    func finishTask(
        targetIndex: Int,
        allocatedDelta: Int64,
        privateDelta: Int64,
        skippedDelta: Int,
        topChildDelta: [String: Int64],
        hardlinks: [PendingHardlink],
        childDirs: [DirTask]
    ) {
        let target = targets[targetIndex]
        target.mergeDeltas(
            allocatedDelta: allocatedDelta,
            privateDelta: privateDelta,
            skippedDelta: skippedDelta,
            topChildDelta: topChildDelta,
            hardlinks: hardlinks
        )

        condition.lock()
        if !childDirs.isEmpty && !target.isTruncated {
            stack.append(contentsOf: childDirs)
            if childDirs.count == 1 {
                condition.signal()
            } else {
                condition.broadcast()
            }
        }
        activeWorkers -= 1
        if stack.isEmpty && activeWorkers == 0 {
            done = true
            condition.broadcast()
        }
        condition.unlock()
    }
}

public enum BulkTreeScanner {
    private static let bulkBufferSize = 131_072
    private static let checkTimeoutEveryEntries = 128

    private static func makeAttrList(includePrivateSize: Bool = true) -> attrlist {
        var attrList = attrlist()
        attrList.bitmapcount = UInt16(ATTR_BIT_MAP_COUNT)
        attrList.commonattr = attrgroup_t(ATTR_CMN_RETURNED_ATTRS)
            | attrgroup_t(ATTR_CMN_ERROR)
            | attrgroup_t(ATTR_CMN_NAME)
            | attrgroup_t(ATTR_CMN_DEVID)
            | attrgroup_t(ATTR_CMN_OBJTYPE)
            | attrgroup_t(ATTR_CMN_FLAGS)
            | attrgroup_t(ATTR_CMN_FILEID)
        attrList.volattr = 0
        attrList.dirattr = attrgroup_t(ATTR_DIR_MOUNTSTATUS)
        attrList.fileattr = attrgroup_t(ATTR_FILE_LINKCOUNT)
            | attrgroup_t(ATTR_FILE_ALLOCSIZE)
        attrList.forkattr = includePrivateSize ? attrgroup_t(ATTR_CMNEXT_EXT_FLAGS) : 0
        return attrList
    }

    static func openDirectoryNoFollowAny(path: String) -> Int32 {
        path.withCString { cPath in
            open(cPath, O_RDONLY | O_DIRECTORY | O_NOFOLLOW_ANY)
        }
    }

    static func parseBulkRecord(at ptr: UnsafeRawPointer, maxBytes: Int) -> ParsedBulkEntry? {
        let headerMin = 4 + MemoryLayout<attribute_set_t>.size
        guard maxBytes >= headerMin else { return nil }
        let recordLen = ptr.loadUnaligned(as: UInt32.self)
        guard recordLen >= UInt32(headerMin), Int(recordLen) <= maxBytes else {
            return nil
        }

        let recordEnd = ptr.advanced(by: Int(recordLen))
        var cur = ptr.advanced(by: 4)
        let returned = cur.loadUnaligned(as: attribute_set_t.self)
        cur = cur.advanced(by: MemoryLayout<attribute_set_t>.size)

        var entryError: UInt32 = 0
        if (returned.commonattr & attrgroup_t(ATTR_CMN_ERROR)) != 0 {
            guard cur.advanced(by: 4) <= recordEnd else { return nil }
            entryError = cur.loadUnaligned(as: UInt32.self)
            cur = cur.advanced(by: 4)
        }

        var name = ""
        if (returned.commonattr & attrgroup_t(ATTR_CMN_NAME)) != 0 {
            guard cur.advanced(by: MemoryLayout<attrreference_t>.size) <= recordEnd else { return nil }
            let nameRefPtr = cur
            let nameRef = nameRefPtr.loadUnaligned(as: attrreference_t.self)
            cur = cur.advanced(by: MemoryLayout<attrreference_t>.size)
            let offset = Int(nameRef.attr_dataoffset)
            let nameStart = nameRefPtr.advanced(by: offset)
            if nameStart >= ptr && nameStart < recordEnd && nameRef.attr_length > 0 {
                let remaining = recordEnd - nameStart
                let boundedLen = min(Int(nameRef.attr_length), remaining)
                let bytes = UnsafeRawBufferPointer(start: nameStart, count: boundedLen)
                if let nulIdx = bytes.firstIndex(of: 0) {
                    name = String(decoding: bytes[..<nulIdx], as: UTF8.self)
                } else {
                    name = String(decoding: bytes, as: UTF8.self)
                }
            }
        }

        var hasDevID = false
        var devID: Int32 = 0
        if (returned.commonattr & attrgroup_t(ATTR_CMN_DEVID)) != 0 {
            guard cur.advanced(by: 4) <= recordEnd else { return nil }
            devID = cur.loadUnaligned(as: Int32.self)
            hasDevID = true
            cur = cur.advanced(by: 4)
        }

        var hasObjType = false
        var objType: UInt32 = 0
        if (returned.commonattr & attrgroup_t(ATTR_CMN_OBJTYPE)) != 0 {
            guard cur.advanced(by: 4) <= recordEnd else { return nil }
            objType = cur.loadUnaligned(as: UInt32.self)
            hasObjType = true
            cur = cur.advanced(by: 4)
        }

        var hasFlags = false
        var flags: UInt32 = 0
        if (returned.commonattr & attrgroup_t(ATTR_CMN_FLAGS)) != 0 {
            guard cur.advanced(by: 4) <= recordEnd else { return nil }
            flags = cur.loadUnaligned(as: UInt32.self)
            hasFlags = true
            cur = cur.advanced(by: 4)
        }

        var hasFileID = false
        var fileID: UInt64 = 0
        if (returned.commonattr & attrgroup_t(ATTR_CMN_FILEID)) != 0 {
            guard cur.advanced(by: 8) <= recordEnd else { return nil }
            fileID = cur.loadUnaligned(as: UInt64.self)
            hasFileID = true
            cur = cur.advanced(by: 8)
        }

        var hasMountStatus = false
        var mountStatus: UInt32 = 0
        if (returned.dirattr & attrgroup_t(ATTR_DIR_MOUNTSTATUS)) != 0 {
            guard cur.advanced(by: 4) <= recordEnd else { return nil }
            mountStatus = cur.loadUnaligned(as: UInt32.self)
            hasMountStatus = true
            cur = cur.advanced(by: 4)
        }

        var hasLinkCount = false
        var linkCount: UInt32 = 0
        if (returned.fileattr & attrgroup_t(ATTR_FILE_LINKCOUNT)) != 0 {
            guard cur.advanced(by: 4) <= recordEnd else { return nil }
            linkCount = cur.loadUnaligned(as: UInt32.self)
            hasLinkCount = true
            cur = cur.advanced(by: 4)
        }

        var hasAllocSize = false
        var allocSize: Int64 = 0
        if (returned.fileattr & attrgroup_t(ATTR_FILE_ALLOCSIZE)) != 0 {
            guard cur.advanced(by: 8) <= recordEnd else { return nil }
            allocSize = cur.loadUnaligned(as: Int64.self)
            hasAllocSize = true
            cur = cur.advanced(by: 8)
        }

        var hasExtFlags = false
        var extFlags: UInt64 = 0
        if (returned.forkattr & attrgroup_t(ATTR_CMNEXT_EXT_FLAGS)) != 0 {
            guard cur.advanced(by: 8) <= recordEnd else { return nil }
            extFlags = cur.loadUnaligned(as: UInt64.self)
            hasExtFlags = true
            cur = cur.advanced(by: 8)
        }

        return ParsedBulkEntry(
            name: name,
            entryError: entryError,
            hasDevID: hasDevID,
            devID: devID,
            hasObjType: hasObjType,
            objType: objType,
            hasFlags: hasFlags,
            flags: flags,
            hasFileID: hasFileID,
            fileID: fileID,
            hasMountStatus: hasMountStatus,
            mountStatus: mountStatus,
            hasLinkCount: hasLinkCount,
            linkCount: linkCount,
            hasAllocSize: hasAllocSize,
            allocSize: allocSize,
            hasExtFlags: hasExtFlags,
            extFlags: extFlags,
            recordLength: recordLen
        )
    }

    static func shouldSkipEntry(_ entry: ParsedBulkEntry, rootDev: Int32) -> Bool {
        if entry.entryError != 0 { return true }
        if entry.name.isEmpty || entry.name == "." || entry.name == ".." { return true }
        if entry.hasObjType && entry.objType == UInt32(VLNK.rawValue) { return true }
        if entry.hasFlags {
            if (entry.flags & UInt32(SF_DATALESS)) != 0 { return true }
            if (entry.flags & UInt32(SF_FIRMLINK)) != 0 { return true }
        }
        if entry.hasDevID && entry.devID != rootDev { return true }
        if entry.hasObjType && entry.objType == UInt32(VDIR.rawValue) && entry.hasMountStatus {
            if (entry.mountStatus & UInt32(DIR_MNTSTATUS_MNTPOINT)) != 0 { return true }
        }
        return false
    }

    public static func defaultWorkerCount() -> Int {
        let info = ProcessInfo.processInfo
        let thermal = info.thermalState
        if info.isLowPowerModeEnabled || thermal == .serious || thermal == .critical {
            return 2
        }
        return 4
    }

    private static func resolveCanonicalRoot(_ root: String, requireCanonical: Bool) -> String? {
        let expanded = (root as NSString).expandingTildeInPath
        guard !expanded.isEmpty else { return nil }
        guard let cResolved = realpath(expanded, nil) else { return nil }
        defer { free(cResolved) }
        let resolved = String(cString: cResolved)
        if requireCanonical && resolved != expanded {
            return nil
        }
        return resolved
    }

    public static func scan(options: BulkScanOptions) -> BulkScanResult {
        guard let rootReal = resolveCanonicalRoot(options.root, requireCanonical: options.requireCanonicalRoot) else {
            return BulkScanResult(allocatedBytes: nil, privateFootprintBytes: nil, status: .unavailable)
        }

        var rootLstat = stat()
        guard lstat(rootReal, &rootLstat) == 0 else {
            return BulkScanResult(allocatedBytes: nil, privateFootprintBytes: nil, status: .unavailable)
        }
        guard (rootLstat.st_mode & S_IFMT) == S_IFDIR else {
            return BulkScanResult(allocatedBytes: nil, privateFootprintBytes: nil, status: .unavailable)
        }
        if (rootLstat.st_flags & UInt32(SF_DATALESS)) != 0 || (rootLstat.st_flags & UInt32(SF_FIRMLINK)) != 0 {
            return BulkScanResult(allocatedBytes: nil, privateFootprintBytes: nil, status: .unavailable)
        }

        let filter = ScanFilter(
            excludedPrefixes: options.excludedPrefixes,
            blockedSuffixes: options.blockedSuffixes,
            secretGlobs: options.secretGlobs
        )
        if filter.isExcludedPrefix(rootReal) {
            return BulkScanResult(allocatedBytes: nil, privateFootprintBytes: nil, status: .unavailable)
        }

        let rootFD = openDirectoryNoFollowAny(path: rootReal)
        guard rootFD >= 0 else {
            return BulkScanResult(allocatedBytes: nil, privateFootprintBytes: nil, status: .unavailable)
        }

        var rootFstat = stat()
        guard fstat(rootFD, &rootFstat) == 0,
              rootFstat.st_dev == rootLstat.st_dev,
              rootFstat.st_ino == rootLstat.st_ino,
              (rootFstat.st_flags & UInt32(SF_DATALESS)) == 0,
              (rootFstat.st_flags & UInt32(SF_FIRMLINK)) == 0 else {
            close(rootFD)
            return BulkScanResult(allocatedBytes: nil, privateFootprintBytes: nil, status: .unavailable)
        }

        let rootSelfBytes = Int64(rootFstat.st_blocks) * 512
        if options.timeoutMs <= 0 {
            close(rootFD)
            return BulkScanResult(
                allocatedBytes: rootSelfBytes,
                privateFootprintBytes: options.includePrivateSize ? rootSelfBytes : nil,
                status: .partial,
                entries: 0,
                skippedPermissionDirs: 0,
                topChildren: [],
                truncatedReason: "timeout"
            )
        }

        let deadlineNs = DispatchTime.now().uptimeNanoseconds &+ (UInt64(options.timeoutMs) &* 1_000_000)
        let target = TargetScanState(
            rawPath: rootReal,
            rootDev: rootFstat.st_dev,
            expectedRootInode: UInt64(rootFstat.st_ino),
            rootSelfBytes: rootSelfBytes,
            timeoutMs: options.timeoutMs,
            maxEntries: options.maxEntries,
            aggregateOnly: options.aggregateOnly,
            includePrivateSize: options.includePrivateSize,
            filter: filter,
            prestartedDeadlineNs: deadlineNs
        )
        let initialTask = DirTask(
            targetIndex: 0,
            path: rootReal,
            topChildPath: nil,
            expectedInode: UInt64(rootFstat.st_ino),
            preopenedFD: rootFD,
            isRoot: true
        )
        let pool = SharedWorkPool(initialTasks: [initialTask], targets: [target])
        runPool(pool: pool, maxWorkers: options.maxWorkers)
        return target.finalizeResult()
    }

    private static func runPool(pool: SharedWorkPool, maxWorkers: Int?) {
        let workerCount = min(max(maxWorkers ?? defaultWorkerCount(), 1), 6)
        let group = DispatchGroup()
        let queue = DispatchQueue(
            label: "com.das6035.dahri.bulktreescanner",
            qos: .utility,
            attributes: .concurrent
        )

        for _ in 0..<workerCount {
            group.enter()
            queue.async {
                defer { group.leave() }
                runWorker(pool: pool)
            }
        }
        group.wait()
    }

    private static func runWorker(pool: SharedWorkPool) {
        let buffer = UnsafeMutableRawPointer.allocate(byteCount: bulkBufferSize, alignment: 8)
        defer { buffer.deallocate() }
        var attrListFull = makeAttrList(includePrivateSize: true)
        var attrListNoPriv = makeAttrList(includePrivateSize: false)

        while let task = pool.nextTask() {
            let target = pool.targets[task.targetIndex]
            if target.isTimedOut() {
                if let preFD = task.preopenedFD { close(preFD) }
                pool.finishTask(
                    targetIndex: task.targetIndex,
                    allocatedDelta: 0,
                    privateDelta: 0,
                    skippedDelta: 0,
                    topChildDelta: [:],
                    hardlinks: [],
                    childDirs: []
                )
                continue
            }

            let fd: Int32
            if let preFD = task.preopenedFD {
                fd = preFD
            } else {
                let opened = openDirectoryNoFollowAny(path: task.path)
                if opened < 0 {
                    let err = errno
                    if task.isRoot {
                        target.markRootUnavailable()
                    }
                    let skipped = (!task.isRoot && (err == EPERM || err == EACCES)) ? 1 : 0
                    pool.finishTask(
                        targetIndex: task.targetIndex,
                        allocatedDelta: 0,
                        privateDelta: 0,
                        skippedDelta: skipped,
                        topChildDelta: [:],
                        hardlinks: [],
                        childDirs: []
                    )
                    continue
                }
                var st = stat()
                if fstat(opened, &st) != 0
                    || st.st_dev != target.rootDev
                    || (task.expectedInode != 0 && UInt64(st.st_ino) != task.expectedInode)
                    || (st.st_flags & UInt32(SF_DATALESS)) != 0
                    || (st.st_flags & UInt32(SF_FIRMLINK)) != 0 {
                    close(opened)
                    if task.isRoot {
                        target.markRootUnavailable()
                    }
                    pool.finishTask(
                        targetIndex: task.targetIndex,
                        allocatedDelta: 0,
                        privateDelta: 0,
                        skippedDelta: 0,
                        topChildDelta: [:],
                        hardlinks: [],
                        childDirs: []
                    )
                    continue
                }
                if task.isRoot {
                    target.addRootSelfBytes(Int64(st.st_blocks) * 512)
                }
                fd = opened
            }

            var localAlloc: Int64 = 0
            var localPriv: Int64 = 0
            var localSkipped = 0
            var localTopChildren: [String: Int64] = [:]
            var localHardlinks: [PendingHardlink] = []
            var localChildDirs: [DirTask] = []
            var timeoutCheckCounter = 0

            let filter = target.filter
            let aggregateOnly = target.aggregateOnly
            let includePrivateSize = target.includePrivateSize
            let rootDev = target.rootDev

            drainLoop: while true {
                if target.isTimedOut() { break }

                let count = includePrivateSize
                    ? getattrlistbulk(fd, &attrListFull, buffer, bulkBufferSize, UInt64(FSOPT_ATTR_CMN_EXTENDED))
                    : getattrlistbulk(fd, &attrListNoPriv, buffer, bulkBufferSize, UInt64(FSOPT_ATTR_CMN_EXTENDED))

                if count == 0 {
                    break
                }
                if count < 0 {
                    let err = errno
                    if err == EINTR { continue }
                    if err == EPERM || err == EACCES {
                        localSkipped += 1
                    }
                    break
                }

                let permitted = target.claimEntries(upTo: Int(count))
                if permitted == 0 {
                    break
                }

                var rawPtr = UnsafeRawPointer(buffer)
                let bufferEnd = rawPtr.advanced(by: bulkBufferSize)

                for _ in 0..<permitted {
                    timeoutCheckCounter += 1
                    if (timeoutCheckCounter & (checkTimeoutEveryEntries - 1)) == 0 {
                        if target.isTimedOut() {
                            break drainLoop
                        }
                    }

                    let remainingBytes = bufferEnd - rawPtr
                    guard let entry = parseBulkRecord(at: rawPtr, maxBytes: remainingBytes) else {
                        break drainLoop
                    }
                    rawPtr = rawPtr.advanced(by: Int(entry.recordLength))

                    if entry.entryError != 0 {
                        if entry.entryError == UInt32(EPERM) || entry.entryError == UInt32(EACCES) {
                            localSkipped += 1
                        }
                        continue
                    }

                    if shouldSkipEntry(entry, rootDev: rootDev) {
                        continue
                    }

                    if filter.matchesSecretGlob(entry.name) {
                        continue
                    }

                    guard entry.hasObjType else { continue }

                    if entry.objType == UInt32(VDIR.rawValue) {
                        let entryPath = task.path == "/" ? "/\(entry.name)" : "\(task.path)/\(entry.name)"
                        if filter.hasPathFilters && (filter.isExcludedPrefix(entryPath) || filter.hasBlockedSuffix(entryPath)) {
                            continue
                        }
                        let topKey = task.topChildPath ?? (aggregateOnly ? nil : entryPath)
                        if !aggregateOnly && task.topChildPath == nil {
                            localTopChildren[entryPath, default: 0] += 0
                        }
                        localChildDirs.append(
                            DirTask(
                                targetIndex: task.targetIndex,
                                path: entryPath,
                                topChildPath: topKey,
                                expectedInode: entry.hasFileID ? entry.fileID : 0,
                                preopenedFD: nil,
                                isRoot: false
                            )
                        )
                    } else if entry.objType == UInt32(VREG.rawValue) {
                        let needsPartialCloneLookup = includePrivateSize
                            && entry.hasExtFlags
                            && (entry.extFlags & UInt64(EF_MAY_SHARE_BLOCKS)) != 0
                            && (entry.extFlags & UInt64(EF_SHARES_ALL_BLOCKS)) == 0
                        let needsDirectTopChild = !aggregateOnly && task.topChildPath == nil
                        let needsEntryPath = filter.hasPathFilters
                            || needsDirectTopChild
                            || needsPartialCloneLookup
                            || !entry.hasAllocSize

                        let entryPath: String? = needsEntryPath
                            ? (task.path == "/" ? "/\(entry.name)" : "\(task.path)/\(entry.name)")
                            : nil

                        if filter.hasPathFilters, let path = entryPath,
                           filter.isExcludedPrefix(path) || filter.hasBlockedSuffix(path) {
                            continue
                        }

                        let allocBytes: Int64
                        if entry.hasAllocSize {
                            allocBytes = max(0, entry.allocSize)
                        } else if let path = entryPath {
                            var st = stat()
                            if lstat(path, &st) == 0 {
                                allocBytes = Int64(st.st_blocks) * 512
                            } else {
                                allocBytes = 0
                            }
                        } else {
                            allocBytes = 0
                        }

                        let privBytes: Int64
                        if !includePrivateSize {
                            privBytes = 0
                        } else if entry.hasExtFlags {
                            if (entry.extFlags & UInt64(EF_SHARES_ALL_BLOCKS)) != 0 {
                                privBytes = 0
                            } else if (entry.extFlags & UInt64(EF_MAY_SHARE_BLOCKS)) != 0, let path = entryPath {
                                privBytes = querySingleFilePrivateSize(path: path) ?? allocBytes
                            } else {
                                privBytes = allocBytes
                            }
                        } else {
                            privBytes = allocBytes
                        }

                        let topKey = task.topChildPath ?? (aggregateOnly ? nil : entryPath)
                        if entry.hasLinkCount && entry.linkCount > 1 && entry.hasFileID {
                            localHardlinks.append(
                                PendingHardlink(
                                    key: InodeKey(
                                        dev: entry.hasDevID ? entry.devID : rootDev,
                                        fileID: entry.fileID
                                    ),
                                    allocatedBytes: allocBytes,
                                    privateBytes: privBytes,
                                    topChildPath: topKey
                                )
                            )
                        } else {
                            localAlloc += allocBytes
                            localPriv += privBytes
                            if let topKey {
                                localTopChildren[topKey, default: 0] += allocBytes
                            }
                        }
                    }
                }
            }

            // Close fd immediately before pushing child dirs so open_fds <= maxWorkers
            close(fd)

            pool.finishTask(
                targetIndex: task.targetIndex,
                allocatedDelta: localAlloc,
                privateDelta: localPriv,
                skippedDelta: localSkipped,
                topChildDelta: localTopChildren,
                hardlinks: localHardlinks,
                childDirs: localChildDirs
            )
        }
    }

    private struct SingleFilePrivateSizeAttrBuf {
        var length: UInt32 = 0
        var returned: attribute_set_t = attribute_set_t(
            commonattr: 0,
            volattr: 0,
            dirattr: 0,
            fileattr: 0,
            forkattr: 0
        )
        var privateSize: off_t = 0
    }

    static func querySingleFilePrivateSize(path: String) -> Int64? {
        var attrList = attrlist()
        attrList.bitmapcount = UInt16(ATTR_BIT_MAP_COUNT)
        attrList.commonattr = attrgroup_t(ATTR_CMN_RETURNED_ATTRS)
        attrList.forkattr = attrgroup_t(ATTR_CMNEXT_PRIVATESIZE)

        var buf = SingleFilePrivateSizeAttrBuf()
        let rc = getattrlist(
            path,
            &attrList,
            &buf,
            MemoryLayout<SingleFilePrivateSizeAttrBuf>.size,
            UInt32(FSOPT_NOFOLLOW | FSOPT_ATTR_CMN_EXTENDED)
        )
        if rc == 0 && (buf.returned.forkattr & attrgroup_t(ATTR_CMNEXT_PRIVATESIZE)) != 0 {
            return max(0, Int64(buf.privateSize))
        }
        return nil
    }

    private struct SingleFileSizeAttrBuf {
        var length: UInt32 = 0
        var returned: attribute_set_t = attribute_set_t(
            commonattr: 0,
            volattr: 0,
            dirattr: 0,
            fileattr: 0,
            forkattr: 0
        )
        var allocSize: off_t = 0
        var privateSize: off_t = 0
    }

    private static func measureSingleFile(path: String, st: stat) -> (allocated: Int64, privateFootprint: Int64) {
        if (st.st_flags & UInt32(SF_DATALESS)) != 0 || (st.st_flags & UInt32(SF_FIRMLINK)) != 0 {
            return (0, 0)
        }
        if (st.st_mode & S_IFMT) == S_IFLNK {
            return (0, 0)
        }

        var attrList = attrlist()
        attrList.bitmapcount = UInt16(ATTR_BIT_MAP_COUNT)
        attrList.commonattr = attrgroup_t(ATTR_CMN_RETURNED_ATTRS)
        attrList.fileattr = attrgroup_t(ATTR_FILE_ALLOCSIZE)
        attrList.forkattr = attrgroup_t(ATTR_CMNEXT_PRIVATESIZE)

        var buf = SingleFileSizeAttrBuf()
        let rc = getattrlist(
            path,
            &attrList,
            &buf,
            MemoryLayout<SingleFileSizeAttrBuf>.size,
            UInt32(FSOPT_NOFOLLOW | FSOPT_ATTR_CMN_EXTENDED)
        )
        let fallbackAlloc = Int64(st.st_blocks) * 512
        if rc == 0 {
            let alloc: Int64
            if (buf.returned.fileattr & attrgroup_t(ATTR_FILE_ALLOCSIZE)) != 0 {
                alloc = max(0, Int64(buf.allocSize))
            } else {
                alloc = fallbackAlloc
            }
            let priv: Int64
            if (buf.returned.forkattr & attrgroup_t(ATTR_CMNEXT_PRIVATESIZE)) != 0 {
                priv = max(0, Int64(buf.privateSize))
            } else {
                priv = alloc
            }
            return (alloc, priv)
        }
        return (fallbackAlloc, fallbackAlloc)
    }

    public static func measureCandidatePaths(
        _ candidatePaths: [String],
        timeoutMsPerPath: Int = 8_000,
        maxEntriesPerPath: Int = 300_000,
        maxWorkers: Int? = nil
    ) -> CandidateMeasurementResult {
        var allocatedMap: [String: Int64] = [:]
        var privateMap: [String: Int64] = [:]
        var statusMap: [String: String] = [:]

        var targets: [TargetScanState] = []
        var initialTasks: [DirTask] = []
        var seenRawPaths: Set<String> = []

        for candidate in candidatePaths where !candidate.isEmpty {
            if !seenRawPaths.insert(candidate).inserted {
                continue
            }

            let expanded = (candidate as NSString).expandingTildeInPath
            var st = stat()
            guard lstat(expanded, &st) == 0 else {
                statusMap[candidate] = ScanStatus.unavailable.rawValue
                continue
            }

            let fileType = st.st_mode & S_IFMT
            if (st.st_flags & UInt32(SF_DATALESS)) != 0 || fileType == S_IFLNK {
                allocatedMap[candidate] = 0
                privateMap[candidate] = 0
                statusMap[candidate] = ScanStatus.complete.rawValue
                continue
            }

            if fileType != S_IFDIR {
                let sizes = measureSingleFile(path: expanded, st: st)
                allocatedMap[candidate] = sizes.allocated
                privateMap[candidate] = sizes.privateFootprint
                statusMap[candidate] = ScanStatus.complete.rawValue
                continue
            }

            guard let rootReal = resolveCanonicalRoot(expanded, requireCanonical: false) else {
                statusMap[candidate] = ScanStatus.unavailable.rawValue
                continue
            }
            var rootLstat = stat()
            guard lstat(rootReal, &rootLstat) == 0,
                  (rootLstat.st_mode & S_IFMT) == S_IFDIR,
                  (rootLstat.st_flags & UInt32(SF_DATALESS)) == 0,
                  (rootLstat.st_flags & UInt32(SF_FIRMLINK)) == 0 else {
                statusMap[candidate] = ScanStatus.unavailable.rawValue
                continue
            }

            let targetIdx = targets.count
            let state = TargetScanState(
                rawPath: candidate,
                rootDev: rootLstat.st_dev,
                expectedRootInode: UInt64(rootLstat.st_ino),
                rootSelfBytes: 0,
                timeoutMs: timeoutMsPerPath,
                maxEntries: maxEntriesPerPath,
                aggregateOnly: true,
                includePrivateSize: true,
                filter: .empty,
                prestartedDeadlineNs: nil
            )
            targets.append(state)
            initialTasks.append(
                DirTask(
                    targetIndex: targetIdx,
                    path: rootReal,
                    topChildPath: nil,
                    expectedInode: UInt64(rootLstat.st_ino),
                    preopenedFD: nil,
                    isRoot: true
                )
            )
        }

        if !initialTasks.isEmpty {
            let pool = SharedWorkPool(initialTasks: initialTasks.reversed(), targets: targets)
            runPool(pool: pool, maxWorkers: maxWorkers)

            for target in targets {
                let res = target.finalizeResult()
                statusMap[target.rawPath] = res.status.rawValue
                if let alloc = res.allocatedBytes, let priv = res.privateFootprintBytes {
                    allocatedMap[target.rawPath] = alloc
                    privateMap[target.rawPath] = priv
                }
            }
        }

        return CandidateMeasurementResult(
            allocatedSizesByPath: allocatedMap,
            privateSizesByPath: privateMap,
            scanStatusesByPath: statusMap
        )
    }

    private static func intParam(_ any: Any?) -> Int? {
        if let v = any as? Int { return v }
        if let v = any as? Int64 { return Int(v) }
        if let v = any as? Double { return Int(v) }
        if let n = any as? NSNumber { return n.intValue }
        return nil
    }

    public static func scanPathTree(params: [String: Any]) throws -> [String: Any] {
        guard let root = params["root"] as? String, !root.isEmpty else {
            throw RPCError.invalidParams("scan_path_tree requires 'root'")
        }
        let timeoutMs = intParam(params["timeout_ms"]) ?? 30_000
        let maxEntries = intParam(params["max_entries"]) ?? 300_000
        let exclusions = (params["exclusions"] as? [String]) ?? []
        let blockedSuffixes = (params["blocked_suffixes"] as? [String]) ?? []
        let secretGlobs = (params["secret_globs"] as? [String]) ?? []
        let aggregateOnly = (params["aggregate_only"] as? Bool) ?? false
        let requireCanonicalRoot = (params["require_canonical_root"] as? Bool) ?? false
        let maxWorkers = intParam(params["max_workers"])
        let includePrivateSize = (params["include_private_size"] as? Bool) ?? true

        let options = BulkScanOptions(
            root: root,
            timeoutMs: timeoutMs,
            maxEntries: maxEntries,
            excludedPrefixes: exclusions,
            blockedSuffixes: blockedSuffixes,
            secretGlobs: secretGlobs,
            aggregateOnly: aggregateOnly,
            requireCanonicalRoot: requireCanonicalRoot,
            maxWorkers: maxWorkers,
            includePrivateSize: includePrivateSize
        )
        return scan(options: options).toJSONDict()
    }
}
