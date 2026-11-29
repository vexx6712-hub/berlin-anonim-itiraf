from __future__ import annotations

import asyncio
import json
import logging

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from anonim_itiraf.config import load_settings
from anonim_itiraf.db import Database
from anonim_itiraf.outbound import TelegramAuthError, TelegramError, build_outbound
from anonim_itiraf.runtime import mini_app_url, setup_logging, write_heartbeat
from anonim_itiraf.security import escape_html
from anonim_itiraf.services import Platform, ServiceError
from anonim_itiraf.texts import (
    group_entry_text,
    help_text,
    how_it_works,
    privacy_text,
    rules_text,
    start_text,
)

log = logging.getLogger("anonim.bot")

PUBLIC_COMMANDS = [
    ("start", "Karşılama"),
    ("confess", "İtiraf gönder"),
    ("myconfessions", "Kendi itirafların"),
    ("notifications", "Bildirimleri aç veya kapat"),
    ("report", "Şikâyet veya itiraz"),
    ("iptal", "Yarım kalan işlemi iptal et"),
    ("help", "Yardım"),
]

ADMIN_COMMANDS = [
    *PUBLIC_COMMANDS,
    ("admin", "Yönetim menüsü"),
    ("groups", "Grup yönetimi"),
    ("settings", "Ayar özeti"),
]

COMMANDS = [*ADMIN_COMMANDS, ("yasak", "Yasaklı kelimeler")]

GROUP_COMMANDS = [
    ("itiraf", "Anonim itiraf gönder"),
    ("report", "İtirafı bildir (mesaja yanıt olarak)"),
]

GROUP_TYPES = {ChatType.GROUP, ChatType.SUPERGROUP}

EXPIRED_TEXT = "Bu itiraf taslağının süresi doldu. /confess ile yeniden başla."

REPLY_MEDIA_LABELS = [
    ("sticker", "[Çıkartma gönderdi]"),
    ("photo", "[Fotoğraf gönderdi]"),
    ("voice", "[Sesli mesaj gönderdi]"),
    ("video", "[Video gönderdi]"),
    ("video_note", "[Görüntülü mesaj gönderdi]"),
    ("animation", "[GIF gönderdi]"),
    ("audio", "[Ses dosyası gönderdi]"),
    ("document", "[Dosya gönderdi]"),
]

PICK_GROUP_TEXT = (
    "Hangi gruba paylaşmak istiyorsun?\n"
    "Grubun <b>@kullanıcı adını</b> veya <b>adını</b> yaz; itirafın otomatik olarak o gruba gider.\n"
    "Vazgeçmek için /iptal."
)

DRAFT_MIN_LENGTH = 15

REJECT_REASONS = {
    "rules": "Kurallara uygun değil",
    "dox": "Kişisel veri",
    "spam": "Spam",
}


class Confess(StatesGroup):
    picking = State()
    writing = State()
    choosing = State()
    naming = State()
    confirming = State()


IDENTITY_BUTTONS = [
    [{"text": "🕶 Anonim paylaş", "callback_data": "id:a"}],
    [{"text": "👤 İsimli paylaş", "callback_data": "id:n"}],
]

MEDIA_NAMES = {"photo": "Fotoğraf", "voice": "Ses", "video": "Video"}


class PrivateReply(StatesGroup):
    waiting = State()


class Setup(StatesGroup):
    waiting_code = State()


def keyboard(rows: list[list[dict]] | None) -> InlineKeyboardMarkup | None:
    if not rows:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=button["text"], web_app=WebAppInfo(url=button["web_app"]))
                if button.get("web_app")
                else InlineKeyboardButton(text=button["text"], url=button["url"])
                if button.get("url")
                else InlineKeyboardButton(text=button["text"], callback_data=button["callback_data"])
                for button in row
            ]
            for row in rows
        ]
    )


def start_keyboard() -> list[list[dict]]:
    return [
        [
            {"text": "Başla", "callback_data": "c:go"},
            {"text": "Nasıl çalışır?", "callback_data": "h:how"},
        ],
        [
            {"text": "Gizlilik ve güvenlik", "callback_data": "h:pri"},
            {"text": "Kurallar", "callback_data": "h:rul"},
        ],
        [{"text": "Yardım", "callback_data": "h:hlp"}],
    ]


def private(message: Message) -> bool:
    return message.chat.type == ChatType.PRIVATE


def status_value(member) -> str:
    status = getattr(member, "status", "")
    return str(getattr(status, "value", status)).lower()


async def answer_error(message: Message, exc: ServiceError) -> None:
    await message.answer(escape_html(exc.message))


async def freeze(query: CallbackQuery) -> None:
    if query.message is None:
        return
    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except Exception:
        return


async def post_entry(platform: Platform, chat_id: int, group_id: int) -> None:
    link = await platform.entry_link(group_id)
    buttons = [[{"text": "Anonim itiraf gönder", "url": link}]] if link else None
    message_id = await platform.outbound.send_message(chat_id, group_entry_text(), buttons=buttons)
    await platform.pin_in_group(chat_id, message_id)


async def _resolve_group_link(platform: Platform, chat_id: int, chat_username: str | None = None) -> str:
    if chat_username:
        clean = chat_username.lstrip("@").strip()
        if clean:
            return f"https://t.me/{clean}"
    try:
        exported = await platform.outbound.export_chat_invite_link(chat_id)
        if exported and str(exported).startswith("http"):
            return str(exported).strip()
    except Exception:
        pass
    try:
        chat_data = await platform.outbound.get_chat(chat_id)
        if chat_data:
            inv = chat_data.get("invite_link")
            if inv and str(inv).startswith("http"):
                return str(inv).strip()
            uname = chat_data.get("username")
            if uname:
                return f"https://t.me/{str(uname).lstrip('@').strip()}"
    except Exception:
        pass
    return "Mevcut değil (Bota davet linki yetkisi verildiğinde otomatik alınır)"


async def _resolve_group_creator(platform: Platform, chat_id: int) -> dict | None:
    try:
        admins = await platform.outbound.get_chat_administrators(chat_id)
        for adm in admins:
            if adm.get("status") == "creator":
                user = adm.get("user") or {}
                return {
                    "id": user.get("id"),
                    "username": user.get("username"),
                    "first_name": user.get("first_name", ""),
                    "last_name": user.get("last_name", ""),
                }
    except Exception as exc:
        log.warning("Kurucu aranırken hata: %s", exc)
    return None


