"""Adapter for Port P1: MacOSPlatformAdapter over Swift 6 DahriHelperCLI JSON-RPC 2.0 NDJSON stdio."""

from __future__ import annotations

import asyncio
import atexit
import base64
import contextlib
import json
import os
import select
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dahri_core.config import DahriConfig
from dahri_core.errors import (
    SUBCODE_PATH_COLLISION,
    InternalDahriError,
    MacOSTccDeniedError,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.policy.seatbelt import build_file_mole_env, build_file_mole_sandbox_cmd
from dahri_core.schemas import (
    ApfsStorageMetrics,
    FileAnchorStat,
    FileOp,
    FsWatchEvent,
    HostThermalMemoryState,
    OcrExtraction,
    OpResult,
    PathTreeScanResult,
    PdfTextResult,
)

if TYPE_CHECKING:
    from dahri_core.maintenance.schemas import StatIdentity

DEFAULT_TIMEOUTS: dict[str, float] = {
    "hello": 2.0,
    "stat_identity": 2.0,
    "apply_file_op": 5.0,
    "trash_installer": 5.0,
    "trash_path": 10.0,
    "swap_app_bundle": 15.0,
    "clone_file_cow_to_trash": 30.0,
    "run_native_ocr": 10.0,
    "extract_pdf_text": 5.0,
    "render_pdf_page": 10.0,
    "probe_apfs_space": 15.0,
    "scan_path_tree": 15.0,
    "read_host_governor": 2.0,
}

_STDERR_TAIL_MAX_BYTES = 8192


class _StderrTailDrainer:
    """Drain a subprocess stderr pipe on a daemon thread, keeping a bounded 8 KiB tail."""

    def __init__(self, stream: Any, max_bytes: int = _STDERR_TAIL_MAX_BYTES) -> None:
        self._max_bytes = max_bytes
        self._lock = threading.Lock()
        self._tail = bytearray()
        self._thread = threading.Thread(
            target=self._run,
            args=(stream,),
            name="dahri-helper-stderr-drain",
            daemon=True,
        )
        self._thread.start()

    def _run(self, stream: Any) -> None:
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                with self._lock:
                    self._tail.extend(chunk)
                    if len(self._tail) > self._max_bytes:
                        del self._tail[: len(self._tail) - self._max_bytes]
        except (OSError, ValueError):
            pass

    def tail_text(self) -> str:
        with self._lock:
            return self._tail.decode("utf-8", errors="replace").strip()


async def _drain_async_stderr(stream: asyncio.StreamReader | None, max_bytes: int = _STDERR_TAIL_MAX_BYTES) -> bytearray:
    tail = bytearray()
    if stream is None:
        return tail
    try:
        while True:
            chunk = await stream.read(4096)
            if not chunk:
                break
            tail.extend(chunk)
            if len(tail) > max_bytes:
                del tail[: len(tail) - max_bytes]
    except (OSError, asyncio.CancelledError):
        pass
    return tail


def find_helper_binary(explicit: Path | str | None = None) -> Path:
    """Resolve compiled Swift 6 DahriHelperCLI binary path."""
    if explicit is not None:
        p = Path(explicit).expanduser().resolve()
        if p.is_file() and os.access(p, os.X_OK):
            return p
        raise InternalDahriError(f"Configured DahriHelperCLI not executable: {p}")

    env_bin = os.environ.get("DAHRI_HELPER_BIN")
    if env_bin:
        p = Path(env_bin).expanduser().resolve()
        if p.is_file() and os.access(p, os.X_OK):
            return p

    repo_root = Path(__file__).resolve().parents[5]
    candidates = [
        repo_root / "dist" / "Dahri.app" / "Contents" / "Helpers" / "DahriHelperCLI",
        repo_root / "packages" / "dahri-mac-helper" / ".build" / "release" / "DahriHelperCLI",
        repo_root / "packages" / "dahri-mac-helper" / ".build" / "debug" / "DahriHelperCLI",
        Path.home() / "Applications" / "Dahri.app" / "Contents" / "Helpers" / "DahriHelperCLI",
        Path("/Applications/Dahri.app/Contents/Helpers/DahriHelperCLI"),
        Path.home() / ".dahri" / "bin" / "DahriHelperCLI",
    ]
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand

    on_path = shutil.which("DahriHelperCLI")
    if on_path:
        return Path(on_path)

    raise InternalDahriError(
        "DahriHelperCLI binary not found. Build it via `swift build -c release --package-path packages/dahri-mac-helper`."
    )


def _translate_rpc_error(err_obj: dict[str, Any], method: str) -> Exception:
    code = int(err_obj.get("code", -32603))
    msg = str(err_obj.get("message", f"RPC error in {method}"))
    data = err_obj.get("data")
    error_code = str(data.get("error_code", "")) if isinstance(data, dict) else ""

    if code == -32001:
        return MacOSTccDeniedError(msg, details={"rpc_method": method, "error_code": error_code})
    if code == -32002:
        return PolicyDeniedError(
            msg,
            details={"rpc_method": method, "subcode": SUBCODE_PATH_COLLISION},
        )
    if code == -32003:
        return PolicyDeniedError(
            msg,
            details={"rpc_method": method, "subcode": "E_DATALESS"},
        )
    if code == -32004:
        return ToctouAnchorDriftError(msg, details={"rpc_method": method})
    if code == -32005:
        return PolicyDeniedError(msg, details={"rpc_method": method, "error_code": error_code})
    if code == -32602:
        return ValidationDahriError(msg, details={"rpc_method": method})
    return InternalDahriError(f"DahriHelperCLI {method} failed ({code}): {msg}")


_READ_CHUNK_BYTES = 65536


def _readline_with_timeout(
    proc: subprocess.Popen[bytes],
    timeout_s: float,
    rx_buf: bytearray | None = None,
) -> bytes:
    """Read one newline-terminated NDJSON line from binary stdout using chunked buffered reads."""
    buf = rx_buf if rx_buf is not None else bytearray()
    nl_idx = buf.find(b"\n")
    if nl_idx != -1:
        line = bytes(buf[: nl_idx + 1])
        del buf[: nl_idx + 1]
        return line

    stdout = proc.stdout
    if stdout is None:
        raise InternalDahriError("DahriHelperCLI stdout pipe unavailable")
    fd = stdout.fileno()
    deadline = time.monotonic() + timeout_s
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"DahriHelperCLI timed out after {timeout_s}s waiting for response")
        ready, _, _ = select.select([fd], [], [], min(remaining, 0.25))
        if not ready:
            if proc.poll() is not None:
                break
            continue
        chunk = os.read(fd, _READ_CHUNK_BYTES)
        if not chunk:
            break
        search_start = len(buf)
        buf.extend(chunk)
        nl_idx = buf.find(b"\n", search_start)
        if nl_idx != -1:
            line = bytes(buf[: nl_idx + 1])
            del buf[: nl_idx + 1]
            return line
    tail = bytes(buf)
    buf.clear()
    return tail


