"""Join local observations to the existing steward inbox and approval flow."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from dahri_core import product_scope
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.ports.platform import PlatformAdapter
from dahri_core.schemas import (
    ChildSizeEntry,
    InsightPayload,
    PersonalGroup,
    SampleStatus,
    StewardInsightItem,
)
from dahri_core.steward.contracts import CommandRunner
from dahri_core.steward.detectors import InsightCandidate
from dahri_core.steward.personal_caches import CacheObserver
from dahri_core.steward.personal_files import screenshot_groups

if TYPE_CHECKING:
    from dahri_core.maintenance.uninstall import TrackedRemnantProposal, TrashSentinelTracker

logger = logging.getLogger(__name__)


class PersonalObservations:
    def __init__(
        self,
        db: Database,
        *,
        platform: PlatformAdapter,
        runner: CommandRunner,
        trash_sentinel: TrashSentinelTracker | None = None,
    ) -> None:
        self.db = db
        self.platform = platform
        self.caches = CacheObserver(db, runner=runner, platform=platform)
        self.trash_sentinel = trash_sentinel

    def groups(
        self,
        config: DahriConfig,
        now: datetime,
        *,
        refresh: bool,
        force: bool = False,
        subject: StewardInsightItem | None = None,
        followup_subjects: set[str] | None = None,
        invalid_topics: set[str] | None = None,
        topic_filter: set[str] | None = None,
    ) -> list[PersonalGroup]:
        topic = subject.payload.personal_topic if subject else None
        results: list[PersonalGroup] = []
        if invalid_topics is None:
            invalid_topics = set()
        if subject:
            followup_subjects = {subject.subject_id}
        want_screenshots = (
            (topic is None or topic in ("screenshots_pending", "screenshots_last_open"))
            and (topic_filter is None or not topic_filter.isdisjoint({"screenshots_pending", "screenshots_last_open"}))
        )
        want_caches = (
            topic not in ("screenshots_pending", "screenshots_last_open", "app_remnants")
            and (topic_filter is None or not topic_filter.isdisjoint({"mole_growth", "build_cache", "docker_build_cache", "cache_inactive"}))
        )
        want_app_remnants = (
            (topic is None or topic == "app_remnants")
            and (topic_filter is None or "app_remnants" in topic_filter)
        )
        if product_scope.SCREENSHOTS and want_screenshots:
            try:
                results.extend(
                    screenshot_groups(
                        self.db,
                        config,
                        now,
                        platform=self.platform,
                        followup_subjects=followup_subjects,
                        invalid_topics=invalid_topics,
                        review_subject=subject.subject_id if subject else None,
                    )
                )
            except Exception as exc:
                invalid_topics.update(("screenshots_pending", "screenshots_last_open"))
                logger.warning("Screenshot observations unavailable (%s)", type(exc).__name__)
        if want_caches:
            try:
                results.extend(self.caches.collect(
                    config, now, refresh=refresh, force=force,
                    followup_subjects=followup_subjects, invalid_topics=invalid_topics,
                ))
            except Exception as exc:
                invalid_topics.update(("mole_growth", "build_cache", "docker_build_cache", "cache_inactive"))
                logger.warning("Cache observations unavailable (%s)", type(exc).__name__)
        if want_app_remnants and self.trash_sentinel is not None and config.steward.trash_sentinel_enabled:
            try:
                results.extend(self.trash_sentinel.collect_groups(now=now))
            except Exception as exc:
                invalid_topics.add("app_remnants")
                logger.warning("Trash sentinel observations unavailable (%s)", type(exc).__name__)
        return results


def personal_candidate(
    group: PersonalGroup,
    followup_count: int | None = None,
    *,
    remnant_proposal: TrackedRemnantProposal | None = None,
) -> InsightCandidate:
    keys = sorted({item.key for item in group.items})
    identity = json.dumps([group.topic, group.subject_id, group.days, keys], separators=(",", ":"))
    delta = None
    if group.baseline_bytes is not None and group.current_bytes is not None:
        delta = group.current_bytes - group.baseline_bytes
    measurement_status: SampleStatus = "complete"
    top_children: list[ChildSizeEntry] = []
    app_bundle_id: str | None = None
    app_version: str | None = None
    app_bundle_path: str | None = None
    has_dangling = False
    sibling_held = False
    if remnant_proposal is not None:
        app_bundle_id = remnant_proposal.bundle_id
        app_version = remnant_proposal.version
        app_bundle_path = remnant_proposal.bundle_path
        has_dangling = remnant_proposal.has_dangling_launch_agent
        sibling_held = remnant_proposal.sibling_present
        if remnant_proposal.sibling_present or remnant_proposal.partial_scan:
            measurement_status = "partial"
        top_children = [
            ChildSizeEntry(
                name=item.label,
                path=item.path,
                bytes=item.size_bytes,
                display_label_ko=item.category,
            )
            for item in remnant_proposal.remnant_items[:10]
        ]
    return InsightCandidate(
        kind="personal_suggestion",
        subject_id=group.subject_id,
        severity="info",
        payload=InsightPayload(
            personal_topic=group.topic,
            subject_label_ko=group.label_ko,
            item_keys=keys,
            item_count=len(keys),
            followup_count=followup_count,
            recipe_id=group.recipe_id,
            interval_days=group.days,
            current_bytes=group.current_bytes,
            baseline_bytes=group.baseline_bytes,
            delta_bytes=delta,
            measurement_status=measurement_status,
            top_children=top_children,
            app_bundle_id=app_bundle_id,
            app_version=app_version,
            app_bundle_path=app_bundle_path,
            has_dangling_launch_agent=has_dangling,
            sibling_held_back=sibling_held,
        ),
        fingerprint="personal:" + hashlib.sha256(identity.encode()).hexdigest(),
    )


def matching_group(
    groups: Sequence[PersonalGroup], item: StewardInsightItem
) -> PersonalGroup | None:
    return next(
        (
            g
            for g in groups
            if g.topic == item.payload.personal_topic
            and g.subject_id == item.subject_id
            and g.days == item.payload.interval_days
        ),
        None,
    )


def pending_candidates(
    groups: Sequence[PersonalGroup], followups: dict[str, int], completed: dict[str, set[str]],
    invalid_topics: set[str],
    *,
    trash_sentinel: TrashSentinelTracker | None = None,
) -> list[InsightCandidate]:
    candidates = []
    for group in groups:
        sid = group.subject_id
        source = "docker_build_cache" if ":build_cache:docker:" in sid else group.topic
        if source in invalid_topics and sid in followups:
            continue
        excluded = completed.get(sid, set())
        remaining = [item for item in group.items if item.key not in excluded]
        if not remaining:
            continue
        if len(remaining) != len(group.items):
            group = group.model_copy(update={
                "items": remaining,
                "current_bytes": sum(i.bytes or 0 for i in remaining),
                "baseline_bytes": (sum(i.baseline_bytes or 0 for i in remaining)
                                   if group.baseline_bytes is not None else None),
            })
        remnant_prop = (
            trash_sentinel.proposal_for_subject(sid)
            if group.topic == "app_remnants" and trash_sentinel is not None
            else None
        )
        candidates.append(
            personal_candidate(group, followups.get(sid), remnant_proposal=remnant_prop)
        )
    return candidates
