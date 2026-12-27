import asyncio
import csv
import io
import os

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile

import games

router = Router()
labels = {
    "ready": "Ожидает отправки",
    "sending": "Проверить отправку",
    "check": "Нужна сверка",
    "sent": "Отправлен",
    "hold": "Приостановлен",
}


def limit():
    return int(os.getenv("TRAFFIC_GIFT_CAP", "0"))


def reserved(db):
    return db.execute("""SELECT coalesce(sum(price),0) FROM rewards JOIN games ON id=game
    WHERE winner IS NOT NULL OR deadline IS NULL OR deadline>unixepoch() OR (kind IN ('dice','top') AND prompt IS NOT NULL AND closed=0)""").fetchone()[
        0
    ]


def create(db, chat, word, hint, gift, price, balance, kind="word"):
    with db:
        total = reserved(db)
        spent = db.execute(
            "SELECT coalesce(sum(price),0) FROM rewards WHERE state='sent'"
        ).fetchone()[0]
        if price <= 0 or price + total > limit() or price + total - spent > balance:
            raise ValueError("Недостаточно свободного баланса или лимита подарков.")
        gid = games.insert(db, chat, word, None, hint, kind)
        db.execute(
            "INSERT INTO rewards(game,gift,price) VALUES(?,?,?)", (gid, gift, price)
        )
        return gid


async def deliver(bot, db, gid):
    row = db.execute(
        """SELECT gift,price,winner FROM rewards JOIN games ON game=id
    WHERE game=? AND state='ready' AND winner IS NOT NULL""",
        (gid,),
    ).fetchone()
    if not row:
        return
    gift, price, user = row
    try:
        can_send = (
            reserved(db) <= limit()
            and any(
                g.id == gift and g.star_count == price
                for g in (await bot.get_available_gifts()).gifts
            )
            and (await bot.get_my_star_balance()).amount >= price
        )
    except (TelegramAPIError, TimeoutError):
        return
    with db:
        if (
            not db.execute(
                "UPDATE rewards SET state=? WHERE game=? AND state='ready'",
                ("sending" if can_send else "hold", gid),
            ).rowcount
            or not can_send
        ):
            return
    # Фиксируем попытку до обращения к Telegram. После сбоя повтор запрещён.
    try:
        ok = await bot.send_gift(
            user_id=user, gift_id=gift, text=f"Солик · победа в игре №{gid}"
        )
    except (TelegramAPIError, TimeoutError):
        ok = False
    with db:
        db.execute(
            "UPDATE rewards SET state=? WHERE game=?", ("sent" if ok else "check", gid)
        )


async def worker(bot, net):
    db = net.db
    while True:
        for (gid,) in db.execute("""SELECT game FROM rewards JOIN games ON id=game
          WHERE winner IS NOT NULL AND state='ready' ORDER BY game LIMIT 30""").fetchall():
            await deliver(bot, db, gid)
            await asyncio.sleep(1)
        await asyncio.sleep(5)


def template(db):
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["chat", "word", "code", "hint"])
    for (chat,) in db.execute("""WITH upcoming AS (
        SELECT s.chat,row_number() OVER(PARTITION BY s.chat ORDER BY start) pos,start
        FROM slots s JOIN planned ON slot=s.id WHERE start>unixepoch() AND state='waiting')
        SELECT chat FROM upcoming u WHERE pos>(SELECT count(*) FROM games WHERE chat=u.chat AND deadline IS NULL)
        ORDER BY start"""):
        writer.writerow([chat, "", "", ""])
    return buf.getvalue().encode("utf-8-sig")


def batch(db, data):
    if len(data) > 512000:
        raise ValueError("Файл больше 500 КБ.")
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter=";", strict=True)
    if next(rows, None) != ["chat", "word", "code", "hint"]:
        raise ValueError("Скачайте шаблон /template")
    count = 0
    with db:
        for n, row in enumerate(rows, 2):
            if not row:
                continue
            if len(row) != 4 or not all(v.strip() for v in row) or n > 1001:
                raise ValueError(f"Проверьте строку {n}. До 1000 полных строк.")
            chat, word, code, hint = map(str.strip, row)
            try:
                games.insert(db, int(chat), word, code, hint)
            except (ValueError, OverflowError):
                raise ValueError(
                    f"Строка {n}. Проверьте чат, слово, подсказку и уникальность кода."
                )
            count += 1
    return count


