-- Explicit consent is separate from existing reminder-only routines.
CREATE TABLE mac_care_items (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    scope TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN
        ('pending','running','done','skipped','review','restored')),
    message TEXT NOT NULL DEFAULT '',
    batch_id TEXT,
    rule_id TEXT,
    automatic INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE INDEX mac_care_by_status ON mac_care_items(status, updated_at);

CREATE TABLE mac_care_rules (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL UNIQUE REFERENCES mac_care_items(id),
    scope TEXT NOT NULL,
    days INTEGER NOT NULL CHECK(days IN (1, 7, 30)),
    mode TEXT NOT NULL CHECK(mode IN ('ask', 'auto')),
    enabled INTEGER NOT NULL DEFAULT 1,
    next_due TEXT NOT NULL
);
CREATE UNIQUE INDEX mac_care_active_scope ON mac_care_rules(scope) WHERE enabled=1;

CREATE TABLE mac_care_images (
    anchor TEXT PRIMARY KEY,
    evidence TEXT NOT NULL
);

-- Any undo entry point, including the original activity history, cancels consent.
CREATE INDEX mac_care_by_batch ON mac_care_items(batch_id) WHERE batch_id IS NOT NULL;
CREATE TRIGGER mac_care_undo AFTER UPDATE OF status ON action_batches
WHEN NEW.status IN ('UNDOING','ROLLED_BACK','NEEDS_REVIEW')
BEGIN
    UPDATE mac_care_rules SET enabled=0 WHERE enabled=1 AND (
        source_id IN (SELECT id FROM mac_care_items WHERE batch_id=NEW.batch_id)
        OR id IN (SELECT rule_id FROM mac_care_items WHERE batch_id=NEW.batch_id)
    );
    UPDATE mac_care_items SET
        status=CASE NEW.status WHEN 'ROLLED_BACK' THEN 'restored' ELSE 'review' END,
        message=CASE NEW.status WHEN 'ROLLED_BACK' THEN '원래 위치로 되돌렸습니다.'
            ELSE '복원 결과를 작업 기록에서 확인해 주세요.' END
    WHERE batch_id=NEW.batch_id;
END;
