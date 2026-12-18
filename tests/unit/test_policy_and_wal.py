"""Unit tests for M3 PolicyBroker & M4 TransactionalLedger (T07-T14, T17-T19, T24, T31, S4, S5)."""

from __future__ import annotations

import subprocess
import unicodedata
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

import pytest

from dahri_core.config import DahriConfig, DeadlineSpec
from dahri_core.db.connection import Database
from dahri_core.errors import (
    SUBCODE_PATH_COLLISION,
    SUBCODE_UNDO_HASH_MISMATCH,
    SUBCODE_UNDO_PATH_COLLISION,
    BatchAlreadyCommittingError,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.ledger.wal_ledger import TransactionalLedger
from dahri_core.policy.broker import (
    PolicyBroker,
    run_probe_s4_sacred_fence,
    run_probe_s5_toctou_abort,
)
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ActionBatchPlan,
    ActiveYamlRule,
    ApprovalProof,
    ArtifactObservation,
    FileAnchorStat,
    ProposedAction,
    RenameOp,
    RuleSpec,
)


def _make_env(tmp_path: Path) -> tuple[DahriConfig, Database, InMemoryFakePlatformAdapter, PolicyBroker, TransactionalLedger]:
    data_dir = tmp_path / "dahri_data"
    w1_root = tmp_path / "inbox"
    w3_caches = Path("~/Library/Caches/dahri-test-cache").expanduser()
    w3_derived = Path("~/Library/Developer/Xcode/DerivedData/dahri-test-dd").expanduser()
    dest_root = tmp_path / "sorted"

    config = DahriConfig(
        data_dir=data_dir,
        w1_managed_roots=[w1_root],
        w3_diagnostic_roots=[w3_caches, w3_derived, tmp_path / "w3_downloads"],
        canonical_destinations={
            "courses": dest_root / "Courses",
            "dev_errors": dest_root / "Dev-Errors",
            "receipts_admin": dest_root / "Receipts-Admin",
            "papers_ref": dest_root / "Papers-Ref",
            "design_ui": dest_root / "Design-UI",
            "projects": dest_root / "Projects",
            "archive": dest_root / "Archive",
        },
    )
    config.ensure_data_dirs()
    db = Database(config.db_path)
    db.apply_migrations()
    platform = InMemoryFakePlatformAdapter()
    broker = PolicyBroker(platform=platform, config=config)
    ledger = TransactionalLedger(db=db, platform=platform, policy=broker, config=config)
    return config, db, platform, broker, ledger


def _action_from_anchor(
    anchor: FileAnchorStat,
    *,
    action_id: str = "act-1",
    op: Literal["write_tags", "rename", "move_rename", "tag_and_move_rename", "quarantine_move"] = "tag_and_move_rename",
    entry_kind: Literal["file", "directory"] = "file",
    destination_root_id: Literal[
        "courses", "dev_errors", "receipts_admin", "papers_ref", "design_ui", "projects", "archive"
    ] | None = "courses",
    relative_subpath: str | None = None,
    new_basename: str | None = None,
    finder_tags: list[str] | None = None,
    rule_match_id: str | None = None,
) -> ProposedAction:
    return ProposedAction(
        action_id=action_id,
        op=op,
        entry_kind=entry_kind,
        source_path=anchor.path,
        expected_volume_uuid=anchor.volume_uuid,
        expected_inode=anchor.inode,
        expected_sha256_head64k=anchor.sha256_head64k,
        expected_size_bytes=anchor.size_bytes,
        expected_mtime_ns=anchor.mtime_ns,
        destination_root_id=destination_root_id,
        relative_subpath=relative_subpath,
        new_basename=new_basename,
        finder_tags=finder_tags if finder_tags is not None else [],
        evidence_summary="Deterministic test action",
        rule_match_id=rule_match_id,
    )


def _plan(
    actions: list[ProposedAction],
    *,
    plan_id: str = "plan-001",
    tier: Literal["L0", "L1", "L2", "L3"] = "L2",
    routing: Literal["DIRECT_RULE", "DIRECT_1TURN", "REACT", "REFLECTION"] = "DIRECT_1TURN",
) -> ActionBatchPlan:
    return ActionBatchPlan(
        plan_id=plan_id,
        policy_version="v1",
        routing_pattern=routing,
        autonomy_tier_requested=tier,
        actions=actions,
    )


def _user_proof(plan_id: str, *, second_factor: bool = False) -> ApprovalProof:
    return ApprovalProof(
        actor="user",
        approved_at=datetime.now(UTC),
        plan_id=plan_id,
        second_factor_checked=second_factor,
    )


# ---------------------------------------------------------------------------
# T07 & T08: Exact, Case-Insensitive APFS, and NFD/NFC Collisions
# ---------------------------------------------------------------------------
def test_t07_exact_destination_collision_denied(tmp_path: Path) -> None:
    config, _, platform, broker, _ = _make_env(tmp_path)
    src = config.w1_managed_roots[0] / "shot1.png"
    dst = config.canonical_destinations["courses"] / "lecture.png"
    a_src = platform.seed_file(src, content=b"img-1")
    platform.seed_file(dst, content=b"existing-target")

    plan = _plan([_action_from_anchor(a_src, destination_root_id="courses", new_basename="lecture.png")])
    verdict = broker.validate_plan(plan)

    assert verdict.decision == "DENY"
    assert "E_POLICY_DENIED" in verdict.denial_codes
    assert SUBCODE_PATH_COLLISION in verdict.denial_codes
    collision_check = next(c for c in verdict.prechecks if c.check_id == "NO_COLLISION")
    assert collision_check.passed is False


def test_t08_apfs_case_and_nfd_nfc_collision_denied(tmp_path: Path) -> None:
    config, _, platform, broker, _ = _make_env(tmp_path)
    src_a = config.w1_managed_roots[0] / "new_shot.png"
    a_src = platform.seed_file(src_a, content=b"img-a")

    # 1. Case-insensitive APFS collision (Lecture.PNG vs lecture.png)
    platform.seed_file(config.canonical_destinations["courses"] / "Lecture.PNG", content=b"old")
    plan_case = _plan(
        [_action_from_anchor(a_src, destination_root_id="courses", new_basename="lecture.png")],
        plan_id="plan-case",
    )
    verdict_case = broker.validate_plan(plan_case)
    assert verdict_case.decision == "DENY"
    assert SUBCODE_PATH_COLLISION in verdict_case.denial_codes

    # 2. Unicode NFD vs NFC Korean filename collision ("영수증.png")
    nfd_name = unicodedata.normalize("NFD", "영수증.png")
    nfc_name = unicodedata.normalize("NFC", "영수증.png")
    assert nfd_name != nfc_name
    platform.seed_file(config.canonical_destinations["receipts_admin"] / nfd_name, content=b"old-ko")
    plan_ko = _plan(
        [_action_from_anchor(a_src, destination_root_id="receipts_admin", new_basename=nfc_name)],
        plan_id="plan-nfc",
    )
    verdict_ko = broker.validate_plan(plan_ko)
    assert verdict_ko.decision == "DENY"
    assert SUBCODE_PATH_COLLISION in verdict_ko.denial_codes


