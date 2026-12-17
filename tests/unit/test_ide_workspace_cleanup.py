"""Wave 3 unit & API tests for disconnected Cursor/VS Code/Antigravity IDE workspace cleanup."""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig
from dahri_core.errors import PolicyDeniedError, ToctouAnchorDriftError, ValidationDahriError
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.ide_workspaces import (
    execute_ide_workspace_cleanup,
    plan_ide_workspace_cleanup,
)
from dahri_core.maintenance.schemas import (
    IdeWorkspacePlanRequest,
    MaintenanceExecuteRequest,
    UninstallExecuteRequest,
)
from dahri_core.maintenance.uninstall import execute_app_uninstall
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.steward.contracts import CmdResult, FakeCommandRunner


def _make_state_app(tmp_path: Path, home: Path):
    cfg = DahriConfig(data_dir=tmp_path / "app-data", w1_managed_roots=[])
    app = create_app(
        platform=InMemoryFakePlatformAdapter(),
        config=cfg,
        session_token="local",
    )
    return app


def _seed_ws(storage_root: Path, ws_id: str, target_path: Path, *, size_bytes: int = 2048, key: str = "folder") -> Path:
    ws_dir = storage_root / ws_id
    ws_dir.mkdir(parents=True, exist_ok=True)
    uri = "file://" + quote(str(target_path))
    (ws_dir / "workspace.json").write_text(json.dumps({key: uri}), encoding="utf-8")
    (ws_dir / "state.vscdb").write_bytes(b"d" * size_bytes)
    return ws_dir


def test_ide_workspace_plan_and_execute_moves_to_trash_and_protects_antigravity_agent_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path.resolve() / "home"
    monkeypatch.setenv("HOME", str(home))

    # Protected ~/.gemini/antigravity agent data must NEVER be touched
    agent_dir = home / ".gemini" / "antigravity" / "brain"
    agent_dir.mkdir(parents=True)
    (agent_dir / "notes.md").write_text("keep me", encoding="utf-8")

    # Antigravity workspaceStorage exists + Cursor workspaceStorage exists
    ag_root = home / "Library" / "Application Support" / "Antigravity" / "User" / "workspaceStorage"
    cursor_root = home / "Library" / "Application Support" / "Cursor" / "User" / "workspaceStorage"
    ag_root.mkdir(parents=True)
    cursor_root.mkdir(parents=True)

    # Top-level App Support file must remain untouched
    top_level_ag = home / "Library" / "Application Support" / "Antigravity" / "User" / "globalStorage"
    top_level_ag.mkdir(parents=True)
    (top_level_ag / "state.vscdb").write_bytes(b"global")

    missing_ag = home / "Projects" / "old-ag-repo"
    missing_cursor = home / "Projects" / "old-cursor.code-workspace"
    ws_ag = _seed_ws(ag_root, "ag-01", missing_ag, size_bytes=4096)
    ws_cursor = _seed_ws(cursor_root, "cur-01", missing_cursor, size_bytes=2048, key="workspace")

    app = _make_state_app(tmp_path, home)
    # Clean lsof/ps runner -> 0 open FDs
    app.state.dahri.handle_guard = ActiveHandleGuard(
        runner=FakeCommandRunner(default_result=CmdResult(0, "", ""))
    )

    events: list[tuple[str, str, dict]] = []
    orig_publish = app.state.dahri.broadcaster.publish

    def capture_publish(event_type: str, *, run_id: str, data=None, **kwargs):
        events.append((event_type, run_id, data or {}))
        return orig_publish(event_type, run_id=run_id, data=data, **kwargs)

    monkeypatch.setattr(app.state.dahri.broadcaster, "publish", capture_publish)

    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer local"
        plan_res = client.post("/api/v1/maintenance/ide-workspaces/plan", json={})
        assert plan_res.status_code == 200
        plan = plan_res.json()
        assert len(plan["items"]) == 2
        assert {ws["ide"] for ws in plan["workspaces"]} == {"antigravity", "cursor"}
        assert plan["approval_grant"]["domain"] == "uninstall"

        # Cross-handler guard: app_uninstall MUST reject ide_workspace_trash plan WITHOUT consuming token!
        with pytest.raises(ValidationDahriError):
            execute_app_uninstall(
                app.state.dahri,
                UninstallExecuteRequest(
                    plan_id=plan["plan_id"],
                    approval_token=plan["approval_grant"]["token"],
                    selected_item_ids=[plan["items"][0]["item_id"]],
                ),
                home_dir=home,
            )

        # Now execute via the real IDE workspace endpoint -> token is still valid!
        exec_res = client.post(
            "/api/v1/maintenance/ide-workspaces/execute",
            json={
                "plan_id": plan["plan_id"],
                "approval_token": plan["approval_grant"]["token"],
                "selected_item_ids": [it["item_id"] for it in plan["items"]],
            },
        )
        assert exec_res.status_code == 200
        executed = exec_res.json()
        assert executed["domain"] == "uninstall"
        assert executed["undoable"] is False
        expected_total = sum(it["size_bytes"] for it in plan["items"])
        assert executed["total_bytes_reclaimed"] == expected_total
        assert expected_total >= 4096 + 2048
        assert [r["outcome"] for r in executed["results"]] == ["trashed", "trashed"]

        # Verify Finder Trash calls & audit log
        trashed = [src for src, _dst in app.state.dahri.platform.trashed_paths]
        assert set(trashed) == {str(ws_ag), str(ws_cursor)}
        entries, _ = app.state.dahri.maintenance_plans.list_audit_entries(limit=10)
        assert all(e.action_id == "ide_workspace_trash" for e in entries)
        assert any(ev[0] == "ledger_committed" for ev in events)

        # Replaying consumed token fails
        replay_res = client.post(
            "/api/v1/maintenance/ide-workspaces/execute",
            json={
                "plan_id": plan["plan_id"],
                "approval_token": plan["approval_grant"]["token"],
                "selected_item_ids": [plan["items"][0]["item_id"]],
            },
        )
        assert replay_res.status_code == 403

    assert (agent_dir / "notes.md").exists()
    assert (top_level_ag / "state.vscdb").exists()


