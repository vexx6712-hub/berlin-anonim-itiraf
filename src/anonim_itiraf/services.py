from __future__ import annotations

import json
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone

from anonim_itiraf import content_filter
from anonim_itiraf.config import ROOT, Settings
from anonim_itiraf.db import ISTANBUL, Database, iso_hours_ago, istanbul_day_start, utcnow
from anonim_itiraf.outbound import AdminRequiredError, DeliveryError, Outbound, TelegramError
from anonim_itiraf.permissions import ASSIGNABLE_ROLES, Actor
from anonim_itiraf.runtime import ROOT as PROJECT_ROOT
from anonim_itiraf.runtime import assert_inside
from anonim_itiraf.security import (
    check_setup_code,
    clean_text,
    detect_media,
    escape_html,
    new_token,
    safe_upload_path,
    scrub,
    token_hash,
)
from anonim_itiraf.texts import (
    format_no,
    message_link,
    render_author_reply,
    render_confession,
    render_reply_notification,
    visible_length,
)

ACTIVITY_LABELS = {
    "owner.setup": "Bot sahibi belirlendi",
    "owner.bootstrap": "Bot sahibi kurulumdan alındı",
    "owner.reset": "Bot sahibi kaydı sıfırlandı",
    "confession.published": "İtiraf yayımlandı",
    "confession.pending": "İtiraf onaya düştü",
    "confession.rejected": "İtiraf reddedildi",
    "confession.deleted": "İtiraf silindi",
    "reply.notified": "Yanıt bildirimi gönderildi",
    "reply.notify_failed": "Yanıt bildirimi ulaşmadı",
    "reply.published": "Anonim cevap yayımlandı",
    "reply.pending": "Anonim cevap onaya düştü",
    "group.registered": "Grup kaydedildi",
    "group.updated": "Grup ayarı değişti",
    "group.joined": "Kullanıcı gruba bağlandı",
    "group.link": "Grup bağlantısı oluşturuldu",
    "group.archived": "Grup arşivlendi",
    "admin.added": "Yönetici eklendi",
    "admin.updated": "Yönetici güncellendi",
    "user.banned": "Kullanıcı kısıtlandı",
    "user.unbanned": "Kısıtlama kaldırıldı",
    "report.created": "Şikâyet geldi",
    "report.resolved": "Şikâyet sonuçlandı",
    "system.backup": "Yedek alındı",
    "system.restart": "Yeniden başlatma istendi",
    "settings.banned_words": "Yasaklı kelime listesi değişti",
}


class ServiceError(Exception):
    def __init__(self, message: str, code: str = "invalid"):
        super().__init__(message)
        self.message = message
        self.code = code


