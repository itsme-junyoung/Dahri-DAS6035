"""App exit may reserve a banner, never a maintenance grant."""

from __future__ import annotations

import hashlib
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from dahri_core.maintenance import app_caches, clean_now
from dahri_core.maintenance.cache_notes import Notes
from dahri_core.steward.budget import in_quiet_hours, local_midnight_utc
from dahri_core.steward.contracts import to_utc_iso

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

CacheApp = Literal[
    "Chrome", "Arc", "Dia", "Brave", "Vivaldi", "Claude", "Cursor", "VS Code", "Codex"
]


class Recheck(BaseModel):
    retry: bool = False
    delivery_id: str | None = None
    bytes: int = 0


def _reserve(state: DahriAppState, app: CacheApp, fingerprint: str) -> str | None:
    """Share the steward budget and delivery ACK, without creating a generic inbox action."""
    service = state.steward_service
    now = service.clock.now()
    cfg = service.steward_config
    if not cfg.enabled or "cache" not in cfg.mac_notification_topics or in_quiet_hours(now, cfg.quiet_hours):
        return None
    prefix = "cache-" + app.lower().replace(" ", "-") + "-"
    delivery = prefix + fingerprint
    midnight = to_utc_iso(local_midnight_utc(now))
    cutoff = to_utc_iso(now - timedelta(hours=cfg.cooldown_hours))
    with state.db.write_transaction() as conn:
        if conn.execute(
            """SELECT 1 FROM steward_subject_prefs WHERE muted=1
               AND subject_id IN ('path:library_caches', ?)""",
            ("app:" + app.lower(),),
        ).fetchone():
            return None
        # This banner is handed directly to the Mac. The ordinary pending feed only
        # renders deliveries backed by an insight. Release abandoned reservations.
        conn.execute(
            """DELETE FROM steward_notification_deliveries
               WHERE id GLOB 'cache-*' AND delivered_at IS NULL AND created_at < ?""",
            (to_utc_iso(now - timedelta(minutes=5)),),
        )
        used = conn.execute(
            """SELECT count(*) FROM steward_notification_deliveries
               WHERE is_synthetic=0 AND id != ? AND coalesce(delivered_at,created_at) >= ?""",
            (delivery, midnight),
        ).fetchone()[0]
        if used >= cfg.daily_notification_cap:
            return None
        # A cancelled request may have reserved the banner without displaying it.
        # Reuse the same notification identifier, subject to current settings.
        if conn.execute(
            """SELECT 1 FROM steward_notification_deliveries
               WHERE id=? AND delivered_at IS NULL""",
            (delivery,),
        ).fetchone():
            return delivery
        if conn.execute(
            """SELECT 1 FROM steward_notification_deliveries
               WHERE id=? OR (id GLOB ? AND coalesce(delivered_at, created_at) >= ?)""",
            (delivery, prefix + "*", cutoff),
        ).fetchone():
            return None
        conn.execute(
            """INSERT INTO steward_notification_deliveries
               (id,category,insight_ids_json,created_at) VALUES (?, 'INSIGHT', '[]', ?)""",
            (delivery, to_utc_iso(now)),
        )
    return delivery


def after_exit(state: DahriAppState, app: CacheApp, notify: bool) -> Recheck:
    roots = [
        (commands, root)
        for label, commands, root, _, _ in app_caches._roots(Path.home() / "Library")
        if label == app
    ]

    def blocked() -> Recheck | None:
        probe = state.handle_guard.probe(force=True)
        if not probe.complete or probe.state != "direct":
            return Recheck()
        if any(app_caches._busy(probe, commands, root) for commands, root in roots):
            return Recheck(retry=True)
        return None

    if pause := blocked():
        return pause
    notes = Notes()
    stores, _ = app_caches.scan(state, notes, app=app)
    if any(row.reason in ("busy", "locked") for row in notes.rows):
        return Recheck(retry=True)
    amount = sum(file.size for store in stores for file in store.files)
    if not amount or not notify:
        return Recheck()
    # Group counts and sizes describe the result the user sees. A rewritten index
    # with identical totals should not trigger a second banner.
    summary = (sum(len(store.files) for store in stores), amount)
    fingerprint = hashlib.sha256(repr(summary).encode()).hexdigest()[:24]
    markers = state.config.sacred_fences.workspace_marker_files
    if pause := blocked():
        return pause
    # Check every ancestor of the actual store, including Default/Profile N and
    # its corresponding Application Support profile, after the slow scan.
    try:
        for store in stores:
            reason = app_caches._profile_status(store.directory, markers)
            if reason:
                return Recheck(retry=reason == "locked")
            with clean_now._folder(store.directory, markers + app_caches.LOCKS) as fd:
                if app_caches._identity(fd) != store.identity:
                    return Recheck(retry=True)
    except (OSError, ValueError):
        return Recheck()
    return Recheck(delivery_id=_reserve(state, app, fingerprint), bytes=amount)
