"""Evidence and approval boundaries for the three storage suggestions."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from project_cache_fixtures import age_cache

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import ToctouAnchorDriftError, ValidationDahriError
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.policy.broker import PolicyBroker, scoped_cache_filters
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import CleanupRecipePreviewRequest, CleanupRecipeRunRequest
from dahri_core.steward import contracts
from dahri_core.steward.budget import StewardInsightEvaluator
from dahri_core.steward.contracts import CmdResult, FakeClock, FakeCommandRunner
from dahri_core.steward.personal import PersonalObservations
from dahri_core.steward.personal_caches import MIB, CacheObserver
from dahri_core.steward.recipes import RecipeExecutor
from dahri_core.steward.sampler import PathWalkResult
from dahri_core.steward.service import StewardService
from dahri_core.steward.store import SqliteStewardStore

NOW = datetime(2026, 12, 11, 12, tzinfo=UTC)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    home = tmp_path.resolve() / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    root = home / "projects"
    root.mkdir()
    cfg = DahriConfig(data_dir=home / ".dahri", w3_diagnostic_roots=[root])
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    # The verified endpoint is injected; no test interacts with the user's engine.
    monkeypatch.setattr(contracts, "resolve_local_docker_host", lambda: "unix:///fixture.sock")
    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda name: Path("/verified/docker"))
    return cfg, root, db, platform


def test_clean_needs_two_complete_scoped_samples_and_revalidates_detail(setup, monkeypatch):
    cfg, root, db, platform = setup
    runner = FakeCommandRunner(default_result=CmdResult(1, "", "engine stopped"))
    obs = CacheObserver(db, runner=runner, platform=platform)
    existing = root / "existing_cache"
    appeared = root / "appeared_cache"
    existing.mkdir(parents=True)
    walk_sizes: dict[Path, PathWalkResult] = {
        existing: PathWalkResult(bytes=400 * MIB, status="complete"),
    }
    walk_calls: list[Path] = []

    def fake_walk(path: Path, **kwargs):
        walk_calls.append(path)
        return walk_sizes[path]

    monkeypatch.setattr("dahri_core.steward.personal_caches.walk_path_size", fake_walk)

    assert not obs.collect(cfg, NOW, refresh=True)
    counts = (len(walk_calls), len(runner.calls))
    assert not obs.collect(cfg, NOW + timedelta(minutes=5), refresh=True)
    assert (len(walk_calls), len(runner.calls)) == counts

    # An unmeasured/partial candidate must never become a zero-byte baseline for a new-item comparison.
    appeared.mkdir(parents=True)
    walk_sizes[appeared] = PathWalkResult(bytes=300 * MIB, status="partial")
    assert not obs.collect(cfg, NOW + timedelta(hours=6), refresh=True)

    walk_sizes[existing] = PathWalkResult(bytes=700 * MIB, status="complete")
    walk_sizes[appeared] = PathWalkResult(bytes=300 * MIB, status="complete")
    (appeared / "nested_cache").mkdir()
    stamp = NOW + timedelta(hours=12)
    group, = obs.collect(cfg, stamp, refresh=True)
    assert (group.topic, group.recipe_id) == ("mole_growth", "path_quarantine")
    assert (group.baseline_bytes, group.current_bytes) == (400 * MIB, 1000 * MIB)
    assert len(group.items) == 2 and "새로 발견" in group.items[1].evidence_ko
    assert all(p in (existing, appeared) for p in walk_calls)
    assert all(str(root) not in item.key for item in group.items)

    before = (len(walk_calls), len(runner.calls))
    restart = CacheObserver(db, runner=runner, platform=platform)
    assert restart.collect(cfg, stamp, refresh=False) == [group]
    appeared.rename(appeared.with_name("old-cache"))
    appeared.mkdir()
    restored, = restart.collect(cfg, stamp, refresh=False)
    assert [r.path for r in restored.items] == [str(existing)]
    assert not restart.collect(cfg.model_copy(update={"w3_diagnostic_roots": []}), stamp, refresh=False)
    assert before == (len(walk_calls), len(runner.calls))
    assert not restart.collect(cfg, stamp + timedelta(days=2), refresh=False)


def test_build_threshold_requires_complete_reproducible_disjoint_targets(setup, monkeypatch):
    cfg, root, db, platform = setup
    nested = root / "pkg" / "node_modules"
    nested.mkdir(parents=True)
    (nested / ".next").mkdir()
    age_cache(nested, NOW)
    (root / "photos").mkdir()
    (root / "README.txt").touch()
    calls = []

    def size(path, **kwargs):
        calls.append(path)
        return PathWalkResult(bytes=513 * MIB, status="complete")

    monkeypatch.setattr("dahri_core.steward.personal_caches.walk_path_size", size)
    obs = CacheObserver(db, runner=FakeCommandRunner(), platform=platform)
    group, = obs.collect(cfg, NOW, refresh=True)
    assert [r.path for r in group.items] == [str(nested)]
    assert group.topic == "build_cache" and group.current_bytes == 513 * MIB and set(calls) == {nested}
    monkeypatch.setattr("dahri_core.steward.personal_caches.walk_path_size",
                        lambda *a, **kw: PathWalkResult(bytes=600 * MIB, status="partial"))
    assert not obs.collect(cfg, NOW + timedelta(hours=1), refresh=True)


def _row(cache_id, size, days, **overrides):
    return {"ID": cache_id, "Size": size, "LastUsedAt": (NOW - timedelta(days=days)).isoformat(),
            "InUse": False, "Shared": False, "Type": "regular", **overrides}


async def test_buildkit_uses_exact_dates_and_runs_only_confirmed_still_private_ids(setup):
    cfg, _, db, platform = setup
    rows = [_row("oldABC", 300 * MIB, 40), _row("oldDEF", 2 * MIB, 31),
            _row("recent", 300 * MIB, 1), _row("unknown", MIB, 40, LastUsedAt=None),
            _row("shared", 999 * MIB, 40, Shared=True), _row("used", 999 * MIB, 40, InUse=True)]
    executed = []

    def docker(argv, env, timeout, cap):
        assert env["DOCKER_HOST"] == "unix:///fixture.sock" and "DOCKER_CONTEXT" not in env
        if argv[0] == "/usr/bin/curl":
            return CmdResult(0, json.dumps({"BuildCache": rows}), "")
        if "du" in argv:
            ids = next(a for a in argv if a.startswith("id~="))[6:-2].split("|")
            return CmdResult(0, "\n".join(ids), "")
        assert "prune" in argv
        executed.append(argv)
        return CmdResult(0, "Total: 512kB\n", "")

    runner = FakeCommandRunner(handler=docker)
    obs = CacheObserver(db, runner=runner, platform=platform)
    groups = {g.topic: g for g in obs.collect(cfg, NOW, refresh=True)}
    build = groups["build_cache"]
    assert build.current_bytes == 603 * MIB and build.recipe_id == "docker_builder_prune_selected"
    stale = groups["cache_inactive"]
    assert [item.cache_id for item in stale.items] == ["oldABC", "oldDEF"]
    assert stale.days == 30 and stale.recipe_id == "docker_builder_prune_stale"
    policy = PolicyBroker(platform, cfg)
    executor = RecipeExecutor(store=SqliteStewardStore(db), policy=policy, platform=platform,
                              runner=runner, clock=FakeClock(NOW),
                              ledger=TransactionalLedger(config=cfg, db=db, policy=policy, platform=platform))
    preview = await executor.preview(stale.recipe_id, CleanupRecipePreviewRequest(cache_ids=["oldABC"]))
    assert preview.available and preview.estimated_reclaim_bytes == 300 * MIB
    assert preview.command_preview == ["/verified/docker", "buildx", "prune", "--builder", "default",
                                       "--force", "--filter", "id~=^(oldABC)$", "--filter", "until=720h",
                                       "--filter", 'private=""']
    req = CleanupRecipeRunRequest(cache_ids=["oldABC"], preview_hash=preview.preview_hash, nonce=preview.nonce)
    with pytest.raises(ToctouAnchorDriftError):
        await executor.run(stale.recipe_id, req.model_copy(update={"cache_ids": ["oldDEF"]}))
    rows[0]["LastUsedAt"] = NOW.isoformat()
    with pytest.raises(ToctouAnchorDriftError):
        await executor.run(stale.recipe_id, req)
    assert not executed
    rows[0]["LastUsedAt"] = (NOW - timedelta(days=45)).isoformat()
    receipt = await executor.run(stale.recipe_id, req)
    assert receipt.status == "succeeded" and receipt.reclaimed_bytes == 512_000
    assert executed == [tuple(preview.command_preview)] and "oldABC" in receipt.output_tail_redacted

    # A fresh private cache may be explicitly selected in the build-space suggestion.
    # The inactive-cache suggestion keeps its age requirement.
    general = await executor.preview(build.recipe_id, CleanupRecipePreviewRequest(cache_ids=["recent"]))
    assert general.available and general.estimated_reclaim_bytes == 300 * MIB
    assert general.command_preview[-4:] == ["--filter", "id~=^(recent)$", "--filter", 'private=""']
    assert not any("until=" in arg for arg in general.command_preview)
    general_req = CleanupRecipeRunRequest(cache_ids=["recent"], preview_hash=general.preview_hash, nonce=general.nonce)
    rows[2]["Shared"] = True
    with pytest.raises(ToctouAnchorDriftError):
        await executor.run(build.recipe_id, general_req)
    rows[2]["Shared"] = False
    fresh = await executor.preview(stale.recipe_id, CleanupRecipePreviewRequest(cache_ids=["recent"]))
    assert not fresh.available
    assert (await executor.run(build.recipe_id, general_req)).status == "succeeded"
    assert executed[-1] == tuple(general.command_preview)


@pytest.mark.parametrize(
    ("topic", "result"),
    [("build_cache", "removed"), ("cache_inactive", "removed"),
     ("cache_inactive", "still_shared"), ("cache_inactive", "unknown")],
)
async def test_prepared_buildkit_requires_exact_private_ids_and_checks_the_result(setup, topic, result):
    cfg, _, db, platform = setup
    rows = [_row("old", 300 * MIB, 45), _row("fresh", 300 * MIB, 1),
            _row("shared", MIB, 60, Shared=True)]
    deleted = []

    def engine(argv, env, *_):
        assert env["DOCKER_HOST"] == "unix:///fixture.sock"
        if argv[0] == "/usr/bin/curl":
            return CmdResult(0, json.dumps({"BuildCache": rows}), "")
        selector = next(a for a in argv if a.startswith("id~="))
        selected = set(selector[6:-2].split("|"))
        if "du" in argv:
            if deleted and result == "unknown":
                return CmdResult(1, "", "offline")
            found = [r["ID"] for r in rows if r["ID"] in selected
                     and not (r["Shared"] and 'private=""' in argv)]
            return CmdResult(0, "\n".join(found), "")
        assert "prune" in argv and 'private=""' in argv
        deleted.append(selected)
        if result == "still_shared":
            rows[0]["Shared"] = True
        else:
            rows[:] = [r for r in rows if r["ID"] not in selected]
        return CmdResult(0, "Total: 300MB", "")

    runner = FakeCommandRunner(handler=engine)
    personal = PersonalObservations(db, platform=platform, runner=runner)
    store, clock = SqliteStewardStore(db), FakeClock(NOW)
    policy = PolicyBroker(platform, cfg)
    executor = RecipeExecutor(store=store, policy=policy, platform=platform, runner=runner, clock=clock,
                              ledger=TransactionalLedger(config=cfg, db=db, policy=policy, platform=platform))
    svc = StewardService(config=cfg, store=store, executor=executor, personal=personal,
                         clock=clock, evaluator=StewardInsightEvaluator())
    insights = svc._observe_personal(NOW, force=True)
    item = next(i for i in insights if i.payload.personal_topic == topic)
    target, items, preview = await svc.prepare_cleanup(item.id)
    expected = {"old", "fresh"} if topic == "build_cache" else {"old"}
    assert {i.cache_id for i in items} == expected
    assert preview.estimated_reclaim_bytes == len(expected) * 300 * MIB
    assert not preview.reversible and not deleted
    req = CleanupRecipeRunRequest(insight_id=target, item_keys=[i.key for i in items],
                                  nonce=preview.nonce, preview_hash=preview.preview_hash)
    record = await svc.run_recipe(preview.recipe_id, req)
    assert (record.status == "succeeded") == (result == "removed")
    assert (store.get_insight(target).status == "acted") == (result == "removed")
    with pytest.raises(ToctouAnchorDriftError):
        await svc.run_recipe(preview.recipe_id, req)
    assert deleted == [expected]


def test_unsupported_selector_stays_read_only_and_cannot_expand_recipe(setup):
    cfg, _, db, platform = setup
    def unsupported(argv, *_):
        return (CmdResult(0, json.dumps({"BuildCache": [_row("oldABC", MIB, 35)]}), "")
                if argv[0] == "/usr/bin/curl" else CmdResult(1, "", "unsupported filter"))

    obs = CacheObserver(db, runner=FakeCommandRunner(handler=unsupported), platform=platform)
    group, = obs.collect(cfg, NOW, refresh=True)
    assert group.topic == "cache_inactive" and group.recipe_id is None
    for ids in ([], ["oldABC", "oldABC"], ["old.*"]):
        with pytest.raises(ValidationDahriError):
            scoped_cache_filters("docker_builder_prune_stale", ids, 30)
    with pytest.raises(ValidationDahriError):
        scoped_cache_filters("docker_builder_prune", ["oldABC"], 30)


def test_git_tracked_dist_is_not_disposable_even_in_old_clean_repo(setup, monkeypatch):
    import subprocess

    cfg, root, db, platform = setup
    project = root / "pkg"
    dist = project / "dist"
    dist.mkdir(parents=True)
    (dist / "bundle.js").touch()
    (project / "package.json").write_text("{}")
    (project / ".gitignore").write_text("node_modules/\n")
    modules = project / "node_modules"
    modules.mkdir()
    age_cache(modules, NOW)
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2000-01-01T12:00:00Z")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2000-01-01T12:00:00Z")
    for args in [["init", "-q"], ["add", "."], ["commit", "-qm", "ship bundle"]]:
        subprocess.run(["git", "-C", str(project), "-c", "user.name=Test",
                        "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
                        "-c", "core.hooksPath=/dev/null", *args], check=True)
    monkeypatch.setattr("dahri_core.steward.personal_caches.walk_path_size",
                        lambda *a, **kw: PathWalkResult(bytes=600 * MIB, status="complete"))
    obs = CacheObserver(db, runner=FakeCommandRunner(), platform=platform)
    group, = obs.collect(cfg, NOW, refresh=True)
    assert [item.path for item in group.items] == [str(modules)]
    broker = PolicyBroker(config=cfg, platform=platform)
    reason = broker.check_sacred_fence(dist, stat=None, managed_roots=[root], op="quarantine_move")
    assert reason and "Git" in reason
    assert not broker.check_sacred_fence(modules, stat=None, managed_roots=[root], op="quarantine_move")


def test_cache_observer_passes_platform_to_walk_path_size(setup, monkeypatch):
    cfg, root, db, platform = setup
    build_dir = root / "app" / "node_modules"
    build_dir.mkdir(parents=True)
    caches = Path(root.parent) / "Library" / "Caches"
    homebrew = caches / "Homebrew"
    homebrew.mkdir(parents=True)
    cfg = cfg.model_copy(update={"w3_diagnostic_roots": [root, caches]})

    seen_platforms = []

    def _spy_walk(path, **kwargs):
        seen_platforms.append((Path(path), kwargs.get("platform")))
        return PathWalkResult(bytes=600 * MIB, status="complete")

    monkeypatch.setattr("dahri_core.steward.personal_caches.walk_path_size", _spy_walk)
    obs = CacheObserver(db, runner=FakeCommandRunner(), platform=platform)
    obs.collect(cfg, NOW, refresh=True)
    assert len(seen_platforms) >= 2
    assert all(plat is platform for _, plat in seen_platforms)
