from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).with_name(".env"), encoding="utf-8-sig")
import checkout
import availability
import sponsors, support
from admin import database, sponsors as sponsor_admin
import icons
import market_vault
import connections
import rewards
import audience
import admin
import captcha
import mirrors,mailing
import forms
from icons import publish
from icons import premium_button
import operations
from cards import show_card
import asyncio
from weakref import WeakValueDictionary
import os

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardMarkup, Message

from network import Network
from storage import manager_id, database_path, setup_team
import rent_app
from menu import router, menu, destination, banner
import games
import club
import referrals
import contests, contest_bot

_user_locks = WeakValueDictionary()


async def ordered_updates(handler, event, data):
    user = data.get("event_from_user")
    if user is None:
        return await handler(event, data)
    lock = _user_locks.setdefault(user.id, asyncio.Lock())
    async with lock:
        return await handler(event, data)


dp = Dispatcher()
dp.update.outer_middleware(ordered_updates)
import star_coins
dp.message.outer_middleware(star_coins.receipts)
dp.callback_query.outer_middleware(star_coins.leave_amount)
dp.message.outer_middleware(referrals.capture)
dp.inline_query.register(referrals.inline)
dp.message.outer_middleware(captcha.guard)
dp.callback_query.outer_middleware(captcha.guard)
dp.message.outer_middleware(market_vault.protect_input)
dp.message.outer_middleware(audience.observe)
dp.callback_query.outer_middleware(audience.observe)
async def sponsor_gate(handler,event,data):
    if event.from_user and event.from_user.id==data["manager"] and (getattr(event,"data","") or "").startswith(("adm:","menu:home")):
        with data["net"].db as db:db.execute("DELETE FROM sponsor_draft WHERE owner=? AND step!='saving'",(data["manager"],))
    data["resume_start"]=handle
    return await sponsors.guard(handler,event,data)

dp.message.outer_middleware(sponsor_gate)
dp.callback_query.outer_middleware(sponsor_gate)
dp.message.outer_middleware(contest_bot.observe)

@dp.message(Command("refcheck"))
async def referral_check(message, command, net, manager):
    if message.chat.type != "private" or message.from_user.id != manager or mirrors.current.get():
        return
    value = (command.args or "").strip()
    if not value.isdecimal() or len(value)>18 or int(value)<=0:
        return await message.answer("Укажи ID пригласившего · /refcheck 123456")
    await message.answer(referrals.report(net.db,int(value)))


@dp.chat_join_request()
async def sponsor_request(event,net):
    sponsors.record_request(net.db,event)



def button(label, url):
    return InlineKeyboardMarkup(inline_keyboard=[[premium_button(text=label, url=url)]])


def number(value):
    if not value.removeprefix("-").isdecimal() or len(value) > 18:
        raise ValueError("Проверьте номер или ID чата.")
    return int(value)


@dp.message(Command("tonaddress"))
async def tonaddress(message: Message, command: CommandObject, net, manager: int):
    if message.chat.type != "private" or message.from_user.id != manager:
        return
    address = (command.args or "").strip()
    if not address:
        return await message.answer("Формат /tonaddress UQ… · только публичный адрес.")
    try:
        connections.set_address(
            net.db, message.from_user.id, manager, "" if address == "off" else address
        )
    except ValueError as exc:
        return await message.answer(str(exc))
    await message.answer(
        "Адрес отвязан."
        if address == "off"
        else f"Адрес сохранён. Проверь его в разделе Tonkeeper.\n{address}"
    )


