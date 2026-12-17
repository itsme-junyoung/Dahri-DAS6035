import Darwin
import Foundation

public final class NDJSONWriter: @unchecked Sendable {
    public static let shared = NDJSONWriter()
    private let lock = NSLock()

    public func writeObject(_ obj: [String: Any]) {
        lock.lock()
        defer { lock.unlock() }
        do {
            var data = try JSONSerialization.data(
                withJSONObject: obj,
                options: [.sortedKeys, .withoutEscapingSlashes]
            )
            data.append(0x0A) // '\n'
            FileHandle.standardOutput.write(data)
        } catch {
            stderrLog("error: NDJSON serialization failed: \(error)")
        }
    }
}

public func stderrLog(_ message: String) {
    let line = "[DahriHelperCLI] \(message)\n"
    if let data = line.data(using: .utf8) {
        FileHandle.standardError.write(data)
    }
}

public enum HelperMode: String, Sendable {
    case mutator
    case extract
    case watch
    case appleStatus = "apple-status"
    case appleChat = "apple-chat"
    case systemStatus = "system-status"
}

public enum HostGovernor {
    public static func read() -> [String: Any] {
        let ramTotal = Int64(ProcessInfo.processInfo.physicalMemory)
        var ramUsed: Int64 = 0

        var vmStat = vm_statistics64()
        var count = mach_msg_type_number_t(
            MemoryLayout<vm_statistics64_data_t>.size / MemoryLayout<integer_t>.size
        )
        let kr = withUnsafeMutablePointer(to: &vmStat) { ptr in
            ptr.withMemoryRebound(to: integer_t.self, capacity: Int(count)) { intPtr in
                host_statistics64(mach_host_self(), HOST_VM_INFO64, intPtr, &count)
            }
        }
        if kr == KERN_SUCCESS {
            var hostPageSize: vm_size_t = 0
            let pageSize: Int64
            if host_page_size(mach_host_self(), &hostPageSize) == KERN_SUCCESS && hostPageSize > 0 {
                pageSize = Int64(hostPageSize)
            } else {
                pageSize = Int64(sysconf(_SC_PAGESIZE))
            }
            let active = Int64(vmStat.active_count)
            let wired = Int64(vmStat.wire_count)
            let compressed = Int64(vmStat.compressor_page_count)
            ramUsed = (active + wired + compressed) * pageSize
        }

        var pressureLevel: Int32 = 0
        var pressureSize = MemoryLayout<Int32>.size
        let memoryPressure: String
        let pressureRead = sysctlbyname("kern.memorystatus_vm_pressure_level", &pressureLevel, &pressureSize, nil, 0) == 0
        if pressureRead {
            switch pressureLevel {
            case 4: memoryPressure = "critical"
            case 2: memoryPressure = "warn"
            default: memoryPressure = "normal"
            }
        } else {
            let ratio = ramTotal > 0 ? Double(ramUsed) / Double(ramTotal) : 0.0
            if ratio >= 0.90 {
                memoryPressure = "critical"
            } else if ratio >= 0.75 {
                memoryPressure = "warn"
            } else {
                memoryPressure = "normal"
            }
        }

        let thermalState: String
        switch ProcessInfo.processInfo.thermalState {
        case .nominal: thermalState = "nominal"
        case .fair: thermalState = "fair"
        case .serious: thermalState = "serious"
        case .critical: thermalState = "critical"
        @unknown default: thermalState = "nominal"
        }

        return [
            "memory_measured": kr == KERN_SUCCESS && pressureRead && [1, 2, 4].contains(pressureLevel),
            "ram_total_bytes": ramTotal,
            "ram_used_bytes": ramUsed,
            "memory_pressure": memoryPressure,
            "thermal_state": thermalState,
        ]
    }
}

