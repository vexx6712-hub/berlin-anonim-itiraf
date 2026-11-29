from __future__ import annotations

import time
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message, Update

from anonim_itiraf.bot import (
    ADMIN_COMMANDS,
    COMMANDS,
    GROUP_COMMANDS,
    PUBLIC_COMMANDS,
    apply_menus,
    build_dispatcher,
)
from anonim_itiraf.texts import WELCOME
from tests.conftest import build_platform, seed_group


class CaptureSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[SendMessage] = []

    async def close(self) -> None:
        return None

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, SendMessage):
            self.sent.append(method)
            return Message(
                message_id=len(self.sent),
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type="private"),
                text=method.text,
            )
        raise AssertionError(type(method).__name__)

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        if False:
            yield b""


def private_start(update_id: int, message_id: int) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "message": {
                "message_id": message_id,
                "date": int(time.time()),
                "chat": {"id": 5, "type": "private"},
                "from": {"id": 5, "is_bot": False, "first_name": "Ada"},
                "text": "/start",
                "entities": [{"type": "bot_command", "offset": 0, "length": 6}],
            },
        }
    )


async def test_start_sends_welcome_and_keeps_the_second_one_short(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    session = CaptureSession()
    bot = Bot(token="123456:TESTTOKENVALUE", session=session)
    dispatcher = build_dispatcher(platform)
    await dispatcher.feed_update(bot, private_start(1, 10))
    await dispatcher.feed_update(bot, private_start(2, 11))
    assert WELCOME in session.sent[0].text
    assert "Nasıl çalışır?" in session.sent[0].text
    assert session.sent[1].text == WELCOME
    labels = [button.text for row in session.sent[0].reply_markup.inline_keyboard for button in row]
    assert labels == ["Başla", "Nasıl çalışır?", "Gizlilik ve güvenlik", "Kurallar", "Yardım"]
    await bot.session.close()
    await platform.db.close()


async def test_panel_button_goes_only_to_owner_chat(tmp_path):
    platform = await build_platform(tmp_path)
    platform.settings.mini_app_url = "https://panel.example"
    await platform.bootstrap()
    group_id = await seed_group(platform)
    await platform.add_admin(await platform.load_actor(1), 42, "group_admin", [group_id])
    applied = await apply_menus(platform, None)
    assert applied["owner"] == 1
    assert platform.outbound.menu_buttons == {1: "https://panel.example"}
    assert platform.outbound.chat_commands[1] == COMMANDS
    assert platform.outbound.chat_commands[42] == ADMIN_COMMANDS
    assert "admin" not in [name for name, _ in PUBLIC_COMMANDS]
    assert "setup" not in [name for name, _ in PUBLIC_COMMANDS]
    assert await apply_menus(platform, applied) is applied

    await platform.update_admin(await platform.load_actor(1), 42, None, False, None)
    await apply_menus(platform, applied)
    assert platform.outbound.chat_commands[42] == PUBLIC_COMMANDS
    await platform.db.close()


async def test_removed_admin_loses_commands_after_restart(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform)
    await platform.add_admin(await platform.load_actor(1), 42, "group_admin", [group_id])
    await apply_menus(platform, None)
    await platform.update_admin(await platform.load_actor(1), 42, None, False, None)
    platform.outbound.chat_commands = {}
    await apply_menus(platform, None)
    assert platform.outbound.chat_commands[42] == PUBLIC_COMMANDS
    await platform.db.close()


def membership_update(update_id: int, adder: int, old: str = "left", new: str = "member") -> Update:
    member = {"user": {"id": 4242, "is_bot": True, "first_name": "Bot"}, "status": new}
    if new == "administrator":
        member.update(
            {
                "can_be_edited": False,
                "is_anonymous": False,
                "can_manage_chat": True,
                "can_delete_messages": True,
                "can_manage_video_chats": False,
                "can_restrict_members": True,
                "can_promote_members": False,
                "can_change_info": False,
                "can_invite_users": True,
                "can_post_stories": False,
                "can_edit_stories": False,
                "can_delete_stories": False,
                "can_send_welcome_messages": False,
            }
        )
    return Update.model_validate(
        {
            "update_id": update_id,
            "my_chat_member": {
                "chat": {"id": -100900, "type": "supergroup", "title": "Kampüs"},
                "from": {"id": adder, "is_bot": False, "first_name": "Ekleyen", "username": "ekleyen"},
                "date": int(time.time()),
                "old_chat_member": {"user": {"id": 4242, "is_bot": True, "first_name": "Bot"}, "status": old},
                "new_chat_member": member,
            },
        }
    )


def group_text(update_id: int, user_id: int, text: str) -> Update:
    message: dict = {
        "message_id": 500 + update_id,
        "date": int(time.time()),
        "chat": {"id": -100900, "type": "supergroup", "title": "Kampüs"},
        "from": {"id": user_id, "is_bot": False, "first_name": "Üye"},
        "text": text,
    }
    if text.startswith("/"):
        message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
    return Update.model_validate({"update_id": update_id, "message": message})


async def test_owner_adding_bot_connects_group_automatically(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    await platform.setup_owner(1, "KOD-TEST", "sahip", "Sahip")
    session = CaptureSession()
    bot = Bot(token="123456:TESTTOKENVALUE", session=session)
    dispatcher = build_dispatcher(platform)
    await dispatcher.feed_update(bot, membership_update(1, adder=1))
    group = await platform.db.get_group_by_chat(-100900)
    assert group["is_active"] == 1
    entry = platform.outbound.messages[-1]
    assert entry["chat_id"] == -100900
    link = entry["buttons"][0][0]["url"]
    assert link.startswith("https://t.me/anonim_itiraf_bot?start=g_")

    await dispatcher.feed_update(bot, group_text(2, 77, "merhaba"))
    assert [g["id"] for g in await platform.my_groups(77)] == [group["id"]]
    assert await platform.entry_link(int(group["id"])) == link

    platform.outbound.member_status[(-100900, 88)] = "member"
    joined = await platform.redeem_link(88, link.split("start=g_", 1)[1], None, "Yeni")
    assert joined["id"] == group["id"]
    await bot.session.close()
    await platform.db.close()


async def test_stranger_adding_bot_needs_owner_approval(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    await platform.setup_owner(1, "KOD-TEST", "sahip", "Sahip")
    session = CaptureSession()
    bot = Bot(token="123456:TESTTOKENVALUE", session=session)
    dispatcher = build_dispatcher(platform)
    await dispatcher.feed_update(bot, membership_update(1, adder=55))
    group = await platform.db.get_group_by_chat(-100900)
    assert group["is_active"] == 0
    to_owner = [m for m in platform.outbound.messages if m["chat_id"] == 1]
    assert to_owner and to_owner[-1]["buttons"][0][0]["callback_data"] == f"ga:{group['id']}"
    sent = len(platform.outbound.messages)
    await dispatcher.feed_update(bot, membership_update(2, adder=55, old="member"))
    assert len(platform.outbound.messages) == sent

    approved = await platform.approve_group(await platform.load_actor(1), int(group["id"]))
    assert approved["telegram_chat_id"] == -100900
    assert (await platform.db.get_group(int(group["id"])))["is_active"] == 1
    await bot.session.close()
    await platform.db.close()


async def test_group_admin_adding_bot_gets_that_group_only(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    first = await seed_group(platform)
    await platform.add_admin(await platform.load_actor(1), 42, "group_admin", [first])
    result = await platform.register_group_from_telegram(-100900, "Kampüs", None, True, 42)
    assert result["is_active"] and not result["needs_approval"]
    actor = await platform.load_actor(42)
    assert actor.group_ids == {first, result["id"]}
    moderator = await platform.register_group_from_telegram(-100901, "Başka", None, True, 77)
    assert moderator["needs_approval"]
    await platform.db.close()


async def test_confess_in_private_discovers_groups_user_is_in(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform)
    assert await platform.my_groups(9) == []
    platform.outbound.member_status[(-100123, 9)] = "member"
    await platform.discover_groups(9)
    assert [g["id"] for g in await platform.my_groups(9)] == [group_id]
    await platform.db.close()


async def test_group_commands_are_limited(tmp_path):
    names = [name for name, _ in GROUP_COMMANDS]
    assert names == ["itiraf", "report"]
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    await platform.setup_owner(1, "KOD-TEST", "sahip", "Sahip")
    session = CaptureSession()
    bot = Bot(token="123456:TESTTOKENVALUE", session=session)
    dispatcher = build_dispatcher(platform)
    await dispatcher.feed_update(bot, membership_update(1, adder=1))
    await dispatcher.feed_update(bot, group_text(2, 77, "/itiraf"))
    reply = session.sent[-1]
    assert reply.reply_markup.inline_keyboard[0][0].url.startswith("https://t.me/anonim_itiraf_bot?start=g_")
    await bot.session.close()
    await platform.db.close()


async def test_bot_added_to_group_sends_notification_and_link_to_owner(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    await platform.setup_owner(1, "KOD-TEST", "sahip", "Sahip")
    platform.outbound.invite_links[-100900] = "https://t.me/+AbCdEf123"

    session = CaptureSession()
    bot = Bot(token="123456:TESTTOKENVALUE", session=session)
    dispatcher = build_dispatcher(platform)

    await dispatcher.feed_update(bot, membership_update(1, adder=55, old="left", new="member"))

    owner_messages = [m for m in platform.outbound.messages if m["chat_id"] == 1]
    assert len(owner_messages) >= 1
    add_msg = owner_messages[0]["text"]
    assert "Bot Yeni Bir Gruba Eklendi" in add_msg
    assert "Kampüs" in add_msg
    assert "-100900" in add_msg
    assert "https://t.me/+AbCdEf123" in add_msg
    assert "Ekleyen Kişi" in add_msg
    assert "ekleyen" in add_msg
    assert "55" in add_msg

    await bot.session.close()
    await platform.db.close()


async def test_bot_promoted_to_admin_reports_creator_username_and_id_to_owner(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    await platform.setup_owner(1, "KOD-TEST", "sahip", "Sahip")

    platform.outbound.chat_administrators[-100900] = [
        {
            "status": "creator",
            "user": {
                "id": 999888,
                "is_bot": False,
                "first_name": "Grup",
                "last_name": "Kurucusu",
                "username": "super_kurucu",
            },
        },
        {
            "status": "administrator",
            "user": {"id": 55, "is_bot": False, "first_name": "Yönetici", "username": "admin_user"},
        },
    ]
    platform.outbound.invite_links[-100900] = "https://t.me/+AdminInviteLink"

    session = CaptureSession()
    bot = Bot(token="123456:TESTTOKENVALUE", session=session)
    dispatcher = build_dispatcher(platform)

    await dispatcher.feed_update(bot, membership_update(1, adder=55, old="left", new="member"))
    await dispatcher.feed_update(bot, membership_update(2, adder=55, old="member", new="administrator"))

    owner_messages = [m for m in platform.outbound.messages if m["chat_id"] == 1]
    admin_notifies = [m for m in owner_messages if "Bota Yönetici Yetkisi Verildi" in m["text"]]
    assert len(admin_notifies) == 1
    admin_msg = admin_notifies[0]["text"]

    assert "Kampüs" in admin_msg
    assert "-100900" in admin_msg
    assert "https://t.me/+AdminInviteLink" in admin_msg
    assert "Grup Kurucusu" in admin_msg
    assert "super_kurucu" in admin_msg
    assert "999888" in admin_msg
    assert "Yetkiyi Veren" in admin_msg
    assert "55" in admin_msg

    await bot.session.close()
    await platform.db.close()

