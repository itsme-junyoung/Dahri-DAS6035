-- Clean-room maintenance engine 2-phase plans and execution audit ledger (ADR-0015).

CREATE TABLE IF NOT EXISTS maintenance_plans (
    plan_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL CHECK(domain IN ('clean','purge','installer','uninstall','optimize','slim')),
    scan_status TEXT NOT NULL CHECK(scan_status IN ('complete','partial','unavailable')),
    targets_digest TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    approval_token_hash TEXT NOT NULL,
    batch_id TEXT NULL REFERENCES action_batches(batch_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    consumed_at TEXT NULL
);

CREATE INDEX IF NOT EXISTS idx_maintenance_plans_domain_created
    ON maintenance_plans(domain, created_at DESC);

CREATE TABLE IF NOT EXISTS maintenance_audit_log (
    audit_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES maintenance_plans(plan_id) ON DELETE CASCADE,
    domain TEXT NOT NULL CHECK(domain IN ('clean','purge','installer','uninstall','optimize','slim')),
    action_id TEXT NOT NULL,
    target_path TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('applied','unchanged','skipped','unavailable','attention','failed','quarantined','trashed','swapped','handoff','blocked')),
    bytes_reclaimed INTEGER NOT NULL DEFAULT 0,
    trash_path TEXT NULL,
    batch_id TEXT NULL REFERENCES action_batches(batch_id) ON DELETE SET NULL,
    error_code TEXT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    executed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_maintenance_audit_plan
    ON maintenance_audit_log(plan_id, executed_at DESC);