@router.message(F.chat.type == "private", F.document, F.caption == "/import")
async def upload(message, bot, net, manager):
    if message.from_user.id != manager:
        return
    try:
        if not os.getenv("TRAFFIC_EMOJI"):
            raise ValueError("Подключите TRAFFIC_EMOJI.")
        if (message.document.file_size or 0) > 512000:
            raise ValueError("Файл больше 500 КБ.")
        count = batch(net.db, (await bot.download(message.document)).read())
    except (UnicodeError, csv.Error, TelegramAPIError):
        return await message.answer(
            "Не удалось прочитать файл. Используйте CSV в UTF-8."
        )
    except ValueError as exc:
        return await message.answer(f"{exc} Раунды не добавлены.")
    await message.answer(f"Добавлено раундов · {count}")


@router.message(
    F.chat.type == "private",
    Command("audit", "catalog", "giftgame", "settle", "template", "cancelgame"),
)
async def manage(message, command, bot, net, manager):
    if message.from_user.id != manager:
        return
    db = net.db
    args = (command.args or "").split(maxsplit=3)
    try:
        if command.command == "audit":
            from operations import readiness, stamp

            output = io.StringIO()
            writer = csv.writer(output, delimiter=";")
            writer.writerow(["slot", "chat", "MSK", "status"])
            for sid, chat, at, state in db.execute(
                """SELECT slot,chat,start,state FROM slots JOIN planned ON id=slot WHERE start>=unixepoch()-604800 ORDER BY start"""
            ):
                status = {
                    "sent": "Запущена",
                    "sending": "Проверить отправку",
                    "check": "Проверить отправку",
                }.get(state)
                if not status:
                    import time

                    status = (
                        "Пропущена" if at < time.time() - 60 else readiness(db, sid)
                    )
                writer.writerow([sid, chat, stamp(at), status])
            return await message.answer_document(
                BufferedInputFile(
                    output.getvalue().encode("utf-8-sig"), filename="rotation.csv"
                )
            )
        if command.command == "template":
            return await message.answer_document(
                BufferedInputFile(template(db), filename="solik.csv"),
                caption="Заполните пустые поля и пришлите CSV с подписью /import. Коды должны быть уникальными.",
            )
        if command.command == "cancelgame":
            with db:
                changed = db.execute(
                    "UPDATE games SET deadline=0 WHERE id=? AND deadline IS NULL",
                    (command.args,),
                ).rowcount
            return await message.answer(
                "Раунд отменён." if changed else "Нет такого свободного раунда."
            )
        if command.command == "settle":
            if len(args) != 2 or args[1] not in ("sent", "resume"):
                raise ValueError(
                    "/settle номер sent после сверки или /settle номер resume для приостановленного приза"
                )
            with db:
                changed = db.execute(
                    "UPDATE rewards SET state='sent' WHERE game=? AND state IN ('sending','check','hold')"
                    if args[1] == "sent"
                    else "UPDATE rewards SET state='ready' WHERE game=? AND state='hold'",
                    (args[0],),
                ).rowcount
            return await message.answer(
                "Статус изменён." if changed else "Переход недоступен."
            )
        gifts = (await bot.get_available_gifts()).gifts
        balance = (await bot.get_my_star_balance()).amount
        if command.command == "catalog":
            lines = [
                f"Баланс бота · {balance} ⭐\nЛимит проекта · {limit()} ⭐\nВыдано и зарезервировано · {reserved(db)} ⭐"
            ]
            lines.extend(
                f"{g.sticker.emoji or '🎁'} {g.star_count} ⭐ · {g.id}" for g in gifts
            )
            for i in range(0, len(lines), 60):
                await message.answer("\n".join(lines[i : i + 60]))
            return
        if (
            len(args) != 4
            or not args[0].startswith("-")
            or not args[0][1:].isdecimal()
            or len(args[0]) > 18
        ):
            raise ValueError("/giftgame ID_чата ID_подарка слово подсказка")
        gift = next((g for g in gifts if g.id == args[1]), None)
        if not gift:
            raise ValueError("Выберите подарок из /catalog")
        gid = create(
            db, int(args[0]), args[2], args[3], gift.id, gift.star_count, balance
        )
        result = f"Зарезервировано {gift.star_count} ⭐ · /play {gid}. До запуска отменить через /cancelgame {gid}"
    except TelegramAPIError:
        result = "Не удалось проверить каталог или баланс."
    except ValueError as exc:
        result = str(exc)
    await message.answer(result)
