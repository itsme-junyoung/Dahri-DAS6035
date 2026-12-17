"""Clean-room Apple Silicon universal app slimming (pure Python Mach-O slicer & atomic RENAME_SWAP)."""

from __future__ import annotations

import contextlib
import hashlib
import os
import platform as py_platform
import plistlib
import posixpath
import secrets
import shutil
import stat as stat_mod
import struct
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from dahri_core.errors import (
    SUBCODE_APP_RUNNING,
    SUBCODE_SLIM_SEAL_PROTECTED,
    DahriError,
    InternalDahriError,
    PolicyDeniedError,
    ValidationDahriError,
)
from dahri_core.maintenance.path_validator import (
    PathValidator,
    canonicalize_firmlink_lexical,
    capture_stat_identity,
    verify_stat_identity,
)
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.maintenance.protection import SYSTEM_CRITICAL_BUNDLES
from dahri_core.maintenance.schemas import (
    MaintenanceExecuteRequest,
    MaintenanceExecuteResponse,
    MaintenanceExecutionItemResult,
    SlimAppSummary,
    SlimInventoryResponse,
    SlimPlanRequest,
    SlimPlanResponse,
    StatIdentity,
)
from dahri_core.steward.contracts import CommandRunner, RealCommandRunner

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

FAT_MAGIC = 0xCAFEBABE
FAT_CIGAM = 0xBEBAFECA
FAT_MAGIC_64 = 0xCAFEBABF
FAT_CIGAM_64 = 0xBFBAFECA
MH_MAGIC_64 = 0xFEEDFACF

CPU_TYPE_ARM64 = 0x0100000C
CPU_TYPE_X86_64 = 0x01000007
CPU_TYPE_I386 = 0x00000007
CPU_SUBTYPE_ARM64E = 2

_MAX_FAT_ARCH_ENTRIES = 32
_FAT_HEADER_READ_BYTES = 8 + (_MAX_FAT_ARCH_ENTRIES * 32)
_SLICE_COPY_CHUNK_BYTES = 1024 * 1024

_CODERESOURCES_SUBDIRS: frozenset[str] = frozenset(
    {"Frameworks", "PlugIns", "Helpers", "XPCServices", "Library"}
)

SpctlStatus = Literal["accepted", "rejected", "ad_hoc", "unknown"]


@dataclass(frozen=True)
class _ThinTargetPlan:
    rel_path: str
    arm64_offset: int
    arm64_size: int
    savings_bytes: int


@dataclass(frozen=True)
class _BundleInspection:
    summary: SlimAppSummary
    targets: tuple[_ThinTargetPlan, ...]
    excluded_sealed_targets: tuple[str, ...]
    baseline_codesign_valid: bool
    baseline_spctl_status: SpctlStatus
    has_detritus: bool
    stat_identity: StatIdentity | None
    deny_subcode: str | None = None


def parse_macho_fat_slices(data: bytes) -> list[tuple[int, int, int, int]]:
    """Parse Mach-O universal fat headers in pure Python without external CLI tools.

    Supports `FAT_MAGIC` (`0xCAFEBABE`), `FAT_CIGAM` (`0xBEBAFECA`),
    `FAT_MAGIC_64` (`0xCAFEBABF`), and `FAT_CIGAM_64` (`0xBFBAFECA`).
    Returns `(cputype, cpusubtype, offset, size)` tuples.
    """
    if len(data) < 8:
        return []
    magic_be = struct.unpack(">I", data[:4])[0]
    if magic_be == FAT_MAGIC:
        endian, is_64 = ">", False
    elif magic_be == FAT_CIGAM:
        endian, is_64 = "<", False
    elif magic_be == FAT_MAGIC_64:
        endian, is_64 = ">", True
    elif magic_be == FAT_CIGAM_64:
        endian, is_64 = "<", True
    else:
        return []

    nfat_arch = int(struct.unpack(f"{endian}I", data[4:8])[0])
    if nfat_arch < 1 or nfat_arch > _MAX_FAT_ARCH_ENTRIES:
        return []

    entry_size = 32 if is_64 else 20
    if 8 + (nfat_arch * entry_size) > len(data):
        return []

    entry_fmt = f"{endian}IIQQII" if is_64 else f"{endian}IIIII"
    slices: list[tuple[int, int, int, int]] = []
    pos = 8
    for _ in range(nfat_arch):
        unpacked = struct.unpack(entry_fmt, data[pos : pos + entry_size])
        cputype, cpusubtype, offset, size = (
            int(unpacked[0]),
            int(unpacked[1]),
            int(unpacked[2]),
            int(unpacked[3]),
        )
        slices.append((cputype, cpusubtype, offset, size))
        pos += entry_size
    return slices


def is_thin_arm64_header(data: bytes) -> bool:
    """Verify little-endian `MH_MAGIC_64` (`0xFEEDFACF`) + `CPU_TYPE_ARM64` and non-`arm64e`."""
    if len(data) < 8:
        return False
    magic, cputype = struct.unpack("<II", data[:8])
    if magic != MH_MAGIC_64 or cputype != CPU_TYPE_ARM64:
        return False
    if len(data) >= 12:
        cpusubtype = struct.unpack("<I", data[8:12])[0]
        if (cpusubtype & 0xFF) == CPU_SUBTYPE_ARM64E:
            return False
    return True


def _analyze_fat_slices(
    slices: Sequence[tuple[int, int, int, int]],
    *,
    file_size: int,
) -> tuple[tuple[int, int, int] | None, str | None]:
    """Validate slice set and return `((arm64_offset, arm64_size, intel_bytes), reject_reason)`."""
    if not slices:
        return None, "not_universal"

    arm64_slices: list[tuple[int, int, int, int]] = []
    intel_slices: list[tuple[int, int, int, int]] = []
    for sl in slices:
        cputype, cpusubtype, offset, size = sl
        if offset < 8 or size < 8 or offset + size > file_size:
            return None, "invalid_bounds"
        if cputype == CPU_TYPE_ARM64:
            if (cpusubtype & 0xFF) == CPU_SUBTYPE_ARM64E:
                return None, "arm64e"
            arm64_slices.append(sl)
        elif cputype in (CPU_TYPE_X86_64, CPU_TYPE_I386):
            intel_slices.append(sl)
        else:
            return None, "other_arch"

    if len(arm64_slices) != 1 or not intel_slices:
        return None, "not_universal"

    _, _, arm64_offset, arm64_size = arm64_slices[0]
    intel_bytes = sum(sl[3] for sl in intel_slices)
    if intel_bytes <= 0:
        return None, "not_universal"
    return (arm64_offset, arm64_size, intel_bytes), None