class Platform:
    def __init__(self, db: Database, outbound: Outbound, settings: Settings):
        self.db = db
        self.outbound = outbound
        self.settings = settings
        self.bot_id: int | None = None
        self.bot_username_value: str = ""

    async def bootstrap(self) -> None:
        await self.db.mark_stuck_uncertain()
        await self.apply_retention()
        await self.db.purge_seen()
        if self.settings.owner_telegram_id and await self.db.get_owner() is None:
            await self.db.set_owner(self.settings.owner_telegram_id)
            await self.db.audit(
                self.settings.owner_telegram_id,
                "owner.bootstrap",
                "user",
                str(self.settings.owner_telegram_id),
                {},
            )
        cutoff = iso_hours_ago(24)
        for upload in await self.db.stale_uploads(cutoff):
            try:
                path = safe_upload_path(PROJECT_ROOT, upload["relpath"])
                if path.exists():
                    path.unlink()
            except Exception as exc:
                await self.db.log_error("upload", scrub(str(exc), self.settings.secrets))
            await self.db.mark_upload_used(upload["id"])

    async def apply_retention(self, days: int | None = None) -> int:
        chosen = self.settings.retention_days if days is None else days
        return await self.db.apply_retention(chosen)

    async def setup_owner(self, telegram_id: int, code: str, username: str | None, first_name: str | None) -> None:
        await self.db.upsert_user(telegram_id, username, first_name, None)
        since = (datetime.now(timezone.utc) - timedelta(minutes=15)).replace(microsecond=0).isoformat()
        if await self.db.count_failed_setups(telegram_id, since) >= 5:
            raise ServiceError("Çok fazla hatalı deneme. 15 dakika sonra tekrar dene.", "rate")
        if await self.db.get_owner() is not None:
            raise ServiceError(
                "Bot sahibinin kimliği zaten tanımlı. Bu komut kimliği değiştirmez.",
                "forbidden",
            )
        if not self.settings.setup_code:
            raise ServiceError("SETUP_CODE tanımlı değil. Kurulum tamamlanamaz.")
        if not check_setup_code(code, self.settings.setup_code):
            await self.db.record_setup_attempt(telegram_id, False)
            raise ServiceError("Kurulum kodu hatalı.")
        await self.db.set_owner(telegram_id)
        await self.db.record_setup_attempt(telegram_id, True)
        await self.db.audit(telegram_id, "owner.setup", "user", str(telegram_id), {})

    async def load_actor(self, telegram_id: int) -> Actor:
        owner = await self.db.get_owner()
        if owner is not None and telegram_id == owner:
            return Actor(telegram_id, "owner", set(), True)
        admin = await self.db.get_admin(telegram_id)
        if not admin or not admin["is_active"]:
            return Actor(telegram_id, "user", set(), False)
        scopes = set(await self.db.scopes_for(int(admin["id"])))
        return Actor(telegram_id, admin["role"], scopes, False)

    async def require(self, actor: Actor, permission: str, group_id: int | None = None) -> None:
        if await self.db.get_owner() is None:
            raise ServiceError(
                "Bot sahibi henüz belirlenmedi. Telegram'da bota özelden /setup yaz.",
                "setup_required",
            )
        if group_id is not None and not actor.all_groups and group_id not in actor.group_ids:
            raise ServiceError("Kayıt bulunamadı.", "not_found")
        if not actor.allows(permission, group_id):
            raise ServiceError("Bu işlem için yetkin yok.", "forbidden")

    def _ids(self, actor: Actor) -> list[int] | None:
        if actor.all_groups:
            return None
        return list(actor.group_ids)

    async def register_group_from_telegram(
        self,
        chat_id: int,
        title: str,
        username: str | None,
        can_post: bool,
        added_by: int | None,
        is_admin: bool | None = None,
    ) -> dict:
        trusted = await self._trusted_adder(added_by)
        existing = await self.db.get_group_by_chat(chat_id)
        if existing:
            fields: dict = {
                "title": title or existing["title"],
                "username": username,
                "bot_can_post": 1 if can_post else 0,
            }
            if is_admin is not None:
                fields["bot_is_admin"] = 1 if is_admin else 0
            if trusted is not None and can_post:
                fields.update({"is_active": 1, "is_archived": 0})
            await self.db.update_group_fields(existing["id"], fields)
            group_id = int(existing["id"])
            created = False
            active = bool(fields.get("is_active", existing["is_active"]))
        else:
            active = trusted is not None and can_post
            group_id = await self.db.insert_group(
                chat_id, title or "Adsız grup", username, 1 if active else 0, 1 if can_post else 0
            )
            if is_admin is not None:
                await self.db.update_group_fields(group_id, {"bot_is_admin": 1 if is_admin else 0})
            created = True
            await self.db.audit(added_by, "group.registered", "group", str(group_id), {"group_id": group_id})
        if trusted is not None and not trusted.all_groups:
            await self.db.add_admin_scope(trusted.telegram_id, group_id)
        if added_by is not None:
            await self.db.add_member(group_id, added_by)
        return {
            "id": group_id,
            "created": created,
            "is_active": active,
            "needs_approval": trusted is None and not active,
        }

    async def is_owner(self, telegram_id: int) -> bool:
        owner = await self.db.get_owner()
        return owner is not None and owner == telegram_id

    async def _trusted_adder(self, telegram_id: int | None) -> Actor | None:
        if telegram_id is None or await self.db.get_owner() is None:
            return None
        actor = await self.load_actor(telegram_id)
        if actor.all_groups or actor.role == "group_admin":
            return actor
        return None

    async def approve_group(self, actor: Actor, group_id: int) -> dict:
        await self.require(actor, "groups.write", group_id)
        group = await self.db.get_group(group_id)
        if group is None:
            raise ServiceError("Grup bulunamadı.", "not_found")
        if not group["bot_can_post"]:
            raise ServiceError("Botun bu grupta mesaj izni yok. Önce izni ver.")
        await self.db.update_group_fields(group_id, {"is_active": 1, "is_archived": 0})
        await self.db.audit(actor.telegram_id, "group.approved", "group", str(group_id), {"group_id": group_id})
        return {"id": group_id, "title": group["title"], "telegram_chat_id": int(group["telegram_chat_id"])}

    async def entry_link(self, group_id: int) -> str:
        username = await self.ensure_bot_username()
        if not username:
            return ""
        key = f"entry_token:{group_id}"
        token = await self.db.get_setting(key)
        if token:
            link = await self.db.get_link_by_hash(token_hash(token))
            if link is None or link["revoked_at"]:
                token = None
        if not token:
            token = new_token(12)
            owner = await self.db.get_owner()
            await self.db.create_link(group_id, token_hash(token), owner or 0, None)
            await self.db.set_setting(key, token)
        return f"https://t.me/{username}?start=g_{token}"

    async def auto_join(self, chat_id: int, telegram_id: int) -> bool:
        group = await self.db.get_group_by_chat(chat_id)
        if group is None or group["is_archived"]:
            return False
        if await self.db.is_member(int(group["id"]), telegram_id):
            return False
        await self.db.add_member(int(group["id"]), telegram_id)
        return True

    async def discover_groups(self, telegram_id: int) -> None:
        mine = {int(group["id"]) for group in await self.db.groups_for_member(telegram_id)}
        for group in await self.db.list_groups(None):
            if not group["is_active"] or int(group["id"]) in mine:
                continue
            try:
                status = await self.outbound.get_chat_member(int(group["telegram_chat_id"]), telegram_id)
            except AdminRequiredError:
                await self.db.update_group_fields(int(group["id"]), {"bot_is_admin": 0})
                continue
            except TelegramError:
                continue
            if status not in {"left", "kicked"}:
                await self.db.add_member(int(group["id"]), telegram_id)

    async def find_group(self, query: str) -> tuple[dict | None, str]:
        wanted = group_key(query)
        if len(wanted) < 2:
            return None, "missing"
        groups = [g for g in await self.db.list_groups(None) if g["is_active"] and not g["is_archived"]]
        for group in groups:
            if group["username"] and group_key(group["username"]) == wanted:
                return group, ""
        exact = [g for g in groups if group_key(g["title"]) == wanted]
        if len(exact) == 1:
            return exact[0], ""
        if len(exact) > 1:
            return None, "many"
        partial = [g for g in groups if len(wanted) >= 3 and wanted in group_key(g["title"])]
        if len(partial) == 1:
            return partial[0], ""
        return None, "many" if partial else "missing"

    async def can_post_to(self, telegram_id: int, group: dict) -> str:
        group_id = int(group["id"])
        if await self.is_owner(telegram_id) or await self.db.is_member(group_id, telegram_id):
            return ""
        try:
            status = await self.outbound.get_chat_member(int(group["telegram_chat_id"]), telegram_id)
        except AdminRequiredError:
            await self.db.update_group_fields(group_id, {"bot_is_admin": 0})
            return "hidden"
        except TelegramError:
            return "unreachable"
        if status in {"left", "kicked"}:
            return "not_member"
        await self.db.add_member(group_id, telegram_id)
        return ""

    async def command_audience(self) -> tuple[int | None, list[int]]:
        owner = await self.db.get_owner()
        admins = [
            int(admin["telegram_id"])
            for admin in await self.db.list_admins()
            if admin["is_active"] and int(admin["telegram_id"]) != owner
        ]
        return owner, admins

    async def mark_bot_left(self, chat_id: int) -> None:
        existing = await self.db.get_group_by_chat(chat_id)
        if existing:
            await self.db.update_group_fields(existing["id"], {"is_active": 0, "bot_can_post": 0})

    async def update_group(self, actor: Actor, group_id: int, fields: dict) -> dict:
        await self.require(actor, "settings.write", group_id)
        group = await self.db.get_group(group_id)
        if group is None or group["is_archived"]:
            raise ServiceError("Grup bulunamadı.", "not_found")
        clean: dict = {}
        if fields.get("publish_mode") is not None:
            if fields["publish_mode"] not in {"auto", "approval"}:
                raise ServiceError("Yayın modu geçersiz.")
            clean["publish_mode"] = fields["publish_mode"]
        for flag in ("allow_anonymous", "allow_named", "allow_photo", "allow_voice", "allow_video", "is_active"):
            if fields.get(flag) is not None:
                clean[flag] = 1 if fields[flag] else 0
        for name, low, high in (
            ("review_batch", 1, 50),
            ("daily_limit", 1, 100),
            ("hourly_limit", 1, 50),
            ("reply_hourly_limit", 1, 50),
            ("max_text_length", 50, 4000),
        ):
            if fields.get(name) is not None:
                value = int(fields[name])
                if not low <= value <= high:
                    raise ServiceError("Limit aralığı geçersiz.")
                clean[name] = value
        if fields.get("title"):
            title = clean_text(str(fields["title"]))
            if not title or len(title) > 120:
                raise ServiceError("Grup adı geçersiz.")
            clean["title"] = title
        allow_anonymous = clean.get("allow_anonymous", group["allow_anonymous"])
        allow_named = clean.get("allow_named", group["allow_named"])
        if not allow_anonymous and not allow_named:
            raise ServiceError("Anonim ve isimli paylaşımın ikisi birden kapatılamaz.")
        await self.db.update_group_fields(group_id, clean)
        await self.db.audit(actor.telegram_id, "group.updated", "group", str(group_id), {"group_id": group_id})
        rows = await self.db.list_groups([group_id])
        updated = rows[0] if rows else await self.db.get_group(group_id)
        return group_view(updated)

    async def archive_group(self, actor: Actor, group_id: int) -> None:
        await self.require(actor, "groups.write", group_id)
        group = await self.db.get_group(group_id)
        if group is None:
            raise ServiceError("Grup bulunamadı.", "not_found")
        await self.db.update_group_fields(group_id, {"is_archived": 1, "is_active": 0})
        await self.db.revoke_group_links(group_id)
        await self.db.audit(actor.telegram_id, "group.archived", "group", str(group_id), {"group_id": group_id})

    async def create_group_link(self, actor: Actor, group_id: int) -> dict:
        await self.require(actor, "links.manage", group_id)
        group = await self.db.get_group(group_id)
        if group is None or group["is_archived"]:
            raise ServiceError("Grup bulunamadı.", "not_found")
        token = new_token(12)
        expires = (datetime.now(timezone.utc) + timedelta(days=7)).replace(microsecond=0).isoformat()
        await self.db.create_link(group_id, token_hash(token), actor.telegram_id, expires)
        username = await self.ensure_bot_username()
        payload = f"g_{token}"
        url = f"https://t.me/{username}?start={payload}" if username else ""
        await self.db.audit(actor.telegram_id, "group.link", "group", str(group_id), {"group_id": group_id})
        return {"url": url, "start_payload": payload, "expires_at": expires, "username_ready": bool(username)}

    async def revoke_links(self, actor: Actor, group_id: int) -> None:
        await self.require(actor, "links.manage", group_id)
        await self.db.revoke_group_links(group_id)
        await self.db.audit(actor.telegram_id, "group.link", "group", str(group_id), {"group_id": group_id, "revoked": True})

    async def ensure_bot_username(self) -> str:
        if self.bot_username_value:
            return self.bot_username_value
        stored = await self.db.get_setting("bot_username")
        if stored:
            self.bot_username_value = stored
            return stored
        try:
            me = await self.outbound.get_me()
        except TelegramError:
            return ""
        self.bot_id = int(me["id"])
        self.bot_username_value = me.get("username") or ""
        if self.bot_username_value:
            await self.db.set_setting("bot_username", self.bot_username_value)
            await self.db.set_setting("bot_id", str(self.bot_id))
        return self.bot_username_value

    async def redeem_link(self, telegram_id: int, token: str, username: str | None, first_name: str | None) -> dict:
        await self.db.upsert_user(telegram_id, username, first_name, None)
        link = await self.db.get_link_by_hash(token_hash(token))
        if link is None or link["revoked_at"]:
            raise ServiceError("Grup bağlantısı geçersiz veya iptal edilmiş.")
        if link["expires_at"] and link["expires_at"] < utcnow():
            raise ServiceError("Grup bağlantısının süresi dolmuş.")
        group = await self.db.get_group(int(link["group_id"]))
        if group is None or group["is_archived"]:
            raise ServiceError("Grup bağlantısı geçersiz veya iptal edilmiş.")
        if await self.db.is_member(int(group["id"]), telegram_id):
            return {"id": int(group["id"]), "title": group["title"]}
        try:
            status = await self.outbound.get_chat_member(int(group["telegram_chat_id"]), telegram_id)
        except AdminRequiredError:
            await self.db.update_group_fields(int(group["id"]), {"bot_is_admin": 0})
            raise ServiceError(
                "Bu grubun üye listesi gizli ve bot orada yönetici değil, bu yüzden Telegram üyeliğini "
                "doğrulamama izin vermiyor. Grupta /itiraf yazıp düğmeye tekrar bas veya grup sahibi "
                "botu yönetici yapsın."
            ) from None
        except TelegramError:
            raise ServiceError("Telegram'a şu an ulaşılamadı. Birazdan tekrar dene.") from None
        if status in {"left", "kicked"}:
            raise ServiceError("Bu bağlantı yalnızca grubun üyeleri içindir.")
        await self.db.add_member(int(group["id"]), telegram_id)
        await self.db.audit(telegram_id, "group.joined", "group", str(group["id"]), {"group_id": int(group["id"])})
        return {"id": int(group["id"]), "title": group["title"]}

    def _validated_body(self, body: str, max_len: int, username: str | None, author_id: int) -> str:
        text = clean_text(body)
        if not text:
            raise ServiceError("İtiraf metni boş olamaz.")
        if len(text) > max_len:
            raise ServiceError(f"Metin en fazla {max_len} karakter olabilir.")
        if username:
            handle = username.lower()
            lowered = text.lower()
            if f"@{handle}" in lowered or f"t.me/{handle}" in lowered or f"telegram.me/{handle}" in lowered:
                raise ServiceError("Metin kendi kullanıcı adını içeriyor. Bunu çıkar.")
        compact = text.replace(" ", "").lower()
        if f"tg://user?id={author_id}" in compact:
            raise ServiceError("Metin Telegram hesap bağlantısı içeriyor. Bunu çıkar.")
        return text

    async def banned_words(self) -> list[str]:
        stored = await self.db.get_setting("banned_words")
        return json.loads(stored) if stored else []

    async def screen_content(self, *texts: str | None) -> str:
        verdict = content_filter.screen(*texts, banned=await self.banned_words())
        if verdict == content_filter.BLOCK:
            raise ServiceError(BLOCKED_TEXT, "blocked")
        return verdict

    async def set_banned_word(self, actor: Actor, word: str, add: bool) -> list[str]:
        if not actor.all_groups:
            raise ServiceError("Yasaklı kelimeleri yalnızca bot sahibi değiştirebilir.", "forbidden")
        cleaned = clean_text(word).lower()
        if len(cleaned) < 2 or len(cleaned) > 40:
            raise ServiceError("Kelime 2 ile 40 karakter arasında olmalı.")
        words = await self.banned_words()
        if add and cleaned not in words:
            words.append(cleaned)
        elif not add:
            if cleaned not in words:
                raise ServiceError("Bu kelime listede yok.", "not_found")
            words.remove(cleaned)
        await self.db.set_setting("banned_words", json.dumps(sorted(words), ensure_ascii=False))
        await self.db.audit(actor.telegram_id, "settings.banned_words", "setting", "banned_words", {"count": len(words)})
        return sorted(words)

    async def is_group_admin(self, telegram_id: int, group_id: int) -> bool:
        actor = await self.load_actor(telegram_id)
        return actor.all_groups or actor.allows("confessions.moderate", group_id)

    def _validated_name(self, name: str | None) -> str:
        cleaned = clean_text(name or "")
        if len(cleaned) < 2 or len(cleaned) > 32:
            raise ServiceError("Görünen ad 2 ile 32 karakter arasında olmalı.")
        lowered = cleaned.lower()
        if any(piece in lowered for piece in ("t.me/", "tg://", "http://", "https://")) or "@" in cleaned or "\n" in cleaned:
            raise ServiceError("Görünen ad bağlantı veya kullanıcı adı içeremez.")
        if "<" in cleaned or ">" in cleaned:
            raise ServiceError("Görünen ad bu karakterleri içeremez.")
        return cleaned

    async def submit_confession(
        self,
        *,
        author_id: int,
        group_id: int,
        body: str,
        identity_mode: str,
        display_name: str | None = None,
        username: str | None = None,
        media_kind: str | None = None,
        media_file_id: str | None = None,
        upload_id: str | None = None,
        client_key: str | None = None,
    ) -> dict:
        await self.db.upsert_user(author_id, username, None, None)
        if identity_mode not in {"anonymous", "named"}:
            raise ServiceError("Kimlik seçimi geçersiz.")
        group = await self.db.get_group(group_id)
        unlimited = await self.is_group_admin(author_id, group_id)
        is_member = bool(group) and (unlimited or await self.db.is_member(group_id, author_id))
        if not group or group["is_archived"] or not is_member:
            raise ServiceError("Bu gruba bağlı değilsin. Grup bağlantısını bota gönder.", "forbidden")
        if not group["is_active"] or not group["bot_can_post"]:
            raise ServiceError("Bu grup şu anda yayına kapalı veya botun mesaj izni yok.")
        if identity_mode == "anonymous" and not group["allow_anonymous"]:
            raise ServiceError("Bu grupta anonim paylaşım kapalı.")
        if identity_mode == "named" and not group["allow_named"]:
            raise ServiceError("Bu grupta isimli paylaşım kapalı.")
        shown = self._validated_name(display_name) if identity_mode == "named" else None
        text = self._validated_body(body, int(group["max_text_length"]), username, author_id)
        if media_kind:
            if media_kind not in {"photo", "voice", "video"}:
                raise ServiceError("Medya türü geçersiz.")
            if not group[f"allow_{media_kind}"]:
                raise ServiceError("Bu grupta bu medya türü kapalı.")
            if visible_length(render_confession(1, text, identity_mode, shown)) > 1024:
                raise ServiceError("Medya ekliyken metin daha kısa olmalı.")
        upload = None
        if upload_id:
            upload = await self.db.get_upload(upload_id)
            if upload is None or int(upload["telegram_id"]) != author_id or upload["used_at"]:
                raise ServiceError("Yüklenen dosya kullanılamaz.")
            media_kind = upload["kind"]
            if not group[f"allow_{media_kind}"]:
                raise ServiceError("Bu grupta bu medya türü kapalı.")
        verdict = await self.screen_content(text, shown)
        publish_mode = group["publish_mode"]
        if media_kind or verdict == content_filter.REVIEW:
            publish_mode = "approval"
        result = await self.db.insert_confession_if_allowed(
            {
                "author_id": author_id,
                "group_id": group_id,
                "body": text,
                "identity_mode": identity_mode,
                "display_name": shown,
                "publish_mode": publish_mode,
                "daily_limit": int(group["daily_limit"]),
                "hourly_limit": int(group["hourly_limit"]),
                "user_hourly_limit": int(self.settings.user_hourly_limit),
                "media_kind": media_kind,
                "media_file_id": media_file_id,
                "upload_id": upload_id,
                "client_key": client_key,
                "unlimited": unlimited,
                "now": utcnow(),
                "day_start": istanbul_day_start(),
                "hour_start": iso_hours_ago(1),
            }
        )
        if not result["ok"]:
            if result["error"] == "restricted":
                raise ServiceError("Hesabın geçici olarak kısıtlı.", "forbidden")
            raise ServiceError("Bu gruptaki paylaşım sınırına ulaştın. Daha sonra tekrar dene.", "rate")
        row = result["row"]
        if result.get("duplicate"):
            return {"duplicate": True, "confession": confession_view(row, include_author=False)}
        action = "confession.pending" if row["status"] == "pending" else "confession.published"
        if row["status"] == "queued":
            published = await self.publish_confession(int(row["id"]))
            row = await self.db.get_confession(int(row["id"]))
            if row["status"] == "published":
                try:
                    await self.notify_published(row, group, skip=author_id)
                except Exception:
                    await self.db.log_error("review", "Yayın bildirimi gönderilemedi.")
            return {
                "duplicate": False,
                "confession": confession_view(row, include_author=False),
                "publish": published,
            }
        await self.db.audit(
            author_id,
            action,
            "confession",
            str(row["id"]),
            {"group_id": group_id, "number": row["public_number"]},
        )
        if row["status"] == "pending":
            try:
                await self.notify_reviewers(group_id)
            except Exception:
                await self.db.log_error("review", "Onay bildirimi gönderilemedi.")
        return {
            "duplicate": False,
            "confession": confession_view(row, include_author=False),
            "publish": {"status": "pending"},
        }

    async def publish_confession(self, confession_id: int) -> dict:
        confession = await self.db.get_confession(confession_id)
        if confession is None:
            raise ServiceError("İtiraf bulunamadı.", "not_found")
        if confession["status"] == "published" and confession["telegram_message_id"]:
            return {"duplicate": True, "message_id": confession["telegram_message_id"], "status": "published"}
        if confession["status"] != "queued":
            return {"duplicate": True, "status": confession["status"]}
        if not await self.db.claim_publish(confession_id):
            fresh = await self.db.get_confession(confession_id)
            return {"duplicate": True, "status": None if fresh is None else fresh["status"]}
        group = await self.db.get_group(int(confession["group_id"]))
        if group is None or not group["is_active"] or not group["bot_can_post"]:
            await self.db.set_status_if(confession_id, "publishing", "queued")
            raise ServiceError("Grup yayına uygun değil. İtiraf kuyrukta bırakıldı.")
        text = render_confession(
            int(confession["public_number"]),
            confession["body"],
            confession["identity_mode"],
            confession["display_name"],
        )
        try:
            if confession["media_kind"] and (confession["media_file_id"] or confession["upload_id"]):
                path = None
                if confession["upload_id"]:
                    upload = await self.db.get_upload(confession["upload_id"])
                    if upload is None:
                        raise ServiceError("Medya dosyası bulunamadı.")
                    path = safe_upload_path(PROJECT_ROOT, upload["relpath"])
                message_id = await self.outbound.send_media(
                    int(group["telegram_chat_id"]),
                    confession["media_kind"],
                    caption=text,
                    file_id=confession["media_file_id"],
                    path=path,
                )
            else:
                try:
                    link = await self.entry_link(int(group["id"]))
                except TelegramError:
                    link = ""
                buttons = [[{"text": "✍️ Sen de itiraf et", "url": link}]] if link else None
                message_id = await self.outbound.send_message(int(group["telegram_chat_id"]), text, buttons=buttons)
        except (DeliveryError, TelegramError, ServiceError) as exc:
            await self.db.set_status_if(confession_id, "publishing", "uncertain")
            await self.db.log_error("publish", scrub(str(exc), self.settings.secrets))
            raise ServiceError(
                "İtiraf Telegram'a iletilemedi. Çift yayın olmaması için otomatik tekrar yapılmadı.",
                "conflict",
            ) from None
        await self.db.mark_published(confession_id, message_id)
        await self.pin_in_group(int(group["telegram_chat_id"]), message_id)
        if confession["upload_id"]:
            await self.db.mark_upload_used(confession["upload_id"])
            try:
                upload = await self.db.get_upload(confession["upload_id"])
                if upload:
                    path = safe_upload_path(PROJECT_ROOT, upload["relpath"])
                    if path.exists():
                        path.unlink()
            except Exception:
                await self.db.log_error("upload", "Yayımlanan dosya silinemedi.")
        await self.db.audit(
            int(confession["author_telegram_id"]),
            "confession.published",
            "confession",
            str(confession_id),
            {"group_id": int(group["id"]), "number": int(confession["public_number"])},
        )
        return {"ok": True, "status": "published", "message_id": message_id, "duplicate": False}

    async def pin_in_group(self, chat_id: int, message_id: int) -> bool:
        try:
            await self.outbound.pin_message(chat_id, message_id)
        except TelegramError:
            return False
        return True

    async def retry_publish(self, actor: Actor, confession_id: int) -> dict:
        confession = await self._moderated_confession(actor, confession_id)
        if confession["status"] != "uncertain" or confession["telegram_message_id"]:
            raise ServiceError("Bu kayıt yeniden gönderilemez.")
        await self.db.set_status_if(confession_id, "uncertain", "queued")
        result = await self.publish_confession(confession_id)
        result["warning"] = "İlk deneme grupta kaldıysa aynı itiraf iki kez görünebilir."
        return result

    async def _actor_label(self, actor: Actor) -> str:
        if actor.role == "owner":
            return "bot sahibi"
        user = await self.db.get_user(actor.telegram_id)
        if user and user.get("username"):
            return escape_html(f"@{user['username']}")
        if user and user.get("first_name"):
            return escape_html(str(user["first_name"]))
        return str(actor.telegram_id)

    async def reviewers(self, group_id: int) -> list[int]:
        owner = await self.db.get_owner()
        people = [owner] if owner else []
        for admin in await self.db.group_admins(group_id):
            if admin["is_active"] and admin["role"] in REVIEW_ROLES and int(admin["telegram_id"]) not in people:
                people.append(int(admin["telegram_id"]))
        return people

    async def notify_reviewers(self, group_id: int, force: bool = False) -> dict:
        group = await self.db.get_group(group_id)
        if group is None:
            return {"sent": 0, "waiting": 0}
        pending = await self.db.unnotified_pending(group_id)
        batch = int(group["review_batch"] or 1)
        if not pending or (not force and len(pending) < batch):
            return {"sent": 0, "waiting": len(pending), "batch": batch}
        people = await self.reviewers(group_id)
        sent = 0
        for confession in pending:
            if not await self.db.claim_review_notice(int(confession["id"])):
                continue
            text = review_text(confession, group["title"])
            buttons = [[
                {"text": "✅ Paylaş", "callback_data": f"ok:{confession['id']}"},
                {"text": "❌ Paylaşma", "callback_data": f"px:{confession['id']}"},
            ]]
            for person in people:
                try:
                    message_id = await self._send_to_reviewer(person, confession, text, buttons)
                except (TelegramError, ServiceError):
                    continue
                await self.db.add_review_message(int(confession["id"]), person, message_id)
                sent += 1
        return {"sent": sent, "waiting": 0, "batch": batch, "reviewers": len(people)}

    async def notify_published(self, confession: dict, group: dict, skip: int | None = None) -> int:
        text = review_text(confession, group["title"], heading="Yayımlandı")
        buttons = [[{"text": "🗑 Sil", "callback_data": f"del:{confession['id']}"}]]
        sent = 0
        for person in await self.reviewers(int(group["id"])):
            if person == skip:
                continue
            try:
                await self._send_to_reviewer(person, confession, text, buttons)
            except (TelegramError, ServiceError):
                continue
            sent += 1
        return sent

    async def _send_to_reviewer(self, person: int, confession: dict, text: str, buttons: list[list[dict]]) -> int:
        kind = confession.get("media_kind")
        if not kind or not (confession.get("media_file_id") or confession.get("upload_id")):
            return await self.outbound.send_message(person, text, buttons=buttons)
        path = None
        if confession.get("upload_id"):
            upload = await self.db.get_upload(confession["upload_id"])
            if upload is None:
                return await self.outbound.send_message(person, text, buttons=buttons)
            path = safe_upload_path(PROJECT_ROOT, upload["relpath"])
        return await self.outbound.send_media(
            person,
            kind,
            caption=text[:1024],
            file_id=confession.get("media_file_id"),
            path=path,
            buttons=buttons,
        )

    async def notify_pending_now(self, actor: Actor) -> dict:
        await self.require(actor, "confessions.moderate")
        total = 0
        for group in await self.db.list_groups(self._ids(actor)):
            result = await self.notify_reviewers(int(group["id"]), force=True)
            total += result["sent"]
        return {"sent": total}

    async def _close_review(self, confession: dict, verdict: str) -> None:
        group = await self.db.get_group(int(confession["group_id"]))
        text = review_text(confession, group["title"] if group else "Grup") + f"\n\n<b>{verdict}</b>"
        for item in await self.db.take_review_messages(int(confession["id"])):
            try:
                await self.outbound.edit_message(int(item["chat_id"]), int(item["message_id"]), text)
            except TelegramError:
                continue

    async def list_approvers(self, actor: Actor, group_id: int) -> list[dict]:
        await self.require(actor, "admins.manage", group_id)
        return [
            {
                "telegram_id": int(row["telegram_id"]),
                "role": row["role"],
                "is_active": bool(row["is_active"]),
                "username": row.get("username"),
                "first_name": row.get("first_name"),
            }
            for row in await self.db.group_admins(group_id)
            if row["role"] in REVIEW_ROLES
        ]

    async def add_approver(self, actor: Actor, group_id: int, telegram_id: int) -> dict:
        await self.require(actor, "admins.manage", group_id)
        if await self.db.get_group(group_id) is None:
            raise ServiceError("Grup bulunamadı.", "not_found")
        if telegram_id <= 0:
            raise ServiceError("Telegram ID geçersiz.")
        if telegram_id == await self.db.get_owner():
            raise ServiceError("Bot sahibi zaten tüm itirafları onaylayabilir.")
        existing = await self.db.get_admin(telegram_id)
        if existing is None:
            await self.db.add_admin(telegram_id, "content_moderator", actor.telegram_id, [group_id])
        else:
            if existing["role"] not in REVIEW_ROLES:
                await self.db.update_admin(telegram_id, "content_moderator", None, None)
            if not existing["is_active"]:
                await self.db.update_admin(telegram_id, None, 1, None)
            await self.db.add_admin_scope(telegram_id, group_id)
        await self.db.audit(actor.telegram_id, "admin.added", "admin", str(telegram_id), {"group_id": group_id, "role": "content_moderator"})
        return {"telegram_id": telegram_id}

    async def remove_approver(self, actor: Actor, group_id: int, telegram_id: int) -> None:
        await self.require(actor, "admins.manage", group_id)
        left = await self.db.remove_admin_scope(telegram_id, group_id)
        if left < 0:
            raise ServiceError("Onaylayıcı bulunamadı.", "not_found")
        if left == 0:
            await self.db.update_admin(telegram_id, None, 0, None)
        await self.db.audit(actor.telegram_id, "admin.updated", "admin", str(telegram_id), {"group_id": group_id, "removed": True})

    async def approve_confession(self, actor: Actor, confession_id: int) -> dict:
        confession = await self._moderated_confession(actor, confession_id)
        if confession["status"] != "pending":
            raise ServiceError("Bu itiraf onay kuyruğunda değil.")
        if not await self.db.set_status_if(confession_id, "pending", "queued"):
            raise ServiceError("İtiraf başka bir işlem tarafından alındı.", "conflict")
        result = await self.publish_confession(confession_id)
        await self._close_review(confession, f"✅ Paylaşıldı · {await self._actor_label(actor)}")
        notified = await self._notify(
            int(confession["author_telegram_id"]),
            f"İtirafın onaylandı ve grupta yayımlandı. {format_no(int(confession['public_number']))}",
        )
        await self.db.audit(
            actor.telegram_id,
            "confession.published",
            "confession",
            str(confession_id),
            {"group_id": int(confession["group_id"]), "number": int(confession["public_number"])},
        )
        return {"publish": result, "author_notified": notified}

    async def reject_confession(self, actor: Actor, confession_id: int, reason: str) -> dict:
        confession = await self._moderated_confession(actor, confession_id)
        if confession["status"] != "pending":
            raise ServiceError("Bu itiraf onay kuyruğunda değil.")
        cleaned = clean_text(reason)
        if len(cleaned) < 2 or len(cleaned) > 200:
            raise ServiceError("Red gerekçesi 2 ile 200 karakter arasında olmalı.")
        if not await self.db.set_status_if(confession_id, "pending", "rejected", cleaned):
            raise ServiceError("İtiraf başka bir işlem tarafından alındı.", "conflict")
        await self._close_review(confession, f"❌ Paylaşılmadı · {await self._actor_label(actor)}")
        notified = await self._notify(
            int(confession["author_telegram_id"]),
            f"İtirafın yayımlanmadı. Gerekçe: {escape_html(cleaned)}",
        )
        await self.db.audit(
            actor.telegram_id,
            "confession.rejected",
            "confession",
            str(confession_id),
            {"group_id": int(confession["group_id"])},
        )
        return {"ok": True, "author_notified": notified}

    async def delete_confession(self, actor: Actor, confession_id: int) -> dict:
        confession = await self._moderated_confession(actor, confession_id)
        group = await self.db.get_group(int(confession["group_id"]))
        cleared = await self.db.clear_confession(confession_id)
        telegram_deleted = True
        if group and confession["telegram_message_id"]:
            try:
                await self.outbound.delete_message(int(group["telegram_chat_id"]), int(confession["telegram_message_id"]))
            except (DeliveryError, TelegramError):
                telegram_deleted = False
        if cleared:
            for reply in cleared["replies"]:
                if group and reply["telegram_message_id"]:
                    try:
                        await self.outbound.delete_message(int(group["telegram_chat_id"]), int(reply["telegram_message_id"]))
                    except (DeliveryError, TelegramError):
                        telegram_deleted = False
        await self.db.audit(
            actor.telegram_id,
            "confession.deleted",
            "confession",
            str(confession_id),
            {"group_id": int(confession["group_id"])},
        )
        return {"ok": True, "telegram_deleted": telegram_deleted}

    async def _moderated_confession(self, actor: Actor, confession_id: int) -> dict:
        confession = await self.db.get_confession(confession_id)
        if confession is None:
            raise ServiceError("Kayıt bulunamadı.", "not_found")
        await self.require(actor, "confessions.moderate", int(confession["group_id"]))
        return confession

    async def ingest_group_reply(
        self,
        *,
        chat_id: int,
        message_id: int,
        reply_to_message_id: int,
        author_id: int,
        body: str,
    ) -> dict:
        text = clean_text(body)
        if not text:
            return {"ignored": True, "reason": "empty"}
        if len(text) > 1000:
            text = text[:1000]
        stored = await self.db.store_group_reply(
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_to_message_id": reply_to_message_id,
                "author_id": author_id,
                "body": text,
                "now": utcnow(),
            }
        )
        if stored.get("duplicate") or stored.get("ignored"):
            return stored
        if not stored["notify"]:
            await self.db.set_reply_notification(stored["reply_id"], "skipped", stored.get("skip_reason"))
            return {**stored, "notified": False}
        link = message_link(
            int(stored["group_chat_id"]),
            int(stored["confession_message_id"]),
            stored.get("group_username"),
        )
        buttons = [
            [
                {"text": "Yanıt ver", "callback_data": f"a:{stored['confession_id']}"},
                {"text": "Grubu gör", "url": link},
            ],
            [
                {"text": "Bildir", "callback_data": f"r:{stored['confession_id']}"},
                {"text": "Bildirimleri kapat", "callback_data": f"n:{stored['confession_id']}"},
            ],
        ]
        note = render_reply_notification(int(stored["number"]), stored["body"], stored["group_title"])
        try:
            await self.outbound.send_message(int(stored["author_id"]), note, buttons=buttons)
        except (DeliveryError, TelegramError) as exc:
            await self.db.set_reply_notification(stored["reply_id"], "failed", type(exc).__name__)
            await self.db.audit(
                None,
                "reply.notify_failed",
                "reply",
                str(stored["reply_id"]),
                {"group_id": await self._group_id_by_confession(stored["confession_id"])},
            )
            return {**stored, "notified": False}
        await self.db.set_reply_notification(stored["reply_id"], "sent", None)
        await self.db.audit(
            None,
            "reply.notified",
            "reply",
            str(stored["reply_id"]),
            {"group_id": await self._group_id_by_confession(stored["confession_id"])},
        )
        return {**stored, "notified": True}

    async def _group_id_by_confession(self, confession_id: int) -> int | None:
        confession = await self.db.get_confession(confession_id)
        if confession is None:
            return None
        return int(confession["group_id"])

    async def open_reply_session(self, telegram_id: int, confession_id: int) -> dict:
        confession = await self.db.get_confession(confession_id)
        if confession is None or int(confession["author_telegram_id"]) != telegram_id:
            raise ServiceError("Bu itiraf sana ait değil.", "not_found")
        if confession["status"] != "published" or not confession["accepts_replies"]:
            raise ServiceError("Bu itirafa artık cevap verilemez.")
        expires = (datetime.now(timezone.utc) + timedelta(minutes=15)).replace(microsecond=0).isoformat()
        session_id = await self.db.open_session(token_hash(new_token()), confession_id, telegram_id, expires)
        return {
            "session_id": session_id,
            "confession_id": confession_id,
            "number": int(confession["public_number"]),
            "expires_at": expires,
        }

    async def submit_author_reply(
        self,
        *,
        author_id: int,
        body: str,
        username: str | None = None,
        confession_id: int | None = None,
        session_id: int | None = None,
        client_key: str | None = None,
    ) -> dict:
        text = self._validated_body(body, 1000, username, author_id)
        await self.screen_content(text)
        prepared = await self.db.prepare_author_reply(
            {
                "author_id": author_id,
                "body": text,
                "confession_id": confession_id,
                "session_id": session_id,
                "client_key": client_key,
                "unlimited": await self.is_owner(author_id),
                "now": utcnow(),
                "hour_start": iso_hours_ago(1),
            }
        )
        if not prepared["ok"]:
            messages = {
                "session": "Cevap oturumu kapalı veya süresi dolmuş. Bildirimdeki Yanıt ver düğmesine yeniden bas.",
                "not_owner": "Bu itiraf sana ait değil.",
                "closed": "Bu itirafa artık cevap verilemez.",
                "group": "Grup yayına kapalı veya botun mesaj izni yok.",
                "restricted": "Hesabın geçici olarak kısıtlı.",
                "limit": "Cevap sınırına ulaştın. Daha sonra tekrar dene.",
            }
            code = "not_found" if prepared["error"] == "not_owner" else "invalid"
            if prepared["error"] == "limit":
                code = "rate"
            if prepared["error"] == "restricted":
                code = "forbidden"
            raise ServiceError(messages.get(prepared["error"], "Cevap gönderilemedi."), code)
        if prepared.get("duplicate"):
            return {"duplicate": True, "status": prepared["reply"]["status"]}
        if prepared["status"] == "pending":
            await self.db.audit(
                author_id,
                "reply.pending",
                "reply",
                str(prepared["reply_id"]),
                {"group_id": int(prepared["group"]["id"])},
            )
            return {"duplicate": False, "status": "pending", "message": "Cevabın yönetici onayına gönderildi."}
        return await self._publish_author_reply(prepared)

    async def _publish_author_reply(self, prepared: dict) -> dict:
        confession = prepared["confession"]
        group = prepared["group"]
        text = render_author_reply(int(confession["public_number"]), prepared.get("body") or "")
        if "body" not in prepared:
            reply = await self.db.get_reply(int(prepared["reply_id"]))
            text = render_author_reply(int(confession["public_number"]), reply["body"] if reply else "")
        else:
            reply = await self.db.get_reply(int(prepared["reply_id"]))
            text = render_author_reply(int(confession["public_number"]), reply["body"] if reply else prepared["body"])
        try:
            message_id = await self.outbound.send_message(
                int(group["telegram_chat_id"]),
                text,
                reply_to=confession.get("telegram_message_id"),
            )
        except (DeliveryError, TelegramError) as exc:
            await self.db.set_reply_status(int(prepared["reply_id"]), "uncertain")
            if prepared.get("session_id"):
                await self.db.finish_session(int(prepared["session_id"]), "cancelled")
            await self.db.log_error("reply", scrub(str(exc), self.settings.secrets))
            raise ServiceError(
                "Cevap Telegram'a iletilemedi. Çift yayın olmaması için otomatik tekrar yapılmadı.",
                "conflict",
            ) from None
        await self.db.mark_reply_published(int(prepared["reply_id"]), message_id)
        if prepared.get("session_id"):
            await self.db.finish_session(int(prepared["session_id"]), "completed")
        await self.db.audit(
            int(confession["author_telegram_id"]),
            "reply.published",
            "reply",
            str(prepared["reply_id"]),
            {"group_id": int(group["id"])},
        )
        return {
            "duplicate": False,
            "status": "published",
            "message": "Cevabın grupta anonim olarak yayımlandı.",
            "message_id": message_id,
        }

    async def approve_reply(self, actor: Actor, reply_id: int) -> dict:
        reply = await self.db.get_reply(reply_id)
        if reply is None:
            raise ServiceError("Kayıt bulunamadı.", "not_found")
        await self.require(actor, "confessions.moderate", int(reply["group_id"]))
        claimed = await self.db.approve_reply_claim(reply_id)
        if claimed is None:
            raise ServiceError("Bu cevap onay kuyruğunda değil.", "conflict")
        result = await self._publish_author_reply(
            {
                "reply_id": reply_id,
                "status": "publishing",
                "session_id": None,
                "confession": claimed["confession"],
                "group": claimed["group"],
            }
        )
        return result

    async def reject_reply(self, actor: Actor, reply_id: int, reason: str) -> dict:
        reply = await self.db.get_reply(reply_id)
        if reply is None:
            raise ServiceError("Kayıt bulunamadı.", "not_found")
        await self.require(actor, "confessions.moderate", int(reply["group_id"]))
        if reply["status"] != "pending":
            raise ServiceError("Bu cevap onay kuyruğunda değil.")
        cleaned = clean_text(reason)
        if len(cleaned) < 2:
            raise ServiceError("Red gerekçesi gerekli.")
        await self.db.set_reply_status(reply_id, "rejected")
        notified = await self._notify(int(reply["author_telegram_id"]), f"Cevabın yayımlanmadı. Gerekçe: {escape_html(cleaned)}")
        return {"ok": True, "author_notified": notified}

    async def set_confession_notifications(self, telegram_id: int, confession_id: int, enabled: bool) -> None:
        confession = await self.db.get_confession(confession_id)
        if confession is None or int(confession["author_telegram_id"]) != telegram_id:
            raise ServiceError("Kayıt bulunamadı.", "not_found")
        await self.db.set_confession_notify(confession_id, enabled)

    async def set_user_notifications(self, telegram_id: int, enabled: bool) -> None:
        user = await self.db.get_user(telegram_id)
        if user is None:
            await self.db.upsert_user(telegram_id, None, None, None)
        await self.db.set_notify(telegram_id, enabled)

    async def create_report(self, reporter_id: int, confession_id: int, reason: str) -> dict:
        confession = await self.db.get_confession(confession_id)
        if confession is None or confession["status"] == "deleted":
            raise ServiceError("Kayıt bulunamadı.", "not_found")
        member = await self.db.is_member(int(confession["group_id"]), reporter_id)
        if not member and int(confession["author_telegram_id"]) != reporter_id:
            raise ServiceError("Bu grupta şikâyet kaydı açılamaz.", "forbidden")
        cleaned = clean_text(reason)
        if len(cleaned) < 2 or len(cleaned) > 300:
            raise ServiceError("Şikâyet gerekçesi 2 ile 300 karakter arasında olmalı.")
        created = await self.db.insert_report(
            {
                "confession_id": confession_id,
                "group_id": int(confession["group_id"]),
                "reporter_id": reporter_id,
                "reason": cleaned,
                "kind": "confession",
            }
        )
        if not created["duplicate"]:
            await self.db.audit(
                reporter_id,
                "report.created",
                "report",
                str(created["row"]["id"]),
                {"group_id": int(confession["group_id"])},
            )
        return {"duplicate": created["duplicate"], "id": int(created["row"]["id"]), "status": created["row"]["status"]}

    async def create_appeal(self, reporter_id: int, reason: str) -> dict:
        cleaned = clean_text(reason)
        if len(cleaned) < 2 or len(cleaned) > 300:
            raise ServiceError("İtiraz metni 2 ile 300 karakter arasında olmalı.")
        created = await self.db.insert_report(
            {"reporter_id": reporter_id, "reason": cleaned, "kind": "appeal", "group_id": None}
        )
        await self.db.audit(reporter_id, "report.created", "report", str(created["row"]["id"]), {})
        return {"id": int(created["row"]["id"]), "status": created["row"]["status"]}

    async def resolve_report(self, actor: Actor, report_id: int, status: str, resolution: str) -> dict:
        report = await self.db.get_report(report_id)
        if report is None:
            raise ServiceError("Kayıt bulunamadı.", "not_found")
        if report["group_id"] is None:
            if not actor.all_groups:
                raise ServiceError("Kayıt bulunamadı.", "not_found")
            await self.require(actor, "reports.manage")
        else:
            await self.require(actor, "reports.manage", int(report["group_id"]))
        if status not in {"reviewing", "resolved", "rejected"}:
            raise ServiceError("Sonuç durumu geçersiz.")
        cleaned = clean_text(resolution)
        if status != "reviewing" and len(cleaned) < 2:
            raise ServiceError("Sonuç notu gerekli.")
        await self.db.update_report(report_id, status, actor.telegram_id, cleaned)
        await self.db.audit(
            actor.telegram_id,
            "report.resolved",
            "report",
            str(report_id),
            {"group_id": report["group_id"], "status": status},
        )
        return {"ok": True}

    async def ban_user(self, actor: Actor, telegram_id: int, hours: int, reason: str, group_id: int | None) -> dict:
        owner = await self.db.get_owner()
        if owner is not None and telegram_id == owner:
            raise ServiceError("Bot sahibi kısıtlanamaz.", "forbidden")
        if group_id is None:
            await self.require(actor, "users.manage")
            if not actor.all_groups:
                raise ServiceError("Tüm gruplar için kısıtlama yalnızca bot sahibine açık.", "forbidden")
        else:
            await self.require(actor, "users.manage", group_id)
        if not 1 <= int(hours) <= 24 * 30:
            raise ServiceError("Kısıtlama süresi 1 saat ile 30 gün arasında olmalı.")
        cleaned = clean_text(reason)
        if len(cleaned) < 2 or len(cleaned) > 200:
            raise ServiceError("Kısıtlama gerekçesi 2 ile 200 karakter arasında olmalı.")
        until = (datetime.now(timezone.utc) + timedelta(hours=int(hours))).replace(microsecond=0).isoformat()
        restriction_id = await self.db.add_restriction(telegram_id, group_id, until, cleaned, actor.telegram_id)
        await self.db.audit(
            actor.telegram_id,
            "user.banned",
            "user",
            str(telegram_id),
            {"group_id": group_id, "hours": int(hours)},
        )
        return {"id": restriction_id, "until_at": until}

    async def unban_user(self, actor: Actor, telegram_id: int, group_id: int | None) -> dict:
        if group_id is None:
            await self.require(actor, "users.manage")
            if not actor.all_groups:
                raise ServiceError("Tüm gruplar için kaldırma yalnızca bot sahibine açık.", "forbidden")
        else:
            await self.require(actor, "users.manage", group_id)
        count = await self.db.lift_restrictions(telegram_id, group_id)
        await self.db.audit(
            actor.telegram_id,
            "user.unbanned",
            "user",
            str(telegram_id),
            {"group_id": group_id, "count": count},
        )
        return {"lifted": count}

    async def add_admin(self, actor: Actor, telegram_id: int, role: str, group_ids: list[int]) -> dict:
        await self.require(actor, "admins.manage")
        if role not in ASSIGNABLE_ROLES:
            raise ServiceError("Bu rol atanamaz.")
        if not group_ids:
            raise ServiceError("Yöneticiye en az bir grup seç.")
        owner = await self.db.get_owner()
        if owner is not None and telegram_id == owner:
            raise ServiceError("Bot sahibi ayrıca yönetici yapılamaz.")
        if await self.db.get_admin(telegram_id):
            raise ServiceError("Bu kullanıcı zaten yönetici. Kaydı güncelle.")
        for group_id in group_ids:
            group = await self.db.get_group(group_id)
            if group is None:
                raise ServiceError("Grup bulunamadı.", "not_found")
        admin_id = await self.db.add_admin(telegram_id, role, actor.telegram_id, group_ids)
        await self.db.audit(
            actor.telegram_id,
            "admin.added",
            "admin",
            str(telegram_id),
            {"role": role, "group_ids": group_ids},
        )
        return {"id": admin_id}

    async def update_admin(self, actor: Actor, telegram_id: int, role: str | None, is_active: bool | None, group_ids: list[int] | None) -> None:
        await self.require(actor, "admins.manage")
        if role is not None and role not in ASSIGNABLE_ROLES:
            raise ServiceError("Bu rol atanamaz.")
        if group_ids is not None:
            if not group_ids:
                raise ServiceError("Yöneticiye en az bir grup seç.")
            for group_id in group_ids:
                if await self.db.get_group(group_id) is None:
                    raise ServiceError("Grup bulunamadı.", "not_found")
        updated = await self.db.update_admin(
            telegram_id,
            role,
            None if is_active is None else (1 if is_active else 0),
            group_ids,
        )
        if not updated:
            raise ServiceError("Yönetici bulunamadı.", "not_found")
        await self.db.audit(actor.telegram_id, "admin.updated", "admin", str(telegram_id), {"role": role})

    async def list_groups(self, actor: Actor) -> list[dict]:
        await self.require(actor, "groups.read")
        rows = await self.db.list_groups(self._ids(actor))
        return [group_view(row) for row in rows]

    async def list_confessions(self, actor: Actor, status: str | None) -> list[dict]:
        if not actor.allows("confessions.moderate") and not actor.allows("reports.manage"):
            await self.require(actor, "confessions.moderate")
        if status and status not in {"pending", "queued", "publishing", "published", "rejected", "deleted", "uncertain"}:
            raise ServiceError("Durum filtresi geçersiz.")
        rows = await self.db.list_confessions(group_ids=self._ids(actor), status=status, include_deleted=bool(status))
        visible = []
        for row in rows:
            if actor.allows("confessions.moderate", int(row["group_id"])) or actor.allows("reports.manage", int(row["group_id"])):
                identity = None
                if actor.role == "owner":
                    identity = {
                        "username": row.get("author_username"),
                        "first_name": row.get("author_first_name"),
                        "last_name": row.get("author_last_name"),
                    }
                visible.append(confession_view(row, include_author=True, identity=identity))
        return visible

    async def confession_detail(self, actor: Actor, confession_id: int) -> dict:
        confession = await self.db.get_confession(confession_id)
        if confession is None:
            raise ServiceError("Kayıt bulunamadı.", "not_found")
        group_id = int(confession["group_id"])
        if not actor.allows("confessions.moderate", group_id) and not actor.allows("reports.manage", group_id):
            raise ServiceError("Kayıt bulunamadı.", "not_found")
        replies = await self.db.list_replies(confession_id)
        reply_views = []
        for reply in replies:
            item = {
                "id": reply["id"],
                "body": reply["body"],
                "kind": reply["kind"],
                "status": reply["status"],
                "created_at": reply["created_at"],
                "notification_status": reply["notification_status"],
            }
            if actor.allows("users.manage", group_id) or actor.allows("confessions.moderate", group_id):
                item["author_telegram_id"] = reply["author_telegram_id"]
            reply_views.append(item)
        identity = None
        if actor.role == "owner":
            identity = await self.db.get_user(int(confession["author_telegram_id"])) or {}
        return {
            "confession": confession_view(confession, include_author=True, identity=identity),
            "replies": reply_views,
        }

    async def my_confessions(self, telegram_id: int) -> list[dict]:
        rows = await self.db.list_confessions(group_ids=None, author_id=telegram_id, include_deleted=True, limit=30)
        return [confession_view(row, include_author=False) for row in rows]

    async def my_groups(self, telegram_id: int) -> list[dict]:
        return await self.db.groups_for_member(telegram_id)

    async def inbox(self, telegram_id: int) -> list[dict]:
        rows = await self.db.list_inbox(telegram_id)
        return [
            {
                "id": row["id"],
                "confession_id": row["confession_id"],
                "number": row["public_number"],
                "label": format_no(int(row["public_number"])),
                "body": row["body"],
                "group_title": row["group_title"],
                "created_at": row["created_at"],
                "notification_status": row["notification_status"],
            }
            for row in rows
        ]

    async def list_users(self, actor: Actor, query: str | None) -> list[dict]:
        await self.require(actor, "users.manage")
        return await self.db.list_user_directory(self._ids(actor), query)

    async def list_reports(self, actor: Actor, status: str | None) -> list[dict]:
        await self.require(actor, "reports.manage")
        rows = await self.db.list_reports(self._ids(actor), status)
        if actor.all_groups:
            appeals = await self.db.list_reports(None, status)
            seen = {row["id"] for row in rows}
            for appeal in appeals:
                if appeal["group_id"] is None and appeal["id"] not in seen:
                    rows.append(appeal)
        return rows

    async def list_admins(self, actor: Actor) -> list[dict]:
        await self.require(actor, "admins.manage")
        return await self.db.list_admins()

    async def dashboard(self, actor: Actor) -> dict:
        if actor.role != "user" and actor.allows("stats.read"):
            counts = await self.db.admin_counts(self._ids(actor))
            return {"mode": "admin", **counts, "activity": await self.activity(actor)}
        counts = await self.db.user_counts(actor.telegram_id)
        return {
            "mode": "user",
            **counts,
            "linked_groups": await self.my_groups(actor.telegram_id),
            "recent_replies": (await self.inbox(actor.telegram_id))[:5],
        }

    async def activity(self, actor: Actor, limit: int = 12) -> list[dict]:
        if not actor.allows("stats.read") and not actor.all_groups:
            return []
        rows = await self.db.recent_audit(60)
        items = []
        for row in rows:
            try:
                meta = json.loads(row["meta_json"] or "{}")
            except json.JSONDecodeError:
                meta = {}
            group_id = meta.get("group_id")
            if not actor.all_groups:
                if not isinstance(group_id, int) or group_id not in actor.group_ids:
                    continue
            group_title = ""
            if isinstance(group_id, int):
                group = await self.db.get_group(group_id)
                group_title = group["title"] if group else ""
            items.append(
                {
                    "action": row["action"],
                    "text": ACTIVITY_LABELS.get(row["action"], "Kayıt"),
                    "group_title": group_title,
                    "created_at": row["created_at"],
                }
            )
            if len(items) >= limit:
                break
        return items

    async def stats(self, actor: Actor, days: int = 7) -> dict:
        await self.require(actor, "stats.read")
        days = min(max(int(days), 1), 30)
        today = datetime.now(ISTANBUL).date()
        dates = [today - timedelta(days=days - 1 - index) for index in range(days)]
        since = (
            datetime.combine(dates[0], datetime.min.time(), tzinfo=ISTANBUL)
            .astimezone(timezone.utc)
            .replace(microsecond=0)
            .isoformat()
        )
        bundle = await self.db.stats_rows(self._ids(actor), since)

        def bucket(times: list[str]) -> list[int]:
            counts = {day: 0 for day in dates}
            for item in times:
                day = datetime.fromisoformat(item).astimezone(ISTANBUL).date()
                if day in counts:
                    counts[day] += 1
            return [counts[day] for day in dates]

        return {
            "days": [day.strftime("%d.%m") for day in dates],
            "confessions": bucket(bundle["confession_times"]),
            "replies": bucket(bundle["reply_times"]),
            "rejected": bundle["rejected"],
            "failed_notifications": bundle["failed_notifications"],
            "resolved_reports": bundle["resolved_reports"],
            "top_groups": bundle["top_groups"],
        }

    async def system_status(self, actor: Actor) -> dict:
        await self.require(actor, "system.read")
        from anonim_itiraf.runtime import mini_app_url, read_heartbeat

        panel_url = mini_app_url(self.settings)
        database_ok = await self.db.ping()
        backups = sorted((PROJECT_ROOT / "backups").glob("*.db"), key=lambda path: path.stat().st_mtime, reverse=True)
        return {
            "database_ok": database_ok,
            "owner_configured": await self.db.get_owner() is not None,
            "bot_username": await self.db.get_setting("bot_username") or "",
            "mini_app_configured": bool(panel_url),
            "mini_app_url": panel_url,
            "mini_app_owner_only": self.settings.mini_app_owner_only,
            "tunnel_mode": self.settings.tunnel_mode or "",
            "version": "1.0.0",
            "heartbeats": {"bot": read_heartbeat("bot"), "api": read_heartbeat("api")},
            "backups": [path.name for path in backups[:8]],
            "errors": await self.db.list_errors(),
            "retention_days": self.settings.retention_days,
        }

    async def create_backup(self, actor: Actor) -> dict:
        await self.require(actor, "system.write")
        folder = PROJECT_ROOT / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"anonim-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
        dest = assert_inside(folder / name, folder)
        await self.db.backup_to(dest)
        await self.db.audit(actor.telegram_id, "system.backup", "backup", name, {})
        return {"file": name}

    async def save_upload(self, telegram_id: int, data: bytes) -> dict:
        if len(data) > 12_000_000:
            raise ServiceError("Dosya çok büyük.")
        kind = detect_media(data)
        if kind is None:
            raise ServiceError("Yalnızca JPEG, PNG, WEBP, OGG veya MP4 yüklenebilir.")
        limits = {"photo": 5_000_000, "voice": 8_000_000, "video": 12_000_000}
        if len(data) > limits[kind]:
            raise ServiceError("Dosya boyutu sınırı aşıyor.")
        upload_id = secrets.token_hex(16)
        relpath = f"{upload_id}.bin"
        path = safe_upload_path(ROOT, relpath)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        await self.db.insert_upload(upload_id, telegram_id, kind, relpath, len(data))
        return {"upload_id": upload_id, "kind": kind, "size": len(data)}

    async def _notify(self, telegram_id: int, text: str) -> bool:
        try:
            await self.outbound.send_message(telegram_id, text)
            return True
        except (DeliveryError, TelegramError):
            return False

    async def seen_intro(self, telegram_id: int) -> bool:
        return await self.db.has_seen_help(telegram_id)

    async def mark_intro(self, telegram_id: int) -> None:
        await self.db.mark_help_seen(telegram_id)

    async def remember_callback(self, callback_id: str) -> bool:
        return await self.db.mark_callback(callback_id)


