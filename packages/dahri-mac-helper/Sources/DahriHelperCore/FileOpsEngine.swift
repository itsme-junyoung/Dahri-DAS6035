import CryptoKit
import Darwin
import Foundation

public struct RPCError: Error, Sendable {
    public let code: Int
    public let message: String
    public let errorCode: String

    public static func eperm(_ message: String) -> RPCError {
        RPCError(code: -32001, message: message, errorCode: "EPERM")
    }
    public static func collision(_ message: String) -> RPCError {
        RPCError(code: -32002, message: message, errorCode: "E_PATH_COLLISION")
    }
    public static func dataless(_ message: String) -> RPCError {
        RPCError(code: -32003, message: message, errorCode: "DATALESS")
    }
    public static func toctou(_ message: String) -> RPCError {
        RPCError(code: -32004, message: message, errorCode: "TOCTOU_MISMATCH")
    }
    public static func policyDenied(_ message: String) -> RPCError {
        RPCError(code: -32005, message: message, errorCode: "E_POLICY_DENIED")
    }
    public static func invalidParams(_ message: String) -> RPCError {
        RPCError(code: -32602, message: message, errorCode: "INVALID_PARAMS")
    }
    public static func methodNotFound(_ message: String) -> RPCError {
        RPCError(code: -32601, message: message, errorCode: "METHOD_NOT_FOUND")
    }
    public static func internalError(_ message: String) -> RPCError {
        RPCError(code: -32603, message: message, errorCode: "INTERNAL")
    }
}

public struct FileAnchorData: Sendable {
    public let path: String
    public let basenameNFC: String
    public let volumeUUID: String
    public let inode: Int64
    public let rawDev: dev_t
    public let sizeBytes: Int64
    public let mtimeNs: Int64
    public let sha256Head64k: String?
    public let hardLinkCount: Int
    public let dahriIdXattr: String?
    public let finderTags: [String]
    public let isDataless: Bool
    public let isSymlink: Bool
    public let isPackageOrBundle: Bool
    public let entryKind: String

    public func toJSONDict() -> [String: Any] {
        [
            "file_id": NSNull(),
            "path": path,
            "basename_nfc": basenameNFC,
            "volume_uuid": volumeUUID,
            "inode": inode,
            "size_bytes": sizeBytes,
            "mtime_ns": mtimeNs,
            "sha256_head64k": sha256Head64k ?? NSNull(),
            "sha256_full": NSNull(),
            "hard_link_count": hardLinkCount,
            "dahri_id_xattr": dahriIdXattr ?? NSNull(),
            "finder_tags": finderTags,
            "is_dataless": isDataless,
            "is_symlink": isSymlink,
            "is_package_or_bundle": isPackageOrBundle,
            "entry_kind": entryKind,
        ]
    }
}

public enum FileOpsEngine {
    private static let dahriXattrName = "com.dahri.id#S"
    private static let dahriXattrFallback = "com.dahri.id"
    private static let packageExtensions: Set<String> = [
        "app", "bundle", "xcodeproj", "xcworkspace", "photoslibrary", "framework",
        "kext", "pkg", "rtfd", "pages", "numbers", "key",
    ]
    private static let hardBlockedPackageExtensions: Set<String> = [
        "app", "xcodeproj", "xcworkspace", "photoslibrary", "bundle", "framework", "kext",
    ]

    public static func disableDatalessMaterialization() {
        let rc = setiopolicy_np(
            IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES,
            IOPOL_SCOPE_PROCESS,
            IOPOL_MATERIALIZE_DATALESS_FILES_OFF
        )
        if rc != 0 {
            let err = errno
            stderrLog("warning: setiopolicy_np(IOPOL_MATERIALIZE_DATALESS_FILES_OFF) failed errno=\(err)")
        }
    }

    public static func volumeUUID(forPath path: String, useParent: Bool = false) -> String {
        let baseURL = URL(fileURLWithPath: path)
        let queryURL = useParent ? baseURL.deletingLastPathComponent() : baseURL
        if let vals = try? queryURL.resourceValues(forKeys: [.volumeUUIDStringKey]),
           let uuid = vals.volumeUUIDString, !uuid.isEmpty {
            return uuid
        }
        var sfs = statfs()
        let probePath = queryURL.path
        if statfs(probePath, &sfs) == 0 {
            let f0 = UInt32(bitPattern: sfs.f_fsid.val.0)
            let f1 = UInt32(bitPattern: sfs.f_fsid.val.1)
            return String(format: "fsid-%08x-%08x", f0, f1)
        }
        return "unknown-volume"
    }

    private static func readXattr(path: String, name: String) -> String? {
        let len = getxattr(path, name, nil, 0, 0, XATTR_NOFOLLOW)
        guard len > 0 else { return nil }
        var buffer = [UInt8](repeating: 0, count: len)
        let readLen = getxattr(path, name, &buffer, len, 0, XATTR_NOFOLLOW)
        guard readLen > 0 else { return nil }
        return String(bytes: buffer[..<readLen], encoding: .utf8)
    }

    private static func writeXattr(path: String, name: String, value: String) throws {
        let bytes = Array(value.utf8)
        let rc = setxattr(path, name, bytes, bytes.count, 0, XATTR_NOFOLLOW)
        if rc != 0 {
            let err = errno
            if err == EACCES || err == EPERM {
                throw RPCError.eperm("setxattr(\(name)) permission denied on \(path)")
            }
            throw RPCError.internalError("setxattr(\(name)) failed errno=\(err) on \(path)")
        }
    }

