from __future__ import annotations

from anonim_itiraf.config import Settings
from anonim_itiraf.db import Database
from anonim_itiraf.outbound import FakeOutbound
from anonim_itiraf.services import Platform


def make_settings(path) -> Settings:
    return Settings(
        bot_token="123456:TESTTOKENVALUE",
        setup_code="KOD-TEST",
        session_secret="s" * 40,
        database_path=str(path),
        host="127.0.0.1",
        port=8080,
        mini_app_url="",
        mini_app_owner_only=False,
        tunnel_mode="",
        allow_local_preview=False,
        retention_days=180,
        log_level="WARNING",
        owner_telegram_id=None,
        user_hourly_limit=30,
    )


async def build_platform(tmp_path) -> Platform:
    database = Database(tmp_path / "app.db")
    await database.connect()
    return Platform(database, FakeOutbound(), make_settings(tmp_path / "app.db"))


async def seed_group(platform: Platform, *, chat_id: int = -100123, title: str = "Gençlik", owner_id: int = 1, members: list[int] | None = None) -> int:
    await platform.setup_owner(owner_id, "KOD-TEST", "sahip", "Ada")
    created = await platform.register_group_from_telegram(chat_id, title, "genclik", True, owner_id)
    actor = await platform.load_actor(owner_id)
    for member in members or []:
        platform.outbound.member_status[(chat_id, member)] = "member"
        link = await platform.create_group_link(actor, created["id"])
        await platform.redeem_link(member, link["start_payload"][2:], f"user{member}", "Üye")
    return created["id"]