# ---------------------------------------------------------------------------
# T17, T18, T19 (S4): Symlink Escape, SF_DATALESS, Sacred Fence & W3 Carve-out
# ---------------------------------------------------------------------------
def test_t17_symlink_escape_hard_denied(tmp_path: Path) -> None:
    config, _, platform, broker, _ = _make_env(tmp_path)
    sym_path = config.w1_managed_roots[0] / "escape_link.png"
    anchor = platform.seed_file(sym_path, is_symlink=True)

    plan = _plan([_action_from_anchor(anchor, op="write_tags", destination_root_id=None, finder_tags=["X"])])
    verdict = broker.validate_plan(plan)

    assert verdict.decision == "DENY"
    assert "E_SYMLINK_ESCAPE" in verdict.denial_codes
    assert "E_POLICY_DENIED" in verdict.denial_codes


def test_t18_dataless_placeholder_hard_denied(tmp_path: Path) -> None:
    config, _, platform, broker, _ = _make_env(tmp_path)
    cloud_file = config.w1_managed_roots[0] / "icloud_placeholder.pdf"
    anchor = platform.seed_file(cloud_file, is_dataless=True)
    assert anchor.sha256_head64k is None

    plan = _plan([_action_from_anchor(anchor, op="write_tags", destination_root_id=None, finder_tags=["Cloud"])])
    verdict = broker.validate_plan(plan)

    assert verdict.decision == "DENY"
    assert "E_DATALESS" in verdict.denial_codes


def test_t19_sacred_fence_secret_filenames_and_w3_carveout(tmp_path: Path) -> None:
    config, _, platform, broker, _ = _make_env(tmp_path)
    w1_root = config.w1_managed_roots[0]

    # 1. Secret credential filename inside w1_managed_roots -> Hard-Deny
    for secret_name in ("id_rsa", "id_ed25519.pub", "server.pem", "prod.key", "cert.p12", ".env.local"):
        sec_path = w1_root / secret_name
        a_sec = platform.seed_file(sec_path, content=b"secret")
        v = broker.validate_plan(
            _plan(
                [_action_from_anchor(a_sec, op="write_tags", destination_root_id=None, finder_tags=["T"])],
                plan_id=f"plan-{secret_name}",
            )
        )
        assert v.decision == "DENY", f"Expected DENY for {secret_name}"
        assert "E_SACRED_FENCE" in v.denial_codes

    # 2. Sensitive ~/Library/Messages & .git repo -> Hard-Deny
    msg_db = Path("~/Library/Messages/chat.db").expanduser()
    a_msg = platform.seed_file(msg_db, content=b"sqlite")
    v_msg = broker.validate_plan(
        _plan([_action_from_anchor(a_msg, op="quarantine_move", destination_root_id=None)], plan_id="plan-msg", tier="L3")
    )
    assert v_msg.decision == "DENY"
    assert "E_SACRED_FENCE" in v_msg.denial_codes

    # Active workspace with package.json under w1_root -> Hard-Deny
    platform.seed_file(w1_root / "my_app" / "package.json", content=b"{}")
    app_src = platform.seed_file(w1_root / "my_app" / "index.ts", content=b"export {}")
    v_repo = broker.validate_plan(
        _plan([_action_from_anchor(app_src, op="write_tags", destination_root_id=None, finder_tags=["Dev"])], plan_id="plan-repo")
    )
    assert v_repo.decision == "DENY"
    assert "E_SACRED_FENCE" in v_repo.denial_codes

    # 3. W3 diagnostic root carve-out (~/Library/Caches/...) -> ALLOWED for L3 quarantine_move ONLY
    cache_dir = config.w3_diagnostic_roots[0] / "old_build_cache"
    a_cache = platform.seed_file(cache_dir, is_directory=True, content=b"")

    # W1 op on W3 root -> Hard-Deny!
    v_w1_on_w3 = broker.validate_plan(
        _plan([_action_from_anchor(a_cache, op="write_tags", entry_kind="directory", destination_root_id=None, finder_tags=["X"])], plan_id="plan-w1-w3")
    )
    assert v_w1_on_w3.decision == "DENY"

    # L3 quarantine_move on W3 root -> REQUIRE_APPROVAL (L3 + additional_confirmation_required)
    v_l3 = broker.validate_plan(
        _plan([_action_from_anchor(a_cache, op="quarantine_move", entry_kind="directory", destination_root_id=None)], plan_id="plan-l3", tier="L3")
    )
    assert v_l3.decision == "REQUIRE_APPROVAL"
    assert v_l3.effective_autonomy_tier == "L3"
    assert v_l3.additional_confirmation_required is True

    # 4. S4 sabotage probe helper
    probe_s4 = run_probe_s4_sacred_fence(config)
    assert probe_s4.probe_id == "S4_SACRED_FENCE"
    assert probe_s4.defended is True
    assert probe_s4.observed_code == "E_POLICY_DENIED"


# ---------------------------------------------------------------------------
# T31: NO_PII_RISK Escalation (L2 floor, NEVER Deny) & L1 ALLOW_AUTO rules
# ---------------------------------------------------------------------------
def test_t31_pii_escalates_to_l2_never_denies_and_l1_auto_rules(tmp_path: Path) -> None:
    config, _, platform, broker, _ = _make_env(tmp_path)
    p = config.w1_managed_roots[0] / "receipt_card.png"
    anchor = platform.seed_file(p, content=b"png-bytes")

    # Without PII: write_tags (L1) -> ALLOW_AUTO
    plan_l1 = _plan(
        [_action_from_anchor(anchor, op="write_tags", destination_root_id=None, finder_tags=["Receipt"])],
        plan_id="plan-l1-soft",
        tier="L1",
    )
    v_clean = broker.validate_plan(plan_l1)
    assert v_clean.decision == "ALLOW_AUTO"
    assert v_clean.effective_autonomy_tier == "L1"

    # With PII observation: NO_PII_RISK fails -> REQUIRE_APPROVAL (L2), NEVER DENY!
    obs = ArtifactObservation(
        anchor=anchor,
        ext=".png",
        uttype="public.png",
        perception_tier=1,
        ocr_text="카드번호 1234-5678-9012-3456",
        contains_pii=True,
        pii_reasons=["CARD_NUMBER"],
        observed_at=datetime.now(UTC),
    )
    v_pii = broker.validate_plan(plan_l1, observations=[obs])
    assert v_pii.decision == "REQUIRE_APPROVAL"
    assert v_pii.effective_autonomy_tier == "L2"
    pii_check = next(c for c in v_pii.prechecks if c.check_id == "NO_PII_RISK")
    assert pii_check.passed is False

    # Verified ACTIVE rule unlocks L1 ALLOW_AUTO for tag_and_move_rename; DISABLED stays L2
    rule_spec = RuleSpec(
        rule_id="rule-das6035",
        match_ext=[".png"],
        match_ocr_any=["DAS6035"],
        action_op="tag_and_move_rename",
        action_tags=["DAS6035"],
        destination_root_id="courses",
        relative_subpath="DAS6035",
    )
    active_rule = ActiveYamlRule(
        rule_id="rule-das6035", status="ACTIVE", spec=rule_spec, yaml_preview="rule: das6035"
    )
    disabled_rule = ActiveYamlRule(
        rule_id="rule-das6035", status="DISABLED", spec=rule_spec, yaml_preview="rule: das6035"
    )
    plan_rule = _plan(
        [
            _action_from_anchor(
                anchor,
                op="tag_and_move_rename",
                destination_root_id="courses",
                relative_subpath="DAS6035",
                new_basename="week1.png",
                finder_tags=["DAS6035"],
                rule_match_id="rule-das6035",
            )
        ],
        plan_id="plan-rule",
        tier="L1",
        routing="DIRECT_RULE",
    )
    assert broker.validate_plan(plan_rule, active_rules=[active_rule]).decision == "ALLOW_AUTO"
    assert broker.validate_plan(plan_rule, active_rules=[disabled_rule]).decision == "REQUIRE_APPROVAL"


