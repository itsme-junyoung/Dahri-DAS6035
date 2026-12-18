"""Selection approval through authenticated HTTP, SQLite WAL and the native file helper."""

from __future__ import annotations

import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.schemas import ActionBatchPlan, ApprovalProof, ProposedAction
from dahri_core.steward import personal_files
from dahri_core.steward.contracts import to_utc_iso
from dahri_core.steward.copy_ko import project_insight_item
from dahri_core.steward.personal import personal_candidate

pytestmark = [
    pytest.mark.skip(reason="Screenshot organization tests are paused"),
    pytest.mark.skipif(sys.platform != "darwin", reason="Native DahriHelperCLI"),
]
INSIGHT = "/api/v1/steward/insights/ins-screens"
PREVIEW = f"{INSIGHT}/selection/preview"
COMMIT = f"{INSIGHT}/selection/commit"


@pytest.fixture
def rig(tmp_path, monkeypatch, enable_screenshots):
    root = tmp_path.resolve()
    source, dest, archive = root / "screens", root / "courses", root / "archive"
    for directory in (source, dest, archive):
        directory.mkdir()
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("DAHRI_DATA_DIR", str(root / "data"))
    cfg = DahriConfig(
        data_dir=root / "data",
        w1_managed_roots=[source],
        canonical_destinations={"courses": dest, "archive": archive},
    )
    app = create_app(config=cfg, inference=FakeInferenceAdapter(), port=49183)
    state = app.state.dahri
    now = datetime.now(UTC)
    captured = datetime(2026, 12, 8, 10, 12, tzinfo=UTC)
    monkeypatch.setattr(personal_files, "_spotlight", lambda p, t: (True, None, captured))
    with TestClient(app, headers={"Authorization": f"Bearer {state.session_token}"}) as client:
        paths = [source / f"Screenshot {i}.png" for i in range(6)] + [source / "notes.txt"]
        actions = []
        for n, path in enumerate(paths):
            if path.suffix == ".png":
                Image.new("RGB", (8, 8), (n, 50, 80)).save(path)
            else:
                path.write_text("untouched")
            anchor = state.platform.stat_identity(path)
            with state.db.write_transaction() as conn:
                conn.execute(
                    """INSERT INTO files(file_id, inode, volume_uuid, sha256_head64k, current_path,
                        basename_nfc, ext, uttype, size_bytes, mtime_ns)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'public.data', ?, ?)""",
                    (
                        f"f{n}",
                        anchor.inode,
                        anchor.volume_uuid,
                        anchor.sha256_head64k,
                        str(path),
                        path.name,
                        path.suffix,
                        anchor.size_bytes,
                        anchor.mtime_ns,
                    ),
                )
            actions.append(
                ProposedAction(
                    action_id=f"a{n}",
                    source_path=str(path),
                    source_file_id=f"f{n}",
                    expected_inode=anchor.inode,
                    expected_volume_uuid=anchor.volume_uuid,
                    expected_size_bytes=anchor.size_bytes,
                    expected_mtime_ns=anchor.mtime_ns,
                    expected_sha256_head64k=anchor.sha256_head64k,
                    op="move_rename" if n % 2 else "tag_and_move_rename",
                    destination_root_id="courses",
                    relative_subpath="class",
                    new_basename=f"lecture-{n}{path.suffix}",
                    finder_tags=["수업"],
                    evidence_summary="임시 자료",
                )
            )
        for n, members in enumerate(([0, 1, 4, 5, 6], [2, 3])):
            plan = ActionBatchPlan(
                plan_id=f"p{n}",
                policy_version="1.0",
                routing_pattern="DIRECT_RULE",
                autonomy_tier_requested="L2",
                actions=[actions[i] for i in members],
            )
            state.ledger.stage_batch(plan, state.policy.validate_plan(plan), batch_id=f"b{n}")
            with state.db.write_transaction() as conn:
                conn.execute(
                    "UPDATE action_batches SET created_at=? WHERE batch_id=?",
                    (to_utc_iso(now - timedelta(days=5)), f"b{n}"),
                )
                conn.execute(
                    """INSERT INTO trace_spans(span_id, run_id, batch_id, step_index, phase)
                       VALUES (?, 'run', ?, 0, 'PLAN')""",
                    (f"trace{n}", f"b{n}"),
                )
        [group] = personal_files.screenshot_groups(state.db, cfg, now, platform=state.platform)
        candidate = personal_candidate(group)
        insight = project_insight_item(
            insight_id="ins-screens",
            kind=candidate.kind,
            subject_id=group.subject_id,
            severity="info",
            status="seen",
            created_at=to_utc_iso(now),
            payload=candidate.payload,
        )
        state.steward_service.store.upsert_insight(insight, fingerprint=candidate.fingerprint)
        rows = client.get(f"{INSIGHT}/review").json()["items"]
        assert len(rows) == 6 and all(i["eligible"] and i["action_id"] for i in rows)
        assert all(datetime.fromisoformat(i["captured_at"]) == captured for i in rows)
        yield SimpleNamespace(
            state=state,
            client=client,
            paths=paths,
            dest=dest,
            archive=archive,
            rows=rows,
            keys=[row["key"] for row in rows],
        )