def _is_plain_hash_sealed_entry(entry: object) -> bool:
    """Return True unless `files2` entry exclusively seals executable code via `cdhash`."""
    if not isinstance(entry, dict):
        return True
    if "hash" in entry or "hash2" in entry:
        return True
    return "cdhash" not in entry


def _is_under_sealed_resource_dir(rel_parts: Sequence[str]) -> bool:
    return any(part in ("Resources", "_CodeSignature") for part in rel_parts[:-1])


def parse_code_resources_plain_sealed(bundle_root: Path) -> set[str]:
    """Discover root and nested `CodeResources` and return plain-hash sealed bundle paths.

    Inspects `Contents/_CodeSignature/CodeResources` and nested
    `Contents/{Frameworks,PlugIns,Helpers,XPCServices}/.../_CodeSignature/CodeResources`
    via `plistlib`, returning normalized relative paths inside `bundle_root` whose `files2`
    entries use plain file hashing (`hash`/`hash2`) rather than `cdhash`, plus all files
    under `Resources/` and `_CodeSignature/`.
    """
    contents_dir = bundle_root / "Contents"
    if contents_dir.is_symlink() or not contents_dir.is_dir():
        return set()

    plain_sealed: set[str] = set()
    code_resources_paths: list[Path] = []

    root_cr = contents_dir / "_CodeSignature" / "CodeResources"
    if root_cr.is_file() and not root_cr.is_symlink():
        code_resources_paths.append(root_cr)

    for dirpath, dirnames, filenames in os.walk(contents_dir, followlinks=False):
        cur_dir = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if not (cur_dir / d).is_symlink())
        rel_dir = cur_dir.relative_to(bundle_root)
        rel_parts = rel_dir.parts

        for fname in sorted(filenames):
            fpath = cur_dir / fname
            if fpath.is_symlink():
                continue
            rel_file = (rel_dir / fname).as_posix()
            if "Resources" in rel_parts or "_CodeSignature" in rel_parts:
                plain_sealed.add(posixpath.normpath(rel_file))

        if (
            cur_dir.name == "_CodeSignature"
            and "CodeResources" in filenames
            and cur_dir != contents_dir / "_CodeSignature"
        ):
            cr_candidate = cur_dir / "CodeResources"
            if (
                not cr_candidate.is_symlink()
                and cr_candidate.is_file()
                and len(rel_parts) >= 3
                and rel_parts[1] in _CODERESOURCES_SUBDIRS
            ):
                code_resources_paths.append(cr_candidate)

    for cr_path in code_resources_paths:
        try:
            plist_obj = plistlib.loads(cr_path.read_bytes())
        except (OSError, plistlib.InvalidFileException, ValueError) as exc:
            raise PolicyDeniedError(
                "코드 서명 보호 파일을 읽을 수 없어 앱 용량 줄이기를 중단했어요.",
                param="bundle_path",
                details={"subcode": SUBCODE_SLIM_SEAL_PROTECTED},
            ) from exc

        if not isinstance(plist_obj, dict):
            continue
        files2 = plist_obj.get("files2")
        if not isinstance(files2, dict):
            continue

        sealing_root_rel = cr_path.parent.parent.relative_to(bundle_root).as_posix()
        for raw_key, entry in files2.items():
            key = posixpath.normpath(str(raw_key).lstrip("/"))
            if not key or key == "." or key == ".." or key.startswith("../"):
                continue
            if _is_plain_hash_sealed_entry(entry):
                norm_rel = posixpath.normpath(f"{sealing_root_rel}/{key}")
                plain_sealed.add(norm_rel)

    return plain_sealed


def _cmd_env() -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "LC_ALL": "C",
        "LANG": "C",
    }


def _check_apple_silicon(host_arch: str | None) -> tuple[str, bool]:
    arch = host_arch if host_arch is not None else py_platform.machine()
    return arch, arch == "arm64"


def _default_app_roots(home_dir: Path | None) -> list[Path]:
    home = Path(canonicalize_firmlink_lexical(str((home_dir or Path.home()).expanduser())))
    return [Path("/Applications"), home / "Applications"]


def _resolve_allowed_roots(app_roots: Sequence[Path] | None, home_dir: Path | None) -> list[Path]:
    return list(app_roots) if app_roots is not None else _default_app_roots(home_dir)


def _discover_app_bundles(roots: Sequence[Path]) -> tuple[list[Path], bool]:
    """Scan depth-0 and depth-1 `.app` bundles; returns `(bundles, had_partial_error)`."""
    found: list[Path] = []
    seen: set[str] = set()
    partial = False
    for root in roots:
        if root.is_symlink() or not root.exists() or not root.is_dir():
            continue
        try:
            entries = sorted(os.scandir(root), key=lambda e: e.name.lower())
        except OSError:
            partial = True
            continue
        for entry in entries:
            entry_path = Path(entry.path)
            if entry.is_symlink():
                continue
            if entry.name.endswith(".app") and entry.is_dir(follow_symlinks=False):
                canon = canonicalize_firmlink_lexical(str(entry_path))
                if canon not in seen:
                    seen.add(canon)
                    found.append(entry_path)
                continue
            if entry.is_dir(follow_symlinks=False):
                try:
                    sub_entries = sorted(os.scandir(entry_path), key=lambda e: e.name.lower())
                except OSError:
                    partial = True
                    continue
                for sub in sub_entries:
                    if sub.is_symlink():
                        continue
                    if sub.name.endswith(".app") and sub.is_dir(follow_symlinks=False):
                        sub_path = Path(sub.path)
                        canon = canonicalize_firmlink_lexical(str(sub_path))
                        if canon not in seen:
                            seen.add(canon)
                            found.append(sub_path)
    return found, partial


