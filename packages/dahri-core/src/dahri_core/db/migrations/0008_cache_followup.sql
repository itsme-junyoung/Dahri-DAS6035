-- Only new verified quarantines have a trustworthy pre-move project identity.
CREATE TABLE cache_followups (
    run_id TEXT NOT NULL REFERENCES steward_cleanup_runs(id),
    entry_id TEXT NOT NULL REFERENCES undo_ledger(entry_id),
    target_key TEXT NOT NULL,
    before_bytes INTEGER NOT NULL CHECK (before_bytes > 0),
    current_bytes INTEGER NOT NULL DEFAULT 0 CHECK (current_bytes >= 0),
    measured_at TEXT NOT NULL,
    regenerated_at TEXT,
    paused_until TEXT,
    PRIMARY KEY (run_id, entry_id)
);
CREATE UNIQUE INDEX idx_cache_followups_target ON cache_followups(target_key);
