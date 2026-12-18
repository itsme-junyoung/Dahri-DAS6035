"""Highest-seam W1 Screenshot Steward E2E tests: scan -> stage -> approve -> verify -> 1-click Undo."""

from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from typer.testing import CliRunner

from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.orchestrator.loop import W1StewardOrchestrator
from dahri_core.policy.broker import PolicyBroker
from dahri_core.ports.inference import FakeInferenceAdapter

pytestmark = pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")


def _make_text_png(path: Path, text: str) -> str:
    img = Image.new("RGB", (900, 260), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((30, 80), text, fill=(0, 0, 0))
    img.save(path, format="PNG")
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def test_w1_steward_real_macos_e2e_scan_approve_verify_and_undo(tmp_path: Path) -> None:
    """Real Swift 6 MacOSPlatformAdapter E2E: scan -> stage -> approve -> verify -> 1-click Undo."""
    inbox = tmp_path / "inbox"
    sorted_root = tmp_path / "sorted"
    courses_dir = sorted_root / "Courses"
    inbox.mkdir(parents=True)
    courses_dir.mkdir(parents=True)

    cfg = DahriConfig.from_data_dir(tmp_path / "dahri-home").model_copy(
        update={
            "w1_managed_roots": [inbox],
            "canonical_destinations": {
                "courses": courses_dir,
                "dev_errors": sorted_root / "Dev-Errors",
                "receipts_admin": sorted_root / "Receipts-Admin",
                "papers_ref": sorted_root / "Papers-Ref",
                "design_ui": sorted_root / "Design-UI",
                "projects": sorted_root / "Projects",
                "archive": sorted_root / "Archive",
            },
        }
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()

    sample_png = inbox / "das6035_lecture_slide.png"
    original_sha = _make_text_png(
        sample_png,
        "DAS6035 AI Agent Final Project Lecture Week 10 Evaluation",
    )

    platform = MacOSPlatformAdapter(config=cfg)
    try:
        inference = FakeInferenceAdapter()
        policy = PolicyBroker(platform=platform, config=cfg)
        ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)
        orch = W1StewardOrchestrator(
            config=cfg,
            db=db,
            platform=platform,
            inference=inference,
            policy=policy,
            ledger=ledger,
            double_stat_ms=0,
        )

        # 1. Scan & Stage
        staged = await orch.scan_and_stage([sample_png])
        assert staged.status in ("AWAITING_APPROVAL", "AUTO_READY")
        assert len(staged.plan.actions) == 1
        assert staged.plan.actions[0].destination_root_id == "courses"

        # 2. Inbox lists staged batch
        inbox_items = orch.list_inbox()
        assert any(item.batch_id == staged.batch_id for item in inbox_items)

        # 3. Approve & Commit
        commit_res = orch.approve_and_commit(staged.batch_id)
        assert commit_res.status == "VERIFIED"
        assert len(commit_res.entries) == 1
        post_path = Path(commit_res.entries[0].post_path or "")
        assert post_path.is_file()
        assert not sample_png.exists()
        # Byte-identical preservation after move + Finder tags
        assert hashlib.sha256(post_path.read_bytes()).hexdigest() == original_sha
        post_stat = platform.stat_identity(post_path)
        assert len(post_stat.finder_tags) >= 1

        # 4. 1-Click Undo -> 100% byte-identical restore
        undo_res = orch.undo_batch(staged.batch_id)
        assert undo_res.status == "ROLLED_BACK"
        assert undo_res.restored_count == 1
        assert sample_png.is_file()
        assert not post_path.exists()
        assert hashlib.sha256(sample_png.read_bytes()).hexdigest() == original_sha
        restored_stat = platform.stat_identity(sample_png)
        assert restored_stat.finder_tags == []
    finally:
        platform.close()


async def test_w1_steward_ambiguity_answer_and_replan_flow(tmp_path: Path) -> None:
    """T03 E2E: IMG_9999.png -> AWAITING_ANSWER -> answer_question -> new plan_id -> approve -> Undo."""
    from dahri_core.ports.platform import InMemoryFakePlatformAdapter

    inbox = tmp_path / "inbox"
    courses = tmp_path / "sorted" / "Courses"
    inbox.mkdir(parents=True)
    courses.mkdir(parents=True)

    cfg = DahriConfig.from_data_dir(tmp_path / "dahri-home").model_copy(
        update={
            "w1_managed_roots": [inbox],
            "canonical_destinations": {
                **DahriConfig.from_data_dir(tmp_path / "dahri-home").canonical_destinations,
                "courses": courses,
            },
        }
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()

    platform = InMemoryFakePlatformAdapter()
    ambig = inbox / "IMG_9999.png"
    platform.seed_file(ambig, content=b"opaque-bytes", ocr_text="")

    inference = FakeInferenceAdapter(canned_description="")
    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)
    orch = W1StewardOrchestrator(
        config=cfg,
        db=db,
        platform=platform,
        inference=inference,
        policy=policy,
        ledger=ledger,
        resize_fn=lambda _p: b"jpg",
        double_stat_ms=0,
    )

    first = await orch.scan_and_stage([ambig])
    assert first.status == "AWAITING_ANSWER"
    assert first.plan.ambiguity_question is not None

    resolved = await orch.answer_question(
        plan_id=first.plan.plan_id,
        question_id=first.plan.ambiguity_question.question_id,
        selected_option=first.plan.ambiguity_question.options[0],
    )
    assert resolved.plan.plan_id != first.plan.plan_id
    assert ledger.get_batch_status(first.batch_id) == "REJECTED"
    assert resolved.status == "AWAITING_APPROVAL"
    assert len(resolved.plan.actions) == 1

    commit_res = orch.approve_and_commit(resolved.batch_id)
    assert commit_res.status == "VERIFIED"

    undo_res = orch.undo_batch(resolved.batch_id)
    assert undo_res.status == "ROLLED_BACK"
    assert undo_res.restored_count == 1


def test_cli_scan_inbox_approve_undo_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auto-discovered CLI commands `dahri scan`, `dahri inbox`, `dahri approve`, `dahri undo`."""
    import dahri_core.cli.main as cli_main
    from dahri_core.config import write_default_config

    inbox = tmp_path / "inbox"
    sorted_root = tmp_path / "sorted"
    courses_dir = sorted_root / "Courses"
    inbox.mkdir(parents=True)
    courses_dir.mkdir(parents=True)

    data_dir = tmp_path / "dahri-cli"
    cfg = DahriConfig.from_data_dir(data_dir).model_copy(
        update={
            "w1_managed_roots": [inbox],
            "canonical_destinations": {
                "courses": courses_dir,
                "dev_errors": sorted_root / "Dev-Errors",
                "receipts_admin": sorted_root / "Receipts-Admin",
                "papers_ref": sorted_root / "Papers-Ref",
                "design_ui": sorted_root / "Design-UI",
                "projects": sorted_root / "Projects",
                "archive": sorted_root / "Archive",
            },
        }
    )
    write_default_config(cfg, overwrite=True)
    db = Database(cfg.db_path)
    db.apply_migrations()

    png_path = inbox / "das6035_cli_test.png"
    orig_sha = _make_text_png(
        png_path,
        "DAS6035 Yonsei AI Agent CLI End To End Test Slide",
    )

    monkeypatch.setenv("DAHRI_DATA_DIR", str(data_dir))
    monkeypatch.setenv("DAHRI_CLI_FAKE_INFERENCE", "1")
    importlib.reload(cli_main)

    runner = CliRunner()

    scan_res = runner.invoke(cli_main.app, ["scan", str(inbox), "--json"])
    assert scan_res.exit_code == 0, scan_res.output
    scan_data = json.loads(scan_res.stdout)
    batch_id = scan_data["batch_id"]
    assert batch_id

    inbox_res = runner.invoke(cli_main.app, ["inbox", "--json"])
    assert inbox_res.exit_code == 0, inbox_res.output
    inbox_data = json.loads(inbox_res.stdout)
    assert any(item["batch_id"] == batch_id for item in inbox_data)

    approve_res = runner.invoke(cli_main.app, ["approve", batch_id, "--json"])
    assert approve_res.exit_code == 0, approve_res.output
    approve_data = json.loads(approve_res.stdout)
    assert approve_data["status"] == "VERIFIED"
    moved_path = Path(approve_data["entries"][0]["post_path"])
    assert moved_path.is_file()
    assert hashlib.sha256(moved_path.read_bytes()).hexdigest() == orig_sha

    undo_res = runner.invoke(cli_main.app, ["undo", batch_id, "--json"])
    assert undo_res.exit_code == 0, undo_res.output
    undo_data = json.loads(undo_res.stdout)
    assert undo_data["status"] == "ROLLED_BACK"
    assert png_path.is_file()
    assert hashlib.sha256(png_path.read_bytes()).hexdigest() == orig_sha


@pytest.mark.usefixtures("enable_screenshots")
def test_w1_api_3tier_modes_replan_inline_rename_edit_pii_guard_and_inbox_meta(
    tmp_path: Path,
) -> None:
    """API E2E: scan(organization_mode + .md/.txt/.csv), inbox burst/TTL/subtype, replan mode switch, inline rename edit, PII guard, ledger title."""
    from fastapi.testclient import TestClient

    from dahri_core.api.app import create_app
    from dahri_core.orchestrator.naming import SYMBOLIC_RENAME_TEMPLATE
    from dahri_core.ports.platform import InMemoryFakePlatformAdapter

    inbox = tmp_path / "inbox"
    sorted_root = tmp_path / "sorted"
    courses_dir = sorted_root / "Courses"
    dev_errors_dir = sorted_root / "Dev-Errors"
    inbox.mkdir(parents=True)
    courses_dir.mkdir(parents=True)
    dev_errors_dir.mkdir(parents=True)

    cfg = DahriConfig(
        data_dir=tmp_path / "dahri-api",
        w1_managed_roots=[inbox],
        canonical_destinations={
            "courses": courses_dir,
            "dev_errors": dev_errors_dir,
            "receipts_admin": sorted_root / "Receipts-Admin",
            "papers_ref": sorted_root / "Papers-Ref",
            "design_ui": sorted_root / "Design-UI",
            "projects": sorted_root / "Projects",
            "archive": sorted_root / "Archive",
        },
        organization_mode="move_and_rename",
    )
    cfg.ensure_data_dirs()

    platform = InMemoryFakePlatformAdapter()
    t0 = 1_765_000_000 * 1_000_000_000
    shot_a = inbox / "스크린샷 2026-12-08 오후 1.22.10.png"
    shot_b = inbox / "스크린샷 2026-12-08 오후 1.22.35.png"
    note_md = inbox / "meeting_notes.md"
    pii_txt = inbox / "phone_memo.txt"

    # Also create real files so _collect_scan_paths sees them in inbox
    for p in (shot_a, shot_b, note_md, pii_txt):
        p.write_bytes(b"placeholder")

    platform.seed_file(
        shot_a,
        content=b"png-a",
        mtime_ns=t0,
        ocr_text="DAS6035 AI Agent Week 12 Evaluation",
    )
    platform.seed_file(
        shot_b,
        content=b"png-b",
        mtime_ns=t0 + 25 * 1_000_000_000,
        ocr_text="Traceback (most recent call last):\nRuntimeError: CUDA out of memory",
    )
    platform.seed_file(
        note_md,
        content=b"# DAS6035 Seminar Notes\nSummary of multi-agent planning",
        mtime_ns=t0 + 500 * 1_000_000_000,
    )
    platform.seed_file(
        pii_txt,
        content="연락처 010-1234-5678 인증번호 482910".encode(),
        mtime_ns=t0 + 600 * 1_000_000_000,
    )

    token = "test-w1-modes-token"
    app = create_app(
        config=cfg,
        platform=platform,
        inference=FakeInferenceAdapter(),
        session_token=token,
    )
    state = app.state.dahri
    state.orchestrator.cascade._double_stat_ms = 0
    state.orchestrator.cascade._resize_fn = lambda _p: b"jpg"
    headers = {
        "Authorization": f"Bearer {token}",
        "Origin": "http://127.0.0.1:47821",
        "X-Dahri-CSRF": "1",
    }

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        # 1. POST /api/v1/scan with organization_mode="rename_in_place" picks up screenshots + .md + .txt
        r_scan = client.post(
            "/api/v1/scan",
            headers=headers,
            json={"organization_mode": "rename_in_place"},
        )
        assert r_scan.status_code == 202, r_scan.text
        scan_body = r_scan.json()
        assert scan_body["queued_count"] == 4
        assert scan_body["pending_count"] == 0
        repeat = client.post(
            "/api/v1/scan", headers=headers, json={"organization_mode": "rename_in_place"}
        ).json()
        assert repeat["pending_count"] == 4
        assert repeat["queued_count"] == 0
        assert repeat["batch_id"] is None
        plan_id = scan_body["plan_id"]

        # Force shot_b's TTL into the past to verify ttl_expired=True surfacing in GET /api/v1/inbox
        with state.db.write_transaction() as conn:
            conn.execute(
                "UPDATE files SET ttl_expires_at = '2020-01-01T00:00:00.000000Z' WHERE current_path = ?",
                (str(shot_b),),
            )

        # 2. GET /api/v1/inbox surfaces burst_group, screenshot_subtype, ttl_expired, resolved_organization_mode
        r_inbox = client.get("/api/v1/inbox", headers=headers)
        assert r_inbox.status_code == 200
        inbox_items = r_inbox.json()
        assert len(inbox_items) == 1
        card = inbox_items[0]
        assert card["resolved_organization_mode"] == "rename_in_place"

        previews = card["file_previews"]
        by_name = {meta["basename_nfc"]: meta for meta in previews.values()}
        assert by_name[shot_a.name]["screenshot_subtype"] == "courses"
        assert by_name[shot_b.name]["screenshot_subtype"] == "dev_errors"
        assert by_name[shot_b.name]["ttl_expired"] is True
        assert by_name[shot_b.name]["ttl_expires_at"] == "2020-01-01T00:00:00.000000Z"
        assert by_name[shot_a.name]["burst_group_id"] is not None
        assert by_name[shot_a.name]["burst_group_id"] == by_name[shot_b.name]["burst_group_id"]
        assert by_name[shot_a.name]["burst_group_size"] == 2
        assert by_name[pii_txt.name]["contains_pii"] is True

        # 3. Per-card replan mode switch: rename_in_place -> move_and_rename -> tag_in_place
        r_replan_move = client.post(
            f"/api/v1/inbox/{plan_id}/replan",
            headers=headers,
            json={"organization_mode": "move_and_rename"},
        )
        assert r_replan_move.status_code == 200, r_replan_move.text
        move_plan = r_replan_move.json()["plan"]
        move_by_src = {a["source_path"]: a for a in move_plan["actions"]}
        assert move_by_src[str(shot_a)]["op"] == "tag_and_move_rename"
        assert move_by_src[str(shot_a)]["destination_root_id"] == "courses"
        # PII file MUST stay write_tags even under move_and_rename!
        assert move_by_src[str(pii_txt)]["op"] == "write_tags"
        assert move_by_src[str(pii_txt)]["destination_root_id"] is None

        # 4. Inline edit: keep_in_current_folder / destination_root_id=None + new_basename -> op="rename" + symbolic memory
        shot_a_act = move_by_src[str(shot_a)]
        pii_act = move_by_src[str(pii_txt)]
        r_edit = client.post(
            f"/api/v1/inbox/{move_plan['plan_id']}/decide",
            headers=headers,
            json={
                "decision": "edit",
                "scope_override": "folder_project",
                "edits": [
                    {
                        "action_id": shot_a_act["action_id"],
                        "destination_root_id": None,
                        "keep_in_current_folder": True,
                        "new_basename": "2026-12-08_DAS6035_커스텀요약.png",
                        "finder_tags": ["DAS6035"],
                    },
                    {
                        "action_id": pii_act["action_id"],
                        "destination_root_id": "courses",
                        "new_basename": "should_never_rename_pii.txt",
                        "finder_tags": ["개인정보확인", "보관"],
                    },
                ],
            },
        )
        assert r_edit.status_code == 200, r_edit.text
        edited_body = r_edit.json()
        edited_by_src = {a["source_path"]: a for a in edited_body["plan"]["actions"]}

        # shot_a transitioned to same-folder rename
        assert edited_by_src[str(shot_a)]["op"] == "rename"
        assert edited_by_src[str(shot_a)]["destination_root_id"] is None
        assert edited_by_src[str(shot_a)]["relative_subpath"] is None
        assert edited_by_src[str(shot_a)]["new_basename"] == "2026-12-08_DAS6035_커스텀요약.png"

        # pii_txt edit was forced back to write_tags and PolicyBroker flagged NO_PII_RISK at L2
        assert edited_by_src[str(pii_txt)]["op"] == "write_tags"
        assert edited_by_src[str(pii_txt)]["destination_root_id"] is None
        assert edited_by_src[str(pii_txt)]["new_basename"] is None
        assert edited_body["verdict"]["effective_autonomy_tier"] == "L2"
        assert edited_body["verdict"]["decision"] == "REQUIRE_APPROVAL"
        pii_check = next(
            pc for pc in edited_body["verdict"]["prechecks"] if pc["check_id"] == "NO_PII_RISK"
        )
        assert pii_check["passed"] is False

        # Memory recorded symbolic rename_template (never raw literal filename)
        mems = state.memory_port.list_active_memories()
        rename_mems = [m for m in mems if m.correction.rename_template is not None]
        assert len(rename_mems) == 1
        assert rename_mems[0].correction.rename_template == SYMBOLIC_RENAME_TEMPLATE

        # 5. Replan single shot_a to rename_in_place, approve & commit, verify ledger summary_title == "이름 다듬기"
        r_single = client.post(
            "/api/v1/scan",
            headers=headers,
            json={"paths": [str(shot_a)], "organization_mode": "rename_in_place"},
        )
        assert r_single.status_code == 202, r_single.text
        single_plan_id = r_single.json()["plan_id"]
        single_batch_id = r_single.json()["batch_id"]

        items = client.get("/api/v1/inbox", headers=headers).json()
        single_item = next(item for item in items if item["plan_id"] == single_plan_id)
        r_approve = client.post(
            f"/api/v1/inbox/{single_plan_id}/decide",
            headers=headers,
            json={"decision": "approve", "reviewed_path_hash": single_item["path_hash"]},
        )
        assert r_approve.status_code == 200, r_approve.text
        assert r_approve.json()["status"] == "VERIFIED"

        r_ledger = client.get("/api/v1/ledger?scope=executed", headers=headers)
        assert r_ledger.status_code == 200
        led_match = next(b for b in r_ledger.json() if b["batch_id"] == single_batch_id)
        assert "이름 다듬기" in led_match["summary_title"]
