"""One-time profile update for the main Solik bot only."""

from io import BytesIO
from pathlib import Path
from PIL import Image
from aiogram.types import BufferedInputFile, InputProfilePhotoStatic
from aiogram.exceptions import TelegramAPIError

NAME = "Солик | Бесплатные NFT"


async def apply(bot, profile, db):
    if (profile.username or "").lower() != "solikstarsbot":
        return
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS sol_profile_updates(bot INTEGER, version TEXT, PRIMARY KEY(bot,version))"
        )
    desc_key = profile.id, "blue-daily-1"
    if not db.execute(
        "SELECT 1 FROM sol_profile_updates WHERE bot=? AND version=?", desc_key
    ).fetchone():
        try:
            for lang in ("", "ru"):
                await bot.set_my_short_description(
                    short_description="NFT-подарки на 24 часа за S. Подпишись на спонсоров и получи по 500 S за канал. Реклама · @nudick",
                    language_code=lang,
                )
                await bot.set_my_description(
                    description="Привет, я Солик!\n\nЗдесь можно взять NFT-подарок на 24 часа без оплаты деньгами.\n\nПройди капчу, подпишись на каналы спонсоров и нажми «Проверить». За каждый канал ты получишь 500 S один раз.\n\nВыбери NFT в каталоге и подтверди аренду. Нужна помощь? Открой «Помощь» и создай тикет.",
                    language_code=lang,
                )
            with db:
                db.execute(
                    "INSERT OR IGNORE INTO sol_profile_updates VALUES(?,?)", desc_key
                )
        except (TelegramAPIError, TimeoutError) as err:
            print("Solik descriptions unavailable", type(err).__name__, flush=True)
    key = profile.id, "transparent-nft-2"
    if db.execute(
        "SELECT 1 FROM sol_profile_updates WHERE bot=? AND version=?", key
    ).fetchone():
        return
    try:
        with Image.open(Path(__file__).with_name("solik-transparent.png")) as photo:
            data = BytesIO()
            canvas = Image.new("RGB", photo.size, "#090a0d")
            canvas.paste(photo, mask=photo.getchannel('A'))
            canvas.save(data, format='JPEG', quality=94)
        for lang in ("", "ru"):
            await bot.set_my_name(name=NAME, language_code=lang)
        await bot.set_my_profile_photo(
            photo=InputProfilePhotoStatic(
                photo=BufferedInputFile(data.getvalue(), filename="solik.jpg")
            )
        )
    except (OSError, TelegramAPIError, TimeoutError) as err:
        print("Solik profile update failed", type(err).__name__, flush=True)
        return
    with db:
        db.execute("INSERT OR IGNORE INTO sol_profile_updates VALUES(?,?)", key)
    print("Solik profile updated", flush=True)

