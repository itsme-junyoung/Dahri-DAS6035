"""Clean-room macOS application uninstaller inventory, 8-step remnant planner, and safe executor."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import plistlib
import re
import stat as stat_mod
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dahri_core.care import installer_macos as care_installer_macos
from dahri_core.care import installers as care_installers
from dahri_core.db.connection import Database
from dahri_core.errors import (
    SUBCODE_APP_RUNNING,
    SUBCODE_NOT_FOUND,
    SUBCODE_SCAN_PARTIAL,
    SUBCODE_SIBLING_BLOCKED,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.schemas import (
    FsWatchEvent,
    PersonalGroup,
    PersonalReviewItem,
)

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState
from dahri_core.maintenance.path_validator import (
    PathValidator,
    canonicalize_firmlink_lexical,
    capture_stat_identity,
    verify_stat_identity,
)
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.maintenance.protection import (
    APPLE_UNINSTALLABLE_APPS,
    DATA_PROTECTED_BUNDLES,
    PRESERVED_PLIST_PREFIXES,
    SYSTEM_CRITICAL_BUNDLES,
    is_protected_cache_name,
    match_official_uninstaller_rule,
)
from dahri_core.maintenance.schemas import (
    ExplanationTuple,
    HistoricalOrphanGroup,
    HistoricalOrphanItem,
    HistoricalOrphanProtectedItem,
    HistoricalOrphanScanResponse,
    InstalledAppSummary,
    MaintenanceCandidateItem,
    MaintenanceExecuteResponse,
    MaintenanceExecutionItemResult,
    ScanStatus,
    StatIdentity,
    UninstallBucketKind,
    UninstallExecuteRequest,
    UninstallInventoryResponse,
    UninstallPlanRequest,
    UninstallPlanResponse,
    UninstallRemnantBucket,
)
from dahri_core.steward.contracts import (
    CommandRunner,
    RealCommandRunner,
    build_clean_cli_env,
    resolve_verified_binary,
)

BREW_CASK_TOKEN_RE = re.compile(r"^[A-Za-z0-9._+-]+$")
_MAX_PLIST_BYTES = 1_048_576
_MAX_CONFIG_BYTES = 1_048_576
_MAX_SIZE_WALK_ENTRIES = 4_096
TRASH_SENTINEL_DEBOUNCE_S = 2.0
TRASH_SENTINEL_MIN_BYTES = 10 * 1024 * 1024  # 10 MiB
_LSAPPINFO_BUNDLE_RE = re.compile(r'bundleID="([^"]+)"')

_BUCKET_LABELS_KO: dict[UninstallBucketKind, str] = {
    "own": "앱 본체",
    "with_data": "함께 정리할 캐시·설정",
    "keep_data": "기본 유지 데이터",
    "review_only_system_files": "검토 전용 시스템 파일",
}

# Preselect holdback paths always routed to `keep_data` (never auto-selected)
_VM_HOLDBACK_TOKENS: tuple[str, ...] = (
    "whisky",
    "utm",
    "virtualbuddy",
    "crossover",
    "parallels",
    "vmware",
    "virtualbox",
)
_BROWSER_PROFILE_TOKENS: tuple[str, ...] = (
    "google/chrome",
    "firefox",
    "arc",
    "brave",
    "microsoft edge",
    "vivaldi",
    "opera",
    "orion",
    "zen",
    "safari",
)
_ML_APP_HOLDBACK_TOKENS: tuple[str, ...] = (
    "lm-studio",
    "lm studio",
    "com.lmstudio.app",
    ".lmstudio",
)
_CHANNEL_SUFFIX_RE = re.compile(
    r"(?:[\s._-]+(?:nightly|beta|alpha|canary|dev|insiders|preview|rc\d*|\d+(?:\.\d+)*))+$",
    re.IGNORECASE,
)
_GENERIC_VENDOR_PARTS: frozenset[str] = frozenset(
    {"com", "org", "io", "net", "app", "dev", "me", "co", "ai", "kr"}
)
_GENERIC_HOSTING_VENDORS: frozenset[str] = frozenset(
    {"apple", "github", "gitlab", "bitbucket", "electron", "tauri"}
)

_SHELL_AND_AI_CONFIG_PATHS: tuple[str, ...] = (
    ".zshrc",
    ".zprofile",
    ".zshenv",
    ".bashrc",
    ".bash_profile",
    ".profile",
    ".config/fish/config.fish",
    ".aliases",
    ".exports",
    ".functions",
    ".gitconfig",
    ".claude/settings.json",
    ".codex/config.toml",
    ".config/gh/config.yml",
)


def _resolve_home(home_dir: Path | None = None) -> Path:
    raw = home_dir if home_dir is not None else Path.home()
    return Path(canonicalize_firmlink_lexical(os.path.abspath(str(raw))))


def _normalize_token(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _family_base_name(name: str) -> str:
    stripped = _CHANNEL_SUFFIX_RE.sub("", name.strip())
    return _normalize_token(stripped or name)


def _vendor_prefix(bundle_id: str | None) -> str | None:
    if not bundle_id:
        return None
    parts = [p.strip().lower() for p in bundle_id.split(".") if p.strip()]
    if len(parts) < 3:
        return None
    if parts[0] in _GENERIC_VENDOR_PARTS and parts[1] not in _GENERIC_HOSTING_VENDORS:
        return f"{parts[0]}.{parts[1]}"
    return None


def _vendor_token(bundle_id: str | None) -> str | None:
    if not bundle_id:
        return None
    parts = [p.strip().lower() for p in bundle_id.split(".") if p.strip()]
    if len(parts) >= 2 and parts[0] in _GENERIC_VENDOR_PARTS:
        tok = parts[1]
        if len(tok) >= 4 and tok not in _GENERIC_HOSTING_VENDORS:
            return tok
    return None


def _read_bounded_plist(plist_path: Path) -> dict[str, Any] | None:
    try:
        st = os.lstat(str(plist_path))
    except OSError:
        return None
    if stat_mod.S_ISLNK(st.st_mode) or not stat_mod.S_ISREG(st.st_mode):
        return None
    if st.st_size <= 0 or st.st_size > _MAX_PLIST_BYTES:
        return None
    try:
        open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(plist_path), open_flags)
        try:
            raw = os.read(fd, _MAX_PLIST_BYTES + 1)
        finally:
            os.close(fd)
        if len(raw) > _MAX_PLIST_BYTES:
            return None
        parsed = plistlib.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _measure_path_bytes(path: Path) -> int:
    try:
        st = os.lstat(str(path))
    except OSError:
        return 0
    if stat_mod.S_ISLNK(st.st_mode):
        return 0
    if not stat_mod.S_ISDIR(st.st_mode):
        return int(st.st_size)
    total = 0
    seen = 0
    stack: list[Path] = [path]
    while stack and seen < _MAX_SIZE_WALK_ENTRIES:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    seen += 1
                    if seen > _MAX_SIZE_WALK_ENTRIES:
                        break
                    try:
                        est = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat_mod.S_ISLNK(est.st_mode):
                        continue
                    if stat_mod.S_ISDIR(est.st_mode):
                        stack.append(Path(entry.path))
                    elif stat_mod.S_ISREG(est.st_mode):
                        total += int(est.st_size)
        except OSError:
            continue
    return total


def _resolve_brew_binary(runner: CommandRunner | None) -> str | None:
    try:
        return str(resolve_verified_binary("brew"))
    except FileNotFoundError:
        return "brew" if runner is not None else None
    except PolicyDeniedError:
        return None


def _probe_brew_casks(runner: CommandRunner, *, injected_runner: bool) -> dict[str, str]:
    """Return mapping of normalized app bundle/name keys -> validated cask token."""
    brew_bin = _resolve_brew_binary(runner if injected_runner else None)
    if brew_bin is None:
        return {}
    env = build_clean_cli_env(recipe_kind="brew")
    try:
        res = runner.run(
            [brew_bin, "list", "--cask"],
            env=env,
            timeout_s=5.0,
            max_output_bytes=1_048_576,
        )
    except Exception:
        return {}
    if res.timed_out or res.returncode != 0:
        return {}

    tokens = [
        line.strip()
        for line in res.stdout.splitlines()
        if line.strip() and BREW_CASK_TOKEN_RE.fullmatch(line.strip())
    ]
    if not tokens:
        return {}

    mapping: dict[str, str] = {}
    for tok in tokens:
        mapping[_normalize_token(tok)] = tok

    # Optionally enrich exact .app artifact names via `brew info --cask --json=v2`
    for i in range(0, len(tokens), 16):
        chunk = tokens[i : i + 16]
        try:
            info_res = runner.run(
                [brew_bin, "info", "--cask", "--json=v2", *chunk],
                env=env,
                timeout_s=8.0,
                max_output_bytes=2 * 1_048_576,
            )
        except Exception:
            break
        if info_res.timed_out or info_res.returncode != 0 or not info_res.stdout.strip():
            continue
        try:
            parsed = json.loads(info_res.stdout)
        except json.JSONDecodeError:
            continue
        casks = parsed.get("casks", []) if isinstance(parsed, dict) else []
        for cask in casks:
            if not isinstance(cask, dict):
                continue
            cask_tok = cask.get("token")
            if not isinstance(cask_tok, str) or not BREW_CASK_TOKEN_RE.fullmatch(cask_tok):
                continue
            for art in cask.get("artifacts", []):
                if isinstance(art, dict) and isinstance(art.get("app"), list):
                    for app_entry in art["app"]:
                        if isinstance(app_entry, str) and app_entry.lower().endswith(".app"):
                            mapping[app_entry.lower()] = cask_tok
                            mapping[_normalize_token(Path(app_entry).stem)] = cask_tok
    return mapping


def _build_app_summary(
    app_path: Path,
    *,
    cask_map: dict[str, str],
) -> tuple[InstalledAppSummary, bool]:
    """Parse `.app` Info.plist safely; returns `(summary, read_cleanly)`."""
    plist_path = app_path / "Contents" / "Info.plist"
    read_cleanly = True
    plist: dict[str, Any] | None = None
    contents_dir = app_path / "Contents"
    if contents_dir.exists():
        try:
            os.lstat(str(plist_path))
            plist = _read_bounded_plist(plist_path)
        except FileNotFoundError:
            plist = None
        except OSError:
            read_cleanly = False

    bundle_id: str | None = None
    name = app_path.stem
    version: str | None = None
    if plist is not None:
        raw_bid = plist.get("CFBundleIdentifier")
        if isinstance(raw_bid, str) and raw_bid.strip():
            bundle_id = raw_bid.strip()
        raw_disp = plist.get("CFBundleDisplayName") or plist.get("CFBundleName")
        if isinstance(raw_disp, str) and raw_disp.strip():
            name = raw_disp.strip()
        raw_ver = plist.get("CFBundleShortVersionString") or plist.get("CFBundleVersion")
        if isinstance(raw_ver, str) and raw_ver.strip():
            version = raw_ver.strip()

    norm_path_str = canonicalize_firmlink_lexical(os.path.abspath(str(app_path)))
    bid_lower = bundle_id.lower() if bundle_id else ""
    is_apple_system = bid_lower.startswith("com.apple.") or norm_path_str.startswith("/System/")
    is_critical = bid_lower in SYSTEM_CRITICAL_BUNDLES
    is_data_protected = bid_lower in DATA_PROTECTED_BUNDLES
    hint = match_official_uninstaller_rule(bundle_id)

    cask_token = (
        cask_map.get(app_path.name.lower())
        or cask_map.get(_normalize_token(app_path.stem))
        or cask_map.get(_normalize_token(name))
    )
    if cask_token is not None:
        source: str = "homebrew_cask"
    elif (app_path / "Contents" / "_MASReceipt" / "receipt").exists():
        source = "mas"
    else:
        source = "application"

    app_id = f"app-{hashlib.sha256(norm_path_str.encode('utf-8')).hexdigest()[:12]}"
    summary = InstalledAppSummary(
        app_id=app_id,
        name=name,
        bundle_id=bundle_id,
        bundle_path=norm_path_str,
        version=version,
        source=source,  # type: ignore[arg-type]
        cask_token=cask_token,
        size_bytes=_measure_path_bytes(app_path),
        architectures=[],
        is_apple_system=is_apple_system,
        is_critical_protected=is_critical,
        is_data_protected=is_data_protected,
        official_uninstaller_hint=hint,
        last_used_at=None,
    )
    return summary, read_cleanly


def list_installed_apps(
    state: DahriAppState,
    *,
    scan_root_overrides: Sequence[Path] | None = None,
    runner: CommandRunner | None = None,
    home_dir: Path | None = None,
) -> UninstallInventoryResponse:
    """Scan `/Applications` and `~/Applications`, parse `Info.plist`, and correlate Homebrew Casks."""
    del state
    home = _resolve_home(home_dir)
    roots = (
        [Path(canonicalize_firmlink_lexical(os.path.abspath(str(p)))) for p in scan_root_overrides]
        if scan_root_overrides is not None
        else [Path("/Applications"), home / "Applications"]
    )
    cmd_runner = runner or RealCommandRunner()
    cask_map = _probe_brew_casks(cmd_runner, injected_runner=(runner is not None))

    scan_status: ScanStatus = "complete"
    apps: list[InstalledAppSummary] = []
    seen_paths: set[str] = set()

    for root in roots:
        try:
            st = os.lstat(str(root))
        except FileNotFoundError:
            continue
        except OSError:
            scan_status = "partial"
            continue

        if stat_mod.S_ISLNK(st.st_mode) or not stat_mod.S_ISDIR(st.st_mode):
            continue

        # Bounded depth-2 scan (e.g., `/Applications/Foo.app` and `/Applications/Utilities/Bar.app`)
        queue: list[tuple[Path, int]] = [(root, 0)]
        while queue:
            cur_dir, depth = queue.pop(0)
            try:
                with os.scandir(cur_dir) as it:
                    entries = list(it)
            except OSError:
                scan_status = "partial"
                continue

            for entry in entries:
                if entry.name.startswith("."):
                    continue
                try:
                    is_link = entry.is_symlink()
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    scan_status = "partial"
                    continue
                if is_link or not is_dir:
                    continue
                entry_path = Path(entry.path)
                if entry.name.lower().endswith(".app"):
                    norm_str = canonicalize_firmlink_lexical(os.path.abspath(str(entry_path)))
                    if norm_str not in seen_paths:
                        seen_paths.add(norm_str)
                        summary, read_cleanly = _build_app_summary(entry_path, cask_map=cask_map)
                        if not read_cleanly:
                            scan_status = "partial"
                        apps.append(summary)
                elif depth < 1:
                    queue.append((entry_path, depth + 1))

    apps.sort(key=lambda a: (a.name.lower(), a.bundle_path))
    return UninstallInventoryResponse(
        scan_status=scan_status,
        apps=apps,
        scanned_at=datetime.now(UTC),
    )


def _find_siblings(
    target: InstalledAppSummary,
    inventory_apps: Sequence[InstalledAppSummary],
) -> tuple[bool, list[str]]:
    """Detect surviving sibling installs sharing bundle ID, dot-prefix, family name, or vendor."""
    target_path = canonicalize_firmlink_lexical(target.bundle_path)
    target_bid = (target.bundle_id or "").strip().lower()
    target_family = _family_base_name(target.name)
    target_vendor = _vendor_prefix(target.bundle_id)

    siblings: list[str] = []
    for other in inventory_apps:
        other_path = canonicalize_firmlink_lexical(other.bundle_path)
        if other_path == target_path:
            continue
        other_bid = (other.bundle_id or "").strip().lower()
        other_family = _family_base_name(other.name)
        other_vendor = _vendor_prefix(other.bundle_id)

        is_sib = False
        if target_bid and other_bid and (
            other_bid == target_bid
            or other_bid.startswith(target_bid + ".")
            or target_bid.startswith(other_bid + ".")
            or (target_vendor and other_vendor and target_vendor == other_vendor)
        ):
            is_sib = True
        if not is_sib and target_family and len(target_family) >= 3 and other_family == target_family:
            is_sib = True
        if is_sib:
            siblings.append(other.bundle_path)

    return bool(siblings), sorted(set(siblings))


def _matches_app_tokens(
    entry_name: str,
    *,
    bundle_id: str | None,
    app_name: str,
    bundle_stem: str,
) -> tuple[bool, bool]:
    """Return `(matched, is_shared_vendor)` for a candidate library entry name."""
    lower = entry_name.lower()
    bid_lower = (bundle_id or "").strip().lower()
    if bid_lower and (
        lower == bid_lower
        or lower.startswith(bid_lower + ".")
        or lower == f"{bid_lower}.plist"
        or lower == f"{bid_lower}.savedstate"
    ):
        return True, False

    # Group containers like `TEAMID.com.vendor.app` or `group.com.vendor.app`
    if bid_lower and bid_lower in lower:
        return True, False

    clean_names = {n.strip().lower() for n in (app_name, bundle_stem) if len(n.strip()) >= 3}
    for cname in clean_names:
        if lower == cname or lower == f"{cname}.plist" or lower == f"{cname}.savedstate":
            return True, False

    v_prefix = _vendor_prefix(bundle_id)
    v_tok = _vendor_token(bundle_id)
    if v_prefix and (v_prefix in lower):
        return True, True
    if v_tok and (lower == v_tok or lower == f"{v_tok}.plist"):
        return True, True

    return False, False


def _is_holdback_path(path: Path, *, bundle_id: str | None, category: str) -> bool:
    if category == "Group Containers":
        return True
    if bundle_id and bundle_id.strip().lower() in DATA_PROTECTED_BUNDLES:
        return True
    lower_str = str(path).lower()
    if any(tok in lower_str for tok in _VM_HOLDBACK_TOKENS):
        return True
    if any(tok in lower_str for tok in _ML_APP_HOLDBACK_TOKENS):
        return True
    if any(tok in lower_str for tok in _BROWSER_PROFILE_TOKENS):
        return True
    return "/application support/steam" in lower_str


def _discover_pkgutil_receipt_paths(
    runner: CommandRunner,
    *,
    bundle_id: str | None,
    app_name: str,
    bundle_stem: str,
) -> list[Path]:
    """Step 8: inspect non-Apple `pkgutil --pkgs` receipts as review-only system paths."""
    pkgutil_bin = "/usr/sbin/pkgutil"
    try:
        res = runner.run(
            [pkgutil_bin, "--pkgs"],
            env=build_clean_cli_env(),
            timeout_s=5.0,
            max_output_bytes=2 * 1_048_576,
        )
    except Exception:
        return []
    if res.timed_out or res.returncode != 0:
        return []

    bid_lower = (bundle_id or "").strip().lower()
    v_prefix = _vendor_prefix(bundle_id)
    names = {n.strip().lower() for n in (app_name, bundle_stem) if len(n.strip()) >= 3}
    matched_paths: list[Path] = []
    for line in res.stdout.splitlines():
        pkg_id = line.strip()
        if not pkg_id or pkg_id.lower().startswith("com.apple."):
            continue
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}", pkg_id):
            continue
        pkg_lower = pkg_id.lower()
        is_match = (
            bool(bid_lower and (pkg_lower == bid_lower or pkg_lower.startswith(bid_lower + ".")))
            or bool(v_prefix and pkg_lower.startswith(v_prefix + "."))
            or any(n in pkg_lower for n in names)
        )
        if is_match:
            matched_paths.append(Path("/var/db/receipts") / f"{pkg_id}.plist")
    return matched_paths


def _make_item_id(bucket: UninstallBucketKind, path_str: str) -> str:
    digest = hashlib.sha256(f"{bucket}:{path_str}".encode()).hexdigest()[:12]
    return f"uninst-{digest}"


def _running_bundle_ids(runner: CommandRunner) -> set[str]:
    """Read active NSRunningApplication bundle IDs via `/usr/bin/lsappinfo list`."""
    try:
        res = runner.run(
            ["/usr/bin/lsappinfo", "list"],
            env=build_clean_cli_env(),
            timeout_s=3.0,
            max_output_bytes=2 * 1_048_576,
        )
    except Exception:
        return set()
    if res.timed_out or res.returncode != 0 or not res.stdout:
        return set()
    return {
        m.group(1).strip().lower()
        for m in _LSAPPINFO_BUNDLE_RE.finditer(res.stdout)
        if m.group(1).strip() and m.group(1).strip() != "[ NULL ]"
    }


def _read_app_catalog_metadata(
    app_path: Path,
    *,
    team_id_fn: Callable[[Path], str] | None = None,
    resolve_team: bool = False,
) -> tuple[str | None, str | None, str, str | None]:
    """Reuse `care/installers._bundle` & `care/installer_macos.team_id` with bounded plist fallback."""
    bundle_id: str | None = None
    version: str | None = None
    name = app_path.stem
    with contextlib.suppress(Exception):
        bundle_id, version = care_installers._bundle(app_path)

    plist = _read_bounded_plist(app_path / "Contents" / "Info.plist")
    if plist is not None:
        if bundle_id is None:
            raw_bid = plist.get("CFBundleIdentifier")
            if isinstance(raw_bid, str) and raw_bid.strip():
                bundle_id = raw_bid.strip()
        raw_disp = plist.get("CFBundleDisplayName") or plist.get("CFBundleName")
        if isinstance(raw_disp, str) and raw_disp.strip():
            name = raw_disp.strip()
        raw_short = plist.get("CFBundleShortVersionString")
        raw_ver = plist.get("CFBundleVersion")
        if isinstance(raw_short, str) and raw_short.strip():
            version = raw_short.strip()
        elif version is None and isinstance(raw_ver, str) and raw_ver.strip():
            version = raw_ver.strip()

    resolved_team: str | None = None
    if resolve_team:
        fn = team_id_fn or care_installer_macos.team_id
        try:
            resolved_team = fn(app_path)
        except Exception:
            resolved_team = None
    return bundle_id, version, name, resolved_team


def _is_dangling_launch_agent(plist_path: Path, *, removed_bundle_path: str) -> bool:
    """Return True if a LaunchAgent plist targets the removed `.app` or a missing binary."""
    plist = _read_bounded_plist(plist_path)
    if plist is None:
        return False
    raw_prog = plist.get("Program")
    if not isinstance(raw_prog, str) or not raw_prog.strip():
        prog_args = plist.get("ProgramArguments")
        if isinstance(prog_args, list) and prog_args and isinstance(prog_args[0], str):
            raw_prog = prog_args[0]
    if not isinstance(raw_prog, str) or not raw_prog.strip():
        return False
    norm_prog = canonicalize_firmlink_lexical(os.path.abspath(os.path.expanduser(raw_prog.strip())))
    bundle_prefix = canonicalize_firmlink_lexical(removed_bundle_path).rstrip("/") + "/"
    if norm_prog.startswith(bundle_prefix) or norm_prog == canonicalize_firmlink_lexical(removed_bundle_path):
        return True
    return not os.path.lexists(norm_prog)


def _discover_remnants(
    *,
    bundle_id: str | None,
    app_name: str,
    bundle_stem: str,
    bundle_path_str: str,
    validator: PathValidator,
    home: Path,
    cmd_runner: CommandRunner,
    sibling_present: bool,
    scan_status: ScanStatus,
    include_system_review: bool = True,
) -> tuple[
    dict[UninstallBucketKind, list[MaintenanceCandidateItem]],
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
    list[str],
]:
    """Run 8-step remnant discovery shared by `plan_app_uninstall` and `TrashSentinelTracker`."""
    bucket_items: dict[UninstallBucketKind, list[MaintenanceCandidateItem]] = {
        "own": [],
        "with_data": [],
        "keep_data": [],
        "review_only_system_files": [],
    }
    expected_stats_by_id: dict[str, dict[str, Any]] = {}
    item_meta_by_id: dict[str, dict[str, Any]] = {}
    seen_remnant_paths: set[str] = {bundle_path_str}
    dangling_launch_agents: list[str] = []

    user_lib = home / "Library"
    user_step_roots: tuple[tuple[str, Path], ...] = (
        ("Application Support", user_lib / "Application Support"),
        ("Caches", user_lib / "Caches"),
        ("Containers", user_lib / "Containers"),
        ("Group Containers", user_lib / "Group Containers"),
        ("Preferences", user_lib / "Preferences"),
        ("Saved Application State", user_lib / "Saved Application State"),
        ("LaunchAgents", user_lib / "LaunchAgents"),
    )

    for category, root_dir in user_step_roots:
        if not root_dir.is_dir():
            continue
        try:
            with os.scandir(root_dir) as it:
                entries = list(it)
        except OSError:
            continue

        for entry in entries:
            matched, is_shared_vendor = _matches_app_tokens(
                entry.name,
                bundle_id=bundle_id,
                app_name=app_name,
                bundle_stem=bundle_stem,
            )
            if not matched:
                continue
            if category == "Preferences" and any(
                entry.name.lower().startswith(pref.lower()) for pref in PRESERVED_PLIST_PREFIXES
            ):
                continue

            raw_candidate = Path(entry.path)
            try:
                validated_path = validator.validate_path(
                    raw_candidate,
                    scope="uninstall",
                    allow_dirs=True,
                )
            except PolicyDeniedError:
                continue

            cand_str = str(validated_path)
            if cand_str in seen_remnant_paths:
                continue
            seen_remnant_paths.add(cand_str)

            try:
                cand_stat = capture_stat_identity(validated_path)
            except OSError:
                continue
            cand_size = _measure_path_bytes(validated_path)

            holdback = _is_holdback_path(
                validated_path,
                bundle_id=bundle_id,
                category=category,
            )
            must_keep = (
                holdback
                or is_shared_vendor
                or (
                    sibling_present
                    and category in ("Application Support", "Group Containers", "Containers", "Preferences")
                )
                or (
                    scan_status != "complete"
                    and category in ("Application Support", "Group Containers", "Containers", "Preferences")
                )
            )
            bucket_kind: UninstallBucketKind = "keep_data" if must_keep else "with_data"
            item_id = _make_item_id(bucket_kind, cand_str)

            if (
                category == "LaunchAgents"
                and bucket_kind == "with_data"
                and _is_dangling_launch_agent(validated_path, removed_bundle_path=bundle_path_str)
            ):
                dangling_launch_agents.append(entry.name)

            why_safe = (
                "같은 개발사 앱이 남아 있거나 개인 설정·데이터일 수 있어 기본으로 지켜요."
                if bucket_kind == "keep_data"
                else "이 앱만 쓰는 캐시·상태 파일이라 함께 Finder 휴지통으로 옮겨도 안전해요."
            )
            cand_item = MaintenanceCandidateItem(
                item_id=item_id,
                domain="uninstall",
                label=entry.name,
                path=cand_str,
                category=category,
                size_bytes=cand_size,
                net_size_bytes=cand_size,
                regret_tier=2 if bucket_kind == "keep_data" else 1,
                selected_by_default=(bucket_kind == "with_data"),
                disposal_mode="trash",
                undoable=False,
                explanation=ExplanationTuple(
                    source_rule=f"uninstall_remnant_{category.lower().replace(' ', '_')}",
                    size_bytes=cand_size,
                    regret_tier=2 if bucket_kind == "keep_data" else 1,
                    recoverability="Finder 휴지통으로 옮겨요.",
                    why_safe=why_safe,
                    why_kept_if_filtered=(
                        "같은 개발사 앱이 남아 있어 공유 데이터를 지켜요."
                        if sibling_present and bucket_kind == "keep_data"
                        else None
                    ),
                ),
                expected_stat=cand_stat,
                metadata={
                    "bucket": bucket_kind,
                    "is_shared_or_vendor": bool(is_shared_vendor or category == "Group Containers"),
                },
            )
            bucket_items[bucket_kind].append(cand_item)
            expected_stats_by_id[item_id] = cand_stat.model_dump()
            item_meta_by_id[item_id] = {
                "bucket": bucket_kind,
                "path": cand_str,
                "size_bytes": cand_size,
                "is_shared_or_vendor": bool(is_shared_vendor or category == "Group Containers"),
                "label": entry.name,
            }

    if include_system_review:
        system_review_roots: tuple[tuple[str, Path], ...] = (
            ("시스템 지원 파일", Path("/Library/Application Support")),
            ("시스템 캐시", Path("/Library/Caches")),
            ("시스템 환경설정", Path("/Library/Preferences")),
            ("시스템 LaunchAgents", Path("/Library/LaunchAgents")),
            ("시스템 LaunchDaemons", Path("/Library/LaunchDaemons")),
        )
        for category, sys_dir in system_review_roots:
            if not sys_dir.is_dir():
                continue
            try:
                with os.scandir(sys_dir) as it:
                    entries = list(it)
            except OSError:
                continue
            for entry in entries:
                matched, _ = _matches_app_tokens(
                    entry.name,
                    bundle_id=bundle_id,
                    app_name=app_name,
                    bundle_stem=bundle_stem,
                )
                if not matched:
                    continue
                sys_path_str = canonicalize_firmlink_lexical(entry.path)
                if sys_path_str in seen_remnant_paths:
                    continue
                seen_remnant_paths.add(sys_path_str)
                sys_id = _make_item_id("review_only_system_files", sys_path_str)
                sys_size = _measure_path_bytes(Path(entry.path))
                sys_item = MaintenanceCandidateItem(
                    item_id=sys_id,
                    domain="uninstall",
                    label=entry.name,
                    path=sys_path_str,
                    category=category,
                    size_bytes=sys_size,
                    net_size_bytes=0,
                    regret_tier=3,
                    selected_by_default=False,
                    disposal_mode="audit_only",
                    undoable=False,
                    explanation=ExplanationTuple(
                        source_rule="uninstall_review_only_system",
                        size_bytes=sys_size,
                        regret_tier=3,
                        recoverability="검토 전용 항목이라 자동으로 지우지 않아요.",
                        why_safe="시스템 영역 파일은 안전을 위해 목록으로만 안내해요.",
                    ),
                    metadata={"bucket": "review_only_system_files"},
                )
                bucket_items["review_only_system_files"].append(sys_item)
                item_meta_by_id[sys_id] = {
                    "bucket": "review_only_system_files",
                    "path": sys_path_str,
                    "size_bytes": sys_size,
                    "is_shared_or_vendor": False,
                    "label": entry.name,
                }

        for receipt_path in _discover_pkgutil_receipt_paths(
            cmd_runner,
            bundle_id=bundle_id,
            app_name=app_name,
            bundle_stem=bundle_stem,
        ):
            r_str = str(receipt_path)
            if r_str in seen_remnant_paths:
                continue
            seen_remnant_paths.add(r_str)
            r_id = _make_item_id("review_only_system_files", r_str)
            r_item = MaintenanceCandidateItem(
                item_id=r_id,
                domain="uninstall",
                label=receipt_path.name,
                path=r_str,
                category="패키지 설치 기록",
                size_bytes=0,
                net_size_bytes=0,
                regret_tier=3,
                selected_by_default=False,
                disposal_mode="audit_only",
                undoable=False,
                explanation=ExplanationTuple(
                    source_rule="uninstall_pkgutil_receipt_review",
                    size_bytes=0,
                    regret_tier=3,
                    recoverability="검토 전용 항목이라 자동으로 지우지 않아요.",
                    why_safe="패키지 설치 기록은 참고용으로만 보여드려요.",
                ),
                metadata={"bucket": "review_only_system_files"},
            )
            bucket_items["review_only_system_files"].append(r_item)
            item_meta_by_id[r_id] = {
                "bucket": "review_only_system_files",
                "path": r_str,
                "size_bytes": 0,
                "is_shared_or_vendor": False,
                "label": receipt_path.name,
            }

    return bucket_items, expected_stats_by_id, item_meta_by_id, dangling_launch_agents


def _enforce_uninstallable_policy(
    bundle_path: Path,
    *,
    bundle_id: str | None,
    scan_roots: Sequence[Path],
) -> None:
    norm_str = canonicalize_firmlink_lexical(os.path.abspath(str(bundle_path)))
    bid_lower = (bundle_id or "").strip().lower()
    if bid_lower in SYSTEM_CRITICAL_BUNDLES:
        raise PolicyDeniedError(
            "macOS 핵심 시스템 앱이나 보호 대상 앱은 제거할 수 없어요.",
            param="bundle_path",
        )
    if norm_str.startswith("/System/") or norm_str.startswith("/System/Applications/"):
        raise PolicyDeniedError(
            "시스템 보호 영역의 Apple 기본 앱은 제거할 수 없어요.",
            param="bundle_path",
        )
    if bid_lower.startswith("com.apple."):
        if bid_lower not in APPLE_UNINSTALLABLE_APPS:
            raise PolicyDeniedError(
                "Apple 기본 내장 앱은 제거할 수 없어요.",
                param="bundle_path",
            )
        # Verify user-installed / not SIP-locked
        try:
            st = os.lstat(norm_str)
            sf_restricted = 0x00080000
            if getattr(st, "st_flags", 0) & sf_restricted:
                raise PolicyDeniedError(
                    "시스템 무결성 보호가 걸린 Apple 앱은 제거할 수 없어요.",
                    param="bundle_path",
                )
        except OSError:
            pass
        allowed_roots = [canonicalize_firmlink_lexical(os.path.abspath(str(r))) for r in scan_roots]
        if not any(norm_str.startswith(r.rstrip("/") + "/") for r in allowed_roots):
            raise PolicyDeniedError(
                "사용자 설치 폴더에 있는 Apple 프로·개발 앱만 정리할 수 있어요.",
                param="bundle_path",
            )


def _invalidate_remnant_insight(state: DahriAppState, insight_id: str | None) -> None:
    if not insight_id:
        return
    with contextlib.suppress(Exception), state.db.write_transaction() as conn:
        conn.execute(
            """UPDATE steward_insights SET status='dismissed', snooze_until=NULL,
               fingerprint=fingerprint || ':retired:' || id,
               payload_json = CASE
                   WHEN json_valid(payload_json)
                   THEN json_set(payload_json, '$.dismiss_reason', 'reinstalled_or_restored')
                   ELSE payload_json
               END
               WHERE id = ? AND status IN ('new', 'queued', 'notified', 'seen', 'snoozed')""",
            (insight_id,),
        )
    broadcaster = getattr(state, "broadcaster", None)
    if broadcaster is not None:
        with contextlib.suppress(Exception):
            broadcaster.publish(
                "steward_insight_updated",
                run_id="steward",
                data={"insight_ids": [insight_id], "reason": "reinstalled_or_restored"},
            )


def plan_app_uninstall(
    state: DahriAppState,
    req: UninstallPlanRequest,
    *,
    scan_root_overrides: Sequence[Path] | None = None,
    home_dir: Path | None = None,
    runner: CommandRunner | None = None,
) -> UninstallPlanResponse:
    """Plan application removal with 8-step remnant discovery and sibling-app protection."""
    home = _resolve_home(home_dir)
    validator = PathValidator(home_dir=home)
    cmd_runner = runner or RealCommandRunner()
    scan_roots = (
        list(scan_root_overrides)
        if scan_root_overrides is not None
        else [Path("/Applications"), home / "Applications"]
    )

    raw_bundle_path = Path(os.path.expanduser(req.bundle_path))
    bundle_exists = os.path.lexists(str(raw_bundle_path))
    if not req.remnant_only and not bundle_exists:
        # Run deny rules first even if missing so /System/... gets PolicyDeniedError
        validator.validate_path(raw_bundle_path, scope="uninstall", allow_missing_leaf=True, allow_dirs=True)
        raise ValidationDahriError(
            "선택한 앱 번들을 찾을 수 없어요.",
            param="bundle_path",
            details={"subcode": SUBCODE_NOT_FOUND},
        )

    validated_bundle = validator.validate_path(
        raw_bundle_path,
        scope="uninstall",
        allow_missing_leaf=req.remnant_only,
        allow_dirs=True,
    )
    if validated_bundle.suffix.lower() != ".app":
        raise ValidationDahriError("확장자가 .app인 macOS 앱 번들만 다룰 수 있어요.", param="bundle_path")

    inventory = list_installed_apps(
        state,
        scan_root_overrides=scan_root_overrides,
        runner=cmd_runner,
        home_dir=home,
    )
    norm_bundle_str = str(validated_bundle)

    if req.remnant_only:
        req_bid_lower = (req.bundle_id or "").strip().lower()
        reappeared = bundle_exists or any(
            req_bid_lower and (a.bundle_id or "").strip().lower() == req_bid_lower
            for a in inventory.apps
        )
        if reappeared:
            _invalidate_remnant_insight(state, req.insight_id)
            sentinel = getattr(state, "trash_sentinel", None)
            if sentinel is not None:
                sentinel.mark_acted(insight_id=req.insight_id, bundle_id=req.bundle_id)
            raise ToctouAnchorDriftError(
                "앱이 다시 설치되었거나 복원되어 남은 파일 정리를 취소했어요.",
                details={"subcode": SUBCODE_NOT_FOUND},
            )
        app_id = f"app-{hashlib.sha256(norm_bundle_str.encode('utf-8')).hexdigest()[:12]}"
        bid_lower = req_bid_lower
        matched_app = InstalledAppSummary(
            app_id=app_id,
            name=(req.app_name or validated_bundle.stem).strip() or validated_bundle.stem,
            bundle_id=req.bundle_id,
            bundle_path=norm_bundle_str,
            version=None,
            source="application",
            cask_token=None,
            size_bytes=0,
            architectures=[],
            is_apple_system=bid_lower.startswith("com.apple.") or norm_bundle_str.startswith("/System/"),
            is_critical_protected=bid_lower in SYSTEM_CRITICAL_BUNDLES,
            is_data_protected=bid_lower in DATA_PROTECTED_BUNDLES,
            official_uninstaller_hint=match_official_uninstaller_rule(req.bundle_id),
            last_used_at=None,
        )
    else:
        found_app = next(
            (a for a in inventory.apps if a.bundle_path == norm_bundle_str),
            None,
        )
        if found_app is None:
            cask_map = _probe_brew_casks(cmd_runner, injected_runner=(runner is not None))
            matched_app, _ = _build_app_summary(validated_bundle, cask_map=cask_map)
            if matched_app.bundle_id is None and req.bundle_id:
                matched_app = matched_app.model_copy(
                    update={
                        "bundle_id": req.bundle_id,
                        "is_apple_system": req.bundle_id.lower().startswith("com.apple."),
                        "is_critical_protected": req.bundle_id.lower() in SYSTEM_CRITICAL_BUNDLES,
                        "is_data_protected": req.bundle_id.lower() in DATA_PROTECTED_BUNDLES,
                        "official_uninstaller_hint": match_official_uninstaller_rule(req.bundle_id),
                    }
                )
        else:
            matched_app = found_app

    _enforce_uninstallable_policy(
        validated_bundle,
        bundle_id=matched_app.bundle_id,
        scan_roots=scan_roots,
    )

    sibling_present, sibling_apps = _find_siblings(matched_app, inventory.apps)
    scan_status = inventory.scan_status

    bucket_items, expected_stats_by_id, item_meta_by_id, _ = _discover_remnants(
        bundle_id=matched_app.bundle_id,
        app_name=matched_app.name,
        bundle_stem=validated_bundle.stem,
        bundle_path_str=norm_bundle_str,
        validator=validator,
        home=home,
        cmd_runner=cmd_runner,
        sibling_present=sibling_present,
        scan_status=scan_status,
        include_system_review=True,
    )

    if not req.remnant_only:
        bundle_stat = capture_stat_identity(validated_bundle)
        own_id = _make_item_id("own", norm_bundle_str)
        own_item = MaintenanceCandidateItem(
            item_id=own_id,
            domain="uninstall",
            label=matched_app.name,
            path=norm_bundle_str,
            category="앱 번들",
            size_bytes=matched_app.size_bytes,
            net_size_bytes=matched_app.size_bytes,
            regret_tier=1,
            selected_by_default=True,
            disposal_mode="trash",
            undoable=False,
            explanation=ExplanationTuple(
                source_rule="uninstall_app_bundle",
                size_bytes=matched_app.size_bytes,
                regret_tier=1,
                recoverability="Finder 휴지통으로 옮겨요. 필요하면 휴지통에서 원래 위치로 복원할 수 있어요.",
                why_safe="실행 중인 앱이 아닌지 확인한 뒤 Finder 휴지통으로 옮겨요.",
            ),
            expected_stat=bundle_stat,
            metadata={"bucket": "own", "is_shared_or_vendor": False},
        )
        bucket_items["own"].append(own_item)
        expected_stats_by_id[own_id] = bundle_stat.model_dump()
        item_meta_by_id[own_id] = {
            "bucket": "own",
            "path": norm_bundle_str,
            "size_bytes": matched_app.size_bytes,
            "is_shared_or_vendor": False,
            "label": matched_app.name,
        }

    buckets: list[UninstallRemnantBucket] = []
    for kind in ("own", "with_data", "keep_data", "review_only_system_files"):
        items = bucket_items[kind]
        buckets.append(
            UninstallRemnantBucket(
                bucket=kind,
                label_ko=_BUCKET_LABELS_KO[kind],
                items=items,
                total_bytes=sum(item.size_bytes for item in items),
                selectable=(kind != "review_only_system_files"),
            )
        )

    brew_nozap_command: str | None = None
    if (
        not req.remnant_only
        and matched_app.source == "homebrew_cask"
        and matched_app.cask_token
        and BREW_CASK_TOKEN_RE.fullmatch(matched_app.cask_token)
    ):
        brew_nozap_command = f"brew uninstall --cask {matched_app.cask_token}"

    selectable_paths = [
        meta["path"]
        for meta in item_meta_by_id.values()
        if meta["bucket"] != "review_only_system_files"
    ]
    total_selectable_bytes = sum(
        meta["size_bytes"]
        for meta in item_meta_by_id.values()
        if meta["bucket"] != "review_only_system_files"
    )

    payload = {
        "app": matched_app.model_dump(mode="json"),
        "bundle_stem": validated_bundle.stem,
        "sibling_present": sibling_present,
        "sibling_apps": sibling_apps,
        "plan_scan_status": scan_status,
        "items_by_id": item_meta_by_id,
        "expected_stats": expected_stats_by_id,
        "remnant_only": req.remnant_only,
        "insight_id": req.insight_id,
    }
    plan_id, grant = state.maintenance_plans.create_plan(
        domain="uninstall",
        scan_status=scan_status,
        target_paths=selectable_paths,
        payload=payload,
        total_bytes=total_selectable_bytes,
    )

    return UninstallPlanResponse(
        plan_id=plan_id,
        app=matched_app,
        scan_status=scan_status,
        sibling_present=sibling_present,
        sibling_apps=sibling_apps,
        official_uninstaller_guidance=matched_app.official_uninstaller_hint,
        buckets=buckets,
        brew_nozap_command=brew_nozap_command,
        approval_grant=grant,
        generated_at=datetime.now(UTC),
    )


def _is_app_running(
    app_summary: InstalledAppSummary,
    *,
    bundle_path: Path,
    state: DahriAppState,
    runner: CommandRunner,
) -> bool:
    """Check NSRunningApplication (`lsappinfo`), HandleGuard, and `/bin/ps` to confirm app is closed."""
    if app_summary.bundle_id and app_summary.bundle_id.strip().lower() in _running_bundle_ids(runner):
        return True

    exec_name: str | None = None
    plist = _read_bounded_plist(bundle_path / "Contents" / "Info.plist")
    if plist is not None:
        raw_exec = plist.get("CFBundleExecutable")
        if isinstance(raw_exec, str) and raw_exec.strip():
            exec_name = raw_exec.strip().lower()

    tokens = {
        tok
        for tok in (
            app_summary.name.strip().lower(),
            bundle_path.stem.strip().lower(),
            exec_name or "",
        )
        if tok
    }

    # Check HandleGuard probe if populated (e.g., mocked in tests)
    try:
        probe = state.handle_guard.probe(force=True)
        for cmd in probe.running_commands:
            if cmd in tokens:
                return True
    except Exception:
        pass

    # Also probe `/bin/ps` directly via CommandRunner
    try:
        res = runner.run(
            ["/bin/ps", "-ax", "-o", "comm="],
            env=build_clean_cli_env(),
            timeout_s=3.0,
            max_output_bytes=1_048_576,
        )
        if res.returncode == 0 and not res.timed_out:
            bundle_prefix = str(bundle_path).rstrip("/") + "/"
            for line in res.stdout.splitlines():
                raw_cmd = line.strip()
                if not raw_cmd:
                    continue
                if raw_cmd.startswith(bundle_prefix):
                    return True
                if Path(raw_cmd).name.lower() in tokens:
                    return True
    except Exception:
        pass

    return False


def _scan_config_references(
    home: Path,
    *,
    app_summary: InstalledAppSummary,
    bundle_stem: str,
) -> list[str]:
    """Read-only `$HOME` O_RDONLY|O_NOFOLLOW scan across 14 shell/AI configs for leftover hints."""
    needles = {
        n.strip().lower()
        for n in (app_summary.name, bundle_stem, app_summary.bundle_path)
        if len(n.strip()) >= 4
    }
    if not needles:
        return []

    refs: list[str] = []
    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    for rel in _SHELL_AND_AI_CONFIG_PATHS:
        cfg_path = home / rel
        try:
            st = os.lstat(str(cfg_path))
        except OSError:
            continue
        if stat_mod.S_ISLNK(st.st_mode) or not stat_mod.S_ISREG(st.st_mode):
            continue
        if st.st_size <= 0 or st.st_size > _MAX_CONFIG_BYTES:
            continue
        try:
            fd = os.open(str(cfg_path), open_flags)
            try:
                raw = os.read(fd, _MAX_CONFIG_BYTES + 1)
            finally:
                os.close(fd)
        except OSError:
            continue
        if len(raw) > _MAX_CONFIG_BYTES or b"\x00" in raw:
            continue
        text = raw.decode("utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), start=1):
            lower_line = line.lower()
            if any(needle in lower_line for needle in needles):
                refs.append(f"{rel}:{idx}")
                break
    return refs


def execute_app_uninstall(
    state: DahriAppState,
    req: UninstallExecuteRequest,
    *,
    scan_root_overrides: Sequence[Path] | None = None,
    home_dir: Path | None = None,
    runner: CommandRunner | None = None,
) -> MaintenanceExecuteResponse:
    """Execute validated app uninstall with execute-time sibling/scan re-verification & TOCTOU."""
    home = _resolve_home(home_dir)
    validator = PathValidator(home_dir=home)
    cmd_runner = runner or RealCommandRunner()

    peeked = state.maintenance_plans.load_plan(req.plan_id)
    if peeked is not None:
        if peeked.get("domain") != "uninstall":
            raise ValidationDahriError(
                "요청한 작업 종류와 계획이 일치하지 않아요.",
                param="plan_id",
            )
        peek_payload = peeked.get("payload")
        if isinstance(peek_payload, dict) and peek_payload.get("plan_kind") not in (None, "app_uninstall"):
            raise ValidationDahriError(
                "이 승인 계획은 앱 삭제 작업이 아니에요.",
                param="plan_id",
            )

    claimed = state.maintenance_plans.claim_approval_token(
        plan_id=req.plan_id,
        domain="uninstall",
        approval_token=req.approval_token,
    )
    payload = claimed["payload"]
    if payload.get("plan_kind") not in (None, "app_uninstall"):
        raise ValidationDahriError(
            "이 승인 계획은 앱 삭제 작업이 아니에요.",
            param="plan_id",
        )
    app_summary = InstalledAppSummary.model_validate(payload["app"])
    bundle_stem = str(payload.get("bundle_stem", Path(app_summary.bundle_path).stem))
    items_by_id: dict[str, dict[str, Any]] = payload.get("items_by_id", {})
    expected_stats_raw: dict[str, dict[str, Any]] = payload.get("expected_stats", {})
    remnant_only = bool(payload.get("remnant_only", False))
    insight_id_raw = payload.get("insight_id")
    insight_id = str(insight_id_raw) if isinstance(insight_id_raw, str) and insight_id_raw else None

    # Reject any review-only or unknown IDs before mutating anything
    selected_ids: list[str] = []
    seen_ids: set[str] = set()
    for iid in req.selected_item_ids:
        meta = items_by_id.get(iid)
        if meta is None:
            raise ValidationDahriError(
                f"실행 계획에 없는 항목이에요: {iid}",
                param="selected_item_ids",
            )
        if meta["bucket"] == "review_only_system_files":
            raise PolicyDeniedError(
                "검토 전용 시스템 파일은 자동으로 지울 수 없어요. 경로를 직접 확인해 주세요.",
                param="selected_item_ids",
            )
        if iid not in seen_ids:
            seen_ids.add(iid)
            selected_ids.append(iid)

    # Re-run full inventory & sibling check at execute time (fail closed!)
    live_inventory = list_installed_apps(
        state,
        scan_root_overrides=scan_root_overrides,
        runner=cmd_runner,
        home_dir=home,
    )
    if remnant_only:
        bid_lower = (app_summary.bundle_id or "").strip().lower()
        reappeared = os.path.lexists(app_summary.bundle_path) or any(
            bid_lower and (a.bundle_id or "").strip().lower() == bid_lower
            for a in live_inventory.apps
        )
        if reappeared:
            _invalidate_remnant_insight(state, insight_id)
            sentinel = getattr(state, "trash_sentinel", None)
            if sentinel is not None:
                sentinel.mark_acted(insight_id=insight_id, bundle_id=app_summary.bundle_id)
            raise ToctouAnchorDriftError(
                "앱이 다시 설치되었거나 복원되어 남은 파일 정리를 취소했어요.",
                details={"subcode": SUBCODE_NOT_FOUND},
            )

    plan_sibling_present = bool(payload.get("sibling_present", False))
    live_sibling_present, _ = _find_siblings(app_summary, live_inventory.apps)

    touches_keep_data = req.include_keep_data or any(
        items_by_id[iid]["bucket"] == "keep_data" for iid in selected_ids
    )
    touches_shared_data = any(
        items_by_id[iid].get("is_shared_or_vendor", False) for iid in selected_ids
    )
    touches_non_own_after_sibling = (
        not plan_sibling_present
        and live_sibling_present
        and any(items_by_id[iid]["bucket"] != "own" for iid in selected_ids)
    )

    if (touches_keep_data or touches_shared_data) and live_inventory.scan_status != "complete":
        raise PolicyDeniedError(
            "앱 목록을 끝까지 확인하지 못해 공유 데이터는 건드리지 않았어요.",
            param="include_keep_data",
            details={"subcode": SUBCODE_SCAN_PARTIAL},
        )
    if (touches_keep_data or touches_shared_data or touches_non_own_after_sibling) and live_sibling_present:
        raise PolicyDeniedError(
            "같은 개발사 앱이 남아 있어 공유 데이터를 지켜요.",
            param="include_keep_data",
            details={"subcode": SUBCODE_SIBLING_BLOCKED},
        )

    if req.include_keep_data:
        for iid, meta in items_by_id.items():
            if meta["bucket"] == "keep_data" and iid not in seen_ids:
                seen_ids.add(iid)
                selected_ids.append(iid)

    bundle_path = validator.validate_path(
        app_summary.bundle_path,
        scope="uninstall",
        allow_missing_leaf=remnant_only,
        allow_dirs=True,
    )
    if _is_app_running(app_summary, bundle_path=bundle_path, state=state, runner=cmd_runner):
        raise PolicyDeniedError(
            f"'{app_summary.name}' 앱이 실행 중이에요. 앱을 종료한 뒤 다시 시도해 주세요.",
            param="plan_id",
            details={"subcode": SUBCODE_APP_RUNNING},
        )

    results: list[MaintenanceExecutionItemResult] = []
    audit_ids: list[str] = []
    total_bytes_reclaimed = 0

    for iid in selected_ids:
        meta = items_by_id[iid]
        target_path = validator.validate_path(meta["path"], scope="uninstall", allow_dirs=True)
        raw_stat = expected_stats_raw.get(iid)
        if raw_stat is not None:
            expected_stat = StatIdentity.model_validate(raw_stat)
            actual_stat = verify_stat_identity(target_path, expected_stat)
        else:
            actual_stat = capture_stat_identity(target_path)

        is_own_bundle = meta["bucket"] == "own"
        if is_own_bundle and req.use_brew_nozap:
            cask_token = app_summary.cask_token
            if not cask_token or not BREW_CASK_TOKEN_RE.fullmatch(cask_token):
                raise ValidationDahriError(
                    "유효한 Homebrew Cask 토큰이 없어 일반 휴지통 정리만 가능해요.",
                    param="use_brew_nozap",
                )
            brew_bin = _resolve_brew_binary(cmd_runner)
            if brew_bin is None:
                raise PolicyDeniedError(
                    "Homebrew 실행 파일을 찾을 수 없어요.",
                    param="use_brew_nozap",
                )
            brew_env = build_clean_cli_env(recipe_kind="brew")
            # Strictly NO `--zap`
            brew_res = cmd_runner.run(
                [brew_bin, "uninstall", "--cask", cask_token],
                env=brew_env,
                timeout_s=300.0,
                max_output_bytes=1_048_576,
            )
            if brew_res.returncode == 0 and not brew_res.timed_out:
                size_b = int(meta.get("size_bytes", 0))
                total_bytes_reclaimed += size_b
                audit_id = state.maintenance_plans.record_audit_entry(
                    plan_id=req.plan_id,
                    domain="uninstall",
                    action_id="brew_uninstall_cask_nozap",
                    target_path=str(target_path),
                    outcome="applied",
                    bytes_reclaimed=size_b,
                    detail={"cask_token": cask_token, "nozap": True},
                )
                audit_ids.append(audit_id)
                results.append(
                    MaintenanceExecutionItemResult(
                        item_id=iid,
                        path=str(target_path),
                        outcome="applied",
                        bytes_reclaimed=size_b,
                        detail_ko=f"Homebrew Cask({cask_token})로 앱 본체만 깔끔하게 제거했어요.",
                    )
                )
                continue

            # Only fall back to Finder Trash if `brew list --cask <token>` shows cask already absent
            still_installed = False
            try:
                chk = cmd_runner.run(
                    [brew_bin, "list", "--cask", cask_token],
                    env=brew_env,
                    timeout_s=5.0,
                    max_output_bytes=65_536,
                )
                still_installed = chk.returncode == 0 and not chk.timed_out
            except Exception:
                still_installed = True

            if still_installed:
                audit_id = state.maintenance_plans.record_audit_entry(
                    plan_id=req.plan_id,
                    domain="uninstall",
                    action_id="brew_uninstall_cask_nozap",
                    target_path=str(target_path),
                    outcome="failed",
                    bytes_reclaimed=0,
                    detail={"cask_token": cask_token, "returncode": brew_res.returncode},
                )
                audit_ids.append(audit_id)
                results.append(
                    MaintenanceExecutionItemResult(
                        item_id=iid,
                        path=str(target_path),
                        outcome="failed",
                        bytes_reclaimed=0,
                        detail_ko="Homebrew로 설치한 앱 기록을 지우지 못해 앱을 그대로 두었어요.",
                    )
                )
                continue

        trashed_dst = state.platform.trash_path(
            target_path,
            expected_dev=actual_stat.dev,
            expected_ino=actual_stat.ino,
            expected_mtime_ns=actual_stat.mtime_ns,
            allow_directories=True,
            allow_bundles=True,
        )
        size_b = int(meta.get("size_bytes", 0))
        total_bytes_reclaimed += size_b
        audit_id = state.maintenance_plans.record_audit_entry(
            plan_id=req.plan_id,
            domain="uninstall",
            action_id="trash_uninstall_item",
            target_path=str(target_path),
            outcome="trashed",
            bytes_reclaimed=size_b,
            trash_path=str(trashed_dst),
            detail={"bucket": meta["bucket"]},
        )
        audit_ids.append(audit_id)
        results.append(
            MaintenanceExecutionItemResult(
                item_id=iid,
                path=str(target_path),
                outcome="trashed",
                bytes_reclaimed=size_b,
                trash_path=str(trashed_dst),
                detail_ko="Finder 휴지통으로 옮겼어요.",
            )
        )

    if insight_id:
        steward_svc = getattr(state, "steward_service", None)
        if steward_svc is not None:
            with contextlib.suppress(Exception):
                steward_svc.store.mark_insight_acted(insight_id, datetime.now(UTC))
                steward_svc.log(
                    "INFO",
                    "trash_sentinel_acted",
                    "Moved removed-app remnants to Finder Trash",
                    fields={
                        "decision": "acted",
                        "reason_code": "trashed_to_finder",
                        "subject_hash": hashlib.sha256(
                            (app_summary.bundle_id or app_summary.bundle_path).encode("utf-8")
                        ).hexdigest()[:16],
                        "remnant_count": len(results),
                        "remnant_bytes": total_bytes_reclaimed,
                    },
                )
        else:
            with contextlib.suppress(Exception), state.db.write_transaction() as conn:
                conn.execute(
                    "UPDATE steward_insights SET status = 'acted', snooze_until = NULL WHERE id = ?",
                    (insight_id,),
                )
        sentinel = getattr(state, "trash_sentinel", None)
        if sentinel is not None:
            sentinel.mark_acted(insight_id=insight_id, bundle_id=app_summary.bundle_id)
        broadcaster = getattr(state, "broadcaster", None)
        if broadcaster is not None:
            with contextlib.suppress(Exception):
                broadcaster.publish(
                    "steward_insight_updated",
                    run_id="steward",
                    data={"insight_ids": [insight_id], "status": "acted"},
                )

    config_refs = _scan_config_references(
        home,
        app_summary=app_summary,
        bundle_stem=bundle_stem,
    )
    restore_guidance_ko = (
        "정리한 앱과 데이터는 Finder 휴지통으로 옮겼어요. 필요하면 Finder 휴지통에서 원래 위치로 되돌릴 수 있어요."
    )
    if config_refs:
        refs_text = ", ".join(config_refs[:5])
        restore_guidance_ko += f" 셸·도구 설정 파일에 남아 있는 참조도 확인해 보세요: {refs_text}"

    publish_maintenance_ledger_committed(
        state,
        domain="uninstall",
        plan_id=req.plan_id,
        total_bytes_reclaimed=total_bytes_reclaimed,
    )
    return MaintenanceExecuteResponse(
        plan_id=req.plan_id,
        domain="uninstall",
        results=results,
        total_bytes_reclaimed=total_bytes_reclaimed,
        quarantine_batch_id=None,
        undoable=False,
        restore_guidance_ko=restore_guidance_ko,
        audit_ids=audit_ids,
        executed_at=datetime.now(UTC),
    )


# =============================================================================
# Trash Sentinel (ADR-0016 Q5-6: No-FDA /Applications + ~/Applications Watch)
# =============================================================================


@dataclass(frozen=True)
class AppBaselineEntry:
    bundle_path: str
    bundle_id: str | None
    version: str | None
    name: str
    team_id: str | None = None
    ino: int = 0
    mtime_ns: int = 0


@dataclass(frozen=True)
class TrackedRemnantProposal:
    subject_id: str
    bundle_path: str
    bundle_id: str | None
    version: str | None
    app_name: str
    team_id: str | None
    remnant_items: tuple[MaintenanceCandidateItem, ...]
    total_bytes: int
    has_dangling_launch_agent: bool
    sibling_present: bool
    partial_scan: bool
    detected_at: datetime


def _app_remnant_subject_id(bundle_id: str | None, bundle_path: str, version: str | None) -> str:
    identity = f"{(bundle_id or bundle_path).strip().lower()}:{(version or '').strip()}"
    return f"personal:app_remnants:{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16]}"


def _subject_hash(bundle_id: str | None, bundle_path: str) -> str:
    return hashlib.sha256((bundle_id or bundle_path).strip().lower().encode("utf-8")).hexdigest()[:16]


def is_app_remnants_dismissed(
    db: Database | None,
    *,
    bundle_id: str | None,
    version: str | None,
) -> bool:
    """Return True when `(bundle_id, version)` was dismissed or acted by the user (not Put Back)."""
    if db is None or not bundle_id:
        return False
    ver = (version or "").strip()
    try:
        with db.read_connection() as conn:
            row = conn.execute(
                """SELECT 1 FROM steward_insights
                   WHERE kind = 'personal_suggestion'
                     AND is_synthetic = 0
                     AND status IN ('dismissed', 'acted')
                     AND json_valid(payload_json)
                     AND json_extract(payload_json, '$.personal_topic') = 'app_remnants'
                     AND lower(COALESCE(json_extract(payload_json, '$.app_bundle_id'), '')) = ?
                     AND COALESCE(json_extract(payload_json, '$.app_version'), '') = ?
                     AND COALESCE(json_extract(payload_json, '$.dismiss_reason'), '') != 'reinstalled_or_restored'
                     AND fingerprint NOT LIKE '%:retired:%'
                   LIMIT 1""",
                (bundle_id.strip().lower(), ver),
            ).fetchone()
        return row is not None
    except Exception:
        return False


class TrashSentinelTracker:
    """Baseline app catalog, 2.0s async disappearance debounce, and remnant proposal state."""

    def __init__(
        self,
        *,
        db: Database | None = None,
        runner: CommandRunner | None = None,
        scan_root_overrides: Sequence[Path] | None = None,
        trash_root_override: Path | None = None,
        home_dir: Path | None = None,
        debounce_s: float = TRASH_SENTINEL_DEBOUNCE_S,
        min_remnant_bytes: int = TRASH_SENTINEL_MIN_BYTES,
        running_bundle_ids_fn: Callable[[], set[str]] | None = None,
        team_id_fn: Callable[[Path], str] | None = None,
        log_fn: Callable[..., None] | None = None,
        on_change: Callable[[], Any] | None = None,
    ) -> None:
        self._db = db
        self._runner = runner or RealCommandRunner()
        self._scan_root_overrides = tuple(scan_root_overrides) if scan_root_overrides is not None else None
        self._trash_root_override = trash_root_override
        self._home_dir = home_dir
        self._debounce_s = max(0.0, float(debounce_s))
        self._min_remnant_bytes = max(0, int(min_remnant_bytes))
        self._running_bundle_ids_fn = running_bundle_ids_fn
        self._team_id_fn = team_id_fn
        self._log_fn = log_fn
        self._on_change = on_change

        self._lock = threading.RLock()
        self._baseline: dict[str, AppBaselineEntry] = {}
        self._proposals: dict[str, TrackedRemnantProposal] = {}
        self._dismissed_versions: set[tuple[str, str]] = set()
        self._pending_tasks: dict[str, asyncio.Task[None]] = {}
        self._rescan_task: asyncio.Task[None] | None = None
        self._baseline_initialized = False

    @property
    def baseline_initialized(self) -> bool:
        with self._lock:
            return self._baseline_initialized

    def _resolved_home(self) -> Path:
        return _resolve_home(self._home_dir)

    def _resolved_scan_roots(self) -> list[Path]:
        home = self._resolved_home()
        if self._scan_root_overrides is not None:
            return [Path(canonicalize_firmlink_lexical(os.path.abspath(str(p)))) for p in self._scan_root_overrides]
        return [Path("/Applications"), home / "Applications"]

    def _log(
        self,
        level: str,
        event: str,
        message: str,
        *,
        decision: str,
        reason_code: str,
        subject_hash: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        if self._log_fn is None:
            return
        fields: dict[str, Any] = {
            "decision": decision,
            "reason_code": reason_code,
            "subject_hash": subject_hash,
        }
        if extra:
            fields.update(extra)
        with contextlib.suppress(Exception):
            self._log_fn(level, event, message, fields=fields)

    def _scan_live_catalog(
        self, *, resolve_team: bool = False
    ) -> tuple[dict[str, AppBaselineEntry], ScanStatus]:
        scan_status: ScanStatus = "complete"
        catalog: dict[str, AppBaselineEntry] = {}
        with self._lock:
            prev_by_path = dict(self._baseline)

        for root in self._resolved_scan_roots():
            try:
                st = os.lstat(str(root))
            except FileNotFoundError:
                continue
            except OSError:
                scan_status = "partial"
                continue
            if stat_mod.S_ISLNK(st.st_mode) or not stat_mod.S_ISDIR(st.st_mode):
                continue

            queue: list[tuple[Path, int]] = [(root, 0)]
            while queue:
                cur_dir, depth = queue.pop(0)
                try:
                    with os.scandir(cur_dir) as it:
                        entries = list(it)
                except OSError:
                    scan_status = "partial"
                    continue
                for entry in entries:
                    if entry.name.startswith("."):
                        continue
                    try:
                        if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                            continue
                        est = entry.stat(follow_symlinks=False)
                    except OSError:
                        scan_status = "partial"
                        continue
                    entry_path = Path(entry.path)
                    if entry.name.lower().endswith(".app"):
                        norm_str = canonicalize_firmlink_lexical(os.path.abspath(str(entry_path)))
                        cached = prev_by_path.get(norm_str)
                        if (
                            cached is not None
                            and cached.ino == int(est.st_ino)
                            and cached.mtime_ns == int(est.st_mtime_ns)
                        ):
                            catalog[norm_str] = cached
                            continue
                        bid, ver, name, team = _read_app_catalog_metadata(
                            entry_path,
                            team_id_fn=self._team_id_fn,
                            resolve_team=resolve_team,
                        )
                        catalog[norm_str] = AppBaselineEntry(
                            bundle_path=norm_str,
                            bundle_id=bid,
                            version=ver,
                            name=name,
                            team_id=team,
                            ino=int(est.st_ino),
                            mtime_ns=int(est.st_mtime_ns),
                        )
                    elif depth < 1:
                        queue.append((entry_path, depth + 1))
        return catalog, scan_status

    def refresh_baseline(self, *, resolve_team: bool | None = None) -> dict[str, AppBaselineEntry]:
        """Refresh installed-app baseline and auto-invalidate any restored/reinstalled proposals."""
        should_resolve_team = (self._team_id_fn is not None) if resolve_team is None else resolve_team
        catalog, _ = self._scan_live_catalog(resolve_team=should_resolve_team)
        live_bids = {
            e.bundle_id.strip().lower()
            for e in catalog.values()
            if e.bundle_id
        }
        invalidated: list[TrackedRemnantProposal] = []
        with self._lock:
            self._baseline = catalog
            self._baseline_initialized = True
            for sid, prop in list(self._proposals.items()):
                bid_lower = (prop.bundle_id or "").strip().lower()
                if prop.bundle_path in catalog or (bid_lower and bid_lower in live_bids):
                    invalidated.append(self._proposals.pop(sid))

        for prop in invalidated:
            self._log(
                "INFO",
                "trash_sentinel_invalidated",
                "App restored or reinstalled; retiring remnant suggestion",
                decision="invalidated",
                reason_code="reinstalled_or_restored",
                subject_hash=_subject_hash(prop.bundle_id, prop.bundle_path),
            )
        return dict(catalog)

    def _get_running_bundle_ids(self) -> set[str]:
        if self._running_bundle_ids_fn is not None:
            try:
                return {bid.strip().lower() for bid in self._running_bundle_ids_fn() if bid}
            except Exception:
                return set()
        return _running_bundle_ids(self._runner)

    def _is_dismissed_version(self, bundle_id: str | None, bundle_path: str, version: str | None) -> bool:
        key = ((bundle_id or bundle_path).strip().lower(), (version or "").strip())
        with self._lock:
            if key in self._dismissed_versions:
                return True
        return is_app_remnants_dismissed(self._db, bundle_id=bundle_id, version=version)

    def mark_version_dismissed(self, bundle_id: str | None, bundle_path: str, version: str | None) -> None:
        key = ((bundle_id or bundle_path).strip().lower(), (version or "").strip())
        with self._lock:
            self._dismissed_versions.add(key)

    def mark_acted(self, *, insight_id: str | None = None, bundle_id: str | None = None) -> None:
        del insight_id
        bid_lower = (bundle_id or "").strip().lower()
        with self._lock:
            for sid, prop in list(self._proposals.items()):
                if bid_lower and (prop.bundle_id or "").strip().lower() == bid_lower:
                    self._proposals.pop(sid, None)

    def _find_baseline_for_trash_app(
        self,
        trash_app_path: Path,
        meta: tuple[str | None, str | None, str, str | None],
    ) -> tuple[str, AppBaselineEntry]:
        bid, ver, name, team = meta
        bid_lower = (bid or "").strip().lower()
        with self._lock:
            if bid_lower:
                for b_path, entry in self._baseline.items():
                    if entry.bundle_id and entry.bundle_id.strip().lower() == bid_lower:
                        return b_path, entry
            for b_path, entry in self._baseline.items():
                if Path(b_path).name.lower() == trash_app_path.name.lower():
                    return b_path, entry
        canonical_apps_guess = str(Path("/Applications") / trash_app_path.name)
        return canonical_apps_guess, AppBaselineEntry(
            bundle_path=canonical_apps_guess,
            bundle_id=bid,
            version=ver,
            name=name,
            team_id=team,
        )

    def evaluate_disappearance(
        self,
        bundle_path: str,
        *,
        fallback_entry: AppBaselineEntry | None = None,
        now: datetime | None = None,
    ) -> TrackedRemnantProposal | None:
        """Evaluate an app disappearance after debounce; return proposal or None if suppressed."""
        if not self._baseline_initialized:
            self.refresh_baseline(resolve_team=False)

        norm_bundle = canonicalize_firmlink_lexical(os.path.abspath(bundle_path))
        with self._lock:
            entry = self._baseline.get(norm_bundle) or fallback_entry
        if entry is None:
            return None

        sub_hash = _subject_hash(entry.bundle_id, norm_bundle)
        live_catalog, scan_status = self._scan_live_catalog(resolve_team=False)
        live_bids = {
            e.bundle_id.strip().lower()
            for e in live_catalog.values()
            if e.bundle_id
        }
        bid_lower = (entry.bundle_id or "").strip().lower()

        # 1. Suppress if app reappeared (Sparkle/brew upgrade) or another copy with same bundle_id exists
        if os.path.lexists(norm_bundle) or norm_bundle in live_catalog or (bid_lower and bid_lower in live_bids):
            with self._lock:
                self._baseline = live_catalog
                for sid, prop in list(self._proposals.items()):
                    if prop.bundle_path == norm_bundle or (
                        bid_lower and (prop.bundle_id or "").strip().lower() == bid_lower
                    ):
                        self._proposals.pop(sid, None)
            self._log(
                "DEBUG",
                "trash_sentinel_suppressed",
                "Suppressed Trash Sentinel: app reappeared or another copy exists",
                decision="ignored",
                reason_code="app_reappeared_or_duplicate",
                subject_hash=sub_hash,
            )
            return None

        # 2. Suppress if another running process (`NSRunningApplication`) shares bundle_id
        running_bids = self._get_running_bundle_ids()
        if bid_lower and bid_lower in running_bids:
            self._log(
                "DEBUG",
                "trash_sentinel_suppressed",
                "Suppressed Trash Sentinel: matching app process is still running",
                decision="ignored",
                reason_code="app_running",
                subject_hash=sub_hash,
            )
            return None

        # 3. Respect Apple/system protection policy
        try:
            _enforce_uninstallable_policy(
                Path(norm_bundle),
                bundle_id=entry.bundle_id,
                scan_roots=self._resolved_scan_roots(),
            )
        except PolicyDeniedError:
            with self._lock:
                self._baseline.pop(norm_bundle, None)
            self._log(
                "DEBUG",
                "trash_sentinel_suppressed",
                "Suppressed Trash Sentinel: protected bundle",
                decision="ignored",
                reason_code="protected_bundle",
                subject_hash=sub_hash,
            )
            return None

        # 4. Suppress dismissed (bundle_id, version)
        if self._is_dismissed_version(entry.bundle_id, norm_bundle, entry.version):
            with self._lock:
                self._baseline.pop(norm_bundle, None)
            self._log(
                "DEBUG",
                "trash_sentinel_suppressed",
                "Suppressed Trash Sentinel: previously dismissed (bundle_id, version)",
                decision="ignored",
                reason_code="dismissed_version",
                subject_hash=sub_hash,
            )
            return None

        # 5. Compute 8-step remnants & sibling protection
        home = self._resolved_home()
        validator = PathValidator(home_dir=home)
        target_summary = InstalledAppSummary(
            app_id=f"app-{sub_hash[:12]}",
            name=entry.name,
            bundle_id=entry.bundle_id,
            bundle_path=norm_bundle,
            version=entry.version,
        )
        live_summaries = [
            InstalledAppSummary(
                app_id=f"app-{_subject_hash(e.bundle_id, e.bundle_path)[:12]}",
                name=e.name,
                bundle_id=e.bundle_id,
                bundle_path=e.bundle_path,
                version=e.version,
            )
            for e in live_catalog.values()
        ]
        sibling_present, _ = _find_siblings(target_summary, live_summaries)

        bucket_items, _, _, dangling_launch_agents = _discover_remnants(
            bundle_id=entry.bundle_id,
            app_name=entry.name,
            bundle_stem=Path(norm_bundle).stem,
            bundle_path_str=norm_bundle,
            validator=validator,
            home=home,
            cmd_runner=self._runner,
            sibling_present=sibling_present,
            scan_status=scan_status,
            include_system_review=False,
        )
        with_data = bucket_items["with_data"]
        keep_data = bucket_items["keep_data"]
        total_bytes = sum(item.size_bytes for item in with_data)
        has_dangling = bool(dangling_launch_agents)

        if not with_data or (total_bytes < self._min_remnant_bytes and not has_dangling):
            with self._lock:
                self._baseline.pop(norm_bundle, None)
            self._log(
                "DEBUG",
                "trash_sentinel_suppressed",
                "Suppressed Trash Sentinel: remnants below 10 MiB and no dangling LaunchAgent",
                decision="ignored",
                reason_code="below_threshold",
                subject_hash=sub_hash,
                extra={"remnant_bytes": total_bytes},
            )
            return None

        subject_id = _app_remnant_subject_id(entry.bundle_id, norm_bundle, entry.version)
        proposal = TrackedRemnantProposal(
            subject_id=subject_id,
            bundle_path=norm_bundle,
            bundle_id=entry.bundle_id,
            version=entry.version,
            app_name=entry.name,
            team_id=entry.team_id,
            remnant_items=tuple(with_data),
            total_bytes=total_bytes,
            has_dangling_launch_agent=has_dangling,
            sibling_present=bool(sibling_present or keep_data),
            partial_scan=(scan_status != "complete"),
            detected_at=now or datetime.now(UTC),
        )
        with self._lock:
            self._baseline.pop(norm_bundle, None)
            self._proposals[subject_id] = proposal
        self._log(
            "INFO",
            "trash_sentinel_proposed",
            "Detected removed-app remnants above threshold",
            decision="proposed",
            reason_code="dangling_launch_agent" if has_dangling else "remnants_found",
            subject_hash=sub_hash,
            extra={
                "remnant_count": len(with_data),
                "remnant_bytes": total_bytes,
                "sibling_held_back": proposal.sibling_present,
            },
        )
        return proposal

    def reconcile_active(self) -> list[str]:
        """Reconcile tracked proposals against live apps and DB state; return invalidated IDs."""
        if not self._baseline_initialized:
            self.refresh_baseline(resolve_team=False)

        live_catalog, scan_status = self._scan_live_catalog(resolve_team=False)
        live_bids = {e.bundle_id.strip().lower() for e in live_catalog.values() if e.bundle_id}
        running_bids = self._get_running_bundle_ids()
        invalidated_subjects: list[str] = []

        # Rehydrate any active DB app_remnants insights across daemon restarts
        if self._db is not None:
            try:
                with self._db.read_connection() as conn:
                    rows = conn.execute(
                        """SELECT subject_id, payload_json FROM steward_insights
                           WHERE kind = 'personal_suggestion' AND is_synthetic = 0
                             AND status IN ('new', 'queued', 'notified', 'seen', 'snoozed')
                             AND json_valid(payload_json)
                             AND json_extract(payload_json, '$.personal_topic') = 'app_remnants'"""
                    ).fetchall()
                for row in rows:
                    sid = str(row["subject_id"])
                    with self._lock:
                        already = sid in self._proposals
                    if already:
                        continue
                    try:
                        pdata = json.loads(str(row["payload_json"] or "{}"))
                    except Exception:
                        continue
                    b_path = pdata.get("app_bundle_path")
                    b_id = pdata.get("app_bundle_id")
                    ver = pdata.get("app_version")
                    app_name = pdata.get("subject_label_ko") or (Path(b_path).stem if b_path else "앱")
                    if not isinstance(b_path, str) or not b_path:
                        continue
                    norm_b = canonicalize_firmlink_lexical(os.path.abspath(b_path))
                    bid_l = (b_id or "").strip().lower() if isinstance(b_id, str) else ""
                    if os.path.lexists(norm_b) or norm_b in live_catalog or (bid_l and bid_l in live_bids):
                        invalidated_subjects.append(sid)
                        continue
                    self.evaluate_disappearance(
                        norm_b,
                        fallback_entry=AppBaselineEntry(
                            bundle_path=norm_b,
                            bundle_id=b_id if isinstance(b_id, str) else None,
                            version=ver if isinstance(ver, str) else None,
                            name=str(app_name),
                        ),
                    )
            except Exception:
                pass

        with self._lock:
            proposals = list(self._proposals.items())

        for sid, prop in proposals:
            bid_lower = (prop.bundle_id or "").strip().lower()
            reappeared = (
                os.path.lexists(prop.bundle_path)
                or prop.bundle_path in live_catalog
                or (bid_lower and bid_lower in live_bids)
                or (bid_lower and bid_lower in running_bids)
            )
            still_exists = any(os.path.lexists(item.path) for item in prop.remnant_items)
            if reappeared or not still_exists:
                with self._lock:
                    self._proposals.pop(sid, None)
                invalidated_subjects.append(sid)
                self._log(
                    "INFO",
                    "trash_sentinel_invalidated",
                    "Retiring remnant suggestion after restore/reinstall or manual cleanup",
                    decision="invalidated",
                    reason_code="reinstalled_or_restored" if reappeared else "remnants_gone",
                    subject_hash=_subject_hash(prop.bundle_id, prop.bundle_path),
                )

        with self._lock:
            self._baseline = live_catalog
        return invalidated_subjects

    def proposal_for_subject(self, subject_id: str) -> TrackedRemnantProposal | None:
        with self._lock:
            return self._proposals.get(subject_id)

    def collect_groups(self, *, now: datetime | None = None) -> list[PersonalGroup]:
        """Return active `PersonalGroup(topic='app_remnants')` proposals."""
        del now
        self.reconcile_active()
        with self._lock:
            proposals = list(self._proposals.values())
        groups: list[PersonalGroup] = []
        for prop in proposals:
            review_items = [
                PersonalReviewItem(
                    key=item.item_id,
                    label=item.label,
                    evidence_ko=f"{item.category} · {item.explanation.why_safe}",
                    bytes=item.size_bytes,
                    eligible=True,
                    path=item.path,
                )
                for item in prop.remnant_items[:20]
            ]
            if not review_items:
                continue
            groups.append(
                PersonalGroup(
                    topic="app_remnants",
                    subject_id=prop.subject_id,
                    label_ko=prop.app_name,
                    items=review_items,
                    current_bytes=prop.total_bytes,
                )
            )
        return groups

    def _has_db_remnant_insight(self, bundle_path: str, bundle_id: str | None) -> bool:
        if self._db is None:
            return False
        norm_b = canonicalize_firmlink_lexical(os.path.abspath(bundle_path))
        bid_l = (bundle_id or "").strip().lower()
        try:
            with self._db.read_connection() as conn:
                rows = conn.execute(
                    """SELECT payload_json FROM steward_insights
                       WHERE kind = 'personal_suggestion' AND is_synthetic = 0
                         AND status IN ('new', 'queued', 'notified', 'seen', 'snoozed')
                         AND json_valid(payload_json)
                         AND json_extract(payload_json, '$.personal_topic') = 'app_remnants'"""
                ).fetchall()
        except Exception:
            return False
        for row in rows:
            try:
                pdata = json.loads(str(row["payload_json"] or "{}"))
            except Exception:
                continue
            row_bpath = pdata.get("app_bundle_path")
            row_bid = (
                (pdata.get("app_bundle_id") or "").strip().lower()
                if isinstance(pdata.get("app_bundle_id"), str)
                else ""
            )
            if (
                isinstance(row_bpath, str)
                and row_bpath
                and canonicalize_firmlink_lexical(os.path.abspath(row_bpath)) == norm_b
            ):
                return True
            if bid_l and row_bid == bid_l:
                return True
        return False

    async def _notify_change(self) -> None:
        if self._on_change is None:
            return
        res = self._on_change()
        if asyncio.iscoroutine(res):
            await res

    def _schedule_debounced_check(
        self,
        bundle_path: str,
        *,
        fallback_entry: AppBaselineEntry | None = None,
    ) -> None:
        norm_path = canonicalize_firmlink_lexical(os.path.abspath(bundle_path))
        existing = self._pending_tasks.pop(norm_path, None)
        if existing is not None:
            existing.cancel()

        async def _run() -> None:
            try:
                if self._debounce_s > 0:
                    await asyncio.sleep(self._debounce_s)
                prop = await asyncio.to_thread(
                    self.evaluate_disappearance,
                    norm_path,
                    fallback_entry=fallback_entry,
                )
                if prop is not None:
                    await self._notify_change()
            except asyncio.CancelledError:
                raise
            finally:
                self._pending_tasks.pop(norm_path, None)

        self._pending_tasks[norm_path] = asyncio.create_task(
            _run(),
            name=f"trash-sentinel-debounce-{Path(norm_path).stem}",
        )

    def _schedule_rescan_diff(self) -> None:
        if self._rescan_task is not None:
            self._rescan_task.cancel()

        async def _run() -> None:
            try:
                if self._debounce_s > 0:
                    await asyncio.sleep(self._debounce_s)
                with self._lock:
                    prev_paths = set(self._baseline.keys())
                live_catalog, _ = await asyncio.to_thread(self._scan_live_catalog, resolve_team=False)
                disappeared = sorted(prev_paths - set(live_catalog.keys()))
                changed = False
                for b_path in disappeared:
                    prop = await asyncio.to_thread(self.evaluate_disappearance, b_path)
                    if prop is not None:
                        changed = True
                invalidated = await asyncio.to_thread(self.reconcile_active)
                if changed or invalidated:
                    await self._notify_change()
            except asyncio.CancelledError:
                raise
            finally:
                self._rescan_task = None

        self._rescan_task = asyncio.create_task(_run(), name="trash-sentinel-rescan")

    def enqueue_event(self, event: FsWatchEvent) -> None:
        """Route a top-level `.app` or `rescan_required` event into async 2.0s debounce."""
        if not self._baseline_initialized:
            self.refresh_baseline(resolve_team=False)

        if event.kind == "rescan_required":
            self._schedule_rescan_diff()
            return

        raw_path = Path(event.path)
        if raw_path.suffix.lower() != ".app":
            return
        norm_path = canonicalize_firmlink_lexical(os.path.abspath(str(raw_path)))

        if event.stream_tag == "apps":
            if os.path.lexists(norm_path):
                # Reappeared / Put Back / installed -> cancel pending removal debounce immediately
                pending = self._pending_tasks.pop(norm_path, None)
                if pending is not None:
                    pending.cancel()
                bid, ver, name, team = _read_app_catalog_metadata(
                    Path(norm_path),
                    team_id_fn=self._team_id_fn,
                    resolve_team=False,
                )
                try:
                    st = os.lstat(norm_path)
                    ino, mtime_ns = int(st.st_ino), int(st.st_mtime_ns)
                except OSError:
                    ino, mtime_ns = 0, 0
                bid_lower = (bid or "").strip().lower()
                invalidated_any = False
                with self._lock:
                    self._baseline[norm_path] = AppBaselineEntry(
                        bundle_path=norm_path,
                        bundle_id=bid,
                        version=ver,
                        name=name,
                        team_id=team,
                        ino=ino,
                        mtime_ns=mtime_ns,
                    )
                    # Also cancel any pending task sharing bundle_id (moved/renamed app)
                    for p_path, task in list(self._pending_tasks.items()):
                        b_ent = self._baseline.get(p_path)
                        if b_ent and b_ent.bundle_id and b_ent.bundle_id.strip().lower() == bid_lower:
                            self._pending_tasks.pop(p_path, None)
                            task.cancel()
                    for sid, prop in list(self._proposals.items()):
                        if prop.bundle_path == norm_path or (
                            bid_lower and (prop.bundle_id or "").strip().lower() == bid_lower
                        ):
                            self._proposals.pop(sid, None)
                            invalidated_any = True
                if invalidated_any or self._has_db_remnant_insight(norm_path, bid):
                    self._log(
                        "INFO",
                        "trash_sentinel_invalidated",
                        "App restored or reinstalled via FSEvent; retiring remnant suggestion",
                        decision="invalidated",
                        reason_code="reinstalled_or_restored",
                        subject_hash=_subject_hash(bid, norm_path),
                    )
                    asyncio.create_task(self._notify_change())
            else:
                self._schedule_debounced_check(norm_path)
        elif event.stream_tag == "trash":
            if os.path.lexists(norm_path):
                meta = _read_app_catalog_metadata(
                    Path(norm_path),
                    team_id_fn=self._team_id_fn,
                    resolve_team=True,
                )
                orig_path, fallback = self._find_baseline_for_trash_app(Path(norm_path), meta)
                self._schedule_debounced_check(orig_path, fallback_entry=fallback)
            else:
                # Item left ~/.Trash (possible Finder Put Back) -> reconcile against live apps
                async def _check_put_back() -> None:
                    invalidated = await asyncio.to_thread(self.reconcile_active)
                    if invalidated:
                        await self._notify_change()

                asyncio.create_task(_check_put_back())

    async def handle_fs_event(self, event: FsWatchEvent) -> TrackedRemnantProposal | None:
        """Awaitable single-event handler for unit tests and deterministic verification."""
        if not self._baseline_initialized:
            await asyncio.to_thread(self.refresh_baseline, resolve_team=False)

        if event.kind == "rescan_required":
            with self._lock:
                prev_paths = set(self._baseline.keys())
            live_catalog, _ = await asyncio.to_thread(self._scan_live_catalog, resolve_team=False)
            last_prop: TrackedRemnantProposal | None = None
            for b_path in sorted(prev_paths - set(live_catalog.keys())):
                if self._debounce_s > 0:
                    await asyncio.sleep(self._debounce_s)
                prop = await asyncio.to_thread(self.evaluate_disappearance, b_path)
                if prop is not None:
                    last_prop = prop
            invalidated = await asyncio.to_thread(self.reconcile_active)
            if last_prop is not None or invalidated:
                await self._notify_change()
            return last_prop

        raw_path = Path(event.path)
        if raw_path.suffix.lower() != ".app":
            return None
        norm_path = canonicalize_firmlink_lexical(os.path.abspath(str(raw_path)))

        if event.stream_tag == "apps":
            if os.path.lexists(norm_path):
                bid, ver, name, team = await asyncio.to_thread(
                    _read_app_catalog_metadata,
                    Path(norm_path),
                    team_id_fn=self._team_id_fn,
                    resolve_team=False,
                )
                bid_lower = (bid or "").strip().lower()
                with self._lock:
                    self._baseline[norm_path] = AppBaselineEntry(
                        bundle_path=norm_path,
                        bundle_id=bid,
                        version=ver,
                        name=name,
                        team_id=team,
                    )
                    removed = False
                    for sid, prop in list(self._proposals.items()):
                        if prop.bundle_path == norm_path or (
                            bid_lower and (prop.bundle_id or "").strip().lower() == bid_lower
                        ):
                            self._proposals.pop(sid, None)
                            removed = True
                if removed or self._has_db_remnant_insight(norm_path, bid):
                    self._log(
                        "INFO",
                        "trash_sentinel_invalidated",
                        "App restored or reinstalled via FSEvent; retiring remnant suggestion",
                        decision="invalidated",
                        reason_code="reinstalled_or_restored",
                        subject_hash=_subject_hash(bid, norm_path),
                    )
                    await self._notify_change()
                return None
            if self._debounce_s > 0:
                await asyncio.sleep(self._debounce_s)
            prop = await asyncio.to_thread(self.evaluate_disappearance, norm_path)
            if prop is not None:
                await self._notify_change()
            return prop

        if event.stream_tag == "trash":
            if os.path.lexists(norm_path):
                meta = await asyncio.to_thread(
                    _read_app_catalog_metadata,
                    Path(norm_path),
                    team_id_fn=self._team_id_fn,
                    resolve_team=True,
                )
                orig_path, fallback = self._find_baseline_for_trash_app(Path(norm_path), meta)
                if self._debounce_s > 0:
                    await asyncio.sleep(self._debounce_s)
                prop = await asyncio.to_thread(
                    self.evaluate_disappearance, orig_path, fallback_entry=fallback
                )
                if prop is not None:
                    await self._notify_change()
                return prop
            invalidated = await asyncio.to_thread(self.reconcile_active)
            if invalidated:
                await self._notify_change()
        return None

    def shutdown(self) -> None:
        """Cancel all pending debounce tasks cleanly."""
        for task in list(self._pending_tasks.values()):
            task.cancel()
        self._pending_tasks.clear()
        if self._rescan_task is not None:
            self._rescan_task.cancel()
            self._rescan_task = None


# =============================================================================
# Historical Orphan Hunter (Phase 2-4, Process 5 Seatbelt + >=30d + pkgutil + Team ID)
# =============================================================================

_HISTORICAL_INACTIVITY_DAYS = 30
_TEAM_ID_PREFIX_RE = re.compile(r"^([A-Z0-9]{10})\.(.+)$")
_REVERSE_DNS_RE = re.compile(
    r"^(?:com|org|io|net|app|dev|me|co|ai|kr|us|uk|de|jp|fr|ch|edu|gov)\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+$",
    re.IGNORECASE,
)
_IGNORED_LIBRARY_ENTRIES: frozenset[str] = frozenset(
    {
        "addressbook",
        "animoji",
        "app store",
        "apple",
        "application scripts",
        "audio",
        "bluetooth",
        "caches",
        "callhistorydb",
        "callhistorytransactions",
        "clouddocs",
        "cloudkit",
        "configurationprofiles",
        "crashreporter",
        "dahri",
        "desktop",
        "developer",
        "diskimages",
        "dock",
        "facetime",
        "fileprovider",
        "fontcollections",
        "fonts",
        "geoservices",
        "google",
        "group containers",
        "homekit",
        "icloud",
        "identityservices",
        "knowledge",
        "launchservices",
        "logs",
        "mail",
        "messages",
        "metadata",
        "mobilesync",
        "music",
        "notificationcenter",
        "passkit",
        "photos",
        "pip",
        "podcasts",
        "quicklook",
        "reminders",
        "safari",
        "siri",
        "speech",
        "spotlight",
        "stickies",
        "suggestions",
        "syncedpreferences",
        "temporaryitems",
        "translation",
        "trial",
        "uv",
        "voicetrigger",
        "weather",
        "windowmanager",
        "xcode",
    }
)

_ORPHAN_META_WORKER_SCRIPT = r"""
import json, os, plistlib, stat, sys

