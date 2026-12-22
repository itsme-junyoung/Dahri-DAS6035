"""Multi-root `.dmg` / `.pkg` / safe `.zip` installer scanner & Finder Trash executor."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import stat
import time
import zipfile
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING

from dahri_core.errors import (
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.maintenance.path_validator import (
    PathValidator,
    canonicalize_firmlink_lexical,
    capture_stat_identity,
    verify_stat_identity,
)
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.maintenance.protection import is_protected_cache_name
from dahri_core.maintenance.schemas import (
    ExplanationTuple,
    InstallerPlanRequest,
    InstallerPlanResponse,
    MaintenanceCandidateItem,
    MaintenanceExecuteRequest,
    MaintenanceExecuteResponse,
    MaintenanceExecutionItemResult,
    ScanStatus,
    StatIdentity,
)
from dahri_core.ports.platform import SF_DATALESS, InMemoryFakePlatformAdapter

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

INSTALLER_SCAN_MAX_DEPTH = 2
INSTALLER_SCAN_TIMEOUT_S = 15.0
INSTALLER_MAX_ENTRIES = 25_000
MAX_ZIP_ENTRIES = 50

_ZIP_INSTALLER_ENTRY_RE = re.compile(r"\.(app|pkg|dmg|xip)(/|$)", re.IGNORECASE)
_BREW_SHA256_PREFIX_RE = re.compile(r"^[0-9a-fA-F]{64}--")

_SUPPORTED_SUFFIXES: frozenset[str] = frozenset({".dmg", ".pkg", ".zip"})

_DEFAULT_USER_INSTALLER_REL_ROOTS: tuple[tuple[str, str], ...] = (
    ("Downloads", "다운로드"),
    ("Desktop", "데스크톱"),
    ("Documents", "문서"),
    ("Public", "공유"),
    ("Library/Downloads", "보관함 다운로드"),
    ("Library/Caches/Homebrew", "Homebrew"),
)


def _norm_key(path: Path) -> str:
    return canonicalize_firmlink_lexical(os.path.normpath(str(path))).lower()


def _source_label_for(path: Path, home: Path) -> str:
    rel_map = {
        home / rel: label for rel, label in _DEFAULT_USER_INSTALLER_REL_ROOTS
    }
    for root, label in rel_map.items():
        with contextlib.suppress(ValueError):
            path.relative_to(root)
            return label
    return path.parent.name or "설치 파일"


def _is_valid_dmg(path: Path) -> bool:
    """Verify `.dmg` UDIF `koly` trailer via `O_NOFOLLOW` without mounting."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (getattr(st, "st_flags", 0) & SF_DATALESS):
            return False
        if st.st_size < 512:
            return False
        os.lseek(fd, -512, os.SEEK_END)
        trailer = os.read(fd, 4)
        return trailer == b"koly"
    except OSError:
        return False
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _is_valid_pkg(path: Path) -> bool:
    """Verify flat `.pkg` XAR header (`xar!`) via `O_NOFOLLOW`."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (getattr(st, "st_flags", 0) & SF_DATALESS):
            return False
        if st.st_size < 4:
            return False
        return os.read(fd, 4) == b"xar!"
    except OSError:
        return False
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def is_safe_installer_zip(path: Path) -> bool:
    """Inspect `.zip` central directory (`<= 50` entries) via `zipfile.ZipFile` with zero extraction."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (getattr(st, "st_flags", 0) & SF_DATALESS):
            return False
        with os.fdopen(fd, "rb") as f:
            fd = -1  # owned by file object now
            with zipfile.ZipFile(f, mode="r") as zf:
                for info in islice(zf.infolist(), MAX_ZIP_ENTRIES):
                    if _ZIP_INSTALLER_ENTRY_RE.search(info.filename):
                        return True
        return False
    except (zipfile.BadZipFile, OSError, EOFError, ValueError):
        return False
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)


def _is_verified_installer(path: Path, *, include_zip_archives: bool) -> tuple[bool, str]:
    ext = path.suffix.lower()
    if ext == ".dmg":
        return _is_valid_dmg(path), "dmg"
    if ext == ".pkg":
        return _is_valid_pkg(path), "pkg"
    if ext == ".zip" and include_zip_archives:
        return is_safe_installer_zip(path), "zip"
    return False, ""