    private static func sha256Head64k(path: String) throws -> String {
        let fd = open(path, O_RDONLY | O_NOFOLLOW)
        if fd < 0 {
            let err = errno
            if err == EACCES || err == EPERM {
                throw RPCError.eperm("open(O_RDONLY) permission denied on \(path)")
            }
            throw RPCError.internalError("open(O_RDONLY) failed errno=\(err) on \(path)")
        }
        defer { close(fd) }

        let maxBytes = 65536
        var buffer = [UInt8](repeating: 0, count: maxBytes)
        var totalRead = 0
        while totalRead < maxBytes {
            let n = buffer.withUnsafeMutableBytes { rawBuf -> Int in
                guard let base = rawBuf.baseAddress else { return -1 }
                return read(fd, base.advanced(by: totalRead), maxBytes - totalRead)
            }
            if n < 0 {
                let err = errno
                if err == EINTR { continue }
                throw RPCError.internalError("read() failed errno=\(err) on \(path)")
            }
            if n == 0 { break }
            totalRead += n
        }
        let digest = SHA256.hash(data: Data(buffer[..<totalRead]))
        return digest.map { String(format: "%02x", $0) }.joined()
    }

    public static func statIdentity(path: String) throws -> FileAnchorData {
        var st = stat()
        if lstat(path, &st) != 0 {
            let err = errno
            if err == EACCES || err == EPERM {
                throw RPCError.eperm("lstat permission denied: \(path)")
            }
            throw RPCError.invalidParams("Path not accessible (errno=\(err)): \(path)")
        }

        let fileType = st.st_mode & S_IFMT
        let isSymlink = (fileType == S_IFLNK)
        let isDir = (fileType == S_IFDIR)
        let isDataless = (st.st_flags & UInt32(SF_DATALESS)) != 0
        let entryKind = isSymlink ? "symlink" : (isDir ? "directory" : "file")

        let url = URL(fileURLWithPath: path)
        let volUUID = volumeUUID(forPath: path, useParent: isSymlink)
        let inode = Int64(st.st_ino)
        let sizeBytes = Int64(st.st_size)
        let hardLinkCount = max(1, Int(st.st_nlink))
        let mtimeNs = Int64(st.st_mtimespec.tv_sec) &* 1_000_000_000 &+ Int64(st.st_mtimespec.tv_nsec)
        let basenameNFC = url.lastPathComponent.precomposedStringWithCanonicalMapping

        let dahriId = readXattr(path: path, name: dahriXattrName)
            ?? readXattr(path: path, name: dahriXattrFallback)

        var finderTags: [String] = []
        if !isSymlink {
            if let vals = try? url.resourceValues(forKeys: [.tagNamesKey]),
               let tags = vals.tagNames {
                finderTags = tags
            }
        }

        var isPackage = false
        if isDir {
            if let vals = try? url.resourceValues(forKeys: [.isPackageKey]),
               let pkg = vals.isPackage, pkg {
                isPackage = true
            } else if packageExtensions.contains(url.pathExtension.lowercased()) {
                isPackage = true
            }
        }

        let hash: String?
        if isDataless || isSymlink || isDir {
            hash = nil
        } else {
            hash = try sha256Head64k(path: path)
        }

        return FileAnchorData(
            path: path,
            basenameNFC: basenameNFC,
            volumeUUID: volUUID,
            inode: inode,
            rawDev: st.st_dev,
            sizeBytes: sizeBytes,
            mtimeNs: mtimeNs,
            sha256Head64k: hash,
            hardLinkCount: hardLinkCount,
            dahriIdXattr: dahriId,
            finderTags: finderTags,
            isDataless: isDataless,
            isSymlink: isSymlink,
            isPackageOrBundle: isPackage,
            entryKind: entryKind
        )
    }

    private static func int64Value(_ any: Any?) -> Int64? {
        if let v = any as? Int64 { return v }
        if let v = any as? Int { return Int64(v) }
        if let n = any as? NSNumber { return n.int64Value }
        return nil
    }

    private static func verifyAnchor(actual: FileAnchorData, expected: [String: Any]) throws {
        if let expVol = expected["volume_uuid"] as? String, expVol != actual.volumeUUID {
            throw RPCError.toctou("TOCTOU volume_uuid mismatch: expected \(expVol), got \(actual.volumeUUID)")
        }
        if let expInode = int64Value(expected["inode"]), expInode != actual.inode {
            throw RPCError.toctou("TOCTOU inode mismatch: expected \(expInode), got \(actual.inode)")
        }
        if let expSize = int64Value(expected["size_bytes"]), expSize != actual.sizeBytes {
            throw RPCError.toctou("TOCTOU size_bytes mismatch: expected \(expSize), got \(actual.sizeBytes)")
        }
        if let expMtime = int64Value(expected["mtime_ns"]), expMtime != actual.mtimeNs {
            throw RPCError.toctou("TOCTOU mtime_ns mismatch: expected \(expMtime), got \(actual.mtimeNs)")
        }
        if let expHash = expected["sha256_head64k"] as? String {
            if actual.sha256Head64k != expHash {
                throw RPCError.toctou("TOCTOU sha256_head64k mismatch")
            }
        }
    }