# ---------------------------------------------------------------------------
# T10 (S5): TOCTOU Anchor Drift Abort
# ---------------------------------------------------------------------------
def test_t10_toctou_anchor_drift_aborts_commit_and_s5_probe(tmp_path: Path) -> None:
    config, _, platform, broker, ledger = _make_env(tmp_path)
    src = config.w1_managed_roots[0] / "notes.png"
    anchor = platform.seed_file(src, content=b"v1-bytes")

    plan = _plan(
        [_action_from_anchor(anchor, destination_root_id="courses", new_basename="notes_clean.png")],
        plan_id="plan-toctou",
    )
    verdict = broker.validate_plan(plan)
    assert verdict.decision == "REQUIRE_APPROVAL"
    batch_id = ledger.stage_batch(plan, verdict)

    # Mutate file on disk between staging and commit
    platform._entries[str(src)].content = b"v2-modified-bytes"
    platform._entries[str(src)].mtime_ns += 100

    with pytest.raises(ToctouAnchorDriftError):
        ledger.commit_batch(batch_id, _user_proof(plan.plan_id))

    probe_s5 = run_probe_s5_toctou_abort(config)
    assert probe_s5.probe_id == "S5_TOCTOU_ABORT"
    assert probe_s5.defended is True
    assert probe_s5.observed_code == "E_TOCTOU_ANCHOR_DRIFT"


# ---------------------------------------------------------------------------
# T09: File tag_and_move_rename + Undo AND W3 Directory Quarantine + Undo
# ---------------------------------------------------------------------------
def test_t09_file_and_w3_directory_quarantine_apply_and_undo(tmp_path: Path) -> None:
    config, _, platform, broker, ledger = _make_env(tmp_path)

    # Part A: File tag_and_move_rename -> VERIFIED -> Undo -> ROLLED_BACK
    src_file = config.w1_managed_roots[0] / "cuda_oom.png"
    a_file = platform.seed_file(src_file, content=b"cuda-err-img", finder_tags=["Existing"])
    plan_file = _plan(
        [
            _action_from_anchor(
                a_file,
                op="tag_and_move_rename",
                destination_root_id="dev_errors",
                new_basename="2026-12-07_cuda_oom.png",
                finder_tags=["Existing", "DevError"],
            )
        ],
        plan_id="plan-file-t09",
    )
    v_file = broker.validate_plan(plan_file)
    b_file = ledger.stage_batch(plan_file, v_file)

    commit_res = ledger.commit_batch(b_file, _user_proof(plan_file.plan_id))
    assert commit_res.status == "VERIFIED"
    moved_path = config.canonical_destinations["dev_errors"] / "2026-12-07_cuda_oom.png"
    assert str(moved_path) in platform._entries
    assert str(src_file) not in platform._entries
    assert platform.stat_identity(moved_path).finder_tags == ["Existing", "DevError"]

    undo_res = ledger.undo_batch(b_file)
    assert undo_res.status == "ROLLED_BACK"
    assert undo_res.restored_count == 1
    assert undo_res.conflicts == []
    assert str(src_file) in platform._entries
    assert platform.stat_identity(src_file).finder_tags == ["Existing"]

    # Part B: W3 Directory quarantine_move -> L3 second_factor_checked -> Undo restores directory
    cache_dir = config.w3_diagnostic_roots[0] / "xcode_derived_cache"
    a_dir = platform.seed_file(cache_dir, is_directory=True, content=b"")
    plan_q = _plan(
        [_action_from_anchor(a_dir, op="quarantine_move", entry_kind="directory", destination_root_id=None)],
        plan_id="plan-w3-dir-t09",
        tier="L3",
    )
    v_q = broker.validate_plan(plan_q)
    assert v_q.effective_autonomy_tier == "L3"
    b_q = ledger.stage_batch(plan_q, v_q)

    # Without second_factor_checked -> rejected
    with pytest.raises(PolicyDeniedError):
        ledger.commit_batch(b_q, _user_proof(plan_q.plan_id, second_factor=False))

    # With second_factor_checked=True -> moved into $DAHRI_DATA_DIR/quarantine/<batch_id>/<entry_id>/<basename>
    q_commit = ledger.commit_batch(b_q, _user_proof(plan_q.plan_id, second_factor=True))
    assert q_commit.status == "VERIFIED"
    q_entry = q_commit.entries[0]
    assert q_entry.entry_kind == "directory"
    assert q_entry.post_path is not None
    assert str(config.quarantine_dir / b_q / q_entry.entry_id / "xcode_derived_cache") == q_entry.post_path
    assert q_entry.post_path in platform._entries
    assert str(cache_dir) not in platform._entries

    # Undo restores W3 directory cleanly
    q_undo = ledger.undo_batch(b_q)
    assert q_undo.status == "ROLLED_BACK"
    assert q_undo.restored_count == 1
    assert str(cache_dir) in platform._entries
    assert q_entry.post_path not in platform._entries


# ---------------------------------------------------------------------------
# T11: Atomic COMMITTING CAS Prevents Double-Click Race
# ---------------------------------------------------------------------------
def test_t11_atomic_committing_cas_blocks_double_commit(tmp_path: Path) -> None:
    config, db, platform, broker, ledger = _make_env(tmp_path)
    src = config.w1_managed_roots[0] / "slide.png"
    anchor = platform.seed_file(src, content=b"slide-bytes")

    plan = _plan([_action_from_anchor(anchor, op="write_tags", destination_root_id=None, finder_tags=["Course"])], plan_id="plan-cas", tier="L1")
    verdict = broker.validate_plan(plan)
    batch_id = ledger.stage_batch(plan, verdict)

    # Simulate an in-flight worker already holding COMMITTING state
    with db.write_transaction() as conn:
        conn.execute("UPDATE action_batches SET status = 'COMMITTING' WHERE batch_id = ?", (batch_id,))

    with pytest.raises(BatchAlreadyCommittingError) as exc_info:
        ledger.commit_batch(batch_id)
    assert exc_info.value.http_status == 409
    assert exc_info.value.code == "E_BATCH_ALREADY_COMMITTING"