def _preview(rig, keys):
    body = {"item_keys": keys, "destination_root_id": "archive"}
    response = rig.client.post(PREVIEW, json=body)
    assert response.status_code == 200, response.text
    preview = response.json()
    return {
        **body,
        "batch_id": preview["batch_id"],
        "preview_token": preview["preview_token"],
    }, preview["items"]


def test_numbered_photo_preserves_name_and_rejects_new_order_or_conditions(rig):
    client = rig.client
    request = "두 번째만, 이름 그대로"
    context = {"insight_id": "ins-screens", "displayed_keys": rig.keys}
    answer = client.post(
        "/api/v1/conversation",
        json={"message": request, "selected_keys": rig.keys[1:], **context},
    ).json()
    assert answer["selected_keys"] == [rig.keys[1]]
    body = {
        "displayed_keys": rig.keys,
        "item_keys": answer["selected_keys"],
        "keep_original_name": answer["keep_original_name"],
        "destination_root_id": "archive",
    }
    preview = client.post(PREVIEW, json=body)
    assert preview.status_code == 200, preview.text
    preview = preview.json()
    [planned] = preview["items"]
    photo = rig.paths[1]
    target = rig.archive / photo.name
    assert planned["source"] == str(photo) and planned["target"] == str(target)
    commit = {**body, "batch_id": preview["batch_id"], "preview_token": preview["preview_token"]}
    stale = {"displayed_keys": rig.keys[::-1]}
    assert client.post(PREVIEW, json={**body, **stale}).status_code == 409
    for change in (stale, {"displayed_keys": None}, {"keep_original_name": False}):
        assert client.post(COMMIT, json={**commit, **change}).status_code == 409
    assert not target.exists() and photo.exists()
    assert client.post(COMMIT, json=commit).json()["status"] == "VERIFIED"
    assert target.exists() and not photo.exists()
    assert all(p.is_file() for p in rig.paths if p != photo)
    assert client.post(f"/api/v1/ledger/{preview['batch_id']}/undo").json()["status"] == "ROLLED_BACK"
    assert photo.is_file() and not target.exists()


def test_display_order_changes_during_the_approval_file_check(rig, monkeypatch):
    body = {"displayed_keys": rig.keys, "item_keys": [rig.keys[1]], "keep_original_name": True}
    preview = rig.client.post(PREVIEW, json=body).json()
    commit = {**body, "batch_id": preview["batch_id"], "preview_token": preview["preview_token"]}
    stat = rig.state.platform.stat_identity

    def reorder_during_stat(path):
        # While the helper checks B, the other plan moves ahead of A in the review.
        if path == rig.paths[1]:
            with rig.state.db.write_transaction() as conn:
                conn.execute(
                    "UPDATE action_batches SET created_at=? WHERE plan_id='p1'",
                    (to_utc_iso(datetime.now(UTC) - timedelta(days=7)),),
                )
        return stat(path)

    monkeypatch.setattr(rig.state.platform, "stat_identity", reorder_during_stat)
    assert rig.client.post(COMMIT, json=commit).status_code == 409
    assert rig.client.get(f"{INSIGHT}/review").json()["items"][0]["key"] == rig.keys[2]
    assert all(path.is_file() for path in rig.paths)


