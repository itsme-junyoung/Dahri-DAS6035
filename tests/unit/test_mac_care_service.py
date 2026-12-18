"""The home is passive. Only an opted-in scheduled tick can move new files."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.care.service import MacCare
from dahri_core.care.types import Proposal, Result, digest
from dahri_core.config import DahriConfig
from dahri_core.errors import ToctouAnchorDriftError
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.steward.contracts import FakeClock

BASE = "/api/v1/care"


class Files:
    def __init__(self):
        self.current = Proposal(
            kind="files",
            label="자료",
            title="옮길까요?",
            reason="같은 종류의 문서입니다.",
            action="옮기기",
            details=["report.pdf"],
            scope_label="문서만",
            scope=digest("PDF"),
            proof=digest(1),
            can_auto=True,
        )
        self.runs = []

    async def discover(self, state, *, scan=False):
        return [self.current]

    async def execute(self, state, proposal, *, rule_id=None):
        if proposal != self.current:
            raise ToctouAnchorDriftError("changed")
        self.runs.append((proposal.id, rule_id))
        state.steward_service.clock.advance(timedelta(seconds=2))
        return Result(message="옮겼습니다.")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = DahriConfig(data_dir=tmp_path / ".dahri", w1_managed_roots=[], w3_diagnostic_roots=[])
    app = create_app(config=cfg, platform=InMemoryFakePlatformAdapter(), session_token="test")
    clock = FakeClock(datetime(2026, 12, 14, tzinfo=UTC))
    app.state.dahri.steward_service.clock = clock
    files = Files()
    app.state.care.providers = {"files": files}
    with TestClient(app) as client:
        client.headers.update({"Authorization": "Bearer test"})
        yield client, app.state.care, files, clock


def test_one_decision_and_repeat_require_a_verified_manual_result(setup):
    client, _, files, clock = setup
    assert client.get(BASE).json()["items"] == []
    (item,) = client.post(BASE + "/check").json()["items"]
    url = f"{BASE}/items/{item['id']}"
    assert "scope" not in item and "proof" not in item and "members" not in item
    repeat = {"days": 7, "mode": "ask"}
    assert client.post(url + "/repeat", json=repeat).status_code == 409
    clock.advance(timedelta(minutes=1))
    assert client.post(BASE + "/check").is_success
    accept = {"decision": "accept"}
    assert client.post(url + "/decide", json=accept).json()["status"] == "done"
    assert client.post(url + "/decide", json=accept).status_code == 409
    assert client.get(url).json()["message"] == "옮겼습니다."
    (done,) = client.get(BASE + "/history").json()["items"]
    assert done["title"] == "옮길까요?" and done["action"] == "옮기기"
    assert done["message"] == "옮겼습니다."
    assert done["proposed_at"] == "2026-12-14T00:00:00.000000Z"
    assert done["decided_at"] == "2026-12-14T00:01:00.000000Z"
    assert done["updated_at"] == "2026-12-14T00:01:02.000000Z"
    assert client.post(url + "/repeat", json=repeat).is_success
    assert client.post(url + "/repeat", json=repeat).status_code == 409
    assert files.runs == [(item["id"], None)]


def test_history_pages_skips_across_dates_and_ties_without_replaying_decisions(setup):
    client, _, files, clock = setup
    history = BASE + "/history"
    assert client.get(history, headers={"Authorization": "Bearer wrong"}).status_code == 401
    (first,) = client.post(BASE + "/check").json()["items"]
    assert client.get(history).json() == {"items": [], "next_before": None}
    accept = {"decision": "accept"}
    assert client.post(f"{BASE}/items/{first['id']}/decide", json=accept).is_success
    clock.advance(timedelta(days=1))
    skipped = []
    for i in range(2, 23):
        files.current = files.current.model_copy(update={"proof": digest(i)})
        (item,) = client.post(BASE + "/check").json()["items"]
        url = f"{BASE}/items/{item['id']}/decide"
        assert client.post(url, json={"decision": "skip"}).is_success
        skipped.append(item["id"])

    page = client.get(history).json()
    assert len(page["items"]) == 20
    assert page["next_before"] == page["items"][-1]["id"]
    older = client.get(history, params={"before": page["next_before"]}).json()
    assert older["next_before"] is None
    items = page["items"] + older["items"]
    assert [item["id"] for item in items] == [*sorted(skipped, reverse=True), first["id"]]
    assert all(item["status"] == "skipped" for item in items[:-1])
    assert client.get(BASE).json()["recent"] == items[-1:]
    assert client.post(f"{BASE}/items/{items[0]['id']}/decide", json=accept).status_code == 409
    assert files.runs == [(first["id"], None)]


def test_history_dates_recovery_and_undo_without_inventing_legacy_decision_times(setup):
    client, service, files, _ = setup
    with service.db.write_transaction() as conn:
        conn.execute("""INSERT INTO action_batches
            (batch_id,plan_id,run_id,trigger_kind,autonomy_tier,status,policy_version,
             model_digest,prompt_hash,plan_json,verdict_json)
            VALUES ('b','p','r','manual','L2','VERIFIED','1','m','h','{}','{}')""")
        conn.execute(
            """INSERT INTO mac_care_items(id,kind,scope,payload_json,status,batch_id,updated_at)
            VALUES ('a','files','pdf',:payload,'done','b','2026-12-12T00:00:00.000000Z'),
                   ('c','files','pdf',:payload,'running',NULL,'2026-12-13T00:00:00.000000Z')""",
            {"payload": files.current.model_dump_json()},
        )
        conn.execute("""UPDATE action_batches SET status='ROLLED_BACK',
                     rolled_back_at='2026-12-15T12:00:00.123Z' WHERE batch_id='b'""")
    service.recover()
    restored, review = client.get(BASE + "/history").json()["items"]
    assert restored["status"] == "restored" and restored["message"] == "원래 위치로 되돌렸습니다."
    assert restored["updated_at"] == "2026-12-15T12:00:00.123000Z"
    assert restored["proposed_at"] is None and restored["decided_at"] is None
    assert review["status"] == "review" and review["updated_at"] == "2026-12-14T00:00:00.000000Z"
    assert not files.runs


@pytest.mark.parametrize(
    "mode",
    ["ask", pytest.param("auto", marks=pytest.mark.skip(reason="Automatic download organization tests are paused"))],
)
def test_due_only_on_scheduled_tick_no_backfill_and_stop(setup, mode):
    client, service, files, clock = setup
    (item,) = client.post(BASE + "/check").json()["items"]
    url = f"{BASE}/items/{item['id']}"
    assert client.post(url + "/decide", json={"decision": "accept"}).is_success
    rule = client.post(url + "/repeat", json={"days": 1, "mode": mode}).json()
    files.current = files.current.model_copy(update={"proof": digest(2)})

    async def tick():
        await service.check(scheduled=True)

    client.portal.call(tick)
    assert client.get(BASE).json()["items"] == []
    clock.advance(timedelta(days=9))
    assert client.post(BASE + "/check").json()["items"] == []
    assert len(files.runs) == 1
    client.portal.call(tick)
    client.portal.call(tick)
    board = client.get(BASE).json()
    assert board["rules"][0]["next_due"].startswith("2026-12-24")
    if mode == "auto":
        assert files.runs == [(item["id"], None), (files.current.id, rule["id"])]
        assert board["recent"][0]["automatic"] and not board["items"]
        assert client.get(BASE + "/history").json()["items"][0]["decided_at"] is None
    else:
        assert len(files.runs) == 1
        assert board["items"][0]["id"] == files.current.id
        service = MacCare(service.state)
        client.app.state.care = service
        service.providers = {"files": files}
        service.recover()
        clock.advance(timedelta(minutes=1))
        assert client.post(BASE + "/check").json()["items"] == board["items"]
        # A new file in the same group replaces the stale offer, not the user's chance to decide.
        files.current = files.current.model_copy(update={"proof": digest(20)})
        assert client.post(BASE + "/check").json()["items"][0]["id"] == files.current.id
        clock.advance(timedelta(minutes=1))
        skip = f"{BASE}/items/{files.current.id}/decide"
        assert client.post(skip, json={"decision": "skip"}).json()["status"] == "skipped"
        skipped = client.get(BASE + "/history").json()["items"][0]
        assert skipped["rule_id"] == rule["id"]
        assert skipped["proposed_at"] < skipped["decided_at"] == skipped["updated_at"]
        clock.advance(timedelta(days=1))
        client.portal.call(tick)
        assert not client.get(BASE).json()["items"]
    assert client.delete(f"{BASE}/rules/{rule['id']}").status_code == 204
    clock.advance(timedelta(days=1))
    files.current = files.current.model_copy(update={"proof": digest(3)})
    client.portal.call(tick)
    assert not client.get(BASE).json()["rules"]
    assert client.get(BASE).json()["items"][0]["id"] == files.current.id
    assert len(files.runs) == (2 if mode == "auto" else 1)


def test_stale_request_does_not_move_replacement_or_create_a_rule(setup):
    client, _, files, _ = setup
    (item,) = client.post(BASE + "/check").json()["items"]
    url = f"{BASE}/items/{item['id']}"
    files.current = files.current.model_copy(update={"proof": digest(2)})
    assert client.post(url + "/decide", json={"decision": "accept"}).status_code == 409
    assert client.get(url).json()["status"] == "review"
    assert client.post(url + "/repeat", json={"days": 1, "mode": "auto"}).status_code == 409
    assert not files.runs


def test_legacy_project_boilerplate_sanitized_on_read_without_migration(setup):
    client, service, _, _ = setup
    legacy = Proposal(
        kind="project",
        label="demo-app 빌드 캐시",
        title="demo-app의 빌드 캐시를 임시 보관할까요?",
        reason="다시 만들 수 있는 폴더 2개가 600.0 MiB를 차지합니다. 원래 위치로 되돌릴 수 있습니다.",
        explanation="다음 빌드가 오래 걸릴 수 있습니다. 안전하게 복원할 수 있는 작업입니다.",
        details=["demo-app/node_modules · 300.0 MiB"],
        action="임시 보관",
        scope_label="demo-app의 같은 빌드 캐시만 다시 확인합니다.",
        scope=digest("project", "legacy"),
        proof=digest("legacy-proof"),
        count=2,
        insight_id="ins-legacy",
    )
    with service.db.write_transaction() as conn:
        conn.execute(
            """INSERT INTO mac_care_items(id,kind,scope,payload_json,status,updated_at)
            VALUES (?,?,?,?,'done','2026-12-14T00:00:00.000000Z')""",
            (legacy.id, legacy.kind, legacy.scope, legacy.model_dump_json()),
        )
    loaded = client.get(f"{BASE}/items/{legacy.id}").json()
    assert loaded["action"] == "응, 비워 줘"
    assert loaded["title"] == "demo-app의 빌드 캐시를 비울까요?"
    assert loaded["project_name"] == "demo-app"
    assert loaded["reason"] == "빌드 캐시 2개가 600.0 MiB를 차지합니다."
    assert loaded["explanation"] is None
    for forbidden in (
        "임시 보관",
        "다시 만들 수 있는 폴더",
        "원래 위치로 되돌릴 수 있습니다",
        "다음 빌드가 오래 걸릴 수 있습니다",
        "안전하게 복원할 수 있는 작업입니다",
    ):
        assert forbidden not in str(loaded)


def test_reading_and_thread_scope_verification_and_double_click_idempotency(setup):
    from dahri_core.api.device_readings import DeviceReading

    client, service, files, _ = setup
    (item,) = client.post(BASE + "/check").json()["items"]
    url = f"{BASE}/items/{item['id']}"

    reading = DeviceReading(
        id="reading-1",
        metric="storage",
        measured_at=datetime(2026, 12, 14, tzinfo=UTC),
        next_step="detail",
        proposal_id=item["id"],
        thread="chat:thread-a",
        summary="디스크 여유 공간은 50.0GB입니다.",
        reason="테스트",
    )
    service.state.device_readings[reading.id] = reading

    # Mismatched reading_id / thread_id / item_id must return 409 without executing.
    assert client.get(url, params={"thread_id": "chat:thread-a", "reading_id": "forged"}).status_code == 409
    assert client.get(url, params={"thread_id": "chat:thread-b", "reading_id": "reading-1"}).status_code == 409
    assert (
        client.post(
            url + "/decide",
            json={"decision": "accept", "thread_id": "chat:thread-b", "reading_id": "reading-1"},
        ).status_code
        == 409
    )
    assert not files.runs

    # Matching scope succeeds and binds thread_care_items.
    detail = client.get(url, params={"thread_id": "chat:thread-a", "reading_id": "reading-1"})
    assert detail.status_code == 200
    assert service.state.thread_care_item_id("chat:thread-a") == item["id"]

    # Approve once -> done; double-click second POST -> 409, provider called only once.
    first = client.post(
        url + "/decide",
        json={"decision": "accept", "thread_id": "chat:thread-a", "reading_id": "reading-1"},
    )
    assert first.status_code == 200 and first.json()["status"] == "done"
    second = client.post(
        url + "/decide",
        json={"decision": "accept", "thread_id": "chat:thread-a", "reading_id": "reading-1"},
    )
    assert second.status_code == 409
    assert files.runs == [(item["id"], None)]


@pytest.mark.parametrize("kind", ["downloads", "screenshots"])
def test_retired_proposals_and_rules_cannot_resume_but_history_survives(setup, kind):
    client, service, files, _ = setup
    legacy = files.current.model_copy(update={"kind": kind, "scope": digest(kind)})
    previous = legacy.model_copy(update={"proof": digest("previous")})
    due = "2026-12-01T00:00:00.000000Z"
    with service.db.write_transaction() as conn:
        for proposal, status in [(legacy, "pending"), (previous, "done")]:
            conn.execute(
                """INSERT INTO mac_care_items(id,kind,scope,payload_json,status,updated_at)
                   VALUES (?,?,?,?,?,?)""",
                (proposal.id, kind, proposal.scope, proposal.model_dump_json(), status, due),
            )
        conn.execute(
            """INSERT INTO mac_care_rules(id,source_id,scope,days,mode,next_due)
               VALUES ('old',?,?,1,'auto',?)""",
            (previous.id, previous.scope, due),
        )
    # A shared file provider must not be able to reintroduce a retired kind.
    files.current = legacy

    async def tick():
        await service.check(scheduled=True)

    client.portal.call(tick)
    board = client.get(BASE).json()
    assert not board["items"] and not board["rules"] and not files.runs
    assert board["recent"][0]["id"] == previous.id
    assert client.get(f"{BASE}/items/{legacy.id}").status_code == 409
    assert client.post(f"{BASE}/items/{legacy.id}/decide", json={"decision": "accept"}).status_code == 409
    assert client.post(f"{BASE}/items/{previous.id}/repeat", json={"days": 7, "mode": "ask"}).status_code == 409
    with service.db.read_connection() as conn:
        assert conn.execute("SELECT next_due FROM mac_care_rules WHERE id='old'").fetchone()[0] == due
        assert conn.execute("SELECT status FROM mac_care_items WHERE id=?", (legacy.id,)).fetchone()[0] == "pending"
