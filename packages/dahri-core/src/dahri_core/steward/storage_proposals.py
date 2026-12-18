"""Home evidence. Never prepare a cleanup, discover Git status or expose checkout paths here."""

from __future__ import annotations

import hashlib
import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from dahri_core.config import DahriConfig
from dahri_core.errors import DahriError
from dahri_core.maintenance.installer_scanner import _DEFAULT_USER_INSTALLER_REL_ROOTS
from dahri_core.maintenance.path_validator import PathValidator, capture_stat_identity
from dahri_core.maintenance.schemas import MaintenanceCandidateItem
from dahri_core.steward import cache_followup
from dahri_core.steward.contracts import parse_utc_iso
from dahri_core.steward.copy_ko import format_bytes_ko
from dahri_core.steward.developer_activity import inspect_disconnected_ide_workspaces
from dahri_core.steward.growth import growth_by_subject
from dahri_core.steward.subjects import is_forbidden_subject_root

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState
    from dahri_core.steward.personal_caches import CacheObserver

_LARGE = 512 * 1024**2


class StorageProposal(BaseModel):
    id: str
    kind: Literal["growth", "worktrees", "regrowth", "project", "environment", "large"]
    summary: str
    evidence: list[str]
    destination: Literal["usage", "worktrees", "history", "diagnostics", "installers"]


class StorageProposals(BaseModel):
    items: list[StorageProposal]


def _id(*parts: object) -> str:
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:24]


def _date(stamp: str | datetime) -> str:
    when = stamp if isinstance(stamp, datetime) else parse_utc_iso(stamp)
    return when.astimezone().strftime("%m월 %d일 %H:%M")


def _size(size: int) -> str:
    return format_bytes_ko(size, iec=True)


def recurring_proposals(
    observer: CacheObserver, config: DahriConfig, now: datetime
) -> list[StorageProposal]:
    """Use the return at the actual threshold crossing, not the latest observed size."""
    roots = observer._roots(config)
    counts = cache_followup.regeneration_counts(observer.db, now)
    keys = {key for key, count in counts.items() if cache_followup.is_recurring(count)}
    keys.difference_update(cache_followup.paused_keys(observer.db, now))
    if not keys:
        return []
    targets = {}
    for record in observer.latest_build(roots, config, now):
        key = record.get("target")
        root = roots.get(record["root"])
        if key in keys and root:
            path = root / record["rel"]
            if observer.target(path, roots, config) == key and observer.matches_item(path, record):
                targets[path] = key
    results = []
    for path, effect in cache_followup.latest_effects(observer.db, now, targets).items():
        if not effect.regrown:
            continue
        key = targets[path]
        pct = effect.observed_bytes * 100 // effect.before_bytes
        results.append(
            StorageProposal(
                id=_id(key, effect.moved_at, effect.observed_at),
                kind="regrowth",
                summary=f"{path.parent.name} · {path.name} 캐시가 최근 30일 동안 {counts[key]}번 다시 쌓였습니다.",
                evidence=[
                    f"{_date(effect.moved_at)} 정리 전 {_size(effect.before_bytes)} → "
                    f"{_date(effect.observed_at)} {_size(effect.observed_bytes)} ({pct}%)",
                    "정리 후 7일 안에 이전 크기의 90% 이상으로 두 번 이상 돌아와 기본 선택에서 제외합니다.",
                ],
                destination="history",
            )
        )
    return results


def _project_modified(root: Path, config: DahriConfig) -> datetime | None:
    """Date only the connected directory and its project markers, never infer last use."""
    try:
        times = []
        for name in config.sacred_fences.workspace_marker_files:
            if Path(name).name != name:
                continue
            try:
                st = (root / name).lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(st.st_mode):
                return None
            times.append(st.st_mtime)
        if times:
            return datetime.fromtimestamp(max(root.lstat().st_mtime, *times), UTC)
    except (OSError, ValueError, OverflowError):
        pass
    return None


def _installer_proposals(state: DahriAppState, now: datetime) -> list[StorageProposal]:
    """Read an existing scan only, checking current roots and the recorded file identity."""
    with state.db.read_connection() as conn:
        row = conn.execute(
            """SELECT payload_json, created_at, consumed_at, scan_status FROM maintenance_plans
               WHERE domain='installer' ORDER BY created_at DESC, rowid DESC LIMIT 1"""
        ).fetchone()
    if not row or row["scan_status"] != "complete" or row["consumed_at"]:
        return []
    try:
        measured = parse_utc_iso(row["created_at"])
        payload = json.loads(row["payload_json"])
    except ValueError:
        return []
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        return []
    if not now - timedelta(days=7) <= measured <= now:
        return []
    validator = PathValidator()
    # Do not probe unrelated default roots (Desktop, Documents, Downloads) on Home.
    roots = set(state.config.w3_diagnostic_roots)
    roots.update(validator.home / rel for rel, _ in _DEFAULT_USER_INSTALLER_REL_ROOTS)
    results = []
    for data in payload["items"]:
        if (
            not isinstance(data, dict)
            or type(data.get("size_bytes")) is not int
            or data["size_bytes"] < _LARGE
        ):
            continue
        try:
            item = MaintenanceCandidateItem.model_validate(data)
            path = Path(item.path)
            if (
                item.domain != "installer"
                or item.protected_reason
                or not any(root in path.parents for root in roots)
                or is_forbidden_subject_root(str(path), fences=state.config.sacred_fences)
                or validator.validate_path(path, scope="installer", allow_dirs=False) != path
                or capture_stat_identity(path) != item.expected_stat
            ):
                continue
        except (DahriError, OSError, ValueError):
            continue
        results.append(
            StorageProposal(
                id=_id(item.item_id, item.expected_stat),
                kind="large",
                summary=f"{item.label} 설치 파일 사용량은 {_size(item.size_bytes)}입니다.",
                evidence=[f"{_date(measured)} 설치 파일 검사에서 확인한 디스크 사용량입니다."],
                destination="installers",
            )
        )
    return results


