import CoreServices
import Foundation

public enum FSEventsWatcher {
    private final class WatchConfigBox: @unchecked Sendable {
        var w1Roots: [String] = []
        var appsRoots: [String] = []
        var trashRoots: [String] = []
    }

    private static let activeConfig = WatchConfigBox()

    public static func mapEventKind(flags: FSEventStreamEventFlags) -> String {
        let rescanMask = FSEventStreamEventFlags(
            kFSEventStreamEventFlagMustScanSubDirs
                | kFSEventStreamEventFlagUserDropped
                | kFSEventStreamEventFlagKernelDropped
                | kFSEventStreamEventFlagRootChanged
        )
        if (flags & rescanMask) != 0 {
            return "rescan_required"
        }
        if (flags & FSEventStreamEventFlags(kFSEventStreamEventFlagItemRenamed)) != 0 {
            return "renamed"
        }
        if (flags & FSEventStreamEventFlags(kFSEventStreamEventFlagItemRemoved)) != 0 {
            return "removed"
        }
        if (flags & FSEventStreamEventFlags(kFSEventStreamEventFlagItemCreated)) != 0 {
            return "created"
        }
        return "modified"
    }

    private static func normalizePath(_ rawPath: String) -> String {
        var trimmed = rawPath
        while trimmed.count > 1 && trimmed.hasSuffix("/") {
            trimmed.removeLast()
        }
        if trimmed.hasPrefix("/System/Volumes/Data/") {
            let suffix = String(trimmed.dropFirst("/System/Volumes/Data".count))
            return suffix.isEmpty ? "/" : suffix
        }
        return trimmed
    }

    private static func pathMatchesRoot(_ path: String, root: String) -> Bool {
        let normPath = normalizePath(path)
        let normRoot = normalizePath(root)
        if normRoot.isEmpty {
            return false
        }
        if normPath == normRoot {
            return true
        }
        let prefix = normRoot == "/" ? "/" : normRoot + "/"
        return normPath.hasPrefix(prefix)
    }

    public static func isTopLevelAppBundlePath(_ path: String) -> Bool {
        let norm = normalizePath(path)
        let components = norm.split(separator: "/").map(String.init)
        guard let last = components.last else {
            return false
        }
        let lowerLast = last.lowercased()
        guard lowerLast.hasSuffix(".app"), last.count > 4 else {
            return false
        }
        for ancestor in components.dropLast() {
            if ancestor.lowercased().hasSuffix(".app") {
                return false
            }
        }
        return true
    }

    public static func classifyStreamTag(
        path: String,
        w1Roots: [String],
        appsRoots: [String],
        trashRoots: [String]
    ) -> String {
        if w1Roots.contains(where: { pathMatchesRoot(path, root: $0) }) {
            return "w1"
        }
        if appsRoots.contains(where: { pathMatchesRoot(path, root: $0) }) {
            return "apps"
        }
        if trashRoots.contains(where: { pathMatchesRoot(path, root: $0) }) {
            return "trash"
        }
        return "w1"
    }

    public static func shouldEmitEvent(
        path: String,
        flags: FSEventStreamEventFlags,
        streamTag: String
    ) -> Bool {
        if streamTag == "w1" {
            return true
        }
        let kind = mapEventKind(flags: flags)
        if kind == "rescan_required" {
            return true
        }
        guard kind == "created" || kind == "renamed" || kind == "removed" else {
            return false
        }
        guard isTopLevelAppBundlePath(path) else {
            return false
        }
        let isDir = (flags & FSEventStreamEventFlags(kFSEventStreamEventFlagItemIsDir)) != 0
        let isFile = (flags & FSEventStreamEventFlags(kFSEventStreamEventFlagItemIsFile)) != 0
        if isFile && !isDir {
            return false
        }
        if kind == "removed" {
            return isDir || !isFile
        }
        return isDir
    }

