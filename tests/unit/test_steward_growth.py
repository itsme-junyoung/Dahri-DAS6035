"""Growth suggestions use only scoped, complete observations in an isolated home."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import SampleDetailPayload, StewardInsightItem
from dahri_core.steward.contracts import FakeClock, RawSample, to_utc_iso
from dahri_core.steward.sampler import SubjectSampler


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    for key in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "XDG_DATA_HOME"):
        monkeypatch.delenv(key, raising=False)
    return home


def _no_binaries(name: str) -> Path:
    raise FileNotFoundError(name)


def test_due_sweep_counts_protected_worktrees_separately_without_file_names(home: Path) -> None:
    project = home / "project"
    roots = [
        home / ".codex/worktrees",
        home / ".claude/worktrees",
        project / ".claude/worktrees",
    ]
    for root in roots:
        root.mkdir(parents=True)
        (root / "private-name").write_bytes(b"x" * 65536)
        (root / ".git").write_bytes(b"x" * 65536)
        (root / ".env").write_bytes(b"x" * 65536)
    cfg = DahriConfig(data_dir=home / "state", w3_diagnostic_roots=[project])
    sampler = SubjectSampler(home=home, low_power_probe=lambda: False, binary_resolver=_no_binaries)
    catalog = sampler.list_subjects(cfg)
    samples = sampler.sample_due(cfg, now_utc=datetime.now(UTC), last_sampled_by_subject={})
    by_path = {s.path: s for s in catalog if s.path in roots}
    assert set(by_path) == set(roots)
    assert len({s.label_ko for s in by_path.values()}) == 3
    readings = {sample.subject_id: sample for sample in samples}
    for subject in by_path.values():
        point = readings[subject.subject_id]
        assert point.status == "complete" and point.bytes is not None
        assert 65536 <= point.bytes < 131072
        assert not subject.recipe_ids and not point.detail.top_children
    for subject in catalog:
        if subject.path in (home / ".claude", home / ".codex", project):
            assert (readings[subject.subject_id].bytes or 0) < 65536
    assert "private-name" not in repr(samples)


NOW = datetime(2026, 12, 18, 9, tzinfo=UTC)
MIB = 1024**2
GROWTH = "/api/v1/steward/growth"


def test_growth_returns_real_measurement_dates_and_stable_private_id(home: Path) -> None:
    root = home / ".codex/worktrees"
    root.mkdir(parents=True)
    app = create_app(
        platform=InMemoryFakePlatformAdapter(),
        config=DahriConfig(data_dir=home / "state", w1_managed_roots=[]),
        session_token="local",
    )
    service = app.state.dahri.steward_service
    service.clock = FakeClock(NOW)
    subject = next(s for s in service.list_subject_defs() if s.path == root)
    sid = subject.subject_id
    scoped = partial(RawSample, growth_scope=subject.growth_scope)
    start = to_utc_iso(NOW - timedelta(days=3))
    end = to_utc_iso(NOW - timedelta(hours=1))
    service.store.record_samples(
        [
            scoped("a", sid, start, 2048 * MIB, "complete", "path_walk"),
            scoped("b", sid, end, 2560 * MIB, "complete", "path_walk"),
        ]
    )
    with TestClient(app) as client:
        assert client.get(GROWTH).status_code == 401
        client.headers["Authorization"] = "Bearer local"
        (item,) = client.get(GROWTH).json()["items"]
        assert item == {
            "label": "Codex 작업 폴더",
            "id": item["id"],
            "kind": "worktrees",
            "current_bytes": 2560 * MIB,
            "delta_bytes": 512 * MIB,
            "previous_at": start,
            "measured_at": end,
            "advice": item["advice"],
        }
        assert "보호" in item["advice"] and "/" not in repr(item) and sid not in repr(item)
        service.store.record_samples(
            [scoped("c", sid, to_utc_iso(NOW), 2560 * MIB, "complete", "path_walk")]
        )
        assert client.get(GROWTH).json()["items"][0]["id"] == item["id"]


def test_growth_limits_scope_skips_invalid_samples_and_honors_mute(home: Path) -> None:
    roots = [
        home / name
        for name in (
            "new",
            "partial",
            "unreadable",
            "muted",
            "small",
            "low-percent",
            "expired",
            "personal",
        )
    ]
    for root in roots:
        root.mkdir()
    (home / "Library/Caches/Homebrew").mkdir(parents=True)
    app = create_app(
        platform=InMemoryFakePlatformAdapter(),
        config=DahriConfig(data_dir=home / "state", w1_managed_roots=roots),
        session_token="local",
    )
    service = app.state.dahri.steward_service
    service.clock = FakeClock(NOW)
    store = service.store
    for subject in service.list_subject_defs():
        if subject.kind == "app":
            continue
        name = subject.path.name if subject.path else ""
        sid = subject.subject_id
        scoped = partial(RawSample, growth_scope=subject.growth_scope)
        start = to_utc_iso(NOW - timedelta(days=8 if name == "expired" else 7))
        before = 8192 if name == "low-percent" else 1024
        delta = 511 if name == "small" else 512
        if name != "new":
            store.record_samples(
                [scoped(sid + "-a", sid, start, before * MIB, "complete", "path_walk")]
            )
        store.record_samples(
            [
                scoped(sid + "-fake", sid, start, 0, "complete", "synthetic"),
                scoped(
                    sid + "-b",
                    sid,
                    to_utc_iso(NOW - timedelta(hours=1)),
                    (before + delta) * MIB,
                    "complete",
                    "path_walk",
                    SampleDetailPayload(skipped_permission_dirs=int(name == "unreadable")),
                ),
                scoped(
                    sid + "-future",
                    sid,
                    to_utc_iso(NOW + timedelta(hours=1)),
                    10**12,
                    "complete",
                    "path_walk",
                ),
            ]
        )
        if name == "partial":
            store.record_samples(
                [scoped("partial", sid, to_utc_iso(NOW), 10**11, "partial", "path_walk")]
            )
        if name == "muted":
            store.set_subject_pref(sid, muted=True)
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer local"
        rows = client.get(GROWTH).json()["items"]
        assert sorted(item["label"] for item in rows) == ["Homebrew 캐시", "personal"]
        assert all(item["kind"] == "storage" and item["delta_bytes"] == 512 * MIB for item in rows)
        store.set_subject_pref("path:brew_cache", muted=True)
        assert [item["label"] for item in client.get(GROWTH).json()["items"]] == ["personal"]


def test_custom_roots_respect_extra_fences_and_never_double_count(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom = home / "custom"
    tree = custom / "worktrees"
    tree.mkdir(parents=True)
    (tree / "branch").write_bytes(b"x" * 65536)
    monkeypatch.setenv("CODEX_HOME", str(custom))
    project = home / "project"
    project.mkdir()
    (project / ".claude").symlink_to(custom, target_is_directory=True)
    cfg = DahriConfig(data_dir=home / "state", w3_diagnostic_roots=[project])
    sampler = SubjectSampler(home=home, binary_resolver=_no_binaries)
    subjects = sampler.list_subjects(cfg)
    assert all(s.path != project / ".claude/worktrees" for s in subjects)
    parent = next(s for s in subjects if s.path == custom)
    child = next(s for s in subjects if s.path == tree)
    assert (sampler.sample_subject(parent).bytes or 0) < 65536
    assert (sampler.sample_subject(child).bytes or 0) >= 65536
    fenced = cfg.model_copy(
        update={
            "sacred_fences": cfg.sacred_fences.model_copy(update={"blocked_prefixes": (str(tree),)})
        }
    )
    assert child not in sampler.list_subjects(fenced)
    assert sampler.sample_subject(child).status == "unavailable"
    monkeypatch.setenv("CODEX_HOME", str(home / "new"))
    assert child not in sampler.list_subjects(cfg)
    assert sampler.sample_subject(child).status == "unavailable"


def test_project_growth_honors_prior_dismissal_and_current_scope(home: Path) -> None:
    project = home / "connected"
    tree = project / ".claude/worktrees"
    tree.mkdir(parents=True)
    config = DahriConfig(data_dir=home / "state", w3_diagnostic_roots=[project])
    app = create_app(platform=InMemoryFakePlatformAdapter(), config=config, session_token="local")
    service = app.state.dahri.steward_service
    service.clock = FakeClock(NOW)
    store = service.store
    subject = next(s for s in service.list_subject_defs() if s.path == tree)
    sid = subject.subject_id
    scoped = partial(RawSample, growth_scope=subject.growth_scope)
    store.record_samples(
        [
            scoped("a", sid, to_utc_iso(NOW - timedelta(days=3)), MIB, "complete", "path_walk"),
            scoped(
                "b", sid, to_utc_iso(NOW - timedelta(hours=1)), 1024 * MIB, "complete", "path_walk"
            ),
        ]
    )
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer local"
        (result,) = client.get(GROWTH).json()["items"]
        assert result["kind"] == "worktrees"
        assert "Git" in result["advice"]
        store.upsert_insight(
            StewardInsightItem(
                id="ins-dismissed",
                kind="growth_spike",
                subject_id=sid,
                subject_label_ko="Claude",
                status="dismissed",
                severity="info",
                created_at=to_utc_iso(NOW),
                title_ko="기존 알림",
                body_ko="기존 알림",
            )
        )
        assert client.get(GROWTH).json()["items"] == []
        service.clock.advance(timedelta(hours=2))
        store.record_samples(
            [
                scoped(
                    "c", sid, to_utc_iso(NOW + timedelta(hours=1)), MIB, "complete", "path_walk"
                ),
                scoped(
                    "d",
                    sid,
                    to_utc_iso(NOW + timedelta(hours=2)),
                    1024 * MIB,
                    "complete",
                    "path_walk",
                ),
            ]
        )
        (next_item,) = client.get(GROWTH).json()["items"]
        assert next_item["id"] != result["id"]
        app.state.dahri.apply_config(
            config.model_copy(
                update={"steward": config.steward.model_copy(update={"enabled": False})}
            )
        )
        assert client.get(GROWTH).json()["items"] == []
        app.state.dahri.apply_config(config.model_copy(update={"w3_diagnostic_roots": []}))
        assert client.get(GROWTH).json()["items"] == []


def test_large_worktree_resumes_without_publishing_partial_totals(home: Path) -> None:
    root = home / ".codex/worktrees"
    root.mkdir(parents=True)
    files = [root / f"private-{i}" for i in range(5)]
    for file in files:
        file.write_bytes(b"z" * 65536)
    cfg = DahriConfig(data_dir=home / "state")
    sampler = SubjectSampler(
        home=home, path_max_entries=2, binary_resolver=_no_binaries, low_power_probe=lambda: False
    )
    sid = next(s.subject_id for s in sampler.list_subjects(cfg) if s.path == root)
    last: dict[str, datetime] = {}
    for tick in range(3):
        now = NOW + timedelta(minutes=tick)
        points = sampler.sample_due(cfg, now_utc=now, last_sampled_by_subject=last)
        last.update({point.subject_id: now for point in points})
        observed = [point for point in points if point.subject_id == sid]
        if tick < 2:
            assert not observed
        else:
            (point,) = observed
            assert point.status == "complete"
            assert point.bytes == sum(p.stat().st_blocks * 512 for p in [root, *files])
            assert not point.detail.top_children


def test_recreated_project_worktree_starts_without_prior_history(home: Path) -> None:
    project = home / "project"
    root = project / ".claude/worktrees"
    root.mkdir(parents=True)
    cfg = DahriConfig(data_dir=home / "state", w3_diagnostic_roots=[project])
    sampler = SubjectSampler(home=home, binary_resolver=_no_binaries)
    original = next(s for s in sampler.list_subjects(cfg) if s.path == root)
    root.rename(project / "archived")
    root.mkdir()
    assert sampler.sample_subject(original).status == "unavailable"
    replacement = next(s for s in sampler.list_subjects(cfg) if s.path == root)
    assert replacement.subject_id != original.subject_id


@pytest.mark.parametrize("change", ["replacement", "fences", "worktree"])
def test_new_scope_does_not_inherit_old_folder_growth(home: Path, change: str) -> None:
    project = home / "project"
    project.mkdir()
    config = DahriConfig(data_dir=home / "state", w3_diagnostic_roots=[project])
    app = create_app(platform=InMemoryFakePlatformAdapter(), config=config, session_token="local")
    service = app.state.dahri.steward_service
    service.clock = FakeClock(NOW)

    def record(hours: int, mib: int) -> None:
        subject = next(s for s in service.list_subject_defs(refresh=True) if s.path == project)
        sample = service.sampler.sample_subject(subject)
        stamp = to_utc_iso(NOW - timedelta(hours=hours))
        service.store.record_samples([replace(sample, measured_at=stamp, bytes=mib * MIB)])

    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer local"
        record(3, 1024)
        record(2, 2048)
        assert len(client.get(GROWTH).json()["items"]) == 1
        if change == "replacement":
            project.rename(home / "old-project")
            project.mkdir()
        elif change == "worktree":
            (project / ".claude/worktrees").mkdir(parents=True)
        else:
            fences = config.sacred_fences.model_copy(
                update={"secret_filename_globs": ("*.private",)}
            )
            app.state.dahri.apply_config(config.model_copy(update={"sacred_fences": fences}))
        assert client.get(GROWTH).json()["items"] == []
        record(1, 4096)
        assert client.get(GROWTH).json()["items"] == []
        record(0, 6144)
        assert client.get(GROWTH).json()["items"][0]["delta_bytes"] == 2048 * MIB


def test_muted_child_does_not_hide_distinct_parent_growth(home: Path) -> None:
    parent = home / "projects"
    child = parent / "small"
    child.mkdir(parents=True)
    cfg = DahriConfig(data_dir=home / "state", w3_diagnostic_roots=[parent, child])
    app = create_app(platform=InMemoryFakePlatformAdapter(), config=cfg, session_token="local")
    service = app.state.dahri.steward_service
    service.clock = FakeClock(NOW)
    for subject in service.list_subject_defs():
        if subject.path not in (parent, child):
            continue
        sid = subject.subject_id
        scoped = partial(RawSample, growth_scope=subject.growth_scope)
        if subject.path == child:
            service.store.set_subject_pref(sid, muted=True)
        delta = 512 if subject.path == child else 20 * 1024
        service.store.record_samples(
            [
                scoped(
                    sid + "-a",
                    sid,
                    to_utc_iso(NOW - timedelta(hours=1)),
                    1024 * MIB,
                    "complete",
                    "path_walk",
                ),
                scoped(
                    sid + "-b", sid, to_utc_iso(NOW), (1024 + delta) * MIB, "complete", "path_walk"
                ),
            ]
        )
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer local"
        (item,) = client.get(GROWTH).json()["items"]
        assert item["label"] == "projects"
        assert item["delta_bytes"] == 20 * 1024**3


def test_growth_after_a_peak_uses_the_lowest_complete_prior_point(home: Path) -> None:
    root = home / "workspace"
    root.mkdir()
    cfg = DahriConfig(data_dir=home / "state", w1_managed_roots=[root])
    app = create_app(platform=InMemoryFakePlatformAdapter(), config=cfg, session_token="local")
    service = app.state.dahri.steward_service
    service.clock = FakeClock(NOW)
    subject = next(s for s in service.list_subject_defs() if s.path == root)
    scoped = partial(RawSample, growth_scope=subject.growth_scope)
    service.store.record_samples(
        [
            scoped(
                str(hours),
                subject.subject_id,
                to_utc_iso(NOW - timedelta(hours=hours)),
                gib * 1024**3,
                "complete",
                "path_walk",
            )
            for hours, gib in ((4, 3), (3, 1), (2, 2))
        ]
    )
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer local"
        (row,) = client.get(GROWTH).json()["items"]
        assert row["delta_bytes"] == 1024**3
        assert row["previous_at"] == to_utc_iso(NOW - timedelta(hours=3))
        service.store.record_samples(
            [
                scoped(
                    "latest",
                    subject.subject_id,
                    to_utc_iso(NOW),
                    3 * 1024**3,
                    "complete",
                    "path_walk",
                )
            ]
        )
        assert client.get(GROWTH).json()["items"][0]["id"] == row["id"]
