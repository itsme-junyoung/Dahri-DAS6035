"""On-demand comparison of existing samples and local, connected Git worktrees."""

from __future__ import annotations

import json
import os
import stat as stat_mod
import time
import unicodedata
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, Field

from dahri_core.errors import DahriError
from dahri_core.maintenance.path_validator import canonicalize_firmlink_lexical
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.platform import SF_DATALESS
from dahri_core.schemas import DisconnectedIdeWorkspace as DisconnectedIdeWorkspace
from dahri_core.schemas import IdeKind as IdeKind
from dahri_core.steward.agent_paths import in_agent_data, overlaps_agent_data
from dahri_core.steward.contracts import (
    RealCommandRunner,
    StewardStore,
    WatchSubjectDef,
    parse_utc_iso,
    to_utc_iso,
)
from dahri_core.steward.subjects import is_forbidden_subject_root, worktree_subject_id

WEEK = timedelta(days=7)
WINDOW = timedelta(hours=2)
MAX_WORKTREES = 20
MAX_WORKSPACE_JSON_BYTES = 64 * 1024  # 64 KiB
MAX_WORKSPACE_DIRS = 500
MAX_WORKSPACE_SIZE_WALK = 4096


class ToolGrowth(BaseModel):
    subject_id: str
    label_ko: str
    measured_at: str | None = None
    current_bytes: int | None = None
    previous_at: str | None = None
    delta_bytes: int | None = None
    growth_share: float | None = None


class WorktreeActivity(BaseModel):
    project: str
    folder: str
    base: str | None = None
    included: bool | None = None
    status: Literal[
        "primary", "locked", "protected", "busy", "dirty", "unmerged", "recent", "review", "unknown"
    ]


IDE_WORKSPACE_STORAGE_SPECS: tuple[tuple[IdeKind, str, tuple[str, ...]], ...] = (
    ("cursor", "Cursor", ("Library", "Application Support", "Cursor", "User", "workspaceStorage")),
    ("vscode", "VS Code", ("Library", "Application Support", "Code", "User", "workspaceStorage")),
    ("antigravity", "Antigravity", ("Library", "Application Support", "Antigravity", "User", "workspaceStorage")),
)


class DeveloperActivity(BaseModel):
    tools: list[ToolGrowth]
    worktrees: list[WorktreeActivity] | None
    git_notice: str | None
    disconnected_workspaces: list[DisconnectedIdeWorkspace] = Field(default_factory=list)
    ide_notice: str | None = None


def compare_tools(
    store: StewardStore, subjects: Sequence[WatchSubjectDef], now: datetime
) -> list[ToolGrowth]:
    now = now.astimezone(UTC)
    tools = []
    for subject in subjects:
        if not subject.subject_id.startswith("path:agent_"):
            continue
        row = ToolGrowth(subject_id=subject.subject_id, label_ko=subject.label_ko)
        tools.append(row)
        samples = store.list_raw_samples(subject.subject_id, now - WEEK - 2 * WINDOW)
        complete = []
        for sample in samples:
            if sample.status != "complete" or sample.bytes is None or sample.method == "synthetic":
                continue
            measured = parse_utc_iso(sample.measured_at)
            if measured <= now:
                complete.append((measured, sample.bytes))
        if not complete or complete[-1][0] < now - WINDOW:
            continue
        latest, size = complete[-1]
        row.measured_at, row.current_bytes = to_utc_iso(latest), size
        target = latest - WEEK
        previous, before = min(complete, key=lambda p: abs(p[0] - target))
        if abs(previous - target) <= WINDOW:
            row.previous_at, row.delta_bytes = to_utc_iso(previous), size - before

    total = sum(max(0, t.delta_bytes or 0) for t in tools)
    for tool in tools:
        if total and tool.delta_bytes is not None:
            tool.growth_share = max(0, tool.delta_bytes) / total
    return sorted(tools, key=lambda t: (t.delta_bytes is None, -(t.delta_bytes or 0)))


def _allowed(path: Path, policy: PolicyBroker) -> bool:
    if (
        not path.is_absolute()
        or ".." in path.parts
        or is_forbidden_subject_root(str(path), fences=policy.config.sacred_fences)
    ):
        return False
    if overlaps_agent_data(path) or os.path.realpath(path) != str(path):
        return False
    try:
        policy.validate_diagnostic_root(path, count_children=False)
    except DahriError:
        return False
    return True


