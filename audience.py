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
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.dispatcher.event.bases import SkipHandler

import mailing, mirrors

router = Router()


def setup(db):
    mirrors.setup(db)
    mailing.setup(db)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS audience(uid INTEGER PRIMARY KEY, first_seen INTEGER, last_seen INTEGER,
      blocked INTEGER DEFAULT 0, muted INTEGER DEFAULT 0);
    INSERT OR IGNORE INTO audience(uid) SELECT uid FROM sol_people WHERE uid>0 AND NOT EXISTS(SELECT 1 FROM child_users c WHERE c.uid=sol_people.uid);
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
                "INSERT OR REPLACE INTO profiles VALUES(?,?)",
                (u.id, getattr(u, "full_name", "—")),
            )
            if mirrors.current.get():
                db.execute(
                    "INSERT INTO child_users(bot,uid) VALUES(?,?) ON CONFLICT(bot,uid) DO UPDATE SET blocked=0",
                    (mirrors.current.get(), u.id),
                )
            else:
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
          AND EXISTS(SELECT 1 FROM mail_snapshot WHERE job=broadcasts.id AND auto IS NULL) AND created>unixepoch()-1800 AND NOT EXISTS(SELECT 1 FROM broadcasts WHERE state='running')""",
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
            if mirrors.current.get():
                db.execute(
                    "UPDATE child_users SET muted=? WHERE bot=? AND uid=?",
                    (mode == "off", mirrors.current.get(), uid),
                )
            else:
                db.execute(
                    "UPDATE audience SET muted=? WHERE uid=?", (mode == "off", uid)
                )
        await call.answer()
        if mode == "off":
            return await msg.answer(
                "Рассылка отключена.",
                reply_markup=keyboard([("Включить рассылку", "aud:on")]),
            )
        return await msg.answer("Рассылка включена.")
    if uid != manager or mirrors.current.get():
        return await call.answer("Только для владельца", show_alert=True)
    await call.answer()
    if mode == "stats":
        return await msg.answer(
            stats(db, manager),
            reply_markup=keyboard(
                [("Обновить", "aud:stats"), ("Рассылка", "aud:mail")], back
            ),
        )
    if mode == "schedule" and args and args[0].isdigit():
        ok = mailing.schedule(db, uid, int(args[0]))
        return await msg.answer(
            "Авторассылка включена." if ok else "Черновик устарел.",
            reply_markup=keyboard([("Расписание", "mail:auto")]),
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
            job = db.execute(
                "INSERT INTO broadcasts(owner,prompt,state) VALUES(?,?,'waiting')",
                (uid, prompt.message_id),
            ).lastrowid
        if not mailing.snapshot(db, job, uid, args[0] if args else "main"):
            with db:
                db.execute("UPDATE broadcasts SET state='cancelled' WHERE id=?", (job,))
            return await msg.answer("Сначала выбери активные зеркала.")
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
                db.execute(
                    "DELETE FROM mail_children WHERE job=? AND state='pending' AND EXISTS(SELECT 1 FROM broadcasts WHERE id=? AND owner=? AND state='cancelled')",
                    (job, job, uid),
                )
    text = "Рассылка · личные чаты\nТекст, фото или видео с подписью. Отправка только после подтверждения."
    rows = [
        [("Разослать сейчас", "aud:new"), ("Авторассылка", "mail:auto")],
        [("Кнопки", "mail:buttons"), ("Рассылка по зеркалам", "mail:mirrors")],
    ]
    recent = db.execute(
        "SELECT id,state FROM broadcasts WHERE owner=? ORDER BY state='running' DESC,id DESC LIMIT 1",
        (uid,),
    ).fetchone()
    if recent:
        job, state = recent
        counts = dict(
            db.execute(
                "SELECT state,count(*) FROM (SELECT state FROM recipients WHERE job=?1 UNION ALL SELECT state FROM mail_children WHERE job=?1) GROUP BY state",
                (job,),
            )
        )
        label = {
            "scheduled": "по расписанию",
            "waiting": "жду ответ",
            "draft": "предпросмотр",
            "running": "отправляется",
            "done": "завершена",
            "cancelled": "остановлена",
        }[state]
        text += f"\n\n№{job} · {label}\nДоставлено · {counts.get('sent', 0)}\nВ очереди · {counts.get('pending', 0)}\nОшибок · {counts.get('failed', 0)}\nПропущено · {counts.get('skipped', 0)}\nБез подтверждения · {counts.get('sending', 0)}"
        if state == "running":
            rows = [[("Авторассылка", "mail:auto")]]
        if state in ("waiting", "draft", "running"):
            rows.append([("Остановить", f"aud:cancel:{job}")])
    from admin import render

    await render(msg, text, keyboard(*rows, [("Обновить", "aud:mail")]).inline_keyboard)


@router.message(F.chat.type == "private", F.reply_to_message)
async def draft(message, net, manager, bot):
    db = net.db
    if (
        mirrors.current.get()
        or message.chat.id != manager
        or message.from_user.id != manager
    ):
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
    import json

    raw, targets, auto = db.execute(
        "SELECT buttons,targets,auto FROM mail_snapshot WHERE job=?", (job,)
    ).fetchone()
    buttons = json.loads(raw)
    targets = json.loads(targets)
    try:
        preview = await mailing.preview_copy(bot, manager, message.message_id, buttons)
    except TelegramAPIError:
        return await message.answer(
            "Предпросмотр недоступен. Ответь другим сообщением."
        )
    with db:
        db.execute(
            "UPDATE broadcasts SET preview=?,state='draft' WHERE id=?",
            (preview.message_id, job),
        )
        db.execute(
            "UPDATE mail_snapshot SET buttons=?,payload=? WHERE job=?",
            (
                json.dumps(buttons),
                mailing.payload(message) if targets != [0] else None,
                job,
            ),
        )
        n = mailing.enqueue(db, job, manager, targets)
    rows = (
        [[("Включить по расписанию", f"aud:schedule:{job}")]]
        if auto
        else [[("Отправить", f"aud:send:{job}")]]
        if n
        else []
    )
    scope = (
        "Основной бот"
        if targets == [0]
        else "Зеркала · " + ", ".join(map(str, targets))
    ) + ((" · " + auto + (" МСК" if ":" in auto else " мин.")) if auto else "")
    await message.answer(
        f"{scope}\nПредпросмотр выше · получателей {n} без владельца. Внизу будет кнопка отписки. Подтверждение действует 30 минут с создания.",
        reply_markup=keyboard(*rows, [("Отмена", f"aud:cancel:{job}")]),
    )


async def deliver(bot, db, owner):
    import json, time

    mailing.tick(db, owner, int(time.time()))
    child = db.execute(
        """SELECT r.job,r.bot,r.uid,u.blocked OR u.muted OR NOT m.enabled,s.buttons,s.payload
        FROM mail_children r JOIN child_users u USING(bot,uid) JOIN managed_shops m USING(bot)
        JOIN mail_snapshot s USING(job) WHERE r.state='pending' AND m.owner=?1 AND r.job=(SELECT id FROM broadcasts WHERE owner=?1 AND state='running' LIMIT 1) LIMIT 1""",
        (owner,),
    ).fetchone()
    if child:
        return await mailing.child_delivery(bot, db, owner, child)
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
            snapshot = db.execute(
                "SELECT buttons FROM mail_snapshot WHERE job=?", (job,)
            ).fetchone()
            buttons = json.loads(snapshot[0]) if snapshot else []
            copy = dict(chat_id=uid, from_chat_id=owner, message_id=preview)
            try:
                await bot.copy_message(**copy, reply_markup=mailing.markup(buttons))
            except TelegramBadRequest as exc:
                if "emoji" not in exc.message.lower() or not any(
                    b.get("icon_custom_emoji_id") for r in buttons for b in r
                ):
                    raise
                await bot.copy_message(
                    **copy, reply_markup=mailing.markup(buttons, False)
                )
                await mailing.disable_icons(bot, db, job, owner, buttons)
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
