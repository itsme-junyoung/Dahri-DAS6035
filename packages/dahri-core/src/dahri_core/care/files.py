"""Turn existing, actionable W1 plans into exact, reversible groups of moves."""

from __future__ import annotations

import asyncio
import re
import sqlite3
import stat
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from dahri_core.care.explanation import file_context, folder_label, tag_change
from dahri_core.care.types import Kind, NamingOrder, Proposal, Result, digest
from dahri_core.config import DahriConfig
from dahri_core.errors import DahriError, ToctouAnchorDriftError
from dahri_core.ledger.graduation import rule_matches_observation
from dahri_core.ledger.memory_store import _row_to_active_rule
from dahri_core.ledger.wal_ledger import (
    PreparedEntry,
    RepeatingMoveReservation,
    SelectionReservation,
)
from dahri_core.onboarding.sample_seed import SAMPLE_PROMPT_HASH
from dahri_core.orchestrator.loop import StagedRunResult
from dahri_core.orchestrator.naming import (
    _sanitize_segment,
    classification_tag,
    classify_screenshot_subtype,
    fold_basename_nfc,
    screenshot_tags,
)
from dahri_core.perception.pii_ttl import scan_pii_and_ttl
from dahri_core.policy.broker import resolve_intended_path
from dahri_core.schemas import (
    ALL_SCAN_EXTS,
    ActionBatchPlan,
    ActiveYamlRule,
    ApprovalProof,
    ArtifactObservation,
    FileAnchorStat,
    PolicyVerdict,
    ProposedAction,
)
from dahri_core.steward.contracts import parse_utc_iso
from dahri_core.steward.copy_ko import josa
from dahri_core.steward.personal_files import (
    _name_matches,
    allowed_capture_scope,
    paused_managed_path,
)
from dahri_core.storage.exclusions import SF_DATALESS, is_sacred_protected

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

_MAX_NEW = 4
_MAX_GROUP = 20
SCREENSHOT_OFFER_MIN_COUNT = 10


def _changed() -> ToctouAnchorDriftError:
    return ToctouAnchorDriftError("파일이나 정리 조건이 바뀌었어요. 다시 확인해 주세요.")


def _roots(state: DahriAppState) -> set[Path]:
    roots = set()
    for root in state.config.w1_managed_roots:
        root = root.expanduser()
        if paused_managed_path(root, state.config):
            continue
        try:
            if root.is_dir() and state.policy.validate_managed_root(str(root)) == root:
                roots.add(root)
        except (DahriError, OSError):
            continue
    return roots


def _displayable(name: str) -> bool:
    # macOS inserts a narrow no-break space before AM/PM in capture names.
    return all(c.isprintable() or c in "\u00a0\u202f" for c in name)


def _allowed(path: Path, cfg: DahriConfig) -> bool:
    return (
        path.suffix.lower() in ALL_SCAN_EXTS
        and _displayable(path.name)
        and not path.name.startswith(".")
        and allowed_capture_scope(path, cfg)
        and cfg.resolve_organization_mode_for_path(path) == "move_and_rename"
        and not is_sacred_protected(path, cfg.sacred_fences)
        and not scan_pii_and_ttl("", filename=path.name).contains_pii
    )


def _new_paths(state: DahriAppState) -> list[Path]:
    """Only new direct children. Do not ask the model to replan every indexed or undone file."""
    paths: list[Path] = []
    with state.db.read_connection() as conn:
        for root in sorted(_roots(state)):
            try:
                for path in root.iterdir():
                    if not _allowed(path, state.config):
                        continue
                    info = path.lstat()
                    if (
                        not stat.S_ISREG(info.st_mode)
                        or info.st_nlink != 1
                        or getattr(info, "st_flags", 0) & SF_DATALESS
                    ):
                        continue
                    if conn.execute(
                        "SELECT 1 FROM files WHERE current_path=? AND inode=? LIMIT 1",
                        (str(path), info.st_ino),
                    ).fetchone():
                        continue
                    paths.append(path)
                    if len(paths) >= _MAX_NEW:
                        return paths
            except OSError:
                continue
    return paths


