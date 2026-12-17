import XCTest
@testable import DahriHelperCore

final class SystemStatusProbeTests: XCTestCase {
    func testCollectSnapshotRespectsBoundsSkipTrashAndJSONRoundTrip() throws {
        let snapshot = SystemStatusProbe.collectSnapshot(
            sampleDelaySeconds: 0.02,
            includeTrashEstimate: false
        )

        // Finite CPU bounds
        XCTAssertTrue(snapshot.cpu_percent.isFinite)
        XCTAssertGreaterThanOrEqual(snapshot.cpu_percent, 0.0)
        XCTAssertLessThanOrEqual(snapshot.cpu_percent, 100.0)
        XCTAssertFalse(snapshot.cpu_per_core.isEmpty)
        for core in snapshot.cpu_per_core {
            XCTAssertTrue(core.isFinite)
            XCTAssertGreaterThanOrEqual(core, 0.0)
            XCTAssertLessThanOrEqual(core, 100.0)
        }

        // Core topology counts
        XCTAssertGreaterThanOrEqual(snapshot.p_core_count, 0)
        XCTAssertGreaterThanOrEqual(snapshot.e_core_count, 0)
        XCTAssertGreaterThanOrEqual(snapshot.p_core_count + snapshot.e_core_count, 0)

        // Memory bounds
        XCTAssertGreaterThan(snapshot.memory_total_bytes, 0)
        XCTAssertGreaterThanOrEqual(snapshot.memory_used_bytes, 0)
        XCTAssertLessThanOrEqual(snapshot.memory_used_bytes, snapshot.memory_total_bytes)
        XCTAssertGreaterThanOrEqual(snapshot.memory_wired_bytes, 0)
        XCTAssertGreaterThanOrEqual(snapshot.memory_compressed_bytes, 0)
        XCTAssertGreaterThanOrEqual(snapshot.swap_used_bytes, 0)
        XCTAssertTrue(["normal", "warn", "critical"].contains(snapshot.memory_pressure))
        XCTAssertTrue(["nominal", "fair", "serious", "critical"].contains(snapshot.thermal_state))

        // Disk bounds
        XCTAssertGreaterThan(snapshot.disk_total_bytes, 0)
        XCTAssertGreaterThanOrEqual(snapshot.disk_free_bytes, 0)
        XCTAssertLessThanOrEqual(snapshot.disk_free_bytes, snapshot.disk_total_bytes)
        XCTAssertGreaterThanOrEqual(snapshot.disk_purgeable_bytes, 0)
        XCTAssertGreaterThanOrEqual(snapshot.local_snapshot_count, 0)

        // Power & battery bounds
        XCTAssertTrue(["ac", "battery", "unknown"].contains(snapshot.power_source))
        if let pct = snapshot.battery_percent {
            XCTAssertTrue(pct.isFinite)
            XCTAssertGreaterThanOrEqual(pct, 0.0)
            XCTAssertLessThanOrEqual(pct, 100.0)
        }

        // Trash estimate explicitly skipped
        XCTAssertFalse(snapshot.trash_approx_complete)
        XCTAssertEqual(snapshot.trash_approx_bytes, 0)

        // Zombie consistency
        XCTAssertGreaterThanOrEqual(snapshot.zombie_count, 0)
        if snapshot.zombie_count == 0 {
            XCTAssertTrue(snapshot.zombie_parents.isEmpty)
        } else {
            XCTAssertTrue(!snapshot.zombie_parents.isEmpty || !snapshot.zombie_parents_complete)
        }

        // Top process lists sanity
        XCTAssertLessThanOrEqual(snapshot.top_cpu_processes.count, 5)
        XCTAssertLessThanOrEqual(snapshot.top_memory_processes.count, 5)
        for proc in snapshot.top_cpu_processes {
            XCTAssertFalse(proc.is_zombie)
            XCTAssertTrue(proc.cpu_percent.isFinite)
            XCTAssertGreaterThanOrEqual(proc.cpu_percent, 0.0)
            XCTAssertGreaterThanOrEqual(proc.memory_bytes, 0)
        }
        for proc in snapshot.top_memory_processes {
            XCTAssertTrue(proc.cpu_percent.isFinite)
            XCTAssertGreaterThanOrEqual(proc.cpu_percent, 0.0)
            XCTAssertGreaterThanOrEqual(proc.memory_bytes, 0)
        }
        XCTAssertFalse(snapshot.captured_at.isEmpty)

        // JSON encoding round-trip
        let jsonData = try snapshot.toJSONData()
        let rawObj = try JSONSerialization.jsonObject(with: jsonData) as? [String: Any]
        XCTAssertNotNil(rawObj)
        XCTAssertEqual(rawObj?["trash_approx_complete"] as? Bool, false)
        XCTAssertNotNil(rawObj?["zombie_parents_complete"] as? Bool)
        XCTAssertNotNil(rawObj?["memory_measured"] as? Bool)

        let decoded = try JSONDecoder().decode(SystemStatusPayload.self, from: jsonData)
        XCTAssertEqual(decoded.cpu_percent, snapshot.cpu_percent)
        XCTAssertEqual(decoded.cpu_per_core, snapshot.cpu_per_core)
        XCTAssertEqual(decoded.p_core_count, snapshot.p_core_count)
        XCTAssertEqual(decoded.e_core_count, snapshot.e_core_count)
        XCTAssertEqual(decoded.memory_total_bytes, snapshot.memory_total_bytes)
        XCTAssertEqual(decoded.memory_used_bytes, snapshot.memory_used_bytes)
        XCTAssertEqual(decoded.memory_pressure, snapshot.memory_pressure)
        XCTAssertEqual(decoded.thermal_state, snapshot.thermal_state)
        XCTAssertEqual(decoded.disk_total_bytes, snapshot.disk_total_bytes)
        XCTAssertEqual(decoded.disk_free_bytes, snapshot.disk_free_bytes)
        XCTAssertEqual(decoded.trash_approx_bytes, snapshot.trash_approx_bytes)
        XCTAssertEqual(decoded.trash_approx_complete, snapshot.trash_approx_complete)
        XCTAssertEqual(decoded.zombie_count, snapshot.zombie_count)
        XCTAssertEqual(decoded.zombie_parents, snapshot.zombie_parents)
        XCTAssertEqual(decoded.zombie_parents_complete, snapshot.zombie_parents_complete)
        XCTAssertEqual(decoded.top_cpu_processes, snapshot.top_cpu_processes)
        XCTAssertEqual(decoded.top_memory_processes, snapshot.top_memory_processes)
        XCTAssertEqual(decoded.top_memory_groups, snapshot.top_memory_groups)
        XCTAssertEqual(decoded.os_daemon_flags, snapshot.os_daemon_flags)
        XCTAssertEqual(decoded.dangling_launch_agents, snapshot.dangling_launch_agents)
        XCTAssertEqual(decoded.launch_agents_complete, snapshot.launch_agents_complete)
        XCTAssertEqual(decoded.oldest_snapshot_age_hours, snapshot.oldest_snapshot_age_hours)
        XCTAssertEqual(decoded.captured_at, snapshot.captured_at)
    }

