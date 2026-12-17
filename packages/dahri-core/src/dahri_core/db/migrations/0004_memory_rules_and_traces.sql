-- 0004: Scoped episodic memories, AI-to-Rule graduated rules, and glass-box trace spans

CREATE TABLE IF NOT EXISTS episodic_memories (
    memory_id         TEXT PRIMARY KEY,
    scope             TEXT NOT NULL CHECK (scope IN ('file', 'folder_project', 'global')),
    scope_key         TEXT NOT NULL,
    pattern_json      TEXT NOT NULL,
    correction_json   TEXT NOT NULL,
    evidence_note     TEXT NOT NULL,
    hit_count         INTEGER NOT NULL DEFAULT 1,
    is_active         INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    expires_at        TEXT,
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_mem_scope ON episodic_memories(scope, scope_key, is_active);

CREATE TABLE IF NOT EXISTS graduated_rules (
    rule_id               TEXT PRIMARY KEY,
    status                TEXT NOT NULL CHECK (status IN ('CANDIDATE', 'ACTIVE', 'DISABLED', 'REJECTED')),
    support_count         INTEGER NOT NULL CHECK (support_count >= 3),
    rule_json             TEXT NOT NULL,
    regression_checked    INTEGER NOT NULL DEFAULT 0 CHECK (regression_checked IN (0, 1)),
    regression_fp_count   INTEGER NOT NULL DEFAULT 0 CHECK (regression_fp_count >= 0),
    approved_at           TEXT,
    created_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_rules_status ON graduated_rules(status);

CREATE TABLE IF NOT EXISTS trace_spans (
    span_id               TEXT PRIMARY KEY,
    run_id                TEXT NOT NULL,
    batch_id              TEXT REFERENCES action_batches(batch_id) ON DELETE SET NULL,
    step_index            INTEGER NOT NULL,
    phase                 TEXT NOT NULL CHECK (phase IN ('OBSERVE', 'EXTRACT', 'ROUTE', 'PLAN', 'REFLECT', 'POLICY_VALIDATE', 'EXECUTE', 'VERIFY', 'LEARN', 'RECOVER')),
    routing_pattern       TEXT CHECK (routing_pattern IN ('DIRECT_RULE', 'DIRECT_1TURN', 'REACT', 'REFLECTION')),
    recovery_stage        TEXT CHECK (recovery_stage IN ('NONE', 'RETRY', 'REPAIR', 'LOCAL_REPLAN', 'GLOBAL_REPLAN', 'ESCALATE')),
    tokens_instr          INTEGER NOT NULL DEFAULT 0,
    tokens_tools          INTEGER NOT NULL DEFAULT 0,
    tokens_retrieve       INTEGER NOT NULL DEFAULT 0,
    tokens_memory         INTEGER NOT NULL DEFAULT 0,
    tokens_history        INTEGER NOT NULL DEFAULT 0,
    tokens_state          INTEGER NOT NULL DEFAULT 0,
    prefix_cache_hit_pct  REAL NOT NULL DEFAULT 0.0,
    latency_ms            INTEGER NOT NULL DEFAULT 0,
    vram_mb               INTEGER NOT NULL DEFAULT 0,
    payload_summary_json  TEXT NOT NULL DEFAULT '{}',
    created_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_trace_run ON trace_spans(run_id, step_index);
