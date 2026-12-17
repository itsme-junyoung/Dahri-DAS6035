"""Host probes: statvfs/APFS volume, Docker `system df`, and `pmset` Low Power Mode.

All host CLIs go through Wave 0 `resolve_verified_binary`, `resolve_local_docker_host`,
`build_clean_cli_env` and the injected `CommandRunner` seam (Master Plan §1.4 A, D).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import json
import logging
import os
import re
import shlex
import stat
import sys
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from dahri_core.errors import DahriError
from dahri_core.ports.platform import SF_DATALESS
from dahri_core.schemas import (
    ApfsStorageMetrics,
    ContainerVmDiskAttribution,
    ContainerVmVendor,
    IcloudPinnedFootprint,
    SampleDetailPayload,
    TerminalHandoff,
)
from dahri_core.steward.contracts import (
    CommandRunner,
    VerifiedBinaryName,
    build_clean_cli_env,
    resolve_local_docker_host,
    resolve_verified_binary,
)

logger = logging.getLogger(__name__)

BinaryResolver = Callable[[VerifiedBinaryName], Path]
DockerHostResolver = Callable[[], str]
MonotonicFn = Callable[[], float]

# --- Docker human-size parser ---

_DOCKER_UNITS: dict[str, int] = {
    "b": 1,
    "kb": 10**3,
    "mb": 10**6,
    "gb": 10**9,
    "tb": 10**12,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "tib": 1024**4,
}
_DOCKER_SIZE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]*)\s*$")
_RECLAIM_PCT_RE = re.compile(r"\s*\(\s*[0-9.]+\s*%\s*\)\s*$")


def parse_docker_human_size(text: str | None) -> int:
    """Parse a Docker human size (`1.5GB`, `512MiB`, `0B`, `2.3GB (45%)`) into bytes.

    SI base-1000 (`kB/KB/MB/GB/TB`) and IEC base-1024 (`KiB/MiB/GiB/TiB`). Empty or `0B` -> 0.
    Raises `ValueError` on unparsable input.
    """
    if text is None:
        return 0
    cleaned = _RECLAIM_PCT_RE.sub("", str(text)).strip()
    if not cleaned:
        return 0
    m = _DOCKER_SIZE_RE.fullmatch(cleaned)
    if m is None:
        raise ValueError(f"Unparsable Docker size: {text!r}")
    number, unit = m.group(1), m.group(2).lower() or "b"
    if unit not in _DOCKER_UNITS:
        raise ValueError(f"Unknown Docker size unit: {text!r}")
    return int(round(float(number) * _DOCKER_UNITS[unit]))


# The tail may be truncated or followed by stderr. Preserve the run's byte count
# in its existing audit field so reloading the record yields the same result.
DOCKER_RECLAIM_RECEIPT = "\nDahri reclaimed bytes: "
SIMCTL_RECLAIM_RECEIPT = "\nSIMCTL_RECLAIM_RECEIPT:"


_NIX_FREED_RE = re.compile(
    r"([0-9]+(?:\.[0-9]+)?)\s*(bytes|[TGMK]i?B|B)\s+freed\b", re.IGNORECASE
)


def parse_nix_freed_bytes(output: str) -> int | None:
    """Parse `nix-collect-garbage` freed bytes summary (`<num> MiB freed` / `bytes freed`)."""
    m = _NIX_FREED_RE.search(output)
    if not m:
        return None
    unit = "B" if m.group(2).lower() == "bytes" else m.group(2)
    try:
        return parse_docker_human_size(f"{m.group(1)}{unit}")
    except (ValueError, OverflowError):
        return None


def parse_docker_total_reclaimed(output: str, *, builder: bool = False) -> int | None:
    """Read the Docker CLI's final reported space. BuildKit also prints `Total: <size>`."""
    labels = {"Total reclaimed space", "Total"} if builder else {"Total reclaimed space"}
    for line in reversed(output.splitlines()):
        label, sep, size = line.strip().partition(":")
        if sep and label in labels and size.strip():
            try:
                return parse_docker_human_size(size)
            except (ValueError, OverflowError):
                continue
    return None


_DOCKER_TYPE_KEYS: dict[str, str] = {
    "images": "images_reclaimable",
    "build cache": "build_cache_reclaimable",
    "local volumes": "volumes_reclaimable",
}


@dataclass(frozen=True)
class DockerDfResult:
    total_bytes: int
    breakdown: dict[str, int]


def parse_docker_system_df(stdout: str) -> DockerDfResult:
    """Parse `docker system df --format '{{json .}}'` JSON lines.

    `total_bytes = sum(Size)` across all rows; reclaimables land in `breakdown`
    (`images_reclaimable`, `build_cache_reclaimable`, `volumes_reclaimable`, `containers_bytes`).
    Raises `ValueError` when no rows parse.
    """
    total = 0
    rows = 0
    breakdown: dict[str, int] = {
        "images_reclaimable": 0,
        "build_cache_reclaimable": 0,
        "volumes_reclaimable": 0,
        "containers_bytes": 0,
    }
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        row: Any = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError("docker system df row is not an object")
        size = parse_docker_human_size(row.get("Size"))
        total += size
        rows += 1
        type_name = str(row.get("Type", "")).strip().lower()
        if type_name == "containers":
            breakdown["containers_bytes"] = size
        key = _DOCKER_TYPE_KEYS.get(type_name)
        if key is not None:
            breakdown[key] = parse_docker_human_size(row.get("Reclaimable"))
    if rows == 0:
        raise ValueError("docker system df produced no rows")
    return DockerDfResult(total_bytes=total, breakdown=breakdown)


