"""Multi-runtime local AI weight inventory & Rule-of-Two APFS CoW deduplication (ADR-0016 Q4)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import stat
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dahri_core.errors import (
    SUBCODE_ACTIVE_HANDLE,
    DahriError,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.path_validator import (
    PathValidator,
    capture_stat_identity,
    verify_stat_identity,
)
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.maintenance.schemas import (
    AiRuntimeId,
    AiRuntimeSummary,
    AiWeightCowPairPlan,
    AiWeightCowPlanRequest,
    AiWeightCowPlanResponse,
    AiWeightDuplicateGroup,
    AiWeightFileEntry,
    AiWeightFormatFamily,
    AiWeightsInventoryResponse,
    ExplanationTuple,
    MaintenanceCandidateItem,
    MaintenanceDomain,
    MaintenanceExecuteRequest,
    MaintenanceExecuteResponse,
    MaintenanceExecutionItemResult,
    ScanStatus,
    StatIdentity,
    TerminalHandoff,
)
from dahri_core.ports.platform import SF_DATALESS, InMemoryFakePlatformAdapter, PlatformAdapter

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState
    from dahri_core.config import DahriConfig

MIN_WEIGHT_BYTES = 1_048_576  # 1 MiB
FINGERPRINT_CHUNK_BYTES = 65_536  # 64 KiB
STREAM_SHA256_CHUNK_BYTES = 4 * 1024 * 1024  # 4 MiB
MAX_MANIFEST_BYTES = 262_144  # 256 KiB
MAX_SCAN_ENTRIES = 50_000
SCAN_TIMEOUT_S = 15.0

SHARED_BADGE_KO = "이미 합쳐져 있어요"
AI_COW_PLAN_KIND = "ai_cow_dedup"
# Reuse 0013 maintenance_plans CHECK-constrained domain ('slim' = CoW clone + RENAME_SWAP + Trash)
AI_COW_DOMAIN: MaintenanceDomain = "slim"

_SAFE_OLLAMA_MODEL_RE = re.compile(r"^[A-Za-z0-9._:/-]+$")

_RUNTIME_SPECS: tuple[tuple[AiRuntimeId, str, tuple[str, ...]], ...] = (
    ("ollama", "Ollama", (".ollama", "models")),
    ("lmstudio", "LM Studio", (".lmstudio", "models")),
    ("huggingface", "Hugging Face", (".cache", "huggingface", "hub")),
    ("comfyui", "ComfyUI", ("ComfyUI", "models")),
    ("omlx", "oMLX", (".omlx", "models")),
)

_RUNTIME_PRIORITY: dict[AiRuntimeId, int] = {
    "ollama": 0,
    "huggingface": 1,
    "lmstudio": 2,
    "omlx": 3,
    "comfyui": 4,
}


@dataclass(frozen=True)
class _ScreenedWeight:
    runtime: AiRuntimeId
    runtime_label: str
    model_name: str
    path: Path
    format_family: AiWeightFormatFamily
    size_bytes: int
    dev: int
    ino: int
    mtime_ns: int
    nlink: int
    head64k: str
    mid64k: str
    tail64k: str

    def fingerprint_key(self) -> tuple[AiWeightFormatFamily, int, str, str, str]:
        return (self.format_family, self.size_bytes, self.head64k, self.mid64k, self.tail64k)


@dataclass(frozen=True)
class _OllamaModelRecord:
    model_name: str
    blob_digests: tuple[str, ...]
    total_bytes: int


def _open_regular_no_follow(path: Path) -> tuple[int, os.stat_result] | None:
    """Open regular non-symlink, non-dataless file with `O_NOFOLLOW`, or return None."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (getattr(st, "st_flags", 0) & SF_DATALESS):
            os.close(fd)
            return None
        return fd, st
    except OSError:
        with contextlib.suppress(OSError):
            os.close(fd)
        return None


