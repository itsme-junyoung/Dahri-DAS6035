"""Phase 2-1: Container VM sparse disk attribution, iCloud pinned footprint & pnpm/uv/nix recipes."""

from __future__ import annotations

import errno
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.policy.broker import STEWARD_RECIPE_SPECS, PolicyBroker
from dahri_core.ports.platform import SF_DATALESS, InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    CleanupRecipePreviewRequest,
    CleanupRecipeRunRequest,
)
from dahri_core.steward import contracts, probes
from dahri_core.steward.contracts import (
    CmdResult,
    FakeClock,
    FakeCommandRunner,
    RawSample,
    to_utc_iso,
)
from dahri_core.steward.copy_ko import RECIPE_LABELS_KO, render_recipe_preview_copy
from dahri_core.steward.probes import (
    VM_SPARSE_WASTE_THRESHOLD_BYTES,
    probe_docker,
    probe_icloud_pinned,
    probe_vm_sparse_disks,
)
from dahri_core.steward.recipes import (
    RecipeExecutor,
    compute_reclaimed_bytes,
    estimate_preview_bytes,
)
from dahri_core.steward.sampler import SubjectSampler
from dahri_core.steward.service import StewardService
from dahri_core.steward.store import SqliteStewardStore
from dahri_core.steward.subjects import build_watch_subjects

GIB = 1024**3


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    config = DahriConfig(data_dir=tmp_path / ".dahri")
    config.ensure_data_dirs()
    db = Database(config.db_path)
    db.apply_migrations()
    store = SqliteStewardStore(db)
    platform = InMemoryFakePlatformAdapter()
    policy = PolicyBroker(platform, config)
    ledger = TransactionalLedger(config=config, db=db, policy=policy, platform=platform)
    clock = FakeClock(datetime(2026, 12, 15, 10, 0, tzinfo=UTC))
    return SimpleNamespace(
        home=tmp_path,
        config=config,
        db=db,
        store=store,
        platform=platform,
        policy=policy,
        ledger=ledger,
        clock=clock,
    )


def _fake_stat_for_blocks(real_st: os.stat_result, *, blocks: int, size: int, flags: int = 0):
    return SimpleNamespace(
        st_mode=real_st.st_mode,
        st_blocks=blocks,
        st_size=size,
        st_flags=flags,
        st_dev=real_st.st_dev,
        st_ino=real_st.st_ino,
        st_nlink=real_st.st_nlink,
    )


# --- 1. Container VM Sparse Disk Attribution ---


@pytest.mark.parametrize(
    ("vendor", "rel_path", "expected_cmd"),
    [
        (
            "docker_desktop",
            "Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw",
            "docker run --rm --privileged --pid=host alpine nsenter -t 1 -m fstrim -a",
        ),
        ("orbstack", "OrbStack/data/data.img", "orb run sudo fstrim -av"),
        ("colima", ".colima/_lima/colima/diffdisk", "colima ssh -- sudo fstrim -av"),
        ("lima", ".lima/default/diffdisk", "limactl shell default sudo fstrim -av"),
    ],
)
def test_vm_sparse_disk_attribution_attaches_vendor_handoff_at_10gib_waste(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    vendor: str,
    rel_path: str,
    expected_cmd: str,
) -> None:
    home = tmp_path / "home"
    disk_file = home / rel_path
    disk_file.parent.mkdir(parents=True)
    disk_file.write_bytes(b"vm-image")

    phys_bytes = 26 * GIB
    logi_bytes = 64 * GIB
    blocks = phys_bytes // 512

    orig_fstat = probes.os.fstat
    monkeypatch.setattr(
        probes.os,
        "fstat",
        lambda fd: _fake_stat_for_blocks(orig_fstat(fd), blocks=blocks, size=logi_bytes),
    )

    # Live daemon reports 4 GiB used -> 22 GiB sparse waste (>= 10 GiB threshold)
    runner = FakeCommandRunner(
        default_result=CmdResult(
            0,
            '{"Type":"Images","Size":"4GiB","Reclaimable":"1GiB"}\n',
            "",
        )
    )
    outcome = probe_docker(
        runner,
        binary_resolver=lambda _: Path("/usr/local/bin/docker"),
        docker_host_resolver=lambda: f"unix://{home}/.docker/run/docker.sock",
        home=home,
    )
    assert outcome.bytes == 4 * GIB
    assert len(outcome.detail.vm_sparse_disks) == 1
    entry = outcome.detail.vm_sparse_disks[0]
    assert entry.vendor == vendor
    assert entry.status == "complete"
    assert entry.physical_bytes == phys_bytes
    assert entry.logical_bytes == logi_bytes
    assert entry.daemon_used_bytes == 4 * GIB
    assert entry.sparse_waste_bytes == 22 * GIB
    assert entry.terminal_handoff is not None
    assert entry.terminal_handoff.command == expected_cmd
    assert entry.terminal_handoff.requires_sudo is False

    # Below 10 GiB threshold: no TerminalHandoff
    below = probe_vm_sparse_disks(
        home=home,
        daemon_used_bytes=phys_bytes - (VM_SPARSE_WASTE_THRESHOLD_BYTES - 1024),
    )
    assert len(below) == 1
    assert below[0].status == "complete"
    assert below[0].terminal_handoff is None