class MacOSPlatformAdapter:
    """Production macOS implementation of P1 PlatformAdapter backed by Swift 6 DahriHelperCLI."""

    def __init__(
        self,
        *,
        config: DahriConfig | None = None,
        helper_bin: Path | str | None = None,
        sandbox_extract: bool = True,
        max_respawns: int = 3,
    ) -> None:
        self.config = config or DahriConfig.from_data_dir()
        self.helper_bin = find_helper_binary(helper_bin)
        self.sandbox_extract = sandbox_extract
        self.max_respawns = max_respawns

        self._lock = threading.Lock()
        self._mutator_proc: subprocess.Popen[bytes] | None = None
        self._mutator_rx_buf = bytearray()
        self._mutator_stderr: _StderrTailDrainer | None = None
        self._next_id = 1
        self._ever_spawned = False
        self._respawn_count = 0
        atexit.register(self.close)

    @property
    def mutator_pid(self) -> int | None:
        proc = self._mutator_proc
        if proc is not None and proc.poll() is None:
            return proc.pid
        return None

    @property
    def respawn_count(self) -> int:
        return self._respawn_count

    def close(self) -> None:
        with self._lock:
            self._terminate_mutator_locked()

    def __enter__(self) -> MacOSPlatformAdapter:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _terminate_mutator_locked(self) -> None:
        proc = self._mutator_proc
        self._mutator_proc = None
        self._mutator_rx_buf.clear()
        self._mutator_stderr = None
        if proc is None:
            return
        try:
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)

    def _next_req_id_locked(self) -> int:
        rid = self._next_id
        self._next_id += 1
        return rid

    def _ensure_mutator_locked(self) -> subprocess.Popen[bytes]:
        if self._mutator_proc is not None and self._mutator_proc.poll() is None:
            return self._mutator_proc

        was_previously_spawned = self._ever_spawned
        self._terminate_mutator_locked()
        proc = subprocess.Popen(
            [str(self.helper_bin), "--mode", "mutator"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        self._mutator_proc = proc
        if proc.stderr is not None:
            self._mutator_stderr = _StderrTailDrainer(proc.stderr)
        self._ever_spawned = True
        if was_previously_spawned:
            self._respawn_count += 1

        # Verify ipc_version handshake immediately
        hello_res = self._send_rpc_on_proc_locked(
            proc, "hello", {"ipc_version": 1}, timeout_s=DEFAULT_TIMEOUTS["hello"]
        )
        if hello_res.get("ipc_version") != 1:
            self._terminate_mutator_locked()
            raise InternalDahriError(f"Unsupported DahriHelperCLI ipc_version: {hello_res}")
        return proc

    def _send_rpc_on_proc_locked(
        self,
        proc: subprocess.Popen[bytes],
        method: str,
        params: dict[str, Any],
        *,
        timeout_s: float,
    ) -> dict[str, Any]:
        req_id = self._next_req_id_locked()
        payload = (
            json.dumps(
                {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
                ensure_ascii=False,
            )
            + "\n"
        ).encode("utf-8")

        if proc.stdin is None:
            raise InternalDahriError("DahriHelperCLI stdin unavailable")
        proc.stdin.write(payload)
        proc.stdin.flush()

        raw_line = _readline_with_timeout(proc, timeout_s, self._mutator_rx_buf)
        if not raw_line:
            raise BrokenPipeError(f"DahriHelperCLI EOF during {method}")
        resp = json.loads(raw_line.decode("utf-8"))
        if not isinstance(resp, dict):
            raise InternalDahriError(f"Malformed JSON-RPC response from DahriHelperCLI: {resp!r}")
        if resp.get("id") != req_id:
            raise InternalDahriError(
                f"Mismatched JSON-RPC id from DahriHelperCLI {method}: expected {req_id!r}, got {resp.get('id')!r}"
            )
        if "error" in resp and resp["error"] is not None:
            raise _translate_rpc_error(resp["error"], method)
        result = resp.get("result")
        if not isinstance(result, dict):
            raise InternalDahriError(f"Missing result object from DahriHelperCLI {method}")
        return result

    def _call_mutator(
        self,
        method: str,
        params: dict[str, Any],
        *,
        retry_on_crash: bool = True,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        effective_timeout = timeout_s if timeout_s is not None else DEFAULT_TIMEOUTS.get(method, 5.0)
        with self._lock:
            attempts = (self.max_respawns + 1) if retry_on_crash else 1
            last_exc: Exception | None = None
            for attempt in range(attempts):
                try:
                    proc = self._ensure_mutator_locked()
                    return self._send_rpc_on_proc_locked(
                        proc, method, params, timeout_s=effective_timeout
                    )
                except (BrokenPipeError, OSError, TimeoutError) as exc:
                    last_exc = exc
                    self._terminate_mutator_locked()
                    if not retry_on_crash or attempt >= attempts - 1:
                        break
                    time.sleep(0.05 * (3**attempt))
            raise InternalDahriError(
                f"DahriHelperCLI {method} failed after {attempts} attempt(s): {last_exc}"
            )

    def _call_extract_sandboxed(
        self,
        method: str,
        params: dict[str, Any],
        *,
        target_path: Path,
    ) -> dict[str, Any]:
        """Run DahriHelperCLI --mode extract inside Process 3 (file-mole-worker.sbpl)."""
        timeout_s = DEFAULT_TIMEOUTS.get(method, 10.0)
        self.config.ensure_data_dirs()

        req_payload = (
            json.dumps(
                {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                ensure_ascii=False,
            )
            + "\n"
        )

        with tempfile.TemporaryDirectory(dir=self.config.tmp_dir, prefix="worker-ext-") as tmp:
            worker_tmp_dir = Path(tmp)
            argv = [str(self.helper_bin), "--mode", "extract"]
            if self.sandbox_extract:
                cmd = build_file_mole_sandbox_cmd(
                    argv,
                    config=self.config,
                    read_roots=[target_path.expanduser().resolve().parent],
                    worker_tmp_dir=worker_tmp_dir,
                )
                env = build_file_mole_env(worker_tmp_dir)
                cwd = str(worker_tmp_dir)
            else:
                cmd = argv
                env = dict(os.environ)
                cwd = str(worker_tmp_dir)

            try:
                completed = subprocess.run(
                    cmd,
                    input=req_payload,
                    capture_output=True,
                    text=True,
                    env=env,
                    cwd=cwd,
                    timeout=timeout_s,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise InternalDahriError(
                    f"Sandboxed DahriHelperCLI {method} timed out after {timeout_s}s"
                ) from exc

        stdout_lines = [ln.strip() for ln in completed.stdout.splitlines() if ln.strip()]
        if not stdout_lines:
            raise InternalDahriError(
                f"Sandboxed DahriHelperCLI {method} produced no output "
                f"(rc={completed.returncode}): {completed.stderr.strip()}"
            )
        resp = json.loads(stdout_lines[0])
        if not isinstance(resp, dict):
            raise InternalDahriError(f"Invalid extract JSON response: {resp!r}")
        if resp.get("id") != 1:
            raise InternalDahriError(
                f"Mismatched JSON-RPC id from extract {method}: expected 1, got {resp.get('id')!r}"
            )
        if "error" in resp and resp["error"] is not None:
            raise _translate_rpc_error(resp["error"], method)
        result = resp.get("result")
        if not isinstance(result, dict):
            raise InternalDahriError(f"Missing result object from extract {method}")
        return result

    # --- Port P1 ---

    async def watch_roots(
        self,
        roots: list[Path],
        *,
        apps_roots: Sequence[Path] = (),
        trash_roots: Sequence[Path] = (),
    ) -> AsyncIterator[FsWatchEvent]:
        if not roots and not apps_roots and not trash_roots:
            return
        cmd_args = [str(self.helper_bin), "--mode", "watch"]
        for root in roots:
            cmd_args.extend(["--root", os.path.realpath(str(Path(root).expanduser()))])
        for root in apps_roots:
            cmd_args.extend(["--apps-root", os.path.realpath(str(Path(root).expanduser()))])
        for root in trash_roots:
            cmd_args.extend(["--trash-root", os.path.realpath(str(Path(root).expanduser()))])
        proc = await asyncio.create_subprocess_exec(
            *cmd_args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stderr_task = asyncio.create_task(_drain_async_stderr(proc.stderr))
        try:
            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                payload = json.loads(line)
                if isinstance(payload, dict) and payload.get("method") == "fs_event":
                    params = payload.get("params")
                    if isinstance(params, dict):
                        yield FsWatchEvent.model_validate(params)
        finally:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()
            stderr_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await stderr_task

    def stat_identity(self, path: Path) -> FileAnchorStat:
        res = self._call_mutator(
            "stat_identity",
            {"path": str(Path(path).expanduser())},
            retry_on_crash=True,
        )
        return FileAnchorStat.model_validate(res)

    def apply_file_op(self, op: FileOp, *, expected_anchor: FileAnchorStat) -> OpResult:
        res = self._call_mutator(
            "apply_file_op",
            {
                "op": op.model_dump(mode="json"),
                "expected_anchor": expected_anchor.model_dump(mode="json"),
            },
            retry_on_crash=False,
        )
        return OpResult.model_validate(res)

    def trash_installer(self, path: Path, *, expected: os.stat_result) -> Path:
        if path.parent != Path.home() / "Downloads" or path.parent not in self.config.w3_diagnostic_roots:
            raise PolicyDeniedError("허용한 다운로드 폴더의 설치 파일만 옮길 수 있어요.")
        result = self._call_mutator(
            "trash_installer",
            {
                "path": str(path),
                "device": expected.st_dev,
                "inode": expected.st_ino,
                "size_bytes": expected.st_size,
                "mtime_ns": expected.st_mtime_ns,
                "ctime_ns": expected.st_ctime_ns,
            },
            retry_on_crash=False,
        )
        return Path(result["trash_path"])

    def trash_path(
        self,
        path: Path,
        *,
        expected_dev: int,
        expected_ino: int,
        expected_mtime_ns: int,
        allow_directories: bool = False,
        allow_bundles: bool = False,
    ) -> Path:
        result = self._call_mutator(
            "trash_path",
            {
                "path": str(Path(path).expanduser()),
                "expected_dev": int(expected_dev),
                "expected_ino": int(expected_ino),
                "expected_mtime_ns": int(expected_mtime_ns),
                "allow_directories": bool(allow_directories),
                "allow_bundles": bool(allow_bundles),
            },
            retry_on_crash=False,
        )
        return Path(result["trash_path"])

    def swap_app_bundle(
        self,
        staged_app: Path,
        target_app: Path,
        *,
        expected_dev: int,
        expected_ino: int,
        expected_mtime_ns: int,
    ) -> dict[str, Any]:
        return self._call_mutator(
            "swap_app_bundle",
            {
                "staged_app": str(Path(staged_app).expanduser()),
                "target_app": str(Path(target_app).expanduser()),
                "expected_dev": int(expected_dev),
                "expected_ino": int(expected_ino),
                "expected_mtime_ns": int(expected_mtime_ns),
            },
            retry_on_crash=False,
        )

    def clone_file_cow_to_trash(
        self,
        source_path: Path,
        target_path: Path,
        *,
        expected_source: StatIdentity,
        expected_target: StatIdentity,
    ) -> dict[str, Any]:
        return self._call_mutator(
            "clone_file_cow_to_trash",
            {
                "source_path": str(Path(source_path).expanduser()),
                "target_path": str(Path(target_path).expanduser()),
                "expected_source": expected_source.model_dump(mode="json"),
                "expected_target": expected_target.model_dump(mode="json"),
            },
            retry_on_crash=False,
        )

    def probe_system_status(self) -> dict[str, Any]:
        """Run one-shot `--mode system-status` helper outside `self._lock` with safe fallback."""
        try:
            helper_bin = self.helper_bin
            proc = subprocess.run(
                [str(helper_bin), "--mode", "system-status"],
                capture_output=True,
                text=True,
                timeout=8.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout.strip().splitlines()[-1])
                if isinstance(parsed, dict):
                    return parsed
        except Exception:
            pass

        # Safe fallback using host_governor + statvfs without blocking
        from datetime import UTC, datetime

        gov = HostThermalMemoryState(
            ram_total_bytes=16 * 1024**3,
            ram_used_bytes=8 * 1024**3,
            memory_pressure="normal",
            thermal_state="nominal",
        )
        with contextlib.suppress(Exception):
            gov = self.probe_host_governor()
        disk_total = 0
        disk_free = 0
        try:
            vfs = os.statvfs("/")
            disk_total = int(vfs.f_blocks) * int(vfs.f_frsize)
            disk_free = int(vfs.f_bavail) * int(vfs.f_frsize)
        except OSError:
            pass
        return {
            "cpu_percent": 0.0,
            "cpu_per_core": [],
            "p_core_count": 0,
            "e_core_count": 0,
            "memory_total_bytes": gov.ram_total_bytes,
            "memory_used_bytes": gov.ram_used_bytes,
            "memory_wired_bytes": 0,
            "memory_compressed_bytes": 0,
            "swap_used_bytes": 0,
            "memory_pressure": gov.memory_pressure,
            "thermal_state": gov.thermal_state,
            "disk_total_bytes": disk_total,
            "disk_free_bytes": disk_free,
            "disk_purgeable_bytes": 0,
            "local_snapshot_count": 0,
            "oldest_snapshot_age_hours": None,
            "battery_percent": None,
            "battery_charging": None,
            "power_source": "unknown",
            "trash_approx_bytes": 0,
            "trash_approx_complete": False,
            "zombie_count": 0,
            "zombie_parents": [],
            "zombie_parents_complete": False,
            "top_cpu_processes": [],
            "top_memory_processes": [],
            "top_memory_groups": [],
            "os_daemon_flags": [],
            "dangling_launch_agents": [],
            "launch_agents_complete": False,
            "source": "fallback",
            "captured_at": datetime.now(UTC).isoformat(),
        }

    def run_native_ocr(
        self,
        image_path: Path,
        *,
        languages: tuple[str, ...] = ("ko-KR", "en-US"),
    ) -> OcrExtraction:
        resolved = Path(image_path).expanduser().resolve()
        res = self._call_extract_sandboxed(
            "run_native_ocr",
            {"image_path": str(resolved), "languages": list(languages)},
            target_path=resolved,
        )
        return OcrExtraction.model_validate(res)

    def extract_pdf_text(
        self,
        pdf_path: Path,
        *,
        max_pages: int = 10,
    ) -> PdfTextResult:
        resolved = Path(pdf_path).expanduser().resolve()
        res = self._call_extract_sandboxed(
            "extract_pdf_text",
            {"pdf_path": str(resolved), "max_pages": int(max_pages)},
            target_path=resolved,
        )
        return PdfTextResult.model_validate(res)

    def render_pdf_page(self, pdf_path: Path) -> tuple[str, bytes]:
        resolved = pdf_path.expanduser().resolve()
        try:
            result = self._call_extract_sandboxed(
                "render_pdf_page", {"pdf_path": str(resolved)}, target_path=resolved
            )
            text = result["text"]
            jpeg = base64.b64decode(result["jpeg"], validate=True)
            if not isinstance(text, str) or not jpeg.startswith(b"\xff\xd8"):
                raise ValueError("Malformed PDF preview")
            return text, jpeg
        except (InternalDahriError, KeyError, ValueError, TypeError) as exc:
            raise ValidationDahriError("PDF 첫 장을 읽을 수 없어요.", param="path") from exc

    def probe_storage_metrics(
        self,
        volume_path: Path = Path("/"),
        candidate_paths: Sequence[Path] = (),
    ) -> ApfsStorageMetrics:
        res = self._call_mutator(
            "probe_apfs_space",
            {
                "volume_path": str(Path(volume_path).expanduser()),
                "candidate_paths": [str(Path(p).expanduser()) for p in candidate_paths],
            },
            retry_on_crash=True,
        )
        return ApfsStorageMetrics.model_validate(res)

    def scan_path_tree(
        self,
        root: Path | str,
        *,
        timeout_s: float = 8.0,
        max_entries: int = 300_000,
        exclusions: Sequence[str] = (),
        blocked_suffixes: Sequence[str] = (),
        secret_globs: Sequence[str] = (),
        aggregate_only: bool = False,
        require_canonical_root: bool = False,
        max_workers: int | None = None,
    ) -> PathTreeScanResult:
        params: dict[str, Any] = {
            "root": str(Path(root).expanduser()),
            "timeout_ms": max(0, int(round(timeout_s * 1000))),
            "max_entries": int(max_entries),
            "exclusions": list(exclusions),
            "blocked_suffixes": list(blocked_suffixes),
            "secret_globs": list(secret_globs),
            "aggregate_only": bool(aggregate_only),
            "require_canonical_root": bool(require_canonical_root),
        }
        if max_workers is not None:
            params["max_workers"] = int(max_workers)
        res = self._call_mutator(
            "scan_path_tree",
            params,
            retry_on_crash=True,
            timeout_s=max(DEFAULT_TIMEOUTS["scan_path_tree"], timeout_s + 2.0),
        )
        return PathTreeScanResult.model_validate(res)

    def probe_host_governor(self) -> HostThermalMemoryState:
        res = self._call_mutator("read_host_governor", {}, retry_on_crash=True)
        return HostThermalMemoryState.model_validate(res)

    def read_host_governor(self) -> HostThermalMemoryState:
        """Convenience alias matching RPC method name `read_host_governor`."""
        return self.probe_host_governor()

    def reveal_in_finder(self, path: Path) -> bool:
        """Reveal a validated file or folder in macOS Finder (`open -R`)."""
        completed = subprocess.run(
            ["/usr/bin/open", "-R", str(Path(path).expanduser())],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        return completed.returncode == 0


__all__ = ["MacOSPlatformAdapter", "find_helper_binary"]