def _git(path: Path, deadline: float, *args: str, allow_missing: bool = False) -> str | None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    result = RealCommandRunner().run(
        [
            "/usr/bin/git",
            "-C",
            str(path),
            "--no-optional-locks",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.allow=never",
            *args,
        ],
        env={
            "PATH": "/usr/bin:/bin",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "",
        },
        timeout_s=remaining,
        max_output_bytes=4096,
    )
    if result.timed_out:
        raise TimeoutError
    if result.returncode == 1 and allow_missing and not result.stderr:
        return None
    if result.returncode or result.stderr:
        raise ValueError("Git status unavailable")
    return result.stdout


def _base(repo: Path, deadline: float) -> str | None:
    for ref, label in (
        ("refs/remotes/origin/HEAD", "origin/HEAD"),
        ("refs/heads/main", "main"),
        ("refs/heads/master", "master"),
    ):
        if _git(
            repo, deadline, "rev-parse", "--verify", "-q", ref + "^{commit}", allow_missing=True
        ):
            return label
    return None


def _metadata(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        if (
            not stat_mod.S_ISREG(st.st_mode)
            or st.st_nlink != 1
            or getattr(st, "st_flags", 0) & SF_DATALESS
            or st.st_size > 4096
        ):
            raise ValueError("Unverified worktree metadata")
        data = os.read(fd, 4097)
        if len(data) != st.st_size:
            raise ValueError("Worktree metadata changed")
        return data.decode().removesuffix("\n")
    finally:
        os.close(fd)


def _inspect(
    repo: Path,
    entry: Path,
    roots: list[Path],
    policy: PolicyBroker,
    base: str | None,
    now: datetime,
    deadline: float,
) -> WorktreeActivity:
    row = WorktreeActivity(project=repo.name, folder="작업 폴더", base=base, status="unknown")
    try:
        if entry.is_symlink() or not entry.is_dir():
            return row
        if (entry / "locked").exists():
            row.status = "locked"
            return row
        if entry == repo / ".git":
            path = repo
        else:
            pointer = Path(_metadata(entry / "gitdir"))
            path = pointer.parent
            if (
                pointer.name != ".git"
                or not any(path.is_relative_to(r) for r in roots)
                or not _allowed(path, policy)
            ):
                row.status = "protected"
                return row
            if _metadata(pointer) != f"gitdir: {entry}" or _metadata(entry / "commondir") != "../..":
                return row
        row.folder = path.name
        return _status(row, path, entry, base, now, deadline)
    except TimeoutError:
        raise
    except (ValueError, OSError):
        return row


def _status(
    row: WorktreeActivity, path: Path, entry: Path, base: str | None, now: datetime, deadline: float
) -> WorktreeActivity:
    try:
        if (path / ".gitmodules").exists():
            return row
        if any(
            (entry / marker).exists()
            for marker in (
                "MERGE_HEAD",
                "REBASE_HEAD",
                "rebase-apply",
                "rebase-merge",
                "CHERRY_PICK_HEAD",
                "REVERT_HEAD",
                "BISECT_START",
                "sequencer",
                "index.lock",
                "HEAD.lock",
            )
        ):
            row.status = "busy"
            return row
        # A repository's clean filter can launch arbitrary programs even during git status.
        if (
            _git(
                path,
                deadline,
                "config",
                "--name-only",
                "--get-regexp",
                r"^(filter\..*\.(clean|process)|core\.worktree)$",
                allow_missing=True,
            )
            is not None
        ):
            return row
        if base:
            ref = "refs/remotes/origin/HEAD" if base == "origin/HEAD" else f"refs/heads/{base}"
            row.included = (
                _git(path, deadline, "merge-base", "--is-ancestor", "HEAD", ref, allow_missing=True)
                is not None
            )
        if _git(path, deadline, "status", "--porcelain=v1", "-unormal", "--ignore-submodules=all"):
            row.status = "dirty"
        elif row.included is False:
            row.status = "unmerged"
        elif row.included:
            stamp = int(_git(path, deadline, "log", "-1", "--format=%ct") or "")
            row.status = "recent" if stamp >= (now - timedelta(days=21)).timestamp() else "review"
    except TimeoutError:
        raise
    except (ValueError, OSError):
        pass
    return row


def inspect_worktrees(
    policy: PolicyBroker, now: datetime, *, git_only: bool = False
) -> tuple[list[WorktreeActivity], str | None]:
    deadline = time.monotonic() + 5
    rows: list[WorktreeActivity] = []
    configured = set(policy.config.git_observation_roots)
    if not git_only:
        configured.update(policy.config.w3_diagnostic_roots)
    if not configured:
        return [], "저장 공간 진단에 프로젝트 폴더를 연결해 주세요."
    try:
        roots = [r for r in configured if _allowed(r, policy) and r.is_dir()]
        notice = (
            "일부 폴더의 접근 권한과 보호 설정을 확인해 주세요."
            if len(roots) != len(configured)
            else None
        )
        repos: set[Path] = set()
        for root in roots:
            if (root / ".git").is_dir():
                repos.add(root)
                continue
            if root in policy.config.git_observation_roots:
                notice = "연결한 저장소의 주 작업 폴더를 확인해 주세요."
                continue
            if (root / ".git").exists():
                continue
            # Only direct child projects of a connected directory. Never walk a project tree.
            with os.scandir(root) as entries:
                for index, item in enumerate(entries):
                    if index >= 256 or time.monotonic() >= deadline:
                        return (
                            [],
                            "프로젝트가 많아 확인하지 못했어요. 프로젝트 폴더를 직접 연결해 주세요.",
                        )
                    path = Path(item.path)
                    if (
                        item.is_dir(follow_symlinks=False)
                        and _allowed(path, policy)
                        and (path / ".git").is_dir()
                    ):
                        repos.add(path)
        linked_count = 0
        for repo in sorted(repos):
            gitdir = repo / ".git"
            links = gitdir / "worktrees"
            if gitdir.is_symlink() or links.is_symlink():
                return [], "연결된 저장소의 위치를 확인하지 못했어요."
            base = _base(repo, deadline)
            if git_only:
                primary = _inspect(repo, gitdir, roots, policy, base, now, deadline)
                primary.folder = repo.name
                rows.append(primary)
            else:
                rows.append(
                    WorktreeActivity(project=repo.name, folder=repo.name, base=base, status="primary")
                )
            if not links.exists():
                continue
            # Reading registrations here avoids probing protected folders via 'git worktree list'.
            with os.scandir(links) as entries:
                for item in entries:
                    linked_count += 1
                    if linked_count > MAX_WORKTREES:
                        return [], "연결 작업 폴더가 20개를 넘어 전체 상태를 확인하지 못했어요."
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    rows.append(_inspect(repo, Path(item.path), roots, policy, base, now, deadline))
    except TimeoutError:
        return [], "5초 안에 확인하지 못했어요. 잠시 후 다시 확인해 주세요."
    except (OSError, ValueError):
        return [], "로컬 Git 정보를 확인하지 못했어요. 저장소 접근 권한을 확인해 주세요."
    return rows, notice


class WorktreeSummary(BaseModel):
    counts: dict[str, int] | None
    partial: bool


def _allowed_checkout(path: Path, container: Path, policy: PolicyBroker) -> bool:
    """The sampled container is the only exception to the terminal worktrees fence."""
    config = policy.config
    if (
        ".." in path.parts
        or path.is_relative_to(config.data_dir)
        or path.is_relative_to("/System")
        or os.path.realpath(path) != str(path)
    ):
        return False
    fences = config.sacred_fences
    terminal = f"{container.parent.name}/worktrees"
    segments = tuple(s for s in fences.blocked_path_segments if s != terminal)
    scoped = fences.model_copy(update={"blocked_path_segments": segments})
    if is_forbidden_subject_root(str(path), fences=scoped):
        return False
    # Reapply every original segment and secret-name rule below the container.
    for child in (path, *path.parents):
        if child == container:
            break
        if is_forbidden_subject_root(str(Path("/") / child.relative_to(container)), fences=fences):
            return False
        st = child.lstat()
        if not stat_mod.S_ISDIR(st.st_mode) or getattr(st, "st_flags", 0) & SF_DATALESS:
            return False
    return True


def _registered_status(
    entry: Path, path: Path, repo: Path, now: datetime, deadline: float
) -> str:
    if (entry / "locked").exists():
        return "locked"
    gitdir = repo / ".git"
    if any(
        (parent / name).is_symlink()
        for parent, names in (
            (entry, ("HEAD", "index", "config.worktree", "locked")),
            (gitdir, ("HEAD", "config", "objects", "refs", "packed-refs")),
        )
        for name in names
    ):
        return "protected"
    try:
        base = _base(repo, deadline)
    except TimeoutError:
        raise
    except (OSError, ValueError):
        return "unknown"
    row = WorktreeActivity(project="", folder="", status="unknown")
    return _status(row, path, entry, base, now, deadline).status


def review_worktrees(
    policy: PolicyBroker, subject: WatchSubjectDef, now: datetime
) -> WorktreeSummary:
    """Inspect only reciprocal registrations of this container, never the primary checkout."""
    config = policy.config
    container = subject.path
    unavailable = WorktreeSummary(counts=None, partial=True)
    if not container or not config.git_observation_roots:
        return unavailable
    deadline = time.monotonic() + 5
    seen: set[Path] = set()
    counts = dict.fromkeys(
        ("dirty", "busy", "locked", "protected", "unknown", "unmerged", "recent", "review"), 0
    )
    partial = False
    scanned = 0
    for repo in sorted(set(config.git_observation_roots)):
        if policy.config is not config:
            return unavailable
        if time.monotonic() >= deadline:
            partial = True
            break
        try:
            if not _allowed(repo, policy):
                partial = True
                continue
            gitdir = repo / ".git"
            links = gitdir / "worktrees"
            if gitdir.is_symlink() or not gitdir.is_dir() or links.is_symlink():
                partial = True
                continue
            if not links.exists():
                continue
            with os.scandir(links) as entries:
                for item in entries:
                    scanned += 1
                    if scanned > MAX_WORKTREES or time.monotonic() >= deadline:
                        raise TimeoutError
                    if policy.config is not config or worktree_subject_id(
                        container, config.sacred_fences, None
                    ) != subject.subject_id:
                        return unavailable
                    entry = Path(item.path)
                    try:
                        if not item.is_dir(follow_symlinks=False):
                            partial = True
                            continue
                        pointer = Path(_metadata(entry / "gitdir"))
                        path = pointer.parent
                        if container not in path.parents or path == repo or path in seen:
                            continue
                        if (
                            pointer.name != ".git"
                            or not _allowed_checkout(path, container, policy)
                            or _metadata(entry / "commondir") != "../.."
                            or _metadata(pointer) != f"gitdir: {entry}"
                        ):
                            partial = True
                            continue
                        seen.add(path)
                        status = _registered_status(entry, path, repo, now, deadline)
                        counts[status] += 1
                        partial |= status == "unknown"
                    except TimeoutError:
                        raise
                    except (ValueError, OSError):
                        partial = True
        except TimeoutError:
            partial = True
            break
        except (OSError, ValueError):
            partial = True
    if policy.config is not config or worktree_subject_id(
        container, config.sacred_fences, None
    ) != subject.subject_id:
        return unavailable
    return WorktreeSummary(counts=counts if any(counts.values()) else None, partial=partial)


def _is_volume_mounted(decoded_path: str) -> bool:
    """Return False when `decoded_path` points under `/Volumes/<vol>` and `<vol>` is unmounted."""
    if not decoded_path.startswith("/Volumes/"):
        return True
    parts = Path(decoded_path).parts
    if len(parts) < 3:
        return False
    mount_root = Path("/") / parts[1] / parts[2]
    try:
        if os.path.islink(str(mount_root)) and os.path.realpath(str(mount_root)) == "/":
            return True
    except OSError:
        return False
    return os.path.ismount(str(mount_root))


def _target_exists_unicode_normalized(decoded_path: str) -> bool:
    """Check workspace folder existence across raw, NFC, and NFD Unicode normalizations."""
    candidates = dict.fromkeys(
        (
            decoded_path,
            unicodedata.normalize("NFC", decoded_path),
            unicodedata.normalize("NFD", decoded_path),
        )
    )
    for cand in candidates:
        try:
            os.lstat(cand)
            return True
        except FileNotFoundError:
            continue
        except OSError:
            return True  # Inaccessible does not mean disconnected.
    return False


def _read_bounded_workspace_json(ws_json: Path) -> dict[str, object] | None:
    """Read `workspace.json` safely with O_NOFOLLOW, S_ISREG, SF_DATALESS, and <= 64 KiB cap."""
    try:
        st = os.lstat(str(ws_json))
    except OSError:
        return None
    if stat_mod.S_ISLNK(st.st_mode) or not stat_mod.S_ISREG(st.st_mode):
        return None
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        return None
    if st.st_size <= 0 or st.st_size > MAX_WORKSPACE_JSON_BYTES:
        return None

    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(ws_json), open_flags)
    except OSError:
        return None
    try:
        fst = os.fstat(fd)
        if not stat_mod.S_ISREG(fst.st_mode) or (getattr(fst, "st_flags", 0) & SF_DATALESS):
            return None
        if fst.st_size <= 0 or fst.st_size > MAX_WORKSPACE_JSON_BYTES:
            return None
        raw = os.read(fd, MAX_WORKSPACE_JSON_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)

    if len(raw) > MAX_WORKSPACE_JSON_BYTES:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _measure_workspace_dir_bytes(ws_dir: Path) -> int:
    """Bounded O_NOFOLLOW size measurement for a single IDE workspaceStorage directory."""
    open_dir_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    total = 0
    seen = 0
    stack = [ws_dir]
    while stack and seen < MAX_WORKSPACE_SIZE_WALK:
        cur = stack.pop()
        try:
            fd = os.open(str(cur), open_dir_flags)
        except OSError:
            continue
        try:
            with os.scandir(fd) as it:
                for entry in it:
                    seen += 1
                    if seen > MAX_WORKSPACE_SIZE_WALK:
                        break
                    try:
                        est = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat_mod.S_ISLNK(est.st_mode) or (getattr(est, "st_flags", 0) & SF_DATALESS):
                        continue
                    if stat_mod.S_ISDIR(est.st_mode):
                        stack.append(cur / entry.name)
                    elif stat_mod.S_ISREG(est.st_mode):
                        total += int(est.st_size)
        except OSError:
            pass
        finally:
            os.close(fd)
    return total