    private static let streamCallback: FSEventStreamCallback = { _, _, numEvents, eventPathsPtr, eventFlags, eventIds in
        let nowNs = Int64(Date().timeIntervalSince1970 * 1_000_000_000.0)
        let cfArray = Unmanaged<CFArray>.fromOpaque(eventPathsPtr).takeUnretainedValue()
        let count = min(numEvents, CFArrayGetCount(cfArray))

        for i in 0..<count {
            let flags = eventFlags[i]
            let eventId = Int64(eventIds[i])

            guard let rawVal = CFArrayGetValueAtIndex(cfArray, i) else { continue }
            let anyObj = Unmanaged<AnyObject>.fromOpaque(rawVal).takeUnretainedValue()

            let path: String?
            if let dict = anyObj as? NSDictionary {
                path = dict[kFSEventStreamEventExtendedDataPathKey as String] as? String
            } else if let str = anyObj as? String {
                path = str
            } else {
                path = nil
            }
            guard let resolvedPath = path, !resolvedPath.isEmpty else { continue }

            let streamTag = classifyStreamTag(
                path: resolvedPath,
                w1Roots: activeConfig.w1Roots,
                appsRoots: activeConfig.appsRoots,
                trashRoots: activeConfig.trashRoots
            )
            guard shouldEmitEvent(path: resolvedPath, flags: flags, streamTag: streamTag) else {
                continue
            }

            let kind = mapEventKind(flags: flags)
            let notification: [String: Any] = [
                "jsonrpc": "2.0",
                "method": "fs_event",
                "params": [
                    "path": resolvedPath,
                    "kind": kind,
                    "event_id": eventId,
                    "timestamp_ns": nowNs,
                    "stream_tag": streamTag,
                ],
            ]
            NDJSONWriter.shared.writeObject(notification)
        }
    }

    public static func runWatchLoop(
        roots: [String],
        appsRoots: [String] = [],
        trashRoots: [String] = []
    ) -> Never {
        var combined: [String] = []
        var seen: Set<String> = []
        for root in roots + appsRoots + trashRoots {
            let trimmed = root.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty && seen.insert(trimmed).inserted {
                combined.append(trimmed)
            }
        }
        guard !combined.isEmpty else {
            stderrLog("error: --mode watch requires at least one root (--root <path> or --roots <p1,p2>)")
            exit(2)
        }

        activeConfig.w1Roots = roots
        activeConfig.appsRoots = appsRoots
        activeConfig.trashRoots = trashRoots

        let cfPaths = combined as CFArray
        let flags = FSEventStreamCreateFlags(
            kFSEventStreamCreateFlagFileEvents
                | kFSEventStreamCreateFlagMarkSelf
                | kFSEventStreamCreateFlagIgnoreSelf
                | kFSEventStreamCreateFlagUseExtendedData
                | kFSEventStreamCreateFlagUseCFTypes
        )

        var context = FSEventStreamContext(
            version: 0,
            info: nil,
            retain: nil,
            release: nil,
            copyDescription: nil
        )

        guard let stream = FSEventStreamCreate(
            kCFAllocatorDefault,
            streamCallback,
            &context,
            cfPaths,
            FSEventStreamEventId(kFSEventStreamEventIdSinceNow),
            0.8,
            flags
        ) else {
            stderrLog("error: FSEventStreamCreate failed for roots=\(combined)")
            exit(1)
        }

        let queue = DispatchQueue(label: "com.das6035.dahri.fsevents", qos: .utility)
        FSEventStreamSetDispatchQueue(stream, queue)
        guard FSEventStreamStart(stream) else {
            stderrLog("error: FSEventStreamStart failed")
            FSEventStreamInvalidate(stream)
            FSEventStreamRelease(stream)
            exit(1)
        }

        stderrLog("info: FSEventsWatcher active on \(combined.count) root(s) latency=0.8s")
        dispatchMain()
    }
}