def _read_info_plist(bundle_path: Path) -> tuple[str | None, str]:
    info_path = bundle_path / "Contents" / "Info.plist"
    fallback_name = bundle_path.stem
    if info_path.is_symlink() or not info_path.is_file():
        return None, fallback_name
    try:
        raw = plistlib.loads(info_path.read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None, fallback_name
    if not isinstance(raw, dict):
        return None, fallback_name
    bundle_id_val = raw.get("CFBundleIdentifier")
    bundle_id = str(bundle_id_val).strip() if isinstance(bundle_id_val, str) and bundle_id_val.strip() else None
    name_val = raw.get("CFBundleDisplayName") or raw.get("CFBundleName")
    name = str(name_val).strip() if isinstance(name_val, str) and name_val.strip() else fallback_name
    return bundle_id, name


def _is_apple_or_critical_bundle(bundle_id: str | None) -> bool:
    if not bundle_id:
        return False
    lower = bundle_id.strip().lower()
    return lower.startswith("com.apple.") or lower in SYSTEM_CRITICAL_BUNDLES


def _has_mas_receipt(bundle_path: Path) -> bool:
    receipt_dir = bundle_path / "Contents" / "_MASReceipt"
    return (receipt_dir / "receipt").exists() or receipt_dir.exists()


def _is_user_owned_with_writable_parent(bundle_path: Path, euid: int) -> bool:
    try:
        if not os.access(bundle_path.parent, os.W_OK):
            return False
        if os.lstat(bundle_path).st_uid != euid:
            return False
        for dirpath, dirnames, filenames in os.walk(bundle_path, followlinks=False):
            cur = Path(dirpath)
            for name in (*dirnames, *filenames):
                if os.lstat(cur / name).st_uid != euid:
                    return False
    except OSError:
        return False
    return True


def _load_rosetta_bundle_ids(home_dir: Path | None, rosetta_plist: Path | None = None) -> set[str]:
    home = home_dir or Path.home()
    plist_path = rosetta_plist or (
        home / "Library" / "Preferences" / "com.apple.LaunchServices" / "com.apple.LaunchServices.plist"
    )
    if plist_path.is_symlink() or not plist_path.is_file():
        return set()
    try:
        data = plistlib.loads(plist_path.read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError):
        return set()
    if not isinstance(data, dict):
        return set()
    raw_rosetta = data.get("LSArchitecturesForX86_64")
    ids: set[str] = set()
    if isinstance(raw_rosetta, Mapping):
        for key, val in raw_rosetta.items():
            if val:
                ids.add(str(key).strip().lower())
    elif isinstance(raw_rosetta, Sequence) and not isinstance(raw_rosetta, (str, bytes)):
        for item in raw_rosetta:
            if isinstance(item, str) and item.strip():
                ids.add(item.strip().lower())
    return ids


def _list_running_commands(runner: CommandRunner) -> tuple[bool, list[str]]:
    try:
        res = runner.run(
            ["/bin/ps", "-axww", "-o", "comm="],
            env=_cmd_env(),
            timeout_s=5.0,
            max_output_bytes=2 * 1024 * 1024,
        )
    except Exception:
        return False, []
    if res.timed_out or res.returncode != 0:
        return False, []
    lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    return True, lines


def _is_bundle_running(bundle_path: Path, running_comms: Sequence[str]) -> bool:
    prefixes = {
        str(bundle_path).rstrip("/"),
        canonicalize_firmlink_lexical(str(bundle_path)).rstrip("/"),
    }
    with contextlib.suppress(OSError):
        prefixes.add(os.path.realpath(bundle_path).rstrip("/"))
    for comm in running_comms:
        norm_comm = canonicalize_firmlink_lexical(comm)
        for pfx in prefixes:
            if comm == pfx or comm.startswith(pfx + "/") or norm_comm == pfx or norm_comm.startswith(pfx + "/"):
                return True
    return False


def _parse_team_identifier(output: str) -> tuple[str | None, bool]:
    team_id: str | None = None
    is_adhoc = False
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith("TeamIdentifier="):
            val = stripped.split("=", 1)[1].strip()
            if val and val.lower() != "not set":
                team_id = val
        elif "signature=adhoc" in stripped.lower() or "flags=0x2(adhoc)" in stripped.lower():
            is_adhoc = True
    return team_id, is_adhoc


def _inspect_codesign(bundle_path: Path, runner: CommandRunner) -> tuple[bool, bool, str | None, bool]:
    """Return `(valid_or_detritus_recoverable, has_detritus, team_identifier, is_adhoc)`."""
    dv_res = runner.run(
        ["/usr/bin/codesign", "-dv", "--verbose=2", str(bundle_path)],
        env=_cmd_env(),
        timeout_s=5.0,
        max_output_bytes=512 * 1024,
    )
    dv_out = f"{dv_res.stderr}\n{dv_res.stdout}"
    team_id, is_adhoc = _parse_team_identifier(dv_out)

    verify_res = runner.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle_path)],
        env=_cmd_env(),
        timeout_s=30.0,
        max_output_bytes=512 * 1024,
    )
    if verify_res.timed_out:
        return False, False, team_id, is_adhoc
    if verify_res.returncode == 0:
        return True, False, team_id, is_adhoc

    combined = f"{verify_res.stderr}\n{verify_res.stdout}".lower()
    if "detritus not allowed" in combined:
        return True, True, team_id, is_adhoc
    return False, False, team_id, is_adhoc


def _assess_spctl(
    bundle_path: Path,
    runner: CommandRunner,
    *,
    is_adhoc: bool,
    codesign_valid: bool,
) -> SpctlStatus:
    res = runner.run(
        ["/usr/sbin/spctl", "--assess", "--type", "execute", str(bundle_path)],
        env=_cmd_env(),
        timeout_s=20.0,
        max_output_bytes=256 * 1024,
    )
    if res.timed_out:
        return "unknown"
    if res.returncode == 0:
        return "accepted"
    combined = f"{res.stderr}\n{res.stdout}".lower()
    if is_adhoc or "ad-hoc" in combined or "adhoc" in combined:
        return "ad_hoc" if codesign_valid else "rejected"
    if res.returncode == 3:
        return "rejected"
    return "unknown"


def _spctl_parity_ok(baseline: SpctlStatus, post: SpctlStatus) -> bool:
    if post == "rejected":
        return False
    if baseline == "accepted":
        return post == "accepted"
    if baseline == "ad_hoc":
        return post in ("ad_hoc", "accepted")
    return baseline == "unknown"


def _bundle_total_bytes(bundle_path: Path) -> int:
    total = 0
    with contextlib.suppress(OSError):
        for dirpath, dirnames, filenames in os.walk(bundle_path, followlinks=False):
            cur = Path(dirpath)
            dirnames[:] = [d for d in dirnames if not (cur / d).is_symlink()]
            for fname in filenames:
                fpath = cur / fname
                if not fpath.is_symlink():
                    with contextlib.suppress(OSError):
                        total += int(os.lstat(fpath).st_size)
    return total


