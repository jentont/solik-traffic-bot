import io, re, secrets, logging
from html import escape
from aiogram import Router, F
from aiogram.types import BufferedInputFile, InputSticker
from aiogram.exceptions import TelegramAPIError
from aiogram.dispatcher.event.bases import SkipHandler
from PIL import Image, ImageOps
from admin import owner_only, key, render
import mirrors

router = Router()
COLORS = {
    "default": "Стандартный",
    "primary": "Синий",
    "success": "Зелёный",
    "danger": "Красный",
}
STEPS = {
    "title": "1/4 · Как называется канал или группа?",
    "url": "2/4 · Пришли @username или ссылку t.me. Для закрытой группы или канала пришли ссылку-приглашение.",
    "channel": "Выбери группу или канал для ссылки либо введи отрицательный ID чата. Сверь ID со ссылкой перед подключением.",
    "goal": "3/4 · Сколько уникальных участников нужно? Например, 1000.",
    "style": "4/4 · Выбери цвет кнопки.",
}


async def icon(bot, owner, chat):
    if not chat.photo:
        return None
    try:
        data = await bot.download(chat.photo.small_file_id)
        buffer = io.BytesIO()
        with Image.open(data) as image:
            ImageOps.fit(image.convert("RGBA"), (100, 100)).save(buffer, "PNG")
        name = f"SolikChannels{secrets.token_hex(5)}_by_{(await bot.get_me()).username}"
        sticker = InputSticker(
            sticker=BufferedInputFile(buffer.getvalue(), filename="channel.png"),
            format="static",
            emoji_list=["📢"],
        )
        await bot.create_new_sticker_set(
            user_id=owner,
            name=name,
            title="Солик · Спонсоры",
            sticker_type="custom_emoji",
            stickers=[sticker],
        )
        return (await bot.get_sticker_set(name)).stickers[0].custom_emoji_id
    except (TelegramAPIError, OSError, TimeoutError, ValueError, IndexError) as err:
        logging.warning("Sponsor icon unavailable: %s", type(err).__name__)
        return None


def overview(db, page=0):
    text = "<b>Спонсоры</b>\n<blockquote>500 S за канал или группу один раз. При достижении лимита показ останавливается.</blockquote>\n"
    rows = [[key("Добавить канал или группу", "sp:add")]]
    campaigns = db.execute(
        "SELECT c.*,(SELECT count(*) FROM sponsor_hits h WHERE h.campaign=c.id) AS awarded,(SELECT count(*) FROM sponsor_hits h JOIN sponsor_seen s USING(campaign,uid) WHERE h.campaign=c.id AND joined AND NOT already) AS accepted FROM campaigns c ORDER BY active DESC,id DESC LIMIT 7 OFFSET ?",
        (page * 6,),
    ).fetchall()
    for c in campaigns[:6]:
        status = (
            "завершён"
            if c["used"] >= c["goal"]
            else "активен"
            if c["active"]
            else "пауза"
        )
        text += f"\n<b>{escape(c['title'])}</b> · {status}\n{c['used']} / {c['goal']} · {c['awarded'] * 500} S · ранее подписаны {c['awarded'] - c['used']}"
        if c["requests"]:
            text += f"\nЗаявок {c['used']} · из них вступили {c['accepted']}"
        if c["used"] < c["goal"]:
            op = "pause" if c["active"] else "resume"
            rows.append(
                [
                    key(
                        ("Остановить" if c["active"] else "Возобновить")
                        + " · "
                        + c["title"],
                        f"sp:{op}:{c['id']}",
                    )
                ]
            )
    nav = ([key("‹", f"sp:page:{page - 1}")] if page else []) + (
        [key("›", f"sp:page:{page + 1}")] if len(campaigns) > 6 else []
    )
    if nav:
        rows.append(nav)
    return text, rows


def draft(db, owner):
    return db.execute(
        "SELECT * FROM sponsor_draft WHERE owner=? AND expires>unixepoch()", (owner,)
    ).fetchone()


def change(db, d, step, **fields):
    fields.update(step=step)
    with db:
        if not db.execute(
            "UPDATE sponsor_draft SET "
            + ",".join(k + "=?" for k in fields)
            + " WHERE owner=? AND nonce=? AND step=?",
            (*fields.values(), d["owner"], d["nonce"], d["step"]),
        ).rowcount:
            raise ValueError()
    return draft(db, d["owner"])