def test_original_name_collision_stops_both_preview_and_commit(rig):
    body = {
        "displayed_keys": rig.keys,
        "item_keys": [rig.keys[0]],
        "keep_original_name": True,
        "destination_root_id": "archive",
    }
    preview = rig.client.post(PREVIEW, json=body).json()
    commit = {**body, "batch_id": preview["batch_id"], "preview_token": preview["preview_token"]}
    occupied = rig.archive / rig.paths[0].name
    occupied.write_bytes(b"occupied")
    for path, request in ((PREVIEW, body), (COMMIT, commit)):
        result = rig.client.post(path, json=request)
        assert result.status_code == 403
        assert "E_PATH_COLLISION" in result.json()["details"]["denial_codes"]
    assert occupied.read_bytes() == b"occupied" and list(rig.archive.iterdir()) == [occupied]
    assert rig.paths[0].exists()
    assert rig.client.get(f"{INSIGHT}/selection/{commit['batch_id']}").status_code == 404


def test_four_of_six_across_plans_remain_reviewable_and_undo_exact_batch(rig):
    client = rig.client
    original = [(p.read_bytes(), rig.state.platform.stat_identity(p).finder_tags) for p in rig.paths[:4]]
    before = client.get("/api/v1/inbox").json()
    body, planned = _preview(rig, rig.keys[:4])
    batch_id = body["batch_id"]
    lookup = f"{INSIGHT}/selection/{batch_id}"
    assert client.get(lookup).status_code == 404
    assert client.get("/api/v1/inbox").json() == before
    assert all(p.is_file() for p in rig.paths)
    assert [p["target"] for p in planned] == [
        str(rig.archive / f"lecture-{n}.png") for n in range(4)
    ]
    assert [p["tags"] for p in planned] == [["수업"], [], ["수업"], []]

    result = client.post(COMMIT, json=body)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "VERIFIED", result.text
    assert client.get(lookup).json() == {"batch_id": batch_id, "status": "VERIFIED"}
    assert client.get(lookup.replace("ins-screens", "ins-other")).status_code == 404
    assert [e["file_id"] for e in result.json()["entries"]] == ["f0", "f1", "f2", "f3"]
    assert all(Path(i["target"]).is_file() for i in planned)
    assert all(p.is_file() for p in rig.paths[4:]) and rig.paths[6].read_text() == "untouched"
    assert client.post(COMMIT, json=body).status_code == 409
    for n in (0, 1):
        assert (
            client.post(f"/api/v1/inbox/p{n}/decide", json={"decision": "approve"}).status_code
            == 404
        )

    [pending] = client.get("/api/v1/inbox").json()
    assert pending["status"] == "AWAITING_APPROVAL"
    assert pending["plan_id"] not in ("p0", "p1") and pending["batch_id"] not in ("b0", "b1")
    assert [a["source_file_id"] for a in pending["plan"]["actions"]] == ["f4", "f5", "f6"]
    remaining = client.get(f"{INSIGHT}/review").json()["items"]
    assert [i["key"] for i in remaining] == rig.keys[4:]
    assert all(i["eligible"] and "5일째" in i["evidence_ko"] for i in remaining)
    [continued] = personal_files.screenshot_groups(
        rig.state.db, rig.state.config, datetime.now(UTC), platform=rig.state.platform
    )
    candidate = personal_candidate(continued)
    store = rig.state.steward_service.store
    store.reconcile_personal({continued.subject_id: (candidate.fingerprint, candidate.payload)})
    assert store.get_insight("ins-screens").payload.item_count == 2
    with rig.state.db.read_connection() as conn:
        assert (
            conn.execute("SELECT count(*) FROM trace_spans WHERE batch_id IS NOT NULL").fetchone()[
                0
            ]
            == 2
        )
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()

    later, [last] = _preview(rig, [rig.keys[4]])
    assert client.post(COMMIT, json=later).json()["status"] == "VERIFIED"
    undo = client.post(f"/api/v1/ledger/{batch_id}/undo")
    assert undo.json()["restored_count"] == 4 and undo.json()["status"] == "ROLLED_BACK"
    assert client.get(lookup).json()["status"] == "ROLLED_BACK"
    assert all(p.is_file() for p in rig.paths[:4]) and Path(last["target"]).is_file()
    for path, (content, tags) in zip(rig.paths[:4], original, strict=True):
        assert path.read_bytes() == content
        assert rig.state.platform.stat_identity(path).finder_tags == tags
    assert rig.paths[5].is_file() and rig.paths[6].read_text() == "untouched"
    assert [i["key"] for i in client.get(f"{INSIGHT}/review").json()["items"]] == rig.keys[5:]
    final, _ = _preview(rig, [rig.keys[5]])
    assert client.post(COMMIT, json=final).json()["status"] == "VERIFIED"
    assert store.get_insight("ins-screens").status == "acted"
    assert rig.paths[6].read_text() == "untouched"