def _app_id_for_path(bundle_path: Path) -> str:
    canon = canonicalize_firmlink_lexical(str(bundle_path))
    return f"slim-{hashlib.sha256(canon.encode('utf-8')).hexdigest()[:12]}"


def _read_fat_header_bytes(file_path: Path) -> bytes:
    with open(file_path, "rb") as fh:
        return fh.read(_FAT_HEADER_READ_BYTES)


def _scan_bundle_macho_targets(
    bundle_path: Path,
    plain_sealed: set[str],
) -> tuple[list[_ThinTargetPlan], list[str], int]:
    """Scan `Contents/` for universal Mach-O binaries, enforcing seal & `arm64e` exclusions."""
    contents_dir = bundle_path / "Contents"
    targets: list[_ThinTargetPlan] = []
    excluded_sealed: list[str] = []
    arm64e_excluded = 0

    for dirpath, dirnames, filenames in os.walk(contents_dir, followlinks=False):
        cur = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if not (cur / d).is_symlink())
        rel_dir = cur.relative_to(bundle_path)
        for fname in sorted(filenames):
            fpath = cur / fname
            if fpath.is_symlink() or not fpath.is_file():
                continue
            try:
                fsize = int(os.lstat(fpath).st_size)
            except OSError:
                continue
            if fsize < 28:
                continue
            try:
                head = _read_fat_header_bytes(fpath)
            except OSError:
                continue
            slices = parse_macho_fat_slices(head)
            if not slices:
                continue

            rel_path = posixpath.normpath((rel_dir / fname).as_posix())
            rel_parts = Path(rel_path).parts
            if rel_path in plain_sealed or _is_under_sealed_resource_dir(rel_parts):
                excluded_sealed.append(rel_path)
                continue

            selected, reject_reason = _select_and_track_slices(slices, fsize)
            if reject_reason == "arm64e":
                arm64e_excluded += 1
                continue
            if selected is None:
                continue
            arm64_offset, arm64_size, intel_bytes = selected
            targets.append(
                _ThinTargetPlan(
                    rel_path=rel_path,
                    arm64_offset=arm64_offset,
                    arm64_size=arm64_size,
                    savings_bytes=intel_bytes,
                )
            )

    return targets, excluded_sealed, arm64e_excluded


def _select_and_track_slices(
    slices: Sequence[tuple[int, int, int, int]],
    file_size: int,
) -> tuple[tuple[int, int, int] | None, str | None]:
    return _analyze_fat_slices(slices, file_size=file_size)


def _inspect_bundle(
    bundle_path: Path,
    *,
    euid: int,
    rosetta_ids: set[str],
    running_ok: bool,
    running_comms: Sequence[str],
    runner: CommandRunner,
    validator: PathValidator,
    allowed_roots: Sequence[Path],
) -> _BundleInspection:
    validated_path = validator.validate_path(
        bundle_path,
        scope="app_bundle",
        allowed_roots=allowed_roots,
        allow_missing_leaf=False,
        allow_dirs=True,
    )
    app_id = _app_id_for_path(validated_path)
    bundle_id, name = _read_info_plist(validated_path)
    total_bytes = _bundle_total_bytes(validated_path)

    def _ineligible(
        reason_ko: str,
        *,
        team_id: str | None = None,
        sealed_count: int = 0,
        arm64e_count: int = 0,
        targets_count: int = 0,
        savings: int = 0,
        excluded_sealed: tuple[str, ...] = (),
        codesign_valid: bool = False,
        spctl_status: SpctlStatus = "unknown",
        has_detritus: bool = False,
        deny_subcode: str | None = None,
    ) -> _BundleInspection:
        return _BundleInspection(
            summary=SlimAppSummary(
                app_id=app_id,
                name=name,
                bundle_id=bundle_id,
                bundle_path=str(validated_path),
                team_identifier=team_id,
                total_bytes=total_bytes,
                estimated_savings_bytes=savings,
                mach_o_targets=targets_count,
                sealed_excluded_targets=sealed_count,
                arm64e_excluded_targets=arm64e_count,
                eligible=False,
                ineligible_reason_ko=reason_ko,
            ),
            targets=(),
            excluded_sealed_targets=excluded_sealed,
            baseline_codesign_valid=codesign_valid,
            baseline_spctl_status=spctl_status,
            has_detritus=has_detritus,
            stat_identity=None,
            deny_subcode=deny_subcode,
        )

    contents_dir = validated_path / "Contents"
    if validated_path.suffix.lower() != ".app" or contents_dir.is_symlink() or not contents_dir.is_dir():
        return _ineligible("유효한 macOS 앱이 아니에요.")

    if _is_apple_or_critical_bundle(bundle_id):
        return _ineligible("Apple 기본 앱과 시스템 보호 앱은 용량을 줄일 수 없어요.")

    if _has_mas_receipt(validated_path):
        return _ineligible("App Store에서 설치한 앱은 서명 보호를 위해 제외했어요.")

    if not _is_user_owned_with_writable_parent(validated_path, euid):
        return _ineligible("현재 사용자 소유가 아니거나 상위 폴더에 쓰기 권한이 없어 제외했어요.")

    if bundle_id and bundle_id.strip().lower() in rosetta_ids:
        return _ineligible("Rosetta 실행으로 설정된 앱은 용량을 줄이지 않아요.")

    if not running_ok or _is_bundle_running(validated_path, running_comms):
        return _ineligible(
            "앱이 현재 실행 중이에요. 종료한 뒤 다시 시도해 주세요.",
            deny_subcode=SUBCODE_APP_RUNNING,
        )

    plain_sealed = parse_code_resources_plain_sealed(validated_path)
    targets, excluded_sealed, arm64e_excluded = _scan_bundle_macho_targets(validated_path, plain_sealed)
    savings = sum(t.savings_bytes for t in targets)

    codesign_ok, has_detritus, team_id, is_adhoc = _inspect_codesign(validated_path, runner)
    if not codesign_ok:
        return _ineligible(
            "기존 코드 서명 검증을 통과하지 못해 용량을 줄일 수 없어요.",
            team_id=team_id,
            sealed_count=len(excluded_sealed),
            arm64e_count=arm64e_excluded,
            targets_count=len(targets),
            savings=savings,
            excluded_sealed=tuple(excluded_sealed),
            codesign_valid=False,
        )

    spctl_status = _assess_spctl(
        validated_path,
        runner,
        is_adhoc=is_adhoc,
        codesign_valid=codesign_ok,
    )
    if spctl_status == "rejected":
        return _ineligible(
            "Apple 보안 평가에서 거부된 앱이라 용량을 줄일 수 없어요.",
            team_id=team_id,
            sealed_count=len(excluded_sealed),
            arm64e_count=arm64e_excluded,
            targets_count=len(targets),
            savings=savings,
            excluded_sealed=tuple(excluded_sealed),
            codesign_valid=codesign_ok,
            spctl_status=spctl_status,
            has_detritus=has_detritus,
        )

    if not targets:
        if excluded_sealed:
            return _ineligible(
                "모든 유니버설 실행 파일이 일반 해시 서명으로 보호되어 있어 제외했어요.",
                team_id=team_id,
                sealed_count=len(excluded_sealed),
                arm64e_count=arm64e_excluded,
                excluded_sealed=tuple(excluded_sealed),
                codesign_valid=codesign_ok,
                spctl_status=spctl_status,
                has_detritus=has_detritus,
                deny_subcode=SUBCODE_SLIM_SEAL_PROTECTED,
            )
        if arm64e_excluded > 0:
            return _ineligible(
                "arm64e 포인터 인증 바이너리만 포함되어 있어 안전을 위해 제외했어요.",
                team_id=team_id,
                arm64e_count=arm64e_excluded,
                codesign_valid=codesign_ok,
                spctl_status=spctl_status,
                has_detritus=has_detritus,
            )
        return _ineligible(
            "제거할 Intel 코드가 없는 단일 아키텍처 앱이에요.",
            team_id=team_id,
            codesign_valid=codesign_ok,
            spctl_status=spctl_status,
            has_detritus=has_detritus,
        )

    summary = SlimAppSummary(
        app_id=app_id,
        name=name,
        bundle_id=bundle_id,
        bundle_path=str(validated_path),
        team_identifier=team_id,
        total_bytes=total_bytes,
        estimated_savings_bytes=savings,
        mach_o_targets=len(targets),
        sealed_excluded_targets=len(excluded_sealed),
        arm64e_excluded_targets=arm64e_excluded,
        eligible=True,
        ineligible_reason_ko=None,
    )
    return _BundleInspection(
        summary=summary,
        targets=tuple(targets),
        excluded_sealed_targets=tuple(excluded_sealed),
        baseline_codesign_valid=codesign_ok,
        baseline_spctl_status=spctl_status,
        has_detritus=has_detritus,
        stat_identity=capture_stat_identity(validated_path),
    )


