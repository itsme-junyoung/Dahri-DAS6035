"""Dahri root CLI: importlib cmd_* auto-discovery, `dahri setup`, and 7-check `dahri doctor`."""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import pkgutil
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Any, Literal

import typer
from pydantic import BaseModel, ConfigDict

import dahri_core.cli as cli_pkg
from dahri_core.config import (
    DahriConfig,
    load_config,
    model_matches_installed,
    write_default_config,
)
from dahri_core.db.connection import Database
from dahri_core.models.manager import LocalModelManager

app = typer.Typer(
    name="dahri",
    help="Dahri — Local-first macOS personal file steward and storage advisor.",
    no_args_is_help=True,
)


class DoctorCheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    check_id: str
    status: Literal["pass", "warn", "fail"]
    required_for_w1: bool
    summary: str
    detail: dict[str, Any] = {}


class DoctorReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    overall_status: Literal["ok", "degraded", "fail"]
    active_profile: str
    checks: list[DoctorCheckResult]


def discover_cmd_modules(target_app: typer.Typer) -> list[str]:
    """Auto-discover `dahri_core.cli.cmd_*` modules without editing cli/main.py."""
    discovered: list[str] = []
    pkg_paths = getattr(cli_pkg, "__path__", [])
    for mod_info in sorted(pkgutil.iter_modules(pkg_paths), key=lambda m: m.name):
        if not mod_info.name.startswith("cmd_"):
            continue
        fq_name = f"dahri_core.cli.{mod_info.name}"
        mod = importlib.import_module(fq_name)
        register_fn = getattr(mod, "register", None)
        if callable(register_fn):
            register_fn(target_app)
            discovered.append(fq_name)
            continue
        sub_app = getattr(mod, "app", None)
        if isinstance(sub_app, typer.Typer):
            cmd_name = getattr(mod, "COMMAND_NAME", mod_info.name.removeprefix("cmd_"))
            target_app.add_typer(sub_app, name=str(cmd_name))
            discovered.append(fq_name)
    return discovered


