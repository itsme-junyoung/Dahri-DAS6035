"""Compare the two public paths on the same files. Neither inspection grants write access."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from project_cache_fixtures import age_cache
from test_maintenance_clean_purge_installer import _GuardRunner, _make_state
from test_prepared_cleanup import request_for
from test_prepared_cleanup import rig as rig

from dahri_core.api.app import create_app
from dahri_core.errors import PolicyDeniedError, ToctouAnchorDriftError
from dahri_core.ledger.timeline import query_ledger_timeline
from dahri_core.maintenance.purge_scanner import execute_purge_artifacts, plan_purge_artifacts
from dahri_core.maintenance.schemas import MaintenanceExecuteRequest, PurgePlanRequest
from dahri_core.steward import cache_followup, contracts
from dahri_core.steward.personal_caches import MIB, CacheObserver
from dahri_core.steward.sampler import PathWalkResult


def inspect_both(state, root, monkeypatch, *, size=520):
    # Only the size sample is synthetic. Eligibility reads the real file tree.
    monkeypatch.setattr(contracts, "resolve_local_docker_host", lambda: None)
    monkeypatch.setattr(
        "dahri_core.steward.personal_caches.walk_path_size",
        lambda *a, **kw: PathWalkResult(bytes=size * MIB, status="complete"),
    )
    obs = CacheObserver(state.db, platform=state.platform, runner=contracts.FakeCommandRunner())
    obs.project_handles = state.handle_guard
    now = datetime.now(UTC)
    groups = obs.collect(state.config, now, refresh=True, force=True)
    suggested = [Path(i.path) for g in groups if g.topic == "build_cache" for i in g.items]
    plan = plan_purge_artifacts(state, PurgePlanRequest(roots=[str(root)]), now_epoch=now.timestamp())
    return suggested, plan


def test_same_project_requires_old_complete_evidence_before_counting_bytes(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "projects"
    state = _make_state(tmp_path, monkeypatch, w3_roots=[root])
    root.mkdir()
    (root / "package.json").write_text("{}")
    dist, swift, modules = (root / name for name in ("dist", ".build", "node_modules"))
    for folder in (dist, swift, modules):
        (folder / "nested").mkdir(parents=True)
        (folder / "nested" / "out").write_bytes(b"original")
    # Exactly the pre-fix failure. No configuration to rebuild .build or node_modules.
    for fresh in (True, False):
        if not fresh:
            age_cache(root)
        suggested, plan = inspect_both(state, root, monkeypatch)
        expected = [] if fresh else [dist]
        assert suggested == expected == [Path(i.path) for i in plan.items if i.selected_by_default]
        assert {swift, modules} <= {Path(i.path) for i in plan.protected_items}
        assert not state.ledger.get_quarantine_status().item_count
    assert not inspect_both(state, root, monkeypatch, size=260)[0]
    # Same length in-place write leaves the old directory mtime alone.
    mtime = dist.stat().st_mtime_ns
    (dist / "nested" / "out").write_bytes(b"modified")
    assert dist.stat().st_mtime_ns == mtime
    suggested, plan = inspect_both(state, root, monkeypatch)
    assert not suggested and not plan.items
    assert {dist, swift, modules} == {Path(i.path) for i in plan.protected_items}
    protected = next(i for i in plan.protected_items if Path(i.path) == dist)
    with pytest.raises(PolicyDeniedError):
        execute_purge_artifacts(state, MaintenanceExecuteRequest(
            plan_id=plan.plan_id, approval_token=plan.approval_grant.token,
            selected_item_ids=[protected.item_id],
        ))
    assert (dist / "nested" / "out").read_bytes() == b"modified"


@pytest.mark.parametrize("change", ["nested", "marker", "open", "unknown", "limit", "swift"])
def test_manual_rechecks_old_artifact_before_move(tmp_path, monkeypatch, change):
    root = tmp_path.resolve() / "projects"
    runner = _GuardRunner()
    state = _make_state(tmp_path, monkeypatch, runner=runner, w3_roots=[root])
    path = root / (".build" if change == "swift" else "node_modules")
    (path / "nested").mkdir(parents=True)
    data = path / "nested" / "out"
    data.write_bytes(b"original")
    (root / "Package.swift").touch()
    age_cache(path)
    suggested, plan = inspect_both(state, root, monkeypatch)
    assert suggested == [path] == [Path(i.path) for i in plan.items if i.selected_by_default]
    if change == "nested":
        data.write_bytes(b"modified")
    elif change == "marker":
        (root / "package-lock.json").unlink()
    elif change == "swift":
        (root / "Package.swift").unlink()
    elif change == "open":
        runner.lsof_exit, runner.lsof_stdout = 0, f"n{data}\n"
    elif change == "unknown":
        runner.lsof_exit = 2
    else:
        monkeypatch.setattr("dahri_core.maintenance.purge_scanner.PURGE_MAX_ENTRIES", 1)
    receipt = execute_purge_artifacts(state, MaintenanceExecuteRequest(
        plan_id=plan.plan_id, approval_token=plan.approval_grant.token,
        selected_item_ids=[plan.items[0].item_id],
    ))
    assert [r.outcome for r in receipt.results] == ["blocked"]
    assert not receipt.quarantine_batch_id and data.exists()
    suggested, after = inspect_both(state, root, monkeypatch)
    assert not suggested and not after.items
    if change in ("limit", "unknown"):
        assert after.scan_status == "partial"


@pytest.mark.parametrize("change", ["lockfile", "open_after_preview", "fresh_internal", "permissions"])
async def test_scheduled_approval_cannot_reuse_stale_protection(rig, change):
    request = request_for(await rig.svc.prepare_cleanup(rig.item.id))
    path = rig.paths[0]
    if change == "lockfile":
        (rig.root / "package-lock.json").unlink()
    elif change == "permissions":
        path.chmod(0o711)
    elif change == "fresh_internal":
        (path / "data").write_bytes(b"changed")
    else:
        # The earlier lsof probe is still cached. The final check must take a new snapshot.
        rig.executor._runner.register(
            ("/bin/ps", "-ax", "-o", "comm="), contracts.CmdResult(0, "node\n", "")
        )
    with pytest.raises(ToctouAnchorDriftError):
        await rig.svc.run_recipe("path_quarantine", request)
    assert not rig.ledger.get_quarantine_status().item_count
    assert all((p / "data").exists() for p in rig.paths)


@pytest.mark.parametrize("change", ["scope", "destination", "permissions", "lake_manifest"])
def test_manual_approval_never_uses_a_replaced_scope_or_destination(tmp_path, monkeypatch, change):
    root = tmp_path.resolve() / "projects"
    state = _make_state(tmp_path, monkeypatch, w3_roots=[root])
    path = root / ".lake/build"
    path.mkdir(parents=True)
    (root / "lakefile.lean").touch()
    manifest = root / "lake-manifest.json"
    manifest.write_text("{}")
    age_cache(path)
    plan = plan_purge_artifacts(state, PurgePlanRequest())
    item, = plan.items
    if change == "scope":
        state.config = state.config.model_copy(update={"w3_diagnostic_roots": []})
    elif change == "destination":
        monkeypatch.setattr(state.policy, "quarantine_volume_state", lambda *_: (False, False, None))
    elif change == "permissions":
        path.chmod(0o711)
    else:
        manifest.unlink()
    req = MaintenanceExecuteRequest(
        plan_id=plan.plan_id, approval_token=plan.approval_grant.token, selected_item_ids=[item.item_id],
    )
    if change in {"scope", "destination"}:
        with pytest.raises(PolicyDeniedError):
            execute_purge_artifacts(state, req)
    else:
        assert execute_purge_artifacts(state, req).results[0].outcome == "blocked"
    assert path.is_dir() and not state.platform.trashed_paths
    assert not state.ledger.get_quarantine_status().item_count


def test_nested_secrets_links_and_incomplete_launch_settings_are_protected(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "projects"
    state = _make_state(tmp_path, monkeypatch, w3_roots=[root])
    path = root / "dist"
    nested = path / "nested"
    nested.mkdir(parents=True)
    (root / "package.json").touch()
    source = root / "notes"
    source.touch()
    for name in (".env.local", ".ssh", "client.pem", "linked"):
        entry = nested / name
        if name == "linked":
            entry.hardlink_to(source)
        else:
            entry.touch()
        age_cache(path)
        suggested, plan = inspect_both(state, root, monkeypatch)
        assert not suggested and not plan.items and len(plan.protected_items) == 1
        entry.unlink()
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    (agents / "invalid.plist").touch()
    age_cache(path)
    suggested, plan = inspect_both(state, root, monkeypatch)
    assert not suggested and not plan.items and plan.scan_status == "partial"


def test_manual_multi_selection_probes_each_target_at_execution(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "projects"
    runner = _GuardRunner()
    state = _make_state(tmp_path, monkeypatch, runner=runner, w3_roots=[root])
    for name in ("first", "second"):
        path = root / name / "dist"
        path.mkdir(parents=True)
        (path.parent / "package.json").touch()
        age_cache(path)
    plan = plan_purge_artifacts(state, PurgePlanRequest())
    first, second = plan.items
    original = runner.run
    probes = 0

    def probe(argv, **kwargs):
        nonlocal probes
        if "lsof" in argv[0]:
            probes += 1
            runner.lsof_exit = 0
            runner.lsof_stdout = f"n{first.path if probes == 1 else second.path}/file\n"
        return original(argv)

    monkeypatch.setattr(runner, "run", probe)
    receipt = execute_purge_artifacts(state, MaintenanceExecuteRequest(
        plan_id=plan.plan_id, approval_token=plan.approval_grant.token,
        selected_item_ids=[first.item_id, second.item_id],
    ))
    assert probes == 2 and [r.outcome for r in receipt.results] == ["blocked", "blocked"]
    assert not receipt.quarantine_batch_id


def test_storage_overview_guards_scan_stage_and_approval(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "projects"
    state = _make_state(tmp_path, monkeypatch, w3_roots=[root])
    monkeypatch.setattr("dahri_core.maintenance.handle_guard.RealCommandRunner", _GuardRunner)
    path = root / "dist"
    path.mkdir(parents=True)
    (root / "package.json").touch()
    inner = path / "bundle"
    inner.write_bytes(b"initial")
    state.platform.seed_file(path, is_directory=True)
    app = create_app(
        config=state.config, db=state.db, platform=state.platform,
        session_token="test", enable_steward=False,
    )
    with TestClient(app, headers={"Authorization": "Bearer test"}) as client:
        def preview():
            return client.post("/api/v1/storage/quarantine-plan", json={"paths": [str(path)]})

        def scan():
            data = client.post("/api/v1/storage/xray/refresh").raise_for_status().json()
            return next(c for c in data["xray"]["candidates"] if c["path"] == str(path))

        assert scan()["excluded"] and preview().status_code == 403
        age_cache(path)
        assert not scan()["excluded"]
        plan = preview().raise_for_status().json()
        assert plan["plan"]["project_cache_proofs"]
        # A nested update can leave the root directory's anchor unchanged.
        inner.write_bytes(b"changed")
        result = client.post(f"/api/v1/inbox/{plan['plan_id']}/decide", json={
            "decision": "approve", "second_factor_checked": True, "reviewed_path_hash": plan["path_hash"],
        })
        assert result.status_code in (403, 409) and inner.read_bytes() == b"changed"
        assert not state.ledger.get_quarantine_status().item_count


def manual_pair(tmp_path, monkeypatch, *, runner=None):
    root = tmp_path.resolve() / "projects"
    state = _make_state(tmp_path, monkeypatch, w3_roots=[root], runner=runner)
    for name in ("first", "second"):
        path = root / name / "dist"
        path.mkdir(parents=True)
        (path.parent / "package.json").touch()
        (path / "bundle").write_bytes(b"original" * 1024)
        age_cache(path)
    plan = plan_purge_artifacts(state, PurgePlanRequest())
    assert len(plan.items) == 2
    request = MaintenanceExecuteRequest(
        plan_id=plan.plan_id, approval_token=plan.approval_grant.token,
        selected_item_ids=[item.item_id for item in plan.items],
    )
    return state, plan.items, request


@pytest.mark.parametrize("change", ["replace", "nested"])
def test_manual_rejects_drift_while_checking_second_target(tmp_path, monkeypatch, change):
    runner = _GuardRunner()
    state, items, request = manual_pair(tmp_path, monkeypatch, runner=runner)
    first = Path(items[0].path)
    original = runner.run
    probes = 0

    def probe(argv, **kwargs):
        nonlocal probes
        if "lsof" in argv[0]:
            probes += 1
            if probes == 2:
                if change == "replace":
                    first.rename(first.with_name("saved"))
                    first.mkdir()
                (first / "bundle").write_bytes(b"modified" * 1024)
                age_cache(first / "bundle")
        return original(argv)

    monkeypatch.setattr(runner, "run", probe)
    with pytest.raises(ToctouAnchorDriftError):
        execute_purge_artifacts(state, request)
    assert (first / "bundle").read_bytes() == b"modified" * 1024
    assert not state.ledger.get_quarantine_status().item_count and not state.platform.trashed_paths


def test_manual_one_stale_target_stops_the_whole_selection(tmp_path, monkeypatch):
    state, items, request = manual_pair(tmp_path, monkeypatch)
    second = Path(items[1].path)
    stamp = second.stat().st_mtime_ns
    (second / "bundle").write_bytes(b"modified" * 1024)
    assert second.stat().st_mtime_ns == stamp

    receipt = execute_purge_artifacts(state, request)

    assert not receipt.quarantine_batch_id and not receipt.undoable
    assert not state.ledger.get_quarantine_status().item_count and not state.platform.trashed_paths
    assert {r.item_id: r.outcome for r in receipt.results} == {
        items[0].item_id: "blocked", items[1].item_id: "blocked",
    }


@pytest.mark.parametrize("partial", [False, True])
def test_manual_failed_batch_does_not_offer_restore(tmp_path, monkeypatch, partial):
    state, items, request = manual_pair(tmp_path, monkeypatch)
    apply = state.platform.apply_file_op

    def fail_move(op, *, expected_anchor):
        if partial and expected_anchor.path == items[0].path:
            return apply(op, expected_anchor=expected_anchor)
        raise OSError("move refused")

    monkeypatch.setattr(state.platform, "apply_file_op", fail_move)
    receipt = execute_purge_artifacts(state, request)
    assert [r.outcome for r in receipt.results] == [
        "quarantined" if partial else "failed", "failed",
    ]
    assert not receipt.undoable
    assert receipt.total_bytes_moved == (items[0].size_bytes if partial else 0)
    assert receipt.total_bytes_reclaimed == 0
    assert "되돌릴 수" not in receipt.restore_guidance_ko


def test_manual_move_preserves_size_without_claiming_reclaimed_space(tmp_path, monkeypatch):
    state, items, request = manual_pair(tmp_path, monkeypatch)
    selected, other = items
    request = request.model_copy(update={"selected_item_ids": [selected.item_id]})
    receipt = execute_purge_artifacts(state, request)

    result, = receipt.results
    assert result.item_id == selected.item_id and result.outcome == "quarantined"
    assert receipt.undoable and state.ledger.get_quarantine_status().item_count == 1
    assert (Path(other.path) / "bundle").read_bytes() == b"original" * 1024
    assert receipt.total_bytes_reclaimed == result.bytes_reclaimed == 0
    assert receipt.total_bytes_moved == result.bytes_moved == selected.size_bytes > 0

    audit, = state.maintenance_plans.list_audit_entries()[0]
    record, = query_ledger_timeline(state.db).items
    assert audit.bytes_reclaimed == record.bytes_reclaimed == 0
    assert audit.bytes_moved == record.bytes_moved == selected.size_bytes

    now = datetime.now(UTC)
    assert cache_followup.record_maintenance_churn_if_regrown(
        state.db, selected.path, selected.size_bytes, now,
    )
    key = cache_followup.normalize_cache_path(selected.path)
    assert cache_followup.churn_scores_by_path(state.db, now)[key] > 0


def test_legacy_manual_audit_preserves_moved_size_and_regrowth(tmp_path, monkeypatch):
    state, items, request = manual_pair(tmp_path, monkeypatch)
    item = items[0]
    state.maintenance_plans.record_audit_entry(
        plan_id=request.plan_id, domain="purge", action_id=item.item_id,
        target_path=item.path, outcome="trashed", bytes_reclaimed=item.size_bytes,
    )
    audit, = state.maintenance_plans.list_audit_entries()[0]
    record, = query_ledger_timeline(state.db).items
    assert audit.bytes_reclaimed == record.bytes_reclaimed == 0
    assert audit.bytes_moved == record.bytes_moved == item.size_bytes > 0
    assert cache_followup.record_maintenance_churn_if_regrown(
        state.db, item.path, item.size_bytes, datetime.now(UTC),
    )


@pytest.mark.parametrize("name", ["pyproject.toml", "draft/기말보고서.docx", "draft/과제.pages"])
def test_authored_files_are_protected_with_a_reason_not_an_inspection_error(tmp_path, monkeypatch, name):
    root = tmp_path.resolve() / "sample"
    state = _make_state(tmp_path, monkeypatch, w3_roots=[root])
    cache = root / "dist"
    document = cache / name
    document.parent.mkdir(parents=True)
    (root / "package.json").write_text("{}")
    document.write_text("사용자가 작성한 자료")
    age_cache(cache)
    scheduled, plan = inspect_both(state, root, monkeypatch)
    assert not scheduled and not plan.items
    protected, = plan.protected_items
    assert "직접 작성" in protected.protected_reason
    assert not state.ledger.get_quarantine_status().item_count