    private static func makeOpResult(ok: Bool, stat: FileAnchorData, errorCode: String?) -> [String: Any] {
        [
            "ok": ok,
            "post_path": stat.path,
            "final_path": stat.path,
            "post_volume_uuid": stat.volumeUUID,
            "post_inode": stat.inode,
            "post_size_bytes": stat.sizeBytes,
            "post_mtime_ns": stat.mtimeNs,
            "post_sha256_head64k": stat.sha256Head64k ?? NSNull(),
            "post_tags": stat.finderTags,
            "error_code": errorCode ?? NSNull(),
        ]
    }

    private static func setFinderTags(url: URL, tags: [String]) throws {
        do {
            try (url as NSURL).setResourceValue(tags, forKey: .tagNamesKey)
        } catch {
            throw error
        }
    }

    private static func containsHardBlockedPackageSegment(_ url: URL) -> Bool {
        for component in url.standardizedFileURL.pathComponents {
            let ext = URL(fileURLWithPath: component).pathExtension.lowercased()
            if hardBlockedPackageExtensions.contains(ext) {
                return true
            }
        }
        return false
    }

    private static func coordinatedRenameExcl(srcURL: URL, dstURL: URL) throws {
        var coordErr: NSError?
        var renameErrno: Int32 = 0
        let coordinator = NSFileCoordinator(filePresenter: nil)
        coordinator.coordinate(
            writingItemAt: srcURL,
            options: .forMoving,
            writingItemAt: dstURL,
            options: [],
            error: &coordErr
        ) { newSrc, newDst in
            let rc = renamex_np(newSrc.path, newDst.path, UInt32(RENAME_EXCL))
            if rc != 0 {
                renameErrno = errno
            }
        }
        if let err = coordErr {
            if err.code == NSFileReadNoPermissionError || err.code == NSFileWriteNoPermissionError {
                throw RPCError.eperm("NSFileCoordinator permission denied: \(err.localizedDescription)")
            }
            throw RPCError.internalError("NSFileCoordinator failed: \(err.localizedDescription)")
        }
        if renameErrno != 0 {
            if renameErrno == EEXIST {
                throw RPCError.collision("Destination already exists (RENAME_EXCL): \(dstURL.path)")
            }
            if renameErrno == EACCES || renameErrno == EPERM {
                throw RPCError.eperm("renamex_np permission denied (errno=\(renameErrno)): \(dstURL.path)")
            }
            throw RPCError.internalError(
                "renamex_np failed (errno=\(renameErrno)): \(String(cString: strerror(renameErrno)))"
            )
        }
    }

    private static func coordinatedMove(srcURL: URL, dstURL: URL) throws {
        var coordErr: NSError?
        var moveErr: Error?
        let coordinator = NSFileCoordinator(filePresenter: nil)
        coordinator.coordinate(
            writingItemAt: srcURL,
            options: .forMoving,
            writingItemAt: dstURL,
            options: [],
            error: &coordErr
        ) { newSrc, newDst in
            do {
                try FileManager.default.moveItem(at: newSrc, to: newDst)
            } catch {
                moveErr = error
            }
        }
        if let err = coordErr {
            if err.code == NSFileReadNoPermissionError || err.code == NSFileWriteNoPermissionError {
                throw RPCError.eperm("NSFileCoordinator permission denied: \(err.localizedDescription)")
            }
            throw RPCError.internalError("NSFileCoordinator failed: \(err.localizedDescription)")
        }
        if let err = moveErr {
            let nsErr = err as NSError
            if nsErr.domain == NSCocoaErrorDomain && nsErr.code == NSFileWriteFileExistsError {
                throw RPCError.collision("Destination already exists: \(dstURL.path)")
            }
            if nsErr.domain == NSPOSIXErrorDomain && nsErr.code == Int(EEXIST) {
                throw RPCError.collision("Destination already exists: \(dstURL.path)")
            }
            if nsErr.code == NSFileWriteNoPermissionError || nsErr.code == NSFileReadNoPermissionError {
                throw RPCError.eperm("Move permission denied: \(nsErr.localizedDescription)")
            }
            throw RPCError.internalError("Move failed: \(nsErr.localizedDescription)")
        }
    }

    private struct InstallerRequest: Decodable {
        let path: String
        let device: dev_t
        let inode: ino_t
        let size_bytes: Int64
        let mtime_ns: Int64
        let ctime_ns: Int64
    }

