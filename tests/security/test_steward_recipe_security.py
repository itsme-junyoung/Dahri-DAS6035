"""Allowlist, confirmed path selection and command environment invariants."""

from pathlib import Path

import pytest

from dahri_core.config import DahriConfig
from dahri_core.errors import (
    SUBCODE_RECIPE_PREVIEW_MISMATCH,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.policy.broker import (
    _FORBIDDEN_RECIPE_ARGS,
    STEWARD_RECIPE_SPECS,
    PolicyBroker,
    recipe_scope_digest,
    simctl_runtime_filters,
)
from dahri_core.ports.platform import SF_DATALESS, InMemoryFakePlatformAdapter
from dahri_core.steward import contracts, probes
from dahri_core.steward.contracts import RecipeNonceStore, compute_paths_digest
from dahri_core.storage.exclusions import is_quarantine_target


@pytest.fixture
def policy(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return PolicyBroker(InMemoryFakePlatformAdapter(), DahriConfig(data_dir=tmp_path / ".dahri"))


def test_only_static_dangling_prune_command_on_local_socket(policy, monkeypatch):
    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _: Path("/verified/docker"))
    monkeypatch.setenv("DOCKER_CONTEXT", "other")
    monkeypatch.setenv("DOCKER_HOST", "tcp://other.invalid:2375")
    local = "unix:///test/isolated.sock"
    monkeypatch.setattr(contracts, "resolve_local_docker_host", lambda: local)
    rid = "docker_image_prune_dangling"
    preview = policy.validate_recipe_preview(rid)
    assert preview.resolved_argv == (
        "/verified/docker",
        "images",
        "--filter",
        "dangling=true",
        "--format",
        "{{.Size}}",
    )
    ns = RecipeNonceStore()
    nonce, _ = ns.mint(
        recipe_id=rid,
        preview_hash="h",
        paths_digest=recipe_scope_digest(
            ("/verified/docker", "image", "prune", "--force"), preview.env
        ),
    )
    kwargs = dict(nonce=nonce, preview_hash="h", nonce_store=ns)
    with pytest.raises(PolicyDeniedError) as unknown:
        policy.validate_recipe_run("other", **kwargs)
    assert unknown.value.details["subcode"] == "E_RECIPE_NOT_ALLOWLISTED"
    with pytest.raises(ValidationDahriError) as forbidden:
        policy.validate_recipe_run(rid, paths=["/tmp"], **kwargs)
    assert forbidden.value.details["subcode"] == "E_RECIPE_PATHS_FORBIDDEN"
    monkeypatch.setattr(contracts, "resolve_local_docker_host", lambda: "unix:///different.sock")
    with pytest.raises(ToctouAnchorDriftError) as changed:
        policy.validate_recipe_run(rid, **kwargs)
    assert changed.value.details["subcode"] == SUBCODE_RECIPE_PREVIEW_MISMATCH
    monkeypatch.setattr(contracts, "resolve_local_docker_host", lambda: local)
    cmd = policy.validate_recipe_run(rid, **kwargs)
    assert cmd.resolved_argv == ("/verified/docker", "image", "prune", "--force")
    assert cmd.env["DOCKER_HOST"] == local and "DOCKER_CONTEXT" not in cmd.env


def test_only_previewed_selection_consumes_nonce(policy, tmp_path):
    first = str(tmp_path / ".cache/uv/first")
    second = str(tmp_path / ".cache/uv/second")
    ns = RecipeNonceStore()
    rid = "path_quarantine"
    nonce, _ = ns.mint(recipe_id=rid, preview_hash="h", paths_digest=compute_paths_digest([first]))
    kwargs = dict(preview_hash="h", nonce=nonce, nonce_store=ns)
    with pytest.raises(ValidationDahriError) as required:
        policy.validate_recipe_run(rid, **kwargs)
    assert required.value.details["subcode"] == "E_RECIPE_PATHS_REQUIRED"
    with pytest.raises(PolicyDeniedError):
        policy.validate_recipe_run(rid, paths=[str(tmp_path / ".cache/uv")], **kwargs)
    with pytest.raises(ToctouAnchorDriftError) as mismatch:
        policy.validate_recipe_run(rid, paths=[second], **kwargs)
    assert mismatch.value.details["subcode"] == "E_RECIPE_PREVIEW_MISMATCH"
    assert policy.validate_recipe_run(rid, paths=[first], **kwargs).canonical_paths == (first,)
    with pytest.raises(ToctouAnchorDriftError) as replay:
        policy.validate_recipe_run(rid, paths=[first], **kwargs)
    assert replay.value.details["subcode"] == "E_RECIPE_NONCE_INVALID"


def test_keep_all_roots_and_redirected_folders_in_place(policy, tmp_path):
    caches = tmp_path / "Library/Caches"
    caches.mkdir(parents=True)
    project = caches / "watched"
    project.mkdir()
    redirected = tmp_path / "Documents"
    redirected.mkdir()
    (caches / "alias").symlink_to(redirected)
    roots = [caches, project]
    assert is_quarantine_target(project / "tmp", roots)
    assert not is_quarantine_target(caches, roots)
    assert not is_quarantine_target(project, roots)
    assert not is_quarantine_target(caches / "alias/item", roots)
    with pytest.raises(ValidationDahriError):
        policy.validate_recipe_preview(
            "path_quarantine", paths=[str(project), str(project / "tmp")]
        )


@pytest.mark.parametrize("name", ["docker", "brew", "pnpm", "uv", "nix-collect-garbage"])
def test_verified_canonical_binary_after_one_trusted_link(tmp_path, monkeypatch, name):
    target = tmp_path / "vendor/bin" / name
    target.parent.mkdir(parents=True)
    target.touch(mode=0o755)
    link = tmp_path / name
    link.symlink_to(target)
    monkeypatch.setitem(contracts._BINARY_ENTRYPOINTS, name, (str(link),))
    monkeypatch.setitem(contracts._BINARY_CANONICAL_EXACT, name, frozenset({str(target)}))
    assert contracts.resolve_verified_binary(name) == target
    target.chmod(0o777)
    with pytest.raises(PolicyDeniedError) as untrusted:
        contracts.resolve_verified_binary(name)
    assert untrusted.value.details["subcode"] == "E_RECIPE_BINARY_UNTRUSTED"


@pytest.mark.parametrize(
    ("recipe_id", "binary_name", "expected_preview_tail", "expected_run_tail"),
    [
        ("pnpm_store_prune", "pnpm", ("store", "path"), ("store", "prune")),
        (
            "uv_cache_prune",
            "uv",
            ("cache", "size", "--output-format", "machine"),
            ("cache", "prune"),
        ),
        ("nix_collect_garbage", "nix-collect-garbage", ("--dry-run",), ()),
    ],
)
def test_dev_gc_recipes_static_allowlist_timeout_and_nonce_security(
    policy,
    monkeypatch,
    recipe_id,
    binary_name,
    expected_preview_tail,
    expected_run_tail,
):
    fake_bin = Path(f"/verified/{binary_name}")
    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _name: fake_bin)
    assert STEWARD_RECIPE_SPECS[recipe_id].timeout_s == 120.0

    preview = policy.validate_recipe_preview(recipe_id)
    assert preview.resolved_argv == (str(fake_bin), *expected_preview_tail)
    assert preview.env["LC_ALL"] == "C"
    assert "DOCKER_HOST" not in preview.env

    with pytest.raises(ValidationDahriError) as forbidden_paths:
        policy.validate_recipe_preview(recipe_id, paths=["/tmp/anything"])
    assert forbidden_paths.value.details["subcode"] == "E_RECIPE_PATHS_FORBIDDEN"

    with pytest.raises(ValidationDahriError) as forbidden_ids:
        policy.validate_recipe_preview(recipe_id, cache_ids=["abc123"])
    assert forbidden_ids.value.param == "cache_ids"

    run_argv = (str(fake_bin), *expected_run_tail)
    ns = RecipeNonceStore()
    nonce, _ = ns.mint(
        recipe_id=recipe_id,
        preview_hash="h-gc",
        paths_digest=recipe_scope_digest(run_argv, preview.env),
    )

    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _name: Path(f"/other/{binary_name}"))
    with pytest.raises(ToctouAnchorDriftError) as drifted:
        policy.validate_recipe_run(recipe_id, preview_hash="h-gc", nonce=nonce, nonce_store=ns)
    assert drifted.value.details["subcode"] == SUBCODE_RECIPE_PREVIEW_MISMATCH

    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _name: fake_bin)
    validated = policy.validate_recipe_run(recipe_id, preview_hash="h-gc", nonce=nonce, nonce_store=ns)
    assert validated.resolved_argv == run_argv
    assert validated.timeout_s == 120.0

    with pytest.raises(ToctouAnchorDriftError) as replay:
        policy.validate_recipe_run(recipe_id, preview_hash="h-gc", nonce=nonce, nonce_store=ns)
    assert replay.value.details["subcode"] == "E_RECIPE_NONCE_INVALID"