def resolve_verified_ide_storage_root(
    home: Path,
    rel_parts: Sequence[str],
) -> tuple[Path | None, bool]:
    """Verify intermediate ancestors (`Library`, `Application Support`, IDE, `User`, `workspaceStorage`) are real dirs."""
    cur = home
    for part in rel_parts:
        cur = cur / part
        try:
            st = os.lstat(str(cur))
        except FileNotFoundError:
            return None, False
        except OSError:
            return None, True
        if (
            stat_mod.S_ISLNK(st.st_mode)
            or not stat_mod.S_ISDIR(st.st_mode)
            or (getattr(st, "st_flags", 0) & SF_DATALESS)
        ):
            return None, False
        if overlaps_agent_data(cur) or in_agent_data(cur):
            return None, False
    return cur, False


def match_allowlisted_ide_workspace_dir(
    ws_dir: Path | str,
    *,
    home_dir: Path | None = None,
) -> tuple[IdeKind, str, Path] | None:
    """Verify `ws_dir` is a strict depth-1 child directory under an allowlisted IDE `workspaceStorage`."""
    raw = str(ws_dir)
    if not raw or "\x00" in raw or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        return None
    expanded = os.path.expanduser(raw)
    if not os.path.isabs(expanded) or ".." in Path(expanded).parts:
        return None
    norm_ws = Path(canonicalize_firmlink_lexical(os.path.normpath(expanded)))
    if not norm_ws.name or norm_ws.name.startswith("."):
        return None
    if overlaps_agent_data(norm_ws) or in_agent_data(norm_ws):
        return None

    raw_home = (home_dir if home_dir is not None else Path.home()).expanduser()
    home = Path(canonicalize_firmlink_lexical(os.path.abspath(str(raw_home))))

    for ide_id, ide_label, rel_parts in IDE_WORKSPACE_STORAGE_SPECS:
        storage_root, _ = resolve_verified_ide_storage_root(home, rel_parts)
        if storage_root is None:
            continue
        if norm_ws.parent != storage_root:
            continue
        try:
            st = os.lstat(str(norm_ws))
        except OSError:
            return None
        if (
            stat_mod.S_ISLNK(st.st_mode)
            or not stat_mod.S_ISDIR(st.st_mode)
            or (getattr(st, "st_flags", 0) & SF_DATALESS)
        ):
            return None
        return ide_id, ide_label, storage_root
    return None


