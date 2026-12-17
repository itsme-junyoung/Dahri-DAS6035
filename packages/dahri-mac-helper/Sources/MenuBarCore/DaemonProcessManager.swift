import Foundation

public var isRunningInsideAppBundle: Bool {
    Bundle.main.bundleIdentifier != nil && Bundle.main.bundlePath.hasSuffix(".app")
}

/// Manages lifecycle of the local Python `dahri serve` daemon process, separated from HTTP transport.
@MainActor
public final class DaemonProcessManager {
    private static let debugLoggingDefaultsKey = "dahri.debugLoggingEnabled"

    public let host = "127.0.0.1"
    public let dataDir: URL
    public let smokeTestMode: Bool
    private let explicitPort: Int?
    private let client: any DahriDaemonClient
    private var spawnedDaemon: Process?

    public var debugLoggingEnabled: Bool {
        get { UserDefaults.standard.bool(forKey: Self.debugLoggingDefaultsKey) }
        set { UserDefaults.standard.set(newValue, forKey: Self.debugLoggingDefaultsKey) }
    }

    public init(
        client: any DahriDaemonClient,
        smokeTestMode: Bool,
        environment env: [String: String] = ProcessInfo.processInfo.environment
    ) {
        self.client = client
        if let rawPort = env["DAHRI_PORT"], let parsed = Int(rawPort), parsed > 0 {
            self.explicitPort = parsed
        } else {
            self.explicitPort = nil
        }
        if let rawDir = env["DAHRI_DATA_DIR"], !rawDir.isEmpty {
            self.dataDir = URL(fileURLWithPath: (rawDir as NSString).expandingTildeInPath)
        } else {
            self.dataDir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".dahri")
        }
        self.smokeTestMode = smokeTestMode
    }

    public var effectivePort: Int {
        if let explicitPort {
            return explicitPort
        }
        if let sessPort = LoopbackDaemonClient.readSessionFile(dataDir: dataDir)?.port, sessPort > 0 {
            return sessPort
        }
        return 47821
    }

    public var logsDirectory: URL {
        dataDir.appendingPathComponent("logs", isDirectory: true)
    }

    public var debugLogFileURL: URL {
        logsDirectory.appendingPathComponent("dahri-debug.jsonl")
    }

    private func resolveWorkspaceRoot() -> String? {
        if let root = Bundle.main.object(forInfoDictionaryKey: "DahriWorkspaceRoot") as? String,
           !root.isEmpty,
           root != "__DAHRI_WORKSPACE_ROOT__",
           FileManager.default.fileExists(atPath: root)
        {
            return root
        }
        return nil
    }

    private func resolveDahriBinary() -> String? {
        let env = ProcessInfo.processInfo.environment
        var candidates: [String] = []
        if let explicit = env["DAHRI_CORE_BIN"], !explicit.isEmpty {
            candidates.append((explicit as NSString).expandingTildeInPath)
        }
        if let root = resolveWorkspaceRoot() {
            candidates.append("\(root)/.venv/bin/dahri")
        }
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        candidates.append("\(home)/.local/bin/dahri")
        candidates.append("/opt/homebrew/bin/dahri")
        candidates.append("/usr/local/bin/dahri")

        for path in candidates where FileManager.default.isExecutableFile(atPath: path) {
            return path
        }
        return nil
    }

    private func bundledHelperBinary() -> String? {
        let candidate = Bundle.main.bundleURL
            .appendingPathComponent("Contents/Helpers/DahriHelperCLI")
            .path
        return FileManager.default.isExecutableFile(atPath: candidate) ? candidate : nil
    }

    public func ensureDaemonRunning() async -> Bool {
        if client.resolveSession() != nil, await client.checkHealth() {
            if debugLoggingEnabled {
                _ = await client.setDebugLevel("DEBUG")
            }
            return true
        }

        if spawnedDaemon == nil || spawnedDaemon?.isRunning == false {
            guard let dahriBin = resolveDahriBinary() else {
                return false
            }

            let targetPort = explicitPort ?? 47821
            let logsDir = self.logsDirectory
            try? FileManager.default.createDirectory(at: logsDir, withIntermediateDirectories: true)
            let logURL = logsDir.appendingPathComponent("menubar-daemon.log")
            if !FileManager.default.fileExists(atPath: logURL.path) {
                FileManager.default.createFile(atPath: logURL.path, contents: nil)
            }

            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: dahriBin)
            var args = ["serve", "--host", host, "--port", "\(targetPort)"]
            if smokeTestMode {
                args += ["--no-watch", "--no-steward"]
            }
            proc.arguments = args

            var childEnv = ProcessInfo.processInfo.environment
            let existingPath = childEnv["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin"
            childEnv["PATH"] = "/opt/homebrew/bin:/usr/local/bin:\(existingPath)"
            childEnv["DAHRI_DATA_DIR"] = dataDir.path
            childEnv["DAHRI_LOG_LEVEL"] = debugLoggingEnabled ? "DEBUG" : "INFO"
            if let helper = bundledHelperBinary() {
                childEnv["DAHRI_HELPER_BIN"] = helper
            }
            proc.environment = childEnv

            if let root = resolveWorkspaceRoot() {
                proc.currentDirectoryURL = URL(fileURLWithPath: root)
            }
            if let logHandle = try? FileHandle(forWritingTo: logURL) {
                _ = try? logHandle.seekToEnd()
                proc.standardOutput = logHandle
                proc.standardError = logHandle
            }

            do {
                try proc.run()
                self.spawnedDaemon = proc
            } catch {
                return false
            }
        }

        for _ in 0..<48 {
            if client.resolveSession() != nil, await client.checkHealth() {
                return true
            }
            try? await Task.sleep(for: .milliseconds(250))
        }
        return false
    }

    public func applyDebugLogging(_ enabled: Bool) async {
        debugLoggingEnabled = enabled
        guard client.resolveSession() != nil else { return }
        _ = await client.setDebugLevel(enabled ? "DEBUG" : "INFO")
    }

    public func terminateSpawnedDaemon() {
        guard let proc = spawnedDaemon else { return }
        spawnedDaemon = nil
        if proc.isRunning {
            proc.terminate()
            let deadline = Date().addingTimeInterval(2.5)
            while proc.isRunning && Date() < deadline {
                Thread.sleep(forTimeInterval: 0.05)
            }
            if proc.isRunning {
                kill(proc.processIdentifier, SIGKILL)
            }
        }
    }

    public func bootstrapURL(nextPath: String = "/") async -> URL? {
        guard await ensureDaemonRunning(),
              let nonce = await client.mintNonce()
        else {
            return nil
        }
        return client.buildBootstrapURL(nonce: nonce, nextPath: nextPath)
    }

    public func runSmokeTestAndExit() async -> Never {
        let ready = await ensureDaemonRunning()
        var nonceMinted = false
        var stewardOK = false
        var activePort = effectivePort
        if ready, let sess = client.resolveSession() {
            activePort = sess.port
            stewardOK = (try? await client.fetchStewardStatus()) != nil
            nonceMinted = (await client.mintNonce()) != nil
        }
        let result = SmokeResult(
            app_bundle_ok: isRunningInsideAppBundle,
            daemon_ready: ready,
            nonce_minted: nonceMinted,
            steward_ok: stewardOK,
            port: activePort
        )
        if let json = try? JSONEncoder().encode(result), let text = String(data: json, encoding: .utf8) {
            print(text)
            fflush(stdout)
        }
        terminateSpawnedDaemon()
        exit(ready && nonceMinted && stewardOK ? 0 : 1)
    }
}
