"""Local, read-only observations behind the system/app cache and build-cache inbox suggestions."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Literal

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import DahriError
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.purge_scanner import PURGE_TARGET_NAMES, ProjectCacheChecks
from dahri_core.policy.broker import BUILDX_DU_IDS, PolicyBroker, scoped_cache_filters
from dahri_core.ports.platform import PlatformAdapter
from dahri_core.schemas import CleanupRecipeId, PersonalGroup, PersonalReviewItem, PersonalTopic
from dahri_core.steward import cache_followup, contracts
from dahri_core.steward.agent_paths import agent_data_roots, in_agent_data, overlaps_agent_data
from dahri_core.steward.contracts import CommandRunner, parse_utc_iso, to_utc_iso
from dahri_core.steward.sampler import SF_DATALESS, walk_path_size
from dahri_core.steward.subjects import build_walk_exclusions, is_forbidden_subject_root
from dahri_core.storage.exclusions import (
    BUILD_DIR_NAMES,
    classify_and_guard_candidate,
    git_protects_artifact,
    is_protected_cache_path,
    is_quarantine_target,
    is_reproducible_w3_artifact,
    is_sacred_protected,
    matches_upcoming_deadline,
)
from dahri_core.storage.mole_adapter import discover_nested_w3_artifacts

log = logging.getLogger(__name__)
MIB = 1024**2
MAX_BYTES = 1_048_576
MAX_ROWS = 2048
MAX_SAMPLES = 48
MAX_VISIBLE = 20
_CLEAN_INTERVAL = timedelta(hours=6)
_CACHE_INTERVAL = timedelta(minutes=30)
_DAY = timedelta(days=1)
Record = dict[str, Any]


def current_build_sample(conn: sqlite3.Connection, now: datetime) -> str | None:
    """The sampler retains only the active scope. Never fall back past a failed observation."""
    row = conn.execute(
        """SELECT measured_at, complete FROM personal_cache_samples
           WHERE source='w3' ORDER BY measured_at DESC LIMIT 1"""
    ).fetchone()
    if row and row["complete"] and to_utc_iso(now - _CACHE_INTERVAL) <= row["measured_at"] <= to_utc_iso(now):
        return str(row["measured_at"])
    return None


def _key(*parts: object) -> str:
    encoded = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _identity(st: os.stat_result) -> tuple[int, int, int]:
    # Creation time also separates reused inodes on APFS. Linux fixtures lack birth time.
    return (st.st_dev, st.st_ino, getattr(st, "st_birthtime_ns", 0))


def _display_size(size: int) -> str:
    return f"{size / MIB:,.1f} MiB"


def _date_label(ts: str) -> str:
    return parse_utc_iso(ts).astimezone().strftime("%Y-%m-%d %H:%M")


@dataclass(frozen=True)
class BuildCacheRecord:
    id: str
    size: int
    last_used: datetime | None

    def is_stale(self, now: datetime, days: int) -> bool:
        return self.last_used is not None and self.last_used <= now - timedelta(days=days)


def read_buildkit_records(runner: CommandRunner, env: Mapping[str, str]) -> list[BuildCacheRecord]:
    """Use the default local engine's exact byte counts and UTC times; Buildx du rounds both."""
    host = env.get("DOCKER_HOST", "")
    if not host.startswith("unix:///") or "DOCKER_CONTEXT" in env:
        raise ValueError("local Docker socket unavailable")
    # -q must be the first option to disable curlrc. The absolute Apple system binary,
    # Unix socket and constant URL keep this read independent of active Docker contexts.
    result = runner.run(
        ("/usr/bin/curl", "-q", "--fail", "--silent", "--show-error", "--noproxy", "*",
         "--max-time", "5", "--max-filesize", str(MAX_BYTES), "--unix-socket", host[7:],
         "http://localhost/system/df?type=build-cache"),
        env=env, timeout_s=6, max_output_bytes=MAX_BYTES,
    )
    if result.returncode or result.timed_out or len(result.stdout.encode()) >= MAX_BYTES:
        raise ValueError("local build-cache listing incomplete")
    payload = json.loads(result.stdout)
    if not isinstance(payload, dict) or "BuildCache" not in payload:
        raise ValueError("engine does not expose build-cache records")
    rows = payload["BuildCache"]
    if rows is None:
        return []
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise ValueError("incomplete build-cache listing")
    records: dict[str, BuildCacheRecord] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("InUse") is not False or row.get("Shared") is not False:
            continue
        cache_id = row.get("ID")
        size = row.get("Size")
        if (not isinstance(cache_id, str) or not re.fullmatch(r"[a-zA-Z0-9]{1,128}", cache_id)
                or type(size) is not int or size <= 0 or row.get("Type") in ("internal", "frontend")):
            continue
        last = None
        try:
            parsed = datetime.fromisoformat(row["LastUsedAt"])
            if parsed.tzinfo is not None and parsed.year > 1:
                last = parsed.astimezone(UTC)
        except (KeyError, TypeError, ValueError):
            pass
        if cache_id in records:
            raise ValueError("duplicate build-cache record")
        records[cache_id] = BuildCacheRecord(cache_id, size, last)
    return list(records.values())


