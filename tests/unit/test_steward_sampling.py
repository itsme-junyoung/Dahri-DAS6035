"""Wave 1A: watch-subject catalog, bounded path sampler, host probes & background scheduler."""

from __future__ import annotations

import asyncio
import os
import plistlib
import sys
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dahri_core.adapters.macos_platform import DEFAULT_TIMEOUTS, _readline_with_timeout
from dahri_core.config import DahriConfig
from dahri_core.errors import SUBCODE_RECIPE_BINARY_UNTRUSTED, PolicyDeniedError
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ApfsStorageMetrics,
    ChildSizeEntry,
    PathTreeScanResult,
    SacredFences,
    StewardConfig,
)
from dahri_core.steward.contracts import (
    CmdResult,
    FakeClock,
    FakeCommandRunner,
    SubjectSamplerPort,
    WatchSubjectDef,
    parse_utc_iso,
)
from dahri_core.steward.probes import (
    ApfsImportantUsageCache,
    LowPowerModeProbe,
    docker_present,
    parse_docker_human_size,
    parse_docker_system_df,
    parse_pmset_low_power,
    probe_docker,
    probe_volume_root,
)
from dahri_core.steward.sampler import (
    LOW_POWER_INTERVAL_MULTIPLIER,
    PATH_WALK_MAX_ENTRIES,
    PATH_WALK_TIMEOUT_S,
    SubjectSampler,
    walk_path_size,
)
from dahri_core.steward.scheduler import TICK_INTERVAL_S, StewardScheduler
from dahri_core.steward.subjects import (
    build_walk_exclusions,
    build_watch_subjects,
    user_subject_id,
)

DOCKER_BIN = Path("/usr/local/bin/docker")
PMSET_BIN = Path("/usr/bin/pmset")
DOCKER_SOCK = "unix:///Users/test/.docker/run/docker.sock"

DOCKER_DF_STDOUT = "\n".join(
    [
        '{"Active":"2","Reclaimable":"1.2GB (40%)","Size":"3GB","TotalCount":"5","Type":"Images"}',
        '{"Active":"1","Reclaimable":"0B (0%)","Size":"12.3kB","TotalCount":"2","Type":"Containers"}',
        '{"Active":"1","Reclaimable":"500MB (50%)","Size":"1GB","TotalCount":"3","Type":"Local Volumes"}',
        '{"Active":"0","Reclaimable":"2GiB","Size":"2GiB","TotalCount":"10","Type":"Build Cache"}',
        "",
    ]
)


# --- helpers ---------------------------------------------------------------------------------


@dataclass
class FakeStatvfs:
    f_frsize: int = 4096
    f_blocks: int = 1_000_000
    f_bavail: int = 250_000


class TickingMonotonic:
    def __init__(self, start: float = 1000.0, step: float = 0.0) -> None:
        self.now = start
        self.step = step

    def __call__(self) -> float:
        value = self.now
        self.now += self.step
        return value


def _resolver(mapping: Mapping[str, Path | BaseException]):  # type: ignore[no-untyped-def]
    def resolve(name: str) -> Path:
        value = mapping.get(name, FileNotFoundError(name))
        if isinstance(value, BaseException):
            raise value
        return value

    return resolve


def _no_binaries(name: str) -> Path:
    raise FileNotFoundError(name)


def _write(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(size))
    return path


def _config(tmp_path: Path, **kwargs: object) -> DahriConfig:
    data = {"data_dir": tmp_path / "data", "w1_managed_roots": [], "w3_diagnostic_roots": []}
    data.update(kwargs)
    return DahriConfig.model_validate(data)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    real_home = Path(os.path.realpath(h))
    monkeypatch.setenv("HOME", str(real_home))
    return real_home


def _sampler(**kwargs: object) -> SubjectSampler:
    defaults: dict[str, object] = {
        "runner": FakeCommandRunner(),
        "binary_resolver": _no_binaries,
        "statvfs_fn": lambda _p: FakeStatvfs(),
        "low_power_probe": lambda: False,
    }
    defaults.update(kwargs)
    return SubjectSampler(**defaults)  # type: ignore[arg-type]


# --- subjects.py catalog -----------------------------------------------------------------------


def test_catalog_includes_only_present_builtins_with_frozen_metadata(
    tmp_path: Path, home: Path
) -> None:
    (home / "Library/Developer/Xcode/DerivedData").mkdir(parents=True)
    (home / "Library/Caches/Homebrew").mkdir(parents=True)
    (home / ".ollama/models").mkdir(parents=True)

    subjects = build_watch_subjects(_config(tmp_path), docker_present=False)
    by_id = {s.subject_id: s for s in subjects}

    assert list(by_id) == [
        "volume:root",
        "path:xcode_derived_data",
        "path:brew_cache",
        "path:ollama_models",
        "path:library_caches",
    ]
    assert by_id["volume:root"].kind == "volume"
    assert by_id["volume:root"].label_ko == "Mac 저장 공간"
    assert by_id["volume:root"].interval_minutes == 5
    assert by_id["path:xcode_derived_data"].recipe_ids == ("path_quarantine",)
    assert by_id["path:xcode_derived_data"].interval_minutes == 30
    assert by_id["path:brew_cache"].parent_subject_id == "path:library_caches"
    assert by_id["path:brew_cache"].recipe_ids == ("brew_cleanup", "path_quarantine")
    assert by_id["path:ollama_models"].recipe_ids == ()
    assert by_id["path:ollama_models"].interval_minutes == 60
    assert by_id["path:library_caches"].label_ko == "시스템·앱 캐시"


def test_catalog_docker_subject_only_when_present(tmp_path: Path, home: Path) -> None:
    with_docker = build_watch_subjects(_config(tmp_path), docker_present=True)
    docker = next(s for s in with_docker if s.subject_id == "app:docker")
    assert docker.kind == "app"
    assert docker.path is None
    assert docker.parent_subject_id == "volume:root"
    assert docker.recipe_ids == ("docker_builder_prune", "docker_image_prune_dangling")
    assert docker.interval_minutes == 30
    without = build_watch_subjects(_config(tmp_path), docker_present=False)
    assert "app:docker" not in {s.subject_id for s in without}


def test_docker_present_semantics() -> None:
    assert docker_present(_resolver({"docker": DOCKER_BIN})) is True
    assert docker_present(_no_binaries) is False
    untrusted = PolicyDeniedError("x", details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED})
    assert docker_present(_resolver({"docker": untrusted})) is True


