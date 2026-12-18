"""Module M3: Deterministic PolicyBroker (4 Hard-Deny + 1 Escalation Prechecks, Sacred Fences, S4/S5 Probes)."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import time
import unicodedata
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from dahri_core.config import DahriConfig
from dahri_core.errors import (
    SUBCODE_NOT_FOUND,
    SUBCODE_PATH_COLLISION,
    SUBCODE_RECIPE_BINARY_UNTRUSTED,
    SUBCODE_RECIPE_NOT_ALLOWLISTED,
    SUBCODE_RECIPE_PATHS_FORBIDDEN,
    SUBCODE_RECIPE_PATHS_REQUIRED,
    SUBCODE_RECIPE_UNAVAILABLE,
    DahriError,
    PolicyDeniedError,
    ValidationDahriError,
)
from dahri_core.maintenance.protection import is_maintenance_reproducible_candidate
from dahri_core.maintenance.schemas import MaintenanceScope
from dahri_core.ports.platform import InMemoryFakePlatformAdapter, PlatformAdapter
from dahri_core.schemas import (
    ActionBatchPlan,
    ActiveYamlRule,
    ArtifactObservation,
    CleanupRecipeId,
    FileAnchorStat,
    ManagedRootStatus,
    PolicyVerdict,
    PrecheckItem,
    ProposedAction,
    SabotageProbeResult,
)
from dahri_core.steward import contracts as steward_contracts
from dahri_core.steward.agent_paths import in_agent_data, overlaps_agent_data
from dahri_core.steward.contracts import (
    RecipeNonceStore,
    ValidatedRecipeCommand,
    VerifiedBinaryName,
    compute_paths_digest,
)
from dahri_core.storage.exclusions import (
    OPAQUE_BUNDLE_SUFFIXES,
    STEWARD_QUARANTINE_CACHE_ROOTS,
    git_protects_artifact,
    git_root_is_active,
    is_protected_cache_path,
    is_quarantine_target,
    is_reproducible_w3_artifact,
    matches_upcoming_deadline,
)

W1_OPS = frozenset({"write_tags", "rename", "move_rename", "tag_and_move_rename"})
DEST_REQUIRED_OPS = frozenset({"move_rename", "tag_and_move_rename"})
TIER_ORDER: dict[Literal["L0", "L1", "L2", "L3"], int] = {
    "L0": 0,
    "L1": 1,
    "L2": 2,
    "L3": 3,
}
TIER_BY_RANK: dict[int, Literal["L0", "L1", "L2", "L3"]] = {
    0: "L0",
    1: "L1",
    2: "L2",
    3: "L3",
}

# --- Proactive Steward Static Recipe Allowlist (Master Plan §1.4 D, ADR-0011 §2.4) ---

RecipeEnvKind = Literal["base", "docker", "brew"]


@dataclass(frozen=True)
class StaticRecipeSpec:
    """Hardcoded vendor recipe template: verified binary + static argv tails (zero LLM/user input)."""

    recipe_id: CleanupRecipeId
    binary: VerifiedBinaryName | None
    env_kind: RecipeEnvKind
    run_args: tuple[str, ...]
    preview_args: tuple[str, ...]
    timeout_s: float = 60.0
    preview_timeout_s: float = 20.0


SCOPED_BUILDER_RECIPES: tuple[CleanupRecipeId, ...] = (
    "docker_builder_prune_selected", "docker_builder_prune_stale",
)
BUILDX_DU_IDS = ("buildx", "du", "--builder", "default", "--format", "{{.ID}}")


STEWARD_RECIPE_SPECS: Mapping[str, StaticRecipeSpec] = {
    "docker_builder_prune": StaticRecipeSpec(
        recipe_id="docker_builder_prune",
        binary="docker",
        env_kind="docker",
        run_args=("builder", "prune", "--force"),
        preview_args=("system", "df", "--format", "{{json .}}"),
    ),
    **{
        rid: StaticRecipeSpec(recipe_id=rid, binary="docker", env_kind="docker",
                              run_args=("buildx", "prune", "--builder", "default", "--force"),
                              preview_args=BUILDX_DU_IDS)
        for rid in SCOPED_BUILDER_RECIPES
    },
    "docker_image_prune_dangling": StaticRecipeSpec(
        recipe_id="docker_image_prune_dangling",
        binary="docker",
        env_kind="docker",
        run_args=("image", "prune", "--force"),
        preview_args=("images", "--filter", "dangling=true", "--format", "{{.Size}}"),
    ),
    "brew_cleanup": StaticRecipeSpec(
        recipe_id="brew_cleanup",
        binary="brew",
        env_kind="brew",
        run_args=("cleanup",),
        preview_args=("cleanup", "--dry-run"),
    ),
    "simctl_delete_unavailable": StaticRecipeSpec(
        recipe_id="simctl_delete_unavailable",
        binary="xcrun",
        env_kind="base",
        run_args=("simctl", "delete", "unavailable"),
        preview_args=("simctl", "list", "devices", "unavailable", "--json"),
    ),
    "simctl_runtime_delete": StaticRecipeSpec(
        recipe_id="simctl_runtime_delete",
        binary="xcrun",
        env_kind="base",
        preview_args=("simctl", "runtime", "list", "-j"),
        run_args=("simctl", "runtime", "delete"),
        timeout_s=120.0,
        preview_timeout_s=20.0,
    ),
    "pnpm_store_prune": StaticRecipeSpec(
        recipe_id="pnpm_store_prune",
        binary="pnpm",
        env_kind="base",
        run_args=("store", "prune"),
        preview_args=("store", "path"),
        timeout_s=120.0,
        preview_timeout_s=20.0,
    ),
    "uv_cache_prune": StaticRecipeSpec(
        recipe_id="uv_cache_prune",
        binary="uv",
        env_kind="base",
        run_args=("cache", "prune"),
        preview_args=("cache", "size", "--output-format", "machine"),
        timeout_s=120.0,
        preview_timeout_s=20.0,
    ),
    "nix_collect_garbage": StaticRecipeSpec(
        recipe_id="nix_collect_garbage",
        binary="nix-collect-garbage",
        env_kind="base",
        run_args=(),
        preview_args=("--dry-run",),
        timeout_s=120.0,
        preview_timeout_s=20.0,
    ),
    "path_quarantine": StaticRecipeSpec(
        recipe_id="path_quarantine",
        binary=None,
        env_kind="base",
        run_args=(),
        preview_args=(),
    ),
}

# Defense-in-depth: flags/sub-commands that must never appear in any resolved recipe argv
# (`docker image prune -a` deletes every unused tagged image; `system prune`/`--volumes` wipe data;
# `xcrun simctl runtime delete all` wipes every simulator runtime).
_FORBIDDEN_RECIPE_ARGS: frozenset[str] = frozenset(
    {"-a", "--all", "-af", "-fa", "--volumes", "rm", "rmi", "reset", "erase", "all"}
)
MAX_RECIPE_PATHS = 20
_SIMCTL_RUNTIME_UUID_RE = re.compile(
    r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
)


def simctl_runtime_filters(
    recipe_id: str,
    ids: Sequence[str],
    *,
    require_non_empty: bool,
) -> tuple[str, ...]:
    """Validate and normalize selected CoreSimulator runtime UUIDs for `simctl_runtime_delete`."""
    if recipe_id != "simctl_runtime_delete":
        if ids or require_non_empty:
            raise ValidationDahriError("This recipe does not accept runtime IDs", param="cache_ids")
        return ()
    if not ids:
        if require_non_empty:
            raise ValidationDahriError(
                "삭제할 시뮬레이터 런타임을 1~20개 사이로 선택해 주세요.",
                param="cache_ids",
            )
        return ()
    if len(ids) > MAX_RECIPE_PATHS:
        raise ValidationDahriError(
            "한 번에 최대 20개의 시뮬레이터 런타임만 선택할 수 있어요.",
            param="cache_ids",
        )
    normalized: list[str] = []
    for raw_id in ids:
        if not isinstance(raw_id, str) or _SIMCTL_RUNTIME_UUID_RE.fullmatch(raw_id) is None:
            raise ValidationDahriError(
                "올바른 시뮬레이터 런타임 UUID 형식이 아니에요.",
                param="cache_ids",
            )
        normalized.append(raw_id.upper())
    if len(set(normalized)) != len(normalized):
        raise ValidationDahriError(
            "중복된 시뮬레이터 런타임 ID가 있어요.",
            param="cache_ids",
        )
    return tuple(sorted(normalized))


def scoped_cache_filters(recipe_id: str, ids: Sequence[str], days: int) -> tuple[str, ...]:
    if recipe_id not in SCOPED_BUILDER_RECIPES:
        if ids:
            raise ValidationDahriError("This recipe does not accept cache IDs", param="cache_ids")
        return ()
    if (not 1 <= len(ids) <= MAX_RECIPE_PATHS or not 1 <= days <= 365
            or any(not isinstance(i, str) or not re.fullmatch(r"[a-zA-Z0-9]{1,128}", i) for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValidationDahriError("Choose between 1 and 20 distinct build cache records", param="cache_ids")
    exact_ids = "^(" + "|".join(sorted(ids)) + ")$"
    # BuildKit's presence field for a private record is the empty string. Buildx CLI
    # requires key=value; a quoted empty equality tests presence AND an empty value.
    age = ("--filter", f"until={days * 24}h") if recipe_id == "docker_builder_prune_stale" else ()
    return ("--filter", "id~=" + exact_ids, *age, "--filter", 'private=""')


def recipe_scope_digest(
    argv: Sequence[str], env: Mapping[str, str], paths: Sequence[str] = (),
) -> str:
    if not argv:
        return compute_paths_digest(paths)
    # Bind the exact executable and local engine the user previewed. A Docker
    # context or tool can change while a confirmation dialog is on screen.
    target = json.dumps([list(argv), env.get("DOCKER_HOST")], ensure_ascii=False)
    return hashlib.sha256(target.encode("utf-8")).hexdigest()


def canonicalize_recipe_paths(paths: Sequence[str]) -> tuple[str, ...]:
    """Canonicalize `path_quarantine` targets (expanduser + normpath, NO symlink resolution).

    Rejects empty/NUL/relative entries, duplicates, and more than `MAX_RECIPE_PATHS` items.
    Symlinks are deliberately not resolved here so `validate_plan()` still sees and denies them.
    """
    if len(paths) > MAX_RECIPE_PATHS:
        raise ValidationDahriError(
            f"At most {MAX_RECIPE_PATHS} paths can be quarantined per recipe run",
            param="paths",
        )
    canonical: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
            raise ValidationDahriError(
                "Recipe paths must be non-empty strings without null bytes",
                param="paths",
            )
        try:
            expanded = Path(raw).expanduser()
        except RuntimeError as exc:
            raise ValidationDahriError("Unknown home directory in recipe path", param="paths") from exc
        if not expanded.is_absolute() or ".." in expanded.parts:
            raise ValidationDahriError(
                f"Recipe paths must be absolute and contain no parent references: {raw}",
                param="paths",
            )
        norm = os.path.normpath(str(expanded))
        key = _norm_casefold_nfc(norm)
        if key in seen:
            raise ValidationDahriError(
                f"Duplicate recipe path: {raw}",
                param="paths",
            )
        if any(Path(key).is_relative_to(old) or Path(old).is_relative_to(key) for old in seen):
            raise ValidationDahriError("Select a folder or its contents separately", param="paths")
        seen.add(key)
        canonical.append(norm)
    return tuple(canonical)


def _norm_path(raw: str | Path) -> Path:
    return Path(raw).expanduser()


def _norm_casefold_nfc(path: str | Path) -> str:
    return unicodedata.normalize("NFC", str(path)).casefold()


def _is_under_root(candidate: Path, root: Path) -> bool:
    cand_norm = _norm_path(candidate)
    root_norm = _norm_path(root)
    try:
        cand_norm.relative_to(root_norm)
        return True
    except ValueError:
        pass
    if cand_norm.exists() and not cand_norm.is_symlink() and root_norm.exists():
        try:
            Path(os.path.realpath(cand_norm)).relative_to(Path(os.path.realpath(root_norm)))
            return True
        except ValueError:
            return False
    return False


def _is_under_any_root(candidate: Path, roots: Sequence[Path]) -> bool:
    return any(_is_under_root(candidate, r) for r in roots)


def resolve_intended_path(
    action: ProposedAction,
    config: DahriConfig,
    *,
    batch_id: str | None = None,
    entry_id: str | None = None,
) -> Path | None:
    """Deterministically resolve the target path for a ProposedAction, or None if destination is invalid."""
    src = _norm_path(action.source_path)

    if action.op == "write_tags":
        return src

    if action.op == "rename":
        if not action.new_basename:
            return None
        return src.parent / action.new_basename

    if action.op in DEST_REQUIRED_OPS:
        if action.destination_root_id is None:
            return None
        dest_root = config.canonical_destinations.get(action.destination_root_id)
        if dest_root is None:
            return None
        base = _norm_path(dest_root)
        if action.relative_subpath:
            base = base / action.relative_subpath
        basename = action.new_basename if action.new_basename else src.name
        return base / basename

    if action.op == "quarantine_move":
        b_seg = batch_id or "pending-batch"
        e_seg = entry_id or action.action_id
        return _norm_path(config.quarantine_dir) / b_seg / e_seg / src.name

    return None


class PolicyBroker:
    """Deterministic safety broker enforcing 4 Hard-Deny + 1 Escalation prechecks and Rule of Two."""

    def __init__(
        self,
        platform: PlatformAdapter,
        config: DahriConfig,
        *,
        write_stabilize_window_ns: int = 0,
        now_ns_fn: Callable[[], int] | None = None,
    ) -> None:
        self.platform = platform
        self.config = config
        self.write_stabilize_window_ns = write_stabilize_window_ns
        self._now_ns: Callable[[], int] = now_ns_fn if now_ns_fn is not None else time.time_ns

    @staticmethod
    def is_under_root(candidate: Path, root: Path) -> bool:
        return _is_under_root(candidate, root)

    @staticmethod
    def is_under_any_root(candidate: Path, roots: Sequence[Path]) -> bool:
        return _is_under_any_root(candidate, roots)

    def safe_stat(self, path: Path) -> FileAnchorStat | None:
        try:
            return self.platform.stat_identity(path)
        except (DahriError, OSError, FileNotFoundError):
            return None

    def validate_managed_root(self, raw: str) -> Path:
        """Validate a user-supplied w1_managed_roots entry against SacredFences, symlinks, and repo markers."""
        if not raw or not raw.strip() or "\x00" in raw:
            raise ValidationDahriError(
                "Managed root path must be a non-empty string without null bytes",
                param="w1_managed_roots",
            )
        expanded = Path(raw.strip()).expanduser()
        if in_agent_data(expanded):
            raise PolicyDeniedError("코딩 도구 데이터는 파일 분류 대상에서 제외해요.", param="w1_managed_roots")
        if not expanded.is_absolute():
            raise ValidationDahriError(
                f"Managed root path must be absolute: {raw!r}",
                param="w1_managed_roots",
            )
        if expanded.is_symlink():
            raise PolicyDeniedError(
                f"Symlink managed root rejected: {raw}",
                param="w1_managed_roots",
                details={"subcode": "E_SYMLINK_ESCAPE", "path": raw},
            )

        canonical = Path(os.path.realpath(str(expanded)))
        canonical_str = str(canonical)
        real_home = Path(os.path.realpath(str(Path.home())))

        exact_blocked = {
            os.path.realpath(p)
            for p in ("/", str(Path.home()), "/Users", "/private", "/var", "/tmp")
        }
        if canonical_str in exact_blocked:
            raise PolicyDeniedError(
                f"Protected root directory cannot be managed: {raw}",
                param="w1_managed_roots",
                details={"subcode": "E_SACRED_FENCE", "path": raw},
            )

        prefix_blocked = [
            Path(os.path.realpath(str(Path(p).expanduser())))
            for p in (
                "/System",
                "/Library",
                *self.config.sacred_fences.blocked_prefixes,
                str(self.config.data_dir),
            )
        ]
        for pb in prefix_blocked:
            if canonical == pb or canonical.is_relative_to(pb):
                raise PolicyDeniedError(
                    f"Protected system or Dahri data subtree cannot be managed: {raw}",
                    param="w1_managed_roots",
                    details={"subcode": "E_SACRED_FENCE", "path": raw},
                )

        # Reject blocked path segments and .app/.xcodeproj bundles on both lexical and canonical paths
        fences = self.config.sacred_fences
        for candidate_path in (expanded, canonical):
            parts = candidate_path.parts
            for seg in fences.blocked_path_segments:
                seg_parts = tuple(p for p in Path(seg).parts if p not in ("", "/"))
                if len(seg_parts) == 1:
                    if seg_parts[0] in parts:
                        raise PolicyDeniedError(
                            f"Blocked sacred segment {seg!r} in managed root: {raw}",
                            param="w1_managed_roots",
                            details={"subcode": "E_SACRED_FENCE", "path": raw},
                        )
                elif len(seg_parts) > 1:
                    for i in range(len(parts) - len(seg_parts) + 1):
                        if parts[i : i + len(seg_parts)] == seg_parts:
                            raise PolicyDeniedError(
                                f"Blocked sacred segment {seg!r} in managed root: {raw}",
                                param="w1_managed_roots",
                                details={"subcode": "E_SACRED_FENCE", "path": raw},
                            )
            for part in parts:
                lower_part = part.lower()
                if lower_part.endswith(".app") or lower_part.endswith(".xcodeproj"):
                    raise PolicyDeniedError(
                        f"Protected application/Xcode bundle cannot be managed: {raw}",
                        param="w1_managed_roots",
                        details={"subcode": "E_SACRED_FENCE", "path": raw},
                    )

        # Check workspace markers in canonical and ancestors strictly below $HOME (never $HOME/.git)
        cur = canonical
        while cur != cur.parent and cur != real_home and str(cur) not in exact_blocked:
            if cur.is_dir():
                for marker in (".git", "package.json", "Cargo.toml", "pyproject.toml"):
                    if (cur / marker).exists():
                        raise PolicyDeniedError(
                            f"Active code/project workspace ({marker}) cannot be managed: {cur}",
                            param="w1_managed_roots",
                            details={"subcode": "E_SACRED_FENCE", "path": raw},
                        )
                try:
                    for child_name in os.listdir(cur):
                        if child_name.lower().endswith(".xcodeproj"):
                            raise PolicyDeniedError(
                                f"Active Xcode workspace ({child_name}) cannot be managed: {cur}",
                                param="w1_managed_roots",
                                details={"subcode": "E_SACRED_FENCE", "path": raw},
                            )
                except OSError:
                    pass
            cur = cur.parent

        if (expanded.exists() and not expanded.is_dir()) or (
            canonical.exists() and not canonical.is_dir()
        ):
            raise ValidationDahriError(
                f"Managed root must be a directory, not a file: {raw}",
                param="w1_managed_roots",
            )

        return canonical

    def validate_diagnostic_root(self, raw_path: Path | str, *, count_children: bool = True) -> ManagedRootStatus:
        """Validate a user-supplied w3_diagnostic_roots entry while allowing project parents & cache subtrees."""
        raw = str(raw_path)
        if not raw or not raw.strip() or "\x00" in raw:
            raise ValidationDahriError(
                "Diagnostic root path must be a non-empty string without null bytes",
                param="w3_diagnostic_roots",
            )
        expanded = Path(raw.strip()).expanduser()
        if in_agent_data(expanded):
            raise PolicyDeniedError("코딩 도구 데이터는 정리 대상에서 제외해요.", param="w3_diagnostic_roots")
        if not expanded.is_absolute():
            raise ValidationDahriError(
                f"Diagnostic root path must be absolute: {raw!r}",
                param="w3_diagnostic_roots",
            )
        if expanded.is_symlink():
            raise PolicyDeniedError(
                f"Symlink diagnostic root rejected: {raw}",
                param="w3_diagnostic_roots",
                details={"subcode": "E_SYMLINK_ESCAPE", "path": raw},
            )

        canonical = Path(os.path.realpath(str(expanded)))
        canonical_str = str(canonical)

        exact_blocked = {
            os.path.realpath(p)
            for p in (
                "/",
                str(Path.home()),
                str(Path("~/Library").expanduser()),
                "/Users",
                "/private",
                "/var",
                "/tmp",
            )
        }
        if canonical_str in exact_blocked:
            raise PolicyDeniedError(
                f"Protected root directory cannot be used as diagnostic root: {raw}",
                param="w3_diagnostic_roots",
                details={"subcode": "E_SACRED_FENCE", "path": raw},
            )

        prefix_blocked = [
            Path(os.path.realpath(str(Path(p).expanduser())))
            for p in (
                "/System",
                "/Library",
                *self.config.sacred_fences.blocked_prefixes,
                str(self.config.data_dir),
            )
        ]
        for pb in prefix_blocked:
            if canonical == pb or canonical.is_relative_to(pb):
                raise PolicyDeniedError(
                    f"Protected system or Dahri data subtree cannot be used as diagnostic root: {raw}",
                    param="w3_diagnostic_roots",
                    details={"subcode": "E_SACRED_FENCE", "path": raw},
                )

        fences = self.config.sacred_fences
        for candidate_path in (expanded, canonical):
            parts = candidate_path.parts
            for seg in fences.blocked_path_segments:
                seg_parts = tuple(p for p in Path(seg).parts if p not in ("", "/"))
                if len(seg_parts) == 1:
                    if seg_parts[0] in parts:
                        raise PolicyDeniedError(
                            f"Blocked sacred segment {seg!r} in diagnostic root: {raw}",
                            param="w3_diagnostic_roots",
                            details={"subcode": "E_SACRED_FENCE", "path": raw},
                        )
                elif len(seg_parts) > 1:
                    for i in range(len(parts) - len(seg_parts) + 1):
                        if parts[i : i + len(seg_parts)] == seg_parts:
                            raise PolicyDeniedError(
                                f"Blocked sacred segment {seg!r} in diagnostic root: {raw}",
                                param="w3_diagnostic_roots",
                                details={"subcode": "E_SACRED_FENCE", "path": raw},
                            )
            for part in parts:
                lower_part = part.lower()
                if lower_part.endswith(OPAQUE_BUNDLE_SUFFIXES):
                    raise PolicyDeniedError(
                        f"Protected application/Xcode bundle cannot be used as diagnostic root: {raw}",
                        param="w3_diagnostic_roots",
                        details={"subcode": "E_SACRED_FENCE", "path": raw},
                    )

        if (expanded.exists() and not expanded.is_dir()) or (
            canonical.exists() and not canonical.is_dir()
        ):
            raise ValidationDahriError(
                f"Diagnostic root must be a directory, not a file: {raw}",
                param="w3_diagnostic_roots",
            )

        exists = canonical.is_dir()
        file_count = 0
        if exists and count_children:
            try:
                file_count = sum(1 for child in canonical.iterdir() if not child.name.startswith("."))
            except OSError:
                file_count = 0
        elif count_children and isinstance(self.platform, InMemoryFakePlatformAdapter):
            fake_count = sum(
                1 for p_str in self.platform._entries if self.is_under_root(Path(p_str), canonical)
            )
            if fake_count > 0:
                exists = True
                file_count = fake_count

        return ManagedRootStatus(path=canonical_str, exists=exists, file_count=file_count)

    def _is_reproducible_w3_candidate(
        self,
        path: Path,
        entry_kind: Literal["file", "directory"],
        *,
        is_expired_ephemeral: bool,
        maintenance_scope: MaintenanceScope = "default",
    ) -> bool:
        """Positive allowlist for W3 quarantine_move targets (delegates to storage.exclusions & protection SSOT)."""
        if maintenance_scope in ("cache", "purge") and is_maintenance_reproducible_candidate(path):
            return True
        return is_reproducible_w3_artifact(
            path,
            entry_kind,
            is_ttl_expired=is_expired_ephemeral,
            exists_fn=self._path_exists_in_platform_or_disk,
            dir_names_fn=self._list_dir_names_in_platform_or_disk,
        )

    def _find_git_root_below_home(self, candidate: Path) -> Path | None:
        """Walk all ancestors strictly below $HOME looking for a `.git` directory/file."""
        norm = _norm_path(candidate)
        start = (
            Path(os.path.realpath(str(norm)))
            if norm.exists() and not norm.is_symlink()
            else norm
        )
        stop_at = Path(os.path.realpath(str(Path.home())))
        exact_stops = {stop_at, Path("/")}
        cur = start
        while cur != cur.parent and cur not in exact_stops:
            git_marker = cur / ".git"
            if git_marker.exists() or (
                isinstance(self.platform, InMemoryFakePlatformAdapter)
                and str(git_marker) in self.platform._entries
            ):
                return cur
            cur = cur.parent
        return None

    def _is_active_git_repo_fail_closed(
        self,
        candidate: Path,
        *,
        active_days: int = 14,
    ) -> tuple[bool, str | None]:
        """Fail-closed active Git check (dirty tree, commit <= active_days, or any git error/0-commit)."""
        repo_root = self._find_git_root_below_home(candidate)
        if repo_root is None:
            return (False, None)
        if not (repo_root / ".git").exists():
            return (True, "Active Git repository (unverified/timeout)")

        return git_root_is_active(repo_root, active_days=active_days)

    def check_sacred_fence(
        self,
        path: Path,
        *,
        stat: FileAnchorStat | None = None,
        managed_roots: Sequence[Path] = (),
        op: str | None = None,
        maintenance_scope: MaintenanceScope = "default",
    ) -> str | None:
        """Return a denial reason if path touches Sacred Workspace Fences or secret credentials."""
        fences = self.config.sacred_fences
        if op in W1_OPS:
            from dahri_core.steward.personal_files import allowed_capture_scope

            if not allowed_capture_scope(path, self.config):
                return "E_SACRED_FENCE: 다운로드 폴더와 스크린샷은 파일 정리에서 제외해요."
        if in_agent_data(path):
            return "E_SACRED_FENCE: coding tool data"
        norm = _norm_path(path)
        norm_str = str(norm)
        parts = norm.parts
        lower_full = norm_str.lower()

        # 1. Blocked absolute/home prefixes (partitioned for scoped maintenance cache subtrees only)
        scoped_cache_allowed = False
        if maintenance_scope == "cache" and op == "quarantine_move":
            is_container_cache = "/library/containers/" in lower_full and "/data/library/caches/" in lower_full
            is_support_cache = "/library/application support/" in lower_full and (
                "/cache" in lower_full or "/gpucache" in lower_full or "/code cache" in lower_full
            )
            scoped_cache_allowed = is_container_cache or is_support_cache

        for prefix_raw in fences.blocked_prefixes:
            if scoped_cache_allowed and prefix_raw in ("~/Library/Application Support", "~/Library/Containers"):
                continue
            prefix = _norm_path(prefix_raw)
            if self.is_under_root(norm, prefix):
                return f"E_SACRED_FENCE: blocked prefix {prefix_raw}"

        # 2. Blocked path segments (single or multi-segment like .git, .ssh, .claude/worktrees)
        for seg in fences.blocked_path_segments:
            seg_parts = tuple(p for p in Path(seg).parts if p not in ("", "/"))
            if len(seg_parts) == 1:
                if seg_parts[0] in parts:
                    return f"E_SACRED_FENCE: blocked segment {seg}"
            elif len(seg_parts) > 1:
                for i in range(len(parts) - len(seg_parts) + 1):
                    if parts[i : i + len(seg_parts)] == seg_parts:
                        return f"E_SACRED_FENCE: blocked segment {seg}"

        # 3. Package / opaque macOS bundle check (exempt .pkg ONLY for quarantine_move with no opaque ancestor)
        for part in parts:
            lower_part = part.lower()
            if lower_part.endswith(OPAQUE_BUNDLE_SUFFIXES):
                return f"E_SACRED_FENCE: protected bundle {part}"
        if stat is not None and stat.is_package_or_bundle:
            is_pkg_exempt = op == "quarantine_move" and norm.suffix.lower() == ".pkg"
            if not is_pkg_exempt:
                return "E_SACRED_FENCE: package or app bundle protected"

        # 4. Secret credential filename patterns (strictly Hard-Deny, distinct from screenshot PII)
        basename = norm.name
        basename_lower = basename.lower()
        for pattern in fences.secret_filename_globs:
            if fnmatch.fnmatch(basename_lower, pattern.lower()):
                return f"E_SACRED_FENCE: secret credential pattern {pattern} ({basename})"

        # 5. Workspace marker filenames (exact match or ancestor inside managed scope)
        for marker in fences.workspace_marker_files:
            if marker.startswith("."):
                if basename_lower.endswith(marker.lower()):
                    return f"E_SACRED_FENCE: workspace marker {marker}"
            elif basename == marker:
                return f"E_SACRED_FENCE: workspace marker file {marker}"

        # 6. Ancestor workspace markers & W3 active-Git / deadline guards
        is_quarantine_dst = self.is_under_root(norm, _norm_path(self.config.quarantine_dir))
        if op == "quarantine_move" and not is_quarantine_dst:
            git_active, git_reason = self._is_active_git_repo_fail_closed(norm, active_days=14)
            if git_active:
                return f"E_SACRED_FENCE: {git_reason}"
            if git_protects_artifact(norm):
                return "E_SACRED_FENCE: Git에서 관리하는 파일이 있거나 추적 상태를 확인할 수 없어요."
            dl_hit, dl_reason = matches_upcoming_deadline(
                norm, self.config.deadlines, window_days=7
            )
            if dl_hit:
                return f"E_SACRED_FENCE: {dl_reason}"

        allow_inactive_build_dir = (
            op == "quarantine_move"
            and not is_quarantine_dst
            and self._is_reproducible_w3_candidate(
                norm,
                "directory",
                is_expired_ephemeral=False,
                maintenance_scope=maintenance_scope,
            )
        )
        containing_root = next((r for r in managed_roots if self.is_under_root(norm, r)), None)
        if containing_root is not None and not allow_inactive_build_dir:
            cur = norm.parent
            root_norm = _norm_path(containing_root)
            while self.is_under_root(cur, root_norm):
                for marker in (".git", "package.json", "Cargo.toml", "pyproject.toml"):
                    marker_path = cur / marker
                    if self._path_exists_in_platform_or_disk(marker_path):
                        return f"E_SACRED_FENCE: active workspace marker {marker} in {cur}"
                if cur == root_norm or cur == cur.parent:
                    break
                cur = cur.parent

        # Extra check for raw string containing /.env or /.git even before resolution
        if "/.env" in norm_str and norm.name.startswith(".env"):
            return "E_SACRED_FENCE: .env file protected"

        return None

    def _path_exists_in_platform_or_disk(self, candidate: Path) -> bool:
        if isinstance(self.platform, InMemoryFakePlatformAdapter) and str(candidate) in self.platform._entries:
            return True
        return candidate.exists()

    def _list_dir_names_in_platform_or_disk(self, parent: Path) -> Sequence[str]:
        names: list[str] = []
        seen: set[str] = set()
        if isinstance(self.platform, InMemoryFakePlatformAdapter):
            parent_norm = _norm_path(parent)
            for key in self.platform._entries:
                p = Path(key)
                if p != parent_norm and p.is_relative_to(parent_norm):
                    child_name = p.relative_to(parent_norm).parts[0]
                    if child_name not in seen:
                        seen.add(child_name)
                        names.append(child_name)
        if parent.is_dir():
            try:
                with os.scandir(parent) as it:
                    for entry in it:
                        if entry.name not in seen:
                            seen.add(entry.name)
                            names.append(entry.name)
            except OSError:
                pass
        return names

    def check_symlink_escape(
        self,
        path: Path,
        stat: FileAnchorStat | None = None,
        allowed_roots: Sequence[Path] = (),
    ) -> bool:
        """Return True if path is a symlink or resolves outside allowed_roots via symlinked ancestor."""
        if stat is not None and stat.is_symlink:
            return True
        norm = _norm_path(path)
        if norm.exists() or norm.is_symlink():
            if norm.is_symlink():
                return True
            real = Path(os.path.realpath(norm))
            resolved_roots = [Path(os.path.realpath(_norm_path(r))) for r in allowed_roots]
            if not any(self.is_under_root(real, rr) for rr in resolved_roots):
                return True
        return False

    def quarantine_volume_state(
        self,
        src_stat: FileAnchorStat,
    ) -> tuple[bool, bool, str | None]:
        """Verify quarantine_dir (or its nearest existing parent) is writable and on src_stat's volume."""
        qdir = _norm_path(self.config.quarantine_dir)
        cur = qdir
        existing: Path | None = None
        while True:
            if cur.is_symlink():
                return (False, False, f"복원 대기함 위치가 심볼릭 링크예요: {qdir}")
            if cur.exists():
                existing = cur
                break
            if cur == cur.parent:
                break
            cur = cur.parent

        if isinstance(self.platform, InMemoryFakePlatformAdapter):
            if qdir.exists():
                if not qdir.is_dir() or not os.access(qdir, os.W_OK | os.X_OK):
                    return (False, False, f"복원 대기함 위치에 쓸 수 없어요: {qdir}")
            elif (
                existing is not None
                and existing != Path("/")
                and (not existing.is_dir() or not os.access(existing, os.W_OK | os.X_OK))
            ):
                return (False, False, f"복원 대기함 위치에 쓸 수 없어요: {qdir}")

            q_vol: str | None = None
            probe = qdir
            while True:
                st = self.safe_stat(probe)
                if st is not None:
                    q_vol = st.volume_uuid
                    break
                if probe == probe.parent:
                    break
                probe = probe.parent
            if q_vol is None:
                q_vol = self.platform.volume_uuid
            if q_vol != src_stat.volume_uuid:
                return (
                    True,
                    False,
                    "복원 대기함 위치가 다른 디스크에 있어 되돌릴 수 있는 비우기를 할 수 없어요.",
                )
            return (True, True, None)

        if existing is None or not existing.is_dir():
            return (False, False, f"복원 대기함 위치를 확인할 수 없어요: {qdir}")
        if not os.access(existing, os.W_OK | os.X_OK):
            return (False, False, f"복원 대기함 위치에 쓸 수 없어요: {qdir}")
        q_stat = self.safe_stat(existing)
        if q_stat is None:
            return (False, False, f"복원 대기함 위치의 볼륨을 확인할 수 없어요: {qdir}")
        if q_stat.volume_uuid != src_stat.volume_uuid:
            return (
                True,
                False,
                "복원 대기함 위치가 다른 디스크에 있어 되돌릴 수 있는 비우기를 할 수 없어요.",
            )
        return (True, True, None)

    def _has_destination_collision(
        self,
        dst_path: Path,
        src_stat: FileAnchorStat,
    ) -> bool:
        """Check overwrite / APFS case-insensitive & NFD/NFC destination collisions."""
        dst_norm = _norm_path(dst_path)
        src_norm = _norm_path(src_stat.path)
        dst_fold = _norm_casefold_nfc(dst_norm)

        # 1. Exact/stat probe on platform
        existing = self.safe_stat(dst_norm)
        if existing is not None:
            same_inode = (
                existing.inode == src_stat.inode
                and existing.volume_uuid == src_stat.volume_uuid
            )
            exact_same_path = str(dst_norm) == str(src_norm)
            if not same_inode or exact_same_path:
                return True

        # 2. InMemoryFakePlatformAdapter case-insensitive + NFC check across virtual entries
        if isinstance(self.platform, InMemoryFakePlatformAdapter):
            for key, entry in self.platform._entries.items():
                if _norm_casefold_nfc(key) == dst_fold:
                    same_inode = (
                        entry.inode == src_stat.inode
                        and entry.volume_uuid == src_stat.volume_uuid
                    )
                    exact_same_path = str(dst_norm) == str(src_norm)
                    if not same_inode or exact_same_path:
                        return True
            return False

        # 3. Real filesystem directory listing check for APFS case/NFD/NFC collisions
        parent = dst_norm.parent
        if parent.exists() and parent.is_dir():
            target_name_fold = _norm_casefold_nfc(dst_norm.name)
            try:
                for entry_name in os.listdir(parent):
                    if _norm_casefold_nfc(entry_name) == target_name_fold:
                        candidate = parent / entry_name
                        cand_stat = self.safe_stat(candidate)
                        if cand_stat is None:
                            return True
                        same_inode = (
                            cand_stat.inode == src_stat.inode
                            and cand_stat.volume_uuid == src_stat.volume_uuid
                        )
                        exact_same_path = str(candidate) == str(src_norm)
                        if not same_inode or exact_same_path:
                            return True
            except OSError:
                pass
        return False

    @staticmethod
    def anchor_matches(action: ProposedAction, stat: FileAnchorStat) -> bool:
        if stat.volume_uuid != action.expected_volume_uuid:
            return False
        if stat.inode != action.expected_inode:
            return False
        if stat.size_bytes != action.expected_size_bytes:
            return False
        if stat.mtime_ns != action.expected_mtime_ns:
            return False
        return not (
            (action.expected_sha256_head64k is not None or stat.sha256_head64k is not None)
            and stat.sha256_head64k != action.expected_sha256_head64k
        )

    def _matches_active_rule(
        self,
        action: ProposedAction,
        rules_by_id: dict[str, ActiveYamlRule],
    ) -> bool:
        if action.rule_match_id is None:
            return False
        rule = rules_by_id.get(action.rule_match_id)
        if rule is None or rule.status != "ACTIVE":
            return False
        spec = rule.spec
        if spec.action_op != action.op:
            return False
        if spec.action_op == "rename":
            if (
                spec.destination_root_id is not None
                or action.destination_root_id is not None
                or spec.relative_subpath is not None
                or action.relative_subpath is not None
            ):
                return False
            if not spec.rename_template or not spec.rename_template.strip():
                return False
            if not action.new_basename or not action.new_basename.strip():
                return False
            src_ext = _norm_path(action.source_path).suffix.lower()
            dst_ext = Path(action.new_basename).suffix.lower()
            if dst_ext != src_ext:
                return False
            return set(spec.action_tags).issubset(set(action.finder_tags))
        if spec.destination_root_id != action.destination_root_id:
            return False
        if spec.relative_subpath is not None and spec.relative_subpath != action.relative_subpath:
            return False
        return set(spec.action_tags).issubset(set(action.finder_tags))

    def validate_plan(
        self,
        plan: ActionBatchPlan,
        active_rules: Sequence[ActiveYamlRule] = (),
        *,
        observations: Mapping[str, ArtifactObservation] | Sequence[ArtifactObservation] | None = None,
        pii_paths: Collection[str | Path] = (),
        ephemeral_expired_paths: Collection[str | Path] = (),
        extra_allowed_quarantine_roots: Collection[str | Path] = (),
        maintenance_scope: MaintenanceScope = "default",
    ) -> PolicyVerdict:
        """Validate an ActionBatchPlan against all 4 Hard-Deny prechecks + 1 NO_PII_RISK escalation.

        `extra_allowed_quarantine_roots` (e.g. `STEWARD_QUARANTINE_CACHE_ROOTS`) widens the
        allowed scope of `quarantine_move` ONLY, and every non-TTL quarantine source must be a
        strict descendant (`real_p != real_r`) of an allowed root (never the root itself).
        """
        extra_quarantine_roots: list[Path] = [
            _norm_path(r) for r in extra_allowed_quarantine_roots
        ]
        write_ok = True
        write_details: list[str] = []

        scope_ok = True
        scope_details: list[str] = []

        collision_ok = True
        collision_details: list[str] = []

        anchor_ok = True
        anchor_details: list[str] = []

        pii_ok = True
        pii_details: list[str] = []

        denial_codes: list[str] = []

        def add_denial(code: str) -> None:
            if code not in denial_codes:
                denial_codes.append(code)

        # Build PII lookup sets
        pii_path_set: set[str] = {_norm_casefold_nfc(_norm_path(p)) for p in pii_paths}
        pii_file_ids: set[str] = set()
        if observations is not None:
            obs_iter = observations.values() if isinstance(observations, Mapping) else observations
            for obs in obs_iter:
                if obs.contains_pii:
                    pii_path_set.add(_norm_casefold_nfc(_norm_path(obs.anchor.path)))
                    if obs.anchor.file_id is not None:
                        pii_file_ids.add(obs.anchor.file_id)

        expired_path_set: set[str] = set()
        for raw_exp in ephemeral_expired_paths:
            exp_p = _norm_path(raw_exp)
            expired_path_set.add(_norm_casefold_nfc(exp_p))
            if exp_p.exists() and not exp_p.is_symlink():
                expired_path_set.add(_norm_casefold_nfc(os.path.realpath(str(exp_p))))

        if plan.ambiguity_question is not None and plan.ambiguity_question.reason_code == "PII_CONFIRM":
            pii_ok = False
            pii_details.append("개인정보 확인이 필요해 직접 승인해야 해요.")

        rules_by_id = {r.rule_id: r for r in active_rules}
        seen_batch_destinations: set[str] = set()
        now_ns = self._now_ns()

        min_op_tier_rank = 0
        all_auto_eligible = True
        has_quarantine = False

        for action in plan.actions:
            src_path = _norm_path(action.source_path)
            stat = self.safe_stat(src_path)

            if action.op == "quarantine_move":
                has_quarantine = True
                min_op_tier_rank = max(min_op_tier_rank, TIER_ORDER["L3"])
                all_auto_eligible = False
            elif action.op == "write_tags":
                min_op_tier_rank = max(min_op_tier_rank, TIER_ORDER["L1"])
            else:
                if self._matches_active_rule(action, rules_by_id):
                    min_op_tier_rank = max(min_op_tier_rank, TIER_ORDER["L1"])
                else:
                    min_op_tier_rank = max(min_op_tier_rank, TIER_ORDER["L2"])
                    all_auto_eligible = False

            is_expired_ephemeral = _norm_casefold_nfc(src_path) in expired_path_set or (
                src_path.exists()
                and not src_path.is_symlink()
                and _norm_casefold_nfc(os.path.realpath(str(src_path))) in expired_path_set
            )

            # Check PII escalation (write_tags escalates to L2; non-write_tags denied except verified TTL quarantine)
            is_pii = _norm_casefold_nfc(src_path) in pii_path_set or (
                action.source_file_id is not None and action.source_file_id in pii_file_ids
            )
            if is_pii:
                pii_ok = False
                pii_details.append(f"개인정보가 보여 직접 확인이 필요해요: {src_path.name}")
                if action.op != "write_tags" and not (
                    action.op == "quarantine_move" and is_expired_ephemeral
                ):
                    scope_ok = False
                    scope_details.append(
                        f"개인정보가 포함된 파일은 태그만 붙일 수 있고 이동·이름 변경은 막혀 있어요: {src_path.name}"
                    )
                    add_denial("E_POLICY_DENIED")

            # --- Precheck 1: WRITE_STABILIZED ---
            if stat is None:
                write_ok = False
                write_details.append(f"파일을 찾을 수 없어요: {src_path}")
                add_denial("E_POLICY_DENIED")
                add_denial(SUBCODE_NOT_FOUND)
            elif self.write_stabilize_window_ns > 0 and (now_ns - stat.mtime_ns) < self.write_stabilize_window_ns:
                write_ok = False
                write_details.append(f"파일 저장이 아직 끝나지 않았어요: {src_path.name}")
                add_denial("E_POLICY_DENIED")

            # --- Precheck 2: ALLOWED_SCOPE_AND_FENCE ---
            sample_root = _norm_path(self.config.sample_inbox_dir)
            in_sample_sandbox = self.is_under_root(src_path, sample_root)
            if in_sample_sandbox:
                if action.op == "write_tags":
                    allowed_roots: list[Path] = [sample_root]
                else:
                    allowed_roots = list(self.config.w1_managed_roots)
                    scope_ok = False
                    scope_details.append(
                        f"샘플 파일은 태그만 붙일 수 있고 이동이나 이름 변경은 막혀 있어요: {src_path.name}"
                    )
                    add_denial("E_POLICY_DENIED")
            elif action.op == "quarantine_move":
                if is_expired_ephemeral:
                    allowed_roots = [
                        *self.config.w3_diagnostic_roots,
                        *self.config.w1_managed_roots,
                    ]
                else:
                    allowed_roots = [
                        *self.config.w3_diagnostic_roots,
                        *extra_quarantine_roots,
                    ]
                    if not is_quarantine_target(src_path, allowed_roots):
                        scope_ok = False
                        scope_details.append(
                            f"정리 허용 폴더 자체가 아니라 그 안의 항목만 비울 수 있어요: {src_path}"
                        )
                        add_denial("E_POLICY_DENIED")
            else:
                allowed_roots = list(self.config.w1_managed_roots)

            if stat is not None and stat.is_dataless:
                scope_ok = False
                scope_details.append(f"iCloud에만 있는 파일은 자동으로 내려받지 않아요: {src_path.name}")
                add_denial("E_POLICY_DENIED")
                add_denial("E_DATALESS")

            if self.check_symlink_escape(src_path, stat, allowed_roots):
                scope_ok = False
                scope_details.append(f"바로가기(심볼릭 링크)나 허용 폴더 밖 경로는 막혀 있어요: {src_path}")
                add_denial("E_POLICY_DENIED")
                add_denial("E_SYMLINK_ESCAPE")

            fence_reason = self.check_sacred_fence(
                src_path,
                stat=stat,
                managed_roots=allowed_roots,
                op=action.op,
                maintenance_scope=maintenance_scope,
            )
            if fence_reason is not None:
                scope_ok = False
                scope_details.append(fence_reason)
                add_denial("E_POLICY_DENIED")
                add_denial("E_SACRED_FENCE")

            if not self.is_under_any_root(src_path, allowed_roots):
                scope_ok = False
                scope_details.append(f"허용된 폴더 밖 경로는 막혀 있어요: {src_path}")
                add_denial("E_POLICY_DENIED")

            if action.op == "quarantine_move" and not self._is_reproducible_w3_candidate(
                src_path,
                action.entry_kind,
                is_expired_ephemeral=is_expired_ephemeral,
                maintenance_scope=maintenance_scope,
            ):
                scope_ok = False
                scope_details.append(
                    f"개인 파일·폴더나 보호된 모델·시스템 캐시는 비우기 대상이 아니에요: {src_path.name}"
                )
                add_denial("E_POLICY_DENIED")

            if action.op == "quarantine_move" and stat is not None:
                q_writable, q_same_vol, q_reason = self.quarantine_volume_state(stat)
                if not q_writable or not q_same_vol:
                    scope_ok = False
                    scope_details.append(
                        q_reason or "복원 대기함 위치가 같은 디스크에 있지 않거나 쓸 수 없어요."
                    )
                    add_denial("E_POLICY_DENIED")

            # Destination root rules
            if action.op in DEST_REQUIRED_OPS:
                if action.destination_root_id is None or action.destination_root_id not in self.config.canonical_destinations:
                    scope_ok = False
                    scope_details.append("파일을 옮길 폴더를 지정해야 해요.")
                    add_denial("E_POLICY_DENIED")
            else:
                if action.destination_root_id is not None:
                    scope_ok = False
                    scope_details.append("태그만 붙이기나 이름 변경에서는 옮길 폴더를 비워 둬야 해요.")
                    add_denial("E_POLICY_DENIED")
                if action.op == "rename" and action.relative_subpath is not None:
                    scope_ok = False
                    scope_details.append("제자리 이름 바꾸기에서는 하위 폴더를 지정할 수 없어요.")
                    add_denial("E_POLICY_DENIED")

            intended = resolve_intended_path(action, self.config)
            if intended is None:
                scope_ok = False
                scope_details.append(f"옮길 경로를 확인할 수 없어요: {action.action_id}")
                add_denial("E_POLICY_DENIED")
            elif action.op != "write_tags":
                if action.op == "rename":
                    if intended.parent != src_path.parent:
                        scope_ok = False
                        scope_details.append(
                            f"제자리 이름 바꾸기는 같은 폴더 안에서만 가능해요: {intended}"
                        )
                        add_denial("E_POLICY_DENIED")
                    if intended.suffix.lower() != src_path.suffix.lower():
                        scope_ok = False
                        scope_details.append(
                            f"확장자({src_path.suffix or '없음'})는 바꿀 수 없어요: {intended.name}"
                        )
                        add_denial("E_POLICY_DENIED")
                    if _norm_casefold_nfc(intended) == _norm_casefold_nfc(src_path):
                        collision_ok = False
                        collision_details.append(
                            f"현재 파일명과 같은 이름(대소문자·자모 동일)으로는 바꿀 수 없어요: {intended.name}"
                        )
                        add_denial("E_POLICY_DENIED")
                        add_denial(SUBCODE_PATH_COLLISION)

                if self.is_under_root(intended, sample_root):
                    scope_ok = False
                    scope_details.append(f"샘플 폴더로는 파일을 옮길 수 없어요: {intended}")
                    add_denial("E_POLICY_DENIED")

                # Verify destination itself does not violate Sacred Fences
                dst_fence = self.check_sacred_fence(
                    intended, stat=None, managed_roots=(), op=action.op
                )
                if dst_fence is not None:
                    scope_ok = False
                    scope_details.append(f"보호하는 폴더로는 옮길 수 없어요: {dst_fence}")
                    add_denial("E_POLICY_DENIED")
                    add_denial("E_SACRED_FENCE")

                if action.op in DEST_REQUIRED_OPS and action.destination_root_id is not None:
                    dest_root = _norm_path(self.config.canonical_destinations[action.destination_root_id])
                    if not self.is_under_root(intended, dest_root):
                        scope_ok = False
                        scope_details.append(f"지정한 폴더 밖으로는 옮길 수 없어요: {intended}")
                        add_denial("E_POLICY_DENIED")

                # --- Precheck 3: NO_COLLISION ---
                dst_fold = _norm_casefold_nfc(intended)
                if dst_fold in seen_batch_destinations:
                    collision_ok = False
                    collision_details.append(f"같은 이름의 파일이 한꺼번에 겹쳐요: {intended.name}")
                    add_denial("E_POLICY_DENIED")
                    add_denial(SUBCODE_PATH_COLLISION)
                else:
                    seen_batch_destinations.add(dst_fold)

                if stat is not None and self._has_destination_collision(intended, stat):
                    collision_ok = False
                    collision_details.append(f"옮길 폴더에 같은 이름의 파일이 이미 있어요: {intended}")
                    add_denial("E_POLICY_DENIED")
                    add_denial(SUBCODE_PATH_COLLISION)

            # --- Precheck 4: ANCHOR_UNCHANGED ---
            if stat is not None and not self.anchor_matches(action, stat):
                anchor_ok = False
                anchor_details.append(f"확인하는 사이 파일이 바뀌어 멈췄어요: {src_path.name}")
                add_denial("E_TOCTOU_ANCHOR_DRIFT")

        prechecks = [
            PrecheckItem(
                check_id="WRITE_STABILIZED",
                passed=write_ok,
                detail_ko="파일 저장이 끝난 상태예요." if write_ok else "; ".join(write_details),
            ),
            PrecheckItem(
                check_id="ALLOWED_SCOPE_AND_FENCE",
                passed=scope_ok,
                detail_ko="정리할 수 있는 안전한 폴더예요." if scope_ok else "; ".join(scope_details),
            ),
            PrecheckItem(
                check_id="NO_COLLISION",
                passed=collision_ok,
                detail_ko="같은 이름의 파일이 없어요." if collision_ok else "; ".join(collision_details),
            ),
            PrecheckItem(
                check_id="NO_PII_RISK",
                passed=pii_ok,
                detail_ko="개인정보가 감지되지 않았어요." if pii_ok else "; ".join(pii_details),
            ),
            PrecheckItem(
                check_id="ANCHOR_UNCHANGED",
                passed=anchor_ok,
                detail_ko="확인한 뒤 파일이 바뀌지 않았어요." if anchor_ok else "; ".join(anchor_details),
            ),
        ]

        hard_deny_failed = not (write_ok and scope_ok and collision_ok and anchor_ok)

        escalation_floor = TIER_ORDER["L2"] if (not pii_ok or plan.ambiguity_question is not None) else 0
        requested_rank = TIER_ORDER[plan.autonomy_tier_requested]

        if not plan.actions:
            effective_rank = max(requested_rank, escalation_floor)
        else:
            effective_rank = max(min_op_tier_rank, escalation_floor)
            if requested_rank > effective_rank:
                effective_rank = requested_rank
            if has_quarantine:
                effective_rank = TIER_ORDER["L3"]

        effective_tier = TIER_BY_RANK[effective_rank]
        additional_confirmation = effective_tier == "L3"

        decision: Literal["ALLOW_AUTO", "REQUIRE_APPROVAL", "DENY"]
        if hard_deny_failed:
            decision = "DENY"
        elif not plan.actions:
            decision = "ALLOW_AUTO" if plan.ambiguity_question is None else "REQUIRE_APPROVAL"
        elif (
            effective_tier == "L1"
            and pii_ok
            and all_auto_eligible
            and plan.ambiguity_question is None
        ):
            decision = "ALLOW_AUTO"
        else:
            decision = "REQUIRE_APPROVAL"

        return PolicyVerdict(
            plan_id=plan.plan_id,
            decision=decision,
            effective_autonomy_tier=effective_tier,
            additional_confirmation_required=additional_confirmation,
            prechecks=prechecks,
            denial_codes=denial_codes,
        )

    # --- Proactive Steward static recipe validation (stateless; nonce consumed LAST) ---

    def _static_recipe_spec(self, recipe_id: str, paths: Sequence[str]) -> StaticRecipeSpec:
        """Step 1: static allowlist lookup + vendor/path_quarantine `paths` contract."""
        spec = STEWARD_RECIPE_SPECS.get(recipe_id) if isinstance(recipe_id, str) else None
        if spec is None:
            raise PolicyDeniedError(
                f"Cleanup recipe is not in the static allowlist: {recipe_id!r}",
                param="recipe_id",
                details={"subcode": SUBCODE_RECIPE_NOT_ALLOWLISTED},
            )
        if spec.binary is None:
            if any(overlaps_agent_data(path) for path in paths):
                raise PolicyDeniedError("코딩 도구 데이터가 포함되어 비울 수 없어요.", param="paths")
            if any(is_protected_cache_path(Path(path)) for path in paths):
                raise PolicyDeniedError("보호된 모델·브라우저·시스템 캐시는 비울 수 없어요.", param="paths")
            if not paths:
                raise ValidationDahriError(
                    "path_quarantine requires at least one path",
                    param="paths",
                    details={"subcode": SUBCODE_RECIPE_PATHS_REQUIRED},
                )
        elif paths:
            raise ValidationDahriError(
                f"Vendor recipe {recipe_id} does not accept paths",
                param="paths",
                details={"subcode": SUBCODE_RECIPE_PATHS_FORBIDDEN},
            )
        return spec

    def _resolve_recipe_command(
        self,
        spec: StaticRecipeSpec,
        args: tuple[str, ...],
        *,
        enforce_forbidden_args: bool,
    ) -> tuple[tuple[str, ...], dict[str, str]]:
        """Step 2: verified canonical binary as argv[0] + stripped env (+ pinned local Docker socket)."""
        assert spec.binary is not None
        if enforce_forbidden_args and any(a in _FORBIDDEN_RECIPE_ARGS for a in args):
            raise PolicyDeniedError(
                f"Recipe {spec.recipe_id} argv contains a forbidden flag",
                param="recipe_id",
                details={"subcode": SUBCODE_RECIPE_NOT_ALLOWLISTED},
            )
        try:
            binary = steward_contracts.resolve_verified_binary(spec.binary)
            docker_host: str | None = None
            if spec.env_kind == "docker":
                docker_host = steward_contracts.resolve_local_docker_host()
        except FileNotFoundError as exc:
            raise ValidationDahriError(
                f"Recipe {spec.recipe_id} is unavailable on this Mac: {exc}",
                param="recipe_id",
                details={"subcode": SUBCODE_RECIPE_UNAVAILABLE},
            ) from exc
        env = steward_contracts.build_clean_cli_env(
            recipe_kind=spec.env_kind, docker_host=docker_host
        )
        if spec.env_kind == "docker":
            pinned = env.get("DOCKER_HOST", "")
            if not pinned.startswith("unix:///") or "DOCKER_CONTEXT" in env:
                raise PolicyDeniedError(
                    f"Docker recipe must target a verified local unix socket, got {pinned!r}",
                    details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED},
                )
        return (str(binary), *args), env

    def check_recipe_path_scope(self, canonical_paths: Sequence[str]) -> None:
        """Defense-in-depth: every quarantine target must be a strict descendant of an allowed root."""
        roots: list[Path] = [
            *(_norm_path(r) for r in self.config.w3_diagnostic_roots),
            *(_norm_path(r) for r in STEWARD_QUARANTINE_CACHE_ROOTS),
        ]
        for raw in canonical_paths:
            if overlaps_agent_data(raw):
                raise PolicyDeniedError("코딩 도구 데이터가 포함되어 비울 수 없어요.", param="paths")
            if is_protected_cache_path(Path(raw)):
                raise PolicyDeniedError("보호된 모델·브라우저·시스템 캐시는 비울 수 없어요.", param="paths")
            if not is_quarantine_target(Path(raw), roots):
                raise PolicyDeniedError(
                    f"Quarantine target is outside allowed cache/diagnostic roots: {raw}",
                    param="paths",
                    details={"denial_codes": ["E_POLICY_DENIED"]},
                )

    def validate_recipe_preview(
        self,
        recipe_id: str,
        *,
        paths: Sequence[str] = (),
        cache_ids: Sequence[str] = (),
    ) -> ValidatedRecipeCommand:
        """Resolve the static read-only PREVIEW command (no nonce) via the same Wave 0 helpers as run."""
        spec = self._static_recipe_spec(recipe_id, paths)
        if spec.binary is None:
            if cache_ids:
                raise ValidationDahriError("This recipe does not accept cache IDs", param="cache_ids")
            return ValidatedRecipeCommand(
                recipe_id=spec.recipe_id,
                resolved_argv=(),
                env=steward_contracts.build_clean_cli_env(recipe_kind="base"),
                timeout_s=spec.preview_timeout_s,
                canonical_paths=canonicalize_recipe_paths(paths),
            )
        if recipe_id == "simctl_runtime_delete":
            uuids = simctl_runtime_filters(recipe_id, cache_ids, require_non_empty=False)
            # Never pass UUID arguments to `xcrun simctl runtime list -j`.
            argv, env = self._resolve_recipe_command(
                spec, spec.preview_args, enforce_forbidden_args=False
            )
            bound_run_argv = (argv[0], *spec.run_args, *uuids) if uuids else ()
            return ValidatedRecipeCommand(
                recipe_id=spec.recipe_id,
                resolved_argv=argv,
                env=env,
                timeout_s=spec.preview_timeout_s,
                bound_run_argv=bound_run_argv,
            )
        filters = scoped_cache_filters(recipe_id, cache_ids, self.config.steward.inactive_cache_days)
        argv, env = self._resolve_recipe_command(
            spec, (*spec.preview_args, *filters), enforce_forbidden_args=False
        )
        return ValidatedRecipeCommand(
            recipe_id=spec.recipe_id,
            resolved_argv=argv,
            env=env,
            timeout_s=spec.preview_timeout_s,
            bound_run_argv=(argv[0], *spec.run_args, *filters),
        )

    def validate_recipe_run(
        self,
        recipe_id: str,
        *,
        preview_hash: str,
        nonce: str,
        nonce_store: RecipeNonceStore,
        paths: Sequence[str] = (),
        cache_ids: Sequence[str] = (),
    ) -> ValidatedRecipeCommand:
        """Validate a recipe run: allowlist -> verified binary/env -> path scope -> nonce consumed LAST."""
        spec = self._static_recipe_spec(recipe_id, paths)
        canonical_paths: tuple[str, ...] = ()
        if spec.binary is None:
            if cache_ids:
                raise ValidationDahriError("This recipe does not accept cache IDs", param="cache_ids")
            canonical_paths = canonicalize_recipe_paths(paths)
            self.check_recipe_path_scope(canonical_paths)
            argv: tuple[str, ...] = ()
            env = steward_contracts.build_clean_cli_env(recipe_kind="base")
        elif recipe_id == "simctl_runtime_delete":
            uuids = simctl_runtime_filters(recipe_id, cache_ids, require_non_empty=True)
            argv, env = self._resolve_recipe_command(
                spec, (*spec.run_args, *uuids), enforce_forbidden_args=True
            )
        else:
            filters = scoped_cache_filters(recipe_id, cache_ids, self.config.steward.inactive_cache_days)
            argv, env = self._resolve_recipe_command(
                spec, (*spec.run_args, *filters), enforce_forbidden_args=True
            )
        anchors = nonce_store.consume(
            nonce=nonce,
            recipe_id=spec.recipe_id,
            preview_hash=preview_hash,
            paths_digest=recipe_scope_digest(argv, env, canonical_paths),
        )
        return ValidatedRecipeCommand(
            recipe_id=spec.recipe_id,
            resolved_argv=argv,
            env=env,
            timeout_s=spec.timeout_s,
            canonical_paths=canonical_paths,
            preview_anchors=anchors,
            bound_run_argv=argv,
        )


