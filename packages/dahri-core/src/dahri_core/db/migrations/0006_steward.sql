-- Migration 0006: Proactive Storage Steward time-series, insights, deliveries, routines, cleanup runs & prefs
-- Zero modifications to undo_ledger or action_batches.

CREATE TABLE IF NOT EXISTS storage_samples (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL,
    measured_at TEXT NOT NULL, -- UTC ISO-8601 Z
    bytes INTEGER,
    status TEXT NOT NULL CHECK (status IN ('complete', 'partial', 'unavailable')),
    method TEXT NOT NULL CHECK (method IN ('path_walk', 'docker_df', 'statvfs', 'synthetic')),
    detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_storage_samples_subject_time
    ON storage_samples (subject_id, measured_at);

CREATE TABLE IF NOT EXISTS steward_insights (
    id TEXT PRIMARY KEY, -- format: ins-<12hex> matching _BOOTSTRAP_QUERY_VAL_RE
    kind TEXT NOT NULL CHECK (kind IN ('growth_spike', 'volume_pressure', 'churn_cycle', 'routine_due')),
    subject_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('info', 'warn', 'urgent')),
    created_at TEXT NOT NULL, -- UTC ISO-8601 Z
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('new', 'queued', 'notified', 'seen', 'snoozed', 'dismissed', 'acted')),
    snooze_until TEXT,
    notified_at TEXT,
    is_synthetic INTEGER NOT NULL DEFAULT 0 CHECK (is_synthetic IN (0, 1)),
    UNIQUE (fingerprint, is_synthetic)
);
CREATE INDEX IF NOT EXISTS idx_steward_insights_status_created
    ON steward_insights (status, created_at DESC);

CREATE TABLE IF NOT EXISTS steward_notification_deliveries (
    id TEXT PRIMARY KEY, -- ntf-<12hex> or dig-<YYYYMMDD>-<8hex>
    category TEXT NOT NULL CHECK (category IN ('INSIGHT', 'ROUTINE_OFFER', 'ROUTINE_DUE', 'DIGEST')),
    insight_ids_json TEXT NOT NULL,
    is_synthetic INTEGER NOT NULL DEFAULT 0 CHECK (is_synthetic IN (0, 1)),
    created_at TEXT NOT NULL,
    delivered_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_steward_deliveries_delivered
    ON steward_notification_deliveries (delivered_at);

CREATE TABLE IF NOT EXISTS steward_routines (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL,
    recipe_id TEXT,
    interval_days INTEGER NOT NULL CHECK (interval_days >= 1 AND interval_days <= 90),
    next_due_at TEXT NOT NULL,
    created_from_insight_id TEXT,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    last_run_at TEXT,
    last_result_json TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_steward_routines_subject_recipe
    ON steward_routines (subject_id, COALESCE(recipe_id, ''));

CREATE TABLE IF NOT EXISTS steward_cleanup_runs (
    id TEXT PRIMARY KEY,
    recipe_id TEXT NOT NULL,
    routine_id TEXT,
    preview_hash TEXT NOT NULL,
    batch_id TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    exit_code INTEGER,
    bytes_before INTEGER,
    bytes_after INTEGER,
    output_tail_redacted TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'failed', 'rejected'))
);

CREATE TABLE IF NOT EXISTS steward_subject_prefs (
    subject_id TEXT PRIMARY KEY,
    muted INTEGER NOT NULL DEFAULT 0 CHECK (muted IN (0, 1)),
    sensitivity_multiplier REAL NOT NULL DEFAULT 1.0 CHECK (sensitivity_multiplier >= 0.5 AND sensitivity_multiplier <= 4.0)
);