def test_catalog_intervals_follow_steward_config(tmp_path: Path, home: Path) -> None:
    (home / ".ollama/models").mkdir(parents=True)
    (home / ".cache/uv").mkdir(parents=True)
    cfg = _config(
        tmp_path,
        steward=StewardConfig(sample_interval_minutes=60, volume_interval_minutes=10),
    )
    by_id = {s.subject_id: s for s in build_watch_subjects(cfg, docker_present=True)}
    assert by_id["volume:root"].interval_minutes == 10
    assert by_id["app:docker"].interval_minutes == 60
    assert by_id["path:uv_cache"].interval_minutes == 60
    assert by_id["path:ollama_models"].interval_minutes == 120


def test_user_roots_realpath_id_and_w1_w3_union(tmp_path: Path, home: Path) -> None:
    proj = home / "Projects" / "dahri"
    proj.mkdir(parents=True)
    link = home / "proj-link"
    link.symlink_to(proj)
    cfg = _config(tmp_path, w1_managed_roots=[proj], w3_diagnostic_roots=[link])

    users = [s for s in build_watch_subjects(cfg, docker_present=False) if s.kind == "path"]
    assert len(users) == 1
    subject = users[0]
    import hashlib

    expected = "path:user_" + hashlib.sha256(os.path.realpath(proj).encode()).hexdigest()[:8]
    assert subject.subject_id == expected == user_subject_id(link)
    assert subject.label_ko == "dahri"
    assert subject.parent_subject_id == "volume:root"
    assert subject.recipe_ids == ("path_quarantine",)
    assert subject.path == Path(os.path.realpath(proj))


def test_w1_only_root_has_no_quarantine_recipe(tmp_path: Path, home: Path) -> None:
    inbox = home / "inbox"
    inbox.mkdir()
    subjects = build_watch_subjects(
        _config(tmp_path, w1_managed_roots=[inbox]), docker_present=False
    )
    user = next(s for s in subjects if s.subject_id.startswith("path:user_"))
    assert user.recipe_ids == ()


def test_configured_root_matching_builtin_is_deduplicated_into_builtin(
    tmp_path: Path, home: Path
) -> None:
    derived = home / "Library/Developer/Xcode/DerivedData"
    devices = home / "Library/Developer/CoreSimulator/Devices"
    derived.mkdir(parents=True)
    devices.mkdir(parents=True)
    cfg = _config(
        tmp_path,
        w1_managed_roots=[derived],
        w3_diagnostic_roots=[devices, Path("~/Library/Developer/Xcode/DerivedData")],
    )
    subjects = build_watch_subjects(cfg, docker_present=False)
    assert not [s for s in subjects if s.subject_id.startswith("path:user_")]
    by_id = {s.subject_id: s for s in subjects}
    assert by_id["path:xcode_derived_data"].recipe_ids == ("path_quarantine",)
    assert by_id["path:core_simulator"].recipe_ids == (
        "simctl_delete_unavailable",
        "path_quarantine",
    )


def test_tcc_containers_and_trash_are_never_auto_probed(tmp_path: Path, home: Path) -> None:
    for rel in ("Desktop", "Documents", "Downloads", "Library/Containers/com.x", ".Trash/old"):
        (home / rel).mkdir(parents=True)
    cfg = _config(
        tmp_path,
        w1_managed_roots=[home / "Library/Containers/com.x"],
        w3_diagnostic_roots=[home / ".Trash/old"],
    )
    def isdir(path: str) -> bool:
        assert Path(path) not in (*cfg.w1_managed_roots, *cfg.w3_diagnostic_roots)
        return os.path.isdir(path)

    subjects = build_watch_subjects(cfg, docker_present=False, isdir=isdir)
    paths = {str(s.path) for s in subjects if s.path is not None}
    for rel in ("Desktop", "Documents", "Downloads", "Library/Containers/com.x", ".Trash/old"):
        assert str(home / rel) not in paths
    assert [s.subject_id for s in subjects] == ["volume:root"]


@pytest.mark.parametrize(
    ("connected", "allowed"),
    [(None, False), (".", False), ("Documents/other", False), ("Documents/cache", True), ("Documents", True)],
)
def test_relocated_builtin_requires_a_connected_protected_root(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch, connected: str | None, allowed: bool,
) -> None:
    builtin = home / ".cache/uv"
    destination = home / "Documents/cache"
    resolve = os.path.realpath

    def canonical(path: str | Path, *, strict: bool = False) -> str:
        return str(destination) if Path(path) == builtin else resolve(path, strict=strict)

    monkeypatch.setattr(os.path, "realpath", canonical)
    config = _config(tmp_path, w3_diagnostic_roots=[home / connected] if connected else [])
    probed: list[str] = []

    def isdir(path: str) -> bool:
        probed.append(path)
        return path == str(destination)

    subjects = build_watch_subjects(config, docker_present=False, isdir=isdir)
    assert (str(destination) in probed) is allowed
    assert any(s.subject_id == "path:uv_cache" and s.path == destination for s in subjects) is allowed


def test_explicitly_configured_tcc_root_is_allowed(tmp_path: Path, home: Path) -> None:
    docs = home / "Documents"
    _write(docs / "a.bin", 64 * 1024)
    cfg = _config(tmp_path, w1_managed_roots=[docs])
    subjects = build_watch_subjects(cfg, docker_present=False)
    user = next(s for s in subjects if s.subject_id.startswith("path:user_"))
    assert user.path == docs
    sample = _sampler().sample_subject(user)
    assert sample.status == "complete"
    assert sample.bytes is not None and sample.bytes >= 64 * 1024


def test_sampler_declines_a_retargeted_catalog_path(tmp_path: Path, home: Path) -> None:
    connected = home / "connected"
    connected.mkdir()
    sampler = _sampler()
    config = _config(tmp_path, w3_diagnostic_roots=[connected])
    subject = next(s for s in sampler.list_subjects(config) if s.path == connected)
    connected.rename(home / "archive")
    replacement = home / "replacement"
    replacement.mkdir()
    connected.symlink_to(replacement, target_is_directory=True)

    sample = sampler.sample_subject(subject)
    assert sample.status == "unavailable"
    assert sample.bytes is None
    assert sample.detail.top_children == []


def test_missing_user_root_is_skipped(tmp_path: Path, home: Path) -> None:
    cfg = _config(tmp_path, w1_managed_roots=[home / "does-not-exist"])
    assert [s.subject_id for s in build_watch_subjects(cfg, docker_present=False)] == [
        "volume:root"
    ]