    func testGroupMemoryProcessesMergesElectronHelpersIntoTop5() {
        let samples: [SystemStatusProbe.RawProcessSample] = [
            .init(
                pid: 100,
                ppid: 1,
                command: "Cursor",
                fullPath: "/Applications/Cursor.app/Contents/MacOS/Cursor",
                cpuPercent: 10.0,
                memoryBytes: 600_000_000
            ),
            .init(
                pid: 101,
                ppid: 100,
                command: "Cursor Helper (Renderer)",
                fullPath: "/Applications/Cursor.app/Contents/Frameworks/Cursor Helper (Renderer).app/Contents/MacOS/Cursor Helper (Renderer)",
                cpuPercent: 12.5,
                memoryBytes: 1_400_000_000
            ),
            .init(
                pid: 102,
                ppid: 100,
                command: "Cursor Helper (GPU)",
                fullPath: "/Applications/Cursor.app/Contents/Frameworks/Cursor Helper (GPU).app/Contents/MacOS/Cursor Helper (GPU)",
                cpuPercent: 4.0,
                memoryBytes: 500_000_000
            ),
            .init(
                pid: 200,
                ppid: 1,
                command: "Google Chrome",
                fullPath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                cpuPercent: 5.0,
                memoryBytes: 900_000_000
            ),
            .init(
                pid: 201,
                ppid: 200,
                command: "Google Chrome Helper (Renderer)",
                fullPath: "/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Helper (Renderer).app/Contents/MacOS/Google Chrome Helper (Renderer)",
                cpuPercent: 3.0,
                memoryBytes: 1_100_000_000
            ),
            .init(pid: 300, ppid: 1, command: "python3", fullPath: "/usr/bin/python3", cpuPercent: 1.0, memoryBytes: 800_000_000),
            .init(pid: 301, ppid: 1, command: "node", fullPath: "/opt/homebrew/bin/node", cpuPercent: 1.0, memoryBytes: 400_000_000),
            .init(pid: 302, ppid: 1, command: "docker", fullPath: "/usr/local/bin/docker", cpuPercent: 1.0, memoryBytes: 300_000_000),
            .init(pid: 303, ppid: 1, command: "small", fullPath: "/usr/bin/small", cpuPercent: 1.0, memoryBytes: 100_000_000),
        ]

        let groups = SystemStatusProbe.groupMemoryProcesses(samples, readBundleIds: false)
        XCTAssertEqual(groups.count, 5)
        XCTAssertEqual(groups[0].group_name, "Cursor")
        XCTAssertEqual(groups[0].process_count, 3)
        XCTAssertEqual(groups[0].memory_bytes, 2_500_000_000)
        XCTAssertEqual(groups[0].cpu_percent, 26.5)

        XCTAssertEqual(groups[1].group_name, "Google Chrome")
        XCTAssertEqual(groups[1].process_count, 2)
        XCTAssertEqual(groups[1].memory_bytes, 2_000_000_000)

        XCTAssertFalse(groups.contains(where: { $0.group_name == "small" }))
    }

