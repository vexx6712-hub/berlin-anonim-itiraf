from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from anonim_itiraf.texts import WELCOME, render_author_reply, render_confession
from tests.conftest import build_platform, seed_group


@pytest.fixture
async def platform(tmp_path):
    app = await build_platform(tmp_path)
    await app.bootstrap()
    yield app
    await app.db.close()


async def test_anonymous_publish_hides_identity_and_named_shows_only_chosen_name(platform):
    group_id = await seed_group(platform, members=[5])
    await platform.db.upsert_user(5, "gizli_kisi", "Ali", None)
    result = await platform.submit_confession(
        author_id=5,
        group_id=group_id,
        body="Bugün çok yoruldum",
        identity_mode="anonymous",
        username="gizli_kisi",
    )
    sent = [m for m in platform.outbound.messages if m["chat_id"] == -100123][-1]
    assert "gizli_kisi" not in sent["text"]
    assert "tg://user" not in sent["text"]
    assert "Ali" not in sent["text"]
    assert "Anonim" in sent["text"]
    assert result["confession"]["status"] == "published"
    named = await platform.submit_confession(
        author_id=5,
        group_id=group_id,
        body="Bunu kendi adımla yazıyorum",
        identity_mode="named",
        display_name="Deniz",
        username="gizli_kisi",
    )
    sent = [m for m in platform.outbound.messages if m["chat_id"] == -100123][-1]
    assert "Deniz" in sent["text"]
    assert "gizli_kisi" not in sent["text"]
    assert named["confession"]["display_name"] == "Deniz"
    assert "author_telegram_id" not in result["confession"]


async def test_approval_mode_waits_and_other_group_stays_automatic(platform):
    owner_group = await seed_group(platform, chat_id=-1001, title="Birinci", members=[5])
    actor = await platform.load_actor(1)
    await platform.update_group(actor, owner_group, {"publish_mode": "approval"})
    second = await platform.register_group_from_telegram(-1002, "İkinci", "ikinci", True, 1)
    platform.outbound.member_status[(-1002, 5)] = "member"
    link = await platform.create_group_link(actor, second["id"])
    await platform.redeem_link(5, link["start_payload"][2:], "gizli_kisi", "Ali")
    pending = await platform.submit_confession(
        author_id=5,
        group_id=owner_group,
        body="Onay bekleyen itiraf",
        identity_mode="anonymous",
        username="gizli_kisi",
    )
    assert pending["confession"]["status"] == "pending"
    assert [m["chat_id"] for m in platform.outbound.messages] == [1]
    assert platform.outbound.messages[0]["buttons"]
    published = await platform.submit_confession(
        author_id=5,
        group_id=second["id"],
        body="Otomatik itiraf",
        identity_mode="anonymous",
        username="gizli_kisi",
    )
    assert published["confession"]["status"] == "published"
    assert any(m["chat_id"] == -1002 and "Otomatik itiraf" in m["text"] for m in platform.outbound.messages)
    owner_copy = platform.outbound.messages[-1]
    assert owner_copy["chat_id"] == 1 and "Yayımlandı" in owner_copy["text"]
    assert "gizli_kisi" not in owner_copy["text"]


async def test_group_reply_notifies_only_author_and_duplicate_update_is_ignored(platform):
    group_id = await seed_group(platform, members=[5, 8])
    await platform.db.upsert_user(8, "yanitci", "Yanıtçı", None)
    created = await platform.submit_confession(
        author_id=5,
        group_id=group_id,
        body="İlk itiraf",
        identity_mode="anonymous",
        username="yazar",
    )
    confession = await platform.db.get_confession(created["confession"]["id"])
    first = await platform.ingest_group_reply(
        chat_id=-100123,
        message_id=50,
        reply_to_message_id=confession["telegram_message_id"],
        author_id=8,
        body="Seni anlıyorum",
    )
    assert first["notified"] is True
    note = platform.outbound.messages[-1]
    assert note["chat_id"] == 5
    assert "yanitci" not in note["text"]
    assert "tg://user" not in note["text"]
    assert "8" not in note["text"]
    assert "Seni anlıyorum" in note["text"]
    again = await platform.ingest_group_reply(
        chat_id=-100123,
        message_id=50,
        reply_to_message_id=confession["telegram_message_id"],
        author_id=8,
        body="Seni anlıyorum",
    )
    assert again["duplicate"] is True
    assert len([item for item in platform.outbound.messages if item["chat_id"] == 5]) == 1
    other = await platform.ingest_group_reply(
        chat_id=-100999,
        message_id=51,
        reply_to_message_id=confession["telegram_message_id"],
        author_id=8,
        body="Yanlış grup",
    )
    assert other["ignored"] is True
    assert len([item for item in platform.outbound.messages if item["chat_id"] == 5]) == 1


async def test_failed_private_delivery_is_not_reported_as_success(platform):
    group_id = await seed_group(platform, members=[5, 8])
    created = await platform.submit_confession(
        author_id=5,
        group_id=group_id,
        body="Sessiz itiraf",
        identity_mode="anonymous",
    )
    confession = await platform.db.get_confession(created["confession"]["id"])
    platform.outbound.fail_ids.add(5)
    result = await platform.ingest_group_reply(
        chat_id=-100123,
        message_id=70,
        reply_to_message_id=confession["telegram_message_id"],
        author_id=8,
        body="Ulaşmayan yanıt",
    )
    assert result["notified"] is False
    reply = await platform.db.get_reply(result["reply_id"])
    assert reply["notification_status"] == "failed"