def list_slimmable_apps(
    state: DahriAppState,
    *,
    app_roots: Sequence[Path] | None = None,
    runner: CommandRunner | None = None,
    host_arch: str | None = None,
    home_dir: Path | None = None,
    rosetta_plist: Path | None = None,
    euid: int | None = None,
    now: datetime | None = None,
) -> SlimInventoryResponse:
    """List `.app` bundles and estimate Apple Silicon universal slimming savings."""
    del state  # Signature matches router dispatch; DB unused during read-only inventory.
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    arch, is_arm64 = _check_apple_silicon(host_arch)
    if not is_arm64:
        return SlimInventoryResponse(
            host_arch=arch,
            is_apple_silicon=False,
            scan_status="complete",
            apps=[],
            scanned_at=ts,
        )

    effective_euid = int(os.geteuid() if euid is None else euid)
    if effective_euid == 0:
        return SlimInventoryResponse(
            host_arch=arch,
            is_apple_silicon=True,
            scan_status="partial",
            apps=[],
            scanned_at=ts,
        )

    active_runner = runner or RealCommandRunner()
    allowed_roots = _resolve_allowed_roots(app_roots, home_dir)
    validator = PathValidator(home_dir=home_dir)
    bundles, partial = _discover_app_bundles(allowed_roots)
    rosetta_ids = _load_rosetta_bundle_ids(home_dir, rosetta_plist)
    running_ok, running_comms = _list_running_commands(active_runner)
    if not running_ok:
        partial = True

    summaries: list[SlimAppSummary] = []
    for bundle_path in bundles:
        try:
            inspection = _inspect_bundle(
                bundle_path,
                euid=effective_euid,
                rosetta_ids=rosetta_ids,
                running_ok=running_ok,
                running_comms=running_comms,
                runner=active_runner,
                validator=validator,
                allowed_roots=allowed_roots,
            )
            summaries.append(inspection.summary)
        except DahriError as exc:
            bundle_id, name = _read_info_plist(bundle_path)
            summaries.append(
                SlimAppSummary(
                    app_id=_app_id_for_path(bundle_path),
                    name=name,
                    bundle_id=bundle_id,
                    bundle_path=str(bundle_path),
                    eligible=False,
                    ineligible_reason_ko=exc.message,
                )
            )
        except OSError:
            partial = True

    summaries.sort(
        key=lambda s: (not s.eligible, -s.estimated_savings_bytes, s.name.lower()),
    )
    return SlimInventoryResponse(
        host_arch=arch,
        is_apple_silicon=True,
        scan_status="partial" if partial else "complete",
        apps=summaries,
        scanned_at=ts,
    )


