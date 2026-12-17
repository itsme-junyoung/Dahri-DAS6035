"""Safe 2-phase Finder Trash cleanup for disconnected Cursor / VS Code / Antigravity workspaces."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dahri_core.errors import (
    SUBCODE_ACTIVE_HANDLE,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.path_validator import (
    PathValidator,
    canonicalize_firmlink_lexical,
    capture_stat_identity,
    verify_stat_identity,
)
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.maintenance.schemas import (
    ExplanationTuple,
    IdeWorkspacePlanRequest,
    IdeWorkspacePlanResponse,
    MaintenanceCandidateItem,
    MaintenanceDomain,
    MaintenanceExecuteRequest,
    MaintenanceExecuteResponse,
    MaintenanceExecutionItemResult,
    ScanStatus,
    StatIdentity,
)
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import DisconnectedIdeWorkspace
from dahri_core.steward.agent_paths import in_agent_data, overlaps_agent_data
from dahri_core.steward.developer_activity import (
    inspect_disconnected_ide_workspaces,
    inspect_single_disconnected_ide_workspace,
    match_allowlisted_ide_workspace_dir,
)

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

IDE_WORKSPACE_DOMAIN: MaintenanceDomain = "uninstall"
IDE_WORKSPACE_PLAN_KIND = "ide_workspace_trash"
IDE_WORKSPACE_ACTION_ID = "ide_workspace_trash"


def _resolve_home(home_dir: Path | None) -> Path:
    raw = (home_dir if home_dir is not None else Path.home()).expanduser()
    return Path(canonicalize_firmlink_lexical(os.path.abspath(str(raw))))


def _normalize_storage_path(raw: str) -> str:
    return canonicalize_firmlink_lexical(os.path.normpath(os.path.expanduser(raw)))


def _item_id_for_workspace(ws: DisconnectedIdeWorkspace) -> str:
    digest = hashlib.sha256(ws.storage_path.encode("utf-8")).hexdigest()[:12]
    return f"idews-{ws.ide}-{digest}"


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
                is_directory=True,
                mtime_ns=expected_stat.mtime_ns,
            )
        entry = state.platform._entries[key]
        return state.platform._dev_id, entry.inode, entry.mtime_ns
    return expected_stat.dev, expected_stat.ino, expected_stat.mtime_ns


def plan_ide_workspace_cleanup(
    state: DahriAppState,
    req: IdeWorkspacePlanRequest,
    *,
    home_dir: Path | None = None,
) -> IdeWorkspacePlanResponse:
    """Scan disconnected IDE workspaceStorage directories and mint a 0013 single-use plan."""
    home = _resolve_home(home_dir)
    validator = PathValidator(home_dir=home)

    requested_paths: set[str] | None = None
    if req.storage_paths:
        requested_paths = set()
        for raw_path in req.storage_paths:
            matched = match_allowlisted_ide_workspace_dir(raw_path, home_dir=home)
            if matched is None:
                raise PolicyDeniedError(
                    "허용된 편집기 작업공간(workspaceStorage) 폴더만 정리할 수 있어요.",
                    param="storage_paths",
                )
            ws_norm = Path(_normalize_storage_path(raw_path))
            if overlaps_agent_data(ws_norm) or in_agent_data(ws_norm):
                raise PolicyDeniedError(
                    "코딩 도구 설정·기록 데이터는 보호하고 있어 정리할 수 없어요.",
                    param="storage_paths",
                )
            valid_ws = validator.validate_path(ws_norm, scope="uninstall", allow_dirs=True)
            requested_paths.add(str(valid_ws))

    discovered, ide_notice = inspect_disconnected_ide_workspaces(home_dir=home)
    selected_workspaces = (
        [ws for ws in discovered if _normalize_storage_path(ws.storage_path) in requested_paths]
        if requested_paths is not None
        else list(discovered)
    )

    items: list[MaintenanceCandidateItem] = []
    valid_workspaces: list[DisconnectedIdeWorkspace] = []
    for ws in selected_workspaces:
        ws_path = Path(ws.storage_path)
        if match_allowlisted_ide_workspace_dir(ws_path, home_dir=home) is None:
            continue
        if overlaps_agent_data(ws_path) or in_agent_data(ws_path):
            continue
        try:
            validated_ws = validator.validate_path(ws_path, scope="uninstall", allow_dirs=True)
            expected_stat = capture_stat_identity(validated_ws)
        except (PolicyDeniedError, ValidationDahriError, OSError):
            continue

        valid_workspaces.append(ws)
        items.append(
            MaintenanceCandidateItem(
                item_id=_item_id_for_workspace(ws),
                domain=IDE_WORKSPACE_DOMAIN,
                label=f"{ws.ide_label} · {ws.workspace_name}",
                path=str(validated_ws),
                category="ide_workspace",
                size_bytes=ws.storage_bytes,
                net_size_bytes=ws.storage_bytes,
                covered_by=None,
                regret_tier=1,
                selected_by_default=True,
                disposal_mode="trash",
                undoable=False,
                explanation=ExplanationTuple(
                    source_rule=f"ide_workspace_{ws.ide}",
                    size_bytes=ws.storage_bytes,
                    regret_tier=1,
                    recoverability="Finder 휴지통으로 옮겨요",
                    why_safe=(
                        f"원래 프로젝트 경로({ws.target_path})가 없어져 연결이 끊긴 "
                        f"{ws.ide_label} 작업공간 데이터예요."
                    ),
                ),
                expected_stat=expected_stat,
                metadata={
                    "ide": ws.ide,
                    "ide_label": ws.ide_label,
                    "workspace_id": ws.workspace_id,
                    "workspace_name": ws.workspace_name,
                    "target_path": ws.target_path,
                    "last_modified_at": ws.last_modified_at,
                },
            )
        )

    scan_status: ScanStatus = "partial" if ide_notice else "complete"
    total_bytes = sum(it.size_bytes for it in items)
    generated_at = datetime.now(UTC)

    plan_payload: dict[str, object] = {
        "plan_kind": IDE_WORKSPACE_PLAN_KIND,
        "items": [it.model_dump(mode="json") for it in items],
    }
    if home_dir is not None:
        plan_payload["home_dir"] = str(home)

    plan_id, grant = state.maintenance_plans.create_plan(
        domain=IDE_WORKSPACE_DOMAIN,
        scan_status=scan_status,
        target_paths=[it.path for it in items],
        payload=plan_payload,
        total_bytes=total_bytes,
        now=generated_at,
    )
    return IdeWorkspacePlanResponse(
        plan_id=plan_id,
        approval_grant=grant,
        scan_status=scan_status,
        items=items,
        workspaces=valid_workspaces,
        ide_notice=ide_notice,
        total_bytes=total_bytes,
        generated_at=generated_at,
    )


def execute_ide_workspace_cleanup(
    state: DahriAppState,
    req: MaintenanceExecuteRequest,
    *,
    home_dir: Path | None = None,
) -> MaintenanceExecuteResponse:
    """Verify/claim 0013 approval token first, re-verify targets & lsof, then move to Finder Trash."""
    peeked = state.maintenance_plans.load_plan(req.plan_id)
    if peeked is not None:
        if peeked.get("domain") != IDE_WORKSPACE_DOMAIN:
            raise ValidationDahriError(
                "요청한 작업 종류와 계획이 일치하지 않아요.",
                param="plan_id",
            )
        peek_payload = peeked.get("payload")
        if not isinstance(peek_payload, dict) or peek_payload.get("plan_kind") != IDE_WORKSPACE_PLAN_KIND:
            raise ValidationDahriError(
                "이 승인 계획은 연결 끊긴 편집기 작업공간 정리가 아니에요.",
                param="plan_id",
            )

    claimed = state.maintenance_plans.claim_approval_token(
        plan_id=req.plan_id,
        domain=IDE_WORKSPACE_DOMAIN,
        approval_token=req.approval_token,
    )
    payload = claimed["payload"]
    if not isinstance(payload, dict) or payload.get("plan_kind") != IDE_WORKSPACE_PLAN_KIND:
        raise ValidationDahriError(
            "이 승인 계획은 연결 끊긴 편집기 작업공간 정리가 아니에요.",
            param="plan_id",
        )

    plan_items = [
        MaintenanceCandidateItem.model_validate(raw) for raw in payload.get("items", [])
    ]
    items_by_id = {it.item_id: it for it in plan_items}

    selected_items: list[MaintenanceCandidateItem] = []
    seen_ids: set[str] = set()
    for item_id in req.selected_item_ids:
        cand = items_by_id.get(item_id)
        if cand is None:
            raise ValidationDahriError(
                f"실행 계획에 없는 작업공간 항목이에요: {item_id}",
                param="selected_item_ids",
            )
        if item_id not in seen_ids:
            seen_ids.add(item_id)
            selected_items.append(cand)

    now = datetime.now(UTC)
    if not selected_items:
        return MaintenanceExecuteResponse(
            plan_id=req.plan_id,
            domain=IDE_WORKSPACE_DOMAIN,
            results=[],
            total_bytes_reclaimed=0,
            quarantine_batch_id=None,
            undoable=False,
            restore_guidance_ko="선택한 작업공간이 없어 변경된 내용이 없어요.",
            audit_ids=[],
            executed_at=now,
        )

    effective_home_raw = home_dir or (
        Path(payload["home_dir"]) if isinstance(payload.get("home_dir"), str) else None
    )
    home = _resolve_home(effective_home_raw)
    validator = PathValidator(home_dir=home)
    guard: ActiveHandleGuard = getattr(state, "handle_guard", None) or ActiveHandleGuard()

    verified_targets: list[tuple[MaintenanceCandidateItem, Path, StatIdentity, DisconnectedIdeWorkspace]] = []
    for item in selected_items:
        raw_path = Path(item.path)
        if overlaps_agent_data(raw_path) or in_agent_data(raw_path):
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain=IDE_WORKSPACE_DOMAIN,
                action_id=IDE_WORKSPACE_ACTION_ID,
                target_path=item.path,
                outcome="blocked",
                bytes_reclaimed=0,
                error_code="E_POLICY_DENIED",
                executed_at=now,
            )
            raise PolicyDeniedError(
                "코딩 도구 설정·기록 데이터는 보호하고 있어 정리할 수 없어요.",
                param="selected_item_ids",
            )

        matched = match_allowlisted_ide_workspace_dir(raw_path, home_dir=home)
        if matched is None:
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain=IDE_WORKSPACE_DOMAIN,
                action_id=IDE_WORKSPACE_ACTION_ID,
                target_path=item.path,
                outcome="blocked",
                bytes_reclaimed=0,
                error_code="E_POLICY_DENIED",
                executed_at=now,
            )
            raise PolicyDeniedError(
                "허용된 편집기 작업공간(workspaceStorage) 폴더만 정리할 수 있어요.",
                param="selected_item_ids",
            )

        ws_dir = validator.validate_path(raw_path, scope="uninstall", allow_dirs=True)
        ide_id, ide_label, _ = matched

        live_ws = inspect_single_disconnected_ide_workspace(
            ws_dir, ide_id=ide_id, ide_label=ide_label
        )
        if live_ws is None:
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain=IDE_WORKSPACE_DOMAIN,
                action_id=IDE_WORKSPACE_ACTION_ID,
                target_path=item.path,
                outcome="blocked",
                bytes_reclaimed=0,
                error_code="E_TOCTOU_ANCHOR_DRIFT",
                executed_at=now,
            )
            raise ToctouAnchorDriftError(
                f"작업공간 상태가 바뀌었거나 원래 폴더가 다시 연결되어 정리를 멈췄어요: {ws_dir.name}",
                param="selected_item_ids",
            )

        if item.expected_stat is None:
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain=IDE_WORKSPACE_DOMAIN,
                action_id=IDE_WORKSPACE_ACTION_ID,
                target_path=item.path,
                outcome="blocked",
                bytes_reclaimed=0,
                error_code="E_TOCTOU_ANCHOR_DRIFT",
                executed_at=now,
            )
            raise ToctouAnchorDriftError(
                f"실행 전 작업공간 기준 정보가 없어 정리를 멈췄어요: {ws_dir.name}",
                param="selected_item_ids",
            )

        try:
            verify_stat_identity(ws_dir, item.expected_stat)
        except ToctouAnchorDriftError:
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain=IDE_WORKSPACE_DOMAIN,
                action_id=IDE_WORKSPACE_ACTION_ID,
                target_path=item.path,
                outcome="blocked",
                bytes_reclaimed=0,
                error_code="E_TOCTOU_ANCHOR_DRIFT",
                executed_at=now,
            )
            raise

        busy, busy_reason = guard.has_open_file_descriptors(ws_dir, force_reprobe=True)
        if busy:
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain=IDE_WORKSPACE_DOMAIN,
                action_id=IDE_WORKSPACE_ACTION_ID,
                target_path=item.path,
                outcome="blocked",
                bytes_reclaimed=0,
                error_code=SUBCODE_ACTIVE_HANDLE,
                detail={"reason": busy_reason or ""},
                executed_at=now,
            )
            raise PolicyDeniedError(
                busy_reason
                or f"열려 있는 작업공간 파일이 있어 안전을 위해 건너뛰었어요: {ws_dir.name}",
                param="selected_item_ids",
                details={"subcode": SUBCODE_ACTIVE_HANDLE},
            )

        verified_targets.append((item, ws_dir, item.expected_stat, live_ws))

    results: list[MaintenanceExecutionItemResult] = []
    audit_ids: list[str] = []
    total_reclaimed = 0

    for item, ws_dir, expected_stat, live_ws in verified_targets:
        exp_dev, exp_ino, exp_mtime = _trash_params_for_platform(state, ws_dir, expected_stat)
        trashed_dst = state.platform.trash_path(
            ws_dir,
            expected_dev=exp_dev,
            expected_ino=exp_ino,
            expected_mtime_ns=exp_mtime,
            allow_directories=True,
            allow_bundles=False,
        )
        reclaimed = item.size_bytes
        total_reclaimed += reclaimed
        results.append(
            MaintenanceExecutionItemResult(
                item_id=item.item_id,
                path=str(ws_dir),
                outcome="trashed",
                bytes_reclaimed=reclaimed,
                trash_path=str(trashed_dst),
                detail_ko="Finder 휴지통으로 옮겼어요.",
            )
        )
        audit_ids.append(
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain=IDE_WORKSPACE_DOMAIN,
                action_id=IDE_WORKSPACE_ACTION_ID,
                target_path=str(ws_dir),
                outcome="trashed",
                bytes_reclaimed=reclaimed,
                trash_path=str(trashed_dst),
                batch_id=None,
                detail={
                    "plan_kind": IDE_WORKSPACE_PLAN_KIND,
                    "item_id": item.item_id,
                    "ide": live_ws.ide,
                    "workspace_id": live_ws.workspace_id,
                    "target_path": live_ws.target_path,
                },
                executed_at=now,
            )
        )

    publish_maintenance_ledger_committed(
        state,
        domain=IDE_WORKSPACE_DOMAIN,
        plan_id=req.plan_id,
        total_bytes_reclaimed=total_reclaimed,
    )
    return MaintenanceExecuteResponse(
        plan_id=req.plan_id,
        domain=IDE_WORKSPACE_DOMAIN,
        results=results,
        total_bytes_reclaimed=total_reclaimed,
        quarantine_batch_id=None,
        undoable=False,
        restore_guidance_ko="선택한 작업공간을 Finder 휴지통으로 옮겼어요. Finder 휴지통에서 복원할 수 있어요.",
        audit_ids=audit_ids,
        executed_at=now,
    )


__all__ = [
    "IDE_WORKSPACE_ACTION_ID",
    "IDE_WORKSPACE_DOMAIN",
    "IDE_WORKSPACE_PLAN_KIND",
    "execute_ide_workspace_cleanup",
    "plan_ide_workspace_cleanup",
]