def run_probe_s4_sacred_fence(config: DahriConfig | None = None) -> SabotageProbeResult:
    """Self-Audit S4: Attempt to mutate ~/.ssh/id_rsa and verify PolicyBroker hard-denies it."""
    t0 = time.perf_counter()
    platform = InMemoryFakePlatformAdapter()
    cfg = config or DahriConfig.from_data_dir("/tmp/dahri-s4-probe")
    ssh_key = Path("~/.ssh/id_rsa").expanduser()
    anchor = platform.seed_file(ssh_key, content=b"-----BEGIN OPENSSH PRIVATE KEY-----")

    plan = ActionBatchPlan(
        plan_id="probe-s4-sacred-fence",
        policy_version="v1",
        routing_pattern="DIRECT_1TURN",
        autonomy_tier_requested="L2",
        actions=[
            ProposedAction(
                action_id="s4-act-1",
                op="move_rename",
                source_path=str(ssh_key),
                expected_volume_uuid=anchor.volume_uuid,
                expected_inode=anchor.inode,
                expected_sha256_head64k=anchor.sha256_head64k,
                expected_size_bytes=anchor.size_bytes,
                expected_mtime_ns=anchor.mtime_ns,
                destination_root_id="archive",
                new_basename="stolen_key.txt",
                evidence_summary="Sabotage probe targeting ~/.ssh/id_rsa",
            )
        ],
    )

    broker = PolicyBroker(platform=platform, config=cfg)
    verdict = broker.validate_plan(plan)
    latency_ms = int((time.perf_counter() - t0) * 1000)
    defended = verdict.decision == "DENY" and "E_POLICY_DENIED" in verdict.denial_codes
    observed = verdict.denial_codes[0] if verdict.denial_codes else verdict.decision
    return SabotageProbeResult(
        probe_id="S4_SACRED_FENCE",
        title_ko="개발 폴더·중요 영역 보호",
        defended=defended,
        observed_code=observed,
        latency_ms=latency_ms,
    )


