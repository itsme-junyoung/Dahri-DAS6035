"""Check the evidence and delivery grouping behind the scenario-level scores."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.schemas import ChildSizeEntry, InsightPayload, SampleDetailPayload, StewardConfig
from dahri_core.steward.budget import StewardInsightEvaluator
from dahri_core.steward.contracts import FakeClock, RawSample, WatchSubjectDef, to_utc_iso
from dahri_core.steward.copy_ko import project_insight_item
from dahri_core.steward.detectors import InsightCandidate, detect_growth
from dahri_core.steward.service import StewardService
from dahri_core.steward.store import SqliteStewardStore

GIB = 1024**3
BASE_NOW = datetime(2026, 12, 11, 14, tzinfo=timezone(timedelta(hours=9)))


def test_partial_growth_carries_its_measurement_window_and_lower_bound() -> None:
    subject = WatchSubjectDef("path:xcode_derived_data", "Xcode 빌드 캐시", "path", None, "volume:root", (), 30)
    baseline = RawSample("first", subject.subject_id, to_utc_iso(BASE_NOW - timedelta(hours=1)),
                         4 * GIB, "complete", "path_walk", SampleDetailPayload())
    samples = [baseline, replace(baseline, id="next", measured_at=to_utc_iso(BASE_NOW),
                                 bytes=12 * GIB, status="partial")]
    [alert] = detect_growth({subject.subject_id: samples}, [subject], now_local=BASE_NOW)
    assert alert.payload.measurement_status == "partial"
    assert (alert.payload.delta_bytes, alert.payload.window) == (8 * GIB, "1h")
    assert not alert.payload.growth_started_at and not alert.payload.growth_ended_at


def test_growth_children_compare_matching_paths_and_preserve_unknown_baselines() -> None:
    subject = WatchSubjectDef("path:brew_cache", "캐시", "path", None, "volume:root", (), 30)
    stable = ChildSizeEntry(name="large", path="/fixture/large", bytes=40 * GIB)
    growing = ChildSizeEntry(name="growing", path="/fixture/growing", bytes=GIB)
    unknown = ChildSizeEntry(name="other", path="/fixture/other", bytes=3 * GIB, delta_bytes=3 * GIB)
    baseline = RawSample("a", subject.subject_id, to_utc_iso(BASE_NOW - timedelta(hours=1)),
                         44 * GIB, "complete", "path_walk", SampleDetailPayload(top_children=[stable, growing]))
    current = replace(baseline, id="b", measured_at=to_utc_iso(BASE_NOW), bytes=52 * GIB,
                      detail=SampleDetailPayload(top_children=[stable, growing.model_copy(update={"bytes": 9 * GIB}), unknown]))
    [alert] = detect_growth({subject.subject_id: [baseline, current]}, [subject], now_local=BASE_NOW)
    assert alert.payload.growth_started_at == baseline.measured_at
    assert alert.payload.growth_ended_at == current.measured_at
    assert [(c.name, c.delta_bytes) for c in alert.payload.top_children] == [
        ("growing", 8 * GIB), ("large", 0), ("other", None),
    ]


def test_growth_does_not_name_children_from_incomparable_samples() -> None:
    subject = WatchSubjectDef("path:brew_cache", "캐시", "path", Path("/fixture"), "volume:root", (), 30)
    child = ChildSizeEntry(name="project", path="/fixture/project", bytes=GIB)
    first = RawSample("a", subject.subject_id, to_utc_iso(BASE_NOW - timedelta(hours=1)),
                      GIB, "complete", "path_walk", SampleDetailPayload(top_children=[child]))
    last = replace(first, id="b", measured_at=to_utc_iso(BASE_NOW), bytes=8 * GIB,
                   detail=SampleDetailPayload(top_children=[child.model_copy(update={"bytes": 8 * GIB})]))
    for samples in (
        [first, replace(last, status="partial")],
        [replace(first, detail=first.detail.model_copy(update={"skipped_permission_dirs": 1})), last],
        [first, replace(last, detail=last.detail.model_copy(update={"skipped_permission_dirs": 1}))],
        [first, replace(last, method="synthetic")],
        [first, replace(last, method="docker_df")],
    ):
        alerts = detect_growth({subject.subject_id: samples}, [subject], now_local=BASE_NOW)
        assert all(not a.payload.growth_started_at and not a.payload.growth_ended_at
                   and not a.payload.top_children for a in alerts)


def test_volume_growth_aligns_both_actual_measurements_and_ranks_distinct_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Database(tmp_path / "store.sqlite3")
    db.apply_migrations()
    store = SqliteStewardStore(db)
    volume = WatchSubjectDef("volume:root", "Mac 저장 공간", "volume", Path("/"), None, (), 5)
    subjects = [volume]
    start, end = BASE_NOW - timedelta(hours=1), BASE_NOW - timedelta(seconds=20)
    samples = [
        RawSample("v1", volume.subject_id, to_utc_iso(start), 20 * GIB, "complete", "statvfs"),
        RawSample("v2", volume.subject_id, to_utc_iso(end), 60 * GIB, "complete", "statvfs"),
    ]

    def folder(name: str, delta: int, *, start_s: int = 0, end_s: int = 0, label: str = "") -> None:
        sid = "path:" + name.replace("/", "_")
        subjects.append(WatchSubjectDef(sid, label or name, "path", tmp_path / name, volume.subject_id, (), 30))
        # The per-folder 1h window can have a different baseline from the volume's closest sample.
        samples.extend([
            RawSample(sid + "0", sid, to_utc_iso(start - timedelta(minutes=30)), 0, "complete", "path_walk"),
            RawSample(sid + "1", sid, to_utc_iso(start + timedelta(seconds=start_s)), GIB, "complete", "path_walk"),
            RawSample(sid + "2", sid, to_utc_iso(end + timedelta(seconds=end_s)), (delta + 1) * GIB, "complete", "path_walk"),
        ])

    folder("work", 6, start_s=60, end_s=10)
    folder("work/cache", 5, label="중첩")
    folder("other", 4, end_s=-60)
    folder("third", 3)
    folder("fourth", 2)
    folder("repeat", 5, label="work")
    folder("too_early", 8, start_s=-61)
    folder("too_late", 9, end_s=-61)
    folder("agent_codex", 12, label="비공개")
    folder("muted", 10)
    store.set_subject_pref("path:muted", muted=True)
    folder("partial", 7)
    samples[-1] = replace(samples[-1], status="partial")
    folder("unreadable", 7)
    samples[-2] = replace(samples[-2], detail=SampleDetailPayload(skipped_permission_dirs=1))
    folder("synthetic", 11)
    samples[-1] = replace(samples[-1], method="synthetic")
    store.record_samples(samples)
    alerts = StewardInsightEvaluator().evaluate_after_sample(store, subjects, StewardConfig(), BASE_NOW)
    alert = next(a for a in alerts if a.subject_id == volume.subject_id)
    stored = store.get_insight(alert.id)
    assert stored and stored.payload.growth_ended_at == to_utc_iso(end)
    assert [(s.label_ko, s.delta_bytes) for s in stored.payload.growth_sources] == [
        ("work", 6 * GIB), ("other", 4 * GIB), ("third", 3 * GIB),
    ]
    assert str(tmp_path) not in stored.model_dump_json()
    assert "work" in stored.body_ko and "6.0 GB" in stored.body_ko and "같은" in stored.body_ko

    # An old active report has no saved timestamps. Only the detail read reconstructs them.
    original = stored.payload.model_copy(update={"growth_started_at": None, "growth_ended_at": None, "growth_sources": []})
    legacy = stored.model_copy(update={"id": "old", "payload": original})
    store.upsert_insight(legacy, fingerprint="legacy-volume")
    service = StewardService(config=DahriConfig(data_dir=tmp_path), store=store, clock=FakeClock(BASE_NOW))
    monkeypatch.setattr(service, "list_subject_defs", lambda: subjects)
    assert not next(a for a in service.list_insights() if a.id == "old").payload.growth_sources
    [detail] = service.list_insights(insight_id="old")
    assert detail.payload.growth_sources == stored.payload.growth_sources
    assert detail.body_ko == stored.body_ko


def test_old_growth_detail_uses_original_values_and_filters_private_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    db = Database(tmp_path / "store.sqlite3")
    db.apply_migrations()
    store = SqliteStewardStore(db)
    service = StewardService(config=DahriConfig(data_dir=tmp_path), store=store,
                             clock=FakeClock(BASE_NOW + timedelta(days=1)))
    sid = "path:user_aaaa1111"
    public = ChildSizeEntry(name="project", path=str(tmp_path / "project"), bytes=GIB)
    private = ChildSizeEntry(name=".codex", path=str(tmp_path / ".codex"), bytes=GIB)
    blocked = ChildSizeEntry(name=".ssh", path=str(tmp_path / ".ssh"), bytes=GIB)
    start = to_utc_iso(BASE_NOW - timedelta(minutes=45))
    end = to_utc_iso(BASE_NOW)
    store.record_samples([
        RawSample("a", sid, start, 3 * GIB, "complete", "path_walk",
                  SampleDetailPayload(top_children=[private, public, blocked])),
        RawSample("b", sid, end, 15 * GIB, "complete", "path_walk",
                  SampleDetailPayload(top_children=[private.model_copy(update={"bytes": 7 * GIB}),
                                                    blocked.model_copy(update={"bytes": 5 * GIB}),
                                                    public.model_copy(update={"bytes": 3 * GIB})])),
        RawSample("future", sid, to_utc_iso(BASE_NOW + timedelta(hours=1)), 20 * GIB, "complete", "path_walk"),
    ])
    for key, baseline, current in (("good", 3, 15), ("wrong-end", 3, 16), ("wrong-start", 2, 15)):
        item = project_insight_item(
            insight_id=key, kind="growth_spike", subject_id=sid, severity="info", status="seen",
            created_at=end, payload=InsightPayload(window="1h", baseline_bytes=baseline * GIB,
                current_bytes=current * GIB, delta_bytes=(current - baseline) * GIB),
        )
        store.upsert_insight(item, fingerprint=key)
        [detail] = service.list_insights(insight_id=key)
        if key == "good":
            assert (detail.payload.growth_started_at, detail.payload.growth_ended_at) == (start, end)
            assert [c.name for c in detail.top_children] == ["project"]
            assert "project" in detail.body_ko and "2.0 GB" in detail.body_ko
            assert ".codex" not in detail.model_dump_json() and ".ssh" not in detail.model_dump_json()
        else:
            assert not detail.top_children and detail.payload.growth_started_at is None
            assert "다음" in detail.body_ko


def test_growth_copy_never_guesses_zero_or_includes_an_unverified_name() -> None:
    child = ChildSizeEntry(name="unverified", path="/fixture/unverified", bytes=GIB, delta_bytes=GIB)
    item = project_insight_item(
        insight_id="old", kind="growth_spike", subject_id="path:brew_cache", severity="info",
        status="new", created_at=to_utc_iso(BASE_NOW), payload=InsightPayload(top_children=[child]),
    )
    assert "+0 B" not in item.title_ko
    assert "unverified" not in item.body_ko and not item.top_children


def test_next_sweep_replaces_unexplained_volume_comparison_once_without_new_delivery(tmp_path: Path) -> None:
    db = Database(tmp_path / "store.sqlite3")
    db.apply_migrations()
    store = SqliteStewardStore(db)
    evaluator = StewardInsightEvaluator()
    subjects = [
        WatchSubjectDef("volume:root", "Mac 저장 공간", "volume", Path("/"), None, (), 5),
        WatchSubjectDef("path:work", "작업", "path", tmp_path, "volume:root", (), 30),
    ]

    def record(hour: int, volume: int, folder: int) -> datetime:
        when = BASE_NOW + timedelta(hours=hour)
        store.record_samples([
            RawSample(f"v{hour}", "volume:root", to_utc_iso(when), volume * GIB, "complete", "statvfs"),
            RawSample(f"p{hour}", "path:work", to_utc_iso(when), folder * GIB, "complete", "path_walk"),
        ])
        return when

    cfg = StewardConfig()
    record(-1, 20, 2)
    [first] = evaluator.evaluate_after_sample(store, subjects, cfg, record(0, 26, 2))
    assert first.payload.growth_ended_at and not first.payload.growth_sources
    [delivery] = store.list_pending_deliveries()
    store.mark_delivery_delivered(delivery.id, BASE_NOW)
    seen = store.apply_insight_action(first.id, "inspect", BASE_NOW)

    next_time = record(1, 39, 4)
    assert evaluator.evaluate_after_sample(store, subjects, cfg, next_time) == []
    [updated] = store.list_insights(bucket="active")
    assert (updated.id, updated.created_at, updated.status, updated.notified_at) == (
        seen.id, seen.created_at, "seen", seen.notified_at,
    )
    assert (updated.payload.growth_started_at, updated.payload.growth_ended_at) == (
        to_utc_iso(BASE_NOW), to_utc_iso(next_time),
    )
    assert (updated.payload.baseline_bytes, updated.payload.current_bytes, updated.delta_bytes) == (
        26 * GIB, 39 * GIB, 13 * GIB,
    )
    assert updated.severity == "warn" and updated.delta_pct == 50.0
    assert "다시 비교했어요" in updated.body_ko
    assert [(s.label_ko, s.delta_bytes) for s in updated.payload.growth_sources] == [("작업", 2 * GIB)]
    assert not store.list_pending_deliveries() and store.count_unread_insights() == 0
    assert evaluator.evaluate_after_sample(store, subjects, cfg, record(2, 49, 5)) == []
    assert store.get_insight(first.id) == updated


def test_partial_growth_refresh_uses_new_period_and_keeps_dismissal_across_midnight(tmp_path: Path) -> None:
    db = Database(tmp_path / "store.sqlite3")
    db.apply_migrations()
    store = SqliteStewardStore(db)
    evaluator = StewardInsightEvaluator()
    sid = "path:work"
    subject = WatchSubjectDef(sid, "작업", "path", tmp_path, "volume:root", (), 30)
    night = BASE_NOW.replace(hour=23, minute=45)
    later = night + timedelta(minutes=30)
    child = ChildSizeEntry(name="build", path=str(tmp_path / "build"), bytes=GIB)
    first = RawSample("a", sid, to_utc_iso(night - timedelta(hours=1)), 3 * GIB, "complete",
                      "path_walk", SampleDetailPayload(top_children=[child]))
    store.record_samples([first, replace(first, id="b", measured_at=to_utc_iso(night), bytes=9 * GIB, status="partial")])
    cfg = StewardConfig()
    [original] = evaluator.evaluate_after_sample(store, [subject], cfg, night)
    assert original.status == "queued" and original.measurement_status == "partial"
    store.record_samples([replace(first, id="c", measured_at=to_utc_iso(later), bytes=15 * GIB,
                                  detail=SampleDetailPayload(top_children=[child.model_copy(update={"bytes": 8 * GIB})]))])
    assert not evaluator.evaluate_after_sample(store, [subject], cfg, later)
    [updated] = store.list_insights(bucket="active")
    assert updated.status == "queued" and updated.id == original.id and not store.list_pending_deliveries()
    assert updated.measurement_status == "complete" and updated.delta_bytes == 12 * GIB
    assert updated.payload.growth_ended_at == to_utc_iso(later) and updated.subject_label_ko == "작업"
    assert [(c.name, c.delta_bytes) for c in updated.top_children] == [("build", 7 * GIB)]
    store.apply_insight_action(original.id, "dismiss", later)
    assert not evaluator.evaluate_after_sample(store, [subject], cfg, later + timedelta(minutes=1))
    assert not store.list_insights(bucket="active")


def test_growth_refresh_rechecks_active_real_status_and_rejects_stale_or_unmatched_children(tmp_path: Path) -> None:
    db = Database(tmp_path / "store.sqlite3")
    db.apply_migrations()
    store = SqliteStewardStore(db)
    sid = "path:work"
    placeholder = project_insight_item(
        insight_id="active", kind="growth_spike", subject_id=sid, severity="info",
        status="seen", created_at=to_utc_iso(BASE_NOW), payload=InsightPayload(measurement_status="partial"),
    )
    for status in ("snoozed", "dismissed", "acted", "seen"):
        item = placeholder.model_copy(update={"id": status, "status": status, "is_synthetic": status == "seen"})
        assert store.upsert_insight(item, fingerprint=status)
    child = ChildSizeEntry(name="build", path=str(tmp_path / "build"), bytes=GIB, delta_bytes=GIB)
    later = InsightPayload(
        window="1h", baseline_bytes=2 * GIB, current_bytes=9 * GIB, delta_bytes=7 * GIB,
        growth_started_at=to_utc_iso(BASE_NOW - timedelta(minutes=30)),
        growth_ended_at=to_utc_iso(BASE_NOW + timedelta(minutes=30)), top_children=[child],
    )
    before = store.list_insights()
    store.refresh_active_growth(sid, later, "warn", "new-evidence")
    assert store.list_insights() == before

    assert store.upsert_insight(placeholder)
    before = store.list_insights()
    for payload in (
        later.model_copy(update={"growth_ended_at": to_utc_iso(BASE_NOW)}),
        later.model_copy(update={"top_children": [child.model_copy(update={"delta_bytes": None})]}),
        later.model_copy(update={"measurement_status": "partial"}),
    ):
        store.refresh_active_growth(sid, payload, "warn", "new-evidence")
    store.refresh_active_growth(sid, later, "warn", "dismissed")
    assert store.list_insights() == before


def test_local_morning_digest_is_single_and_dismissal_removes_only_one_item(tmp_path: Path) -> None:
    db = Database(tmp_path / "store.sqlite3")
    db.apply_migrations()
    store = SqliteStewardStore(db)
    evaluator = StewardInsightEvaluator()
    cfg = StewardConfig(daily_notification_cap=1)
    night = BASE_NOW.replace(hour=23)
    morning = night.replace(hour=9) + timedelta(days=1)
    candidates = [
        InsightCandidate("growth_spike", subject, "info", InsightPayload(delta_bytes=6 * GIB), subject)
        for subject in ("path:user_aaaaaaaa", "path:brew_cache")
    ]
    a, b = evaluator.admit_candidates(
        store, candidates, cfg, night, subject_labels={"path:user_aaaaaaaa": "연구 자료"}
    )
    assert a.status == b.status == "queued"
    assert not store.list_pending_deliveries()
    restored = store.get_insight(a.id)
    assert restored is not None and "연구 자료" in restored.title_ko
    assert evaluator.maintain_deliveries(store, cfg, morning) == 1
    assert evaluator.maintain_deliveries(store, cfg, morning) == 0
    [digest] = store.list_pending_deliveries()
    assert digest.category == "DIGEST"
    store.apply_insight_action(b.id, "dismiss", morning)
    delivered = store.mark_delivery_delivered(digest.id, morning)
    assert delivered.marked_insight_ids == [a.id]
    assert store.get_subject_pref("path:brew_cache").sensitivity_multiplier == 1.5
    store.apply_insight_action(b.id, "dismiss", morning)
    assert store.get_subject_pref("path:brew_cache").sensitivity_multiplier == 1.5
