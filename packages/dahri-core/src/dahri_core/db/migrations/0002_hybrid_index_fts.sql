-- 0002: Hybrid Korean lexical index (FTS5 trigram + Hangul 2-gram sliding table)
-- Note: chunks_vec is created conditionally in Python via Database.init_vector_table(conn)

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    file_id UNINDEXED,
    title_nfc,
    tags_text,
    content_text,
    tokenize = 'trigram'
);

CREATE TABLE IF NOT EXISTS chunks_fts_short (
    token_nfc         TEXT NOT NULL CHECK (length(token_nfc) BETWEEN 1 AND 2),
    file_id           TEXT NOT NULL REFERENCES files(file_id) ON DELETE CASCADE,
    field_kind        TEXT NOT NULL CHECK (field_kind IN ('title', 'tag', 'ocr', 'summary')),
    term_freq         INTEGER NOT NULL DEFAULT 1 CHECK (term_freq >= 1),
    PRIMARY KEY (token_nfc, file_id, field_kind)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_short_file ON chunks_fts_short(file_id);