def screen(db, d):
    def btn(text, op):
        return key(text, f"sp:{op}:{d['nonce']}")

    step = d["step"]
    text = STEPS.get(step, "")
    rows = []
    if step == "title":
        text += "\nСначала назначь основного бота администратором группы или канала. Для заявок дай право приглашать участников."
    if step == "channel":
        rows = [
            [btn(title, f"chan:{cid}")]
            for cid, title in db.execute(
                "SELECT channel,title FROM sponsor_channels ORDER BY rowid DESC LIMIT 12"
            )
        ]
    if step == "style":
        rows = [
            [
                btn(title, "color:" + k).model_copy(
                    update={"style": None if k == "default" else k}
                )
            ]
            for k, title in COLORS.items()
        ]
    if step == "mode":
        text = "<b>Что засчитывать?</b>\nПодписка — участник уже в группе или канале. Заявка — бот получил запрос по точной ссылке. Telegram может скрыть ссылку другого администратора."
        rows = [
            [btn("Подписку", "mode:member")],
            [btn("Заявку по моей ссылке", "mode:request")],
            [btn("Создать ссылку с заявками", "mode:create")],
        ]
    if step == "confirm":
        text = (
            f"<b>{escape(d['title'])}</b> · {d['channel']}\n{escape(d['url'])}\nЛимит · {d['goal']} · {COLORS[d['style']]}\n"
            + {
                "member": "Подписка",
                "create": "Бот создаст новую ссылку с заявками",
                "request": "Заявка по указанной ссылке",
            }[d["mode"]]
        )
        rows = [[btn("Подключить", "save")]]
    rows.append([key("Отмена", "sp:admin")])
    return text, rows


class SponsorError(ValueError):
    pass


async def channel(bot, cid, mode="member"):
    if isinstance(cid, int) and cid >= 0:
        raise SponsorError("ID группы или канала должен быть отрицательным.")
    try:
        chat = await bot.get_chat(cid)
    except TelegramAPIError as exc:
        raise SponsorError("Чат недоступен. Проверь ID или @username и добавь основного бота в чат.") from exc
    if chat.type not in ("channel", "group", "supergroup"):
        raise SponsorError("Нужен канал, группа или супергруппа.")
    me = await bot.get_chat_member(chat.id, bot.id)
    if me.status != "administrator":
        raise SponsorError("Назначь основного бота администратором этого чата.")
    if mode != "member" and not getattr(me, "can_invite_users", False):
        raise SponsorError("Для заявок дай боту право приглашать участников.")
    return chat


@router.message(F.chat.type == "private", F.text)
async def reply(message, net, bot, manager):
    if not owner_only(message, manager) or mirrors.current.get():
        raise SkipHandler()
    db = net.db
    d = draft(db, manager)
    value = message.text.strip()
    if not d:
        raise SkipHandler()
    if value.startswith("/"):
        with db:
            db.execute(
                "DELETE FROM sponsor_draft WHERE owner=? AND step!='saving'", (manager,)
            )
        if value == "/cancel":
            return await message.answer("Добавление отменено.")
        raise SkipHandler()
    if message.reply_to_message:
        raise SkipHandler()
    try:
        if d["step"] == "title":
            if not 1 <= len(value) <= 45 or "\n" in value:
                raise ValueError()
            d = change(db, d, "url", title=value)
        elif d["step"] == "url":
            slug = re.sub(r"^(?:https?://)?t\.me/|^@", "", value).rstrip("/")
            if re.fullmatch(r"(?:\+|joinchat/)[A-Za-z0-9_-]+", slug):
                d = change(db, d, "channel", url="https://t.me/" + slug)
            elif re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{3,31}", slug):
                chat = await channel(bot, "@" + slug)
                d = change(
                    db, d, "goal", channel=chat.id, url="https://t.me/" + chat.username
                )
            else:
                raise ValueError()
        elif d["step"] == "channel":
            if not re.fullmatch(r"-[1-9][0-9]{0,15}", value):
                raise SponsorError("Введи отрицательный числовой ID группы или канала.")
            chat = await channel(bot, int(value))
            d = change(db, d, "goal", channel=chat.id)
        elif d["step"] == "goal":
            if not value.isdecimal() or not 1 <= int(value) <= 10000000:
                raise ValueError()
            d = change(db, d, "style", goal=int(value))
        else:
            raise SkipHandler()
    except SponsorError as exc:
        return await message.answer(str(exc))
    except (ValueError, TelegramAPIError, TimeoutError):
        return await message.answer(
            "Проверь данные и права бота. " + STEPS.get(d["step"], "")
        )
    return await render(message, *screen(db, d), "sp:admin", False)


