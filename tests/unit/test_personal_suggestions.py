"""Acceptance contracts for persistent personal observations and scoped review actions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig
from dahri_core.db import connection
from dahri_core.db.connection import Database
from dahri_core.errors import ToctouAnchorDriftError, ValidationDahriError
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    CleanupRecipePreview,
    CleanupRecipePreviewRequest,
    CleanupRecipeRunRequest,
    CleanupRunRecord,
    InsightActionRequest,
    PersonalGroup,
    PersonalReviewItem,
    StewardConfig,
)
from dahri_core.steward.budget import StewardInsightEvaluator
from dahri_core.steward.contracts import FakeClock, to_utc_iso
from dahri_core.steward.personal import PersonalObservations
from dahri_core.steward.service import StewardService
from dahri_core.steward.store import SqliteStewardStore

NOW = datetime(2026, 12, 11, 13, tzinfo=UTC)


def test_upgrade_preserves_existing_delivery_and_unique_insight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = Database(tmp_path / "previous.db")
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    for sql in sorted(connection.MIGRATIONS_DIR.glob("*.sql"))[:6]:
        (legacy / sql.name).symlink_to(sql)
    with monkeypatch.context() as setup:
        setup.setattr(connection, "MIGRATIONS_DIR", legacy)
        assert len(db.apply_migrations()) == 6
    with db.write_transaction() as conn:
        conn.execute(
            """INSERT INTO steward_insights (id,kind,subject_id,fingerprint,severity,created_at,
                     payload_json,status,is_synthetic) VALUES ('old','growth_spike','app:docker','old-fp',
                     'info',?,'{}','new',0)""",
            (to_utc_iso(NOW),),
        )
        conn.execute(
            """INSERT INTO steward_notification_deliveries (id,category,insight_ids_json,created_at)
                     VALUES ('delivery','INSIGHT','["old"]',?)""",
            (to_utc_iso(NOW),),
        )
    assert db.apply_migrations() == [
        "0007_personal_suggestions.sql", "0008_cache_followup.sql",
        "0009_mac_care.sql", "0010_mac_care_history.sql",
        "0011_screenshot_naming.sql", "0012_action_batches_purged_at.sql",
        "0013_maintenance_plans_and_audit.sql", "0014_cache_followup_events.sql",
        "0015_quarantine_effect.sql",
    ]
    assert db.apply_migrations() == []
    store = SqliteStewardStore(db)
    old = store.get_insight("old")
    assert old is not None and not store.upsert_insight(old, fingerprint="old-fp")
    assert store.list_pending_deliveries()[0].insight_id == "old"


def group(topic: str, keys: str) -> PersonalGroup:
    return PersonalGroup.model_validate(
        {
            "topic": topic,
            "subject_id": f"personal:{topic}_root",
            "label_ko": "빌드 캐시",
            "recipe_id": "path_quarantine",
            "items": [
                PersonalReviewItem(
                    key=k, label="private-filename", path=f"/test/{k}", evidence_ko="표본"
                )
                for k in keys
            ],
        }
    )


def service(tmp_path: Path, groups: list[PersonalGroup]) -> StewardService:
    cfg = DahriConfig(data_dir=tmp_path)
    db = Database(cfg.db_path)
    db.apply_migrations()
    observer = Mock(spec=PersonalObservations)
    observer.db = db
    observer.caches = Mock()
    observer.caches.latest_build.return_value = []
    observer.groups.side_effect = lambda *args, **kwargs: list(groups)
    return StewardService(
        config=cfg,
        store=SqliteStewardStore(db),
        clock=FakeClock(NOW),
        personal=observer,
        evaluator=StewardInsightEvaluator(),
    )


def test_cohorts_share_budget_withdraw_on_change_and_restore_after_restart(tmp_path: Path) -> None:
    groups = [group("mole_growth", "ab"), group("build_cache", "z")]
    svc = service(tmp_path, groups)
    made = svc._observe_personal(NOW, force=True)
    assert len(made) == 2
    assert not svc._observe_personal(NOW, force=True)
    first = next(i for i in made if i.payload.personal_topic == "mole_growth")
    with Database(svc.config.db_path).read_connection() as conn:
        payload = conn.execute(
            "SELECT payload_json FROM steward_insights WHERE id=?", (first.id,)
        ).fetchone()[0]
        assert "private-filename" not in payload and "/test/" not in payload
    reopened = service(tmp_path, groups)
    assert {r.key for r in reopened.review_personal(first.id).items} == {"a", "b"}
    groups[0] = group("mole_growth", "bd")
    assert [r.key for r in reopened.review_personal(first.id).items] == ["b"]
    assert len(reopened._observe_personal(NOW, force=True)) == 1
    assert reopened.review_personal(first.id).items == []
    assert all(n.insight_id != first.id for n in reopened.list_pending_notifications())
    reopened.apply_config(
        reopened.config.model_copy(update={"steward": StewardConfig(enabled=False)})
    )
    assert not reopened.list_pending_notifications()
    assert not reopened._observe_personal(NOW, force=True)


async def test_personal_confirmation_binds_subset_and_rechecks_on_run(tmp_path: Path) -> None:
    groups = [group("build_cache", "ab")]
    svc = service(tmp_path, groups)
    [card] = svc._observe_personal(NOW, force=True)
    from unittest.mock import AsyncMock

    executor = AsyncMock()
    executor.preview.return_value = CleanupRecipePreview(
        recipe_id="path_quarantine",
        label_ko="임시 보관",
        reversible=True,
        reversibility_note_ko="보관함",
        preview_summary_ko="1개",
        preview_hash="sha",
        nonce="inner",
        nonce_expires_at=to_utc_iso(NOW + timedelta(minutes=5)),
        paths=["/test/a"],
    )
    executor.run.return_value = CleanupRunRecord(
        id="run",
        recipe_id="path_quarantine",
        preview_hash="sha",
        started_at=to_utc_iso(NOW),
        status="succeeded",
    )
    svc.executor = executor
    req = CleanupRecipePreviewRequest(insight_id=card.id, item_keys=["a"], paths=["/unrelated"])
    preview = await svc.preview_recipe("path_quarantine", req)
    assert preview.nonce != "inner"
    assert executor.preview.await_args.args[1].paths == ["/test/a"]
    run = CleanupRecipeRunRequest(
        insight_id=card.id, item_keys=["a"], nonce=preview.nonce, preview_hash="sha"
    )
    with pytest.raises(ValidationDahriError):
        await svc.preview_recipe("path_quarantine", req.model_copy(update={"item_keys": []}))
    with pytest.raises(ToctouAnchorDriftError):
        await svc.run_recipe("path_quarantine", run.model_copy(update={"item_keys": ["b"]}))
    other = await svc.preview_recipe("path_quarantine", req)
    groups.clear()
    with pytest.raises(ToctouAnchorDriftError):
        await svc.run_recipe("path_quarantine", run.model_copy(update={"nonce": other.nonce}))
    executor.run.assert_not_awaited()
    groups.append(group("build_cache", "ab"))
    done = await svc.preview_recipe("path_quarantine", req)
    assert (
        await svc.run_recipe("path_quarantine", run.model_copy(update={"nonce": done.nonce}))
    ).status == "succeeded"
    assert executor.run.await_args.args[1].paths == ["/test/a"]


def test_older_settings_clients_preserve_period_and_notification_budget(tmp_path: Path) -> None:
    cfg = DahriConfig(data_dir=tmp_path, w1_managed_roots=[])
    app = create_app(
        config=cfg, session_token="settings-test", platform=InMemoryFakePlatformAdapter()
    )
    with TestClient(app, headers={"Authorization": "Bearer settings-test"}) as client:
        url = "/api/v1/steward/settings"
        assert client.put(
            url, json={"inactive_cache_days": 14, "daily_notification_cap": 7}
        ).is_success
        data = client.put(url, json={"enabled": False}).json()
        assert (data["inactive_cache_days"], data["daily_notification_cap"]) == (14, 7)
        assert client.get("/api/v1/steward/insights/absent/review").status_code == 404

@pytest.mark.skip(reason="Screenshot organization tests are paused")
@pytest.mark.parametrize("hours", [24, 168])
def test_personal_snooze_rechecks_then_remembers_completed_items(tmp_path: Path, hours: int) -> None:
    groups = [group("screenshots_pending", "abc")]
    svc = service(tmp_path, groups)
    [card] = svc._observe_personal(NOW, force=True)
    svc.apply_insight_action(card.id, InsightActionRequest(action="snooze", snooze_hours=hours))
    assert not svc.store.list_subject_prefs()
    peek = svc.apply_insight_action(card.id, InsightActionRequest(action="inspect"))
    assert peek.status == "snoozed"
    groups[0] = group("screenshots_pending", "bcd")
    due = NOW + timedelta(hours=hours)
    assert not svc._observe_personal(due - timedelta(minutes=1), force=True)
    svc = service(tmp_path, groups)
    assert not svc.store.expire_snoozed_insights(due)
    observer = svc.personal
    assert isinstance(observer, Mock)
    observer.groups.side_effect = lambda *a, **kw: kw["invalid_topics"].add("screenshots_pending") or []
    assert not svc._observe_personal(due, force=True)
    assert svc.store.get_insight(card.id).status == "snoozed"
    groups[0] = group("screenshots_pending", "bd")
    svc = service(tmp_path, groups)
    [resumed] = svc._observe_personal(due, force=True)
    assert resumed.payload.followup_count == 3 and resumed.payload.item_keys == ["b", "d"]
    assert not svc._observe_personal(due, force=True)
    done = svc.apply_insight_action(resumed.id, InsightActionRequest(action="complete"))
    assert done.status == "acted" and done.payload.completed_by_user
    assert not svc.list_pending_notifications()
    groups[0] = group("screenshots_pending", "bde")
    [new] = service(tmp_path, groups)._observe_personal(due, force=True)
    assert new.payload.item_keys == ["e"] and new.payload.followup_count is None


def test_snoozed_same_keys_can_return_once_or_resolve_silently(tmp_path: Path) -> None:
    groups = [group("build_cache", "a")]
    svc = service(tmp_path, groups)
    [first] = svc._observe_personal(NOW, force=True)
    svc.apply_insight_action(first.id, InsightActionRequest(action="snooze"))
    [again] = svc._observe_personal(NOW + timedelta(days=1), force=True)
    assert again.id != first.id and again.payload.followup_count == 1
    svc.apply_insight_action(again.id, InsightActionRequest(action="snooze"))
    groups.clear()
    assert not svc._observe_personal(NOW + timedelta(days=2), force=True)
    assert svc.store.get_insight(again.id).status == "dismissed"
    assert not svc.list_pending_notifications()
