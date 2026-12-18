"""Only the selected event can request linked Git status in an isolated home."""

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig
from dahri_core.maintenance import installer_scanner
from dahri_core.maintenance.schemas import InstallerPlanRequest
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.steward import developer_activity as activity
from dahri_core.steward.contracts import FakeClock, RawSample, to_utc_iso

API = "/api/v1/steward/storage-proposals"
MIB = 2**20
NOW = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=1)


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(root))
    for key in (
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "XDG_DATA_HOME",
        "GEMINI_CLI_HOME",
        "PAPERCLIP_HOME",
        "T3CODE_HOME",
        "HERMES_HOME",
    ):
        monkeypatch.delenv(key, raising=False)
    return root


def _app(home, **config):
    app = create_app(
        platform=InMemoryFakePlatformAdapter(),
        config=DahriConfig(data_dir=home / "state", w1_managed_roots=[], **config),
        session_token="local",
    )
    app.state.dahri.steward_service.clock = FakeClock(NOW)
    return app


def _sample(state, path, *sizes):
    service = state.steward_service
    subject = next(s for s in service.list_subject_defs(refresh=True) if s.path == path)
    service.store.record_samples(
        [
            RawSample(
                f"{subject.subject_id}-{hours}",
                subject.subject_id,
                to_utc_iso(NOW - timedelta(hours=hours)),
                size * MIB,
                status,
                method,
                growth_scope=subject.growth_scope,
            )
            for hours, size, status, method in sizes
        ]
    )


def _git(repo, *args, stamp="2025-01-01T00:00:00Z"):
    subprocess.run(
        [
            "/usr/bin/git",
            "-C",
            repo,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            *args,
        ],
        check=True,
        capture_output=True,
        env={
            "PATH": "/usr/bin:/bin",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_AUTHOR_DATE": stamp,
            "GIT_COMMITTER_DATE": stamp,
        },
    )


@pytest.mark.parametrize("tool", [".codex", ".claude"])
def test_explicit_review_scopes_git_to_verified_registrations(home: Path, monkeypatch, tool):
    repo = home / "private-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "commit", "--allow-empty", "-m", "initial")
    root = home / tool / "worktrees"
    for name in (
        "private-clean",
        "private-dirty",
        "private-locked",
        "private-busy",
        "private-new",
        "private-mismatch",
        "private-unknown",
        "private-protected",
        "private-link",
    ):
        _git(repo, "worktree", "add", "-b", name, root / name)
    _git(repo, "worktree", "add", "-b", "unrelated", home / "unrelated")
    _git(repo, "commit", "--allow-empty", "-m", "fresh", stamp=NOW.isoformat())
    _git(repo, "worktree", "add", "-b", "private-recent", root / "private-recent")
    (root / "private-unknown/.gitmodules").touch()
    link = root / "private-link"
    link.rename(home / "outside")
    link.symlink_to(home / "outside")
    index = repo / ".git/worktrees/private-protected/index"
    index.rename(home / "index")
    index.symlink_to(home / "index")
    _git(repo, "worktree", "lock", root / "private-locked")
    _git(root / "private-new", "commit", "--allow-empty", "-m", "new")
    (root / "private-dirty" / "private-file").touch()
    (repo / ".git/worktrees/private-busy/index.lock").touch()
    (root / "private-mismatch/.git").write_text(f"gitdir: {repo}/.git\n")
    other = home / "other"
    other.mkdir()
    _git(other, "init", "-b", "main")
    _git(other, "commit", "--allow-empty", "-m", "different primary")
    _git(other, "worktree", "add", "-b", "outside", root / "outside")
    app = _app(home, git_observation_roots=[repo, repo], w3_diagnostic_roots=[other])
    state = app.state.dahri
    _sample(state, root, (96, 2048, "complete", "path_walk"), (2, 2560, "complete", "path_walk"))
    git = Mock(wraps=activity._git)
    monkeypatch.setattr(activity, "_git", git)
    with TestClient(app) as client:
        assert client.get(API).status_code == 401
        client.headers["Authorization"] = "Bearer local"
        (item,) = client.get(API).json()["items"]
        assert item["kind"] == item["destination"] == "worktrees"
        assert "private" not in str(item) and "512.0 MiB" in item["summary"]
        assert client.get(f"{API}/stale/worktrees").status_code == 404
        git.assert_not_called()
        review = f"{API}/{item['id']}/worktrees"
        result = client.get(review).json()
        assert result["partial"] and "private" not in str(result)
        assert {k: v for k, v in result["counts"].items() if v} == {
            "busy": 1,
            "dirty": 1,
            "locked": 1,
            "review": 1,
            "unmerged": 1,
            "unknown": 1,
            "recent": 1,
            "protected": 1,
        }
        assert all(
            call.args[0]
            in {
                repo,
                root / "private-dirty",
                root / "private-clean",
                root / "private-new",
                root / "private-recent",
            }
            for call in git.call_args_list
        )
        git.side_effect = TimeoutError
        assert client.get(review).json()["partial"]
        git.reset_mock()
        state.apply_config(
            state.config.model_copy(
                update={"git_observation_roots": [], "w3_diagnostic_roots": [repo]}
            )
        )
        assert client.get(review).json()["counts"] is None
        git.assert_not_called()
        root.rename(home / "disconnected")
        assert client.get(review).status_code == 404