def plan_app_slim(
    state: DahriAppState,
    req: SlimPlanRequest,
    *,
    app_roots: Sequence[Path] | None = None,
    runner: CommandRunner | None = None,
    host_arch: str | None = None,
    home_dir: Path | None = None,
    rosetta_plist: Path | None = None,
    euid: int | None = None,
    now: datetime | None = None,
) -> SlimPlanResponse:
    """Inspect a candidate `.app` bundle, compute exact savings, and mint a single-use plan."""
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    arch, is_arm64 = _check_apple_silicon(host_arch)
    if not is_arm64:
        raise PolicyDeniedError(
            f"Apple Silicon 환경에서만 앱 용량 줄이기를 사용할 수 있어요: {arch}",
            param="host_arch",
        )

    effective_euid = int(os.geteuid() if euid is None else euid)
    if effective_euid == 0:
        raise PolicyDeniedError("관리자 권한으로는 앱 용량 줄이기를 실행할 수 없어요.", param="bundle_path")

    active_runner = runner or RealCommandRunner()
    allowed_roots = _resolve_allowed_roots(app_roots, home_dir)
    validator = PathValidator(home_dir=home_dir)
    rosetta_ids = _load_rosetta_bundle_ids(home_dir, rosetta_plist)
    running_ok, running_comms = _list_running_commands(active_runner)

    inspection = _inspect_bundle(
        Path(req.bundle_path),
        euid=effective_euid,
        rosetta_ids=rosetta_ids,
        running_ok=running_ok,
        running_comms=running_comms,
        runner=active_runner,
        validator=validator,
        allowed_roots=allowed_roots,
    )
    if not inspection.summary.eligible or inspection.stat_identity is None:
        details = {"subcode": inspection.deny_subcode} if inspection.deny_subcode else None
        raise PolicyDeniedError(
            inspection.summary.ineligible_reason_ko or "선택한 앱은 용량을 줄일 수 없어요.",
            param="bundle_path",
            details=details,
        )

    slim_targets = [t.rel_path for t in inspection.targets]
    excluded_sealed = list(inspection.excluded_sealed_targets)
    payload = {
        "app_id": inspection.summary.app_id,
        "bundle_path": inspection.summary.bundle_path,
        "bundle_id": inspection.summary.bundle_id,
        "team_identifier": inspection.summary.team_identifier,
        "baseline_codesign_valid": inspection.baseline_codesign_valid,
        "baseline_spctl_status": inspection.baseline_spctl_status,
        "has_detritus": inspection.has_detritus,
        "expected_stat": inspection.stat_identity.model_dump(mode="json"),
        "slim_targets": [
            {
                "rel_path": t.rel_path,
                "arm64_offset": t.arm64_offset,
                "arm64_size": t.arm64_size,
                "savings_bytes": t.savings_bytes,
            }
            for t in inspection.targets
        ],
        "excluded_sealed_targets": excluded_sealed,
        "estimated_savings_bytes": inspection.summary.estimated_savings_bytes,
    }
    plan_id, grant = state.maintenance_plans.create_plan(
        domain="slim",
        scan_status="complete",
        target_paths=[f"{inspection.summary.bundle_path}/{rel}" for rel in slim_targets],
        payload=payload,
        total_bytes=inspection.summary.estimated_savings_bytes,
        now=ts,
    )
    return SlimPlanResponse(
        plan_id=plan_id,
        app=inspection.summary,
        slim_targets=slim_targets,
        excluded_sealed_targets=excluded_sealed,
        baseline_codesign_valid=inspection.baseline_codesign_valid,
        baseline_spctl_status=inspection.baseline_spctl_status,
        estimated_savings_bytes=inspection.summary.estimated_savings_bytes,
        approval_grant=grant,
        generated_at=ts,
    )


def _create_same_volume_staging_dir(state: DahriAppState, bundle_path: Path, expected_dev: int) -> Path:
    """Create staging dir on the exact same `st_dev` as `bundle_path` for `RENAME_SWAP`."""
    state.config.ensure_data_dirs()
    candidate_parent = state.config.tmp_dir
    try:
        tmp_dev = int(os.stat(candidate_parent).st_dev)
    except OSError:
        tmp_dev = -1
    stage_parent = candidate_parent if tmp_dev == expected_dev else bundle_path.parent
    return Path(tempfile.mkdtemp(prefix=".dahri-slim-stage-", dir=str(stage_parent)))


def _extract_thin_arm64_file(
    target_file: Path,
    *,
    expected_offset: int,
    expected_size: int,
) -> None:
    """Extract only the `arm64` slice inside the cloned bundle via `O_CREAT | O_EXCL | O_NOFOLLOW`."""
    if target_file.is_symlink() or not target_file.is_file():
        raise PolicyDeniedError(
            f"안전하지 않은 파일 형식이어서 앱 용량 줄이기를 중단했어요: {target_file.name}",
            param="path",
        )
    st = os.lstat(target_file)
    orig_mode = stat_mod.S_IMODE(st.st_mode)
    fsize = int(st.st_size)

    head = _read_fat_header_bytes(target_file)
    slices = parse_macho_fat_slices(head)
    selected, reject_reason = _analyze_fat_slices(slices, file_size=fsize)
    if selected is None or reject_reason is not None:
        raise PolicyDeniedError(
            f"복제본의 바이너리 구조가 안전 기준과 달라 중단했어요: {target_file.name}",
            param="path",
        )
    arm64_offset, arm64_size, _ = selected
    if arm64_offset != expected_offset or arm64_size != expected_size:
        raise PolicyDeniedError(
            f"계획과 다른 바이너리 오프셋이 감지되어 중단했어요: {target_file.name}",
            param="path",
        )

    tmp_name = f".{target_file.name}.dahri-slim-{secrets.token_hex(6)}"
    tmp_path = target_file.parent / tmp_name
    open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_path, open_flags, 0o600)
    written = 0
    try:
        try:
            with open(target_file, "rb") as src_fh:
                src_fh.seek(arm64_offset)
                remaining = arm64_size
                while remaining > 0:
                    chunk = src_fh.read(min(_SLICE_COPY_CHUNK_BYTES, remaining))
                    if not chunk:
                        break
                    mv = memoryview(chunk)
                    while mv:
                        n = os.write(fd, mv)
                        written += n
                        mv = mv[n:]
                    remaining -= len(chunk)
            os.fsync(fd)
        finally:
            os.close(fd)

        if written != arm64_size:
            raise InternalDahriError(
                f"추출한 arm64 슬라이스 크기가 일치하지 않아 중단했어요: {target_file.name}"
            )
        with open(tmp_path, "rb") as check_fh:
            thin_head = check_fh.read(12)
        if not is_thin_arm64_header(thin_head):
            raise PolicyDeniedError(
                f"추출 결과가 유효한 단일 arm64 Mach-O 헤더가 아니에요: {target_file.name}",
                param="path",
            )
        os.chmod(tmp_path, orig_mode)
        os.replace(tmp_path, target_file)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def _resolve_selected_targets(
    req: MaintenanceExecuteRequest,
    *,
    app_id: str,
    bundle_path: Path,
    planned_targets: Sequence[_ThinTargetPlan],
    excluded_sealed: set[str],
    plain_sealed_now: set[str],
) -> list[_ThinTargetPlan]:
    if not req.selected_item_ids or set(req.selected_item_ids) <= {app_id, str(bundle_path)}:
        selected = list(planned_targets)
    else:
        by_rel = {t.rel_path: t for t in planned_targets}
        selected = []
        for item_id in req.selected_item_ids:
            if item_id in (app_id, str(bundle_path)):
                return list(planned_targets)
            norm_item = posixpath.normpath(item_id.lstrip("/"))
            if norm_item in excluded_sealed or norm_item in plain_sealed_now:
                raise PolicyDeniedError(
                    f"일반 해시 서명으로 보호된 파일은 용량을 줄일 수 없어요: {norm_item}",
                    param="selected_item_ids",
                    details={"subcode": SUBCODE_SLIM_SEAL_PROTECTED},
                )
            if norm_item not in by_rel:
                raise ValidationDahriError(
                    f"승인된 앱 용량 줄이기 계획에 포함되지 않은 대상이에요: {item_id}",
                    param="selected_item_ids",
                )
            selected.append(by_rel[norm_item])

    for target in selected:
        if target.rel_path in plain_sealed_now:
            raise PolicyDeniedError(
                f"서명 보호 대상 파일이 감지되어 앱 용량 줄이기를 중단했어요: {target.rel_path}",
                param="selected_item_ids",
                details={"subcode": SUBCODE_SLIM_SEAL_PROTECTED},
            )
    return selected


