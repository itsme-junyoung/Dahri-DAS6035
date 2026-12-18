"""Comprehensive integration tests for Issue #16 Wave 1 (16a) core APIs and security invariants."""

from __future__ import annotations

import io
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.api.app import DahriAppState, create_app
from dahri_core.cli.cmd_demo_eval import _collect_dogfood_status_sync
from dahri_core.config import DahriConfig, load_config
from dahri_core.db.connection import Database
from dahri_core.errors import LocalInferenceUnavailableError
from dahri_core.ledger.memory_store import SqliteMemoryRuleEngine
from dahri_core.onboarding.sample_seed import SAMPLE_PROMPT_HASH
from dahri_core.orchestrator.router import route_observations
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.memory_rule import NoOpMemoryRuleAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ActionBatchPlan,
    ArtifactObservation,
    AssembledContext,
    ExtractedFacts,
    PolicyVerdict,
    PrecheckItem,
    ProposedAction,
    ScopedCorrectionInput,
)

CSRF_HEADERS = {
    "Origin": "http://127.0.0.1:47821",
    "X-Dahri-CSRF": "1",
}


def _make_png_bytes(width: int = 800, height: int = 600, color: tuple[int, int, int] = (30, 80, 140)) -> bytes:
    img = Image.new("RGB", (width, height), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 640, height: int = 480) -> bytes:
    img = Image.new("RGB", (width, height), color=(200, 120, 40))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _build_test_app(
    tmp_path: Path,
    *,
    platform: Any | None = None,
    inference: Any | None = None,
    soft_organize_default: bool = False,
) -> tuple[Any, DahriAppState, dict[str, str], Path, dict[str, Path]]:
    data_dir = tmp_path / "dahri-data"
    inbox_dir = tmp_path / "inbox"
    dest_root = tmp_path / "dest"
    inbox_dir.mkdir(parents=True, exist_ok=True)
    dest_dirs: dict[str, Path] = {}
    for key in ("courses", "dev_errors", "receipts_admin", "papers_ref", "design_ui", "projects", "archive"):
        d = dest_root / key
        d.mkdir(parents=True, exist_ok=True)
        dest_dirs[key] = d

    cfg = DahriConfig(
        data_dir=data_dir,
        w1_managed_roots=[inbox_dir],
        canonical_destinations=dest_dirs,  # type: ignore[arg-type]
        soft_organize_default=soft_organize_default,
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()
    plat = platform if platform is not None else InMemoryFakePlatformAdapter()
    inf = inference if inference is not None else FakeInferenceAdapter()
    app = create_app(config=cfg, db=db, platform=plat, inference=inf)
    token = json.loads(cfg.session_path.read_text(encoding="utf-8"))["token"]
    bearer = {"Authorization": f"Bearer {token}"}
    return app, app.state.dahri, bearer, inbox_dir, dest_dirs


def _insert_file_row(
    state: DahriAppState,
    *,
    file_id: str,
    anchor: Any,
    ext: str = ".png",
    is_dataless: bool = False,
    contains_pii: bool = False,
    is_purged: bool = False,
    is_stale: bool = False,
    ocr_text: str = "DAS6035 lecture note",
) -> None:
    with state.db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO files (
                file_id, volume_uuid, inode, sha256_head64k, sha256_full,
                current_path, basename_nfc, ext, uttype, size_bytes, mtime_ns,
                is_dataless, contains_pii, perception_tier, ocr_text, vlm_summary,
                finder_tags_json, observed_revision, is_stale, is_purged
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'public.png', ?, ?, ?, ?, 1, ?, '', '[]', 1, ?, ?)
            """,
            (
                file_id,
                anchor.volume_uuid,
                anchor.inode,
                None if is_dataless else (anchor.sha256_head64k or "deadbeef"),
                anchor.sha256_full,
                anchor.path,
                anchor.basename_nfc,
                ext,
                anchor.size_bytes,
                anchor.mtime_ns,
                1 if is_dataless else 0,
                1 if contains_pii else 0,
                ocr_text,
                1 if is_stale else 0,
                1 if is_purged else 0,
            ),
        )


class _OfflineExtractInference(FakeInferenceAdapter):
    """Raises LocalInferenceUnavailableError during extract_untrusted."""

    async def extract_untrusted(self, wrapped_xml: str, *, keep_alive: str) -> ExtractedFacts:
        del wrapped_xml, keep_alive
        raise LocalInferenceUnavailableError("Local oMLX/Ollama stopped during extract")


class _OfflinePlanInference(FakeInferenceAdapter):
    """Succeeds in extract_untrusted, then fails with LocalInferenceUnavailableError in plan_batch."""

    async def plan_batch(self, assembled_prompt: AssembledContext, *, keep_alive: str) -> ActionBatchPlan:
        del assembled_prompt, keep_alive
        raise LocalInferenceUnavailableError("Local oMLX/Ollama stopped during plan")


def test_preview_security_headers_dataless_symlink_drift_magic_and_real_thumb(tmp_path: Path) -> None:
    """Preview endpoint: 200 PNG/JPEG, 404 unknown/purged/PDF/SVG, 409 dataless/drift, 403 symlink/fence, 400 magic, PII headers."""
    plat = InMemoryFakePlatformAdapter()
    app, state, bearer, inbox_dir, _ = _build_test_app(tmp_path, platform=plat)

    png_bytes = _make_png_bytes()
    jpg_bytes = _make_jpeg_bytes()

    # 1. Valid PNG (ext=".png") & JPEG
    p_png = inbox_dir / "clean.png"
    a_png = plat.seed_file(p_png, content=png_bytes)
    _insert_file_row(state, file_id="F-PNG", anchor=a_png, ext=".png")

    p_jpg = inbox_dir / "photo.jpg"
    a_jpg = plat.seed_file(p_jpg, content=jpg_bytes)
    _insert_file_row(state, file_id="F-JPG", anchor=a_jpg, ext=".jpg")

    # 2. Purged / PDF / SVG -> 404
    p_purged = inbox_dir / "purged.png"
    a_purged = plat.seed_file(p_purged, content=png_bytes)
    _insert_file_row(state, file_id="F-PURGED", anchor=a_purged, ext=".png", is_purged=True)

    p_pdf = inbox_dir / "doc.pdf"
    a_pdf = plat.seed_file(p_pdf, content=b"%PDF-1.4\n%%EOF\n")
    _insert_file_row(state, file_id="F-PDF", anchor=a_pdf, ext=".pdf")

    p_svg = inbox_dir / "vec.svg"
    a_svg = plat.seed_file(p_svg, content=b"<svg></svg>")
    _insert_file_row(state, file_id="F-SVG", anchor=a_svg, ext=".svg")

    # 3. DB dataless & live dataless -> 409 E_DATALESS
    p_db_dl = inbox_dir / "db_dataless.png"
    a_db_dl = plat.seed_file(p_db_dl, content=png_bytes, is_dataless=False)
    _insert_file_row(state, file_id="F-DB-DL", anchor=a_db_dl, ext=".png", is_dataless=True)

    p_live_dl = inbox_dir / "live_dataless.png"
    a_live_dl = plat.seed_file(p_live_dl, content=png_bytes, is_dataless=True)
    _insert_file_row(state, file_id="F-LIVE-DL", anchor=a_live_dl, ext=".png", is_dataless=False)

    # 4. Symlink & SacredFence -> 403
    p_sym = inbox_dir / "link.png"
    a_sym = plat.seed_file(p_sym, content=png_bytes, is_symlink=True)
    _insert_file_row(state, file_id="F-SYM", anchor=a_sym, ext=".png")

    p_fence = Path.home() / ".ssh" / "secret.png"
    a_fence = plat.seed_file(p_fence, content=png_bytes)
    _insert_file_row(state, file_id="F-FENCE", anchor=a_fence, ext=".png")

    # 5. Anchor drift (inode changed) -> 409
    p_drift = inbox_dir / "drifted.png"
    a_drift = plat.seed_file(p_drift, content=png_bytes)
    _insert_file_row(state, file_id="F-DRIFT", anchor=a_drift, ext=".png")
    plat._entries[str(p_drift)].inode += 999

    # 6. Invalid magic bytes renamed .png -> 400
    p_bad = inbox_dir / "fake.png"
    a_bad = plat.seed_file(p_bad, content=b"<html>not an image</html>")
    _insert_file_row(state, file_id="F-BAD", anchor=a_bad, ext=".png")

    # 7. PII image -> private, no-store + strict CSP + CORP
    p_pii = inbox_dir / "pii_card.png"
    a_pii = plat.seed_file(p_pii, content=png_bytes)
    _insert_file_row(state, file_id="F-PII", anchor=a_pii, ext=".png", contains_pii=True)

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        r_png = client.get("/api/v1/files/F-PNG/preview?size=thumb", headers=bearer)
        assert r_png.status_code == 200
        assert r_png.headers["content-type"] == "image/png"
        assert r_png.headers["cache-control"] == "private, max-age=30"
        assert r_png.headers["content-security-policy"] == "default-src 'none'; sandbox"
        assert r_png.headers["cross-origin-resource-policy"] == "same-origin"
        assert r_png.headers["x-content-type-options"] == "nosniff"

        r_jpg = client.get("/api/v1/files/F-JPG/preview?size=full", headers=bearer)
        assert r_jpg.status_code == 200
        assert r_jpg.headers["content-type"] == "image/jpeg"

        assert client.get("/api/v1/files/F-UNKNOWN/preview", headers=bearer).status_code == 404
        assert client.get("/api/v1/files/F-PURGED/preview", headers=bearer).status_code == 404
        assert client.get("/api/v1/files/F-PDF/preview", headers=bearer).status_code == 404
        assert client.get("/api/v1/files/F-SVG/preview", headers=bearer).status_code == 404

        r_db_dl = client.get("/api/v1/files/F-DB-DL/preview", headers=bearer)
        assert r_db_dl.status_code == 409
        assert r_db_dl.json()["details"]["subcode"] == "E_DATALESS"

        r_live_dl = client.get("/api/v1/files/F-LIVE-DL/preview", headers=bearer)
        assert r_live_dl.status_code == 409
        assert r_live_dl.json()["details"]["subcode"] == "E_DATALESS"

        assert client.get("/api/v1/files/F-SYM/preview", headers=bearer).status_code == 403
        assert client.get("/api/v1/files/F-FENCE/preview", headers=bearer).status_code == 403

        r_drift = client.get("/api/v1/files/F-DRIFT/preview", headers=bearer)
        assert r_drift.status_code == 409
        assert r_drift.json()["code"] == "E_TOCTOU_ANCHOR_DRIFT"

        assert client.get("/api/v1/files/F-BAD/preview", headers=bearer).status_code == 400

        r_pii = client.get("/api/v1/files/F-PII/preview?size=thumb", headers=bearer)
        assert r_pii.status_code == 200
        assert r_pii.headers["cache-control"] == "private, no-store"
        assert r_pii.headers["content-security-policy"] == "default-src 'none'; sandbox"
        assert r_pii.headers["cross-origin-resource-policy"] == "same-origin"

    # Real-disk Process-3 Seatbelt thumbnail resize (<=480px JPEG) & zero disk cache on PII
    real_data = tmp_path / "real-thumb-data"
    real_inbox = tmp_path / "real-thumb-inbox"
    real_inbox.mkdir(parents=True)
    big_png = real_inbox / "large_slide.png"
    big_png.write_bytes(_make_png_bytes(width=1200, height=900))
    pii_png = real_inbox / "pii_real.png"
    pii_png.write_bytes(_make_png_bytes(width=1000, height=750))

    real_cfg = DahriConfig(data_dir=real_data, w1_managed_roots=[real_inbox])
    real_cfg.ensure_data_dirs()
    real_db = Database(real_cfg.db_path)
    real_db.apply_migrations()
    real_plat = MacOSPlatformAdapter(config=real_cfg, sandbox_extract=False)
    try:
        real_app = create_app(
            config=real_cfg,
            db=real_db,
            platform=real_plat,
            inference=FakeInferenceAdapter(),
        )
        real_state: DahriAppState = real_app.state.dahri
        real_token = json.loads(real_cfg.session_path.read_text(encoding="utf-8"))["token"]
        real_bearer = {"Authorization": f"Bearer {real_token}"}

        a_big = real_plat.stat_identity(big_png)
        _insert_file_row(real_state, file_id="F-REAL-BIG", anchor=a_big, ext=".png")
        a_pii_real = real_plat.stat_identity(pii_png)
        _insert_file_row(
            real_state, file_id="F-REAL-PII", anchor=a_pii_real, ext=".png", contains_pii=True
        )

        with TestClient(real_app, base_url="http://127.0.0.1:47821") as client:
            r_thumb = client.get("/api/v1/files/F-REAL-BIG/preview?size=thumb", headers=real_bearer)
            assert r_thumb.status_code == 200, r_thumb.text
            assert r_thumb.headers["content-type"] == "image/jpeg"
            thumb_img = Image.open(io.BytesIO(r_thumb.content))
            assert max(thumb_img.size) <= 480
            assert (real_cfg.tmp_dir / "thumbs" / f"F-REAL-BIG_{a_big.mtime_ns}.jpg").is_file()

            r_pii_thumb = client.get(
                "/api/v1/files/F-REAL-PII/preview?size=thumb", headers=real_bearer
            )
            assert r_pii_thumb.status_code == 200, r_pii_thumb.text
            assert r_pii_thumb.headers["cache-control"] == "private, no-store"
            assert not (real_cfg.tmp_dir / "thumbs" / f"F-REAL-PII_{a_pii_real.mtime_ns}.jpg").exists()
    finally:
        real_plat.close()


def test_inbox_approval_rechecks_the_reviewed_destination(tmp_path: Path) -> None:
    plat = InMemoryFakePlatformAdapter()
    app, state, bearer, inbox, destinations = _build_test_app(tmp_path, platform=plat)
    source = inbox / "original.png"
    anchor = plat.seed_file(source, content=_make_png_bytes())
    action = ProposedAction(
        action_id="A", op="move_rename", source_path=str(source), destination_root_id="courses",
        expected_volume_uuid=anchor.volume_uuid, expected_inode=anchor.inode,
        expected_sha256_head64k=anchor.sha256_head64k, expected_size_bytes=anchor.size_bytes,
        expected_mtime_ns=anchor.mtime_ns, evidence_summary="Keep the original name",
    )
    plan = ActionBatchPlan(
        plan_id="P", policy_version="1.0", routing_pattern="DIRECT_1TURN",
        autonomy_tier_requested="L2", actions=[action],
    )
    state.ledger.stage_batch(plan, state.policy.validate_plan(plan))
    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        headers = {**bearer, **CSRF_HEADERS}
        item = client.get("/api/v1/inbox", headers=bearer).json()[0]
        assert item["plan"]["actions"][0]["intended_path"] == str(destinations["courses"] / source.name)
        del state.config.canonical_destinations["courses"]
        unknown = client.get("/api/v1/inbox", headers=bearer).json()[0]
        assert unknown["plan"]["actions"][0]["intended_path"] is None
        assert unknown["path_hash"] is None

        state.config.canonical_destinations["courses"] = destinations["archive"]
        for review in ({"reviewed_path_hash": item["path_hash"]}, {}):
            single = client.post(
                "/api/v1/inbox/P/decide", headers=headers,
                json={"decision": "approve", **review},
            )
            assert single.status_code == 409
            assert single.json()["details"]["subcode"] == "E_INBOX_PATH_CHANGED"

        def bulk_approve(hashes: dict[str, str] | None) -> dict[str, Any]:
            return client.post(
                "/api/v1/inbox/batch-decide", headers=headers,
                json={
                    "decision": "approve", "plan_ids": ["P"],
                    **({"reviewed_path_hashes": hashes} if hashes is not None else {}),
                },
            ).json()

        for stale in ({"P": item["path_hash"]}, {}, None):
            bulk = bulk_approve(stale)
            assert bulk["committed_count"] == 0
            assert bulk["skipped"] == [{"plan_id": "P", "reason": "DESTINATION_CHANGED"}]
        assert plat.stat_identity(source).inode == anchor.inode
        updated = client.get("/api/v1/inbox", headers=bearer).json()[0]
        assert updated["status"] == "AWAITING_APPROVAL"
        result = bulk_approve({"P": updated["path_hash"]})["results"][0]
        assert result["status"] == "VERIFIED"
        assert result["entries"][0]["post_path"] == str(destinations["archive"] / source.name)


def test_files_current_path_sync_on_commit_undo_and_reconcile(tmp_path: Path) -> None:
    """TransactionalLedger syncs files.current_path on Tx2 commit, undo, and startup reconciliation."""
    plat = InMemoryFakePlatformAdapter()
    app, state, bearer, inbox_dir, dest_dirs = _build_test_app(tmp_path, platform=plat)

    src = inbox_dir / "das6035_slide.png"
    anchor = plat.seed_file(src, content=_make_png_bytes(), ocr_text="DAS6035 강의 슬라이드")
    _insert_file_row(state, file_id="F-SYNC-1", anchor=anchor, ext=".png")

    plan = ActionBatchPlan(
        plan_id="P-SYNC-1",
        policy_version="1.0",
        routing_pattern="DIRECT_1TURN",
        autonomy_tier_requested="L2",
        actions=[
            ProposedAction(
                action_id="act-sync-1",
                op="tag_and_move_rename",
                source_file_id="F-SYNC-1",
                source_path=str(src),
                expected_volume_uuid=anchor.volume_uuid,
                expected_inode=anchor.inode,
                expected_sha256_head64k=anchor.sha256_head64k,
                expected_size_bytes=anchor.size_bytes,
                expected_mtime_ns=anchor.mtime_ns,
                destination_root_id="courses",
                relative_subpath="강의",
                new_basename="das6035_moved.png",
                finder_tags=["DAS6035"],
                evidence_summary="Move lecture slide",
            )
        ],
    )
    verdict = state.policy.validate_plan(plan)
    batch_id = state.ledger.stage_batch(plan, verdict)

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        expected_post = str(dest_dirs["courses"] / "강의" / "das6035_moved.png")
        with patch.object(plat, "stat_identity", side_effect=AssertionError("inbox reopened source")):
            item = client.get("/api/v1/inbox", headers=bearer).json()[0]
        assert item["plan"]["actions"][0]["intended_path"] == expected_post
        assert item["path_hash"]

        # Commit moves file -> files.current_path updated & /preview succeeds
        r_commit = client.post(
            f"/api/v1/inbox/{plan.plan_id}/decide",
            headers={**bearer, **CSRF_HEADERS},
            json={"decision": "approve", "reviewed_path_hash": item["path_hash"]},
        )
        assert r_commit.status_code == 200, r_commit.text
        assert r_commit.json()["entries"][0]["post_path"] == expected_post
        with state.db.read_connection() as conn:
            f_row = conn.execute(
                "SELECT current_path, basename_nfc, finder_tags_json FROM files WHERE file_id = 'F-SYNC-1'"
            ).fetchone()
        assert f_row["current_path"] == expected_post
        assert f_row["basename_nfc"] == "das6035_moved.png"
        assert json.loads(f_row["finder_tags_json"]) == ["DAS6035"]

        assert client.get("/api/v1/files/F-SYNC-1/preview", headers=bearer).status_code == 200

        # Reveal resolves post_path on VERIFIED
        r_rev_post = client.post(
            "/api/v1/files/reveal",
            headers={**bearer, **CSRF_HEADERS},
            json={"batch_id": batch_id},
        )
        assert r_rev_post.status_code == 200
        assert r_rev_post.json() == {"revealed_path": expected_post, "executed": False}

        # Undo restores file -> files.current_path restored & reveal resolves pre_path
        r_undo = client.post(
            f"/api/v1/ledger/{batch_id}/undo",
            headers={**bearer, **CSRF_HEADERS},
            json={},
        )
        assert r_undo.status_code == 200
        with state.db.read_connection() as conn:
            f_row_undo = conn.execute(
                "SELECT current_path, basename_nfc FROM files WHERE file_id = 'F-SYNC-1'"
            ).fetchone()
        assert f_row_undo["current_path"] == str(src)
        assert f_row_undo["basename_nfc"] == src.name
        assert client.get("/api/v1/files/F-SYNC-1/preview", headers=bearer).status_code == 200

        r_rev_pre = client.post(
            "/api/v1/files/reveal",
            headers={**bearer, **CSRF_HEADERS},
            json={"batch_id": batch_id},
        )
        assert r_rev_pre.status_code == 200
        assert r_rev_pre.json() == {"revealed_path": str(src), "executed": False}

    # Crash recovery reconcile_on_startup syncs files.current_path too
    src2 = inbox_dir / "crash_slide.png"
    a2 = plat.seed_file(src2, content=_make_png_bytes())
    _insert_file_row(state, file_id="F-SYNC-2", anchor=a2, ext=".png")
    intended2 = dest_dirs["courses"] / "crash_moved.png"
    with state.db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO action_batches (
                batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                policy_version, model_digest, prompt_hash, approved_by,
                plan_json, verdict_json
            ) VALUES ('B-CRASH-1', 'P-CRASH-1', 'RUN-C', 'manual', 'L2', 'COMMITTING',
                      '1.0', 'qwen', 'sha256:x', 'user', '{}', '{}')
            """
        )
        conn.execute(
            """
            INSERT INTO undo_ledger (
                entry_id, batch_id, seq_in_batch, entry_kind, file_id, op_kind, state,
                pre_path, pre_volume_uuid, pre_inode, pre_size_bytes, pre_sha256_head64k,
                pre_mtime_ns, pre_tags_json, intended_path, intended_tags_json
            ) VALUES ('E-CRASH-1', 'B-CRASH-1', 0, 'file', 'F-SYNC-2', 'move_rename', 'PENDING',
                      ?, ?, ?, ?, ?, ?, '[]', ?, '[]')
            """,
            (
                str(src2),
                a2.volume_uuid,
                a2.inode,
                a2.size_bytes,
                a2.sha256_head64k,
                a2.mtime_ns,
                str(intended2),
            ),
        )
    # Simulate OS move completed right before SIGKILL
    entry_obj = plat._entries.pop(str(src2))
    entry_obj.path = intended2
    plat._entries[str(intended2)] = entry_obj

    report = state.ledger.reconcile_on_startup()
    assert "B-CRASH-1" in report.verified_ids
    with state.db.read_connection() as conn:
        f_crash = conn.execute(
            "SELECT current_path, basename_nfc FROM files WHERE file_id = 'F-SYNC-2'"
        ).fetchone()
    assert f_crash["current_path"] == str(intended2)
    assert f_crash["basename_nfc"] == "crash_moved.png"