def test_current_measurements_dates_and_distinct_events(home):
    project = home / "project"
    project.mkdir()
    marker = project / "pyproject.toml"
    marker.touch()
    old = (NOW - timedelta(days=45)).timestamp()
    for p in (marker, project):
        os.utime(p, (old, old))
    models = home / ".ollama/models"
    models.mkdir(parents=True)
    cache = home / ".npm/_cacache"
    cache.mkdir(parents=True)
    workspace = home / "Library/Application Support/Code/User/workspaceStorage/private-id"
    workspace.mkdir(parents=True)
    missing = home / "private-source"
    (workspace / "workspace.json").write_text(json.dumps({"folder": missing.as_uri()}))
    os.utime(workspace, (old, old))
    app = _app(home, w3_diagnostic_roots=[project])
    state = app.state.dahri
    _sample(state, cache, (110, 10, "complete", "path_walk"), (5, 522, "complete", "path_walk"))
    _sample(state, models, (2, 1024, "complete", "path_walk"))
    _sample(state, project, (2, 512, "complete", "path_walk"))
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer local"

        def items():
            return {i["kind"]: i for i in client.get(API).json()["items"]}

        first = items()
        assert set(first) == {"project", "growth", "large", "environment"}
        assert "private" not in str(first) and "45일" in str(first["project"])
        assert first["large"]["destination"] == "usage"
        assert (
            first["project"]["destination"] == first["environment"]["destination"] == "diagnostics"
        )
        _sample(state, cache, (4, 600, "complete", "path_walk"))
        assert first["growth"]["id"] == items()["growth"]["id"]
        _sample(state, cache, (3, 10, "complete", "path_walk"), (2, 600, "complete", "path_walk"))
        assert first["growth"]["id"] != items()["growth"]["id"]
        _sample(state, models, (1, 99, "partial", "path_walk"), (0, 999, "complete", "synthetic"))
        missing.mkdir()
        state.apply_config(state.config.model_copy(update={"w3_diagnostic_roots": []}))
        assert set(items()) == {"growth"}


def test_large_installer_requires_current_complete_plan(home, monkeypatch):
    project = home / "project"
    project.mkdir()
    pkg = project / "installer.pkg"
    pkg.write_bytes(b"xar!")
    monkeypatch.setattr(installer_scanner, "_allocated_size_bytes", lambda st: 600 * MIB)
    state = _app(home, w3_diagnostic_roots=[project]).state.dahri
    from dahri_core.steward.storage_proposals import storage_proposals

    plan = installer_scanner.plan_installer_cleanup(state, InstallerPlanRequest())
    assert plan.scan_status == "complete" and len(plan.items) == 1
    (item,) = storage_proposals(state).items
    assert item.kind == "large" and item.destination == "installers"
    pkg.write_bytes(b"xar!changed")
    assert not storage_proposals(state).items


def test_new_model_threshold_crossing_after_deferral(home):
    from dahri_core.steward.storage_proposals import storage_proposals

    models = home / ".ollama/models"
    models.mkdir(parents=True)
    state = _app(home).state.dahri

    def large_id(hours, size):
        _sample(state, models, (hours, size, "complete", "path_walk"))
        return next((i.id for i in storage_proposals(state).items if i.kind == "large"), None)

    first = large_id(4, 600)
    assert first and large_id(3, 605) == first
    assert large_id(2, 400) is None
    second = large_id(1, 600)
    assert second and second != first and large_id(0, 610) == second
