ALTER TABLE groups ADD COLUMN review_batch INTEGER NOT NULL DEFAULT 15;
ALTER TABLE groups ADD COLUMN bot_is_admin INTEGER NOT NULL DEFAULT 1;
ALTER TABLE confessions ADD COLUMN review_notified_at TEXT;

CREATE TABLE IF NOT EXISTS review_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    confession_id INTEGER NOT NULL REFERENCES confessions(id) ON DELETE CASCADE,
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_review_messages_confession ON review_messages(confession_id);