def test_ide_workspace_plan_and_execute_enforce_depth1_symlinks_and_agent_fences(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path.resolve() / "home"
    monkeypatch.setenv("HOME", str(home))
    cursor_root = home / "Library" / "Application Support" / "Cursor" / "User" / "workspaceStorage"
    cursor_root.mkdir(parents=True)
    ws_nested = cursor_root / "ws-1" / "nested"
    ws_nested.mkdir(parents=True)
    global_storage = home / "Library" / "Application Support" / "Cursor" / "User" / "globalStorage"
    global_storage.mkdir(parents=True)
    agent_dir = home / ".gemini" / "antigravity"
    agent_dir.mkdir(parents=True)

    app = _make_state_app(tmp_path, home)
    state = app.state.dahri

    for bad_path in (
        home / "Library" / "Application Support" / "Antigravity",
        cursor_root,
        global_storage,
        ws_nested,
        agent_dir,
        home / ".ssh",
    ):
        with pytest.raises(PolicyDeniedError):
            plan_ide_workspace_cleanup(
                state, IdeWorkspacePlanRequest(storage_paths=[str(bad_path)]), home_dir=home
            )


def test_ide_workspace_execute_blocks_active_lsof_unknown_lsof_and_reconnected_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path.resolve() / "home"
    monkeypatch.setenv("HOME", str(home))
    code_root = home / "Library" / "Application Support" / "Code" / "User" / "workspaceStorage"
    code_root.mkdir(parents=True)
    missing_dir = home / "Projects" / unicodedata.normalize("NFC", "사라진프로젝트")
    ws_dir = _seed_ws(code_root, "code-1", missing_dir, size_bytes=1024)

    app = _make_state_app(tmp_path, home)
    state = app.state.dahri

    # 1. Token check MUST run before lsof probe (invalid token -> PolicyDeniedError without invoking lsof!)
    lsof_called = 0

    def tracking_runner(argv, **_kw):
        nonlocal lsof_called
        lsof_called += 1
        return CmdResult(0, "", "")

    state.handle_guard = ActiveHandleGuard(runner=FakeCommandRunner(handler=tracking_runner))
    plan_for_token = plan_ide_workspace_cleanup(state, IdeWorkspacePlanRequest(), home_dir=home)
    with pytest.raises(PolicyDeniedError):
        execute_ide_workspace_cleanup(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan_for_token.plan_id,
                approval_token="wrong-token",
                selected_item_ids=[plan_for_token.items[0].item_id],
            ),
            home_dir=home,
        )
    assert lsof_called == 0

    # 2. Active open handle -> E_ACTIVE_HANDLE
    state.handle_guard = ActiveHandleGuard(
        runner=FakeCommandRunner(
            handler=lambda argv, **_kw: CmdResult(0, f"p123\nn{ws_dir}/state.vscdb\n", "")
            if "/lsof" in argv[0]
            else CmdResult(0, "code\n", "")
        )
    )
    plan_active = plan_ide_workspace_cleanup(state, IdeWorkspacePlanRequest(), home_dir=home)
    with pytest.raises(PolicyDeniedError) as active_exc:
        execute_ide_workspace_cleanup(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan_active.plan_id,
                approval_token=plan_active.approval_grant.token,
                selected_item_ids=[plan_active.items[0].item_id],
            ),
            home_dir=home,
        )
    assert active_exc.value.details.get("subcode") == "E_ACTIVE_HANDLE"

    # 3. Unknown lsof (fail-closed) -> E_ACTIVE_HANDLE
    state.handle_guard = ActiveHandleGuard(
        runner=FakeCommandRunner(default_result=CmdResult(1, "", "", timed_out=True))
    )
    plan_unk = plan_ide_workspace_cleanup(state, IdeWorkspacePlanRequest(), home_dir=home)
    with pytest.raises(PolicyDeniedError) as unk_exc:
        execute_ide_workspace_cleanup(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan_unk.plan_id,
                approval_token=plan_unk.approval_grant.token,
                selected_item_ids=[plan_unk.items[0].item_id],
            ),
            home_dir=home,
        )
    assert unk_exc.value.details.get("subcode") == "E_ACTIVE_HANDLE"

    # 4. Target folder reappears (NFD variant!) between plan & execute -> ToctouAnchorDriftError
    state.handle_guard = ActiveHandleGuard(
        runner=FakeCommandRunner(default_result=CmdResult(0, "", ""))
    )
    plan_reappear = plan_ide_workspace_cleanup(state, IdeWorkspacePlanRequest(), home_dir=home)
    (home / "Projects" / unicodedata.normalize("NFD", "사라진프로젝트")).mkdir(parents=True)
    with pytest.raises(ToctouAnchorDriftError):
        execute_ide_workspace_cleanup(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan_reappear.plan_id,
                approval_token=plan_reappear.approval_grant.token,
                selected_item_ids=[plan_reappear.items[0].item_id],
            ),
            home_dir=home,
        )