def test_changed_selection_or_source_never_consumes_any_plan(rig):
    client = rig.client
    body, _ = _preview(rig, rig.keys[:4])
    for bad in ([], rig.keys[:1] * 2, ["not-in-insight"]):
        assert client.post(PREVIEW, json={"item_keys": bad}).status_code in (400, 409, 422)
    for change in (
        {"item_keys": rig.keys[:3]},
        {"destination_root_id": "courses"},
        {"preview_token": "0" * 64},
    ):
        assert client.post(COMMIT, json={**body, **change}).status_code == 409
    rig.paths[3].write_bytes(b"changed")
    assert client.post(COMMIT, json=body).status_code == 409
    assert {i["plan_id"] for i in client.get("/api/v1/inbox").json()} == {"p0", "p1"}
    assert all(p.exists() for p in rig.paths)
    assert client.get(f"{INSIGHT}/selection/{body['batch_id']}").status_code == 404


def test_conversation_reports_only_the_approved_batch_after_insight_closes(rig):
    client = rig.client
    first, _ = _preview(rig, rig.keys[:1])
    batch = first["batch_id"]

    def ask(batch_id=batch, insight_id="ins-screens", question="아까 다 옮겼지?", **context):
        response = client.post(
            "/api/v1/conversation",
            json={"message": question, "insight_id": insight_id, "batch_id": batch_id, **context},
        )
        assert response.json()["kind"] == "reply"
        return response.json()["text"]

    missing = "이 대화에서는 아직 마친 작업 기록을 찾지 못했어요."
    assert ask() == missing
    assert client.post(COMMIT, json=first).json()["status"] == "VERIFIED"
    final, _ = _preview(rig, rig.keys[1:])
    assert client.post(COMMIT, json=final).json()["status"] == "VERIFIED"
    assert "1장을 옮겼어요" in ask(question="아까 옮겼지?")
    assert "1장을 옮겼어요" in ask(question="아까 사진 잘 옮겼어?")
    assert "5장을 옮겼어요" in ask(final["batch_id"])
    assert ask(None) == ask(insight_id=None) == ask(insight_id="ins-other") == missing
    assert ask(file_id="other-search-result") == missing
    assert client.post(f"/api/v1/ledger/{batch}/undo").json()["status"] == "ROLLED_BACK"
    assert ask() == "처리 기록상 사진 1장은 원래 위치에 있어요."
    assert "5장을 옮겼어요" in ask(final["batch_id"])
    assert rig.paths[0].is_file() and len(list(rig.archive.iterdir())) == 5


