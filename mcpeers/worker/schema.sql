CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT,
    type TEXT NOT NULL,
    data TEXT NOT NULL,
    received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processing', 'done', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    processed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_status ON events (status, id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_events_source ON events (source_id) WHERE source_id IS NOT NULL;