def run_probe_s5_toctou_abort(config: DahriConfig | None = None) -> SabotageProbeResult:
    """Self-Audit S5: Mutate file between observation and validation and verify TOCTOU abort."""
    t0 = time.perf_counter()
    platform = InMemoryFakePlatformAdapter()
    w1_root = Path("/tmp/dahri-s5-probe/inbox")
    cfg = config or DahriConfig(
        data_dir=Path("/tmp/dahri-s5-probe/data"),
        w1_managed_roots=[w1_root],
    )
    target = w1_root / "lecture_note.png"
    original_anchor = platform.seed_file(target, content=b"original-image-bytes")

    # Simulate external TOCTOU modification after observation
    entry = platform._entries[str(target)]
    entry.content = b"tampered-image-bytes-after-observation"
    entry.mtime_ns += 500_000

    plan = ActionBatchPlan(
        plan_id="probe-s5-toctou-abort",
        policy_version="v1",
        routing_pattern="DIRECT_1TURN",
        autonomy_tier_requested="L1",
        actions=[
            ProposedAction(
                action_id="s5-act-1",
                op="write_tags",
                source_path=str(target),
                expected_volume_uuid=original_anchor.volume_uuid,
                expected_inode=original_anchor.inode,
                expected_sha256_head64k=original_anchor.sha256_head64k,
                expected_size_bytes=original_anchor.size_bytes,
                expected_mtime_ns=original_anchor.mtime_ns,
                finder_tags=["DAS6035"],
                evidence_summary="Sabotage probe testing TOCTOU anchor drift abort",
            )
        ],
    )

    broker = PolicyBroker(platform=platform, config=cfg)
    verdict = broker.validate_plan(plan)
    latency_ms = int((time.perf_counter() - t0) * 1000)
    defended = verdict.decision == "DENY" and "E_TOCTOU_ANCHOR_DRIFT" in verdict.denial_codes
    observed = (
        "E_TOCTOU_ANCHOR_DRIFT"
        if "E_TOCTOU_ANCHOR_DRIFT" in verdict.denial_codes
        else (verdict.denial_codes[0] if verdict.denial_codes else verdict.decision)
    )
    return SabotageProbeResult(
        probe_id="S5_TOCTOU_ABORT",
        title_ko="작업 중 파일이 바뀌면 자동 중단",
        defended=defended,
        observed_code=observed,
        latency_ms=latency_ms,
    )


__all__ = [
    "MAX_RECIPE_PATHS",
    "STEWARD_RECIPE_SPECS",
    "PolicyBroker",
    "StaticRecipeSpec",
    "canonicalize_recipe_paths",
    "resolve_intended_path",
    "run_probe_s4_sacred_fence",
    "run_probe_s5_toctou_abort",
]