def test_home_root_walk_skips_tcc_containers_trash_and_sacred_prefixes(
    tmp_path: Path, home: Path
) -> None:
    keep = _write(home / "work" / "keep.bin", 128 * 1024)
    for rel in (
        "Desktop/x.bin",
        "Documents/x.bin",
        "Downloads/x.bin",
        "Library/Containers/com.docker.docker/x.bin",
        ".Trash/x.bin",
        "Library/Application Support/x.bin",
    ):
        _write(home / rel, 1024 * 1024)

    exclusions = build_walk_exclusions(str(home))
    for rel in ("Desktop", "Documents", "Downloads", "Library/Containers", ".Trash"):
        assert str(home / rel) in exclusions
    assert str(home / "Library/Application Support") in exclusions

    cfg = _config(tmp_path, w1_managed_roots=[home])
    sampler = _sampler()
    user = next(s for s in sampler.list_subjects(cfg) if s.subject_id.startswith("path:user_"))
    sample = sampler.sample_subject(user)
    unrestricted = walk_path_size(home)
    assert sample.status == "complete"
    assert sample.bytes is not None and unrestricted.bytes is not None
    assert sample.bytes >= keep.stat().st_blocks * 512
    assert unrestricted.bytes - sample.bytes >= 6 * 1024 * 1024
    assert {c.name for c in sample.detail.top_children} <= {"work", "Library"}


def test_sampling_excludes_fenced_segments_and_file_patterns(tmp_path: Path, home: Path) -> None:
    root = home / "observed"
    _write(root / "public/sample.bin", 4096)
    for name in ("reserved/payload.bin", "group/nested/payload.bin", "hidden-example.tmp"):
        _write(root / name, 256 * 1024)
    fences = SacredFences(
        blocked_path_segments=("reserved", "group/nested"),
        secret_filename_globs=("hidden-*.tmp",),
    )
    config = _config(tmp_path, w3_diagnostic_roots=[root, root / "reserved"], sacred_fences=fences)
    sampler = _sampler()
    subjects = sampler.list_subjects(config)
    assert all(s.path != root / "reserved" for s in subjects)
    sample = sampler.sample_subject(next(s for s in subjects if s.path == root))

    assert sample.status == "complete"
    assert {c.name for c in sample.detail.top_children} == {"public", "group"}
    assert sample.bytes is not None and 0 < sample.bytes < 256 * 1024


# --- sampler.py path walk ------------------------------------------------------------------


def test_path_walk_sums_st_blocks_and_dedups_hardlinks(tmp_path: Path) -> None:
    root = tmp_path / "root"
    original = _write(root / "a" / "big.bin", 512 * 1024)
    baseline = walk_path_size(root)
    os.link(original, root / "b-hardlink.bin")
    deduped = walk_path_size(root)

    assert baseline.status == deduped.status == "complete"
    assert baseline.bytes is not None and deduped.bytes is not None
    assert baseline.bytes >= original.stat().st_blocks * 512
    assert deduped.bytes == baseline.bytes
    assert deduped.entries == baseline.entries + 1


def test_path_walk_does_not_follow_symlinks(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _write(outside / "huge.bin", 2 * 1024 * 1024)
    root = tmp_path / "root"
    _write(root / "small.bin", 4096)
    before = walk_path_size(root)
    (root / "dir-link").symlink_to(outside, target_is_directory=True)
    (root / "file-link").symlink_to(outside / "huge.bin")
    after = walk_path_size(root)
    assert before.bytes is not None and after.bytes is not None
    assert after.bytes - before.bytes < 64 * 1024
    assert after.status == "complete"


def test_path_walk_symlinked_root_resolves_to_realpath(tmp_path: Path) -> None:
    real = tmp_path / "real"
    _write(real / "f.bin", 64 * 1024)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert walk_path_size(link).bytes == walk_path_size(real).bytes


def test_path_walk_entry_cap_marks_partial(tmp_path: Path) -> None:
    root = tmp_path / "many"
    for i in range(60):
        _write(root / f"f{i:03d}.bin", 10)
    result = walk_path_size(root, max_entries=25)
    assert result.status == "partial"
    assert result.truncated_reason == "max_entries"
    assert result.entries == 25
    assert result.bytes is not None and result.bytes > 0
    assert PATH_WALK_MAX_ENTRIES == 300_000
    assert PATH_WALK_TIMEOUT_S == 8.0


def test_path_walk_time_budget_marks_partial(tmp_path: Path) -> None:
    root = tmp_path / "slow"
    for i in range(5):
        _write(root / f"d{i}" / "f.bin", 4096)
    clock = TickingMonotonic(step=5.0)
    result = walk_path_size(root, timeout_s=8.0, monotonic_fn=clock)
    assert result.status == "partial"
    assert result.truncated_reason == "timeout"
    assert result.bytes is not None


def test_path_walk_stop_event_cooperative_cancel(tmp_path: Path) -> None:
    root = tmp_path / "root"
    _write(root / "a" / "f.bin", 4096)
    stop = threading.Event()
    stop.set()
    result = walk_path_size(root, stop_event=stop)
    assert result.status == "partial"
    assert result.truncated_reason == "stop_event"


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs non-root POSIX")
def test_path_walk_eperm_child_counts_skipped_and_stays_complete(tmp_path: Path) -> None:
    root = tmp_path / "Caches"
    _write(root / "ok" / "f.bin", 8192)
    locked = root / "com.apple.locked"
    _write(locked / "secret.bin", 8192)
    locked.chmod(0)
    try:
        result = walk_path_size(root)
    finally:
        locked.chmod(0o755)
    assert result.status == "complete"
    assert result.skipped_permission_dirs == 1
    assert result.bytes is not None and result.bytes >= 8192


def test_path_walk_missing_or_file_root_is_unavailable(tmp_path: Path) -> None:
    assert walk_path_size(tmp_path / "missing").status == "unavailable"
    assert walk_path_size(tmp_path / "missing").bytes is None
    f = _write(tmp_path / "file.bin", 10)
    assert walk_path_size(f).status == "unavailable"


def test_path_walk_top_children_capped_and_sorted(tmp_path: Path) -> None:
    root = tmp_path / "root"
    for i in range(18):
        _write(root / f"child{i:02d}" / "data.bin", (i + 1) * 16 * 1024)
    result = walk_path_size(root)
    names = [c.name for c in result.top_children]
    assert len(names) == 15
    assert names == [f"child{i:02d}" for i in range(17, 2, -1)]
    assert all(c.path.startswith(os.path.realpath(root)) for c in result.top_children)
    sizes = [c.bytes for c in result.top_children]
    assert sizes == sorted(sizes, reverse=True)


def test_path_walk_skips_excluded_dirs(tmp_path: Path) -> None:
    root = tmp_path / "root"
    _write(root / "keep" / "f.bin", 4096)
    _write(root / "skip" / "f.bin", 1024 * 1024)
    full = walk_path_size(root)
    skipped = walk_path_size(root, exclusions=[os.path.realpath(root / "skip")])
    assert full.bytes is not None and skipped.bytes is not None
    assert full.bytes - skipped.bytes >= 1024 * 1024


# --- probes.py: volume, docker, pmset ------------------------------------------------------


class FakePlatform:
    def __init__(self, important: int | None = 7_000_000) -> None:
        self.calls = 0
        self.important = important

    def probe_storage_metrics(
        self, volume_path: Path = Path("/"), candidate_paths: Sequence[Path] = ()
    ) -> ApfsStorageMetrics:
        self.calls += 1
        return ApfsStorageMetrics(
            literal_free_bytes=1, important_usage_available_bytes=self.important
        )


def test_volume_root_bytes_is_total_minus_free() -> None:
    outcome = probe_volume_root(
        statvfs_fn=lambda _p: FakeStatvfs(f_frsize=4096, f_blocks=1000, f_bavail=250),
        important_usage_available_bytes=123,
    )
    assert outcome.bytes == 4096 * 1000 - 4096 * 250
    assert outcome.detail.total_bytes == 4_096_000
    assert outcome.detail.free_bytes == 1_024_000
    assert outcome.detail.important_usage_available_bytes == 123


def test_volume_root_sample_via_sampler_and_apfs_cache(tmp_path: Path, home: Path) -> None:
    platform = FakePlatform()
    mono = TickingMonotonic()
    clock = FakeClock(datetime(2026, 12, 11, 9, 0, tzinfo=UTC))
    sampler = _sampler(platform=platform, monotonic_fn=mono, clock=clock)
    volume = sampler.list_subjects(_config(tmp_path))[0]
    sample = sampler.sample_subject(volume)
    assert sample.subject_id == "volume:root"
    assert sample.method == "statvfs"
    assert sample.status == "complete"
    assert sample.bytes == 4096 * (1_000_000 - 250_000)
    assert sample.detail.important_usage_available_bytes == 7_000_000
    assert sample.measured_at == "2026-12-11T09:00:00.000000Z"
    assert sample.id.startswith("smp-")
    sampler.sample_subject(volume)
    assert platform.calls == 1  # APFS refreshed at most every 30m
    mono.now += 30 * 60 + 1
    sampler.sample_subject(volume)
    assert platform.calls == 2


def test_apfs_cache_failure_yields_none() -> None:
    class Boom:
        def probe_storage_metrics(self, *a: object, **k: object) -> ApfsStorageMetrics:
            raise RuntimeError("helper crashed")

    assert ApfsImportantUsageCache(Boom()).get() is None  # type: ignore[arg-type]
    assert ApfsImportantUsageCache(None).get() is None


def test_volume_statvfs_failure_is_unavailable() -> None:
    def boom(_p: str) -> FakeStatvfs:
        raise OSError("nope")

    outcome = probe_volume_root(statvfs_fn=boom)
    assert outcome.bytes is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0B", 0),
        ("", 0),
        (None, 0),
        ("512B", 512),
        ("12.3kB", 12_300),
        ("1KB", 1_000),
        ("1.5MB", 1_500_000),
        ("3GB", 3_000_000_000),
        ("1TB", 10**12),
        ("1KiB", 1024),
        ("512MiB", 512 * 1024**2),
        ("2GiB", 2 * 1024**3),
        ("1.5TiB", int(1.5 * 1024**4)),
        ("2.3GB (45%)", 2_300_000_000),
        ("0B (0%)", 0),
        ("1.2 GB", 1_200_000_000),
    ],
)
def test_parse_docker_human_size(text: str | None, expected: int) -> None:
    assert parse_docker_human_size(text) == expected