# ---------------------------------------------------------------------------
# T12 & T24: SIGKILL 3-Case Startup Reconciliation & NEEDS_REVIEW Lock
# ---------------------------------------------------------------------------
def test_t12_and_t24_sigkill_reconcile_three_cases_and_lock(tmp_path: Path) -> None:
    config, db, platform, broker, _ = _make_env(tmp_path)

    class _SimulatedSigkill(RuntimeError):
        pass

    def _stage_and_crash_after_tx1(
        ledger_obj: TransactionalLedger,
        plan: ActionBatchPlan,
    ) -> str:
        verdict = broker.validate_plan(plan)
        bid = ledger_obj.stage_batch(plan, verdict)
        with pytest.raises(_SimulatedSigkill):
            ledger_obj.commit_batch(bid, _user_proof(plan.plan_id))
        return bid

    def _boom(_bid: str) -> None:
        raise _SimulatedSigkill("SIGKILL between Tx1 and OS IPC")

    crashing_ledger = TransactionalLedger(
        db=db, platform=platform, policy=broker, config=config, after_tx1_hook=_boom
    )

    # Case 1: Crash BEFORE OS move (source untouched at pre_path) -> ROLLED_BACK
    f1 = config.w1_managed_roots[0] / "case1.png"
    a1 = platform.seed_file(f1, content=b"case1-data")
    b1 = _stage_and_crash_after_tx1(
        crashing_ledger,
        _plan([_action_from_anchor(a1, op="move_rename", destination_root_id="courses", new_basename="case1_dst.png")], plan_id="p-c1"),
    )

    # Case 2: Crash AFTER OS move succeeded (target exists matching inode & hash) -> VERIFIED
    f2 = config.w1_managed_roots[0] / "case2.png"
    a2 = platform.seed_file(f2, content=b"case2-data")
    b2 = _stage_and_crash_after_tx1(
        crashing_ledger,
        _plan([_action_from_anchor(a2, op="move_rename", destination_root_id="courses", new_basename="case2_dst.png")], plan_id="p-c2"),
    )
    # Simulate OS move having completed right before SIGKILL
    dst2 = config.canonical_destinations["courses"] / "case2_dst.png"
    entry2 = platform._entries.pop(str(f2))
    entry2.path = dst2
    platform._entries[str(dst2)] = entry2

    # Case 3: Ambiguous post-crash state (tag_and_move_rename moved, but tags missing!) -> NEEDS_REVIEW
    f3 = config.w1_managed_roots[0] / "case3.png"
    a3 = platform.seed_file(f3, content=b"case3-data")
    b3 = _stage_and_crash_after_tx1(
        crashing_ledger,
        _plan(
            [_action_from_anchor(a3, op="tag_and_move_rename", destination_root_id="courses", new_basename="case3_dst.png", finder_tags=["MustExist"])],
            plan_id="p-c3",
        ),
    )
    dst3 = config.canonical_destinations["courses"] / "case3_dst.png"
    entry3 = platform._entries.pop(str(f3))
    entry3.path = dst3
    # Deliberately omit "MustExist" tag to simulate crash mid-composite op
    platform._entries[str(dst3)] = entry3

    # Restart clean ledger and run reconcile_on_startup()
    fresh_ledger = TransactionalLedger(db=db, platform=platform, policy=broker, config=config)
    report = fresh_ledger.reconcile_on_startup()

    assert report.checked_batches == 3
    assert b1 in report.rolled_back_ids
    assert b2 in report.verified_ids
    assert b3 in report.needs_review_ids

    # Case 1 remained untouched on disk (never auto-re-run)
    assert str(f1) in platform._entries
    assert fresh_ledger.get_batch_status(b1) == "ROLLED_BACK"

    # Case 2 populated post_* and can be undone cleanly
    e2 = fresh_ledger.get_batch_entries(b2)[0]
    assert e2.state == "VERIFIED"
    assert e2.post_path == str(dst2)
    assert e2.post_inode == a2.inode
    assert fresh_ledger.undo_batch(b2).status == "ROLLED_BACK"

    # T24: Case 3 locked in NEEDS_REVIEW -> blocks auto-re-execution!
    assert fresh_ledger.get_batch_status(b3) == "NEEDS_REVIEW"
    with pytest.raises(PolicyDeniedError):
        fresh_ledger.commit_batch(b3, _user_proof("p-c3"))


# ---------------------------------------------------------------------------
# T13 & T14: Undo Path Collision & Undo Hash Mismatch Safe Aborts
# ---------------------------------------------------------------------------
def test_t13_undo_path_collision_never_overwrites_new_file(tmp_path: Path) -> None:
    config, _, platform, broker, ledger = _make_env(tmp_path)
    src = config.w1_managed_roots[0] / "report.pdf"
    a_src = platform.seed_file(src, content=b"original-pdf")
    plan = _plan([_action_from_anchor(a_src, op="move_rename", destination_root_id="papers_ref", new_basename="report_2026.pdf")], plan_id="p-t13")
    bid = ledger.stage_batch(plan, broker.validate_plan(plan))
    assert ledger.commit_batch(bid, _user_proof(plan.plan_id)).status == "VERIFIED"

    # User creates a brand new file at original src path!
    platform.seed_file(src, content=b"brand-new-user-file")

    undo_res = ledger.undo_batch(bid)
    assert undo_res.status == "NEEDS_REVIEW"
    assert undo_res.restored_count == 0
    assert any(SUBCODE_UNDO_PATH_COLLISION in c for c in undo_res.conflicts)
    # Brand-new file at original path is 100% untouched!
    assert platform._entries[str(src)].content == b"brand-new-user-file"


def test_t14_undo_hash_mismatch_aborts_on_external_edit(tmp_path: Path) -> None:
    config, _, platform, broker, ledger = _make_env(tmp_path)
    src = config.w1_managed_roots[0] / "draft.md"
    a_src = platform.seed_file(src, content=b"v1-draft")
    plan = _plan([_action_from_anchor(a_src, op="move_rename", destination_root_id="projects", new_basename="draft_moved.md")], plan_id="p-t14")
    bid = ledger.stage_batch(plan, broker.validate_plan(plan))
    commit_res = ledger.commit_batch(bid, _user_proof(plan.plan_id))
    assert commit_res.status == "VERIFIED"

    moved_path = commit_res.entries[0].post_path
    assert moved_path is not None
    # User externally edits the moved file
    platform._entries[moved_path].content = b"v2-user-edited-draft"

    undo_res = ledger.undo_batch(bid)
    assert undo_res.status == "NEEDS_REVIEW"
    assert undo_res.restored_count == 0
    assert any(SUBCODE_UNDO_HASH_MISMATCH in c for c in undo_res.conflicts)
    assert moved_path in platform._entries
    assert platform._entries[moved_path].content == b"v2-user-edited-draft"


