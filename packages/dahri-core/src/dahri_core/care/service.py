"""One-shot decisions and explicit follow-ups on the existing steward clock."""

from __future__ import annotations

import asyncio
import re
import sqlite3
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

from dahri_core import product_scope
from dahri_core.care import files, installers, projects
from dahri_core.care.types import (
    CareBoard,
    CareHistory,
    CareItem,
    CareRule,
    Days,
    Kind,
    Mode,
    NamingOrder,
    ProjectStatus,
    Proposal,
    Result,
    strip_build_cache_suffix,
)
from dahri_core.errors import DahriError, ToctouAnchorDriftError
from dahri_core.ledger.wal_ledger import QUARANTINE_UNDO_BLOCKED
from dahri_core.steward.contracts import to_utc_iso
from dahri_core.steward.personal_caches import current_build_sample

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState
    from dahri_core.config import DahriConfig


class Provider(Protocol):
    async def discover(self, state: DahriAppState, *, scan: bool = False) -> list[Proposal]: ...

    async def execute(
        self, state: DahriAppState, proposal: Proposal, *, rule_id: str | None = None
    ) -> Result: ...


def _changed() -> ToctouAnchorDriftError:
    return ToctouAnchorDriftError("처리 상태나 대상이 바뀌었어요. 다시 확인해 주세요.")


_LEGACY_PROJECT_BOILERPLATE = (
    "원래 위치로 되돌릴 수 있습니다.",
    "원래 위치로 되돌릴 수 있습니다",
    "다음 빌드가 오래 걸릴 수 있습니다.",
    "다음 빌드가 오래 걸릴 수 있습니다",
    "안전하게 복원할 수 있는 작업입니다.",
    "안전하게 복원할 수 있는 작업입니다",
)


_LEGACY_REBUILD_RE = re.compile(r"다시\s+만들\s+수\s+있는\s+폴더")
_LEGACY_ACTION_RE = re.compile(r"^(?:이번만\s+)?임시\s*보관(?:해)?$")
_LEGACY_ASK_RE = re.compile(r"임시\s*보관할까요")
_LEGACY_DONE_RE = re.compile(r"임시\s*보관했습니다")
_LEGACY_BOX_RE = re.compile(r"임시\s*보관함")
_LEGACY_VERB_RE = re.compile(r"임시\s*보관")
_PURGED_UNDO_REASON = "복원 대기함을 비워 되돌릴 수 없어요."
_UNVERIFIED_UNDO_REASON = "이동 결과를 확인하지 못해 되돌릴 수 없어요. 작업 기록을 확인해 주세요."