@dataclass(frozen=True)
class ProbeOutcome:
    """Probe result before wrapping into `RawSample` (`bytes=None` means unavailable)."""

    bytes: int | None
    detail: SampleDetailPayload
    reason: str | None = None


VM_SPARSE_WASTE_THRESHOLD_BYTES = 10 * 1024**3
_TART_OCI_CACHE_HANDOFF_THRESHOLD_BYTES = 1024**3  # 1 GiB
_SAFE_VM_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES = 3
_IOPOL_SCOPE_THREAD = 1
_IOPOL_MATERIALIZE_DATALESS_FILES_OFF = 1
_PERMISSION_ERRNOS = frozenset({errno.EPERM, errno.EACCES})

_VM_VENDOR_LABELS_KO: dict[ContainerVmVendor, str] = {
    "docker_desktop": "Docker Desktop",
    "orbstack": "OrbStack",
    "colima": "Colima",
    "lima": "Lima",
    "tart": "Tart",
}

_VM_COMPACTION_HANDOFFS: dict[ContainerVmVendor, TerminalHandoff] = {
    "docker_desktop": TerminalHandoff(
        action_id="vm-compact-docker-desktop",
        title="Docker Desktop 디스크 공간 회수 (fstrim)",
        reason="Docker Desktop VM 이미지(Docker.raw)에 회수할 수 있는 빈 공간이 10 GiB 이상 남아 있어요.",
        command="docker run --rm --privileged --pid=host alpine nsenter -t 1 -m fstrim -a",
        reversible_note="사용하지 않는 빈 디스크 공간만 macOS로 반환하며 기존 컨테이너와 이미지는 유지돼요.",
        requires_sudo=False,
    ),
    "orbstack": TerminalHandoff(
        action_id="vm-compact-orbstack",
        title="OrbStack 디스크 공간 회수 (fstrim)",
        reason="OrbStack 디스크 이미지(data.img)에 회수할 수 있는 빈 공간이 10 GiB 이상 남아 있어요.",
        command="orb run sudo fstrim -av",
        reversible_note="사용하지 않는 빈 디스크 공간만 macOS로 반환하며 기존 컨테이너와 이미지는 유지돼요.",
        requires_sudo=False,
    ),
    "colima": TerminalHandoff(
        action_id="vm-compact-colima",
        title="Colima VM 디스크 공간 회수 (fstrim)",
        reason="Colima 디스크 이미지(diffdisk)에 회수할 수 있는 빈 공간이 10 GiB 이상 남아 있어요.",
        command="colima ssh -- sudo fstrim -av",
        reversible_note="사용하지 않는 빈 디스크 공간만 macOS로 반환하며 VM 데이터는 유지돼요.",
        requires_sudo=False,
    ),
    "lima": TerminalHandoff(
        action_id="vm-compact-lima",
        title="Lima VM 디스크 공간 회수 (fstrim)",
        reason="Lima 디스크 이미지(diffdisk)에 회수할 수 있는 빈 공간이 10 GiB 이상 남아 있어요.",
        command="limactl shell default sudo fstrim -av",
        reversible_note="사용하지 않는 빈 디스크 공간만 macOS로 반환하며 VM 데이터는 유지돼요.",
        requires_sudo=False,
    ),
    "tart": TerminalHandoff(
        action_id="vm-compact-tart",
        title="Tart VM 디스크 · 이미지 캐시 정리",
        reason="Tart 가상 머신 디스크나 OCI 이미지 캐시가 많은 공간을 차지하고 있어요.",
        command="tart prune --entries=caches",
        reversible_note="다운로드된 OCI 이미지 캐시만 비우고 기존 VM은 그대로 유지해요.",
        requires_sudo=False,
    ),
}

_ICLOUD_GUIDANCE_KO = (
    "Finder의 iCloud Drive에서 용량을 많이 차지하는 폴더나 파일을 보조 클릭(오른쪽 클릭)한 뒤 "
    "'다운로드 항목 제거'를 선택하면 원본은 iCloud에 두고 Mac 공간만 비울 수 있어요."
)
_ICLOUD_PERMISSION_GUIDANCE_KO = (
    "iCloud Drive 폴더 접근 권한이 없어 로컬에 내려받아 둔 파일 크기를 확인하지 못했어요. "
    "시스템 설정의 전체 디스크 접근 권한을 허용하거나 Finder의 iCloud Drive에서 직접 "
    "'다운로드 항목 제거'를 이용해 주세요."
)
_ICLOUD_UNAVAILABLE_GUIDANCE_KO = (
    "iCloud Drive 폴더를 확인하지 못했어요. Finder의 iCloud Drive에서 직접 "
    "'다운로드 항목 제거'로 로컬 사본을 정리할 수 있어요."
)