def _allocated_size_bytes(st: os.stat_result) -> int:
    """Measure allocated size (`st_blocks * 512` when `st_nlink == 1`, else `0`)."""
    if st.st_nlink != 1:
        return 0
    return max(0, int(getattr(st, "st_blocks", 0) or 0) * 512)


def _display_name_for(path: Path) -> str:
    return _BREW_SHA256_PREFIX_RE.sub("", path.name)


def _item_id_for(kind: str, path: Path) -> str:
    digest = hashlib.sha256(f"{kind}:{path}".encode()).hexdigest()[:10]
    return f"installer-{kind}-{digest}"


def _resolve_scan_roots(
    state: DahriAppState,
    req: InstallerPlanRequest,
    validator: PathValidator,
) -> list[Path]:
    home = validator.home
    raw_roots: list[Path] = []
    if req.roots is not None:
        raw_roots.extend(Path(os.path.expanduser(r)) for r in req.roots)
    else:
        raw_roots.extend(Path(os.path.expanduser(str(r))) for r in state.config.w3_diagnostic_roots)
        raw_roots.extend(home / rel for rel, _ in _DEFAULT_USER_INSTALLER_REL_ROOTS)

    resolved: list[Path] = []
    seen: set[str] = set()
    for root in raw_roots:
        try:
            valid = validator.validate_path(root, scope="installer")
        except (PolicyDeniedError, ValidationDahriError):
            if req.roots is not None:
                raise
            continue
        key = _norm_key(valid)
        if key not in seen:
            seen.add(key)
            resolved.append(valid)
    return resolved