def inspect_single_disconnected_ide_workspace(
    ws_dir: Path,
    *,
    ide_id: IdeKind,
    ide_label: str,
    mtime_epoch: float | None = None,
) -> DisconnectedIdeWorkspace | None:
    """Validate and inspect a single `workspaceStorage/<id>` directory; return None if connected or unsafe."""
    try:
        st = os.lstat(str(ws_dir))
    except OSError:
        return None
    if (
        stat_mod.S_ISLNK(st.st_mode)
        or not stat_mod.S_ISDIR(st.st_mode)
        or (getattr(st, "st_flags", 0) & SF_DATALESS)
    ):
        return None
    if overlaps_agent_data(ws_dir) or in_agent_data(ws_dir):
        return None

    ws_data = _read_bounded_workspace_json(ws_dir / "workspace.json")
    if ws_data is None:
        return None

    raw_uri = ws_data.get("folder") or ws_data.get("workspace")
    if not isinstance(raw_uri, str) or not raw_uri.strip():
        return None
    raw_uri = raw_uri.strip()
    if raw_uri.lower().startswith("vscode-remote://"):
        return None

    try:
        parsed = urlsplit(raw_uri)
    except ValueError:
        return None
    if parsed.scheme.lower() != "file":
        return None
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        return None

    decoded_raw = unquote(parsed.path)
    if not decoded_raw or "\x00" in decoded_raw:
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in decoded_raw):
        return None
    if not decoded_raw.startswith("/") or ".." in Path(decoded_raw).parts:
        return None

    decoded_path = canonicalize_firmlink_lexical(os.path.normpath(decoded_raw))
    if not _is_volume_mounted(decoded_path):
        return None
    if _target_exists_unicode_normalized(decoded_path):
        return None

    nfc_path = unicodedata.normalize("NFC", decoded_path)
    ws_name = Path(nfc_path).name or nfc_path
    size_bytes = _measure_workspace_dir_bytes(ws_dir)
    mtime_dt = datetime.fromtimestamp(mtime_epoch if mtime_epoch is not None else st.st_mtime, tz=UTC)
    return DisconnectedIdeWorkspace(
        ide=ide_id,
        ide_label=ide_label,
        workspace_id=ws_dir.name,
        workspace_name=ws_name,
        target_path=nfc_path,
        storage_path=str(ws_dir),
        storage_bytes=size_bytes,
        last_modified_at=to_utc_iso(mtime_dt),
    )


