"""Wave 3 unit tests: `simctl_runtime_delete` recipe and Docker-independent VM/Tart probes."""

from __future__ import annotations

import errno
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import ToctouAnchorDriftError
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.policy.broker import STEWARD_RECIPE_SPECS, PolicyBroker
from dahri_core.ports.platform import SF_DATALESS, InMemoryFakePlatformAdapter
from dahri_core.schemas import CleanupRecipePreviewRequest, CleanupRecipeRunRequest
from dahri_core.steward import contracts, probes
from dahri_core.steward.contracts import CmdResult, FakeClock, FakeCommandRunner
from dahri_core.steward.copy_ko import RECIPE_LABELS_KO, subject_label_ko
from dahri_core.steward.probes import (
    probe_docker,
    probe_vm_sparse_disks,
    vm_sparse_disks_present,
)
from dahri_core.steward.recipes import RECIPE_SUBJECTS, RecipeExecutor, parse_simctl_runtimes
from dahri_core.steward.sampler import SubjectSampler
from dahri_core.steward.service import StewardService
from dahri_core.steward.store import SqliteStewardStore
from dahri_core.steward.subjects import build_watch_subjects

GIB = 1024**3
UUID_1 = "11111111-2222-3333-4444-555555555555"
UUID_2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
UUID_BOOTED = "99999999-8888-7777-6666-555555555555"
UUID_SYSTEM = "00000000-1111-2222-3333-444444444444"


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
    clock = FakeClock(datetime(2026, 12, 15, 11, 0, tzinfo=UTC))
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


# --- 1. `simctl_runtime_delete` tests ---


def test_parse_simctl_runtimes_filters_booted_and_non_deletable_with_optional_fields() -> None:
    payload = {
        UUID_1.lower(): {
            "identifier": UUID_1,
            "platformIdentifier": "com.apple.platform.iphonesimulator",
            "version": "18.0",
            "build": "22A3351",
            "sizeBytes": 7 * GIB,
            "lastUsedAt": "2026-10-01T12:00:00Z",
            "state": "Ready",
            "deletable": True,
        },
        UUID_2: {
            # Apple sometimes omits sizeBytes, lastUsedAt, state
            "platformIdentifier": "com.apple.platform.xrsimulator",
            "version": "2.0",
            "deletable": True,
        },
        UUID_BOOTED: {
            "platformIdentifier": "com.apple.platform.iphonesimulator",
            "version": "18.1",
            "sizeBytes": 5 * GIB,
            "state": "Booted",
            "deletable": True,
        },
        UUID_SYSTEM: {
            "platformIdentifier": "com.apple.platform.iphonesimulator",
            "version": "17.5",
            "sizeBytes": 6 * GIB,
            "state": "Ready",
            "deletable": False,
        },
        "not-a-uuid": {
            "deletable": True,
            "state": "Ready",
            "sizeBytes": 1234,
        },
    }
    items = parse_simctl_runtimes(json.dumps(payload))
    assert [it.path for it in items] == [UUID_1.upper(), UUID_2.upper()]
    assert items[0].bytes == 7 * GIB
    assert items[0].subtitle_ko == "iOS 18.0 (22A3351)"
    assert items[0].badge_ko == "Ready"
    assert items[0].last_used_at == "2026-10-01T12:00:00Z"
    assert items[0].eligible is True
    assert items[1].bytes == 0
    assert items[1].subtitle_ko == "visionOS 2.0"
    assert items[1].last_used_at is None
    assert items[1].eligible is True
    assert parse_simctl_runtimes("invalid-json") == []