SF_DATALESS = 0x40000000
MAX_WALK = 4096
MAX_PLIST = 1_048_576
OPEN_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
OPEN_FILE_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)

def read_plist_meta(path):
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        return None
    if st.st_size <= 0 or st.st_size > MAX_PLIST:
        return None
    try:
        fd = os.open(path, OPEN_FILE_FLAGS)
        try:
            raw = os.read(fd, MAX_PLIST + 1)
        finally:
            os.close(fd)
        if len(raw) > MAX_PLIST:
            return None
        parsed = plistlib.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None

def measure_bounded(path, root_st):
    latest_ns = int(getattr(root_st, "st_mtime_ns", int(root_st.st_mtime * 1_000_000_000)))
    if not stat.S_ISDIR(root_st.st_mode):
        return int(root_st.st_size), latest_ns
    total = 0
    seen = 0
    stack = [path]
    while stack and seen < MAX_WALK:
        cur = stack.pop()
        try:
            fd = os.open(cur, OPEN_DIR_FLAGS)
        except OSError:
            continue
        try:
            with os.scandir(fd) as it:
                for entry in it:
                    seen += 1
                    if seen > MAX_WALK:
                        break
                    try:
                        est = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISLNK(est.st_mode) or (getattr(est, "st_flags", 0) & SF_DATALESS):
                        continue
                    m_ns = int(getattr(est, "st_mtime_ns", int(est.st_mtime * 1_000_000_000)))
                    if m_ns > latest_ns:
                        latest_ns = m_ns
                    if stat.S_ISDIR(est.st_mode):
                        stack.append(os.path.join(cur, entry.name))
                    elif stat.S_ISREG(est.st_mode):
                        total += int(est.st_size)
        except OSError:
            pass
        finally:
            os.close(fd)
    return total, latest_ns