    // The caller cannot choose a destination, a directory, or a file outside Downloads.
    public static func trashInstaller(params: [String: Any]) throws -> [String: Any] {
        guard params.count == 6,
              let request = try? JSONDecoder().decode(
                  InstallerRequest.self, from: JSONSerialization.data(withJSONObject: params)
              ) else {
            throw RPCError.invalidParams("trash_installer requires a complete file identity")
        }
        let home = FileManager.default.homeDirectoryForCurrentUser
        let downloads = home.appendingPathComponent("Downloads", isDirectory: true)
        let source = URL(fileURLWithPath: request.path, isDirectory: false)
        let name = source.lastPathComponent
        guard request.path == downloads.path + "/" + name,
              !name.hasPrefix("."), !name.contains("/"),
              name.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil,
              ["dmg", "pkg"].contains(source.pathExtension.lowercased()),
              downloads.resolvingSymlinksInPath().path == downloads.path else {
            throw RPCError.policyDenied("Only a direct Downloads installer is allowed")
        }

        var parent = stat()
        var file = stat()
        guard lstat(downloads.path, &parent) == 0, parent.st_mode & S_IFMT == S_IFDIR,
              lstat(request.path, &file) == 0, file.st_mode & S_IFMT == S_IFREG,
              file.st_nlink == 1, file.st_flags & UInt32(SF_DATALESS) == 0,
              file.st_dev == parent.st_dev, file.st_dev == request.device,
              file.st_ino == request.inode, file.st_size > 0, file.st_size == request.size_bytes,
              Int64(file.st_mtimespec.tv_sec) &* 1_000_000_000 &+ Int64(file.st_mtimespec.tv_nsec) == request.mtime_ns,
              Int64(file.st_ctimespec.tv_sec) &* 1_000_000_000 &+ Int64(file.st_ctimespec.tv_nsec) == request.ctime_ns else {
            throw RPCError.toctou("The approved installer has changed")
        }
        var trashed: NSURL?
        try FileManager.default.trashItem(at: source, resultingItemURL: &trashed)
        guard let result = trashed as URL?, result.isFileURL,
              result.deletingLastPathComponent().path == home.path + "/.Trash" else {
            throw RPCError.toctou("Cannot verify installer Trash URL")
        }
        return ["trash_path": result.path]
    }

    private struct TrashPathRequest: Decodable {
        let path: String
        let expected_dev: dev_t
        let expected_ino: ino_t
        let expected_mtime_ns: Int64
        let allow_directories: Bool
        let allow_bundles: Bool
    }

    private static func isValidTrashResult(_ result: URL, home: URL) -> Bool {
        let parentPath = result.deletingLastPathComponent().path
        if parentPath == home.path + "/.Trash" {
            return true
        }
        let uidStr = String(getuid())
        return parentPath.hasPrefix("/Volumes/") && parentPath.hasSuffix("/.Trashes/" + uidStr)
    }

    public static func trashPath(params: [String: Any]) throws -> [String: Any] {
        guard let jsonData = try? JSONSerialization.data(withJSONObject: params),
              let req = try? JSONDecoder().decode(TrashPathRequest.self, from: jsonData) else {
            throw RPCError.invalidParams("trash_path requires path, expected_dev, expected_ino, expected_mtime_ns, allow_directories, allow_bundles")
        }
        guard req.path.hasPrefix("/"),
              !req.path.split(separator: "/").contains(".."),
              req.path.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil else {
            throw RPCError.eperm("Invalid trash_path target: \(req.path)")
        }
        var st = stat()
        guard lstat(req.path, &st) == 0 else {
            throw RPCError.toctou("Target no longer exists: \(req.path)")
        }
        let kind = st.st_mode & S_IFMT
        if kind == S_IFLNK || kind == S_IFSOCK || kind == S_IFIFO {
            throw RPCError.eperm("Refusing to trash symlink/socket/fifo: \(req.path)")
        }
        if (st.st_flags & UInt32(SF_DATALESS)) != 0 {
            throw RPCError.dataless("Refusing to trash dataless placeholder: \(req.path)")
        }
        if kind == S_IFDIR && !req.allow_directories {
            throw RPCError.eperm("Directory trash disabled for this operation")
        }
        let targetURL = URL(fileURLWithPath: req.path)
        if targetURL.pathExtension.lowercased() == "app" && !req.allow_bundles {
            throw RPCError.eperm("Bundle trash disabled for this operation")
        }
        let actualMtime = Int64(st.st_mtimespec.tv_sec) &* 1_000_000_000 &+ Int64(st.st_mtimespec.tv_nsec)
        guard st.st_dev == req.expected_dev,
              st.st_ino == req.expected_ino,
              actualMtime == req.expected_mtime_ns else {
            throw RPCError.toctou("TOCTOU drift before Finder Trash move")
        }
        let home = FileManager.default.homeDirectoryForCurrentUser
        var trashed: NSURL?
        do {
            try FileManager.default.trashItem(at: targetURL, resultingItemURL: &trashed)
        } catch {
            let nsErr = error as NSError
            if nsErr.code == NSFileWriteNoPermissionError || nsErr.code == NSFileReadNoPermissionError {
                throw RPCError.eperm("Permission denied trashing path: \(nsErr.localizedDescription)")
            }
            throw RPCError.internalError("Finder Trash move failed: \(nsErr.localizedDescription)")
        }
        guard let result = trashed as URL?, result.isFileURL, isValidTrashResult(result, home: home) else {
            throw RPCError.toctou("Cannot verify resulting Finder Trash URL")
        }
        return ["trash_path": result.path]
    }

    private struct SwapAppRequest: Decodable {
        let staged_app: String
        let target_app: String
        let expected_dev: dev_t
        let expected_ino: ino_t
        let expected_mtime_ns: Int64
    }

