-- Append-only multi-run cache regrowth events for velocity churn_score and 90-day TTL pruning (ADR-0016 Phase 2-2).
CREATE TABLE IF NOT EXISTS cache_followup_events (
    id TEXT PRIMARY KEY,
    target_key TEXT NOT NULL,
    subject_id TEXT NOT NULL DEFAULT '',
    before_bytes INTEGER NOT NULL CHECK (before_bytes > 0),
    regrown_bytes INTEGER NOT NULL CHECK (regrown_bytes >= 0),
    hours_to_regrow REAL NOT NULL CHECK (hours_to_regrow >= 0),
    detected_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cache_followup_events_target_detected
    ON cache_followup_events(target_key, detected_at DESC);

CREATE INDEX IF NOT EXISTS idx_cache_followup_events_detected
    ON cache_followup_events(detected_at);
