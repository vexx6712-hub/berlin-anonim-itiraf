CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    last_name TEXT,
    notify_replies INTEGER NOT NULL DEFAULT 1,
    spam_score INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS restrictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL,
    group_id INTEGER,
    until_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_by INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    lifted_at TEXT
);

CREATE TABLE IF NOT EXISTS setup_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL,
    success INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('group_admin', 'content_moderator', 'report_officer', 'stats_viewer')),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_chat_id INTEGER NOT NULL UNIQUE,
    title TEXT NOT NULL,
    username TEXT,
    is_active INTEGER NOT NULL DEFAULT 0,
    is_archived INTEGER NOT NULL DEFAULT 0,
    publish_mode TEXT NOT NULL DEFAULT 'auto' CHECK (publish_mode IN ('auto', 'approval')),
    allow_anonymous INTEGER NOT NULL DEFAULT 1,
    allow_named INTEGER NOT NULL DEFAULT 1,
    daily_limit INTEGER NOT NULL DEFAULT 5,
    hourly_limit INTEGER NOT NULL DEFAULT 2,
    reply_hourly_limit INTEGER NOT NULL DEFAULT 10,
    allow_photo INTEGER NOT NULL DEFAULT 1,
    allow_voice INTEGER NOT NULL DEFAULT 0,
    allow_video INTEGER NOT NULL DEFAULT 0,
    max_text_length INTEGER NOT NULL DEFAULT 1000,
    bot_can_post INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_scopes (
    admin_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    PRIMARY KEY (admin_id, group_id),
    FOREIGN KEY (admin_id) REFERENCES admins(id),
    FOREIGN KEY (group_id) REFERENCES groups(id)
);

CREATE TABLE IF NOT EXISTS group_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_by INTEGER NOT NULL,
    expires_at TEXT,
    revoked_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (group_id) REFERENCES groups(id)
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id INTEGER NOT NULL,
    telegram_id INTEGER NOT NULL,
    linked_at TEXT NOT NULL,
    PRIMARY KEY (group_id, telegram_id),
    FOREIGN KEY (group_id) REFERENCES groups(id)
);

CREATE TABLE IF NOT EXISTS group_counters (
    group_id INTEGER PRIMARY KEY,
    next_number INTEGER NOT NULL,
    FOREIGN KEY (group_id) REFERENCES groups(id)
);

CREATE TABLE IF NOT EXISTS confessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    public_number INTEGER NOT NULL,
    author_telegram_id INTEGER NOT NULL,
    identity_mode TEXT NOT NULL CHECK (identity_mode IN ('anonymous', 'named')),
    display_name TEXT,
    body TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'queued', 'publishing', 'published', 'rejected', 'deleted', 'uncertain')),
    telegram_message_id INTEGER,
    notify_author INTEGER NOT NULL DEFAULT 1,
    accepts_replies INTEGER NOT NULL DEFAULT 1,
    reject_reason TEXT,
    media_kind TEXT,
    media_file_id TEXT,
    upload_id TEXT,
    client_key TEXT,
    created_at TEXT NOT NULL,
    published_at TEXT,
    UNIQUE (group_id, public_number),
    FOREIGN KEY (group_id) REFERENCES groups(id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_confessions_client_key
    ON confessions(client_key) WHERE client_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    confession_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    author_telegram_id INTEGER NOT NULL,
    body TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('group_reply', 'author_private')),
    status TEXT NOT NULL CHECK (status IN ('stored', 'pending', 'publishing', 'published', 'uncertain', 'rejected')),
    telegram_message_id INTEGER,
    notification_status TEXT NOT NULL DEFAULT 'pending' CHECK (notification_status IN ('pending', 'sent', 'failed', 'skipped')),
    notification_error TEXT,
    client_key TEXT,
    created_at TEXT NOT NULL,
    published_at TEXT,
    FOREIGN KEY (confession_id) REFERENCES confessions(id),
    FOREIGN KEY (group_id) REFERENCES groups(id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_replies_client_key
    ON replies(client_key) WHERE client_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS reply_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT NOT NULL UNIQUE,
    confession_id INTEGER NOT NULL,
    telegram_id INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('open', 'publishing', 'completed', 'cancelled')),
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    FOREIGN KEY (confession_id) REFERENCES confessions(id)
);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    confession_id INTEGER,
    reply_id INTEGER,
    group_id INTEGER,
    reporter_telegram_id INTEGER NOT NULL,
    reason TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'confession' CHECK (kind IN ('confession', 'appeal')),
    status TEXT NOT NULL CHECK (status IN ('pending', 'reviewing', 'resolved', 'rejected')),
    reviewer_telegram_id INTEGER,
    resolution TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_messages (
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);

CREATE TABLE IF NOT EXISTS seen_callbacks (
    callback_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_telegram_id INTEGER,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    meta_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS errors_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS help_seen (
    telegram_id INTEGER PRIMARY KEY,
    seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS uploads (
    id TEXT PRIMARY KEY,
    telegram_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    relpath TEXT NOT NULL,
    size INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    used_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_confessions_group_status ON confessions(group_id, status);
CREATE INDEX IF NOT EXISTS idx_confessions_author ON confessions(author_telegram_id);
CREATE INDEX IF NOT EXISTS idx_confessions_message ON confessions(group_id, telegram_message_id);
CREATE INDEX IF NOT EXISTS idx_replies_confession ON replies(confession_id);
CREATE INDEX IF NOT EXISTS idx_replies_message ON replies(group_id, telegram_message_id);
CREATE INDEX IF NOT EXISTS idx_reports_status ON reports(status);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at);
CREATE INDEX IF NOT EXISTS idx_restrictions_user ON restrictions(telegram_id);