async def test_simctl_runtime_delete_preview_nonce_and_run_receipt(
    rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "simctl_runtime_delete" in RECIPE_LABELS_KO
    assert "simctl_runtime_delete" not in RECIPE_SUBJECTS
    assert STEWARD_RECIPE_SPECS["simctl_runtime_delete"].timeout_s == 120.0
    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _n: Path("/usr/bin/xcrun"))

    list_json = json.dumps(
        {
            UUID_1: {
                "platformIdentifier": "com.apple.platform.iphonesimulator",
                "version": "18.0",
                "build": "22A3351",
                "sizeBytes": 5 * GIB,
                "state": "Ready",
                "deletable": True,
            },
            UUID_2: {
                # sizeBytes omitted -> 0 bytes, still must mint nonce when explicitly selected!
                "platformIdentifier": "com.apple.platform.watchsimulator",
                "version": "11.0",
                "state": "Ready",
                "deletable": True,
            },
            UUID_BOOTED: {
                "platformIdentifier": "com.apple.platform.iphonesimulator",
                "version": "18.1",
                "sizeBytes": 4 * GIB,
                "state": "Booted",
                "deletable": True,
            },
        }
    )

    list_calls = 0

    def handler(argv, _env, _timeout, _max_bytes):
        nonlocal list_calls
        if list(argv) == ["/usr/bin/xcrun", "simctl", "runtime", "list", "-j"]:
            list_calls += 1
            if list_calls <= 5:
                return CmdResult(0, list_json, "")
            return CmdResult(0, json.dumps({UUID_BOOTED: {"state": "Booted", "deletable": True}}), "")
        if list(argv) == ["/usr/bin/xcrun", "simctl", "runtime", "delete", UUID_1.upper(), UUID_2.upper()]:
            return CmdResult(0, "Deleted", "")
        raise AssertionError(f"Unexpected argv: {argv}")

    ex = RecipeExecutor(
        store=rig.store,
        policy=rig.policy,
        ledger=rig.ledger,
        platform=rig.platform,
        runner=FakeCommandRunner(handler=handler),
        clock=rig.clock,
    )

    # 1. Empty cache_ids returns eligible items with nonce="" (empty confirm cannot run)
    initial = await ex.preview("simctl_runtime_delete", CleanupRecipePreviewRequest(cache_ids=[]))
    assert initial.available is True
    assert initial.nonce == ""
    assert initial.command_preview == []
    assert [it.path for it in initial.preview_items] == [UUID_1.upper(), UUID_2.upper()]

    # 2. Selecting a Booted or nonexistent runtime fails unavailable
    bad_sel = await ex.preview("simctl_runtime_delete", CleanupRecipePreviewRequest(cache_ids=[UUID_BOOTED]))
    assert bad_sel.available is False
    assert bad_sel.nonce == ""

    # 3. Selecting only 0-byte runtime (omitted sizeBytes) MUST still mint nonce
    zero_sel = await ex.preview("simctl_runtime_delete", CleanupRecipePreviewRequest(cache_ids=[UUID_2.lower()]))
    assert zero_sel.available is True
    assert zero_sel.estimated_reclaim_bytes == 0
    assert zero_sel.nonce
    assert zero_sel.command_preview == ["/usr/bin/xcrun", "simctl", "runtime", "delete", UUID_2.upper()]

    # 4. Selecting both UUID_1 and UUID_2 -> run succeeds and persists SIMCTL_RECLAIM_RECEIPT
    prev = await ex.preview(
        "simctl_runtime_delete", CleanupRecipePreviewRequest(cache_ids=[UUID_2.lower(), UUID_1.lower()])
    )
    assert prev.available is True
    assert prev.nonce
    assert prev.estimated_reclaim_bytes == 5 * GIB
    assert prev.command_preview == ["/usr/bin/xcrun", "simctl", "runtime", "delete", UUID_1.upper(), UUID_2.upper()]

    # Switching UUID on run must fail TOCTOU check
    with pytest.raises(ToctouAnchorDriftError):
        await ex.run(
            "simctl_runtime_delete",
            CleanupRecipeRunRequest(
                preview_hash=prev.preview_hash,
                nonce=prev.nonce,
                cache_ids=[UUID_1],
            ),
        )

    rec = await ex.run(
        "simctl_runtime_delete",
        CleanupRecipeRunRequest(
            preview_hash=prev.preview_hash,
            nonce=prev.nonce,
            cache_ids=[UUID_1, UUID_2],
        ),
    )
    assert rec.status == "succeeded"
    assert rec.reclaimed_bytes == 5 * GIB
    assert f"SIMCTL_RECLAIM_RECEIPT:{5 * GIB}" in rec.output_tail_redacted
    reloaded = rig.store.get_cleanup_run(rec.id)
    assert reloaded is not None
    assert reloaded.status == "succeeded"
    assert reloaded.reclaimed_bytes == 5 * GIB


