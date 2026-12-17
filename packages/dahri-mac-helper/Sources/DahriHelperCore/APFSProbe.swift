import Darwin
import Foundation
import os

public enum APFSProbe {
    public static let defaultPrivateSizeMaxEntries: Int = 10_000
    public static let defaultPrivateSizeTimeoutSeconds: TimeInterval = 2.0

    private struct SnapshotCacheEntry: Sendable {
        let names: [String]
        let expiresAtNs: UInt64
    }

    private static let snapshotTTLNs: UInt64 = 30_000_000_000 // 30s
    private static let snapshotCache = OSAllocatedUnfairLock<[String: SnapshotCacheEntry]>(
        initialState: [:]
    )
    private static let snapshotTimestampRegex: NSRegularExpression? = try? NSRegularExpression(
        pattern: "(?:^|\\.)(\\d{4}-\\d{2}-\\d{2}-\\d{6})(?:\\.|$)"
    )

    public static func parseSnapshotTimestamp(from name: String) -> Date? {
        guard let regex = snapshotTimestampRegex else { return nil }
        let range = NSRange(name.startIndex..<name.endIndex, in: name)
        guard let match = regex.firstMatch(in: name, options: [], range: range),
              match.numberOfRanges >= 2,
              let captureRange = Range(match.range(at: 1), in: name) else {
            return nil
        }
        let stamp = String(name[captureRange])
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone.current
        formatter.dateFormat = "yyyy-MM-dd-HHmmss"
        return formatter.date(from: stamp)
    }

    public static func oldestSnapshotAgeHours(from names: [String]?, now: Date = Date()) -> Int? {
        guard let names, !names.isEmpty else { return nil }
        var oldest: Date? = nil
        for name in names {
            guard let parsed = parseSnapshotTimestamp(from: name) else { continue }
            if let currentOldest = oldest {
                if parsed < currentOldest {
                    oldest = parsed
                }
            } else {
                oldest = parsed
            }
        }
        guard let oldestDate = oldest else { return nil }
        let hours = floor(now.timeIntervalSince(oldestDate) / 3600.0)
        if !hours.isFinite { return nil }
        return max(0, Int(hours))
    }

    public static func queryPrivateSize(
        _ path: String,
        maxEntries: Int = defaultPrivateSizeMaxEntries,
        timeout: TimeInterval = defaultPrivateSizeTimeoutSeconds
    ) -> Int64? {
        let timeoutMs = max(1, Int((timeout * 1000.0).rounded()))
        let res = BulkTreeScanner.measureCandidatePaths(
            [path],
            timeoutMsPerPath: timeoutMs,
            maxEntriesPerPath: max(1, maxEntries)
        )
        return res.privateSizesByPath[path]
    }

    private static func listLocalSnapshotsUncached(volumePath: String) -> [String]? {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/tmutil")
        proc.arguments = ["listlocalsnapshots", volumePath]
        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = errPipe

        do {
            try proc.run()
        } catch {
            stderrLog("warning: failed to spawn tmutil: \(error)")
            return nil
        }

        let deadline = Date().addingTimeInterval(3.0)
        while proc.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.05)
        }
        if proc.isRunning {
            proc.terminate()
            stderrLog("warning: tmutil listlocalsnapshots timed out")
            return nil
        }
        guard proc.terminationStatus == 0 else {
            return nil
        }

        let data = outPipe.fileHandleForReading.readDataToEndOfFile()
        guard let output = String(data: data, encoding: .utf8) else { return [] }
        let names = output
            .components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { $0.hasPrefix("com.apple.") }
        return names
    }

    private static func cachedOrFetchSnapshots(volumePath: String, forceRefresh: Bool) -> [String]? {
        let nowNs = DispatchTime.now().uptimeNanoseconds
        if !forceRefresh {
            let cached = snapshotCache.withLock { cache -> [String]? in
                guard let entry = cache[volumePath], nowNs < entry.expiresAtNs else {
                    return nil
                }
                return entry.names
            }
            if let cached {
                return cached
            }
        }

        guard let fresh = listLocalSnapshotsUncached(volumePath: volumePath) else {
            return nil
        }
        let expires = DispatchTime.now().uptimeNanoseconds &+ snapshotTTLNs
        snapshotCache.withLock { cache in
            cache[volumePath] = SnapshotCacheEntry(names: fresh, expiresAtNs: expires)
        }
        return fresh
    }

    public static func probeAPFSSpace(params: [String: Any]) -> [String: Any] {
        let volumePath = (params["volume_path"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "/"
        let candidatePaths = (params["candidate_paths"] as? [String]) ?? []
        let forceRefreshSnapshots = (params["force_refresh_snapshots"] as? Bool) ?? false
        let maxEntries = (params["max_entries"] as? Int) ?? defaultPrivateSizeMaxEntries
        let defaultTimeoutMs = Int((defaultPrivateSizeTimeoutSeconds * 1000.0).rounded())
        let timeoutMs = (params["timeout_ms"] as? Int) ?? defaultTimeoutMs

        var literalFreeBytes: Int64? = nil
        var vfs = statvfs()
        if statvfs(volumePath, &vfs) == 0 {
            literalFreeBytes = Int64(vfs.f_bavail) * Int64(vfs.f_frsize)
        }

        let volURL = URL(fileURLWithPath: volumePath)
        let importantAvail: Int64? = (try? volURL.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]))?
            .volumeAvailableCapacityForImportantUsage

        let snapshotsBox = OSAllocatedUnfairLock<[String]?>(initialState: nil)
        let group = DispatchGroup()

        group.enter()
        DispatchQueue.global(qos: .utility).async {
            defer { group.leave() }
            let snaps = cachedOrFetchSnapshots(volumePath: volumePath, forceRefresh: forceRefreshSnapshots)
            snapshotsBox.withLock { $0 = snaps }
        }

        let finalMeasurements = BulkTreeScanner.measureCandidatePaths(
            candidatePaths,
            timeoutMsPerPath: max(1, timeoutMs),
            maxEntriesPerPath: max(1, maxEntries)
        )
        group.wait()
        let snapshots = snapshotsBox.withLock { $0 }
        let oldestSnapshotAgeHours = oldestSnapshotAgeHours(from: snapshots)

        return [
            "literal_free_bytes": literalFreeBytes ?? NSNull(),
            "important_usage_available_bytes": importantAvail ?? NSNull(),
            "local_snapshot_names": snapshots ?? NSNull(),
            "oldest_snapshot_age_hours": oldestSnapshotAgeHours ?? NSNull(),
            "private_sizes_by_path": finalMeasurements.privateSizesByPath,
            "allocated_sizes_by_path": finalMeasurements.allocatedSizesByPath,
            "scan_statuses_by_path": finalMeasurements.scanStatusesByPath,
        ]
    }
}
