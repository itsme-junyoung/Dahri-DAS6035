"""Non-sudo active handle guard (`lsof -F pn` + active processes) with fail-closed rules."""

from __future__ import annotations

import contextlib
import inspect
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from dahri_core.steward.contracts import CommandRunner, RealCommandRunner, build_clean_cli_env

ProbeState = Literal["direct", "unknown"]

_SQLITE_SUFFIXES: tuple[str, ...] = (".sqlite", ".sqlite3", ".db", "-wal", "-shm", "-journal")


@dataclass(frozen=True)
class HandleProbeResult:
    state: ProbeState
    open_paths: frozenset[str]
    running_commands: frozenset[str]
    captured_at_monotonic: float
    complete: bool = True


class ActiveHandleGuard:
    """Checks non-privileged open file handles and fails closed on incomplete probes."""

    def __init__(
        self,
        *,
        runner: CommandRunner | None = None,
        uid_provider: Callable[[], int] | None = None,
        ttl_seconds: float = 10.0,
    ) -> None:
        self._runner = runner or RealCommandRunner()
        self._uid_provider = uid_provider or os.getuid
        self._ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._epoch = 0
        self._cache: tuple[tuple[int, int], HandleProbeResult] | None = None

    def invalidate(self) -> None:
        """Advance epoch and drop cached handle map so post-execution checks re-probe."""
        with self._lock:
            self._epoch += 1
            self._cache = None

    def _invoke_runner(
        self, argv: list[str], *, timeout_s: float, max_output_bytes: int
    ) -> tuple[int, str, bool]:
        run_fn = self._runner.run
        params: Mapping[str, inspect.Parameter] = {}
        with_sig = False
        try:
            params = inspect.signature(run_fn).parameters
            with_sig = True
        except (TypeError, ValueError):
            pass
        if with_sig and "timeout_seconds" in params and "timeout_s" not in params:
            res: Any = run_fn(  # type: ignore[call-arg]
                argv,
                timeout_seconds=timeout_s,
                max_output_bytes=max_output_bytes,
            )
        else:
            kwargs: dict[str, Any] = {"timeout_s": timeout_s, "max_output_bytes": max_output_bytes}
            if "env" in params or not with_sig:
                kwargs["env"] = build_clean_cli_env(recipe_kind="base")
            res = run_fn(argv, **kwargs)
        code = int(getattr(res, "returncode", getattr(res, "exit_code", 1)))
        timed_out = bool(getattr(res, "timed_out", False))
        stdout = str(getattr(res, "stdout", ""))
        # The runner caps stdout. A clipped listing cannot prove absence of an open file.
        if len(stdout.encode("utf-8")) >= max_output_bytes - 3 or bool(getattr(res, "stderr", "")):
            return -1, "", timed_out
        return code, stdout, timed_out

    def probe(self, *, force: bool = False) -> HandleProbeResult:
        """Collect unprivileged `lsof -nP -a -u <uid> -F pn` and running `ps` names."""
        uid = int(self._uid_provider())
        with self._lock:
            cache_key = (uid, self._epoch)
            now = time.monotonic()
            if (
                not force
                and self._cache is not None
                and self._cache[0] == cache_key
                and (now - self._cache[1].captured_at_monotonic) <= self._ttl_seconds
            ):
                return self._cache[1]

        code = -1
        open_paths: set[str] = set()
        state: ProbeState = "direct"
        try:
            code, stdout, timed_out = self._invoke_runner(
                ["/usr/sbin/lsof", "-nP", "-a", "-u", str(uid), "-F", "pn"],
                timeout_s=5.0,
                max_output_bytes=16 * 1024 * 1024,
            )
            if timed_out or code not in (0, 1):  # lsof exits 1 when no files matched
                state = "unknown"
            else:
                for line in stdout.splitlines():
                    if line.startswith("n") and len(line) > 1:
                        p = line[1:].strip()
                        if p.startswith("/"):
                            open_paths.add(p)
        except Exception:
            state = "unknown"

        complete = state == "direct" and code == 0 and bool(open_paths)
        running_cmds: set[str] = set()
        try:
            ps_code, ps_stdout, ps_timed_out = self._invoke_runner(
                ["/bin/ps", "-ax", "-o", "comm="],
                timeout_s=3.0,
                max_output_bytes=1024 * 1024,
            )
            if ps_timed_out or ps_code != 0:
                state = "unknown"
            else:
                for line in ps_stdout.splitlines():
                    base = Path(line.strip()).name.lower()
                    if base:
                        running_cmds.add(base)
        except Exception:
            state = "unknown"

        result = HandleProbeResult(
            state=state,
            open_paths=frozenset(open_paths),
            running_commands=frozenset(running_cmds),
            captured_at_monotonic=time.monotonic(),
            complete=complete and bool(running_cmds) and state == "direct",
        )
        with self._lock:
            self._cache = ((uid, self._epoch), result)
        return result

    def is_path_active_or_protected(
        self,
        path: Path,
        *,
        app_tokens: tuple[str, ...] = (),
        force_reprobe: bool = False,
    ) -> tuple[bool, str | None]:
        """Return `(blocked, korean_reason)` if path has open handles or fail-closed triggers."""
        snap = self.probe(force=force_reprobe)
        path_str = str(path)
        prefix = path_str.rstrip("/") + "/"

        # 1. Exact/descendant open file match from lsof
        for open_p in snap.open_paths:
            if open_p == path_str or open_p.startswith(prefix):
                return True, f"현재 사용 중인 파일이 열려 있어 안전을 위해 건너뛰었어요: {path.name}"

        # 2. Chromium / Electron SingletonLock presence check inside target tree
        if (path / "SingletonLock").exists() or path.name == "SingletonLock":
            return True, f"실행 중인 브라우저·앱 잠금(SingletonLock)이 감지되어 보관했어요: {path.name}"

        # 3. Matching running process family token
        lower_name = path.name.lower()
        tokens = set(app_tokens)
        if "." in lower_name:
            # Reverse-DNS segment tokens e.g. com.docker.docker -> docker
            for part in lower_name.split("."):
                if len(part) >= 4 and part not in {"com", "org", "app", "apple", "caches"}:
                    tokens.add(part)
        for cmd in snap.running_commands:
            if any(tok and tok in cmd for tok in tokens):
                return True, f"관련 앱이 실행 중이어서 안전하게 보관했어요: {path.name}"

        # 4. Fail-closed protection when probe failed / timed out
        if snap.state == "unknown":
            lower_full = path_str.lower()
            is_container = "/library/containers/" in lower_full
            is_sqlite = any(lower_full.endswith(suf) for suf in _SQLITE_SUFFIXES)
            is_rdns_cache = lower_name.startswith(("com.", "org.", "io.", "net."))
            if is_container or is_sqlite or is_rdns_cache or bool(snap.running_commands):
                return (
                    True,
                    "지금 쓰고 있는 파일인지 끝까지 확인하지 못해 컨테이너·데이터베이스 캐시를 안전하게 보관했어요.",
                )

        return False, None

    def is_path_open_now(self, path: Path) -> bool:
        """Targeted sink-time check verifying a specific path is not held open."""
        blocked, _ = self.is_path_active_or_protected(path, force_reprobe=True)
        return blocked

    def has_open_file_descriptors(
        self,
        path: Path,
        *,
        force_reprobe: bool = True,
    ) -> tuple[bool, str | None]:
        """Verify 0 open FDs on `path` via `lsof`; fail-closed if probe state is unknown."""
        snap = self.probe(force=force_reprobe)
        if snap.state == "unknown":
            return (
                True,
                f"지금 쓰고 있는 파일인지 끝까지 확인하지 못해 안전을 위해 건너뛰었어요: {path.name}",
            )
        candidates = {str(path)}
        with contextlib.suppress(OSError):
            candidates.add(os.path.realpath(str(path)))
        prefixes = tuple(c.rstrip("/") + "/" for c in candidates)
        for open_p in snap.open_paths:
            if open_p in candidates or open_p.startswith(prefixes):
                return (
                    True,
                    f"현재 사용 중인 모델 파일이 열려 있어 안전을 위해 건너뛰었어요: {path.name}",
                )
        return False, None