def test_vm_sparse_and_icloud_probes_reject_symlinks_and_skip_dataless(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "secret.raw"
    outside.write_bytes(b"secret")

    docker_raw = home / "Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw"
    docker_raw.parent.mkdir(parents=True)
    docker_raw.symlink_to(outside)

    disks = probes.probe_vm_sparse_disks(home=home, daemon_used_bytes=1024)
    assert len(disks) == 1
    assert disks[0].status == "unavailable"
    assert disks[0].reason == "symlink_rejected"
    assert disks[0].terminal_handoff is None

    # SF_DATALESS placeholder in iCloud Mobile Documents must never be opened/materialized
    mobile = home / "Library/Mobile Documents/com~apple~CloudDocs"
    mobile.mkdir(parents=True)
    resident = mobile / "local.bin"
    resident.write_bytes(b"hello")
    placeholder = mobile / "evicted.bin"
    placeholder.write_bytes(b"x" * 4096)

    orig_scandir = probes.os.scandir

    class _FakeStat:
        def __init__(self, real_st, flags=0):
            self._real = real_st
            self.st_flags = flags

        def __getattr__(self, item):
            return getattr(self._real, item)

    class _FakeEntry:
        def __init__(self, real_entry):
            self._entry = real_entry

        @property
        def name(self):
            return self._entry.name

        def stat(self, *, follow_symlinks=False):
            st = self._entry.stat(follow_symlinks=follow_symlinks)
            flags = SF_DATALESS if self._entry.name == "evicted.bin" else 0
            return _FakeStat(st, flags=flags)

    class _FakeScanCtx:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            ctx = self._inner.__enter__()
            return (_FakeEntry(e) for e in ctx)

        def __exit__(self, *args):
            return self._inner.__exit__(*args)

    monkeypatch.setattr(probes.os, "scandir", lambda fd: _FakeScanCtx(orig_scandir(fd)))
    orig_open = probes.os.open

    def guarded_open(path, *args, **kwargs):
        if "evicted.bin" in str(path):
            raise AssertionError(f"must not open dataless file: {path}")
        return orig_open(path, *args, **kwargs)

    monkeypatch.setattr(probes.os, "open", guarded_open)

    res = probes.probe_icloud_pinned(home=home)
    assert res is not None
    assert res.status == "complete"
    assert res.dataless_skipped_count == 1
    assert res.resident_bytes == (resident.stat().st_blocks * 512)


def test_simctl_runtime_delete_security_uuid_validation_and_forbidden_all(policy, monkeypatch):
    assert "all" in _FORBIDDEN_RECIPE_ARGS
    fake_xcrun = Path("/usr/bin/xcrun")
    monkeypatch.setattr(contracts, "resolve_verified_binary", lambda _name: fake_xcrun)

    u1 = "11111111-2222-3333-4444-555555555555"
    u2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

    # Preview decouples `list -j` (never receives UUID args) from bound_run_argv
    prev_empty = policy.validate_recipe_preview("simctl_runtime_delete", cache_ids=[])
    assert prev_empty.resolved_argv == (str(fake_xcrun), "simctl", "runtime", "list", "-j")
    assert prev_empty.bound_run_argv == ()

    prev_selected = policy.validate_recipe_preview("simctl_runtime_delete", cache_ids=[u2, u1])
    assert prev_selected.resolved_argv == (str(fake_xcrun), "simctl", "runtime", "list", "-j")
    assert prev_selected.bound_run_argv == (
        str(fake_xcrun),
        "simctl",
        "runtime",
        "delete",
        u1.upper(),
        u2.upper(),
    )

    # Rejects "all", non-UUIDs, duplicates (case-insensitive), >20 IDs, and paths
    for bad_ids in (["all"], ["not-a-uuid"], [u1.lower(), u1.upper()], [f"{i:08x}-0000-0000-0000-000000000000" for i in range(21)]):
        with pytest.raises(ValidationDahriError):
            simctl_runtime_filters("simctl_runtime_delete", bad_ids, require_non_empty=False)

    with pytest.raises(ValidationDahriError):
        policy.validate_recipe_preview("simctl_runtime_delete", paths=["/tmp/foo"])

    ns = RecipeNonceStore()
    nonce, _ = ns.mint(
        recipe_id="simctl_runtime_delete",
        preview_hash="h-simctl",
        paths_digest=recipe_scope_digest(prev_selected.bound_run_argv, prev_selected.env),
    )

    # Empty cache_ids on run must be rejected without consuming nonce
    with pytest.raises(ValidationDahriError):
        policy.validate_recipe_run(
            "simctl_runtime_delete", preview_hash="h-simctl", nonce=nonce, nonce_store=ns, cache_ids=[]
        )

    # Swapping to a different UUID must fail TOCTOU scope digest check
    with pytest.raises(ToctouAnchorDriftError) as drift:
        policy.validate_recipe_run(
            "simctl_runtime_delete",
            preview_hash="h-simctl",
            nonce=nonce,
            nonce_store=ns,
            cache_ids=[u1],
        )
    assert drift.value.details["subcode"] == SUBCODE_RECIPE_PREVIEW_MISMATCH

    # Exact match succeeds once and blocks replay
    validated = policy.validate_recipe_run(
        "simctl_runtime_delete",
        preview_hash="h-simctl",
        nonce=nonce,
        nonce_store=ns,
        cache_ids=[u2, u1],
    )
    assert validated.resolved_argv == prev_selected.bound_run_argv
    with pytest.raises(ToctouAnchorDriftError) as replay:
        policy.validate_recipe_run(
            "simctl_runtime_delete",
            preview_hash="h-simctl",
            nonce=nonce,
            nonce_store=ns,
            cache_ids=[u1, u2],
        )
    assert replay.value.details["subcode"] == "E_RECIPE_NONCE_INVALID"