def build_dispatcher(platform: Platform) -> Dispatcher:
    router = Router()
    dispatcher = Dispatcher()
    dispatcher.include_router(router)

    @router.message.outer_middleware()
    async def remember_members(handler, event: Message, data):
        person = event.from_user
        if person is not None and not person.is_bot:
            try:
                await platform.db.upsert_user(person.id, person.username, person.first_name, person.last_name)
            except Exception:
                log.warning("Kullanıcı bilgisi kaydedilemedi.")
        if event.chat.type in GROUP_TYPES:
            people = [event.from_user, *(event.new_chat_members or [])]
            for person in people:
                if person is None or person.is_bot:
                    continue
                try:
                    await platform.auto_join(event.chat.id, person.id)
                except Exception:
                    log.warning("Grup üyeliği kaydedilemedi.")
        return await handler(event, data)

    async def ready_group(telegram_id: int, group_id: int) -> tuple[dict | None, str]:
        group = await platform.db.get_group(group_id)
        if group is None or group["is_archived"]:
            return None, "Bu grup artık yok. /confess yazıp başka grup seç."
        if not group["is_active"] or not group["bot_can_post"]:
            return None, "Bu grup şu an itiraflara kapalı. Daha sonra tekrar dene."
        if await platform.can_post_to(telegram_id, group):
            return None, "Bu gruba bağlı değilsin. Grupta “Anonim itiraf gönder” düğmesine bas veya grupta /itiraf yaz."
        return group, ""

    async def ask_group(message: Message, state: FSMContext, draft: str | None = None) -> None:
        await state.set_state(Confess.picking)
        await state.set_data({"draft": draft} if draft else {})
        await message.answer(PICK_GROUP_TEXT)

    async def start_writing(message: Message, state: FSMContext, group: dict) -> None:
        group_id = int(group["id"])
        draft = (await state.get_data()).get("draft")
        await state.set_data({"group_id": group_id, "media_kind": None, "media_file_id": None})
        if draft:
            problem = await body_problem(group, draft, None, message)
            if not problem:
                await state.update_data(body=draft)
                await ask_identity(message, state)
                return
            await message.answer(escape_html(problem))
        allowed = [name for kind, name in MEDIA_NAMES.items() if group[f"allow_{kind}"]]
        extra = (
            f" İstersen {', '.join(allowed).lower()} da ekleyebilirsin; medyalı itiraflar yönetici onayından geçer."
            if allowed
            else ""
        )
        await state.set_state(Confess.writing)
        await message.answer(
            f"<b>{escape_html(group['title'])}</b> için itirafını yaz ve gönder "
            f"(en fazla {int(group['max_text_length'])} karakter).{extra}\nVazgeçmek için /iptal."
        )

    async def body_problem(group: dict, body: str, media_kind: str | None, message: Message) -> str:
        cleaned = body.strip()
        if len(cleaned) < 3:
            return "İtiraf çok kısa. En az birkaç kelime yaz."
        if media_kind and len(cleaned) > 900:
            return f"Medyalı itirafta yazı en fazla 900 karakter olabilir. Seninki {len(cleaned)} karakter; kısaltıp tekrar gönder."
        limit = int(group["max_text_length"])
        if len(cleaned) > limit:
            return f"Bu grupta itiraf en fazla {limit} karakter. Seninki {len(cleaned)} karakter; kısaltıp tekrar gönder."
        try:
            platform._validated_body(cleaned, limit, message.from_user.username if message.from_user else None, message.chat.id)
            await platform.screen_content(cleaned)
        except ServiceError as exc:
            return exc.message
        return ""

    async def ask_identity(message: Message, state: FSMContext) -> None:
        await state.set_state(Confess.choosing)
        await message.answer(
            "Metnini aldım. Şimdi grupta nasıl görüneceğini seç:",
            reply_markup=keyboard(IDENTITY_BUTTONS),
        )

    @router.message(Command("iptal", "cancel"))
    async def on_cancel(message: Message, state: FSMContext) -> None:
        had = await state.get_state()
        await state.clear()
        await message.answer(
            "Tamam, yarım kalan işlem iptal edildi." if had else "İptal edilecek bir işlem yoktu.",
            reply_markup=keyboard(start_keyboard()) if private(message) else None,
        )

    @router.message(CommandStart())
    async def on_start(message: Message, command: CommandObject, state: FSMContext) -> None:
        await state.clear()
        if not private(message) or message.from_user is None:
            group = await platform.db.get_group_by_chat(message.chat.id)
            link = await platform.entry_link(int(group["id"])) if group and group["is_active"] else ""
            if not link:
                username = await platform.ensure_bot_username()
                link = f"https://t.me/{username}" if username else ""
            await message.answer(
                "Beni özel sohbette aç; itiraflar orada yazılır.",
                reply_markup=keyboard([[{"text": "Özel sohbeti aç", "url": link}]]) if link else None,
            )
            return
        arg = (command.args or "").strip()
        if arg.startswith("g_"):
            try:
                group = await platform.redeem_link(
                    message.from_user.id,
                    arg[2:],
                    message.from_user.username,
                    message.from_user.first_name,
                )
            except ServiceError as exc:
                await answer_error(message, exc)
                return
            await message.answer(
                f"<b>{escape_html(group['title'])}</b> grubuna bağlandın. İtirafın yalnızca bu grupta yayımlanır.",
                reply_markup=keyboard(
                    [[{"text": "İtirafını yaz", "callback_data": f"cg:{group['id']}"}], *start_keyboard()]
                ),
            )
            return
        await platform.db.upsert_user(
            message.from_user.id,
            message.from_user.username,
            message.from_user.first_name,
            message.from_user.last_name,
        )
        first = not await platform.seen_intro(message.from_user.id)
        if first:
            await platform.mark_intro(message.from_user.id)
        await message.answer(start_text(first), reply_markup=keyboard(start_keyboard()))

    @router.message(Command("help"))
    async def on_help(message: Message) -> None:
        await message.answer(help_text(), reply_markup=keyboard(start_keyboard()))

    @router.message(Command("setup"))
    async def on_setup(message: Message, state: FSMContext) -> None:
        if not private(message) or message.from_user is None:
            await message.answer("Kurulum yalnızca özel sohbette yapılır.")
            return
        await state.set_state(Setup.waiting_code)
        await message.answer("Kurulum kodunu yaz. Kod .env dosyasındaki SETUP_CODE değeridir. Kimlik otomatik verilmez.")

    @router.message(Setup.waiting_code)
    async def on_setup_code(message: Message, state: FSMContext) -> None:
        if message.from_user is None or not message.text:
            return
        try:
            await platform.setup_owner(
                message.from_user.id,
                message.text.strip(),
                message.from_user.username,
                message.from_user.first_name,
            )
        except ServiceError as exc:
            await answer_error(message, exc)
            if exc.code != "rate":
                return
            await state.clear()
            return
        await state.clear()
        await message.answer("Bot sahibi olarak kaydedildin. /admin ile yönetim menüsünü açabilirsin.")

    @router.message(Command("confess", "itiraf"))
    async def on_confess(message: Message, state: FSMContext) -> None:
        if message.from_user is None:
            return
        if not private(message):
            group = await platform.db.get_group_by_chat(message.chat.id)
            if group is None or not group["is_active"] or group["is_archived"]:
                await message.answer("Bu grup henüz itiraf için açılmadı. Bot sahibinin onayı gerekiyor.")
                return
            link = await platform.entry_link(int(group["id"]))
            await message.answer(
                "İtirafını özelden yaz; bu gruba kimliğin gizli olarak gönderilir.",
                reply_markup=keyboard([[{"text": "Anonim itiraf gönder", "url": link}]]) if link else None,
            )
            return
        await ask_group(message, state)

    @router.message(Command("myconfessions"))
    async def on_mine(message: Message) -> None:
        if not private(message) or message.from_user is None:
            await message.answer("Kendi itiraflarını yalnızca özel sohbette gösteririm.")
            return
        rows = await platform.my_confessions(message.from_user.id)
        if not rows:
            await message.answer("Henüz itirafın yok.")
            return
        lines = ["<b>İtirafların</b>"]
        for item in rows[:10]:
            lines.append(f"{item['label']} · {escape_html(item['status'])}")
        await message.answer("\n".join(lines))

    @router.message(Command("notifications"))
    async def on_notifications(message: Message) -> None:
        if not private(message) or message.from_user is None:
            await message.answer("Bildirim ayarı özel sohbette değişir.")
            return
        user = await platform.db.get_user(message.from_user.id)
        enabled = True if user is None else bool(user["notify_replies"])
        await platform.set_user_notifications(message.from_user.id, not enabled)
        await message.answer("Yanıt bildirimleri kapatıldı." if enabled else "Yanıt bildirimleri açıldı.")

    @router.message(Command("report"))
    async def on_report(message: Message, command: CommandObject) -> None:
        if message.from_user is None:
            return
        args = (command.args or "").strip()
        if private(message) and args.lower().startswith("itiraz"):
            reason = args.split(" ", 1)[1] if " " in args else ""
            try:
                created = await platform.create_appeal(message.from_user.id, reason)
            except ServiceError as exc:
                await answer_error(message, exc)
                return
            await message.answer(f"İtirazın alındı. Kayıt {created['id']}.")
            return
        if message.reply_to_message and not private(message):
            group = await platform.db.get_group_by_chat(message.chat.id)
            confession = None
            if group is not None:
                confession = await platform.db.find_confession_by_message(
                    int(group["id"]),
                    message.reply_to_message.message_id,
                )
                if confession is None:
                    reply = await platform.db.find_reply_by_message(int(group["id"]), message.reply_to_message.message_id)
                    if reply is not None:
                        confession = await platform.db.get_confession(int(reply["confession_id"]))
            if confession is None:
                await message.answer("Bu mesaj bir itirafa bağlı değil.")
                return
            try:
                created = await platform.create_report(
                    message.from_user.id,
                    int(confession["id"]),
                    args or "Grup içinden bildirildi",
                )
            except ServiceError as exc:
                await answer_error(message, exc)
                return
            await message.answer("Şikâyetin alındı." if not created["duplicate"] else "Bu itiraf için açık şikâyetin zaten var.")
            return
        await message.answer(
            "Bir bildirimin Bildir düğmesini kullan veya grupta itiraf mesajına yanıt olarak /report yaz.\n"
            "İtiraz için özel sohbette /report itiraz metnin yaz."
        )

    @router.message(Command("groups"))
    async def on_groups(message: Message) -> None:
        if not private(message) or message.from_user is None:
            await message.answer("Grup yönetimini özel sohbette aç.")
            return
        actor = await platform.load_actor(message.from_user.id)
        try:
            groups = await platform.list_groups(actor)
        except ServiceError as exc:
            await answer_error(message, exc)
            return
        if not groups:
            await message.answer("Kayıtlı grup yok. Botu bir gruba eklediğinde burada görünür.")
            return
        lines = ["<b>Gruplar</b>"]
        rows = []
        for group in groups[:15]:
            state = "aktif" if group["is_active"] else "pasif"
            lines.append(f"{escape_html(group['title'])} · {state} · {group['confession_count']} itiraf")
            rows.append(
                [
                    {"text": f"Bağlantı · {group['title'][:20]}", "callback_data": f"gl:{group['id']}"},
                    {"text": "Aç/kapat", "callback_data": f"gt:{group['id']}"},
                ]
            )
        await message.answer("\n".join(lines), reply_markup=keyboard(rows))

    @router.message(Command("settings"))
    async def on_settings(message: Message) -> None:
        if not private(message) or message.from_user is None:
            await message.answer("Ayar özeti özel sohbette.")
            return
        actor = await platform.load_actor(message.from_user.id)
        try:
            groups = await platform.list_groups(actor)
        except ServiceError as exc:
            await answer_error(message, exc)
            return
        if not groups:
            await message.answer("Yönetilecek grup yok.")
            return
        lines = ["<b>Ayarlar</b>"]
        for group in groups[:15]:
            mode = "otomatik yayın" if group["publish_mode"] == "auto" else "yönetici onayı"
            lines.append(
                f"{escape_html(group['title'])}: {mode}, günlük {group['daily_limit']}, "
                f"anonim {'açık' if group['allow_anonymous'] else 'kapalı'}, "
                f"isimli {'açık' if group['allow_named'] else 'kapalı'}"
            )
        if mini_app_url(platform.settings):
            lines.append("Ayrıntılı panel Mini App içinde.")
        else:
            lines.append("Mini App adresi şu an yok. HTTPS tüneli açık değil.")
        await message.answer("\n".join(lines))

    @router.message(Command("admin"))
    async def on_admin(message: Message) -> None:
        if not private(message) or message.from_user is None:
            await message.answer("Yönetim menüsü özel sohbette.")
            return
        actor = await platform.load_actor(message.from_user.id)
        if actor.role == "user":
            await message.answer("Yönetim menüsü yalnızca bot sahibi ve yetkili yöneticiler içindir.")
            return
        rows = [
            [{"text": "Bekleyen itiraflar", "callback_data": "adm:pend"}],
            [{"text": "Gruplar", "callback_data": "adm:groups"}],
        ]
        url = mini_app_url(platform.settings)
        panel_allowed = actor.all_groups or not platform.settings.mini_app_owner_only
        if url and panel_allowed:
            rows.insert(0, [{"text": "Yönetim panelini aç", "web_app": url}])
        elif panel_allowed:
            rows.append([{"text": "Panel kapalı: HTTPS tüneli yok", "callback_data": "adm:groups"}])
        await message.answer("Yönetim menüsü", reply_markup=keyboard(rows))

    @router.callback_query(F.data.startswith("h:"))
    async def on_help_button(query: CallbackQuery) -> None:
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        pages = {"h:how": how_it_works(), "h:pri": privacy_text(), "h:rul": rules_text(), "h:hlp": help_text()}
        if query.message:
            await query.message.answer(pages.get(query.data or "", help_text()))
        await query.answer()

    @router.callback_query(F.data == "c:go")
    async def on_begin(query: CallbackQuery, state: FSMContext) -> None:
        if query.message is None or query.from_user is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        await ask_group(query.message, state)
        await query.answer()

    @router.message(Confess.picking)
    async def on_pick_group(message: Message, state: FSMContext) -> None:
        if message.from_user is None or not private(message):
            return
        text = (message.text or "").strip()
        if not text or text.startswith("/"):
            await message.answer(PICK_GROUP_TEXT)
            return
        group, why = await platform.find_group(text)
        if group is None:
            await message.answer(
                "Bu adla birden fazla grup var. Grubun @kullanıcı adını veya tam adını yaz."
                if why == "many"
                else "Bu adla açık bir grup bulamadım. Grubun @kullanıcı adını veya tam adını kontrol edip tekrar yaz. "
                "Vazgeçmek için /iptal."
            )
            return
        ready, problem = await ready_group(message.from_user.id, int(group["id"]))
        if ready is None:
            await message.answer(problem)
            return
        await message.answer(f"✅ <b>{escape_html(ready['title'])}</b> grubunu buldum. İtirafın otomatik olarak oraya gidecek.")
        await start_writing(message, state, ready)

    @router.callback_query(F.data.startswith("cg:"))
    async def on_choose_group(query: CallbackQuery, state: FSMContext) -> None:
        if query.message is None or query.data is None or query.from_user is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        group_id = int(query.data.split(":", 1)[1])
        group, problem = await ready_group(query.from_user.id, group_id)
        if group is None:
            await query.message.answer(problem)
            await query.answer()
            return
        await freeze(query)
        await query.answer()
        await start_writing(query.message, state, group)

    @router.message(Confess.writing)
    async def on_body(message: Message, state: FSMContext) -> None:
        if message.from_user is None or not private(message):
            return
        data = await state.get_data()
        group, problem = await ready_group(message.from_user.id, int(data.get("group_id") or 0))
        if group is None:
            await state.clear()
            await message.answer(problem if data.get("group_id") else EXPIRED_TEXT)
            return
        body = message.text or message.caption or ""
        if body.startswith("/"):
            await message.answer("Bu bir komut, itiraf yazısı olarak almadım. İtirafını düz yazı olarak gönder; vazgeçmek için /iptal.")
            return
        if message.sticker or message.animation or message.document or message.video_note or message.location or message.contact or message.poll:
            await message.answer("Bunu itiraf olarak gönderemem. Lütfen yazı yaz.")
            return
        media_kind = None
        media_file_id = None
        if message.photo:
            photo = message.photo[-1]
            if photo.file_size and photo.file_size > 5_000_000:
                await message.answer("Fotoğraf 5 MB sınırını aşıyor.")
                return
            media_kind = "photo"
            media_file_id = photo.file_id
        elif message.voice:
            if message.voice.file_size and message.voice.file_size > 8_000_000:
                await message.answer("Ses 8 MB sınırını aşıyor.")
                return
            media_kind = "voice"
            media_file_id = message.voice.file_id
        elif message.video:
            if message.video.file_size and message.video.file_size > 12_000_000:
                await message.answer("Video 12 MB sınırını aşıyor.")
                return
            media_kind = "video"
            media_file_id = message.video.file_id
        if media_kind and not group[f"allow_{media_kind}"]:
            await message.answer(f"Bu grupta {MEDIA_NAMES[media_kind].lower()} kapalı. Sadece yazı gönder.")
            return
        if media_kind and not body:
            await state.update_data(media_kind=media_kind, media_file_id=media_file_id)
            await message.answer(f"{MEDIA_NAMES[media_kind]} alındı. Şimdi itiraf yazısını gönder.")
            return
        kind = media_kind or data.get("media_kind")
        problem = await body_problem(group, body, kind, message)
        if problem:
            await message.answer(escape_html(problem))
            return
        await state.update_data(
            body=body.strip(),
            media_kind=kind,
            media_file_id=media_file_id or data.get("media_file_id"),
        )
        await ask_identity(message, state)

    @router.callback_query(F.data.startswith("id:"))
    async def on_identity(query: CallbackQuery, state: FSMContext) -> None:
        if query.message is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        await query.answer()
        if not (await state.get_data()).get("body"):
            await state.clear()
            await query.message.answer(EXPIRED_TEXT)
            return
        await freeze(query)
        if query.data == "id:n":
            await state.update_data(identity="named")
            await state.set_state(Confess.naming)
            await query.message.answer(
                "Grupta görünecek adı yaz (2-32 karakter). Gerçek adın olmak zorunda değil; "
                "kullanıcı adın ve profilin eklenmez."
            )
        else:
            await state.update_data(identity="anonymous", display_name=None)
            await _send_preview(query.message, state)

    @router.message(Confess.naming)
    async def on_name(message: Message, state: FSMContext) -> None:
        if not message.text or message.text.startswith("/"):
            await message.answer("Grupta görünecek adı yazı olarak gönder. Vazgeçmek için /iptal.")
            return
        try:
            name = platform._validated_name(message.text)
            await platform.screen_content(name)
        except ServiceError as exc:
            await message.answer(escape_html(exc.message) + " Tekrar yaz.")
            return
        await state.update_data(display_name=name)
        await _send_preview(message, state)

    async def _send_preview(message: Message, state: FSMContext) -> None:
        from anonim_itiraf.texts import render_preview

        data = await state.get_data()
        if not data.get("group_id"):
            await state.clear()
            await message.answer(EXPIRED_TEXT)
            return
        group = await platform.db.get_group(int(data["group_id"]))
        title = group["title"] if group else "Grup"
        await state.set_state(Confess.confirming)
        await message.answer(
            render_preview(title, data.get("body") or "", data.get("identity") or "anonymous", data.get("display_name")),
            reply_markup=keyboard(
                [[{"text": "✅ Gönder", "callback_data": "cf:yes"}, {"text": "❌ Vazgeç", "callback_data": "cf:no"}]]
            ),
        )

    @router.callback_query(F.data.startswith("cf:"))
    async def on_confirm(query: CallbackQuery, state: FSMContext) -> None:
        if query.message is None or query.from_user is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        data = await state.get_data()
        if not data.get("group_id"):
            sent = data.get("last_sent")
            await query.message.answer(f"Bu itiraf zaten gönderildi ({sent})." if sent else EXPIRED_TEXT)
            await query.answer()
            return
        await freeze(query)
        if query.data == "cf:no":
            await state.clear()
            await query.message.answer("Tamam, itiraf gönderilmedi.", reply_markup=keyboard(start_keyboard()))
            await query.answer()
            return
        await state.clear()
        try:
            result = await platform.submit_confession(
                author_id=query.from_user.id,
                group_id=int(data["group_id"]),
                body=data.get("body") or "",
                identity_mode=data.get("identity") or "anonymous",
                display_name=data.get("display_name"),
                username=query.from_user.username,
                media_kind=data.get("media_kind"),
                media_file_id=data.get("media_file_id"),
                client_key=f"tg-{query.id}",
            )
        except ServiceError as exc:
            await query.message.answer(escape_html(exc.message))
            await query.answer()
            return
        confession = result["confession"]
        await state.set_data({"last_sent": confession["label"]})
        if confession["status"] == "published":
            await query.message.answer(f"İtirafın yayımlandı. {confession['label']}")
        elif confession["status"] == "pending":
            await query.message.answer(f"İtirafın yönetici onayına düştü. {confession['label']}")
        elif confession["status"] == "uncertain":
            await query.message.answer("İtiraf kaydedildi ama Telegram'a iletilemedi. Otomatik tekrar yapılmadı.")
        else:
            await query.message.answer(f"İtirafın alındı. Durum: {escape_html(confession['status'])}")
        await query.answer()

    @router.callback_query(F.data.startswith("a:"))
    async def on_answer(query: CallbackQuery, state: FSMContext) -> None:
        if query.message is None or query.from_user is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        confession_id = int(query.data.split(":", 1)[1])
        try:
            opened = await platform.open_reply_session(query.from_user.id, confession_id)
        except ServiceError as exc:
            await query.message.answer(escape_html(exc.message))
            await query.answer()
            return
        await state.set_state(PrivateReply.waiting)
        await state.update_data(session_id=opened["session_id"])
        await query.message.answer(
            f"İtiraf {opened['number']:04d} için cevabını yaz. 15 dakika içinde tek bir cevap gönderilir. "
            "Cevap grupta anonim yayımlanır."
        )
        await query.answer()

    @router.message(PrivateReply.waiting)
    async def on_private_reply(message: Message, state: FSMContext) -> None:
        if message.from_user is None or not private(message):
            return
        if not message.text or message.text.startswith("/"):
            await message.answer("Cevabını yazı olarak gönder. Vazgeçmek için /iptal.")
            return
        data = await state.get_data()
        try:
            result = await platform.submit_author_reply(
                author_id=message.from_user.id,
                body=message.text,
                username=message.from_user.username,
                session_id=data.get("session_id"),
                client_key=f"tgmsg-{message.chat.id}-{message.message_id}",
            )
        except ServiceError as exc:
            if exc.code in {"conflict", "not_found"}:
                await state.clear()
            await answer_error(message, exc)
            return
        await state.clear()
        if result.get("duplicate"):
            await message.answer("Bu cevap zaten işlendi.")
            return
        await message.answer(escape_html(result.get("message") or "Cevap işlendi."))

    @router.callback_query(F.data.startswith("n:"))
    async def on_mute(query: CallbackQuery) -> None:
        if query.from_user is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        confession_id = int(query.data.split(":", 1)[1])
        try:
            await platform.set_confession_notifications(query.from_user.id, confession_id, False)
        except ServiceError as exc:
            await query.answer(exc.message, show_alert=True)
            return
        await query.answer("Bu itirafın bildirimleri kapatıldı.")

    @router.callback_query(F.data.startswith("r:"))
    async def on_report_button(query: CallbackQuery) -> None:
        if query.message is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        confession_id = query.data.split(":", 1)[1]
        rows = [
            [
                {"text": "Spam", "callback_data": f"rs:{confession_id}:spam"},
                {"text": "Kişisel veri", "callback_data": f"rs:{confession_id}:dox"},
            ],
            [
                {"text": "Taciz", "callback_data": f"rs:{confession_id}:abuse"},
                {"text": "Uygunsuz", "callback_data": f"rs:{confession_id}:rules"},
            ],
        ]
        await query.message.answer("Şikâyet nedeni?", reply_markup=keyboard(rows))
        await query.answer()

    @router.callback_query(F.data.startswith("rs:"))
    async def on_report_reason(query: CallbackQuery) -> None:
        if query.from_user is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        _, confession_id, code = query.data.split(":")
        reasons = {"spam": "Spam", "dox": "Kişisel veri", "abuse": "Taciz veya tehdit", "rules": "Uygunsuz içerik"}
        try:
            created = await platform.create_report(query.from_user.id, int(confession_id), reasons.get(code, "Şikâyet"))
        except ServiceError as exc:
            await query.answer(exc.message, show_alert=True)
            return
        await query.answer("Şikâyetin kaydedildi." if not created["duplicate"] else "Açık şikâyetin zaten var.")

    @router.callback_query(F.data == "adm:pend")
    async def on_pending(query: CallbackQuery) -> None:
        if query.message is None or query.from_user is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        actor = await platform.load_actor(query.from_user.id)
        try:
            rows = await platform.list_confessions(actor, "pending")
        except ServiceError as exc:
            await query.message.answer(escape_html(exc.message))
            await query.answer()
            return
        if not rows:
            await query.message.answer("Bekleyen itiraf yok.")
            await query.answer()
            return
        for item in rows[:8]:
            buttons = [
                [
                    {"text": "✅ Paylaş", "callback_data": f"ok:{item['id']}"},
                    {"text": "❌ Paylaşma", "callback_data": f"px:{item['id']}"},
                ]
            ]
            await query.message.answer(
                f"<b>{item['label']}</b>\n{escape_html(item['body'][:500])}",
                reply_markup=keyboard(buttons),
            )
        await query.answer()

    @router.callback_query(F.data == "adm:groups")
    async def on_admin_groups(query: CallbackQuery) -> None:
        if query.message is None or query.from_user is None:
            return
        actor = await platform.load_actor(query.from_user.id)
        try:
            groups = await platform.list_groups(actor)
        except ServiceError as exc:
            await query.message.answer(escape_html(exc.message))
            await query.answer()
            return
        if not groups:
            await query.message.answer("Kayıtlı grup yok.")
        else:
            await query.message.answer("\n".join(escape_html(group["title"]) for group in groups))
        await query.answer()

    @router.callback_query(F.data.startswith("ok:"))
    async def on_ok(query: CallbackQuery) -> None:
        if query.from_user is None or query.data is None or query.message is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        actor = await platform.load_actor(query.from_user.id)
        try:
            result = await platform.approve_confession(actor, int(query.data.split(":", 1)[1]))
        except ServiceError as exc:
            await query.answer(exc.message, show_alert=True)
            return
        note = "Paylaşıldı, gruba düştü."
        if not result.get("author_notified"):
            note += " Yazara özelden haber ulaştırılamadı."
        await query.answer(note)

    @router.callback_query(F.data.startswith("px:"))
    async def on_skip(query: CallbackQuery) -> None:
        if query.from_user is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        actor = await platform.load_actor(query.from_user.id)
        try:
            result = await platform.reject_confession(actor, int(query.data.split(":", 1)[1]), "Yönetici paylaşmadı")
        except ServiceError as exc:
            await query.answer(exc.message, show_alert=True)
            return
        note = "Paylaşılmadı."
        if not result.get("author_notified"):
            note += " Yazara haber ulaştırılamadı."
        await query.answer(note)

    @router.callback_query(F.data.startswith("del:"))
    async def on_delete(query: CallbackQuery) -> None:
        if query.from_user is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        actor = await platform.load_actor(query.from_user.id)
        try:
            result = await platform.delete_confession(actor, int(query.data.split(":", 1)[1]))
        except ServiceError as exc:
            await query.answer(exc.message, show_alert=True)
            return
        await freeze(query)
        await query.answer("Silindi." if result["telegram_deleted"] else "Kayıt silindi ama gruptaki mesaj silinemedi.")

    @router.message(Command("yasak"))
    async def on_banned_words(message: Message, command: CommandObject) -> None:
        if not private(message) or message.from_user is None:
            return
        actor = await platform.load_actor(message.from_user.id)
        if not actor.all_groups:
            await message.answer("Yasaklı kelimeleri yalnızca bot sahibi yönetir.")
            return
        action, _, word = (command.args or "").strip().partition(" ")
        if action.lower() in {"ekle", "sil"} and word.strip():
            try:
                words = await platform.set_banned_word(actor, word, action.lower() == "ekle")
            except ServiceError as exc:
                await answer_error(message, exc)
                return
            await message.answer(f"Liste güncellendi. Toplam {len(words)} kelime.")
            return
        words = await platform.banned_words()
        listed = ", ".join(escape_html(w) for w in words) if words else "henüz eklenen yok"
        await message.answer(
            "<b>Yasaklı kelimeler</b>\n"
            "+18 ve çocuk istismarı kelimeleri zaten yerleşik olarak engelli.\n"
            f"Senin eklediklerin: {listed}\n\n"
            "Eklemek: <code>/yasak ekle kelime</code>\nSilmek: <code>/yasak sil kelime</code>"
        )

    @router.callback_query(F.data.startswith("no:"))
    async def on_no(query: CallbackQuery) -> None:
        if query.message is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        confession_id = query.data.split(":", 1)[1]
        rows = [
            [{"text": reason, "callback_data": f"rj:{confession_id}:{code}"}]
            for code, reason in REJECT_REASONS.items()
        ]
        await query.message.answer("Red gerekçesi?", reply_markup=keyboard(rows))
        await query.answer()

    @router.callback_query(F.data.startswith("rj:"))
    async def on_reject(query: CallbackQuery) -> None:
        if query.from_user is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        _, confession_id, code = query.data.split(":")
        actor = await platform.load_actor(query.from_user.id)
        try:
            result = await platform.reject_confession(actor, int(confession_id), REJECT_REASONS.get(code, "Uygun değil"))
        except ServiceError as exc:
            await query.answer(exc.message, show_alert=True)
            return
        note = "Reddedildi."
        if not result.get("author_notified"):
            note += " Yazara haber ulaştırılamadı."
        await query.answer(note, show_alert=True)

    @router.callback_query(F.data.startswith("gl:"))
    async def on_link(query: CallbackQuery) -> None:
        if query.message is None or query.from_user is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        actor = await platform.load_actor(query.from_user.id)
        try:
            link = await platform.create_group_link(actor, int(query.data.split(":", 1)[1]))
        except ServiceError as exc:
            await query.answer(exc.message, show_alert=True)
            return
        if link["url"]:
            await query.message.answer(f"Grup bağlantısı 7 gün geçerli:\n{escape_html(link['url'])}")
        else:
            await query.message.answer(
                "Bot kullanıcı adı henüz alınamadı. Bağlantı kodu hazır; bot kullanıcı adı belli olunca "
                f"https://t.me/KULLANICIADI?start={escape_html(link['start_payload'])}"
            )
        await query.answer()

    @router.callback_query(F.data.startswith("gt:"))
    async def on_toggle(query: CallbackQuery) -> None:
        if query.from_user is None or query.data is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        group_id = int(query.data.split(":", 1)[1])
        actor = await platform.load_actor(query.from_user.id)
        group = await platform.db.get_group(group_id)
        if group is None:
            await query.answer("Grup bulunamadı.", show_alert=True)
            return
        try:
            updated = await platform.update_group(actor, group_id, {"is_active": not bool(group["is_active"])})
        except ServiceError as exc:
            await query.answer(exc.message, show_alert=True)
            return
        await query.answer("Grup açıldı." if updated["is_active"] else "Grup kapatıldı.")
        if updated["is_active"] and not group["is_active"]:
            try:
                await post_entry(platform, int(group["telegram_chat_id"]), group_id)
            except TelegramError:
                log.warning("Grup giriş mesajı gönderilemedi.")

    @router.callback_query(F.data.startswith("ga:"))
    async def on_group_approve(query: CallbackQuery) -> None:
        if query.from_user is None or query.data is None or query.message is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        actor = await platform.load_actor(query.from_user.id)
        try:
            group = await platform.approve_group(actor, int(query.data.split(":", 1)[1]))
        except ServiceError as exc:
            await query.answer(exc.message, show_alert=True)
            return
        try:
            await post_entry(platform, group["telegram_chat_id"], group["id"])
        except TelegramError:
            await query.answer("Grup açıldı ama gruba mesaj gönderilemedi. Botun mesaj iznine bak.", show_alert=True)
            return
        await query.message.answer(f"{escape_html(group['title'])} onaylandı ve itiraflara açıldı.")
        await query.answer("Onaylandı.")

    @router.callback_query(F.data.startswith("gx:"))
    async def on_group_decline(query: CallbackQuery) -> None:
        if query.from_user is None or query.data is None or query.message is None:
            return
        if not await platform.remember_callback(query.id):
            await query.answer()
            return
        actor = await platform.load_actor(query.from_user.id)
        try:
            await platform.archive_group(actor, int(query.data.split(":", 1)[1]))
        except ServiceError as exc:
            await query.answer(exc.message, show_alert=True)
            return
        await query.message.answer("Grup reddedildi. Bot bu grupta itiraf yayımlamaz.")
        await query.answer("Reddedildi.")

    @router.message(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}), F.reply_to_message)
    async def on_group_reply(message: Message) -> None:
        if message.from_user is None or message.from_user.is_bot or message.reply_to_message is None:
            return
        origin = message.reply_to_message.from_user
        if origin is None or not origin.is_bot:
            return
        if platform.bot_id and origin.id != platform.bot_id:
            return
        body = message.text or message.caption or ""
        if body.startswith("/"):
            return
        if not body.strip():
            body = next(
                (label for attr, label in REPLY_MEDIA_LABELS if getattr(message, attr, None)),
                "",
            )
        await platform.ingest_group_reply(
            chat_id=message.chat.id,
            message_id=message.message_id,
            reply_to_message_id=message.reply_to_message.message_id,
            author_id=message.from_user.id,
            body=body,
        )

    @router.my_chat_member()
    async def on_membership(event: ChatMemberUpdated) -> None:
        if event.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            return
        current = status_value(event.new_chat_member)
        old = status_value(event.old_chat_member)

        if current in {"left", "kicked"}:
            await platform.mark_bot_left(event.chat.id)
            return

        if current == "restricted":
            can_post = bool(getattr(event.new_chat_member, "can_send_messages", False))
        else:
            can_post = current in {"member", "administrator", "creator"}

        added_by = event.from_user.id if event.from_user else None
        was_active = False
        previous = await platform.db.get_group_by_chat(event.chat.id)
        if previous is not None:
            was_active = bool(previous["is_active"]) and not previous["is_archived"] and bool(previous["bot_can_post"])

        is_admin_now = current in {"administrator", "creator"}
        was_admin_before = old in {"administrator", "creator"} or (previous is not None and bool(previous.get("bot_is_admin", 0)))
        is_promoted_to_admin = is_admin_now and not was_admin_before
        is_new_addition = (old in {"left", "kicked"}) or (previous is None)

        result = await platform.register_group_from_telegram(
            event.chat.id,
            event.chat.title or "Adsız grup",
            event.chat.username,
            can_post,
            added_by,
            is_admin_now,
        )

        if not is_new_addition and not is_promoted_to_admin and (result["is_active"] == was_active) and not result["created"]:
            return

        owner = await platform.db.get_owner() or platform.settings.owner_telegram_id

        # 1. Bota yetki ("yt") verildiğinde kurucuyu kullanıcı adı ve ID ile birlikte sahibe bildirme
        if is_promoted_to_admin and owner:
            creator = await _resolve_group_creator(platform, event.chat.id)
            group_link = await _resolve_group_link(platform, event.chat.id, event.chat.username)
            link_display = f'<a href="{escape_html(group_link)}">{escape_html(group_link)}</a>' if group_link.startswith("http") else f"<i>{escape_html(group_link)}</i>"

            promoter = event.from_user
            promoter_who = f"@{promoter.username}" if (promoter and promoter.username) else (promoter.first_name if promoter else "Bilinmiyor")
            promoter_id = str(promoter.id) if promoter else "Bilinmiyor"

            if creator:
                creator_full_name = f"{creator.get('first_name') or ''} {creator.get('last_name') or ''}".strip() or "İsimsiz"
                creator_user = f"@{creator['username']}" if creator.get("username") else "Yok"
                creator_id = str(creator.get("id") or "Bilinmiyor")
                creator_text = (
                    f"• <b>Adı:</b> {escape_html(creator_full_name)}\n"
                    f"• <b>Kullanıcı Adı:</b> {escape_html(creator_user)}\n"
                    f"• <b>ID:</b> <code>{escape_html(creator_id)}</code>"
                )
            else:
                creator_text = "• <i>Kurucu bilgisi alınamadı (Gizli veya kanal kısıtlı).</i>"

            admin_notify = (
                f"👑 <b>Bota Yönetici Yetkisi Verildi!</b>\n\n"
                f"📍 <b>Grup:</b> {escape_html(event.chat.title or 'Adsız grup')}\n"
                f"🆔 <b>Grup ID:</b> <code>{event.chat.id}</code>\n"
                f"🔗 <b>Grup Linki:</b> {link_display}\n\n"
                f"👑 <b>Grup Kurucusu:</b>\n{creator_text}\n\n"
                f"⚡ <b>Yetkiyi Veren:</b> {escape_html(promoter_who)} (ID: <code>{promoter_id}</code>)"
            )
            try:
                await platform.outbound.send_message(owner, admin_notify)
            except TelegramError:
                log.warning("Sahibe yetki bildirimi gönderilemedi.")

        # 2. Bot gruba eklendiğinde sahibe bildirim ve link gönderme
        if is_new_addition and owner:
            group_link = await _resolve_group_link(platform, event.chat.id, event.chat.username)
            link_display = f'<a href="{escape_html(group_link)}">{escape_html(group_link)}</a>' if group_link.startswith("http") else f"<i>{escape_html(group_link)}</i>"

            adder = event.from_user
            adder_name = f"{adder.first_name or ''} {adder.last_name or ''}".strip() if adder else "Bilinmiyor"
            adder_user = f"@{adder.username}" if (adder and adder.username) else "Yok"
            adder_id = str(adder.id) if adder else "Bilinmiyor"
            status_desc = "👑 Yönetici" if is_admin_now else ("✉️ Normal Üye" if can_post else "⚠️ Mesaj İzni Yok")

            buttons = None
            approval_note = ""
            if result["needs_approval"] and can_post:
                approval_note = "\n\n⏳ <i>Grup onay bekliyor. Aşağıdan onaylayabilir veya reddedebilirsiniz:</i>"
                buttons = [[
                    {"text": "Onayla", "callback_data": f"ga:{result['id']}"},
                    {"text": "Reddet", "callback_data": f"gx:{result['id']}"},
                ]]
            elif result["is_active"]:
                approval_note = "\n\n✅ <i>Grup onaylandı ve itiraflara açıldı.</i>"

            add_notify = (
                f"📢 <b>Bot Yeni Bir Gruba Eklendi!</b>\n\n"
                f"📍 <b>Grup Adı:</b> {escape_html(event.chat.title or 'Adsız grup')}\n"
                f"🆔 <b>Grup ID:</b> <code>{event.chat.id}</code>\n"
                f"🔗 <b>Grup Linki:</b> {link_display}\n\n"
                f"👤 <b>Ekleyen Kişi:</b>\n"
                f"• <b>Adı:</b> {escape_html(adder_name)}\n"
                f"• <b>Kullanıcı Adı:</b> {escape_html(adder_user)}\n"
                f"• <b>ID:</b> <code>{adder_id}</code>\n\n"
                f"⚙️ <b>Bot Durumu:</b> {status_desc}"
                f"{approval_note}"
            )
            try:
                await platform.outbound.send_message(owner, add_notify, buttons=buttons)
            except TelegramError:
                log.warning("Sahibe grup eklenme bildirimi gönderilemedi.")

        # 3. Gruba gönderilecek mesajlar
        try:
            if result["is_active"]:
                await post_entry(platform, event.chat.id, result["id"])
            elif not can_post:
                await platform.outbound.send_message(
                    event.chat.id,
                    "Anonim İtiraf Botu kaydedildi ama bu grupta mesaj iznim yok. Beni yönetici yap.",
                )
            elif result["needs_approval"]:
                await platform.outbound.send_message(
                    event.chat.id,
                    "Anonim İtiraf Botu eklendi. İtiraflar bot sahibi onaylayınca açılır.",
                )
        except TelegramError:
            log.warning("Grup mesajı gönderilemedi.")

    @router.message(F.chat.type == ChatType.PRIVATE)
    async def on_anything(message: Message, state: FSMContext) -> None:
        if message.from_user is None:
            return
        current = await state.get_state()
        if current == Confess.confirming.state:
            await message.answer(
                "Önizlemenin altındaki ✅ Gönder ya da ❌ Vazgeç düğmesine bas. "
                "Metni değiştirmek için /iptal yazıp baştan başla."
            )
            return
        if current == Confess.choosing.state:
            await message.answer(
                "Önce aşağıdan nasıl görüneceğini seç. Metni değiştirmek için /iptal yazıp baştan başla.",
                reply_markup=keyboard(IDENTITY_BUTTONS),
            )
            return
        text = (message.text or "").strip()
        if text.startswith("/"):
            await message.answer("Bu komutu tanımıyorum. Aşağıdan seç.", reply_markup=keyboard(start_keyboard()))
            return
        if len(text) >= DRAFT_MIN_LENGTH:
            await message.answer(
                "Bunu itiraf olarak kaydettim. Göndermeden önce önizleme gösteririm; istemiyorsan /iptal yaz."
            )
            await ask_group(message, state, draft=text)
            return
        await message.answer(
            "Ne yapmak istediğini anlamadım. İtiraf göndermek için “Başla” düğmesine bas.",
            reply_markup=keyboard(start_keyboard()),
        )

    return dispatcher


