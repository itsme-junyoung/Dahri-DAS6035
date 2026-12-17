-- Track permanent quarantine empty (`복원 대기함 비우기`) without mutating VERIFIED audit history.
ALTER TABLE action_batches ADD COLUMN purged_at TEXT;
