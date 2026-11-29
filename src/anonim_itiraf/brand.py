from __future__ import annotations

import asyncio

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import FSInputFile, InputProfilePhotoStatic

from anonim_itiraf.config import ROOT, load_settings
from anonim_itiraf.texts import BOT_DESCRIPTION, BOT_NAME, BOT_SHORT_DESCRIPTION

AVATAR = ROOT / "assets" / "brand" / "avatar.jpg"


async def apply_brand() -> list[str]:
    settings = load_settings()
    if not settings.bot_token:
        raise SystemExit("BOT_TOKEN boş.")
    bot = Bot(settings.bot_token)
    results: list[str] = []
    steps = [
        ("ad", lambda: bot.set_my_name(name=BOT_NAME)),
        ("açıklama", lambda: bot.set_my_description(description=BOT_DESCRIPTION)),
        ("kısa açıklama", lambda: bot.set_my_short_description(short_description=BOT_SHORT_DESCRIPTION)),
    ]
    if AVATAR.is_file():
        steps.append(
            (
                "profil fotoğrafı",
                lambda: bot.set_my_profile_photo(photo=InputProfilePhotoStatic(photo=FSInputFile(AVATAR))),
            )
        )
    try:
        for label, step in steps:
            try:
                await step()
                results.append(f"{label}: tamam")
            except TelegramAPIError as exc:
                results.append(f"{label}: Telegram reddetti ({exc.message})")
    finally:
        await bot.session.close()
    return results


def main() -> None:
    for line in asyncio.run(apply_brand()):
        print(line)


if __name__ == "__main__":
    main()
