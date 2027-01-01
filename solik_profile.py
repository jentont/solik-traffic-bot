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
    key = profile.id, "free-orbit-1"
    if db.execute(
        "SELECT 1 FROM sol_profile_updates WHERE bot=? AND version=?", key
    ).fetchone():
        return
    try:
        with Image.open(Path(__file__).with_name("avatar-orbit.png")) as photo:
            data = BytesIO()
            photo.convert("RGB").save(data, format="JPEG", quality=94)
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
