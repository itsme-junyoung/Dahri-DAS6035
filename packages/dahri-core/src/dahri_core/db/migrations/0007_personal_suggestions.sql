-- Preserve every existing insight ID, delivery reference and fingerprint.
ALTER TABLE steward_insights RENAME TO old_steward_insights;
DROP INDEX idx_steward_insights_status_created;

CREATE TABLE IF NOT EXISTS steward_insights (
    id TEXT PRIMARY KEY, -- format: ins-<12hex> matching _BOOTSTRAP_QUERY_VAL_RE
    kind TEXT NOT NULL CHECK (kind IN ('growth_spike', 'volume_pressure', 'churn_cycle', 'routine_due', 'personal_suggestion')),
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

INSERT INTO steward_insights SELECT * FROM old_steward_insights;
DROP TABLE old_steward_insights;

CREATE TABLE personal_cache_samples (
    source TEXT NOT NULL,
    scope TEXT NOT NULL,
    measured_at TEXT NOT NULL,
    complete INTEGER NOT NULL CHECK (complete IN (0, 1)),
    items_json TEXT NOT NULL,
    PRIMARY KEY (source, scope, measured_at)
);
