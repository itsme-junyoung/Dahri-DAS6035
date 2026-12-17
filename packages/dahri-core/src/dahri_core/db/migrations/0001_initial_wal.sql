-- 0001: Initial WAL metadata, schema_migrations, and immutable file anchors

CREATE TABLE IF NOT EXISTS db_meta (
    singleton_id      INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    embedding_model   TEXT NOT NULL DEFAULT 'bge-m3',
    embedding_dim     INTEGER NOT NULL DEFAULT 1024 CHECK (embedding_dim = 1024),
    vector_enabled    INTEGER NOT NULL DEFAULT 0 CHECK (vector_enabled IN (0, 1)),
    updated_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

INSERT OR IGNORE INTO db_meta (singleton_id, embedding_model, embedding_dim, vector_enabled)
VALUES (1, 'bge-m3', 1024, 0);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version           INTEGER PRIMARY KEY,
    name              TEXT NOT NULL,
    applied_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS files (
    rowid_seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id           TEXT NOT NULL UNIQUE,
    volume_uuid       TEXT NOT NULL,
    inode             INTEGER NOT NULL,
    sha256_head64k    TEXT,
    sha256_full       TEXT,
    current_path      TEXT NOT NULL,
    basename_nfc      TEXT NOT NULL,
    ext               TEXT NOT NULL,
    uttype            TEXT NOT NULL,
    size_bytes        INTEGER NOT NULL CHECK (size_bytes >= 0),
    mtime_ns          INTEGER NOT NULL,
    is_dataless       INTEGER NOT NULL DEFAULT 0 CHECK (is_dataless IN (0, 1)),
    contains_pii      INTEGER NOT NULL DEFAULT 0 CHECK (contains_pii IN (0, 1)),
    ttl_expires_at    TEXT,
    perception_tier   INTEGER NOT NULL DEFAULT 0 CHECK (perception_tier IN (0, 1, 2)),
    ocr_text          TEXT NOT NULL DEFAULT '',
    vlm_summary       TEXT NOT NULL DEFAULT '',
    finder_tags_json  TEXT NOT NULL DEFAULT '[]',
    observed_revision INTEGER NOT NULL DEFAULT 1,
    is_stale          INTEGER NOT NULL DEFAULT 0 CHECK (is_stale IN (0, 1)),
    is_purged         INTEGER NOT NULL DEFAULT 0 CHECK (is_purged IN (0, 1)),
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (is_dataless = 1 OR sha256_head64k IS NOT NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_files_active_anchor
    ON files(volume_uuid, inode) WHERE is_stale = 0;
CREATE INDEX IF NOT EXISTS idx_files_path ON files(current_path);
CREATE INDEX IF NOT EXISTS idx_files_sha_full ON files(sha256_full);
CREATE INDEX IF NOT EXISTS idx_files_stale_purged ON files(is_stale, is_purged);
