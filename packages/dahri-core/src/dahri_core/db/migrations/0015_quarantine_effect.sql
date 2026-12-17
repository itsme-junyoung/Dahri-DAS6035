-- Only the last confirmed, nonempty attempt. No paths, batch IDs or dialogue.
CREATE TABLE IF NOT EXISTS quarantine_effect (
    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    payload_json TEXT NOT NULL
);

-- A failed permanent removal is not an undo. Preserve user consent in that case.
DROP TRIGGER mac_care_undo;
CREATE TRIGGER mac_care_undo AFTER UPDATE OF status ON action_batches
WHEN NEW.status IN ('UNDOING','ROLLED_BACK','NEEDS_REVIEW')
 AND NOT (
     OLD.status='VERIFIED' AND NEW.status='NEEDS_REVIEW' AND EXISTS (
         SELECT 1 FROM undo_ledger WHERE batch_id=NEW.batch_id
           AND op_kind='quarantine_move' AND failure_reason='QUARANTINE_DELETE_UNCONFIRMED'
     )
 )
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