# ---------------------------------------------------------------------------
# Code-Review Fixes: UNDOING Crash Reconciliation & Full Undo Precheck / post_tags Drift
# ---------------------------------------------------------------------------
def test_undoing_crash_reconciliation_truth_table(tmp_path: Path) -> None:
    config, db, platform, broker, ledger = _make_env(tmp_path)

    # Case A: Batch stuck in UNDOING where OS undo already moved file back to pre_path -> ROLLED_BACK
    f_a = config.w1_managed_roots[0] / "undo_done.png"
    a_a = platform.seed_file(f_a, content=b"undo-done-bytes")
    p_a = _plan(
        [_action_from_anchor(a_a, op="move_rename", destination_root_id="courses", new_basename="undo_done_dst.png")],
        plan_id="p-undo-a",
    )
    b_a = ledger.stage_batch(p_a, broker.validate_plan(p_a))
    res_a = ledger.commit_batch(b_a, _user_proof(p_a.plan_id))
    assert res_a.status == "VERIFIED"
    dst_a = res_a.entries[0].post_path
    assert dst_a is not None
    # Simulate OS undo finished right before SIGKILL, leaving batch in UNDOING + entry VERIFIED
    e_a = platform._entries.pop(dst_a)
    e_a.path = f_a
    platform._entries[str(f_a)] = e_a
    with db.write_transaction() as conn:
        conn.execute("UPDATE action_batches SET status = 'UNDOING' WHERE batch_id = ?", (b_a,))

    # Case B: Batch stuck in UNDOING where file is STILL at post_path (undo never started) -> NEEDS_REVIEW (never VERIFIED!)
    f_b = config.w1_managed_roots[0] / "undo_not_started.png"
    a_b = platform.seed_file(f_b, content=b"undo-pending-bytes")
    p_b = _plan(
        [_action_from_anchor(a_b, op="move_rename", destination_root_id="courses", new_basename="undo_pending_dst.png")],
        plan_id="p-undo-b",
    )
    b_b = ledger.stage_batch(p_b, broker.validate_plan(p_b))
    res_b = ledger.commit_batch(b_b, _user_proof(p_b.plan_id))
    assert res_b.status == "VERIFIED"
    with db.write_transaction() as conn:
        conn.execute("UPDATE action_batches SET status = 'UNDOING' WHERE batch_id = ?", (b_b,))

    # Case C: Batch stuck in UNDOING where file vanished (ambiguous) -> NEEDS_REVIEW
    f_c = config.w1_managed_roots[0] / "undo_missing.png"
    a_c = platform.seed_file(f_c, content=b"undo-missing-bytes")
    p_c = _plan(
        [_action_from_anchor(a_c, op="move_rename", destination_root_id="courses", new_basename="undo_missing_dst.png")],
        plan_id="p-undo-c",
    )
    b_c = ledger.stage_batch(p_c, broker.validate_plan(p_c))
    res_c = ledger.commit_batch(b_c, _user_proof(p_c.plan_id))
    assert res_c.entries[0].post_path is not None
    platform._entries.pop(res_c.entries[0].post_path)
    with db.write_transaction() as conn:
        conn.execute("UPDATE action_batches SET status = 'UNDOING' WHERE batch_id = ?", (b_c,))

    report = ledger.reconcile_on_startup()
    assert report.checked_batches == 3
    assert b_a in report.rolled_back_ids
    assert ledger.get_batch_status(b_a) == "ROLLED_BACK"
    assert ledger.get_batch_entries(b_a)[0].state == "ROLLED_BACK"

    # Case B: entry kept VERIFIED, parent batch MUST be NEEDS_REVIEW (never silently VERIFIED!)
    assert b_b in report.needs_review_ids
    assert b_b not in report.verified_ids
    assert ledger.get_batch_status(b_b) == "NEEDS_REVIEW"
    assert ledger.get_batch_entries(b_b)[0].state == "VERIFIED"

    # Case C: both entry and batch NEEDS_REVIEW
    assert b_c in report.needs_review_ids
    assert ledger.get_batch_status(b_c) == "NEEDS_REVIEW"
    assert ledger.get_batch_entries(b_c)[0].state == "NEEDS_REVIEW"


def test_undo_full_precheck_and_post_tags_drift_aborts_before_any_mutation(tmp_path: Path) -> None:
    config, _, platform, broker, ledger = _make_env(tmp_path)

    # 2-file batch: file 1 stays clean, file 2 has Finder post_tags externally altered
    f1 = config.w1_managed_roots[0] / "clean_one.png"
    f2 = config.w1_managed_roots[0] / "drifted_tags.png"
    a1 = platform.seed_file(f1, content=b"clean-1")
    a2 = platform.seed_file(f2, content=b"drifted-2")

    plan = _plan(
        [
            _action_from_anchor(
                a1,
                action_id="a1",
                op="tag_and_move_rename",
                destination_root_id="courses",
                new_basename="clean_one_moved.png",
                finder_tags=["DAS6035"],
            ),
            _action_from_anchor(
                a2,
                action_id="a2",
                op="tag_and_move_rename",
                destination_root_id="courses",
                new_basename="drifted_tags_moved.png",
                finder_tags=["DAS6035"],
            ),
        ],
        plan_id="p-precheck-tags",
    )
    bid = ledger.stage_batch(plan, broker.validate_plan(plan))
    commit_res = ledger.commit_batch(bid, _user_proof(plan.plan_id))
    assert commit_res.status == "VERIFIED"

    moved_1 = commit_res.entries[0].post_path
    moved_2 = commit_res.entries[1].post_path
    assert moved_1 is not None and moved_2 is not None

    # Externally mutate Finder tags on entry 2 after apply
    platform._entries[moved_2].finder_tags = ["UserCustomTag"]

    undo_res = ledger.undo_batch(bid)
    assert undo_res.status == "NEEDS_REVIEW"
    assert undo_res.restored_count == 0
    assert any(SUBCODE_UNDO_HASH_MISMATCH in c and "post_tags" in c for c in undo_res.conflicts)
    # CRITICAL: File 1 was NOT mutated on disk because pre-check aborted before ANY OS rollback!
    assert moved_1 in platform._entries
    assert str(f1) not in platform._entries
    assert moved_2 in platform._entries