def _disable_dataless_materialization_thread() -> bool:
    """Disable dataless iCloud file materialization for the calling thread on macOS."""
    if sys.platform != "darwin":
        return False
    try:
        libc_path = ctypes.util.find_library("c")
        if not libc_path:
            return False
        libc = ctypes.CDLL(libc_path)
        fn = getattr(libc, "setiopolicy_np", None)
        if fn is None:
            return False
        fn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        fn.restype = ctypes.c_int
        return bool(
            fn(
                _IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES,
                _IOPOL_SCOPE_THREAD,
                _IOPOL_MATERIALIZE_DATALESS_FILES_OFF,
            )
            == 0
        )
    except Exception:
        return False


def _has_symlink_ancestor(path: Path, stop_at: Path) -> bool:
    """Return True if any directory between `stop_at` (exclusive) and `path` (inclusive) is a symlink."""
    cur = path
    while cur != stop_at and cur != cur.parent:
        try:
            if stat.S_ISLNK(os.lstat(cur).st_mode):
                return True
        except OSError:
            return False
        cur = cur.parent
    return False


def _discover_vm_sparse_disk_candidates(base_home: Path) -> list[tuple[ContainerVmVendor, Path]]:
    """Return candidate sparse disk paths for Docker Desktop, OrbStack, Colima, Lima, and Tart."""
    candidates: list[tuple[ContainerVmVendor, Path]] = [
        (
            "docker_desktop",
            base_home / "Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw",
        ),
        (
            "docker_desktop",
            base_home / "Library/Containers/com.docker.docker/Data/vms/0/Docker.raw",
        ),
        ("orbstack", base_home / "OrbStack/data/data.img"),
        ("orbstack", base_home / ".orbstack/data/data.img"),
        (
            "orbstack",
            base_home / "Library/Group Containers/HUAQ24HBR6.dev.orbstack/data/data.img",
        ),
    ]
    vm_roots: tuple[tuple[ContainerVmVendor, Path, str, bool], ...] = (
        ("colima", base_home / ".colima/_lima", "diffdisk", True),
        ("colima", base_home / ".colima", "diffdisk", True),
        ("lima", base_home / ".lima", "diffdisk", True),
        ("tart", base_home / ".tart/vms", "disk.img", False),
    )
    for vendor, root_dir, disk_filename, skip_underscore in vm_roots:
        if _has_symlink_ancestor(root_dir, base_home):
            continue
        try:
            root_st = os.lstat(root_dir)
        except OSError:
            continue
        if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
            continue
        try:
            with os.scandir(root_dir) as it:
                for entry in sorted(it, key=lambda e: e.name):
                    if entry.name.startswith("."):
                        continue
                    if skip_underscore and entry.name.startswith("_"):
                        continue
                    try:
                        est = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat.S_ISDIR(est.st_mode):
                        continue
                    candidates.append((vendor, Path(entry.path) / disk_filename))
        except OSError:
            continue
    return candidates


def vm_sparse_disks_present(home: Path | None = None) -> bool:
    """Return True when at least one container/VM sparse disk image exists on host."""
    base_home = home if home is not None else Path.home()
    for _, disk_path in _discover_vm_sparse_disk_candidates(base_home):
        try:
            os.lstat(disk_path)
            return True
        except OSError as exc:
            if exc.errno in _PERMISSION_ERRNOS:
                return True
            continue
    return False


def _infer_active_vm_vendor(docker_host: str | None) -> ContainerVmVendor | None:
    if not docker_host or not docker_host.startswith("unix://"):
        return None
    sock_path = os.path.realpath(docker_host[len("unix://") :]).lower()
    if "orbstack" in sock_path:
        return "orbstack"
    if ".colima" in sock_path:
        return "colima"
    if ".lima" in sock_path:
        return "lima"
    if "com.docker.docker" in sock_path:
        return "docker_desktop"
    return None


def _inspect_sparse_disk_file_detail(
    path: Path, base_home: Path
) -> tuple[int | None, int | None, str | None, tuple[int, int] | None]:
    """Safely measure `(physical_bytes, logical_bytes, error_reason, dev_ino)` via O_NOFOLLOW + fstat."""
    if _has_symlink_ancestor(path.parent, base_home):
        return None, None, "symlink_rejected", None
    try:
        lst = os.lstat(path)
    except FileNotFoundError:
        return None, None, "not_found", None
    except OSError as exc:
        if exc.errno in _PERMISSION_ERRNOS:
            return None, None, "permission_denied", None
        return None, None, f"stat_error:{exc.errno}", None
    if stat.S_ISLNK(lst.st_mode):
        return None, None, "symlink_rejected", None
    if not stat.S_ISREG(lst.st_mode):
        return None, None, "not_found", None
    if getattr(lst, "st_flags", 0) & SF_DATALESS:
        return None, None, "dataless_placeholder", None

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd: int | None = None
    try:
        fd = os.open(path, flags)
        fst = os.fstat(fd)
    except FileNotFoundError:
        return None, None, "not_found", None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return None, None, "symlink_rejected", None
        if exc.errno in _PERMISSION_ERRNOS:
            return None, None, "permission_denied", None
        return None, None, f"open_error:{exc.errno}", None
    finally:
        if fd is not None:
            os.close(fd)

    if not stat.S_ISREG(fst.st_mode):
        return None, None, "not_found", None
    if getattr(fst, "st_flags", 0) & SF_DATALESS:
        return None, None, "dataless_placeholder", None
    physical = max(0, int(getattr(fst, "st_blocks", 0) or 0) * 512)
    logical = max(0, int(fst.st_size))
    dev_ino = (int(fst.st_dev), int(fst.st_ino))
    return physical, logical, None, dev_ino


