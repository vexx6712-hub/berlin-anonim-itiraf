from __future__ import annotations

import pytest

from anonim_itiraf.services import ServiceError
from tests.conftest import build_platform, seed_group


async def approval_group(platform, batch: int) -> int:
    group_id = await seed_group(platform, members=[7, 8, 9])
    owner = await platform.load_actor(1)
    await platform.update_group(
        owner,
        group_id,
        {"publish_mode": "approval", "review_batch": batch, "hourly_limit": 50, "daily_limit": 100},
    )
    return group_id


def review_messages(platform, chat_id: int) -> list[dict]:
    return [m for m in platform.outbound.messages if m["chat_id"] == chat_id and m["buttons"]]


async def test_reviewers_are_notified_when_batch_fills(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await approval_group(platform, batch=3)
    await platform.add_approver(await platform.load_actor(1), group_id, 500)

    for author, body in ((7, "birinci itiraf"), (8, "ikinci itiraf")):
        await platform.submit_confession(author_id=author, group_id=group_id, body=body, identity_mode="anonymous")
    assert review_messages(platform, 1) == []
    assert review_messages(platform, 500) == []

    await platform.submit_confession(author_id=9, group_id=group_id, body="üçüncü itiraf", identity_mode="anonymous")
    owner_notes = review_messages(platform, 1)
    assert len(owner_notes) == 3
    assert len(review_messages(platform, 500)) == 3
    row = owner_notes[0]["buttons"][0]
    assert [button["text"] for button in row] == ["✅ Paylaş", "❌ Paylaşma"]
    assert "birinci itiraf" in owner_notes[0]["text"]
    assert "user7" not in owner_notes[0]["text"]

    pending = await platform.list_confessions(await platform.load_actor(500), "pending")
    first = min(item["id"] for item in pending)
    await platform.approve_confession(await platform.load_actor(500), first)
    published = [m for m in platform.outbound.messages if m["chat_id"] == -100123]
    assert any("birinci itiraf" in m["text"] for m in published)
    edited = [edit for edit in platform.outbound.edits if "Paylaşıldı" in edit[2]]
    assert {edit[0] for edit in edited} == {1, 500}

    second = sorted(item["id"] for item in pending)[1]
    await platform.reject_confession(await platform.load_actor(1), second, "Yönetici paylaşmadı")
    assert any("Paylaşılmadı" in edit[2] for edit in platform.outbound.edits)
    await platform.db.close()


async def test_batch_of_one_notifies_immediately_and_only_once(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await approval_group(platform, batch=1)
    await platform.submit_confession(author_id=7, group_id=group_id, body="hemen bildir", identity_mode="anonymous")
    assert len(review_messages(platform, 1)) == 1
    result = await platform.notify_pending_now(await platform.load_actor(1))
    assert result["sent"] == 0
    assert len(review_messages(platform, 1)) == 1
    await platform.db.close()


async def test_new_group_sends_each_pending_to_approver_at_once(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[7])
    owner = await platform.load_actor(1)
    await platform.update_group(owner, group_id, {"publish_mode": "approval"})
    await platform.add_approver(owner, group_id, 500)
    await platform.submit_confession(author_id=7, group_id=group_id, body="anında gitsin", identity_mode="anonymous")
    notes = review_messages(platform, 500)
    assert len(notes) == 1
    confession_id = int(notes[0]["buttons"][0][0]["callback_data"].split(":")[1])
    await platform.approve_confession(await platform.load_actor(500), confession_id)
    published = [m for m in platform.outbound.messages if m["chat_id"] == -100123 and "anında gitsin" in m["text"]]
    assert platform.outbound.pins == [(-100123, published[0]["message_id"])]
    await platform.db.close()


async def test_publish_survives_missing_pin_rights(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[7])
    platform.outbound.no_pin_ids = {-100123}
    result = await platform.submit_confession(author_id=7, group_id=group_id, body="sabitlenemese de çıksın", identity_mode="anonymous")
    assert result["confession"]["status"] == "published"
    assert getattr(platform.outbound, "pins", []) == []
    await platform.db.close()


async def test_notify_now_sends_before_batch_fills(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await approval_group(platform, batch=15)
    await platform.submit_confession(author_id=7, group_id=group_id, body="bekleyen", identity_mode="anonymous")
    assert review_messages(platform, 1) == []
    result = await platform.notify_pending_now(await platform.load_actor(1))
    assert result["sent"] == 1
    await platform.db.close()


async def test_approver_scope_stays_in_its_group(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await approval_group(platform, batch=1)
    other = await platform.register_group_from_telegram(-100777, "Diğer", None, True, 1)
    await platform.add_approver(await platform.load_actor(1), group_id, 500)
    approvers = await platform.list_approvers(await platform.load_actor(1), group_id)
    assert [a["telegram_id"] for a in approvers] == [500]
    assert await platform.list_approvers(await platform.load_actor(1), other["id"]) == []
    actor = await platform.load_actor(500)
    assert actor.group_ids == {group_id}
    assert not actor.allows("admins.manage", group_id)

    await platform.remove_approver(await platform.load_actor(1), group_id, 500)
    assert (await platform.load_actor(500)).role == "user"
    with pytest.raises(ServiceError):
        await platform.add_approver(await platform.load_actor(1), group_id, 1)
    await platform.db.close()


async def test_hidden_member_list_gives_clear_error_and_known_members_pass(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform)
    link = await platform.entry_link(group_id)
    token = link.split("start=g_", 1)[1]
    platform.outbound.member_status[(-100123, 70)] = "admin_required"
    with pytest.raises(ServiceError) as caught:
        await platform.redeem_link(70, token, None, "Gizli")
    assert "yönetici değil" in caught.value.message
    assert (await platform.db.get_group(group_id))["bot_is_admin"] == 0

    await platform.auto_join(-100123, 70)
    joined = await platform.redeem_link(70, token, None, "Gizli")
    assert joined["id"] == group_id
    await platform.db.close()