@dp.message(Command("emoji"))
async def emoji_check(message: Message, bot: Bot, manager: int, username: str):
    if message.chat.type != "private" or message.from_user.id != manager:
        return
    if not icons.enabled():
        return await message.answer(
            "Иконки отключены. Укажи SOLIK_PREMIUM=1 в BotHost и перезапусти бота."
        )
    await icons.refresh(bot, username)
    lines = [
        icons.source,
        f"Доступно иконок · {sum(v not in icons.unavailable for v in icons.IDS.values())}/{len(icons.IDS)}"
        if icons.checked
        else "Не удалось проверить ID",
    ]
    if icons.SILVER:
        lines += [
            f"Silver · {len(icons.SILVER)} из {len(icons.SYMBOLS)}",
            f"https://t.me/addemoji/SolikOrbit_by_{username}",
        ]
    else:
        lines.append("Silver не загружен. Повторить подключение — /silverpack.")
    if icons.source != "белый набор Солика":
        lines.append("Для белых иконок отправь /whitepack.")
    if icons.IDS["star"] not in icons.unavailable:
        for kind in ("Кнопка", "Текст"):
            try:
                if kind == "Кнопка":
                    kb = InlineKeyboardMarkup(
                        inline_keyboard=[
                            [
                                premium_button(
                                    text="Бесплатные NFT", callback_data="club:free"
                                )
                            ]
                        ]
                    )
                    result = await message.answer("Проверка кнопки", reply_markup=kb)
                    ok = bool(
                        result.reply_markup
                        and result.reply_markup.inline_keyboard[0][
                            0
                        ].icon_custom_emoji_id
                    )
                else:
                    result = await message.answer(
                        icons.rich("star", "⭐") + " Проверка текста", parse_mode="HTML"
                    )
                    ok = any(e.type == "custom_emoji" for e in result.entities or [])
                lines.append(
                    kind + (" · подтверждено" if ok else " · Telegram убрал иконку")
                )
            except TelegramAPIError as exc:
                lines.append(kind + " · " + exc.message[:120])
    else:
        lines.append("ID звезды недоступен.")
    lines.append(
        "Проверь Premium у владельца бота в BotFather или дополнительный username с Fragment."
    )
    await message.answer("\n".join(lines))


@dp.message(Command("silverpack"))
async def silverpack(message: Message, bot: Bot, manager: int, username: str):
    if message.chat.type == "private" and message.from_user.id == manager:
        try:
            if not icons.enabled():
                return await message.answer(
                    "Эмодзи отключены. Укажи SOLIK_PREMIUM=1 и перезапусти бота."
                )
            url = await icons.silver(bot, username, manager)
            await message.answer(
                "Silver подключён. Открой новое меню через /start\n" + url
            )
        except (TelegramAPIError, ValueError, OSError) as exc:
            await message.answer(str(exc)[:240])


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
        sponsors.membership(net.db,event.chat.id,new.user.id,present(new))
        if present(new) and net.db.execute(
            "SELECT 1 FROM campaigns WHERE (active=1 OR used>=goal) AND channel=?",(event.chat.id,)
        ).fetchone():
            referrals.enqueue(net.db,new.user.id)
        net.member(
            event.chat.id, new.user.id, present(new), int(event.date.timestamp())
        )


@dp.my_chat_member()
async def membership(event, net: Network):
    if event.chat.type in ("channel", "group", "supergroup") and not mirrors.current.get():
        with net.db:
            if event.new_chat_member.status=="administrator":
                net.db.execute("INSERT OR REPLACE INTO sponsor_channels VALUES(?,?)",(event.chat.id,event.chat.title))
                if not getattr(event.new_chat_member, "can_invite_users", False):
                    net.db.execute("UPDATE campaigns SET active=0 WHERE channel=? AND requests=1", (event.chat.id,))
            else:
                net.db.execute("DELETE FROM sponsor_channels WHERE channel=?",(event.chat.id,))
                net.db.execute("UPDATE campaigns SET active=0 WHERE channel=?",(event.chat.id,))
        if event.chat.type == "channel":
            return
    if event.chat.type == "private":
        with net.db:
            net.db.execute("UPDATE audience SET blocked=? WHERE uid=?", (event.new_chat_member.status == "kicked", event.chat.id))
        return
    if event.new_chat_member.status not in ("administrator", "creator"):
        net.pause(event.chat.id)


