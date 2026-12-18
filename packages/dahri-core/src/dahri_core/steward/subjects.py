"""Built-in Watch Subject catalog (점검 항목) with TCC guard & realpath deduplication.

Master Plan §1.4 A. Subjects are included only when present on the host. Configured
`w1_managed_roots` / `w3_diagnostic_roots` become `path:user_<sha8>` subjects unless their
canonical realpath matches a built-in subject (in which case the built-in wins).
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from dahri_core.config import DahriConfig
from dahri_core.schemas import CleanupRecipeId, SacredFences
from dahri_core.steward.agent_paths import agent_data_roots, agent_directories, in_agent_data
from dahri_core.steward.contracts import WatchSubjectDef
from dahri_core.steward.copy_ko import BUILTIN_SUBJECT_LABELS_KO
from dahri_core.storage.exclusions import SF_DATALESS, is_sacred_protected

VOLUME_ROOT_ID = "volume:root"
DOCKER_APP_ID = "app:docker"
WORKTREE_PREFIX = "path:agent_worktrees_"

# Catalog default cadence (minutes) relative to `StewardConfig.sample_interval_minutes == 30`.
_BASE_SAMPLE_INTERVAL_MINUTES = 30
_MIN_PATH_INTERVAL_MINUTES = 5


@dataclass(frozen=True)
class BuiltinPathSubject:
    subject_id: str
    home_relative: str
    parent_subject_id: str
    recipe_ids: tuple[CleanupRecipeId, ...]
    base_interval_minutes: int


BUILTIN_PATH_SUBJECTS: tuple[BuiltinPathSubject, ...] = (
    BuiltinPathSubject(
        "path:xcode_derived_data",
        "Library/Developer/Xcode/DerivedData",
        VOLUME_ROOT_ID,
        ("path_quarantine",),
        30,
    ),
    BuiltinPathSubject(
        "path:core_simulator",
        "Library/Developer/CoreSimulator/Devices",
        VOLUME_ROOT_ID,
        ("simctl_delete_unavailable",),
        60,
    ),
    BuiltinPathSubject(
        "path:brew_cache",
        "Library/Caches/Homebrew",
        "path:library_caches",
        ("brew_cleanup", "path_quarantine"),
        30,
    ),
    BuiltinPathSubject("path:npm_cache", ".npm/_cacache", VOLUME_ROOT_ID, ("path_quarantine",), 30),
    BuiltinPathSubject(
        "path:pnpm_store",
        "Library/pnpm/store",
        VOLUME_ROOT_ID,
        ("pnpm_store_prune", "path_quarantine"),
        30,
    ),
    BuiltinPathSubject(
        "path:uv_cache",
        ".cache/uv",
        VOLUME_ROOT_ID,
        ("uv_cache_prune", "path_quarantine"),
        30,
    ),
    BuiltinPathSubject("path:ollama_models", ".ollama/models", VOLUME_ROOT_ID, (), 60),
    BuiltinPathSubject(
        "path:library_caches", "Library/Caches", VOLUME_ROOT_ID, ("path_quarantine",), 60
    ),
)

DOCKER_RECIPE_IDS: tuple[CleanupRecipeId, ...] = (
    "docker_builder_prune",
    "docker_image_prune_dangling",
)

# Home-relative directories that are never walked (Containers/Trash) and TCC-protected
# folders that are never auto-probed unless explicitly configured as a user root.
NEVER_WALK_HOME_RELATIVE: tuple[str, ...] = ("Library/Containers", ".Trash")
TCC_PROTECTED_HOME_RELATIVE: tuple[str, ...] = ("Desktop", "Documents", "Downloads")


def user_subject_id(path: Path | str) -> str:
    """`path:user_<sha8>` over the canonical realpath (Master Plan §1.4 A)."""
    real = os.path.realpath(os.path.expanduser(str(path)))
    return f"path:user_{hashlib.sha256(real.encode()).hexdigest()[:8]}"


def scaled_interval_minutes(base_minutes: int, sample_interval_minutes: int) -> int:
    """Scale a catalog cadence by the user's `sample_interval_minutes` (30 == catalog default)."""
    scaled = round(base_minutes * sample_interval_minutes / _BASE_SAMPLE_INTERVAL_MINUTES)
    return max(_MIN_PATH_INTERVAL_MINUTES, int(scaled))


