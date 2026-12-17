import Darwin
import Foundation
import IOKit.ps

public struct SystemStatusProcessPayload: Codable, Sendable, Equatable {
    public let pid: Int
    public let ppid: Int
    public let command: String
    public let cpu_percent: Double
    public let memory_bytes: Int64
    public let is_zombie: Bool

    public init(
        pid: Int,
        ppid: Int,
        command: String,
        cpu_percent: Double,
        memory_bytes: Int64,
        is_zombie: Bool = false
    ) {
        self.pid = pid
        self.ppid = ppid
        self.command = command
        self.cpu_percent = cpu_percent
        self.memory_bytes = memory_bytes
        self.is_zombie = is_zombie
    }
}

public struct SystemStatusMemoryGroupPayload: Codable, Sendable, Equatable {
    public let group_name: String
    public let bundle_id: String?
    public let process_count: Int
    public let memory_bytes: Int64
    public let cpu_percent: Double

    public init(
        group_name: String,
        bundle_id: String? = nil,
        process_count: Int = 1,
        memory_bytes: Int64,
        cpu_percent: Double = 0.0
    ) {
        self.group_name = group_name
        self.bundle_id = bundle_id
        self.process_count = process_count
        self.memory_bytes = memory_bytes
        self.cpu_percent = cpu_percent
    }
}

public struct OSDaemonFlagPayload: Codable, Sendable, Equatable {
    public let daemon: String
    public let pid: Int
    public let cpu_percent: Double
    public let memory_bytes: Int64

    public init(daemon: String, pid: Int, cpu_percent: Double, memory_bytes: Int64) {
        self.daemon = daemon
        self.pid = pid
        self.cpu_percent = cpu_percent
        self.memory_bytes = memory_bytes
    }
}

public struct DanglingLaunchAgentPayload: Codable, Sendable, Equatable {
    public let label: String
    public let plist_path: String
    public let program_path: String
    public let last_exit_status: Int

    public init(label: String, plist_path: String, program_path: String, last_exit_status: Int) {
        self.label = label
        self.plist_path = plist_path
        self.program_path = program_path
        self.last_exit_status = last_exit_status
    }
}

public struct SystemStatusPayload: Codable, Sendable {
    public let cpu_percent: Double
    public let cpu_per_core: [Double]
    public let p_core_count: Int
    public let e_core_count: Int
    public let memory_measured: Bool
    public let memory_total_bytes: Int64
    public let memory_used_bytes: Int64
    public let memory_wired_bytes: Int64
    public let memory_compressed_bytes: Int64
    public let swap_used_bytes: Int64
    public let memory_pressure: String
    public let thermal_state: String
    public let disk_total_bytes: Int64
    public let disk_free_bytes: Int64
    public let disk_purgeable_bytes: Int64
    public let local_snapshot_count: Int
    public let oldest_snapshot_age_hours: Int?
    public let battery_percent: Double?
    public let battery_charging: Bool?
    public let power_source: String
    public let trash_approx_bytes: Int64
    public let trash_approx_complete: Bool
    public let zombie_count: Int
    public let zombie_parents: [String]
    public let zombie_parents_complete: Bool
    public let top_cpu_processes: [SystemStatusProcessPayload]
    public let top_memory_processes: [SystemStatusProcessPayload]
    public let top_memory_groups: [SystemStatusMemoryGroupPayload]
    public let os_daemon_flags: [OSDaemonFlagPayload]
    public let dangling_launch_agents: [DanglingLaunchAgentPayload]
    public let launch_agents_complete: Bool
    public let captured_at: String

    public func toJSONData() throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return try encoder.encode(self)
    }
}

public enum SystemStatusProbe {
    private static func readSysctlInt(_ name: String) -> Int? {
        var value: Int32 = 0
        var size = MemoryLayout<Int32>.size
        if sysctlbyname(name, &value, &size, nil, 0) == 0 {
            return Int(value)
        }
        return nil
    }

