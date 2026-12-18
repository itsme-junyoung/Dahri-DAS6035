"""Focused checks for real sample pairs and on-demand read-only Git activity."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from subprocess import run
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from dahri_core.api import routes_developer_activity
from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.steward import developer_activity as activity
from dahri_core.steward.contracts import RawSample, WatchSubjectDef, to_utc_iso
from dahri_core.steward.store import SqliteStewardStore

NOW = datetime(2026, 12, 12, tzinfo=UTC)


def test_real_tool_pairs_use_nearest_complete_and_positive_growth(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.apply_migrations()
    store = SqliteStewardStore(db)
    subjects = [
        WatchSubjectDef("path:" + tool, tool, "path", None, None, (), 60)
        for tool in ("agent_a", "agent_b", "agent_c", "agent_d", "agent_e", "user_folder")
    ]

    def sample(index, hours, size, status="complete", method="path_walk"):
        return RawSample(
            f"{index}-{hours}",
            subjects[index].subject_id,
            to_utc_iso(NOW - timedelta(hours=hours)),
            size,
            status,
            method,
        )

    store.record_samples(
        [
            sample(0, 1, 130),
            sample(0, 168, 100),
            sample(0, 171, 20),
            sample(0, 0, 999, "partial"),
            sample(0, 169, 0, method="synthetic"),
            sample(1, 2, 10),
            sample(1, 172, 0),
            sample(2, 0, 0),
            sample(2, 168, 50),
            sample(3, 3, 20),
            sample(3, 171, 1),
            sample(4, 0, 50),
            sample(4, 165, 1),
        ]
    )
    tools = activity.compare_tools(store, subjects, NOW)
    assert [t.delta_bytes for t in tools] == [30, 10, -50, None, None]
    assert [t.growth_share for t in tools] == [0.75, 0.25, 0, None, None]
    assert tools[3].current_bytes is None
    assert tools[4].current_bytes == 50
    assert activity.compare_tools(store, [subjects[2]], NOW)[0].growth_share is None


def test_linked_worktrees_are_read_only_and_scoped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path.resolve() / "projects"
    repo = root / "repo"
    repo.mkdir(parents=True)
    cfg = DahriConfig(data_dir=tmp_path / "state", w3_diagnostic_roots=[root])
    policy = PolicyBroker(Mock(), cfg)
    env = {
        "PATH": "/usr/bin:/bin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    }

    def git(path, *args):
        run(
            [
                "/usr/bin/git",
                "-C",
                path,
                "-c",
                "user.name=Tester",
                "-c",
                "user.email=test@example.test",
                *args,
            ],
            env=env,
            check=True,
            capture_output=True,
        )

    git(repo, "init", "-b", "main")
    git(repo, "commit", "--allow-empty", "-m", "initial")
    protected = root / ".codex" / "worktrees" / "secret"
    for path in (root / "clean", root / "dirty", root / "branch", root / "locked", protected):
        git(repo, "worktree", "add", "-b", path.name, path)
    git(repo, "worktree", "lock", root / "locked")
    git(root / "branch", "commit", "--allow-empty", "-m", "other")
    (root / "dirty" / "private-name").touch()
    index = repo / ".git" / "worktrees" / "clean" / "index"
    before = index.stat().st_mtime_ns
    original = activity._git

    def checked(path, *args, **kwargs):
        assert path not in (root / "locked", protected)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(activity, "_git", checked)
    rows, notice = activity.inspect_worktrees(policy, NOW)
    assert not notice
    assert {r.status for r in rows} == {
        "primary",
        "review",
        "dirty",
        "unmerged",
        "locked",
        "protected",
    }
    assert all(r.base == "main" for r in rows)
    assert "private-name" not in repr(rows) and "secret" not in repr(rows)
    assert index.stat().st_mtime_ns == before
    git_only = DahriConfig(data_dir=tmp_path / "state", git_observation_roots=[repo])
    scoped, _ = activity.inspect_worktrees(PolicyBroker(Mock(), git_only), NOW)
    assert scoped[0].status == "primary" and scoped[0].project == repo.name
    assert len(scoped) == 6 and all(r.status in {"locked", "protected"} for r in scoped[1:])
    monkeypatch.setattr(activity, "MAX_WORKTREES", 2)
    limited, reason = activity.inspect_worktrees(policy, NOW)
    assert limited == [] and reason


def test_git_requires_auth_and_explicit_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path.resolve()))
    app = create_app(
        platform=InMemoryFakePlatformAdapter(),
        config=DahriConfig(data_dir=tmp_path, w1_managed_roots=[]), session_token="local"
    )
    inspect = Mock(return_value=([], None))
    monkeypatch.setattr(routes_developer_activity, "inspect_worktrees", inspect)
    monkeypatch.setattr(app.state.dahri.steward_service, "list_subject_defs", lambda: [])
    endpoint = "/api/v1/steward/developer-activity"
    with TestClient(app) as client:
        assert client.get(endpoint + "?include_git=true").status_code == 401
        client.headers["Authorization"] = "Bearer local"
        assert client.get(endpoint).json()["worktrees"] is None
        inspect.assert_not_called()
        assert client.get(endpoint + "?include_git=true").json()["worktrees"] == []
        inspect.assert_called_once()


def test_disconnected_ide_workspaces_guards_and_unicode_normalization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import unicodedata
    from urllib.parse import quote

    home = tmp_path.resolve()
    cursor_ws = home / "Library" / "Application Support" / "Cursor" / "User" / "workspaceStorage"
    code_ws = home / "Library" / "Application Support" / "Code" / "User" / "workspaceStorage"
    cursor_ws.mkdir(parents=True)
    code_ws.mkdir(parents=True)

    # 1. Connected project with Korean Unicode (URI in NFC, disk dir checked via NFC/NFD normalization)
    connected_nfc = home / "Projects" / unicodedata.normalize("NFC", "한글프로젝트")
    connected_nfc.mkdir(parents=True)
    ws_connected = cursor_ws / "ws-connected"
    ws_connected.mkdir()
    (ws_connected / "workspace.json").write_text(
        json.dumps({"folder": "file://" + quote(unicodedata.normalize("NFD", str(connected_nfc)))}),
        encoding="utf-8",
    )

    # 2. Disconnected Cursor folder (percent-encoded space + missing target)
    missing_cursor = home / "Projects" / "Deleted App Project"
    ws_disc_cursor = cursor_ws / "ws-disc-cursor"
    ws_disc_cursor.mkdir()
    (ws_disc_cursor / "workspace.json").write_text(
        json.dumps({"folder": "file://" + quote(str(missing_cursor))}),
        encoding="utf-8",
    )
    (ws_disc_cursor / "state.vscdb").write_bytes(b"x" * 2048)

    # 3. Disconnected VS Code `.code-workspace` file with Korean name
    missing_code = home / "Projects" / unicodedata.normalize("NFD", "오래된작업") / "old.code-workspace"
    ws_disc_code = code_ws / "ws-disc-code"
    ws_disc_code.mkdir()
    (ws_disc_code / "workspace.json").write_text(
        json.dumps({"workspace": "file://" + quote(str(missing_code))}),
        encoding="utf-8",
    )
    (ws_disc_code / "state.vscdb").write_bytes(b"y" * 1024)

    # 4. Ignored: vscode-remote:// URI
    ws_remote = cursor_ws / "ws-remote"
    ws_remote.mkdir()
    (ws_remote / "workspace.json").write_text(
        json.dumps({"folder": "vscode-remote://ssh-remote+dev/home/user/repo"}),
        encoding="utf-8",
    )

    # 5. Ignored: unmounted /Volumes/* path
    ws_volume = cursor_ws / "ws-unmounted-vol"
    ws_volume.mkdir()
    (ws_volume / "workspace.json").write_text(
        json.dumps({"folder": "file:///Volumes/MyExternalSSD/archived-repo"}),
        encoding="utf-8",
    )

    # 6. Rejected: symlink workspace.json (O_NOFOLLOW) and >64 KiB workspace.json
    ws_sym = cursor_ws / "ws-symlink"
    ws_sym.mkdir()
    real_json = tmp_path / "external.json"
    real_json.write_text(json.dumps({"folder": "file:///nonexistent/sym"}), encoding="utf-8")
    (ws_sym / "workspace.json").symlink_to(real_json)

    ws_oversized = cursor_ws / "ws-oversized"
    ws_oversized.mkdir()
    (ws_oversized / "workspace.json").write_text(
        json.dumps({"folder": "file:///nonexistent/big", "pad": "a" * (65 * 1024)}),
        encoding="utf-8",
    )

    # 7. Rejected: non-regular directory named workspace.json (S_ISREG)
    ws_dirjson = cursor_ws / "ws-dirjson"
    ws_dirjson.mkdir()
    (ws_dirjson / "workspace.json").mkdir()

    # 8. Rejected: SF_DATALESS workspace.json
    ws_dataless = cursor_ws / "ws-dataless"
    ws_dataless.mkdir()
    (ws_dataless / "workspace.json").write_text(
        json.dumps({"folder": "file:///nonexistent/dataless"}),
        encoding="utf-8",
    )
    orig_lstat = activity.os.lstat

    def _fake_lstat(path_str: str | Path):
        st = orig_lstat(path_str)
        if str(path_str).endswith("/ws-dataless/workspace.json"):
            class _FakeDatalessStat:
                st_mode = st.st_mode
                st_size = st.st_size
                st_mtime = st.st_mtime
                st_flags = activity.SF_DATALESS

            return _FakeDatalessStat()
        return st

    monkeypatch.setattr(activity.os, "lstat", _fake_lstat)

    found, notice = activity.inspect_disconnected_ide_workspaces(home_dir=home)
    assert notice is None
    assert [(item.ide, item.workspace_id) for item in found] == [
        ("cursor", "ws-disc-cursor"),
        ("vscode", "ws-disc-code"),
    ]
    assert found[0].workspace_name == "Deleted App Project"
    assert found[0].storage_bytes >= 2048
    assert found[1].target_path == unicodedata.normalize("NFC", str(missing_code))

    # Also verify /api/v1/steward/developer-activity surfaces disconnected_workspaces
    monkeypatch.setenv("HOME", str(home))
    app = create_app(
        platform=InMemoryFakePlatformAdapter(),
        config=DahriConfig(data_dir=tmp_path / "app-data", w1_managed_roots=[]),
        session_token="local",
    )
    monkeypatch.setattr(app.state.dahri.steward_service, "list_subject_defs", lambda: [])
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer local"
        res = client.get("/api/v1/steward/developer-activity")
        assert res.status_code == 200
        body = res.json()
        assert len(body["disconnected_workspaces"]) == 2
        assert body["disconnected_workspaces"][0]["ide"] == "cursor"


def test_disconnected_ide_workspaces_antigravity_conditional_and_ancestor_symlinks(
    tmp_path: Path,
) -> None:
    import json
    from urllib.parse import quote

    home = tmp_path.resolve()
    # When Antigravity User/workspaceStorage does not exist, scan completes quietly with no error
    cursor_ws = home / "Library" / "Application Support" / "Cursor" / "User" / "workspaceStorage"
    cursor_ws.mkdir(parents=True)
    ws_cursor = cursor_ws / "cur-1"
    ws_cursor.mkdir()
    (ws_cursor / "workspace.json").write_text(
        json.dumps({"folder": "file://" + quote(str(home / "missing-cur"))}),
        encoding="utf-8",
    )
    found, notice = activity.inspect_disconnected_ide_workspaces(home_dir=home)
    assert notice is None
    assert [(w.ide, w.workspace_id) for w in found] == [("cursor", "cur-1")]

    # When Antigravity workspaceStorage exists, it is scanned cleanly
    ag_ws = home / "Library" / "Application Support" / "Antigravity" / "User" / "workspaceStorage"
    ag_ws.mkdir(parents=True)
    ws_ag = ag_ws / "ag-1"
    ws_ag.mkdir()
    (ws_ag / "workspace.json").write_text(
        json.dumps({"folder": "file://" + quote(str(home / "missing-ag"))}),
        encoding="utf-8",
    )
    (ws_ag / "state.vscdb").write_bytes(b"z" * 4096)
    found2, notice2 = activity.inspect_disconnected_ide_workspaces(home_dir=home)
    assert notice2 is None
    assert {w.ide for w in found2} == {"antigravity", "cursor"}

    # Intermediate ancestor symlink on `User` must reject the IDE root
    outside = tmp_path / "outside-user"
    (outside / "workspaceStorage" / "evil").mkdir(parents=True)
    (outside / "workspaceStorage" / "evil" / "workspace.json").write_text(
        json.dumps({"folder": "file:///nonexistent/evil"}),
        encoding="utf-8",
    )
    code_app = home / "Library" / "Application Support" / "Code"
    code_app.mkdir(parents=True)
    (code_app / "User").symlink_to(outside)

    found3, _ = activity.inspect_disconnected_ide_workspaces(home_dir=home)
    assert all(w.ide != "vscode" for w in found3)
