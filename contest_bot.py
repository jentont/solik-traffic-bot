import asyncio
import os
import time
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ReplyParameters
import contests as c
import games
import rewards
from operations import staff

router = Router()


async def observe(handler, event, data):
    if (
        event.chat.type in ("group", "supergroup")
        and event.text
        and len(event.text.strip()) >= 3
        and not event.text.startswith("/")
        and not event.forward_origin
        and not event.sender_chat
        and event.from_user
        and not event.from_user.is_bot
    ):
        db = data["net"].db
        if not staff(db, event.from_user.id, data["manager"]):
            c.note(
                db, event.chat.id, event.from_user.id, int(event.date.timestamp() // 60)
            )
    return await handler(event, data)


@router.message(F.chat.type == "private", Command("contest"))
async def prepare(message, command, bot, net, manager):
    db = net.db
    uid = message.from_user.id
    if not staff(db, uid, manager):
        return
    args = (command.args or "").split(maxsplit=3)
    if (
        len(args) < 3
        or not args[0].startswith("-")
        or not args[0][1:].isdecimal()
        or len(args[0]) > 18
    ):
        return await message.answer(c.GUIDE)
    chat, kind, prize = int(args[0]), args[1], args[2]
    try:
        word, hint = c.details(kind, args[3] if len(args) == 4 else "")
        if prize.startswith("gift:"):
            if uid != manager:
                raise ValueError("Только владелец может резервировать подарки.")
            gift = next(
                (
                    x
                    for x in (await bot.get_available_gifts()).gifts
                    if x.id == prize[5:]
                ),
                None,
            )
            if not gift:
                raise ValueError("Проверь ID через /catalog.")
            balance = (await bot.get_my_star_balance()).amount
            gid = rewards.create(
                db, chat, word, hint, gift.id, gift.star_count, balance, kind
            )
        else:
            if not os.getenv("TRAFFIC_EMOJI"):
                raise ValueError(
                    "Укажи TRAFFIC_EMOJI для промокодов или выбери подарок из /catalog."
                )
            gid = games.prepare(db, chat, word, prize, hint, kind)
    except ValueError as exc:
        return await message.answer(str(exc))
    except TelegramAPIError:
        return await message.answer("Не удалось проверить баланс или подарок.")
    await message.answer(
        f"{c.NAMES[kind]} · №{gid}\n{c.RULES[kind]}\n\nДобавлено в очередь. Ручной запуск в чате /play {gid}"
    )


@router.callback_query(
    F.data.startswith("round:"), F.message.chat.type.in_({"group", "supergroup"})
)
async def hit(call, net, manager, bot):
    uid = call.from_user.id
    if call.from_user.is_bot or staff(net.db, uid, manager):
        return await call.answer("Команда не участвует.")
    parts = call.data.split(":")
    if len(parts) != 3 or not parts[1].isdecimal() or len(parts[1]) > 18:
        return await call.answer("Недоступно")
    msg = call.message
    result, won = c.click(
        net.db, int(parts[1]), msg.chat.id, msg.message_id, uid, parts[2]
    )
    try:
        await call.answer(result, show_alert=True)
    except TelegramAPIError:
        pass
    if won:
        await finish(
            bot,
            msg.chat.id,
            msg.message_id,
            f"🏆 Победитель · {uid}. Приз в разделе «Мои призы».",
        )


async def finish(bot, chat, mid, text):
    try:
        await bot.edit_message_reply_markup(
            chat_id=chat, message_id=mid, reply_markup=None
        )
    except TelegramAPIError:
        pass
    try:
        await bot.send_message(
            chat,
            text,
            reply_parameters=ReplyParameters(
                message_id=mid, allow_sending_without_reply=True
            ),
        )
    except TelegramAPIError:
        pass


async def tick(bot, db, owner):
    now = time.time()
    for gid, chat, mid, nonce in db.execute(
        """SELECT id,chat,prompt,nonce FROM games WHERE reveal<=? AND deadline>? AND prompt IS NOT NULL AND winner IS NULL AND chat IN (SELECT id FROM chats WHERE active)""",
        (now, now),
    ).fetchall():
        try:
            await bot.edit_message_reply_markup(
                chat_id=chat, message_id=mid, reply_markup=c.keyboard(gid, "cat", nonce)
            )
        except TelegramAPIError as exc:
            if "message is not modified" not in str(exc).lower():
                with db:
                    db.execute(
                        "UPDATE games SET reveal=? WHERE id=?", (time.time() + 10, gid)
                    )
                continue
        with db:
            db.execute("UPDATE games SET reveal=NULL WHERE id=?", (gid,))
    for gid, chat, mid, kind in db.execute(
        """SELECT id,chat,prompt,kind FROM games WHERE deadline<=? AND closed=0 AND winner IS NULL AND prompt IS NOT NULL AND chat IN (SELECT id FROM chats WHERE active) ORDER BY deadline LIMIT 30""",
        (now,),
    ).fetchall():
        outcome = c.end(db, gid, owner, now)
        if outcome:
            if kind in ("dice", "cat", "quick"):
                await finish(bot, chat, mid, outcome)
            else:
                try:
                    await bot.send_message(
                        chat,
                        outcome,
                        reply_parameters=ReplyParameters(
                            message_id=mid, allow_sending_without_reply=True
                        ),
                    )
                except TelegramAPIError:
                    pass


async def worker(bot, db, owner):
    cleaned = 0
    while True:
        if time.time() > cleaned:
            with db:
                db.execute(
                    "DELETE FROM activity WHERE minute<?",
                    (int(time.time() // 60) - 10081,),
                )
            cleaned = time.time() + 3600
        await tick(bot, db, owner)
        await asyncio.sleep(1)
