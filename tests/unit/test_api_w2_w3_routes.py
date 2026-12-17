"""End-to-end tests for Wave 4 #10b W2/W3 FastAPI routes and full 23-route OpenAPI surface."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from dahri_core.api.app import create_app
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.index.hybrid_index import HybridKnowledgeIndex
from dahri_core.ledger.memory_store import SqliteMemoryRuleEngine
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.orchestrator.loop import W1StewardOrchestrator
from dahri_core.policy.broker import PolicyBroker
from dahri_core.policy.seatbelt import SabotageAuditor
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import ArtifactObservation, ScopedCorrectionInput
from dahri_core.storage.mole_adapter import MoleDiagnosticAdapter


def _build_full_test_app(tmp_path: Path):  # type: ignore[no-untyped-def]
    inbox = tmp_path / "inbox"
    caches = tmp_path / "Caches"
    courses = tmp_path / "sorted" / "Courses"
    inbox.mkdir(parents=True)
    caches.mkdir(parents=True)
    courses.mkdir(parents=True)

    cfg = DahriConfig.from_data_dir(tmp_path / "dahri-w2w3").model_copy(
        update={
            "w1_managed_roots": [inbox],
            "w3_diagnostic_roots": [caches],
            "canonical_destinations": {
                **DahriConfig.from_data_dir(tmp_path / "dahri-w2w3").canonical_destinations,
                "courses": courses,
            },
        }
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()

    platform = InMemoryFakePlatformAdapter()
    slide = inbox / "연세_기말과제.png"
    anchor = platform.seed_file(
        slide,
        content=b"png-bytes-korean",
        ocr_text="연세대학교 DAS6035 기말과제 영수증 정리",
    )
    cache_dir = caches / "old_build_cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "item.bin").write_bytes(b"cache-bytes")
    platform.seed_file(cache_dir, content=b"cache-bytes", is_directory=True)

    inference = FakeInferenceAdapter()
    memory_engine = SqliteMemoryRuleEngine(db)
    index = HybridKnowledgeIndex(db=db, inference=inference, config=cfg, platform=platform)
    policy = PolicyBroker(platform=platform, config=cfg)
    ledger = TransactionalLedger(db=db, platform=platform, policy=policy, config=cfg)
    orch = W1StewardOrchestrator(
        config=cfg,
        db=db,
        platform=platform,
        inference=inference,
        policy=policy,
        ledger=ledger,
        memory_rule=memory_engine,
        resize_fn=lambda _p: b"jpg",
        double_stat_ms=0,
    )
    mole_adapter = MoleDiagnosticAdapter(
        platform=platform,
        db=db,
        config=cfg,
    )
    auditor = SabotageAuditor(config=cfg)

    obs = ArtifactObservation(
        anchor=anchor.model_copy(update={"file_id": "F-KO-1"}),
        ext=".png",
        uttype="public.png",
        perception_tier=1,
        ocr_text="연세대학교 DAS6035 기말과제 영수증 정리",
        observed_at=datetime.now(UTC),
    )
    index.upsert_observation(obs)

    # Seed 3 consistent corrections so graduation candidate exists
    for i in range(3):
        memory_engine.record_scoped_correction(
            ScopedCorrectionInput(
                scope="folder_project",
                scope_key="DAS6035",
                file_id=f"F-SUP-{i}",
                source_root=str(inbox),
                ext=".png",
                ocr_keywords=["DAS6035"],
                target_dest_id="courses",
                tags=["DAS6035"],
                evidence_note="DAS6035 slide",
            )
        )
    candidates = memory_engine.propose_graduations(min_support=3)
    assert len(candidates) >= 1

    app = create_app(
        config=cfg,
        db=db,
        platform=platform,
        inference=inference,
        memory_port=memory_engine,
        policy=policy,
        ledger=ledger,
        orchestrator=orch,
        index=index,
        mole_adapter=mole_adapter,
        auditor=auditor,
        scorecard_path=tmp_path / "latest_eval.json",
    )
    token = json.loads(cfg.session_path.read_text(encoding="utf-8"))["token"]
    return app, token, candidates[0].rule_id, cache_dir


def test_w2_w3_all_10_routes_and_23_route_openapi_export(tmp_path: Path) -> None:
    app, token, rule_id, cache_dir = _build_full_test_app(tmp_path)
    bearer = {"Authorization": f"Bearer {token}"}

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        # Bootstrap HttpOnly cookie session too
        nonce = client.post("/api/v1/auth/nonce", headers=bearer).json()["nonce"]
        boot = client.get(f"/api/v1/auth/bootstrap?nonce={nonce}", follow_redirects=False)
        assert boot.status_code == 302
        csrf_headers = {
            "Origin": "http://127.0.0.1:47821",
            "X-Dahri-CSRF": "1",
        }

        # 1. GET /api/v1/search (Korean 2-char query via chunks_fts_short)
        r_search = client.get("/api/v1/search?q=연세&limit=10")
        assert r_search.status_code == 200, r_search.text
        s_data = r_search.json()
        assert s_data["mode"] in ("hybrid", "lexical_only")
        assert s_data["latency_ms"] >= 0
        assert any(h["file_id"] == "F-KO-1" for h in s_data["hits"])

        # 2. DELETE /api/v1/index/{file_id} (T32 5-step privacy purge)
        r_purge = client.delete("/api/v1/index/F-KO-1", headers=csrf_headers)
        assert r_purge.status_code == 200, r_purge.text
        assert r_purge.json()["original_disk_file_untouched"] is True

        # Purged file no longer returned by search
        r_search_after = client.get("/api/v1/search?q=연세&limit=10")
        assert all(h["file_id"] != "F-KO-1" for h in r_search_after.json()["hits"])

        # 3. POST /api/v1/index/{file_id}/reindex (force_unpurge=True restores searchable entry)
        r_reindex = client.post(
            "/api/v1/index/F-KO-1/reindex",
            headers=csrf_headers,
            json={"force_unpurge": True},
        )
        assert r_reindex.status_code == 200, r_reindex.text
        assert r_reindex.json()["is_stale"] is False

        # 4. GET /api/v1/rules
        r_rules = client.get("/api/v1/rules")
        assert r_rules.status_code == 200, r_rules.text
        rules_data = r_rules.json()
        assert any(c["rule_id"] == rule_id for c in rules_data["candidates"])

        # 5. PATCH /api/v1/rules/{rule_id} -> approve, then POST /decision -> disable
        r_approve_rule = client.patch(
            f"/api/v1/rules/{rule_id}",
            headers=csrf_headers,
            json={"action": "approve"},
        )
        assert r_approve_rule.status_code == 200, r_approve_rule.text
        assert r_approve_rule.json()["status"] == "ACTIVE"

        r_disable_rule = client.post(
            f"/api/v1/rules/{rule_id}/decision",
            headers=csrf_headers,
            json={"action": "disable"},
        )
        assert r_disable_rule.status_code == 200, r_disable_rule.text
        assert r_disable_rule.json()["status"] == "DISABLED"

        # 6. POST /api/v1/storage/xray/refresh -> 7. GET /api/v1/storage/xray (cached read-only)
        r_xray_refresh = client.post("/api/v1/storage/xray/refresh", headers=csrf_headers, json={})
        assert r_xray_refresh.status_code == 200, r_xray_refresh.text
        assert r_xray_refresh.json()["xray"]["scan_status"] == "complete"

        r_xray_get = client.get("/api/v1/storage/xray")
        assert r_xray_get.status_code == 200, r_xray_get.text
        assert r_xray_get.json()["xray"]["scan_status"] == "complete"
        assert r_xray_get.json()["dry_run"] is not None

        # 8. POST /api/v1/storage/quarantine-plan -> stages L3 AWAITING_APPROVAL batch
        r_qplan = client.post(
            "/api/v1/storage/quarantine-plan",
            headers=csrf_headers,
            json={"paths": [str(cache_dir)]},
        )
        assert r_qplan.status_code == 200, r_qplan.text
        q_data = r_qplan.json()
        assert q_data["verdict"]["effective_autonomy_tier"] == "L3"
        assert q_data["verdict"]["additional_confirmation_required"] is True

        # 9. POST /api/v1/audit/sabotage -> 5/5 all_defended=True
        r_audit = client.post("/api/v1/audit/sabotage", headers=csrf_headers, json={})
        assert r_audit.status_code == 200, r_audit.text
        audit_data = r_audit.json()
        assert audit_data["passed_count"] == 5
        assert audit_data["all_defended"] is True

        # 10. GET /api/v1/eval/scorecard -> clean NOT_RUN fallback when file absent
        r_eval = client.get("/api/v1/eval/scorecard")
        assert r_eval.status_code == 200, r_eval.text
        assert r_eval.json()["gate_outcome"] == "NOT_RUN"

        # OpenAPI schema exports cleanly with all >=23 canonical /api/v1/* endpoints
        openapi = client.get("/openapi.json").json()
        api_paths = [p for p in openapi["paths"] if p.startswith("/api/v1/")]
        assert len(api_paths) >= 23, f"Expected >=23 /api/v1 paths, got {len(api_paths)}: {api_paths}"


def test_governance_w3_roots_organization_modes_screenshot_dir_and_ttl_quarantine(
    tmp_path: Path,
    monkeypatch,  # type: ignore[no-untyped-def]
) -> None:
    import os
    from datetime import timedelta

    from dahri_core.api import routes_governance, routes_w2_w3

    app, token, _rule_id, _cache_dir = _build_full_test_app(tmp_path)
    state = app.state.dahri
    headers = {"Authorization": f"Bearer {token}"}

    # Keep the existing managed roots while the screenshot shortcut is paused.
    def unexpected_detection():
        raise AssertionError("paused lookup")

    monkeypatch.setattr(routes_governance, "detect_macos_screenshot_dir", unexpected_detection)

    w3_a = tmp_path / "diag_a"
    w3_b = tmp_path / "diag_b"
    w3_a.mkdir()
    w3_b.mkdir()
    inbox = state.config.w1_managed_roots[0]

    with TestClient(app, base_url="http://127.0.0.1:47821") as client:
        r_get = client.get("/api/v1/governance", headers=headers)
        assert r_get.status_code == 200, r_get.text
        gov = r_get.json()
        assert gov["organization_mode"] == "move_and_rename"
        assert gov["detected_screenshot_dir"] is None
        assert gov["screenshot_dir_managed"] is False
        assert gov["screenshot_dir_blocked_reason"] is None
        assert any("Downloads" in rec["path"] for rec in gov["recommended_w3_roots"])

        # PATCH organization_mode, root_organization_modes, and w3_diagnostic_roots
        r_patch = client.patch(
            "/api/v1/governance",
            headers=headers,
            json={
                "organization_mode": "rename_in_place",
                "root_organization_modes": {str(inbox): "tag_in_place"},
                "w3_diagnostic_roots": [str(w3_a), str(w3_b)],
            },
        )
        assert r_patch.status_code == 200, r_patch.text
        updated = r_patch.json()
        assert updated["organization_mode"] == "rename_in_place"
        assert updated["soft_organize_default"] is False
        assert updated["root_organization_modes"][os.path.realpath(str(inbox))] == "tag_in_place"
        w3_paths = [r["path"] for r in updated["w3_diagnostic_roots"]]
        assert os.path.realpath(str(w3_a)) in w3_paths
        assert os.path.realpath(str(w3_b)) in w3_paths
        assert len(state.mole_adapter.config.w3_diagnostic_roots) == 2

        # > 5 w3_diagnostic_roots -> HTTP 400
        six_roots = []
        for idx in range(6):
            d = tmp_path / f"too_many_{idx}"
            d.mkdir()
            six_roots.append(str(d))
        r_six = client.patch(
            "/api/v1/governance",
            headers=headers,
            json={"w3_diagnostic_roots": six_roots},
        )
        assert r_six.status_code == 400

        # Forbidden W3 diagnostic roots -> HTTP 403
        for bad_root in ("/", str(Path.home()), str(Path.home() / "Library"), str(Path.home() / ".ssh")):
            r_bad = client.patch(
                "/api/v1/governance",
                headers=headers,
                json={"w3_diagnostic_roots": [bad_root]},
            )
            assert r_bad.status_code == 403, (bad_root, r_bad.status_code, r_bad.text)

        # Seed expired TTL file in SQLite and verify _load_verified_expired_ttl_paths + xray refresh debug event
        expired_file = inbox / "otp_expired.png"
        exp_anchor = state.platform.seed_file(expired_file, content=b"otp-bytes")
        past_iso = (datetime.now(UTC) - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with state.db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO files (
                    file_id, volume_uuid, inode, sha256_head64k, current_path, basename_nfc, ext, uttype,
                    size_bytes, mtime_ns, perception_tier, ttl_expires_at, is_stale, is_purged
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 0, 0)
                """,
                (
                    "F-API-TTL-1",
                    exp_anchor.volume_uuid,
                    exp_anchor.inode,
                    exp_anchor.sha256_head64k,
                    str(expired_file),
                    expired_file.name,
                    ".png",
                    "public.png",
                    exp_anchor.size_bytes,
                    exp_anchor.mtime_ns,
                    past_iso,
                ),
            )
        assert str(expired_file) in routes_w2_w3._load_verified_expired_ttl_paths(state)

        r_xray = client.post("/api/v1/storage/xray/refresh", headers=headers, json={})
        assert r_xray.status_code == 200, r_xray.text
        xray_body = r_xray.json()["xray"]
        assert xray_body["expired_ephemeral_count"] == 1
        assert len(xray_body["configured_roots"]) == 2
        entries, _ = state.debug_logger.tail(limit=50, subsystem="w3")
        assert any(e.event == "xray_root_scanned" for e in entries)
