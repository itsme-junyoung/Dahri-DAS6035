-- 0003: Action batches and write-ahead intent undo ledger

CREATE TABLE IF NOT EXISTS action_batches (
    batch_id            TEXT PRIMARY KEY,
    plan_id             TEXT NOT NULL UNIQUE,
    run_id              TEXT NOT NULL,
    trigger_kind        TEXT NOT NULL CHECK (trigger_kind IN ('fsevents', 'manual', 'storage_xray')),
    autonomy_tier       TEXT NOT NULL CHECK (autonomy_tier IN ('L0', 'L1', 'L2', 'L3')),
    status              TEXT NOT NULL CHECK (status IN (
                            'AWAITING_ANSWER', 'AWAITING_APPROVAL', 'AUTO_READY',
                            'COMMITTING', 'UNDOING', 'EXECUTED', 'VERIFIED',
                            'FAILED', 'NEEDS_REVIEW', 'ROLLED_BACK', 'REJECTED'
                        )),
    policy_version      TEXT NOT NULL,
    model_digest        TEXT NOT NULL,
    prompt_hash         TEXT NOT NULL,
    approved_by         TEXT NOT NULL DEFAULT 'pending' CHECK (approved_by IN ('pending', 'user', 'graduated_rule', 'auto_l1')),
    approval_proof_json TEXT,
    plan_json           TEXT NOT NULL,
    verdict_json        TEXT NOT NULL,
    ambiguity_json      TEXT,
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    committed_at        TEXT,
    rolled_back_at      TEXT
);

CREATE INDEX IF NOT EXISTS idx_batches_status ON action_batches(status, created_at DESC);

CREATE TABLE IF NOT EXISTS undo_ledger (
    entry_id              TEXT PRIMARY KEY,
    batch_id              TEXT NOT NULL REFERENCES action_batches(batch_id) ON DELETE RESTRICT,
    seq_in_batch          INTEGER NOT NULL,
    entry_kind            TEXT NOT NULL DEFAULT 'file' CHECK (entry_kind IN ('file', 'directory')),
    file_id               TEXT REFERENCES files(file_id) ON DELETE RESTRICT,
    op_kind               TEXT NOT NULL CHECK (op_kind IN ('write_tags', 'rename', 'move_rename', 'tag_and_move_rename', 'quarantine_move')),
    state                 TEXT NOT NULL CHECK (state IN ('PENDING', 'EXECUTED', 'VERIFIED', 'FAILED', 'ROLLED_BACK', 'NEEDS_REVIEW')),
    pre_path              TEXT NOT NULL,
    pre_volume_uuid       TEXT NOT NULL,
    pre_inode             INTEGER NOT NULL,
    pre_size_bytes        INTEGER NOT NULL CHECK (pre_size_bytes >= 0),
    pre_sha256_head64k    TEXT,
    pre_mtime_ns          INTEGER NOT NULL,
    pre_tags_json         TEXT NOT NULL DEFAULT '[]',
    intended_path         TEXT NOT NULL,
    intended_tags_json    TEXT NOT NULL,
    post_path             TEXT,
    post_volume_uuid      TEXT,
    post_inode            INTEGER,
    post_size_bytes       INTEGER,
    post_sha256_head64k   TEXT,
    post_mtime_ns         INTEGER,
    post_tags_json        TEXT,
    failure_reason        TEXT,
    created_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (batch_id, seq_in_batch)
);

CREATE INDEX IF NOT EXISTS idx_ledger_state ON undo_ledger(state);
CREATE INDEX IF NOT EXISTS idx_ledger_file ON undo_ledger(file_id, created_at DESC);