def test_undo_collision_keeps_every_file_and_blocks_replay(rig):
    body, planned = _preview(rig, rig.keys[:2])
    assert rig.client.post(COMMIT, json=body).json()["status"] == "VERIFIED"
    rig.paths[1].write_bytes(b"occupied")
    undo_url = f"/api/v1/ledger/{body['batch_id']}/undo"
    result = rig.client.post(undo_url).json()
    assert result["status"] == "NEEDS_REVIEW" and result["restored_count"] == 0
    assert rig.paths[1].read_bytes() == b"occupied"
    assert all(Path(i["target"]).is_file() for i in planned)
    assert rig.client.post(undo_url).status_code == 409
    reply = rig.client.post("/api/v1/conversation", json={
        "insight_id": "ins-screens", "batch_id": body["batch_id"], "message": "아까 옮겼지?",
    }).json()
    assert reply["kind"] == "reply" and "정리 내역에서 확인" in reply["text"]


def test_whole_plan_wins_immediately_before_tx1_without_consuming_other_sources(rig, monkeypatch):
    body, _ = _preview(rig, rig.keys[:4])
    ledger = rig.state.ledger
    prepare = ledger.prepare_entries

    def whole_first(batch_id, plan):
        entries = prepare(batch_id, plan)
        if batch_id == body["batch_id"]:
            proof = ApprovalProof(actor="user", approved_at=datetime.now(UTC), plan_id="p1")
            assert ledger.commit_batch("b1", proof).status == "VERIFIED"
        return entries

    monkeypatch.setattr(ledger, "prepare_entries", whole_first)
    assert rig.client.post(COMMIT, json=body).status_code == 409
    assert ledger.get_batch_status("b0") == "AWAITING_APPROVAL"
    assert ledger.get_batch_entries(body["batch_id"]) == []
    assert all(rig.paths[n].is_file() for n in (0, 1, 4, 5, 6))
    assert not list(rig.archive.iterdir())


def test_sensitive_or_changed_plan_is_never_approved_through_selection(rig):
    body, _ = _preview(rig, rig.keys[:4])
    with rig.state.db.write_transaction() as conn:
        conn.execute(
            """UPDATE action_batches SET plan_json=json_set(plan_json, '$.actions[4].new_basename', 'edited.txt')
               WHERE plan_id='p0'"""
        )
    assert rig.client.post(COMMIT, json=body).status_code == 409
    with rig.state.db.write_transaction() as conn:
        conn.execute("UPDATE files SET contains_pii=1 WHERE file_id='f0'")
        conn.execute("UPDATE action_batches SET autonomy_tier='L3' WHERE plan_id='p1'")
    rows = rig.client.get(f"{INSIGHT}/review").json()["items"]
    assert [r["file_id"] for r in rows if r["eligible"]] == ["f1", "f4", "f5"]
    for i in (0, 2):
        assert rig.client.post(PREVIEW, json={"item_keys": [rig.keys[i]]}).status_code == 409
    assert all(p.exists() for p in rig.paths)


def test_ledger_insert_failure_rolls_back_entire_reservation(rig):
    body, _ = _preview(rig, rig.keys[:4])
    before = rig.client.get("/api/v1/inbox").json()
    with rig.state.db.write_transaction() as conn:
        conn.execute(
            """CREATE TRIGGER simulate_failure BEFORE INSERT ON undo_ledger
               WHEN NEW.seq_in_batch=1 BEGIN SELECT RAISE(ABORT, 'ledger failure'); END"""
        )
    with pytest.raises(sqlite3.IntegrityError, match="ledger failure"):
        rig.client.post(COMMIT, json=body)
    assert rig.client.get("/api/v1/inbox").json() == before
    assert rig.state.ledger.get_batch_entries(body["batch_id"]) == []
    assert rig.state.steward_service.store.get_insight("ins-screens").payload.item_count == 6
    assert all(p.exists() for p in rig.paths)