def storage_proposals(state: DahriAppState) -> StorageProposals:
    service = state.steward_service
    config = state.config
    if not config.steward.enabled or service.config is not config:
        return StorageProposals(items=[])
    now = service.clock.now()
    subjects = service.list_subject_defs(refresh=True)
    growth = growth_by_subject(service.store, subjects, now)
    prefs = service.store.list_subject_prefs()
    items = []
    for change in sorted(growth.values(), key=lambda item: -item.delta_bytes):
        git = change.kind == "worktrees"
        label = change.label.rsplit(" · ", 1)[-1] if git else change.label
        previous = parse_utc_iso(change.previous_at).astimezone()
        current = parse_utc_iso(change.measured_at).astimezone()
        baseline = previous.strftime("%H:%M" if previous.date() == current.date() else "%m월 %d일")
        items.append(
            StorageProposal(
                id=change.id,
                kind="worktrees" if git else "growth",
                summary=f"{label} 사용량이 {baseline}보다 {_size(change.delta_bytes)} 늘었습니다.",
                evidence=[
                    f"{_date(change.previous_at)} {_size(change.current_bytes - change.delta_bytes)} → "
                    f"{_date(change.measured_at)} {_size(change.current_bytes)}",
                    change.advice,
                ],
                destination="worktrees" if git else "usage",
            )
        )

    observer = service.personal.caches if service.personal else None
    projects = observer._roots(config).values() if observer else ()
    for subject in subjects:
        sid = subject.subject_id
        path = subject.path
        if not path or not subject.growth_scope or (sid in prefs and prefs[sid].muted):
            continue
        model = sid == "path:ollama_models"
        if not model and path not in projects:
            continue
        points = service.store.growth_series(
            sid, subject.growth_scope, now - timedelta(days=7), now
        )
        if not points:
            continue
        measured, size = points[-1]
        if model:
            if size >= _LARGE and sid not in growth and path == Path.home() / ".ollama/models":
                if not path.is_dir() or path.is_symlink():
                    continue
                # A change under blobs/ need not change the models directory mtime.
                # Use the observed crossing, not the latest reading in the same run.
                crossed = next(
                    (
                        points[i + 1][0]
                        for i in range(len(points) - 2, -1, -1)
                        if points[i][1] < _LARGE
                    ),
                    None,
                )
                items.append(
                    StorageProposal(
                        id=_id(sid, subject.growth_scope, crossed),
                        kind="large",
                        summary=f"Ollama 모델 폴더 사용량은 {_size(size)}입니다.",
                        evidence=[f"{_date(measured)}에 측정한 폴더 전체 사용량입니다."],
                        destination="usage",
                    )
                )
            continue
        modified = _project_modified(path, config)
        if modified and (now - modified).days >= 30:
            items.append(
                StorageProposal(
                    id=_id(subject.growth_scope, modified),
                    kind="project",
                    summary=f"{path.name} 프로젝트 폴더와 설정 파일을 수정한 지 {(now - modified).days}일이 지났습니다.",
                    evidence=[
                        f"진단에 연결한 폴더 · {_date(measured)} 사용량 {_size(size)}",
                        f"마지막 수정 · {_date(modified)}. 하위 파일의 변경 여부는 확인하지 않았습니다.",
                    ],
                    destination="diagnostics",
                )
            )
    if observer and projects:
        items.extend(recurring_proposals(observer, config, now))
    workspaces, _ = inspect_disconnected_ide_workspaces()
    for workspace in workspaces:
        if parse_utc_iso(workspace.last_modified_at) > now:
            continue
        items.append(
            StorageProposal(
                id=_id(
                    workspace.ide,
                    workspace.workspace_id,
                    workspace.target_path,
                    workspace.last_modified_at,
                ),
                kind="environment",
                summary=f"{workspace.ide_label} 작업 공간에 연결된 로컬 경로를 찾을 수 없습니다.",
                evidence=[
                    f"작업 공간 설정 폴더를 마지막으로 수정한 시각은 {_date(workspace.last_modified_at)}입니다.",
                    "프로젝트를 다른 위치로 옮겼는지 확인하세요.",
                ],
                destination="diagnostics",
            )
        )
    items.extend(_installer_proposals(state, now))
    if service.config is not config or state.config is not config:
        return StorageProposals(items=[])
    return StorageProposals(items=items)