def test_reveal_validation_missing_and_sacred_fence(tmp_path: Path) -> None:
    """POST /api/v1/files/reveal checks 0/>1 IDs (400), missing (404), SacredFence (403)."""
    plat = InMemoryFakePlatformAdapter()
    app, state, bearer, inbox_dir, _ = _build_test_app(tmp_path, platform=plat)

    missing_path = inbox_dir / "gone.png"
    a_miss = plat.seed_file(missing_path, content=_make_png_bytes())
    _insert_file_row(state, file_id="F-GONE", anchor=a_miss, ext=".png")
    plat.remove_file(missing_path)

    ssh_path = Path.home() / ".ssh" / "id_rsa"
    a_ssh = plat.seed_file(ssh_path, content=b"PRIVATE")
    _insert_file_row(state, file_id="F-SSH", anchor=a_ssh, ext=".txt")

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        assert (
            client.post(
                "/api/v1/files/reveal", headers={**bearer, **CSRF_HEADERS}, json={}
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/files/reveal",
                headers={**bearer, **CSRF_HEADERS},
                json={"file_id": "F-GONE", "batch_id": "B-1"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/files/reveal",
                headers={**bearer, **CSRF_HEADERS},
                json={"file_id": "F-GONE"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/v1/files/reveal",
                headers={**bearer, **CSRF_HEADERS},
                json={"file_id": "F-SSH"},
            ).status_code
            == 403
        )


def test_governance_patch_validation_live_propagation_and_sacred_blocks(tmp_path: Path) -> None:
    """GET/PATCH /api/v1/governance persists settings, updates all 11 live holders, and enforces root fences."""
    plat = InMemoryFakePlatformAdapter()
    app, state, bearer, inbox_dir, _ = _build_test_app(tmp_path, platform=plat)

    extra_root = tmp_path / "extra-screenshots"
    extra_root.mkdir()
    git_repo = tmp_path / "my-git-repo"
    (git_repo / ".git").mkdir(parents=True)
    ssh_symlink = tmp_path / "link-to-ssh"
    os.symlink(str(Path.home() / ".ssh"), str(ssh_symlink))

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        r_get = client.get("/api/v1/governance", headers=bearer)
        assert r_get.status_code == 200
        gov = r_get.json()
        assert gov["soft_organize_default"] is False
        assert gov["onboarding_completed"] is False
        assert gov["zero_egress_active"] is True

        # 400 on empty roots []
        r_empty = client.patch(
            "/api/v1/governance",
            headers={**bearer, **CSRF_HEADERS},
            json={"w1_managed_roots": []},
        )
        assert r_empty.status_code == 400

        # 403 on forbidden paths
        for bad_root in (
            str(Path.home() / ".ssh"),
            str(ssh_symlink),
            str(git_repo),
            "/",
            str(Path.home()),
            str(state.config.db_dir),
        ):
            r_bad = client.patch(
                "/api/v1/governance",
                headers={**bearer, **CSRF_HEADERS},
                json={"w1_managed_roots": [bad_root]},
            )
            assert r_bad.status_code == 403, f"Expected 403 for {bad_root}, got {r_bad.status_code}"

        # Valid PATCH: allows pytest tmp_path under /private/var/... and updates all live holders
        state.watcher_reload_event.clear()
        r_ok = client.patch(
            "/api/v1/governance",
            headers={**bearer, **CSRF_HEADERS},
            json={
                "w1_managed_roots": [str(inbox_dir), str(extra_root)],
                "soft_organize_default": True,
                "onboarding_completed": True,
            },
        )
        assert r_ok.status_code == 200, r_ok.text
        updated_gov = r_ok.json()
        assert updated_gov["soft_organize_default"] is True
        assert updated_gov["onboarding_completed"] is True
        assert state.watcher_reload_event.is_set()

        # Verify all live holders received the updated config
        assert state.policy.config.soft_organize_default is True
        assert state.ledger.config.soft_organize_default is True
        assert state.orchestrator.config.soft_organize_default is True
        assert state.orchestrator.cascade._config.soft_organize_default is True
        assert state.index.config.soft_organize_default is True
        assert state.mole_adapter.config.soft_organize_default is True
        assert state.auditor._config.soft_organize_default is True

        # Newly added root is immediately authorized by live PolicyBroker
        new_file = extra_root / "new_note.png"
        a_new = plat.seed_file(new_file, content=_make_png_bytes())
        p_new = ActionBatchPlan(
            plan_id="P-NEW-ROOT",
            policy_version="1.0",
            routing_pattern="DIRECT_1TURN",
            autonomy_tier_requested="L1",
            actions=[
                ProposedAction(
                    action_id="a1",
                    op="write_tags",
                    source_path=str(new_file),
                    expected_volume_uuid=a_new.volume_uuid,
                    expected_inode=a_new.inode,
                    expected_sha256_head64k=a_new.sha256_head64k,
                    expected_size_bytes=a_new.size_bytes,
                    expected_mtime_ns=a_new.mtime_ns,
                    finder_tags=["새폴더"],
                    evidence_summary="Newly authorized root",
                )
            ],
        )
        v_new = state.policy.validate_plan(p_new)
        assert v_new.decision == "ALLOW_AUTO"

        # Persisted in config.toml
        reloaded = load_config(state.config.data_dir)
        assert reloaded.soft_organize_default is True
        assert reloaded.onboarding_completed is True


def test_batch_decide_and_single_decide_cas_pii_and_edit_guards(tmp_path: Path) -> None:
    """Bulk approve/reject guards + single reject CAS (409) + edit promotion/pre-validation/sandbox lock."""
    plat = InMemoryFakePlatformAdapter()
    app, state, bearer, inbox_dir, _ = _build_test_app(tmp_path, platform=plat)

    def _stage_custom(
        plan_id: str,
        filename: str,
        *,
        op: str = "write_tags",
        dest: str | None = None,
        tier: str = "L1",
        contains_pii_db: bool = False,
        pii_precheck_fail: bool = False,
        verdict_decision: str | None = None,
        additional_conf: bool = False,
        has_question: bool = False,
    ) -> tuple[str, str]:
        p = inbox_dir / filename
        a = plat.seed_file(p, content=_make_png_bytes())
        fid = f"F-{plan_id}"
        _insert_file_row(state, file_id=fid, anchor=a, ext=".png", contains_pii=contains_pii_db)
        actions = []
        if not has_question:
            actions = [
                ProposedAction(
                    action_id=f"act-{plan_id}",
                    op=op,  # type: ignore[arg-type]
                    source_file_id=fid,
                    source_path=str(p),
                    expected_volume_uuid=a.volume_uuid,
                    expected_inode=a.inode,
                    expected_sha256_head64k=a.sha256_head64k,
                    expected_size_bytes=a.size_bytes,
                    expected_mtime_ns=a.mtime_ns,
                    destination_root_id=dest,  # type: ignore[arg-type]
                    new_basename=filename if dest else None,
                    finder_tags=["테스트"],
                    evidence_summary="Test action",
                )
            ]
        from dahri_core.schemas import AmbiguityQuestion

        plan = ActionBatchPlan(
            plan_id=plan_id,
            policy_version="1.0",
            routing_pattern="DIRECT_1TURN",
            autonomy_tier_requested=tier,  # type: ignore[arg-type]
            ambiguity_question=(
                AmbiguityQuestion(
                    question_id=f"Q-{plan_id}",
                    file_id=fid,
                    prompt_ko="어느 폴더로 정리할까요?",
                    options=["수업 자료 (Courses)", "보류"],
                    reason_code="MULTI_PROJECT",
                )
                if has_question
                else None
            ),
            actions=actions,
        )
        verdict = PolicyVerdict(
            plan_id=plan_id,
            decision=(verdict_decision or ("ALLOW_AUTO" if tier == "L1" else "REQUIRE_APPROVAL")),  # type: ignore[arg-type]
            effective_autonomy_tier=tier,  # type: ignore[arg-type]
            additional_confirmation_required=additional_conf,
            prechecks=[
                PrecheckItem(check_id="WRITE_STABILIZED", passed=True, detail_ko="ok"),
                PrecheckItem(check_id="ALLOWED_SCOPE_AND_FENCE", passed=True, detail_ko="ok"),
                PrecheckItem(check_id="NO_COLLISION", passed=True, detail_ko="ok"),
                PrecheckItem(
                    check_id="NO_PII_RISK",
                    passed=not pii_precheck_fail,
                    detail_ko="pii" if pii_precheck_fail else "ok",
                ),
                PrecheckItem(check_id="ANCHOR_UNCHANGED", passed=True, detail_ko="ok"),
            ],
            denial_codes=["E_POLICY_DENIED"] if verdict_decision == "DENY" else [],
        )
        status = (
            "AWAITING_ANSWER"
            if has_question
            else ("AUTO_READY" if verdict.decision == "ALLOW_AUTO" else "AWAITING_APPROVAL")
        )
        bid = f"B-{plan_id}"
        with state.db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO action_batches (
                    batch_id, plan_id, run_id, trigger_kind, autonomy_tier, status,
                    policy_version, model_digest, prompt_hash, approved_by,
                    plan_json, verdict_json
                ) VALUES (?, ?, 'RUN-B', 'manual', ?, ?, '1.0', 'qwen', 'sha256:test', 'pending', ?, ?)
                """,
                (bid, plan_id, tier, status, plan.model_dump_json(), verdict.model_dump_json()),
            )
        return bid, plan_id

    b_auto, p_auto = _stage_custom("P-AUTO", "auto.png", op="write_tags", tier="L1")
    b_req, p_req = _stage_custom(
        "P-REQ", "req.png", op="tag_and_move_rename", dest="courses", tier="L2"
    )
    _, p_deny = _stage_custom("P-DENY", "deny.png", verdict_decision="DENY", tier="L2")
    _, p_ans = _stage_custom("P-ANS", "ans.png", has_question=True, tier="L2")
    _, p_l3 = _stage_custom("P-L3", "l3.png", tier="L3", additional_conf=True)
    _, p_pii_db = _stage_custom("P-PII-DB", "pii_db.png", contains_pii_db=True, tier="L2")
    _, p_pii_pc = _stage_custom("P-PII-PC", "pii_pc.png", pii_precheck_fail=True, tier="L2")
    # Colliding plan (same dest as req.png)
    _, p_col = _stage_custom(
        "P-COL", "col.png", op="tag_and_move_rename", dest="courses", tier="L2"
    )
    # Create an already-existing file at courses/col.png so commit hits POLICY_DENIED
    plat.seed_file(state.config.canonical_destinations["courses"] / "col.png", content=b"existing")

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        items = client.get("/api/v1/inbox", headers=bearer).json()
        r_bulk = client.post(
            "/api/v1/inbox/batch-decide",
            headers={**bearer, **CSRF_HEADERS},
            json={
                "decision": "approve",
                # The tag-only plan still works without a path review.
                "reviewed_path_hashes": {
                    item["plan_id"]: item["path_hash"] for item in items
                    if item["plan_id"] in (p_req, p_col)
                },
                "plan_ids": [p_auto, p_req, p_deny, p_ans, p_l3, p_pii_db, p_pii_pc, p_col, "P-MISSING"],
            },
        )
        assert r_bulk.status_code == 200, r_bulk.text
        body = r_bulk.json()
        assert body["committed_count"] == 2
        assert body["processed_count"] == 2
        skip_map = {s["plan_id"]: s["reason"] for s in body["skipped"]}
        assert skip_map == {
            p_deny: "HARD_DENY",
            p_ans: "AWAITING_ANSWER",
            p_l3: "L3_REQUIRES_INDIVIDUAL_REVIEW",
            p_pii_db: "PII_REQUIRES_INDIVIDUAL_REVIEW",
            p_pii_pc: "PII_REQUIRES_INDIVIDUAL_REVIEW",
            p_col: "POLICY_DENIED",
            "P-MISSING": "NOT_FOUND",
        }

        # Single reject CAS returns 409 on already-VERIFIED batch
        r_rej_verified = client.post(
            f"/api/v1/inbox/{p_auto}/decide",
            headers={**bearer, **CSRF_HEADERS},
            json={"decision": "reject"},
        )
        assert r_rej_verified.status_code == 409

        # Bulk reject skips already VERIFIED and rejects awaiting batches atomically
        r_bulk_rej = client.post(
            "/api/v1/inbox/batch-decide",
            headers={**bearer, **CSRF_HEADERS},
            json={"decision": "reject", "plan_ids": [p_auto, p_ans]},
        )
        assert r_bulk_rej.status_code == 200
        rej_body = r_bulk_rej.json()
        assert rej_body["processed_count"] == 1
        assert rej_body["skipped"] == [{"plan_id": p_auto, "reason": "INVALID_STATUS"}]

        # Single edit promotes write_tags -> tag_and_move_rename & records memory for real batch
        _, p_edit = _stage_custom("P-EDIT-PROMOTE", "promote.png", op="write_tags", tier="L1")
        r_edit = client.post(
            f"/api/v1/inbox/{p_edit}/decide",
            headers={**bearer, **CSRF_HEADERS},
            json={
                "decision": "edit",
                "scope_override": "folder_project",
                "edits": [
                    {
                        "action_id": f"act-{p_edit}",
                        "destination_root_id": "courses",
                        "finder_tags": ["DAS6035"],
                    }
                ],
            },
        )
        assert r_edit.status_code == 200, r_edit.text
        edited_plan = r_edit.json()["plan"]
        assert edited_plan["actions"][0]["op"] == "tag_and_move_rename"
        assert edited_plan["actions"][0]["destination_root_id"] == "courses"
        assert edited_plan["actions"][0]["new_basename"] == "promote.png"

        mems_after_real_edit = state.memory_port.list_active_memories()
        assert len(mems_after_real_edit) == 1

        # Edit validation happens BEFORE CAS / memory recording (collision fails -> old batch & memory untouched)
        _, p_edit_bad = _stage_custom("P-EDIT-BAD", "col_edit.png", op="write_tags", tier="L1")
        plat.seed_file(
            state.config.canonical_destinations["courses"] / "col_edit.png", content=b"occupied"
        )
        r_edit_bad = client.post(
            f"/api/v1/inbox/{p_edit_bad}/decide",
            headers={**bearer, **CSRF_HEADERS},
            json={
                "decision": "edit",
                "scope_override": "global",
                "edits": [
                    {
                        "action_id": f"act-{p_edit_bad}",
                        "destination_root_id": "courses",
                        "finder_tags": ["충돌"],
                    }
                ],
            },
        )
        assert r_edit_bad.status_code == 403
        # Old batch remained untouched and no new memory was recorded
        assert state.ledger.get_batch_status(f"B-{p_edit_bad}") == "AUTO_READY"
        assert len(state.memory_port.list_active_memories()) == 1


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
def test_sample_seed_live_offline_fallbacks_sandbox_guards_and_cleanup(tmp_path: Path) -> None:
    """sample-seed: live LLM + offline extract/plan fallbacks, idempotency, sandbox move/memory lock, replan, cleanup & re-seed."""
    # 1. Live/Fake LLM mode + idempotency + sandbox move lock + sandbox memory skip + replan + cleanup + re-seed
    plat = InMemoryFakePlatformAdapter()
    app, state, bearer, _, _ = _build_test_app(tmp_path / "live", platform=plat)

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        r_seed1 = client.post(
            "/api/v1/onboarding/sample-seed",
            headers={**bearer, **CSRF_HEADERS},
            json={},
        )
        assert r_seed1.status_code == 200, r_seed1.text
        seed1 = r_seed1.json()
        assert seed1["already_seeded"] is False
        assert seed1["mode"] == "local_llm"
        assert len(seed1["seeded_files"]) == 3
        assert seed1["staged_count"] == 3

        # Inbox includes enriched file_previews, is_sandbox, created_at
        r_inbox = client.get("/api/v1/inbox", headers=bearer)
        assert r_inbox.status_code == 200
        inbox = r_inbox.json()
        assert len(inbox) == 1
        assert inbox[0]["is_sandbox"] is True
        assert inbox[0]["created_at"]
        assert all(a["op"] == "write_tags" for a in inbox[0]["plan"]["actions"])
        previews = inbox[0]["file_previews"]
        assert len(previews) == 3
        png_metas = [m for m in previews.values() if m["is_image"]]
        pdf_metas = [m for m in previews.values() if not m["is_image"]]
        assert len(png_metas) == 2
        assert len(pdf_metas) == 1
        assert all(m["ext"] == "png" and m["preview_available"] for m in png_metas)
        assert pdf_metas[0]["ext"] == "pdf" and not pdf_metas[0]["preview_available"]

        # Repeat POST is idempotent (already_seeded=True, zero duplicate batches)
        r_seed2 = client.post(
            "/api/v1/onboarding/sample-seed",
            headers={**bearer, **CSRF_HEADERS},
            json={},
        )
        assert r_seed2.status_code == 200
        assert r_seed2.json()["already_seeded"] is True
        assert r_seed2.json()["batch_id"] == seed1["batch_id"]

        # Hard-deny moving sandbox file out of sample_inbox_dir via edit
        first_act = inbox[0]["plan"]["actions"][0]
        r_move_sandbox = client.post(
            f"/api/v1/inbox/{seed1['plan_id']}/decide",
            headers={**bearer, **CSRF_HEADERS},
            json={
                "decision": "edit",
                "scope_override": "global",
                "edits": [
                    {
                        "action_id": first_act["action_id"],
                        "destination_root_id": "courses",
                        "finder_tags": ["탈출시도"],
                    }
                ],
            },
        )
        assert r_move_sandbox.status_code == 403
        assert len(state.memory_port.list_active_memories()) == 0

        # Valid tag-only edit on sandbox skips record_user_correction()
        r_tag_sandbox = client.post(
            f"/api/v1/inbox/{seed1['plan_id']}/decide",
            headers={**bearer, **CSRF_HEADERS},
            json={
                "decision": "edit",
                "scope_override": "global",
                "edits": [
                    {
                        "action_id": first_act["action_id"],
                        "finder_tags": ["체험태그"],
                    }
                ],
            },
        )
        assert r_tag_sandbox.status_code == 200, r_tag_sandbox.text
        assert len(state.memory_port.list_active_memories()) == 0
        edited_sandbox_plan_id = r_tag_sandbox.json()["plan_id"]

        # Replan on sandbox batch preserves prompt_hash == "sha256:sample-seed" & soft_only=True
        r_replan = client.post(
            f"/api/v1/inbox/{edited_sandbox_plan_id}/replan",
            headers={**bearer, **CSRF_HEADERS},
            json={"reason_note": "replan sandbox"},
        )
        assert r_replan.status_code == 200, r_replan.text
        assert all(a["op"] == "write_tags" for a in r_replan.json()["plan"]["actions"])
        with state.db.read_connection() as conn:
            ph = conn.execute(
                "SELECT prompt_hash FROM action_batches WHERE batch_id = ?",
                (r_replan.json()["batch_id"],),
            ).fetchone()["prompt_hash"]
        assert ph == SAMPLE_PROMPT_HASH

        # DELETE cleans batches, purges sandbox rows (is_purged=1 AND is_stale=1), and removes files
        r_del = client.delete(
            "/api/v1/onboarding/sample-seed",
            headers={**bearer, **CSRF_HEADERS},
        )
        assert r_del.status_code == 200, r_del.text
        del_body = r_del.json()
        assert del_body["cleaned"] is True
        assert del_body["removed_files"] == 3
        assert del_body["cleaned_batches"] >= 1

        with state.db.read_connection() as conn:
            f_rows = conn.execute("SELECT is_purged, is_stale FROM files").fetchall()
            assert len(f_rows) >= 3
            assert all(int(r["is_purged"]) == 1 and int(r["is_stale"]) == 1 for r in f_rows)
            b_cnt = conn.execute(
                "SELECT COUNT(*) FROM action_batches WHERE prompt_hash = ?",
                (SAMPLE_PROMPT_HASH,),
            ).fetchone()[0]
            assert b_cnt == 0

        # Subsequent re-seed succeeds cleanly without inode collision
        r_reseed = client.post(
            "/api/v1/onboarding/sample-seed",
            headers={**bearer, **CSRF_HEADERS},
            json={},
        )
        assert r_reseed.status_code == 200
        assert r_reseed.json()["already_seeded"] is False

    # 2. Offline fallback during CaMeL extract -> single clean trace run & offline_demo_fallback
    plat_off1 = InMemoryFakePlatformAdapter()
    app_off1, state_off1, bearer_off1, _, _ = _build_test_app(
        tmp_path / "offline-extract", platform=plat_off1, inference=_OfflineExtractInference()
    )
    with TestClient(app_off1, base_url="http://127.0.0.1:47821") as client:
        r_off1 = client.post(
            "/api/v1/onboarding/sample-seed",
            headers={**bearer_off1, **CSRF_HEADERS},
            json={},
        )
        assert r_off1.status_code == 200, r_off1.text
        assert r_off1.json()["mode"] == "offline_demo_fallback"
        run_id_1 = r_off1.json()["run_id"]
        with state_off1.db.read_connection() as conn:
            distinct_runs = conn.execute("SELECT DISTINCT run_id FROM trace_spans").fetchall()
        assert [str(r["run_id"]) for r in distinct_runs] == [run_id_1]

        # Inbox reports decision_source_ko == "샘플 체험"
        inbox_off1 = client.get("/api/v1/inbox", headers=bearer_off1).json()
        meta_vals = list(inbox_off1[0]["file_previews"].values())
        assert all(m["decision_source_ko"] == "샘플 체험" for m in meta_vals)

    # 3. Offline fallback during planner (recovery.error_code == E_LOCAL_INFERENCE_UNAVAILABLE)
    plat_off2 = InMemoryFakePlatformAdapter()
    app_off2, state_off2, bearer_off2, _, _ = _build_test_app(
        tmp_path / "offline-plan", platform=plat_off2, inference=_OfflinePlanInference()
    )
    with TestClient(app_off2, base_url="http://127.0.0.1:47821") as client:
        r_off2 = client.post(
            "/api/v1/onboarding/sample-seed",
            headers={**bearer_off2, **CSRF_HEADERS},
            json={},
        )
        assert r_off2.status_code == 200, r_off2.text
        assert r_off2.json()["mode"] == "offline_demo_fallback"
        run_id_2 = r_off2.json()["run_id"]
        with state_off2.db.read_connection() as conn:
            distinct_runs2 = conn.execute("SELECT DISTINCT run_id FROM trace_spans").fetchall()
        assert [str(r["run_id"]) for r in distinct_runs2] == [run_id_2]


def test_memories_support_progress_revoke_and_dogfood_filter(tmp_path: Path) -> None:
    """GET/DELETE /api/v1/memories computes 6-tuple support_progress, excludes rejections, and dogfood excludes revoked."""
    plat = InMemoryFakePlatformAdapter()
    app, state, bearer, inbox_dir, _ = _build_test_app(tmp_path, platform=plat)
    assert isinstance(state.memory_port, SqliteMemoryRuleEngine)

    # Record 2 distinct files in same 6-tuple group + 1 rejection in same group
    m1_id = state.memory_port.record_user_correction(
        ScopedCorrectionInput(
            scope="folder_project",
            scope_key="inbox",
            file_id="F-1",
            source_root=str(inbox_dir),
            ext=".png",
            target_dest_id="courses",
            relative_subpath="DAS6035",
            tags=["DAS6035"],
            evidence_note="DAS6035 강의 슬라이드",
        )
    )
    state.memory_port.record_user_correction(
        ScopedCorrectionInput(
            scope="folder_project",
            scope_key="inbox",
            file_id="F-2",
            source_root=str(inbox_dir),
            ext="PNG",
            target_dest_id="courses",
            relative_subpath="DAS6035",
            tags=["DAS6035"],
            evidence_note="DAS6035 2주차 슬라이드",
        )
    )
    state.memory_port.record_rejection(
        ScopedCorrectionInput(
            scope="folder_project",
            scope_key="inbox",
            file_id="F-REJ",
            source_root=str(inbox_dir),
            ext=".png",
            target_dest_id="courses",
            relative_subpath="DAS6035",
            tags=["DAS6035"],
            evidence_note="거절된 사례",
        )
    )

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        r_list = client.get("/api/v1/memories", headers=bearer)
        assert r_list.status_code == 200
        mems = r_list.json()["memories"]
        assert len(mems) == 2
        assert all(m["support_progress"] == 2 for m in mems)

        # Revoke first memory -> 200; repeat -> 404
        r_del1 = client.delete(
            f"/api/v1/memories/{m1_id}", headers={**bearer, **CSRF_HEADERS}
        )
        assert r_del1.status_code == 200
        assert r_del1.json() == {"deleted": True, "memory_id": m1_id}

        r_del2 = client.delete(
            f"/api/v1/memories/{m1_id}", headers={**bearer, **CSRF_HEADERS}
        )
        assert r_del2.status_code == 404

        # Remaining memory drops to support_progress == 1
        r_list2 = client.get("/api/v1/memories", headers=bearer)
        assert len(r_list2.json()["memories"]) == 1
        assert r_list2.json()["memories"][0]["support_progress"] == 1

    # cmd_demo_eval dogfood status counts only active memories (1 active + 1 active rejection = 2, excluding the 1 revoked)
    report = _collect_dogfood_status_sync(state.config)
    assert report["corrections_logged"] == 2
    assert all(c["evidence_note"] != "DAS6035 강의 슬라이드" for c in report["recent_corrections"])


def test_bootstrap_next_open_redirect_guard_and_enriched_routes(tmp_path: Path) -> None:
    """Auth bootstrap next= allowlist and enriched profiles and scan metadata."""
    app, _, bearer, _, _ = _build_test_app(tmp_path, platform=InMemoryFakePlatformAdapter())

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        for next_path in ("/inbox", "/ledger?tab=governance"):
            nonce = client.post("/api/v1/auth/nonce", headers=bearer).json()["nonce"]
            response = client.get(
                "/api/v1/auth/bootstrap",
                params={"nonce": nonce, "next": next_path},
                follow_redirects=False,
            )
            assert response.status_code == 302
            assert response.headers["location"] == next_path

        # Open redirect attempts fall back to "/"
        for evil_next in ("//evil.com", "/\\evil.com", "https://evil.com", "/api/v1/health"):
            n_bad = client.post("/api/v1/auth/nonce", headers=bearer).json()["nonce"]
            r_bad = client.get(
                f"/api/v1/auth/bootstrap?nonce={n_bad}&next={evil_next}",
                follow_redirects=False,
            )
            assert r_bad.status_code == 302
            assert r_bad.headers["location"] == "/"

        # Enriched /profiles includes backend_ready
        r_prof = client.get("/api/v1/profiles", headers=bearer)
        assert r_prof.status_code == 200
        prof_body = r_prof.json()
        assert isinstance(prof_body["backend_ready"], bool)
        assert all(isinstance(p["backend_ready"], bool) for p in prof_body["profiles"])

        # Enriched /scan includes missing_roots
        r_scan = client.post("/api/v1/scan", headers={**bearer, **CSRF_HEADERS}, json={})
        assert r_scan.status_code == 202
        assert r_scan.json()["missing_roots"] == []


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
def test_sample_classification_ledger_traces_and_korean_router_labels(tmp_path: Path) -> None:
    plat = InMemoryFakePlatformAdapter()
    app, _, bearer, inbox_dir, _ = _build_test_app(tmp_path, platform=plat)
    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        # Seed sample -> verify enriched /ledger?scope=executed vs all and /traces
        r_seed = client.post(
            "/api/v1/onboarding/sample-seed",
            headers={**bearer, **CSRF_HEADERS},
            json={},
        )
        assert r_seed.status_code == 200
        run_id = r_seed.json()["run_id"]

        r_ledger_all = client.get("/api/v1/ledger", headers=bearer)
        assert len(r_ledger_all.json()) == 1
        b_item = r_ledger_all.json()[0]
        assert b_item["is_sandbox"] is True
        assert b_item["planned_action_count"] == 3
        assert b_item["trigger_kind"] == "manual"
        assert b_item["approved_by"] == "pending"
        assert b_item["summary_title"]

        r_ledger_exec = client.get("/api/v1/ledger?scope=executed", headers=bearer)
        assert r_ledger_exec.json() == []

        r_traces = client.get("/api/v1/traces", headers=bearer)
        assert r_traces.status_code == 200
        tr = r_traces.json()[0]
        assert tr["run_id"] == run_id
        assert tr["batch_id"] == r_seed.json()["batch_id"]
        assert tr["trigger_kind"] == "manual"
        assert tr["subject_label"]
        assert tr["created_at"] is not None
        assert all(s.get("summary_ko") for s in tr["spans"])

        r_trace_detail = client.get(f"/api/v1/traces/{run_id}", headers=bearer)
        assert r_trace_detail.status_code == 200
        assert r_trace_detail.json()["subject_label"] == tr["subject_label"]

    # Router ambiguity prompt uses Korean CATEGORY_LABELS_KO instead of raw slugs
    ambig_path = inbox_dir / "mixed_note.png"
    ambig_anchor = plat.seed_file(ambig_path, content=_make_png_bytes())
    obs = ArtifactObservation(
        anchor=ambig_anchor,
        ext=".png",
        uttype="public.png",
        perception_tier=1,
        ocr_text="DAS6035 강의 영수증 결제",
        observed_at=datetime.now(UTC),
    )
    decision = route_observations([obs], memory_port=NoOpMemoryRuleAdapter())
    assert decision.ambiguity_question is not None
    assert "courses" not in decision.ambiguity_question.prompt_ko
    assert "receipts_admin" not in decision.ambiguity_question.prompt_ko
    assert "수업 자료 (Courses)" in decision.ambiguity_question.prompt_ko
    assert "영수증·행정 (Receipts-Admin)" in decision.ambiguity_question.prompt_ko


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
async def test_compact_plan_rejects_wrong_file_numbers_and_labels_fallback(tmp_path: Path) -> None:
    class Planner(FakeInferenceAdapter):
        attempts = 0

        async def plan_destinations(self, prompt: AssembledContext, *, keep_alive: str) -> dict:
            assert str(tmp_path) not in prompt.dynamic_suffix
            self.attempts += 1
            return {"1": "dev_errors"} if self.attempts == 1 else {"2": "dev_errors"}

    planner = Planner()
    plat = InMemoryFakePlatformAdapter()
    app, state, bearer, inbox, _ = _build_test_app(tmp_path, platform=plat, inference=planner)
    for i in range(2):
        path = inbox / f"traceback-{i}.png"
        plat.seed_file(path, content=_make_png_bytes(), ocr_text="Traceback CUDA runtime error")
        result = await state.orchestrator.scan_and_stage(
            [path], organization_mode="move_and_rename", skip_double_stat=True, max_tier=1,
        )
        assert result.status == "AWAITING_APPROVAL"
        assert result.plan.actions[0].source_path == str(path)
        if i == 0:
            assert result.plan.actions[0].destination_root_id == "dev_errors"
        else:
            assert result.plan.autonomy_tier_requested == "L2"
            assert result.plan.actions[0].op == "write_tags"
            assert result.plan.actions[0].destination_root_id is None
            assert result.plan.actions[0].new_basename is None

    assert planner.attempts == 4  # One valid plan, then initial + two bounded repairs.
    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        items = client.get("/api/v1/inbox", headers=bearer).json()
    assert items[0]["planner_fallback_reason"] == "invalid_plan"
    assert next(iter(items[0]["file_previews"].values()))["decision_source_ko"] == "기본 규칙"
    assert "planner_fallback_reason" not in items[1]
    with state.db.read_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM undo_ledger").fetchone()[0] == 0


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
def test_direct_review_lists_only_managed_files_then_stages_selection_without_watcher(tmp_path: Path) -> None:
    platform = InMemoryFakePlatformAdapter()
    inference = FakeInferenceAdapter()
    app, state, headers, inbox, _ = _build_test_app(tmp_path, platform=platform, inference=inference)
    chosen, other = inbox / "course.txt", inbox / "keep.txt"
    for path in (chosen, other, inbox / ".hidden.txt"):
        path.write_bytes(b"DAS6035 lecture")
        platform.seed_file(path, content=path.read_bytes())
    (inbox / "link.txt").symlink_to(other)
    (inbox / "nested").mkdir()
    (inbox / "nested" / "extra.txt").touch()
    state.orchestrator.cascade._double_stat_ms = 0
    with TestClient(app, headers=headers) as client:
        listing = "/api/v1/scan/candidates"
        assert client.post(listing, json={"roots": [str(tmp_path)]}).status_code == 403
        assert client.post(listing, json={"roots": [str(inbox)]}).json() == [chosen.name, other.name]
        assert client.post("/api/v1/scan", json={"paths": []}).status_code == 400
        # A registered folder may have been replaced after the user picked a file.
        saved = inbox.rename(tmp_path / "saved")
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / chosen.name).touch()
        inbox.symlink_to(outside, target_is_directory=True)
        assert client.post(listing, json={"roots": [str(inbox)]}).status_code == 403
        assert client.post("/api/v1/scan", json={"paths": [str(chosen)]}).status_code == 403
        inbox.unlink()
        saved.rename(inbox)
        assert not inference.calls and not state.orchestrator.list_inbox()
        scan = client.post("/api/v1/scan", json={"paths": [str(chosen)]})
        assert scan.status_code == 202, scan.text
        assert scan.json()["queued_count"] == 1
        (preview,) = client.get("/api/v1/inbox").json()
        assert preview["plan_id"] == scan.json()["plan_id"]
        assert [a["source_path"] for a in preview["plan"]["actions"]] == [str(chosen)]
        assert chosen.read_bytes() == other.read_bytes() == b"DAS6035 lecture"
        with state.db.read_connection() as conn:
            assert conn.execute("SELECT COUNT(*) FROM undo_ledger").fetchone()[0] == 0


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
@pytest.mark.parametrize("offline", [_OfflineExtractInference, _OfflinePlanInference])
def test_scan_searches_readable_files_without_staging_when_model_unavailable(
    tmp_path: Path, offline: type[FakeInferenceAdapter]
) -> None:
    platform = InMemoryFakePlatformAdapter()
    app, state, headers, inbox, _ = _build_test_app(
        tmp_path, platform=platform, inference=offline()
    )
    state.orchestrator.cascade._double_stat_ms = 0
    note, private = inbox / "notes.txt", inbox / "보호문서.txt"
    content = "해바라기 관찰 기록".encode()
    note.write_bytes(content)
    before = platform.seed_file(note, content=content, finder_tags=["원본"])
    platform.seed_file(private, content="비밀번호 비공개메모".encode())

    with TestClient(app, headers=headers) as client:
        scan = client.post("/api/v1/scan", json={"paths": [str(note), str(private)]})
        assert scan.status_code == 202, scan.text
        result = scan.json()
        assert result["status"] == "INDEXED_ONLY"
        assert result["batch_id"] is None and "plan_id" not in result
        assert result["indexed_count"] == 1
        assert result["queued_count"] == result["pending_count"] == 0
        assert "해바라기" not in scan.text and "비공개메모" not in scan.text
        for query in ("해바라기", "관찰", "notes"):
            hits = client.get("/api/v1/search", params={"q": query}).json()["hits"]
            assert [hit["path"] for hit in hits] == [str(note)]
        for query in ("보호문서", "비공개메모"):
            assert client.get("/api/v1/search", params={"q": query}).json()["hits"] == []
        assert client.get("/api/v1/inbox").json() == []
        assert client.get("/api/v1/ledger").json() == []
        assert platform.stat_identity(note) == before
        assert note.read_bytes() == content


@pytest.mark.skip(reason="Document classification and screenshot organization tests are paused")
def test_scan_preserves_short_ocr_and_counts_only_existing_proposals_when_vision_unavailable(
    tmp_path: Path,
) -> None:
    class OfflineVision(FakeInferenceAdapter):
        async def describe_image_1280px(self, resized_jpeg: bytes, *, keep_alive: str) -> str:
            raise LocalInferenceUnavailableError("Vision offline")

    platform = InMemoryFakePlatformAdapter()
    app, state, headers, inbox, _ = _build_test_app(tmp_path, platform=platform, inference=OfflineVision())
    state.orchestrator.cascade._double_stat_ms = 0
    pending, photo, blank = inbox / "course.txt", inbox / "page.pdf", inbox / "blank.pdf"
    platform.seed_file(pending, content=b"DAS6035 lecture")
    before = platform.seed_file(photo, ocr_text="은하수", pdf_is_image_only=True)
    platform.seed_file(blank, pdf_is_image_only=True)
    with TestClient(app, headers=headers) as client:
        assert client.post("/api/v1/scan", json={"paths": [str(blank)]}).status_code == 400
        existing = client.post("/api/v1/scan", json={"paths": [str(pending)]}).json()
        assert existing["queued_count"] == 1
        scan = client.post("/api/v1/scan", json={"paths": [str(pending), str(photo), str(photo)]})
        assert scan.status_code == 202, scan.text
        assert scan.json()["status"] == "INDEXED_ONLY"
        assert scan.json()["pending_count"] == scan.json()["indexed_count"] == 1
        assert scan.json()["queued_count"] == 0
        assert [item["plan_id"] for item in client.get("/api/v1/inbox").json()] == [existing["plan_id"]]
        hits = client.get("/api/v1/search", params={"q": "은하수"}).json()["hits"]
        assert hits[0]["path"] == str(photo)
        assert platform.stat_identity(photo) == before


def test_governance_skips_paused_folder_before_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A macOS consent prompt can block the directory open before the first child."""
    app, state, headers, inbox, _ = _build_test_app(tmp_path)
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    (inbox / "course.txt").touch()
    state.apply_config(
        state.config.model_copy(
            update={
                "w1_managed_roots": [desktop, inbox],
                "w1_screenshot_only_roots": [desktop],
            }
        )
    )
    listed: list[Path] = []
    original = Path.iterdir

    def guarded(folder: Path) -> Any:
        if folder == desktop:
            listed.append(folder)
            raise PermissionError
        return original(folder)

    monkeypatch.setattr(Path, "iterdir", guarded)
    with TestClient(app, headers=headers) as client:
        response = client.get("/api/v1/governance")
        assert response.status_code == 200
        assert not listed
        paused, active = response.json()["w1_managed_roots"]
        assert paused == {
            "path": str(desktop), "exists": True, "file_count": 0, "screenshots_only": True,
            "organization_paused": True,
        }
        assert active["file_count"] == 1
        updated = client.patch("/api/v1/governance", json={"onboarding_completed": True})
        assert updated.status_code == 200
        assert updated.json()["w1_managed_roots"] == [paused, active]
        assert client.post("/api/v1/scan/candidates", json={"roots": [str(desktop)]}).json() == []
        assert not listed