@router.callback_query(F.data.startswith("sp:"))
async def click(call, net, bot, manager):
    if not owner_only(call, manager) or mirrors.current.get():
        return await call.answer("Только в основном боте у владельца.")
    await call.answer()
    db = net.db
    _, op, *args = call.data.split(":")
    try:
        if op in ("admin", "page", "pause", "resume", "add"):
            if op != "page":
                with db:
                    if db.execute(
                        "SELECT 1 FROM sponsor_draft WHERE owner=? AND step='saving' AND expires>unixepoch()",
                        (manager,),
                    ).fetchone():
                        return
                    db.execute("DELETE FROM sponsor_draft WHERE owner=?", (manager,))
            if op == "add":
                with db:
                    db.execute(
                        "INSERT INTO sponsor_draft(owner,step,expires,nonce) VALUES(?,'title',unixepoch()+900,?)",
                        (manager, secrets.token_hex(4)),
                    )
                return await render(
                    call.message, *screen(db, draft(db, manager)), "sp:admin"
                )
            if op in ("pause", "resume"):
                row = db.execute(
                    "SELECT * FROM campaigns WHERE id=?", (int(args[0]),)
                ).fetchone()
                if not row:
                    raise ValueError()
                if op == "resume":
                    await channel(
                        bot, row["channel"], "request" if row["requests"] else "member"
                    )
                with db:
                    db.execute(
                        "UPDATE OR IGNORE campaigns SET active=? WHERE id=? AND used<goal",
                        (op == "resume", row["id"]),
                    )
            return await render(
                call.message, *overview(db, int(args[0]) if op == "page" else 0)
            )
        d = draft(db, manager)
        if not d or args[-1] != d["nonce"]:
            raise ValueError()
        if op == "chan" and d["step"] == "channel":
            chat = await channel(bot, int(args[0]))
            d = change(db, d, "goal", channel=chat.id)
        elif op == "color" and d["step"] == "style" and args[0] in COLORS:
            d = change(
                db,
                d,
                "mode" if re.search(r"t.me/(?:\+|joinchat/)", d["url"]) else "confirm",
                style=args[0],
                mode="member",
            )
        elif (
            op == "mode"
            and d["step"] == "mode"
            and args[0] in ("member", "request", "create")
        ):
            d = change(db, d, "confirm", mode=args[0])
        elif op == "save" and d["step"] == "confirm":
            if db.execute(
                "SELECT 1 FROM campaigns WHERE channel=? AND active", (d["channel"],)
            ).fetchone():
                return await render(
                    call.message, "Этот чат уже активен.", [], "sp:admin"
                )
            d = change(db, d, "saving")
            try:
                chat = await channel(bot, d["channel"], d["mode"])
                url = d["url"]
                if d["mode"] == "create":
                    url = (
                        await bot.create_chat_invite_link(
                            chat.id, creates_join_request=True, name="Солик"
                        )
                    ).invite_link
                emoji = await icon(bot, manager, chat)
                with db:
                    db.execute(
                        "INSERT OR IGNORE INTO campaigns(channel,title,url,goal,style,icon,requests) VALUES(?,?,?,?,?,?,?)",
                        (
                            chat.id,
                            d["title"],
                            url,
                            d["goal"],
                            None if d["style"] == "default" else d["style"],
                            emoji,
                            d["mode"] != "member",
                        ),
                    )
                    db.execute("DELETE FROM sponsor_draft WHERE owner=?", (manager,))
            except Exception:
                change(db, d, "confirm")
                raise
            text, rows = overview(db)
            if not emoji:
                text += "\nАватарку не удалось загрузить. Кнопка доступна без неё."
            return await render(call.message, text, rows)
        else:
            raise ValueError()
        return await render(call.message, *screen(db, d), "sp:admin")
    except SponsorError as exc:
        return await render(call.message, str(exc), [], "sp:admin")
    except (ValueError, TelegramAPIError, TimeoutError, IndexError):
        return await render(
            call.message, "Проверь права бота и открой раздел заново.", [], "sp:admin"
        )