@pytest.mark.parametrize("bad", ["abc", "1.2XB", "GB", "-1GB"])
def test_parse_docker_human_size_rejects_garbage(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_docker_human_size(bad)


def test_parse_docker_system_df_sums_all_sizes_and_breakdown() -> None:
    parsed = parse_docker_system_df(DOCKER_DF_STDOUT)
    assert parsed.total_bytes == 3_000_000_000 + 12_300 + 1_000_000_000 + 2 * 1024**3
    assert parsed.breakdown == {
        "images_reclaimable": 1_200_000_000,
        "build_cache_reclaimable": 2 * 1024**3,
        "volumes_reclaimable": 500_000_000,
        "containers_bytes": 12_300,
    }
    with pytest.raises(ValueError):
        parse_docker_system_df("")


def test_docker_probe_pins_local_socket_and_clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCKER_HOST", "tcp://evil.example:2375")
    monkeypatch.setenv("DOCKER_CONTEXT", "remote")
    runner = FakeCommandRunner(default_result=CmdResult(0, DOCKER_DF_STDOUT, ""))
    outcome = probe_docker(
        runner,
        binary_resolver=_resolver({"docker": DOCKER_BIN}),
        docker_host_resolver=lambda: DOCKER_SOCK,
    )
    assert outcome.bytes == parse_docker_system_df(DOCKER_DF_STDOUT).total_bytes
    assert outcome.detail.docker_breakdown is not None
    argv, env, timeout_s, _cap = runner.calls[0]
    assert argv == (str(DOCKER_BIN), "system", "df", "--format", "{{json .}}")
    assert env["DOCKER_HOST"] == DOCKER_SOCK
    assert "DOCKER_CONTEXT" not in env
    assert env["LC_ALL"] == "C"
    assert timeout_s <= 8.0


@pytest.mark.parametrize(
    "result",
    [
        CmdResult(1, "", "Cannot connect to the Docker daemon"),
        CmdResult(0, "", ""),
        CmdResult(0, "not json", ""),
        CmdResult(-9, "", "", timed_out=True),
    ],
)
def test_docker_stopped_or_broken_is_unavailable_never_zero(result: CmdResult) -> None:
    outcome = probe_docker(
        FakeCommandRunner(default_result=result),
        binary_resolver=_resolver({"docker": DOCKER_BIN}),
        docker_host_resolver=lambda: DOCKER_SOCK,
    )
    assert outcome.bytes is None


def test_docker_missing_socket_or_untrusted_binary_is_unavailable_without_exec() -> None:
    def no_socket() -> str:
        raise FileNotFoundError("No verified local Docker Unix socket found")

    runner = FakeCommandRunner()
    assert (
        probe_docker(
            runner,
            binary_resolver=_resolver({"docker": DOCKER_BIN}),
            docker_host_resolver=no_socket,
        ).bytes
        is None
    )
    untrusted = PolicyDeniedError("bad", details={"subcode": SUBCODE_RECIPE_BINARY_UNTRUSTED})
    assert (
        probe_docker(
            runner,
            binary_resolver=_resolver({"docker": untrusted}),
            docker_host_resolver=lambda: DOCKER_SOCK,
        ).bytes
        is None
    )
    assert runner.calls == []


def test_docker_sample_via_sampler(tmp_path: Path, home: Path) -> None:
    runner = FakeCommandRunner(default_result=CmdResult(1, "", "daemon down"))
    sampler = _sampler(
        runner=runner,
        binary_resolver=_resolver({"docker": DOCKER_BIN}),
        docker_host_resolver=lambda: DOCKER_SOCK,
    )
    docker = next(s for s in sampler.list_subjects(_config(tmp_path)) if s.kind == "app")
    down = sampler.sample_subject(docker)
    assert (down.status, down.bytes, down.method) == ("unavailable", None, "docker_df")
    runner.register(
        (str(DOCKER_BIN), "system", "df", "--format", "{{json .}}"),
        CmdResult(0, DOCKER_DF_STDOUT, ""),
    )
    up = sampler.sample_subject(docker)
    assert up.status == "complete"
    assert up.bytes == parse_docker_system_df(DOCKER_DF_STDOUT).total_bytes
    assert up.detail.docker_breakdown is not None
    assert up.detail.docker_breakdown["build_cache_reclaimable"] == 2 * 1024**3


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        ("System-wide power settings:\nCurrently in use:\n powermode            1\n", True),
        ("Currently in use:\n powermode            2\n", False),
        ("Currently in use:\n lowpowermode         1\n", True),
        ("Currently in use:\n lowpowermode         0\n", False),
        (" lowpowermode 10\n", False),
        (" sleep 1\n", False),
    ],
)
def test_parse_pmset_low_power(stdout: str, expected: bool) -> None:
    assert parse_pmset_low_power(stdout) is expected


