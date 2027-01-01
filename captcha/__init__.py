from pathlib import Path
import asyncio, io, random, secrets, time
from PIL import Image, ImageDraw, ImageFont
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    BotCommand,
    BotCommandScopeChat,
    BotCommandScopeAllPrivateChats,
)
from aiogram.exceptions import TelegramAPIError

ROOT = Path(__file__).resolve().parents[1]


def setup(db):
    db.executescript("""
 CREATE TABLE IF NOT EXISTS gate(uid INTEGER PRIMARY KEY,passed INTEGER DEFAULT 0,code TEXT,expires INTEGER DEFAULT 0,errors INTEGER DEFAULT 0,pause INTEGER DEFAULT 0,link TEXT DEFAULT '');
 CREATE TABLE IF NOT EXISTS gate_config(id INTEGER PRIMARY KEY,enabled INTEGER);
 """)
    with db:
        if db.execute("INSERT OR IGNORE INTO gate_config VALUES(1,1)").rowcount:
            db.execute(
                "INSERT OR IGNORE INTO gate(uid,passed) SELECT uid,1 FROM audience"
            )


def enabled(db):
    return bool(db.execute("SELECT enabled FROM gate_config").fetchone()[0])


def allowed(db, uid: int, owner: int) -> bool:
    return (
        uid == owner
        or not enabled(db)
        or bool(
            db.execute("SELECT 1 FROM gate WHERE uid=? AND passed", (uid,)).fetchone()
        )
    )


def challenge(db, uid: int, answer: str = "", link: str = "", refresh: bool = False):
    now = int(time.time())
    with db:
        db.execute("INSERT OR IGNORE INTO gate(uid,link) VALUES(?,?)", (uid, link))
        code, expires, errors, pause, old = db.execute(
            "SELECT code,expires,errors,pause,link FROM gate WHERE uid=?", (uid,)
        ).fetchone()
        if pause > now:
            return "pause", str((pause - now + 59) // 60)
        if link and not old:
            old = link
            db.execute("UPDATE gate SET link=? WHERE uid=?", (link, uid))
        if code and now < expires and answer:
            if answer.strip().upper() == code:
                db.execute(
                    "UPDATE gate SET passed=1,code=NULL,link='' WHERE uid=?", (uid,)
                )
                return "ok", old
            if errors >= 2:
                db.execute(
                    "UPDATE gate SET pause=?,code=NULL,errors=0 WHERE uid=?",
                    (now + 600, uid),
                )
                return "pause", "10"
            db.execute("UPDATE gate SET errors=errors+1 WHERE uid=?", (uid,))
            return "wrong", str(2 - errors)
        if not code or expires <= now or refresh:
            code = "".join(
                secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(5)
            )
            db.execute(
                "UPDATE gate SET code=?,expires=? WHERE uid=?", (code, now + 300, uid)
            )
        return "image", code


def picture(code: str) -> bytes:
    base = Image.open(ROOT / "solik.png").convert("RGB").resize((900, 450))
    draw = ImageDraw.Draw(base)
    draw.rounded_rectangle(
        (47, 125, 578, 335), 38, fill="#eaf4ff", outline="white", width=5
    )
    font = ImageFont.truetype(str(ROOT / "miniapp/Unbounded-Bold.ttf"), 78)
    for i, c in enumerate(code):
        layer = Image.new("RGBA", (122, 144))
        ImageDraw.Draw(layer).text((61, 72), c, font=font, anchor="mm", fill="#11386b")
        layer = layer.rotate(random.randint(-14, 14), resample=Image.Resampling.BICUBIC)
        base.paste(layer, (51 + i * 100, 158 + random.randint(-11, 11)), layer)
    for _ in range(420):
        x, y = random.randint(55, 565), random.randint(139, 320)
        draw.ellipse((x, y, x + 2, y + 2), fill=random.choice(["#84a4c4", "white"]))
    out = io.BytesIO()
    base.save(out, "JPEG", quality=89)
    return out.getvalue()


async def guard(handler, event, data):
    msg = getattr(event, "message", event)
    user = event.from_user
    if (
        not user
        or not msg
        or msg.chat.type != "private"
        or getattr(msg, "successful_payment", None)
    ):
        return await handler(event, data)
    db = data["net"].db
    if not enabled(db):
        with db:
            db.execute(
                "INSERT OR REPLACE INTO gate(uid,passed) VALUES(?,1)", (user.id,)
            )
        return await handler(event, data)
    if allowed(db, user.id, data["manager"]):
        return await handler(event, data)
    cb = msg is not event
    if cb:
        await event.answer()
    text = "" if cb else msg.text or ""
    start = text.split(" ", 1)[0].split("@")[0] == "/start"
    kind, value = challenge(
        db,
        user.id,
        "" if text.startswith("/") else text,
        text.partition(" ")[2] if start else "",
        cb and event.data == "captcha:new",
    )
    if kind == "ok":
        updated = msg.model_copy(
            update={"text": "/start" + (" " + value if value else ""), "entities": None}
        )
        return await handler(updated, data)
    if kind == "pause":
        return await msg.answer(f"Три ошибки. Попробуй через {value} мин.")
    if kind == "wrong":
        return await msg.answer(f"Код не совпал. Осталось попыток · {value}")
    return await msg.answer_photo(
        BufferedInputFile(
            await asyncio.to_thread(picture, value), filename="solik.jpg"
        ),
        caption="Введи 5 символов с картинки. Регистр не важен. Код действует 5 минут.",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Другая картинка", callback_data="captcha:new"
                    )
                ]
            ]
        ),
    )


async def commands(bot, owner: int, private_only=False):
    public = [
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="help", description="Помощь"),
    ]
    for scope, items in [
        (BotCommandScopeAllPrivateChats(), public),
        (
            BotCommandScopeChat(chat_id=owner),
            public + [BotCommand(command="admin", description="Панель владельца")],
        ),
    ]:
        if private_only and isinstance(scope, BotCommandScopeChat):
            continue
        try:
            await bot.set_my_commands(items, scope=scope)
        except TelegramAPIError:
            pass
