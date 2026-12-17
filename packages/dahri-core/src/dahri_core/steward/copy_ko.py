"""Audited Korean copy deck, 받침 josa() helper, binary-base byte formatter & insight projection."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from dahri_core.schemas import (
    ChildSizeEntry,
    CleanupRecipeId,
    InsightKind,
    InsightPayload,
    InsightSeverity,
    InsightStatus,
    SampleStatus,
    StewardInsightItem,
    StorageSamplePoint,
)
from dahri_core.steward.agent_paths import agent_subject_label
from dahri_core.steward.xcode_labels import resolve_xcode_entry_label

BUILTIN_SUBJECT_LABELS_KO: Mapping[str, str] = {
    "volume:root": "Mac 저장 공간",
    "app:docker": "Docker Desktop",
    "path:xcode_derived_data": "Xcode 빌드 캐시",
    "path:core_simulator": "Xcode 시뮬레이터",
    "path:brew_cache": "Homebrew 캐시",
    "path:npm_cache": "npm 캐시",
    "path:pnpm_store": "pnpm 스토어",
    "path:uv_cache": "uv 캐시",
    "path:ollama_models": "Ollama 모델",
    "path:library_caches": "시스템·앱 캐시",
}

RECIPE_LABELS_KO: Mapping[CleanupRecipeId, str] = {
    "docker_builder_prune": "Docker 빌드 캐시 정리",
    "docker_builder_prune_stale": "오래된 Docker 빌드 캐시 정리",
    "docker_builder_prune_selected": "선택한 Docker 빌드 캐시 정리",
    "docker_image_prune_dangling": "Docker 미사용 이미지 정리",
    "brew_cleanup": "Homebrew 캐시 정리",
    "simctl_delete_unavailable": "사용 불가 시뮬레이터 정리",
    "simctl_runtime_delete": "사용하지 않는 시뮬레이터 런타임 삭제",
    "pnpm_store_prune": "pnpm 스토어 정리",
    "uv_cache_prune": "uv 캐시 정리",
    "nix_collect_garbage": "안 쓰는 Nix 스토어 정리",
    "path_quarantine": "안전 비우기",
}

WINDOW_LABELS_KO: Mapping[str, str] = {
    "1h": "1시간",
    "24h": "24시간",
    "7d": "7일",
    "30d": "30일",
}

_TRAILING_PUNCT_RE = re.compile(r"[\s)\]}'\"”’.,!?·…]+$")
_BYTE_UNIT_SUFFIX_RE = re.compile(r"(?:^|\s|\d)(?:[TGMK]i?B|B)$")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]+$")
_DIGIT_WITH_BATCHIM = frozenset("013678")
_DIGIT_WITH_RIEUL = frozenset("178")
_LATIN_VOWEL_ENDING_NO_BATCHIM = frozenset("aeiouwy")


def _detect_final_consonant(text: str) -> tuple[bool, bool]:
    """Return `(has_batchim, is_rieul)` for Korean particle selection."""
    cleaned = _TRAILING_PUNCT_RE.sub("", text.strip())
    if not cleaned:
        return False, False

    # Consumer storage units (B / KB / MB / GB / TB) end in '트' (no 받침) in Korean.
    if _BYTE_UNIT_SUFFIX_RE.search(cleaned):
        return False, False

    last_ch = cleaned[-1]
    code = ord(last_ch)
    if 0xAC00 <= code <= 0xD7A3:
        jong = (code - 0xAC00) % 28
        return jong != 0, jong == 8

    if last_ch.isdigit():
        return last_ch in _DIGIT_WITH_BATCHIM, last_ch in _DIGIT_WITH_RIEUL

    if last_ch.isascii() and last_ch.isalpha():
        m = _LATIN_WORD_RE.search(cleaned)
        word = m.group(0).lower() if m else last_ch.lower()
        # Common loanwords ending in -er/-ar/-or (Docker, Finder, Simulator) end in vowel in Korean.
        if len(word) >= 3 and word.endswith(("er", "ar", "or")):
            return False, False
        if word[-1] in _LATIN_VOWEL_ENDING_NO_BATCHIM:
            return False, False
        if word[-1] == "l":
            return True, True
        if word[-1] in ("m", "n"):
            return True, False
        if word[-1] in ("c", "k", "p", "b", "g"):
            # e.g. Mac (맥), Desktop (데스크톱), Slack (슬랙) -> 받침 있음
            return len(word) >= 2 and word[-2] in "aeiou", False
        if word[-1] == "r":
            return len(word) == 1, len(word) == 1
        return False, False

    return False, False


def josa(text: str, pair: str) -> str:
    """Attach the phonologically natural Korean particle to `text` (받침-aware).

    Supports: "을/를", "이/가", "은/는", "과/와", "으로/로", "이에요/예요".
    """
    parts = pair.split("/")
    if len(parts) != 2:
        raise ValueError(f"Unsupported josa pair: {pair!r}")
    with_batchim, without_batchim = parts[0], parts[1]
    has_batchim, is_rieul = _detect_final_consonant(text)

    if pair in ("으로/로", "로/으로"):
        chosen = "로" if (not has_batchim or is_rieul) else "으로"
        return f"{text}{chosen}"

    chosen = with_batchim if has_batchim else without_batchim
    return f"{text}{chosen}"


def format_bytes_ko(num_bytes: int | None, *, detail: bool = False, iec: bool = False) -> str:
    """Keep the original consumer units, with explicit IEC units for personal cache evidence."""
    if num_bytes is None:
        return "측정 불가"
    for power, unit in ((4, "T"), (3, "G"), (2, "M"), (1, "K")):
        if abs(num_bytes) >= 1024 ** power:
            precision = 2 if detail else 1
            suffix = f"{unit}iB" if iec else f"{unit}B"
            return f"{num_bytes / 1024 ** power:.{precision}f} {suffix}"
    return f"{num_bytes} B"


def memory_status_ko(used: int, total: int, pressure: str) -> str:
    usage = f"{used / 2**30:.1f}GiB / {total / 2**30:g}GiB" if total > 0 and 0 <= used <= total else "미확인"
    headroom = {"normal": "충분", "warn": "적음", "critical": "거의 없음"}[pressure]
    return f"메모리 사용량 {usage} · 여유 {headroom}"


def subject_kind_from_id(subject_id: str) -> Literal["volume", "app", "path"]:
    """Derive subject kind strictly from canonical slash-free subject_id prefix."""
    if subject_id.startswith("volume:"):
        return "volume"
    if subject_id.startswith("app:"):
        return "app"
    return "path"


def subject_label_ko(
    subject_id: str,
    fallback: str | None = None,
    *,
    docker_installed: bool | None = None,
) -> str:
    """Resolve display Korean label for a built-in or user watch subject."""
    if subject_id == "app:docker":
        if fallback:
            return fallback
        if docker_installed is False:
            return "컨테이너 · 가상 머신"
        return BUILTIN_SUBJECT_LABELS_KO[subject_id]
    builtin = BUILTIN_SUBJECT_LABELS_KO.get(subject_id) or agent_subject_label(subject_id)
    if builtin is not None:
        return builtin
    if fallback:
        return fallback
    if ":" in subject_id:
        return subject_id.split(":", 1)[1]
    return subject_id


def render_growth_spike_copy(
    subject_label: str,
    *,
    window: str | None,
    delta_bytes: int | None,
    delta_pct: float | None = None,
    measurement_status: SampleStatus = "complete",
) -> tuple[str, str]:
    """Render Design Direction §6 copy for `growth_spike`."""
    title = subject_label
    if window:
        title += f" · {WINDOW_LABELS_KO.get(window, window)} 기준"
    if delta_bytes is not None and delta_bytes > 0:
        title += f" +{format_bytes_ko(delta_bytes)}"
    if delta_pct is not None and round(delta_pct) > 0:
        title += f" (+{round(delta_pct)}%)"
    if measurement_status == "partial":
        body = "일부만 읽어 최소 증가량을 표시했어요. 다음 점검에서 다시 비교할게요."
    else:
        body = "어디서 늘었는지 확인할 자료가 부족해요. 다음 점검에서 다시 비교할게요."
    return title, body


def render_churn_cycle_copy(
    subject_label: str,
    *,
    interval_days: int,
    typical_peak_bytes: int | None,
    lookback_days: int = 30,
    is_known_app_accum: bool = False,
) -> tuple[str, str]:
    """Render Design Direction §6 copy for `churn_cycle` (recurring pattern or known-app accum)."""
    size_str = format_bytes_ko(typical_peak_bytes, detail=False) if typical_peak_bytes is not None else "10.0 GB"
    if is_known_app_accum:
        title = f"{subject_label}에 정리할 데이터가 {size_str} 넘게 쌓였어요"
        body = (
            f"빌드 캐시나 쓰지 않는 이미지가 계속 늘고 있어요. "
            f"{interval_days}일마다 정리 알림을 받아 보실까요?"
        )
    else:
        title = f"{subject_label} 정리 패턴을 찾았어요"
        body = (
            f"최근 {lookback_days}일 동안 약 {interval_days}일마다 {size_str}쯤 쌓였다가 비워졌어요. "
            f"{interval_days}일마다 챙겨 드릴까요?"
        )
    return title, body


def render_routine_due_copy(
    subject_label: str,
    *,
    interval_days: int | None,
    delta_bytes: int | None = None,
) -> tuple[str, str]:
    """Render Design Direction §6 copy for `routine_due`."""
    title = f"{subject_label} 정리할 시간이에요"
    if delta_bytes is not None and delta_bytes > 0:
        delta_str = format_bytes_ko(delta_bytes, detail=False)
        body = (
            f"지난번 정리 뒤 {josa(delta_str, '이/가')} 다시 쌓였어요. "
            "얼마나 비워지는지 먼저 보고 정리할까요?"
        )
    else:
        days = interval_days if interval_days is not None else 7
        body = f"정해 둔 {days}일 주기가 되었어요. 얼마나 비워지는지 먼저 볼까요?"
    return title, body


def render_volume_pressure_copy(
    *,
    severity: InsightSeverity,
    free_bytes: int | None,
    projected_days_to_5gib: float | None = None,
    threshold_bytes: int = 5 * 1024**3,
) -> tuple[str, str]:
    """Render Design Direction §6 copy for `volume_pressure`."""
    free_str = format_bytes_ko(free_bytes, detail=False)
    if severity == "urgent":
        title = f"Mac 여유 공간이 {free_str} 남았어요"
        body = "공간이 거의 다 찼어요. 캐시나 설치 파일부터 바로 확인해 보세요."
        return title, body

    title = "Mac 저장 공간이 곧 부족해져요"
    if free_bytes is not None and free_bytes <= threshold_bytes:
        return f"Mac 여유 공간이 {free_str} 남았어요", "저장 공간에서 어떤 항목을 비울 수 있는지 확인해 보세요."
    if projected_days_to_5gib is not None:
        days_rounded = max(1, round(projected_days_to_5gib))
        threshold_str = format_bytes_ko(threshold_bytes, detail=False)
        body = (
            f"지금 속도라면 약 {days_rounded}일 뒤 여유 공간이 {threshold_str} 아래로 내려가요. "
            f"지금 여유 공간은 {josa(free_str, '이에요/예요')}."
        )
    else:
        body = f"지금 여유 공간은 {josa(free_str, '이에요/예요')}. 캐시나 설치 파일을 미리 정리해 보세요."
    return title, body


def render_digest_copy(count: int) -> tuple[str, str]:
    """Render Design Direction §6 copy for quiet-hours end DIGEST notification."""
    title = f"밤사이 확인한 알림 {count}건이 있어요"
    body = "조용한 시간 동안 모아 둔 저장 공간 변화를 한 번에 확인해 보세요."
    return title, body


def render_recipe_preview_copy(
    recipe_id: CleanupRecipeId,
    *,
    estimated_reclaim_bytes: int | None,
    reversible: bool,
) -> tuple[str, str, str]:
    """Return `(label_ko, reversibility_note_ko, preview_summary_ko)` for recipe preview."""
    label_ko = RECIPE_LABELS_KO[recipe_id]
    if reversible:
        reversibility_note = "복원 대기함으로 옮겨져 정리 내역에서 언제든 되돌릴 수 있어요."
        preview_summary = (
            "선택한 항목을 복원 대기함으로 옮겨요. "
            "실제 저장 공간은 복원 대기함을 비울 때 확보되고, 그전에는 언제든 되돌릴 수 있어요."
        )
        return label_ko, reversibility_note, preview_summary

    reversibility_note = "바로 지워져서 되돌릴 수 없어요."
    if estimated_reclaim_bytes is not None and estimated_reclaim_bytes > 0:
        est_str = format_bytes_ko(estimated_reclaim_bytes, iec=recipe_id in ("docker_builder_prune_stale", "docker_builder_prune_selected"))
        preview_summary = f"약 {josa(est_str, '을/를')} 비울 수 있어요. 바로 지워져서 되돌릴 수 없어요."
    elif estimated_reclaim_bytes == 0:
        preview_summary = "지금 바로 비울 항목이 없어요. 바로 지워져서 되돌릴 수 없어요."
    else:
        preview_summary = "예상 확보 용량을 미리 계산하지 못했어요. 바로 지워져서 되돌릴 수 없어요."
    return label_ko, reversibility_note, preview_summary


def render_cleanup_completed_copy(
    recipe_id: CleanupRecipeId,
    *,
    reclaimed_bytes: int | None,
    reversible: bool = False,
) -> tuple[str, str]:
    """Return `(title_ko, body_ko)` for cleanup completion summary & toast."""
    label_ko = RECIPE_LABELS_KO[recipe_id]
    title = f"{josa(label_ko, '을/를')} 마쳤어요"
    if reversible:
        body = "선택한 항목을 복원 대기함으로 옮겼어요. 정리 내역에서 언제든 되돌릴 수 있어요."
    elif reclaimed_bytes is not None and reclaimed_bytes > 0:
        freed_str = format_bytes_ko(reclaimed_bytes, iec=recipe_id in ("docker_builder_prune_stale", "docker_builder_prune_selected"))
        body = f"실제로 {josa(freed_str, '을/를')} 확보했어요."
    elif reclaimed_bytes == 0:
        body = "바로 비워진 공간은 없었어요."
    else:
        body = "정리를 마쳤어요. 정확한 확보 용량은 다음 측정에서 확인해요."
    return title, body


def _is_xcode_label_candidate(subject_id: str, path: str) -> bool:
    if subject_id in ("path:core_simulator", "path:xcode_derived_data"):
        return True
    lower = path.lower()
    return ("coresimulator" in lower and "devices" in lower) or "deriveddata" in lower


def _enrich_child_label(subject_id: str, child: ChildSizeEntry) -> ChildSizeEntry:
    if child.display_label_ko:
        return child
    if child.path and _is_xcode_label_candidate(subject_id, child.path):
        resolved = resolve_xcode_entry_label(Path(child.path))
        if resolved:
            return child.model_copy(update={"display_label_ko": resolved})
    return child


def project_insight_item(
    *,
    insight_id: str,
    kind: InsightKind,
    subject_id: str,
    severity: InsightSeverity,
    status: InsightStatus,
    created_at: str,
    payload: InsightPayload,
    notified_at: str | None = None,
    snooze_until: str | None = None,
    is_synthetic: bool = False,
    subject_label_override: str | None = None,
    sparkline_points: Sequence[StorageSamplePoint] = (),
) -> StewardInsightItem:
    """Single SSOT projection deriving `StewardInsightItem` display fields from `InsightPayload`."""
    label_ko = subject_label_ko(subject_id, fallback=subject_label_override or payload.subject_label_ko)
    window_label_ko = (
        f"{WINDOW_LABELS_KO.get(payload.window, payload.window)} 기준"
        if payload.window is not None
        else None
    )

    if kind == "growth_spike":
        title_ko, body_ko = render_growth_spike_copy(
            label_ko,
            window=payload.window,
            delta_bytes=payload.delta_bytes,
            delta_pct=payload.delta_pct,
            measurement_status=payload.measurement_status,
        )
        verified = (
            not is_synthetic and payload.measurement_status == "complete"
            and payload.growth_started_at and payload.growth_ended_at
        )
        if not verified and (payload.top_children or payload.growth_sources):
            # Legacy deltas may come from partial walks. The detail read can still reconstruct them.
            payload = payload.model_copy(update={"top_children": [], "growth_sources": []})
        if payload.top_children:
            enriched_children = [_enrich_child_label(subject_id, c) for c in payload.top_children]
            if enriched_children != list(payload.top_children):
                payload = payload.model_copy(update={"top_children": enriched_children})
        if subject_id.startswith("path:agent_"):
            body_ko = "도구의 전체 사용량만 비교했어요."
        elif subject_id == "volume:root" and payload.growth_sources:
            source = payload.growth_sources[0]
            body_ko = f"같은 시간대에 {source.label_ko} 사용량이 {format_bytes_ko(source.delta_bytes)} 늘었어요."
        elif subject_id.startswith("path:"):
            child = next((c for c in payload.top_children if (c.delta_bytes or 0) > 0), None)
            if child:
                child_label = child.display_label_ko or child.name
                body_ko = f"‘{child_label}’에서 {format_bytes_ko(child.delta_bytes)} 늘었어요."
        if verified and payload.growth_ended_at and payload.growth_ended_at > created_at:
            body_ko = f"이후 측정한 기록으로 다시 비교했어요. {body_ko}"
    elif kind == "personal_suggestion":
        count = payload.item_count or 0
        size = format_bytes_ko(payload.current_bytes, iec=True)
        days = payload.interval_days or 30
        if payload.personal_topic == "screenshots_pending":
            title_ko = f"스크린샷 {count}장, 어디로 옮길까요?"
            body_ko = f"정리를 제안한 지 {payload.interval_days or 3}일이 지났어요. 그대로 둘 사진은 빼 주세요."
        elif payload.personal_topic == "screenshots_last_open":
            title_ko = f"마지막으로 연 지 {days}일이 지난 스크린샷 {count}장"
            body_ko = "Mac에 남은 열기 기록을 모았어요. 남겨 둘 파일은 Finder에서 살펴보세요."
        elif payload.personal_topic == "mole_growth":
            title_ko = f"정리 후보 {count}개"
            if payload.delta_bytes and payload.delta_bytes > 0:
                title_ko += f" · +{format_bytes_ko(payload.delta_bytes, iec=True)}"
            body_ko = "지난 검사 이후 새로 생기거나 크기가 늘어난 항목이에요."
        elif payload.personal_topic == "cache_inactive":
            title_ko = f"{days}일 이상 쓰지 않은 빌드 캐시 {count}개"
            body_ko = f"Docker 빌드 캐시 사용 기록에서 확인한 캐시 크기는 {josa(size, '이에요/예요')}."
        elif payload.personal_topic == "memory_pressure":
            title_ko = "메모리 여유가 계속 부족해요"
            body_ko = (
                payload.causal_summary_ko
                or "일부 앱이 메모리를 많이 쓰고 있어요. 상태 · 유지보수 탭에서 확인해 보세요."
            )
        elif payload.personal_topic == "app_remnants":
            app_name = payload.subject_label_ko or label_ko
            title_ko = f"{app_name} 앱을 지운 뒤 남은 파일이 있어요"
            if payload.current_bytes and payload.current_bytes > 0:
                body_ko = (
                    f"약 {format_bytes_ko(payload.current_bytes, iec=True)}의 남은 캐시·설정을 "
                    "Finder 휴지통으로 옮겨 정리할 수 있어요."
                )
            else:
                body_ko = "백그라운드 실행 항목이나 남은 설정을 Finder 휴지통으로 옮겨 정리할 수 있어요."
        else:
            title_ko = f"{label_ko} {count}개 · {size}"
            body_ko = ""
    elif kind == "volume_pressure":
        title_ko, body_ko = render_volume_pressure_copy(
            severity=severity,
            free_bytes=payload.free_bytes,
            projected_days_to_5gib=payload.projected_days_to_5gib,
        )
    elif kind == "churn_cycle":
        is_known_app = payload.cycle_count is None
        title_ko, body_ko = render_churn_cycle_copy(
            label_ko,
            interval_days=payload.interval_days or 7,
            typical_peak_bytes=payload.typical_peak_bytes or payload.current_bytes,
            is_known_app_accum=is_known_app,
        )
    else:
        title_ko, body_ko = render_routine_due_copy(
            label_ko,
            interval_days=payload.interval_days,
            delta_bytes=payload.delta_bytes,
        )

    if kind != "growth_spike" and payload.top_children:
        enriched_children = [_enrich_child_label(subject_id, c) for c in payload.top_children]
        if enriched_children != list(payload.top_children):
            payload = payload.model_copy(update={"top_children": enriched_children})

    return StewardInsightItem(
        id=insight_id,
        kind=kind,
        subject_id=subject_id,
        subject_label_ko=label_ko,
        severity=severity,
        status=status,
        created_at=created_at,
        notified_at=notified_at,
        snooze_until=snooze_until,
        title_ko=title_ko,
        body_ko=body_ko,
        window_label_ko=window_label_ko,
        delta_bytes=payload.delta_bytes,
        delta_pct=payload.delta_pct,
        measurement_status=payload.measurement_status,
        is_synthetic=is_synthetic,
        recommended_recipe_id=payload.recipe_id,
        recommended_interval_days=payload.interval_days,
        top_children=list(payload.top_children),
        sparkline_points=list(sparkline_points),
        payload=payload,
    )


__all__ = [
    "BUILTIN_SUBJECT_LABELS_KO",
    "RECIPE_LABELS_KO",
    "WINDOW_LABELS_KO",
    "format_bytes_ko",
    "josa",
    "project_insight_item",
    "render_churn_cycle_copy",
    "render_cleanup_completed_copy",
    "render_digest_copy",
    "render_growth_spike_copy",
    "render_recipe_preview_copy",
    "render_routine_due_copy",
    "render_volume_pressure_copy",
    "subject_kind_from_id",
    "subject_label_ko",
]