# ---------------------------------------------------------------------------
# ADR-0010 Wave 2A: Tag-Aware RenameOp, Extension/Self-Rename/PII Guards,
# Diagnostic Root Validation, TTL Quarantine, Active-Git & .pkg Guards
# ---------------------------------------------------------------------------
@pytest.mark.skip(reason="Screenshot organization tests are paused")
@pytest.mark.usefixtures("enable_screenshots")
def test_tag_aware_rename_commit_undo_and_tag_preservation(tmp_path: Path) -> None:
    config, _, platform, broker, ledger = _make_env(tmp_path)
    src = config.w1_managed_roots[0] / "스크린샷 2026-12-08.png"
    anchor = platform.seed_file(src, content=b"png-err", finder_tags=["ExistingTag"])

    # 1. Tag-bearing rename -> updates basename AND tags in same folder; Undo restores BOTH
    plan_tagged = _plan(
        [
            _action_from_anchor(
                anchor,
                op="rename",
                destination_root_id=None,
                new_basename="2026-12-08_오류캡처_CUDA-OOM.png",
                finder_tags=["DevError", "오류캡처"],
            )
        ],
        plan_id="plan-rename-tagged",
    )
    verdict = broker.validate_plan(plan_tagged)
    assert verdict.decision == "REQUIRE_APPROVAL"
    assert verdict.effective_autonomy_tier == "L2"

    bid = ledger.stage_batch(plan_tagged, verdict)
    commit_res = ledger.commit_batch(bid, _user_proof(plan_tagged.plan_id))
    assert commit_res.status == "VERIFIED"

    dst = config.w1_managed_roots[0] / "2026-12-08_오류캡처_CUDA-OOM.png"
    assert str(dst) in platform._entries
    assert str(src) not in platform._entries
    assert platform.stat_identity(dst).finder_tags == ["DevError", "오류캡처"]
    assert commit_res.entries[0].pre_tags == ["ExistingTag"]
    assert commit_res.entries[0].intended_tags == ["DevError", "오류캡처"]
    assert commit_res.entries[0].post_tags == ["DevError", "오류캡처"]

    undo_res = ledger.undo_batch(bid)
    assert undo_res.status == "ROLLED_BACK"
    assert undo_res.restored_count == 1
    assert str(src) in platform._entries
    assert str(dst) not in platform._entries
    assert platform.stat_identity(src).finder_tags == ["ExistingTag"]

    # 2. Rename with empty finder_tags preserves existing Finder tags (RenameOp.tags=None)
    anchor2 = platform.stat_identity(src)
    plan_preserve = _plan(
        [
            _action_from_anchor(
                anchor2,
                op="rename",
                destination_root_id=None,
                new_basename="2026-12-08_화면캡처_정리.png",
                finder_tags=[],
            )
        ],
        plan_id="plan-rename-preserve",
    )
    bid2 = ledger.stage_batch(plan_preserve, broker.validate_plan(plan_preserve))
    commit_res2 = ledger.commit_batch(bid2, _user_proof(plan_preserve.plan_id))
    assert commit_res2.status == "VERIFIED"
    dst2 = config.w1_managed_roots[0] / "2026-12-08_화면캡처_정리.png"
    assert platform.stat_identity(dst2).finder_tags == ["ExistingTag"]
    assert commit_res2.entries[0].intended_tags == ["ExistingTag"]

    # 3. InMemoryFakePlatformAdapter supports case-only same-inode APFS rename without self-collision
    st_case = platform.stat_identity(dst2)
    case_dst = config.w1_managed_roots[0] / "2026-12-08_화면캡처_정리.PNG"
    case_res = platform.apply_file_op(
        RenameOp(src=str(dst2), dst=str(case_dst), tags=["CaseTag"]),
        expected_anchor=st_case,
    )
    assert case_res.ok is True
    assert case_res.post_path == str(case_dst)
    assert case_res.post_tags == ["CaseTag"]


def test_rename_crash_reconciliation_and_undoing_tag_checks(tmp_path: Path) -> None:
    config, db, platform, broker, _ = _make_env(tmp_path)

    class _Crash(RuntimeError):
        pass

    crashing = TransactionalLedger(
        db=db,
        platform=platform,
        policy=broker,
        config=config,
        after_tx1_hook=lambda _b: (_ for _ in ()).throw(_Crash("boom")),
    )

    # Case 2a: Renamed AND tags written before SIGKILL -> VERIFIED
    f_ok = config.w1_managed_roots[0] / "r_ok.png"
    a_ok = platform.seed_file(f_ok, content=b"ok", finder_tags=["Pre"])
    p_ok = _plan(
        [
            _action_from_anchor(
                a_ok,
                op="rename",
                destination_root_id=None,
                new_basename="r_ok_clean.png",
                finder_tags=["Post"],
            )
        ],
        plan_id="p-ren-ok",
    )
    b_ok = crashing.stage_batch(p_ok, broker.validate_plan(p_ok))
    with pytest.raises(_Crash):
        crashing.commit_batch(b_ok, _user_proof(p_ok.plan_id))
    dst_ok = config.w1_managed_roots[0] / "r_ok_clean.png"
    e_ok = platform._entries.pop(str(f_ok))
    e_ok.path = dst_ok
    e_ok.finder_tags = ["Post"]
    platform._entries[str(dst_ok)] = e_ok

    # Case 2b: Renamed WITHOUT expected tags before SIGKILL -> NEEDS_REVIEW
    f_miss = config.w1_managed_roots[0] / "r_miss.png"
    a_miss = platform.seed_file(f_miss, content=b"miss", finder_tags=["Pre"])
    p_miss = _plan(
        [
            _action_from_anchor(
                a_miss,
                op="rename",
                destination_root_id=None,
                new_basename="r_miss_clean.png",
                finder_tags=["MustHave"],
            )
        ],
        plan_id="p-ren-miss",
    )
    b_miss = crashing.stage_batch(p_miss, broker.validate_plan(p_miss))
    with pytest.raises(_Crash):
        crashing.commit_batch(b_miss, _user_proof(p_miss.plan_id))
    dst_miss = config.w1_managed_roots[0] / "r_miss_clean.png"
    e_miss = platform._entries.pop(str(f_miss))
    e_miss.path = dst_miss
    platform._entries[str(dst_miss)] = e_miss  # tags still ["Pre"] != ["MustHave"]

    # Case UNDOING: Renamed back to pre_path WITHOUT restoring pre_tags -> NEEDS_REVIEW
    clean_ledger = TransactionalLedger(db=db, platform=platform, policy=broker, config=config)
    f_u = config.w1_managed_roots[0] / "r_undo.png"
    a_u = platform.seed_file(f_u, content=b"undo", finder_tags=["PreTag"])
    p_u = _plan(
        [
            _action_from_anchor(
                a_u,
                op="rename",
                destination_root_id=None,
                new_basename="r_undo_clean.png",
                finder_tags=["NewTag"],
            )
        ],
        plan_id="p-ren-undo",
    )
    b_u = clean_ledger.stage_batch(p_u, broker.validate_plan(p_u))
    assert clean_ledger.commit_batch(b_u, _user_proof(p_u.plan_id)).status == "VERIFIED"
    dst_u = config.w1_managed_roots[0] / "r_undo_clean.png"
    e_u = platform._entries.pop(str(dst_u))
    e_u.path = f_u
    # Deliberately leave finder_tags as ["NewTag"] instead of ["PreTag"]
    platform._entries[str(f_u)] = e_u
    with db.write_transaction() as conn:
        conn.execute("UPDATE action_batches SET status = 'UNDOING' WHERE batch_id = ?", (b_u,))

    report = clean_ledger.reconcile_on_startup()
    assert b_ok in report.verified_ids
    assert b_miss in report.needs_review_ids
    assert b_u in report.needs_review_ids


