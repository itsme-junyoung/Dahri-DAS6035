import DahriHelperCore
import Foundation

FileOpsEngine.disableDatalessMaterialization()

let args = Array(CommandLine.arguments.dropFirst())
var mode: HelperMode = .mutator
var watchRoots: [String] = []
var appsWatchRoots: [String] = []
var trashWatchRoots: [String] = []
var skipTrash = false

var idx = 0
while idx < args.count {
    let arg = args[idx]
    switch arg {
    case "--mode":
        guard idx + 1 < args.count, let parsed = HelperMode(rawValue: args[idx + 1]) else {
            stderrLog("error: unknown helper mode")
            exit(2)
        }
        mode = parsed
        idx += 2
    case "--skip-trash":
        skipTrash = true
        idx += 1
    case "--roots":
        guard idx + 1 < args.count else {
            stderrLog("error: --roots requires a comma-separated list of paths")
            exit(2)
        }
        let items = args[idx + 1]
            .split(separator: ",")
            .map { String($0).trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        watchRoots.append(contentsOf: items)
        idx += 2
    case "--root":
        guard idx + 1 < args.count else {
            stderrLog("error: --root requires a path")
            exit(2)
        }
        watchRoots.append(args[idx + 1])
        idx += 2
    case "--apps-roots":
        guard idx + 1 < args.count else {
            stderrLog("error: --apps-roots requires a comma-separated list of paths")
            exit(2)
        }
        let items = args[idx + 1]
            .split(separator: ",")
            .map { String($0).trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        appsWatchRoots.append(contentsOf: items)
        idx += 2
    case "--apps-root":
        guard idx + 1 < args.count else {
            stderrLog("error: --apps-root requires a path")
            exit(2)
        }
        appsWatchRoots.append(args[idx + 1])
        idx += 2
    case "--trash-roots":
        guard idx + 1 < args.count else {
            stderrLog("error: --trash-roots requires a comma-separated list of paths")
            exit(2)
        }
        let items = args[idx + 1]
            .split(separator: ",")
            .map { String($0).trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        trashWatchRoots.append(contentsOf: items)
        idx += 2
    case "--trash-root":
        guard idx + 1 < args.count else {
            stderrLog("error: --trash-root requires a path")
            exit(2)
        }
        trashWatchRoots.append(args[idx + 1])
        idx += 2
    case "-h", "--help":
        stderrLog("Usage: DahriHelperCLI --mode <mutator|extract|watch|apple-status|apple-chat|system-status> [--skip-trash] [--roots <p1,p2>] [--root <p>] [--apps-root <p>] [--trash-root <p>]")
        exit(0)
    default:
        stderrLog("error: unknown argument '\(arg)'")
        exit(2)
    }
}

switch mode {
case .systemStatus:
    do {
        var payload = try SystemStatusProbe.collectSnapshot(includeTrashEstimate: !skipTrash).toJSONData()
        payload.append(0x0A)
        FileHandle.standardOutput.write(payload)
    } catch {
        stderrLog("error: failed to serialize system status: \(error)")
        exit(1)
    }
case .appleStatus, .appleChat:
    await runAppleChat(statusOnly: mode == .appleStatus)
case .watch:
    FSEventsWatcher.runWatchLoop(roots: watchRoots, appsRoots: appsWatchRoots, trashRoots: trashWatchRoots)
case .mutator, .extract:
    runNDJSONServer(mode: mode)
}