public func handleRPC(mode: HelperMode, request: [String: Any]) -> [String: Any] {
    let reqId: Any = request["id"] ?? NSNull()
    guard let method = request["method"] as? String else {
        return [
            "jsonrpc": "2.0",
            "id": reqId,
            "error": [
                "code": -32600,
                "message": "Invalid JSON-RPC request: missing 'method'",
                "data": ["error_code": "INVALID_REQUEST"],
            ],
        ]
    }
    let params = (request["params"] as? [String: Any]) ?? [:]

    do {
        let result: [String: Any]
        switch method {
        case "hello":
            let caps: [String]
            if mode == .mutator {
                caps = [
                    "hello", "stat_identity", "apply_file_op", "trash_installer",
                    "trash_path", "swap_app_bundle", "clone_file_cow_to_trash",
                    "probe_system_status", "run_native_ocr", "extract_pdf_text",
                    "probe_apfs_space", "scan_path_tree", "read_host_governor",
                ]
            } else {
                caps = [
                    "hello", "stat_identity", "probe_system_status",
                    "run_native_ocr", "extract_pdf_text", "render_pdf_page",
                    "read_host_governor",
                ]
            }
            result = [
                "ipc_version": 1,
                "mode": mode.rawValue,
                "helper_version": "0.1.0",
                "binary_version": "0.1.0",
                "swift_version": "6.0",
                "vision_langs": ["ko-KR", "en-US"],
                "capabilities": caps,
            ]

        case "stat_identity":
            guard let path = params["path"] as? String, !path.isEmpty else {
                throw RPCError.invalidParams("stat_identity requires 'path'")
            }
            result = try FileOpsEngine.statIdentity(path: path).toJSONDict()

        case "apply_file_op":
            guard mode == .mutator else {
                throw RPCError.policyDenied("apply_file_op is forbidden in '\(mode.rawValue)' mode (mutator mode required)")
            }
            result = try FileOpsEngine.applyFileOp(params: params)

        case "trash_installer":
            guard mode == .mutator else {
                throw RPCError.policyDenied("trash_installer requires mutator mode")
            }
            result = try FileOpsEngine.trashInstaller(params: params)

        case "trash_path":
            guard mode == .mutator else {
                throw RPCError.policyDenied("trash_path requires mutator mode")
            }
            result = try FileOpsEngine.trashPath(params: params)

        case "swap_app_bundle":
            guard mode == .mutator else {
                throw RPCError.policyDenied("swap_app_bundle requires mutator mode")
            }
            result = try FileOpsEngine.swapAppBundle(params: params)

        case "clone_file_cow_to_trash":
            guard mode == .mutator else {
                throw RPCError.policyDenied("clone_file_cow_to_trash requires mutator mode")
            }
            result = try FileOpsEngine.cloneFileCowToTrash(params: params)

        case "probe_system_status":
            let skipTrash = (params["skip_trash"] as? Bool) ?? false
            let data = try SystemStatusProbe.collectSnapshot(includeTrashEstimate: !skipTrash).toJSONData()
            let parsed = (try? JSONSerialization.jsonObject(with: data, options: [])) as? [String: Any]
            result = parsed ?? [:]

        case "run_native_ocr":
            result = try VisionOCR.runNativeOCR(params: params)

        case "extract_pdf_text":
            result = try PdfExtractor.extractPDFText(params: params)

        case "render_pdf_page":
            guard mode == .extract else { throw RPCError.policyDenied("PDF rendering requires extract mode") }
            result = try PdfExtractor.renderFirstPage(params: params)

        case "probe_apfs_space":
            guard mode == .mutator else {
                throw RPCError.policyDenied("probe_apfs_space requires mutator mode")
            }
            result = APFSProbe.probeAPFSSpace(params: params)

        case "scan_path_tree":
            guard mode == .mutator else {
                throw RPCError.policyDenied("scan_path_tree requires mutator mode")
            }
            result = try BulkTreeScanner.scanPathTree(params: params)

        case "read_host_governor":
            result = HostGovernor.read()

        default:
            throw RPCError.methodNotFound("Unknown method: \(method)")
        }

        return [
            "jsonrpc": "2.0",
            "id": reqId,
            "result": result,
        ]
    } catch let err as RPCError {
        return [
            "jsonrpc": "2.0",
            "id": reqId,
            "error": [
                "code": err.code,
                "message": err.message,
                "data": ["error_code": err.errorCode],
            ],
        ]
    } catch {
        return [
            "jsonrpc": "2.0",
            "id": reqId,
            "error": [
                "code": -32603,
                "message": error.localizedDescription,
                "data": ["error_code": "INTERNAL"],
            ],
        ]
    }
}

public func runNDJSONServer(mode: HelperMode) {
    while let line = readLine(strippingNewline: true) {
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { continue }

        guard let data = trimmed.data(using: .utf8),
              let parsed = try? JSONSerialization.jsonObject(with: data, options: []),
              let reqObj = parsed as? [String: Any] else {
            NDJSONWriter.shared.writeObject([
                "jsonrpc": "2.0",
                "id": NSNull(),
                "error": [
                    "code": -32700,
                    "message": "Parse error: invalid JSON object",
                    "data": ["error_code": "PARSE_ERROR"],
                ],
            ])
            continue
        }

        let response = handleRPC(mode: mode, request: reqObj)
        NDJSONWriter.shared.writeObject(response)
    }
}
