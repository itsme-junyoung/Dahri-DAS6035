"""Unit tests for Wave 0 Proactive Storage Steward contracts, store, copy_ko, security helpers & API stubs."""

from __future__ import annotations

import os
import socket
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dahri_core.api.app import _sanitize_bootstrap_next, create_app
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import (
    CANONICAL_ERROR_CODES,
    SUBCODE_INSIGHT_ACTION_INVALID,
    SUBCODE_RECIPE_BINARY_UNTRUSTED,
    SUBCODE_RECIPE_NONCE_INVALID,
    SUBCODE_RECIPE_PREVIEW_MISMATCH,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.observability.debug_log import scrub_sensitive_text
from dahri_core.policy.seatbelt import run_subprocess_killpg
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import (
    ChildSizeEntry,
    CleanupRunRecord,
    FileAnchorStat,
    InsightPayload,
    SampleDetailPayload,
    StewardConfig,
)
from dahri_core.steward import contracts as steward_contracts
from dahri_core.steward.contracts import (
    FakeClock,
    FakeCommandRunner,
    RawSample,
    RealCommandRunner,
    RecipeNonceStore,
    StewardStore,
    build_clean_cli_env,
    build_insight_fingerprint,
    compute_paths_digest,
    new_insight_id,
    new_sample_id,
    redact_command_output,
    resolve_local_docker_host,
    resolve_verified_binary,
    to_utc_iso,
)
from dahri_core.steward.copy_ko import (
    BUILTIN_SUBJECT_LABELS_KO,
    format_bytes_ko,
    josa,
    project_insight_item,
    render_churn_cycle_copy,
    render_cleanup_completed_copy,
    render_digest_copy,
    render_growth_spike_copy,
    render_recipe_preview_copy,
    render_routine_due_copy,
    render_volume_pressure_copy,
    subject_kind_from_id,
)
from dahri_core.steward.store import SqliteStewardStore

KST = timezone(timedelta(hours=9))


def _make_store(tmp_path: Path) -> SqliteStewardStore:
    db = Database(tmp_path / "db" / "dahri.sqlite3")
    db.apply_migrations()
    return SqliteStewardStore(db)


# --- 1. StewardStore: UTC Z, Compaction, Isolation, Deliveries, Actions & Routines ---


def test_store_samples_utc_ordering_isolation_compaction_and_downsampling(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    assert isinstance(store, StewardStore)

    now_utc = datetime(2026, 12, 11, 12, 0, 0, tzinfo=UTC)
    now_kst = now_utc.astimezone(KST)

    # Record samples from mixed tz inputs -> normalized to UTC Z
    samples = [
        # > 90d real sample (should be deleted)
        RawSample(
            id=new_sample_id(),
            subject_id="app:docker",
            measured_at=to_utc_iso(now_utc - timedelta(days=95)),
            bytes=10 * 1024**3,
            status="complete",
            method="docker_df",
        ),
        # > 90d synthetic sample (must NEVER be touched by real-only compact_samples)
        RawSample(
            id=new_sample_id(),
            subject_id="app:docker",
            measured_at=to_utc_iso(now_utc - timedelta(days=95)),
            bytes=99 * 1024**3,
            status="complete",
            method="synthetic",
        ),
        # 20d ago same UTC hour: low then peak -> only peak survives compaction
        RawSample(
            id="smp-20d-low",
            subject_id="app:docker",
            measured_at=to_utc_iso(now_utc - timedelta(days=20, minutes=40)),
            bytes=4 * 1024**3,
            status="complete",
            method="docker_df",
        ),
        RawSample(
            id="smp-20d-peak",
            subject_id="app:docker",
            measured_at=to_utc_iso(now_utc - timedelta(days=20, minutes=10)),
            bytes=12 * 1024**3,
            status="complete",
            method="docker_df",
        ),
        # Within 14d raw window (kept verbatim) + top_children capped to 5
        RawSample(
            id="smp-recent",
            subject_id="app:docker",
            measured_at=now_kst.isoformat(),
            bytes=18 * 1024**3,
            status="complete",
            method="docker_df",
            detail=SampleDetailPayload(
                top_children=[
                    ChildSizeEntry(name=f"c{i}", path=f"/tmp/c{i}", bytes=i * 100)
                    for i in range(5)
                ]
            ),
        ),
    ]
    assert store.record_samples(samples) == 5

    # Strict real vs synthetic isolation
    real_only = store.list_raw_samples("app:docker", now_utc - timedelta(days=120), synthetic_only=False)
    syn_only = store.list_raw_samples("app:docker", now_utc - timedelta(days=120), synthetic_only=True)
    assert len(real_only) == 4
    assert len(syn_only) == 1
    assert all(s.measured_at.endswith("Z") for s in real_only)
    assert [s.measured_at for s in real_only] == sorted(s.measured_at for s in real_only)

    stats = store.compact_samples(now_utc)
    assert stats["deleted_expired_samples"] == 1
    assert stats["compacted_samples"] == 1

    # Synthetic sample >90d survived real-only compaction
    assert len(store.list_raw_samples("app:docker", now_utc - timedelta(days=120), synthetic_only=True)) == 1
    after_real = store.list_raw_samples("app:docker", now_utc - timedelta(days=120), synthetic_only=False)
    assert [s.id for s in after_real] == ["smp-20d-peak", "smp-recent"]

    # Max-preserving downsampler <= 96 points keeping first & last
    many = [
        RawSample(
            id=f"smp-ds-{i}",
            subject_id="volume:root",
            measured_at=to_utc_iso(now_utc - timedelta(minutes=200 - i)),
            bytes=(1000 if i != 77 else 999_999),
            status="complete",
            method="statvfs",
        )
        for i in range(150)
    ]
    store.record_samples(many)
    series = store.query_series("volume:root", now_utc - timedelta(hours=5), max_points=32)
    assert len(series) <= 32
    assert series[0].measured_at == many[0].measured_at
    assert series[-1].measured_at == many[-1].measured_at
    assert any(p.bytes == 999_999 for p in series)


def test_store_insights_deliveries_budget_isolation_and_actions(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    now_local = datetime(2026, 12, 11, 14, 0, 0, tzinfo=KST)
    now_utc = now_local.astimezone(UTC)

    payload = InsightPayload(
        window="24h",
        delta_bytes=6 * 1024**3,
        delta_pct=35.0,
        recipe_id="docker_builder_prune",
    )
    ins_real = project_insight_item(
        insight_id=new_insight_id(),
        kind="growth_spike",
        subject_id="app:docker",
        severity="warn",
        status="new",
        created_at=to_utc_iso(now_utc),
        payload=payload,
        is_synthetic=False,
    )
    fp_real = build_insight_fingerprint("growth_spike", "app:docker", now_local, window="24h")
    assert store.upsert_insight(ins_real, fingerprint=fp_real) is True
    # ON CONFLICT DO NOTHING deduplicates identical (fingerprint, is_synthetic)
    assert store.upsert_insight(ins_real, fingerprint=fp_real) is False

    # Synthetic insight with same base fingerprint is isolated
    ins_syn = project_insight_item(
        insight_id=new_insight_id(),
        kind="growth_spike",
        subject_id="app:docker",
        severity="warn",
        status="new",
        created_at=to_utc_iso(now_utc),
        payload=payload,
        is_synthetic=True,
    )
    fp_syn = build_insight_fingerprint(
        "growth_spike", "app:docker", now_local, is_synthetic=True, window="24h"
    )
    assert store.upsert_insight(ins_syn, fingerprint=fp_syn) is True
    assert store.has_synthetic_data() is True
    assert store.count_unread_insights() == 1

    # Pending deliveries & synthetic-isolated daily cap / cooldown
    d_real = store.create_pending_delivery("INSIGHT", [ins_real.id], False, now_utc)
    d_syn = store.create_pending_delivery("INSIGHT", [ins_syn.id], True, now_utc + timedelta(seconds=1))

    midnight_utc = now_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    assert store.count_deliveries_for_local_day(midnight_utc, is_synthetic=False) == 1
    assert store.count_deliveries_for_local_day(midnight_utc, is_synthetic=True) == 1
    assert store.list_undelivered_insight_ids() == {ins_real.id, ins_syn.id}

    pending = store.list_pending_deliveries()
    assert len(pending) == 2
    assert pending[0].deep_link_path == f"/insights?id={ins_real.id}"

    # Idempotent mark_delivery_delivered
    r1 = store.mark_delivery_delivered(d_real, now_utc + timedelta(seconds=10))
    assert r1.status == "delivered"
    assert r1.marked_insight_ids == [ins_real.id]
    r2 = store.mark_delivery_delivered(d_real, now_utc + timedelta(seconds=20))
    assert r2.status == "already_delivered"
    assert r2.marked_insight_ids == []

    # Cooldown query isolated by is_synthetic
    assert store.last_delivered_at_for("app:docker", "growth_spike", is_synthetic=False) is not None
    assert store.last_delivered_at_for("app:docker", "growth_spike", is_synthetic=True) is None

    # Demo snoozes remove pending deliveries without training the real subject.
    snoozed = store.apply_insight_action(ins_syn.id, "snooze", now_utc, snooze_hours=24)
    assert snoozed.status == "snoozed"
    assert d_syn not in [p.id for p in store.list_pending_deliveries()]
    assert store.get_subject_pref("app:docker").sensitivity_multiplier == pytest.approx(1.0)

    # Snooze expiry transitions snoozed -> seen
    assert store.expire_snoozed_insights(now_utc + timedelta(hours=25)) == 1
    assert store.get_insight(ins_syn.id) is not None
    assert store.get_insight(ins_syn.id).status == "seen"  # type: ignore[union-attr]

    # accept_routine rejected on non-churn_cycle
    with pytest.raises(ValidationDahriError) as exc_info:
        store.apply_insight_action(ins_real.id, "accept_routine", now_utc)
    assert exc_info.value.details["subcode"] == SUBCODE_INSIGHT_ACTION_INVALID

    # clear_synthetic_data removes synthetic rows only
    assert store.clear_synthetic_data() >= 1
    assert store.has_synthetic_data() is False
    assert store.get_insight(ins_real.id) is not None


def test_store_routines_dismiss_advances_due_and_integrity_error(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    now_utc = datetime(2026, 12, 11, 10, 0, 0, tzinfo=UTC)

    # accept_routine on churn_cycle creates routine + marks insight acted
    churn = project_insight_item(
        insight_id=new_insight_id(),
        kind="churn_cycle",
        subject_id="app:docker",
        severity="info",
        status="new",
        created_at=to_utc_iso(now_utc),
        payload=InsightPayload(interval_days=7, recipe_id="docker_builder_prune"),
    )
    store.upsert_insight(churn, fingerprint="churn_cycle:app:docker:2026-12")
    acted = store.apply_insight_action(churn.id, "accept_routine", now_utc, interval_days=14)
    assert acted.status == "acted"
    routines = store.list_routines()
    assert len(routines) == 1
    r1 = routines[0]
    assert r1.interval_days == 14
    assert r1.last_run_at is None

    # Create a routine_due insight and dismiss it -> advances next_due_at WITHOUT modifying last_run_at
    due_ins = project_insight_item(
        insight_id=new_insight_id(),
        kind="routine_due",
        subject_id="app:docker",
        severity="info",
        status="new",
        created_at=to_utc_iso(now_utc),
        payload=InsightPayload(routine_id=r1.id, interval_days=14, recipe_id="docker_builder_prune"),
    )
    store.upsert_insight(due_ins, fingerprint=f"routine_due:{r1.id}:2026-12-25")
    old_due = r1.next_due_at
    store.apply_insight_action(due_ins.id, "dismiss", now_utc)
    r1_after = store.get_routine(r1.id)
    assert r1_after is not None
    assert r1_after.next_due_at > old_due
    assert r1_after.last_run_at is None
    assert store.get_subject_pref("app:docker").sensitivity_multiplier == 1.0

    # Duplicate recipe collision in patch_routine raises ValidationDahriError (not raw IntegrityError)
    r2 = store.upsert_routine(
        subject_id="app:docker",
        recipe_id="docker_image_prune_dangling",
        interval_days=7,
        next_due_at=now_utc + timedelta(days=7),
    )
    with pytest.raises(ValidationDahriError):
        store.patch_routine(r2.id, recipe_id="docker_builder_prune")

    # mark_routine_insights_acted + delete_routine cascade + reconcile_stale_cleanup_runs
    due_ins2 = project_insight_item(
        insight_id=new_insight_id(),
        kind="routine_due",
        subject_id="app:docker",
        severity="info",
        status="queued",
        created_at=to_utc_iso(now_utc + timedelta(minutes=1)),
        payload=InsightPayload(routine_id=r2.id, interval_days=7),
    )
    store.upsert_insight(due_ins2, fingerprint=f"routine_due:{r2.id}:2026-12-18")
    dismissed = store.delete_routine(r2.id)
    assert dismissed == [due_ins2.id]
    assert store.get_insight(due_ins2.id).status == "dismissed"  # type: ignore[union-attr]

    run = store.record_cleanup_run(
        CleanupRunRecord(
            id="cln-stale-1",
            recipe_id="docker_builder_prune",
            preview_hash="abc123",
            started_at=to_utc_iso(now_utc),
            status="running",
        )
    )
    assert run.status == "running"
    assert store.reconcile_stale_cleanup_runs(now_utc + timedelta(minutes=5)) == 1


# --- 2. Korean Copy Deck & josa() 받침 Table ---


@pytest.mark.parametrize(
    ("text", "pair", "expected"),
    [
        ("Mac 저장 공간", "을/를", "Mac 저장 공간을"),
        ("Mac 저장 공간", "이/가", "Mac 저장 공간이"),
        ("Docker 빌드 캐시 정리", "을/를", "Docker 빌드 캐시 정리를"),
        ("Homebrew 캐시", "을/를", "Homebrew 캐시를"),
        ("임시 보관함 이동", "을/를", "임시 보관함 이동을"),
        ("Ollama 모델", "으로/로", "Ollama 모델로"),
        ("Mac 저장 공간", "으로/로", "Mac 저장 공간으로"),
        ("Homebrew 캐시", "으로/로", "Homebrew 캐시로"),
        ("4.2 GB", "을/를", "4.2 GB를"),
        ("4.2 GB", "이/가", "4.2 GB가"),
        ("4.2 GB", "이에요/예요", "4.2 GB예요"),
        ("Docker Desktop", "을/를", "Docker Desktop을"),
        ("npm", "을/를", "npm을"),
        ("uv", "을/를", "uv를"),
        ("3", "이/가", "3이"),
        ("2", "이/가", "2가"),
    ],
)
def test_josa_korean_batchim_rules(text: str, pair: str, expected: str) -> None:
    assert josa(text, pair) == expected


def test_copy_ko_binary_bytes_and_templates_zero_gib() -> None:
    assert format_bytes_ko(int(4.25 * 1024**3), detail=False) == "4.2 GB"
    assert format_bytes_ko(int(4.25 * 1024**3), detail=True) == "4.25 GB"
    assert format_bytes_ko(512 * 1024**2) == "512.0 MB"
    assert format_bytes_ko(None) == "측정 불가"
    assert subject_kind_from_id("volume:root") == "volume"
    assert subject_kind_from_id("app:docker") == "app"
    assert subject_kind_from_id("path:brew_cache") == "path"
    assert BUILTIN_SUBJECT_LABELS_KO["volume:root"] == "Mac 저장 공간"

    copies = [
        *render_growth_spike_copy("Docker Desktop", window="24h", delta_bytes=4 * 1024**3, delta_pct=25.0),
        *render_churn_cycle_copy("Docker Desktop", interval_days=7, typical_peak_bytes=12 * 1024**3),
        *render_routine_due_copy("Homebrew 캐시", interval_days=7, delta_bytes=2 * 1024**3),
        *render_volume_pressure_copy(severity="warn", free_bytes=4 * 1024**3, projected_days_to_5gib=2.0),
        *render_volume_pressure_copy(severity="urgent", free_bytes=1 * 1024**3),
        *render_digest_copy(3),
        *render_recipe_preview_copy("docker_builder_prune", estimated_reclaim_bytes=3 * 1024**3, reversible=False),
        *render_recipe_preview_copy("path_quarantine", estimated_reclaim_bytes=None, reversible=True),
        *render_cleanup_completed_copy("brew_cleanup", reclaimed_bytes=2 * 1024**3, reversible=False),
    ]
    for line in copies:
        assert "GiB" not in line
        assert "MiB" not in line


# --- 3. RecipeNonceStore (Cap 128, TTL, Preview Anchors, Replay/Mismatch) ---


def test_recipe_nonce_store_ttl_cap128_and_preview_anchors() -> None:
    now_m = [1000.0]
    clock = FakeClock(datetime(2026, 12, 11, 12, 0, 0, tzinfo=UTC))
    store = RecipeNonceStore(ttl_seconds=300.0, max_entries=128, monotonic_fn=lambda: now_m[0], clock=clock)

    anchor = FileAnchorStat(
        volume_uuid="VOL-1",
        inode=42,
        hard_link_count=1,
        path="/tmp/cache/a",
        basename_nfc="a",
        size_bytes=1024,
        mtime_ns=999,
    )
    digest = compute_paths_digest(["/tmp/cache/a"])
    nonce, expires_at = store.mint(
        recipe_id="path_quarantine",
        preview_hash="hash-1",
        paths_digest=digest,
        preview_anchors=[anchor],
    )
    assert expires_at == clock.now().astimezone(UTC) + timedelta(seconds=300)

    # Mismatch rejected without consuming
    with pytest.raises(ToctouAnchorDriftError) as mismatch_exc:
        store.consume(
            nonce=nonce,
            recipe_id="path_quarantine",
            preview_hash="wrong-hash",
            paths_digest=digest,
        )
    assert mismatch_exc.value.details["subcode"] == SUBCODE_RECIPE_PREVIEW_MISMATCH

    # Valid consume returns preview_anchors and burns nonce
    anchors = store.consume(
        nonce=nonce,
        recipe_id="path_quarantine",
        preview_hash="hash-1",
        paths_digest=digest,
    )
    assert anchors == (anchor,)

    # Replay fails
    with pytest.raises(ToctouAnchorDriftError) as replay_exc:
        store.consume(
            nonce=nonce,
            recipe_id="path_quarantine",
            preview_hash="hash-1",
            paths_digest=digest,
        )
    assert replay_exc.value.details["subcode"] == SUBCODE_RECIPE_NONCE_INVALID

    # TTL expiry fails
    n_exp, _ = store.mint(recipe_id="brew_cleanup", preview_hash="h2", paths_digest="")
    now_m[0] += 301.0
    with pytest.raises(ToctouAnchorDriftError) as exp_exc:
        store.consume(nonce=n_exp, recipe_id="brew_cleanup", preview_hash="h2", paths_digest="")
    assert exp_exc.value.details["subcode"] == SUBCODE_RECIPE_NONCE_INVALID

    # Cap 128 evicts oldest
    first_nonce, _ = store.mint(recipe_id="brew_cleanup", preview_hash="h0", paths_digest="")
    for i in range(128):
        store.mint(recipe_id="brew_cleanup", preview_hash=f"h-{i}", paths_digest="")
    assert len(store) == 128
    with pytest.raises(ToctouAnchorDriftError):
        store.consume(nonce=first_nonce, recipe_id="brew_cleanup", preview_hash="h0", paths_digest="")


# --- 4. Host-CLI Security Helpers, Subprocess Cap & Output Redaction ---


def test_resolve_verified_binary_real_macos_and_untrusted_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Real macOS system binaries pass verification
    pmset_path = resolve_verified_binary("pmset")
    assert pmset_path == Path("/usr/bin/pmset")

    # World-writable ancestor rejected with E_RECIPE_BINARY_UNTRUSTED
    ww_dir = tmp_path / "ww"
    ww_dir.mkdir(mode=0o755)
    os.chmod(ww_dir, 0o777)
    fake_bin = ww_dir / "pmset"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(fake_bin, 0o755)

    monkeypatch.setitem(steward_contracts._BINARY_ENTRYPOINTS, "pmset", (str(fake_bin),))
    monkeypatch.setitem(steward_contracts._BINARY_CANONICAL_EXACT, "pmset", frozenset({str(fake_bin)}))
    with pytest.raises(PolicyDeniedError) as exc_info:
        resolve_verified_binary("pmset")
    assert exc_info.value.details["subcode"] == SUBCODE_RECIPE_BINARY_UNTRUSTED


def test_local_docker_host_and_clean_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import tempfile

    # Keep AF_UNIX socket path under macOS 104-byte sun_path limit inside user-owned tmp root
    with tempfile.TemporaryDirectory(dir=tmp_path.parent.parent.parent, prefix="dh-") as short_home:
        short_home_path = Path(short_home)
        monkeypatch.setenv("HOME", str(short_home_path))
        monkeypatch.setenv("DOCKER_HOST", "tcp://evil.example.com:2375")
        monkeypatch.setenv("DOCKER_CONTEXT", "remote-prod")

        sock_dir = short_home_path / ".docker" / "run"
        sock_dir.mkdir(parents=True, mode=0o700)
        sock_path = sock_dir / "docker.sock"
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(str(sock_path))
            host = resolve_local_docker_host()
            assert host == f"unix://{os.path.realpath(str(sock_path))}"
            env = build_clean_cli_env(recipe_kind="docker")
            assert env["DOCKER_HOST"] == host
            assert "DOCKER_CONTEXT" not in env
        finally:
            srv.close()

    brew_env = build_clean_cli_env(recipe_kind="brew")
    assert brew_env["HOMEBREW_NO_AUTO_UPDATE"] == "1"
    assert brew_env["HOMEBREW_API_AUTO_UPDATE_SECS"] == "31536000"
    assert "HOMEBREW_NO_INSTALL_FROM_API" not in brew_env


def test_redaction_scrubbing_and_subprocess_streaming_cap(tmp_path: Path) -> None:
    home_str = str(Path.home())
    raw = (
        f"\x1b[31mError\x1b[0m at {home_str}/Library/Caches and /private/var/folders/xx/tmp "
        "https://alice:s3cr3t@example.com/repo rrn=900101-1234567 sk-abcdefghijklmnopqrstuvwxyz1234"
    )
    redacted = redact_command_output(raw, max_chars=2000)
    assert "\x1b[" not in redacted
    assert home_str not in redacted
    assert "~/Library/Caches" in redacted
    assert "/private/var/folders/xx/tmp" in redacted
    assert "s3cr3t" not in redacted
    assert "900101-1234567" not in redacted
    assert "sk-abcdefghijklmnopqrstuvwxyz1234" not in redacted
    assert scrub_sensitive_text("/private/var/folders/ab/c") == "/private/var/folders/ab/c"

    # Streaming byte cap drains large child stdout without deadlock
    rc, stdout, _stderr, timed_out = run_subprocess_killpg(
        [sys.executable, "-c", "import sys; sys.stdout.write('A' * 200_000)"],
        timeout_s=5.0,
        max_output_bytes=4096,
    )
    assert rc == 0
    assert timed_out is False
    assert len(stdout.encode("utf-8")) == 4096

    # RealCommandRunner & FakeCommandRunner smoke
    real_runner = RealCommandRunner()
    res = real_runner.run([sys.executable, "-c", "print('ok')"], env=build_clean_cli_env(), timeout_s=5.0)
    assert res.returncode == 0
    assert res.stdout.strip() == "ok"
    fake_runner = FakeCommandRunner()
    assert fake_runner.run(["echo"], env={}, timeout_s=1.0).returncode == 0


# --- 5. API App Bootstrap, 26 OpenAPI Operations, 11-Code Invariant & Reload Hook ---


def test_api_app_steward_bootstrap_routes_and_config_reload(tmp_path: Path) -> None:
    assert len(CANONICAL_ERROR_CODES) == 11
    assert _sanitize_bootstrap_next("/insights?id=ins-abcdef123456") == "/insights?id=ins-abcdef123456"
    assert _sanitize_bootstrap_next("/insights?id=bad:colon") == "/"

    cfg = DahriConfig(data_dir=tmp_path / "dahri-home")
    app = create_app(
        config=cfg,
        platform=InMemoryFakePlatformAdapter(),
        inference=FakeInferenceAdapter(),
        session_token="test-token-123",
    )
    openapi = app.openapi()
    steward_paths = [p for p in openapi["paths"] if p.startswith("/api/v1/steward/")]
    expected_paths = {
        "/api/v1/steward/status",
        "/api/v1/steward/subjects",
        "/api/v1/steward/subjects/{subject_id}/prefs",
        "/api/v1/steward/subjects/{subject_id}/series",
        "/api/v1/steward/insights",
        "/api/v1/steward/insights/{insight_id}/action",
        "/api/v1/steward/insights/{insight_id}/prepare",
        "/api/v1/steward/cleanup-runs",
        "/api/v1/steward/cleanup-runs/{run_id}",
        "/api/v1/steward/insights/{insight_id}/review",
        "/api/v1/steward/insights/{insight_id}/reveal/{item_key}",
        "/api/v1/steward/insights/{insight_id}/selection/preview",
        "/api/v1/steward/insights/{insight_id}/selection/commit",
        "/api/v1/steward/insights/{insight_id}/selection/{batch_id}",
        "/api/v1/steward/cache-followups",
        "/api/v1/steward/cache-followups/{key}",
        "/api/v1/steward/developer-activity",
        "/api/v1/steward/growth",
        "/api/v1/steward/notifications/pending",
        "/api/v1/steward/notifications/{notification_id}/delivered",
        "/api/v1/steward/routines",
        "/api/v1/steward/routines/{routine_id}",
        "/api/v1/steward/recipes/{recipe_id}/preview",
        "/api/v1/steward/recipes/{recipe_id}/run",
        "/api/v1/steward/sample-now",
        "/api/v1/steward/simulate",
        "/api/v1/steward/settings",
        "/api/v1/steward/trash-access",
        "/api/v1/steward/storage-proposals",
        "/api/v1/steward/storage-proposals/{id}/worktrees",
    }
    assert set(steward_paths) == expected_paths
    method_count = sum(len(openapi["paths"][p]) for p in steward_paths)
    assert method_count == 33

    # apply_config wakes steward_reload_event
    state = app.state.dahri
    assert not state.steward_reload_event.is_set()
    state.apply_config(cfg.model_copy(update={"steward": StewardConfig(enabled=False)}))
    assert state.steward_reload_event.is_set()

    # Settings take effect even when the background task is disabled.
    with TestClient(app) as client:
        resp = client.get(
            "/api/v1/steward/status",
            headers={"Authorization": "Bearer test-token-123"},
        )
        assert resp.status_code == 200
        assert resp.json()["enabled"] is False
        assert resp.json()["scheduler_running"] is False
