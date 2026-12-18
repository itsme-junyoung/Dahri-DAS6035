"""Read-only Home suggestions from the scheduled storage history."""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from dahri_core.steward.contracts import StewardStore, WatchSubjectDef, parse_utc_iso, to_utc_iso
from dahri_core.steward.subjects import WORKTREE_PREFIX

_MIN_GROWTH = 512 * 1024**2


class GrowthItem(BaseModel):
    id: str
    label: str
    previous_at: str
    measured_at: str
    current_bytes: int
    delta_bytes: int
    kind: Literal["worktrees", "storage"]
    advice: str


class GrowthSuggestions(BaseModel):
    items: list[GrowthItem]


def _advice(subject: WatchSubjectDef) -> str:
    sid = subject.subject_id
    if sid.startswith(WORKTREE_PREFIX):
        return "작업 폴더는 보호합니다. Git에서 커밋하지 않은 변경과 병합 여부를 확인하세요."
    if sid.startswith("path:agent_"):
        return "도구의 작업 기록을 보호합니다. 앱 설정에서 보관할 기록을 확인하세요."
    if sid == "app:docker":
        return "실행 중인 컨테이너와 가상 머신을 확인한 뒤 빌드 캐시를 검토하세요."
    if sid == "path:ollama_models":
        return "Ollama에서 내려받은 모델 중 계속 사용할 모델을 확인하세요."
    if sid == "path:core_simulator":
        return "Xcode에서 더 이상 사용하지 않는 시뮬레이터를 확인하세요."
    if sid.startswith("path:user_"):
        if subject.recipe_ids:
            return "저장 공간 분석에서 프로젝트별 빌드 캐시를 검토하세요."
        return "저장 공간 분석에서 용량이 큰 하위 폴더를 확인하세요."
    return "저장 공간 분석에서 다시 만들 수 있는 캐시만 검토하세요."


def growth_by_subject(
    store: StewardStore, subjects: Sequence[WatchSubjectDef], now: datetime
) -> dict[str, GrowthItem]:
    """Keep the subject binding private so review never needs a caller-supplied path."""
    prefs = store.list_subject_prefs()
    changes: dict[Path, tuple[datetime, datetime, int]] = {}
    candidates: dict[str, tuple[Path | None, GrowthItem]] = {}
    for subject in subjects:
        if subject.kind == "volume" or not subject.growth_scope:
            continue
        sid = subject.subject_id
        points = store.growth_series(sid, subject.growth_scope, now - timedelta(days=7), now)
        if len(points) < 2 or points[0][0] == points[-1][0]:
            continue
        measured_at, current = points[-1]
        # A previous peak should not hide regrowth. On ties, use the latest low.
        previous_at, before = min(
            (p for p in reversed(points) if p[0] < measured_at), key=lambda p: p[1]
        )
        delta = current - before
        # Anchor dismissal to the first threshold crossing, not every new observation.
        threshold = before + max(_MIN_GROWTH, (before + 3) // 4)
        if current < threshold:
            continue
        # Prefer a specific growth source over its enclosing folder, even when muted.
        # Agent totals and worktrees are already excluded from ordinary parent walks.
        if subject.path is not None and not sid.startswith("path:agent_"):
            changes[subject.path] = (parse_utc_iso(previous_at), parse_utc_iso(measured_at), delta)
        if sid in prefs and prefs[sid].muted:
            continue
        crossed = measured_at
        for stamp, size in reversed(points):
            if size < threshold:
                break
            crossed = stamp
        if any(
            alert.kind == "growth_spike"
            and (
                (alert.status == "dismissed" and alert.created_at >= crossed)
                or (alert.status == "snoozed" and (alert.snooze_until or "") > to_utc_iso(now))
            )
            for alert in store.list_insights(subject_id=sid, include_synthetic=False)
        ):
            continue
        worktrees = sid.startswith(WORKTREE_PREFIX)
        candidates[sid] = (
            subject.path,
            GrowthItem(
                id=hashlib.sha256(f"{sid}:{crossed}".encode()).hexdigest()[:24],
                label=subject.label_ko,
                previous_at=previous_at,
                measured_at=measured_at,
                current_bytes=current,
                delta_bytes=delta,
                kind="worktrees" if worktrees else "storage",
                advice=_advice(subject),
            ),
        )
    # Attribute only time-aligned changes to the nearest measured ancestor. This
    # avoids counting grandchildren twice or obscuring significant sibling growth.
    covered: Counter[Path] = Counter()
    for path, (start, end, size) in changes.items():
        for parent in path.parents:
            if parent in changes:
                first, last, _ = changes[parent]
                if abs(first - start) <= timedelta(minutes=1) and abs(last - end) <= timedelta(
                    minutes=1
                ):
                    covered[parent] += size
                break
    return {
        sid: item
        for sid, (path, item) in candidates.items()
        if path is None or item.delta_bytes - covered[path] >= _MIN_GROWTH
    }


def growth_suggestions(
    store: StewardStore, subjects: Sequence[WatchSubjectDef], now: datetime
) -> GrowthSuggestions:
    items = growth_by_subject(store, subjects, now).values()
    return GrowthSuggestions(items=sorted(items, key=lambda item: -item.delta_bytes))