    private static func readCPUTicksPerCore() -> [[UInt64]]? {
        var numCPUs: natural_t = 0
        var cpuInfo: processor_info_array_t?
        var numCPUInfo: mach_msg_type_number_t = 0
        let kr = host_processor_info(
            mach_host_self(),
            PROCESSOR_CPU_LOAD_INFO,
            &numCPUs,
            &cpuInfo,
            &numCPUInfo
        )
        guard kr == KERN_SUCCESS, let info = cpuInfo else {
            return nil
        }
        defer {
            let size = vm_size_t(MemoryLayout<integer_t>.stride * Int(numCPUInfo))
            vm_deallocate(mach_task_self_, vm_address_t(bitPattern: info), size)
        }
        let stride = Int(CPU_STATE_MAX)
        var cores: [[UInt64]] = []
        cores.reserveCapacity(Int(numCPUs))
        for i in 0..<Int(numCPUs) {
            let base = i * stride
            let user = UInt64(UInt32(bitPattern: info[base + Int(CPU_STATE_USER)]))
            let sys = UInt64(UInt32(bitPattern: info[base + Int(CPU_STATE_SYSTEM)]))
            let idle = UInt64(UInt32(bitPattern: info[base + Int(CPU_STATE_IDLE)]))
            let nice = UInt64(UInt32(bitPattern: info[base + Int(CPU_STATE_NICE)]))
            cores.append([user, sys, idle, nice])
        }
        return cores
    }

    private static func measureCPUUsage(sampleDelaySeconds: TimeInterval = 0.1) -> (Double, [Double]) {
        guard let first = readCPUTicksPerCore() else {
            return (0.0, [])
        }
        if sampleDelaySeconds > 0 {
            Thread.sleep(forTimeInterval: sampleDelaySeconds)
        }
        guard let second = readCPUTicksPerCore(), first.count == second.count, !first.isEmpty else {
            return (0.0, [])
        }
        var perCore: [Double] = []
        perCore.reserveCapacity(first.count)
        var activeSum = 0.0
        var totalSum = 0.0
        for idx in 0..<first.count {
            let dUser = second[idx][0] >= first[idx][0] ? second[idx][0] - first[idx][0] : 0
            let dSys = second[idx][1] >= first[idx][1] ? second[idx][1] - first[idx][1] : 0
            let dIdle = second[idx][2] >= first[idx][2] ? second[idx][2] - first[idx][2] : 0
            let dNice = second[idx][3] >= first[idx][3] ? second[idx][3] - first[idx][3] : 0
            let active = Double(dUser + dSys + dNice)
            let total = active + Double(dIdle)
            if total <= 1.0 {
                perCore.append(0.0)
            } else {
                let pct = min(100.0, max(0.0, (active / total) * 100.0))
                perCore.append((pct * 10.0).rounded() / 10.0)
                activeSum += active
                totalSum += total
            }
        }
        let overall = totalSum > 1.0 ? min(100.0, max(0.0, (activeSum / totalSum) * 100.0)) : 0.0
        return ((overall * 10.0).rounded() / 10.0, perCore)
    }