batch = json.loads(sys.argv[1])
entries_out = []
partial = False

for category, root_dir in batch:
    try:
        fd = os.open(root_dir, OPEN_DIR_FLAGS)
    except OSError:
        partial = True
        continue
    try:
        with os.scandir(fd) as it:
            for entry in it:
                if entry.name.startswith("."):
                    continue
                cand_path = os.path.join(root_dir, entry.name)
                try:
                    est = entry.stat(follow_symlinks=False)
                except OSError:
                    partial = True
                    continue
                if stat.S_ISLNK(est.st_mode) or stat.S_ISSOCK(est.st_mode) or stat.S_ISFIFO(est.st_mode):
                    continue
                if getattr(est, "st_flags", 0) & SF_DATALESS:
                    continue
                if not (stat.S_ISDIR(est.st_mode) or stat.S_ISREG(est.st_mode)):
                    continue
                size_bytes, latest_mtime_ns = measure_bounded(cand_path, est)
                plist_bid = None
                if category in ("Preferences", "LaunchAgents") and entry.name.lower().endswith(".plist") and stat.S_ISREG(est.st_mode):
                    pl = read_plist_meta(cand_path)
                    if pl:
                        raw_bid = pl.get("CFBundleIdentifier") or pl.get("Label")
                        if isinstance(raw_bid, str) and raw_bid.strip():
                            plist_bid = raw_bid.strip()
                elif stat.S_ISDIR(est.st_mode):
                    for rel_plist in ("Contents/Info.plist", "Info.plist", ".com.apple.containermanagerd.metadata.plist"):
                        pl = read_plist_meta(os.path.join(cand_path, rel_plist))
                        if pl:
                            raw_bid = pl.get("CFBundleIdentifier") or pl.get("MCMMetadataIdentifier")
                            if isinstance(raw_bid, str) and raw_bid.strip():
                                plist_bid = raw_bid.strip()
                                break
                entries_out.append({
                    "category": category,
                    "name": entry.name,
                    "path": cand_path,
                    "size_bytes": size_bytes,
                    "latest_mtime_ns": latest_mtime_ns,
                    "plist_bundle_id": plist_bid,
                    "stat": {
                        "dev": int(est.st_dev),
                        "ino": int(est.st_ino),
                        "mtime_ns": int(getattr(est, "st_mtime_ns", int(est.st_mtime * 1_000_000_000))),
                        "size_bytes": int(est.st_size),
                        "link_count": int(est.st_nlink),
                    },
                })
    except OSError:
        partial = True
    finally:
        os.close(fd)