def _is_within(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def never_walk_roots(home: Path | None = None) -> tuple[str, ...]:
    """Canonical realpaths that the sampler must never enter (`~/Library/Containers`, `~/.Trash`)."""
    base = home if home is not None else Path.home()
    return tuple(os.path.realpath(str(base / rel)) for rel in NEVER_WALK_HOME_RELATIVE)


def tcc_protected_roots(home: Path | None = None) -> tuple[str, ...]:
    base = home if home is not None else Path.home()
    return tuple(os.path.realpath(str(base / rel)) for rel in TCC_PROTECTED_HOME_RELATIVE)


def sacred_blocked_roots(fences: SacredFences) -> tuple[str, ...]:
    """Realpaths of Sacred Fence blocked prefixes (e.g. `~/Library/Application Support`)."""
    return tuple(os.path.realpath(os.path.expanduser(prefix)) for prefix in fences.blocked_prefixes)


def build_walk_exclusions(
    root_real: str,
    *,
    fences: SacredFences | None = None,
    home: Path | None = None,
) -> tuple[str, ...]:
    """Directories the path walker must skip beneath `root_real`.

    Containers/Trash and Sacred Fence prefixes are always skipped. TCC-protected folders are
    skipped unless the walked root itself lives inside one (i.e. the user configured it).
    """
    excluded: list[str] = list(never_walk_roots(home))
    excluded.extend(sacred_blocked_roots(fences or SacredFences()))
    for tcc in tcc_protected_roots(home):
        if not _is_within(root_real, tcc):
            excluded.append(tcc)
    return tuple(dict.fromkeys(excluded))


def is_forbidden_subject_root(
    root_real: str,
    *,
    fences: SacredFences | None = None,
    home: Path | None = None,
) -> bool:
    """Apply the same Sacred Fences as W3 in addition to the canonical never-walk roots."""
    active_fences = fences if fences is not None else SacredFences()
    blocked = (*never_walk_roots(home), *sacred_blocked_roots(active_fences))
    return any(_is_within(root_real, b) for b in blocked) or (
        is_sacred_protected(Path(root_real), active_fences) is not None
    )


def worktree_subject_id(
    path: Path, fences: SacredFences, home: Path | None, *, observed: os.stat_result | None = None
) -> str | None:
    """Allow only the terminal worktrees marker for an aggregate reading.

    Check ancestors independently so a nested workspace cannot reopen a protected tree.
    The actual walk keeps all original exclusions, including nested worktrees.
    """
    if path.name != "worktrees" or str(path) != os.path.realpath(path):
        return None
    if is_forbidden_subject_root(str(path.parent), fences=fences, home=home):
        return None
    terminal = f"{path.parent.name}/worktrees"
    root_fences = fences
    if terminal in (".claude/worktrees", ".codex/worktrees"):
        segments = tuple(seg for seg in fences.blocked_path_segments if seg != terminal)
        root_fences = fences.model_copy(update={"blocked_path_segments": segments})
    if is_forbidden_subject_root(str(path), fences=root_fences, home=home):
        return None
    try:
        st = observed if observed is not None else path.lstat()
    except OSError:
        return None
    if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_flags", 0) & SF_DATALESS:
        return None
    # Re-creating a worktree container at the same path starts a new history.
    identity = (path, st.st_dev, st.st_ino, getattr(st, "st_birthtime_ns", 0))
    return WORKTREE_PREFIX + hashlib.sha256(repr(identity).encode()).hexdigest()[:24]


def growth_scope(
    subject: WatchSubjectDef, fences: SacredFences, excluded: Iterable[Path]
) -> str | None:
    """Bind aggregate comparisons to the measured directory and its actual exclusions."""
    path = subject.path
    if subject.kind == "volume":
        return None
    if path is None:
        return hashlib.sha256(repr((subject.subject_id, subject.recipe_ids)).encode()).hexdigest()
    try:
        st = path.lstat()
    except OSError:
        return None
    if not stat.S_ISDIR(st.st_mode):
        return None
    boundaries = sorted({root for root in excluded if root != path and root.is_relative_to(path)})
    scope = (path, st.st_dev, st.st_ino, getattr(st, "st_birthtime_ns", 0), fences, boundaries)
    return hashlib.sha256(repr(scope).encode()).hexdigest()


def _union(
    existing: tuple[CleanupRecipeId, ...], extra: Iterable[CleanupRecipeId]
) -> tuple[CleanupRecipeId, ...]:
    out = list(existing)
    for rid in extra:
        if rid not in out:
            out.append(rid)
    return tuple(out)


def _default_isdir(path: str) -> bool:
    return os.path.isdir(path)


def build_watch_subjects(
    config: DahriConfig,
    *,
    docker_present: bool,
    vm_disks_present: bool = False,
    home: Path | None = None,
    isdir: Callable[[str], bool] = _default_isdir,
) -> list[WatchSubjectDef]:
    """Build the deterministic, deduplicated watch-subject catalog for this host."""
    base_home = home if home is not None else Path.home()
    steward = config.steward
    fences = config.sacred_fences
    sample_minutes = steward.sample_interval_minutes

    subjects: list[WatchSubjectDef] = [
        WatchSubjectDef(
            subject_id=VOLUME_ROOT_ID,
            label_ko=BUILTIN_SUBJECT_LABELS_KO[VOLUME_ROOT_ID],
            kind="volume",
            path=Path("/"),
            parent_subject_id=None,
            recipe_ids=(),
            interval_minutes=steward.volume_interval_minutes,
        )
    ]
    if docker_present or vm_disks_present:
        subjects.append(
            WatchSubjectDef(
                subject_id=DOCKER_APP_ID,
                label_ko=(
                    BUILTIN_SUBJECT_LABELS_KO[DOCKER_APP_ID]
                    if docker_present
                    else "컨테이너 · 가상 머신"
                ),
                kind="app",
                path=None,
                parent_subject_id=VOLUME_ROOT_ID,
                recipe_ids=DOCKER_RECIPE_IDS if docker_present else (),
                interval_minutes=scaled_interval_minutes(30, sample_minutes),
            )
        )

    # Keep W1 order and add the quarantine recipe where a root is also connected through W3.
    configured: dict[str, bool] = {}
    for roots, can_quarantine in (
        (config.w1_managed_roots, False),
        (config.w3_diagnostic_roots, True),
    ):
        for root in roots:
            if not can_quarantine and root in config.w1_screenshot_only_roots:
                continue
            configured[os.path.realpath(os.path.expanduser(str(root)))] = can_quarantine
    protected = tcc_protected_roots(base_home)
    connected_protected = [
        root for root in configured if any(_is_within(root, tcc) for tcc in protected)
    ]

    private_roots = agent_data_roots(base_home)
    seen_agents: set[str] = set()
    worktrees: dict[Path, str] = {}
    for slug, label, path in agent_directories(base_home):
        real = os.path.realpath(path)
        # Do not enroll a data directory that redirects into a different location.
        if (
            str(path) != real
            or real in seen_agents
            or is_forbidden_subject_root(real, fences=fences, home=base_home)
        ):
            continue
        if not path.is_relative_to(base_home) and not any(
            _is_within(real, root) for root in configured
        ):
            continue
        if any(_is_within(real, tcc) for tcc in protected) and not any(
            _is_within(real, connected) for connected in connected_protected
        ):
            continue
        if not isdir(real):
            continue
        seen_agents.add(real)
        if slug.partition("_")[0] in ("codex", "claude"):
            worktrees[path / "worktrees"] = f"{label} 작업 폴더"
        subjects.append(
            WatchSubjectDef(
                subject_id=f"path:agent_{slug}",
                label_ko=label,
                kind="path",
                path=path,
                parent_subject_id=VOLUME_ROOT_ID,
                recipe_ids=(),
                interval_minutes=scaled_interval_minutes(60, sample_minutes),
            )
        )

    # Built-in path subjects present on host, keyed by canonical realpath.
    builtin_by_real: dict[str, BuiltinPathSubject] = {}
    builtin_recipes: dict[str, tuple[CleanupRecipeId, ...]] = {}
    for spec in BUILTIN_PATH_SUBJECTS:
        real = os.path.realpath(str(base_home / spec.home_relative))
        if (
            in_agent_data(real, private_roots)
            or real in builtin_by_real
            or is_forbidden_subject_root(real, fences=fences, home=base_home)
        ):
            continue
        if any(_is_within(real, tcc) for tcc in protected) and not any(
            _is_within(real, connected) for connected in connected_protected
        ):
            continue
        if not isdir(real):
            continue
        builtin_by_real[real] = spec
        builtin_recipes[spec.subject_id] = spec.recipe_ids

    # Configured user roots (W1 first, then W3), deduplicated by realpath.
    user_order: list[str] = []
    user_recipes: dict[str, tuple[CleanupRecipeId, ...]] = {}
    for real, can_quarantine in configured.items():
        if in_agent_data(real, private_roots):
            continue
        extra: tuple[CleanupRecipeId, ...] = ("path_quarantine",) if can_quarantine else ()
        if real in builtin_by_real:
            sid = builtin_by_real[real].subject_id
            builtin_recipes[sid] = _union(builtin_recipes[sid], extra)
            continue
        if is_forbidden_subject_root(real, fences=fences, home=base_home) or not isdir(real):
            continue
        user_order.append(real)
        user_recipes[real] = extra

    present_ids = {spec.subject_id for spec in builtin_by_real.values()}
    for real, spec in builtin_by_real.items():
        parent = spec.parent_subject_id if spec.parent_subject_id in present_ids else VOLUME_ROOT_ID
        subjects.append(
            WatchSubjectDef(
                subject_id=spec.subject_id,
                label_ko=BUILTIN_SUBJECT_LABELS_KO[spec.subject_id],
                kind="path",
                path=Path(real),
                parent_subject_id=parent,
                recipe_ids=builtin_recipes[spec.subject_id],
                interval_minutes=scaled_interval_minutes(
                    spec.base_interval_minutes, sample_minutes
                ),
            )
        )

    for real in user_order:
        subjects.append(
            WatchSubjectDef(
                subject_id=user_subject_id(real),
                label_ko=os.path.basename(real.rstrip(os.sep)) or real,
                kind="path",
                path=Path(real),
                parent_subject_id=VOLUME_ROOT_ID,
                recipe_ids=user_recipes[real],
                interval_minutes=scaled_interval_minutes(30, sample_minutes),
            )
        )
    for project in config.w3_diagnostic_roots:
        root = project.expanduser()
        if str(root) not in user_recipes and str(root) not in builtin_by_real:
            continue
        worktrees.setdefault(
            root / ".claude/worktrees",
            f"{root.name} · Claude Code 작업 폴더",
        )
    for path, label in worktrees.items():
        worktree_id = worktree_subject_id(path, fences, base_home)
        if worktree_id is not None:
            subjects.append(
                WatchSubjectDef(
                    subject_id=worktree_id,
                    label_ko=label,
                    kind="path",
                    path=path,
                    parent_subject_id=VOLUME_ROOT_ID,
                    recipe_ids=(),
                    interval_minutes=scaled_interval_minutes(60, sample_minutes),
                )
            )
    excluded = (
        *private_roots,
        *(s.path for s in subjects if s.subject_id.startswith(WORKTREE_PREFIX) and s.path),
    )
    return [replace(s, growth_scope=growth_scope(s, fences, excluded)) for s in subjects]


__all__ = [
    "BUILTIN_PATH_SUBJECTS",
    "DOCKER_APP_ID",
    "DOCKER_RECIPE_IDS",
    "NEVER_WALK_HOME_RELATIVE",
    "TCC_PROTECTED_HOME_RELATIVE",
    "VOLUME_ROOT_ID",
    "BuiltinPathSubject",
    "build_walk_exclusions",
    "build_watch_subjects",
    "is_forbidden_subject_root",
    "never_walk_roots",
    "sacred_blocked_roots",
    "scaled_interval_minutes",
    "tcc_protected_roots",
    "user_subject_id",
]
