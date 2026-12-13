from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).with_name(".env"), encoding="utf-8-sig")
import checkout
import rewards
import rotation
import partners
import forms
from icons import publish
from icons import premium_button
import operations
from aiogram.types import FSInputFile
import asyncio
import os

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardMarkup, Message

from network import Network
from menu import router, menu, destination
import games

dp = Dispatcher()


def button(label, url):
    return InlineKeyboardMarkup(inline_keyboard=[[premium_button(text=label, url=url)]])


def number(value):
    if not value.removeprefix("-").isdecimal() or len(value) > 18:
        raise ValueError("Проверьте номер или ID чата.")
    return int(value)


@dp.message(Command("whitepack"))
async def whitepack(message: Message, bot: Bot, manager: int, username: str):
    if message.chat.type == "private" and message.from_user.id == manager:
        try:
            url = await publish(bot, manager, username)
            await message.answer(
                "Адаптивные иконки подключены. Откройте /start\n" + url
            )
        except (TelegramAPIError, ValueError) as exc:
            await message.answer(f"Ошибка набора — {exc}")


@dp.chat_member()
async def track(event, net: Network):
    def present(member):
        return member.status in ("member", "administrator", "creator") or getattr(
            member, "is_member", False
        )

    old, new = event.old_chat_member, event.new_chat_member
    if not new.user.is_bot and present(old) != present(new):
        net.member(
            event.chat.id, new.user.id, present(new), int(event.date.timestamp())
        )


@dp.my_chat_member()
async def membership(event, net: Network):
    if event.new_chat_member.status not in ("administrator", "creator"):
        net.pause(event.chat.id)


@dp.message(
    Command(
        "start",
        "autoplay",
        "connect",
        "pause",
        "draft",
        "show",
        "post",
        "report",
        "stop",
        "word",
        "play",
        "services",
        "stats",
        "pilot",
    )
)
async def handle(
    message: Message,
    command: CommandObject,
    bot: Bot,
    net: Network,
    manager: int,
    username: str,
):
    cmd, args = command.command, (command.args or "").strip()
    if not message.from_user or message.sender_chat or message.from_user.is_bot:
        return
    uid, cid = message.from_user.id, message.chat.id
    try:
        if message.chat.type == "private":
            checkout.clear(net.db, uid)
            partners.remember(net.db, uid, message.from_user.username)
            if cmd == "services" or (
                cmd == "start" and args in ("", "prizes", "services")
            ):
                text, kb = menu(
                    "services" if cmd == "services" else args or "home",
                    net,
                    uid,
                    username,
                    manager,
                    message.from_user.first_name,
                )
                await message.answer_photo(
                    FSInputFile(
                        Path(__file__).with_name(
                            "events.png" if args == "prizes" else "solik.png"
                        )
                    ),
                    caption=text,
                    parse_mode="HTML" if cmd == "start" and not args else None,
                    reply_markup=kb,
                )
                return
            if cmd == "start" and args:
                post = net.db.execute(
                    "SELECT event FROM posts WHERE token=? AND sent=1", (args,)
                ).fetchone()
                if not post:
                    raise ValueError("Ссылка недоступна.")
                url = await destination(bot, net.event(post[0]))
                event = net.visit(args, uid)
                await message.answer(
                    event["body"], reply_markup=button("Открыть чат события", url)
                )
                return
            if cmd == "show":
                event = net.event(number(args))
                url = await destination(bot, event)
                await message.answer(
                    event["body"], reply_markup=button("Чат события", url)
                )
                await message.answer(
                    f"Для публикации отправьте /post {event['id']} в своей группе."
                )
                return
            if cmd == "stats":
                group = number(args)
                if uid != manager and (
                    await bot.get_chat_member(group, uid)
                ).status not in ("creator", "administrator"):
                    return
                total, left = net.stats(group)
                rate = f"{left / total:.0%}" if total else "—"
                await message.answer(
                    f"После запуска бота вступили за всё время — {total}\nВ группе по последним событиям — {left}\nУдержание — {rate}"
                )
                return
            if not operations.staff(net.db, uid, manager):
                return
            if cmd == "pilot":
                parts = args.split()
                if len(parts) != 3:
                    raise ValueError(
                        "Формат /pilot ID_группы первый_раунд второй_раунд"
                    )
                a, b, both = games.participation(net.db, *map(number, parts))
                rate = f"{both / a:.1%}" if a else "—"
                await message.answer(
                    f"Участники по раундам — {a} и {b}\nВсего разных — {a + b - both}\nВернулись — {both} ({rate})"
                )
                return
            if cmd == "word":
                parts = args.split(maxsplit=3)
                if len(parts) != 4 or not os.getenv("TRAFFIC_EMOJI"):
                    raise ValueError(
                        "Настройте TRAFFIC_EMOJI. Формат /word ID_группы слово код подсказка"
                    )
                gid = games.prepare(net.db, number(parts[0]), *parts[1:])
                await message.answer(
                    f"Передайте администратору только команду /play {gid}"
                )
            elif cmd == "draft":
                parts = args.split(maxsplit=2)
                if (
                    len(parts) != 3
                    or not 1 <= number(parts[1]) <= 168
                    or len(parts[2]) > 3000
                ):
                    raise ValueError(
                        "Формат /draft ID_чата часы текст (1–168 часов, до 3000 знаков)"
                    )
                eid = net.create(number(parts[0]), number(parts[1]), parts[2])
                await message.answer(
                    f"Кампания №{eid}. Передайте партнёрам команду /show {eid}"
                )
            elif cmd == "stop":
                with net.db:
                    result = net.db.execute(
                        "UPDATE events SET until=0 WHERE id=?", (number(args),)
                    )
                await message.answer(
                    "Ссылки отключены." if result.rowcount else "Кампания не найдена."
                )
            elif cmd == "report":
                rows = net.report(number(args))
                states = {
                    -1: "отключено",
                    0: "отправка не подтверждена",
                    1: "опубликовано",
                }
                lines = [
                    f"{cid} · {states[state]} · {count}" for cid, state, count in rows
                ]
                await message.answer(
                    f"Уникальных запусков по первой ссылке — {sum(r[2] for r in rows)}"
                )
                for i in range(0, len(lines), 40):
                    await message.answer("\n".join(lines[i : i + 40]))
            return
        if cmd not in ("autoplay", "connect", "pause", "post", "play"):
            return
        if (await bot.get_chat_member(cid, uid)).status not in (
            "creator",
            "administrator",
        ):
            return
        if cmd == "pause":
            net.pause(cid)
            await message.answer("Группа отключена. Ссылки её кампаний остановлены.")
            return
        if (await bot.get_chat_member(cid, bot.id)).status != "administrator":
            raise ValueError("Назначьте бота администратором для проверки прав.")
        if cmd == "autoplay":
            if args not in ("on", "off"):
                raise ValueError("Используйте /autoplay on или /autoplay off")
            with net.db:
                net.db.execute(
                    "INSERT OR IGNORE INTO autochat VALUES(?)"
                    if args == "on"
                    else "DELETE FROM autochat WHERE chat=?",
                    (cid,),
                )
            return await message.answer(
                "Автозапуск игр включён" if args == "on" else "Автозапуск отключён"
            )
        if cmd == "play":
            gid = number(args)
            prompt = await message.answer(games.reserve_game(net.db, cid, gid))
            with net.db:
                net.db.execute(
                    "UPDATE games SET prompt=? WHERE id=?", (prompt.message_id, gid)
                )
            return
        if cmd == "connect":
            net.connect(cid, message.chat.username)
            if partners.active(net.db, uid):
                partners.grant(net.db, manager, manager, uid, cid)
            await message.answer(
                f"Группа подключена. ID {cid}. Каждый анонс подтверждает администратор."
                + (
                    ""
                    if message.chat.username
                    else " Группа может размещать анонсы. Для приёма трафика нужен публичный адрес."
                )
            )
        else:
            eid = number(args)
            event = net.event(eid)
            await destination(bot, event)
            token = net.reserve(eid, cid)
            await message.answer(
                event["body"]
                + "\n\nПартнёрское событие · учитываем запуск бота по ссылке",
                reply_markup=button(
                    "Перейти к событию", f"https://t.me/{username}?start={token}"
                ),
            )
            net.sent(token)
    except ValueError as error:
        await message.answer(str(error))
    except TelegramAPIError:
        await message.answer(
            "Telegram не подтвердил действие. Проверьте права и статус публикации в отчёте."
        )