def execute_app_slim(
    state: DahriAppState,
    req: MaintenanceExecuteRequest,
    *,
    app_roots: Sequence[Path] | None = None,
    runner: CommandRunner | None = None,
    host_arch: str | None = None,
    home_dir: Path | None = None,
    rosetta_plist: Path | None = None,
    euid: int | None = None,
    now: datetime | None = None,
) -> MaintenanceExecuteResponse:
    """Execute the 7-step atomic universal app slimming transaction."""
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    claimed = state.maintenance_plans.claim_approval_token(
        plan_id=req.plan_id,
        domain="slim",
        approval_token=req.approval_token,
        now=ts,
    )
    payload = claimed["payload"]
    bundle_path = Path(payload["bundle_path"])
    expected_stat = StatIdentity.model_validate(payload["expected_stat"])
    expected_team_id: str | None = payload.get("team_identifier")
    baseline_spctl: SpctlStatus = payload.get("baseline_spctl_status", "unknown")
    has_detritus = bool(payload.get("has_detritus", False))
    app_id = str(payload.get("app_id") or _app_id_for_path(bundle_path))
    excluded_sealed = set(payload.get("excluded_sealed_targets") or [])
    planned_targets = [
        _ThinTargetPlan(
            rel_path=str(t["rel_path"]),
            arm64_offset=int(t["arm64_offset"]),
            arm64_size=int(t["arm64_size"]),
            savings_bytes=int(t["savings_bytes"]),
        )
        for t in payload.get("slim_targets", [])
    ]

    staging_dir: Path | None = None
    active_runner = runner or RealCommandRunner()
    allowed_roots = _resolve_allowed_roots(app_roots, home_dir)
    validator = PathValidator(home_dir=home_dir)

    try:
        # Step 1: Re-verify host, root, ownership, Rosetta, running state, TOCTOU, seal & baseline codesign
        arch, is_arm64 = _check_apple_silicon(host_arch)
        if not is_arm64:
            raise PolicyDeniedError(
                f"Apple Silicon 환경에서만 앱 용량 줄이기를 실행할 수 있어요: {arch}",
                param="host_arch",
            )
        effective_euid = int(os.geteuid() if euid is None else euid)
        if effective_euid == 0:
            raise PolicyDeniedError("관리자 권한으로는 앱 용량 줄이기를 실행할 수 없어요.", param="bundle_path")

        validated_bundle = validator.validate_path(
            bundle_path,
            scope="app_bundle",
            allowed_roots=allowed_roots,
            allow_missing_leaf=False,
            allow_dirs=True,
        )
        bundle_id, _ = _read_info_plist(validated_bundle)
        if _is_apple_or_critical_bundle(bundle_id) or _has_mas_receipt(validated_bundle):
            raise PolicyDeniedError("시스템 보호 또는 App Store 앱은 용량을 줄일 수 없어요.", param="bundle_path")
        if not _is_user_owned_with_writable_parent(validated_bundle, effective_euid):
            raise PolicyDeniedError(
                "소유권 또는 상위 폴더 쓰기 권한이 변경되어 앱 용량 줄이기를 중단했어요.",
                param="bundle_path",
            )
        rosetta_ids = _load_rosetta_bundle_ids(home_dir, rosetta_plist)
        if bundle_id and bundle_id.strip().lower() in rosetta_ids:
            raise PolicyDeniedError("Rosetta 설정이 켜져 있어 앱 용량 줄이기를 중단했어요.", param="bundle_path")

        running_ok, running_comms = _list_running_commands(active_runner)
        if not running_ok or _is_bundle_running(validated_bundle, running_comms):
            raise PolicyDeniedError(
                "앱이 현재 실행 중이에요. 앱을 종료한 뒤 다시 시도해 주세요.",
                param="bundle_path",
                details={"subcode": SUBCODE_APP_RUNNING},
            )

        verify_stat_identity(validated_bundle, expected_stat)
        plain_sealed_now = parse_code_resources_plain_sealed(validated_bundle)
        selected_targets = _resolve_selected_targets(
            req,
            app_id=app_id,
            bundle_path=validated_bundle,
            planned_targets=planned_targets,
            excluded_sealed=excluded_sealed,
            plain_sealed_now=plain_sealed_now,
        )
        if not selected_targets:
            raise ValidationDahriError("용량을 줄일 실행 파일이 선택되지 않았어요.", param="selected_item_ids")

        orig_cs_ok, orig_detritus, orig_team, _ = _inspect_codesign(validated_bundle, active_runner)
        if not orig_cs_ok or orig_team != expected_team_id:
            raise PolicyDeniedError(
                "원래 앱의 코드 서명 상태가 바뀌어 용량 줄이기를 중단했어요.",
                param="bundle_path",
            )
        has_detritus = has_detritus or orig_detritus

        # Step 2: Same-volume APFS clone via `ditto --clone`
        staging_dir = _create_same_volume_staging_dir(state, validated_bundle, expected_stat.dev)
        staged_app = staging_dir / validated_bundle.name
        clone_res = active_runner.run(
            ["/usr/bin/ditto", "--clone", str(validated_bundle), str(staged_app)],
            env=_cmd_env(),
            timeout_s=60.0,
            max_output_bytes=512 * 1024,
        )
        if clone_res.timed_out or clone_res.returncode != 0 or not staged_app.is_dir():
            raise InternalDahriError("앱을 복제하지 못해 안전하게 중단했어요.")

        # Step 3: Strip detritus xattrs safely ONLY inside the clone and re-verify strict signature
        if has_detritus:
            for xattr_name in ("com.apple.FinderInfo", "com.apple.ResourceFork"):
                xres = active_runner.run(
                    ["/usr/bin/xattr", "-rsd", xattr_name, str(staged_app)],
                    env=_cmd_env(),
                    timeout_s=15.0,
                    max_output_bytes=256 * 1024,
                )
                if xres.timed_out or xres.returncode != 0:
                    raise PolicyDeniedError(
                        "복제본의 확장 속성을 정리하지 못해 앱 용량 줄이기를 중단했어요.",
                        param="bundle_path",
                    )
            pre_cs_res = active_runner.run(
                ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(staged_app)],
                env=_cmd_env(),
                timeout_s=30.0,
                max_output_bytes=512 * 1024,
            )
            if pre_cs_res.timed_out or pre_cs_res.returncode != 0:
                raise PolicyDeniedError(
                    "확장 속성을 정리한 뒤에도 코드 서명 검증을 통과하지 못해 중단했어요.",
                    param="bundle_path",
                )

        # Step 4: Extract arm64 slices inside the clone with O_CREAT | O_EXCL | O_NOFOLLOW
        reclaimed_bytes = 0
        for target in selected_targets:
            _extract_thin_arm64_file(
                staged_app / target.rel_path,
                expected_offset=target.arm64_offset,
                expected_size=target.arm64_size,
            )
            reclaimed_bytes += target.savings_bytes

        # Step 5: Verify thinned clone: thin arm64 headers + strict codesign + TeamIdentifier + spctl parity
        for target in selected_targets:
            thinned_path = staged_app / target.rel_path
            with open(thinned_path, "rb") as fh:
                if not is_thin_arm64_header(fh.read(12)):
                    raise PolicyDeniedError(
                        f"용량을 줄인 뒤 arm64 실행 파일을 확인하지 못했어요: {target.rel_path}",
                        param="bundle_path",
                    )

        post_cs_ok, post_detritus, post_team, post_adhoc = _inspect_codesign(staged_app, active_runner)
        if not post_cs_ok or post_detritus or post_team != expected_team_id:
            raise PolicyDeniedError(
                "복제본의 코드 서명 또는 개발사 식별자가 원래 앱과 달라 중단했어요.",
                param="bundle_path",
            )

        post_spctl = _assess_spctl(
            staged_app,
            active_runner,
            is_adhoc=post_adhoc,
            codesign_valid=post_cs_ok,
        )
        if not _spctl_parity_ok(baseline_spctl, post_spctl):
            raise PolicyDeniedError(
                "용량을 줄인 뒤 Apple 보안 등급이 낮아져 교체를 중단했어요.",
                param="bundle_path",
            )

        # Step 6: Re-verify TOCTOU stat identity and not-running immediately before atomic swap
        verify_stat_identity(validated_bundle, expected_stat)
        running_ok_pre_swap, running_comms_pre_swap = _list_running_commands(active_runner)
        if not running_ok_pre_swap or _is_bundle_running(validated_bundle, running_comms_pre_swap):
            raise PolicyDeniedError(
                "교체 직전에 앱이 실행되어 안전을 위해 중단했어요.",
                param="bundle_path",
                details={"subcode": SUBCODE_APP_RUNNING},
            )

        # Step 7: Atomic same-volume RENAME_SWAP + Finder Trash of original via PlatformAdapter
        swap_res = state.platform.swap_app_bundle(
            staged_app,
            validated_bundle,
            expected_dev=expected_stat.dev,
            expected_ino=expected_stat.ino,
            expected_mtime_ns=expected_stat.mtime_ns,
        )
        trash_path_raw = swap_res.get("trash_path")
        trash_path = str(trash_path_raw) if trash_path_raw else None

        audit_id = state.maintenance_plans.record_audit_entry(
            plan_id=req.plan_id,
            domain="slim",
            action_id=app_id,
            target_path=str(validated_bundle),
            outcome="swapped",
            bytes_reclaimed=reclaimed_bytes,
            trash_path=trash_path,
            detail={
                "team_identifier": expected_team_id,
                "baseline_spctl": baseline_spctl,
                "post_spctl": post_spctl,
                "targets_slimmed": [t.rel_path for t in selected_targets],
            },
            executed_at=ts,
        )
        publish_maintenance_ledger_committed(
            state,
            domain="slim",
            plan_id=req.plan_id,
            total_bytes_reclaimed=reclaimed_bytes,
        )
        return MaintenanceExecuteResponse(
            plan_id=req.plan_id,
            domain="slim",
            results=[
                MaintenanceExecutionItemResult(
                    item_id=app_id,
                    path=str(validated_bundle),
                    outcome="swapped",
                    bytes_reclaimed=reclaimed_bytes,
                    trash_path=trash_path,
                    detail_ko="Intel 코드를 안전하게 덜어내고 서명을 확인한 뒤 교체했어요.",
                )
            ],
            total_bytes_reclaimed=reclaimed_bytes,
            quarantine_batch_id=None,
            undoable=False,
            restore_guidance_ko="기존 유니버설 앱은 Finder 휴지통으로 옮겼어요. 필요할 때 휴지통에서 복원할 수 있어요.",
            audit_ids=[audit_id],
            executed_at=ts,
        )
    except Exception as exc:
        outcome = "blocked" if isinstance(exc, PolicyDeniedError) else "failed"
        error_code = exc.code if isinstance(exc, DahriError) else "E_INTERNAL"
        state.maintenance_plans.record_audit_entry(
            plan_id=req.plan_id,
            domain="slim",
            action_id=app_id,
            target_path=str(bundle_path),
            outcome=outcome,
            bytes_reclaimed=0,
            error_code=error_code,
            detail={"reason": str(exc)},
            executed_at=ts,
        )
        raise
    finally:
        if staging_dir is not None:
            shutil.rmtree(staging_dir, ignore_errors=True)


__all__ = [
    "CPU_SUBTYPE_ARM64E",
    "CPU_TYPE_ARM64",
    "CPU_TYPE_I386",
    "CPU_TYPE_X86_64",
    "FAT_CIGAM",
    "FAT_CIGAM_64",
    "FAT_MAGIC",
    "FAT_MAGIC_64",
    "MH_MAGIC_64",
    "execute_app_slim",
    "is_thin_arm64_header",
    "list_slimmable_apps",
    "parse_code_resources_plain_sealed",
    "parse_macho_fat_slices",
    "plan_app_slim",
]