def group_key(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").strip()
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
    text = text.lstrip("@").replace("İ", "i").replace("I", "ı").lower()
    text = "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))
    text = text.replace("ı", "i")
    return " ".join("".join(ch if ch.isalnum() or ch == "_" else " " for ch in text).split())


def confession_view(row: dict, *, include_author: bool, identity: dict | None = None) -> dict:
    data = {
        "id": row["id"],
        "group_id": row["group_id"],
        "number": row["public_number"],
        "label": format_no(int(row["public_number"])),
        "identity_mode": row["identity_mode"],
        "display_name": row["display_name"],
        "body": row["body"],
        "status": row["status"],
        "created_at": row["created_at"],
        "published_at": row["published_at"],
        "notify_author": bool(row["notify_author"]),
        "media_kind": row.get("media_kind"),
    }
    if include_author:
        data["author_telegram_id"] = row["author_telegram_id"]
    if identity is not None:
        data["author"] = {
            "telegram_id": row["author_telegram_id"],
            "username": identity.get("username"),
            "first_name": identity.get("first_name"),
            "last_name": identity.get("last_name"),
        }
    if row.get("group_title"):
        data["group_title"] = row["group_title"]
    return data


REVIEW_ROLES = {"group_admin", "content_moderator"}

BLOCKED_TEXT = (
    "Bu içerik kabul edilmedi: +18, çocuk istismarı veya yasaklı kelime içeriyor. "
    "Metni değiştirip tekrar dene."
)

MEDIA_LABELS = {"photo": "Fotoğraf", "voice": "Ses", "video": "Video"}


def review_text(confession: dict, group_title: str, heading: str = "Onay bekliyor") -> str:
    identity = (
        f"İsimli · {escape_html(confession['display_name'] or '')}"
        if confession["identity_mode"] == "named"
        else "Anonim"
    )
    lines = [
        f"<b>{heading} · {escape_html(group_title)}</b>",
        f"{format_no(int(confession['public_number']))} · {identity}",
    ]
    if confession.get("media_kind"):
        lines.append(f"{MEDIA_LABELS.get(confession['media_kind'], 'Medya')} ekli")
    lines.append("")
    lines.append(escape_html(str(confession["body"] or ""))[: 800 if confession.get("media_kind") else 3000])
    return "\n".join(lines)


def group_view(row: dict) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "username": row.get("username"),
        "telegram_chat_id": row["telegram_chat_id"],
        "is_active": bool(row["is_active"]),
        "is_archived": bool(row["is_archived"]),
        "publish_mode": row["publish_mode"],
        "allow_anonymous": bool(row["allow_anonymous"]),
        "allow_named": bool(row["allow_named"]),
        "daily_limit": row["daily_limit"],
        "hourly_limit": row["hourly_limit"],
        "reply_hourly_limit": row["reply_hourly_limit"],
        "allow_photo": bool(row["allow_photo"]),
        "allow_voice": bool(row["allow_voice"]),
        "allow_video": bool(row["allow_video"]),
        "max_text_length": row["max_text_length"],
        "bot_can_post": bool(row["bot_can_post"]),
        "bot_is_admin": bool(row.get("bot_is_admin", 1)),
        "review_batch": row.get("review_batch", 1),
        "confession_count": row.get("confession_count", 0),
        "reply_count": row.get("reply_count", 0),
    }