    public static func swapAppBundle(params: [String: Any]) throws -> [String: Any] {
        guard let jsonData = try? JSONSerialization.data(withJSONObject: params),
              let req = try? JSONDecoder().decode(SwapAppRequest.self, from: jsonData) else {
            throw RPCError.invalidParams("swap_app_bundle requires staged_app, target_app, expected_dev, expected_ino, expected_mtime_ns")
        }
        guard req.staged_app.hasPrefix("/"),
              req.target_app.hasPrefix("/"),
              req.target_app.hasSuffix(".app"),
              !req.target_app.split(separator: "/").contains("..") else {
            throw RPCError.eperm("Invalid bundle swap paths")
        }
        var targetSt = stat()
        guard lstat(req.target_app, &targetSt) == 0,
              (targetSt.st_mode & S_IFMT) == S_IFDIR else {
            throw RPCError.toctou("Target app bundle missing before swap")
        }
        var stagedSt = stat()
        guard lstat(req.staged_app, &stagedSt) == 0,
              (stagedSt.st_mode & S_IFMT) == S_IFDIR else {
            throw RPCError.toctou("Staged app bundle missing before swap")
        }
        let actualMtime = Int64(targetSt.st_mtimespec.tv_sec) &* 1_000_000_000 &+ Int64(targetSt.st_mtimespec.tv_nsec)
        guard targetSt.st_dev == req.expected_dev,
              targetSt.st_ino == req.expected_ino,
              actualMtime == req.expected_mtime_ns,
              stagedSt.st_dev == targetSt.st_dev else {
            throw RPCError.toctou("TOCTOU drift or cross-volume staging detected before swap")
        }

        // Atomic 1-syscall same-volume swap: target_app gets thinned clone, staged_app holds original
        let rc = Darwin.renamex_np(req.staged_app, req.target_app, UInt32(RENAME_SWAP))
        if rc != 0 {
            let err = errno
            if err == EACCES || err == EPERM {
                throw RPCError.eperm("Atomic RENAME_SWAP denied (errno=\(err))")
            }
            throw RPCError.internalError("Atomic RENAME_SWAP failed (errno=\(err))")
        }

        let home = FileManager.default.homeDirectoryForCurrentUser
        var trashed: NSURL?
        do {
            try FileManager.default.trashItem(at: URL(fileURLWithPath: req.staged_app), resultingItemURL: &trashed)
        } catch {
            // Best effort report; swap itself succeeded atomically
            return [
                "swapped": true,
                "trash_path": req.staged_app,
            ]
        }
        let trashPath = (trashed as URL?)?.path ?? req.staged_app
        if let result = trashed as URL?, !isValidTrashResult(result, home: home) {
            stderrLog("warning: swap backup trashed to unexpected URL \(result.path)")
        }
        var newSt = stat()
        var targetStatDict: [String: Any] = [:]
        if lstat(req.target_app, &newSt) == 0 {
            let newMtime = Int64(newSt.st_mtimespec.tv_sec) &* 1_000_000_000 &+ Int64(newSt.st_mtimespec.tv_nsec)
            targetStatDict = [
                "dev": Int64(newSt.st_dev),
                "ino": Int64(newSt.st_ino),
                "mtime_ns": newMtime,
                "size_bytes": Int64(newSt.st_size),
                "link_count": Int(newSt.st_nlink),
            ]
        }
        return [
            "swapped": true,
            "trash_path": trashPath,
            "target_stat": targetStatDict,
        ]
    }

    private static func validateCowAnchor(
        path: String,
        expected: [String: Any],
        role: String
    ) throws -> stat {
        let fd = open(path, O_RDONLY | O_NOFOLLOW)
        if fd < 0 {
            let err = errno
            if err == ELOOP {
                throw RPCError.policyDenied("Refusing APFS CoW on symlink (\(role)): \(path)")
            }
            if err == EACCES || err == EPERM {
                throw RPCError.eperm("Permission denied opening \(role) for APFS CoW: \(path)")
            }
            throw RPCError.toctou("Missing or inaccessible \(role) before APFS CoW (errno=\(err)): \(path)")
        }
        defer { close(fd) }

        var st = stat()
        guard fstat(fd, &st) == 0 else {
            throw RPCError.toctou("fstat failed on \(role) before APFS CoW: \(path)")
        }
        let kind = st.st_mode & S_IFMT
        guard kind == S_IFREG else {
            throw RPCError.policyDenied("APFS CoW requires regular file (\(role)): \(path)")
        }
        if (st.st_flags & UInt32(SF_DATALESS)) != 0 {
            throw RPCError.dataless("Refusing APFS CoW on SF_DATALESS placeholder (\(role)): \(path)")
        }
        let actualMtime = Int64(st.st_mtimespec.tv_sec) &* 1_000_000_000 &+ Int64(st.st_mtimespec.tv_nsec)
        guard let expDev = int64Value(expected["dev"]),
              let expIno = int64Value(expected["ino"]),
              let expMtime = int64Value(expected["mtime_ns"]),
              let expSize = int64Value(expected["size_bytes"]) else {
            throw RPCError.invalidParams("expected_\(role) requires dev, ino, mtime_ns, size_bytes")
        }
        guard Int64(st.st_dev) == expDev,
              Int64(st.st_ino) == expIno,
              actualMtime == expMtime,
              Int64(st.st_size) == expSize else {
            throw RPCError.toctou("TOCTOU drift detected on \(role) before APFS CoW: \(path)")
        }
        if let expLinks = int64Value(expected["link_count"]), Int64(st.st_nlink) != expLinks {
            throw RPCError.toctou("TOCTOU link_count drift on \(role) before APFS CoW: \(path)")
        }
        if let expVol = expected["volume_uuid"] as? String {
            let actualVol = volumeUUID(forPath: path, useParent: false)
            if actualVol != expVol {
                throw RPCError.toctou("TOCTOU volume_uuid drift on \(role): expected \(expVol), got \(actualVol)")
            }
        }
        return st
    }