async def test_simctl_runtime_delete_partial_failure_records_failed_and_reclaimed_bytes(
    rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _n: Path("/usr/bin/xcrun"))
    pre_json = json.dumps(
        {
            UUID_1: {"sizeBytes": 4 * GIB, "state": "Ready", "deletable": True},
            UUID_2: {"sizeBytes": 3 * GIB, "state": "Ready", "deletable": True},
        }
    )
    post_json = json.dumps(
        {
            UUID_2: {"sizeBytes": 3 * GIB, "state": "Booted", "deletable": True},
        }
    )
    list_calls = 0

    def handler(argv, _env, _timeout, _max_bytes):
        nonlocal list_calls
        if list(argv) == ["/usr/bin/xcrun", "simctl", "runtime", "list", "-j"]:
            list_calls += 1
            return CmdResult(0, pre_json if list_calls <= 2 else post_json, "")
        if list(argv) == ["/usr/bin/xcrun", "simctl", "runtime", "delete", UUID_1.upper(), UUID_2.upper()]:
            return CmdResult(1, "", f"Failed to delete {UUID_2}: runtime is booted")
        raise AssertionError(f"Unexpected argv: {argv}")

    ex = RecipeExecutor(
        store=rig.store,
        policy=rig.policy,
        ledger=rig.ledger,
        platform=rig.platform,
        runner=FakeCommandRunner(handler=handler),
        clock=rig.clock,
    )
    prev = await ex.preview("simctl_runtime_delete", CleanupRecipePreviewRequest(cache_ids=[UUID_1, UUID_2]))
    assert prev.nonce
    rec = await ex.run(
        "simctl_runtime_delete",
        CleanupRecipeRunRequest(preview_hash=prev.preview_hash, nonce=prev.nonce, cache_ids=[UUID_1, UUID_2]),
    )
    assert rec.status == "failed"
    assert rec.reclaimed_bytes == 4 * GIB
    assert "2개 중 1개 런타임을 삭제했고, 1개는" in rec.summary_ko
    assert f"SIMCTL_RECLAIM_RECEIPT:{4 * GIB}" in rec.output_tail_redacted

    reloaded = rig.store.get_cleanup_run(rec.id)
    assert reloaded is not None
    assert reloaded.status == "failed"
    assert reloaded.reclaimed_bytes == 4 * GIB


# --- 2. Docker-CLI-Independent VM & Tart Probes ---