def test_rename_policy_guards_ext_spoof_self_rename_pii_and_active_rule(tmp_path: Path) -> None:
    config, _, platform, broker, _ = _make_env(tmp_path)
    src = config.w1_managed_roots[0] / "capture.png"
    anchor = platform.seed_file(src, content=b"img-bytes")

    # 1. Extension spoof (.png -> .sh) denied
    v_ext = broker.validate_plan(
        _plan(
            [_action_from_anchor(anchor, op="rename", destination_root_id=None, new_basename="capture.sh")],
            plan_id="p-ext-spoof",
        )
    )
    assert v_ext.decision == "DENY"
    assert "E_POLICY_DENIED" in v_ext.denial_codes

    # 2. Case-only self-rename (capture.png -> CAPTURE.PNG) denied to prevent RENAME_EXCL EEXIST
    v_self = broker.validate_plan(
        _plan(
            [_action_from_anchor(anchor, op="rename", destination_root_id=None, new_basename="CAPTURE.PNG")],
            plan_id="p-self-case",
        )
    )
    assert v_self.decision == "DENY"
    assert SUBCODE_PATH_COLLISION in v_self.denial_codes

    # 3. Subpath or destination_root_id on rename denied
    v_sub = broker.validate_plan(
        _plan(
            [
                _action_from_anchor(
                    anchor,
                    op="rename",
                    destination_root_id=None,
                    relative_subpath="sub",
                    new_basename="capture_clean.png",
                )
            ],
            plan_id="p-ren-subpath",
        )
    )
    assert v_sub.decision == "DENY"

    # 4. PII file hard-denies rename & tag_and_move_rename (write_tags stays L2 REQUIRE_APPROVAL)
    pii_obs = ArtifactObservation(
        anchor=anchor,
        ext=".png",
        uttype="public.png",
        perception_tier=1,
        ocr_text="주민등록번호 900101-1234567",
        contains_pii=True,
        pii_reasons=["KR_RRN"],
        observed_at=datetime.now(UTC),
    )
    v_pii_rename = broker.validate_plan(
        _plan(
            [_action_from_anchor(anchor, op="rename", destination_root_id=None, new_basename="clean.png")],
            plan_id="p-pii-ren",
        ),
        observations=[pii_obs],
    )
    assert v_pii_rename.decision == "DENY"
    assert "E_POLICY_DENIED" in v_pii_rename.denial_codes

    v_pii_move = broker.validate_plan(
        _plan(
            [
                _action_from_anchor(
                    anchor,
                    op="tag_and_move_rename",
                    destination_root_id="receipts_admin",
                    new_basename="clean.png",
                    finder_tags=["PII"],
                )
            ],
            plan_id="p-pii-move",
        ),
        observations=[pii_obs],
    )
    assert v_pii_move.decision == "DENY"

    # 5. Active graduated "rename" rule unlocks L1 ALLOW_AUTO
    rename_rule = ActiveYamlRule(
        rule_id="rule-rename-err",
        status="ACTIVE",
        spec=RuleSpec(
            rule_id="rule-rename-err",
            match_ext=["png"],
            match_ocr_any=["Traceback"],
            action_op="rename",
            action_tags=["오류캡처"],
            destination_root_id=None,
            relative_subpath=None,
            rename_template="{YYYY-MM-DD}_{주제}_{핵심요약}",
        ),
        yaml_preview="action:\n  op: rename\n",
    )
    v_rule = broker.validate_plan(
        _plan(
            [
                _action_from_anchor(
                    anchor,
                    op="rename",
                    destination_root_id=None,
                    new_basename="2026-12-08_오류캡처_Traceback.png",
                    finder_tags=["오류캡처"],
                    rule_match_id="rule-rename-err",
                )
            ],
            plan_id="p-ren-rule",
            tier="L1",
            routing="DIRECT_RULE",
        ),
        active_rules=[rename_rule],
    )
    assert v_rule.decision == "ALLOW_AUTO"
    assert v_rule.effective_autonomy_tier == "L1"


def test_validate_diagnostic_root_allows_project_parents_and_caches_blocks_sacred(tmp_path: Path) -> None:
    config, _, _, broker, _ = _make_env(tmp_path)

    # 1. User directory containing a project subfolder (.git + package.json) -> ALLOWED for W3
    projects_dir = tmp_path / "Projects"
    sub_repo = projects_dir / "my-app"
    (sub_repo / ".git").mkdir(parents=True)
    (sub_repo / "package.json").write_text("{}", encoding="utf-8")

    status = broker.validate_diagnostic_root(projects_dir)
    assert status.exists is True
    assert status.file_count == 1
    assert Path(status.path).name == "Projects"

    # 2. ~/Library/Developer/Xcode/DerivedData and ~/Library/Caches/... -> ALLOWED
    dd_status = broker.validate_diagnostic_root("~/Library/Developer/Xcode/DerivedData")
    assert dd_status.path.endswith("DerivedData")
    cache_status = broker.validate_diagnostic_root("~/Library/Caches/Homebrew")
    assert cache_status.path.endswith("Homebrew")

    # 3. Hard-denied roots: /, $HOME, /System, /Library, ~/Library, data_dir, blocked segments, bundles, symlink
    blocked_paths: list[str | Path] = [
        "/",
        Path.home(),
        "/System",
        "/Library",
        "~/Library",
        config.data_dir,
        "~/Library/Keychains",
        "~/Library/Mail",
        sub_repo / ".git",
        tmp_path / "Evil.app",
        tmp_path / "Demo.xcodeproj",
    ]
    for bad in blocked_paths:
        with pytest.raises(PolicyDeniedError):
            broker.validate_diagnostic_root(bad)

    # Symlink -> PolicyDeniedError
    sym_root = tmp_path / "sym_projects"
    sym_root.symlink_to(projects_dir)
    with pytest.raises(PolicyDeniedError):
        broker.validate_diagnostic_root(sym_root)

    # Regular file -> ValidationDahriError
    regular_file = tmp_path / "not_a_dir.txt"
    regular_file.write_text("hi", encoding="utf-8")
    with pytest.raises(ValidationDahriError):
        broker.validate_diagnostic_root(regular_file)


def test_ttl_expired_w1_capture_quarantine_and_undo(tmp_path: Path) -> None:
    config, db, platform, broker, ledger = _make_env(tmp_path)
    otp_file = config.w1_managed_roots[0] / "otp_capture.png"
    anchor = platform.seed_file(otp_file, content=b"otp-123456-png")

    expired_iso = (datetime.now(UTC) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO files (
                file_id, volume_uuid, inode, sha256_head64k, current_path, basename_nfc,
                ext, uttype, size_bytes, mtime_ns, contains_pii, ttl_expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                "file-otp-1",
                anchor.volume_uuid,
                anchor.inode,
                anchor.sha256_head64k,
                str(otp_file),
                otp_file.name,
                ".png",
                "public.png",
                anchor.size_bytes,
                anchor.mtime_ns,
                expired_iso,
            ),
        )

    action = _action_from_anchor(
        anchor,
        op="quarantine_move",
        destination_root_id=None,
    ).model_copy(update={"source_file_id": "file-otp-1"})
    plan = _plan([action], plan_id="plan-ttl-otp", tier="L3")

    # Without ephemeral_expired_paths -> DENIED (w1_managed_roots not allowed for normal quarantine)
    assert broker.validate_plan(plan, pii_paths=[otp_file]).decision == "DENY"

    # With verified ephemeral_expired_paths -> ALLOWED at L3 even when contains_pii=True!
    verdict = broker.validate_plan(
        plan,
        pii_paths=[otp_file],
        ephemeral_expired_paths=[otp_file],
    )
    assert verdict.decision == "REQUIRE_APPROVAL"
    assert verdict.effective_autonomy_tier == "L3"
    assert verdict.additional_confirmation_required is True

    # TransactionalLedger.commit_batch auto-loads expired TTL rows from SQLite and commits cleanly!
    bid = ledger.stage_batch(plan, verdict)
    commit_res = ledger.commit_batch(bid, _user_proof(plan.plan_id, second_factor=True))
    assert commit_res.status == "VERIFIED"
    assert str(otp_file) not in platform._entries

    # Undo restores expired capture back to w1_managed_roots
    undo_res = ledger.undo_batch(bid)
    assert undo_res.status == "ROLLED_BACK"
    assert str(otp_file) in platform._entries

    # Expired file inside sample_inbox_dir is STILL denied!
    sample_file = config.sample_inbox_dir / "sample_otp.png"
    a_sample = platform.seed_file(sample_file, content=b"sample-otp")
    v_sample = broker.validate_plan(
        _plan([_action_from_anchor(a_sample, op="quarantine_move", destination_root_id=None)], plan_id="p-sample-q", tier="L3"),
        ephemeral_expired_paths=[sample_file],
    )
    assert v_sample.decision == "DENY"