async def test_author_reply_is_anonymous_in_the_right_group_and_not_duplicated(platform):
    group_id = await seed_group(platform, chat_id=-100555, members=[5])
    await platform.db.upsert_user(5, "yazar_adi", "Yazar", None)
    created = await platform.submit_confession(
        author_id=5,
        group_id=group_id,
        body="Cevap bekliyorum",
        identity_mode="anonymous",
        username="yazar_adi",
    )
    before = len(platform.outbound.messages)
    opened = await platform.open_reply_session(5, created["confession"]["id"])
    sent = await platform.submit_author_reply(
        author_id=5,
        body="Ben de buradayım",
        username="yazar_adi",
        session_id=opened["session_id"],
        client_key="cevap-1",
    )
    assert sent["status"] == "published"
    message = platform.outbound.messages[-1]
    assert message["chat_id"] == -100555
    assert "yazar_adi" not in message["text"]
    assert "Anonim" in message["text"]
    assert message["reply_to"] is not None
    duplicate = await platform.submit_author_reply(
        author_id=5,
        body="Ben de buradayım",
        username="yazar_adi",
        confession_id=created["confession"]["id"],
        client_key="cevap-1",
    )
    assert duplicate["duplicate"] is True
    assert len(platform.outbound.messages) == before + 1


async def test_closed_or_deleted_confession_and_inactive_group_do_not_notify(platform):
    group_id = await seed_group(platform, members=[5, 8])
    created = await platform.submit_confession(author_id=5, group_id=group_id, body="Silinecek", identity_mode="anonymous")
    confession = await platform.db.get_confession(created["confession"]["id"])
    actor = await platform.load_actor(1)
    await platform.delete_confession(actor, confession["id"])
    ignored = await platform.ingest_group_reply(
        chat_id=-100123,
        message_id=80,
        reply_to_message_id=confession["telegram_message_id"],
        author_id=8,
        body="Geç kaldım",
    )
    assert ignored["ignored"] is True
    second = await platform.submit_confession(author_id=5, group_id=group_id, body="Kapanacak grup", identity_mode="anonymous")
    row = await platform.db.get_confession(second["confession"]["id"])
    await platform.update_group(actor, group_id, {"is_active": False})
    inactive = await platform.ingest_group_reply(
        chat_id=-100123,
        message_id=81,
        reply_to_message_id=row["telegram_message_id"],
        author_id=8,
        body="Kapalı gruba yanıt",
    )
    assert inactive["ignored"] is True


async def test_restart_does_not_republish_uncertain_confession(platform):
    group_id = await seed_group(platform, members=[5])
    created = await platform.submit_confession(author_id=5, group_id=group_id, body="Yarım kalan", identity_mode="anonymous")
    confession_id = created["confession"]["id"]

    def work(conn):
        conn.execute(
            "UPDATE confessions SET status='publishing', telegram_message_id=NULL WHERE id=?",
            (confession_id,),
        )

    await platform.db.call(work)
    sent_before = len(platform.outbound.messages)
    await platform.bootstrap()
    row = await platform.db.get_confession(confession_id)
    assert row["status"] == "uncertain"
    assert len(platform.outbound.messages) == sent_before


async def test_group_admin_cannot_cross_groups(platform):
    first = await seed_group(platform, chat_id=-1001, title="Birinci", members=[5])
    actor = await platform.load_actor(1)
    second = await platform.register_group_from_telegram(-1002, "İkinci", None, True, 1)
    await platform.add_admin(actor, 42, "group_admin", [first])
    platform.outbound.member_status[(-1002, 9)] = "member"
    link = await platform.create_group_link(actor, second["id"])
    await platform.redeem_link(9, link["start_payload"][2:], "baska", "Baska")
    created = await platform.submit_confession(author_id=9, group_id=second["id"], body="Gizli ikinci grup", identity_mode="anonymous")
    admin = await platform.load_actor(42)
    visible = await platform.list_confessions(admin, None)
    assert all(item["group_id"] == first for item in visible)
    with pytest.raises(Exception) as raised:
        await platform.confession_detail(admin, created["confession"]["id"])
    assert "Gizli ikinci grup" not in str(raised.value)


async def test_render_contains_no_account_link():
    text = render_confession(42, "<script>", "anonymous", None)
    assert "&lt;script&gt;" in text
    assert "<script>" not in text
    reply = render_author_reply(42, "cevap")
    assert "Anonim" in reply
    assert WELCOME.startswith("Anonim İtiraf Botu’na hoş geldin!")


async def test_retention_clears_old_body(platform):
    group_id = await seed_group(platform, members=[5])
    created = await platform.submit_confession(author_id=5, group_id=group_id, body="Eski sır", identity_mode="anonymous")
    old = (datetime.now(timezone.utc) - timedelta(days=10)).replace(microsecond=0).isoformat()

    def work(conn):
        conn.execute("UPDATE confessions SET created_at=? WHERE id=?", (old, created["confession"]["id"]))

    await platform.db.call(work)
    cleared = await platform.apply_retention(days=7)
    assert cleared == 1
    row = await platform.db.get_confession(created["confession"]["id"])
    assert row["body"] == ""
    assert row["status"] == "deleted"