@dp.message(
    Command(
        "start",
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
        "terms",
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
            if cmd == "start":
                club._searches.pop(uid,None)
                club.register(net.db, uid)
                if args.startswith(("friend_", "ref_")):
                    args = ""
            checkout.clear(net.db, uid)
            if cmd in ("services", "terms") or (
                cmd == "start" and args in ("", "prizes", "services", "terms")
            ):
                page = (args or "home") if cmd == "start" else cmd
                text, kb = menu(
                    page,
                    net,
                    uid,
                    username,
                    manager,
                    message.from_user.first_name,
                )
                await show_card(
                    message, banner(page), text, kb, "HTML" if page == "home" else None
                )
                return
            if availability.FREE_ONLY and cmd == "start" and args in ("rent","premium","stars","free"):
                text,rows=club.catalog(net.db, message.from_user.id)
                return await show_card(message,"solik",text,club.with_home(rows),"HTML")
            if cmd=="start" and args=="rent":
                text,rows=club.rental()
                return await message.answer(text,reply_markup=club.with_home(rows),parse_mode="HTML")
            if cmd == "start" and args == "premium":
                text, rows = club.premium()
                return await message.answer(text, reply_markup=club.with_home(rows))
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
                if uid == manager and not args:
                    return await message.answer(audience.stats(net.db, manager))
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
                if len(parts) != 4:
                    raise ValueError(
                        "Формат /word ID_группы слово сумма_S подсказка. Вместо суммы можно поставить «-»."
                    )
                gid = games.points_game(
                    net.db, number(parts[0]), *parts[1:], owner=uid == manager
                )
                await message.answer(
                    f"Приз · {games.prize_text(net.db, gid)}. Для запуска в группе /play {gid}"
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
                    f"Кампания №{eid}. Для просмотра используйте /show {eid}"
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
        if cmd not in ("connect", "pause", "post", "play"):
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
        if cmd == "play":
            gid = number(args)
            prompt = await message.answer(
                games.reserve_game(net.db, cid, gid),
                reply_markup=contests.buttons(net.db, gid),
            )
            with net.db:
                net.db.execute(
                    "UPDATE games SET prompt=? WHERE id=?", (prompt.message_id, gid)
                )
            return
        if cmd == "connect":
            net.connect(cid, message.chat.username)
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
                + "\n\nСобытие · учитываем запуск бота по ссылке",
                reply_markup=button(
                    "Перейти к событию", f"https://t.me/{username}?start={token}"
                ),
            )
            net.sent(token)
    except ValueError as error:
        await message.answer(str(error))
    except TelegramAPIError as exc:
        if cmd in ("start", "services") and message.chat.type == "private":
            print(f"Menu failed: {type(exc).__name__}", flush=True)
            return await message.answer(
                "Не удалось открыть меню. Попробуй /start через минуту."
            )
        await message.answer(
            "Telegram не подтвердил действие. Проверьте права и статус публикации в отчёте."
        )


@dp.message(Command("help", "paysupport", "answer", "tickets"))
async def helpdesk(
    message: Message, command: CommandObject, net: Network, manager: int, bot: Bot, sponsor_bot=None
):
    if message.chat.type!="private":return
    uid=message.from_user.id
    args=(command.args or "").strip()
    if command.command in ("help","paysupport"):
        checkout.clear(net.db,uid)
        if not args:return await support.prompt(message,net.db,uid,bot.id)
        return await support.submit(message,net.db,manager,sponsor_bot or bot,args)
    if uid!=manager or mirrors.current.get():return
    if command.command=="tickets":return await support.inbox(message,net.db,uid,True)
    ref,_,body=args.partition(" ")
    return await support.respond(message,net.db,bot,ref,body)


dp.include_router(star_coins.router)
dp.include_router(database.router)
dp.include_router(support.router)
dp.include_router(sponsor_admin.router)
dp.include_router(mirrors.router)
dp.include_router(mailing.router)
dp.include_router(admin.router)
dp.include_router(audience.router)
dp.include_router(rent_app.router)
dp.include_router(club.router)
dp.include_router(contest_bot.router)
dp.include_router(rewards.router)
if not availability.FREE_ONLY:
    dp.include_router(checkout.router)
dp.include_router(operations.router)
dp.include_router(forms.router)
dp.include_router(router)


async def startup_silver(bot, username):
    if not icons.enabled():
        return
    owner = manager_id() if username.lower() == "solikstarsbot" else None
    try:
        url = await asyncio.wait_for(icons.silver(bot, username, owner), timeout=90)
        print(f"Silver ready · {url}", flush=True)
    except (TelegramAPIError, ValueError, OSError, asyncio.TimeoutError) as exc:
        reason = (
            exc.message[:120]
            if isinstance(exc, TelegramAPIError)
            else type(exc).__name__
        )
        print(f"Silver unavailable · {reason} · /silverpack", flush=True)


async def main():
    from aiogram.utils.token import TokenValidationError, validate_token

    try:
        validate_token(os.getenv("TRAFFIC_TOKEN", ""))
        if not 0 < manager_id() < 2**52 or rewards.limit() < 0:
            raise ValueError()
    except (TokenValidationError, ValueError):
        raise SystemExit(
            "Проверьте TRAFFIC_TOKEN, TRAFFIC_OWNER и TRAFFIC_GIFT_CAP в traffic-bot/.env"
        )
    async with Bot(os.environ["TRAFFIC_TOKEN"]) as bot:
        profile = await bot.get_me()
        if os.getenv("SOLIK_CHECK"):
            print(f"Подключение к @{profile.username} подтверждено.")
            return
        if checkout.sandbox() and rewards.limit() != 0:
            raise SystemExit("В демо TRAFFIC_GIFT_CAP должен быть равен 0")
        path = database_path(checkout.sandbox())
        print(f"База Солика · {path}", flush=True)
        database.before_start(path)
        net = Network(path)
        club.seed_catalog(net.db)
        path.with_name(path.name+".initialized").touch()
        setup_team(net.db)
        if availability.FREE_ONLY and not checkout.sandbox():
            import solik_profile
            await solik_profile.apply(bot,profile,net.db)
        await captcha.commands(bot,manager_id())
        if icons.enabled():
            try:
                await asyncio.wait_for(icons.refresh(bot, profile.username), timeout=7)
            except asyncio.TimeoutError:
                print("Emoji check timed out", flush=True)
            await startup_silver(bot, profile.username)
        rent_app.setup(net.db)  # Keep historical rental orders without starting the web server.
        mirror_worker=asyncio.create_task(mirrors.worker(bot,net,manager_id(),dp))
        mailing = asyncio.create_task(audience.worker(bot, net.db, manager_id()))
        import stock
        import pricing
        pricing_task=asyncio.create_task(pricing.worker(net.db))
        supplies = asyncio.create_task(stock.worker(bot, net.db, manager_id()))
        releases = asyncio.create_task(club.worker(bot, net.db, manager_id()))
        friend_task = asyncio.create_task(referrals.worker(net.db, bot, manager_id()))
        referee = asyncio.create_task(contest_bot.worker(bot, net.db, manager_id()))
        payout = asyncio.create_task(rewards.worker(bot, net))
        worker = asyncio.create_task(operations.reminders(bot, net))
        try:
            await dp.start_polling(
                bot,
                net=net,
                manager=manager_id(),
                username=profile.username,
                handle_as_tasks=True,
                tasks_concurrency_limit=32,
                close_bot_session=False,
            )
        finally:
            mirror_worker.cancel()
            mailing.cancel()
            for task in list(stock.tasks):
                task.cancel()
            await asyncio.gather(*stock.tasks, *club._issuing.values(), return_exceptions=True)
            pricing_task.cancel()
            supplies.cancel()
            releases.cancel()
            friend_task.cancel()
            referee.cancel()
            payout.cancel()
            worker.cancel()
            await asyncio.gather(
                worker,
                payout,
                friend_task,
                referee,
                pricing_task,
                supplies,
                releases,
                mirror_worker,
                mailing,
                return_exceptions=True,
            )
            if hasattr(net,"rentdb"):
                net.rentdb.close()
            net.db.close()
        if hasattr(net,"restore_payload"):
            from contextlib import closing
            import sqlite3
            try:
                with closing(sqlite3.connect(path)) as db:
                    database.replace(db,bot.id,net.restore_payload)
                result = "База восстановлена. После перезапуска проверь /admin и активные аренды."
            except Exception as exc:
                print("Restore failed", type(exc).__name__, flush=True)
                result = "Восстановление не завершено. Проверь базу и копию для отката."
            try:
                await bot.send_message(manager_id(), result)
            except (TelegramAPIError,TimeoutError):
                pass
            return True


if __name__ == "__main__":
    if asyncio.run(main()):
        import sys
        os.execv(sys.executable, [sys.executable, *sys.argv])