def _inspect_sparse_disk_file(
    path: Path, base_home: Path
) -> tuple[int | None, int | None, str | None]:
    phys, logi, err, _ = _inspect_sparse_disk_file_detail(path, base_home)
    return phys, logi, err


def _measure_tart_oci_cache(
    base_home: Path,
    *,
    timeout_s: float = 2.0,
    max_entries: int = 50_000,
    monotonic_fn: MonotonicFn = time.monotonic,
) -> tuple[int | None, str | None]:
    """Bounded O_NOFOLLOW walk of `~/.tart/cache/OCIs` skipping SF_DATALESS placeholders."""
    cache_dir = base_home / ".tart" / "cache" / "OCIs"
    if _has_symlink_ancestor(cache_dir, base_home):
        return None, None
    try:
        root_st = os.lstat(cache_dir)
    except OSError:
        return None, None
    if (
        stat.S_ISLNK(root_st.st_mode)
        or not stat.S_ISDIR(root_st.st_mode)
        or (getattr(root_st, "st_flags", 0) & SF_DATALESS)
    ):
        return None, None

    root_dev = root_st.st_dev
    open_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW_ANY", os.O_NOFOLLOW)
    deadline = monotonic_fn() + max(0.1, timeout_s)
    total = 0
    entries = 0
    seen_links: set[tuple[int, int]] = set()
    stack: list[tuple[str, int]] = [(str(cache_dir), root_st.st_ino)]

    while stack:
        if monotonic_fn() >= deadline or entries > max_entries:
            break
        cur_path, expected_ino = stack.pop()
        with ExitStack() as opened:
            try:
                dir_fd = os.open(cur_path, open_flags)
                opened.callback(os.close, dir_fd)
                opened_st = os.fstat(dir_fd)
                if (opened_st.st_dev, opened_st.st_ino) != (root_dev, expected_ino):
                    continue
                iterator = opened.enter_context(os.scandir(dir_fd))
            except OSError:
                continue

            while True:
                try:
                    entry = next(iterator)
                except StopIteration:
                    break
                except OSError:
                    break
                entries += 1
                if entries > max_entries or (entries % 256 == 0 and monotonic_fn() >= deadline):
                    stack.clear()
                    break
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if st.st_dev != root_dev or stat.S_ISLNK(st.st_mode):
                    continue
                if getattr(st, "st_flags", 0) & SF_DATALESS:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    stack.append((os.path.join(cur_path, entry.name), st.st_ino))
                elif stat.S_ISREG(st.st_mode):
                    if getattr(st, "st_nlink", 1) > 1:
                        key = (st.st_dev, st.st_ino)
                        if key in seen_links:
                            continue
                        seen_links.add(key)
                    total += max(0, int(getattr(st, "st_blocks", 0) or 0) * 512)

    return total, str(cache_dir)


def _build_vm_compaction_handoff(
    vendor: ContainerVmVendor,
    disk_path: Path,
    *,
    phys: int,
    waste: int | None,
    waste_threshold_bytes: int,
    extra_cache_bytes: int | None = None,
) -> TerminalHandoff | None:
    """Build a validated vendor-native TerminalHandoff command when disk or cache exceeds thresholds."""
    cache_bytes = extra_cache_bytes or 0
    if waste is not None:
        triggered = waste >= waste_threshold_bytes
    else:
        triggered = (
            phys >= waste_threshold_bytes
            or cache_bytes >= _TART_OCI_CACHE_HANDOFF_THRESHOLD_BYTES
        )
    if not triggered:
        return None

    base = _VM_COMPACTION_HANDOFFS.get(vendor)
    if base is None:
        return None

    if vendor in ("docker_desktop", "orbstack"):
        return base

    raw_name = disk_path.parent.name
    if _SAFE_VM_NAME_RE.fullmatch(raw_name) is None:
        return None

    if vendor == "lima":
        cmd = f"limactl shell {shlex.quote(raw_name)} sudo fstrim -av"
        return base.model_copy(update={"command": cmd})

    if vendor == "colima":
        if disk_path.parent.parent.name == "_lima":
            if raw_name == "colima":
                cmd = "colima ssh -- sudo fstrim -av"
            elif raw_name.startswith("colima-"):
                prof = raw_name[len("colima-") :]
                if not prof or _SAFE_VM_NAME_RE.fullmatch(prof) is None:
                    return None
                cmd = f"colima ssh --profile {shlex.quote(prof)} -- sudo fstrim -av"
            else:
                cmd = f"colima ssh --profile {shlex.quote(raw_name)} -- sudo fstrim -av"
        else:
            if raw_name in ("default", "colima"):
                cmd = "colima ssh -- sudo fstrim -av"
            else:
                cmd = f"colima ssh --profile {shlex.quote(raw_name)} -- sudo fstrim -av"
        return base.model_copy(update={"command": cmd})

    if vendor == "tart":
        quoted_vm = shlex.quote(raw_name)
        if phys >= waste_threshold_bytes and cache_bytes >= _TART_OCI_CACHE_HANDOFF_THRESHOLD_BYTES:
            return base.model_copy(
                update={
                    "command": f"tart prune --entries=caches && tart delete {quoted_vm}",
                    "reason": "Tart VM 디스크 이미지와 OCI 이미지 캐시가 많은 공간을 차지하고 있어요.",
                    "reversible_note": "OCI 캐시를 비우고 사용하지 않는 VM을 삭제하면 공간을 회수할 수 있어요.",
                }
            )
        if phys >= waste_threshold_bytes:
            return base.model_copy(
                update={
                    "command": f"tart delete {quoted_vm}",
                    "reason": f"Tart VM({raw_name}) 디스크 이미지가 10 GiB 이상 차지하고 있어요.",
                    "reversible_note": "사용하지 않는 Tart VM만 삭제하며, 필요하면 이미지에서 다시 받을 수 있어요.",
                }
            )
        return base.model_copy(
            update={
                "command": "tart prune --entries=caches",
                "reason": "Tart OCI 이미지 캐시가 1 GiB 이상 쌓여 있어요.",
                "reversible_note": "다운로드된 OCI 이미지 캐시만 비우고 기존 VM은 그대로 유지해요.",
            }
        )

    return None


