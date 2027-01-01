"""Managed bots. Tokens live only in aiogram Bot sessions."""

import asyncio, secrets, logging
from contextvars import ContextVar
from aiogram import Bot, Router, F
from aiogram.types import InlineKeyboardButton
import captcha

router = Router()
clients = {}
current = ContextVar("child_id", default=0)


def setup(db):
    db.executescript("""
 CREATE TABLE IF NOT EXISTS managed_shops(bot INTEGER PRIMARY KEY,owner INTEGER,username TEXT,enabled INTEGER DEFAULT 0,seen INTEGER DEFAULT 0);
 CREATE TABLE IF NOT EXISTS child_users(bot INTEGER,uid INTEGER,muted INTEGER DEFAULT 0,blocked INTEGER DEFAULT 0,PRIMARY KEY(bot,uid));
 """)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='sol_mirrors'").fetchone():
        with db:
            db.execute(
                "INSERT OR IGNORE INTO managed_shops(bot,owner,username) SELECT bot,owner,username FROM sol_mirrors"
            )


def client(main, bid: int):
    if bid == main.id:
        return main
    return clients[bid]


@router.managed_bot()
async def created(event, net, bot, manager):
    account = event.bot_user
    if not account.username or not account.is_bot or account.id == bot.id:
        return
    with net.db:
        net.db.execute(
            "INSERT INTO managed_shops(bot,owner,username) VALUES(?,?,?) ON CONFLICT(bot) DO UPDATE SET username=excluded.username,owner=excluded.owner,enabled=CASE WHEN owner=excluded.owner THEN enabled ELSE 0 END",
            (account.id, event.user.id, account.username),
        )


@router.callback_query(F.data.startswith("child:"))
async def manage(call, net, manager, username):
    from admin import owner_only, key, render

    if current.get() or not owner_only(call, manager):
        return await call.answer("Нет доступа")
    await call.answer()
    db = net.db
    _, mode, *args = call.data.split(":")
    page = int(args[-1]) if args else 0
    if mode == "toggle":
        with db:
            db.execute(
                "UPDATE managed_shops SET enabled=? WHERE bot=? AND owner=?",
                (int(args[1]), int(args[0]), manager),
            )
    rows = [
        [
            InlineKeyboardButton(
                text="Создать зеркало",
                url=f"https://t.me/newbot/{username}/Solik{secrets.token_hex(4)}Bot?name=Solik",
            )
        ]
    ]
    shops = db.execute(
        "SELECT bot,username,enabled,seen>unixepoch()-120 FROM managed_shops WHERE owner=? ORDER BY bot LIMIT 9 OFFSET ?",
        (manager, page * 8),
    ).fetchall()
    for bid, name, on, live in shops[:8]:
        label = "Отключить" if on else "Включить"
        rows.append(
            [
                key(
                    f"{label} @{name}" + (" · онлайн" if on and live else ""),
                    f"child:toggle:{bid}:{1 - on}:{page}",
                )
            ]
        )
    nav = []
    if page:
        nav.append(key("‹", f"child:list:{page - 1}"))
    if len(shops) > 8:
        nav.append(key("›", f"child:list:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([key("Обновить", f"child:list:{page}")])
    await render(
        call.message,
        "Зеркала · создание доступно при включённом управлении ботами в BotFather. После создания обнови список и включи зеркало.",
        rows,
        "menu:connections",
    )


async def listen(main, net, bid, manager, dp):
    offset = None
    current.set(bid)
    try:
        async with Bot(await main.get_managed_bot_token(bid)) as child:
            if child.id != bid:
                return
            name = (await child.get_me()).username
            clients[bid] = child
            await captcha.commands(child, manager, private_only=True)
            while True:
                with net.db:
                    net.db.execute(
                        "UPDATE managed_shops SET seen=unixepoch() WHERE bot=?", (bid,)
                    )
                updates = await child.get_updates(
                    offset=offset,
                    timeout=20,
                    allowed_updates=[
                        "message",
                        "callback_query",
                        "pre_checkout_query",
                        "my_chat_member",
                    ],
                )
                for update in updates:
                    try:
                        if update.my_chat_member:
                            ev = update.my_chat_member
                            with net.db:
                                net.db.execute(
                                    "UPDATE child_users SET blocked=? WHERE uid=? AND bot=?",
                                    (
                                        ev.new_chat_member.status == "kicked",
                                        ev.chat.id,
                                        bid,
                                    ),
                                )
                        else:
                            await dp.feed_update(
                                child, update, net=net, manager=manager, username=name,sponsor_bot=main
                            )
                    except Exception as e:
                        logging.warning(
                            "Mirror %s update failed %s", bid, type(e).__name__
                        )
                    offset = update.update_id + 1
    except Exception as e:
        logging.warning("Mirror %s unavailable %s", bid, type(e).__name__)
    finally:
        clients.pop(bid, None)
        with net.db:
            net.db.execute("UPDATE managed_shops SET seen=0 WHERE bot=?", (bid,))


async def worker(main, net, manager, dp):
    tasks = {}
    try:
        while True:
            active = {
                r[0]
                for r in net.db.execute(
                    "SELECT bot FROM managed_shops WHERE enabled AND owner=?",
                    (manager,),
                )
            }
            for bid, task in list(tasks.items()):
                if bid not in active or task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    del tasks[bid]
            for bid in active - tasks.keys():
                tasks[bid] = asyncio.create_task(listen(main, net, bid, manager, dp))
            await asyncio.sleep(10)
    finally:
        for task in tasks.values():
            task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
