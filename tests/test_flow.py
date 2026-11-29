from __future__ import annotations

import itertools
import time
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message, Update

from anonim_itiraf.bot import build_dispatcher
from tests.conftest import build_platform, seed_group

USER = 9
ids = itertools.count(1)


class Session(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[SendMessage] = []

    async def close(self) -> None:
        return None

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, SendMessage):
            self.sent.append(method)
            return Message(
                message_id=1000 + len(self.sent),
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type="private"),
                text=method.text,
            )
        return True

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        if False:
            yield b""


def private(payload: dict) -> Update:
    message = {
        "message_id": next(ids),
        "date": int(time.time()),
        "chat": {"id": USER, "type": "private"},
        "from": {"id": USER, "is_bot": False, "first_name": "Ada", "username": "ada"},
        **payload,
    }
    text = payload.get("text", "")
    if text.startswith("/"):
        message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
    return Update.model_validate({"update_id": next(ids), "message": message})


def press(data: str) -> Update:
    return Update.model_validate(
        {
            "update_id": next(ids),
            "callback_query": {
                "id": f"cb{next(ids)}",
                "chat_instance": "x",
                "data": data,
                "from": {"id": USER, "is_bot": False, "first_name": "Ada"},
                "message": {
                    "message_id": 900,
                    "date": int(time.time()),
                    "chat": {"id": USER, "type": "private"},
                    "text": "önceki",
                },
            },
        }
    )


async def setup(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[USER])
    session = Session()
    bot = Bot(token="123456:TESTTOKENVALUE", session=session)
    return platform, group_id, session, bot, build_dispatcher(platform)


def last(session: Session) -> str:
    return session.sent[-1].text


async def test_typing_a_confession_directly_offers_to_send_it(tmp_path):
    platform, group_id, session, bot, dp = await setup(tmp_path)
    await dp.feed_update(bot, private({"text": "aslında uzun zamandır sana söylemek istediğim bir şey var"}))
    assert "Hangi gruba paylaşmak" in last(session)
    assert session.sent[-1].reply_markup is None
    await dp.feed_update(bot, private({"text": "olmayan grup"}))
    assert "bulamadım" in last(session)
    await dp.feed_update(bot, private({"text": "GENÇLİK"}))
    assert "nasıl görüneceğini seç" in last(session)
    await dp.feed_update(bot, private({"text": "bir şey daha yazdım"}))
    assert "Önce aşağıdan" in last(session)
    await dp.feed_update(bot, press("id:a"))
    preview = session.sent[-1]
    labels = [button.text for row in preview.reply_markup.inline_keyboard for button in row]
    assert labels == ["✅ Gönder", "❌ Vazgeç"]
    await dp.feed_update(bot, private({"text": "tamam"}))
    assert "✅ Gönder ya da ❌ Vazgeç" in last(session)
    await dp.feed_update(bot, press("cf:yes"))
    published = [m for m in platform.outbound.messages if m["chat_id"] == -100123 and "söylemek istediğim" in m["text"]]
    assert len(published) == 1
    await dp.feed_update(bot, press("cf:yes"))
    assert "zaten gönderildi" in last(session)
    published = [m for m in platform.outbound.messages if m["chat_id"] == -100123 and "söylemek istediğim" in m["text"]]
    assert len(published) == 1
    await bot.session.close()
    await platform.db.close()


async def test_wrong_inputs_get_clear_answers(tmp_path):
    platform, group_id, session, bot, dp = await setup(tmp_path)
    await dp.feed_update(bot, private({"text": "selam"}))
    assert "anlamadım" in last(session)
    await dp.feed_update(bot, private({"text": "/bilinmeyen"}))
    assert "tanımıyorum" in last(session)

    await dp.feed_update(bot, press(f"cg:{group_id}"))
    assert "itirafını yaz" in last(session)
    sticker = {"file_id": "s", "file_unique_id": "s", "type": "regular", "width": 1, "height": 1, "is_animated": False, "is_video": False}
    await dp.feed_update(bot, private({"sticker": sticker}))
    assert "gönderemem" in last(session)
    await dp.feed_update(bot, private({"text": "ab"}))
    assert "çok kısa" in last(session)
    await dp.feed_update(bot, private({"text": "x" * 1500}))
    assert "en fazla 1000 karakter" in last(session)
    await dp.feed_update(bot, private({"text": "@ada benim bu arada"}))
    assert "kullanıcı adını" in last(session)

    await dp.feed_update(bot, private({"text": "/iptal"}))
    assert "iptal edildi" in last(session)
    await dp.feed_update(bot, press("id:a"))
    assert "süresi doldu" in last(session)
    await bot.session.close()
    await platform.db.close()


async def test_closed_group_is_refused_before_writing(tmp_path):
    platform, group_id, session, bot, dp = await setup(tmp_path)
    await platform.update_group(await platform.load_actor(1), group_id, {"is_active": False})
    await dp.feed_update(bot, press(f"cg:{group_id}"))
    assert "kapalı" in last(session)
    await dp.feed_update(bot, press("cg:999"))
    assert "artık yok" in last(session)
    await bot.session.close()
    await platform.db.close()


async def test_confess_asks_for_group_name_instead_of_listing(tmp_path):
    platform, group_id, session, bot, dp = await setup(tmp_path)
    await dp.feed_update(bot, private({"text": "/confess"}))
    assert "Hangi gruba paylaşmak" in last(session)
    assert session.sent[-1].reply_markup is None
    await dp.feed_update(bot, private({"text": "@GencLik"}))
    assert "Gençlik</b> grubunu buldum" in session.sent[-2].text
    assert "itirafını yaz" in last(session)
    await bot.session.close()
    await platform.db.close()


async def test_stranger_cannot_post_by_typing_group_name(tmp_path):
    platform, group_id, session, bot, dp = await setup(tmp_path)
    platform.outbound.member_status[(-100123, USER + 1)] = "left"
    await dp.feed_update(bot, private({"text": "/confess", "from": {"id": USER + 1, "is_bot": False, "first_name": "Y"}, "chat": {"id": USER + 1, "type": "private"}}))
    await dp.feed_update(bot, private({"text": "https://t.me/genclik", "from": {"id": USER + 1, "is_bot": False, "first_name": "Y"}, "chat": {"id": USER + 1, "type": "private"}}))
    assert "bağlı değilsin" in last(session)
    await bot.session.close()
    await platform.db.close()


async def test_named_identity_validates_the_name(tmp_path):
    platform, group_id, session, bot, dp = await setup(tmp_path)
    await dp.feed_update(bot, press(f"cg:{group_id}"))
    await dp.feed_update(bot, private({"text": "isimli göndermek istediğim itiraf"}))
    await dp.feed_update(bot, press("id:n"))
    await dp.feed_update(bot, private({"text": "a"}))
    assert "Tekrar yaz" in last(session)
    await dp.feed_update(bot, private({"text": "Gizli Hayran"}))
    assert "Gizli Hayran" in last(session)
    await bot.session.close()
    await platform.db.close()