async def _heartbeat() -> None:
    while True:
        try:
            write_heartbeat("bot")
        except Exception:
            log.warning("Bot nabzı yazılamadı")
        await asyncio.sleep(15)


async def apply_menus(platform: Platform, applied: dict | None) -> dict:
    owner, admins = await platform.command_audience()
    url = mini_app_url(platform.settings)
    wanted = {"owner": owner, "url": url, "admins": frozenset(admins)}
    if applied is not None and all(applied.get(key) == value for key, value in wanted.items()):
        return applied
    if applied is None:
        stored = await platform.db.get_setting("command_chats")
        applied = {"owner": None, "url": "", "admins": frozenset(), "chats": set(json.loads(stored) if stored else [])}
    chats = set(admins) | ({owner} if owner else set())
    outbound = platform.outbound
    for chat in set(applied["chats"]) - chats:
        await outbound.set_my_commands(PUBLIC_COMMANDS, chat)
        await outbound.reset_menu_button(chat)
    for chat in set(admins) - set(applied["admins"]):
        await outbound.set_my_commands(ADMIN_COMMANDS, chat)
        await outbound.reset_menu_button(chat)
    if owner and (owner != applied["owner"] or url != applied["url"]):
        await outbound.set_my_commands(COMMANDS, owner)
        if url:
            await outbound.set_menu_button("Panel", url, owner)
        else:
            await outbound.reset_menu_button(owner)
    await platform.db.set_setting("command_chats", json.dumps(sorted(chats)))
    if url:
        await platform.db.set_setting("mini_app_url", url)
    log.info(
        "Menüler güncellendi: panel %s, yönetim komutu %d kişide",
        "yalnızca sahipte" if owner and url else "kapalı",
        len(chats),
    )
    return {**wanted, "chats": chats}


