"""Unit and integration tests for multi-runtime AI weight inventory & APFS CoW dedup (Issue #186)."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from dahri_core.adapters.macos_platform import MacOSPlatformAdapter, find_helper_binary
from dahri_core.api.app import DahriAppState, create_app
from dahri_core.cli.main import app as cli_app
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import (
    SUBCODE_ACTIVE_HANDLE,
    SUBCODE_TOKEN_INVALID,
    InternalDahriError,
    PolicyDeniedError,
    ToctouAnchorDriftError,
)
from dahri_core.maintenance.ai_weights import (
    MIN_WEIGHT_BYTES,
    SHARED_BADGE_KO,
    execute_ai_cow_dedup,
    plan_ai_cow_dedup,
    scan_ai_weights_inventory,
)
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.schemas import (
    AiWeightCowPlanRequest,
    MaintenanceExecuteRequest,
)
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import SF_DATALESS, InMemoryFakePlatformAdapter

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


@dataclass
class _FakeRunner:
    lsof_stdout: str = ""
    lsof_returncode: int = 1
    ps_stdout: str = "launchd\n"
    ps_returncode: int = 0

    def run(
        self,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        timeout_s: float = 5.0,
        timeout_seconds: float | None = None,
        max_output_bytes: int = 1024 * 1024,
    ) -> SimpleNamespace:
        del env, timeout_s, timeout_seconds, max_output_bytes
        if argv and "lsof" in argv[0]:
            return SimpleNamespace(
                returncode=self.lsof_returncode,
                stdout=self.lsof_stdout,
                stderr="",
                timed_out=False,
            )
        return SimpleNamespace(
            returncode=self.ps_returncode,
            stdout=self.ps_stdout,
            stderr="",
            timed_out=False,
        )


def _make_state(
    tmp_path: Path,
    *,
    runner: _FakeRunner | None = None,
) -> DahriAppState:
    data_dir = tmp_path / "dahri-data"
    cfg = DahriConfig(data_dir=data_dir)
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    inference = FakeInferenceAdapter()
    active_runner = runner or _FakeRunner()
    app = create_app(
        config=cfg,
        platform=platform,
        inference=inference,
        session_token="test-token",
    )
    state: DahriAppState = app.state.dahri
    state.handle_guard = ActiveHandleGuard(runner=active_runner, uid_provider=lambda: 501)  # type: ignore[arg-type]
    return state


def _gguf_payload(size: int = MIN_WEIGHT_BYTES + 4096, *, seed: int = 7) -> bytes:
    header = b"GGUF" + bytes([seed & 0xFF]) * 60
    body = bytes([(i * 17 + seed) & 0xFF for i in range(2048)])
    repeat_count = (size - len(header)) // len(body) + 1
    return (header + (body * repeat_count))[:size]


def _safetensors_payload(size: int = MIN_WEIGHT_BYTES + 4096, *, seed: int = 9) -> bytes:
    meta = b'{"weight":{"dtype":"F16"}}'
    prefix = len(meta).to_bytes(8, "little") + meta
    body = bytes([(i * 13 + seed) & 0xFF for i in range(2048)])
    repeat_count = (size - len(prefix)) // len(body) + 1
    return (prefix + (body * repeat_count))[:size]


def _setup_multi_runtime_home(home: Path) -> dict[str, Path]:
    ollama_root = home / ".ollama" / "models"
    (ollama_root / "blobs").mkdir(parents=True)
    (ollama_root / "manifests" / "registry.ollama.ai" / "library" / "qwen3").mkdir(parents=True)
    (ollama_root / "manifests" / "registry.ollama.ai" / "library" / "llama3").mkdir(parents=True)

    lmstudio_root = home / ".lmstudio" / "models" / "Qwen"
    lmstudio_root.mkdir(parents=True)

    hf_blob_dir = home / ".cache" / "huggingface" / "hub" / "models--mlx-community--Qwen" / "blobs"
    hf_snap_dir = home / ".cache" / "huggingface" / "hub" / "models--mlx-community--Qwen" / "snapshots" / "rev1"
    hf_blob_dir.mkdir(parents=True)
    hf_snap_dir.mkdir(parents=True)

    comfy_root = home / "ComfyUI" / "models" / "checkpoints"
    comfy_root.mkdir(parents=True)

    omlx_root = home / ".omlx" / "models" / "Qwen"
    omlx_root.mkdir(parents=True)

    gguf_bytes = _gguf_payload()
    ollama_blob = ollama_root / "blobs" / "sha256-aaaa1111"
    ollama_blob.write_bytes(gguf_bytes)
    lmstudio_gguf = lmstudio_root / "qwen3-8b.gguf"
    lmstudio_gguf.write_bytes(gguf_bytes)

    # Standalone Ollama model (eligible for static `ollama rm llama3:8b` TerminalHandoff)
    standalone_blob = ollama_root / "blobs" / "sha256-bbbb2222"
    standalone_blob.write_bytes(_gguf_payload(MIN_WEIGHT_BYTES + 8192, seed=42))

    (ollama_root / "manifests" / "registry.ollama.ai" / "library" / "qwen3" / "8b").write_text(
        json.dumps({"layers": [{"digest": "sha256:aaaa1111", "size": len(gguf_bytes)}]}),
        encoding="utf-8",
    )
    (ollama_root / "manifests" / "registry.ollama.ai" / "library" / "llama3" / "8b").write_text(
        json.dumps({"layers": [{"digest": "sha256:bbbb2222", "size": MIN_WEIGHT_BYTES + 8192}]}),
        encoding="utf-8",
    )

    # MLX safetensors duplicated between HF blobs/ and oMLX, plus HF snapshots/ symlink that MUST be ignored
    mlx_bytes = _safetensors_payload()
    hf_blob = hf_blob_dir / "deadbeef9999"
    hf_blob.write_bytes(mlx_bytes)
    (hf_snap_dir / "model.safetensors").symlink_to(hf_blob)
    omlx_file = omlx_root / "model.safetensors"
    omlx_file.write_bytes(mlx_bytes)

    # ComfyUI distinct checkpoint + tiny (<1 MiB) file that should be ignored from dedup
    comfy_ckpt = comfy_root / "flux.safetensors"
    comfy_ckpt.write_bytes(_safetensors_payload(MIN_WEIGHT_BYTES + 2048, seed=77))
    (comfy_root / "tiny.safetensors").write_bytes(b"small-file")

    return {
        "ollama_blob": ollama_blob,
        "standalone_blob": standalone_blob,
        "lmstudio_gguf": lmstudio_gguf,
        "hf_blob": hf_blob,
        "hf_symlink": hf_snap_dir / "model.safetensors",
        "omlx_file": omlx_file,
        "comfy_ckpt": comfy_ckpt,
    }


def test_inventory_screens_5_runtimes_skips_hf_symlinks_separates_formats_and_labels_shared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    files = _setup_multi_runtime_home(home)
    state = _make_state(tmp_path)

    # Also test SF_DATALESS skipping: mark comfy_ckpt as dataless via os.lstat patch
    orig_fstat = os.fstat

    def _fake_fstat(fd: int) -> os.stat_result:
        st = orig_fstat(fd)
        # Keep regular behavior unless matching comfy_ckpt inode
        if st.st_ino == os.lstat(files["comfy_ckpt"]).st_ino:
            vals = list(st)
            # Return a wrapper exposing SF_DATALESS on st_flags
            class _DatalessStat:
                st_mode = st.st_mode
                st_ino = st.st_ino
                st_dev = st.st_dev
                st_nlink = st.st_nlink
                st_size = st.st_size
                st_mtime = st.st_mtime
                st_mtime_ns = st.st_mtime_ns
                st_flags = SF_DATALESS

                def __getattr__(self, name: str) -> object:
                    return getattr(st, name)

            del vals
            return _DatalessStat()  # type: ignore[return-value]
        return st

    monkeypatch.setattr(os, "fstat", _fake_fstat)

    inv = scan_ai_weights_inventory(state, home_dir=home, use_sandbox=False, now=NOW)
    assert [r.runtime for r in inv.runtimes] == [
        "ollama",
        "lmstudio",
        "huggingface",
        "comfyui",
        "omlx",
    ]
    assert all(r.available for r in inv.runtimes)

    # Hugging Face must count blobs/ (1 file), NOT snapshots/ symlink!
    hf_rt = next(r for r in inv.runtimes if r.runtime == "huggingface")
    assert hf_rt.model_count == 1
    assert hf_rt.total_bytes == len(_safetensors_payload())

    # ComfyUI dataless file was skipped from screened model_count
    comfy_rt = next(r for r in inv.runtimes if r.runtime == "comfyui")
    assert comfy_rt.model_count == 0

    # Two duplicate groups: GGUF (Ollama + LM Studio) and MLX safetensors (HF + oMLX)
    assert len(inv.duplicate_groups) == 2
    families = {g.format_family for g in inv.duplicate_groups}
    assert families == {"gguf", "mlx_safetensors"}
    for g in inv.duplicate_groups:
        assert len(g.files) == 2
        assert all(f.path != str(files["hf_symlink"]) for f in g.files)
        assert not g.already_shared
        assert g.badge_ko is None

    # Standalone Ollama model produces static `ollama rm llama3:8b` TerminalHandoff
    assert len(inv.ollama_handoffs) == 1
    assert inv.ollama_handoffs[0].command == "ollama rm llama3:8b"
    assert inv.ollama_handoffs[0].requires_sudo is False

    # Format-family separation invariant: identical bytes with GGUF vs safetensors extension never mix
    iso_home = tmp_path / "iso-home"
    (iso_home / ".lmstudio" / "models").mkdir(parents=True)
    (iso_home / ".omlx" / "models").mkdir(parents=True)
    same_raw = _safetensors_payload(MIN_WEIGHT_BYTES + 4096, seed=3)
    (iso_home / ".lmstudio" / "models" / "weird.gguf").write_bytes(same_raw)
    (iso_home / ".omlx" / "models" / "model.safetensors").write_bytes(same_raw)
    iso_inv = scan_ai_weights_inventory(state, home_dir=iso_home, now=NOW)
    assert iso_inv.duplicate_groups == []

    # APFSProbe `private_size == 0` labels pair as "이미 블록 공유됨" with 0 reclaimable
    assert isinstance(state.platform, InMemoryFakePlatformAdapter)
    state.platform.seed_file(files["ollama_blob"], content=_gguf_payload())
    state.platform.seed_file(files["lmstudio_gguf"], content=_gguf_payload())
    state.platform._cow_shared_paths.add(str(files["lmstudio_gguf"]))
    shared_inv = scan_ai_weights_inventory(state, home_dir=home, use_sandbox=False, now=NOW)
    gguf_group = next(g for g in shared_inv.duplicate_groups if g.format_family == "gguf")
    assert gguf_group.already_shared is True
    assert gguf_group.badge_ko == SHARED_BADGE_KO
    assert gguf_group.reclaimable_bytes == 0
    assert gguf_group.can_deduplicate is False


def test_plan_enforces_full_4mib_streaming_sha256_and_active_handle_guard(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    (home / ".ollama" / "models" / "blobs").mkdir(parents=True)
    (home / ".lmstudio" / "models").mkdir(parents=True)

    # 10 MiB files sharing identical head64k, mid64k, tail64k, and size — differing at offset 2 MiB!
    total_size = 10 * 1024 * 1024
    base = bytearray(_gguf_payload(total_size, seed=11))
    divergent = bytearray(base)
    divergent[2 * 1024 * 1024 : 2 * 1024 * 1024 + 64] = b"X" * 64

    src = home / ".ollama" / "models" / "blobs" / "sha256-collide"
    dst = home / ".lmstudio" / "models" / "collide.gguf"
    src.write_bytes(bytes(base))
    dst.write_bytes(bytes(divergent))

    state = _make_state(tmp_path)
    inv = scan_ai_weights_inventory(state, home_dir=home, use_sandbox=False, now=NOW)
    assert len(inv.duplicate_groups) == 1  # Read-only 3-chunk screening catches candidate

    plan = plan_ai_cow_dedup(state, AiWeightCowPlanRequest(), home_dir=home, now=NOW)
    assert plan.pairs == []  # Full 4 MiB streaming SHA-256 rejects collision!
    assert len(plan.skipped_items) == 1
    assert "전체 내용 해시가 달라" in (plan.skipped_items[0].protected_reason or "")

    # Now make bytes identical, and verify ActiveHandleGuard blocks busy file with SUBCODE_ACTIVE_HANDLE
    dst.write_bytes(bytes(base))
    busy_state = _make_state(
        tmp_path / "busy",
        runner=_FakeRunner(lsof_returncode=0, lsof_stdout=f"p1234\nn{dst}\n"),
    )
    busy_plan = plan_ai_cow_dedup(busy_state, AiWeightCowPlanRequest(), home_dir=home, now=NOW)
    assert busy_plan.pairs == []
    assert len(busy_plan.skipped_items) == 1

    with pytest.raises(PolicyDeniedError) as exc_info:
        plan_ai_cow_dedup(
            busy_state,
            AiWeightCowPlanRequest(group_ids=[inv.duplicate_groups[0].group_id]),
            home_dir=home,
            now=NOW,
        )
    assert exc_info.value.details.get("subcode") == SUBCODE_ACTIVE_HANDLE


def test_inventory_sandbox_probe_uses_process5_orphan_meta_worker(tmp_path: Path) -> None:
    import sys

    if sys.platform != "darwin":
        pytest.skip("Process 5 Seatbelt sandbox requires macOS")

    home = tmp_path / "home"
    _setup_multi_runtime_home(home)
    state = _make_state(tmp_path)
    state.config.ensure_data_dirs()

    inv = scan_ai_weights_inventory(state, home_dir=home, use_sandbox=True, now=NOW)
    assert inv.scan_status == "complete"
    assert len(inv.duplicate_groups) == 2
    assert len(inv.ollama_handoffs) == 1
    assert inv.ollama_handoffs[0].command == "ollama rm llama3:8b"


def test_execute_ai_cow_consumes_single_use_token_checks_toctou_and_writes_audit_log(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    files = _setup_multi_runtime_home(home)
    state = _make_state(tmp_path)

    plan = plan_ai_cow_dedup(state, AiWeightCowPlanRequest(), home_dir=home, now=NOW)
    assert len(plan.pairs) == 2
    assert plan.total_reclaimable_bytes == len(_gguf_payload()) + len(_safetensors_payload())

    # Execute first pair only
    first_pair = plan.pairs[0]
    res = execute_ai_cow_dedup(
        state,
        MaintenanceExecuteRequest(
            plan_id=plan.plan_id,
            approval_token=plan.approval_grant.token,
            selected_item_ids=[first_pair.pair_id],
        ),
        home_dir=home,
        now=NOW,
    )
    assert res.undoable is False
    assert "Finder 휴지통" in res.restore_guidance_ko
    assert res.total_bytes_reclaimed == first_pair.reclaimable_bytes
    assert len(res.results) == 1
    assert res.results[0].outcome == "swapped"
    assert res.results[0].trash_path is not None

    assert isinstance(state.platform, InMemoryFakePlatformAdapter)
    assert any(dst == res.results[0].trash_path for _, dst in state.platform.trashed_paths)

    entries, total_audit = state.maintenance_plans.list_audit_entries()
    assert total_audit == 1
    assert entries[0].action_id == first_pair.pair_id
    assert entries[0].outcome == "swapped"
    assert entries[0].bytes_reclaimed == first_pair.reclaimable_bytes

    # Single-use token cannot be replayed
    with pytest.raises(PolicyDeniedError) as replay_err:
        execute_ai_cow_dedup(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan.plan_id,
                approval_token=plan.approval_grant.token,
                selected_item_ids=[first_pair.pair_id],
            ),
            home_dir=home,
            now=NOW,
        )
    assert replay_err.value.details.get("subcode") == SUBCODE_TOKEN_INVALID

    # TOCTOU drift between plan and execute is rejected and audited
    plan2 = plan_ai_cow_dedup(state, AiWeightCowPlanRequest(), home_dir=home, now=NOW)
    assert len(plan2.pairs) >= 1
    target_to_drift = Path(plan2.pairs[0].target_path)
    original_bytes = target_to_drift.read_bytes()
    target_to_drift.write_bytes(b"Z" + original_bytes[1:])

    with pytest.raises(ToctouAnchorDriftError):
        execute_ai_cow_dedup(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan2.plan_id,
                approval_token=plan2.approval_grant.token,
                selected_item_ids=[plan2.pairs[0].pair_id],
            ),
            home_dir=home,
            now=NOW,
        )

    # Active handle appearing right before execute is rejected with SUBCODE_ACTIVE_HANDLE
    target_to_drift.write_bytes(original_bytes)
    plan3 = plan_ai_cow_dedup(state, AiWeightCowPlanRequest(), home_dir=home, now=NOW)
    assert len(plan3.pairs) >= 1
    state.handle_guard = ActiveHandleGuard(
        runner=_FakeRunner(lsof_returncode=0, lsof_stdout=f"p999\nn{plan3.pairs[0].target_path}\n"),  # type: ignore[arg-type]
        uid_provider=lambda: 501,
    )
    with pytest.raises(PolicyDeniedError) as exec_busy:
        execute_ai_cow_dedup(
            state,
            MaintenanceExecuteRequest(
                plan_id=plan3.plan_id,
                approval_token=plan3.approval_grant.token,
                selected_item_ids=[plan3.pairs[0].pair_id],
            ),
            home_dir=home,
            now=NOW,
        )
    assert exec_busy.value.details.get("subcode") == SUBCODE_ACTIVE_HANDLE
    assert files["hf_blob"].exists()


def test_http_routes_and_cli_ai_weights_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    _setup_multi_runtime_home(home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("DAHRI_DATA_DIR", str(tmp_path / "data"))

    # CLI `dahri steward ai-weights --json` (offline fallback)
    runner = CliRunner()
    cli_res = runner.invoke(cli_app, ["steward", "ai-weights", "--json"])
    assert cli_res.exit_code == 0, cli_res.output
    cli_json = json.loads(cli_res.stdout)
    assert len(cli_json["runtimes"]) == 5
    assert len(cli_json["duplicate_groups"]) == 2
    assert cli_json["ollama_handoffs"][0]["command"] == "ollama rm llama3:8b"

    # FastAPI routes
    cfg = DahriConfig(data_dir=tmp_path / "api-data")
    app = create_app(
        config=cfg,
        platform=InMemoryFakePlatformAdapter(),
        inference=FakeInferenceAdapter(),
        session_token="cow-secret",
    )
    with TestClient(app) as client:
        headers = {
            "Authorization": "Bearer cow-secret",
            "Origin": "http://127.0.0.1:47821",
            "X-Dahri-CSRF": "1",
        }
        inv_resp = client.get("/api/v1/maintenance/ai-weights", headers=headers)
        assert inv_resp.status_code == 200, inv_resp.text
        inv_body = inv_resp.json()
        assert len(inv_body["duplicate_groups"]) == 2

        plan_resp = client.post("/api/v1/maintenance/ai-weights/plan", json={}, headers=headers)
        assert plan_resp.status_code == 200, plan_resp.text
        plan_body = plan_resp.json()
        assert len(plan_body["pairs"]) == 2

        exec_resp = client.post(
            "/api/v1/maintenance/ai-weights/execute",
            json={
                "plan_id": plan_body["plan_id"],
                "approval_token": plan_body["approval_grant"]["token"],
                "selected_item_ids": [plan_body["pairs"][0]["pair_id"]],
            },
            headers=headers,
        )
        assert exec_resp.status_code == 200, exec_resp.text
        exec_body = exec_resp.json()
        assert exec_body["undoable"] is False
        assert exec_body["results"][0]["outcome"] == "swapped"

    # Ensure stat mode constant imported cleanly
    assert stat.S_ISREG(stat.S_IFREG)


def test_macos_platform_adapter_clone_file_cow_to_trash_e2e() -> None:
    import shutil
    import sys
    import uuid

    if sys.platform != "darwin":
        pytest.skip("macOS APFS helper test")
    try:
        helper_bin = find_helper_binary()
    except InternalDahriError:
        pytest.skip("DahriHelperCLI binary not built")

    home = Path.home()
    work_dir = home / f".dahri-py-cow-e2e-{uuid.uuid4().hex[:8]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    trash_paths: list[Path] = []
    try:
        ollama_dir = work_dir / ".ollama" / "models" / "blobs"
        lmstudio_dir = work_dir / ".lmstudio" / "models"
        ollama_dir.mkdir(parents=True)
        lmstudio_dir.mkdir(parents=True)

        src = ollama_dir / "sha256-real"
        dst = lmstudio_dir / "real-model.gguf"
        raw = _gguf_payload(MIN_WEIGHT_BYTES + 16_384, seed=55)
        src.write_bytes(raw)
        dst.write_bytes(raw)

        cfg = DahriConfig(data_dir=work_dir / "data")
        cfg.ensure_data_dirs()
        adapter = MacOSPlatformAdapter(config=cfg, helper_bin=helper_bin)
        try:
            app = create_app(
                config=cfg,
                platform=adapter,
                inference=FakeInferenceAdapter(),
                session_token="e2e-cow-tok",
            )
            state: DahriAppState = app.state.dahri
            roots = {
                "ollama": work_dir / ".ollama" / "models",
                "lmstudio": work_dir / ".lmstudio" / "models",
                "huggingface": work_dir / ".cache" / "huggingface" / "hub",
                "comfyui": work_dir / "ComfyUI" / "models",
                "omlx": work_dir / ".omlx" / "models",
            }
            plan = plan_ai_cow_dedup(
                state,
                AiWeightCowPlanRequest(),
                home_dir=work_dir,
                roots_override=roots,
                now=NOW,
            )
            assert len(plan.pairs) == 1

            src_ino_before = os.lstat(src).st_ino
            dst_ino_before = os.lstat(dst).st_ino
            res = execute_ai_cow_dedup(
                state,
                MaintenanceExecuteRequest(
                    plan_id=plan.plan_id,
                    approval_token=plan.approval_grant.token,
                    selected_item_ids=[plan.pairs[0].pair_id],
                ),
                home_dir=work_dir,
                now=NOW,
            )
            assert res.results[0].outcome == "swapped"
            trash_p = Path(res.results[0].trash_path or "")
            assert trash_p.is_file()
            trash_paths.append(trash_p)
            assert trash_p.read_bytes() == raw

            assert os.lstat(dst).st_ino != src_ino_before
            assert os.lstat(dst).st_ino != dst_ino_before
            assert dst.read_bytes() == raw

            # Subsequent inventory detects APFS private_size == 0 -> "이미 블록 공유됨"
            post_inv = scan_ai_weights_inventory(
                state, home_dir=work_dir, roots_override=roots, now=NOW
            )
            assert len(post_inv.duplicate_groups) == 1
            assert post_inv.duplicate_groups[0].already_shared is True
            assert post_inv.duplicate_groups[0].badge_ko == SHARED_BADGE_KO
            assert post_inv.duplicate_groups[0].reclaimable_bytes == 0
        finally:
            adapter.close()
    finally:
        for tp in trash_paths:
            if tp.exists():
                tp.unlink(missing_ok=True)
        shutil.rmtree(work_dir, ignore_errors=True)
