from __future__ import annotations

import pytest

from anonim_itiraf.services import ServiceError, group_key
from tests.conftest import build_platform, seed_group


async def test_owner_has_no_limits_and_skips_approval(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[7])
    owner = await platform.load_actor(1)
    await platform.update_group(owner, group_id, {"publish_mode": "approval", "daily_limit": 1, "hourly_limit": 1})

    await platform.submit_confession(author_id=7, group_id=group_id, body="üyenin ilk itirafı", identity_mode="anonymous")
    with pytest.raises(ServiceError):
        await platform.submit_confession(author_id=7, group_id=group_id, body="üyenin ikinci itirafı", identity_mode="anonymous")

    for index in range(5):
        result = await platform.submit_confession(
            author_id=1, group_id=group_id, body=f"sahibin itirafı {index}", identity_mode="anonymous"
        )
        assert result["confession"]["status"] == "published"
    await platform.db.close()


async def test_owner_sees_author_name_and_username(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[7])
    await platform.db.upsert_user(7, "ayse_k", "Ayşe", "Kaya")
    await platform.submit_confession(author_id=7, group_id=group_id, body="kimliğim gizli kalsın", identity_mode="anonymous")

    rows = await platform.list_confessions(await platform.load_actor(1), None)
    assert rows[0]["author"] == {"telegram_id": 7, "username": "ayse_k", "first_name": "Ayşe", "last_name": "Kaya"}
    assert rows[0]["group_title"] == "Gençlik"
    detail = await platform.confession_detail(await platform.load_actor(1), rows[0]["id"])
    assert detail["confession"]["author"]["username"] == "ayse_k"

    published = [m for m in platform.outbound.messages if m["chat_id"] == -100123]
    assert all("ayse" not in m["text"].lower() and "Ayşe" not in m["text"] for m in published)

    await platform.add_approver(await platform.load_actor(1), group_id, 500)
    approver_rows = await platform.list_confessions(await platform.load_actor(500), None)
    assert "author" not in approver_rows[0]
    await platform.db.close()


async def test_reply_to_own_confession_still_notifies(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[7])
    result = await platform.submit_confession(author_id=7, group_id=group_id, body="kendime yanıt deneyeceğim", identity_mode="anonymous")
    confession = await platform.db.get_confession(result["confession"]["id"])
    reply = await platform.ingest_group_reply(
        chat_id=-100123,
        message_id=5000,
        reply_to_message_id=int(confession["telegram_message_id"]),
        author_id=7,
        body="test yanıtı",
    )
    assert reply["notified"] is True
    assert any(m["chat_id"] == 7 and "test yanıtı" in m["text"] for m in platform.outbound.messages)
    await platform.db.close()


def test_group_key_matches_fancy_and_turkish_names():
    assert group_key("𝐎𝐋𝐀𝐘 𝐒𝐎𝐇𝐁𝐄𝐓") == group_key("olay sohbet")
    assert group_key("GENÇLİK") == group_key("gençlik") == group_key("genclik")
    assert group_key("https://t.me/Genclik") == "genclik"
    assert group_key("@genclik") == "genclik"