def inspect_disconnected_ide_workspaces(
    *,
    home_dir: Path | None = None,
) -> tuple[list[DisconnectedIdeWorkspace], str | None]:
    """Inspect Cursor, VS Code & Antigravity `workspaceStorage/*/workspace.json` for disconnected local folders."""
    raw_home = (home_dir if home_dir is not None else Path.home()).expanduser()
    home = Path(canonicalize_firmlink_lexical(os.path.abspath(str(raw_home))))

    open_dir_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    results: list[DisconnectedIdeWorkspace] = []
    had_permission_error = False
    scanned_count = 0

    for ide_id, ide_label, rel_parts in IDE_WORKSPACE_STORAGE_SPECS:
        storage_root, perm_err = resolve_verified_ide_storage_root(home, rel_parts)
        if perm_err:
            had_permission_error = True
        if storage_root is None:
            continue

        try:
            root_fd = os.open(str(storage_root), open_dir_flags)
        except OSError:
            had_permission_error = True
            continue
        try:
            with os.scandir(root_fd) as it:
                for entry in it:
                    if scanned_count >= MAX_WORKSPACE_DIRS:
                        break
                    if entry.name.startswith("."):
                        continue
                    try:
                        est = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if (
                        stat_mod.S_ISLNK(est.st_mode)
                        or not stat_mod.S_ISDIR(est.st_mode)
                        or (getattr(est, "st_flags", 0) & SF_DATALESS)
                    ):
                        continue
                    scanned_count += 1
                    ws_dir = storage_root / entry.name
                    ws_item = inspect_single_disconnected_ide_workspace(
                        ws_dir,
                        ide_id=ide_id,
                        ide_label=ide_label,
                        mtime_epoch=est.st_mtime,
                    )
                    if ws_item is not None:
                        results.append(ws_item)
        except OSError:
            had_permission_error = True
        finally:
            os.close(root_fd)

    results.sort(key=lambda item: (-item.storage_bytes, item.ide, item.workspace_name.lower()))
    notice = (
        "일부 편집기 작업공간 폴더의 접근 권한이 없어 확인하지 못했어요."
        if had_permission_error
        else None
    )
    return results, notice