def test_low_power_probe_caches_success_10m_and_fails_open_60s() -> None:
    mono = TickingMonotonic()
    runner = FakeCommandRunner(default_result=CmdResult(0, " powermode 1\n", ""))
    probe = LowPowerModeProbe(
        runner, binary_resolver=_resolver({"pmset": PMSET_BIN}), monotonic_fn=mono
    )
    assert probe.is_low_power_mode() is True
    assert runner.calls[0][0] == (str(PMSET_BIN), "-g")
    assert "DOCKER_HOST" not in runner.calls[0][1]
    mono.now += 599
    assert probe.is_low_power_mode() is True
    assert len(runner.calls) == 1
    mono.now += 2
    runner._default = CmdResult(1, "", "boom")  # noqa: SLF001
    assert probe.is_low_power_mode() is False  # fail-open
    assert len(runner.calls) == 2
    mono.now += 59
    assert probe.is_low_power_mode() is False
    assert len(runner.calls) == 2
    mono.now += 2
    runner._default = CmdResult(0, " powermode 1\n", "")  # noqa: SLF001
    assert probe.is_low_power_mode() is True
    assert len(runner.calls) == 3


def test_low_power_probe_missing_binary_fails_open() -> None:
    runner = FakeCommandRunner()
    probe = LowPowerModeProbe(runner, binary_resolver=_no_binaries)
    assert probe.is_low_power_mode() is False
    assert runner.calls == []


# --- sampler.py: SubjectSamplerPort cadence, LPM backoff & round-robin ---------------------


def test_subject_sampler_satisfies_port() -> None:
    assert isinstance(_sampler(), SubjectSamplerPort)


def _subj(sid: str, minutes: int) -> WatchSubjectDef:
    return WatchSubjectDef(sid, sid, "path", Path("/nonexistent"), "volume:root", (), minutes)


def test_due_subjects_cadence_and_low_power_4x_backoff() -> None:
    sampler = _sampler()
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    subjects = [_subj("path:a", 30), _subj("path:b", 30), _subj("path:c", 60)]
    last = {"path:a": now - timedelta(minutes=40), "path:c": now - timedelta(minutes=40)}
    normal = sampler.due_subjects(subjects, now_utc=now, last_sampled_by_subject=last)
    assert [s.subject_id for s in normal] == ["path:a", "path:b"]
    lpm = sampler.due_subjects(subjects, now_utc=now, last_sampled_by_subject=last, low_power=True)
    assert [s.subject_id for s in lpm] == ["path:b"]
    assert LOW_POWER_INTERVAL_MULTIPLIER == 4
    last_long = {"path:a": now - timedelta(minutes=121)}
    lpm2 = sampler.due_subjects(
        subjects[:1], now_utc=now, last_sampled_by_subject=last_long, low_power=True
    )
    assert [s.subject_id for s in lpm2] == ["path:a"]
    forced = sampler.due_subjects(subjects, now_utc=now, last_sampled_by_subject=last, force=True)
    assert len(forced) == 3


def test_sample_due_applies_pmset_powermode_backoff(tmp_path: Path, home: Path) -> None:
    (home / ".cache/uv").mkdir(parents=True)
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    last = {
        "volume:root": now - timedelta(minutes=10),
        "path:uv_cache": now - timedelta(minutes=40),
    }
    runner = FakeCommandRunner(default_result=CmdResult(0, " powermode 1\n", ""))
    lpm_sampler = SubjectSampler(
        runner=runner,
        binary_resolver=_resolver({"pmset": PMSET_BIN}),
        statvfs_fn=lambda _p: FakeStatvfs(),
    )
    assert lpm_sampler.is_low_power_mode() is True
    assert (
        lpm_sampler.sample_due(_config(tmp_path), now_utc=now, last_sampled_by_subject=last) == []
    )
    normal = _sampler()
    got = normal.sample_due(_config(tmp_path), now_utc=now, last_sampled_by_subject=last)
    assert [s.subject_id for s in got] == ["volume:root", "path:uv_cache"]


