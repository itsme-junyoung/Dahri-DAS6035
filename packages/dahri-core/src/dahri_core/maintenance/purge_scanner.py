"""Clean-room project build artifact scanner & transactional purge executor."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import plistlib
import sqlite3
import stat
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.parsers import expat

from dahri_core.config import DahriConfig
from dahri_core.errors import (
    SUBCODE_ACTIVE_HANDLE,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.path_validator import (
    PathValidator,
    canonicalize_firmlink_lexical,
    capture_stat_identity,
    verify_stat_identity,
)
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.maintenance.protection import is_protected_cache_name
from dahri_core.maintenance.schemas import (
    ExplanationTuple,
    MaintenanceCandidateItem,
    MaintenanceExecuteRequest,
    MaintenanceExecuteResponse,
    MaintenanceExecutionItemResult,
    PurgePlanRequest,
    PurgePlanResponse,
    RegretTier,
    ScanStatus,
    StatIdentity,
)
from dahri_core.ports.platform import SF_DATALESS, InMemoryFakePlatformAdapter
from dahri_core.schemas import ActionBatchPlan, ApprovalProof, FileAnchorStat
from dahri_core.steward import cache_followup
from dahri_core.steward.agent_paths import in_agent_data, overlaps_agent_data
from dahri_core.steward.sampler import walk_path_size
from dahri_core.storage.exclusions import (
    BUILD_DIR_NAMES,
    GitGuardCache,
    has_sibling_manifest,
    is_sacred_protected,
    matches_upcoming_deadline,
)
from dahri_core.storage.quarantine_plan import build_quarantine_plan

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

PURGE_SCAN_TIMEOUT_S = 10.0
PURGE_MAX_ENTRIES = 50_000
PURGE_MAX_DEPTH = 7
MIN_AGE_DAYS = 7
_CACHEDIR_TAG_SIGNATURE = b"Signature: 8a477f597d28d172789f06886806bc55"
_MAX_MANIFEST_BYTES = 1_048_576
_MAX_PLIST_BYTES = 65_536
_MAX_LAKE_PACKAGES = 256

PURGE_TARGET_NAMES: frozenset[str] = frozenset(
    {
        # JS / Frontend
        "node_modules",
        "dist",
        ".next",
        ".nuxt",
        ".output",
        ".turbo",
        ".parcel-cache",
        ".angular",
        ".svelte-kit",
        ".astro",
        ".expo",
        "coverage",
        # Python
        "venv",
        ".venv",
        ".pytest_cache",
        ".mypy_cache",
        ".tox",
        ".nox",
        ".ruff_cache",
        "__pycache__",
        # Rust / JVM / .NET / Unity
        "target",
        "build",
        ".gradle",
        "bin",
        "obj",
        # Apple / Mobile
        "DerivedData",
        "Pods",
        ".cxx",
        ".build",
        # PHP / Dart / Zig / Infra
        "vendor",
        ".dart_tool",
        ".zig-cache",
        "zig-out",
        ".terragrunt-cache",
    }
)

_SWIFTPM_OUTPUT_DIRS: tuple[str, ...] = (
    "out",
    "index-build",
    "arm64-apple-macosx",
    "x86_64-apple-macosx",
    "aarch64-unknown-linux-gnu",
    "x86_64-unknown-linux-gnu",
)

_SWIFTPM_ARCH_AND_OUT_DIRS: tuple[str, ...] = (
    "out",
    "arm64-apple-macosx",
    "x86_64-apple-macosx",
    "aarch64-unknown-linux-gnu",
    "x86_64-unknown-linux-gnu",
)

# Treat editable office documents as user work even in an old build tree.
_DOCUMENT_SUFFIXES = frozenset({
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pages", ".numbers", ".key",
    ".hwp", ".hwpx", ".odt", ".ods", ".odp",
})

_AUTHORED_MANIFESTS: frozenset[str] = frozenset(
    {
        "Cargo.toml",
        "go.mod",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "Package.swift",
        "pyproject.toml",
    }
)

_NODE_LOCK_PAIRS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("package-lock.json", (".package-lock.json",)),
    ("npm-shrinkwrap.json", (".package-lock.json",)),
    ("pnpm-lock.yaml", (".modules.yaml",)),
    ("yarn.lock", (".yarn-integrity", ".yarn-state.yml")),
)

_NODE_IGNORED_MUTABLE_ENTRIES: frozenset[str] = frozenset(
    {".ds_store", ".cache", ".vite", ".vite-temp", ".vitest-cache"}
)

_DEFAULT_CONTAINER_NAMES: tuple[str, ...] = (
    "Developer",
    "Projects",
    "Code",
    "Workspace",
    "workspace",
    "projects",
    "dev",
    "src",
)

_PROJECT_INDICATORS: frozenset[str] = frozenset(
    {
        ".git",
        "package.json",
        "Cargo.toml",
        "pyproject.toml",
        "Package.swift",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "go.mod",
        "composer.json",
        "lakefile.lean",
        "lakefile.toml",
        "lake-manifest.json",
    }
)

_DOTNET_SUFFIXES: tuple[str, ...] = (".csproj", ".fsproj", ".vbproj")

_SKIP_WALK_DIRS: frozenset[str] = frozenset(
    {".git", ".Trash", "Library", "Applications", "Movies", "Music", "Pictures"}
)

_REGRET_TIER_RECOVERABILITY_KO: dict[RegretTier, str] = {
    0: "바로 재생성 · 복원 대기함에서 되돌릴 수 있어요",
    1: "금방 복구 · 복원 대기함에서 되돌릴 수 있어요",
    2: "시간 소요 · 복원 대기함에서 되돌릴 수 있어요",
    3: "주의 필요 · 복원 대기함에서 되돌릴 수 있어요",
}

_REGRET_TIER_LABEL_KO: dict[RegretTier, str] = {
    0: "바로 재생성",
    1: "금방 복구",
    2: "시간 소요",
    3: "주의 필요",
}


@dataclass(frozen=True)
class _RawPurgeCandidate:
    path: Path
    category: str
    label_ko: str
    source_rule: str
    why_safe_ko: str
    app_tokens: tuple[str, ...] = ()


def _norm_key(path: Path) -> str:
    return canonicalize_firmlink_lexical(os.path.normpath(str(path))).lower()


def _read_cachedir_tag_head(dir_path: Path) -> bytes | None:
    tag_path = dir_path / "CACHEDIR.TAG"
    if not os.path.lexists(str(tag_path)):
        return None
    try:
        fd = os.open(str(tag_path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (getattr(st, "st_flags", 0) & SF_DATALESS):
            return None
        return os.read(fd, 1024)
    except OSError:
        return None
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _cachedir_tag_kind(dir_path: Path) -> tuple[bool, bool]:
    """Return `(is_valid_build_tag, is_swiftpm_tag)` from `CACHEDIR.TAG` first 1024 bytes."""
    head = _read_cachedir_tag_head(dir_path)
    if head is None or not head.startswith(_CACHEDIR_TAG_SIGNATURE):
        return False, False
    head_lower = head.lower()
    is_cargo = b"created by cargo" in head_lower
    is_swiftpm = b"swift package manager" in head_lower
    is_target = dir_path.name in PURGE_TARGET_NAMES
    return (is_target or is_cargo or is_swiftpm), is_swiftpm


def _dir_nonempty(path: Path) -> bool:
    if not path.is_dir() or path.is_symlink():
        return False
    try:
        with os.scandir(path) as it:
            return any(entry.name not in (".", "..") for entry in it)
    except OSError:
        return False


def _decompose_swiftpm_scratch(root: Path) -> list[Path] | None:
    """Decompose SwiftPM `.build` / scratch dirs when `checkouts` or `repositories` exist."""
    if not (_dir_nonempty(root / "checkouts") or _dir_nonempty(root / "repositories")):
        return None

    results: list[Path] = []
    for sub in _SWIFTPM_OUTPUT_DIRS:
        cand = root / sub
        if not os.path.lexists(str(cand)) or cand.is_symlink() or not cand.is_dir():
            continue
        if sub == "index-build" and (
            _dir_nonempty(cand / "checkouts") or _dir_nonempty(cand / "repositories")
        ):
            for nested in _SWIFTPM_ARCH_AND_OUT_DIRS:
                nc = cand / nested
                if os.path.lexists(str(nc)) and not nc.is_symlink() and nc.is_dir():
                    results.append(nc)
        else:
            results.append(cand)
    return results


def _collect_lean_lake_builds(lake_dir: Path) -> list[Path]:
    """Collect `.lake/build` and package `.lake/packages/<pkg>/.lake/build` via `lake-manifest.json`."""
    project_root = lake_dir.parent
    has_lakefile = (project_root / "lakefile.lean").is_file() or (
        project_root / "lakefile.toml"
    ).is_file()
    manifest_path = project_root / "lake-manifest.json"
    if not (has_lakefile and manifest_path.is_file() and not manifest_path.is_symlink()):
        return []

    found: list[Path] = []
    seen: set[str] = set()
    main_build = lake_dir / "build"
    if main_build.is_dir() and not main_build.is_symlink():
        key = _norm_key(main_build)
        seen.add(key)
        found.append(main_build)

    try:
        fd = os.open(str(manifest_path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return found
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > _MAX_MANIFEST_BYTES:
            return found
        data = json.loads(os.read(fd, st.st_size).decode("utf-8", errors="strict"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return found
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)

    if not isinstance(data, dict):
        return found
    pkg_dir = data.get("packagesDir", ".lake/packages")
    if pkg_dir != ".lake/packages":
        return found

    packages = data.get("packages")
    if not isinstance(packages, list):
        return found

    for pkg in packages[:_MAX_LAKE_PACKAGES]:
        if not isinstance(pkg, dict):
            continue
        name = pkg.get("name")
        if (
            not isinstance(name, str)
            or not name
            or "/" in name
            or "\\" in name
            or ".." in name
            or "\x00" in name
        ):
            continue
        pkg_build = lake_dir / "packages" / name / ".lake" / "build"
        if pkg_build.is_dir() and not pkg_build.is_symlink():
            key = _norm_key(pkg_build)
            if key not in seen:
                seen.add(key)
                found.append(pkg_build)
    return found


def _has_dotnet_project_sibling(parent: Path) -> bool:
    try:
        with os.scandir(parent) as it:
            for entry in it:
                if entry.name.lower().endswith(_DOTNET_SUFFIXES) and entry.is_file(
                    follow_symlinks=False
                ):
                    return True
    except OSError:
        return False
    return False


def _validate_dotnet_bin_or_obj(target: Path) -> str | None:
    """Return Korean protected reason if `bin`/`obj` is not a .NET build output."""
    if not _has_dotnet_project_sibling(target.parent):
        return ".NET 프로젝트 파일이 없어 일반 폴더로 보고 보호했어요."
    if target.name == "bin":
        has_config_dir = (target / "Debug").is_dir() or (target / "Release").is_dir()
        if not has_config_dir:
            return ".NET Debug 또는 Release 출력 폴더가 아니어서 보호했어요."
    return None


def _validate_php_vendor(target: Path) -> str | None:
    """Return Korean protected reason unless `vendor` belongs to PHP Composer."""
    parent = target.parent
    is_rails = (
        (parent / "config" / "application.rb").is_file()
        and (parent / "Gemfile").is_file()
        and ((parent / "bin" / "rails").exists() or (parent / "config" / "environment.rb").is_file())
    )
    if is_rails:
        return "Rails 프로젝트의 vendor 폴더는 보호하고 있어요."
    if (parent / "go.mod").is_file():
        return "Go 모듈 vendor 폴더는 보호하고 있어요."
    if not (parent / "composer.json").is_file():
        return "PHP composer.json이 확인되지 않은 vendor 폴더는 보호하고 있어요."
    return None


def _validate_node_modules(target: Path) -> str | None:
    """Require package.json + matching lockfile/marker pair and no post-install edits."""
    parent = target.parent
    pkg_json = parent / "package.json"
    if not os.path.lexists(str(pkg_json)) or pkg_json.is_symlink() or not pkg_json.is_file():
        return "package.json이 없는 node_modules는 안전을 위해 보호했어요."

    matched_marker: Path | None = None
    for lock_name, marker_names in _NODE_LOCK_PAIRS:
        lock_path = parent / lock_name
        if not (lock_path.is_file() and not lock_path.is_symlink()):
            continue
        for marker_name in marker_names:
            marker = target / marker_name
            if marker.is_file() and not marker.is_symlink():
                matched_marker = marker
                break
        if matched_marker is not None:
            break

    if matched_marker is None:
        return "잠금 파일과 설치 기록(.package-lock.json 등) 쌍이 없어 보호했어요."

    try:
        marker_mtime_ns = os.lstat(str(matched_marker)).st_mtime_ns
    except OSError:
        return "설치 기록 시각을 확인할 수 없어 보호했어요."

    try:
        with os.scandir(target) as it:
            for entry in it:
                low = entry.name.lower()
                if low in _NODE_IGNORED_MUTABLE_ENTRIES:
                    continue
                if entry.name.startswith(".") and matched_marker.name == entry.name:
                    continue
                try:
                    est = entry.stat(follow_symlinks=False)
                except OSError:
                    return "내부 파일 상태를 확인할 수 없어 보호했어요."
                if est.st_mtime_ns > marker_mtime_ns:
                    return "패키지 설치 이후 수정된 파일이 있어 보호했어요."
    except OSError:
        return "node_modules 내부를 확인할 수 없어 보호했어요."

    return None


def _origin_issue(path: Path, rule: str) -> str | None:
    """A name or a generic cache tag alone does not prove a rebuild is possible."""
    if path.name == "node_modules":
        return _validate_node_modules(path)
    if path.name == ".build":
        if _decompose_swiftpm_scratch(path) is not None:
            return "의존성 원본이 있어 빌드 폴더 전체를 옮기지 않아요."
        markers = (path.parent / "Package.swift", path / "workspace-state.json", path / "build.db")
        if not any(p.is_file() and not p.is_symlink() for p in markers) and not _cachedir_tag_kind(path)[1]:
            return "Swift 프로젝트나 빌드 기록을 확인할 수 없어 보호했어요."
    if rule == "swiftpm_scratch" and not any(
        path in (_decompose_swiftpm_scratch(p) or []) for p in (path.parent, path.parent.parent)
    ):
        return "Swift 빌드 출력의 위치를 다시 확인해야 해요."
    if rule == "cachedir_tag" and not _cachedir_tag_kind(path)[0]:
        return "캐시 표식이 바뀌어 보호했어요."
    if path.name in ("bin", "obj"):
        return _validate_dotnet_bin_or_obj(path)
    if path.name == "vendor":
        return _validate_php_vendor(path)
    if rule == "lean_lake":
        # Includes the nested .lake/packages/<package>/.lake/build layout.
        if not any(path in _collect_lean_lake_builds(p) for p in path.parents[:4] if p.name == ".lake"):
            return "Lean 프로젝트의 빌드 근거를 확인할 수 없어요."
        return None
    if path.name in ("dist", "build", "target"):
        if path.name == "target" and (path / ".rustc_info.json").is_file():
            return None
        if not has_sibling_manifest(
            path,
            exists_fn=lambda p: not p.is_symlink() and p.is_file(),
            dir_names_fn=lambda p: [d.name for d in p.iterdir() if not d.is_symlink() and d.is_dir()],
        ):
            return "프로젝트 명세가 없어 일반 폴더로 보고 보호했어요."
    if path.name == "DerivedData" and not ((path / "info.plist").is_file() or (path / "Build").is_dir()):
        return "Xcode 빌드 기록이 없어 보호했어요."
    return None


def _collect_launch_agent_refs(home: Path) -> tuple[frozenset[Path], bool]:
    """Read `~/Library/LaunchAgents/*.plist` (non-sudo, bounded) and return referenced paths."""
    agents_dir = home / "Library" / "LaunchAgents"
    try:
        if not stat.S_ISDIR(agents_dir.lstat().st_mode):
            return frozenset(), True
    except FileNotFoundError:
        return frozenset(), False
    except OSError:
        return frozenset(), True

    refs: set[Path] = set()
    unreadable = False
    try:
        with os.scandir(agents_dir) as it:
            entries = [e for e in it if e.name.endswith(".plist")]
    except OSError:
        return frozenset(), True

    for entry in entries:
        try:
            fd = os.open(entry.path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        except OSError:
            unreadable = True
            continue
        try:
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or (getattr(st, "st_flags", 0) & SF_DATALESS)
                    or not 0 < st.st_size <= _MAX_PLIST_BYTES):
                unreadable = True
                continue
            parsed = plistlib.loads(os.read(fd, st.st_size))
        except (OSError, plistlib.InvalidFileException, expat.ExpatError, ValueError):
            unreadable = True
            continue
        finally:
            with contextlib.suppress(OSError):
                os.close(fd)

        if not isinstance(parsed, dict):
            unreadable = True
            continue

        raw_values: list[str] = []
        prog = parsed.get("Program")
        if isinstance(prog, str):
            raw_values.append(prog)
        args = parsed.get("ProgramArguments")
        if isinstance(args, list):
            raw_values.extend(a for a in args if isinstance(a, str))
        wdir = parsed.get("WorkingDirectory")
        if isinstance(wdir, str):
            raw_values.append(wdir)
        env_map = parsed.get("EnvironmentVariables")
        if isinstance(env_map, dict):
            raw_values.extend(v for v in env_map.values() if isinstance(v, str))

        for raw_val in raw_values:
            cand = raw_val.strip()
            if not cand.startswith("/"):
                continue
            norm = Path(canonicalize_firmlink_lexical(os.path.normpath(cand)))
            refs.add(norm)
            if os.path.exists(str(norm)):
                with contextlib.suppress(OSError):
                    refs.add(Path(canonicalize_firmlink_lexical(os.path.realpath(str(norm)))))

    return frozenset(refs), unreadable


def _launch_agent_protects(candidate: Path, refs: frozenset[Path]) -> bool:
    cand_norm = Path(canonicalize_firmlink_lexical(os.path.normpath(str(candidate))))
    cand_real = cand_norm
    with contextlib.suppress(OSError):
        if cand_norm.exists():
            cand_real = Path(canonicalize_firmlink_lexical(os.path.realpath(str(cand_norm))))

    for ref in refs:
        if (
            ref in (cand_norm, cand_real)
            or ref.is_relative_to(cand_norm)
            or ref.is_relative_to(cand_real)
            or cand_norm.is_relative_to(ref)
        ):
            return True
    return False


def _discover_default_purge_roots(state: DahriAppState, home: Path) -> list[Path]:
    if state.config.w3_diagnostic_roots:
        return [Path(os.path.expanduser(str(r))) for r in state.config.w3_diagnostic_roots]

    roots: list[Path] = []
    seen: set[str] = set()
    for name in _DEFAULT_CONTAINER_NAMES:
        cand = home / name
        if cand.is_dir() and not cand.is_symlink():
            key = _norm_key(cand)
            if key not in seen:
                seen.add(key)
                roots.append(cand)

    # Also scan direct home subdirectories that contain project indicators
    try:
        with os.scandir(home) as it:
            for entry in it:
                if entry.name.startswith(".") or entry.name in _SKIP_WALK_DIRS or entry.is_symlink():
                    continue
                if entry.name in ("Desktop", "Documents", "Downloads", "Public"):
                    continue
                sub = home / entry.name
                if not sub.is_dir() or overlaps_agent_data(sub) or in_agent_data(sub):
                    continue
                key = _norm_key(sub)
                if key in seen:
                    continue
                try:
                    with os.scandir(sub) as sub_it:
                        for child in sub_it:
                            if child.name in _PROJECT_INDICATORS or (
                                child.is_dir(follow_symlinks=False)
                                and any((Path(child.path) / ind).exists() for ind in _PROJECT_INDICATORS)
                            ):
                                seen.add(key)
                                roots.append(sub)
                                break
                except OSError:
                    continue
    except OSError:
        pass
    return roots


def _measure_dir_bytes(path: Path) -> tuple[int, ScanStatus]:
    walked = walk_path_size(
        path,
        timeout_s=2.0,
        max_entries=50_000,
        fences=None,
        require_canonical_root=False,
        aggregate_only=True,
    )
    if walked.status == "unavailable" or walked.bytes is None:
        return 0, "partial"
    return max(0, walked.bytes), ("complete" if walked.status == "complete" else "partial")


def _app_tokens_for_artifact(path: Path) -> tuple[str, ...]:
    low = path.name.lower()
    if low == "node_modules" or low in {".next", ".nuxt", ".turbo", ".parcel-cache", ".output"}:
        return ("node", "npm", "pnpm", "yarn", "bun", "vite", "next")
    if low in {"venv", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}:
        return ("python", "pytest", "uvicorn", "uv")
    if low == "target":
        return ("cargo", "rustc", "java", "mvn")
    if low in {".build", "out", "index-build"} or "apple-macosx" in low or "linux-gnu" in low:
        return ("swift", "swift-frontend", "xcodebuild")
    if low in {"bin", "obj"}:
        return ("dotnet", "msbuild")
    if low == "vendor":
        return ("php", "composer")
    if low == "build" and path.parent.name == ".lake":
        return ("lake", "lean")
    if low in {".gradle", "build"}:
        return ("gradle", "java")
    return ()


@dataclass(frozen=True)
class ProjectDecision:
    reason: str | None = None
    proof: str | None = None
    incomplete: bool = False
    active: bool = False


class _ProtectedEntry(Exception):
    """Known protection reason, distinct from a failed or incomplete traversal."""


class ProjectCacheChecks:
    """Identical project protection at recommendation, manual review and approval."""

    def __init__(
        self, config: DahriConfig, now_epoch: float, guard: ActiveHandleGuard,
        *, force_handles: bool = False, git_cache: GitGuardCache | None = None,
    ) -> None:
        self.config = config
        self.now = now_epoch
        self.guard = guard
        self.validator = PathValidator()
        self.launch_refs, self.launch_unreadable = _collect_launch_agent_refs(self.validator.home)
        self.force_handles = force_handles
        self.git = git_cache or GitGuardCache(now_epoch=now_epoch)

    def check(self, path: Path, *, rule: str = "", app_tokens: tuple[str, ...] | None = None) -> ProjectDecision:
        try:
            path = self.validator.validate_path(path, scope="purge")
            if (not path.is_dir() or is_protected_cache_name(path)
                    or is_sacred_protected(path, self.config.sacred_fences)
                    or (path.name.lower() in BUILD_DIR_NAMES and path.name not in PURGE_TARGET_NAMES)):
                return ProjectDecision("정리할 수 있는 빌드 폴더인지 확인할 수 없어요.")
            origin = _origin_issue(path, rule)
            if origin:
                return ProjectDecision(origin)
            if self.git.protects_artifact(path):
                return ProjectDecision("Git으로 추적하는 파일이 있어 보호했어요.")
            active, _ = self.git.is_active_git_repo(path, active_days=14)
            if active:
                return ProjectDecision("작업 중이거나 최근 14일 안에 바뀐 저장소라 보호했어요.")
            if matches_upcoming_deadline(
                path, self.config.deadlines, window_days=7, today=datetime.fromtimestamp(self.now).date(),
            )[0]:
                return ProjectDecision("7일 안에 마감이 있어 보호했어요.")
            if self.launch_unreadable:
                return ProjectDecision("자동 실행 설정을 확인할 수 없어요.", incomplete=True)
            if _launch_agent_protects(path, self.launch_refs):
                return ProjectDecision("자동 실행 설정에서 쓰는 폴더라 그대로 둬요.")
            tree = self._tree(path, bind_proof=bool(rule))
            if tree.reason:
                return tree
            snap = self.guard.probe(force=self.force_handles)
            if snap.state == "unknown":
                return ProjectDecision("열린 파일 상태를 확인할 수 없어요.", incomplete=True, active=True)
            blocked, reason = self.guard.is_path_active_or_protected(
                path, app_tokens=_app_tokens_for_artifact(path) if app_tokens is None else app_tokens,
            )
            if blocked:
                return ProjectDecision(reason or "사용 중인 폴더라 보호했어요.", active=True)
            return tree
        except _ProtectedEntry as exc:
            return ProjectDecision(str(exc))
        except (OSError, PolicyDeniedError, ValidationDahriError):
            return ProjectDecision("폴더 내부를 끝까지 확인할 수 없어 보호했어요.", incomplete=True)

    def verify_tree(self, path: Path, expected: str | None) -> None:
        """Recheck every approved manual tree, including nonstandard cache names."""
        try:
            current = self._tree(path, bind_proof=True)
        except (OSError, _ProtectedEntry, PolicyDeniedError, ValidationDahriError) as exc:
            raise ToctouAnchorDriftError("폴더 내부를 다시 확인할 수 없어요.") from exc
        if not expected or current.proof != expected:
            raise ToctouAnchorDriftError("점검 후 폴더가 달라졌어요. 다시 확인해 주세요.")

    def _tree(self, path: Path, *, bind_proof: bool) -> ProjectDecision:
        # A write to an existing file changes neither the parent mtime nor necessarily its size.
        root = path.lstat()
        cutoff = int((self.now - MIN_AGE_DAYS * 86400) * 1_000_000_000)
        recent = ProjectDecision("최근 7일 안에 폴더나 내부 파일이 바뀌어 보호했어요.")
        if root.st_mtime_ns > cutoff:
            return recent
        newest = root.st_mtime_ns
        entries: list[bytes] = []
        if bind_proof:
            entries.append(str((root.st_dev, root.st_ino, root.st_mode, root.st_ctime_ns)).encode())
        deadline = time.monotonic() + 2.0

        def inspect(child: Path, st: os.stat_result) -> None:
            nonlocal newest
            if (time.monotonic() >= deadline or st.st_dev != root.st_dev
                    or getattr(st, "st_flags", 0) & SF_DATALESS):
                raise PolicyDeniedError("확인하지 못한 항목이 있어요.", param="path")
            if (is_sacred_protected(child, self.config.sacred_fences)
                    or child.name.endswith("-keypair.json")
                    or (stat.S_ISREG(st.st_mode) and st.st_nlink > 1)):
                raise _ProtectedEntry("민감한 경로나 다른 위치와 연결된 파일이 있어 보호했어요.")
            if (child.suffix.lower() in _DOCUMENT_SUFFIXES
                    or (child.parent == path and child.name in _AUTHORED_MANIFESTS)):
                raise _ProtectedEntry("직접 작성한 문서나 프로젝트 설정일 수 있어 보호했어요.")
            newest = max(newest, st.st_mtime_ns)
            # Only manual plans store a digest. Prepared reviews already bind their own proof.
            if bind_proof:
                entries.append(os.fsencode(child) + b"\0" + str((
                    st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns,
                )).encode())

        self.validator.validate_tree_safe(path, max_entries=PURGE_MAX_ENTRIES, inspect_entry=inspect)
        if newest > cutoff:
            return recent
        end = path.lstat()
        if (time.monotonic() >= deadline or not os.path.samestat(root, end)
                or root.st_ctime_ns != end.st_ctime_ns or root.st_mtime_ns != end.st_mtime_ns):
            return ProjectDecision("점검 중 폴더가 달라졌어요.", incomplete=True)
        proof = hashlib.sha256(b"\0".join(sorted(entries))).hexdigest() if bind_proof else None
        return ProjectDecision(proof=proof)


def verify_manual_project_proofs(plan: ActionBatchPlan, config: DahriConfig) -> None:
    checks = ProjectCacheChecks(config, time.time(), ActiveHandleGuard())
    for action in plan.actions:
        checks.verify_tree(Path(action.source_path), plan.project_cache_proofs.get(action.action_id))


def overview_project_proofs(plan: ActionBatchPlan, config: DahriConfig) -> dict[str, str]:
    """Bind and recheck the project subset of a storage overview selection."""
    checks: ProjectCacheChecks | None = None
    proofs: dict[str, str] = {}
    for action in plan.actions:
        path = Path(action.source_path)
        if action.op != "quarantine_move" or path.name.lower() not in BUILD_DIR_NAMES:
            continue
        if checks is None:
            checks = ProjectCacheChecks(config, time.time(), ActiveHandleGuard(), force_handles=True)
        decision = checks.check(path, rule="storage_xray")
        if decision.reason or not decision.proof:
            raise PolicyDeniedError(decision.reason or "폴더를 다시 확인해 주세요.", param="paths")
        proofs[action.action_id] = decision.proof
    return proofs


def _item_id_for(source_rule: str, path: Path) -> str:
    digest = hashlib.sha256(f"{source_rule}:{path}".encode()).hexdigest()[:10]
    return f"purge-{source_rule}-{digest}"


def _apply_covered_by_dedup(
    items: list[MaintenanceCandidateItem],
) -> list[MaintenanceCandidateItem]:
    if len(items) <= 1:
        return items
    by_path = [(Path(canonicalize_firmlink_lexical(it.path)), it) for it in items]
    out: list[MaintenanceCandidateItem] = []
    for cur_path, item in by_path:
        closest: tuple[Path, MaintenanceCandidateItem] | None = None
        for other_path, other_item in by_path:
            if other_item.item_id == item.item_id or other_path == cur_path:
                continue
            if cur_path.is_relative_to(other_path) and (
                closest is None or len(other_path.parts) > len(closest[0].parts)
            ):
                closest = (other_path, other_item)
        if closest is not None:
            anc = closest[1]
            out.append(
                item.model_copy(
                    update={
                        "covered_by": anc.item_id,
                        "net_size_bytes": 0,
                        "selected_by_default": False,
                        "metadata": {**item.metadata, "covered_by_path": anc.path},
                    }
                )
            )
        else:
            out.append(item)
    return out


def _build_raw_candidates_from_walk(
    roots: Sequence[Path],
    *,
    max_entries: int,
    timeout_seconds: float,
) -> tuple[list[_RawPurgeCandidate], ScanStatus]:
    deadline = time.monotonic() + max(0.01, timeout_seconds)
    entries_seen = 0
    scan_status: ScanStatus = "complete"
    candidates: list[_RawPurgeCandidate] = []
    seen_paths: set[str] = set()

    def _add(cand: _RawPurgeCandidate) -> None:
        key = _norm_key(cand.path)
        if key not in seen_paths:
            seen_paths.add(key)
            candidates.append(cand)

    stack: list[tuple[Path, int]] = [(root, 0) for root in reversed(roots)]
    while stack:
        if entries_seen >= max_entries or time.monotonic() >= deadline:
            scan_status = "partial"
            break
        cur_dir, depth = stack.pop()
        if depth > PURGE_MAX_DEPTH:
            continue

        try:
            with os.scandir(cur_dir) as it:
                dir_entries = sorted(it, key=lambda e: e.name)
        except PermissionError:
            scan_status = "partial"
            continue
        except OSError:
            continue

        for entry in dir_entries:
            entries_seen += 1
            if entries_seen > max_entries or time.monotonic() >= deadline:
                scan_status = "partial"
                break
            if entry.is_symlink():
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISDIR(st.st_mode):
                continue
            if getattr(st, "st_flags", 0) & SF_DATALESS:
                continue

            sub = Path(entry.path)
            if entry.name in _SKIP_WALK_DIRS or in_agent_data(sub):
                continue

            # Only classify artifacts strictly below scan root (depth >= 0's child -> depth + 1 >= 1)
            # 1. Lean 4 .lake
            if entry.name == ".lake":
                lake_builds = _collect_lean_lake_builds(sub)
                for lb in lake_builds:
                    _add(
                        _RawPurgeCandidate(
                            path=lb,
                            category="lean_lake",
                            label_ko=f"Lean Lake 빌드 산출물 · {lb.parent.parent.name}",
                            source_rule="lean_lake",
                            why_safe_ko="lake build로 다시 컴파일할 수 있는 Lean 4 산출물이에요.",
                            app_tokens=("lake", "lean"),
                        )
                    )
                continue

            # 2. CACHEDIR.TAG check (depth 2..7 or inside target)
            tag_valid, tag_swiftpm = _cachedir_tag_kind(sub)
            if entry.name == ".build" or tag_swiftpm:
                decomposed = _decompose_swiftpm_scratch(sub)
                if decomposed is not None:
                    for piece in decomposed:
                        _add(
                            _RawPurgeCandidate(
                                path=piece,
                                category="swiftpm",
                                label_ko=f"SwiftPM 빌드 산출물 · {sub.parent.name}/{piece.name}",
                                source_rule="swiftpm_scratch",
                                why_safe_ko="checkouts와 repositories를 남긴 채 빌드 출력만 비울 수 있어요.",
                                app_tokens=("swift", "swift-frontend", "xcodebuild"),
                            )
                        )
                    continue
                _add(
                    _RawPurgeCandidate(
                        path=sub,
                        category="swiftpm",
                        label_ko=f"SwiftPM 빌드 산출물 · {sub.parent.name}",
                        source_rule="swiftpm_build",
                        why_safe_ko="SwiftPM이 빌드할 때 만든 파일이에요.",
                        app_tokens=("swift", "swift-frontend", "xcodebuild"),
                    )
                )
                continue

            if tag_valid:
                _add(
                    _RawPurgeCandidate(
                        path=sub,
                        category="cachedir_tag",
                        label_ko=f"빌드 캐시 태그 폴더 · {sub.parent.name}/{sub.name}",
                        source_rule="cachedir_tag",
                        why_safe_ko="CACHEDIR.TAG 표준 표식이 확인된 빌드 캐시 폴더예요.",
                        app_tokens=_app_tokens_for_artifact(sub),
                    )
                )
                continue

            # 3. Standard PURGE_TARGET_NAMES
            if entry.name in PURGE_TARGET_NAMES:
                rule = f"target_{entry.name.lstrip('.').lower()}"
                label = f"빌드 산출물 · {sub.parent.name}/{sub.name}"
                why = "패키지를 설치하거나 프로젝트를 빌드할 때 생긴 파일이에요."

                if entry.name in ("bin", "obj"):
                    rule = "dotnet_build"
                    label = f".NET 빌드 산출물 · {sub.parent.name}/{sub.name}"
                    why = "dotnet build로 다시 생성되는 .NET 출력 폴더예요."
                elif entry.name == "vendor":
                    rule = "php_vendor"
                    label = f"Composer 의존성 · {sub.parent.name}/vendor"
                    why = "composer install로 다시 받을 수 있는 PHP 의존성 폴더예요."
                elif entry.name == "node_modules":
                    rule = "node_modules"
                    label = f"Node.js 패키지 · {sub.parent.name}/node_modules"
                    why = "잠금 파일과 설치 기록이 확인된 Node.js 의존성 폴더예요."

                _add(
                    _RawPurgeCandidate(
                        path=sub,
                        category=rule,
                        label_ko=label,
                        source_rule=rule,
                        why_safe_ko=why,
                        app_tokens=_app_tokens_for_artifact(sub),
                    )
                )
                continue

            if depth + 1 < PURGE_MAX_DEPTH:
                stack.append((sub, depth + 1))

    return candidates, scan_status


def plan_purge_artifacts(
    state: DahriAppState,
    req: PurgePlanRequest,
    *,
    max_entries: int = PURGE_MAX_ENTRIES,
    timeout_seconds: float = PURGE_SCAN_TIMEOUT_S,
    now_epoch: float | None = None,
) -> PurgePlanResponse:
    """Scan project roots for build artifacts with Git, deadline, handle & LaunchAgent guards."""
    validator = PathValidator()
    home = validator.home
    guard: ActiveHandleGuard = getattr(state, "handle_guard", None) or ActiveHandleGuard()
    now_ts = now_epoch if now_epoch is not None else time.time()

    raw_roots = (
        [Path(os.path.expanduser(r)) for r in req.roots]
        if req.roots is not None
        else _discover_default_purge_roots(state, home)
    )
    validated_roots: list[Path] = []
    seen_root_keys: set[str] = set()
    scan_status: ScanStatus = "complete"

    for r in raw_roots:
        valid_root = validator.validate_path(r, scope="purge")
        if not valid_root.is_dir():
            continue
        key = _norm_key(valid_root)
        if key not in seen_root_keys:
            seen_root_keys.add(key)
            validated_roots.append(valid_root)

    raw_candidates, walk_status = _build_raw_candidates_from_walk(
        validated_roots,
        max_entries=max_entries,
        timeout_seconds=timeout_seconds,
    )
    if walk_status != "complete":
        scan_status = "partial"

    checks = ProjectCacheChecks(state.config, now_ts, guard)

    items: list[MaintenanceCandidateItem] = []
    protected_items: list[MaintenanceCandidateItem] = []

    def _add_protected(cand: _RawPurgeCandidate, size_bytes: int, reason_ko: str, stat_id: StatIdentity | None) -> None:
        protected_items.append(
            MaintenanceCandidateItem(
                item_id=_item_id_for(cand.source_rule, cand.path),
                domain="purge",
                label=cand.label_ko,
                path=str(cand.path),
                category=cand.category,
                size_bytes=size_bytes,
                net_size_bytes=0,
                covered_by=None,
                regret_tier=2,
                selected_by_default=False,
                disposal_mode="quarantine",
                undoable=True,
                explanation=ExplanationTuple(
                    source_rule=cand.source_rule,
                    size_bytes=size_bytes,
                    regret_tier=2,
                    recoverability=_REGRET_TIER_RECOVERABILITY_KO[2],
                    why_safe=cand.why_safe_ko,
                    why_kept_if_filtered=reason_ko,
                ),
                expected_stat=stat_id,
                protected_reason=reason_ko,
                metadata={"regret_label_ko": _REGRET_TIER_LABEL_KO[2]},
            )
        )

    generated_at = datetime.now(UTC)
    history_at = datetime.fromtimestamp(now_ts, UTC)
    paused: set[str] = set()
    regenerated: dict[str, int] = {}
    churn_scores: dict[str, float] = {}
    db = getattr(state, "db", None)
    if db is not None:
        with contextlib.suppress(sqlite3.Error, ValueError, TypeError, OSError):
            paused = cache_followup.paused_keys(db, history_at)
            regenerated = cache_followup.regeneration_counts(db, history_at)
            churn_scores = cache_followup.churn_scores_by_path(db, history_at)
    service = getattr(state, "steward_service", None)
    caches = service.personal.caches if service and service.personal else None
    roots = caches._roots(state.config) if caches and (paused or regenerated) else {}

    for cand in raw_candidates:
        try:
            valid_path = validator.validate_path(cand.path, scope="purge")
        except (PolicyDeniedError, ValidationDahriError) as exc:
            _add_protected(cand, 0, exc.message, None)
            continue

        if is_protected_cache_name(valid_path):
            _add_protected(cand, 0, "모델·시스템 핵심 캐시라 보호하고 있어요.", None)
            continue

        try:
            stat_id = capture_stat_identity(valid_path)
        except OSError:
            scan_status = "partial"
            continue

        size_bytes, size_status = _measure_dir_bytes(valid_path)
        if size_status != "complete":
            scan_status = "partial"
            _add_protected(cand, size_bytes, "크기를 끝까지 확인할 수 없어 보호했어요.", stat_id)
            continue
        decision = checks.check(valid_path, rule=cand.source_rule, app_tokens=cand.app_tokens)
        if decision.reason:
            if decision.incomplete:
                scan_status = "partial"
            _add_protected(cand, size_bytes, decision.reason, stat_id)
            continue

        regret_tier: RegretTier = 1
        norm_key = _norm_key(valid_path)
        item_churn_score = churn_scores.get(norm_key, 0.0)
        # An explicit pause takes precedence over the recommendation for this project.
        target = caches.target(valid_path, roots, state.config) if caches and roots else None
        repeats = regenerated.get(target, 0) if target else 0
        is_paused = target in paused
        is_churn_demoted = is_paused or repeats > 0 or item_churn_score > 0.0
        cand_metadata: dict[str, Any] = {
            "regret_label_ko": _REGRET_TIER_LABEL_KO[regret_tier],
            "app_tokens": list(cand.app_tokens),
            "recent_within_7d": False,
            "project_proof": decision.proof,
        }
        if is_churn_demoted:
            cand_metadata["churn_demoted"] = True
            cand_metadata["churn_note_ko"] = "정리한 뒤 다시 쌓인 기록이 있어요"
            if item_churn_score > 0.0:
                cand_metadata["churn_score"] = item_churn_score

        items.append(
            MaintenanceCandidateItem(
                item_id=_item_id_for(cand.source_rule, valid_path),
                domain="purge",
                label=cand.label_ko,
                path=str(valid_path),
                category=cand.category,
                size_bytes=size_bytes,
                net_size_bytes=size_bytes,
                covered_by=None,
                regret_tier=regret_tier,
                selected_by_default=not is_paused and not cache_followup.is_recurring(repeats),
                disposal_mode="quarantine",
                undoable=True,
                explanation=ExplanationTuple(
                    source_rule=cand.source_rule,
                    size_bytes=size_bytes,
                    regret_tier=regret_tier,
                    recoverability=_REGRET_TIER_RECOVERABILITY_KO[regret_tier],
                    why_safe=cand.why_safe_ko,
                ),
                expected_stat=stat_id,
                churn_demoted=is_churn_demoted,
                churn_score=item_churn_score,
                metadata=cand_metadata,
            )
        )

    deduped_items = _apply_covered_by_dedup(items)
    deduped_items.sort(
        key=lambda it: (
            1 if it.covered_by else 0,
            1 if it.churn_demoted else 0,
            it.churn_score,
            -it.net_size_bytes,
        )
    )
    gross_bytes = sum(it.size_bytes for it in deduped_items)
    net_bytes = sum(it.net_size_bytes for it in deduped_items)

    plan_id, grant = state.maintenance_plans.create_plan(
        domain="purge",
        scan_status=scan_status,
        target_paths=[it.path for it in deduped_items],
        payload={
            "items": [it.model_dump(mode="json") for it in deduped_items],
            "protected_item_ids": [it.item_id for it in protected_items],
            "configured_roots": sorted(map(str, state.config.w3_diagnostic_roots)),
            "quarantine_dir": str(state.config.quarantine_dir),
        },
        total_bytes=net_bytes,
        now=generated_at,
    )
    return PurgePlanResponse(
        plan_id=plan_id,
        scan_status=scan_status,
        items=deduped_items,
        protected_items=protected_items,
        gross_reclaimable_bytes=gross_bytes,
        net_reclaimable_bytes=net_bytes,
        approval_grant=grant,
        generated_at=generated_at,
    )


def _quarantine_anchor(
    state: DahriAppState,
    path: Path,
    expected_stat: StatIdentity,
) -> FileAnchorStat | None:
    qdir = Path(canonicalize_firmlink_lexical(os.path.expanduser(str(state.config.quarantine_dir))))
    probe = qdir
    while not os.path.lexists(probe) and probe != probe.parent:
        probe = probe.parent
    try:
        destination = probe.lstat()
        if not stat.S_ISDIR(destination.st_mode):
            raise PolicyDeniedError("복원 대기함 위치를 확인할 수 없어요.", param="path")
        if verify_stat_identity(path, expected_stat).dev != destination.st_dev:
            # Finder Trash is only for a confirmed volume boundary.
            return None
    except OSError as exc:
        raise PolicyDeniedError("디스크를 확인할 수 없어 중단했어요.", param="path") from exc

    _ensure_fake_platform_seeded(state, path, expected_stat)
    anchor = state.platform.stat_identity(path)
    writable, same_vol, _ = state.policy.quarantine_volume_state(anchor)
    if not writable or not same_vol:
        raise PolicyDeniedError("복원 대기함에 옮길 수 없어 중단했어요.", param="path")
    verify_stat_identity(path, expected_stat)
    return anchor


def _ensure_fake_platform_seeded(
    state: DahriAppState,
    path: Path,
    expected_stat: StatIdentity,
) -> None:
    if not isinstance(state.platform, InMemoryFakePlatformAdapter):
        return
    if str(path) not in state.platform._entries:
        state.platform.seed_file(
            path,
            content=b"",
            is_directory=path.is_dir(),
            mtime_ns=expected_stat.mtime_ns,
        )


def execute_purge_artifacts(
    state: DahriAppState,
    req: MaintenanceExecuteRequest,
) -> MaintenanceExecuteResponse:
    """Execute user-approved project build purge with TOCTOU verify and WAL quarantine."""
    claimed = state.maintenance_plans.claim_approval_token(
        plan_id=req.plan_id,
        domain="purge",
        approval_token=req.approval_token,
    )
    payload = claimed["payload"]
    if (payload.get("configured_roots") != sorted(map(str, state.config.w3_diagnostic_roots))
            or payload.get("quarantine_dir") != str(state.config.quarantine_dir)):
        raise PolicyDeniedError("정리 범위가 달라졌어요. 폴더를 다시 확인해 주세요.", param="plan_id")
    plan_items = [
        MaintenanceCandidateItem.model_validate(raw) for raw in payload.get("items", [])
    ]
    items_by_id = {it.item_id: it for it in plan_items}
    protected_ids = set(payload.get("protected_item_ids", []))

    selected_items: list[MaintenanceCandidateItem] = []
    seen_selected_ids: set[str] = set()
    for item_id in req.selected_item_ids:
        if item_id in protected_ids:
            raise PolicyDeniedError(
                "보호 대상 빌드 산출물은 비울 수 없어요.",
                param="selected_item_ids",
            )
        cand = items_by_id.get(item_id)
        if cand is None:
            raise ValidationDahriError(
                f"실행 계획에 없는 항목이에요: {item_id}",
                param="selected_item_ids",
            )
        if item_id not in seen_selected_ids:
            seen_selected_ids.add(item_id)
            selected_items.append(cand)

    now = datetime.now(UTC)
    if not selected_items:
        return MaintenanceExecuteResponse(
            plan_id=req.plan_id,
            domain="purge",
            results=[],
            total_bytes_reclaimed=0,
            quarantine_batch_id=None,
            undoable=False,
            restore_guidance_ko="선택한 항목이 없어 변경된 내용이 없어요.",
            audit_ids=[],
            executed_at=now,
        )

    validator = PathValidator()
    guard: ActiveHandleGuard = getattr(state, "handle_guard", None) or ActiveHandleGuard()
    checks = ProjectCacheChecks(state.config, now.timestamp(), guard, force_handles=True)

    results: list[MaintenanceExecutionItemResult] = []
    audit_ids: list[str] = []
    blocked: dict[str, tuple[str, str]] = {}

    # Check the whole selection before staging any move, even on another volume.
    for item in selected_items:
        target_path = validator.validate_path(Path(item.path), scope="purge")

        if item.expected_stat is None:
            raise ToctouAnchorDriftError(
                f"실행 전 파일 기준 정보가 없어 중단했어요: {target_path.name}",
                param="selected_item_ids",
            )

        try:
            verify_stat_identity(target_path, item.expected_stat)
        except ToctouAnchorDriftError:
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain="purge",
                action_id=item.item_id,
                target_path=item.path,
                outcome="blocked",
                bytes_reclaimed=0,
                error_code="E_TOCTOU_ANCHOR_DRIFT",
                executed_at=now,
            )
            raise

        decision = checks.check(
            target_path, rule=item.explanation.source_rule,
            app_tokens=tuple(str(t) for t in item.metadata.get("app_tokens", ())),
        )
        if decision.reason or not decision.proof or decision.proof != item.metadata.get("project_proof"):
            blocked[item.item_id] = (
                SUBCODE_ACTIVE_HANDLE if decision.active else "E_POLICY_DENIED",
                decision.reason or "점검 이후 내용이 바뀌어 보호했어요.",
            )

    ready_items: list[MaintenanceCandidateItem] = []
    for item in selected_items:
        code: str | None
        if blocked:
            outcome = "blocked"
            code, detail = blocked.get(
                item.item_id, ("E_POLICY_DENIED", "다른 선택 항목이 바뀌어 함께 중단했어요."),
            )
        elif item.covered_by and item.covered_by in seen_selected_ids:
            outcome, code, detail = "skipped", None, "상위 폴더에 포함되어 따로 옮기지 않아요."
        else:
            ready_items.append(item)
            continue
        results.append(
            MaintenanceExecutionItemResult(
                item_id=item.item_id, path=item.path, outcome=outcome, bytes_reclaimed=0,
                error_code=code, detail_ko=detail,
            )
        )
        audit_ids.append(
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id, domain="purge", action_id=item.item_id, target_path=item.path,
                outcome=outcome, bytes_reclaimed=0, error_code=code, executed_at=now,
            )
        )

    same_volume_items: list[MaintenanceCandidateItem] = []
    cross_volume_items: list[MaintenanceCandidateItem] = []
    anchors: list[FileAnchorStat] = []
    for item in ready_items:
        assert item.expected_stat is not None
        p = Path(item.path)
        anchor = _quarantine_anchor(state, p, item.expected_stat)
        if anchor is not None:
            anchors.append(anchor)
            same_volume_items.append(item)
        else:
            checks.verify_tree(p, item.metadata.get("project_proof"))
            cross_volume_items.append(item)

    quarantine_batch_id: str | None = None
    quarantine_verified = False

    if same_volume_items:
        same_paths = [item.path for item in same_volume_items]
        extra_roots = sorted({str(Path(p).parent) for p in same_paths})
        built = build_quarantine_plan(
            same_paths,
            preview_anchors=anchors,
            platform=state.platform,
            policy=state.policy,
            extra_allowed_quarantine_roots=extra_roots,
            reason_note="안전 비우기: 빌드 산출물 복원 대기함 이동",
            maintenance_scope="purge",
        )
        proofs = {
            action.action_id: item.metadata["project_proof"]
            for action, item in zip(built.plan.actions, same_volume_items, strict=True)
        }
        batch_id = state.ledger.stage_batch(
            built.plan.model_copy(update={"project_cache_proofs": proofs}),
            built.verdict,
            run_id=f"RUN-MAINT-PURGE-{req.plan_id}",
            trigger_kind="storage_xray",
            model_digest="maintenance-purge-scanner",
        )
        proof = ApprovalProof(
            actor="user",
            approved_at=datetime.now(UTC),
            plan_id=built.plan.plan_id,
            second_factor_checked=True,
        )
        try:
            commit_res = state.ledger.commit_batch(
                batch_id,
                proof,
                extra_allowed_quarantine_roots=extra_roots,
                maintenance_scope="purge",
            )
        except BaseException:
            with contextlib.suppress(Exception):
                state.ledger.mark_staged_batch_failed(batch_id)
            raise

        state.maintenance_plans.attach_batch_id(plan_id=req.plan_id, batch_id=batch_id)
        quarantine_batch_id = batch_id
        entries_by_path = {e.pre_path: e for e in commit_res.entries}
        quarantine_verified = (
            commit_res.status == "VERIFIED"
            and len(commit_res.entries) == len(same_paths)
            and set(entries_by_path) == set(same_paths)
            and all(e.state == "VERIFIED" for e in commit_res.entries)
        )

        for item in same_volume_items:
            entry = entries_by_path.get(item.path)
            if entry is not None and entry.state == "VERIFIED":
                with contextlib.suppress(sqlite3.Error, ValueError, TypeError, OSError):
                    cache_followup.record_maintenance_churn_if_regrown(
                        state.db,
                        item.path,
                        item.size_bytes,
                        now,
                        exclude_plan_id=req.plan_id,
                        exclude_batch_id=batch_id,
                    )
                results.append(
                    MaintenanceExecutionItemResult(
                        item_id=item.item_id,
                        path=item.path,
                        outcome="quarantined",
                        bytes_moved=item.size_bytes,
                        batch_id=batch_id,
                        detail_ko="복원 대기함으로 안전하게 옮겼어요.",
                    )
                )
                audit_ids.append(
                    state.maintenance_plans.record_audit_entry(
                        plan_id=req.plan_id,
                        domain="purge",
                        action_id=item.item_id,
                        target_path=item.path,
                        outcome="quarantined",
                        detail={"bytes_moved": item.size_bytes},
                        batch_id=batch_id,
                        executed_at=now,
                    )
                )
            else:
                reason = entry.failure_reason if entry is not None else "COMMIT_FAILED"
                results.append(
                    MaintenanceExecutionItemResult(
                        item_id=item.item_id,
                        path=item.path,
                        outcome="failed",
                        bytes_reclaimed=0,
                        batch_id=batch_id,
                        error_code=reason,
                        detail_ko="복원 대기함으로 옮기지 못했어요.",
                    )
                )
                audit_ids.append(
                    state.maintenance_plans.record_audit_entry(
                        plan_id=req.plan_id,
                        domain="purge",
                        action_id=item.item_id,
                        target_path=item.path,
                        outcome="failed",
                        bytes_reclaimed=0,
                        batch_id=batch_id,
                        error_code=reason,
                        executed_at=now,
                    )
                )

    for item in cross_volume_items:
        assert item.expected_stat is not None
        target = Path(item.path)
        _ensure_fake_platform_seeded(state, target, item.expected_stat)
        if isinstance(state.platform, InMemoryFakePlatformAdapter):
            fake_entry = state.platform._entries[str(target)]
            exp_dev = state.platform._dev_id
            exp_ino = fake_entry.inode
            exp_mtime = fake_entry.mtime_ns
        else:
            exp_dev = item.expected_stat.dev
            exp_ino = item.expected_stat.ino
            exp_mtime = item.expected_stat.mtime_ns

        trashed_dst = state.platform.trash_path(
            target,
            expected_dev=exp_dev,
            expected_ino=exp_ino,
            expected_mtime_ns=exp_mtime,
            allow_directories=target.is_dir(),
            allow_bundles=False,
        )
        with contextlib.suppress(sqlite3.Error, ValueError, TypeError, OSError):
            cache_followup.record_maintenance_churn_if_regrown(
                state.db,
                item.path,
                item.size_bytes,
                now,
                exclude_plan_id=req.plan_id,
            )
        results.append(
            MaintenanceExecutionItemResult(
                item_id=item.item_id,
                path=item.path,
                outcome="trashed",
                bytes_moved=item.size_bytes,
                trash_path=str(trashed_dst),
                detail_ko="다른 볼륨에 있어 Finder 휴지통으로 옮겨요.",
            )
        )
        audit_ids.append(
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain="purge",
                action_id=item.item_id,
                target_path=item.path,
                outcome="trashed",
                detail={"bytes_moved": item.size_bytes},
                trash_path=str(trashed_dst),
                batch_id=None,
                executed_at=now,
            )
        )

    undoable = quarantine_verified and not cross_volume_items
    if quarantine_batch_id and not quarantine_verified:
        guidance = "복원 대기함 이동을 모두 확인하지 못했어요. 정리 내역을 확인해 주세요."
        if cross_volume_items:
            guidance += " 다른 볼륨 항목은 Finder 휴지통으로 옮겼어요."
    elif quarantine_batch_id and cross_volume_items:
        guidance = "같은 디스크 항목은 복원 대기함으로, 다른 볼륨 항목은 Finder 휴지통으로 옮겨요."
    elif quarantine_batch_id:
        guidance = "복원 대기함으로 옮겼어요. 정리 내역에서 되돌릴 수 있어요."
    elif cross_volume_items:
        guidance = "다른 볼륨 항목을 Finder 휴지통으로 옮겨요. Finder 휴지통에서 복원할 수 있어요."
    else:
        guidance = "선택한 항목을 모두 그대로 뒀어요. 다시 점검해 주세요."

    publish_maintenance_ledger_committed(
        state,
        domain="purge",
        plan_id=req.plan_id,
        batch_id=quarantine_batch_id,
        total_bytes_reclaimed=0,
    )
    return MaintenanceExecuteResponse(
        plan_id=req.plan_id,
        domain="purge",
        results=results,
        total_bytes_moved=sum(row.bytes_moved or 0 for row in results),
        quarantine_batch_id=quarantine_batch_id,
        undoable=undoable,
        restore_guidance_ko=guidance,
        audit_ids=audit_ids,
        executed_at=now,
    )


__all__ = [
    "PURGE_MAX_DEPTH",
    "PURGE_MAX_ENTRIES",
    "PURGE_SCAN_TIMEOUT_S",
    "PURGE_TARGET_NAMES",
    "execute_purge_artifacts",
    "plan_purge_artifacts",
]