def probe_vm_sparse_disks(
    *,
    home: Path | None = None,
    daemon_used_bytes: int | None = None,
    docker_host: str | None = None,
    daemon_reason: str | None = None,
    waste_threshold_bytes: int = VM_SPARSE_WASTE_THRESHOLD_BYTES,
) -> list[ContainerVmDiskAttribution]:
    """Measure physical allocated bytes of Docker/OrbStack/Colima/Lima/Tart sparse disk images.

    3-state matrix:
    - `complete` (`daemon_compared`): live daemon usage matched against sparse disk file.
    - `partial` (`standalone_physical`): sparse disk physical/logical bytes preserved even when
      Docker CLI/daemon is absent/stopped, another VM is active, or vendor is Tart.
    - `unavailable` (`unavailable`): file unreadable (`permission_denied`, `symlink_rejected`,
      `dataless_placeholder`).
    """
    base_home = home if home is not None else Path.home()
    _disable_dataless_materialization_thread()
    raw_entries: list[tuple[ContainerVmVendor, Path, int | None, int | None, str | None]] = []
    seen_paths: set[str] = set()
    seen_realpaths: set[str] = set()
    seen_inodes: set[tuple[int, int]] = set()
    for vendor, disk_path in _discover_vm_sparse_disk_candidates(base_home):
        key = str(disk_path)
        if key in seen_paths:
            continue
        seen_paths.add(key)
        phys, logi, err, dev_ino = _inspect_sparse_disk_file_detail(disk_path, base_home)
        if err == "not_found":
            continue
        if err is None:
            real_key = os.path.realpath(key)
            if real_key in seen_realpaths:
                continue
            if dev_ino is not None and dev_ino != (0, 0) and dev_ino in seen_inodes:
                continue
            seen_realpaths.add(real_key)
            if dev_ino is not None and dev_ino != (0, 0):
                seen_inodes.add(dev_ino)
        raw_entries.append((vendor, disk_path, phys, logi, err))

    if not raw_entries:
        return []

    tart_cache_bytes: int | None = None
    tart_cache_path: str | None = None
    if any(v == "tart" and e is None for v, _, _, _, e in raw_entries):
        tart_cache_bytes, tart_cache_path = _measure_tart_oci_cache(base_home)
    tart_cache_assigned = False

    active_vendor = _infer_active_vm_vendor(docker_host)
    has_active_match = (
        active_vendor is not None and any(v == active_vendor and e is None for v, _, _, _, e in raw_entries)
    )
    out: list[ContainerVmDiskAttribution] = []
    for vendor, disk_path, phys, logi, err in raw_entries:
        label_ko = _VM_VENDOR_LABELS_KO[vendor]
        if err is not None or phys is None or logi is None:
            out.append(
                ContainerVmDiskAttribution(
                    vendor=vendor,
                    vendor_label_ko=label_ko,
                    disk_path=str(disk_path),
                    physical_bytes=None,
                    logical_bytes=None,
                    daemon_used_bytes=None,
                    sparse_waste_bytes=None,
                    measurement_mode="unavailable",
                    status="unavailable",
                    reason=err or "unavailable",
                    terminal_handoff=None,
                )
            )
            continue

        entry_cache_bytes: int | None = None
        entry_cache_path: str | None = None
        if vendor == "tart" and not tart_cache_assigned:
            entry_cache_bytes = tart_cache_bytes
            entry_cache_path = tart_cache_path
            tart_cache_assigned = True

        standalone = (
            daemon_used_bytes is None
            or vendor == "tart"
            or (has_active_match and vendor != active_vendor)
        )
        if standalone:
            reason = (
                "tart_standalone"
                if vendor == "tart"
                else (
                    "inactive_vm_vendor"
                    if (daemon_used_bytes is not None and has_active_match and vendor != active_vendor)
                    else (daemon_reason or "docker_daemon_unavailable")
                )
            )
            handoff = _build_vm_compaction_handoff(
                vendor,
                disk_path,
                phys=phys,
                waste=None,
                waste_threshold_bytes=waste_threshold_bytes,
                extra_cache_bytes=entry_cache_bytes,
            )
            out.append(
                ContainerVmDiskAttribution(
                    vendor=vendor,
                    vendor_label_ko=label_ko,
                    disk_path=str(disk_path),
                    physical_bytes=phys,
                    logical_bytes=logi,
                    daemon_used_bytes=None,
                    sparse_waste_bytes=None,
                    measurement_mode="standalone_physical",
                    extra_cache_bytes=entry_cache_bytes,
                    extra_cache_path=entry_cache_path,
                    status="partial",
                    reason=reason,
                    terminal_handoff=handoff,
                )
            )
            continue

        assert daemon_used_bytes is not None
        waste = max(0, phys - daemon_used_bytes)
        handoff = _build_vm_compaction_handoff(
            vendor,
            disk_path,
            phys=phys,
            waste=waste,
            waste_threshold_bytes=waste_threshold_bytes,
        )
        out.append(
            ContainerVmDiskAttribution(
                vendor=vendor,
                vendor_label_ko=label_ko,
                disk_path=str(disk_path),
                physical_bytes=phys,
                logical_bytes=logi,
                daemon_used_bytes=daemon_used_bytes,
                sparse_waste_bytes=waste,
                measurement_mode="daemon_compared",
                status="complete",
                reason=None,
                terminal_handoff=handoff,
            )
        )
    return out


