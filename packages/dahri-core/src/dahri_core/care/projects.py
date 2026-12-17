"""Show worktree status and reversible project caches, never a Git mutation."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from dahri_core.care.types import CareItem, CareTarget, ProjectStatus, Proposal, Result, digest
from dahri_core.errors import DahriError, ToctouAnchorDriftError
from dahri_core.schemas import CleanupRecipePreview, CleanupRecipeRunRequest, PersonalReviewItem
from dahri_core.steward.cache_followup import CacheEffect, latest_effects
from dahri_core.steward.contracts import to_utc_iso
from dahri_core.steward.copy_ko import format_bytes_ko
from dahri_core.steward.developer_activity import inspect_worktrees
from dahri_core.steward.personal_caches import current_build_sample
from dahri_core.steward.xcode_labels import resolve_xcode_entry_label
from dahri_core.storage.exclusions import STEWARD_QUARANTINE_CACHE_ROOTS, is_quarantine_target
from dahri_core.storage.quarantine_plan import build_quarantine_plan

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

_STATUS = {
    "dirty": "아직 커밋하지 않은 변경 사항이 있어요.",
    "locked": "잠긴 작업 폴더예요.",
    "unmerged": "아직 합치지 않은 작업이 있어요.",
    "busy": "Git 작업이 진행 중이에요.",
    "protected": "접근을 허용한 범위 밖이에요.",
    "recent": "변경 사항이 없어요. 최근 3주 안에 작업했어요.",
    "review": "변경 사항이 없어요. 마지막 커밋 후 3주가 지났어요.",
}


def activity(state: DahriAppState) -> tuple[list[ProjectStatus], str]:
    if not state.config.git_observation_roots:
        return [], ""
    rows, notice = inspect_worktrees(state.policy, state.steward_service.clock.now(), git_only=True)
    return [
        ProjectStatus(
            project=r.project,
            folder=r.folder,
            status=_STATUS.get(r.status, "작업 상태를 확인하지 못했어요."),
        )
        for r in rows
    ], notice or ""


def _targets(state: DahriAppState, paths: list[Path]) -> dict[Path, str]:
    svc = state.steward_service
    if not svc.personal or not paths:
        return {}
    caches = svc.personal.caches
    roots = caches._roots(state.config)
    targets = {}
    for path in paths:
        target = caches.target(path, roots, state.config)
        if not target:
            return {}
        targets[path] = target
    # Git consent is narrower than diagnostic access. Never infer a clean
    # working tree from a repo name or the presence of a .git directory.
    repos = {
        r for r in state.config.git_observation_roots if any(p.is_relative_to(r) for p in paths)
    }
    for repo in repos:
        for path in paths:
            if path.is_relative_to(repo) and any(
                parent != repo and parent.is_relative_to(repo) and (parent / ".git").exists()
                for parent in path.parents
            ):
                return {}
    if repos:
        rows, notice = inspect_worktrees(state.policy, svc.clock.now(), git_only=True)
        if notice:
            return {}
        for repo in repos:
            matches = [r for r in rows if r.project == repo.name and r.folder == repo.name]
            if len(matches) != 1 or matches[0].status not in ("recent", "review"):
                return {}
    return targets


def _project_scope(targets: dict[Path, str]) -> str:
    return digest("project", sorted(targets.values()))


def effect_text(effect: CacheEffect, *, compact: bool = False) -> str:
    moved = effect.moved_at.astimezone().strftime("%m월 %d일 %H:%M")
    observed = effect.observed_at.astimezone().strftime("%m월 %d일 %H:%M")
    before = format_bytes_ko(effect.before_bytes, iec=True)
    after = format_bytes_ko(effect.observed_bytes, iec=True)
    if compact:
        return f"디스크 사용량 · {moved} 이동 전 {before} → {observed}에 {after} 확인"
    result = f"{after}가 다시 쌓인 걸" if effect.regrown else f"디스크 사용량 {after}를"
    return (
        f"{moved}에 옮기기 전 마지막으로 측정한 디스크 사용량은 {before}였어요. "
        f"{observed}에 {result} 확인했어요."
    )


def project_effects(state: DahriAppState, targets: dict[Path, str]) -> dict[Path, str]:
    try:
        effects = latest_effects(state.db, state.steward_service.clock.now(), targets)
        return {path: effect_text(effect, compact=True) for path, effect in effects.items()}
    except sqlite3.Error as exc:
        logging.getLogger(__name__).info("Cache follow-up unavailable (%s)", type(exc).__name__)
        return {}


def _growth_explanation(
    state: DahriAppState, items: list[PersonalReviewItem], targets: dict[Path, str]
) -> tuple[str | None, str | None]:
    svc = state.steward_service
    if not svc.personal:
        return None, None
    try:
        growth = svc.personal.caches.build_growth(state.config, svc.clock.now(), items, targets)
        if not growth:
            return None, None
        start, end, delta = growth
        first, last = start.astimezone(), end.astimezone()
        if first.replace(second=0, microsecond=0) >= last.replace(second=0, microsecond=0):
            return None, None
        until = last.strftime("%H:%M" if first.date() == last.date() else "%m월 %d일 %H:%M")
        return (
            f"{first:%m월 %d일 %H:%M}부터 {until}까지 빌드 캐시 {len(items)}개의 "
            f"디스크 사용량이 {format_bytes_ko(delta, iec=True)} 늘었어요.",
            to_utc_iso(end),
        )
    except Exception as exc:
        # Optional evidence must never invalidate an otherwise safe preview.
        logging.getLogger(__name__).info("Cache history unavailable (%s)", type(exc).__name__)
        return None, None


@dataclass(frozen=True)
class ProjectExperience:
    count: int
    recurring: int
    growth: str | None
    effects: tuple[CacheEffect, ...] = ()


def read_project_experience(state: DahriAppState, item: CareItem) -> ProjectExperience | None:
    """Read scheduled observations only. Never prepare an action or inspect a worktree."""
    svc, config = state.steward_service, state.config
    if (
        item.kind != "project"
        or item.status != "pending"
        or item.automatic
        or not item.insight_id
        or item.count <= 0
        or not config.w3_diagnostic_roots
        or svc.config is not config
        or not svc.steward_config.enabled
        or not svc.personal
    ):
        return None
    try:
        # _prepared_scope checks every key, current file identity and verified moves.
        scope = svc._prepared_scope(item.insight_id)
        if (
            not scope
            or scope.insight_id != item.insight_id
            or scope.target.personal_topic != "build_cache"
            or scope.target.recipe_id != "path_quarantine"
            or len(scope.items) != item.count
        ):
            return None
        caches = svc.personal.caches
        roots = caches._roots(config)
        targets = {}
        for entry in scope.items:
            if not entry.path:
                return None
            path = Path(entry.path)
            target = caches.target(path, roots, config)
            if not target:
                return None
            targets[path] = target
        scope_id = _project_scope(targets)
        with state.db.read_connection() as conn:
            row = conn.execute(
                """SELECT payload_json ->> 'proof' AS proof FROM mac_care_items
                   WHERE id=? AND scope=? AND kind='project' AND status='pending'
                     AND automatic=0 AND payload_json ->> 'insight_id'=?""",
                (item.id, scope_id, item.insight_id),
            ).fetchone()
            if not row or digest("project", scope_id, row["proof"]) != item.id:
                return None
            sample = current_build_sample(conn, svc.clock.now())
            if (
                not sample
                or not conn.execute(
                    """SELECT 1 FROM personal_cache_samples
                   WHERE source='w3' AND scope=? AND measured_at=? AND complete=1""",
                    (caches._scope(roots, config), sample),
                ).fetchone()
            ):
                return None
        growth, measured = _growth_explanation(state, list(scope.items), targets)
        effects = latest_effects(state.db, svc.clock.now(), targets)
        if (
            state.config is not config
            or svc.config is not config
            or (growth and measured != sample)
        ):
            return None
        return ProjectExperience(
            item.count, sum(i.recurring_cache for i in scope.items), growth, tuple(effects.values())
        )
    except (DahriError, OSError, ValueError, sqlite3.Error):
        return None


def _entry_display_name(path: Path) -> str:
    resolved = resolve_xcode_entry_label(path)
    return f"{path.parent.name}/{resolved}" if resolved else f"{path.parent.name}/{path.name}"


class _Binding(NamedTuple):
    key: str
    target: str
    recommended: bool
    size: int
    proof: str


@dataclass(frozen=True)
class ProjectPreview:
    proposal: Proposal
    preview: CleanupRecipePreview
    targets: dict[Path, str]
    bindings: dict[str, _Binding]
    selection_keys: dict[str, str]


async def _prepare_detail(
    state: DahriAppState,
    insight_id: str,
    *,
    item_keys: Sequence[str] | None = None,
    original_nonce: str | None = None,
) -> ProjectPreview | None:
    svc = state.steward_service
    insight = await asyncio.to_thread(svc.store.get_insight, insight_id)
    if (
        not insight
        or insight.payload.personal_topic != "build_cache"
        or insight.recommended_recipe_id != "path_quarantine"
    ):
        return None
    prepared = await svc.prepare_cleanup(
        insight_id, selected_keys=item_keys, original_nonce=original_nonce
    )
    if not prepared:
        return None
    target, items, preview = prepared
    by_path = {item.path: item for item in items}
    path_set = set(preview.paths)
    if (
        target != insight_id
        or preview.recipe_id != "path_quarantine"
        or not preview.run_id
        or not preview.reversible
        or not preview.paths
        or len(preview.paths) != len(items)
        or len(preview.preview_items) != len(items)
        or set(by_path) != path_set
        or {entry.path for entry in preview.preview_items} != path_set
        or set(preview.path_proofs) != path_set
        or not all(preview.path_proofs.values())
        or any(not entry.eligible or entry.bytes <= 0 for entry in preview.preview_items)
    ):
        return None
    paths = [Path(p) for p in preview.paths]
    targets = await asyncio.to_thread(_targets, state, paths)
    if len(targets) != len(items) or not await asyncio.to_thread(_paths_reversibility_ok, state, paths):
        return None
    bindings = {
        entry.path: _Binding(
            by_path[entry.path].key,
            targets[Path(entry.path)],
            not by_path[entry.path].recurring_cache,
            entry.bytes,
            preview.path_proofs[entry.path],
        )
        for entry in preview.preview_items
    }
    keys = sorted(b.key for b in bindings.values())
    names = sorted({p.parent.name for p in paths})
    label = names[0] if len(names) == 1 else f"{names[0]} 외 {len(names) - 1}곳"
    total = sum(b.size for b in bindings.values())
    explanation, measured_at = await asyncio.to_thread(_growth_explanation, state, items, targets)
    proposal = Proposal(
        kind="project",
        label=f"{label} 빌드 캐시",
        project_name=label,
        total_bytes=total,
        insight_id=target,
        count=len(items),
        title=f"{label}의 빌드 캐시를 비울까요?",
        reason=f"빌드 캐시 {len(items)}개의 파일 크기는 총 {format_bytes_ko(total, iec=True)}예요.",
        explanation=explanation,
        growth_measured_at=measured_at,
        details=[
            f"{_entry_display_name(Path(path))} · {format_bytes_ko(binding.size, iec=True)}"
            for path, binding in bindings.items()
        ],
        recurring_cache_indices=[
            index for index, binding in enumerate(bindings.values()) if not binding.recommended
        ],
        action="응, 비워 줘",
        scope_label=f"{label}의 같은 빌드 캐시만 다시 확인해요.",
        scope=_project_scope(targets),
        proof=digest(target, keys, preview.preview_hash),
    )
    # Every choice covers the complete recommendation set, even rows left unchecked.
    context = digest(proposal.id, sorted(bindings.items()))
    selection_keys = {path: digest(context, binding.key) for path, binding in bindings.items()}
    return ProjectPreview(
        proposal.model_copy(update={"members": list(selection_keys.values())}),
        preview, targets, bindings, selection_keys,
    )


def _paths_reversibility_ok(state: DahriAppState, paths: Sequence[Path]) -> bool:
    if not paths:
        return False
    roots = [Path(r).expanduser() for r in state.config.w3_diagnostic_roots]
    for path in paths:
        if not is_quarantine_target(path, roots):
            return False
        stat = state.policy.safe_stat(path)
        if stat is None:
            return False
        writable, same_vol, _ = state.policy.quarantine_volume_state(stat)
        if not writable or not same_vol:
            return False
    try:
        built = build_quarantine_plan(
            [str(p) for p in paths],
            platform=state.platform,
            policy=state.policy,
            extra_allowed_quarantine_roots=STEWARD_QUARANTINE_CACHE_ROOTS,
            reason_note="프로젝트 빌드 캐시 안전 비우기 사전 확인",
        )
    except (DahriError, OSError, ValueError):
        return False
    return built.verdict.decision != "DENY"


def eligible_for_roots(
    state: DahriAppState, item: CareItem, roots: Sequence[str | Path]
) -> bool:
    """Verify a pending project proposal belongs strictly inside current diagnostic roots and passes reversibility."""
    if (
        item.kind != "project"
        or item.status != "pending"
        or item.count <= 0
        or item.automatic
        or not item.insight_id
    ):
        return False
    root_paths = [Path(r).expanduser() for r in roots]
    configured_roots = [Path(r).expanduser() for r in state.config.w3_diagnostic_roots]
    if not root_paths or {str(r) for r in root_paths} != {str(r) for r in configured_roots}:
        return False
    try:
        scope = state.steward_service._prepared_scope(item.insight_id)
    except (DahriError, OSError, ValueError):
        return False
    if (
        scope is None
        or scope.target.personal_topic != "build_cache"
        or scope.target.recipe_id != "path_quarantine"
    ):
        return False
    paths = [Path(row.path) for row in scope.items if row.path]
    if len(paths) != len(scope.items) or len(paths) != item.count:
        return False
    targets = _targets(state, paths)
    if len(targets) != len(paths):
        return False
    with state.db.read_connection() as conn:
        row = conn.execute(
            "SELECT status, scope FROM mac_care_items WHERE id = ?",
            (item.id,),
        ).fetchone()
    scope_digest = _project_scope(targets)
    if row is not None and (row["status"] != "pending" or row["scope"] != scope_digest):
        return False
    return _paths_reversibility_ok(state, paths)


def _confirmed_volume_mismatch(state: DahriAppState, insight_id: str) -> bool:
    """A failed preview alone does not establish that the cache is on another disk."""
    try:
        scope = state.steward_service._prepared_scope(insight_id)
        if not scope or scope.target.personal_topic != "build_cache":
            return False
        for entry in scope.items:
            if entry.path and (stat := state.policy.safe_stat(Path(entry.path))):
                writable, same_volume, _ = state.policy.quarantine_volume_state(stat)
                if writable and not same_volume:
                    return True
    except (DahriError, OSError, ValueError, sqlite3.Error):
        return False
    return False


async def inspect_pending(state: DahriAppState, item: CareItem) -> CareItem:
    """Enrich a pending project CareItem with live verified locations and targets (never persisted)."""
    unverified = item.model_copy(
        update={
            "explanation": None,
            "source_location": None,
            "quarantine_location": None,
            "recurring_cache_indices": [],
            "same_volume": None,
            "targets": [],
        }
    )
    if item.kind != "project" or item.status != "pending" or item.automatic or not item.insight_id:
        return unverified
    detailed = await _prepare_detail(state, item.insight_id)
    if not detailed or detailed.proposal.id != item.id or detailed.proposal.count != item.count:
        if await asyncio.to_thread(_confirmed_volume_mismatch, state, item.insight_id):
            return unverified.model_copy(update={"same_volume": False})
        return unverified
    proposal = detailed.proposal
    effects = await asyncio.to_thread(project_effects, state, detailed.targets)
    parents = sorted({str(p.parent) for p in detailed.targets})
    source_location = parents[0] if len(parents) == 1 else f"{parents[0]} 외 {len(parents) - 1}곳"
    targets = [
        CareTarget(
            name=_entry_display_name(Path(path)),
            source_path=path,
            size_bytes=binding.size,
            selection_key=detailed.selection_keys[path],
            recommended=binding.recommended,
            last_effect=effects.get(Path(path)),
        )
        for path, binding in detailed.bindings.items()
    ]
    return item.model_copy(
        update={
            "explanation": proposal.explanation,
            "project_name": proposal.project_name,
            "total_bytes": proposal.total_bytes,
            "source_location": source_location,
            "quarantine_location": str(state.config.quarantine_dir),
            "recurring_cache_indices": proposal.recurring_cache_indices,
            "same_volume": True,
            "targets": targets,
        }
    )


async def discover(state: DahriAppState, *, scan: bool = False) -> list[Proposal]:
    if not state.config.w3_diagnostic_roots:
        return []
    active = await asyncio.to_thread(
        state.steward_service.store.list_insights,
        bucket="active",
        include_synthetic=False,
        limit=200,
    )
    offers = []
    for item in active:
        if (
            item.payload.personal_topic == "build_cache"
            and item.recommended_recipe_id == "path_quarantine"
        ):
            prepared = await _prepare_detail(state, item.id)
            if prepared:
                offers.append(prepared.proposal)
    return offers


class ProjectPreviewChanged(ToctouAnchorDriftError):
    """Only raised before run_recipe, while we still know no move was attempted."""

    def __init__(self, proposal: Proposal) -> None:
        super().__init__(
            f"‘{proposal.display_project_name}’ 빌드 캐시가 바뀌었거나 상태를 확인할 수 없어 "
            "파일을 옮기지 않았어요. "
            "‘내 Mac 관리’에서 ‘지금 점검’을 누른 뒤 옮길 항목을 다시 선택해 주세요."
        )


async def review_selection(
    state: DahriAppState, proposal: Proposal, selected_keys: list[str] | None
) -> ProjectPreview | None:
    """Reject bad input before claiming the decision. Real drift needs a review receipt."""
    if (
        not selected_keys
        or len(selected_keys) > proposal.count
        or len(set(selected_keys)) != len(selected_keys)
        or not set(selected_keys).issubset(proposal.members)
        or not proposal.insight_id
    ):
        raise ToctouAnchorDriftError("빌드 캐시 목록을 다시 열어 옮길 항목을 선택해 주세요.")
    current = await _prepare_detail(state, proposal.insight_id)
    if current and (current.proposal.id != proposal.id or current.proposal.count != proposal.count):
        current = None
    if current and not set(selected_keys).issubset(current.proposal.members):
        raise ToctouAnchorDriftError("빌드 캐시 목록을 다시 열어 옮길 항목을 선택해 주세요.")
    return current


async def execute(
    state: DahriAppState,
    proposal: Proposal,
    *,
    rule_id: str | None = None,
    reviewed: ProjectPreview | None = None,
) -> Result:
    if rule_id or not proposal.insight_id or not proposal.selected_keys:
        raise ToctouAnchorDriftError("프로젝트 캐시는 매번 확인이 필요해요.")
    if not reviewed or reviewed.proposal.id != proposal.id:
        raise ProjectPreviewChanged(proposal)
    selected = {
        path: reviewed.bindings[path]
        for path, key in reviewed.selection_keys.items() if key in proposal.selected_keys
    }
    if len(selected) != len(proposal.selected_keys):
        raise ProjectPreviewChanged(proposal)
    item_keys = sorted(binding.key for binding in selected.values())
    prepared = reviewed
    if len(selected) < len(reviewed.bindings):
        subset = await _prepare_detail(
            state, proposal.insight_id, item_keys=item_keys, original_nonce=reviewed.preview.nonce
        )
        if not subset or subset.bindings != selected:
            raise ProjectPreviewChanged(proposal)
        prepared = subset
    preview = prepared.preview
    request = CleanupRecipeRunRequest(
        insight_id=proposal.insight_id,
        item_keys=item_keys,
        nonce=preview.nonce,
        preview_hash=preview.preview_hash,
    )
    record = await state.steward_service.run_recipe("path_quarantine", request)
    details = {"batch_id": record.batch_id} if record.batch_id else {}
    # The executor can return a result despite SQLITE_FULL during bookkeeping.
    stored = state.steward_service.store.get_cleanup_run(record.id)
    if (
        record.id != preview.run_id
        or record.recipe_id != "path_quarantine"
        or record.status != "succeeded"
        or record.preview_hash != request.preview_hash
        or not record.batch_id
        or not stored
        or stored.id != record.id
        or stored.recipe_id != record.recipe_id
        or stored.status != record.status
        or stored.batch_id != record.batch_id
        or stored.preview_hash != record.preview_hash
        or not stored.finished_at
        or state.ledger.get_batch_status(record.batch_id) != "VERIFIED"
    ):
        raise ToctouAnchorDriftError("비우기 결과를 확인하지 못했어요.", details=details)
    entries = state.ledger.get_batch_entries(record.batch_id)
    if (
        len(entries) != len(selected)
        or {entry.pre_path for entry in entries} != set(selected)
        or any(
            entry.state != "VERIFIED"
            or entry.batch_id != record.batch_id
            or entry.op_kind != "quarantine_move"
            for entry in entries
        )
    ):
        raise ToctouAnchorDriftError("비우기 항목을 확인하지 못했어요.", details=details)
    receipt = prepared.proposal.model_copy(
        update={
            "scope": proposal.scope,
            "proof": proposal.proof,
            "title": proposal.title,
            "members": proposal.selected_keys,
            "selected_keys": proposal.selected_keys,
        }
    )
    size = format_bytes_ko(sum(b.size for b in selected.values()), iec=True)
    return Result(
        message=(
            f"{receipt.display_project_name}의 빌드 캐시 {receipt.count}개({size})를 "
            "복원 대기함으로 옮겼어요."
        ),
        batch_id=record.batch_id,
        next_scope=prepared.proposal.scope,
        receipt=receipt,
    )
