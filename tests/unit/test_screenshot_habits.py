"""Screenshot preferences use verified ledger evidence and never approve a pending plan."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig, load_config, write_default_config
from dahri_core.db.connection import Database
from dahri_core.onboarding.sample_seed import SAMPLE_PROMPT_HASH
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import CanonicalDestId
from dahri_core.steward.screenshot_habits import screenshot_habits

pytestmark = pytest.mark.skip(reason="Screenshot organization tests are paused")


def _stage(
    cfg: DahriConfig,
    key: str,
    days_ago: int | None = None,
    *,
    dest: CanonicalDestId = "courses",
    actor: str = "user",
    state: str = "VERIFIED",
    prompt: str = "local",
    name: str = "스크린샷",
    folder: str = "inbox",
) -> None:
    source = cfg.data_dir / folder / f"{name} {key}.png"
    target = cfg.canonical_destinations[dest] / source.name
    with Database(cfg.db_path).write_transaction() as conn:
        inode = conn.execute("SELECT count(*) FROM files").fetchone()[0] + 1
        conn.execute(
            """INSERT INTO files(file_id, inode, volume_uuid, sha256_head64k, current_path,
                basename_nfc, ext, uttype, size_bytes, mtime_ns)
               VALUES (?, ?, 'vol', 'abc', ?, ?, '.png', 'public.image', 11, 12)""",
            (key, inode, str(source), source.name),
        )
        action = dict(
            action_id=key,
            op="move_rename",
            source_file_id=key,
            source_path=str(source),
            destination_root_id=dest,
            expected_inode=inode,
            expected_volume_uuid="vol",
            expected_size_bytes=11,
            expected_mtime_ns=12,
        )
        approved = datetime.now().replace(hour=0, minute=1, second=0) - timedelta(
            days=days_ago or 0
        )
        proof = dict(actor=actor, plan_id=key, approved_at=approved.astimezone(UTC).isoformat())
        pending = days_ago is None
        conn.execute(
            """INSERT INTO action_batches(batch_id, plan_id, run_id, trigger_kind, autonomy_tier,
               status, policy_version, model_digest, prompt_hash, plan_json, verdict_json,
               approved_by, approval_proof_json)
               VALUES (?, ?, 'run', 'manual', 'L2', ?, '1', 'local', ?, ?,
               '{"decision":"REQUIRE_APPROVAL"}', ?, ?)""",
            (
                key,
                key,
                "AWAITING_APPROVAL" if pending else "VERIFIED",
                prompt,
                json.dumps({"actions": [action]}),
                "pending" if pending else actor,
                None if pending else json.dumps(proof),
            ),
        )
        if not pending:
            conn.execute(
                """INSERT INTO undo_ledger(entry_id, batch_id, seq_in_batch, file_id, op_kind,
                   state, pre_path, pre_volume_uuid, pre_inode, pre_size_bytes, pre_mtime_ns,
                   intended_path, intended_tags_json, post_path)
                   VALUES (?, ?, 0, ?, 'move_rename', ?, ?, 'vol', ?, 11, 12, ?, '[]', ?)""",
                (key, key, key, state, str(source), inode, str(target), str(target)),
            )


@pytest.mark.usefixtures("enable_screenshots")
def test_distinct_local_days_ignore_excluded_moves_and_hide_conflicting_choices(
    tmp_path: Path,
) -> None:
    cfg = DahriConfig(data_dir=tmp_path, w1_managed_roots=[tmp_path / "inbox"])
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    _stage(cfg, "pending", dest="projects")
    _stage(cfg, "ordinary", name="photo")
    _stage(cfg, "one", 1)
    _stage(cfg, "more", 1)
    _stage(cfg, "two", 2)
    _stage(cfg, "sample", 3, prompt=SAMPLE_PROMPT_HASH)
    _stage(cfg, "old", 30)
    _stage(cfg, "other", 4, folder="other")
    _stage(cfg, "auto", 5, actor="auto_l1")
    _stage(cfg, "failed", 6, state="FAILED")
    _stage(cfg, "undo", 7, state="ROLLED_BACK")
    _stage(cfg, "photo", 8, name="photo")
    assert not screenshot_habits(db, cfg).suggestions

    _stage(cfg, "three", 29)
    [hint] = screenshot_habits(db, cfg).suggestions
    assert (hint.plan_id, hint.action_id, hint.destination_root_id) == (
        "pending",
        "pending",
        "courses",
    )
    assert hint.approval_dates == [
        (datetime.now().date() - timedelta(days=d)).isoformat() for d in (1, 2, 29)
    ]
    _stage(cfg, "different", 3, dest="projects")
    assert not screenshot_habits(db, cfg).suggestions
    _stage(cfg, "same-day-conflict", 3)
    assert not screenshot_habits(db, cfg).suggestions


@pytest.mark.usefixtures("enable_screenshots")
def test_authenticated_toggle_persists_and_never_edits_the_plan(tmp_path: Path) -> None:
    cfg = DahriConfig(data_dir=tmp_path, w1_managed_roots=[tmp_path / "inbox"])
    write_default_config(cfg)
    app = create_app(
        config=cfg,
        platform=InMemoryFakePlatformAdapter(),
        inference=FakeInferenceAdapter(),
        session_token="test",
    )
    for day in (1, 2, 3):
        _stage(cfg, str(day), day)
    _stage(cfg, "pending", dest="projects")
    client = TestClient(app)
    route = "/api/v1/screenshot-habits"
    assert client.get(route).status_code == 401
    client.headers.update({"Authorization": "Bearer test"})
    before = client.get(route).json()
    assert before["enabled"] and len(before["suggestions"]) == 1
    assert client.patch(route, json={"enabled": False}).json() == {
        "enabled": False,
        "suggestions": [],
    }
    assert not load_config(tmp_path).screenshot_habits_enabled
    assert client.patch(route, json={"enabled": True}).json() == before
    assert load_config(tmp_path).w1_managed_roots == cfg.w1_managed_roots
    with Database(cfg.db_path).read_connection() as conn:
        row = conn.execute(
            "SELECT status, plan_json FROM action_batches WHERE plan_id='pending'"
        ).fetchone()
        assert row["status"] == "AWAITING_APPROVAL"
        assert json.loads(row["plan_json"])["actions"][0]["destination_root_id"] == "projects"