def test_vm_sparse_disk_preserves_physical_bytes_when_daemon_stopped_and_unavailable_on_stat_failure(
    rig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = rig.home
    disk_file = home / "Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw"
    disk_file.parent.mkdir(parents=True)
    disk_file.write_bytes(b"vm-image")

    orig_fstat = probes.os.fstat
    monkeypatch.setattr(
        probes.os,
        "fstat",
        lambda fd: _fake_stat_for_blocks(orig_fstat(fd), blocks=(30 * GIB) // 512, size=64 * GIB),
    )

    sampler = SubjectSampler(
        runner=FakeCommandRunner(default_result=CmdResult(1, "", "Cannot connect to Docker daemon")),
        binary_resolver=lambda name: Path("/usr/local/bin/docker")
        if name == "docker"
        else (_ for _ in ()).throw(FileNotFoundError(name)),
        docker_host_resolver=lambda: f"unix://{home}/.docker/run/docker.sock",
        statvfs_fn=lambda _p: SimpleNamespace(f_frsize=4096, f_blocks=1000, f_bavail=500),
        low_power_probe=lambda: False,
        home=home,
    )
    docker_subj = next(s for s in sampler.list_subjects(rig.config) if s.subject_id == "app:docker")
    sample = sampler.sample_subject(docker_subj)
    assert sample.status == "unavailable"
    assert sample.bytes is None
    assert len(sample.detail.vm_sparse_disks) == 1
    disk = sample.detail.vm_sparse_disks[0]
    assert disk.status == "partial"
    assert disk.measurement_mode == "standalone_physical"
    assert disk.physical_bytes == 30 * GIB
    assert disk.logical_bytes == 64 * GIB
    assert disk.daemon_used_bytes is None
    assert disk.sparse_waste_bytes is None
    assert disk.terminal_handoff is not None

    # Persists through SampleDetailPayload in storage_samples (no extra table) and surfaces via list_subjects
    rig.store.record_samples([sample])
    svc = StewardService(config=rig.config, store=rig.store, sampler=sampler, clock=rig.clock)
    summaries = {s.subject_id: s for s in svc.list_subjects()}
    assert summaries["app:docker"].latest_detail is not None
    assert len(summaries["app:docker"].latest_detail.vm_sparse_disks) == 1
    assert summaries["app:docker"].latest_detail.vm_sparse_disks[0].status == "partial"
    assert summaries["app:docker"].latest_detail.vm_sparse_disks[0].measurement_mode == "standalone_physical"

    # Stat failure / permission denied -> honest unavailable with physical_bytes=None
    orig_lstat = probes.os.lstat
    monkeypatch.setattr(
        probes.os,
        "lstat",
        lambda p, *a, **kw: (_ for _ in ()).throw(PermissionError(errno.EPERM, "denied", str(p)))
        if Path(p) == disk_file
        else orig_lstat(p, *a, **kw),
    )
    denied = probe_vm_sparse_disks(home=home, daemon_used_bytes=None)
    assert len(denied) == 1
    assert denied[0].status == "unavailable"
    assert denied[0].measurement_mode == "unavailable"
    assert denied[0].physical_bytes is None
    assert denied[0].terminal_handoff is None


# --- 2. iCloud FileProvider Pinned Footprint Guidance ---


def test_icloud_pinned_footprint_sums_resident_skips_dataless_and_handles_tcc_eperm(
    rig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mobile = rig.home / "Library/Mobile Documents"
    doc_dir = mobile / "com~apple~CloudDocs/Docs"
    doc_dir.mkdir(parents=True)
    pinned = doc_dir / "pinned.pdf"
    pinned.write_bytes(b"a" * 8192)
    dataless = doc_dir / "cloud_only.mov"
    dataless.write_bytes(b"b" * 16384)

    orig_scandir = probes.os.scandir

    class _WrappedEntry:
        def __init__(self, inner):
            self._inner = inner

        @property
        def name(self):
            return self._inner.name

        def stat(self, *, follow_symlinks=False):
            st = self._inner.stat(follow_symlinks=follow_symlinks)
            if self._inner.name == "cloud_only.mov":
                return _fake_stat_for_blocks(st, blocks=0, size=16384, flags=SF_DATALESS)
            if self._inner.name == "pinned.pdf":
                return _fake_stat_for_blocks(st, blocks=2048, size=1048576, flags=0)
            return st

    class _Ctx:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            return (_WrappedEntry(e) for e in self._inner.__enter__())

        def __exit__(self, *args):
            return self._inner.__exit__(*args)

    monkeypatch.setattr(probes.os, "scandir", lambda fd: _Ctx(orig_scandir(fd)))

    res = probe_icloud_pinned(home=rig.home)
    assert res is not None
    assert res.status == "complete"
    assert res.status_label_ko == "확인됨"
    assert res.resident_bytes == 2048 * 512
    assert res.dataless_skipped_count == 1
    assert "다운로드 항목 제거" in res.guidance_ko
    assert "brctl" not in res.guidance_ko

    # Surface via volume:root SampleDetailPayload -> WatchSubjectSummary.latest_detail
    sampler = SubjectSampler(
        runner=FakeCommandRunner(),
        binary_resolver=lambda name: (_ for _ in ()).throw(FileNotFoundError(name)),
        statvfs_fn=lambda _p: SimpleNamespace(f_frsize=4096, f_blocks=1000, f_bavail=500),
        low_power_probe=lambda: False,
        home=rig.home,
    )
    vol_subj = next(s for s in sampler.list_subjects(rig.config) if s.subject_id == "volume:root")
    assert sampler.sample_subject(vol_subj).detail.icloud_pinned is None
    enabled = rig.config.steward.model_copy(update={"measure_icloud": True})
    sampler.list_subjects(rig.config.model_copy(update={"steward": enabled}))
    vol_sample = sampler.sample_subject(vol_subj)
    assert vol_sample.detail.icloud_pinned is not None
    assert vol_sample.detail.icloud_pinned.resident_bytes == 2048 * 512
    rig.store.record_samples([vol_sample])
    svc = StewardService(config=rig.config, store=rig.store, sampler=sampler, clock=rig.clock)
    summaries = {s.subject_id: s for s in svc.list_subjects()}
    assert summaries["volume:root"].latest_detail is not None
    assert summaries["volume:root"].latest_detail.icloud_pinned is not None
    assert summaries["volume:root"].latest_detail.icloud_pinned.resident_bytes == 2048 * 512

    # TCC EPERM -> honest "권한 필요", resident_bytes=None (never 0 B)
    orig_lstat = probes.os.lstat

    def blocked_lstat(path, *args, **kwargs):
        if Path(path) == mobile:
            raise PermissionError(errno.EPERM, "Operation not permitted", str(path))
        return orig_lstat(path, *args, **kwargs)

    monkeypatch.setattr(probes.os, "lstat", blocked_lstat)
    blocked = probe_icloud_pinned(home=rig.home)
    assert blocked is not None
    assert blocked.status == "permission_required"
    assert blocked.status_label_ko == "권한 필요"
    assert blocked.resident_bytes is None
    assert "다운로드 항목 제거" in blocked.guidance_ko


# --- 3. Static Confirm-First Developer Recipes (pnpm, uv, nix) ---


def test_dev_gc_recipe_parsers_labels_and_subject_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Library/pnpm/store").mkdir(parents=True)
    (tmp_path / ".cache/uv").mkdir(parents=True)

    subjects = {s.subject_id: s for s in build_watch_subjects(DahriConfig(data_dir=tmp_path / ".dahri"), docker_present=False)}
    assert "pnpm_store_prune" in subjects["path:pnpm_store"].recipe_ids
    assert "uv_cache_prune" in subjects["path:uv_cache"].recipe_ids

    for rid in ("pnpm_store_prune", "uv_cache_prune", "nix_collect_garbage"):
        assert rid in RECIPE_LABELS_KO
        assert STEWARD_RECIPE_SPECS[rid].timeout_s == 120.0
        _, note, _ = render_recipe_preview_copy(rid, estimated_reclaim_bytes=None, reversible=False)
        assert "영구 삭제" in note

    assert estimate_preview_bytes("uv_cache_prune", "1244016640\n") == 1244016640
    assert estimate_preview_bytes("uv_cache_prune", "1.5GiB\n") == int(round(1.5 * 1024**3))
    assert estimate_preview_bytes("uv_cache_prune", "0\n") == 0
    assert estimate_preview_bytes("pnpm_store_prune", "/Users/test/Library/pnpm/store/v11\n") is None
    assert estimate_preview_bytes("pnpm_store_prune", "0 files removed") == 0
    assert estimate_preview_bytes("nix_collect_garbage", "would delete:\n/nix/store/abc-foo\n") is None
    assert estimate_preview_bytes("nix_collect_garbage", "12 store paths deleted, 256.00 MiB freed\n") == 256 * 1024**2
    assert estimate_preview_bytes("nix_collect_garbage", "0 store paths deleted, 0 bytes freed\n") == 0


@pytest.mark.parametrize(
    ("recipe_id", "binary_name", "preview_cmd", "preview_stdout", "run_cmd", "run_stdout", "expected_reclaimed"),
    [
        (
            "pnpm_store_prune",
            "pnpm",
            ("/verified/pnpm", "store", "path"),
            "/tmp/pnpm/store/v11\n",
            ("/verified/pnpm", "store", "prune"),
            "Removed 14 files",
            300,
        ),
        (
            "uv_cache_prune",
            "uv",
            ("/verified/uv", "cache", "size", "--output-format", "machine"),
            "500\n",
            ("/verified/uv", "cache", "prune"),
            "Removed 42 entries",
            300,
        ),
        (
            "nix_collect_garbage",
            "nix-collect-garbage",
            ("/verified/nix-collect-garbage", "--dry-run"),
            "would delete the following paths:\n/nix/store/aaaa-pkg\n",
            ("/verified/nix-collect-garbage",),
            "5 store paths deleted, 10.00 MiB freed\n",
            10 * 1024**2,
        ),
    ],
)
async def test_dev_gc_recipe_executor_preview_confirm_run_and_sqlite_roundtrip(
    rig,
    monkeypatch: pytest.MonkeyPatch,
    recipe_id: str,
    binary_name: str,
    preview_cmd: tuple[str, ...],
    preview_stdout: str,
    run_cmd: tuple[str, ...],
    run_stdout: str,
    expected_reclaimed: int,
) -> None:
    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _name: Path(f"/verified/{binary_name}"))
    runner = FakeCommandRunner(
        responses={
            preview_cmd: CmdResult(0, preview_stdout, ""),
            run_cmd: CmdResult(0, run_stdout, ""),
        }
    )
    samples = iter(
        [
            RawSample(
                id="s-before",
                subject_id="path:uv_cache" if recipe_id == "uv_cache_prune" else "path:pnpm_store",
                measured_at=to_utc_iso(rig.clock.now()),
                bytes=500,
                status="complete",
                method="path_walk",
            ),
            RawSample(
                id="s-after",
                subject_id="path:uv_cache" if recipe_id == "uv_cache_prune" else "path:pnpm_store",
                measured_at=to_utc_iso(rig.clock.now()),
                bytes=200,
                status="complete",
                method="path_walk",
            ),
        ]
    )
    ex = RecipeExecutor(
        store=rig.store,
        policy=rig.policy,
        ledger=rig.ledger,
        platform=rig.platform,
        runner=runner,
        clock=rig.clock,
        sample_subject=lambda _sid: next(samples),
    )

    preview = await ex.preview(recipe_id, CleanupRecipePreviewRequest())
    assert preview.available is True
    assert preview.reversible is False
    assert "영구 삭제" in preview.reversibility_note_ko
    assert preview.nonce
    assert tuple(preview.command_preview) == run_cmd

    record = await ex.run(
        recipe_id,
        CleanupRecipeRunRequest(preview_hash=preview.preview_hash, nonce=preview.nonce),
    )
    assert record.status == "succeeded"
    assert record.reclaimed_bytes == expected_reclaimed
    reloaded = rig.store.get_cleanup_run(record.id)
    assert reloaded is not None
    assert reloaded.reclaimed_bytes == expected_reclaimed
    assert runner.calls[-1][2] == 120.0  # 120s bounded timeout for GC recipes

    # Verify compute_reclaimed_bytes handles partial sample cleanly
    assert compute_reclaimed_bytes("uv_cache_prune", before=None, after=None) is None