print(json.dumps({"entries": entries_out, "partial": partial}))
"""


def _inspect_meta_batch_in_process(batch: Sequence[tuple[str, str]]) -> tuple[list[dict[str, Any]], bool]:
    """Local O_NOFOLLOW metadata/manifest collector matching `_ORPHAN_META_WORKER_SCRIPT`."""
    sf_dataless = 0x40000000
    max_walk = _MAX_SIZE_WALK_ENTRIES
    open_dir_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    entries_out: list[dict[str, Any]] = []
    partial = False

    def _measure_bounded(path: Path, root_st: os.stat_result) -> tuple[int, int]:
        latest_ns = int(getattr(root_st, "st_mtime_ns", int(root_st.st_mtime * 1_000_000_000)))
        if not stat_mod.S_ISDIR(root_st.st_mode):
            return int(root_st.st_size), latest_ns
        total = 0
        seen = 0
        stack = [path]
        while stack and seen < max_walk:
            cur = stack.pop()
            try:
                fd = os.open(str(cur), open_dir_flags)
            except OSError:
                continue
            try:
                with os.scandir(fd) as it:
                    for entry in it:
                        seen += 1
                        if seen > max_walk:
                            break
                        try:
                            est = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat_mod.S_ISLNK(est.st_mode) or (getattr(est, "st_flags", 0) & sf_dataless):
                            continue
                        m_ns = int(getattr(est, "st_mtime_ns", int(est.st_mtime * 1_000_000_000)))
                        if m_ns > latest_ns:
                            latest_ns = m_ns
                        if stat_mod.S_ISDIR(est.st_mode):
                            stack.append(cur / entry.name)
                        elif stat_mod.S_ISREG(est.st_mode):
                            total += int(est.st_size)
            except OSError:
                pass
            finally:
                os.close(fd)
        return total, latest_ns

    for category, root_dir_str in batch:
        root_dir = Path(root_dir_str)
        try:
            fd = os.open(str(root_dir), open_dir_flags)
        except OSError:
            partial = True
            continue
        try:
            with os.scandir(fd) as it:
                for entry in it:
                    if entry.name.startswith("."):
                        continue
                    cand_path = root_dir / entry.name
                    try:
                        est = entry.stat(follow_symlinks=False)
                    except OSError:
                        partial = True
                        continue
                    if stat_mod.S_ISLNK(est.st_mode) or stat_mod.S_ISSOCK(est.st_mode) or stat_mod.S_ISFIFO(est.st_mode):
                        continue
                    if getattr(est, "st_flags", 0) & sf_dataless:
                        continue
                    if not (stat_mod.S_ISDIR(est.st_mode) or stat_mod.S_ISREG(est.st_mode)):
                        continue
                    size_bytes, latest_mtime_ns = _measure_bounded(cand_path, est)
                    plist_bid: str | None = None
                    if category in ("Preferences", "LaunchAgents") and entry.name.lower().endswith(".plist") and stat_mod.S_ISREG(est.st_mode):
                        pl = _read_bounded_plist(cand_path)
                        if pl:
                            raw_bid = pl.get("CFBundleIdentifier") or pl.get("Label")
                            if isinstance(raw_bid, str) and raw_bid.strip():
                                plist_bid = raw_bid.strip()
                    elif stat_mod.S_ISDIR(est.st_mode):
                        for rel_plist in ("Contents/Info.plist", "Info.plist", ".com.apple.containermanagerd.metadata.plist"):
                            pl = _read_bounded_plist(cand_path / rel_plist)
                            if pl:
                                raw_bid = pl.get("CFBundleIdentifier") or pl.get("MCMMetadataIdentifier")
                                if isinstance(raw_bid, str) and raw_bid.strip():
                                    plist_bid = raw_bid.strip()
                                    break
                    entries_out.append(
                        {
                            "category": category,
                            "name": entry.name,
                            "path": str(cand_path),
                            "size_bytes": size_bytes,
                            "latest_mtime_ns": latest_mtime_ns,
                            "plist_bundle_id": plist_bid,
                            "stat": {
                                "dev": int(est.st_dev),
                                "ino": int(est.st_ino),
                                "mtime_ns": int(getattr(est, "st_mtime_ns", int(est.st_mtime * 1_000_000_000))),
                                "size_bytes": int(est.st_size),
                                "link_count": int(est.st_nlink),
                            },
                        }
                    )
        except OSError:
            partial = True
        finally:
            os.close(fd)
    return entries_out, partial


def _extract_candidate_identity(
    entry_name: str,
    *,
    category: str,
    plist_bundle_id: str | None,
) -> tuple[str | None, str | None, str]:
    """Derive `(bundle_id, team_id, display_app_name)` from a library entry name & plist."""
    team_id: str | None = None
    core = entry_name
    team_match = _TEAM_ID_PREFIX_RE.match(entry_name)
    if team_match:
        team_id = team_match.group(1)
        core = team_match.group(2)
    elif entry_name.lower().startswith("group."):
        core = entry_name[len("group.") :]

    if category in ("Preferences", "LaunchAgents") and core.lower().endswith(".plist"):
        core = core[:-6]
    elif category == "Saved Application State" and core.lower().endswith(".savedstate"):
        core = core[:-11]

    bundle_id: str | None = None
    if plist_bundle_id and "." in plist_bundle_id:
        bundle_id = plist_bundle_id.strip()
    elif _REVERSE_DNS_RE.fullmatch(core):
        bundle_id = core

    app_name = bundle_id.rsplit(".", 1)[-1] or core if bundle_id else core
    return bundle_id, team_id, app_name


def _all_pkgutil_receipts(runner: CommandRunner) -> set[str]:
    """Return normalized lowercase non-Apple package IDs from `pkgutil --pkgs`."""
    try:
        res = runner.run(
            ["/usr/sbin/pkgutil", "--pkgs"],
            env=build_clean_cli_env(),
            timeout_s=5.0,
            max_output_bytes=2 * 1_048_576,
        )
    except Exception:
        return set()
    if res.timed_out or res.returncode != 0:
        return set()
    pkgs: set[str] = set()
    for line in res.stdout.splitlines():
        pkg_id = line.strip()
        if not pkg_id or pkg_id.lower().startswith("com.apple."):
            continue
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}", pkg_id):
            pkgs.add(pkg_id.lower())
    return pkgs


def _matches_pkgutil_receipt(
    pkg_ids: set[str],
    *,
    bundle_id: str | None,
    app_name: str,
) -> bool:
    if not pkg_ids:
        return False
    bid_lower = (bundle_id or "").strip().lower()
    v_prefix = _vendor_prefix(bundle_id)
    if bid_lower and any(
        pkg == bid_lower
        or bid_lower.startswith(pkg + ".")
        or pkg.startswith(bid_lower + ".")
        or (v_prefix and pkg.startswith(v_prefix + "."))
        for pkg in pkg_ids
    ):
        return True
    name_norm = _normalize_token(app_name)
    if len(name_norm) >= 4:
        for pkg in pkg_ids:
            pkg_tokens = {_normalize_token(seg) for seg in pkg.split(".")}
            if name_norm in pkg_tokens:
                return True
    return False


def scan_historical_orphans(
    state: DahriAppState,
    *,
    scan_root_overrides: Sequence[Path] | None = None,
    home_dir: Path | None = None,
    runner: CommandRunner | None = None,
    team_id_fn: Callable[[Path], str | None] | None = None,
    now: datetime | None = None,
    inactivity_days: int = _HISTORICAL_INACTIVITY_DAYS,
    use_sandbox: bool = True,
) -> HistoricalOrphanScanResponse:
    """On-demand Process 5 sandboxed scan for >=30d inactive historical app remnants."""
    import sys

    from dahri_core.policy.seatbelt import MAX_ORPHAN_META_ROOTS, run_in_orphan_meta_sandbox

    now_dt = (now or datetime.now(UTC)).astimezone(UTC)
    home = _resolve_home(home_dir)
    validator = PathValidator(home_dir=home)
    cmd_runner = runner or RealCommandRunner()

    inventory = list_installed_apps(
        state,
        scan_root_overrides=scan_root_overrides,
        runner=cmd_runner,
        home_dir=home,
    )
    if inventory.scan_status != "complete":
        return HistoricalOrphanScanResponse(
            scan_status="partial",
            inactivity_days_threshold=inactivity_days,
            orphans=[],
            protected_items=[],
            total_reclaimable_bytes=0,
            scanned_at=now_dt,
        )

    user_lib = home / "Library"
    library_roots: tuple[tuple[str, Path], ...] = (
        ("Application Support", user_lib / "Application Support"),
        ("Caches", user_lib / "Caches"),
        ("Containers", user_lib / "Containers"),
        ("Group Containers", user_lib / "Group Containers"),
        ("Preferences", user_lib / "Preferences"),
        ("Saved Application State", user_lib / "Saved Application State"),
        ("LaunchAgents", user_lib / "LaunchAgents"),
    )

    existing_roots: list[tuple[str, str]] = []
    scan_status: ScanStatus = "complete"
    for category, root_dir in library_roots:
        try:
            st = os.lstat(str(root_dir))
        except FileNotFoundError:
            continue
        except OSError:
            scan_status = "partial"
            continue
        if stat_mod.S_ISLNK(st.st_mode) or not stat_mod.S_ISDIR(st.st_mode):
            continue
        existing_roots.append((category, canonicalize_firmlink_lexical(os.path.abspath(str(root_dir)))))

    raw_entries: list[dict[str, Any]] = []
    for idx in range(0, len(existing_roots), MAX_ORPHAN_META_ROOTS):
        batch = existing_roots[idx : idx + MAX_ORPHAN_META_ROOTS]
        batch_roots = [r for _, r in batch]
        if use_sandbox:
            res = run_in_orphan_meta_sandbox(
                [sys.executable, "-c", _ORPHAN_META_WORKER_SCRIPT, json.dumps(batch)],
                config=state.config,
                meta_roots=batch_roots,
                timeout_s=20.0,
            )
            if res.returncode != 0 or not res.stdout.strip():
                scan_status = "partial"
                continue
            try:
                parsed = json.loads(res.stdout)
            except json.JSONDecodeError:
                scan_status = "partial"
                continue
            if parsed.get("partial"):
                scan_status = "partial"
            raw_entries.extend(parsed.get("entries", []))
        else:
            b_entries, b_partial = _inspect_meta_batch_in_process(batch)
            if b_partial:
                scan_status = "partial"
            raw_entries.extend(b_entries)

    installed_bids = {
        a.bundle_id.strip().lower() for a in inventory.apps if a.bundle_id and a.bundle_id.strip()
    }
    installed_names = {
        _normalize_token(a.name) for a in inventory.apps if len(_normalize_token(a.name)) >= 3
    } | {
        _normalize_token(Path(a.bundle_path).stem)
        for a in inventory.apps
        if len(_normalize_token(Path(a.bundle_path).stem)) >= 3
    }
    pkg_ids = _all_pkgutil_receipts(cmd_runner)

    # Resolve installed Team IDs lazily only if any candidate carries a 10-char Team ID prefix
    has_team_candidate = any(
        _TEAM_ID_PREFIX_RE.match(str(e.get("name", ""))) is not None for e in raw_entries
    )
    installed_team_ids: set[str] = set()
    if has_team_candidate or team_id_fn is not None:
        tid_resolver = team_id_fn or care_installer_macos.team_id
        for app in inventory.apps:
            try:
                tid = tid_resolver(Path(app.bundle_path))
            except Exception:
                tid = None
            if tid and isinstance(tid, str) and tid.strip():
                installed_team_ids.add(tid.strip().upper())

    cutoff_ns = int((now_dt.timestamp() - (inactivity_days * 86_400)) * 1_000_000_000)

    # Pre-scan to detect any <30d active bundle_id across categories so active apps aren't split
    recently_active_bids: set[str] = set()
    for raw in raw_entries:
        bid, _, _ = _extract_candidate_identity(
            str(raw["name"]),
            category=str(raw["category"]),
            plist_bundle_id=raw.get("plist_bundle_id"),
        )
        if bid and int(raw.get("latest_mtime_ns", 0)) > cutoff_ns:
            recently_active_bids.add(bid.lower())

    protected_items: list[HistoricalOrphanProtectedItem] = []
    grouped: dict[str, list[tuple[HistoricalOrphanItem, str, str | None, str | None]]] = {}

    for raw in raw_entries:
        category = str(raw["category"])
        name = str(raw["name"])
        cand_path = Path(str(raw["path"]))
        size_bytes = int(raw.get("size_bytes", 0))
        latest_mtime_ns = int(raw.get("latest_mtime_ns", 0))
        plist_bid = raw.get("plist_bundle_id")

        if name.lower() in _IGNORED_LIBRARY_ENTRIES:
            continue
        if category == "Preferences" and any(
            name.lower().startswith(pref.lower()) for pref in PRESERVED_PLIST_PREFIXES
        ):
            continue

        bundle_id, cand_team_id, app_name = _extract_candidate_identity(
            name, category=category, plist_bundle_id=plist_bid
        )
        bid_lower = (bundle_id or "").strip().lower()
        name_norm = _normalize_token(app_name)

        # Skip Apple / system-critical / Dahri bundles unconditionally
        if (
            bid_lower.startswith("com.apple.")
            or bid_lower in SYSTEM_CRITICAL_BUNDLES
            or bid_lower in APPLE_UNINSTALLABLE_APPS
            or "das6035.dahri" in name.lower()
        ):
            continue

        # Must be identifiable (either reverse-DNS bundle_id, plist bundle_id, or non-generic folder in AppSupport/Caches)
        if not bundle_id and len(name_norm) < 3:
            continue

        # Cross-check against all installed apps
        if bid_lower and (
            bid_lower in installed_bids
            or any(ib.startswith(bid_lower + ".") or bid_lower.startswith(ib + ".") for ib in installed_bids)
        ):
            continue
        if not bundle_id and name_norm in installed_names:
            continue
        if bundle_id and any(
            _matches_app_tokens(
                name,
                bundle_id=app.bundle_id,
                app_name=app.name,
                bundle_stem=Path(app.bundle_path).stem,
            )[0]
            for app in inventory.apps
            if not _matches_app_tokens(
                name,
                bundle_id=app.bundle_id,
                app_name=app.name,
                bundle_stem=Path(app.bundle_path).stem,
            )[1]
        ):
            continue

        # >= 30 days inactivity guard
        if latest_mtime_ns > cutoff_ns or (bid_lower and bid_lower in recently_active_bids):
            continue

        # PathValidator + ML/Apple/browser cache protection
        try:
            validated_path = validator.validate_path(cand_path, scope="uninstall", allow_dirs=True)
        except (PolicyDeniedError, ValidationDahriError):
            continue

        if is_protected_cache_name(validated_path):
            protected_items.append(
                HistoricalOrphanProtectedItem(
                    label=name,
                    path=str(validated_path),
                    category=category,
                    size_bytes=size_bytes,
                    bundle_id=bundle_id,
                    team_id=cand_team_id,
                    reason_code="protected_cache",
                    reason_ko="AI 모델·브라우저·시스템 핵심 캐시는 자동으로 보호해요.",
                )
            )
            continue

        # Cross-check against DATA_PROTECTED_BUNDLES & holdback paths
        if bid_lower in DATA_PROTECTED_BUNDLES or _is_holdback_path(
            validated_path, bundle_id=bundle_id, category=""
        ):
            protected_items.append(
                HistoricalOrphanProtectedItem(
                    label=name,
                    path=str(validated_path),
                    category=category,
                    size_bytes=size_bytes,
                    bundle_id=bundle_id,
                    team_id=cand_team_id,
                    reason_code="data_protected_bundle",
                    reason_ko="개인 금고·중요 데이터 앱은 안전을 위해 자동 정리에서 제외했어요.",
                )
            )
            continue

        # Cross-check against pkgutil --pkgs receipts
        if _matches_pkgutil_receipt(pkg_ids, bundle_id=bundle_id, app_name=app_name):
            protected_items.append(
                HistoricalOrphanProtectedItem(
                    label=name,
                    path=str(validated_path),
                    category=category,
                    size_bytes=size_bytes,
                    bundle_id=bundle_id,
                    team_id=cand_team_id,
                    reason_code="pkgutil_receipt_present",
                    reason_ko="패키지 설치 기록(pkgutil)이 남아 있어 활성 패키지로 보호했어요.",
                )
            )
            continue

        # Cross-check Team ID & vendor/family sibling_present
        pseudo_target = InstalledAppSummary(
            app_id="orphan-probe",
            name=app_name,
            bundle_id=bundle_id,
            bundle_path=f"/Applications/{app_name}.app",
        )
        sibling_by_bundle, _ = _find_siblings(pseudo_target, inventory.apps)
        sibling_by_team = bool(cand_team_id and cand_team_id.upper() in installed_team_ids)
        is_sibling = sibling_by_bundle or sibling_by_team
        if is_sibling and category in (
            "Application Support",
            "Group Containers",
            "Containers",
            "Preferences",
        ):
            protected_items.append(
                HistoricalOrphanProtectedItem(
                    label=name,
                    path=str(validated_path),
                    category=category,
                    size_bytes=size_bytes,
                    bundle_id=bundle_id,
                    team_id=cand_team_id,
                    reason_code="sibling_present",
                    reason_ko="같은 개발사(Team ID)의 설치된 앱이 남아 있어 공유 데이터를 지켜요.",
                )
            )
            continue
        if category == "Group Containers":
            protected_items.append(
                HistoricalOrphanProtectedItem(
                    label=name,
                    path=str(validated_path),
                    category=category,
                    size_bytes=size_bytes,
                    bundle_id=bundle_id,
                    team_id=cand_team_id,
                    reason_code="group_container_holdback",
                    reason_ko="공유 그룹 컨테이너는 다른 앱과 연결될 수 있어 기본 보호 대상이에요.",
                )
            )
            continue

        last_mod_dt = datetime.fromtimestamp(latest_mtime_ns / 1_000_000_000, tz=UTC)
        inactive_days = max(0, int((now_dt - last_mod_dt).total_seconds() // 86_400))
        expected_stat = StatIdentity.model_validate(raw["stat"])
        item = HistoricalOrphanItem(
            item_id=_make_item_id("with_data", str(validated_path)),
            label=name,
            path=str(validated_path),
            category=category,
            size_bytes=size_bytes,
            last_modified_at=last_mod_dt,
            inactive_days=inactive_days,
            bundle_id=bundle_id,
            team_id=cand_team_id,
            expected_stat=expected_stat,
        )
        group_key = bid_lower or name_norm
        grouped.setdefault(group_key, []).append((item, app_name, bundle_id, cand_team_id))

    orphans: list[HistoricalOrphanGroup] = []
    for group_key, members in grouped.items():
        items_list = [m[0] for m in members]
        items_list.sort(key=lambda it: (-it.size_bytes, it.path))
        rep_app_name = next((m[1] for m in members if m[1]), group_key)
        rep_bid = next((m[2] for m in members if m[2]), None)
        rep_tid = next((m[3] for m in members if m[3]), None)
        total_b = sum(it.size_bytes for it in items_list)
        newest_mod = max(it.last_modified_at for it in items_list)
        min_inactive = min(it.inactive_days for it in items_list)
        inferred_bundle = f"/Applications/{rep_app_name}.app"
        orphan_id = f"orphan-{hashlib.sha256(group_key.encode('utf-8')).hexdigest()[:12]}"
        orphans.append(
            HistoricalOrphanGroup(
                orphan_id=orphan_id,
                app_name=rep_app_name,
                bundle_id=rep_bid,
                inferred_bundle_path=inferred_bundle,
                team_id=rep_tid,
                total_bytes=total_b,
                last_modified_at=newest_mod,
                inactive_days=min_inactive,
                items=items_list,
            )
        )

    orphans.sort(key=lambda g: (-g.total_bytes, g.app_name.lower()))
    return HistoricalOrphanScanResponse(
        scan_status=scan_status,
        inactivity_days_threshold=inactivity_days,
        orphans=orphans,
        protected_items=protected_items,
        total_reclaimable_bytes=sum(g.total_bytes for g in orphans),
        scanned_at=now_dt,
    )


__all__ = [
    "BREW_CASK_TOKEN_RE",
    "TRASH_SENTINEL_DEBOUNCE_S",
    "TRASH_SENTINEL_MIN_BYTES",
    "AppBaselineEntry",
    "TrackedRemnantProposal",
    "TrashSentinelTracker",
    "execute_app_uninstall",
    "is_app_remnants_dismissed",
    "list_installed_apps",
    "plan_app_uninstall",
    "scan_historical_orphans",
]