async def _stage_new(state: DahriAppState) -> None:
    # One file at a time preserves W1's ambiguity checks and graduated-rule routing.
    cfg = state.config
    for path in await asyncio.to_thread(_new_paths, state):
        if cfg is not state.config or not state.steward_service.steward_config.enabled:
            break
        try:
            anchor = await asyncio.to_thread(state.platform.stat_identity, path)
            if (
                anchor.is_dataless
                or anchor.is_package_or_bundle
                or anchor.is_symlink
                or anchor.hard_link_count != 1
                or path.resolve() != path
                or cfg is not state.config
            ):
                continue
            result = await state.orchestrator.scan_new_files([path])
            if isinstance(result, StagedRunResult):
                for obs in result.observations:
                    await state.index.aupsert_observation(obs)
                state.broadcaster.publish(
                    "batch_staged",
                    run_id=result.run_id,
                    data={
                        "batch_id": result.batch_id,
                        "plan_id": result.plan.plan_id,
                        "status": result.status,
                        "action_count": len(result.plan.actions),
                    },
                )
        except (OSError, DahriError) as exc:
            state.steward_service.log("WARNING", "care_file_scan", type(exc).__name__)


# An ambiguity, a parallel pending action or a previous undo/rejection of the same
# file must not become a new automatic approval just because a watcher staged it.
_ELIGIBLE = """
WITH observed AS (
    SELECT b.batch_id, b.status, a.value AS action, a.value ->> 'source_file_id' AS fid
    FROM action_batches b, json_each(b.plan_json, '$.actions') a
    WHERE b.status != 'VERIFIED'
    UNION ALL
    SELECT batch_id, status, NULL, ambiguity_json ->> 'file_id'
    FROM action_batches WHERE ambiguity_json IS NOT NULL AND status='AWAITING_ANSWER'
), ranked AS (
    SELECT *, count(*) OVER (PARTITION BY fid) AS matches FROM observed
)
SELECT f.*, r.action, r.batch_id FROM ranked r JOIN files f ON f.file_id=r.fid
WHERE r.status='AWAITING_APPROVAL' AND r.matches=1
  AND f.is_stale=0 AND f.is_purged=0 AND f.is_dataless=0 AND f.contains_pii=0
  AND f.current_path=r.action ->> 'source_path' AND f.inode=r.action ->> 'expected_inode'
  AND f.volume_uuid=r.action ->> 'expected_volume_uuid'
  AND f.size_bytes=r.action ->> 'expected_size_bytes'
  AND f.mtime_ns=r.action ->> 'expected_mtime_ns'
  AND f.sha256_head64k=r.action ->> 'expected_sha256_head64k'
  AND NOT EXISTS (SELECT 1 FROM files p WHERE p.current_path=f.current_path
                  AND p.is_stale=0 AND p.file_id!=f.file_id)
ORDER BY f.current_path
"""