def test_sample_due_round_robin_cursor_resumes_after_deadline(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for rel in (
        "Library/Developer/Xcode/DerivedData",
        ".npm/_cacache",
        "Library/pnpm/store",
        ".cache/uv",
        ".ollama/models",
    ):
        (home / rel).mkdir(parents=True)
    mono = TickingMonotonic()
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    sampler = _sampler(monotonic_fn=mono, clock=FakeClock(now))
    original = sampler.sample_subject
    seen_timeouts: list[float] = []

    def slow_sample(subject: WatchSubjectDef, *, timeout_s: float = 8.0, stop_event=None):  # type: ignore[no-untyped-def]
        seen_timeouts.append(timeout_s)
        if subject.subject_id != "volume:root":
            mono.now += 10.0
        return original(subject, timeout_s=timeout_s, stop_event=stop_event)

    monkeypatch.setattr(sampler, "sample_subject", slow_sample)
    cfg = _config(tmp_path)

    first = sampler.sample_due(cfg, now_utc=now, last_sampled_by_subject={})
    assert [s.subject_id for s in first] == [
        "volume:root",
        "path:xcode_derived_data",
        "path:npm_cache",
        "path:pnpm_store",
    ]
    assert sampler.cursor == "path:uv_cache"
    assert max(seen_timeouts) <= 8.0
    assert seen_timeouts[-1] == pytest.approx(5.0)

    last = {s.subject_id: parse_utc_iso(s.measured_at) for s in first}
    second = sampler.sample_due(cfg, now_utc=now, last_sampled_by_subject=last)
    assert [s.subject_id for s in second] == ["path:uv_cache", "path:ollama_models"]
    assert sampler.cursor == "path:xcode_derived_data"


def test_sample_due_stop_event_returns_without_sampling(tmp_path: Path, home: Path) -> None:
    (home / ".cache/uv").mkdir(parents=True)
    stop = threading.Event()
    stop.set()
    got = _sampler().sample_due(
        _config(tmp_path),
        now_utc=datetime(2026, 12, 11, tzinfo=UTC),
        last_sampled_by_subject={},
        stop_event=stop,
    )
    assert got == []


def test_sample_due_records_real_path_samples(tmp_path: Path, home: Path) -> None:
    _write(home / ".cache/uv" / "wheels" / "x.whl", 64 * 1024)
    got = _sampler().sample_due(
        _config(tmp_path),
        now_utc=datetime(2026, 12, 11, tzinfo=UTC),
        last_sampled_by_subject={},
        force=True,
    )
    uv = next(s for s in got if s.subject_id == "path:uv_cache")
    assert uv.method == "path_walk"
    assert uv.status == "complete"
    assert uv.bytes is not None and uv.bytes >= 64 * 1024
    assert uv.detail.top_children[0].name == "wheels"
    assert uv.measured_at.endswith("Z")


# --- scheduler.py ------------------------------------------------------------------------------


def test_scheduler_daily_compaction_once_per_local_day() -> None:
    kst = __import__("datetime").timezone(timedelta(hours=9))
    clock = FakeClock(datetime(2026, 12, 11, 23, 59, tzinfo=kst))
    compacted: list[datetime] = []
    ticks: list[int] = []

    async def on_tick() -> None:
        ticks.append(1)

    sched = StewardScheduler(on_tick, clock=clock, compact=compacted.append)

    async def scenario() -> None:
        assert await sched.run_once() is True
        assert await sched.run_once() is True
        clock.advance(timedelta(minutes=2))  # crosses local midnight
        assert await sched.run_once() is True

    asyncio.run(scenario())
    assert len(ticks) == 3
    assert len(compacted) == 2
    assert all(dt.tzinfo is UTC for dt in compacted)
    assert compacted[0] == datetime(2026, 12, 11, 14, 59, tzinfo=UTC)
    assert sched.last_tick_at == clock.now()
    assert TICK_INTERVAL_S == 60.0


def test_scheduler_uses_store_compact_samples() -> None:
    calls: list[datetime] = []

    class StoreStub:
        def compact_samples(self, now_utc: datetime) -> dict[str, int]:
            calls.append(now_utc)
            return {}

    async def on_tick() -> None:
        return None

    sched = StewardScheduler(on_tick, store=StoreStub(), clock=FakeClock())  # type: ignore[arg-type]
    asyncio.run(sched.run_once())
    assert len(calls) == 1


def test_scheduler_disabled_skips_tick_and_compaction() -> None:
    ticks: list[int] = []

    async def on_tick() -> None:
        ticks.append(1)

    compacted: list[datetime] = []
    sched = StewardScheduler(on_tick, compact=compacted.append, is_enabled=lambda: False)
    assert asyncio.run(sched.run_once()) is False
    assert ticks == [] and compacted == []


def test_scheduler_ticks_on_interval_and_wakes_on_reload_event() -> None:
    async def scenario() -> tuple[int, int, bool, bool]:
        reload_event = asyncio.Event()
        ticked = asyncio.Event()
        count = 0

        async def on_tick() -> None:
            nonlocal count
            count += 1
            ticked.set()

        sched = StewardScheduler(on_tick, reload_event=reload_event, tick_interval_s=60.0)
        sched.start()
        await asyncio.wait_for(ticked.wait(), 1.0)
        after_start = count
        ticked.clear()
        reload_event.set()
        await asyncio.wait_for(ticked.wait(), 1.0)
        after_reload = count
        was_running = sched.running
        await sched.stop()
        return after_start, after_reload, was_running, sched.stop_event.is_set()

    after_start, after_reload, was_running, stop_set = asyncio.run(scenario())
    assert after_start == 1
    assert after_reload == 2
    assert was_running is True
    assert stop_set is True


def test_scheduler_short_interval_loops_and_survives_tick_errors() -> None:
    async def scenario() -> int:
        count = 0
        done = asyncio.Event()

        async def on_tick() -> None:
            nonlocal count
            count += 1
            if count >= 3:
                done.set()
            raise RuntimeError("tick failure must not kill the loop")

        sched = StewardScheduler(on_tick, tick_interval_s=0.01)
        sched.start()
        await asyncio.wait_for(done.wait(), 2.0)
        await sched.stop()
        assert not sched.running
        return count

    assert asyncio.run(scenario()) >= 3


def test_scheduler_stop_signals_threaded_tick_cooperatively() -> None:
    async def scenario() -> bool:
        started = threading.Event()
        observed_stop: list[bool] = []
        sched: StewardScheduler

        def blocking_sample(stop: threading.Event) -> None:
            started.set()
            observed_stop.append(stop.wait(5.0))

        async def on_tick() -> None:
            await asyncio.to_thread(blocking_sample, sched.stop_event)

        sched = StewardScheduler(on_tick, tick_interval_s=60.0)
        sched.start()
        while not started.is_set():
            await asyncio.sleep(0.01)
        await asyncio.wait_for(sched.stop(), 2.0)
        return observed_stop == [True]

    assert asyncio.run(scenario()) is True


# --- robustness (verify-core review) ---------------------------------------------------------


def test_docker_runner_oserror_degrades_to_unavailable() -> None:
    def boom(*_a: object) -> CmdResult:
        raise PermissionError(1, "Operation not permitted")

    outcome = probe_docker(
        FakeCommandRunner(handler=boom),
        binary_resolver=_resolver({"docker": DOCKER_BIN}),
        docker_host_resolver=lambda: DOCKER_SOCK,
    )
    assert outcome.bytes is None
    assert outcome.reason is not None and outcome.reason.startswith("docker_exec_error")


def test_sample_due_isolates_per_subject_failures(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (home / ".cache/uv").mkdir(parents=True)
    (home / ".ollama/models").mkdir(parents=True)

    def exploding_runner(*_a: object) -> CmdResult:
        raise FileNotFoundError(2, "docker binary vanished after verification")

    sampler = _sampler(
        runner=FakeCommandRunner(handler=exploding_runner),
        binary_resolver=_resolver({"docker": DOCKER_BIN}),
        docker_host_resolver=lambda: DOCKER_SOCK,
    )
    original = sampler.sample_subject

    def flaky(subject: WatchSubjectDef, *, timeout_s: float = 8.0, stop_event=None):  # type: ignore[no-untyped-def]
        if subject.subject_id == "path:uv_cache":
            raise RuntimeError("unexpected walker bug")
        return original(subject, timeout_s=timeout_s, stop_event=stop_event)

    monkeypatch.setattr(sampler, "sample_subject", flaky)
    got = sampler.sample_due(
        _config(tmp_path),
        now_utc=datetime(2026, 12, 11, tzinfo=UTC),
        last_sampled_by_subject={},
    )
    by_id = {s.subject_id: s for s in got}
    assert list(by_id) == ["volume:root", "app:docker", "path:uv_cache", "path:ollama_models"]
    assert by_id["volume:root"].status == "complete"
    assert (by_id["app:docker"].status, by_id["app:docker"].method) == ("unavailable", "docker_df")
    assert by_id["app:docker"].bytes is None
    assert (by_id["path:uv_cache"].status, by_id["path:uv_cache"].method) == (
        "unavailable",
        "path_walk",
    )
    assert by_id["path:ollama_models"].status == "complete"
    assert sampler.cursor == "app:docker"  # wrapped around after a full sweep


def test_sample_due_carries_subject_over_when_budget_nearly_exhausted(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (home / ".cache/uv").mkdir(parents=True)
    (home / ".ollama/models").mkdir(parents=True)
    mono = TickingMonotonic()
    sampler = _sampler(monotonic_fn=mono)
    original = sampler.sample_subject

    def slow(subject: WatchSubjectDef, *, timeout_s: float = 8.0, stop_event=None):  # type: ignore[no-untyped-def]
        if subject.subject_id == "path:uv_cache":
            mono.now += 24.5
        return original(subject, timeout_s=timeout_s, stop_event=stop_event)

    monkeypatch.setattr(sampler, "sample_subject", slow)
    got = sampler.sample_due(
        _config(tmp_path),
        now_utc=datetime(2026, 12, 11, tzinfo=UTC),
        last_sampled_by_subject={},
    )
    assert [s.subject_id for s in got] == ["volume:root", "path:uv_cache"]
    assert sampler.cursor == "path:ollama_models"


def test_sample_subject_uses_constructor_fences_before_list_subjects(tmp_path: Path) -> None:
    root = tmp_path / "root"
    _write(root / "keep" / "f.bin", 4096)
    _write(root / "blocked" / "f.bin", 1024 * 1024)
    fences = SacredFences(blocked_prefixes=(str(os.path.realpath(root / "blocked")),))
    sampler = _sampler(fences=fences)
    subject = WatchSubjectDef(
        "path:user_test", "root", "path", Path(os.path.realpath(root)), "volume:root", (), 30
    )
    sample = sampler.sample_subject(subject)
    full = walk_path_size(root)
    assert sample.bytes is not None and full.bytes is not None
    assert full.bytes - sample.bytes >= 1024 * 1024


# --- Issue #150: buffered IPC, PathTreeScanResult, scan_path_tree & sampler bridge --------


def test_apfs_storage_metrics_backward_compatible_deserialization() -> None:
    legacy = ApfsStorageMetrics.model_validate(
        {
            "literal_free_bytes": 1000,
            "important_usage_available_bytes": 2000,
            "local_snapshot_names": ["com.apple.TimeMachine.2026-12-01.local"],
            "private_sizes_by_path": {"/tmp/a": 512},
        }
    )
    assert legacy.allocated_sizes_by_path == {}
    assert legacy.scan_statuses_by_path == {}
    assert DEFAULT_TIMEOUTS["probe_apfs_space"] == 15.0
    assert DEFAULT_TIMEOUTS["scan_path_tree"] == 15.0

    modern = ApfsStorageMetrics.model_validate(
        {
            "literal_free_bytes": 1000,
            "allocated_sizes_by_path": {"/tmp/a": 4096},
            "scan_statuses_by_path": {"/tmp/a": "complete"},
        }
    )
    assert modern.allocated_sizes_by_path == {"/tmp/a": 4096}
    assert modern.scan_statuses_by_path == {"/tmp/a": "complete"}


def test_readline_with_timeout_buffered_edge_cases() -> None:
    class _PipeProc:
        def __init__(self, r_fd: int) -> None:
            self.stdout = os.fdopen(r_fd, "rb", buffering=0)
            self._rc: int | None = None

        def poll(self) -> int | None:
            return self._rc

    r_fd, w_fd = os.pipe()
    proc = _PipeProc(r_fd)
    rx_buf = bytearray()
    try:
        # 1. Multi-line burst in a single pipe write
        os.write(w_fd, b'{"id":1}\n{"id":2}\n')
        assert _readline_with_timeout(proc, 1.0, rx_buf) == b'{"id":1}\n'  # type: ignore[arg-type]
        assert _readline_with_timeout(proc, 1.0, rx_buf) == b'{"id":2}\n'  # type: ignore[arg-type]
        assert rx_buf == bytearray()

        # 2. Partial line split across writes + UTF-8 multibyte boundary ("한글")
        utf8_line = '{"text":"한글"}\n'.encode()
        split_at = utf8_line.index(b"\xed") + 1
        os.write(w_fd, utf8_line[:split_at])
        with pytest.raises(TimeoutError):
            _readline_with_timeout(proc, 0.05, rx_buf)  # type: ignore[arg-type]
        assert len(rx_buf) == split_at

        os.write(w_fd, utf8_line[split_at:])
        got = _readline_with_timeout(proc, 1.0, rx_buf)  # type: ignore[arg-type]
        assert got == utf8_line
        assert got.decode("utf-8") == '{"text":"한글"}\n'
        assert rx_buf == bytearray()

        # 3. EOF returns remaining bytes without trailing newline, then empty b""
        os.write(w_fd, b"partial-eof")
        os.close(w_fd)
        w_fd = -1
        proc._rc = 0
        assert _readline_with_timeout(proc, 1.0, rx_buf) == b"partial-eof"  # type: ignore[arg-type]
        assert _readline_with_timeout(proc, 1.0, rx_buf) == b""  # type: ignore[arg-type]
    finally:
        proc.stdout.close()
        if w_fd != -1:
            os.close(w_fd)


def test_in_memory_fake_platform_scan_path_tree() -> None:
    fake = InMemoryFakePlatformAdapter()
    root = Path("/Users/fake/Caches")
    fake.seed_file(root, is_directory=True, content=b"")
    fake.seed_file(root / "a" / "f1.bin", content=b"x" * 1000)
    fake.seed_file(root / "b" / "f2.bin", content=b"x" * 2000)
    fake.seed_file(root / "b" / "hardlink.bin", content=b"x" * 2000, hard_link_count=2)
    fake.seed_file(root / "b" / "hardlink2.bin", content=b"x" * 2000, hard_link_count=2)
    fake.seed_file(root / "skip_me" / "big.bin", content=b"x" * 9000)
    fake.seed_file(root / "nested" / "blocked_seg" / "big.bin", content=b"x" * 9000)
    fake.seed_file(root / "secret.key", content=b"x" * 9000)
    fake.seed_file(root / "sym.bin", content=b"x" * 9000, is_symlink=True)
    fake.seed_file(root / "cloud.bin", content=b"x" * 9000, is_dataless=True)

    res = fake.scan_path_tree(
        root,
        exclusions=[str(root / "skip_me")],
        blocked_suffixes=["/blocked_seg"],
        secret_globs=["*.key"],
    )
    assert res.status == "complete"
    assert res.allocated_bytes == 7000
    assert res.private_footprint_bytes == 7000
    assert [c.name for c in res.top_children] == ["b", "a"]

    fake._entries[str(root / "b" / "hardlink2.bin")].inode = fake._entries[
        str(root / "b" / "hardlink.bin")
    ].inode
    res_dedup = fake.scan_path_tree(
        root,
        exclusions=[str(root / "skip_me")],
        blocked_suffixes=["/blocked_seg"],
        secret_globs=["*.key"],
    )
    assert res_dedup.allocated_bytes == 5000

    partial = fake.scan_path_tree(root, max_entries=2)
    assert partial.status == "partial"
    assert partial.truncated_reason == "max_entries"
    assert partial.entries == 2

    assert fake.scan_path_tree("/Users/fake/missing").status == "unavailable"
    assert fake.scan_path_tree(root / "a" / "f1.bin").status == "unavailable"


def test_walk_path_size_delegates_to_scan_path_tree_and_falls_back(tmp_path: Path) -> None:
    root = tmp_path / "DerivedData"
    _write(root / "MyApp-abcdef" / "data.bin", 8192)
    (root / "MyApp-abcdef" / "info.plist").write_bytes(
        plistlib.dumps({"WorkspacePath": "/Users/test/MyApp.xcodeproj"})
    )
    real_root = os.path.realpath(root)

    class _NativeScannerPlatform:
        def __init__(self, *, fail: bool = False) -> None:
            self.calls: list[dict[str, object]] = []
            self.fail = fail

        def probe_storage_metrics(
            self, volume_path: Path = Path("/"), candidate_paths: Sequence[Path] = ()
        ) -> ApfsStorageMetrics:
            return ApfsStorageMetrics()

        def scan_path_tree(
            self,
            scan_root: Path | str,
            *,
            timeout_s: float = 8.0,
            max_entries: int = 300_000,
            exclusions: Sequence[str] = (),
            blocked_suffixes: Sequence[str] = (),
            secret_globs: Sequence[str] = (),
            aggregate_only: bool = False,
            require_canonical_root: bool = False,
            max_workers: int | None = None,
        ) -> PathTreeScanResult:
            self.calls.append(
                {
                    "root": str(scan_root),
                    "exclusions": list(exclusions),
                    "blocked_suffixes": list(blocked_suffixes),
                    "secret_globs": list(secret_globs),
                    "aggregate_only": aggregate_only,
                    "require_canonical_root": require_canonical_root,
                    "max_workers": max_workers,
                }
            )
            if self.fail:
                raise RuntimeError("helper unavailable")
            child_path = os.path.join(real_root, "MyApp-abcdef")
            return PathTreeScanResult(
                allocated_bytes=12345,
                private_footprint_bytes=12000,
                status="complete",
                entries=4,
                skipped_permission_dirs=1,
                top_children=[
                    ChildSizeEntry(name="MyApp-abcdef", path=child_path, bytes=12345)
                ],
            )

    fences = SacredFences(
        blocked_prefixes=(str(tmp_path / "sacred"),),
        blocked_path_segments=("reserved/nested",),
        secret_filename_globs=("*.pem",),
    )
    plat = _NativeScannerPlatform()
    res = walk_path_size(
        root,
        fences=fences,
        exclusions=[str(tmp_path / "extra")],
        require_canonical_root=True,
        platform=plat,
        max_workers=2,
    )
    assert len(plat.calls) == 1
    assert plat.calls[0]["root"] == real_root
    assert "/reserved/nested" in plat.calls[0]["blocked_suffixes"]  # type: ignore[operator]
    assert "*.pem" in plat.calls[0]["secret_globs"]  # type: ignore[operator]
    assert plat.calls[0]["max_workers"] == 2
    assert res.bytes == 12345
    assert res.skipped_permission_dirs == 1
    assert res.top_children[0].display_label_ko == "MyApp"

    stop = threading.Event()
    walk_path_size(root, stop_event=stop, platform=plat)
    walk_path_size(root, monotonic_fn=TickingMonotonic(), platform=plat)
    assert len(plat.calls) == 1

    failing_plat = _NativeScannerPlatform(fail=True)
    fallback_res = walk_path_size(root, platform=failing_plat)
    assert len(failing_plat.calls) == 1
    assert fallback_res.status == "complete"
    assert fallback_res.bytes is not None and fallback_res.bytes >= 8192


def test_subject_sampler_passes_platform_and_low_power_max_workers(tmp_path: Path) -> None:
    root = tmp_path / "obs"
    _write(root / "f.bin", 4096)
    seen_workers: list[int | None] = []

    class _SpyPlatform:
        def probe_storage_metrics(
            self, volume_path: Path = Path("/"), candidate_paths: Sequence[Path] = ()
        ) -> ApfsStorageMetrics:
            return ApfsStorageMetrics()

        def scan_path_tree(
            self,
            scan_root: Path | str,
            *,
            timeout_s: float = 8.0,
            max_entries: int = 300_000,
            exclusions: Sequence[str] = (),
            blocked_suffixes: Sequence[str] = (),
            secret_globs: Sequence[str] = (),
            aggregate_only: bool = False,
            require_canonical_root: bool = False,
            max_workers: int | None = None,
        ) -> PathTreeScanResult:
            seen_workers.append(max_workers)
            return PathTreeScanResult(allocated_bytes=4096, status="complete", entries=1)

    subject = WatchSubjectDef(
        "path:user_obs", "obs", "path", Path(os.path.realpath(root)), "volume:root", (), 30
    )
    lpm_sampler = _sampler(platform=_SpyPlatform(), low_power_probe=lambda: True)
    sample = lpm_sampler.sample_subject(subject)
    assert sample.bytes == 4096
    assert seen_workers == [2]

    normal_sampler = _sampler(platform=_SpyPlatform(), low_power_probe=lambda: False)
    normal_sampler.sample_subject(subject)
    assert seen_workers == [2, None]
