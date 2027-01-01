"""Private support tickets with replies routed to the original bot."""

from html import escape
from aiogram import Router, F
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import InlineKeyboardMarkup, ForceReply
from admin import owner_only, key
import mirrors

router = Router()
busy = set()


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS ticket_routes(ticket INTEGER PRIMARY KEY,bot INTEGER);
    CREATE TABLE IF NOT EXISTS ticket_prompts(bot INTEGER,uid INTEGER,msg INTEGER,ticket INTEGER,expires INTEGER,PRIMARY KEY(bot,uid,msg));
    """)


def kb(*rows):
    from icons import limit_buttons

    return InlineKeyboardMarkup(inline_keyboard=limit_buttons(rows))


async def prompt(msg, db, uid, bid, ticket=0):
    text = (
        f"Ответ на тикет №{ticket}"
        if ticket
        else "Опиши вопрос одним сообщением до 1500 символов. Не отправляй пароли и коды."
    )
    sent = await msg.answer(
        text, reply_markup=ForceReply(input_field_placeholder="Напиши ответ…")
    )
    with db:
        db.execute("DELETE FROM ticket_prompts WHERE expires<unixepoch()")
        db.execute(
            "INSERT INTO ticket_prompts VALUES(?,?,?,?,unixepoch()+900)",
            (bid, uid, sent.message_id, ticket),
        )


async def submit(msg, db, manager, main, body):
    uid = msg.from_user.id
    if not 1 <= len(body) <= 1500:
        return await msg.answer("Вопрос должен содержать от 1 до 1500 символов.")
    with db:
        if db.execute(
            "SELECT 1 FROM tickets WHERE uid=? AND created>unixepoch()-60", (uid,)
        ).fetchone():
            return await msg.answer("Следующий вопрос можно отправить через минуту.")
        ticket = db.execute(
            "INSERT INTO tickets(uid,question) VALUES(?,?)", (uid, body)
        ).lastrowid
        db.execute(
            "INSERT INTO ticket_routes VALUES(?,?)", (ticket, mirrors.current.get())
        )
    name = escape(msg.from_user.full_name)
    try:
        await main.send_message(
            manager,
            f"<b>Новый тикет №{ticket}</b>\n{name} · <code>{uid}</code>\n<blockquote>{escape(body)}</blockquote>",
            parse_mode="HTML",
            reply_markup=kb(
                [key("Ответить", f"tk:answer:{ticket}"), key("Все тикеты", "tk:admin")]
            ),
        )
    except TelegramBadRequest:
        try:
            await main.send_message(
                manager, f"Новый тикет №{ticket} · /tickets\n{body}", parse_mode=None
            )
        except (TelegramAPIError, TimeoutError):
            pass
    except (TelegramAPIError, TimeoutError):
        # The durable inbox still contains the ticket.
        pass
    return await msg.answer(
        f"<b>Тикет №{ticket} открыт</b>\nОтвет придёт в этот чат.",
        parse_mode="HTML",
        reply_markup=kb([key("Мои обращения", "tk:mine")]),
    )


async def respond(msg, db, main, ref, body):
    if not ref.isdecimal() or len(ref) > 18 or not 1 <= len(body.strip()) <= 3000:
        return await msg.answer("Укажи номер и ответ до 3000 символов.")
    ticket = int(ref)
    row = db.execute(
        "SELECT uid,bot FROM tickets LEFT JOIN ticket_routes ON ticket=id WHERE id=? AND reply IS NULL",
        (ticket,),
    ).fetchone()
    if not row or ticket in busy:
        return await msg.answer("Тикет закрыт или ответ уже отправляется.")
    busy.add(ticket)
    try:
        client = mirrors.clients.get(row[1]) if row[1] else main
        if not client:
            return await msg.answer("Зеркало недоступно. Тикет открыт.")
        await client.send_message(
            row[0],
            f"<b>Ответ поддержки · №{ticket}</b>\n<blockquote>{escape(body)}</blockquote>",
            parse_mode="HTML",
            reply_markup=kb([key("Задать вопрос", "tk:new")]),
        )
        with db:
            db.execute("UPDATE tickets SET reply=? WHERE id=?", (body, ticket))
    except TelegramAPIError:
        return await msg.answer("Не удалось доставить ответ. Тикет открыт.")
    finally:
        busy.discard(ticket)
    await msg.answer(f"Ответ отправлен. Тикет №{ticket} закрыт.")


async def inbox(msg, db, uid, admin=False):
    items = db.execute(
        "SELECT id,question,reply FROM tickets WHERE reply IS NULL ORDER BY id LIMIT 10"
        if admin
        else "SELECT id,question,reply FROM tickets WHERE uid=? ORDER BY id DESC LIMIT 10",
        () if admin else (uid,),
    ).fetchall()
    rows = [
        [
            key(
                f"№{i} · {'Открыт' if r is None else 'Закрыт'} · {q[:26]}",
                f"tk:view:{i}",
            )
        ]
        for i, q, r in items
    ]
    rows.append(
        [key("В админку", "adm:home")]
        if admin
        else [key("Создать тикет", "tk:new"), key("В меню", "menu:home")]
    )
    await msg.answer(
        ("<b>Открытые тикеты</b>" if admin else "<b>Мои обращения</b>")
        + ("" if items else "\nПока пусто."),
        reply_markup=kb(*rows),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("tk:"), F.message.chat.type == "private")
async def action(call, net, bot, manager):
    msg = call.message
    admin = owner_only(call, manager) and not mirrors.current.get()
    uid = call.from_user.id
    db = net.db
    _, mode, *args = call.data.split(":")
    if mode in ("admin", "answer") and not admin:
        return await call.answer("Нет доступа")
    await call.answer()
    if mode == "new":
        return await prompt(msg, db, uid, bot.id)
    if mode in {"admin", "mine"}:
        return await inbox(msg, db, uid, mode == "admin")
    if not args:
        return
    row = db.execute(
        "SELECT id,question,reply FROM tickets WHERE id=? AND (uid=? OR ?)",
        (args[0], uid, admin),
    ).fetchone()
    if not row:
        return
    i, q, r = row
    if mode == "answer" and r is None:
        return await prompt(msg, db, uid, bot.id, i)
    text = f"<b>Тикет №{i}</b>\n<blockquote>{escape(q)}</blockquote>"
    if r:
        text += "\n" + escape(r[:1800])
    rows = [[key("Ответить", f"tk:answer:{i}")]] if admin and r is None else []
    rows.append([key("Назад", "tk:admin" if admin else "tk:mine")])
    await msg.answer(text, parse_mode="HTML", reply_markup=kb(*rows))


@router.message(F.chat.type == "private", F.text, F.reply_to_message)
async def reply(message, net, bot, manager, sponsor_bot=None):
    db = net.db
    with db:
        row = db.execute(
            "DELETE FROM ticket_prompts WHERE bot=? AND uid=? AND msg=? AND expires>unixepoch() RETURNING ticket",
            (bot.id, message.from_user.id, message.reply_to_message.message_id),
        ).fetchone()
    if not row:
        raise SkipHandler()
    if row[0]:
        if owner_only(message, manager) and not mirrors.current.get():
            return await respond(message, db, bot, str(row[0]), message.text.strip())
        return
    return await submit(message, db, manager, sponsor_bot or bot, message.text.strip())