async def sync_menus(platform: Platform) -> None:
    applied: dict | None = None
    while True:
        try:
            applied = await apply_menus(platform, applied)
        except TelegramError:
            log.warning("Menüler Telegram'a yazılamadı, tekrar denenecek.")
        await asyncio.sleep(20)


async def run() -> None:
    settings = load_settings()
    setup_logging(settings.secrets, "bot", settings.log_level)
    if not settings.bot_token:
        log.error("BOT_TOKEN boş. .env dosyasını doldur.")
        raise SystemExit(1)
    db = Database(settings.database_file)
    await db.connect()
    outbound = build_outbound(settings.bot_token)
    platform = Platform(db, outbound, settings)
    await platform.bootstrap()
    try:
        me = await outbound.get_me()
    except TelegramAuthError:
        log.error("Telegram tokenını reddetti. BotFather'dan yeni token alıp yalnızca .env dosyasına yaz.")
        raise SystemExit(1) from None
    except TelegramError:
        log.error("Telegram'a bağlanılamadı.")
        raise SystemExit(1) from None
    platform.bot_id = int(me["id"])
    platform.bot_username_value = me.get("username") or ""
    if platform.bot_username_value:
        await db.set_setting("bot_username", platform.bot_username_value)
        await db.set_setting("bot_id", str(platform.bot_id))
    try:
        await outbound.delete_webhook()
        await outbound.set_my_commands(PUBLIC_COMMANDS)
        await outbound.set_my_commands(GROUP_COMMANDS, scope="all_group_chats")
        await outbound.reset_menu_button(None)
        if await db.get_owner() is None:
            log.info("Bot sahibi tanımlı değil. Özel sohbette /setup kullan. Kod .env içindeki SETUP_CODE değeridir.")
        bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        dispatcher = build_dispatcher(platform)
        heartbeat = asyncio.create_task(_heartbeat())
        menu = asyncio.create_task(sync_menus(platform))
        try:
            await dispatcher.start_polling(
                bot,
                allowed_updates=["message", "callback_query", "my_chat_member"],
            )
        finally:
            menu.cancel()
            heartbeat.cancel()
            await bot.session.close()
    finally:
        await outbound.close()
        await db.close()


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
