"""TDD tests for GitGuardCache and git_protects_artifacts_batch (#149)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from dahri_core.config import SacredFences
from dahri_core.storage import GitGuardCache as ExportedGitGuardCache
from dahri_core.storage.exclusions import (
    GitGuardCache,
    classify_and_guard_candidate,
    git_protects_artifact,
    git_protects_artifacts_batch,
    is_active_git_repo,
    is_explicit_cache_artifact,
)

_OLD_COMMIT_DATE = "2020-01-01T00:00:00Z"


def _init_repo(
    repo_dir: Path,
    *,
    commit_date: str | None = _OLD_COMMIT_DATE,
    tracked_files: dict[str, str] | None = None,
) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo_dir), "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "Test"], check=True)
    files = tracked_files if tracked_files is not None else {"README.md": "hello\n"}
    for rel, content in files.items():
        p = repo_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        subprocess.run(["git", "-C", str(repo_dir), "add", rel], check=True, capture_output=True)
    if commit_date is not None:
        env = {
            **os.environ,
            "GIT_AUTHOR_DATE": commit_date,
            "GIT_COMMITTER_DATE": commit_date,
        }
        subprocess.run(
            ["git", "-C", str(repo_dir), "commit", "-m", "init"],
            check=True,
            capture_output=True,
            env=env,
        )
    else:
        subprocess.run(
            ["git", "-C", str(repo_dir), "commit", "-m", "init"],
            check=True,
            capture_output=True,
        )
    return repo_dir


def test_git_guard_cache_matches_uncached_verdicts_across_all_repo_states(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    fences = SacredFences()

    # 1. Dirty repo (old commit, uncommitted file)
    dirty_repo = _init_repo(tmp_path / "dirty_repo")
    (dirty_repo / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
    dirty_nm = dirty_repo / "node_modules"
    dirty_nm.mkdir()

    # 2. Recent commit (<= 14d, clean working tree)
    recent_repo = _init_repo(tmp_path / "recent_repo", commit_date=None)
    recent_nm = recent_repo / "node_modules"
    recent_nm.mkdir()
    (recent_repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(recent_repo), "add", ".gitignore"], check=True)
    subprocess.run(
        ["git", "-C", str(recent_repo), "commit", "-m", "ignore node_modules"],
        check=True,
        capture_output=True,
    )

    # 3 & 4. Old clean repo (> 14d) with tracked artifact AND untracked artifact
    old_repo = _init_repo(
        tmp_path / "old_repo",
        tracked_files={
            "README.md": "old\n",
            "package.json": '{"name":"old"}\n',
            "dist/bundle.js": "console.log(1);\n",
            ".gitignore": "node_modules/\n",
        },
    )
    tracked_dist = old_repo / "dist"
    untracked_nm = old_repo / "node_modules"
    untracked_nm.mkdir()

    # 5. .gitmodules fail-closed repo (even though old and clean)
    submod_repo = _init_repo(
        tmp_path / "submod_repo",
        tracked_files={".gitmodules": '[submodule "x"]\n\tpath = x\n\turl = https://example.com\n'},
    )
    submod_nm = submod_repo / "node_modules"
    submod_nm.mkdir()

    # 6a. Custom git filter (filter.<name>.clean) fail-closed repo
    filter_clean_repo = _init_repo(tmp_path / "filter_clean_repo")
    subprocess.run(
        ["git", "-C", str(filter_clean_repo), "config", "filter.evil.clean", "cat"],
        check=True,
    )
    filter_clean_nm = filter_clean_repo / "node_modules"
    filter_clean_nm.mkdir()

    # 6b. Custom git filter (filter.<name>.process) fail-closed repo
    filter_proc_repo = _init_repo(tmp_path / "filter_proc_repo")
    subprocess.run(
        ["git", "-C", str(filter_proc_repo), "config", "filter.lfs2.process", "git-lfs filter-process"],
        check=True,
    )
    filter_proc_nm = filter_proc_repo / "node_modules"
    filter_proc_nm.mkdir()

    # 6c. core.worktree fail-closed repo
    worktree_repo = _init_repo(tmp_path / "worktree_repo")
    subprocess.run(
        ["git", "-C", str(worktree_repo), "config", "core.worktree", str(worktree_repo)],
        check=True,
    )
    worktree_nm = worktree_repo / "node_modules"
    worktree_nm.mkdir()

    # 7. Non-git path (strictly under HOME without .git)
    nongit_nm = tmp_path / "plain_folder" / "node_modules"
    nongit_nm.mkdir(parents=True)

    cases = [
        dirty_nm,
        recent_nm,
        tracked_dist,
        untracked_nm,
        submod_nm,
        filter_clean_nm,
        filter_proc_nm,
        worktree_nm,
        nongit_nm,
    ]

    cache = GitGuardCache()
    cache.prefetch(cases)

    for candidate in cases:
        uncached_active = is_active_git_repo(candidate)
        cached_active = cache.is_active_git_repo(candidate)
        assert cached_active == uncached_active, candidate

        uncached_protects = git_protects_artifact(candidate)
        cached_protects = cache.protects_artifact(candidate)
        assert cached_protects == uncached_protects, candidate

        uncached_cand = classify_and_guard_candidate(
            candidate,
            entry_kind="directory",
            logical_bytes=4096,
            private_footprint_bytes=4096,
            deadlines=[],
            sacred_fences=fences,
        )
        cached_cand = classify_and_guard_candidate(
            candidate,
            entry_kind="directory",
            logical_bytes=4096,
            private_footprint_bytes=4096,
            deadlines=[],
            sacred_fences=fences,
            git_cache=cache,
        )
        assert cached_cand == uncached_cand, candidate

    # Sanity-check expected verdicts for key scenarios
    assert classify_and_guard_candidate(
        dirty_nm, entry_kind="directory", logical_bytes=1, private_footprint_bytes=1,
        deadlines=[], sacred_fences=fences, git_cache=cache,
    ).excluded is True
    assert classify_and_guard_candidate(
        recent_nm, entry_kind="directory", logical_bytes=1, private_footprint_bytes=1,
        deadlines=[], sacred_fences=fences, git_cache=cache,
    ).excluded is True
    assert classify_and_guard_candidate(
        tracked_dist, entry_kind="directory", logical_bytes=1, private_footprint_bytes=1,
        deadlines=[], sacred_fences=fences, git_cache=cache,
    ).excluded is True
    assert classify_and_guard_candidate(
        untracked_nm, entry_kind="directory", logical_bytes=1, private_footprint_bytes=1,
        deadlines=[], sacred_fences=fences, git_cache=cache,
    ).excluded is False
    assert classify_and_guard_candidate(
        submod_nm, entry_kind="directory", logical_bytes=1, private_footprint_bytes=1,
        deadlines=[], sacred_fences=fences, git_cache=cache,
    ).excluded is True
    assert classify_and_guard_candidate(
        filter_clean_nm, entry_kind="directory", logical_bytes=1, private_footprint_bytes=1,
        deadlines=[], sacred_fences=fences, git_cache=cache,
    ).excluded is True
    assert classify_and_guard_candidate(
        nongit_nm, entry_kind="directory", logical_bytes=1, private_footprint_bytes=1,
        deadlines=[], sacred_fences=fences, git_cache=cache,
    ).excluded is False


def test_git_guard_cache_reduces_subprocesses_to_o1_per_repo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    fences = SacredFences()

    repo = _init_repo(
        tmp_path / "monorepo",
        tracked_files={
            "package.json": '{"name":"mono"}\n',
            "packages/a/dist/index.js": "export {};\n",
            "packages/b/build/app.o": "bin\n",
            ".gitignore": "node_modules/\n.venv/\n__pycache__/\n.pytest_cache/\n.mypy_cache/\n.ruff_cache/\n.next/\ntarget/\n",
        },
    )
    candidates: list[Path] = [
        repo / "packages/a/dist",
        repo / "packages/b/build",
        repo / "node_modules",
        repo / "packages/a/node_modules",
        repo / "packages/b/.venv",
        repo / "packages/b/__pycache__",
        repo / ".pytest_cache",
        repo / ".mypy_cache",
        repo / ".ruff_cache",
        repo / "packages/a/.next",
    ]
    for idx, c in enumerate(candidates):
        c.mkdir(parents=True, exist_ok=True)
        if idx in (0, 1):
            (c.parent / "package.json").write_text('{"name":"pkg"}\n', encoding="utf-8")

    real_run = subprocess.run
    real_check_output = subprocess.check_output
    calls: list[list[str]] = []

    def _spy_run(*args: Any, **kwargs: Any) -> Any:
        cmd = args[0] if args else kwargs.get("args", [])
        calls.append(list(cmd))
        return real_run(*args, **kwargs)

    def _spy_check_output(*args: Any, **kwargs: Any) -> Any:
        cmd = args[0] if args else kwargs.get("args", [])
        calls.append(list(cmd))
        return real_check_output(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _spy_run)
    monkeypatch.setattr(subprocess, "check_output", _spy_check_output)

    uncached_results = [
        classify_and_guard_candidate(
            c,
            entry_kind="directory",
            logical_bytes=1024,
            private_footprint_bytes=1024,
            deadlines=[],
            sacred_fences=fences,
        )
        for c in candidates
    ]
    uncached_count = len(calls)
    assert uncached_count >= 30

    calls.clear()
    cache = GitGuardCache()
    cache.prefetch(candidates)
    cached_results = [
        classify_and_guard_candidate(
            c,
            entry_kind="directory",
            logical_bytes=1024,
            private_footprint_bytes=1024,
            deadlines=[],
            sacred_fences=fences,
            git_cache=cache,
        )
        for c in candidates
    ]
    cached_count = len(calls)

    assert cached_count <= 4
    assert cached_results == uncached_results


def test_git_protects_artifacts_batch_precision_chunking_and_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    repo = _init_repo(
        tmp_path / "batch_repo",
        tracked_files={
            "dist_extra/keep.js": "keep\n",
            "build/out.bin": "bin\n",
            "app.dmg": "dmg\n",
        },
    )
    dist = repo / "dist"
    dist.mkdir()
    dist_extra = repo / "dist_extra"
    build = repo / "build"
    build2 = repo / "build2"
    build2.mkdir()
    app_dmg = repo / "app.dmg"
    app_dmg_bak = repo / "app.dmg.bak"
    app_dmg_bak.write_text("bak\n", encoding="utf-8")

    # Include prefix-adjacent paths and repo root itself
    verdicts = git_protects_artifacts_batch(
        repo,
        [dist, dist_extra, build, build2, app_dmg, app_dmg_bak, repo],
    )
    assert verdicts[dist] is False
    assert verdicts[dist_extra] is True
    assert verdicts[build] is True
    assert verdicts[build2] is False
    assert verdicts[app_dmg] is True
    assert verdicts[app_dmg_bak] is False
    assert verdicts[repo] is True

    # Chunking (> 200 args): 205 candidates -> 2 ls-files calls, accurate across chunk boundary
    many = [repo / f"cache_{i:03d}" for i in range(205)]
    for d in many:
        d.mkdir()
    (repo / "cache_204" / "tracked.txt").write_text("tracked\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "cache_204/tracked.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "track 204"], check=True, capture_output=True)

    real_run = subprocess.run
    ls_calls: list[list[str]] = []

    def _spy_run(*args: Any, **kwargs: Any) -> Any:
        cmd = list(args[0] if args else kwargs.get("args", []))
        if "ls-files" in cmd:
            ls_calls.append(cmd)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _spy_run)
    many_verdicts = git_protects_artifacts_batch(repo, many)
    assert len(ls_calls) == 2
    assert many_verdicts[many[0]] is False
    assert many_verdicts[many[204]] is True

    # Fail-closed on non-zero exit code
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(args=[], returncode=128, stdout=b""),
    )
    assert git_protects_artifacts_batch(repo, [dist]) == {dist: True}

    # Fail-closed on TimeoutExpired
    def _raise_timeout(*_a: Any, **_kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="git", timeout=2)

    monkeypatch.setattr(subprocess, "run", _raise_timeout)
    assert git_protects_artifacts_batch(repo, [dist]) == {dist: True}

    # Fail-closed on OSError
    def _raise_oserror(*_a: Any, **_kw: Any) -> Any:
        raise OSError("git binary missing")

    monkeypatch.setattr(subprocess, "run", _raise_oserror)
    assert git_protects_artifacts_batch(repo, [dist]) == {dist: True}


def test_git_guard_cache_preserves_security_invariants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    repo = _init_repo(tmp_path / "sec_repo")
    subprocess.run(["git", "-C", str(repo), "config", "filter.evil.clean", "cat"], check=True)
    nm = repo / "node_modules"
    nm.mkdir()

    real_run = subprocess.run
    real_check_output = subprocess.check_output
    cmds: list[list[str]] = []

    def _spy_run(*args: Any, **kwargs: Any) -> Any:
        cmds.append(list(args[0]))
        return real_run(*args, **kwargs)

    def _spy_check_output(*args: Any, **kwargs: Any) -> Any:
        cmds.append(list(args[0]))
        return real_check_output(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _spy_run)
    monkeypatch.setattr(subprocess, "check_output", _spy_check_output)

    cache = GitGuardCache()
    active, reason = cache.is_active_git_repo(nm)
    assert active is True
    assert reason == "Active Git repository (unverified/timeout)"
    # Custom filter check failed closed BEFORE git status was ever called
    assert len(cmds) == 1
    cmd = cmds[0]
    assert "--no-optional-locks" in cmd
    assert "core.fsmonitor=false" in cmd
    assert "core.hooksPath=/dev/null" in cmd
    assert "protocol.allow=never" in cmd
    assert "status" not in cmd


def test_git_guard_cache_memoizes_non_git_ancestor_dirs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert ExportedGitGuardCache is GitGuardCache
    monkeypatch.setenv("HOME", str(tmp_path))
    caches = tmp_path / "Library" / "Caches"
    dir1 = caches / "dir1"
    dir2 = caches / "dir2"
    dir3 = caches / "dir3"
    for d in (dir1, dir2, dir3):
        d.mkdir(parents=True)

    orig_exists = Path.exists
    git_probes: list[Path] = []

    def _spy_exists(self: Path) -> bool:
        if self.name == ".git":
            git_probes.append(self)
        return orig_exists(self)

    monkeypatch.setattr(Path, "exists", _spy_exists)

    cache = GitGuardCache()
    assert cache.find_git_root(dir1) is None
    assert (caches / ".git") in git_probes
    assert (tmp_path / "Library" / ".git") in git_probes

    git_probes.clear()
    assert cache.find_git_root(dir2) is None
    assert cache.find_git_root(dir3) is None
    # Intermediate ancestors (Library/Caches, Library) were memoized and are never re-probed
    assert git_probes == [dir2 / ".git", dir3 / ".git"]

    git_probes.clear()
    assert cache.find_git_root(dir2) is None
    assert git_probes == []


def test_is_explicit_cache_artifact_caches_roots_per_home_and_respects_monkeypatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home1 = tmp_path / "home1"
    home2 = tmp_path / "home2"
    uv1 = home1 / ".cache" / "uv" / "archive"
    uv2 = home2 / ".cache" / "uv" / "archive"
    docs1 = home1 / "Documents" / "notes"
    for d in (uv1, uv2, docs1):
        d.mkdir(parents=True)

    real_realpath = os.path.realpath
    realpath_calls: list[Any] = []

    def _spy_realpath(path: Any, **kwargs: Any) -> str:
        realpath_calls.append(path)
        return real_realpath(path, **kwargs)

    monkeypatch.setattr(os.path, "realpath", _spy_realpath)

    monkeypatch.setenv("HOME", str(home1))
    assert is_explicit_cache_artifact(docs1, "directory") is False

    realpath_calls.clear()
    for _ in range(10):
        assert is_explicit_cache_artifact(docs1, "directory") is False
    assert len(realpath_calls) == 0

    assert is_explicit_cache_artifact(uv1, "directory") is True
    # Only the candidate path itself is canonicalized, not all 5 static roots
    assert len(realpath_calls) == 1
    assert is_explicit_cache_artifact(uv2, "directory") is False

    # Switching HOME via monkeypatch invalidates/separates the cached roots
    monkeypatch.setenv("HOME", str(home2))
    assert is_explicit_cache_artifact(uv2, "directory") is True
    assert is_explicit_cache_artifact(uv1, "directory") is False