    private static func isSafeAbsoluteRegularPath(_ path: String) -> Bool {
        guard path.hasPrefix("/"),
              !path.isEmpty,
              !path.split(separator: "/").contains(".."),
              path.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil else {
            return false
        }
        return !containsHardBlockedPackageSegment(URL(fileURLWithPath: path))
    }

    public static func cloneFileCowToTrash(params: [String: Any]) throws -> [String: Any] {
        guard let sourcePath = params["source_path"] as? String,
              let targetPath = params["target_path"] as? String,
              let expectedSource = params["expected_source"] as? [String: Any],
              let expectedTarget = params["expected_target"] as? [String: Any] else {
            throw RPCError.invalidParams(
                "clone_file_cow_to_trash requires source_path, target_path, expected_source, expected_target"
            )
        }
        guard isSafeAbsoluteRegularPath(sourcePath), isSafeAbsoluteRegularPath(targetPath) else {
            throw RPCError.policyDenied("Invalid or protected path for APFS CoW clone")
        }

        let sourceURL = URL(fileURLWithPath: sourcePath).standardizedFileURL
        let targetURL = URL(fileURLWithPath: targetPath).standardizedFileURL
        guard sourceURL.path != targetURL.path else {
            throw RPCError.invalidParams("source_path and target_path must differ")
        }

        let srcSt = try validateCowAnchor(path: sourcePath, expected: expectedSource, role: "source")
        let dstSt = try validateCowAnchor(path: targetPath, expected: expectedTarget, role: "target")

        guard srcSt.st_dev == dstSt.st_dev else {
            throw RPCError.policyDenied("Cross-volume APFS CoW clone refused")
        }
        guard srcSt.st_ino != dstSt.st_ino else {
            throw RPCError.policyDenied("Source and target already share the same inode")
        }
        guard srcSt.st_size > 0 && srcSt.st_size == dstSt.st_size else {
            throw RPCError.toctou("Source and target byte sizes do not match before APFS CoW")
        }

        let tempName = ".\(targetURL.lastPathComponent).dahri-cow-\(UUID().uuidString.prefix(12))"
        let tempURL = targetURL.deletingLastPathComponent().appendingPathComponent(tempName, isDirectory: false)
        let tempPath = tempURL.path
        var shouldUnlinkTemp = true
        defer {
            if shouldUnlinkTemp {
                Darwin.unlink(tempPath)
            }
        }

        let cloneRC = Darwin.clonefile(sourcePath, tempPath, UInt32(CLONE_NOFOLLOW))
        if cloneRC != 0 {
            let err = errno
            if err == EACCES || err == EPERM {
                throw RPCError.eperm("clonefile permission denied (errno=\(err))")
            }
            if err == ENOTSUP || err == EXDEV {
                throw RPCError.policyDenied("Filesystem does not support same-volume APFS clonefile (errno=\(err))")
            }
            throw RPCError.internalError("clonefile failed (errno=\(err)): \(String(cString: strerror(err)))")
        }

        var cloneSt = stat()
        guard lstat(tempPath, &cloneSt) == 0,
              (cloneSt.st_mode & S_IFMT) == S_IFREG,
              (cloneSt.st_flags & UInt32(SF_DATALESS)) == 0,
              cloneSt.st_dev == dstSt.st_dev,
              cloneSt.st_size == dstSt.st_size,
              cloneSt.st_ino != srcSt.st_ino,
              cloneSt.st_ino != dstSt.st_ino else {
            throw RPCError.toctou("Cloned sibling verification failed before atomic swap")
        }

        let targetMode = dstSt.st_mode & 0o7777
        if (cloneSt.st_mode & 0o7777) != targetMode {
            if chmod(tempPath, targetMode) != 0 {
                let err = errno
                if err == EACCES || err == EPERM {
                    throw RPCError.eperm("chmod permission denied on cloned sibling (errno=\(err))")
                }
                throw RPCError.internalError("chmod failed on cloned sibling (errno=\(err))")
            }
            var recheckSt = stat()
            guard lstat(tempPath, &recheckSt) == 0,
                  recheckSt.st_size == dstSt.st_size,
                  (recheckSt.st_mode & 0o7777) == targetMode else {
                throw RPCError.toctou("Cloned sibling permission/size mismatch before atomic swap")
            }
        }

        _ = try validateCowAnchor(path: targetPath, expected: expectedTarget, role: "target")

        let swapRC = Darwin.renamex_np(tempPath, targetPath, UInt32(RENAME_SWAP))
        if swapRC != 0 {
            let err = errno
            if err == EACCES || err == EPERM {
                throw RPCError.eperm("Atomic RENAME_SWAP denied (errno=\(err))")
            }
            throw RPCError.internalError("Atomic RENAME_SWAP failed (errno=\(err))")
        }
        shouldUnlinkTemp = false

        let home = FileManager.default.homeDirectoryForCurrentUser
        var trashed: NSURL?
        do {
            try FileManager.default.trashItem(at: tempURL, resultingItemURL: &trashed)
        } catch {
            let nsErr = error as NSError
            if nsErr.code == NSFileWriteNoPermissionError || nsErr.code == NSFileReadNoPermissionError {
                throw RPCError.eperm("Permission denied moving displaced duplicate to Finder Trash: \(nsErr.localizedDescription)")
            }
            throw RPCError.internalError("Finder Trash move failed after APFS swap: \(nsErr.localizedDescription)")
        }
        guard let resultURL = trashed as URL?,
              resultURL.isFileURL,
              isValidTrashResult(resultURL, home: home) else {
            throw RPCError.toctou("Cannot verify resulting Finder Trash URL after APFS CoW swap")
        }

        var newSt = stat()
        guard lstat(targetPath, &newSt) == 0 else {
            throw RPCError.internalError("Failed to stat target after APFS CoW swap")
        }
        let newMtime = Int64(newSt.st_mtimespec.tv_sec) &* 1_000_000_000 &+ Int64(newSt.st_mtimespec.tv_nsec)
        return [
            "cloned": true,
            "source_path": sourcePath,
            "target_path": targetPath,
            "trash_path": resultURL.path,
            "source_inode": Int64(srcSt.st_ino),
            "target_inode": Int64(newSt.st_ino),
            "target_stat": [
                "dev": Int64(newSt.st_dev),
                "ino": Int64(newSt.st_ino),
                "mtime_ns": newMtime,
                "size_bytes": Int64(newSt.st_size),
                "link_count": Int(newSt.st_nlink),
            ],
        ]
    }