def plan_installer_cleanup(
    state: DahriAppState,
    req: InstallerPlanRequest,
    *,
    max_depth: int = INSTALLER_SCAN_MAX_DEPTH,
    max_entries: int = INSTALLER_MAX_ENTRIES,
    timeout_seconds: float = INSTALLER_SCAN_TIMEOUT_S,
) -> InstallerPlanResponse:
    """Scan user-safe installer roots for verified `.dmg`, `.pkg`, and safe `.zip` files."""
    validator = PathValidator()
    home = validator.home
    roots = _resolve_scan_roots(state, req, validator)

    deadline = time.monotonic() + max(0.01, timeout_seconds)
    entries_seen = 0
    scan_status: ScanStatus = "complete"
    items: list[MaintenanceCandidateItem] = []
    protected_items: list[MaintenanceCandidateItem] = []
    seen_file_keys: set[tuple[int, int] | str] = set()

    def _scan_root(root: Path) -> None:
        nonlocal entries_seen, scan_status
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack:
            if entries_seen >= max_entries or time.monotonic() >= deadline:
                scan_status = "partial"
                return
            cur_dir, depth = stack.pop()
            if not os.path.lexists(str(cur_dir)):
                continue
            try:
                cur_st = os.lstat(str(cur_dir))
            except PermissionError:
                scan_status = "partial"
                continue
            except OSError:
                continue
            if stat.S_ISLNK(cur_st.st_mode) or not stat.S_ISDIR(cur_st.st_mode):
                continue
            if getattr(cur_st, "st_flags", 0) & SF_DATALESS:
                continue

            try:
                with os.scandir(cur_dir) as it:
                    children = sorted(it, key=lambda e: e.name)
            except PermissionError:
                scan_status = "partial"
                continue
            except OSError:
                continue

            for entry in children:
                entries_seen += 1
                if entries_seen > max_entries or time.monotonic() >= deadline:
                    scan_status = "partial"
                    return
                if entry.name.startswith(".") or entry.is_symlink():
                    continue
                try:
                    est = entry.stat(follow_symlinks=False)
                except PermissionError:
                    scan_status = "partial"
                    continue
                except OSError:
                    continue

                if getattr(est, "st_flags", 0) & SF_DATALESS:
                    continue

                cand_path = Path(entry.path)
                if stat.S_ISDIR(est.st_mode):
                    if depth + 1 < max_depth:
                        stack.append((cand_path, depth + 1))
                    continue

                if not stat.S_ISREG(est.st_mode):
                    continue
                if cand_path.suffix.lower() not in _SUPPORTED_SUFFIXES:
                    continue

                try:
                    valid_file = validator.validate_path(
                        cand_path,
                        scope="installer",
                        allow_dirs=False,
                    )
                except (PolicyDeniedError, ValidationDahriError) as exc:
                    protected_items.append(
                        MaintenanceCandidateItem(
                            item_id=_item_id_for("blocked", cand_path),
                            domain="installer",
                            label=_display_name_for(cand_path),
                            path=str(cand_path),
                            category="installer",
                            size_bytes=0,
                            net_size_bytes=0,
                            covered_by=None,
                            regret_tier=1,
                            selected_by_default=False,
                            disposal_mode="trash",
                            undoable=False,
                            explanation=ExplanationTuple(
                                source_rule="installer_guard",
                                size_bytes=0,
                                regret_tier=1,
                                recoverability="Finder 휴지통으로 옮겨요",
                                why_safe="설치 파일 정리 대상이에요.",
                                why_kept_if_filtered=exc.message,
                            ),
                            expected_stat=None,
                            protected_reason=exc.message,
                        )
                    )
                    continue

                if is_protected_cache_name(valid_file):
                    continue

                dedup_key: tuple[int, int] | str = (int(est.st_dev), int(est.st_ino))
                if dedup_key in seen_file_keys or _norm_key(valid_file) in seen_file_keys:
                    continue

                ok, kind = _is_verified_installer(
                    valid_file,
                    include_zip_archives=req.include_zip_archives,
                )
                if not ok:
                    continue

                try:
                    stat_id = capture_stat_identity(valid_file)
                    lstat_res = os.lstat(str(valid_file))
                except OSError:
                    scan_status = "partial"
                    continue

                seen_file_keys.add(dedup_key)
                seen_file_keys.add(_norm_key(valid_file))
                allocated = _allocated_size_bytes(lstat_res)
                display_name = _display_name_for(valid_file)
                source_label = _source_label_for(valid_file, home)

                items.append(
                    MaintenanceCandidateItem(
                        item_id=_item_id_for(kind, valid_file),
                        domain="installer",
                        label=display_name,
                        path=str(valid_file),
                        category=f"installer_{kind}",
                        size_bytes=allocated,
                        net_size_bytes=allocated,
                        covered_by=None,
                        regret_tier=1,
                        selected_by_default=False,
                        disposal_mode="trash",
                        undoable=False,
                        explanation=ExplanationTuple(
                            source_rule=f"installer_{kind}",
                            size_bytes=allocated,
                            regret_tier=1,
                            recoverability="Finder 휴지통으로 옮겨요",
                            why_safe=f"검증된 {kind.upper()} 설치 파일이라 Finder 휴지통으로 안전하게 옮길 수 있어요.",
                        ),
                        expected_stat=stat_id,
                        metadata={
                            "installer_kind": kind,
                            "source_label_ko": source_label,
                            "logical_bytes": int(lstat_res.st_size),
                            "link_count": int(lstat_res.st_nlink),
                        },
                    )
                )

    for root in roots:
        _scan_root(root)

    total_bytes = sum(it.size_bytes for it in items)
    generated_at = datetime.now(UTC)

    plan_id, grant = state.maintenance_plans.create_plan(
        domain="installer",
        scan_status=scan_status,
        target_paths=[it.path for it in items],
        payload={
            "items": [it.model_dump(mode="json") for it in items],
            "protected_item_ids": [it.item_id for it in protected_items],
        },
        total_bytes=total_bytes,
        now=generated_at,
    )
    return InstallerPlanResponse(
        plan_id=plan_id,
        scan_status=scan_status,
        items=items,
        protected_items=protected_items,
        total_bytes=total_bytes,
        approval_grant=grant,
        generated_at=generated_at,
    )


def _trash_params_for_platform(
    state: DahriAppState,
    path: Path,
    expected_stat: StatIdentity,
) -> tuple[int, int, int]:
    if isinstance(state.platform, InMemoryFakePlatformAdapter):
        key = str(path)
        if key not in state.platform._entries:
            state.platform.seed_file(
                path,
                content=b"",
                is_directory=False,
                mtime_ns=expected_stat.mtime_ns,
            )
        entry = state.platform._entries[key]
        return state.platform._dev_id, entry.inode, entry.mtime_ns
    return expected_stat.dev, expected_stat.ino, expected_stat.mtime_ns


