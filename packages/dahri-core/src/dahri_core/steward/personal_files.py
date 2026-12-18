"""Screenshot observations from existing W1 plans, file identities and Spotlight metadata."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import time
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from dahri_core import product_scope
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.ports.platform import PlatformAdapter
from dahri_core.schemas import IMAGE_SCAN_EXTS, PersonalGroup, PersonalReviewItem, PersonalTopic
from dahri_core.steward.agent_paths import agent_data_roots, in_agent_data
from dahri_core.storage.exclusions import is_sacred_protected

_SCREENSHOT = re.compile(
    r"^(?:screen[ -]?shot|clean[ -]?shot|스크린샷|화면[ ]?캡처)(?:$|[\s._(-]|\d)", re.I
)
_LIBC = ctypes.CDLL(None) if sys.platform == "darwin" else None
_PENDING = ("AWAITING_APPROVAL", "AUTO_READY")
_MAX_CANDIDATES = 240
_MAX_SPOTLIGHT_READS = 60
_MAX_ITEMS = 20


def _name_matches(path: str) -> bool:
    p = Path(path)
    return p.suffix.lower() in IMAGE_SCAN_EXTS and bool(
        _SCREENSHOT.match(unicodedata.normalize("NFC", p.stem))
    )


def in_downloads(path: Path) -> bool:
    """Include nested managed roots and macOS decomposed Korean folder names."""
    return any(unicodedata.normalize("NFC", part).casefold() in {"downloads", "다운로드"} for part in path.parts)


def paused_managed_path(path: Path, config: DahriConfig) -> bool:
    """Exclude these paths from file organization only, before listing contents."""
    path = path.expanduser().absolute()
    if in_downloads(path):
        return True
    try:
        real = path.resolve()
    except (OSError, RuntimeError):
        return True
    if in_downloads(real):
        return True
    return not product_scope.SCREENSHOTS and any(
        path.is_relative_to(root.expanduser()) or real.is_relative_to(root.expanduser())
        for root in config.w1_screenshot_only_roots
    )


def allowed_capture_scope(path: Path, config: DahriConfig) -> bool:
    """Apply the same scope to discovery, direct requests and retained proposals."""
    if paused_managed_path(path, config):
        return False
    if not product_scope.SCREENSHOTS:
        if path.suffix.lower() not in IMAGE_SCAN_EXTS:
            return True
        if _name_matches(str(path)):
            return False
        # Renaming a macOS screenshot can leave its capture metadata intact.
        if _LIBC is not None:
            # Probe only the attribute length with XATTR_NOFOLLOW. Darwin's Python
            # has no os.getxattr and spawning mdls for every image is expensive.
            size: int = _LIBC.getxattr(
                os.fsencode(path), b"com.apple.metadata:kMDItemIsScreenCapture", None, 0, 0, 1
            )
            return size < 0
        return True
    path = path.expanduser().absolute()
    real = path.resolve()
    for root in config.w1_screenshot_only_roots:
        if path.is_relative_to(root) or real.is_relative_to(root):
            return path == real and path.parent == root and _name_matches(str(path))
    return True


def _spotlight(path: Path, timeout: float) -> tuple[bool | None, datetime | None, datetime | None]:
    """Keep capture and last-open evidence independent. Neither falls back to mtime."""
    try:
        proc = subprocess.run(
            [
                "/usr/bin/mdls",
                "-attr",
                "kMDItemIsScreenCapture",
                "-attr",
                "kMDItemLastUsedDate",
                "-attr",
                "kMDItemContentCreationDate",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return None, None, None
    if proc.returncode:
        return None, None, None
    fields = {
        key.strip(): value.strip()
        for line in proc.stdout.splitlines()
        for key, sep, value in [line.partition("=")]
        if sep
    }

    def date(name: str) -> datetime | None:
        try:
            return datetime.strptime(fields.get(name, ""), "%Y-%m-%d %H:%M:%S %z")
        except ValueError:
            return None

    marked = fields.get("kMDItemIsScreenCapture") == "1"
    # Spotlight also reports content creation for ordinary images renamed “Screenshot”.
    captured = date("kMDItemContentCreationDate") if marked else None
    return marked, date("kMDItemLastUsedDate"), captured


def _observed_files(conn: sqlite3.Connection, allowed: tuple[Path, ...]) -> list[sqlite3.Row]:
    # Most recent W1 decision wins, even when an old approval is still in the database.
    # A question without a proposed action must never be presented as an approvable plan.
    sql = """
        WITH w1 AS (
            SELECT plan_id, plan_json, status, created_at, rowid AS seq,
                   coalesce(plan_json ->> 'review_plan_id', plan_id) AS review_plan_id,
                   approved_by = 'pending' AND ambiguity_json IS NULL AND autonomy_tier != 'L3'
                   AND plan_json ->> 'ambiguity_question' IS NULL
                   AND plan_json ->> 'autonomy_tier_requested' != 'L3'
                   AND verdict_json ->> 'decision' IN ('REQUIRE_APPROVAL', 'ALLOW_AUTO')
                   AND verdict_json ->> 'effective_autonomy_tier' != 'L3'
                   AND verdict_json ->> 'additional_confirmation_required' = 0
                   AND NOT EXISTS (SELECT 1 FROM json_each(verdict_json, '$.prechecks') check_item
                                   WHERE check_item.value ->> 'passed' = 0) AS can_approve
            FROM action_batches
            WHERE trigger_kind IN ('fsevents', 'manual') AND prompt_hash != 'sha256:sample-seed'
        ), occurrence AS (
            SELECT w.plan_id, w.review_plan_id, w.can_approve, w.created_at, w.status, w.seq, a.value AS action,
                   json_extract(a.value, '$.source_file_id') AS fid,
                   json_array_length(w.plan_json, '$.actions') AS n
            FROM w1 w JOIN json_each(w.plan_json, '$.actions') a
            UNION ALL
            SELECT plan_id, review_plan_id, 0, created_at, status, seq, NULL,
                   json_extract(plan_json, '$.ambiguity_question.file_id'), 0
            FROM w1 WHERE json_extract(plan_json, '$.ambiguity_question.file_id') IS NOT NULL
        ), anchors AS (
            SELECT *, json_extract(action, '$.source_path') AS source,
                   json_extract(action, '$.expected_volume_uuid') AS vol,
                   json_extract(action, '$.expected_inode') AS ino,
                   json_extract(action, '$.expected_size_bytes') AS size,
                   json_extract(action, '$.expected_mtime_ns') AS mtime,
                   sum(CASE WHEN status IN ('AWAITING_APPROVAL','AUTO_READY') THEN 0 ELSE 1 END)
                       OVER (PARTITION BY fid ORDER BY seq) AS decision_epoch
            FROM occurrence
        ), ranked AS (
            SELECT *, row_number() OVER (PARTITION BY fid ORDER BY seq DESC) AS rank,
                   count(*) FILTER (WHERE status IN ('AWAITING_APPROVAL','AUTO_READY','AWAITING_ANSWER','COMMITTING'))
                       OVER (PARTITION BY fid) AS active_actions,
                   first_value(source) OVER (PARTITION BY fid, vol, ino ORDER BY seq) AS first_path,
                   min(created_at) OVER (PARTITION BY fid, decision_epoch, source, vol, ino, size, mtime,
                       status IN ('AWAITING_APPROVAL','AUTO_READY')) AS pending_since
            FROM anchors
        )
        SELECT f.file_id, f.current_path, f.volume_uuid, f.inode, f.mtime_ns, f.size_bytes,
               o.plan_id, o.review_plan_id, o.pending_since AS created_at, o.status, o.n,
               o.action ->> 'action_id' AS action_id, o.action ->> 'destination_root_id' AS destination,
               o.can_approve AND o.active_actions = 1 AND f.contains_pii = 0
                   AND o.action ->> 'op' IN ('move_rename', 'tag_and_move_rename')
                   AND coalesce(o.action ->> 'entry_kind', 'file') = 'file'
                   AND o.action ->> 'expected_sha256_head64k' = f.sha256_head64k
                   AND NOT EXISTS (SELECT 1 FROM files p WHERE p.current_path = f.current_path
                                  AND p.is_stale = 0 AND p.contains_pii = 1) AS eligible,
               o.source, o.vol, o.ino, o.size, o.mtime,
               coalesce((SELECT l.pre_path FROM undo_ledger l
                  WHERE l.file_id = f.file_id AND l.pre_volume_uuid = f.volume_uuid
                    AND l.pre_inode = f.inode AND l.op_kind != 'quarantine_move'
                  ORDER BY l.created_at, l.rowid LIMIT 1), o.first_path) AS original
        FROM ranked o JOIN files f ON f.file_id = o.fid
        WHERE rank = 1 AND f.is_stale = 0 AND f.is_purged = 0 AND f.is_dataless = 0
              AND lower(ltrim(f.ext, '.')) IN ({})
              AND EXISTS (SELECT 1 FROM json_each(?) root
                  WHERE substr(f.current_path, 1, length(root.value)) = root.value)
        ORDER BY (o.status IN ('AWAITING_APPROVAL','AUTO_READY')) DESC,
                 f.basename_nfc LIKE 'Screenshot%' OR f.basename_nfc LIKE 'Screen Shot%'
                 OR f.basename_nfc LIKE '스크린샷%' OR f.basename_nfc LIKE '화면 캡처%'
                 OR f.basename_nfc LIKE 'CleanShot%' DESC, o.pending_since ASC, f.file_id LIMIT ?
    """.format(",".join("?" for _ in IMAGE_SCAN_EXTS))
    return conn.execute(
        sql,
        (
            *sorted(ext[1:] for ext in IMAGE_SCAN_EXTS),
            json.dumps([str(p) + os.sep for p in allowed]),
            _MAX_CANDIDATES,
        ),
    ).fetchall()


def _key(row: sqlite3.Row, topic: PersonalTopic) -> str:
    # The approval ID rotates when splitting a plan. The observation keeps its original key.
    identity = [
        row[k]
        for k in ("file_id", "volume_uuid", "inode", "size_bytes", "mtime_ns", "current_path")
    ]
    origin = row["review_plan_id"] if topic == "screenshots_pending" else None
    return hashlib.sha256(json.dumps([topic, *identity, origin]).encode()).hexdigest()


def _eligible(row: sqlite3.Row, config: DahriConfig) -> bool:
    return bool(
        row["eligible"]
        and row["action_id"]
        and row["status"] in _PENDING
        and row["destination"] in config.canonical_destinations
        and allowed_capture_scope(Path(row["current_path"]), config)
        and row["source"] == row["current_path"]
        and (row["vol"], row["ino"], row["size"], row["mtime"])
        == (row["volume_uuid"], row["inode"], row["size_bytes"], row["mtime_ns"])
    )


def selection_is_current(
    conn: sqlite3.Connection, config: DahriConfig, items: list[PersonalReviewItem]
) -> bool:
    """Repeat the DB side of review under the ledger write lock, without filesystem IPC."""
    rows = _observed_files(conn, tuple(root.expanduser() for root in config.w1_managed_roots))
    requested = {i.file_id for i in items}
    current = [
        (_key(row, "screenshots_pending"), row["plan_id"], row["action_id"], row["file_id"])
        for row in rows
        if row["file_id"] in requested and _eligible(row, config)
    ]
    return current == [
        (item.key, item.plan_id, item.action_id, item.file_id) for item in items if item.eligible
    ]


def _matches_disk(
    row: sqlite3.Row, path: Path, platform: PlatformAdapter, volumes: dict[int, str]
) -> bool:
    """Only stat the file. Request the volume ID from its directory, where the helper skips hashing."""
    try:
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_ino != row["inode"]
            or info.st_size != row["size_bytes"]
            or info.st_mtime_ns != row["mtime_ns"]
        ):
            return False
        if info.st_dev not in volumes:
            if path.parent.stat().st_dev != info.st_dev:
                return False
            volumes[info.st_dev] = platform.stat_identity(path.parent).volume_uuid
        return volumes[info.st_dev] == str(row["volume_uuid"])
    except FileNotFoundError:
        return False


def _root_for(path: Path, roots: tuple[Path, ...]) -> Path | None:
    return next((root for root in roots if path != root and path.is_relative_to(root)), None)


def screenshot_groups(
    db: Database,
    config: DahriConfig,
    now: datetime,
    *,
    platform: PlatformAdapter,
    review_subject: str | None = None,
    followup_subjects: set[str] | None = None,
    invalid_topics: set[str] | None = None,
) -> list[PersonalGroup]:
    private = agent_data_roots()
    roots = tuple(
        sorted(
            {
                p.expanduser()
                for p in config.w1_managed_roots
                if p.expanduser().resolve() == p.expanduser() and not in_agent_data(p, private)
            },
            key=lambda p: -len(p.parts),
        )
    )
    if not roots:
        return []
    if followup_subjects and any(not root.is_dir() for root in roots) and invalid_topics is not None:
        invalid_topics.update(("screenshots_pending", "screenshots_last_open"))
    destinations = tuple(
        p.expanduser()
        for p in config.canonical_destinations.values()
        if p.expanduser().resolve() == p.expanduser()
    )
    groups: dict[tuple[PersonalTopic, Path], list[PersonalReviewItem]] = defaultdict(list)
    volumes: dict[int, str] = {}
    metadata_reads = 0
    deadline = time.monotonic() + 3.0
    with db.read_connection() as conn:
        rows = _observed_files(conn, (*roots, *destinations))
        # Keep a split suggestion on the next sweep even below the three-file
        # threshold. An unrelated new pair still cannot create a suggestion.
        continued = {
            (r["subject_id"], tuple(json.loads(r["keys"])))
            for r in conn.execute(
                """SELECT subject_id, payload_json ->> 'item_keys' AS keys FROM steward_insights
                   WHERE kind='personal_suggestion' AND is_synthetic=0 AND json_valid(payload_json)
                     AND status IN ('new','queued','notified','seen','snoozed')
                     AND payload_json ->> 'personal_topic'='screenshots_pending'
                     AND json_array_length(payload_json, '$.item_keys') BETWEEN 1 AND 2"""
            )
        }
    for row in rows:
        path = Path(row["current_path"])
        original = Path(row["original"] or row["source"] or path)
        origin_root = _root_for(original, roots)
        if (
            origin_root is None
            or _root_for(path, (*roots, *destinations)) is None
            or path != path.resolve()
            or in_agent_data(path, private)
            or is_sacred_protected(path, config.sacred_fences)
            or not _matches_disk(row, path, platform, volumes)
        ):
            continue
        recorded = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
        days_pending = (now - recorded).days
        can_review_plan = (
            row["status"] in _PENDING
            and row["n"]
            and row["source"] == str(path)
            and (row["vol"], row["ino"], row["size"], row["mtime"])
            == (row["volume_uuid"], row["inode"], row["size_bytes"], row["mtime_ns"])
            and _root_for(path, roots) is not None
            and days_pending >= 3
        )
        known_name = _name_matches(str(original)) or _name_matches(str(path))
        marked: bool | None = False
        opened: datetime | None = None
        captured: datetime | None = None
        remaining = deadline - time.monotonic()
        if metadata_reads < _MAX_SPOTLIGHT_READS and remaining > 0.01:
            metadata_reads += 1
            marked, opened, captured = _spotlight(path, min(0.5, remaining))
        if marked is None and invalid_topics is not None:
            invalid_topics.add("screenshots_last_open")
            if can_review_plan and not known_name:
                invalid_topics.add("screenshots_pending")
        if not known_name and not marked:
            continue
        topics: list[tuple[PersonalTopic, str, str | None]] = []
        if can_review_plan:
            topics.append(
                (
                    "screenshots_pending",
                    f"{days_pending}일째 분류 승인 대기 · 계획 전체 {row['n']}개",
                    row["plan_id"],
                )
            )
        if opened is not None and now - opened >= timedelta(days=30):
            local_date = opened.astimezone().strftime("%Y.%m.%d")
            topics.append(("screenshots_last_open", f"macOS 마지막 열기 {local_date}", None))
        for topic, evidence, plan_id in topics:
            items = groups[topic, origin_root]
            if len(items) < _MAX_ITEMS:
                items.append(
                    PersonalReviewItem(
                        key=_key(row, topic),
                        label=path.name,
                        evidence_ko=evidence,
                        bytes=row["size_bytes"],
                        plan_id=plan_id,
                        action_id=row["action_id"] if plan_id else None,
                        eligible=bool(plan_id and _eligible(row, config)),
                        captured_at=captured,
                        file_id=row["file_id"],
                        path=str(path),
                    )
                )
    results = []
    for (topic, root), items in groups.items():
        pending = topic == "screenshots_pending"
        root_id = hashlib.sha256(os.fsencode(root)).hexdigest()[:16]
        subject_id = f"personal:{topic}_{root_id}"
        if (
            pending and len(items) < 3 and review_subject != subject_id
            and subject_id not in (followup_subjects or set())
            and (subject_id, tuple(sorted(item.key for item in items))) not in continued
        ):
            continue
        results.append(
            PersonalGroup(
                topic=topic,
                subject_id=subject_id,
                label_ko="스크린샷 분류" if pending else "스크린샷 열기 기록",
                items=items,
                current_bytes=sum(item.bytes or 0 for item in items),
                days=3 if pending else 30,
            )
        )
    return results
