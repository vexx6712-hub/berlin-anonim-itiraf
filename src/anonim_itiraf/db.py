from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from anonim_itiraf.security import scrub

# Türkiye 2016'dan beri yıl boyunca UTC+3. zoneinfo verisi olmayan Windows ve
# Termux kurulumlarında da aynı gün sınırı kullanılsın.
ISTANBUL = timezone(timedelta(hours=3))
_AUDIT_DROP = {"body", "text", "token", "code", "secret", "init_data", "setup_code", "password"}


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def iso_hours_ago(hours: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).replace(microsecond=0).isoformat()


def istanbul_day_start() -> str:
    now = datetime.now(ISTANBUL)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _in(column: str, ids: list[int] | None) -> tuple[str, list]:
    if ids is None:
        return "", []
    if not ids:
        return " AND 0", []
    marks = ",".join("?" for _ in ids)
    return f" AND {column} IN ({marks})", list(ids)


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()

    async def connect(self) -> None:
        await asyncio.to_thread(self._connect)

    def _connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        self._conn = conn
        self._migrate(conn)

    def _migrate(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL
            )"""
        )
        applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        folder = Path(__file__).parent / "migrations"
        for path in sorted(folder.glob("*.sql")):
            version = int(path.name.split("_")[0])
            if version in applied:
                continue
            conn.executescript(path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, utcnow()),
            )

    def _with(self, fn):
        if self._conn is None:
            raise RuntimeError("Veritabanı bağlı değil.")
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                result = fn(self._conn)
                self._conn.commit()
                return result
            except Exception:
                try:
                    self._conn.rollback()
                except sqlite3.Error:
                    pass
                raise

    async def call(self, fn):
        return await asyncio.to_thread(self._with, fn)

    async def close(self) -> None:
        def work():
            with self._lock:
                if self._conn is not None:
                    self._conn.close()
                    self._conn = None

        await asyncio.to_thread(work)

    async def ping(self) -> bool:
        def work(conn):
            row = conn.execute("SELECT 1 AS ok").fetchone()
            return bool(row and row["ok"] == 1)

        return await self.call(work)

    async def backup_to(self, dest: Path) -> None:
        def work():
            dest.parent.mkdir(parents=True, exist_ok=True)
            source = sqlite3.connect(self.path)
            target = sqlite3.connect(dest)
            try:
                source.execute("PRAGMA busy_timeout=5000")
                source.backup(target)
                check = target.execute("PRAGMA integrity_check").fetchone()
                if not check or check[0] != "ok":
                    raise RuntimeError("Yedek bütünlük kontrolünden geçmedi.")
            finally:
                target.close()
                source.close()

        await asyncio.to_thread(work)

    async def get_setting(self, key: str) -> str | None:
        def work(conn):
            row = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
            return None if row is None else str(row["value"])

        return await self.call(work)

    async def set_setting(self, key: str, value: str) -> None:
        def work(conn):
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

        await self.call(work)

    async def get_owner(self) -> int | None:
        value = await self.get_setting("owner_telegram_id")
        return int(value) if value else None

    async def set_owner(self, telegram_id: int) -> None:
        await self.set_setting("owner_telegram_id", str(int(telegram_id)))

    async def clear_owner(self) -> None:
        def work(conn):
            conn.execute("DELETE FROM app_settings WHERE key='owner_telegram_id'")

        await self.call(work)

    async def upsert_user(self, telegram_id: int, username: str | None, first_name: str | None, last_name: str | None) -> None:
        now = utcnow()

        def work(conn):
            conn.execute(
                """INSERT INTO users (telegram_id, username, first_name, last_name, created_at, last_seen_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(telegram_id) DO UPDATE SET
                     username=COALESCE(excluded.username, users.username),
                     first_name=COALESCE(excluded.first_name, users.first_name),
                     last_name=COALESCE(excluded.last_name, users.last_name),
                     last_seen_at=excluded.last_seen_at""",
                (telegram_id, username, first_name, last_name, now, now),
            )

        await self.call(work)

    async def get_user(self, telegram_id: int) -> dict | None:
        def work(conn):
            row = conn.execute("SELECT * FROM users WHERE telegram_id=?", (telegram_id,)).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def set_notify(self, telegram_id: int, enabled: bool) -> None:
        def work(conn):
            conn.execute("UPDATE users SET notify_replies=? WHERE telegram_id=?", (1 if enabled else 0, telegram_id))

        await self.call(work)

    async def record_setup_attempt(self, telegram_id: int, success: bool) -> None:
        def work(conn):
            conn.execute(
                "INSERT INTO setup_attempts (telegram_id, success, created_at) VALUES (?, ?, ?)",
                (telegram_id, 1 if success else 0, utcnow()),
            )

        await self.call(work)

    async def count_failed_setups(self, telegram_id: int, since: str) -> int:
        def work(conn):
            row = conn.execute(
                """SELECT COUNT(*) AS n FROM setup_attempts
                   WHERE telegram_id=? AND success=0 AND created_at>=?""",
                (telegram_id, since),
            ).fetchone()
            return int(row["n"])

        return await self.call(work)

    async def has_seen_help(self, telegram_id: int) -> bool:
        def work(conn):
            row = conn.execute("SELECT 1 FROM help_seen WHERE telegram_id=?", (telegram_id,)).fetchone()
            return row is not None

        return await self.call(work)

    async def mark_help_seen(self, telegram_id: int) -> None:
        def work(conn):
            conn.execute(
                "INSERT INTO help_seen (telegram_id, seen_at) VALUES (?, ?) ON CONFLICT(telegram_id) DO NOTHING",
                (telegram_id, utcnow()),
            )

        await self.call(work)

    async def add_admin(self, telegram_id: int, role: str, created_by: int, group_ids: list[int]) -> int:
        def work(conn):
            cur = conn.execute(
                """INSERT INTO admins (telegram_id, role, is_active, created_by, created_at)
                   VALUES (?, ?, 1, ?, ?)""",
                (telegram_id, role, created_by, utcnow()),
            )
            admin_id = int(cur.lastrowid)
            for group_id in group_ids:
                conn.execute(
                    "INSERT INTO admin_scopes (admin_id, group_id) VALUES (?, ?)",
                    (admin_id, group_id),
                )
            return admin_id

        return await self.call(work)

    async def get_admin(self, telegram_id: int) -> dict | None:
        def work(conn):
            row = conn.execute("SELECT * FROM admins WHERE telegram_id=?", (telegram_id,)).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def list_admins(self) -> list[dict]:
        def work(conn):
            rows = conn.execute("SELECT * FROM admins ORDER BY id").fetchall()
            result = []
            for row in rows:
                item = dict(row)
                scopes = conn.execute(
                    "SELECT group_id FROM admin_scopes WHERE admin_id=?",
                    (row["id"],),
                ).fetchall()
                item["group_ids"] = [int(scope["group_id"]) for scope in scopes]
                result.append(item)
            return result

        return await self.call(work)

    async def scopes_for(self, admin_id: int) -> list[int]:
        def work(conn):
            rows = conn.execute("SELECT group_id FROM admin_scopes WHERE admin_id=?", (admin_id,)).fetchall()
            return [int(row["group_id"]) for row in rows]

        return await self.call(work)

    async def update_admin(self, telegram_id: int, role: str | None, is_active: int | None, group_ids: list[int] | None) -> None:
        def work(conn):
            row = conn.execute("SELECT id FROM admins WHERE telegram_id=?", (telegram_id,)).fetchone()
            if row is None:
                return False
            if role is not None:
                conn.execute("UPDATE admins SET role=? WHERE id=?", (role, row["id"]))
            if is_active is not None:
                conn.execute("UPDATE admins SET is_active=? WHERE id=?", (is_active, row["id"]))
            if group_ids is not None:
                conn.execute("DELETE FROM admin_scopes WHERE admin_id=?", (row["id"],))
                for group_id in group_ids:
                    conn.execute(
                        "INSERT INTO admin_scopes (admin_id, group_id) VALUES (?, ?)",
                        (row["id"], group_id),
                    )
            return True

        return await self.call(work)

    async def add_admin_scope(self, telegram_id: int, group_id: int) -> None:
        def work(conn):
            row = conn.execute("SELECT id FROM admins WHERE telegram_id=?", (telegram_id,)).fetchone()
            if row is None:
                return
            exists = conn.execute(
                "SELECT 1 FROM admin_scopes WHERE admin_id=? AND group_id=?",
                (row["id"], group_id),
            ).fetchone()
            if exists is None:
                conn.execute("INSERT INTO admin_scopes (admin_id, group_id) VALUES (?, ?)", (row["id"], group_id))

        await self.call(work)

    async def remove_admin_scope(self, telegram_id: int, group_id: int) -> int:
        def work(conn):
            row = conn.execute("SELECT id FROM admins WHERE telegram_id=?", (telegram_id,)).fetchone()
            if row is None:
                return -1
            conn.execute("DELETE FROM admin_scopes WHERE admin_id=? AND group_id=?", (row["id"], group_id))
            left = conn.execute("SELECT COUNT(*) AS n FROM admin_scopes WHERE admin_id=?", (row["id"],)).fetchone()
            return int(left["n"])

        return await self.call(work)

    async def group_admins(self, group_id: int) -> list[dict]:
        def work(conn):
            rows = conn.execute(
                """SELECT a.telegram_id, a.role, a.is_active, u.username, u.first_name
                   FROM admins a
                   JOIN admin_scopes s ON s.admin_id=a.id
                   LEFT JOIN users u ON u.telegram_id=a.telegram_id
                   WHERE s.group_id=? ORDER BY a.id""",
                (group_id,),
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)

    async def unnotified_pending(self, group_id: int) -> list[dict]:
        def work(conn):
            rows = conn.execute(
                """SELECT * FROM confessions
                   WHERE group_id=? AND status='pending' AND review_notified_at IS NULL
                   ORDER BY id""",
                (group_id,),
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)

    async def claim_review_notice(self, confession_id: int) -> bool:
        def work(conn):
            cur = conn.execute(
                "UPDATE confessions SET review_notified_at=? WHERE id=? AND review_notified_at IS NULL",
                (utcnow(), confession_id),
            )
            return cur.rowcount == 1

        return await self.call(work)

    async def add_review_message(self, confession_id: int, chat_id: int, message_id: int) -> None:
        def work(conn):
            conn.execute(
                "INSERT INTO review_messages (confession_id, chat_id, message_id, created_at) VALUES (?, ?, ?, ?)",
                (confession_id, chat_id, message_id, utcnow()),
            )

        await self.call(work)

    async def take_review_messages(self, confession_id: int) -> list[dict]:
        def work(conn):
            rows = conn.execute(
                "SELECT chat_id, message_id FROM review_messages WHERE confession_id=?",
                (confession_id,),
            ).fetchall()
            conn.execute("DELETE FROM review_messages WHERE confession_id=?", (confession_id,))
            return [dict(row) for row in rows]

        return await self.call(work)

    async def insert_group(self, chat_id: int, title: str, username: str | None, is_active: int, can_post: int) -> int:
        now = utcnow()

        def work(conn):
            cur = conn.execute(
                """INSERT INTO groups (
                    telegram_chat_id, title, username, is_active, bot_can_post, review_batch, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?)""",
                (chat_id, title, username, is_active, can_post, now, now),
            )
            return int(cur.lastrowid)

        return await self.call(work)

    async def get_group(self, group_id: int) -> dict | None:
        def work(conn):
            row = conn.execute("SELECT * FROM groups WHERE id=?", (group_id,)).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def get_group_by_chat(self, chat_id: int) -> dict | None:
        def work(conn):
            row = conn.execute("SELECT * FROM groups WHERE telegram_chat_id=?", (chat_id,)).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def update_group_fields(self, group_id: int, fields: dict) -> None:
        allowed = {
            "title",
            "username",
            "is_active",
            "is_archived",
            "publish_mode",
            "allow_anonymous",
            "allow_named",
            "daily_limit",
            "hourly_limit",
            "reply_hourly_limit",
            "allow_photo",
            "allow_voice",
            "allow_video",
            "max_text_length",
            "bot_can_post",
            "review_batch",
            "bot_is_admin",
        }
        clean = {key: fields[key] for key in fields if key in allowed}
        if not clean:
            return

        def work(conn):
            assignments = ", ".join(f"{key}=?" for key in clean)
            params = list(clean.values()) + [utcnow(), group_id]
            conn.execute(f"UPDATE groups SET {assignments}, updated_at=? WHERE id=?", params)

        await self.call(work)

    async def list_groups(self, group_ids: list[int] | None, *, include_archived: bool = False) -> list[dict]:
        def work(conn):
            if group_ids is not None and not group_ids:
                return []
            where = []
            params: list = []
            if not include_archived:
                where.append("g.is_archived=0")
            if group_ids is not None:
                where.append(f"g.id IN ({','.join('?' for _ in group_ids)})")
                params.extend(group_ids)
            clause = f"WHERE {' AND '.join(where)}" if where else ""
            rows = conn.execute(
                f"""SELECT g.*,
                    (SELECT COUNT(*) FROM confessions c WHERE c.group_id=g.id AND c.status!='deleted') AS confession_count,
                    (SELECT COUNT(*) FROM replies r WHERE r.group_id=g.id) AS reply_count
                    FROM groups g {clause} ORDER BY g.title COLLATE NOCASE""",
                params,
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)

    async def create_link(self, group_id: int, token_hash: str, created_by: int, expires_at: str | None) -> int:
        def work(conn):
            cur = conn.execute(
                """INSERT INTO group_links (group_id, token_hash, created_by, expires_at, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (group_id, token_hash, created_by, expires_at, utcnow()),
            )
            return int(cur.lastrowid)

        return await self.call(work)

    async def get_link_by_hash(self, token_hash: str) -> dict | None:
        def work(conn):
            row = conn.execute("SELECT * FROM group_links WHERE token_hash=?", (token_hash,)).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def revoke_group_links(self, group_id: int) -> None:
        def work(conn):
            conn.execute(
                "UPDATE group_links SET revoked_at=? WHERE group_id=? AND revoked_at IS NULL",
                (utcnow(), group_id),
            )

        await self.call(work)

    async def add_member(self, group_id: int, telegram_id: int) -> None:
        def work(conn):
            conn.execute(
                """INSERT INTO group_members (group_id, telegram_id, linked_at) VALUES (?, ?, ?)
                   ON CONFLICT(group_id, telegram_id) DO NOTHING""",
                (group_id, telegram_id, utcnow()),
            )

        await self.call(work)

    async def is_member(self, group_id: int, telegram_id: int) -> bool:
        def work(conn):
            row = conn.execute(
                "SELECT 1 FROM group_members WHERE group_id=? AND telegram_id=?",
                (group_id, telegram_id),
            ).fetchone()
            return row is not None

        return await self.call(work)

    async def groups_for_member(self, telegram_id: int) -> list[dict]:
        def work(conn):
            rows = conn.execute(
                """SELECT g.id, g.title, g.is_active, g.publish_mode, g.allow_anonymous, g.allow_named,
                          g.allow_photo, g.allow_voice, g.allow_video, g.max_text_length
                   FROM group_members m JOIN groups g ON g.id=m.group_id
                   WHERE m.telegram_id=? AND g.is_archived=0
                   ORDER BY g.title COLLATE NOCASE""",
                (telegram_id,),
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)

    async def insert_confession_if_allowed(self, data: dict) -> dict:
        def work(conn):
            client_key = data.get("client_key")
            if client_key:
                existing = conn.execute("SELECT * FROM confessions WHERE client_key=?", (client_key,)).fetchone()
                if existing:
                    return {"ok": True, "duplicate": True, "row": dict(existing)}
            if not data.get("unlimited"):
                banned = conn.execute(
                    """SELECT id FROM restrictions
                       WHERE telegram_id=? AND lifted_at IS NULL AND until_at>?
                         AND (group_id IS NULL OR group_id=?)
                       LIMIT 1""",
                    (data["author_id"], data["now"], data["group_id"]),
                ).fetchone()
                if banned:
                    return {"ok": False, "error": "restricted"}
                day_count = conn.execute(
                    """SELECT COUNT(*) AS n FROM confessions
                       WHERE group_id=? AND author_telegram_id=? AND created_at>=? AND status!='deleted'""",
                    (data["group_id"], data["author_id"], data["day_start"]),
                ).fetchone()["n"]
                if day_count >= data["daily_limit"]:
                    conn.execute("UPDATE users SET spam_score=spam_score+1 WHERE telegram_id=?", (data["author_id"],))
                    return {"ok": False, "error": "daily"}
                hour_count = conn.execute(
                    """SELECT COUNT(*) AS n FROM confessions
                       WHERE group_id=? AND author_telegram_id=? AND created_at>=? AND status!='deleted'""",
                    (data["group_id"], data["author_id"], data["hour_start"]),
                ).fetchone()["n"]
                user_hour = conn.execute(
                    """SELECT COUNT(*) AS n FROM confessions
                       WHERE author_telegram_id=? AND created_at>=? AND status!='deleted'""",
                    (data["author_id"], data["hour_start"]),
                ).fetchone()["n"]
                if hour_count >= data["hourly_limit"] or user_hour >= data["user_hourly_limit"]:
                    conn.execute("UPDATE users SET spam_score=spam_score+1 WHERE telegram_id=?", (data["author_id"],))
                    return {"ok": False, "error": "hourly"}
            counter = conn.execute(
                "SELECT next_number FROM group_counters WHERE group_id=?",
                (data["group_id"],),
            ).fetchone()
            if counter is None:
                number = 1
                conn.execute("INSERT INTO group_counters (group_id, next_number) VALUES (?, 2)", (data["group_id"],))
            else:
                number = int(counter["next_number"])
                conn.execute(
                    "UPDATE group_counters SET next_number=? WHERE group_id=?",
                    (number + 1, data["group_id"]),
                )
            status = "pending" if data["publish_mode"] == "approval" and not data.get("unlimited") else "queued"
            cur = conn.execute(
                """INSERT INTO confessions (
                    group_id, public_number, author_telegram_id, identity_mode, display_name, body, status,
                    media_kind, media_file_id, upload_id, client_key, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    data["group_id"],
                    number,
                    data["author_id"],
                    data["identity_mode"],
                    data.get("display_name"),
                    data["body"],
                    status,
                    data.get("media_kind"),
                    data.get("media_file_id"),
                    data.get("upload_id"),
                    client_key,
                    data["now"],
                ),
            )
            row = conn.execute("SELECT * FROM confessions WHERE id=?", (cur.lastrowid,)).fetchone()
            return {"ok": True, "duplicate": False, "row": dict(row)}

        return await self.call(work)

    async def get_confession(self, confession_id: int) -> dict | None:
        def work(conn):
            row = conn.execute("SELECT * FROM confessions WHERE id=?", (confession_id,)).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def list_confessions(
        self,
        *,
        group_ids: list[int] | None,
        status: str | None = None,
        author_id: int | None = None,
        include_deleted: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        def work(conn):
            if group_ids is not None and not group_ids:
                return []
            where: list[str] = []
            params: list = []
            if group_ids is not None:
                where.append(f"c.group_id IN ({','.join('?' for _ in group_ids)})")
                params.extend(group_ids)
            if status:
                where.append("c.status=?")
                params.append(status)
            elif not include_deleted:
                where.append("c.status!='deleted'")
            if author_id is not None:
                where.append("c.author_telegram_id=?")
                params.append(author_id)
            clause = f"WHERE {' AND '.join(where)}" if where else ""
            params.extend([int(limit), int(offset)])
            rows = conn.execute(
                f"""SELECT c.*, u.username AS author_username, u.first_name AS author_first_name,
                           u.last_name AS author_last_name, g.title AS group_title
                    FROM confessions c
                    LEFT JOIN users u ON u.telegram_id=c.author_telegram_id
                    LEFT JOIN groups g ON g.id=c.group_id
                    {clause} ORDER BY c.id DESC LIMIT ? OFFSET ?""",
                params,
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)

    async def claim_publish(self, confession_id: int) -> bool:
        def work(conn):
            cur = conn.execute(
                """UPDATE confessions SET status='publishing'
                   WHERE id=? AND status='queued' AND telegram_message_id IS NULL""",
                (confession_id,),
            )
            return cur.rowcount == 1

        return await self.call(work)

    async def mark_published(self, confession_id: int, message_id: int) -> None:
        def work(conn):
            conn.execute(
                """UPDATE confessions
                   SET status='published', telegram_message_id=?, published_at=?
                   WHERE id=? AND status='publishing'""",
                (message_id, utcnow(), confession_id),
            )

        await self.call(work)

    async def set_status_if(self, confession_id: int, expected: str, status: str, reason: str | None = None) -> bool:
        def work(conn):
            cur = conn.execute(
                "UPDATE confessions SET status=?, reject_reason=COALESCE(?, reject_reason) WHERE id=? AND status=?",
                (status, reason, confession_id, expected),
            )
            return cur.rowcount == 1

        return await self.call(work)

    async def set_confession_notify(self, confession_id: int, enabled: bool) -> None:
        def work(conn):
            conn.execute(
                "UPDATE confessions SET notify_author=? WHERE id=?",
                (1 if enabled else 0, confession_id),
            )

        await self.call(work)

    async def clear_confession(self, confession_id: int) -> dict | None:
        def work(conn):
            row = conn.execute("SELECT * FROM confessions WHERE id=?", (confession_id,)).fetchone()
            if row is None:
                return None
            conn.execute(
                """UPDATE confessions
                   SET status='deleted', body='', display_name=NULL, accepts_replies=0
                   WHERE id=?""",
                (confession_id,),
            )
            replies = conn.execute(
                "SELECT id, telegram_message_id, group_id FROM replies WHERE confession_id=?",
                (confession_id,),
            ).fetchall()
            conn.execute("UPDATE replies SET body='' WHERE confession_id=?", (confession_id,))
            return {"confession": dict(row), "replies": [dict(item) for item in replies]}

        return await self.call(work)

    async def find_confession_by_message(self, group_id: int, message_id: int) -> dict | None:
        def work(conn):
            row = conn.execute(
                "SELECT * FROM confessions WHERE group_id=? AND telegram_message_id=?",
                (group_id, message_id),
            ).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def find_reply_by_message(self, group_id: int, message_id: int) -> dict | None:
        def work(conn):
            row = conn.execute(
                "SELECT * FROM replies WHERE group_id=? AND telegram_message_id=?",
                (group_id, message_id),
            ).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def store_group_reply(self, data: dict) -> dict:
        def work(conn):
            seen = conn.execute(
                "SELECT 1 FROM seen_messages WHERE chat_id=? AND message_id=?",
                (data["chat_id"], data["message_id"]),
            ).fetchone()
            if seen:
                return {"duplicate": True}
            conn.execute(
                "INSERT INTO seen_messages (chat_id, message_id, created_at) VALUES (?, ?, ?)",
                (data["chat_id"], data["message_id"], data["now"]),
            )
            group = conn.execute(
                "SELECT * FROM groups WHERE telegram_chat_id=?",
                (data["chat_id"],),
            ).fetchone()
            if group is None or not group["is_active"] or group["is_archived"]:
                return {"duplicate": False, "ignored": True, "reason": "group"}
            confession = conn.execute(
                "SELECT * FROM confessions WHERE group_id=? AND telegram_message_id=?",
                (group["id"], data["reply_to_message_id"]),
            ).fetchone()
            if confession is None:
                reply = conn.execute(
                    "SELECT confession_id FROM replies WHERE group_id=? AND telegram_message_id=?",
                    (group["id"], data["reply_to_message_id"]),
                ).fetchone()
                if reply:
                    confession = conn.execute(
                        "SELECT * FROM confessions WHERE id=?",
                        (reply["confession_id"],),
                    ).fetchone()
            if confession is None or confession["status"] != "published" or not confession["accepts_replies"]:
                return {"duplicate": False, "ignored": True, "reason": "confession"}
            cur = conn.execute(
                """INSERT INTO replies (
                    confession_id, group_id, author_telegram_id, body, kind, status,
                    notification_status, created_at
                ) VALUES (?, ?, ?, ?, 'group_reply', 'stored', 'pending', ?)""",
                (
                    confession["id"],
                    group["id"],
                    data["author_id"],
                    data["body"],
                    data["now"],
                ),
            )
            user = conn.execute(
                "SELECT notify_replies FROM users WHERE telegram_id=?",
                (confession["author_telegram_id"],),
            ).fetchone()
            user_allows = user is None or int(user["notify_replies"]) == 1
            notify = int(confession["notify_author"]) == 1 and user_allows
            skip = None
            if not user_allows or not confession["notify_author"]:
                skip = "disabled"
            return {
                "duplicate": False,
                "ignored": False,
                "reply_id": int(cur.lastrowid),
                "notify": notify,
                "skip_reason": skip,
                "author_id": int(confession["author_telegram_id"]),
                "number": int(confession["public_number"]),
                "group_title": group["title"],
                "group_username": group["username"],
                "group_chat_id": int(group["telegram_chat_id"]),
                "confession_message_id": confession["telegram_message_id"],
                "confession_id": int(confession["id"]),
                "body": data["body"],
            }

        return await self.call(work)

    async def set_reply_notification(self, reply_id: int, status: str, error: str | None) -> None:
        def work(conn):
            conn.execute(
                "UPDATE replies SET notification_status=?, notification_error=? WHERE id=?",
                (status, error, reply_id),
            )

        await self.call(work)

    async def list_inbox(self, telegram_id: int) -> list[dict]:
        def work(conn):
            rows = conn.execute(
                """SELECT r.id, r.confession_id, r.body, r.created_at, r.kind, r.notification_status,
                          c.public_number, c.group_id, g.title AS group_title
                   FROM replies r
                   JOIN confessions c ON c.id=r.confession_id
                   JOIN groups g ON g.id=c.group_id
                   WHERE c.author_telegram_id=? AND r.kind='group_reply'
                   ORDER BY r.id DESC LIMIT 50""",
                (telegram_id,),
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)

    async def list_replies(self, confession_id: int) -> list[dict]:
        def work(conn):
            rows = conn.execute(
                "SELECT * FROM replies WHERE confession_id=? ORDER BY id",
                (confession_id,),
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)

    async def open_session(self, token_hash: str, confession_id: int, telegram_id: int, expires_at: str) -> int:
        def work(conn):
            conn.execute(
                "UPDATE reply_sessions SET state='cancelled' WHERE telegram_id=? AND state='open'",
                (telegram_id,),
            )
            cur = conn.execute(
                """INSERT INTO reply_sessions (token_hash, confession_id, telegram_id, state, expires_at, created_at)
                   VALUES (?, ?, ?, 'open', ?, ?)""",
                (token_hash, confession_id, telegram_id, expires_at, utcnow()),
            )
            return int(cur.lastrowid)

        return await self.call(work)

    async def prepare_author_reply(self, data: dict) -> dict:
        def work(conn):
            client_key = data.get("client_key")
            if client_key:
                existing = conn.execute("SELECT * FROM replies WHERE client_key=?", (client_key,)).fetchone()
                if existing:
                    return {"ok": True, "duplicate": True, "reply": dict(existing)}
            session_id = data.get("session_id")
            confession_id = data.get("confession_id")
            if session_id:
                session = conn.execute(
                    """SELECT * FROM reply_sessions
                       WHERE id=? AND telegram_id=? AND state='open' AND expires_at>?""",
                    (session_id, data["author_id"], data["now"]),
                ).fetchone()
                if session is None:
                    return {"ok": False, "error": "session"}
                confession_id = int(session["confession_id"])
            elif confession_id is None:
                session = conn.execute(
                    """SELECT * FROM reply_sessions
                       WHERE telegram_id=? AND state='open' AND expires_at>?
                       ORDER BY id DESC LIMIT 1""",
                    (data["author_id"], data["now"]),
                ).fetchone()
                if session is None:
                    return {"ok": False, "error": "session"}
                session_id = int(session["id"])
                confession_id = int(session["confession_id"])
            confession = conn.execute("SELECT * FROM confessions WHERE id=?", (confession_id,)).fetchone()
            if confession is None or int(confession["author_telegram_id"]) != int(data["author_id"]):
                return {"ok": False, "error": "not_owner"}
            if confession["status"] != "published" or not confession["accepts_replies"]:
                return {"ok": False, "error": "closed"}
            group = conn.execute("SELECT * FROM groups WHERE id=?", (confession["group_id"],)).fetchone()
            if group is None or not group["is_active"] or not group["bot_can_post"] or group["is_archived"]:
                return {"ok": False, "error": "group"}
            if not data.get("unlimited"):
                banned = conn.execute(
                    """SELECT id FROM restrictions
                       WHERE telegram_id=? AND lifted_at IS NULL AND until_at>?
                         AND (group_id IS NULL OR group_id=?) LIMIT 1""",
                    (data["author_id"], data["now"], group["id"]),
                ).fetchone()
                if banned:
                    return {"ok": False, "error": "restricted"}
                hour_count = conn.execute(
                    """SELECT COUNT(*) AS n FROM replies
                       WHERE author_telegram_id=? AND kind='author_private' AND created_at>=?""",
                    (data["author_id"], data["hour_start"]),
                ).fetchone()["n"]
                if hour_count >= int(group["reply_hourly_limit"]):
                    return {"ok": False, "error": "limit"}
            status = "pending" if group["publish_mode"] == "approval" and not data.get("unlimited") else "publishing"
            if session_id:
                claimed = conn.execute(
                    "UPDATE reply_sessions SET state='publishing' WHERE id=? AND state='open'",
                    (session_id,),
                )
                if claimed.rowcount != 1:
                    return {"ok": False, "error": "session"}
            cur = conn.execute(
                """INSERT INTO replies (
                    confession_id, group_id, author_telegram_id, body, kind, status,
                    notification_status, client_key, created_at
                ) VALUES (?, ?, ?, ?, 'author_private', ?, 'skipped', ?, ?)""",
                (
                    confession["id"],
                    group["id"],
                    data["author_id"],
                    data["body"],
                    status,
                    client_key,
                    data["now"],
                ),
            )
            if session_id and status == "pending":
                conn.execute(
                    "UPDATE reply_sessions SET state='completed', completed_at=? WHERE id=?",
                    (data["now"], session_id),
                )
            return {
                "ok": True,
                "duplicate": False,
                "reply_id": int(cur.lastrowid),
                "status": status,
                "session_id": session_id,
                "confession": dict(confession),
                "group": dict(group),
            }

        return await self.call(work)

    async def mark_reply_published(self, reply_id: int, message_id: int) -> None:
        def work(conn):
            conn.execute(
                """UPDATE replies
                   SET status='published', telegram_message_id=?, published_at=?
                   WHERE id=?""",
                (message_id, utcnow(), reply_id),
            )

        await self.call(work)

    async def set_reply_status(self, reply_id: int, status: str) -> None:
        def work(conn):
            conn.execute("UPDATE replies SET status=? WHERE id=?", (status, reply_id))

        await self.call(work)

    async def finish_session(self, session_id: int, state: str) -> None:
        def work(conn):
            conn.execute(
                "UPDATE reply_sessions SET state=?, completed_at=? WHERE id=?",
                (state, utcnow(), session_id),
            )

        await self.call(work)

    async def get_reply(self, reply_id: int) -> dict | None:
        def work(conn):
            row = conn.execute("SELECT * FROM replies WHERE id=?", (reply_id,)).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def approve_reply_claim(self, reply_id: int) -> dict | None:
        def work(conn):
            cur = conn.execute(
                """UPDATE replies SET status='publishing'
                   WHERE id=? AND status='pending' AND kind='author_private'""",
                (reply_id,),
            )
            if cur.rowcount != 1:
                return None
            reply = conn.execute("SELECT * FROM replies WHERE id=?", (reply_id,)).fetchone()
            confession = conn.execute("SELECT * FROM confessions WHERE id=?", (reply["confession_id"],)).fetchone()
            group = conn.execute("SELECT * FROM groups WHERE id=?", (reply["group_id"],)).fetchone()
            return {"reply": dict(reply), "confession": dict(confession), "group": dict(group)}

        return await self.call(work)

    async def insert_report(self, data: dict) -> dict:
        def work(conn):
            if data.get("confession_id"):
                existing = conn.execute(
                    """SELECT * FROM reports
                       WHERE reporter_telegram_id=? AND confession_id=? AND status IN ('pending','reviewing')
                       LIMIT 1""",
                    (data["reporter_id"], data["confession_id"]),
                ).fetchone()
                if existing:
                    return {"duplicate": True, "row": dict(existing)}
            now = utcnow()
            cur = conn.execute(
                """INSERT INTO reports (
                    confession_id, reply_id, group_id, reporter_telegram_id, reason, kind, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                (
                    data.get("confession_id"),
                    data.get("reply_id"),
                    data.get("group_id"),
                    data["reporter_id"],
                    data["reason"],
                    data.get("kind") or "confession",
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM reports WHERE id=?", (cur.lastrowid,)).fetchone()
            return {"duplicate": False, "row": dict(row)}

        return await self.call(work)

    async def list_reports(self, group_ids: list[int] | None, status: str | None) -> list[dict]:
        def work(conn):
            if group_ids is not None and not group_ids:
                return []
            where = ["1=1"]
            params: list = []
            if group_ids is not None:
                marks = ",".join("?" for _ in group_ids)
                where.append(f"group_id IN ({marks})")
                params.extend(group_ids)
            if status:
                where.append("status=?")
                params.append(status)
            rows = conn.execute(
                f"SELECT * FROM reports WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 100",
                params,
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)

    async def get_report(self, report_id: int) -> dict | None:
        def work(conn):
            row = conn.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def update_report(self, report_id: int, status: str, reviewer_id: int, resolution: str) -> None:
        def work(conn):
            conn.execute(
                """UPDATE reports
                   SET status=?, reviewer_telegram_id=?, resolution=?, updated_at=?
                   WHERE id=?""",
                (status, reviewer_id, resolution, utcnow(), report_id),
            )

        await self.call(work)

    async def add_restriction(self, telegram_id: int, group_id: int | None, until_at: str, reason: str, created_by: int) -> int:
        def work(conn):
            cur = conn.execute(
                """INSERT INTO restrictions (telegram_id, group_id, until_at, reason, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (telegram_id, group_id, until_at, reason, created_by, utcnow()),
            )
            return int(cur.lastrowid)

        return await self.call(work)

    async def lift_restrictions(self, telegram_id: int, group_id: int | None) -> int:
        def work(conn):
            if group_id is None:
                cur = conn.execute(
                    """UPDATE restrictions SET lifted_at=?
                       WHERE telegram_id=? AND lifted_at IS NULL""",
                    (utcnow(), telegram_id),
                )
            else:
                cur = conn.execute(
                    """UPDATE restrictions SET lifted_at=?
                       WHERE telegram_id=? AND group_id=? AND lifted_at IS NULL""",
                    (utcnow(), telegram_id, group_id),
                )
            return int(cur.rowcount)

        return await self.call(work)

    async def list_user_directory(self, group_ids: list[int] | None, query: str | None) -> list[dict]:
        def work(conn):
            params: list = []
            member_clause = ""
            if group_ids is not None:
                if not group_ids:
                    return []
                marks = ",".join("?" for _ in group_ids)
                member_clause = f"WHERE m.group_id IN ({marks})"
                params.extend(group_ids)
            sql = f"""SELECT DISTINCT u.* FROM users u
                      JOIN group_members m ON m.telegram_id=u.telegram_id
                      {member_clause}
                      ORDER BY u.last_seen_at DESC LIMIT 100"""
            if query:
                safe_query = query.strip().lstrip("@").replace("%", "").replace("_", "")
                like = f"%{safe_query}%"
                if group_ids is not None:
                    sql = f"""SELECT DISTINCT u.* FROM users u
                              JOIN group_members m ON m.telegram_id=u.telegram_id
                              WHERE m.group_id IN ({','.join('?' for _ in group_ids)})
                                AND (u.username LIKE ? OR u.first_name LIKE ? OR CAST(u.telegram_id AS TEXT)=?)
                              ORDER BY u.last_seen_at DESC LIMIT 100"""
                    params = [*group_ids, like, like, safe_query]
                else:
                    sql = """SELECT * FROM users
                             WHERE username LIKE ? OR first_name LIKE ? OR CAST(telegram_id AS TEXT)=?
                             ORDER BY last_seen_at DESC LIMIT 100"""
                    params = [like, like, safe_query]
            rows = conn.execute(sql, params).fetchall()
            result = []
            now = utcnow()
            for row in rows:
                item = dict(row)
                restriction_params: list = [row["telegram_id"], now]
                restriction_sql = """SELECT * FROM restrictions
                                     WHERE telegram_id=? AND lifted_at IS NULL AND until_at>?"""
                if group_ids is not None:
                    marks = ",".join("?" for _ in group_ids)
                    restriction_sql += f" AND (group_id IS NULL OR group_id IN ({marks}))"
                    restriction_params.extend(group_ids)
                restriction_sql += " ORDER BY id DESC LIMIT 1"
                restriction = conn.execute(restriction_sql, restriction_params).fetchone()
                item["restriction"] = dict(restriction) if restriction else None
                result.append(item)
            return result

        return await self.call(work)

    async def mark_callback(self, callback_id: str) -> bool:
        def work(conn):
            exists = conn.execute(
                "SELECT 1 FROM seen_callbacks WHERE callback_id=?",
                (callback_id,),
            ).fetchone()
            if exists:
                return False
            conn.execute(
                "INSERT INTO seen_callbacks (callback_id, created_at) VALUES (?, ?)",
                (callback_id, utcnow()),
            )
            return True

        return await self.call(work)

    async def mark_stuck_uncertain(self) -> dict:
        def work(conn):
            confessions = conn.execute(
                """UPDATE confessions SET status='uncertain'
                   WHERE status='publishing' AND telegram_message_id IS NULL"""
            ).rowcount
            replies = conn.execute(
                """UPDATE replies SET status='uncertain'
                   WHERE status='publishing' AND telegram_message_id IS NULL AND kind='author_private'"""
            ).rowcount
            sessions = conn.execute(
                "UPDATE reply_sessions SET state='cancelled' WHERE state='publishing'"
            ).rowcount
            return {"confessions": confessions, "replies": replies, "sessions": sessions}

        return await self.call(work)

    async def apply_retention(self, days: int) -> int:
        if days <= 0:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat()

        def work(conn):
            cur = conn.execute(
                """UPDATE confessions
                   SET body='', display_name=NULL, status='deleted', accepts_replies=0
                   WHERE created_at<? AND status!='deleted'""",
                (cutoff,),
            )
            conn.execute("UPDATE replies SET body='' WHERE created_at<? AND body!=''", (cutoff,))
            return int(cur.rowcount)

        return await self.call(work)

    async def purge_seen(self, days: int = 7) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat()

        def work(conn):
            conn.execute("DELETE FROM seen_messages WHERE created_at<?", (cutoff,))
            conn.execute("DELETE FROM seen_callbacks WHERE created_at<?", (cutoff,))

        await self.call(work)

    async def admin_counts(self, group_ids: list[int] | None) -> dict:
        week = iso_hours_ago(24 * 7)

        def work(conn):
            group_sql, group_params = _in("id", group_ids)
            conf_sql, conf_params = _in("group_id", group_ids)
            total_groups = conn.execute(
                f"SELECT COUNT(*) AS n FROM groups WHERE is_archived=0{group_sql}",
                group_params,
            ).fetchone()["n"]
            active_groups = conn.execute(
                f"SELECT COUNT(*) AS n FROM groups WHERE is_archived=0 AND is_active=1{group_sql}",
                group_params,
            ).fetchone()["n"]
            total_conf = conn.execute(
                f"SELECT COUNT(*) AS n FROM confessions WHERE status!='deleted'{conf_sql}",
                conf_params,
            ).fetchone()["n"]
            total_replies = conn.execute(
                f"SELECT COUNT(*) AS n FROM replies WHERE 1=1{conf_sql}",
                conf_params,
            ).fetchone()["n"]
            active_users = conn.execute(
                f"""SELECT COUNT(DISTINCT author_telegram_id) AS n FROM confessions
                    WHERE created_at>=? AND status!='deleted'{conf_sql}""",
                [week, *conf_params],
            ).fetchone()["n"]
            pending = conn.execute(
                f"SELECT COUNT(*) AS n FROM confessions WHERE status='pending'{conf_sql}",
                conf_params,
            ).fetchone()["n"]
            return {
                "groups": int(total_groups),
                "active_groups": int(active_groups),
                "confessions": int(total_conf),
                "replies": int(total_replies),
                "active_users": int(active_users),
                "pending": int(pending),
            }

        return await self.call(work)

    async def user_counts(self, telegram_id: int) -> dict:
        def work(conn):
            confessions = conn.execute(
                "SELECT COUNT(*) AS n FROM confessions WHERE author_telegram_id=? AND status!='deleted'",
                (telegram_id,),
            ).fetchone()["n"]
            replies = conn.execute(
                """SELECT COUNT(*) AS n FROM replies r
                   JOIN confessions c ON c.id=r.confession_id
                   WHERE c.author_telegram_id=? AND r.kind='group_reply'""",
                (telegram_id,),
            ).fetchone()["n"]
            return {"confessions": int(confessions), "replies": int(replies)}

        return await self.call(work)

    async def stats_rows(self, group_ids: list[int] | None, since: str) -> dict:
        def work(conn):
            conf_sql, conf_params = _in("group_id", group_ids)
            confession_times = [
                row["created_at"]
                for row in conn.execute(
                    f"""SELECT created_at FROM confessions
                        WHERE created_at>=? AND status!='deleted'{conf_sql}""",
                    [since, *conf_params],
                ).fetchall()
            ]
            reply_times = [
                row["created_at"]
                for row in conn.execute(
                    f"SELECT created_at FROM replies WHERE created_at>=?{conf_sql}",
                    [since, *conf_params],
                ).fetchall()
            ]
            rejected = conn.execute(
                f"SELECT COUNT(*) AS n FROM confessions WHERE status='rejected' AND created_at>=?{conf_sql}",
                [since, *conf_params],
            ).fetchone()["n"]
            failed = conn.execute(
                f"""SELECT COUNT(*) AS n FROM replies
                    WHERE notification_status='failed' AND created_at>=?{conf_sql}""",
                [since, *conf_params],
            ).fetchone()["n"]
            report_sql, report_params = _in("group_id", group_ids)
            resolved = conn.execute(
                f"SELECT COUNT(*) AS n FROM reports WHERE status='resolved' AND created_at>=?{report_sql}",
                [since, *report_params],
            ).fetchone()["n"]
            group_sql, group_params = _in("g.id", group_ids)
            top = conn.execute(
                f"""SELECT g.id, g.title, COUNT(c.id) AS confessions
                    FROM groups g
                    LEFT JOIN confessions c ON c.group_id=g.id AND c.status!='deleted' AND c.created_at>=?
                    WHERE g.is_archived=0{group_sql}
                    GROUP BY g.id
                    ORDER BY confessions DESC, g.title
                    LIMIT 5""",
                [since, *group_params],
            ).fetchall()
            return {
                "confession_times": confession_times,
                "reply_times": reply_times,
                "rejected": int(rejected),
                "failed_notifications": int(failed),
                "resolved_reports": int(resolved),
                "top_groups": [dict(row) for row in top],
            }

        return await self.call(work)

    async def recent_audit(self, limit: int = 30) -> list[dict]:
        def work(conn):
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)

    async def list_errors(self, limit: int = 20) -> list[dict]:
        def work(conn):
            rows = conn.execute(
                "SELECT id, source, message, created_at FROM errors_log ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)

    async def audit(self, actor_id: int | None, action: str, target_type: str | None, target_id: str | None, meta: dict | None) -> None:
        safe = {}
        for key, value in (meta or {}).items():
            if key.lower() in _AUDIT_DROP:
                continue
            safe[key] = value

        def work(conn):
            conn.execute(
                """INSERT INTO audit_log (actor_telegram_id, action, target_type, target_id, meta_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (actor_id, action, target_type, target_id, json.dumps(safe, ensure_ascii=False), utcnow()),
            )

        await self.call(work)

    async def log_error(self, source: str, message: str) -> None:
        cleaned = scrub(message)

        def work(conn):
            conn.execute(
                "INSERT INTO errors_log (source, message, created_at) VALUES (?, ?, ?)",
                (source[:80], cleaned, utcnow()),
            )

        await self.call(work)

    async def insert_upload(self, upload_id: str, telegram_id: int, kind: str, relpath: str, size: int) -> None:
        def work(conn):
            conn.execute(
                """INSERT INTO uploads (id, telegram_id, kind, relpath, size, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (upload_id, telegram_id, kind, relpath, size, utcnow()),
            )

        await self.call(work)

    async def get_upload(self, upload_id: str) -> dict | None:
        def work(conn):
            row = conn.execute("SELECT * FROM uploads WHERE id=?", (upload_id,)).fetchone()
            return dict(row) if row else None

        return await self.call(work)

    async def mark_upload_used(self, upload_id: str) -> None:
        def work(conn):
            conn.execute("UPDATE uploads SET used_at=? WHERE id=?", (utcnow(), upload_id))

        await self.call(work)

    async def stale_uploads(self, before: str) -> list[dict]:
        def work(conn):
            rows = conn.execute(
                "SELECT * FROM uploads WHERE used_at IS NULL AND created_at<?",
                (before,),
            ).fetchall()
            return [dict(row) for row in rows]

        return await self.call(work)