def probe_icloud_pinned(
    *,
    home: Path | None = None,
    timeout_s: float = 2.5,
    max_entries: int = 100_000,
    monotonic_fn: MonotonicFn = time.monotonic,
) -> IcloudPinnedFootprint | None:
    """Measure non-materializing local resident size in `~/Library/Mobile Documents`."""
    base_home = home if home is not None else Path.home()
    target = base_home / "Library" / "Mobile Documents"
    _disable_dataless_materialization_thread()

    try:
        root_st = os.lstat(target)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno in _PERMISSION_ERRNOS:
            return IcloudPinnedFootprint(
                path=str(target),
                resident_bytes=None,
                dataless_skipped_count=0,
                status="permission_required",
                status_label_ko="권한 필요",
                guidance_ko=_ICLOUD_PERMISSION_GUIDANCE_KO,
            )
        return IcloudPinnedFootprint(
            path=str(target),
            resident_bytes=None,
            dataless_skipped_count=0,
            status="unavailable",
            status_label_ko="확인 불가",
            guidance_ko=_ICLOUD_UNAVAILABLE_GUIDANCE_KO,
        )

    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        return IcloudPinnedFootprint(
            path=str(target),
            resident_bytes=None,
            dataless_skipped_count=0,
            status="unavailable",
            status_label_ko="확인 불가",
            guidance_ko=_ICLOUD_UNAVAILABLE_GUIDANCE_KO,
        )
    if getattr(root_st, "st_flags", 0) & SF_DATALESS:
        return IcloudPinnedFootprint(
            path=str(target),
            resident_bytes=0,
            dataless_skipped_count=1,
            status="complete",
            status_label_ko="확인됨",
            guidance_ko=_ICLOUD_GUIDANCE_KO,
        )

    root_dev = root_st.st_dev
    open_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW_ANY", os.O_NOFOLLOW)
    deadline = monotonic_fn() + max(0.1, timeout_s)
    total = 0
    dataless_skipped = 0
    permission_skipped = 0
    entries = 0
    truncated = False
    seen_links: set[tuple[int, int]] = set()
    stack: list[tuple[str, int]] = [(str(target), root_st.st_ino)]
    root_perm_denied = False

    while stack and not truncated:
        if monotonic_fn() >= deadline:
            truncated = True
            break
        cur_path, expected_ino = stack.pop()
        with ExitStack() as opened:
            try:
                dir_fd = os.open(cur_path, open_flags)
                opened.callback(os.close, dir_fd)
                opened_st = os.fstat(dir_fd)
                if (opened_st.st_dev, opened_st.st_ino) != (root_dev, expected_ino):
                    continue
                iterator = opened.enter_context(os.scandir(dir_fd))
            except OSError as exc:
                if exc.errno in _PERMISSION_ERRNOS:
                    if cur_path == str(target):
                        root_perm_denied = True
                        break
                    permission_skipped += 1
                continue

            while True:
                try:
                    entry = next(iterator)
                except StopIteration:
                    break
                except OSError as exc:
                    if exc.errno in _PERMISSION_ERRNOS:
                        if cur_path == str(target) and entries == 0:
                            root_perm_denied = True
                        permission_skipped += 1
                    break
                entries += 1
                if entries > max_entries or (entries % 256 == 0 and monotonic_fn() >= deadline):
                    truncated = True
                    break
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    if exc.errno in _PERMISSION_ERRNOS:
                        permission_skipped += 1
                    continue
                if st.st_dev != root_dev or stat.S_ISLNK(st.st_mode):
                    continue
                if getattr(st, "st_flags", 0) & SF_DATALESS:
                    dataless_skipped += 1
                    continue
                if stat.S_ISDIR(st.st_mode):
                    stack.append((os.path.join(cur_path, entry.name), st.st_ino))
                elif stat.S_ISREG(st.st_mode):
                    if getattr(st, "st_nlink", 1) > 1:
                        key = (st.st_dev, st.st_ino)
                        if key in seen_links:
                            continue
                        seen_links.add(key)
                    total += max(0, int(getattr(st, "st_blocks", 0) or 0) * 512)

    if root_perm_denied:
        return IcloudPinnedFootprint(
            path=str(target),
            resident_bytes=None,
            dataless_skipped_count=dataless_skipped,
            status="permission_required",
            status_label_ko="권한 필요",
            guidance_ko=_ICLOUD_PERMISSION_GUIDANCE_KO,
        )

    if permission_skipped > 0:
        status_val: Any = "partial"
        label_ko = "일부 권한 필요"
    elif truncated:
        status_val = "partial"
        label_ko = "일부만 확인됨"
    else:
        status_val = "complete"
        label_ko = "확인됨"

    return IcloudPinnedFootprint(
        path=str(target),
        resident_bytes=total,
        dataless_skipped_count=dataless_skipped,
        status=status_val,
        status_label_ko=label_ko,
        guidance_ko=_ICLOUD_GUIDANCE_KO,
    )