    func testDetectOSDaemonFlagsRespects25PercentThresholdAndZombies() {
        let samples: [SystemStatusProbe.RawProcessSample] = [
            .init(pid: 51, ppid: 1, command: "mds_stores", fullPath: "/System/Library/mds_stores", cpuPercent: 24.9, memoryBytes: 100_000),
            .init(pid: 52, ppid: 1, command: "mds_stores", fullPath: "/System/Library/mds_stores", cpuPercent: 62.4, memoryBytes: 200_000),
            .init(pid: 53, ppid: 1, command: "mediaanalysisd", fullPath: "/System/Library/mediaanalysisd", cpuPercent: 25.0, memoryBytes: 150_000),
            .init(pid: 54, ppid: 1, command: "bird", fullPath: "/System/Library/bird", cpuPercent: 80.0, memoryBytes: 100_000, isZombie: true),
            .init(pid: 55, ppid: 1, command: "Safari", fullPath: "/Applications/Safari.app/Contents/MacOS/Safari", cpuPercent: 95.0, memoryBytes: 100_000),
        ]

        let flags = SystemStatusProbe.detectOSDaemonFlags(from: samples)
        XCTAssertEqual(flags.map(\.pid), [52, 53])
        XCTAssertEqual(flags.map(\.daemon), ["mds_stores", "mediaanalysisd"])
    }

    func testFindDanglingLaunchAgentsEnforcesNoFollowSizeLimitAndPreservedPrefixes() throws {
        let tmp = FileManager.default.temporaryDirectory
            .appendingPathComponent("LaunchAgentsTest-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmp) }

        func writePlist(label: String, program: String) throws {
            let dict: [String: Any] = ["Label": label, "ProgramArguments": [program, "--daemon"]]
            let data = try PropertyListSerialization.data(fromPropertyList: dict, format: .xml, options: 0)
            try data.write(to: tmp.appendingPathComponent("\(label).plist"))
        }

        try writePlist(label: "com.example.missing", program: "/nonexistent/dahri-test/missing-bin")
        try writePlist(label: "com.example.present", program: "/bin/ls")
        try writePlist(label: "com.example.running", program: "/nonexistent/dahri-test/running-bin")
        try writePlist(label: "com.apple.preserved", program: "/nonexistent/dahri-test/apple-bin")
        try writePlist(label: "com.das6035.dahri.helper", program: "/nonexistent/dahri-test/dahri-bin")

        // Symlink plist must be rejected by O_NOFOLLOW
        let realTarget = tmp.appendingPathComponent("real_target.plist")
        let symDict: [String: Any] = ["Label": "com.example.symlink", "ProgramArguments": ["/nonexistent/sym-bin"]]
        let symData = try PropertyListSerialization.data(fromPropertyList: symDict, format: .xml, options: 0)
        try symData.write(to: realTarget)
        try FileManager.default.createSymbolicLink(
            at: tmp.appendingPathComponent("com.example.symlink.plist"),
            withDestinationURL: realTarget
        )

        // Oversized (> 64 KiB) plist must be rejected
        let bigData = Data(repeating: 0x20, count: 70_000)
        try bigData.write(to: tmp.appendingPathComponent("com.example.oversized.plist"))

        let launchctlOutput = [
            "PID\tStatus\tLabel",
            "-\t78\tcom.example.missing",
            "-\t1\tcom.example.present",
            "432\t1\tcom.example.running",
            "-\t0\tcom.example.zeroexit",
            "-\t2\tcom.apple.preserved",
            "-\t2\tcom.das6035.dahri.helper",
            "-\t2\tcom.example.symlink",
            "-\t2\tcom.example.oversized",
        ].joined(separator: "\n")

        let found = SystemStatusProbe.findDanglingLaunchAgents(
            launchctlOutput: launchctlOutput,
            launchAgentsDir: tmp
        )
        XCTAssertEqual(found.count, 1)
        XCTAssertEqual(found[0].label, "com.example.missing")
        XCTAssertEqual(found[0].last_exit_status, 78)
        XCTAssertEqual(found[0].program_path, "/nonexistent/dahri-test/missing-bin")
    }
}