    public static func applyFileOp(params: [String: Any]) throws -> [String: Any] {
        guard let opDict = params["op"] as? [String: Any],
              let opKind = opDict["op"] as? String else {
            throw RPCError.invalidParams("Missing 'op' object with 'op' discriminator")
        }

        let srcPath: String
        if opKind == "write_tags" {
            guard let p = (opDict["path"] as? String) ?? (opDict["src"] as? String), !p.isEmpty else {
                throw RPCError.invalidParams("write_tags requires 'path'")
            }
            srcPath = p
        } else {
            guard let s = opDict["src"] as? String, !s.isEmpty else {
                throw RPCError.invalidParams("\(opKind) requires 'src'")
            }
            srcPath = s
        }

        let srcStat = try statIdentity(path: srcPath)
        if srcStat.isDataless {
            throw RPCError.dataless("Refusing mutation on SF_DATALESS placeholder: \(srcPath)")
        }
        if srcStat.isSymlink {
            throw RPCError.policyDenied("Refusing mutation on symlink: \(srcPath)")
        }
        if opKind != "quarantine_move" && srcStat.entryKind == "directory" {
            throw RPCError.policyDenied("Refusing W1 file op '\(opKind)' on directory: \(srcPath)")
        }

        let srcURLForGuard = URL(fileURLWithPath: srcPath)
        if containsHardBlockedPackageSegment(srcURLForGuard) {
            throw RPCError.policyDenied("Refusing mutation on protected macOS package/bundle: \(srcPath)")
        }
        let isPkgLeaf = srcURLForGuard.pathExtension.lowercased() == "pkg"
        if isPkgLeaf && opKind != "quarantine_move" {
            throw RPCError.policyDenied("Refusing W1 op '\(opKind)' on installer package (.pkg): \(srcPath)")
        }
        if srcStat.isPackageOrBundle && !(opKind == "quarantine_move" && isPkgLeaf) {
            throw RPCError.policyDenied("Refusing mutation on opaque macOS package/bundle: \(srcPath)")
        }

        if let expectedAnchor = params["expected_anchor"] as? [String: Any] {
            try verifyAnchor(actual: srcStat, expected: expectedAnchor)
        }

        switch opKind {
        case "write_tags":
            guard let tags = opDict["tags"] as? [String] else {
                throw RPCError.invalidParams("write_tags requires 'tags' string array")
            }
            let srcURL = URL(fileURLWithPath: srcPath)
            var coordErr: NSError?
            var tagErr: Error?
            let coordinator = NSFileCoordinator(filePresenter: nil)
            coordinator.coordinate(writingItemAt: srcURL, options: [], error: &coordErr) { coordURL in
                do {
                    try setFinderTags(url: coordURL, tags: tags)
                } catch {
                    tagErr = error
                }
            }
            if let err = coordErr {
                throw RPCError.internalError("NSFileCoordinator write_tags failed: \(err.localizedDescription)")
            }
            if let err = tagErr {
                throw RPCError.eperm("Failed to write Finder tags: \(err.localizedDescription)")
            }
            let postStat = try statIdentity(path: srcPath)
            return makeOpResult(ok: true, stat: postStat, errorCode: nil)

        case "rename", "move_rename", "tag_and_move_rename", "quarantine_move":
            let dstRaw: String?
            if opKind == "quarantine_move" {
                dstRaw = (opDict["quarantine_dst"] as? String)
                    ?? (opDict["quarantine_target_path"] as? String)
                    ?? (opDict["dst"] as? String)
            } else {
                dstRaw = opDict["dst"] as? String
            }
            guard let dstPath = dstRaw, !dstPath.isEmpty else {
                throw RPCError.invalidParams("\(opKind) requires destination path")
            }

            let srcURL = URL(fileURLWithPath: srcPath)
            let dstURL = URL(fileURLWithPath: dstPath)
            if containsHardBlockedPackageSegment(dstURL) {
                throw RPCError.policyDenied("Refusing destination inside protected macOS package/bundle: \(dstPath)")
            }

            if opKind == "rename" {
                let srcParentStd = srcURL.deletingLastPathComponent().standardizedFileURL
                let dstParentStd = dstURL.deletingLastPathComponent().standardizedFileURL
                if srcParentStd != dstParentStd {
                    throw RPCError.invalidParams(
                        "rename requires same parent directory: src=\(srcParentStd.path), dst=\(dstParentStd.path)"
                    )
                }
                if let rawTags = opDict["tags"], !(rawTags is NSNull), !(rawTags is [String]) {
                    throw RPCError.invalidParams("rename 'tags' must be a string array or null")
                }
            }
            if opKind == "tag_and_move_rename" && !(opDict["tags"] is [String]) {
                throw RPCError.invalidParams("tag_and_move_rename requires 'tags' string array")
            }

            let dstParentURL = dstURL.deletingLastPathComponent()

            if opKind != "rename" && !FileManager.default.fileExists(atPath: dstParentURL.path) {
                do {
                    try FileManager.default.createDirectory(at: dstParentURL, withIntermediateDirectories: true)
                } catch {
                    throw RPCError.eperm("Failed to create destination parent directory: \(error.localizedDescription)")
                }
            }

            let dstVolUUID = volumeUUID(forPath: dstParentURL.path, useParent: false)
            if dstVolUUID != srcStat.volumeUUID {
                throw RPCError.policyDenied("Cross-volume move refused: src=\(srcStat.volumeUUID), dst=\(dstVolUUID)")
            }

            // Overwrite & APFS case/NFC collision check
            var dstSt = stat()
            if lstat(dstPath, &dstSt) == 0 {
                let sameInode = (Int64(dstSt.st_ino) == srcStat.inode && dstSt.st_dev == srcStat.rawDev)
                let exactSamePath = (srcURL.standardizedFileURL.path == dstURL.standardizedFileURL.path)
                if !sameInode || exactSamePath {
                    throw RPCError.collision("Destination path already occupied: \(dstPath)")
                }
            }

            let preTags = srcStat.finderTags
            if opKind == "rename" {
                try coordinatedRenameExcl(srcURL: srcURL, dstURL: dstURL)
            } else {
                try coordinatedMove(srcURL: srcURL, dstURL: dstURL)
            }

            if let xattrVal = opDict["dahri_id_xattr"] as? String, !xattrVal.isEmpty {
                do {
                    try writeXattr(path: dstPath, name: dahriXattrName, value: xattrVal)
                } catch {
                    stderrLog("warning: failed to write \(dahriXattrName) on \(dstPath): \(error)")
                }
            }

            if opKind == "rename" {
                if let tags = opDict["tags"] as? [String] {
                    do {
                        try setFinderTags(url: dstURL, tags: tags)
                    } catch {
                        stderrLog("error: tag write failed after rename (\(dstPath)); attempting compensating rollback: \(error)")
                        do {
                            try coordinatedRenameExcl(srcURL: dstURL, dstURL: srcURL)
                            try? setFinderTags(url: srcURL, tags: preTags)
                            let rolledStat = try statIdentity(path: srcPath)
                            return makeOpResult(ok: false, stat: rolledStat, errorCode: "E_TAG_WRITE_ROLLED_BACK")
                        } catch {
                            stderrLog("error: compensating rollback failed: \(error)")
                            let stuckStat = try statIdentity(path: dstPath)
                            return makeOpResult(ok: false, stat: stuckStat, errorCode: "E_TAG_WRITE_ROLLBACK_FAILED")
                        }
                    }
                }
            } else if opKind == "tag_and_move_rename" {
                guard let tags = opDict["tags"] as? [String] else {
                    // Rollback since params were invalid after move
                    try? coordinatedMove(srcURL: dstURL, dstURL: srcURL)
                    throw RPCError.invalidParams("tag_and_move_rename requires 'tags' string array")
                }
                do {
                    try setFinderTags(url: dstURL, tags: tags)
                } catch {
                    stderrLog("error: tag write failed after move (\(dstPath)); attempting compensating rollback: \(error)")
                    do {
                        try coordinatedMove(srcURL: dstURL, dstURL: srcURL)
                        try? setFinderTags(url: srcURL, tags: preTags)
                        let rolledStat = try statIdentity(path: srcPath)
                        return makeOpResult(ok: false, stat: rolledStat, errorCode: "E_TAG_WRITE_ROLLED_BACK")
                    } catch {
                        stderrLog("error: compensating rollback failed: \(error)")
                        let stuckStat = try statIdentity(path: dstPath)
                        return makeOpResult(ok: false, stat: stuckStat, errorCode: "E_TAG_WRITE_ROLLBACK_FAILED")
                    }
                }
            }

            let postStat = try statIdentity(path: dstPath)
            return makeOpResult(ok: true, stat: postStat, errorCode: nil)

        default:
            throw RPCError.invalidParams("Unsupported FileOp '\(opKind)'")
        }
    }
}