    private static func readMemoryDetails(_ gov: [String: Any]) -> (Int64, Int64, Int64, Int64, Int64, String) {
        let total = (gov["ram_total_bytes"] as? Int64) ?? Int64(ProcessInfo.processInfo.physicalMemory)
        let used = (gov["ram_used_bytes"] as? Int64) ?? 0
        let pressure = (gov["memory_pressure"] as? String) ?? "normal"

        var vmStat = vm_statistics64()
        var count = mach_msg_type_number_t(
            MemoryLayout<vm_statistics64_data_t>.size / MemoryLayout<integer_t>.size
        )
        let kr = withUnsafeMutablePointer(to: &vmStat) { ptr in
            ptr.withMemoryRebound(to: integer_t.self, capacity: Int(count)) { intPtr in
                host_statistics64(mach_host_self(), HOST_VM_INFO64, intPtr, &count)
            }
        }
        var pageSize: Int64 = Int64(sysconf(_SC_PAGESIZE))
        var hostPageSize: vm_size_t = 0
        if host_page_size(mach_host_self(), &hostPageSize) == KERN_SUCCESS && hostPageSize > 0 {
            pageSize = Int64(hostPageSize)
        }
        let wired = kr == KERN_SUCCESS ? Int64(vmStat.wire_count) * pageSize : 0
        let compressed = kr == KERN_SUCCESS ? Int64(vmStat.compressor_page_count) * pageSize : 0

        var swapUsed: Int64 = 0
        var swapUsage = xsw_usage()
        var swapSize = MemoryLayout<xsw_usage>.size
        if sysctlbyname("vm.swapusage", &swapUsage, &swapSize, nil, 0) == 0 {
            swapUsed = Int64(swapUsage.xsu_used)
        }

        return (total, used, wired, compressed, swapUsed, pressure)
    }

    private static func readBatteryAndPower() -> (Double?, Bool?, String) {
        guard let snapshot = IOPSCopyPowerSourcesInfo()?.takeRetainedValue(),
              let list = IOPSCopyPowerSourcesList(snapshot)?.takeRetainedValue() as? [CFTypeRef],
              !list.isEmpty else {
            return (nil, nil, "ac")
        }
        for ps in list {
            guard let desc = IOPSGetPowerSourceDescription(snapshot, ps)?.takeUnretainedValue() as? [String: Any] else {
                continue
            }
            let psType = desc[kIOPSTypeKey as String] as? String
            if psType != kIOPSInternalBatteryType as String && list.count > 1 {
                continue
            }
            let cur = desc[kIOPSCurrentCapacityKey as String] as? Double
            let maxCap = desc[kIOPSMaxCapacityKey as String] as? Double
            let pct: Double? = (cur != nil && maxCap != nil && maxCap! > 0)
                ? min(100.0, max(0.0, (cur! / maxCap!) * 100.0)).rounded()
                : nil
            let isCharging = desc[kIOPSIsChargingKey as String] as? Bool
            let stateStr = desc[kIOPSPowerSourceStateKey as String] as? String
            let powerSource = (stateStr == kIOPSACPowerValue as String) ? "ac" : "battery"
            return (pct, isCharging, powerSource)
        }
        return (nil, nil, "unknown")
    }

    public static let watchedOSDaemons: Set<String> = ["mds_stores", "mediaanalysisd", "bird"]
    public static let osDaemonCPUThreshold: Double = 25.0
    public static let preservedPlistPrefixes: [String] = [
        "com.apple.",
        ".GlobalPreferences",
        "loginwindow",
        "com.das6035.dahri",
    ]
    public static let maxLaunchAgentPlistBytes: Int64 = 65_536

    public struct RawProcessSample: Sendable {
        public let pid: Int
        public let ppid: Int
        public let command: String
        public let fullPath: String
        public let cpuPercent: Double
        public let memoryBytes: Int64
        public let isZombie: Bool

        public init(
            pid: Int,
            ppid: Int,
            command: String,
            fullPath: String,
            cpuPercent: Double,
            memoryBytes: Int64,
            isZombie: Bool = false
        ) {
            self.pid = pid
            self.ppid = ppid
            self.command = command
            self.fullPath = fullPath
            self.cpuPercent = cpuPercent
            self.memoryBytes = memoryBytes
            self.isZombie = isZombie
        }
    }

