"""Owner-funded inventory. No private keys or transaction broadcasting."""

import asyncio, time, secrets, logging
from decimal import Decimal
from aiogram.types import InlineKeyboardButton as Button, WebAppInfo
import leased, connections, market_vault

TERM = 30 * 86400
NANO = 10**9
ADVANCE = 100_000_000
BUFFER = 5_000_000
lock = asyncio.Lock()


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sol_stock(
    ref TEXT PRIMARY KEY, owner INTEGER, slug TEXT, address TEXT, rate INTEGER,
    created INTEGER, state TEXT, account TEXT)""")
    db.execute(
        "CREATE TABLE IF NOT EXISTS sol_art(slug TEXT PRIMARY KEY COLLATE NOCASE, emoji TEXT, retry INTEGER)"
    )


def ton(n):
    return format(Decimal(n) / NANO, "f").replace(".", ",")


def candidate(o):
    rate = int(o["price_per_day"])
    if not (
        0 < rate <= 10_000_000
        and o.get("is_sellable_during_rent") is False
        and int(o["min_duration"]) <= TERM <= int(o["max_duration"])
        and Decimal(str(o.get("discount_per_day") or 0)) * 29 >= 50
    ):
        return
    row = leased.parse_item(dict(o, end_time=1))
    if row and not row[0].startswith("@"):
        return (*row[:2], rate)


async def quote(db, address, rate):
    data = await leased.api(
        address + "/pay/",
        dict(duration=TERM, price_per_day=str(rate), sale_during_rent=False),
        db=db,
    )
    tx = data["transaction"]
    (msg,) = tx["messages"]
    if (
        int(msg["amount"]) != rate * 15 + ADVANCE
        or not msg.get("payload")
        or msg.get("stateInit")
        or int(tx["validUntil"]) <= time.time() + 10
    ):
        raise ValueError("Цена или комиссия изменилась. Повтори подбор.")
    return {k: msg[k] for k in ("address", "amount", "payload")}, int(tx["validUntil"])


async def scan(db, budget, limit=100):
    params = dict(limit=100, sort_by="price_per_day", include_sellable="false")
    seen = set()
    found = []
    for _ in range(limit):
        data = await leased.api("gifts/", params=params, db=db)
        for o in data["items"]:
            if int(o["price_per_day"]) > 10_000_000:
                return found, len(seen)
            if o["nft_address"] in seen:
                continue
            seen.add(o["nft_address"])
            offer = candidate(o)
            if not offer:
                continue
            slug, addr, rate = offer
            gross = rate * 15 + ADVANCE + BUFFER
            if gross > budget:
                continue
            if db.execute(
                "SELECT 1 FROM sol_pool WHERE slug=? UNION SELECT 1 FROM sol_paid_nft WHERE address=? AND until>unixepoch()",
                (slug, addr),
            ).fetchone():
                continue
            try:
                await quote(db, addr, rate)
            except (ValueError, KeyError):
                continue
            found.append(offer)
            budget -= gross
            if len(found) == 4 or budget <= ADVANCE + BUFFER:
                return found, len(seen)
        if not data.get("cursor"):
            break
        params["cursor"] = data["cursor"]
    return found, len(seen)


def account(db):
    import hashlib

    return hashlib.sha256((market_vault.token(db) or "").encode()).hexdigest()


def button(label, action):
    return Button(text=label, callback_data="menu:stock" + action)


async def panel(db, owner, page):
    import rent_app

    text = "<b>Аренда NFT · пополнение каталога</b>\n30 дней · до 0,01 TON/сутки до скидки · строго −50 %\n"
    rows = []
    if page == "stock:sync":
        total = await leased.sync(db)
        text += f"\nMarketapp · {total} аренд\n"
        if not total:
            text += "Проверь, что ключ Marketapp выпущен для кошелька, с которого ты арендовал подарок."
        else:
            text += leased.report(db)[:640]
            rows.append([button("Открыть все подходящие подарки", ":open")])
    elif page == "stock:open":
        await leased.sync(db)
        await leased.require_account(db, owner)
        ids = [
            i
            for (
                i,
            ) in db.execute("""SELECT id FROM sol_pool WHERE sale<0 AND slug NOT LIKE '@%'
        AND NOT EXISTS(SELECT 1 FROM sol_jobs WHERE item=sol_pool.id AND state IN ('pending','active','verify','sold'))""")
            if leased.eligible(leased.lease(db, i))
        ]
        leased.enable(db, ids)
        with db:
            db.executemany(
                "INSERT OR IGNORE INTO sol_alerts SELECT ?,uid FROM sol_people WHERE watch=1 AND uid!=?",
                [(-i, owner) for i in ids],
            )
        text += f"\nВ бесплатный каталог добавлено подарков · {len(ids)}"
    elif page.startswith("stock:scan:"):
        budget = int(page.split(":")[-1])
        if budget not in (300, 550, 800, 1100) or lock.locked():
            raise ValueError("Подбор уже идёт. Дождись результата.")
        async with lock:
            marker = account(db)
            await leased.require_account(db, owner)
            await leased.sync(db)
            offers, count = await scan(db, budget * 10**6)
            if marker != account(db):
                raise ValueError("Подключение изменилось.")
            text += f"\nПроверено {count} · бюджет {ton(budget * 10**6)} TON\n"
            batch = secrets.token_hex(6)
            now = int(time.time())
            with db:
                db.execute(
                    "DELETE FROM sol_stock WHERE created<unixepoch()-86400 OR (owner=? AND state='ready')",
                    (owner,),
                )
                for idx, (slug, addr, rate) in enumerate(offers):
                    ref = batch + str(idx)
                    db.execute(
                        "INSERT INTO sol_stock VALUES(?,?,?,?,?,?,?,?)",
                        (ref, owner, slug, addr, rate, now, "ready", marker),
                    )
                    text += f"\n{slug} · {ton(rate * 15)} + 0,1"
            if offers:
                total = sum(r * 15 + ADVANCE for _, _, r in offers)
                text += f"\n\n<b>К переводу {ton(total)} TON</b> с авансом. Резерв на комиссию кошелька {ton(BUFFER * len(offers))} TON. Проверь итог перед подписью."
                if (
                    rent_app.origin().startswith("https://")
                    and connections.settings(db)[1]
                ):
                    rows.append(
                        [
                            Button(
                                text="Проверить в кошельке",
                                style="success",
                                web_app=WebAppInfo(
                                    url=rent_app.origin()
                                    + "/rent/stock.html?ref="
                                    + batch
                                ),
                            )
                        ]
                    )
                else:
                    text += "\nВыбери 30 дней на Marketapp и проверь скидку. Для общей подписи нужны RENT_ORIGIN и /tonaddress."
                    rows.append(
                        [button("Открыть лоты на Marketapp", ":links:" + batch)]
                    )
            else:
                text += (
                    "\nНет подтверждённых лотов в бюджете со скидкой 50 % на 30 дней."
                )
    elif page.startswith("stock:links:"):
        items = selection(db, owner, page.split(":")[-1])
        activate(db, owner, items)
        text += "\nВыбери 30 дней для каждого лота и сверь сумму до подтверждения. Проверяю аренды в течение часа.\n"
        for _, slug, addr, rate in items:
            rows.append(
                [
                    Button(
                        text=f"{slug} · {ton(rate * 15 + ADVANCE)} TON",
                        url=f"https://marketapp.org/nft/{addr}/?to=rent",
                    )
                ]
            )
    else:
        text += "\nВыбери бюджет на одну подборку до 4 подарков. На каждый закладываю 0,1 TON аванса и 0,005 на комиссию. Подпись только в кошельке.\n\nПосле проверки аренды подарок появится в «Бесплатные NFT». Профиль возврата подключается через /nftreturn."
        pending = db.execute(
            "SELECT COUNT(*) FROM sol_stock WHERE state='waiting' AND owner=? AND created>unixepoch()-3600",
            (owner,),
        ).fetchone()[0]
        if pending:
            text += f"\nОжидают подтверждения Marketapp · {pending}"
        rows = [
            [button(ton(n * 10**6) + " TON", ":scan:" + str(n)) for n in pair]
            for pair in [(300, 550), (800, 1100)]
        ]
    if page == "stock":
        rows.append([button("Проверить мои аренды", ":sync")])
    if page == "stock:open":
        rows.append([Button(text="Посмотреть бесплатные NFT", callback_data="club:list", style="success")])
    if page != "stock":
        rows.append([button("К подбору", "")])
    rows.append([Button(text="В штаб", callback_data="menu:panel")])
    return text, rows


def selection(db, owner, batch):
    rows = db.execute(
        """SELECT ref,slug,address,rate FROM sol_stock WHERE substr(ref,1,12)=?
    AND owner=? AND account=? AND state='ready' AND created>unixepoch()-600 ORDER BY ref""",
        (batch, owner, account(db)),
    ).fetchall()
    if not rows:
        raise ValueError("Подборка устарела. Запусти поиск заново.")
    return rows


def activate(db, owner, items):
    with db:
        if selection(db, owner, items[0][0][:12]) != items:
            raise ValueError("Обнови подборку.")
        for ref, slug, addr, _ in items:
            if db.execute(
                "SELECT 1 FROM sol_pool WHERE slug=? UNION SELECT 1 FROM sol_stock WHERE address=? AND state='waiting' AND created>unixepoch()-3600",
                (slug, addr),
            ).fetchone():
                raise ValueError("Лот уже выбран.")
            db.execute(
                "UPDATE sol_stock SET state='waiting',created=unixepoch() WHERE ref=?",
                (ref,),
            )


async def transaction(db, owner, batch, wallet):
    from storefront.providers import raw

    if not wallet or raw(wallet) != raw(connections.settings(db)[1]):
        raise ValueError()
    items = selection(db, owner, batch)
    messages = []
    until = int(time.time()) + 150
    for _, _, addr, rate in items:
        msg, expires = await quote(db, addr, rate)
        messages.append(msg)
        until = min(until, expires)
    if until < time.time() + 10:
        raise ValueError()
    activate(db, owner, items)
    return dict(
        validUntil=until, messages=messages, network="-239", **{"from": raw(wallet)}
    )


async def publish(db, owner):
    waiting = db.execute(
        """SELECT ref,slug,address,created,account FROM sol_stock
    WHERE owner=? AND state='waiting' AND created>unixepoch()-3600""",
        (owner,),
    ).fetchall()
    if not waiting:
        return []
    await leased.sync(db)
    await leased.require_account(db, owner)
    opened = []
    with db:
        for ref, slug, addr, start, marker in waiting:
            if marker != account(db):
                continue
            row = db.execute(
                """SELECT p.id FROM sol_pool p JOIN sol_leases l ON p.id=l.item
            WHERE slug=? AND address=? AND sale=-1 AND expires BETWEEN ? AND unixepoch()+?
            AND NOT EXISTS(SELECT 1 FROM sol_jobs WHERE item=p.id)""",
                (slug, addr, start + TERM - 60, TERM + 60),
            ).fetchone()
            if not row or not leased.eligible(leased.lease(db, row[0])):
                continue
            db.execute("UPDATE sol_pool SET sale=0 WHERE id=?", row)
            db.execute("UPDATE sol_stock SET state='done' WHERE ref=?", (ref,))
            db.execute(
                "INSERT OR IGNORE INTO sol_alerts SELECT ?,uid FROM sol_people WHERE watch=1 AND uid!=?",
                (-row[0], owner),
            )
            opened.append(slug)
    return opened


async def artwork(bot, db, owner):
    import gift_art
    from aiogram.exceptions import TelegramRetryAfter

    while True:
        try:
            changed = await gift_art.process(bot, db, owner)
            delay = 2 if changed else 10
        except TelegramRetryAfter as exc:
            delay = exc.retry_after + 1
        except Exception as exc:
            logging.warning("Gift emoji: %s", type(exc).__name__)
            delay = 10
        await asyncio.sleep(delay)


async def worker(bot, db, owner):
    task = asyncio.create_task(artwork(bot, db, owner))
    try:
        await watch_stock(bot, db, owner)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def watch_stock(bot, db, owner):

    while True:
        try:
            opened = await publish(db, owner)
            if opened:
                await bot.send_message(
                    owner, "В бесплатном каталоге\n" + "\n".join(opened)
                )
        except Exception as exc:
            logging.warning("Stock sync: %s", type(exc).__name__)
        await asyncio.sleep(25)


tasks = set()


def launch(db, uid, page, message):
    from cards import show_card
    from aiogram.types import InlineKeyboardMarkup

    async def render():
        try:
            text, rows = await panel(db, uid, page)
            await show_card(
                message,
                "panel",
                text,
                InlineKeyboardMarkup(inline_keyboard=rows),
                "HTML",
                edit=True,
            )
        except Exception as exc:
            logging.warning("Stock panel: %s", type(exc).__name__)
            await message.answer(
                str(exc)
                if isinstance(exc, leased.Refusal)
                else "Проверь /nftreturn, подключение Marketapp и актуальность подборки. Повтори поиск."
            )

    if page.startswith("stock:scan:") and tasks:
        return
    task = asyncio.create_task(render())
    tasks.add(task)
    task.add_done_callback(tasks.discard)