def _pending(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    skipped = {
        r[0]
        for r in conn.execute("""
        SELECT m.value FROM mac_care_items i, json_each(i.payload_json, '$.members') m
        WHERE i.status IN ('skipped','review','restored')""")
    }
    return {row["file_id"]: row for row in conn.execute(_ELIGIBLE) if _member(row) not in skipped}


def _member(row: sqlite3.Row) -> str:
    return digest(row["volume_uuid"], row["inode"], row["size_bytes"], row["sha256_head64k"])


def _sources(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    return {
        r["batch_id"]: r
        for r in conn.execute(
            """
        SELECT * FROM action_batches
        WHERE status='AWAITING_APPROVAL' AND approved_by='pending'
          AND trigger_kind IN ('fsevents','manual') AND prompt_hash!=?
          AND ambiguity_json IS NULL AND plan_json ->> 'ambiguity_question' IS NULL
          AND autonomy_tier!='L3' AND plan_json ->> 'autonomy_tier_requested'!='L3'
          AND verdict_json ->> 'decision'='REQUIRE_APPROVAL'
          AND verdict_json ->> 'effective_autonomy_tier'!='L3'
          AND verdict_json ->> 'additional_confirmation_required'=0
          AND NOT EXISTS (SELECT 1 FROM json_each(verdict_json,'$.prechecks') p
                          WHERE p.value ->> 'passed'=0)""",
            (SAMPLE_PROMPT_HASH,),
        )
    }


def _active(conn: sqlite3.Connection) -> list[ActiveYamlRule]:
    return [
        _row_to_active_rule(row)
        for row in conn.execute("""
        SELECT * FROM graduated_rules WHERE status='ACTIVE'
        ORDER BY support_count DESC, approved_at DESC, rule_id ASC""")
    ]


def _matching_rule(
    active: list[ActiveYamlRule],
    row: sqlite3.Row,
    action: ProposedAction,
    anchor: FileAnchorStat,
    target: Path,
) -> ActiveYamlRule | None:
    if (
        action.op != "tag_and_move_rename"
        or not action.rule_match_id
        or target.name != Path(action.source_path).name
    ):
        return None
    obs = ArtifactObservation(
        anchor=anchor,
        ext=row["ext"],
        uttype=row["uttype"],
        perception_tier=row["perception_tier"],
        ocr_text=row["ocr_text"],
        vlm_summary=row["vlm_summary"],
        observed_at=datetime.now(UTC),
    )
    rule = next((r for r in active if rule_matches_observation(r.spec, obs)), None)
    if not rule or rule.rule_id != action.rule_match_id:
        return None
    spec = rule.spec
    if (
        spec.rule_id != rule.rule_id
        or spec.action_op != action.op
        or spec.rename_template
        or spec.destination_root_id != action.destination_root_id
        or spec.relative_subpath != action.relative_subpath
        or list(dict.fromkeys([*anchor.finder_tags, *spec.action_tags])) != action.finder_tags
    ):
        return None
    return rule


def _directory(path: Path) -> tuple[str, int, int, int]:
    """Bind an existing folder or the parent under which W1 will create one."""
    if path.resolve() != path:
        raise _changed()
    while not path.exists() and path != path.parent:
        path = path.parent
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode):
        raise _changed()
    return str(path), info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", 0)


def _names(path: Path, suggested: Path) -> dict[str, str]:
    """Use only the existing W1 suggestion and an unambiguous capture time."""
    if fold_basename_nfc(path.name) == fold_basename_nfc(suggested.name):
        return {}
    stem = unicodedata.normalize("NFC", path.stem)
    match = re.fullmatch(
        r"Screen\s?shot\s+(\d{4}-\d{2}-\d{2})\s+at\s+(\d{1,2}\.\d{2}\.\d{2})\s+(AM|PM)",
        stem,
        re.I,
    )
    if match:
        date, clock, period = match.groups()
    else:
        match = re.fullmatch(
            r"스크린샷\s+(\d{4}-\d{2}-\d{2}|\d{4}\.\s?\d{1,2}\.\s?\d{1,2}\.?)"
            r"\s+(오전|오후)\s+(\d{1,2}\.\d{2}\.\d{2})",
            stem,
        )
        if not match:
            return {}
        date, period, clock = match.groups()
        date = date.rstrip(".").replace(" ", "").replace(".", "-")
    hour, minute, second = map(int, clock.split("."))
    if not 1 <= hour <= 12:
        return {}
    hour = hour % 12 + (12 if period.upper() in ("PM", "오후") else 0)
    try:
        year, month, day = map(int, date.split("-"))
        taken = datetime(year, month, day, hour, minute, second)
    except ValueError:
        return {}
    stamp = taken.strftime("%Y-%m-%d_%H-%M-%S")
    title = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", suggested.stem)
    # The local suggestion is [topic_]summary. Prefer a short phrase over
    # the routing category or a second subject joined with "and".
    topic, _, summary = title.rpartition("_")
    words: dict[str, str] = {}
    for word in _sanitize_segment(summary, max_len=52).split("-"):
        key = word.casefold()
        if key in {"및", "그리고", "and"} and len(words) >= 2:
            break
        if key and key not in {"및", "그리고", "and", "the", "of", "스크린샷", "screenshot"}:
            words.setdefault(key, word)
    if not words:
        return {}
    if len(words) == 1:
        extra = _sanitize_segment(topic).split("-")[0]
        if not extra or extra.casefold() in words:
            extra = "캡처" if "캡처" not in words else "화면"
        words[extra.casefold()] = extra
    title = " ".join(list(words.values())[-3:])
    return {
        "first": f"{stamp}_{title}{path.suffix}",
        "last": f"{title}_{stamp}{path.suffix}",
    }


@dataclass(frozen=True)
class _Move:
    row: sqlite3.Row
    source: sqlite3.Row
    action: ProposedAction
    anchor: FileAnchorStat
    target: Path
    kind: Kind
    topic: str
    rule: ActiveYamlRule | None
    names: dict[str, str]

    @property
    def path(self) -> Path:
        return Path(self.action.source_path)

    @property
    def tags(self) -> list[str]:
        return (
            self.action.finder_tags
            if self.action.op == "tag_and_move_rename"
            else self.anchor.finder_tags
        )

    def with_order(self, order: NamingOrder) -> _Move:
        basename = self.names.get(order)
        return replace(
            self,
            action=self.action.model_copy(update={"new_basename": basename}),
            target=self.target.with_name(basename or self.path.name),
        )

    def scope(self) -> str:
        return digest(
            self.kind,
            str(self.path.parent),
            _directory(self.path.parent),
            self.path.suffix.lower(),
            self.topic,
            self.action.destination_root_id,
            self.action.relative_subpath,
            str(self.target.parent),
            _directory(self.target.parent),
            self.action.op,
            self.target.name == self.path.name,
            self.anchor.finder_tags,
            self.tags,
            self.rule.spec.model_dump() if self.rule else None,
            self.rule.approved_at.isoformat() if self.rule and self.rule.approved_at else None,
        )


def _validate(
    state: DahriAppState,
    moves: list[_Move],
    *,
    auto: bool,
) -> tuple[ActionBatchPlan, PolicyVerdict, list[ActiveYamlRule]]:
    plan = ActionBatchPlan(
        plan_id=f"P-{uuid4().hex}",
        policy_version=state.orchestrator.policy_version,
        routing_pattern="DIRECT_RULE" if auto else "DIRECT_1TURN",
        autonomy_tier_requested="L1" if auto else "L2",
        actions=[m.action for m in moves],
    )
    rule = moves[0].rule
    active = [rule] if auto and rule else []
    return plan, state.policy.validate_plan(plan, active_rules=active), active


def _accepted(verdict: PolicyVerdict, *, auto: bool) -> bool:
    return (
        verdict.decision == ("ALLOW_AUTO" if auto else "REQUIRE_APPROVAL")
        and verdict.effective_autonomy_tier == ("L1" if auto else "L2")
        and not verdict.additional_confirmation_required
        and all(p.passed for p in verdict.prechecks)
    )


def _candidates(state: DahriAppState) -> list[_Move]:
    cfg = state.config
    roots = _roots(state)
    with state.db.read_connection() as conn:
        sources = _sources(conn)
        active = _active(conn)
        pending = _pending(conn)
    moves = []
    for row in pending.values():
        source = sources.get(row["batch_id"])
        path = Path(row["current_path"])
        if not source or path.parent not in roots or not _allowed(path, cfg):
            continue
        action = ProposedAction.model_validate_json(row["action"])
        target = resolve_intended_path(action, cfg)
        if (
            action.entry_kind != "file"
            or action.op not in ("move_rename", "tag_and_move_rename")
            or target is None
            or not target.is_absolute()
            or target.parent == path.parent
            or not _displayable(target.name)
            or any(not _displayable(tag) for tag in action.finder_tags)
            or target.suffix.lower() != path.suffix.lower()
            or target.is_relative_to(cfg.data_dir)
            or row["ext"].lower().lstrip(".") != path.suffix.lower()[1:]
            or scan_pii_and_ttl(
                row["ocr_text"] + "\n" + row["vlm_summary"], filename=target.name
            ).contains_pii
        ):
            continue
        try:
            if path.resolve() != path or not path.is_file() or target.resolve() != target:
                continue
            anchor = state.platform.stat_identity(path)
            if (
                anchor.path != str(path)
                or not state.policy.anchor_matches(action, anchor)
                or anchor.hard_link_count != 1
                or anchor.is_dataless
                or anchor.is_symlink
                or anchor.is_package_or_bundle
                or not anchor.sha256_head64k
            ):
                continue
            kind: Kind = "files"
            if _name_matches(str(path)):
                kind = "screenshots"
            subtype, topic = classify_screenshot_subtype(path.name, row["ocr_text"], path.suffix)
            if subtype == "ephemeral_otp":
                continue
            if topic == "화면캡처" and kind != "screenshots":
                topic = "이미지"
            rule = _matching_rule(active, row, action, anchor, target)
            names = {}
            if kind == "screenshots" and not rule:
                # Older pending plans may contain the full extractor output.
                # Rebuild the preview and its proof, never rewrite the original plan.
                if (
                    action.op == "tag_and_move_rename"
                    and not action.rule_match_id
                    and (
                        len(action.finder_tags) > 5
                        or not set(anchor.finder_tags).issubset(action.finder_tags)
                    )
                ):
                    if len(anchor.finder_tags) > 8:
                        continue
                    tags = screenshot_tags(
                        anchor.finder_tags, action.finder_tags,
                        category=classification_tag(action.destination_root_id or subtype, topic),
                        summary=f"{target.stem} {action.evidence_summary}", ocr=row["ocr_text"],
                    )
                    action = action.model_copy(update={"finder_tags": tags})
                names = _names(path, target)
                action = action.model_copy(update={"new_basename": None})
                target = target.with_name(path.name)
            move = _Move(row, source, action, anchor, target, kind, topic, rule, names)
            if names:
                # The selected preview may use a different basename. Check policy against
                # that actual destination below, not an unused keep-name candidate.
                moves.append(move)
                continue
            _, verdict, _ = _validate(state, [move], auto=bool(rule))
            if rule and _accepted(verdict, auto=True):
                moves.append(move)
            elif _accepted(verdict, auto=False):
                moves.append(replace(move, rule=None))
        except (DahriError, OSError, RuntimeError):
            continue
    counts = Counter(fold_basename_nfc(str(m.target)) for m in moves)
    return [m for m in moves if counts[fold_basename_nfc(str(m.target))] == 1]


def _preview(
    state: DahriAppState, moves: list[_Move], order: NamingOrder, revision: str | None
) -> tuple[Proposal, list[_Move]] | None:
    if order != "keep" and not all(m.names for m in moves):
        return None
    if moves[0].names:
        moves = [m.with_order(order) for m in moves]
        if any(m.target.is_symlink() or m.target.exists() for m in moves):
            return None
    first = moves[0]
    scope = first.scope()
    # Only a destination that already exists can be automatic.
    can_auto = first.rule is not None and first.target.parent.is_dir()
    if len(moves) > 1 or first.names:
        _, verdict, _ = _validate(state, moves, auto=can_auto)
        can_auto = can_auto and _accepted(verdict, auto=True)
        if not can_auto and not _accepted(verdict, auto=False):
            return None
    source, target = folder_label(first.path.parent), folder_label(first.target.parent)
    label = {
        "screenshots": f"스크린샷 {len(moves)}장",
        "downloads": f"다운로드 파일 {len(moves)}개",
        "files": f"파일 {len(moves)}개",
    }[first.kind]
    particle = "을" if first.kind == "screenshots" else "를"
    origin = {"Desktop": "데스크탑", "Downloads": "다운로드 폴더"}.get(source, f"‘{source}’")
    topic = {
        "강의자료": "강의 자료",
        "UI레퍼런스": "UI 참고 자료",
        "화면캡처": "화면 캡처",
        "오류캡처": "오류 화면",
    }.get(first.topic, first.topic)
    unchanged = first.target.name == first.path.name
    changes = "파일 이름은 그대로 둬요." if unchanged else "목록에 표시한 이름으로 바꿔요."
    if order != "keep":
        position = "앞" if order == "first" else "뒤"
        changes = f"추천 이름 {position}에 촬영 시각을 붙여요."
    details = [f"{source}/{m.path.name} → {target}/{m.target.name}" for m in moves]
    tag_note, tag_details = tag_change(first)
    if tag_details:
        details.append(tag_details)
    category = f"{topic} 자료" if topic.isascii() and topic.isalnum() else topic
    ext = first.path.suffix[1:].upper()
    offer = Proposal(
        kind=first.kind,
        naming_order=order if first.kind == "screenshots" else None,
        can_rename=bool(first.names),
        name_example=first.names.get("first" if order == "keep" else order),
        revision=revision,
        label=label,
        count=len(moves),
        title=f"{label}{particle} ‘{first.target.parent.name}’ 폴더로 옮길까요?",
        reason=f"{origin}에서 찾은 {josa(category, '이에요/예요')}. {changes}",
        details=details,
        tag_note=tag_note,
        **file_context(first, moves),
        action="옮기기",
        scope_label=f"{origin}의 {ext} 파일 중 ‘{topic}’ 분류만 ‘{target}’ 폴더로 옮겨요. {changes}",
        scope=scope,
        can_auto=can_auto,
        members=[_member(m.row) for m in moves],
        proof=digest(
            can_auto,
            [[m.action.model_dump(), m.anchor.model_dump(), str(m.target)] for m in moves],
            # A changed W1 recommendation invalidates even a keep-name preview.
            *(
                [[m.row["action"], m.source["plan_id"]] for m in moves]
                if first.kind == "screenshots"
                else []
            ),
        ),
    )
    return offer, moves


def _screenshot_cooldown_active(state: DahriAppState, conn: sqlite3.Connection) -> bool:
    cooldown_hours = state.steward_service.steward_config.cooldown_hours
    if cooldown_hours <= 0:
        return False
    row = conn.execute(
        """SELECT MAX(COALESCE(decided_at, updated_at)) FROM mac_care_items
           WHERE kind='screenshots' AND status='skipped'"""
    ).fetchone()
    if not row or not row[0]:
        return False
    try:
        last_skipped = parse_utc_iso(str(row[0])).astimezone(UTC)
    except ValueError:
        return False
    now = state.steward_service.clock.now().astimezone(UTC)
    return timedelta() <= now - last_skipped < timedelta(hours=cooldown_hours)


def _offers(state: DahriAppState) -> list[tuple[Proposal, list[_Move]]]:
    # Rebuild the exact preview from live W1 actions, never from stored display strings.
    proactive_screenshots = bool(state.steward_service.steward_config.proactive_screenshot_care)
    with state.db.read_connection() as conn:
        preference = conn.execute("SELECT naming_order FROM mac_care_screenshot_naming").fetchone()
        current = [
            Proposal.model_validate_json(row[0])
            for row in conn.execute(
                """SELECT payload_json FROM mac_care_items
                   WHERE kind='screenshots' AND status IN ('pending','running')"""
            )
        ]
        screenshot_in_cooldown = (
            _screenshot_cooldown_active(state, conn) if proactive_screenshots else True
        )
    by_member = {member: p for p in current for member in p.members}
    candidates = _candidates(state)
    screenshot_count = sum(1 for move in candidates if move.kind == "screenshots")
    allow_screenshots = (
        proactive_screenshots
        and not screenshot_in_cooldown
        and screenshot_count >= SCREENSHOT_OFFER_MIN_COUNT
    )
    groups: dict[tuple[str, bool, str | None], list[_Move]] = defaultdict(list)
    for move in candidates:
        if move.kind == "screenshots" and not allow_screenshots:
            continue
        previous = by_member.get(_member(move.row))
        try:
            group = groups[move.scope(), bool(move.names), previous.id if previous else None]
        except (DahriError, OSError, RuntimeError):
            continue
        if len(group) < _MAX_GROUP:
            group.append(move)
    offers = []
    for moves in groups.values():
        previous = by_member.get(_member(moves[0].row))
        if previous and previous.naming_order:
            preview = _preview(state, moves, previous.naming_order, previous.revision)
            if preview and preview[0] == previous:
                offers.append(preview)
                continue
        revision = uuid4().hex if previous else None
        order: NamingOrder = "keep"
        if moves[0].names:
            order = preference[0] if preference else "first"
            if previous and (previous.revision or "").startswith("edit-") and previous.naming_order:
                order = previous.naming_order
        preview = _preview(state, moves, order, revision)
        if not preview and order != "keep":
            preview = _preview(state, moves, "keep", revision)
        if preview:
            offers.append(preview)
    return offers


def revise(state: DahriAppState, proposal: Proposal, order: NamingOrder) -> Proposal:
    for offer, moves in _offers(state):
        if offer != proposal or not offer.can_rename:
            continue
        if preview := _preview(state, moves, order, "edit-" + uuid4().hex):
            return preview[0]
    raise _changed()


async def discover(state: DahriAppState, *, scan: bool = False) -> list[Proposal]:
    if scan:
        await _stage_new(state)
    return [offer for offer, _ in await asyncio.to_thread(_offers, state)]


def _commit(state: DahriAppState, proposal: Proposal, rule_id: str | None) -> Result:
    cfg = state.config
    moves = next((moves for offer, moves in _offers(state) if offer == proposal), None)
    if not moves or (rule_id is not None and not proposal.can_auto):
        raise _changed()
    first = moves[0]
    auto = rule_id is not None
    creating_destination = not first.target.parent.is_dir()
    if auto and creating_destination:
        raise _changed()
    plan, verdict, active = _validate(state, moves, auto=auto)
    if not _accepted(verdict, auto=auto):
        raise _changed()

    def reserve_review(conn: sqlite3.Connection, prepared: list[PreparedEntry]) -> None:
        if cfg is not state.config or not state.steward_service.steward_config.enabled:
            raise _changed()
        pending = _pending(conn)
        rules = _active(conn) if auto else []
        for m, p in zip(moves, prepared, strict=True):
            if (
                pending.get(p.file_id or "") != m.row
                or p.pre_stat != m.anchor
                or p.intended_path != str(m.target)
                or p.intended_tags != m.tags
                or not any(m.path.parent == root.expanduser() for root in cfg.w1_managed_roots)
                or not _allowed(m.path, cfg)
                or resolve_intended_path(m.action, cfg) != m.target
                or m.target.exists()
                or m.target.is_symlink()
                or m.scope() != proposal.scope
                or (auto and _matching_rule(rules, m.row, m.action, p.pre_stat, m.target) != m.rule)
            ):
                raise _changed()

    sources = tuple({m.source["batch_id"]: m.source for m in moves}.values())
    run_id = f"selection:care:{proposal.id}"
    selection = (
        RepeatingMoveReservation(
            plan,
            verdict,
            run_id,
            sources,
            reserve_review,
            rule_id=rule_id,
            scope=proposal.scope,
            item_id=proposal.id,
        )
        if rule_id is not None
        else SelectionReservation(plan, verdict, run_id, sources, reserve_review)
    )
    proof = ApprovalProof(
        actor="auto_l1" if auto else "user",
        approved_at=datetime.now(UTC),
        plan_id=plan.plan_id,
        rule_id=rule_id,
    )
    result = state.ledger.commit_batch(
        f"B-{uuid4().hex}",
        proof,
        active_rules=active,
        selection=selection,
    )
    if result.status != "VERIFIED" or len(result.entries) != len(moves):
        raise _changed()
    return Result(
        message=f"‘{first.target.parent.name}’ 폴더로 옮겼어요.",
        batch_id=result.batch_id,
        next_scope=first.scope() if creating_destination and first.target.parent.is_dir() else None,
    )


async def execute(
    state: DahriAppState,
    proposal: Proposal,
    *,
    rule_id: str | None = None,
) -> Result:
    return await asyncio.to_thread(_commit, state, proposal, rule_id)