def probe_docker(
    runner: CommandRunner,
    *,
    timeout_s: float = 8.0,
    binary_resolver: BinaryResolver = resolve_verified_binary,
    docker_host_resolver: DockerHostResolver = resolve_local_docker_host,
    home: Path | None = None,
) -> ProbeOutcome:
    """Measure Docker Desktop disk usage via local-socket-pinned `docker system df`.

    A stopped/unreachable daemon, untrusted binary/socket, or parse failure yields
    `bytes=None` (`unavailable`), never `0`.
    """
    try:
        docker = binary_resolver("docker")
        docker_host = docker_host_resolver()
        env = build_clean_cli_env(recipe_kind="docker", docker_host=docker_host)
    except (FileNotFoundError, DahriError, OSError) as exc:
        reason = f"docker_unresolved:{type(exc).__name__}"
        vm_disks = probe_vm_sparse_disks(home=home, daemon_used_bytes=None, daemon_reason=reason)
        return ProbeOutcome(
            bytes=None,
            detail=SampleDetailPayload(vm_sparse_disks=vm_disks),
            reason=reason,
        )

    try:
        result = runner.run(
            [str(docker), "system", "df", "--format", "{{json .}}"],
            env=env,
            timeout_s=max(0.1, timeout_s),
        )
    except OSError as exc:  # binary swapped/removed after verification, EPERM on exec, ...
        reason = f"docker_exec_error:{exc.errno}"
        vm_disks = probe_vm_sparse_disks(
            home=home, daemon_used_bytes=None, docker_host=docker_host, daemon_reason=reason
        )
        return ProbeOutcome(
            bytes=None, detail=SampleDetailPayload(vm_sparse_disks=vm_disks), reason=reason
        )
    if result.timed_out:
        vm_disks = probe_vm_sparse_disks(
            home=home,
            daemon_used_bytes=None,
            docker_host=docker_host,
            daemon_reason="docker_timeout",
        )
        return ProbeOutcome(
            bytes=None,
            detail=SampleDetailPayload(vm_sparse_disks=vm_disks),
            reason="docker_timeout",
        )
    if result.returncode != 0:
        vm_disks = probe_vm_sparse_disks(
            home=home,
            daemon_used_bytes=None,
            docker_host=docker_host,
            daemon_reason="docker_daemon_unavailable",
        )
        return ProbeOutcome(
            bytes=None,
            detail=SampleDetailPayload(vm_sparse_disks=vm_disks),
            reason="docker_daemon_unavailable",
        )
    try:
        parsed = parse_docker_system_df(result.stdout)
    except (ValueError, TypeError) as exc:
        reason = f"docker_parse_error:{exc}"
        vm_disks = probe_vm_sparse_disks(
            home=home, daemon_used_bytes=None, docker_host=docker_host, daemon_reason=reason
        )
        return ProbeOutcome(
            bytes=None, detail=SampleDetailPayload(vm_sparse_disks=vm_disks), reason=reason
        )
    vm_disks = probe_vm_sparse_disks(
        home=home, daemon_used_bytes=parsed.total_bytes, docker_host=docker_host
    )
    return ProbeOutcome(
        bytes=parsed.total_bytes,
        detail=SampleDetailPayload(docker_breakdown=parsed.breakdown, vm_sparse_disks=vm_disks),
    )


def docker_present(binary_resolver: BinaryResolver = resolve_verified_binary) -> bool:
    """Docker counts as present on host when an allowlisted entrypoint exists.

    An installed-but-untrusted binary still counts as present (sampled as `unavailable`).
    """
    try:
        binary_resolver("docker")
    except FileNotFoundError:
        return False
    except (DahriError, OSError):
        return True
    return True


# --- Volume root (statvfs + APFS important usage) ---


class StatvfsResult(Protocol):
    @property
    def f_frsize(self) -> int: ...

    @property
    def f_blocks(self) -> int: ...

    @property
    def f_bavail(self) -> int: ...


StatvfsFn = Callable[[str], StatvfsResult]


class StorageMetricsProbe(Protocol):
    def probe_storage_metrics(
        self, volume_path: Path = ..., candidate_paths: Any = ...
    ) -> ApfsStorageMetrics: ...


def probe_volume_root(
    *,
    statvfs_fn: StatvfsFn = os.statvfs,
    important_usage_available_bytes: int | None = None,
    icloud_pinned: IcloudPinnedFootprint | None = None,
    volume_path: str = "/",
) -> ProbeOutcome:
    """`volume:root` sample: `bytes = total_bytes - free_bytes` from `statvfs`."""
    try:
        st = statvfs_fn(volume_path)
    except OSError as exc:
        return ProbeOutcome(bytes=None, detail=SampleDetailPayload(), reason=f"statvfs:{exc}")
    total = int(st.f_blocks) * int(st.f_frsize)
    free = int(st.f_bavail) * int(st.f_frsize)
    return ProbeOutcome(
        bytes=max(0, total - free),
        detail=SampleDetailPayload(
            free_bytes=free,
            total_bytes=total,
            important_usage_available_bytes=important_usage_available_bytes,
            icloud_pinned=icloud_pinned,
        ),
    )


