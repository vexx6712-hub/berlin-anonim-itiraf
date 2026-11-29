from __future__ import annotations

import pytest

from anonim_itiraf.content_filter import BLOCK, OK, REVIEW, screen
from anonim_itiraf.services import ServiceError
from tests.conftest import build_platform, seed_group


@pytest.mark.parametrize(
    "text",
    [
        "porno izledim dün",
        "S3KS istiyorum",
        "seeeks",
        "pedofil biri var",
        "cp satan",
        "çocuk pornosu",
        "18+ içerik atıyorum",
        "onlyfans linkim",
        "15 yaşında kızla sevişmek",
    ],
)
def test_filter_blocks_adult_and_child_abuse(text):
    assert screen(text) == BLOCK


@pytest.mark.parametrize(
    "text",
    [
        "sık sık onu düşünüyorum",
        "trafikte sıkıştım kaldım",
        "seksen yaşındaki dedem",
        "penisilin alerjim var",
        "amin dedim dua ettim",
        "çocukken parka giderdik",
        "onu eve götürdüm",
        "ilkokul öğretmenimi özledim",
        "çocukken yatağımda ağlardım",
        "çocuğumu öptüm uyuttum",
    ],
)
def test_filter_lets_innocent_text_through(text):
    assert screen(text) == OK


def test_child_abuse_victim_story_goes_to_review():
    assert screen("çocukken tacize uğradım, kimseye anlatamadım") == REVIEW


def test_custom_banned_word():
    assert screen("bu adam tam bir kerizdir", banned=["keriz"]) == BLOCK
    assert screen("bu adam tam bir kerizdir") == OK


async def test_blocked_confession_is_refused(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[7])
    with pytest.raises(ServiceError) as caught:
        await platform.submit_confession(author_id=7, group_id=group_id, body="porno linki atıyorum", identity_mode="anonymous")
    assert caught.value.code == "blocked"
    assert not [m for m in platform.outbound.messages if m["chat_id"] == -100123]
    await platform.db.close()


async def test_owner_managed_banned_words_apply(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[7])
    owner = await platform.load_actor(1)
    await platform.set_banned_word(owner, "Keriz", True)
    with pytest.raises(ServiceError):
        await platform.submit_confession(author_id=7, group_id=group_id, body="sen tam bir kerizsin", identity_mode="anonymous")
    with pytest.raises(ServiceError):
        await platform.set_banned_word(await platform.load_actor(7), "kelime", True)
    await platform.db.close()


async def test_media_always_goes_to_admin_with_the_media(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[7])
    owner = await platform.load_actor(1)
    await platform.update_group(owner, group_id, {"allow_photo": True})
    await platform.add_approver(owner, group_id, 500)
    result = await platform.submit_confession(
        author_id=7, group_id=group_id, body="fotoğraflı itiraf", identity_mode="anonymous",
        media_kind="photo", media_file_id="PHOTO1",
    )
    assert result["confession"]["status"] == "pending"
    notes = [m for m in platform.outbound.messages if m["chat_id"] == 500]
    assert notes[0]["kind"] == "photo" and notes[0]["file_id"] == "PHOTO1"
    assert [b["text"] for b in notes[0]["buttons"][0]] == ["✅ Paylaş", "❌ Paylaşma"]
    await platform.db.close()


async def test_group_admin_posts_without_limit_or_approval(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[7])
    owner = await platform.load_actor(1)
    await platform.update_group(owner, group_id, {"publish_mode": "approval", "daily_limit": 1, "hourly_limit": 1})
    await platform.add_approver(owner, group_id, 500)
    for index in range(3):
        result = await platform.submit_confession(
            author_id=500, group_id=group_id, body=f"yönetici itirafı {index}", identity_mode="anonymous",
        )
        assert result["confession"]["status"] == "published"
    await platform.submit_confession(author_id=7, group_id=group_id, body="üye itirafı bir", identity_mode="anonymous")
    with pytest.raises(ServiceError):
        await platform.submit_confession(author_id=7, group_id=group_id, body="üye itirafı iki", identity_mode="anonymous")
    await platform.db.close()


async def test_every_published_confession_reaches_admins_and_can_be_deleted(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[7])
    await platform.add_approver(await platform.load_actor(1), group_id, 500)
    await platform.submit_confession(author_id=7, group_id=group_id, body="otomatik düşen itiraf", identity_mode="anonymous")
    copies = [m for m in platform.outbound.messages if m["chat_id"] in {1, 500}]
    assert {m["chat_id"] for m in copies} == {1, 500}
    assert all("Yayımlandı" in m["text"] and "user7" not in m["text"] for m in copies)
    button = copies[0]["buttons"][0][0]
    assert button["text"] == "🗑 Sil"
    confession_id = int(button["callback_data"].split(":")[1])
    result = await platform.delete_confession(await platform.load_actor(500), confession_id)
    assert result["ok"]
    assert platform.outbound.deleted

    await platform.submit_confession(author_id=500, group_id=group_id, body="yönetici kendi yazdı", identity_mode="anonymous")
    last_copies = [m for m in platform.outbound.messages if "yönetici kendi yazdı" in m["text"] and m["chat_id"] != -100123]
    assert [m["chat_id"] for m in last_copies] == [1]
    await platform.db.close()
