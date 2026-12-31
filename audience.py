"""Private bot audience and owner-confirmed broadcasts."""

import asyncio
import logging
from aiogram import Router, F
from aiogram.types import (
    InlineKeyboardButton as Button,
    InlineKeyboardMarkup,
    ForceReply,
)
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.dispatcher.event.bases import SkipHandler

router = Router()


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS audience(uid INTEGER PRIMARY KEY, first_seen INTEGER, last_seen INTEGER,
      blocked INTEGER DEFAULT 0, muted INTEGER DEFAULT 0);
    INSERT OR IGNORE INTO audience(uid) SELECT uid FROM sol_people WHERE uid>0;
    CREATE TABLE IF NOT EXISTS broadcasts(id INTEGER PRIMARY KEY, owner INTEGER, prompt INTEGER,
      preview INTEGER, state TEXT, created INTEGER DEFAULT(unixepoch()));
    CREATE TABLE IF NOT EXISTS recipients(job INTEGER, uid INTEGER, state TEXT, PRIMARY KEY(job,uid));
    CREATE INDEX IF NOT EXISTS mail_queue ON recipients(state,job,uid);
    """)


async def observe(handler, event, data):
    msg = getattr(event, "message", event)
    u = event.from_user
    if (
        u
        and not u.is_bot
        and msg
        and msg.chat.type == "private"
        and msg.chat.id == u.id
    ):
        db = data["net"].db
        with db:
            db.execute(
                """INSERT INTO audience(uid,first_seen,last_seen) VALUES(?,unixepoch(),unixepoch())
              ON CONFLICT(uid) DO UPDATE SET last_seen=unixepoch(),blocked=0""",
                (u.id,),
            )
    return await handler(event, data)


def stats(db, owner):
    total, eligible, blocked, muted = db.execute(
        "SELECT count(*),count(*) FILTER(WHERE NOT blocked AND NOT muted AND uid!=?),count(*) FILTER(WHERE blocked),count(*) FILTER(WHERE muted) FROM audience",
        (owner,),
    ).fetchone()
    lines = [
        "Пользователи в личных чатах",
        f"Всего · {total}",
        f"Доступны для рассылки · {eligible}",
        f"Заблокировали бота · {blocked}",
        f"Отписались · {muted}",
        "",
        "Период · новые / активные",
    ]
    for days in (1, 7, 30):
        new, active = db.execute(
            "SELECT count(first_seen) FILTER(WHERE first_seen>=unixepoch()-?),count(last_seen) FILTER(WHERE last_seen>=unixepoch()-?) FROM audience",
            (days * 86400, days * 86400),
        ).fetchone()
        lines.append(f"{days} дн. · {new} / {active}")
    return "\n".join(lines) + "\n\nАктивность учитывается с момента обновления."


def keyboard(*rows):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [Button(text=t, callback_data=v) for t, v in row] for row in rows
        ]
    )


back = [("В штаб", "menu:panel")]
unsubscribe = keyboard([("Отключить рассылку", "aud:off")])


def confirm(db, owner, job):
    with db:
        return db.execute(
            """UPDATE broadcasts SET state='running' WHERE id=? AND owner=? AND state='draft'
          AND created>unixepoch()-1800 AND NOT EXISTS(SELECT 1 FROM broadcasts WHERE state='running')""",
            (job, owner),
        ).rowcount


@router.callback_query(F.data.startswith("aud:"), F.message.chat.type == "private")
async def action(call, net, manager):
    db = net.db
    uid = call.from_user.id
    msg = call.message
    _, mode, *args = call.data.split(":")
    if uid != msg.chat.id:
        return await call.answer("Доступ закрыт")
    if mode in ("off", "on"):
        with db:
            db.execute("UPDATE audience SET muted=? WHERE uid=?", (mode == "off", uid))
        await call.answer()
        if mode == "off":
            return await msg.answer(
                "Рассылка отключена.",
                reply_markup=keyboard([("Включить рассылку", "aud:on")]),
            )
        return await msg.answer("Рассылка включена.")
    if uid != manager:
        return await call.answer("Только для владельца", show_alert=True)
    await call.answer()
    if mode == "stats":
        return await msg.answer(
            stats(db, manager),
            reply_markup=keyboard(
                [("Обновить", "aud:stats"), ("Рассылка", "aud:mail")], back
            ),
        )
    if mode == "new":
        prompt = await msg.answer(
            "Ответь на это сообщение текстом, фото или видео. Сначала покажу предпросмотр. Для отмены отправь /cancel ответом.",
            reply_markup=ForceReply(selective=True),
        )
        with db:
            db.execute(
                "UPDATE broadcasts SET state='cancelled' WHERE owner=? AND state IN ('waiting','draft')",
                (uid,),
            )
            db.execute(
                "DELETE FROM recipients WHERE state='pending' AND job IN (SELECT id FROM broadcasts WHERE owner=? AND state='cancelled')",
                (uid,),
            )
            db.execute(
                "INSERT INTO broadcasts(owner,prompt,state) VALUES(?,?,'waiting')",
                (uid, prompt.message_id),
            )
        return
    if args and args[0].isdigit() and len(args[0]) < 19:
        job = int(args[0])
        if mode == "send" and not confirm(db, uid, job):
            return await msg.answer(
                "Черновик устарел, уже обработан или идёт другая рассылка.",
                reply_markup=keyboard([("Статус", "aud:mail")], back),
            )
        if mode == "cancel":
            with db:
                db.execute(
                    "UPDATE broadcasts SET state='cancelled' WHERE id=? AND owner=? AND state IN ('waiting','draft','running')",
                    (job, uid),
                )
                db.execute(
                    "DELETE FROM recipients WHERE job=? AND state='pending' AND EXISTS(SELECT 1 FROM broadcasts WHERE id=? AND state='cancelled')",
                    (job, job),
                )
    text = "Рассылка · личные чаты\nТекст, фото или видео с подписью. Отправка только после подтверждения."
    rows = [[("Создать", "aud:new")]]
    recent = db.execute(
        "SELECT id,state FROM broadcasts WHERE owner=? ORDER BY state='running' DESC,id DESC LIMIT 1",
        (uid,),
    ).fetchone()
    if recent:
        job, state = recent
        counts = dict(
            db.execute(
                "SELECT state,count(*) FROM recipients WHERE job=? GROUP BY state",
                (job,),
            )
        )
        label = {
            "waiting": "жду ответ",
            "draft": "предпросмотр",
            "running": "отправляется",
            "done": "завершена",
            "cancelled": "остановлена",
        }[state]
        text += f"\n\n№{job} · {label}\nДоставлено · {counts.get('sent', 0)}\nВ очереди · {counts.get('pending', 0)}\nОшибок · {counts.get('failed', 0)}\nПропущено · {counts.get('skipped', 0)}\nБез подтверждения · {counts.get('sending', 0)}"
        if state == "running":
            rows = []
        if state in ("waiting", "draft", "running"):
            rows.append([("Остановить", f"aud:cancel:{job}")])
    await msg.answer(
        text, reply_markup=keyboard(*rows, [("Обновить", "aud:mail")], back)
    )


@router.message(F.chat.type == "private", F.reply_to_message)
async def draft(message, net, manager, bot):
    db = net.db
    if message.chat.id != manager or message.from_user.id != manager:
        raise SkipHandler()
    row = db.execute(
        "SELECT id FROM broadcasts WHERE owner=? AND prompt=? AND state='waiting' AND created>unixepoch()-1800",
        (manager, message.reply_to_message.message_id),
    ).fetchone()
    if not row:
        raise SkipHandler()
    job = row[0]
    if message.text == "/cancel":
        with db:
            db.execute("UPDATE broadcasts SET state='cancelled' WHERE id=?", (job,))
        return await message.answer("Отменено.")
    if message.media_group_id or not (message.text or message.photo or message.video):
        return await message.answer("Ответь одним сообщением без альбома.")
    try:
        preview = await bot.copy_message(
            chat_id=manager, from_chat_id=manager, message_id=message.message_id
        )
    except TelegramAPIError:
        return await message.answer(
            "Предпросмотр недоступен. Ответь другим сообщением."
        )
    with db:
        db.execute(
            "UPDATE broadcasts SET preview=?,state='draft' WHERE id=?",
            (preview.message_id, job),
        )
        n = db.execute(
            "INSERT INTO recipients SELECT ?,uid,'pending' FROM audience WHERE NOT blocked AND NOT muted AND uid!=?",
            (job, manager),
        ).rowcount
    rows = [[("Отправить", f"aud:send:{job}")]] if n else []
    await message.answer(
        f"Предпросмотр выше · получателей {n} без владельца. Внизу будет кнопка отписки. Подтверждение действует 30 минут с создания.",
        reply_markup=keyboard(*rows, [("Отмена", f"aud:cancel:{job}")]),
    )


async def deliver(bot, db, owner):
    with db:
        row = db.execute(
            """SELECT b.id,b.preview,r.uid,a.muted OR a.blocked FROM recipients r
          JOIN broadcasts b ON b.id=r.job JOIN audience a ON a.uid=r.uid
          WHERE r.state='pending' AND r.job=(SELECT id FROM broadcasts WHERE state='running' AND owner=? LIMIT 1) ORDER BY r.uid LIMIT 1""",
            (owner,),
        ).fetchone()
        if not row:
            db.execute(
                "UPDATE broadcasts SET state='done' WHERE owner=? AND state='running'",
                (owner,),
            )
            return 1
        job, preview, uid, skip = row
        if not db.execute(
            "UPDATE recipients SET state='sending' WHERE job=? AND uid=? AND state='pending'",
            (job, uid),
        ).rowcount:
            return 0.1
    state = "skipped"
    delay = 0.07
    if not skip:
        try:
            await bot.copy_message(
                chat_id=uid,
                from_chat_id=owner,
                message_id=preview,
                reply_markup=unsubscribe,
            )
            state = "sent"
        except TelegramRetryAfter as e:
            state = "pending"
            delay = e.retry_after + 1
        except TelegramForbiddenError:
            state = "failed"
            with db:
                db.execute("UPDATE audience SET blocked=1 WHERE uid=?", (uid,))
        except TelegramAPIError:
            state = "failed"
    with db:
        db.execute(
            "UPDATE recipients SET state=? WHERE job=? AND uid=?", (state, job, uid)
        )
    return delay


async def worker(bot, db, owner):
    while True:
        try:
            await asyncio.sleep(await deliver(bot, db, owner))
        except Exception:
            logging.exception("Broadcast delivery failed")
            await asyncio.sleep(5)