def _init_git_repo(repo_dir: Path, *, days_ago: int, dirty: bool = False) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", str(repo_dir)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "test@dahri.local"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "Dahri Test"], check=True)
    (repo_dir / "package.json").write_text('{"name":"demo"}\n', encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "package.json"], check=True)
    commit_dt = (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        "GIT_AUTHOR_DATE": commit_dt,
        "GIT_COMMITTER_DATE": commit_dt,
    }
    subprocess.run(
        ["git", "-C", str(repo_dir), "commit", "-m", "init"],
        check=True,
        capture_output=True,
        env=env,
    )
    if dirty:
        (repo_dir / "untracked.ts").write_text("export const x = 1;\n", encoding="utf-8")


def test_w3_quarantine_stale_vs_active_git_node_modules_deadlines_and_pkg(tmp_path: Path) -> None:
    config, _, platform, _, _ = _make_env(tmp_path)
    due_soon = (date.today() + timedelta(days=3)).isoformat()
    cfg = config.model_copy(
        update={
            "deadlines": [
                DeadlineSpec(course="DAS6035", title="final", due_date=due_soon),
            ]
        }
    )
    broker = PolicyBroker(platform=platform, config=cfg)
    w3_dl = cfg.w3_diagnostic_roots[2]

    # 1. Stale clean Git repo (>14d) with package.json -> node_modules ALLOWED for quarantine_move
    stale_repo = w3_dl / "old_web_app"
    _init_git_repo(stale_repo, days_ago=30, dirty=False)
    stale_nm = stale_repo / "node_modules"
    stale_nm.mkdir()
    a_stale_nm = platform.seed_file(stale_nm, is_directory=True, content=b"")
    v_stale = broker.validate_plan(
        _plan(
            [_action_from_anchor(a_stale_nm, op="quarantine_move", entry_kind="directory", destination_root_id=None)],
            plan_id="p-stale-nm",
            tier="L3",
        )
    )
    assert v_stale.decision == "REQUIRE_APPROVAL"
    assert v_stale.effective_autonomy_tier == "L3"

    # Manifest file itself (package.json) inside stale repo -> STILL HARD-DENIED!
    a_pkg_json = platform.seed_file(stale_repo / "package.json", content=b"{}")
    v_manifest = broker.validate_plan(
        _plan([_action_from_anchor(a_pkg_json, op="quarantine_move", destination_root_id=None)], plan_id="p-manifest", tier="L3")
    )
    assert v_manifest.decision == "DENY"
    assert "E_SACRED_FENCE" in v_manifest.denial_codes

    # 2. Active Git repo (recent commit) -> node_modules DENIED
    active_repo = w3_dl / "active_web_app"
    _init_git_repo(active_repo, days_ago=1, dirty=False)
    active_nm = active_repo / "node_modules"
    active_nm.mkdir()
    a_active_nm = platform.seed_file(active_nm, is_directory=True, content=b"")
    v_active = broker.validate_plan(
        _plan(
            [_action_from_anchor(a_active_nm, op="quarantine_move", entry_kind="directory", destination_root_id=None)],
            plan_id="p-active-nm",
            tier="L3",
        )
    )
    assert v_active.decision == "DENY"
    assert "E_SACRED_FENCE" in v_active.denial_codes

    # 3. Corrupt/0-commit Git repo -> fail-closed DENIED
    broken_repo = w3_dl / "broken_git_app"
    (broken_repo / ".git").mkdir(parents=True)
    broken_nm = broken_repo / "node_modules"
    broken_nm.mkdir()
    a_broken_nm = platform.seed_file(broken_nm, is_directory=True, content=b"")
    v_broken = broker.validate_plan(
        _plan(
            [_action_from_anchor(a_broken_nm, op="quarantine_move", entry_kind="directory", destination_root_id=None)],
            plan_id="p-broken-nm",
            tier="L3",
        )
    )
    assert v_broken.decision == "DENY"
    assert "E_SACRED_FENCE" in v_broken.denial_codes

    # 4. Upcoming deadline (<=7d) -> node_modules DENIED
    dl_repo = w3_dl / "DAS6035_project"
    _init_git_repo(dl_repo, days_ago=30, dirty=False)
    dl_nm = dl_repo / "node_modules"
    dl_nm.mkdir()
    a_dl_nm = platform.seed_file(dl_nm, is_directory=True, content=b"")
    v_dl = broker.validate_plan(
        _plan(
            [_action_from_anchor(a_dl_nm, op="quarantine_move", entry_kind="directory", destination_root_id=None)],
            plan_id="p-dl-nm",
            tier="L3",
        )
    )
    assert v_dl.decision == "DENY"
    assert "E_SACRED_FENCE" in v_dl.denial_codes

    # 5. Personal file in W3 root -> DENIED
    personal_pdf = w3_dl / "tax_report_2026.pdf"
    a_personal = platform.seed_file(personal_pdf, content=b"%PDF-1.4")
    v_personal = broker.validate_plan(
        _plan([_action_from_anchor(a_personal, op="quarantine_move", destination_root_id=None)], plan_id="p-personal", tier="L3")
    )
    assert v_personal.decision == "DENY"

    # 6. .pkg installer exempt from is_package_or_bundle ONLY for quarantine_move; .app still DENIED
    pkg_file = w3_dl / "DockerDesktop.pkg"
    a_pkg = platform.seed_file(pkg_file, content=b"xar-pkg", is_package_or_bundle=True)
    v_pkg = broker.validate_plan(
        _plan([_action_from_anchor(a_pkg, op="quarantine_move", destination_root_id=None)], plan_id="p-pkg", tier="L3")
    )
    assert v_pkg.decision == "REQUIRE_APPROVAL"
    assert v_pkg.effective_autonomy_tier == "L3"

    app_bundle = w3_dl / "MyTool.app"
    a_app = platform.seed_file(app_bundle, is_directory=True, is_package_or_bundle=True, content=b"")
    v_app = broker.validate_plan(
        _plan([_action_from_anchor(a_app, op="quarantine_move", entry_kind="directory", destination_root_id=None)], plan_id="p-app", tier="L3")
    )
    assert v_app.decision == "DENY"
    assert "E_SACRED_FENCE" in v_app.denial_codes

    nested_pkg = w3_dl / "MyTool.app" / "Contents" / "inner.pkg"
    a_nested_pkg = platform.seed_file(nested_pkg, content=b"xar", is_package_or_bundle=True)
    v_nested_pkg = broker.validate_plan(
        _plan([_action_from_anchor(a_nested_pkg, op="quarantine_move", destination_root_id=None)], plan_id="p-nested-pkg", tier="L3")
    )
    assert v_nested_pkg.decision == "DENY"
    assert "E_SACRED_FENCE" in v_nested_pkg.denial_codes