def _find_helper_binary() -> Path | None:
    env_bin = os.environ.get("DAHRI_HELPER_BIN")
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return p

    repo_root = Path(__file__).resolve().parents[5]
    candidates = [
        repo_root / "packages" / "dahri-mac-helper" / ".build" / "release" / "DahriHelperCLI",
        repo_root / "packages" / "dahri-mac-helper" / ".build" / "debug" / "DahriHelperCLI",
        Path.home() / ".dahri" / "bin" / "DahriHelperCLI",
        Path.home() / "Applications" / "Dahri.app" / "Contents" / "Helpers" / "DahriHelperCLI",
        Path("/Applications/Dahri.app/Contents/Helpers/DahriHelperCLI"),
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate

    on_path = shutil.which("DahriHelperCLI")
    return Path(on_path) if on_path else None


def _check_python_312_sqlite_ext() -> DoctorCheckResult:
    vi = sys.version_info
    is_312 = vi.major == 3 and vi.minor == 12
    has_ext = hasattr(sqlite3.Connection, "enable_load_extension")
    ok = is_312 and has_ext
    return DoctorCheckResult(
        check_id="python_312_sqlite_ext",
        status="pass" if ok else "fail",
        required_for_w1=True,
        summary=f"Python {vi.major}.{vi.minor}.{vi.micro}, enable_load_extension={has_ext}",
        detail={
            "python_version": f"{vi.major}.{vi.minor}.{vi.micro}",
            "enable_load_extension": has_ext,
        },
    )


def _check_sqlite_wal_vec(config: DahriConfig) -> DoctorCheckResult:
    try:
        config.ensure_data_dirs()
        db = Database(config.db_path)
        db.apply_migrations()
        with db.write_transaction() as conn:
            journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
            vec_ok = db.init_vector_table(conn)
        mode = "hybrid" if vec_ok else "lexical_only"
        return DoctorCheckResult(
            check_id="sqlite_wal_vec",
            status="pass" if journal == "wal" else "fail",
            required_for_w1=True,
            summary=f"SQLite journal={journal}, sqlite-vec={'loaded' if vec_ok else 'fallback'} ({mode})",
            detail={
                "db_path": str(config.db_path),
                "journal_mode": journal,
                "vector_enabled": vec_ok,
                "index_mode": mode,
            },
        )
    except Exception as exc:
        return DoctorCheckResult(
            check_id="sqlite_wal_vec",
            status="fail",
            required_for_w1=True,
            summary=f"SQLite WAL initialization failed: {exc}",
            detail={"error": str(exc)},
        )


def _check_macos_helper_binary() -> DoctorCheckResult:
    binary = _find_helper_binary()
    if binary is not None:
        return DoctorCheckResult(
            check_id="macos_helper_binary",
            status="pass",
            required_for_w1=False,
            summary=f"DahriHelperCLI ready at {binary}",
            detail={"path": str(binary)},
        )
    return DoctorCheckResult(
        check_id="macos_helper_binary",
        status="warn",
        required_for_w1=False,
        summary="DahriHelperCLI not yet built (build in packages/dahri-mac-helper via swift build -c release)",
        detail={"path": None},
    )


def _check_macos_seatbelt() -> DoctorCheckResult:
    sb = Path("/usr/bin/sandbox-exec")
    available = sb.is_file() and os.access(sb, os.X_OK)
    return DoctorCheckResult(
        check_id="macos_seatbelt",
        status="pass" if available else "fail",
        required_for_w1=True,
        summary="macOS Seatbelt (/usr/bin/sandbox-exec) available"
        if available
        else "/usr/bin/sandbox-exec not found",
        detail={"path": str(sb), "available": available},
    )


def _check_local_qwen_inference(
    config: DahriConfig, *, fast: bool
) -> tuple[DoctorCheckResult, str]:
    inspection = asyncio.run(LocalModelManager().inspect_status(config, quick=fast))
    profile = inspection.active_spec
    has_bge_m3 = model_matches_installed("bge-m3", inspection.ollama_models)
    chat_ready = inspection.active_chat_model_ready

    status: Literal["pass", "warn", "fail"] = "pass" if chat_ready else "warn"

    summary = (
        f"next_start={profile.profile_id} ({profile.chat_model}, "
        f"chat={'installed' if chat_ready else 'missing'}, {inspection.selection_source}), "
        f"oMLX={'up' if inspection.omlx_reachable else 'down'}, "
        f"Ollama={'up' if inspection.ollama_reachable else 'down'}, "
        f"bge-m3={'installed' if has_bge_m3 else 'absent'}"
    )
    return (
        DoctorCheckResult(
            check_id="local_qwen_inference",
            status=status,
            required_for_w1=False,
            summary=summary,
            detail={
                **inspection.selection(),
                "configured_profile": inspection.configured_profile,
                "backend": profile.backend,
                "chat_model": profile.chat_model,
                "chat_model_ready": chat_ready,
                "num_ctx": profile.num_ctx,
                "omlx_models": inspection.omlx_models,
                "ollama_models": inspection.ollama_models,
                "bge_m3_ready": has_bge_m3,
            },
        ),
        profile.profile_id,
    )


def _check_native_storage_engine(*, fast: bool) -> DoctorCheckResult:
    """Verify Dahri's native Python + APFS storage engine readiness (zero external CLI exec)."""
    del fast
    try:
        from dahri_core.steward.sampler import SF_DATALESS, walk_path_size

        vfs = os.statvfs("/")
        free_bytes = int(vfs.f_bavail) * int(vfs.f_frsize)
        free_gib = free_bytes / (1024**3)
        helper_bin = _find_helper_binary()
        walker_ready = callable(walk_path_size) and SF_DATALESS == 0x40000000
        return DoctorCheckResult(
            check_id="native_storage_engine",
            status="pass" if walker_ready else "warn",
            required_for_w1=False,
            summary=(
                f"Native APFS storage engine ready "
                f"(free={free_gib:.1f} GiB, helper_apfs_probe={'ready' if helper_bin else 'fallback'}, SF_DATALESS guard=on)"
            ),
            detail={
                "engine": "native",
                "apfs_statvfs_ok": True,
                "free_bytes": free_bytes,
                "dataless_guard": True,
                "helper_apfs_probe": helper_bin is not None,
            },
        )
    except Exception as exc:
        return DoctorCheckResult(
            check_id="native_storage_engine",
            status="warn",
            required_for_w1=False,
            summary=f"Native storage engine probe error: {exc}",
            detail={"engine": "native", "apfs_statvfs_ok": False, "error": str(exc)},
        )


def _check_codesign_identity(*, fast: bool) -> DoctorCheckResult:
    codesign_bin = shutil.which("codesign")
    dev_identity = os.environ.get("DAHRI_CODESIGN_IDENTITY")
    self_signed_found = False

    if not fast and shutil.which("security"):
        try:
            out = subprocess.check_output(
                ["security", "find-identity", "-v", "-p", "codesigning"],
                text=True,
                stderr=subprocess.STDOUT,
                timeout=1.5,
            )
            self_signed_found = "com.das6035.dahri" in out
        except Exception:
            self_signed_found = False

    if dev_identity:
        tier = "apple_developer_hook"
        summary = "3-tier codesign: DAHRI_CODESIGN_IDENTITY set"
    elif self_signed_found:
        tier = "self_signed"
        summary = "3-tier codesign: local self-signed `com.das6035.dahri` detected"
    elif codesign_bin:
        tier = "ad_hoc"
        summary = (
            "3-tier codesign: ad-hoc default ready "
            "(optional `--self-signed` com.das6035.dahri or `DAHRI_CODESIGN_IDENTITY`)"
        )
    else:
        return DoctorCheckResult(
            check_id="codesign_identity",
            status="warn",
            required_for_w1=False,
            summary="macOS `codesign` tool not found",
            detail={"tier": None, "codesign_available": False},
        )

    return DoctorCheckResult(
        check_id="codesign_identity",
        status="pass",
        required_for_w1=False,
        summary=summary,
        detail={
            "tier": tier,
            "codesign_available": bool(codesign_bin),
            "self_signed_bundle_id": "com.das6035.dahri",
            "self_signed_found": self_signed_found,
            "apple_dev_env_set": bool(dev_identity),
        },
    )


def _check_tmutil_local_snapshots() -> DoctorCheckResult:
    tmutil_bin = Path("/usr/bin/tmutil")
    if not (tmutil_bin.is_file() and os.access(tmutil_bin, os.X_OK)):
        return DoctorCheckResult(
            check_id="tmutil_local_snapshots",
            status="warn",
            required_for_w1=False,
            summary="tmutil binary not found",
            detail={"available": False, "snapshot_count": None},
        )
    try:
        proc = subprocess.run(
            [str(tmutil_bin), "listlocalsnapshots", "/"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode != 0:
            return DoctorCheckResult(
                check_id="tmutil_local_snapshots",
                status="warn",
                required_for_w1=False,
                summary=f"tmutil listlocalsnapshots returned exit={proc.returncode}",
                detail={"available": True, "returncode": proc.returncode, "snapshot_count": None},
            )
        snaps = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip().startswith("com.apple.")]
        return DoctorCheckResult(
            check_id="tmutil_local_snapshots",
            status="pass",
            required_for_w1=False,
            summary=f"tmutil ready ({len(snaps)} local APFS snapshots)",
            detail={"available": True, "snapshot_count": len(snaps)},
        )
    except Exception as exc:
        return DoctorCheckResult(
            check_id="tmutil_local_snapshots",
            status="warn",
            required_for_w1=False,
            summary=f"tmutil check timed out or failed: {type(exc).__name__}",
            detail={"available": False, "error": type(exc).__name__},
        )


def _check_docker_local_socket() -> DoctorCheckResult:
    try:
        from dahri_core.steward.contracts import resolve_local_docker_host

        host = resolve_local_docker_host()
    except Exception as exc:
        return DoctorCheckResult(
            check_id="docker_local_socket",
            status="warn",
            required_for_w1=False,
            summary=f"Docker local socket check failed: {type(exc).__name__}",
            detail={"socket_available": False},
        )
    if host:
        return DoctorCheckResult(
            check_id="docker_local_socket",
            status="pass",
            required_for_w1=False,
            summary=f"Verified local Docker socket ready ({host})",
            detail={"socket_available": True, "docker_host": host},
        )
    return DoctorCheckResult(
        check_id="docker_local_socket",
        status="warn",
        required_for_w1=False,
        summary="No verified local Docker/OrbStack/Colima socket active (optional)",
        detail={"socket_available": False},
    )


def _check_fda_status() -> DoctorCheckResult:
    probe_dir = Path.home() / "Library" / "Mail"
    if not probe_dir.exists():
        probe_dir = Path.home() / "Library" / "Messages"
    if not probe_dir.exists():
        return DoctorCheckResult(
            check_id="full_disk_access",
            status="warn",
            required_for_w1=False,
            summary="Full Disk Access status undetermined (TCC probe folder absent; core features work without FDA)",
            detail={"fda_granted": None, "probe_path": str(probe_dir)},
        )
    try:
        with os.scandir(probe_dir) as it:
            next(it, None)
        return DoctorCheckResult(
            check_id="full_disk_access",
            status="pass",
            required_for_w1=False,
            summary="Full Disk Access appears granted",
            detail={"fda_granted": True, "probe_path": str(probe_dir)},
        )
    except PermissionError:
        return DoctorCheckResult(
            check_id="full_disk_access",
            status="warn",
            required_for_w1=False,
            summary="Full Disk Access not granted (optional; core features work without FDA)",
            detail={"fda_granted": False, "probe_path": str(probe_dir)},
        )
    except OSError as exc:
        return DoctorCheckResult(
            check_id="full_disk_access",
            status="warn",
            required_for_w1=False,
            summary=f"Full Disk Access probe skipped ({type(exc).__name__})",
            detail={"fda_granted": None, "probe_path": str(probe_dir)},
        )


def run_doctor_checks(config: DahriConfig, *, fast: bool = False) -> DoctorReport:
    """Execute the 7 canonical fast checks plus optional non-fast host checks."""
    c1 = _check_python_312_sqlite_ext()
    c2 = _check_sqlite_wal_vec(config)
    c3 = _check_macos_helper_binary()
    c4 = _check_macos_seatbelt()
    c5, active_profile = _check_local_qwen_inference(config, fast=fast)
    c6 = _check_native_storage_engine(fast=fast)
    c7 = _check_codesign_identity(fast=fast)
    checks = [c1, c2, c3, c4, c5, c6, c7]
    if not fast:
        checks.extend(
            [
                _check_tmutil_local_snapshots(),
                _check_docker_local_socket(),
                _check_fda_status(),
            ]
        )

    if any(c.status == "fail" and c.required_for_w1 for c in checks):
        overall: Literal["ok", "degraded", "fail"] = "fail"
    elif any(c.status in ("warn", "fail") for c in checks):
        overall = "degraded"
    else:
        overall = "ok"

    return DoctorReport(
        overall_status=overall,
        active_profile=active_profile,
        checks=checks,
    )


@app.command("setup")
def cmd_setup(
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output setup result as JSON."),
    ] = False,
) -> None:
    """Initialize disjoint $DAHRI_DATA_DIR, default config.toml, and SQLite WAL migrations."""
    cfg = load_config()
    cfg.ensure_data_dirs()
    config_path = write_default_config(cfg, overwrite=False)
    db = Database(cfg.db_path)
    applied = db.apply_migrations()
    with db.write_transaction() as conn:
        vec_enabled = db.init_vector_table(conn)

    payload = {
        "data_dir": str(cfg.data_dir),
        "config_path": str(config_path),
        "db_path": str(cfg.db_path),
        "applied_migrations": applied,
        "vector_enabled": vec_enabled,
        "canonical_destinations": {k: str(v) for k, v in cfg.canonical_destinations.items()},
    }
    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    typer.echo(f"Dahri data dir ready: {cfg.data_dir}")
    typer.echo(f"Config: {config_path}")
    typer.echo(
        f"SQLite WAL: {cfg.db_path} (applied {len(applied)} migrations, "
        f"index={'hybrid' if vec_enabled else 'lexical_only'})"
    )


@app.command("doctor")
def cmd_doctor(
    fast: Annotated[
        bool,
        typer.Option("--fast", help="Use short loopback probe timeouts for rapid checks."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output doctor report as JSON."),
    ] = False,
) -> None:
    """Run all 7 Dahri environment, SQLite WAL, Seatbelt, Qwen, native storage, and codesign checks."""
    cfg = load_config()
    report = run_doctor_checks(cfg, fast=fast)
    if json_output:
        typer.echo(report.model_dump_json(indent=2))
    else:
        typer.echo(
            f"Dahri Doctor [{report.overall_status.upper()}] "
            f"(next_start={report.active_profile})"
        )
        for idx, check in enumerate(report.checks, 1):
            badge = check.status.upper().ljust(4)
            typer.echo(f"  {idx}. [{badge}] {check.check_id}: {check.summary}")

    if report.overall_status == "fail":
        raise typer.Exit(code=1)


# Auto-discover Wave 2–4 `cmd_*.py` modules on import
discover_cmd_modules(app)

__all__ = ["DoctorCheckResult", "DoctorReport", "app", "discover_cmd_modules", "run_doctor_checks"]
