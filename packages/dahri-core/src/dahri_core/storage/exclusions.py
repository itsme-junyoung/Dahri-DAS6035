"""Deterministic W3 storage candidate guards: Fail-Closed Active Git (14d), Deadlines (7d), Positive Allowlist, and 12-Ecosystem Restore Recipes."""

from __future__ import annotations

import fnmatch
import os
import subprocess
import time
from bisect import bisect_left
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Literal

from dahri_core.config import DeadlineSpec, SacredFences
from dahri_core.maintenance.protection import (
    PROTECTED_CACHE_SEGMENTS as PROTECTED_CACHE_SEGMENTS,
)
from dahri_core.maintenance.protection import (
    is_protected_cache_name,
)
from dahri_core.ports.platform import SF_DATALESS
from dahri_core.schemas import RestoreRecipe, StorageCandidate
from dahri_core.steward.agent_paths import overlaps_agent_data

OPAQUE_BUNDLE_SUFFIXES: tuple[str, ...] = (
    ".app",
    ".xcodeproj",
    ".xcworkspace",
    ".photoslibrary",
    ".framework",
    ".kext",
    ".bundle",
)

UNAMBIGUOUS_BUILD_DIR_NAMES = frozenset(
    {
        "node_modules",
        ".venv",
        "venv",
        ".build",
        ".next",
        ".nuxt",
        ".turbo",
        ".parcel-cache",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
)
MANIFEST_GATED_BUILD_DIR_NAMES = frozenset({"build", "dist", "target"})
BUILD_DIR_NAMES = UNAMBIGUOUS_BUILD_DIR_NAMES | MANIFEST_GATED_BUILD_DIR_NAMES | frozenset({"deriveddata"})
PROJECT_MANIFEST_FILES = frozenset(
    {
        "package.json",
        "Cargo.toml",
        "pyproject.toml",
        "Package.swift",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "Makefile",
        "CMakeLists.txt",
        "pnpm-lock.yaml",
        "package-lock.json",
        "yarn.lock",
        "bun.lock",
        "bun.lockb",
        "uv.lock",
        "poetry.lock",
        "requirements.txt",
        "Cargo.lock",
        "Package.resolved",
    }
)
INSTALLER_EXTENSIONS = frozenset({".dmg", ".pkg", ".iso", ".xip"})
PERSONAL_PROTECTED_REASON = "개인 파일·폴더 보호 (재생산 캐시·설치 파일 아님)"

# Proactive Storage Steward `path_quarantine` static cache roots (Master Plan §1.4 D, ADR-0011 §2.4).
# Five disjoint UNEXPANDED tilde roots, expanded via `expanduser()` at call time so tests that
# `monkeypatch.setenv("HOME", ...)` resolve correctly. Candidates must be STRICT descendants
# (`real_p != real_r`) of a root. `~/Library/Caches` covers `~/Library/Caches/Homebrew/*`;
# `~/.ollama/models` and `~/Library/Developer/CoreSimulator` are intentionally excluded.
STEWARD_QUARANTINE_CACHE_ROOTS: tuple[str, ...] = (
    "~/Library/Developer/Xcode/DerivedData",
    "~/.npm/_cacache",
    "~/Library/pnpm/store",
    "~/.cache/uv",
    "~/Library/Caches",
)


def is_quarantine_target(path: Path, roots: Sequence[Path]) -> bool:
    """Require a strict child of an approved root, with no redirected cache or target path."""
    home = Path.home()
    real_path = Path(os.path.realpath(path))
    # A nested watch root must remain in place even when its parent is also approved.
    if any(real_path == Path(os.path.realpath(root)) for root in roots):
        return False
    for root in roots:
        if not path.is_relative_to(root) or root.is_symlink():
            continue
        real_root = Path(os.path.realpath(root))
        if root.is_relative_to(home) and real_root != home.resolve() / root.relative_to(home):
            continue
        if real_path == real_root / path.relative_to(root):
            return True
    return False


_PYTHON_ARTIFACT_DIRS = frozenset(
    {".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
)
_JS_ARTIFACT_DIRS = frozenset({"node_modules", ".next", ".nuxt", ".turbo", ".parcel-cache"})


_LS_FILES_CHUNK_SIZE = 200
_GIT_READONLY_ENV: dict[str, str] = {
    "PATH": "/usr/bin:/bin",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ALLOW_PROTOCOL": "",
}


def _find_git_root(
    candidate_path: Path,
    *,
    root_cache: dict[Path, Path | None] | None = None,
) -> Path | None:
    """Resolve realpath and walk all ancestors strictly below $HOME returning the nearest .git parent."""
    real_path = Path(os.path.realpath(str(candidate_path.expanduser())))
    if root_cache is not None and real_path in root_cache:
        return root_cache[real_path]
    stop_at = Path(os.path.realpath(str(Path.home())))
    cur = real_path
    visited: list[Path] = []
    found: Path | None = None
    while cur != cur.parent and cur != stop_at:
        if root_cache is not None and cur in root_cache:
            found = root_cache[cur]
            break
        visited.append(cur)
        if (cur / ".git").exists():
            found = cur
            break
        cur = cur.parent
    if root_cache is not None:
        for node in visited:
            root_cache[node] = found
    return found


def _run_git_ls_files_chunk(real_root: Path, rel_paths: Sequence[str]) -> set[str]:
    """Return subset of rel_paths protected by at least one tracked index entry; fail-closed on error."""
    try:
        result = subprocess.run(
            [
                "/usr/bin/git",
                "--literal-pathspecs",
                "--no-optional-locks",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "protocol.allow=never",
                "-C",
                str(real_root),
                "ls-files",
                "--cached",
                "-z",
                "--",
                *rel_paths,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
            env=_GIT_READONLY_ENV,
        )
        if result.returncode != 0:
            return set(rel_paths)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return set(rel_paths)

    if not result.stdout:
        return set()

    tracked = [os.fsdecode(entry) for entry in result.stdout.split(b"\x00") if entry]
    if not tracked:
        return set()

    tracked_set = set(tracked)
    sorted_tracked = sorted(tracked_set)
    protected: set[str] = set()
    for rel in rel_paths:
        if rel in tracked_set:
            protected.add(rel)
            continue
        prefix = f"{rel}/"
        idx = bisect_left(sorted_tracked, prefix)
        if idx < len(sorted_tracked) and sorted_tracked[idx].startswith(prefix):
            protected.add(rel)
    return protected


def git_protects_artifacts_batch(
    repo_root: Path,
    candidate_paths: Sequence[Path],
) -> dict[Path, bool]:
    """Batch-check tracked index coverage for candidate_paths inside repo_root (fail-closed)."""
    if not candidate_paths:
        return {}
    real_root = Path(os.path.realpath(str(repo_root.expanduser())))
    verdicts: dict[Path, bool] = {}
    by_rel: dict[str, list[Path]] = {}

    for cand in candidate_paths:
        try:
            cand_real = Path(os.path.realpath(str(cand.expanduser())))
            relative = cand_real.relative_to(real_root)
        except (OSError, RuntimeError, ValueError):
            verdicts[cand] = True
            continue
        if relative == Path("."):
            verdicts[cand] = True
            continue
        by_rel.setdefault(relative.as_posix(), []).append(cand)

    rel_keys = list(by_rel.keys())
    for start in range(0, len(rel_keys), _LS_FILES_CHUNK_SIZE):
        chunk = rel_keys[start : start + _LS_FILES_CHUNK_SIZE]
        protected_rels = _run_git_ls_files_chunk(real_root, chunk)
        for rel in chunk:
            is_protected = rel in protected_rels
            for cand in by_rel[rel]:
                verdicts[cand] = is_protected

    return verdicts


def git_protects_artifact(candidate_path: Path) -> bool:
    """An old clean repo can still ship tracked output. Never quarantine it."""
    root = _find_git_root(candidate_path)
    if root is None:
        return False
    return git_protects_artifacts_batch(root, [candidate_path])[candidate_path]


class GitGuardCache:
    """Scoped in-memory cache for Git root lookup, active-repo status, and tracked-file checks."""

    def __init__(self, *, now_epoch: float | None = None) -> None:
        self._now_epoch = now_epoch
        self._git_root_by_realpath: dict[Path, Path | None] = {}
        self._active_by_repo_root: dict[tuple[Path, int], tuple[bool, str | None]] = {}
        self._tracked_by_repo_root: dict[Path, dict[Path, bool]] = {}

    def find_git_root(self, candidate_path: Path) -> Path | None:
        """Resolve and cache the nearest ancestor Git repository root strictly below $HOME."""
        return _find_git_root(candidate_path, root_cache=self._git_root_by_realpath)

    def is_active_git_repo(
        self,
        candidate_path: Path,
        *,
        active_days: int = 14,
        now_epoch: float | None = None,
    ) -> tuple[bool, str | None]:
        """Cached fail-closed active-Git check keyed by (repo_root, active_days)."""
        repo_root = self.find_git_root(candidate_path)
        if repo_root is None:
            return (False, None)
        effective_now = now_epoch if now_epoch is not None else self._now_epoch
        if now_epoch is not None and now_epoch != self._now_epoch:
            return git_root_is_active(
                repo_root, active_days=active_days, now_epoch=effective_now
            )
        key = (repo_root, active_days)
        if key not in self._active_by_repo_root:
            self._active_by_repo_root[key] = git_root_is_active(
                repo_root, active_days=active_days, now_epoch=effective_now
            )
        return self._active_by_repo_root[key]

    def git_protects_artifacts_batch(
        self,
        repo_root: Path,
        candidate_paths: Sequence[Path],
    ) -> dict[Path, bool]:
        """Batch-check and cache tracked index protection for candidate_paths in repo_root."""
        if not candidate_paths:
            return {}
        real_root = Path(os.path.realpath(str(repo_root.expanduser())))
        repo_cache = self._tracked_by_repo_root.setdefault(real_root, {})
        uncached: list[Path] = []
        canon_by_cand: dict[Path, Path] = {}
        seen_uncached: set[Path] = set()
        for cand in candidate_paths:
            try:
                canon = Path(os.path.realpath(str(cand.expanduser())))
            except OSError:
                canon = cand
            canon_by_cand[cand] = canon
            if canon not in repo_cache and canon not in seen_uncached:
                seen_uncached.add(canon)
                uncached.append(cand)
        if uncached:
            batch_verdicts = git_protects_artifacts_batch(real_root, uncached)
            for cand, verdict in batch_verdicts.items():
                repo_cache[canon_by_cand[cand]] = verdict
        return {cand: repo_cache[canon_by_cand[cand]] for cand in candidate_paths}

    def protects_artifact(self, candidate_path: Path) -> bool:
        """Return cached or freshly checked tracked-artifact protection verdict."""
        repo_root = self.find_git_root(candidate_path)
        if repo_root is None:
            return False
        return self.git_protects_artifacts_batch(repo_root, [candidate_path])[candidate_path]

    def prefetch(
        self,
        candidate_paths: Sequence[Path],
        *,
        active_days: int = 14,
        now_epoch: float | None = None,
    ) -> None:
        """Warm repo-active and tracked-file caches in O(1) subprocesses per distinct repo."""
        by_root: dict[Path, list[Path]] = {}
        for cand in candidate_paths:
            root = self.find_git_root(cand)
            if root is not None:
                by_root.setdefault(root, []).append(cand)
        for root, paths in by_root.items():
            active, _ = self.is_active_git_repo(
                paths[0], active_days=active_days, now_epoch=now_epoch
            )
            if not active:
                self.git_protects_artifacts_batch(root, paths)


def is_active_git_repo(
    candidate_path: Path,
    *,
    active_days: int = 14,
    now_epoch: float | None = None,
) -> tuple[bool, str | None]:
    """Fail-closed guard protecting candidates inside a dirty, recent (<=active_days), or unverified Git repo."""
    repo_root = _find_git_root(candidate_path)
    if repo_root is None:
        return (False, None)

    return git_root_is_active(repo_root, active_days=active_days, now_epoch=now_epoch)


def git_root_is_active(
    repo_root: Path, *, active_days: int, now_epoch: float | None = None,
) -> tuple[bool, str | None]:
    """Shared observation and execution guard. Status must never refresh the index."""
    git = ["/usr/bin/git", "-C", str(repo_root), "--no-optional-locks",
           "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
           "-c", "protocol.allow=never"]
    env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": ""}
    try:
        # Custom filters can run external commands during status.
        filters = subprocess.run(
            [*git, "config", "--name-only", "--get-regexp",
             r"^(filter\..*\.(clean|process)|core\.worktree)$"],
            capture_output=True, env=env, check=False, timeout=2,
        )
        if filters.returncode != 1 or filters.stderr or (repo_root / ".gitmodules").exists():
            return (True, "Active Git repository (unverified/timeout)")
        status_out = subprocess.check_output(
            [*git, "status", "--porcelain"], env=env,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )
    except Exception:
        return (True, "Active Git repository (unverified/timeout)")

    if status_out.strip():
        return (True, "Active Git repository (dirty working tree)")

    try:
        ts_out = subprocess.check_output(
            [*git, "log", "-1", "--format=%ct"], env=env,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        ).strip()
        if not ts_out:
            return (True, "Active Git repository (unverified/timeout)")
        commit_ts = int(ts_out)
    except Exception:
        return (True, "Active Git repository (unverified/timeout)")

    now_ts = now_epoch if now_epoch is not None else time.time()
    age_seconds = now_ts - commit_ts
    if age_seconds <= active_days * 86400:
        return (True, f"Active Git repository (commit within {active_days}d)")

    return (False, None)


def matches_upcoming_deadline(
    candidate_path: Path,
    deadlines: Sequence[DeadlineSpec],
    *,
    window_days: int = 7,
    today: date | None = None,
) -> tuple[bool, str | None]:
    """Protect course/project artifacts with a configured [[deadlines]] due within `window_days`."""
    if not deadlines:
        return (False, None)
    ref_day = today if today is not None else date.today()
    path_lower = str(candidate_path.expanduser()).lower()

    for dl in deadlines:
        try:
            due = date.fromisoformat(dl.due_date.strip())
        except ValueError:
            continue
        delta = (due - ref_day).days
        if not (0 <= delta <= window_days):
            continue
        course_tok = dl.course.strip().lower()
        title_tok = dl.title.strip().lower()
        if (course_tok and course_tok in path_lower) or (title_tok and title_tok in path_lower):
            return (
                True,
                f"Upcoming deadline <= {window_days}d ({dl.course}: {dl.title}, due {dl.due_date})",
            )
    return (False, None)


def _default_manifest_exists(path: Path) -> bool:
    return path.is_file()


def _default_dir_names(parent: Path) -> Sequence[str]:
    if not parent.is_dir():
        return ()
    try:
        return [entry.name for entry in os.scandir(parent)]
    except OSError:
        return ()


def has_sibling_manifest(
    candidate_path: Path,
    *,
    exists_fn: Callable[[Path], bool] | None = None,
    dir_names_fn: Callable[[Path], Sequence[str]] | None = None,
) -> bool:
    """Return True iff candidate_path.parent contains a recognized build manifest, lockfile, or Xcode bundle."""
    p = candidate_path.expanduser()
    parent = p.parent
    if parent == p:
        return False
    check_exists = exists_fn if exists_fn is not None else _default_manifest_exists
    list_names = dir_names_fn if dir_names_fn is not None else _default_dir_names
    if exists_fn is None and dir_names_fn is None and not parent.is_dir():
        return False
    for manifest in PROJECT_MANIFEST_FILES:
        if check_exists(parent / manifest):
            return True
    for name in list_names(parent):
        low = name.lower()
        if low.endswith(".xcodeproj") or low.endswith(".xcworkspace"):
            return True
    return False


def is_protected_cache_path(candidate_path: Path) -> bool:
    """Return True if candidate_path targets ML weights, browser engines, or protected Apple caches."""
    return is_protected_cache_name(candidate_path.expanduser())


_STEWARD_ROOTS_CACHE: dict[str, tuple[Path, Path, tuple[tuple[Path, Path], ...]]] = {}


def _canonical_steward_cache_roots() -> tuple[Path, Path, tuple[tuple[Path, Path], ...]]:
    """Cache canonicalized STEWARD_QUARANTINE_CACHE_ROOTS keyed by $HOME for monkeypatch safety."""
    home_key = os.environ.get("HOME", "")
    cached = _STEWARD_ROOTS_CACHE.get(home_key)
    if cached is not None:
        return cached
    home = Path.home()
    home_resolved = home.resolve()
    roots = tuple(
        (expanded, Path(os.path.realpath(expanded)))
        for raw in STEWARD_QUARANTINE_CACHE_ROOTS
        for expanded in (Path(raw).expanduser(),)
    )
    entry = (home, home_resolved, roots)
    if len(_STEWARD_ROOTS_CACHE) >= 32:
        _STEWARD_ROOTS_CACHE.clear()
    _STEWARD_ROOTS_CACHE[home_key] = entry
    return entry


def is_explicit_cache_artifact(
    candidate_path: Path,
    entry_kind: Literal["file", "directory"],
) -> bool:
    """Match explicit cache subtrees (STEWARD_QUARANTINE_CACHE_ROOTS, DerivedData, *_cache dirs) without loose substrings."""
    p = candidate_path.expanduser()
    if is_protected_cache_path(p):
        return False
    lower_parts = tuple(part.lower() for part in p.parts)
    lower_name = p.name.lower()

    if "deriveddata" in lower_parts:
        return True

    # Strict descendants of the 5 static steward cache roots (DerivedData, npm _cacache,
    # pnpm store, uv cache, ~/Library/Caches incl. Homebrew) shared with PolicyBroker.
    home, home_resolved, cache_roots = _canonical_steward_cache_roots()
    real_p: Path | None = None
    for root, real_root in cache_roots:
        if not p.is_relative_to(root):
            continue
        if real_p is None:
            real_p = Path(os.path.realpath(p))
        if any(real_p == rr for _, rr in cache_roots):
            break
        if root.is_symlink():
            continue
        if root.is_relative_to(home) and real_root != home_resolved / root.relative_to(home):
            continue
        if real_p == real_root / p.relative_to(root):
            return True

    # Support synthetic/test paths like /Users/test/Library/Caches/Homebrew/downloads
    for idx in range(len(lower_parts) - 2):
        if lower_parts[idx] == "library" and lower_parts[idx + 1] == "caches":
            return True

    return entry_kind == "directory" and (
        lower_name in ("cache", "caches")
        or lower_name.endswith(("_cache", "-cache", "_caches", "-caches"))
    )


def is_reproducible_w3_artifact(
    candidate_path: Path,
    entry_kind: Literal["file", "directory"],
    *,
    is_ttl_expired: bool = False,
    exists_fn: Callable[[Path], bool] | None = None,
    dir_names_fn: Callable[[Path], Sequence[str]] | None = None,
) -> bool:
    """Positive allowlist for W3 cleanup candidates; everything else is personal_protected."""
    p = candidate_path.expanduser()
    if overlaps_agent_data(p) or is_protected_cache_path(p):
        return False
    if is_ttl_expired:
        return True

    lower_name = p.name.lower()
    suffix_lower = p.suffix.lower()

    if entry_kind == "file" and suffix_lower in INSTALLER_EXTENSIONS:
        return True
    if entry_kind == "directory" and suffix_lower == ".pkg":
        return True

    if entry_kind == "directory":
        if lower_name in UNAMBIGUOUS_BUILD_DIR_NAMES:
            return True
        if lower_name in MANIFEST_GATED_BUILD_DIR_NAMES and has_sibling_manifest(
            p, exists_fn=exists_fn, dir_names_fn=dir_names_fn
        ):
            return True

    return is_explicit_cache_artifact(p, entry_kind)


def _detect_lockfile_recipe(
    search_dirs: Sequence[Path],
    lockfile_specs: Sequence[tuple[str, Literal["pnpm", "npm", "yarn", "bun", "uv", "poetry", "pip", "cargo", "swiftpm"], str]],
) -> RestoreRecipe | None:
    for d in search_dirs:
        for filename, ecosystem, command in lockfile_specs:
            lock_path = d / filename
            if lock_path.is_file():
                return RestoreRecipe(
                    ecosystem=ecosystem,
                    command=command,
                    lockfile_path=str(lock_path),
                )
    return None


def detect_restore_recipe(
    candidate_path: Path,
    *,
    git_cache: GitGuardCache | None = None,
) -> RestoreRecipe | None:
    """Attach deterministic rebuild/restore recipe across all 12 supported ecosystems."""
    p = candidate_path.expanduser()
    search_dirs: list[Path] = [p]
    if p.parent != p:
        search_dirs.append(p.parent)
    git_root = git_cache.find_git_root(p) if git_cache is not None else _find_git_root(p)
    if git_root is not None and git_root not in search_dirs:
        search_dirs.append(git_root)

    js_specs: tuple[
        tuple[str, Literal["pnpm", "npm", "yarn", "bun"], str], ...
    ] = (
        ("pnpm-lock.yaml", "pnpm", "pnpm install --frozen-lockfile"),
        ("package-lock.json", "npm", "npm ci"),
        ("yarn.lock", "yarn", "yarn install --immutable"),
        ("bun.lock", "bun", "bun install --frozen-lockfile"),
        ("bun.lockb", "bun", "bun install --frozen-lockfile"),
    )
    py_specs: tuple[
        tuple[str, Literal["uv", "poetry", "pip"], str], ...
    ] = (
        ("uv.lock", "uv", "uv sync --frozen"),
        ("poetry.lock", "poetry", "poetry install"),
        ("requirements.txt", "pip", "uv venv && uv pip install -r requirements.txt"),
    )
    rust_specs: tuple[tuple[str, Literal["cargo"], str], ...] = (
        ("Cargo.lock", "cargo", "cargo fetch --locked"),
    )
    swift_specs: tuple[tuple[str, Literal["swiftpm"], str], ...] = (
        ("Package.resolved", "swiftpm", "swift package resolve"),
    )

    lower_name = p.name.lower()
    if lower_name in _PYTHON_ARTIFACT_DIRS:
        ordered_specs = (*py_specs, *js_specs, *rust_specs, *swift_specs)
    elif lower_name in _JS_ARTIFACT_DIRS:
        ordered_specs = (*js_specs, *py_specs, *rust_specs, *swift_specs)
    elif lower_name == "target":
        ordered_specs = (*rust_specs, *js_specs, *py_specs, *swift_specs)
    elif lower_name == ".build":
        ordered_specs = (*swift_specs, *rust_specs, *js_specs, *py_specs)
    else:
        ordered_specs = (*js_specs, *py_specs, *rust_specs, *swift_specs)

    recipe = _detect_lockfile_recipe(search_dirs, ordered_specs)
    if recipe is not None:
        return recipe

    lower_parts = tuple(part.lower() for part in p.parts)
    if "deriveddata" in lower_parts or any(part.endswith(".xcodeproj") for part in lower_parts):
        return RestoreRecipe(
            ecosystem="xcode",
            command="xcodebuild",
            lockfile_path=None,
        )

    if "homebrew" in lower_parts:
        brewfile = next((d / "Brewfile" for d in search_dirs if (d / "Brewfile").is_file()), None)
        return RestoreRecipe(
            ecosystem="homebrew",
            command="brew bundle",
            lockfile_path=str(brewfile) if brewfile else None,
        )

    if p.suffix.lower() in INSTALLER_EXTENSIONS:
        return RestoreRecipe(
            ecosystem="dmg",
            command="Re-download official installer from vendor",
            lockfile_path=None,
        )

    return None


def is_sacred_protected(path: Path, fences: SacredFences) -> str | None:
    norm = path.expanduser()
    parts = norm.parts
    for prefix_raw in fences.blocked_prefixes:
        prefix = Path(prefix_raw).expanduser()
        try:
            norm.relative_to(prefix)
            return f"Protected Sacred Fence prefix ({prefix_raw})"
        except ValueError:
            pass
    for seg in fences.blocked_path_segments:
        seg_parts = tuple(p for p in Path(seg).parts if p not in ("", "/"))
        if len(seg_parts) == 1 and seg_parts[0] in parts:
            return f"Protected Sacred Fence segment ({seg})"
        if len(seg_parts) > 1:
            for i in range(len(parts) - len(seg_parts) + 1):
                if parts[i : i + len(seg_parts)] == seg_parts:
                    return f"Protected Sacred Fence segment ({seg})"
    name_lower = norm.name.lower()
    for pat in fences.secret_filename_globs:
        if fnmatch.fnmatch(name_lower, pat.lower()):
            return f"Protected secret credential pattern ({pat})"
    return None


def _infer_category(
    path: Path,
    *,
    entry_kind: Literal["file", "directory"],
    is_protected: bool,
    is_ttl_expired: bool = False,
) -> Literal["build_artifact", "pkg_cache", "installer", "ephemeral_expired", "personal_protected"]:
    if is_protected:
        return "personal_protected"
    if is_ttl_expired:
        return "ephemeral_expired"
    if not is_reproducible_w3_artifact(path, entry_kind, is_ttl_expired=False):
        return "personal_protected"
    p = path.expanduser()
    lower_name = p.name.lower()
    lower_parts = tuple(part.lower() for part in p.parts)
    if p.suffix.lower() in INSTALLER_EXTENSIONS:
        return "installer"
    if entry_kind == "directory" and (
        lower_name in UNAMBIGUOUS_BUILD_DIR_NAMES
        or (lower_name in MANIFEST_GATED_BUILD_DIR_NAMES and has_sibling_manifest(p))
    ):
        return "build_artifact"
    if "deriveddata" in lower_parts:
        return "build_artifact"
    if is_explicit_cache_artifact(p, entry_kind):
        return "pkg_cache"
    return "personal_protected"


def classify_and_guard_candidate(
    path: Path,
    *,
    entry_kind: Literal["file", "directory"],
    logical_bytes: int,
    private_footprint_bytes: int | None,
    deadlines: Sequence[DeadlineSpec],
    sacred_fences: SacredFences,
    today: date | None = None,
    active_git_days: int = 14,
    deadline_window_days: int = 7,
    is_ttl_expired: bool = False,
    git_cache: GitGuardCache | None = None,
) -> StorageCandidate:
    """Apply Sacred Fence, fail-closed Active Git (14d), Deadline (7d), Positive Allowlist & Restore Recipe rules."""
    p = path.expanduser()
    excluded = False
    exclusion_reason: str | None = None

    sacred_reason = is_sacred_protected(p, sacred_fences)
    if sacred_reason is not None:
        excluded = True
        exclusion_reason = sacred_reason
    else:
        if git_cache is not None:
            git_active, git_reason = git_cache.is_active_git_repo(
                p, active_days=active_git_days
            )
        else:
            git_active, git_reason = is_active_git_repo(p, active_days=active_git_days)
        if git_active:
            excluded = True
            exclusion_reason = git_reason
        elif (
            git_cache.protects_artifact(p)
            if git_cache is not None
            else git_protects_artifact(p)
        ):
            excluded = True
            exclusion_reason = "Git에서 관리하는 파일이 있거나 추적 상태를 확인할 수 없어요."
        else:
            dl_hit, dl_reason = matches_upcoming_deadline(
                p, deadlines, window_days=deadline_window_days, today=today
            )
            if dl_hit:
                excluded = True
                exclusion_reason = dl_reason

    reproducible = is_reproducible_w3_artifact(
        p, entry_kind, is_ttl_expired=is_ttl_expired
    )
    if not reproducible:
        category: Literal[
            "build_artifact",
            "pkg_cache",
            "installer",
            "ephemeral_expired",
            "personal_protected",
        ] = "personal_protected"
        if not excluded:
            excluded = True
            exclusion_reason = PERSONAL_PROTECTED_REASON
    else:
        category = _infer_category(
            p,
            entry_kind=entry_kind,
            is_protected=sacred_reason is not None,
            is_ttl_expired=is_ttl_expired,
        )

    recipe = (
        None
        if category == "personal_protected"
        else detect_restore_recipe(p, git_cache=git_cache)
    )

    return StorageCandidate(
        path=str(p),
        entry_kind=entry_kind,
        logical_bytes=max(0, int(logical_bytes)),
        private_footprint_bytes=private_footprint_bytes,
        category=category,
        excluded=excluded,
        exclusion_reason=exclusion_reason,
        restore_recipe=recipe,
    )


__all__ = [
    "BUILD_DIR_NAMES",
    "GitGuardCache",
    "INSTALLER_EXTENSIONS",
    "MANIFEST_GATED_BUILD_DIR_NAMES",
    "OPAQUE_BUNDLE_SUFFIXES",
    "PERSONAL_PROTECTED_REASON",
    "PROJECT_MANIFEST_FILES",
    "SF_DATALESS",
    "STEWARD_QUARANTINE_CACHE_ROOTS",
    "UNAMBIGUOUS_BUILD_DIR_NAMES",
    "classify_and_guard_candidate",
    "detect_restore_recipe",
    "git_protects_artifacts_batch",
    "has_sibling_manifest",
    "is_active_git_repo",
    "is_explicit_cache_artifact",
    "is_protected_cache_path",
    "is_reproducible_w3_artifact",
    "is_quarantine_target",
    "is_sacred_protected",
    "matches_upcoming_deadline",
]