class IcloudPinnedCache:
    """Refreshes non-materializing iCloud Drive resident footprint every 30m (keyed by HOME)."""

    def __init__(
        self,
        *,
        home: Path | None = None,
        refresh_s: float = 30 * 60.0,
        monotonic_fn: MonotonicFn = time.monotonic,
    ) -> None:
        self._home = home
        self._refresh_s = refresh_s
        self._monotonic = monotonic_fn
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, IcloudPinnedFootprint | None]] = {}

    def get(self) -> IcloudPinnedFootprint | None:
        base_home = self._home if self._home is not None else Path.home()
        key = str(base_home)
        now_m = self._monotonic()
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and now_m < cached[0]:
                return cached[1]
        try:
            value = probe_icloud_pinned(home=base_home, monotonic_fn=self._monotonic)
        except Exception:  # noqa: BLE001 - fail open without breaking volume sampling
            logger.debug("iCloud pinned probe failed", exc_info=True)
            value = None
        with self._lock:
            self._cache[key] = (now_m + self._refresh_s, value)
        return value


class ApfsImportantUsageCache:
    """Refreshes APFS `important_usage` via `PlatformAdapter.probe_storage_metrics` every 30m."""

    def __init__(
        self,
        platform: StorageMetricsProbe | None,
        *,
        refresh_s: float = 30 * 60.0,
        monotonic_fn: MonotonicFn = time.monotonic,
    ) -> None:
        self._platform = platform
        self._refresh_s = refresh_s
        self._monotonic = monotonic_fn
        self._lock = threading.Lock()
        self._value: int | None = None
        self._next_refresh: float | None = None

    def get(self) -> int | None:
        if self._platform is None:
            return None
        now_m = self._monotonic()
        with self._lock:
            if self._next_refresh is not None and now_m < self._next_refresh:
                return self._value
            try:
                metrics = self._platform.probe_storage_metrics(Path("/"))
                self._value = metrics.important_usage_available_bytes
            except Exception:  # noqa: BLE001 - helper crash must never break sampling
                logger.debug("APFS important_usage probe failed", exc_info=True)
                self._value = None
            self._next_refresh = now_m + self._refresh_s
            return self._value


# --- Low Power Mode (`pmset -g`) ---

PMSET_LOW_POWER_RE = re.compile(r"^\s*(?:lowpowermode|powermode)\s+1\b", re.MULTILINE)
LPM_SUCCESS_CACHE_S = 600.0
LPM_ERROR_CACHE_S = 60.0


def parse_pmset_low_power(stdout: str) -> bool:
    return PMSET_LOW_POWER_RE.search(stdout) is not None


class LowPowerModeProbe:
    """`pmset -g` Low Power Mode probe: cached 10m on success, fail-open (False) 60s on error."""

    def __init__(
        self,
        runner: CommandRunner,
        *,
        binary_resolver: BinaryResolver = resolve_verified_binary,
        monotonic_fn: MonotonicFn = time.monotonic,
        timeout_s: float = 3.0,
    ) -> None:
        self._runner = runner
        self._resolve = binary_resolver
        self._monotonic = monotonic_fn
        self._timeout_s = timeout_s
        self._lock = threading.Lock()
        self._cached: bool = False
        self._expires: float | None = None

    def _probe(self) -> bool | None:
        try:
            pmset = self._resolve("pmset")
        except (FileNotFoundError, DahriError, OSError):
            return None
        result = self._runner.run(
            [str(pmset), "-g"],
            env=build_clean_cli_env(recipe_kind="base"),
            timeout_s=self._timeout_s,
            max_output_bytes=65_536,
        )
        if result.timed_out or result.returncode != 0:
            return None
        return parse_pmset_low_power(result.stdout)

    def is_low_power_mode(self) -> bool:
        now_m = self._monotonic()
        with self._lock:
            if self._expires is not None and now_m < self._expires:
                return self._cached
            try:
                value = self._probe()
            except Exception:  # noqa: BLE001 - fail open
                logger.debug("pmset probe failed", exc_info=True)
                value = None
            if value is None:
                self._cached = False
                self._expires = now_m + LPM_ERROR_CACHE_S
            else:
                self._cached = value
                self._expires = now_m + LPM_SUCCESS_CACHE_S
            return self._cached


__all__ = [
    "LPM_ERROR_CACHE_S",
    "LPM_SUCCESS_CACHE_S",
    "PMSET_LOW_POWER_RE",
    "VM_SPARSE_WASTE_THRESHOLD_BYTES",
    "ApfsImportantUsageCache",
    "DockerDfResult",
    "IcloudPinnedCache",
    "LowPowerModeProbe",
    "ProbeOutcome",
    "docker_present",
    "parse_docker_human_size",
    "parse_docker_system_df",
    "parse_nix_freed_bytes",
    "parse_pmset_low_power",
    "probe_docker",
    "probe_icloud_pinned",
    "probe_vm_sparse_disks",
    "probe_volume_root",
    "vm_sparse_disks_present",
]
