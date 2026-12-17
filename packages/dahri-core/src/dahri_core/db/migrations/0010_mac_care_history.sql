-- Upgrade existing care decisions without guessing the original proposal time.
ALTER TABLE mac_care_items ADD COLUMN proposed_at TEXT;
ALTER TABLE mac_care_items ADD COLUMN decided_at TEXT;
ALTER TABLE mac_care_items ADD COLUMN completed_at TEXT;
ALTER TABLE mac_care_items ADD COLUMN completed_message TEXT;
UPDATE mac_care_items SET completed_at=updated_at, completed_message=message WHERE status='done';
CREATE INDEX mac_care_history ON mac_care_items(updated_at, id)
    WHERE status IN ('done','review','restored','skipped');

DROP TRIGGER mac_care_undo;
CREATE TRIGGER mac_care_undo AFTER UPDATE OF status ON action_batches
WHEN NEW.status IN ('UNDOING','ROLLED_BACK','NEEDS_REVIEW')
BEGIN
    UPDATE mac_care_rules SET enabled=0 WHERE enabled=1 AND (
        source_id IN (SELECT id FROM mac_care_items WHERE batch_id=NEW.batch_id)
        OR id IN (SELECT rule_id FROM mac_care_items WHERE batch_id=NEW.batch_id)
    );
    UPDATE mac_care_items SET
        status=CASE NEW.status WHEN 'ROLLED_BACK' THEN 'restored' ELSE 'review' END,
        -- Match the six fractional digits of the steward clock for chronological comparison.
        updated_at=strftime('%Y-%m-%dT%H:%M:%f000Z', COALESCE(NEW.rolled_back_at, 'now')),
        message=CASE NEW.status WHEN 'ROLLED_BACK' THEN '원래 위치로 되돌렸습니다.'
            ELSE '복원 결과를 작업 기록에서 확인해 주세요.' END
    WHERE batch_id=NEW.batch_id;
END;
