"""One explicit, sandboxed command per verified tool store."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from dahri_core.errors import PolicyDeniedError
from dahri_core.maintenance.clean_now import CleanNowRun, _folder, _free, _protected
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.policy.seatbelt import SANDBOX_EXEC, run_subprocess_killpg
from dahri_core.ports.platform import SF_DATALESS
from dahri_core.steward.agent_paths import overlaps_agent_data
from dahri_core.steward.contracts import _verify_ancestors_safe, resolve_verified_binary

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState
    from dahri_core.maintenance.handle_guard import HandleProbeResult

Tool = Literal["npm", "go", "uv", "pnpm"]
ROOTS: dict[Tool, str] = {
    "npm": ".npm/_cacache",
    "go": "Library/Caches/go-build",
    "uv": ".cache/uv",
    "pnpm": "Library/pnpm/store/v11",
}
VERSIONS = {
    "npm": r"1[01]\.",
    "go": r"go version go1\.2[0-9]\.",
    "uv": r"uv 0\.(?:[89]|1[0-3])\.",
    "pnpm": r"12\.",
}
# The version check has no write permission to the store. Both commands run offline.
PROFILE = """(version 1)(allow default)(deny network*)(deny file-write*)
(allow file-write* (literal "/dev/null") (subpath (param "WORK")) (subpath (param "CACHE")) (subpath (param "LOCK")))"""


class ToolStore(BaseModel):
    tool: Tool
    token: str
    bytes: int


class ToolPreview(BaseModel):
    items: list[ToolStore]
    partial: bool


class ToolResult(BaseModel):
    tool: Tool
    outcome: Literal["completed", "skipped", "unknown"]
    free_delta_bytes: int | None = None


def _binaries(tool: Tool) -> tuple[Path, ...]:
    if tool in ("pnpm", "uv"):
        return (resolve_verified_binary(tool),)
    if tool == "go":
        for name in ("/usr/local/go/bin/go", "/opt/homebrew/bin/go", "/usr/local/bin/go"):
            path = Path(name)
            if path.is_file():
                real = path.resolve(strict=True)
                if str(real) == "/usr/local/go/bin/go" or re.fullmatch(
                    r"/(?:opt/homebrew|usr/local)/Cellar/go/[^/]+/(?:libexec/)?bin/go", str(real)
                ):
                    return (real,)
    else:
        # Use the npm CLI bundled with its own Node. Never resolve PATH or a project shim.
        nvm = Path.home() / ".nvm/versions/node"
        if nvm.is_dir() and nvm.resolve() == nvm:
            for prefix in sorted(nvm.iterdir(), reverse=True):
                if re.fullmatch(r"v\d+\.\d+\.\d+", prefix.name):
                    node = prefix / "bin/node"
                    cli = prefix / "lib/node_modules/npm/bin/npm-cli.js"
                    if node.is_file() and cli.is_file():
                        return (node, cli)
        for prefix in (Path("/opt/homebrew"), Path("/usr/local")):
            node = prefix / "bin/node"
            cli = prefix / "lib/node_modules/npm/bin/npm-cli.js"
            if node.is_file() and cli.is_file():
                real = node.resolve(strict=True)
                if real == node or re.fullmatch(
                    r"/(?:opt/homebrew|usr/local)/Cellar/node/[^/]+/bin/node", str(real)
                ):
                    return (real, cli)
    raise FileNotFoundError


def _command(tool: Tool, binaries: tuple[Path, ...], root: Path, *, check: bool) -> str:
    with TemporaryDirectory(prefix="dahri-tool-") as tmp:
        work = str(Path(tmp).resolve())
        env = {
            "HOME": work,
            "TMPDIR": work,
            "PATH": "/usr/bin:/bin",
            "CI": "1",
            "GOTOOLCHAIN": "local",
            "GOENV": "off",
            "GOPROXY": "off",
            "npm_config_userconfig": os.devnull,
            "npm_config_globalconfig": work + "/global",
            "npm_config_logs_dir": work,
            "npm_config_update_notifier": "false",
            "npm_config_ignore_scripts": "true",
            "npm_config_offline": "true",
        }
        if tool == "go" and not check:
            env["GOCACHE"] = str(root)
        args = {
            "go": ["clean", "-cache"],
            "npm": ["cache", "clean", "--force", "--cache", str(root.parent)],
            "uv": ["cache", "prune", "--offline", "--no-config", "--cache-dir", str(root)],
            "pnpm": ["--store-dir", str(root.parent), "store", "prune"],
        }
        # pnpm 12 coordinates its store through a uid-specific OS lock directory.
        lock = work
        if tool == "pnpm" and not check:
            directory = Path(f"/private/tmp/pnpm-store-operation-locks-{os.getuid()}")
            if directory.exists() or directory.is_symlink():
                info = directory.lstat()
                if (
                    not stat.S_ISDIR(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                ):
                    raise ValueError
            lock = str(directory)
        argv = [
            SANDBOX_EXEC,
            "-D",
            "LOCK=" + lock,
            "-D",
            "WORK=" + work,
            "-D",
            "CACHE=" + (work if check else str(root)),
            "-p",
            PROFILE,
            *map(str, binaries),
        ]
        argv.extend(["version" if tool == "go" else "--version"] if check else args[tool])
        code, out, _, timeout = run_subprocess_killpg(
            argv, env=env, cwd=work, timeout_s=4 if check else 120, max_output_bytes=8192
        )
        if code or timeout:
            raise OSError
        return out.strip()


def _idle(probe: HandleProbeResult, tool: Tool, root: Path) -> bool:
    running = {
        "go": ("go", "gopls", "compile"),
        "uv": ("uv", "uvx"),
        "pnpm": ("pnpm", "pnpx"),
        "npm": ("npm", "npx"),
    }
    return (
        probe.state == "direct"
        and probe.complete
        and not any(cmd.split(" ", 1)[0] in running[tool] for cmd in probe.running_commands)
        and not any(p == str(root) or p.startswith(str(root) + "/") for p in probe.open_paths)
    )


def _raise(error: OSError) -> None:
    raise error


def _snapshot(
    state: DahriAppState, tool: Tool, root: Path, *, executing: bool = False
) -> tuple[str, int, tuple[Path, ...]]:
    markers = state.config.sacred_fences.workspace_marker_files
    if (
        overlaps_agent_data(root)
        or _protected(state, root)
        or state.config.data_dir.is_relative_to(root)
    ):
        raise ValueError
    digest = hashlib.sha256()
    binaries = _binaries(tool)

    observed = []

    def identity(name: str, info: os.stat_result) -> tuple[str, int, int, int, int, int]:
        return (
            name,
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_ctime_ns,
            info.st_mtime_ns,
        )

    def add(name: str, info: os.stat_result) -> None:
        record = identity(name, info)
        digest.update(os.fsencode(repr(record)))
        if executing:
            observed.append(record)

    for binary in binaries:
        _verify_ancestors_safe(binary)
        info = binary.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid not in (0, os.getuid())
            or info.st_mode & 2
        ):
            raise ValueError
        add(str(binary), info)
    version = _command(tool, binaries, root, check=True)
    if not re.match(VERSIONS[tool], version):
        raise ValueError
    digest.update(version.encode())
    total = count = 0
    deadline = time.monotonic() + 5
    with _folder(root, markers) as fd:
        device = os.fstat(fd).st_dev
        add(str(root), os.fstat(fd))
        # fwalk does not follow links. Refuse incomplete walks, including unreadable subtrees.
        for rel, dirs, files, here in os.fwalk(".", dir_fd=fd, onerror=_raise):
            dirs.sort()
            if rel == ".":
                names = set(dirs + files)
                if tool == "npm" and (
                    "content-v2" not in dirs
                    or names - {"content-v2", "index-v5", "tmp", "_lastverified"}
                ):
                    raise ValueError
                if tool == "uv" and "CACHEDIR.TAG" not in files:
                    raise ValueError
                if tool == "pnpm" and "index.db" not in files:
                    raise ValueError
                if tool == "go" and not any(re.fullmatch("[a-f0-9]{2}", d) for d in dirs):
                    raise ValueError
            for name in dirs + sorted(files):
                count += 1
                if count > 150000 or time.monotonic() > deadline or rel.count("/") > 64:
                    raise TimeoutError
                path = root / rel / name
                info = os.stat(name, dir_fd=here, follow_symlinks=False)
                if (
                    info.st_uid != os.getuid()
                    or info.st_dev != device
                    or (
                        info.st_mode & 2
                        and not stat.S_ISLNK(info.st_mode)
                        and not (
                            tool == "uv"
                            and name == ".lock"
                            and rel == "."
                            and stat.S_ISREG(info.st_mode)
                            and info.st_size == 0
                            and info.st_nlink == 1
                        )
                    )
                    or getattr(info, "st_flags", 0) & SF_DATALESS
                ):
                    raise ValueError
                # uv writes an empty .git file to prevent repository discovery in sdists.
                sentinel = (
                    tool == "uv"
                    and name == ".git"
                    and re.fullmatch(r"./sdists-v\d+", rel)
                    and info.st_size == 0
                )
                fences = state.config.sacred_fences
                if sentinel and "blocked_path_segments" not in fences.model_fields_set:
                    segments = tuple(s for s in fences.blocked_path_segments if s != ".git")
                    fences = fences.model_copy(update={"blocked_path_segments": segments})
                if _protected(state, path, fences=fences) or name in markers:
                    raise ValueError
                if stat.S_ISREG(info.st_mode):
                    if (
                        tool == "go"
                        and name not in ("README", "trim.txt")
                        and not re.fullmatch("[0-9a-f]{64}-[ad]", name)
                    ):
                        raise ValueError
                    if (
                        tool == "npm"
                        and name != "_lastverified"
                        and not re.fullmatch("[0-9a-f]{60,124}", name)
                    ):
                        raise ValueError
                    total += info.st_size
                elif (
                    tool == "uv"
                    and stat.S_ISLNK(info.st_mode)
                    and not os.path.isabs(target := os.readlink(name, dir_fd=here))
                    and Path(os.path.normpath(path.parent / target)).is_relative_to(
                        root / "archive-v0"
                    )
                ):
                    # uv's wheel index points at archives in this same bounded store.
                    # Hash the link itself. Never descend through it.
                    digest.update(os.fsencode(target))
                elif not stat.S_ISDIR(info.st_mode):
                    raise ValueError
                add(str(path), info)
    if executing:
        # The probe can take seconds. Verify members again, then their containing
        # directories (mtime/ctime cover arrivals and removals) and the executables.
        if not _idle(state.handle_guard.probe(force=True), tool, root):
            raise ValueError
        with _folder(root, markers):
            deadline = time.monotonic() + 3
            for record in reversed(observed):
                name = record[0]
                if time.monotonic() >= deadline or identity(name, os.lstat(name)) != record:
                    raise ValueError
    return digest.hexdigest(), total, binaries


def preview(state: DahriAppState) -> ToolPreview:
    items = []
    partial = False
    probe = state.handle_guard.probe(force=True)
    for tool, folder in ROOTS.items():
        root = Path.home() / folder
        try:
            with _folder(root, state.config.sacred_fences.workspace_marker_files):
                pass
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            partial = True
            continue
        if not _idle(probe, tool, root):
            partial = True
            continue
        try:
            fingerprint, size, _ = _snapshot(state, tool, root)
        except (OSError, ValueError, PolicyDeniedError):
            partial = True
            continue
        if size:
            plan, grant = state.maintenance_plans.create_plan(
                domain="clean",
                scan_status="complete",
                target_paths=[fingerprint],
                payload={"tool_v1": tool, "fingerprint": fingerprint},
                total_bytes=size,
            )
            items.append(ToolStore(tool=tool, token=f"{plan}.{grant.token}", bytes=size))
    return ToolPreview(items=items, partial=partial)


def run(state: DahriAppState, request: CleanNowRun) -> ToolResult:
    plan, _, secret = request.token.partition(".")
    payload = state.maintenance_plans.claim_approval_token(
        plan_id=plan, domain="clean", approval_token=secret
    )["payload"]
    tool = payload.get("tool_v1")
    if tool not in ROOTS:
        raise PolicyDeniedError("도구 캐시를 다시 점검해 주세요.")
    root = Path.home() / ROOTS[tool]
    result = ToolResult(tool=tool, outcome="skipped")
    try:
        fingerprint, _, binaries = _snapshot(state, tool, root, executing=True)
        if fingerprint == payload["fingerprint"]:
            before = _free()
            result.outcome = "unknown"
            _command(tool, binaries, root, check=False)
            result.outcome = "completed"
            after = _free()
            if before is not None and after is not None:
                result.free_delta_bytes = after - before
    except (OSError, ValueError, PolicyDeniedError):
        pass
    state.maintenance_plans.record_audit_entry(
        plan_id=plan,
        domain="clean",
        action_id="tool_cache",
        target_path=f"{tool} 캐시 정리",
        outcome={"completed": "applied", "skipped": "skipped", "unknown": "failed"}[result.outcome],
        detail=result.model_dump(),
    )
    publish_maintenance_ledger_committed(state, domain="clean", plan_id=plan)
    return result
