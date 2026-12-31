"""Per-edition Fragment thumbnails and lazily populated Telegram emoji sets."""

import io, re, asyncio
import aiohttp
from PIL import Image, ImageDraw
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, InputSticker


def render(data):
    with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as img:
        if max(img.size) > 2048:
            raise ValueError()
        tile = img.convert("RGBA").resize((100, 100), Image.Resampling.LANCZOS)
        mask = Image.new("L", tile.size)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, 99, 99), radius=22, fill=255)
        tile.putalpha(mask)
        out = io.BytesIO()
        tile.save(out, "WEBP", quality=94)
        return out.getvalue()


async def thumbnail(slug):
    if not re.fullmatch(r"[a-zA-Z]+-[0-9]+", slug):
        raise ValueError()
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=10)
    ) as session:
        async with session.get(
            "https://nft.fragment.com/gift/" + slug.lower() + ".medium.jpg",
            headers={"User-Agent": "Mozilla/5.0"},
            allow_redirects=False,
        ) as r:
            r.raise_for_status()
            buf = bytearray()
            async for chunk in r.content.iter_chunked(65536):
                buf.extend(chunk)
                if len(buf) > 2000000:
                    raise ValueError()
    return await asyncio.to_thread(render, buf)


async def process(bot, db, owner):
    row = db.execute("""SELECT p.slug FROM sol_pool p LEFT JOIN sol_art a ON a.slug=p.slug
    JOIN sol_leases l ON l.item=p.id WHERE p.sale=0 AND l.available AND l.expires>unixepoch()
    AND p.slug NOT LIKE '@%' AND a.emoji IS NULL AND coalesce(a.retry,0)<=unixepoch() LIMIT 1""").fetchone()
    if not row:
        return
    slug = row[0]
    with db:
        db.execute(
            "INSERT OR REPLACE INTO sol_art VALUES(?,NULL,unixepoch()+1800)", row
        )
    data = await thumbnail(slug)
    user = (await bot.me()).username
    file = await bot.upload_sticker_file(
        user_id=owner,
        sticker=BufferedInputFile(data, filename="gift.webp"),
        sticker_format="static",
    )
    sticker = InputSticker(sticker=file.file_id, format="static", emoji_list=["🎁"])
    for n in range(1, 101):
        name = f"SolikNFT{n}_by_{user}"
        try:
            before = (await bot.get_sticker_set(name=name)).stickers
        except TelegramBadRequest as exc:
            if (
                "stickerset_invalid" not in str(exc).lower()
                and "sticker set not found" not in str(exc).lower()
            ):
                raise
            before = []
            await bot.create_new_sticker_set(
                user_id=owner,
                name=name,
                title=f"Солик · NFT {n}",
                stickers=[sticker],
                sticker_type="custom_emoji",
            )
        else:
            if len(before) >= 100:
                continue
            await bot.add_sticker_to_set(user_id=owner, name=name, sticker=sticker)
        after = (await bot.get_sticker_set(name=name)).stickers
        ids = {s.file_unique_id for s in before}
        new = [s for s in after if s.file_unique_id == file.file_unique_id] or [
            s for s in after if s.file_unique_id not in ids
        ]
        if len(new) != 1 or not new[0].custom_emoji_id:
            raise ValueError()
        with db:
            db.execute(
                "UPDATE sol_art SET emoji=? WHERE slug=?",
                (new[0].custom_emoji_id, slug),
            )
        return True