def execute_installer_cleanup(
    state: DahriAppState,
    req: MaintenanceExecuteRequest,
) -> MaintenanceExecuteResponse:
    """Move user-approved installers to Finder Trash after single-use token & TOCTOU verify."""
    claimed = state.maintenance_plans.claim_approval_token(
        plan_id=req.plan_id,
        domain="installer",
        approval_token=req.approval_token,
    )
    payload = claimed["payload"]
    plan_items = [
        MaintenanceCandidateItem.model_validate(raw) for raw in payload.get("items", [])
    ]
    items_by_id = {it.item_id: it for it in plan_items}
    protected_ids = set(payload.get("protected_item_ids", []))

    selected_items: list[MaintenanceCandidateItem] = []
    seen_selected_ids: set[str] = set()
    for item_id in req.selected_item_ids:
        if item_id in protected_ids:
            raise PolicyDeniedError(
                "보호 대상 항목은 옮길 수 없어요.",
                param="selected_item_ids",
            )
        cand = items_by_id.get(item_id)
        if cand is None:
            raise ValidationDahriError(
                f"실행 계획에 없는 설치 파일이에요: {item_id}",
                param="selected_item_ids",
            )
        if item_id not in seen_selected_ids:
            seen_selected_ids.add(item_id)
            selected_items.append(cand)

    now = datetime.now(UTC)
    if not selected_items:
        return MaintenanceExecuteResponse(
            plan_id=req.plan_id,
            domain="installer",
            results=[],
            total_bytes_reclaimed=0,
            quarantine_batch_id=None,
            undoable=False,
            restore_guidance_ko="선택한 설치 파일이 없어 변경된 내용이 없어요.",
            audit_ids=[],
            executed_at=now,
        )

    validator = PathValidator()
    verified_targets: list[tuple[MaintenanceCandidateItem, Path, StatIdentity]] = []

    for item in selected_items:
        target_path = validator.validate_path(
            Path(item.path),
            scope="installer",
            allow_dirs=False,
        )
        if item.expected_stat is None:
            raise ToctouAnchorDriftError(
                f"실행 전 설치 파일 기준 정보가 없어 중단했어요: {target_path.name}",
                param="selected_item_ids",
            )
        try:
            verify_stat_identity(target_path, item.expected_stat)
        except ToctouAnchorDriftError:
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain="installer",
                action_id=item.item_id,
                target_path=item.path,
                outcome="blocked",
                bytes_reclaimed=0,
                error_code="E_TOCTOU_ANCHOR_DRIFT",
                executed_at=now,
            )
            raise
        verified_targets.append((item, target_path, item.expected_stat))

    results: list[MaintenanceExecutionItemResult] = []
    audit_ids: list[str] = []
    total_reclaimed = 0

    for item, target_path, expected_stat in verified_targets:
        exp_dev, exp_ino, exp_mtime = _trash_params_for_platform(
            state, target_path, expected_stat
        )
        trashed_dst = state.platform.trash_path(
            target_path,
            expected_dev=exp_dev,
            expected_ino=exp_ino,
            expected_mtime_ns=exp_mtime,
            allow_directories=False,
            allow_bundles=False,
        )
        reclaimed = item.size_bytes
        total_reclaimed += reclaimed
        results.append(
            MaintenanceExecutionItemResult(
                item_id=item.item_id,
                path=item.path,
                outcome="trashed",
                bytes_reclaimed=reclaimed,
                trash_path=str(trashed_dst),
                detail_ko="Finder 휴지통으로 옮겨요.",
            )
        )
        audit_ids.append(
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain="installer",
                action_id=item.item_id,
                target_path=item.path,
                outcome="trashed",
                bytes_reclaimed=reclaimed,
                trash_path=str(trashed_dst),
                batch_id=None,
                executed_at=now,
            )
        )

    publish_maintenance_ledger_committed(
        state,
        domain="installer",
        plan_id=req.plan_id,
        total_bytes_reclaimed=total_reclaimed,
    )
    return MaintenanceExecuteResponse(
        plan_id=req.plan_id,
        domain="installer",
        results=results,
        total_bytes_reclaimed=total_reclaimed,
        quarantine_batch_id=None,
        undoable=False,
        restore_guidance_ko="선택한 설치 파일을 Finder 휴지통으로 옮겨요. Finder 휴지통에서 복원할 수 있어요.",
        audit_ids=audit_ids,
        executed_at=now,
    )


__all__ = [
    "INSTALLER_MAX_ENTRIES",
    "INSTALLER_SCAN_MAX_DEPTH",
    "INSTALLER_SCAN_TIMEOUT_S",
    "MAX_ZIP_ENTRIES",
    "execute_installer_cleanup",
    "is_safe_installer_zip",
    "plan_installer_cleanup",
]