def test_vm_probes_work_without_docker_cli_dedup_inodes_and_measure_tart_oci_cache(
    rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = rig.home
    # OrbStack two paths pointing to the same hardlinked file -> must NOT double-count!
    orb_primary = home / "OrbStack/data/data.img"
    orb_dot = home / ".orbstack/data/data.img"
    orb_primary.parent.mkdir(parents=True)
    orb_dot.parent.mkdir(parents=True)
    orb_primary.write_bytes(b"orb-disk")
    os.link(orb_primary, orb_dot)

    # Colima `_lima` and `.colima/default/diffdisk` hardlinked -> must deduplicate AND skip `_lima` as profile!
    colima_lima = home / ".colima/_lima/colima/diffdisk"
    colima_direct = home / ".colima/default/diffdisk"
    colima_lima.parent.mkdir(parents=True)
    colima_direct.parent.mkdir(parents=True)
    colima_lima.write_bytes(b"colima-disk")
    os.link(colima_lima, colima_direct)

    # Tart VM + OCI cache (>= 1 GiB)
    tart_disk = home / ".tart/vms/sonoma-dev/disk.img"
    tart_disk.parent.mkdir(parents=True)
    tart_disk.write_bytes(b"tart-disk")
    tart_oci = home / ".tart/cache/OCIs/ghcr.io/cirruslabs/macos/blob"
    tart_oci.parent.mkdir(parents=True)
    tart_oci.write_bytes(b"oci-blob")

    orig_fstat = probes.os.fstat

    def fake_fstat(fd: int):
        st = orig_fstat(fd)
        # Keep real dev/ino for dedup!
        return _fake_stat_for_blocks(st, blocks=(12 * GIB) // 512, size=64 * GIB)

    monkeypatch.setattr(probes.os, "fstat", fake_fstat)

    # Mock scandir inside Tart OCI cache to report 2 GiB physical size
    orig_scandir = probes.os.scandir

    class _WrappedEntry:
        def __init__(self, inner):
            self._inner = inner

        @property
        def name(self):
            return self._inner.name

        @property
        def path(self):
            return self._inner.path

        def stat(self, *, follow_symlinks=False):
            st = self._inner.stat(follow_symlinks=follow_symlinks)
            if self._inner.name == "blob":
                return _fake_stat_for_blocks(st, blocks=(2 * GIB) // 512, size=2 * GIB)
            return st

    class _ScanCtx:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            return (_WrappedEntry(e) for e in self._inner.__enter__())

        def __exit__(self, *args):
            return self._inner.__exit__(*args)

    def wrapped_scandir(target):
        ctx = orig_scandir(target)
        return _ScanCtx(ctx)

    monkeypatch.setattr(probes.os, "scandir", wrapped_scandir)

    assert vm_sparse_disks_present(home=home) is True

    # Docker CLI completely missing -> probe_docker still measures VM & Tart disks!
    outcome = probe_docker(
        FakeCommandRunner(),
        binary_resolver=lambda name: (_ for _ in ()).throw(FileNotFoundError(name)),
        home=home,
    )
    assert outcome.bytes is None
    disks = outcome.detail.vm_sparse_disks
    # Only 3 distinct disks (OrbStack deduped, Colima deduped, Tart)
    assert len(disks) == 3
    by_vendor = {d.vendor: d for d in disks}
    assert set(by_vendor) == {"orbstack", "colima", "tart"}

    for _vendor, entry in by_vendor.items():
        assert entry.status == "partial"
        assert entry.measurement_mode == "standalone_physical"
        assert entry.physical_bytes == 12 * GIB
        assert entry.logical_bytes == 64 * GIB
        assert entry.daemon_used_bytes is None
        assert entry.sparse_waste_bytes is None
        assert entry.terminal_handoff is not None

    assert by_vendor["orbstack"].terminal_handoff.command == "orb run sudo fstrim -av"
    assert by_vendor["colima"].terminal_handoff.command == "colima ssh -- sudo fstrim -av"
    assert by_vendor["tart"].extra_cache_bytes == 2 * GIB
    assert by_vendor["tart"].extra_cache_path == str(home / ".tart/cache/OCIs")
    assert by_vendor["tart"].terminal_handoff.command == "tart prune --entries=caches && tart delete sonoma-dev"

    # Subjects & sampler without Docker CLI use dynamic label "컨테이너 · 가상 머신"
    subjects = {
        s.subject_id: s
        for s in build_watch_subjects(rig.config, docker_present=False, vm_disks_present=True, home=home)
    }
    assert "app:docker" in subjects
    assert subjects["app:docker"].label_ko == "컨테이너 · 가상 머신"
    assert subjects["app:docker"].recipe_ids == ()
    assert subject_label_ko("app:docker", docker_installed=False) == "컨테이너 · 가상 머신"

    sampler = SubjectSampler(
        runner=FakeCommandRunner(),
        binary_resolver=lambda name: (_ for _ in ()).throw(FileNotFoundError(name)),
        statvfs_fn=lambda _p: SimpleNamespace(f_frsize=4096, f_blocks=1000, f_bavail=500),
        low_power_probe=lambda: False,
        home=home,
    )
    subj_map = {s.subject_id: s for s in sampler.list_subjects(rig.config)}
    assert subj_map["app:docker"].label_ko == "컨테이너 · 가상 머신"
    sample = sampler.sample_subject(subj_map["app:docker"])
    assert len(sample.detail.vm_sparse_disks) == 3
    rig.store.record_samples([sample])
    svc = StewardService(config=rig.config, store=rig.store, sampler=sampler, clock=rig.clock)
    summaries = {s.subject_id: s for s in svc.list_subjects()}
    assert summaries["app:docker"].label_ko == "컨테이너 · 가상 머신"


def test_vm_probe_rejects_unsafe_vm_names_for_handoff_and_triggers_tart_oci_cache_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    # Unsafe Lima/Tart VM names must NOT produce shell handoff commands!
    unsafe_lima = home / ".lima/bad;id/diffdisk"
    unsafe_tart = home / ".tart/vms/evil$(whoami)/disk.img"
    safe_tart = home / ".tart/vms/small-vm/disk.img"
    for p in (unsafe_lima, unsafe_tart, safe_tart):
        p.parent.mkdir(parents=True)
        p.write_bytes(b"img")

    tart_oci = home / ".tart/cache/OCIs/layer.tar"
    tart_oci.parent.mkdir(parents=True)
    tart_oci.write_bytes(b"oci")

    orig_fstat = probes.os.fstat
    monkeypatch.setattr(
        probes.os,
        "fstat",
        lambda fd: _fake_stat_for_blocks(orig_fstat(fd), blocks=(2 * GIB) // 512, size=20 * GIB),
    )
    # Only unsafe_lima / unsafe_tart exceed 10 GiB -> handoff must be None!
    # Wait: test threshold=1 GiB so unsafe ones trigger threshold check and verify name regex blocks them,
    # while safe_tart (with 2 GiB disk, threshold 10 GiB, OCI cache 2 GiB) triggers OCI cache handoff!
    orig_scandir = probes.os.scandir

    class _WrappedEntry:
        def __init__(self, inner):
            self._inner = inner

        @property
        def name(self):
            return self._inner.name

        @property
        def path(self):
            return self._inner.path

        def stat(self, *, follow_symlinks=False):
            st = self._inner.stat(follow_symlinks=follow_symlinks)
            if self._inner.name == "layer.tar":
                return _fake_stat_for_blocks(st, blocks=(2 * GIB) // 512, size=2 * GIB)
            return st

    class _ScanCtx:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            return (_WrappedEntry(e) for e in self._inner.__enter__())

        def __exit__(self, *args):
            return self._inner.__exit__(*args)

    monkeypatch.setattr(probes.os, "scandir", lambda target: _ScanCtx(orig_scandir(target)))

    entries = probe_vm_sparse_disks(home=home, daemon_used_bytes=None, waste_threshold_bytes=10 * GIB)
    by_path = {e.disk_path: e for e in entries}
    assert by_path[str(unsafe_lima)].terminal_handoff is None
    assert by_path[str(unsafe_tart)].terminal_handoff is None
    # First valid tart entry got OCI cache -> even though small-vm is 2 GiB < 10 GiB, OCI cache >= 1 GiB triggers handoff!
    # Note: unsafe_tart sorts alphabetically before safe_tart (`evil` < `small-vm`), so check whichever tart got extra_cache_bytes:
    tart_entries = [e for e in entries if e.vendor == "tart"]
    with_cache = next(e for e in tart_entries if e.extra_cache_bytes is not None)
    assert with_cache.extra_cache_bytes == 2 * GIB
    if with_cache.disk_path == str(unsafe_tart):
        assert with_cache.terminal_handoff is None  # unsafe name blocked even with OCI cache!
    else:
        assert with_cache.terminal_handoff is not None
        assert with_cache.terminal_handoff.command == "tart prune --entries=caches"

    # Also verify unsafe Lima name blocked even when phys >= threshold
    entries_low_thresh = probe_vm_sparse_disks(home=home, daemon_used_bytes=None, waste_threshold_bytes=1 * GIB)
    by_path_low = {e.disk_path: e for e in entries_low_thresh}
    assert by_path_low[str(unsafe_lima)].terminal_handoff is None
    assert by_path_low[str(unsafe_tart)].terminal_handoff is None
    assert by_path_low[str(safe_tart)].terminal_handoff is not None


def test_vm_probe_reports_unavailable_on_dataless_or_permission_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    disk = home / ".tart/vms/cloud-vm/disk.img"
    disk.parent.mkdir(parents=True)
    disk.write_bytes(b"placeholder")

    orig_lstat = probes.os.lstat

    def dataless_lstat(path, *args, **kwargs):
        st = orig_lstat(path, *args, **kwargs)
        if Path(path) == disk:
            return _fake_stat_for_blocks(st, blocks=0, size=100, flags=SF_DATALESS)
        return st

    monkeypatch.setattr(probes.os, "lstat", dataless_lstat)
    res_dataless = probe_vm_sparse_disks(home=home)
    assert len(res_dataless) == 1
    assert res_dataless[0].status == "unavailable"
    assert res_dataless[0].measurement_mode == "unavailable"
    assert res_dataless[0].physical_bytes is None

    def eperm_lstat(path, *args, **kwargs):
        if Path(path) == disk:
            raise PermissionError(errno.EPERM, "Operation not permitted", str(path))
        return orig_lstat(path, *args, **kwargs)

    monkeypatch.setattr(probes.os, "lstat", eperm_lstat)
    res_perm = probe_vm_sparse_disks(home=home)
    assert len(res_perm) == 1
    assert res_perm[0].status == "unavailable"
    assert res_perm[0].measurement_mode == "unavailable"
    assert res_perm[0].reason == "permission_denied"
    assert res_perm[0].physical_bytes is None


def test_resolve_local_docker_host_supports_orbstack_and_colima_sockets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import socket

    home = tmp_path / "h"
    orb_sock = home / ".orbstack/run/docker.sock"
    orb_sock.parent.mkdir(parents=True)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        monkeypatch.chdir(orb_sock.parent)
        srv.bind("docker.sock")
        monkeypatch.setenv("HOME", str(home))
        resolved = contracts.resolve_local_docker_host()
        assert resolved == f"unix://{os.path.realpath(orb_sock)}"
    finally:
        srv.close()