def _read_exact_at(fd: int, offset: int, length: int) -> bytes:
    os.lseek(fd, max(0, offset), os.SEEK_SET)
    chunks: list[bytes] = []
    remaining = length
    while remaining > 0:
        chunk = os.read(fd, remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _is_safetensors_header(head_bytes: bytes) -> bool:
    if len(head_bytes) < 9:
        return False
    header_len = int.from_bytes(head_bytes[:8], "little", signed=False)
    if header_len <= 0 or header_len > 100_000_000:
        return False
    return head_bytes[8:9] == b"{"


def _detect_format_family(
    path: Path,
    head_bytes: bytes,
    runtime: AiRuntimeId,
    *,
    name_hint: str | None = None,
) -> AiWeightFormatFamily:
    suffix = path.suffix.lower()
    hint_lower = (name_hint or "").lower()
    if head_bytes[:4] == b"GGUF" or suffix == ".gguf" or hint_lower.endswith(".gguf"):
        return "gguf"
    if (
        suffix == ".safetensors"
        or hint_lower.endswith(".safetensors")
        or _is_safetensors_header(head_bytes)
        or (runtime == "omlx" and suffix in {".safetensors", ".npz"})
    ):
        return "mlx_safetensors"
    if suffix in {".pt", ".pth", ".ckpt", ".bin"} or head_bytes[:2] == b"PK":
        return "pytorch"
    return "other"


def stream_sha256_4mib(path: Path) -> str:
    """Compute full streaming 4-MiB-chunk SHA-256 via `O_NOFOLLOW`, rejecting `SF_DATALESS`."""
    opened = _open_regular_no_follow(path)
    if opened is None:
        raise PolicyDeniedError(
            f"안전하게 읽을 수 없거나 클라우드 자리표시자인 모델 파일이에요: {path.name}",
            param="path",
        )
    fd, _st = opened
    try:
        hasher = hashlib.sha256()
        os.lseek(fd, 0, os.SEEK_SET)
        while True:
            chunk = os.read(fd, STREAM_SHA256_CHUNK_BYTES)
            if not chunk:
                break
            hasher.update(chunk)
        return hasher.hexdigest()
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _resolve_runtime_roots(
    *,
    home_dir: Path | None = None,
    roots_override: Mapping[str, Path] | None = None,
) -> list[tuple[AiRuntimeId, str, Path]]:
    home = (home_dir or Path.home()).expanduser()
    resolved: list[tuple[AiRuntimeId, str, Path]] = []
    for runtime_id, label, rel_parts in _RUNTIME_SPECS:
        if roots_override is not None and runtime_id in roots_override:
            root = Path(roots_override[runtime_id]).expanduser()
        else:
            root = home.joinpath(*rel_parts)
        resolved.append((runtime_id, label, root))
    return resolved


def _parse_ollama_manifests(
    ollama_root: Path,
) -> tuple[dict[str, list[str]], list[_OllamaModelRecord]]:
    manifests_dir = ollama_root / "manifests"
    blob_to_models: dict[str, list[str]] = {}
    models: list[_OllamaModelRecord] = []
    if not os.path.lexists(str(manifests_dir)):
        return blob_to_models, models

    stack: list[Path] = [manifests_dir]
    seen_files = 0
    while stack and seen_files < 2000:
        cur = stack.pop()
        try:
            cst = os.lstat(str(cur))
        except OSError:
            continue
        if stat.S_ISLNK(cst.st_mode) or not stat.S_ISDIR(cst.st_mode):
            continue
        try:
            with os.scandir(cur) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or entry.is_symlink():
                continue
            ep = Path(entry.path)
            try:
                est = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(est.st_mode):
                stack.append(ep)
                continue
            if not stat.S_ISREG(est.st_mode) or (getattr(est, "st_flags", 0) & SF_DATALESS):
                continue
            seen_files += 1
            opened = _open_regular_no_follow(ep)
            if opened is None:
                continue
            fd, fst = opened
            try:
                if fst.st_size <= 0 or fst.st_size > MAX_MANIFEST_BYTES:
                    continue
                raw = _read_exact_at(fd, 0, int(fst.st_size))
                doc = json.loads(raw.decode("utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            finally:
                with contextlib.suppress(OSError):
                    os.close(fd)
            if not isinstance(doc, dict):
                continue
            rel_parts = ep.relative_to(manifests_dir).parts
            if len(rel_parts) >= 2:
                tag = rel_parts[-1]
                name = rel_parts[-2]
                model_name = f"{name}:{tag}" if tag else name
            else:
                model_name = ep.name
            digests: list[str] = []
            total_bytes = 0
            for layer in doc.get("layers") or []:
                if not isinstance(layer, dict):
                    continue
                digest = layer.get("digest")
                size_val = layer.get("size", 0)
                if isinstance(digest, str) and digest.startswith("sha256:"):
                    blob_name = "sha256-" + digest.split(":", 1)[1]
                    digests.append(blob_name)
                    blob_to_models.setdefault(blob_name, []).append(model_name)
                    if isinstance(size_val, int) and size_val > 0:
                        total_bytes += size_val
            if digests:
                models.append(
                    _OllamaModelRecord(
                        model_name=model_name,
                        blob_digests=tuple(digests),
                        total_bytes=total_bytes,
                    )
                )
    return blob_to_models, models


def _collect_hf_snapshot_hints(hub_root: Path) -> dict[str, str]:
    """Read symlink target basenames inside HF `snapshots/` WITHOUT opening or traversing targets."""
    hints: dict[str, str] = {}
    if not os.path.lexists(str(hub_root)):
        return hints
    try:
        with os.scandir(hub_root) as it:
            repo_entries = sorted(it, key=lambda e: e.name)
    except OSError:
        return hints
    for repo in repo_entries:
        if repo.is_symlink() or not repo.is_dir(follow_symlinks=False):
            continue
        snaps = Path(repo.path) / "snapshots"
        if not os.path.lexists(str(snaps)) or os.path.islink(str(snaps)):
            continue
        try:
            with os.scandir(snaps) as snap_it:
                for rev in snap_it:
                    if rev.is_symlink() or not rev.is_dir(follow_symlinks=False):
                        continue
                    with os.scandir(rev.path) as file_it:
                        for item in file_it:
                            if not item.is_symlink():
                                continue
                            try:
                                target = os.readlink(item.path)
                            except OSError:
                                continue
                            blob_name = Path(target).name
                            if blob_name and item.name:
                                hints.setdefault(blob_name, f"{repo.name}/{item.name}")
        except OSError:
            continue
    return hints


def _screen_file(
    *,
    runtime: AiRuntimeId,
    runtime_label: str,
    model_name: str,
    file_path: Path,
    min_bytes: int,
    name_hint: str | None = None,
) -> _ScreenedWeight | None:
    opened = _open_regular_no_follow(file_path)
    if opened is None:
        return None
    fd, st = opened
    try:
        size = int(st.st_size)
        if size < min_bytes:
            return None
        head_bytes = _read_exact_at(fd, 0, min(FINGERPRINT_CHUNK_BYTES, size))
        mid_offset = max(0, (size // 2) - (FINGERPRINT_CHUNK_BYTES // 2))
        mid_bytes = _read_exact_at(fd, mid_offset, min(FINGERPRINT_CHUNK_BYTES, size - mid_offset))
        tail_offset = max(0, size - FINGERPRINT_CHUNK_BYTES)
        tail_bytes = _read_exact_at(fd, tail_offset, min(FINGERPRINT_CHUNK_BYTES, size - tail_offset))
        fmt = _detect_format_family(file_path, head_bytes, runtime, name_hint=name_hint)
        return _ScreenedWeight(
            runtime=runtime,
            runtime_label=runtime_label,
            model_name=model_name,
            path=file_path,
            format_family=fmt,
            size_bytes=size,
            dev=int(st.st_dev),
            ino=int(st.st_ino),
            mtime_ns=int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))),
            nlink=int(st.st_nlink),
            head64k=hashlib.sha256(head_bytes).hexdigest(),
            mid64k=hashlib.sha256(mid_bytes).hexdigest(),
            tail64k=hashlib.sha256(tail_bytes).hexdigest(),
        )
    except OSError:
        return None
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _scan_runtime_weights(
    runtime: AiRuntimeId,
    label: str,
    root: Path,
    *,
    validator: PathValidator,
    min_bytes: int,
    max_entries: int,
    deadline: float,
) -> tuple[AiRuntimeSummary, list[_ScreenedWeight], list[_OllamaModelRecord], ScanStatus]:
    if not os.path.lexists(str(root)):
        return (
            AiRuntimeSummary(
                runtime=runtime,
                label=label,
                root_path=str(root),
                available=False,
                model_count=0,
                total_bytes=0,
                scan_status="complete",
            ),
            [],
            [],
            "complete",
        )

    try:
        validated_root = validator.validate_path(root, scope="ai_weight", allow_dirs=True)
    except PermissionError:
        return (
            AiRuntimeSummary(
                runtime=runtime,
                label=label,
                root_path=str(root),
                available=False,
                scan_status="partial",
            ),
            [],
            [],
            "partial",
        )
    except (PolicyDeniedError, ValidationDahriError):
        return (
            AiRuntimeSummary(
                runtime=runtime,
                label=label,
                root_path=str(root),
                available=False,
                scan_status="partial",
            ),
            [],
            [],
            "partial",
        )

    blob_to_models: dict[str, list[str]] = {}
    ollama_models: list[_OllamaModelRecord] = []
    hf_hints: dict[str, str] = {}
    walk_roots: list[Path] = [validated_root]

    if runtime == "ollama":
        blob_to_models, ollama_models = _parse_ollama_manifests(validated_root)
        blobs_dir = validated_root / "blobs"
        walk_roots = [blobs_dir] if os.path.lexists(str(blobs_dir)) else []
    elif runtime == "huggingface":
        hf_hints = _collect_hf_snapshot_hints(validated_root)

    weights: list[_ScreenedWeight] = []
    total_bytes = 0
    seen_entries = 0
    status: ScanStatus = "complete"
    stack: list[Path] = list(walk_roots)

    while stack:
        if seen_entries >= max_entries or time.monotonic() >= deadline:
            status = "partial"
            break
        cur = stack.pop()
        try:
            cst = os.lstat(str(cur))
        except PermissionError:
            status = "partial"
            continue
        except OSError:
            continue
        if stat.S_ISLNK(cst.st_mode) or not stat.S_ISDIR(cst.st_mode):
            continue
        if getattr(cst, "st_flags", 0) & SF_DATALESS:
            continue

        # Never enter Hugging Face `snapshots/` symlink trees; screen `blobs/` only.
        if runtime == "huggingface" and cur.name == "snapshots":
            continue

        try:
            with os.scandir(cur) as it:
                children = sorted(it, key=lambda e: e.name)
        except PermissionError:
            status = "partial"
            continue
        except OSError:
            continue

        for entry in children:
            seen_entries += 1
            if seen_entries > max_entries or time.monotonic() >= deadline:
                status = "partial"
                break
            if entry.is_symlink() or entry.name.startswith("."):
                continue
            ep = Path(entry.path)
            try:
                est = entry.stat(follow_symlinks=False)
            except PermissionError:
                status = "partial"
                continue
            except OSError:
                continue
            if getattr(est, "st_flags", 0) & SF_DATALESS:
                continue
            if stat.S_ISDIR(est.st_mode):
                if runtime == "huggingface" and entry.name == "snapshots":
                    continue
                stack.append(ep)
                continue
            if not stat.S_ISREG(est.st_mode):
                continue

            if runtime == "huggingface" and ep.parent.name != "blobs":
                continue

            total_bytes += int(est.st_size)
            if int(est.st_size) < min_bytes:
                continue

            name_hint: str | None = None
            if runtime == "ollama":
                linked = blob_to_models.get(ep.name)
                model_name = ", ".join(sorted(set(linked))) if linked else ep.name
            elif runtime == "huggingface":
                name_hint = hf_hints.get(ep.name)
                model_name = name_hint or ep.name
            else:
                with contextlib.suppress(ValueError):
                    model_name = str(ep.relative_to(validated_root))
                if not model_name:
                    model_name = ep.name

            screened = _screen_file(
                runtime=runtime,
                runtime_label=label,
                model_name=model_name,
                file_path=ep,
                min_bytes=min_bytes,
                name_hint=name_hint,
            )
            if screened is not None:
                weights.append(screened)

    summary = AiRuntimeSummary(
        runtime=runtime,
        label=label,
        root_path=str(validated_root),
        available=True,
        model_count=len(weights),
        total_bytes=total_bytes,
        scan_status=status,
    )
    return summary, weights, ollama_models, status


def _group_id_for(key: tuple[AiWeightFormatFamily, int, str, str, str]) -> str:
    raw = f"{key[0]}:{key[1]}:{key[2]}:{key[3]}:{key[4]}"
    return "aicow-" + hashlib.sha256(raw.encode()).hexdigest()[:12]


def _pair_id_for(source_path: str, target_path: str) -> str:
    raw = f"{source_path}->{target_path}"
    return "cowpair-" + hashlib.sha256(raw.encode()).hexdigest()[:12]


def _build_ollama_handoffs(
    ollama_models: Sequence[_OllamaModelRecord],
    duplicated_blob_names: set[str],
) -> list[TerminalHandoff]:
    handoffs: list[TerminalHandoff] = []
    seen_models: set[str] = set()
    for rec in sorted(ollama_models, key=lambda r: (-r.total_bytes, r.model_name)):
        if rec.model_name in seen_models:
            continue
        if not _SAFE_OLLAMA_MODEL_RE.fullmatch(rec.model_name):
            continue
        if any(b in duplicated_blob_names for b in rec.blob_digests):
            continue
        seen_models.add(rec.model_name)
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", rec.model_name).strip("-")
        handoffs.append(
            TerminalHandoff(
                action_id=f"ollama-rm-{slug}",
                title=f"Ollama 모델 정리 · {rec.model_name}",
                reason="다른 앱과 겹치지 않는 Ollama 모델이에요. 사용하지 않는다면 터미널에서 직접 삭제할 수 있어요.",
                command=f"ollama rm {rec.model_name}",
                reversible_note="나중에 `ollama pull` 명령어로 다시 내려받을 수 있어요.",
                requires_sudo=False,
            )
        )
    return handoffs


def _sandbox_screen_cli(payload_json: str) -> None:
    """Entrypoint run inside Process 5 (`orphan-meta-worker.sbpl`) to screen AI weights read-only."""
    spec = json.loads(payload_json)
    home_raw = spec.get("home_dir")
    home_dir = Path(home_raw) if home_raw else None
    min_bytes = int(spec.get("min_bytes", MIN_WEIGHT_BYTES))
    max_entries = int(spec.get("max_entries", MAX_SCAN_ENTRIES))
    timeout_seconds = float(spec.get("timeout_seconds", SCAN_TIMEOUT_S))
    validator = PathValidator(home_dir=home_dir)
    deadline = time.monotonic() + max(0.1, timeout_seconds)

    runtimes_out: list[dict[str, object]] = []
    weights_out: list[dict[str, object]] = []
    ollama_out: list[dict[str, object]] = []
    partial = False

    for item in spec.get("runtimes", []):
        runtime_id: AiRuntimeId = item["runtime"]
        label = str(item["label"])
        root = Path(str(item["root"]))
        summary, weights, ollama_models, rt_status = _scan_runtime_weights(
            runtime_id,
            label,
            root,
            validator=validator,
            min_bytes=min_bytes,
            max_entries=max_entries,
            deadline=deadline,
        )
        if rt_status != "complete":
            partial = True
        runtimes_out.append(summary.model_dump(mode="json"))
        for w in weights:
            weights_out.append(
                {
                    "runtime": w.runtime,
                    "runtime_label": w.runtime_label,
                    "model_name": w.model_name,
                    "path": str(w.path),
                    "format_family": w.format_family,
                    "size_bytes": w.size_bytes,
                    "dev": w.dev,
                    "ino": w.ino,
                    "mtime_ns": w.mtime_ns,
                    "nlink": w.nlink,
                    "head64k": w.head64k,
                    "mid64k": w.mid64k,
                    "tail64k": w.tail64k,
                }
            )
        for rec in ollama_models:
            ollama_out.append(
                {
                    "model_name": rec.model_name,
                    "blob_digests": list(rec.blob_digests),
                    "total_bytes": rec.total_bytes,
                }
            )

    print(
        json.dumps(
            {
                "partial": partial,
                "runtimes": runtimes_out,
                "weights": weights_out,
                "ollama_models": ollama_out,
            },
            ensure_ascii=False,
        )
    )


def _screen_runtimes_via_sandbox(
    resolved_specs: Sequence[tuple[AiRuntimeId, str, Path]],
    *,
    config: DahriConfig,
    validator: PathValidator,
    home_dir: Path | None,
    min_bytes: int,
    max_entries: int,
    timeout_seconds: float,
) -> tuple[list[AiRuntimeSummary], list[_ScreenedWeight], list[_OllamaModelRecord], ScanStatus]:
    from dahri_core.policy.seatbelt import run_in_orphan_meta_sandbox

    existing_meta_roots: list[str] = []
    pre_summaries: dict[AiRuntimeId, AiRuntimeSummary] = {}
    sandbox_items: list[dict[str, str]] = []
    overall_status: ScanStatus = "complete"

    for runtime_id, label, root in resolved_specs:
        if not os.path.lexists(str(root)):
            pre_summaries[runtime_id] = AiRuntimeSummary(
                runtime=runtime_id,
                label=label,
                root_path=str(root),
                available=False,
                model_count=0,
                total_bytes=0,
                scan_status="complete",
            )
            continue
        try:
            validated_root = validator.validate_path(root, scope="ai_weight", allow_dirs=True)
        except (PermissionError, PolicyDeniedError, ValidationDahriError):
            overall_status = "partial"
            pre_summaries[runtime_id] = AiRuntimeSummary(
                runtime=runtime_id,
                label=label,
                root_path=str(root),
                available=False,
                scan_status="partial",
            )
            continue
        real_root = os.path.realpath(str(validated_root))
        existing_meta_roots.append(real_root)
        sandbox_items.append({"runtime": runtime_id, "label": label, "root": real_root})

    if not sandbox_items:
        ordered_summaries = [pre_summaries[rt] for rt, _, _ in resolved_specs]
        return ordered_summaries, [], [], overall_status

    payload = {
        "home_dir": str(home_dir) if home_dir is not None else None,
        "min_bytes": min_bytes,
        "max_entries": max_entries,
        "timeout_seconds": timeout_seconds,
        "runtimes": sandbox_items,
    }
    res = run_in_orphan_meta_sandbox(
        [
            sys.executable,
            "-c",
            "import sys; from dahri_core.maintenance.ai_weights import _sandbox_screen_cli; _sandbox_screen_cli(sys.argv[1])",
            json.dumps(payload, ensure_ascii=False),
        ],
        config=config,
        meta_roots=existing_meta_roots,
        timeout_s=max(10.0, timeout_seconds + 5.0),
    )
    if res.returncode != 0 or not res.stdout.strip():
        overall_status = "partial"
        for item in sandbox_items:
            rt_id: AiRuntimeId = item["runtime"]  # type: ignore[assignment]
            pre_summaries[rt_id] = AiRuntimeSummary(
                runtime=rt_id,
                label=item["label"],
                root_path=item["root"],
                available=False,
                scan_status="partial",
            )
        return [pre_summaries[rt] for rt, _, _ in resolved_specs], [], [], overall_status

    parsed = json.loads(res.stdout.strip().splitlines()[-1])
    if parsed.get("partial"):
        overall_status = "partial"
    for raw_rt in parsed.get("runtimes", []):
        rt_summary = AiRuntimeSummary.model_validate(raw_rt)
        pre_summaries[rt_summary.runtime] = rt_summary

    weights = [
        _ScreenedWeight(
            runtime=w["runtime"],
            runtime_label=w["runtime_label"],
            model_name=w["model_name"],
            path=Path(w["path"]),
            format_family=w["format_family"],
            size_bytes=int(w["size_bytes"]),
            dev=int(w["dev"]),
            ino=int(w["ino"]),
            mtime_ns=int(w["mtime_ns"]),
            nlink=int(w["nlink"]),
            head64k=str(w["head64k"]),
            mid64k=str(w["mid64k"]),
            tail64k=str(w["tail64k"]),
        )
        for w in parsed.get("weights", [])
    ]
    ollama_models = [
        _OllamaModelRecord(
            model_name=str(m["model_name"]),
            blob_digests=tuple(str(d) for d in m.get("blob_digests", [])),
            total_bytes=int(m["total_bytes"]),
        )
        for m in parsed.get("ollama_models", [])
    ]
    return [pre_summaries[rt] for rt, _, _ in resolved_specs], weights, ollama_models, overall_status


def scan_ai_weights_inventory(
    state: DahriAppState | None = None,
    *,
    platform: PlatformAdapter | None = None,
    config: DahriConfig | None = None,
    home_dir: Path | None = None,
    roots_override: Mapping[str, Path] | None = None,
    min_bytes: int = MIN_WEIGHT_BYTES,
    max_entries: int = MAX_SCAN_ENTRIES,
    timeout_seconds: float = SCAN_TIMEOUT_S,
    use_sandbox: bool = True,
    now: datetime | None = None,
) -> AiWeightsInventoryResponse:
    """Read-only inventory of local AI weights across 5 runtimes with 3-chunk duplicate screening."""
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    validator = PathValidator(home_dir=home_dir)
    resolved_specs = _resolve_runtime_roots(home_dir=home_dir, roots_override=roots_override)
    active_config = config if config is not None else (state.config if state is not None else None)

    if use_sandbox and active_config is not None and sys.platform == "darwin":
        runtimes, all_weights, all_ollama_models, overall_status = _screen_runtimes_via_sandbox(
            resolved_specs,
            config=active_config,
            validator=validator,
            home_dir=home_dir,
            min_bytes=min_bytes,
            max_entries=max_entries,
            timeout_seconds=timeout_seconds,
        )
    else:
        deadline = time.monotonic() + max(0.1, timeout_seconds)
        runtimes = []
        all_weights = []
        all_ollama_models = []
        overall_status = "complete"
        for runtime_id, label, root in resolved_specs:
            summary, weights, ollama_models, rt_status = _scan_runtime_weights(
                runtime_id,
                label,
                root,
                validator=validator,
                min_bytes=min_bytes,
                max_entries=max_entries,
                deadline=deadline,
            )
            runtimes.append(summary)
            all_weights.extend(weights)
            all_ollama_models.extend(ollama_models)
            if rt_status != "complete":
                overall_status = "partial"

    buckets: dict[tuple[AiWeightFormatFamily, int, str, str, str], list[_ScreenedWeight]] = {}
    for w in all_weights:
        buckets.setdefault(w.fingerprint_key(), []).append(w)

    candidate_groups = [grp for grp in buckets.values() if len(grp) >= 2]
    candidate_paths: list[Path] = [w.path for grp in candidate_groups for w in grp]

    active_platform = platform if platform is not None else (state.platform if state is not None else None)
    private_sizes: dict[str, int] = {}
    if candidate_paths and active_platform is not None:
        with contextlib.suppress(DahriError, OSError):
            metrics = active_platform.probe_storage_metrics(candidate_paths=candidate_paths)
            private_sizes = dict(metrics.private_sizes_by_path)

    duplicate_groups: list[AiWeightDuplicateGroup] = []
    duplicated_ollama_blobs: set[str] = set()

    for grp in candidate_groups:
        ordered = sorted(
            grp,
            key=lambda w: (_RUNTIME_PRIORITY.get(w.runtime, 99), str(w.path)),
        )
        primary = ordered[0]
        targets = ordered[1:]
        for item in ordered:
            if item.runtime == "ollama":
                duplicated_ollama_blobs.add(item.path.name)

        file_entries: list[AiWeightFileEntry] = []
        suggested_targets: list[str] = []
        reclaimable_bytes = 0
        has_same_volume_target = False
        all_targets_shared = True

        for idx, item in enumerate(ordered):
            p_str = str(item.path)
            priv = private_sizes.get(p_str)
            is_shared = priv is not None and priv == 0
            is_primary = idx == 0
            file_entries.append(
                AiWeightFileEntry(
                    runtime=item.runtime,
                    runtime_label=item.runtime_label,
                    model_name=item.model_name,
                    path=p_str,
                    format_family=item.format_family,
                    size_bytes=item.size_bytes,
                    private_bytes=priv,
                    already_shared=is_shared,
                    is_primary=is_primary,
                )
            )
            if not is_primary:
                if item.dev != primary.dev:
                    continue
                has_same_volume_target = True
                if not is_shared:
                    all_targets_shared = False
                    suggested_targets.append(p_str)
                    reclaimable_bytes += priv if (priv is not None and priv > 0) else item.size_bytes

        same_volume = all(item.dev == primary.dev for item in targets)
        already_shared_group = has_same_volume_target and all_targets_shared
        can_dedup = bool(suggested_targets) and not already_shared_group
        ineligible_reason: str | None = None
        if not has_same_volume_target:
            ineligible_reason = "서로 다른 볼륨에 있어 하나로 합칠 수 없어요."
        elif already_shared_group:
            ineligible_reason = "이미 합쳐져 있어 추가 확보할 공간이 없어요."

        gid = _group_id_for(primary.fingerprint_key())
        duplicate_groups.append(
            AiWeightDuplicateGroup(
                group_id=gid,
                format_family=primary.format_family,
                size_bytes=primary.size_bytes,
                reclaimable_bytes=0 if already_shared_group else reclaimable_bytes,
                already_shared=already_shared_group,
                badge_ko=SHARED_BADGE_KO if already_shared_group else None,
                same_volume=same_volume,
                can_deduplicate=can_dedup,
                ineligible_reason_ko=ineligible_reason,
                recommended_source_path=str(primary.path),
                suggested_targets=suggested_targets,
                files=file_entries,
            )
        )

    duplicate_groups.sort(key=lambda g: (g.already_shared, -g.reclaimable_bytes, g.group_id))
    total_bytes = sum(r.total_bytes for r in runtimes)
    total_reclaimable = sum(g.reclaimable_bytes for g in duplicate_groups)
    handoffs = _build_ollama_handoffs(all_ollama_models, duplicated_ollama_blobs)

    return AiWeightsInventoryResponse(
        scan_status=overall_status,
        runtimes=runtimes,
        duplicate_groups=duplicate_groups,
        ollama_handoffs=handoffs,
        total_bytes=total_bytes,
        reclaimable_bytes=total_reclaimable,
        scanned_at=ts,
    )


def _check_active_handles_for_pair(
    guard: ActiveHandleGuard,
    source_path: Path,
    target_path: Path,
) -> str | None:
    for p in (source_path, target_path):
        blocked, reason = guard.has_open_file_descriptors(p, force_reprobe=True)
        if blocked:
            return reason or f"현재 사용 중인 모델 파일이 열려 있어 안전을 위해 건너뛰었어요: {p.name}"
    return None


def plan_ai_cow_dedup(
    state: DahriAppState,
    req: AiWeightCowPlanRequest | None = None,
    *,
    home_dir: Path | None = None,
    roots_override: Mapping[str, Path] | None = None,
    min_bytes: int = MIN_WEIGHT_BYTES,
    now: datetime | None = None,
) -> AiWeightCowPlanResponse:
    """Verify full 4-MiB streaming SHA-256 + ActiveHandleGuard and mint single-use 0013 plan."""
    effective_req = req or AiWeightCowPlanRequest()
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    inv = scan_ai_weights_inventory(
        state,
        home_dir=home_dir,
        roots_override=roots_override,
        min_bytes=min_bytes,
        now=ts,
    )
    selected_ids = set(effective_req.group_ids) if effective_req.group_ids else None
    validator = PathValidator(home_dir=home_dir)
    guard: ActiveHandleGuard = getattr(state, "handle_guard", None) or ActiveHandleGuard()

    pairs: list[AiWeightCowPairPlan] = []
    skipped_items: list[MaintenanceCandidateItem] = []

    for group in inv.duplicate_groups:
        if selected_ids is not None and group.group_id not in selected_ids:
            continue
        if group.already_shared or not group.suggested_targets:
            continue

        entry_by_path = {f.path: f for f in group.files}
        src_entry = entry_by_path[group.recommended_source_path]
        src_path = validator.validate_path(Path(src_entry.path), scope="ai_weight", allow_dirs=False)
        src_stat = capture_stat_identity(src_path)
        src_sha256: str | None = None

        for target_str in group.suggested_targets:
            dst_entry = entry_by_path[target_str]
            dst_path = validator.validate_path(Path(dst_entry.path), scope="ai_weight", allow_dirs=False)
            dst_stat = capture_stat_identity(dst_path)

            if src_stat.dev != dst_stat.dev or (src_stat.dev, src_stat.ino) == (dst_stat.dev, dst_stat.ino):
                continue

            busy_reason = _check_active_handles_for_pair(guard, src_path, dst_path)
            if busy_reason is not None:
                if selected_ids is not None:
                    raise PolicyDeniedError(
                        busy_reason,
                        param="group_ids",
                        details={"subcode": SUBCODE_ACTIVE_HANDLE},
                    )
                skipped_items.append(
                    MaintenanceCandidateItem(
                        item_id=_pair_id_for(str(src_path), str(dst_path)),
                        domain=AI_COW_DOMAIN,
                        label=dst_entry.model_name,
                        path=str(dst_path),
                        category="ai_weight_cow",
                        size_bytes=dst_entry.size_bytes,
                        net_size_bytes=0,
                        regret_tier=1,
                        selected_by_default=False,
                        disposal_mode="swap",
                        undoable=False,
                        explanation=ExplanationTuple(
                            source_rule="ai_weight_active_handle_guard",
                            size_bytes=dst_entry.size_bytes,
                            regret_tier=1,
                            recoverability="실행 중인 AI 앱을 종료한 뒤 다시 시도해 주세요.",
                            why_safe="사용 중인 모델 파일은 건드리지 않아요.",
                            why_kept_if_filtered=busy_reason,
                        ),
                        expected_stat=dst_stat,
                        protected_reason=busy_reason,
                    )
                )
                continue

            if src_sha256 is None:
                src_sha256 = stream_sha256_4mib(src_path)
            dst_sha256 = stream_sha256_4mib(dst_path)
            if src_sha256 != dst_sha256:
                mismatch_msg = "일부 내용 비교는 같았지만 전체 내용 해시가 달라 안전을 위해 제외했어요."
                skipped_items.append(
                    MaintenanceCandidateItem(
                        item_id=_pair_id_for(str(src_path), str(dst_path)),
                        domain=AI_COW_DOMAIN,
                        label=dst_entry.model_name,
                        path=str(dst_path),
                        category="ai_weight_cow",
                        size_bytes=dst_entry.size_bytes,
                        net_size_bytes=0,
                        regret_tier=1,
                        selected_by_default=False,
                        disposal_mode="swap",
                        undoable=False,
                        explanation=ExplanationTuple(
                            source_rule="ai_weight_full_sha256_guard",
                            size_bytes=dst_entry.size_bytes,
                            regret_tier=1,
                            recoverability="원본 파일 그대로 안전하게 보관했어요.",
                            why_safe="전체 4 MiB 스트리밍 SHA-256이 완전히 일치하는 파일만 하나로 합쳐 정리해요.",
                            why_kept_if_filtered=mismatch_msg,
                        ),
                        expected_stat=dst_stat,
                        protected_reason=mismatch_msg,
                    )
                )
                continue

            reclaimable = (
                dst_entry.private_bytes
                if (dst_entry.private_bytes is not None and dst_entry.private_bytes > 0)
                else dst_entry.size_bytes
            )
            pairs.append(
                AiWeightCowPairPlan(
                    pair_id=_pair_id_for(str(src_path), str(dst_path)),
                    group_id=group.group_id,
                    format_family=group.format_family,
                    source_path=str(src_path),
                    source_runtime=src_entry.runtime,
                    target_path=str(dst_path),
                    target_runtime=dst_entry.runtime,
                    size_bytes=dst_entry.size_bytes,
                    reclaimable_bytes=reclaimable,
                    sha256_full=src_sha256,
                    expected_source=src_stat,
                    expected_target=dst_stat,
                )
            )

    total_reclaimable = sum(p.reclaimable_bytes for p in pairs)
    payload = {
        "kind": AI_COW_PLAN_KIND,
        "pairs": [p.model_dump(mode="json") for p in pairs],
        "skipped_item_ids": [s.item_id for s in skipped_items],
    }
    plan_id, grant = state.maintenance_plans.create_plan(
        domain=AI_COW_DOMAIN,
        scan_status=inv.scan_status,
        target_paths=[p.target_path for p in pairs],
        payload=payload,
        total_bytes=total_reclaimable,
        now=ts,
    )
    return AiWeightCowPlanResponse(
        plan_id=plan_id,
        scan_status=inv.scan_status,
        pairs=pairs,
        skipped_items=skipped_items,
        total_reclaimable_bytes=total_reclaimable,
        approval_grant=grant,
        generated_at=ts,
    )


def _ensure_fake_platform_cow_entries(
    state: DahriAppState,
    source_path: Path,
    expected_source: StatIdentity,
    target_path: Path,
    expected_target: StatIdentity,
) -> tuple[StatIdentity, StatIdentity]:
    if not isinstance(state.platform, InMemoryFakePlatformAdapter):
        return expected_source, expected_target

    resolved_anchors: list[StatIdentity] = []
    for path, exp in ((source_path, expected_source), (target_path, expected_target)):
        key = str(path)
        if key not in state.platform._entries:
            try:
                raw_bytes = path.read_bytes()
            except OSError:
                raw_bytes = b""
            seeded = state.platform.seed_file(
                path,
                content=raw_bytes,
                mtime_ns=exp.mtime_ns,
            )
            resolved_anchors.append(
                StatIdentity(
                    dev=state.platform._dev_id,
                    ino=seeded.inode,
                    mtime_ns=seeded.mtime_ns,
                    size_bytes=seeded.size_bytes,
                    link_count=seeded.hard_link_count,
                )
            )
        else:
            entry = state.platform._entries[key]
            resolved_anchors.append(
                StatIdentity(
                    dev=state.platform._dev_id,
                    ino=entry.inode,
                    mtime_ns=entry.mtime_ns,
                    size_bytes=len(entry.content),
                    link_count=entry.hard_link_count,
                )
            )
    return resolved_anchors[0], resolved_anchors[1]


def execute_ai_cow_dedup(
    state: DahriAppState,
    req: MaintenanceExecuteRequest,
    *,
    home_dir: Path | None = None,
    now: datetime | None = None,
) -> MaintenanceExecuteResponse:
    """Consume single-use 0013 token, re-verify SHA-256 + handles + StatIdentity, and clone-swap to Trash."""
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    claimed = state.maintenance_plans.claim_approval_token(
        plan_id=req.plan_id,
        domain=AI_COW_DOMAIN,
        approval_token=req.approval_token,
        now=ts,
    )
    payload = claimed["payload"]
    if payload.get("kind") != AI_COW_PLAN_KIND:
        raise PolicyDeniedError(
            "요청한 작업 종류와 승인 계획이 일치하지 않아요.",
            param="plan_id",
        )

    planned_pairs = [
        AiWeightCowPairPlan.model_validate(raw) for raw in payload.get("pairs", [])
    ]
    by_id = {p.pair_id: p for p in planned_pairs}

    if not req.selected_item_ids:
        selected_pairs = planned_pairs
    else:
        selected_pairs = []
        seen_ids: set[str] = set()
        for pid in req.selected_item_ids:
            pair = by_id.get(pid)
            if pair is None:
                raise ValidationDahriError(
                    f"승인된 중복 모델 정리 계획에 없는 대상이에요: {pid}",
                    param="selected_item_ids",
                )
            if pid not in seen_ids:
                seen_ids.add(pid)
                selected_pairs.append(pair)

    if not selected_pairs:
        return MaintenanceExecuteResponse(
            plan_id=req.plan_id,
            domain=AI_COW_DOMAIN,
            results=[],
            total_bytes_reclaimed=0,
            quarantine_batch_id=None,
            undoable=False,
            restore_guidance_ko="선택한 중복 모델이 없어 변경된 내용이 없어요.",
            audit_ids=[],
            executed_at=ts,
        )

    validator = PathValidator(home_dir=home_dir)
    guard: ActiveHandleGuard = getattr(state, "handle_guard", None) or ActiveHandleGuard()

    results: list[MaintenanceExecutionItemResult] = []
    audit_ids: list[str] = []
    total_reclaimed = 0

    for pair in selected_pairs:
        try:
            src_path = validator.validate_path(Path(pair.source_path), scope="ai_weight", allow_dirs=False)
            dst_path = validator.validate_path(Path(pair.target_path), scope="ai_weight", allow_dirs=False)

            verify_stat_identity(src_path, pair.expected_source)
            verify_stat_identity(dst_path, pair.expected_target)

            if pair.expected_source.dev != pair.expected_target.dev:
                raise PolicyDeniedError("서로 다른 볼륨 파일은 하나로 합칠 수 없어요.", param="selected_item_ids")

            busy_reason = _check_active_handles_for_pair(guard, src_path, dst_path)
            if busy_reason is not None:
                raise PolicyDeniedError(
                    busy_reason,
                    param="selected_item_ids",
                    details={"subcode": SUBCODE_ACTIVE_HANDLE},
                )

            src_sha = stream_sha256_4mib(src_path)
            dst_sha = stream_sha256_4mib(dst_path)
            if src_sha != pair.sha256_full or dst_sha != pair.sha256_full:
                raise ToctouAnchorDriftError(
                    f"실행 직전 모델 파일 내용이 바뀌어 중단했어요: {dst_path.name}",
                    param="selected_item_ids",
                )

            exp_src, exp_dst = _ensure_fake_platform_cow_entries(
                state,
                src_path,
                pair.expected_source,
                dst_path,
                pair.expected_target,
            )
            cow_res = state.platform.clone_file_cow_to_trash(
                src_path,
                dst_path,
                expected_source=exp_src,
                expected_target=exp_dst,
            )
            trash_path_raw = cow_res.get("trash_path")
            trash_path = str(trash_path_raw) if trash_path_raw else None
            reclaimed = pair.reclaimable_bytes
            total_reclaimed += reclaimed

            results.append(
                MaintenanceExecutionItemResult(
                    item_id=pair.pair_id,
                    path=str(dst_path),
                    outcome="swapped",
                    bytes_reclaimed=reclaimed,
                    trash_path=trash_path,
                    detail_ko="APFS 복제본으로 교체하고 기존 중복 파일은 Finder 휴지통으로 옮겼어요.",
                )
            )
            audit_ids.append(
                state.maintenance_plans.record_audit_entry(
                    plan_id=req.plan_id,
                    domain=AI_COW_DOMAIN,
                    action_id=pair.pair_id,
                    target_path=str(dst_path),
                    outcome="swapped",
                    bytes_reclaimed=reclaimed,
                    trash_path=trash_path,
                    detail={
                        "kind": AI_COW_PLAN_KIND,
                        "group_id": pair.group_id,
                        "source_path": str(src_path),
                        "format_family": pair.format_family,
                        "sha256_full": pair.sha256_full,
                        "source_inode": cow_res.get("source_inode"),
                        "target_inode": cow_res.get("target_inode"),
                    },
                    executed_at=ts,
                )
            )
        except Exception as exc:
            outcome = "blocked" if isinstance(exc, PolicyDeniedError) else "failed"
            error_code: str = exc.code if isinstance(exc, DahriError) else "E_INTERNAL"
            if isinstance(exc, DahriError) and exc.details.get("subcode") == SUBCODE_ACTIVE_HANDLE:
                error_code = SUBCODE_ACTIVE_HANDLE
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain=AI_COW_DOMAIN,
                action_id=pair.pair_id,
                target_path=pair.target_path,
                outcome=outcome,
                bytes_reclaimed=0,
                error_code=error_code,
                detail={"kind": AI_COW_PLAN_KIND, "reason": str(exc)},
                executed_at=ts,
            )
            raise

    publish_maintenance_ledger_committed(
        state,
        domain=AI_COW_DOMAIN,
        plan_id=req.plan_id,
        total_bytes_reclaimed=total_reclaimed,
    )
    return MaintenanceExecuteResponse(
        plan_id=req.plan_id,
        domain=AI_COW_DOMAIN,
        results=results,
        total_bytes_reclaimed=total_reclaimed,
        quarantine_batch_id=None,
        undoable=False,
        restore_guidance_ko="기존 중복 파일은 Finder 휴지통으로 옮겨요. 휴지통을 비우면 물리 여유 공간이 늘어나요.",
        audit_ids=audit_ids,
        executed_at=ts,
    )


__all__ = [
    "AI_COW_DOMAIN",
    "AI_COW_PLAN_KIND",
    "FINGERPRINT_CHUNK_BYTES",
    "MIN_WEIGHT_BYTES",
    "SHARED_BADGE_KO",
    "STREAM_SHA256_CHUNK_BYTES",
    "execute_ai_cow_dedup",
    "plan_ai_cow_dedup",
    "scan_ai_weights_inventory",
    "stream_sha256_4mib",
]