def check_scoped_cache_ids(runner: CommandRunner, argv: Sequence[str], env: Mapping[str, str],
                           cache_ids: Sequence[str]) -> bool:
    """Confirm this builder understands the selected ID and private-record predicates."""
    result = runner.run(argv, env=env, timeout_s=6, max_output_bytes=32_768)
    ids = result.stdout.splitlines()
    return (not result.returncode and not result.timed_out and len(ids) == len(cache_ids)
            and set(ids) == set(cache_ids))


class CacheObserver:
    def __init__(self, db: Database, *, runner: CommandRunner, platform: PlatformAdapter) -> None:
        self.db = db
        self.runner = runner
        self.platform = platform
        self.project_handles = ActiveHandleGuard(runner=runner)

    def _roots(self, config: DahriConfig) -> dict[str, Path]:
        roots = {}
        policy = PolicyBroker(platform=self.platform, config=config)
        for raw in config.w3_diagnostic_roots:
            path = Path(raw).expanduser()
            try:
                if (in_agent_data(path) or str(path) != os.path.realpath(path)
                        or is_forbidden_subject_root(str(path), fences=config.sacred_fences)):
                    continue
                policy.validate_diagnostic_root(path, count_children=False)
                st = path.lstat()
                if stat.S_ISDIR(st.st_mode):
                    roots[_key(str(path), _identity(st))] = path
            except (OSError, DahriError):
                continue
        return roots

    def _sample(self, source: str, scope: str, now: datetime, interval: timedelta,
                read: Callable[[], list[Record]], *, refresh: bool, force: bool
                ) -> list[tuple[str, list[Record]]]:
        stamp = to_utc_iso(now)
        since = to_utc_iso(now - _DAY)
        latest_sql = (
            "SELECT measured_at,complete,items_json FROM personal_cache_samples "
            "WHERE source=? AND scope=? AND measured_at BETWEEN ? AND ? ORDER BY measured_at DESC LIMIT 1"
        )
        with self.db.read_connection() as conn:
            latest = conn.execute(latest_sql, (source, scope, since, stamp)).fetchone()
        due = latest is None or now - parse_utc_iso(latest[0]) >= interval
        if refresh and (due or force):
            complete = 1
            try:
                data = read()
                if len(data) > MAX_ROWS:
                    raise ValueError("observation too large")
            except Exception as exc:
                log.info("%s observation incomplete (%s)", source, type(exc).__name__)
                data, complete = [], 0
            serialized = json.dumps(data, separators=(",", ":"))
            with self.db.write_transaction() as conn:
                conn.execute(
                    "DELETE FROM personal_cache_samples WHERE source=? AND (scope<>? OR measured_at<?)",
                    (source, scope, since),
                )
                conn.execute("INSERT OR REPLACE INTO personal_cache_samples VALUES (?,?,?,?,?)",
                             (source, scope, stamp, complete, serialized))
                conn.execute(
                    "DELETE FROM personal_cache_samples WHERE source=? AND scope=? AND measured_at IN "
                    "(SELECT measured_at FROM personal_cache_samples WHERE source=? AND scope=? "
                    "ORDER BY measured_at DESC LIMIT -1 OFFSET ?)",
                    (source, scope, source, scope, MAX_SAMPLES),
                )
            latest = (stamp, complete, serialized)
        if latest is None or not latest[1] or now - parse_utc_iso(latest[0]) > interval:
            return []
        samples = [(latest[0], json.loads(latest[2]))]
        if source == "mole":
            with self.db.read_connection() as conn:
                baseline = conn.execute(
                    "SELECT measured_at,items_json FROM personal_cache_samples WHERE source=? AND scope=? "
                    "AND complete=1 AND measured_at>=? AND measured_at<? ORDER BY measured_at LIMIT 1",
                    (source, scope, since, latest[0]),
                ).fetchone()
            if baseline is not None:
                samples.append((baseline[0], json.loads(baseline[1])))
        return samples

    @staticmethod
    def _location(path: Path, roots: Mapping[str, Path], config: DahriConfig, *, allow_root: bool = False
                  ) -> tuple[str, Path] | None:
        if (overlaps_agent_data(path) or not path.is_absolute() or path == config.data_dir
                or str(path) != os.path.realpath(path)
                or is_sacred_protected(path, config.sacred_fences) is not None
                or (not (allow_root and path in roots.values())
                    and not is_quarantine_target(path, list(roots.values())))):
            return None
        containing = [(token, root) for token, root in roots.items() if path.is_relative_to(root)]
        token, root = max(containing, key=lambda row: len(row[1].parts))
        return token, path.relative_to(root)

    @staticmethod
    def _scope(roots: Mapping[str, Path], config: DahriConfig) -> str:
        return _key(sorted(roots), sorted(str(p) for p in agent_data_roots()),
                    config.sacred_fences.model_dump(mode="json"))

    def latest_build(self, roots: Mapping[str, Path], config: DahriConfig, now: datetime) -> list[Record]:
        samples = self._sample("w3", self._scope(roots, config), now, _CACHE_INTERVAL, list,
                               refresh=False, force=False)
        return samples[0][1] if samples else []

    def build_growth(
        self, config: DahriConfig, now: datetime, items: Sequence[PersonalReviewItem],
        targets: Mapping[Path, str],
    ) -> tuple[datetime, datetime, int] | None:
        """Compare only the prepared caches, never substituting an earlier successful sample."""
        roots = self._roots(config)
        if len(roots) != len(set(config.w3_diagnostic_roots)):
            return None
        expected = {item.key: targets[Path(item.path)] for item in items if item.path}
        if len(expected) != len(items) or len(set(expected.values())) != len(items):
            return None
        with self.db.read_connection() as conn:
            rows = conn.execute(
                """SELECT measured_at, complete, items_json FROM personal_cache_samples
                   WHERE source='w3' AND scope=? AND measured_at>=?
                   ORDER BY measured_at DESC LIMIT 2""",
                (self._scope(roots, config), to_utc_iso(now - _DAY)),
            ).fetchall()
        if len(rows) != 2 or not all(row["complete"] for row in rows):
            return None
        end, start = (parse_utc_iso(row["measured_at"]) for row in rows)
        if not now - _DAY <= start < end <= now or now - end > _CACHE_INTERVAL:
            return None
        samples = []
        for row in rows:
            sizes: dict[str, int] = {}
            for record in json.loads(row["items_json"]):
                key = record["key"]
                if key not in expected:
                    if record.get("target") in expected.values():
                        return None
                    continue
                size = record["size"]
                if (key in sizes or record.get("target") != expected[key]
                        or type(size) is not int or size < 0):
                    return None
                sizes[key] = size
            if sizes.keys() != expected.keys():
                return None
            samples.append(sizes)
        latest, prior = samples
        if any(latest[i.key] != i.bytes or latest[i.key] < prior[i.key] for i in items):
            return None
        delta = sum(latest.values()) - sum(prior.values())
        return (start, end, delta) if delta > 0 else None

    @staticmethod
    def matches_item(path: Path, record: Record) -> bool:
        try:
            return _key(record["root"], _identity(path.lstat()), record["rel"]) == str(record["key"])
        except OSError:
            return False

    def target(self, path: Path, roots: Mapping[str, Path], config: DahriConfig) -> str | None:
        if not any(path.is_relative_to(root) for root in roots.values()):
            return None
        try:
            location = self._location(path, roots, config)
            if location is None:
                return None
            root, rel = location
            if _key(str(roots[root]), _identity(roots[root].lstat())) != root:
                return None
            return _key(root, _identity(path.parent.lstat()), str(rel))
        except OSError:
            return None

    def _path_record(self, path: Path, size: int, roots: Mapping[str, Path], config: DahriConfig,
                     now: datetime, *, build_only: bool) -> Record | None:
        location = self._location(path, roots, config, allow_root=not build_only)
        if location is None:
            return None
        st = path.lstat()
        kind: Literal["file", "directory"] = "directory" if stat.S_ISDIR(st.st_mode) else "file"
        if not stat.S_ISDIR(st.st_mode) and not stat.S_ISREG(st.st_mode):
            return None
        guarded = classify_and_guard_candidate(
            path, entry_kind=kind, logical_bytes=size, private_footprint_bytes=None,
            deadlines=config.deadlines, sacred_fences=config.sacred_fences,
            today=now.astimezone().date(),
        )
        actionable = not guarded.excluded and path not in roots.values()
        if build_only and (not actionable or guarded.category != "build_artifact"):
            return None
        root, rel = location
        return {"key": _key(root, _identity(st), str(rel)), "root": root, "rel": str(rel),
                "size": size, "action": actionable,
                "restore": guarded.restore_recipe.command if guarded.restore_recipe else None}

    def _native_clean_records(
        self,
        roots: Mapping[str, Path],
        config: DahriConfig,
        now: datetime,
    ) -> list[Record]:
        """Native bounded cache scanner over approved roots honoring protected cache exclusions."""
        targets: set[Path] = set()
        for root in roots.values():
            if overlaps_agent_data(root) or is_protected_cache_path(root):
                continue
            entries, _ = discover_nested_w3_artifacts(
                root,
                sacred_fences=config.sacred_fences,
                measure_sizes=False,
                require_complete=True,
            )
            for cand_path, _kind, _size in entries:
                if not is_protected_cache_path(cand_path):
                    targets.add(cand_path)
            try:
                with os.scandir(root) as it:
                    for entry in it:
                        if entry.is_symlink():
                            continue
                        child = Path(entry.path)
                        if (
                            overlaps_agent_data(child)
                            or is_protected_cache_path(child)
                            or is_sacred_protected(child, config.sacred_fences) is not None
                        ):
                            continue
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if getattr(st, "st_flags", 0) & SF_DATALESS:
                            continue
                        kind: Literal["file", "directory"] = (
                            "directory" if stat.S_ISDIR(st.st_mode) else "file"
                        )
                        if is_reproducible_w3_artifact(child, kind):
                            targets.add(child)
            except OSError:
                continue

        if len(targets) > MAX_ROWS:
            raise ValueError("시스템·앱 캐시 목록이 제한 개수를 넘겼어요")

        records: list[Record] = []
        covered: set[Path] = set()
        deadline = time.monotonic() + 8.0
        for path in sorted(targets, key=lambda p: (len(p.parts), str(p))):
            if time.monotonic() >= deadline:
                raise TimeoutError("시스템·앱 캐시 확인 시간이 초과됐어요")
            if (
                any(p in covered for p in path.parents)
                or is_protected_cache_path(path)
                or self._location(path, roots, config, allow_root=True) is None
            ):
                continue
            try:
                st = path.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_flags", 0) & SF_DATALESS):
                continue
            if stat.S_ISDIR(st.st_mode):
                remaining = max(0.05, deadline - time.monotonic())
                sample = walk_path_size(
                    path,
                    timeout_s=remaining,
                    max_entries=100_000,
                    aggregate_only=True,
                    exclusions=build_walk_exclusions(str(path), fences=config.sacred_fences),
                    fences=config.sacred_fences,
                    require_canonical_root=True,
                    platform=self.platform,
                )
                if sample.status != "complete" or sample.skipped_permission_dirs or sample.bytes is None:
                    continue
                size = sample.bytes
            elif stat.S_ISREG(st.st_mode):
                size = max(0, int(getattr(st, "st_blocks", 0) * 512 or st.st_size))
            else:
                continue
            record = self._path_record(path, size, roots, config, now, build_only=False)
            if record is not None:
                records.append(record)
                covered.add(path)
        return records

    def _clean_records(self, roots: Mapping[str, Path], config: DahriConfig, now: datetime
                       ) -> list[Record]:
        roots = {k: p for k, p in roots.items() if not overlaps_agent_data(p)}
        if not roots:
            return []
        return self._native_clean_records(roots, config, now)

    def _build_records(self, roots: Mapping[str, Path], config: DahriConfig, now: datetime
                       ) -> list[Record]:
        targets: set[Path] = set()
        for root in roots.values():
            entries, _ = discover_nested_w3_artifacts(root, sacred_fences=config.sacred_fences,
                                                        measure_sizes=False, require_complete=True)
            targets.update(p for p, kind, _ in entries if kind == "directory")
        records = []
        covered: set[Path] = set()
        deadline = time.monotonic() + 8
        for path in sorted(targets, key=lambda p: (len(p.parts), str(p))):
            if time.monotonic() >= deadline:
                raise TimeoutError("build cache observation timed out")
            if any(p in covered for p in path.parents):
                continue
            record = self._path_record(path, 0, roots, config, now, build_only=True)
            if record is None:
                continue
            record["target"] = self.target(path, roots, config)
            remaining = deadline - time.monotonic()
            sample = walk_path_size(
                path, timeout_s=remaining, max_entries=100_000, aggregate_only=True,
                exclusions=build_walk_exclusions(str(path), fences=config.sacred_fences),
                fences=config.sacred_fences, require_canonical_root=True,
                platform=self.platform,
            )
            if sample.status != "complete" or sample.skipped_permission_dirs or sample.bytes is None:
                raise ValueError("incomplete build-cache size")
            if (not record["target"] or record["target"] != self.target(path, roots, config)
                    or not self.matches_item(path, record)):
                raise ValueError("build cache changed during observation")
            record["size"] = sample.bytes
            records.append(record)
            covered.add(path)
        return records

    def _path_groups(self, source: str, scope: str, samples: list[tuple[str, list[Record]]],
                     roots: Mapping[str, Path], config: DahriConfig, now: datetime,
                     followup_subjects: set[str]) -> list[PersonalGroup]:
        clean = source == "mole"
        if not samples or (clean and len(samples) < 2):
            return []
        stamp, records = samples[0]
        paused = cache_followup.paused_keys(self.db, now) if not clean else set()
        regenerated = cache_followup.regeneration_counts(self.db, now)
        churn_scores = cache_followup.churn_scores_by_path(self.db, now)
        baseline = {r["key"]: r["size"] for r in samples[-1][1]} if clean else {}
        by_action: dict[bool, list[tuple[PersonalReviewItem, int, float]]] = {}
        checks: ProjectCacheChecks | None = None
        for rec in sorted(records, key=lambda r: -r["size"]):
            root = roots.get(rec["root"])
            if root is None:
                continue
            path = root / rec["rel"]
            target_key = self.target(path, roots, config)
            if paused and target_key in paused:
                continue
            item_churn_score = churn_scores.get(cache_followup.normalize_cache_path(path), 0.0)
            is_churn_demoted = bool(
                (target_key and target_key in regenerated)
                or (rec.get("target") and rec.get("target") in regenerated)
                or item_churn_score > 0.0
            )
            size = rec["size"]
            old = baseline.get(rec["key"], 0)
            if clean and (size - old < 256 * MIB or size - old < old * 0.5):
                continue
            try:
                if (self._location(path, roots, config, allow_root=clean) is None
                        or _key(rec["root"], _identity(path.lstat()), rec["rel"]) != rec["key"]):
                    continue
            except FileNotFoundError:
                continue
            action = rec["action"] and is_reproducible_w3_artifact(
                path, "directory" if path.is_dir() else "file",
            )
            # Keep all measurements for regrowth, but never count a protected path
            # towards an offer, including reviews of cached and pre-upgrade samples.
            if not clean or path.name.lower() in BUILD_DIR_NAMES:
                if not action or path.name not in PURGE_TARGET_NAMES:
                    continue
                if checks is None:
                    checks = ProjectCacheChecks(config, now.timestamp(), self.project_handles)
                if checks.check(path).reason:
                    continue
            elif action:
                action = not git_protects_artifact(path) and not matches_upcoming_deadline(
                    path, config.deadlines, today=now.astimezone().date(),
                )[0]
            if clean:
                previous = _display_size(old) if rec["key"] in baseline else "목록에 없음 (새로 발견)"
                evidence = (f"시스템·앱 캐시 · {_date_label(samples[-1][0])} {previous} → "
                            f"{_date_label(stamp)} {_display_size(size)}")
            else:
                restore = rec.get("restore")
                evidence = f"{root.name} · {_date_label(stamp)}에 확인했어요. "
                evidence += (
                    f"의존성을 다시 설치할 때는 {restore} 명령을 참고하세요."
                    if restore and path.name == "node_modules" else
                    "다시 사용하려면 프로젝트를 빌드하거나 복원 대기함에서 복원하세요."
                )
            repeats = regenerated.get(target_key, 0) if target_key and rec.get("target") == target_key else 0
            recurring = cache_followup.is_recurring(repeats)
            if recurring:
                evidence = (f"최근 30일 동안 {repeats}번, 정리 후 일주일 안에 이전 용량의 90% 이상으로 "
                            "돌아왔어요. 이번에는 그대로 두는 게 좋아요.")
            elif is_churn_demoted:
                evidence += " 정리한 뒤 다시 쌓인 기록이 있어요."
            by_action.setdefault(action, []).append((PersonalReviewItem(
                key=rec["key"], label=path.name if rec["rel"] == "." else rec["rel"], evidence_ko=evidence, bytes=size,
                path=str(path) if action else None, baseline_bytes=old if clean else None,
                churn_demoted=is_churn_demoted, recurring_cache=recurring), old, item_churn_score))
        groups = []
        for action, candidates in by_action.items():
            ordered = sorted(
                candidates,
                key=lambda triple: (1 if triple[0].churn_demoted else 0, triple[2], -(triple[0].bytes or 0)),
            )
            visible = ordered[:MAX_VISIBLE]
            items = [item for item, _, _ in visible]
            total = sum(item.bytes or 0 for item in items)
            topic: PersonalTopic = "mole_growth" if clean else "build_cache"
            subject_id = f"personal:{topic}:{_key(source, scope, action)[:20]}"
            if not clean and total < 512 * MIB and subject_id not in followup_subjects:
                continue
            groups.append(PersonalGroup(
                topic=topic, subject_id=subject_id,
                label_ko="시스템·앱 캐시" if clean else "프로젝트 빌드 캐시", items=items,
                current_bytes=total, baseline_bytes=sum(old for _, old, _ in visible) if clean else None,
                recipe_id="path_quarantine" if action else None,
            ))
        return groups

    def _docker_records(self, host: str | None, now: datetime, days: int, followup: bool) -> list[Record]:
        if not host:
            raise ValueError("no verified local engine")
        env = contracts.build_clean_cli_env(recipe_kind="docker", docker_host=host)
        records = sorted(read_buildkit_records(self.runner, env), key=lambda r: (-r.size, r.id))
        visible = records[:MAX_VISIBLE]
        build_ids = [r.id for r in visible] if followup or sum(r.size for r in visible) >= 512 * MIB else []
        stale_ids = [r.id for r in records if r.is_stale(now, days)][:MAX_VISIBLE]

        def supports(recipe_id: str, ids: list[str]) -> bool:
            if not ids:
                return False
            try:
                binary = str(contracts.resolve_verified_binary("docker"))
                filters = scoped_cache_filters(recipe_id, ids, days)
                return check_scoped_cache_ids(self.runner, (binary, *BUILDX_DU_IDS, *filters), env, ids)
            except (DahriError, OSError, ValueError):
                return False

        can_select = supports("docker_builder_prune_selected", build_ids)
        can_prune = supports("docker_builder_prune_stale", stale_ids)
        return [{"id": r.id, "size": r.size, "last": to_utc_iso(r.last_used) if r.last_used else None,
                 "can_select": can_select, "can_prune": can_prune} for r in records]

    @staticmethod
    def _docker_groups(scope: str, samples: list[tuple[str, list[Record]]], now: datetime,
                       days: int, followup: bool) -> list[PersonalGroup]:
        if not samples:
            return []
        stamp, records = samples[0]
        groups = []
        for stale in (False, True):
            selected = [r for r in records if not stale or
                        (r["last"] and parse_utc_iso(r["last"]) <= now - timedelta(days=days))][:MAX_VISIBLE]
            total = sum(r["size"] for r in selected)
            if not selected or (not stale and not followup and total < 512 * MIB):
                continue
            topic: PersonalTopic = "cache_inactive" if stale else "build_cache"
            items = []
            for rec in selected:
                evidence = f"로컬 BuildKit · {_date_label(stamp)} 측정. 다른 이미지와 공유하지 않는 빌드 캐시예요."
                if rec["last"]:
                    evidence += f" 마지막 사용은 {_date_label(rec['last'])}이에요."
                items.append(PersonalReviewItem(key=_key(scope, rec["id"]), label=rec["id"],
                                                evidence_ko=evidence, bytes=rec["size"], cache_id=rec["id"]))
            action: CleanupRecipeId | None = None
            if stale and all(r["can_prune"] for r in selected):
                action = "docker_builder_prune_stale"
            elif not stale and all(r.get("can_select", False) for r in selected):
                action = "docker_builder_prune_selected"
            groups.append(PersonalGroup(
                topic=topic, subject_id=f"personal:{topic}:docker:{scope[:16]}", label_ko="Docker 빌드 캐시",
                items=items, current_bytes=total, days=days if stale else None,
                recipe_id=action,
            ))
        return groups

    def collect(self, config: DahriConfig, now: datetime, *, refresh: bool, force: bool = False,
                followup_subjects: set[str] | None = None,
                invalid_topics: set[str] | None = None) -> list[PersonalGroup]:
        followups = followup_subjects or set()
        invalid = invalid_topics if invalid_topics is not None else set()
        roots = self._roots(config)
        if len(roots) < len(set(config.w3_diagnostic_roots)):
            invalid.update(("mole_growth", "build_cache"))
        scope = self._scope(roots, config)
        groups = []
        for source, interval, read in (("mole", _CLEAN_INTERVAL, self._clean_records),
                                       ("w3", _CACHE_INTERVAL, self._build_records)):
            topic = "mole_growth" if source == "mole" else "build_cache"
            due = any(f"personal:{topic}:{_key(source, scope, action)[:20]}" in followups
                      for action in (True, False))
            try:
                samples = self._sample(source, scope, now, interval, partial(read, roots, config, now),
                                       refresh=refresh, force=force or due)
                if not samples or (source == "mole" and len(samples) < 2):
                    invalid.add(topic)
                    continue
                if source == "w3" and refresh and topic not in invalid:
                    cache_followup.observe(self, config, roots, *samples[0])
                groups.extend(self._path_groups(source, scope, samples, roots, config, now, followups))
            except Exception as exc:
                invalid.add(topic)
                log.warning("%s observation unavailable (%s)", source, type(exc).__name__)
        try:
            host = contracts.resolve_local_docker_host()
        except (OSError, DahriError):
            host = None
        try:
            socket_id = _identity(os.stat(host[7:])) if host else None
        except OSError:
            socket_id = None
        docker_scope = _key(host, socket_id, "default")
        days = config.steward.inactive_cache_days
        followup = f"personal:build_cache:docker:{docker_scope[:16]}" in followups
        due = followup or f"personal:cache_inactive:docker:{docker_scope[:16]}" in followups
        try:
            samples = self._sample("docker", docker_scope, now, _CACHE_INTERVAL,
                                   lambda: self._docker_records(host, now, days, followup),
                                   refresh=refresh, force=force or due)
            if not samples:
                invalid.update(("docker_build_cache", "cache_inactive"))
            groups.extend(self._docker_groups(docker_scope, samples, now, days, followup))
        except Exception as exc:
            invalid.update(("docker_build_cache", "cache_inactive"))
            log.warning("BuildKit observation unavailable (%s)", type(exc).__name__)
        return groups
