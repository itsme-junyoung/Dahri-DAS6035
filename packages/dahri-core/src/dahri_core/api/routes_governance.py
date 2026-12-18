"""Governance, preview, Finder reveal, onboarding sample-seed, and episodic memory routes."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from dahri_core import product_scope
from dahri_core.api.app import DahriAppState, require_auth
from dahri_core.config import (
    detect_macos_screenshot_dir,
    update_governance_config,
    write_default_config,
)
from dahri_core.errors import (
    SUBCODE_NOT_FOUND,
    PolicyDeniedError,
    ValidationDahriError,
)
from dahri_core.onboarding.sample_seed import (
    SAMPLE_PROMPT_HASH,
    cleanup_onboarding_samples,
    seed_onboarding_samples,
)
from dahri_core.policy.seatbelt import MAX_FILE_MOLE_READ_ROOTS
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ALL_SCAN_EXTS,
    FileRevealRequest,
    FileRevealResponse,
    GovernancePatchRequest,
    GovernanceResponse,
    ManagedRootStatus,
    MemoryDeleteResponse,
    MemoryListResponse,
    OrganizationMode,
    RecommendedW3Root,
    SampleCleanupResponse,
    SampleSeedResponse,
)
from dahri_core.steward.agent_paths import agent_data_roots, in_agent_data
from dahri_core.steward.personal_files import allowed_capture_scope, paused_managed_path
from dahri_core.storage.file_access import (
    load_file_preview,
)
from dahri_core.storage.file_access import (
    reveal_file_in_finder as execute_reveal_file_in_finder,
)

router = APIRouter(prefix="/api/v1", tags=["governance"])
AuthState = Annotated[DahriAppState, Depends(require_auth)]

SCAN_EXTS: frozenset[str] = ALL_SCAN_EXTS


def _not_found(message: str, *, param: str | None = None) -> ValidationDahriError:
    err = ValidationDahriError(message, param=param, details={"subcode": SUBCODE_NOT_FOUND})
    err.http_status = 404
    return err


@router.get("/files/{file_id}/preview")
async def get_file_preview(
    file_id: str,
    state: AuthState,
    size: Annotated[Literal["thumb", "full"], Query()] = "thumb",
) -> Response:
    preview = await load_file_preview(file_id, state, size=size)
    return Response(content=preview.payload, media_type=preview.media_type, headers=preview.headers)


@router.post("/files/reveal", response_model=FileRevealResponse)
async def reveal_file_in_finder(
    req: FileRevealRequest,
    state: AuthState,
) -> FileRevealResponse:
    return await execute_reveal_file_in_finder(req, state)


def _build_recommended_w3_roots(state: DahriAppState) -> list[RecommendedW3Root]:
    connected_real = {
        os.path.realpath(str(r.expanduser())) for r in state.config.w3_diagnostic_roots
    }
    recommended: list[RecommendedW3Root] = []

    downloads_path = Path("~/Downloads").expanduser()
    recommended.append(
        RecommendedW3Root(
            path=str(downloads_path),
            label_ko="다운로드 폴더",
            reason_ko="다운로드 폴더 · 설치 파일(.dmg/.pkg)과 묵은 프로젝트 캐시 정리",
            exists=downloads_path.is_dir(),
            already_connected=os.path.realpath(str(downloads_path)) in connected_real,
        )
    )

    optional_caches = (
        (
            Path("~/Library/Developer/Xcode/DerivedData").expanduser(),
            "Xcode 빌드 캐시",
            "Xcode 빌드 캐시 · 언제든 다시 빌드할 수 있는 파생 데이터",
        ),
        (
            Path("~/Library/Caches/Homebrew").expanduser(),
            "Homebrew 캐시",
            "Homebrew 캐시 · 내려받은 패키지 압축본",
        ),
    )
    for cache_path, label_ko, reason_ko in optional_caches:
        if cache_path.is_dir():
            recommended.append(
                RecommendedW3Root(
                    path=str(cache_path),
                    label_ko=label_ko,
                    reason_ko=reason_ko,
                    exists=True,
                    already_connected=os.path.realpath(str(cache_path)) in connected_real,
                )
            )

    return recommended


def _build_governance_response(state: DahriAppState) -> GovernanceResponse:
    root_statuses: list[ManagedRootStatus] = []
    is_fake = isinstance(state.platform, InMemoryFakePlatformAdapter)

    private = agent_data_roots()
    for root in state.config.w1_managed_roots:
        expanded = root.expanduser()
        if in_agent_data(expanded, private):
            continue
        if paused_managed_path(expanded, state.config):
            root_statuses.append(
                ManagedRootStatus(
                    path=str(expanded), exists=expanded.is_dir(), file_count=0,
                    screenshots_only=expanded in state.config.w1_screenshot_only_roots,
                    organization_paused=True,
                )
            )
            continue
        if is_fake and isinstance(state.platform, InMemoryFakePlatformAdapter):
            fake_count = sum(
                1
                for p_str in state.platform._entries
                if state.policy.is_under_root(Path(p_str), expanded)
                and Path(p_str).suffix.lower() in SCAN_EXTS
                and allowed_capture_scope(Path(p_str), state.config)
            )
            exists = expanded.is_dir() or fake_count > 0
            disk_count = 0
            if expanded.is_dir():
                try:
                    disk_count = sum(
                        1
                        for child in expanded.iterdir()
                        if allowed_capture_scope(child, state.config)
                        and child.is_file()
                        and not child.name.startswith(".")
                        and child.suffix.lower() in SCAN_EXTS
                    )
                except OSError:
                    disk_count = 0
            root_statuses.append(
                ManagedRootStatus(
                    path=str(expanded),
                    exists=exists,
                    file_count=max(fake_count, disk_count),
                )
            )
        else:
            exists = expanded.is_dir()
            file_count = 0
            if exists:
                try:
                    file_count = sum(
                        1
                        for child in expanded.iterdir()
                        if allowed_capture_scope(child, state.config)
                        and child.is_file()
                        and not child.name.startswith(".")
                        and child.suffix.lower() in SCAN_EXTS
                    )
                except OSError:
                    file_count = 0
            root_statuses.append(
                ManagedRootStatus(
                    path=str(expanded), exists=exists, file_count=file_count,
                    screenshots_only=expanded in state.config.w1_screenshot_only_roots,
                )
            )

    w3_statuses: list[ManagedRootStatus] = []
    for w3_root in state.config.w3_diagnostic_roots:
        expanded = w3_root.expanduser()
        if in_agent_data(expanded, private):
            continue
        exists = expanded.is_dir()
        entry_count = 0
        if exists:
            try:
                entry_count = sum(
                    1
                    for child in expanded.iterdir()
                    if not child.name.startswith(".")
                )
            except OSError:
                entry_count = 0
        w3_statuses.append(
            ManagedRootStatus(path=str(expanded), exists=exists, file_count=entry_count)
        )

    detected_screenshot_dir: str | None = None
    screenshot_dir_managed = False
    screenshot_dir_blocked_reason: str | None = None
    if product_scope.SCREENSHOTS:
        try:
            detected_path = detect_macos_screenshot_dir()
            detected_screenshot_dir = str(detected_path)
            managed_real_set = {
                os.path.realpath(str(r.expanduser())) for r in state.config.w1_managed_roots
            }
            screenshot_dir_managed = os.path.realpath(str(detected_path)) in managed_real_set
            try:
                state.policy.validate_managed_root(str(detected_path))
            except (PolicyDeniedError, ValidationDahriError) as exc:
                screenshot_dir_blocked_reason = str(exc)
        except Exception:
            detected_screenshot_dir = None

    with state.db.read_connection() as conn:
        sample_row = conn.execute(
            """
            SELECT 1 FROM action_batches
            WHERE prompt_hash = ?
              AND status IN ('AWAITING_ANSWER', 'AWAITING_APPROVAL', 'AUTO_READY', 'VERIFIED')
            LIMIT 1
            """,
            (SAMPLE_PROMPT_HASH,),
        ).fetchone()
    sample_seeded = sample_row is not None

    return GovernanceResponse(
        w1_managed_roots=root_statuses,
        canonical_destinations={
            k: str(v) for k, v in state.config.canonical_destinations.items()
        },
        sacred_fences=state.config.sacred_fences,
        soft_organize_default=state.config.soft_organize_default,
        organization_mode=state.config.organization_mode,
        root_organization_modes=dict(state.config.root_organization_modes),
        w3_diagnostic_roots=w3_statuses,
        recommended_w3_roots=_build_recommended_w3_roots(state),
        detected_screenshot_dir=detected_screenshot_dir,
        screenshot_dir_managed=screenshot_dir_managed,
        screenshot_dir_blocked_reason=screenshot_dir_blocked_reason,
        onboarding_completed=state.config.onboarding_completed,
        zero_egress_active=True,
        sample_inbox_path=str(state.config.sample_inbox_dir),
        sample_seeded=sample_seeded,
    )


@router.get("/governance", response_model=GovernanceResponse)
async def get_governance(state: AuthState) -> GovernanceResponse:
    return await asyncio.to_thread(_build_governance_response, state)


@router.patch("/governance", response_model=GovernanceResponse)
async def patch_governance(
    req: GovernancePatchRequest,
    state: AuthState,
) -> GovernanceResponse:
    validated_roots: list[Path] | None = None
    if req.w1_managed_roots is not None:
        if len(req.w1_managed_roots) == 0:
            raise ValidationDahriError(
                "At least one managed root folder must be configured",
                param="w1_managed_roots",
            )
        deduped: list[Path] = []
        seen: set[str] = set()
        for raw_root in req.w1_managed_roots:
            canon = state.policy.validate_managed_root(raw_root)
            if canon not in state.config.w1_managed_roots and paused_managed_path(canon, state.config):
                raise PolicyDeniedError(
                    "다운로드 폴더와 스크린샷 전용 폴더는 파일 정리에 연결할 수 없어요.",
                    param="w1_managed_roots",
                )
            key = str(canon)
            if key not in seen:
                seen.add(key)
                deduped.append(canon)
        validated_roots = deduped

    validated_w3_roots: list[Path] | None = None
    if req.w3_diagnostic_roots is not None:
        if len(req.w3_diagnostic_roots) > MAX_FILE_MOLE_READ_ROOTS:
            raise ValidationDahriError(
                f"At most {MAX_FILE_MOLE_READ_ROOTS} W3 diagnostic roots may be configured",
                param="w3_diagnostic_roots",
            )
        deduped_w3: list[Path] = []
        seen_w3: set[str] = set()
        for raw_w3 in req.w3_diagnostic_roots:
            canon_w3 = Path(state.policy.validate_diagnostic_root(raw_w3).path)
            key_w3 = str(canon_w3)
            if key_w3 not in seen_w3:
                seen_w3.add(key_w3)
                deduped_w3.append(canon_w3)
        validated_w3_roots = deduped_w3

    validated_root_modes: dict[str, OrganizationMode] | None = None
    if req.root_organization_modes is not None:
        normalized_modes: dict[str, OrganizationMode] = {}
        for raw_k, mode_val in req.root_organization_modes.items():
            if not raw_k or not raw_k.strip() or "\x00" in raw_k:
                raise ValidationDahriError(
                    "Invalid root key in root_organization_modes",
                    param="root_organization_modes",
                )
            canon_k = os.path.realpath(str(Path(raw_k.strip()).expanduser()))
            normalized_modes[canon_k] = mode_val
        validated_root_modes = normalized_modes

    if not state.config.config_path.exists():
        await asyncio.to_thread(write_default_config, state.config, overwrite=False)

    new_cfg = await asyncio.to_thread(
        update_governance_config,
        state.config.data_dir,
        w1_managed_roots=validated_roots,
        w3_diagnostic_roots=validated_w3_roots,
        organization_mode=req.organization_mode,
        root_organization_modes=validated_root_modes,
        soft_organize_default=req.soft_organize_default,
        onboarding_completed=req.onboarding_completed,
    )
    state.apply_config(new_cfg)
    return await asyncio.to_thread(_build_governance_response, state)


@router.post("/onboarding/sample-seed", response_model=SampleSeedResponse)
async def post_onboarding_sample_seed(state: AuthState) -> SampleSeedResponse:
    async with state.sample_seed_lock:
        return await seed_onboarding_samples(state)


@router.delete("/onboarding/sample-seed", response_model=SampleCleanupResponse)
async def delete_onboarding_sample_seed(state: AuthState) -> SampleCleanupResponse:
    async with state.sample_seed_lock:
        return await cleanup_onboarding_samples(state)


@router.get("/memories", response_model=MemoryListResponse)
async def get_memories(state: AuthState) -> MemoryListResponse:
    memories = await asyncio.to_thread(state.memory_port.list_active_memories)
    return MemoryListResponse(memories=memories)


@router.delete("/memories/{memory_id}", response_model=MemoryDeleteResponse)
async def delete_memory(
    memory_id: str,
    state: AuthState,
) -> MemoryDeleteResponse:
    deleted = await asyncio.to_thread(state.memory_port.revoke_memory, memory_id)
    if not deleted:
        raise _not_found(f"Active memory not found: {memory_id}", param="memory_id")
    return MemoryDeleteResponse(deleted=True, memory_id=memory_id)


__all__ = ["router"]