    private static func readPhysicalFootprintBytes(pid: Int) -> Int64? {
        guard pid > 0 else { return nil }
        var info = rusage_info_v2()
        let rc = withUnsafeMutablePointer(to: &info) { ptr -> Int32 in
            ptr.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) { rusagePtr in
                proc_pid_rusage(Int32(pid), RUSAGE_INFO_V2, rusagePtr)
            }
        }
        guard rc == 0, info.ri_phys_footprint > 0 else {
            return nil
        }
        return Int64(bitPattern: info.ri_phys_footprint)
    }

    public static func extractOutermostAppBundle(from fullPath: String) -> (name: String, bundlePath: String)? {
        let trimmed = fullPath.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let isAbs = trimmed.hasPrefix("/")
        let parts = trimmed.split(separator: "/", omittingEmptySubsequences: true)
        for (idx, part) in parts.enumerated() {
            if part.hasSuffix(".app") && part.count > 4 {
                let name = String(part.dropLast(4))
                let prefix = parts[0...idx].joined(separator: "/")
                let bundlePath = isAbs ? "/" + prefix : prefix
                return (name, bundlePath)
            }
        }
        return nil
    }

    private static func readBundleIdentifier(bundlePath: String) -> String? {
        let plistPath = (bundlePath as NSString).appendingPathComponent("Contents/Info.plist")
        let fd = open(plistPath, O_RDONLY | O_NOFOLLOW)
        guard fd >= 0 else { return nil }
        defer { close(fd) }
        var st = stat()
        guard fstat(fd, &st) == 0,
              (st.st_mode & S_IFMT) == S_IFREG,
              (st.st_flags & UInt32(SF_DATALESS)) == 0,
              st.st_size > 0,
              st.st_size <= 524_288 else {
            return nil
        }
        let fh = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
        guard let data = try? fh.read(upToCount: Int(st.st_size)),
              let obj = try? PropertyListSerialization.propertyList(from: data, options: [], format: nil) as? [String: Any],
              let bid = obj["CFBundleIdentifier"] as? String else {
            return nil
        }
        let cleaned = bid.trimmingCharacters(in: .whitespacesAndNewlines)
        return cleaned.isEmpty ? nil : cleaned
    }

    private static func stripHelperSuffix(_ name: String) -> String {
        let suffixes = [
            " Helper (Renderer)",
            " Helper (GPU)",
            " Helper (Plugin)",
            " Helper (Alerts)",
            " Helper (EH)",
            " Helper (NP)",
            " Helper",
        ]
        for suffix in suffixes where name.hasSuffix(suffix) && name.count > suffix.count {
            return String(name.dropLast(suffix.count))
        }
        return name
    }

    public static func groupMemoryProcesses(
        _ samples: [RawProcessSample],
        readBundleIds: Bool = true
    ) -> [SystemStatusMemoryGroupPayload] {
        var byPid: [Int: RawProcessSample] = [:]
        for s in samples {
            byPid[s.pid] = s
        }

        struct GroupAccum {
            var groupName: String
            var bundlePath: String?
            var count: Int = 0
            var memoryBytes: Int64 = 0
            var cpuPercent: Double = 0.0
        }

        var accum: [String: GroupAccum] = [:]
        var bundleIdCache: [String: String?] = [:]

        for proc in samples where !proc.isZombie {
            var resolvedName = proc.command
            var resolvedBundlePath: String? = nil

            if let direct = extractOutermostAppBundle(from: proc.fullPath) {
                resolvedName = direct.name
                resolvedBundlePath = direct.bundlePath
            } else {
                let isHelper = proc.command.contains(" Helper")
                    || proc.command == "Electron"
                    || proc.command.hasSuffix("Helper")
                if isHelper {
                    var cursor = proc.ppid
                    var hops = 0
                    var visited: Set<Int> = [proc.pid]
                    while cursor > 1 && hops < 5 && !visited.contains(cursor) {
                        visited.insert(cursor)
                        guard let parent = byPid[cursor] else { break }
                        if let parentBundle = extractOutermostAppBundle(from: parent.fullPath) {
                            resolvedName = parentBundle.name
                            resolvedBundlePath = parentBundle.bundlePath
                            break
                        }
                        cursor = parent.ppid
                        hops += 1
                    }
                    if resolvedBundlePath == nil {
                        resolvedName = stripHelperSuffix(proc.command)
                    }
                }
            }

            let key = resolvedBundlePath ?? "cmd:\(resolvedName.lowercased())"
            if var existing = accum[key] {
                existing.count += 1
                existing.memoryBytes += max(0, proc.memoryBytes)
                existing.cpuPercent += max(0.0, proc.cpuPercent)
                accum[key] = existing
            } else {
                accum[key] = GroupAccum(
                    groupName: resolvedName,
                    bundlePath: resolvedBundlePath,
                    count: 1,
                    memoryBytes: max(0, proc.memoryBytes),
                    cpuPercent: max(0.0, proc.cpuPercent)
                )
            }
        }

        let sorted = accum.values.sorted { lhs, rhs in
            if lhs.memoryBytes != rhs.memoryBytes {
                return lhs.memoryBytes > rhs.memoryBytes
            }
            return lhs.groupName < rhs.groupName
        }

        return Array(sorted.prefix(5)).map { item in
            var bid: String? = nil
            if readBundleIds, let bp = item.bundlePath {
                if let cached = bundleIdCache[bp] {
                    bid = cached
                } else {
                    let loaded = readBundleIdentifier(bundlePath: bp)
                    bundleIdCache[bp] = loaded
                    bid = loaded
                }
            }
            return SystemStatusMemoryGroupPayload(
                group_name: item.groupName,
                bundle_id: bid,
                process_count: item.count,
                memory_bytes: item.memoryBytes,
                cpu_percent: (item.cpuPercent * 10.0).rounded() / 10.0
            )
        }
    }

    public static func detectOSDaemonFlags(from samples: [RawProcessSample]) -> [OSDaemonFlagPayload] {
        samples
            .filter { !$0.isZombie && watchedOSDaemons.contains($0.command) && $0.cpuPercent >= osDaemonCPUThreshold }
            .sorted { lhs, rhs in
                if lhs.cpuPercent != rhs.cpuPercent {
                    return lhs.cpuPercent > rhs.cpuPercent
                }
                return lhs.pid < rhs.pid
            }
            .map {
                OSDaemonFlagPayload(
                    daemon: $0.command,
                    pid: $0.pid,
                    cpu_percent: ($0.cpuPercent * 10.0).rounded() / 10.0,
                    memory_bytes: max(0, $0.memoryBytes)
                )
            }
    }

    public static func isPreservedPlistLabel(_ label: String) -> Bool {
        let lower = label.lowercased()
        return preservedPlistPrefixes.contains { lower.hasPrefix($0.lowercased()) }
    }

    private static func isValidAgentLabel(_ label: String) -> Bool {
        guard !label.isEmpty,
              !label.contains("/"),
              !label.contains(".."),
              !label.contains("\0") else {
            return false
        }
        return !label.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
    }

    public static func findDanglingLaunchAgents(
        launchctlOutput: String,
        launchAgentsDir: URL,
        fileExists: (String) -> Bool = { FileManager.default.fileExists(atPath: $0) }
    ) -> [DanglingLaunchAgentPayload] {
        var results: [DanglingLaunchAgentPayload] = []
        var seenLabels: Set<String> = []

        for rawLine in launchctlOutput.components(separatedBy: .newlines) {
            let line = rawLine.trimmingCharacters(in: .whitespacesAndNewlines)
            if line.isEmpty { continue }
            let cols = line.split(maxSplits: 2, omittingEmptySubsequences: true, whereSeparator: { $0 == "\t" || $0 == " " })
            guard cols.count == 3 else { continue }
            let pidStr = String(cols[0])
            let statusStr = String(cols[1])
            let label = String(cols[2]).trimmingCharacters(in: .whitespacesAndNewlines)

            guard pidStr == "-",
                  let exitStatus = Int(statusStr),
                  exitStatus != 0,
                  isValidAgentLabel(label),
                  !isPreservedPlistLabel(label),
                  seenLabels.insert(label).inserted else {
                continue
            }

            let plistURL = launchAgentsDir.appendingPathComponent("\(label).plist", isDirectory: false)
            let plistPath = plistURL.path
            let fd = open(plistPath, O_RDONLY | O_NOFOLLOW)
            guard fd >= 0 else { continue }
            defer { close(fd) }

            var st = stat()
            guard fstat(fd, &st) == 0,
                  (st.st_mode & S_IFMT) == S_IFREG,
                  (st.st_flags & UInt32(SF_DATALESS)) == 0,
                  st.st_size > 0,
                  st.st_size <= maxLaunchAgentPlistBytes else {
                continue
            }

            let fh = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
            guard let data = try? fh.read(upToCount: Int(st.st_size)),
                  let plist = try? PropertyListSerialization.propertyList(from: data, options: [], format: nil) as? [String: Any] else {
                continue
            }

            var rawProgram: String? = nil
            if let progArgs = plist["ProgramArguments"] as? [Any],
               let firstArg = progArgs.first as? String,
               !firstArg.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                rawProgram = firstArg.trimmingCharacters(in: .whitespacesAndNewlines)
            } else if let prog = plist["Program"] as? String,
                      !prog.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                rawProgram = prog.trimmingCharacters(in: .whitespacesAndNewlines)
            }
            guard let program = rawProgram else { continue }
            let expandedProgram = (program as NSString).expandingTildeInPath
            if !fileExists(expandedProgram) {
                results.append(
                    DanglingLaunchAgentPayload(
                        label: label,
                        plist_path: plistPath,
                        program_path: expandedProgram,
                        last_exit_status: exitStatus
                    )
                )
            }
        }
        return results.sorted { $0.label < $1.label }
    }

    private static func readDanglingLaunchAgents() -> (agents: [DanglingLaunchAgentPayload], complete: Bool) {
        let launchAgentsDir = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents", isDirectory: true)
        var st = stat()
        if lstat(launchAgentsDir.path, &st) != 0 {
            return ([], true)
        }

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        proc.arguments = ["list"]
        let outPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = FileHandle.nullDevice

        do {
            try proc.run()
        } catch {
            return ([], false)
        }

        final class DataBox: @unchecked Sendable {
            var data = Data()
        }
        let box = DataBox()
        let group = DispatchGroup()
        group.enter()
        DispatchQueue.global(qos: .utility).async {
            box.data = outPipe.fileHandleForReading.readDataToEndOfFile()
            group.leave()
        }

        let deadline = Date().addingTimeInterval(2.0)
        while proc.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.02)
        }
        if proc.isRunning {
            proc.terminate()
            _ = group.wait(timeout: .now() + 0.3)
            return ([], false)
        }
        _ = group.wait(timeout: .now() + 0.5)
        guard proc.terminationStatus == 0,
              let output = String(data: box.data, encoding: .utf8) else {
            return ([], false)
        }
        return (findDanglingLaunchAgents(launchctlOutput: output, launchAgentsDir: launchAgentsDir), true)
    }

    private static func readProcesses() -> (
        topCPU: [SystemStatusProcessPayload],
        topMemory: [SystemStatusProcessPayload],
        topMemoryGroups: [SystemStatusMemoryGroupPayload],
        osDaemonFlags: [OSDaemonFlagPayload],
        zombieCount: Int,
        zombieParents: [String],
        zombieParentsComplete: Bool
    ) {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/ps")
        proc.arguments = ["-axo", "pid=,ppid=,state=,%cpu=,rss=,comm="]
        let outPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = FileHandle.nullDevice

        do {
            try proc.run()
        } catch {
            return ([], [], [], [], 0, [], false)
        }

        final class DataBox: @unchecked Sendable {
            var data = Data()
        }
        let queue = DispatchQueue(label: "com.das6035.dahri.ps-read")
        let box = DataBox()
        let group = DispatchGroup()
        group.enter()
        queue.async {
            box.data = outPipe.fileHandleForReading.readDataToEndOfFile()
            group.leave()
        }

        let deadline = Date().addingTimeInterval(2.5)
        while proc.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.02)
        }
        if proc.isRunning {
            proc.terminate()
            _ = group.wait(timeout: .now() + 0.5)
            return ([], [], [], [], 0, [], false)
        }
        _ = group.wait(timeout: .now() + 1.0)
        guard proc.terminationStatus == 0 else {
            return ([], [], [], [], 0, [], false)
        }

        guard let output = String(data: box.data, encoding: .utf8) else {
            return ([], [], [], [], 0, [], false)
        }

        var entries: [SystemStatusProcessPayload] = []
        var rawSamples: [RawProcessSample] = []
        var byPidName: [Int: String] = [:]
        var zombiePpids: [Int] = []
        var zombieCount = 0

        for rawLine in output.components(separatedBy: .newlines) {
            let line = rawLine.trimmingCharacters(in: .whitespaces)
            if line.isEmpty { continue }
            let parts = line.split(maxSplits: 5, omittingEmptySubsequences: true, whereSeparator: { $0 == " " || $0 == "\t" })
            guard parts.count >= 6,
                  let pid = Int(parts[0]),
                  let ppid = Int(parts[1]),
                  let cpu = Double(parts[3]),
                  let rssKb = Int64(parts[4]) else {
                continue
            }
            let state = String(parts[2])
            let cmdFull = String(parts[5])
            let cmdName = URL(fileURLWithPath: cmdFull).lastPathComponent
            let isZombie = state.hasPrefix("Z")
            let roundedCpu = (cpu * 10.0).rounded() / 10.0
            let rssBytes = max(0, rssKb) * 1024
            let footprintBytes = isZombie ? 0 : (readPhysicalFootprintBytes(pid: pid) ?? rssBytes)

            byPidName[pid] = cmdName
            if isZombie {
                zombieCount += 1
                zombiePpids.append(ppid)
            }
            entries.append(
                SystemStatusProcessPayload(
                    pid: pid,
                    ppid: ppid,
                    command: cmdName,
                    cpu_percent: roundedCpu,
                    memory_bytes: footprintBytes,
                    is_zombie: isZombie
                )
            )
            rawSamples.append(
                RawProcessSample(
                    pid: pid,
                    ppid: ppid,
                    command: cmdName,
                    fullPath: cmdFull,
                    cpuPercent: roundedCpu,
                    memoryBytes: footprintBytes,
                    isZombie: isZombie
                )
            )
        }

        let topCPU = Array(
            entries
                .filter { !$0.is_zombie }
                .sorted { $0.cpu_percent > $1.cpu_percent }
                .prefix(5)
        )
        let topMemory = Array(
            entries
                .sorted { $0.memory_bytes > $1.memory_bytes }
                .prefix(5)
        )
        let topMemoryGroups = groupMemoryProcesses(rawSamples)
        let osDaemonFlags = detectOSDaemonFlags(from: rawSamples)

        var parents: [String] = []
        var complete = true
        for ppid in Set(zombiePpids) {
            if let pname = byPidName[ppid] {
                parents.append("\(pname) (\(ppid))")
            } else {
                complete = false
            }
        }
        return (topCPU, topMemory, topMemoryGroups, osDaemonFlags, zombieCount, parents.sorted(), complete)
    }

    private static func estimateTrashBytes(maxEntries: Int = 8000, budgetSeconds: TimeInterval = 0.8) -> (Int64, Bool) {
        let trashURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".Trash", isDirectory: true)
        var st = stat()
        guard lstat(trashURL.path, &st) == 0, (st.st_mode & S_IFMT) == S_IFDIR else {
            return (0, true)
        }
        let deadline = Date().addingTimeInterval(budgetSeconds)
        var seen = 0
        var totalBytes: Int64 = 0
        var complete = true
        let keys: [URLResourceKey] = [.isSymbolicLinkKey, .isRegularFileKey]
        guard let enumerator = FileManager.default.enumerator(
            at: trashURL,
            includingPropertiesForKeys: keys,
            options: [],
            errorHandler: { _, _ in
                complete = false
                return true
            }
        ) else {
            return (0, false)
        }
        for case let childURL as URL in enumerator {
            seen += 1
            if seen > maxEntries || Date() > deadline {
                complete = false
                break
            }
            var cst = stat()
            if lstat(childURL.path, &cst) == 0 {
                let kind = cst.st_mode & S_IFMT
                if kind == S_IFLNK {
                    enumerator.skipDescendants()
                    continue
                }
                if (cst.st_flags & UInt32(SF_DATALESS)) == 0 && kind == S_IFREG {
                    totalBytes += Int64(cst.st_blocks) * 512
                }
            }
        }
        return (totalBytes, complete)
    }

    public static func collectSnapshot(
        sampleDelaySeconds: TimeInterval = 0.1,
        includeTrashEstimate: Bool = true
    ) -> SystemStatusPayload {
        let (cpuOverall, cpuCores) = measureCPUUsage(sampleDelaySeconds: sampleDelaySeconds)
        let pCores = readSysctlInt("hw.perflevel0.physicalcpu") ?? 0
        let eCores = readSysctlInt("hw.perflevel1.physicalcpu") ?? 0
        let gov = HostGovernor.read()
        let (memTotal, memUsed, memWired, memCompressed, swapUsed, memPressure) = readMemoryDetails(gov)
        let thermalState = (gov["thermal_state"] as? String) ?? "nominal"

        let apfs = APFSProbe.probeAPFSSpace(params: ["volume_path": "/"])
        var totalDisk: Int64 = 0
        var vfs = statvfs()
        if statvfs("/", &vfs) == 0 {
            totalDisk = Int64(vfs.f_blocks) * Int64(vfs.f_frsize)
        }
        let diskFree = (apfs["literal_free_bytes"] as? Int64) ?? 0
        let importantAvail = (apfs["important_usage_available_bytes"] as? Int64) ?? diskFree
        let diskPurgeable = max(0, importantAvail - diskFree)
        let snapCount = (apfs["local_snapshot_names"] as? [String])?.count ?? 0
        let oldestSnapAgeHours = apfs["oldest_snapshot_age_hours"] as? Int

        let (batteryPct, batteryCharging, powerSource) = readBatteryAndPower()
        let procInfo = readProcesses()
        let launchInfo = readDanglingLaunchAgents()
        let (trashBytes, trashComplete) = includeTrashEstimate ? estimateTrashBytes() : (0, false)

        let isoFormatter = ISO8601DateFormatter()
        isoFormatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]

        return SystemStatusPayload(
            cpu_percent: cpuOverall,
            cpu_per_core: cpuCores,
            p_core_count: pCores,
            e_core_count: eCores,
            memory_measured: (gov["memory_measured"] as? Bool) == true,
            memory_total_bytes: memTotal,
            memory_used_bytes: memUsed,
            memory_wired_bytes: memWired,
            memory_compressed_bytes: memCompressed,
            swap_used_bytes: swapUsed,
            memory_pressure: memPressure,
            thermal_state: thermalState,
            disk_total_bytes: totalDisk,
            disk_free_bytes: diskFree,
            disk_purgeable_bytes: diskPurgeable,
            local_snapshot_count: snapCount,
            oldest_snapshot_age_hours: oldestSnapAgeHours,
            battery_percent: batteryPct,
            battery_charging: batteryCharging,
            power_source: powerSource,
            trash_approx_bytes: trashBytes,
            trash_approx_complete: trashComplete,
            zombie_count: procInfo.zombieCount,
            zombie_parents: procInfo.zombieParents,
            zombie_parents_complete: procInfo.zombieParentsComplete,
            top_cpu_processes: procInfo.topCPU,
            top_memory_processes: procInfo.topMemory,
            top_memory_groups: procInfo.topMemoryGroups,
            os_daemon_flags: procInfo.osDaemonFlags,
            dangling_launch_agents: launchInfo.agents,
            launch_agents_complete: launchInfo.complete,
            captured_at: isoFormatter.string(from: Date())
        )
    }
}
