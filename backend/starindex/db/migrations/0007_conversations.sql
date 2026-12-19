CREATE TABLE conversations (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'New conversation',
    repo_id INTEGER REFERENCES repos(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE conversation_turns (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    turn_key TEXT NOT NULL,
    question TEXT NOT NULL,
    report_id INTEGER REFERENCES reports(id) ON DELETE SET NULL,
    error TEXT,
    evidence TEXT,
    UNIQUE (conversation_id, turn_key)
);
CREATE INDEX conversation_turns_order ON conversation_turns(conversation_id, id);
CREATE INDEX conversation_turns_report ON conversation_turns(report_id) WHERE report_id IS NOT NULL;

CREATE TABLE conversation_uploads (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    turn_id INTEGER REFERENCES conversation_turns(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    media_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    data BLOB NOT NULL,
    excerpt TEXT,
    truncated INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX conversation_uploads_order ON conversation_uploads(conversation_id, turn_id, id);
