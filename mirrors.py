"""Managed storefronts. Children never dispatch updates through the Solik router."""

import asyncio
import time
import json
from decimal import Decimal
from collections import OrderedDict
import aiohttp
import market_vault
from html import escape
import logging
import os
import re
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError, TelegramUnauthorizedError
from aiogram.types import (
    InlineKeyboardButton as Button,
    InlineKeyboardMarkup,
    CopyTextButton,
)
import checkout
import rentals
from storefront.ledger import fmt, nano, price, MIRROR_BPS

router = Router()
log = logging.getLogger(__name__)


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sol_mirrors(
        bot INTEGER PRIMARY KEY,owner INTEGER NOT NULL,username TEXT NOT NULL,
        markup INTEGER NOT NULL DEFAULT 0 CHECK(markup BETWEEN 0 AND 100),
        enabled INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 1);
    CREATE INDEX IF NOT EXISTS mirror_accounts ON sol_mirrors(owner);
    CREATE TABLE IF NOT EXISTS sol_mirror_orders(
        ref INTEGER PRIMARY KEY,bot INTEGER,owner INTEGER,markup INTEGER,qty INTEGER);
    """)


def shop():
    return sqlite3.connect(
        Path(os.environ["SOLIK_SHOP_DB"]).resolve().as_uri() + "?mode=rw",
        uri=True,
        timeout=0.25,
    )


def publish(db):
    if not os.getenv("SOLIK_SHOP_DB"):
        return
    try:
        with closing(shop()) as other, other:
            other.execute("DELETE FROM mirror_rates")
            other.executemany(
                "INSERT INTO mirror_rates VALUES(?,?,?,?,unixepoch())",
                db.execute(
                    "SELECT bot,owner,username,markup FROM sol_mirrors WHERE enabled=1"
                ),
            )
    except sqlite3.Error:
        log.warning("Mirror rates unavailable")


def register(db, bid, uid, name):
    with db:
        db.execute(
            """INSERT INTO sol_mirrors(bot,owner,username) VALUES(?,?,?)
            ON CONFLICT(bot) DO UPDATE SET username=excluded.username,
            markup=CASE WHEN owner=excluded.owner THEN markup ELSE 0 END,
            enabled=CASE WHEN owner=excluded.owner THEN enabled ELSE 1 END,
            owner=excluded.owner,revision=revision+1""",
            (bid, uid, name),
        )
    publish(db)


@router.managed_bot()
async def created(event, net, bot):
    account = event.bot_user
    if not account.username or not account.is_bot or account.id == bot.id:
        return
    register(net.db, account.id, event.user.id, account.username)
    try:
        await bot.send_message(
            event.user.id,
            f"Зеркало @{account.username} подключено. Настрой наценку на звёзды.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        Button(
                            text="Моё зеркало",
                            callback_data=f"menu:mirror:{account.id}",
                        )
                    ]
                ]
            ),
        )
    except TelegramAPIError:
        pass


def change(db, uid, page):
    _, bid, revision, action = page.split(":")
    if action not in ("toggle", "+1", "-1", "+5", "-5"):
        raise ValueError()
    with db:
        if not db.execute(
            """UPDATE sol_mirrors SET revision=revision+1,
            markup=max(0,min(100,markup+?)),enabled=CASE WHEN ? THEN 1-enabled ELSE enabled END
            WHERE bot=? AND owner=? AND revision=?""",
            (
                0 if action == "toggle" else int(action),
                action == "toggle",
                int(bid),
                uid,
                int(revision),
            ),
        ).rowcount:
            raise ValueError()
    publish(db)
    return "mirror:" + bid


def panel(db, uid, username, page, key, *, available=True):
    if page == "mirrors":
        rows = [
            [
                key(
                    "@" + name + f" · {rate}%" + ("" if enabled else " · пауза"),
                    f"mirror:{bid}",
                )
            ]
            for bid, name, rate, enabled in db.execute(
                "SELECT bot,username,markup,enabled FROM sol_mirrors WHERE owner=? ORDER BY bot DESC LIMIT 90",
                (uid,),
            )
        ]
        url = f"https://t.me/newbot/{username}/Stars{secrets.token_hex(4)}Bot?name=Stars+Shop"
        if not available:
            return (
                "Создание зеркал пока выключено. Владелец Солика может включить Bot Management Mode в @BotFather.",
                rows,
            )
        rows.append([Button(text="Создать бота в Telegram", url=url, style="primary")])
        return (
            "Свой бот для продажи звёзд\n\nВыбери имя в Telegram. После создания здесь появятся настройки. Токен присылать не нужно.\n\nТвоя наценка добавляется к цене Солика. В зеркале также есть Premium и платная аренда NFT.",
            rows,
        )
    bid = page.partition(":")[2]
    r = db.execute(
        "SELECT username,markup,enabled,revision FROM sol_mirrors WHERE bot=? AND owner=?",
        (bid, uid),
    ).fetchone()
    if not r:
        return "Зеркало недоступно.", [[key("Мои боты", "mirrors")]]
    name, rate, active, rev = r
    prefix = f"rate:{bid}:{rev}:"
    count = db.execute(
        "SELECT count(*) FROM sol_mirror_orders WHERE bot=? AND owner=?", (bid, uid)
    ).fetchone()[0]
    text = f"@{name} · {'включён' if active else 'на паузе'}\n\nЦена звёзд · себестоимость + 5%\nТвоя наценка сверху · {rate}%\nЗаявок в боте · {count}"
    rows = [
        [key(x + "%", prefix + x) for x in ("-5", "-1", "+1", "+5")],
        [Button(text="Открыть бота", url=f"https://t.me/{name}")],
    ]
    if os.getenv("SOLIK_SHOP_DB"):
        try:
            with closing(shop()) as other:
                n, total = other.execute(
                    """SELECT count(*),coalesce(sum(s.margin),0) FROM mirror_sales s
                    JOIN orders o ON o.id=s.ref WHERE s.bot=? AND s.owner=? AND o.state='submitted'""",
                    (bid, uid),
                ).fetchone()
                text += f"\nВитрина · отправлено заказов {n}\nНаценка до сверки · {fmt(total)} TON"
                origin = os.getenv("SHOP_ORIGIN", "").rstrip("/")
                if (
                    active
                    and re.fullmatch(r"https://[a-zA-Z0-9.-]+", origin)
                    and other.execute(
                        "SELECT 1 FROM mirror_rates WHERE bot=? AND owner=? AND updated>unixepoch()-300",
                        (bid, uid),
                    ).fetchone()
                ):
                    rows.append(
                        [
                            Button(
                                text="Скопировать адрес витрины",
                                copy_text=CopyTextButton(
                                    text=f"{origin}/?mirror={bid}"
                                ),
                            )
                        ]
                    )
        except sqlite3.Error:
            text += "\nВитрина временно недоступна."
    rows.extend(
        [
            [key("Приостановить" if active else "Включить", prefix + "toggle")],
            [key("Мои боты", "mirrors")],
        ]
    )
    return text, rows


_prices = OrderedDict()
_price_lock = asyncio.Lock()


async def estimate(db, qty, rate):
    """Read-only indicative price. No payment or signing in a managed bot."""
    if checkout.sandbox():
        return None
    try:
        token = market_vault.token(db)
        if not token:
            return None
        async with _price_lock:
            until, cost = _prices.get(qty, (0, 0))
            if until < time.monotonic():
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=4)
                ) as session:
                    async with session.post(
                        "https://api.marketapp.org/v1/fragment/stars/price/",
                        headers={"Authorization": token},
                        json={"quantity": qty},
                        allow_redirects=False,
                    ) as res:
                        if res.status != 200:
                            return None
                        data = json.loads(await res.text(), parse_float=Decimal)
                        if not isinstance(data, dict):
                            return None
                        cost = nano(
                            format(Decimal(str(data.get("gram", data.get("ton")))), "f")
                        )
                        if cost <= 0 or cost > nano("10000"):
                            return None
                _prices[qty] = (time.monotonic() + 60, cost)
                if len(_prices) > 256:
                    _prices.popitem(last=False)
        base = price(cost + nano(os.getenv("NETWORK_TON", "0.05")), MIRROR_BPS)
        return base, price(base, rate * 100)
    except (ValueError, ArithmeticError, aiohttp.ClientError, TimeoutError):
        return None


def request(db, bid, uid, dest, qty, revision, estimated=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT owner,username,markup FROM sol_mirrors WHERE bot=? AND enabled=1 AND revision=?",
            (bid, revision),
        ).fetchone()
        if not row or checkout.sandbox():
            raise ValueError("Настройки изменились или продажи отключены.")
        owner, name, markup = row
        label = f"{qty} ⭐ · @{name} · 5% + {markup}%"
        if estimated:
            label += f" · ≈ {fmt(estimated[1])} TON"
        if db.execute(
            """SELECT 1 FROM sol_mirror_orders m JOIN requests r ON r.id=m.ref
            WHERE m.bot=? AND r.uid=? AND r.recipient=? AND m.qty=? AND r.state='ожидает'""",
            (bid, uid, dest, qty),
        ).fetchone():
            raise ValueError("Заявка уже ожидает ответа.")
        ref = db.execute(
            "INSERT INTO requests(uid,item,recipient) VALUES(?,?,?)", (uid, label, dest)
        ).lastrowid
        db.execute(
            "INSERT INTO sol_mirror_orders VALUES(?,?,?,?,?)",
            (ref, bid, owner, markup, qty),
        )
    return ref, label


def btn(text, data):
    return Button(text=text, callback_data=data)


async def screen(db, bid, user, main, manager, username, action, states, content=""):
    uid = user.id
    row = db.execute(
        "SELECT username,markup,revision FROM sol_mirrors WHERE bot=? AND enabled=1",
        (bid,),
    ).fetchone()
    if not row:
        raise ValueError("Зеркало на паузе.")
    name, rate, rev = row
    prev = states.pop(uid, None)
    if len(states) >= 4096:
        states.pop(next(iter(states)))
    if action == "input" and prev:
        action = prev[0]
    if action == "stars":
        text = "Звёзды Telegram\n\nВыбери получателя. Итоговую цену согласуем перед оплатой."
        rows = [
            [btn("Себе", "me"), btn("Другому", "other")],
            [btn("Мои заявки", "orders")],
        ]
        return text, rows
    if action == "other":
        states[uid] = ("recipient",)
        return "Пришли @username получателя.", []
    elif action in ("me", "recipient", "quantity"):
        if action == "me" and not user.username:
            return "Для заказа нужен @username. Укажи получателя вручную.", [
                [btn("Указать получателя", "other")]
            ]
        if action == "quantity":
            dest = prev[1]
        else:
            dest = checkout.recipient(
                "@" + (user.username or "") if action == "me" else content
            )
        if action != "quantity":
            states[uid] = ("quantity", dest)
            return f"Для {dest} · выбери пакет или напиши число от 50 до 100 000.", [
                [btn(f"{n} ⭐", f"qty:{n}:{dest}") for n in checkout.choices[i : i + 3]]
                for i in (0, 3)
            ]
        action = f"qty:{checkout.quantity(content)}:{dest}"
    if action.startswith("qty:"):
        _, n, dest = action.split(":")
        n = checkout.quantity(n)
        dest = checkout.recipient(dest)
        nonce = secrets.token_hex(6)
        estimated = await estimate(db, n, rate)
        total = (
            f"Ориентировочно {fmt(estimated[1])} TON"
            if estimated
            else "Стоимость уточнит менеджер"
        )
        states[uid] = (
            "pending",
            dest,
            n,
            rev,
            nonce,
            estimated,
            time.monotonic() + 120,
        )
        return (
            f"{n} ⭐ → {dest}\n{total}\n\nНаценка магазина · {rate}% к цене Солика. Менеджер получит твой Telegram ID и заявку для согласования цены. Списаний пока нет.",
            [[btn("Отправить заявку", "send:" + nonce)]],
        )
    if action.startswith("send:"):
        if (
            not prev
            or prev[0] != "pending"
            or action != "send:" + prev[4]
            or time.monotonic() > prev[6]
        ):
            raise ValueError("Открой звёзды заново.")
        ref, label = request(db, bid, uid, *prev[1:4], prev[5])
        try:
            await main.send_message(
                manager,
                f"Заявка №{ref} · {label} → {prev[1]}\nПокупатель · {uid} · @{user.username or '—'}",
            )
        except TelegramAPIError:
            pass
        return f"Заявка №{ref} принята. Оплата пока не проводилась.", [
            [btn("Мои заявки", "orders")]
        ]
    if action == "orders":
        lines = [
            f"№{i} · {n} ⭐ → {dest} · {status}"
            for i, n, dest, status in db.execute(
                """SELECT r.id,m.qty,r.recipient,r.state FROM requests r JOIN sol_mirror_orders m ON m.ref=r.id WHERE m.bot=? AND r.uid=? ORDER BY r.id DESC LIMIT 8""",
                (bid, uid),
            )
        ]
        return "\n".join(lines) or "Заявок пока нет.", []
    if action=="club:offline":
        return "Веб-каталог ещё не подключён.",[]
    if action == "club:rental":
        import rent_app
        if rent_app.origin():
            return "Платная аренда NFT · от 5 дней",[[Button(text="Каталог Солика",url=f"https://t.me/{username}?start=rent")]]
        return "Платная аренда NFT · Marketapp", [
            [btn("Подарки", "club:market"), btn("Юзернеймы", "club:names")]
        ]
    if action.startswith("club:"):
        parts = action.split(":")[1:]
        if parts[0] == "find" and len(parts) == 4 and parts[1] in rentals.CATEGORIES:
            states[uid] = ("search", *parts[1:])
            return "Пришли название или @username.", []
        filters = parts[0] == "flt"
        if filters:
            parts = parts[1:]
        if parts[0] not in rentals.CATEGORIES:
            raise ValueError("Открой меню заново.")
        return await rentals.market(parts[0], parts[1:], filters, db=db)
    if action == "search":
        _, kind, days, batch = prev
        return await rentals.market(
            kind, [days, "0", batch, rentals.normalize(content)], db=db
        )
    return (
        f"<b>@{name}</b>\n\nЗвёзды себе или другу, Telegram Premium и аренда NFT.",
        [
            [Button(text="⭐ Купить звёзды", style="primary", callback_data="stars")],
            [
                btn("💎 Аренда NFT", "club:rental"),
                Button(text="Premium", url=f"https://t.me/{username}?start=premium"),
            ],
            [btn("Мои заявки", "orders")],
        ],
    )


async def process(child, update, db, main, manager, username, states):
    call = update.callback_query
    msg = call.message if call else update.message
    user = call.from_user if call else getattr(msg, "from_user", None)
    if (
        not user
        or not msg
        or msg.chat.type != "private"
        or msg.chat.id != user.id
        or user.is_bot
    ):
        return
    content = getattr(msg, "text", None) or ""
    if call:
        await child.answer_callback_query(call.id)
    action = (
        (call.data or "home")
        if call
        else "home"
        if content.startswith("/")
        else "input"
    )
    try:
        text, rows = await screen(
            db, child.id, user, main, manager, username, action, states, content
        )
    except ValueError as exc:
        text, rows = (
            (
                escape(str(exc))
                if str(exc).startswith(
                    (
                        "Проверь данные",
                        "Настройки",
                        "Заявка",
                        "Открой",
                        "Введи",
                        "Пришли",
                        "Зеркало",
                    )
                )
                else "Проверь данные и открой раздел заново."
            ),
            [],
        )
    except (IndexError, TypeError):
        text, rows = (
            "Проверь данные и открой раздел заново. Повторные заявки не создаются.",
            [],
        )
    if rows and rows[0] and rows[0][0].callback_data != "stars":
        rows.append([btn("В меню", "home")])
    elif not rows:
        rows = [[btn("В меню", "home")]]
    # Managed bots may not be entitled to use the manager's custom emoji.
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [b.model_copy(update={"icon_custom_emoji_id": None}) for b in line]
            for line in rows
        ]
    )
    if call:
        await child.edit_message_text(
            text,
            chat_id=user.id,
            message_id=msg.message_id,
            reply_markup=markup,
            parse_mode="HTML",
        )
    else:
        await child.send_message(user.id, text, reply_markup=markup, parse_mode="HTML")


async def listen(main, db, bid, manager, username):
    offset = None
    states = {}
    while True:
        try:
            token = await main.get_managed_bot_token(bid)
            async with Bot(token) as child:
                if child.id != bid:
                    return
                while True:
                    updates = await child.get_updates(
                        offset=offset,
                        timeout=20,
                        allowed_updates=["message", "callback_query"],
                    )
                    for update in updates:
                        try:
                            await process(
                                child, update, db, main, manager, username, states
                            )
                        except Exception:
                            log.warning(
                                "Mirror %s could not handle update %s",
                                bid,
                                update.update_id,
                            )
                        offset = update.update_id + 1
        except TelegramUnauthorizedError:
            await asyncio.sleep(10)
        except Exception:
            log.warning("Mirror %s unavailable", bid)
            await asyncio.sleep(30)


async def worker(main, db, manager, username):
    tasks = {}
    ticks = 0
    try:
        while True:
            if ticks % 20 == 0:
                publish(db)
            ticks += 1
            active = dict(
                db.execute("SELECT bot,revision FROM sol_mirrors WHERE enabled=1")
            )
            for bid, (revision, task) in list(tasks.items()):
                if revision != active.get(bid) or task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    del tasks[bid]
            for bid, revision in active.items():
                if bid not in tasks:
                    tasks[bid] = (
                        revision,
                        asyncio.create_task(listen(main, db, bid, manager, username)),
                    )
            await asyncio.sleep(3)
    finally:
        for _, task in tasks.values():
            task.cancel()
        await asyncio.gather(
            *(task for _, task in tasks.values()), return_exceptions=True
        )