dp.include_router(rewards.router)
dp.include_router(checkout.router)
dp.include_router(operations.router)
dp.include_router(forms.router)
dp.include_router(router)


async def main():
    from aiogram.utils.token import TokenValidationError, validate_token

    try:
        validate_token(os.getenv("TRAFFIC_TOKEN", ""))
        if (
            not 0 < int(os.getenv("TRAFFIC_MANAGER", "0")) < 2**52
            or rewards.limit() < 0
        ):
            raise ValueError()
    except (TokenValidationError, ValueError):
        raise SystemExit(
            "Проверьте TRAFFIC_TOKEN, TRAFFIC_MANAGER и TRAFFIC_GIFT_CAP в traffic-bot/.env"
        )
    async with Bot(os.environ["TRAFFIC_TOKEN"]) as bot:
        profile = await bot.get_me()
        if os.getenv("SOLIK_CHECK"):
            print(f"Подключение к @{profile.username} подтверждено.")
            return
        net = Network(Path(__file__).with_name("network.sqlite"))
        payout = asyncio.create_task(rewards.worker(bot, net))
        worker = asyncio.create_task(operations.reminders(bot, net))
        launcher = asyncio.create_task(rotation.launch(bot, net))
        try:
            await dp.start_polling(
                bot,
                net=net,
                manager=int(os.environ["TRAFFIC_MANAGER"]),
                username=profile.username,
                handle_as_tasks=False,
            )
        finally:
            payout.cancel()
            worker.cancel()
            launcher.cancel()
            await asyncio.gather(worker, launcher, payout, return_exceptions=True)
            net.db.close()


if __name__ == "__main__":
    asyncio.run(main())
