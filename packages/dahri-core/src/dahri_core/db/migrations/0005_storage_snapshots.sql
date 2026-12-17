-- 0005: W3 Storage X-Ray read-only snapshot cache

CREATE TABLE IF NOT EXISTS storage_xray_snapshots (
    snapshot_id           TEXT PRIMARY KEY,
    mole_version          TEXT NOT NULL,
    scan_status           TEXT NOT NULL CHECK (scan_status IN ('complete', 'partial', 'unavailable')),
    report_json           TEXT NOT NULL,
    dry_run_json          TEXT,
    created_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_xray_created ON storage_xray_snapshots(created_at DESC);