def _sanitize_project_text(text: str) -> str:
    cleaned = _LEGACY_REBUILD_RE.sub("빌드 캐시", text)
    cleaned = _LEGACY_ASK_RE.sub("비울까요", cleaned)
    cleaned = _LEGACY_DONE_RE.sub("비웠어요", cleaned)
    cleaned = _LEGACY_BOX_RE.sub("복원 대기함", cleaned)
    cleaned = _LEGACY_VERB_RE.sub("비우기", cleaned)
    for phrase in _LEGACY_PROJECT_BOILERPLATE:
        cleaned = cleaned.replace(phrase, "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _fields(row: sqlite3.Row | None) -> dict[str, object]:
    if row is None:
        raise _changed()
    row_keys = set(row.keys())
    data: dict[str, object] = {**Proposal.model_validate_json(row["payload_json"]).model_dump(), **row}
    if data.get("kind") == "project":
        for key in ("title", "reason", "explanation", "message", "completed_message"):
            val = data.get(key)
            if isinstance(val, str):
                cleaned = _sanitize_project_text(val)
                data[key] = cleaned if (cleaned or key != "explanation") else None
        action = data.get("action")
        if isinstance(action, str) and _LEGACY_ACTION_RE.fullmatch(action.strip()):
            data["action"] = "응, 비워 줘"
        label = data.get("label")
        if not data.get("project_name") and isinstance(label, str) and label.endswith(" 빌드 캐시"):
            data["project_name"] = strip_build_cache_suffix(label)
    batch_id = data.get("batch_id")
    if data["kind"] == "project" and data.get("status") == "done":
        data["can_undo"] = False
        data["undo_block_reason"] = _UNVERIFIED_UNDO_REASON
    if isinstance(batch_id, str) and batch_id:
        purged_at = row["batch_purged_at"] if "batch_purged_at" in row_keys else None
        batch_status = row["batch_status"] if "batch_status" in row_keys else None
        data["purged_at"] = str(purged_at) if purged_at is not None else None
        if purged_at is not None:
            data["can_undo"] = False
            data["undo_block_reason"] = _PURGED_UNDO_REASON
        elif data["kind"] == "project":
            data["can_undo"] = data.get("status") == "done" and batch_status == "VERIFIED"
            if data["can_undo"]:
                data["undo_block_reason"] = None
        elif batch_status is not None:
            data["can_undo"] = (
                data.get("status") == "done"
                and data.get("kind") != "installer"
                and str(batch_status) in ("VERIFIED", "EXECUTED")
            )
            data["undo_block_reason"] = None
        elif data.get("status") == "done" and data.get("kind") != "installer":
            data["can_undo"] = True
            data["undo_block_reason"] = None
    return data


def _board_item(row: sqlite3.Row, current_sample: str | None) -> CareItem:
    data = _fields(row)
    if data["kind"] == "project" and (not current_sample or data["growth_measured_at"] != current_sample):
        data["explanation"] = None
    return CareItem.model_validate(data)


def _rule(row: sqlite3.Row) -> CareRule:
    return CareRule.model_validate(_fields(row))


_RULES = """SELECT r.*,i.kind,i.payload_json FROM mac_care_rules r
            JOIN mac_care_items i ON r.source_id=i.id WHERE r.enabled=1"""


class MacCare:
    def __init__(self, state: DahriAppState) -> None:
        self.state = state
        self.db = state.db
        self.svc = state.steward_service
        self.providers: dict[Kind, Provider] = {
            "screenshots": files,
            "files": files,
            "installer": installers,
            "project": projects,
        }
        if not product_scope.SCREENSHOTS:
            self.providers.pop("screenshots")
        self._lock = asyncio.Lock()
        self._last_tick: datetime | None = None
        self._config: DahriConfig | None = None
        self._managed: list[str] = []
        self._notice = ""
        self._activity: tuple[list[ProjectStatus], str] = ([], "")

    def _notify(self) -> None:
        self.state.broadcaster.publish("steward_insight_updated", data={"care": True})

    def recover(self) -> None:
        with self.db.write_transaction() as conn:
            conn.execute("""UPDATE mac_care_rules SET enabled=0 WHERE id IN
                            (SELECT rule_id FROM mac_care_items WHERE status='running')""")
            conn.execute(
                """UPDATE mac_care_items SET status='review', updated_at=?,
                message='정리 중에 따리가 종료됐어요. 작업 기록에서 결과를 확인해 주세요.'
                WHERE status='running'""",
                (to_utc_iso(self.svc.clock.now()),),
            )

    def _item(self, row: sqlite3.Row | None) -> CareItem:
        item = CareItem.model_validate(_fields(row))
        if item.kind == "project" and item.can_undo and item.batch_id:
            ledger = self.state.ledger
            if not ledger.can_restore_quarantine(ledger.get_batch_entries(item.batch_id), item.count):
                return item.model_copy(update={
                    "can_undo": False, "undo_block_reason": QUARANTINE_UNDO_BLOCKED,
                })
        return item

    def board(self) -> CareBoard:
        active = self.svc.steward_config.enabled and self.state.config is self._config
        allow_screenshots = product_scope.SCREENSHOTS and self.svc.steward_config.proactive_screenshot_care
        with self.db.read_connection() as conn:
            sample = current_build_sample(conn, self.svc.clock.now()) if active else None
            items = (
                [
                    item
                    for r in conn.execute(
                        """SELECT i.*, b.status AS batch_status, b.purged_at AS batch_purged_at
                           FROM mac_care_items i
                           LEFT JOIN action_batches b ON b.batch_id = i.batch_id
                           WHERE i.status IN ('pending','running')
                           ORDER BY CASE WHEN i.status='pending' AND i.payload_json ->> 'revision' LIKE 'edit-%'
                                         THEN i.updated_at END DESC, i.updated_at, i.rowid LIMIT 50"""
                    )
                    if r["kind"] in self.providers and (item := _board_item(r, sample))
                    and (allow_screenshots or item.kind != "screenshots" or item.status != "pending")
                ]
                if active
                else []
            )
            recent = [
                self._item(r)
                for r in conn.execute(
                    """SELECT i.*, b.status AS batch_status, b.purged_at AS batch_purged_at
                       FROM mac_care_items i
                       LEFT JOIN action_batches b ON b.batch_id = i.batch_id
                       WHERE i.status IN ('done','review','restored')
                       ORDER BY i.updated_at DESC, i.rowid DESC LIMIT 20"""
                )
            ]
            rules = [_rule(r) for r in conn.execute(_RULES + " ORDER BY r.next_due") if r["kind"] in self.providers]
        activity, notice = self._activity if active else ([], "")
        if not self.svc.steward_config.enabled:
            notice = "자동 점검이 꺼져 있어요. 설정에서 다시 켜 주세요."
        return CareBoard(
            check_notice=self._notice if active else notice,
            items=items,
            recent=recent,
            rules=rules,
            projects=activity,
            project_notice=notice,
            suppressed_insight_ids=self._managed if active else [],
        )

    def history(self, before: str | None = None) -> CareHistory:
        limit = 20
        query = """SELECT i.*, b.status AS batch_status, b.purged_at AS batch_purged_at
                   FROM mac_care_items i
                   LEFT JOIN action_batches b ON b.batch_id = i.batch_id
                   WHERE i.status IN ('done','review','restored','skipped')"""
        if before is not None:
            query += """ AND (i.updated_at,i.id) < (
                            SELECT updated_at,id FROM mac_care_items WHERE id=:before)"""
        query += " ORDER BY i.updated_at DESC, i.id DESC LIMIT :limit"
        with self.db.read_connection() as conn:
            rows = conn.execute(query, {"before": before, "limit": limit + 1}).fetchall()
        items = [self._item(row) for row in rows[:limit]]
        return CareHistory(items=items, next_before=items[-1].id if len(rows) > limit else None)

    def _fetch_item(self, item_id: str, *, kind: Kind | None = None) -> CareItem | None:
        query = """SELECT i.*, b.status AS batch_status, b.purged_at AS batch_purged_at
                   FROM mac_care_items i
                   LEFT JOIN action_batches b ON b.batch_id = i.batch_id
                   WHERE i.id=?"""
        params: tuple[object, ...] = (item_id,)
        if kind is not None:
            query += " AND i.kind=?"
            params = (item_id, kind)
        with self.db.read_connection() as conn:
            row = conn.execute(query, params).fetchone()
        if row is None or (row["status"] == "pending" and row["kind"] not in self.providers):
            return None
        return self._item(row)

    def get_item(self, item_id: str) -> CareItem | None:
        """Fetch any MacCareItem by id for read-only Q&A without failing on disabled/stale state."""
        return self._fetch_item(item_id)

    def get_project_item(self, item_id: str) -> CareItem | None:
        """Fetch a project MacCareItem by id without enforcing board-visibility state."""
        return self._fetch_item(item_id, kind="project")

    def _read_row(self, item_id: str) -> sqlite3.Row:
        with self.db.read_connection() as conn:
            row: sqlite3.Row | None = conn.execute(
                """SELECT i.*, b.status AS batch_status, b.purged_at AS batch_purged_at
                   FROM mac_care_items i
                   LEFT JOIN action_batches b ON b.batch_id = i.batch_id
                   WHERE i.id=?""",
                (item_id,),
            ).fetchone()
            if row is None:
                raise _changed()
            if row["status"] == "pending" and (
                row["kind"] not in self.providers
                or not self.svc.steward_config.enabled
                or self.state.config is not self._config
            ):
                raise _changed()
            return row

    def read(self, item_id: str) -> CareItem:
        return self._item(self._read_row(item_id))

    async def read_detail(self, item_id: str) -> CareItem:
        row = self._read_row(item_id)
        item = self._item(row)
        if item.kind != "project" or item.status != "pending":
            return item
        detail = await projects.inspect_pending(self.state, item)
        # Keep only opaque keys from the last verified detail. If a target later
        # vanishes, we can distinguish its valid approval from an unrelated request.
        keys = [target.selection_key for target in detail.targets]
        proposal = Proposal.model_validate_json(row["payload_json"])
        if keys and keys != proposal.members:
            updated = proposal.model_copy(update={"members": keys})
            with self.db.write_transaction() as conn:
                if not conn.execute(
                    """UPDATE mac_care_items SET payload_json=?
                       WHERE id=? AND status='pending' AND payload_json=?""",
                    (updated.model_dump_json(), item_id, row["payload_json"]),
                ).rowcount:
                    raise _changed()
        return detail

    def repeat(self, item_id: str, days: Days, mode: Mode) -> CareRule:
        rule_id = uuid4().hex
        due = to_utc_iso(self.svc.clock.now() + timedelta(days=days))
        with self.db.write_transaction() as conn:
            row = conn.execute("SELECT * FROM mac_care_items WHERE id=?", (item_id,)).fetchone()
            item = self._item(row)
            if (
                not self.svc.steward_config.enabled
                or item.kind not in self.providers
                or item.status != "done"
                or item.automatic
                or (mode == "auto" and (not item.can_auto or item.kind in ("installer", "project")))
            ):
                raise _changed()
            if not conn.execute(
                """INSERT OR IGNORE INTO mac_care_rules (id,source_id,scope,days,mode,next_due)
                VALUES (?,?,?,?,?,?)""",
                (rule_id, item_id, row["scope"], days, mode, due),
            ).rowcount:
                raise _changed()
        self._notify()
        return CareRule(
            id=rule_id,
            source_id=item_id,
            scope_label=item.scope_label,
            label=item.label,
            mode=mode,
            days=days,
            next_due=due,
        )

    def stop(self, rule_id: str) -> None:
        with self.db.write_transaction() as conn:
            conn.execute("UPDATE mac_care_rules SET enabled=0 WHERE id=?", (rule_id,))
        self._notify()

    async def revise(self, item_id: str, *, order: NamingOrder, remember: bool) -> CareItem:
        if not product_scope.SCREENSHOTS:
            raise _changed()
        async with self._lock:
            with self.db.read_connection() as conn:
                row = conn.execute(
                    """SELECT payload_json FROM mac_care_items WHERE id=? AND status='pending'
                       AND kind='screenshots' AND automatic=0""",
                    (item_id,),
                ).fetchone()
            if (
                not row
                or not self.svc.steward_config.enabled
                or self._config is not self.state.config
            ):
                raise _changed()
            original = Proposal.model_validate_json(row[0])
            new = await asyncio.to_thread(files.revise, self.state, original, order)
            with self.db.write_transaction() as conn:
                if not self.svc.steward_config.enabled or self._config is not self.state.config:
                    raise _changed()
                stamp = to_utc_iso(self.svc.clock.now())
                item = self._item(
                    conn.execute(
                        """UPDATE mac_care_items SET id=?,scope=?,payload_json=?,updated_at=?,proposed_at=?
                       WHERE id=? AND status='pending' AND payload_json=? RETURNING *""",
                        (new.id, new.scope, new.model_dump_json(), stamp, stamp, item_id, row[0]),
                    ).fetchone()
                )
                if remember:
                    conn.execute(
                        """INSERT INTO mac_care_screenshot_naming VALUES (1,?)
                           ON CONFLICT(singleton_id) DO UPDATE SET naming_order=excluded.naming_order""",
                        (order,),
                    )
            self._notify()
            return item

    async def decide(
        self, item_id: str, *, accept: bool, selected_keys: list[str] | None = None
    ) -> CareItem:
        if not self.svc.steward_config.enabled or self._config is not self.state.config:
            raise _changed()
        with self.db.read_connection() as conn:
            row = conn.execute(
                """SELECT payload_json, scope, automatic FROM mac_care_items
                   WHERE id=? AND status='pending'""",
                (item_id,),
            ).fetchone()
        if row is None:
            raise _changed()
        offer = Proposal.model_validate_json(row[0])
        reviewed = None
        if offer.kind not in self.providers:
            raise _changed()
        if accept and offer.kind == "project":
            if offer.id != item_id or offer.scope != row["scope"] or row["automatic"]:
                raise _changed()
            reviewed = await projects.review_selection(self.state, offer, selected_keys)
            offer = offer.model_copy(update={"selected_keys": selected_keys})
        elif selected_keys is not None:
            raise _changed()
        with self.db.write_transaction() as conn:
            if not self.svc.steward_config.enabled or self._config is not self.state.config:
                raise _changed()
            stamp = to_utc_iso(self.svc.clock.now())
            if not conn.execute(
                """UPDATE mac_care_items SET status=?,decided_at=?,updated_at=?,payload_json=?
                WHERE id=? AND status='pending' AND payload_json=?""",
                (
                    "running" if accept else "skipped", stamp, stamp,
                    offer.model_dump_json() if selected_keys else row[0], item_id, row[0],
                ),
            ).rowcount:
                raise _changed()
        if accept:
            await self._execute(offer, reviewed=reviewed)
        self._notify()
        return self.read(item_id)

    async def _execute(
        self, offer: Proposal, rule_id: str | None = None, *, reviewed: projects.ProjectPreview | None = None
    ) -> None:
        try:
            if not self.svc.steward_config.enabled or self._config is not self.state.config:
                raise _changed()
            if offer.kind == "project":
                result = await projects.execute(self.state, offer, rule_id=rule_id, reviewed=reviewed)
            else:
                result = await self.providers[offer.kind].execute(self.state, offer, rule_id=rule_id)
        except Exception as exc:
            self.svc.log("WARNING", "care_decision", type(exc).__name__)
            preview_changed = isinstance(exc, projects.ProjectPreviewChanged)
            err_batch_id = (
                str(exc.details["batch_id"])
                if isinstance(exc, DahriError) and isinstance(exc.details.get("batch_id"), str)
                else None
            )
            with self.db.write_transaction() as conn:
                conn.execute(
                    """UPDATE mac_care_items
                    SET status='review', message=?, batch_id=COALESCE(?, batch_id), updated_at=?
                    WHERE id=?""",
                    (
                        str(exc) if preview_changed
                        else "결과를 확인할 수 없어요. 작업 기록을 확인해 주세요.",
                        err_batch_id,
                        to_utc_iso(self.svc.clock.now()),
                        offer.id,
                    ),
                )
                conn.execute("UPDATE mac_care_rules SET enabled=0 WHERE id=?", (rule_id,))
            self._notify()
            if preview_changed:
                raise
            if rule_id is None:
                raise _changed() from exc
            return
        with self.db.write_transaction() as conn:
            # Undo can finish between the provider's verified return and this receipt.
            # Read the ledger under the same write lock used to attach the batch.
            stamp = to_utc_iso(self.svc.clock.now())
            status, message = "done", result.message
            if result.batch_id:
                batch = conn.execute(
                    "SELECT status FROM action_batches WHERE batch_id=?", (result.batch_id,)
                ).fetchone()
                if batch is None or batch[0] != "VERIFIED":
                    if batch and batch[0] == "ROLLED_BACK":
                        status, message = "restored", "원래 위치로 되돌렸어요."
                    else:
                        status, message = "review", "작업 기록에서 복원 결과를 확인해 주세요."
                    conn.execute(
                        """UPDATE mac_care_rules SET enabled=0 WHERE id IN
                        (SELECT rule_id FROM mac_care_items WHERE id=?)""",
                        (offer.id,),
                    )
            conn.execute(
                """UPDATE mac_care_items SET status=?, message=?, batch_id=?, updated_at=?,
                completed_at=?, completed_message=?, scope=COALESCE(?,scope),
                payload_json=COALESCE(?,payload_json)
                WHERE id=? AND status='running'""",
                (
                    status,
                    message,
                    result.batch_id,
                    stamp,
                    stamp,
                    result.message,
                    result.next_scope,
                    result.receipt.model_dump_json() if result.receipt else None,
                    offer.id,
                ),
            )
        if status == "review" and offer.kind == "project":
            self._notify()
            raise _changed()

    async def check(self, *, scheduled: bool = False) -> None:
        if scheduled and self._lock.locked():
            return
        async with self._lock:
            if not self.svc.steward_config.enabled or self.svc.degraded_disk_full:
                return
            now = self.svc.clock.now()
            config = self.state.config
            if (
                scheduled
                and self._last_tick
                and self._config is config
                and now < self._last_tick + timedelta(minutes=15)
            ):
                with self.db.read_connection() as conn:
                    if not any(
                        r["kind"] in self.providers
                        for r in conn.execute(_RULES + " AND r.next_due<=?", (to_utc_iso(now),))
                    ):
                        return

            previous = self.board()
            found: list[Proposal] = []
            checked: set[Kind] = set()
            self._notice = ""
            for provider in dict.fromkeys(self.providers.values()):
                try:
                    offers = await provider.discover(self.state, scan=True)
                    found.extend(p for p in offers if self.providers.get(p.kind) is provider)
                    checked.update(k for k, v in self.providers.items() if v is provider)
                except Exception as exc:
                    self.svc.log("WARNING", "care_check", type(exc).__name__)
                    self._notice = "일부 항목을 확인하지 못했어요. 잠시 후 다시 점검해 주세요."
            if config is not self._config:
                self._activity = ([], "")
            if not scheduled and projects in self.providers.values():
                self._activity = await asyncio.to_thread(projects.activity, self.state)
            elif scheduled and not self._activity[0] and config.git_observation_roots:
                self._activity = (
                    [],
                    "‘지금 점검’을 누르면 연결한 프로젝트의 Git 상태를 확인해요.",
                )
            if config is not self.state.config or not self.svc.steward_config.enabled:
                return
            self._config = config
            self._managed = [p.insight_id for p in found if p.insight_id]
            if scheduled:
                self._last_tick = now
            for offer, rule_id in self._stage(found, checked, now, scheduled=scheduled):
                await self._execute(offer, rule_id)
            if self.board() != previous:
                self._notify()

    def _stage(
        self,
        found: list[Proposal],
        checked: set[Kind],
        now: datetime,
        *,
        scheduled: bool,
    ) -> list[tuple[Proposal, str]]:
        """Share a transaction between advancing a due rule and claiming its fresh batch."""
        stamp = to_utc_iso(now)
        auto: list[tuple[Proposal, str]] = []
        with self.db.write_transaction() as conn:
            live = {p.id: p for p in found}
            awaiting: set[str] = set()
            for item in conn.execute(
                "SELECT id,kind,scope,payload_json FROM mac_care_items WHERE status='pending'"
            ).fetchall():
                if item["kind"] not in self.providers:
                    continue
                if item["id"] in live and item["kind"] in ("files", "screenshots", "project"):
                    # Refresh presentation fields on pre-upgrade previews with the same proof.
                    refreshed = live[item["id"]]
                    if refreshed.kind == "project":
                        issued = Proposal.model_validate_json(item["payload_json"]).members
                        refreshed = refreshed.model_copy(update={"members": issued})
                    payload = refreshed.model_dump_json()
                    conn.execute(
                        """UPDATE mac_care_items SET payload_json=? WHERE id=? AND payload_json!=?""",
                        (payload, item["id"], payload),
                    )
                elif item["id"] not in live and (item["kind"] in checked or self._notice):
                    awaiting.add(item["scope"])
                    conn.execute("DELETE FROM mac_care_items WHERE id=?", (item["id"],))
            rules = {r["scope"]: r for r in conn.execute(_RULES) if r["kind"] in self.providers}
            due: set[str] = set()
            for scope, rule in rules.items():
                if not scheduled or rule["next_due"] > stamp:
                    continue
                source = Proposal.model_validate_json(rule["payload_json"])
                if source.kind not in checked:
                    continue
                next_due = to_utc_iso(now + timedelta(days=rule["days"]))
                if conn.execute(
                    """UPDATE mac_care_rules SET next_due=?
                    WHERE id=? AND enabled=1 AND next_due=?""",
                    (next_due, rule["id"], rule["next_due"]),
                ).rowcount:
                    due.add(scope)
            proposed_at = to_utc_iso(self.svc.clock.now())
            for proposal in found:
                if proposal.can_rename and not proposal.revision:
                    # Recreating an expired preview must never resurrect an old approval.
                    # _offers reuses this nonce while the staged plan stays unchanged.
                    proposal = proposal.model_copy(update={"revision": uuid4().hex})
                rule = rules.get(proposal.scope)
                if rule and proposal.scope not in due and proposal.scope not in awaiting:
                    continue
                rule_id = rule["id"] if rule else None
                run = bool(
                    rule
                    and rule["mode"] == "auto"
                    and proposal.scope in due
                    and proposal.scope not in awaiting
                    and proposal.can_auto
                    and proposal.kind not in ("installer", "project")
                )
                inserted = conn.execute(
                    """INSERT OR IGNORE INTO mac_care_items
                    (id,kind,scope,payload_json,status,rule_id,automatic,proposed_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        proposal.id,
                        proposal.kind,
                        proposal.scope,
                        proposal.model_dump_json(),
                        "running" if run else "pending",
                        rule_id,
                        int(run),
                        proposed_at,
                        proposed_at,
                    ),
                ).rowcount
                if inserted and run and rule_id:
                    auto.append((proposal, rule_id))
        return auto
