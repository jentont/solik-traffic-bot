"""Solik reward inventory. Only confirmed handovers start the 24h timer."""

import asyncio, os, re, secrets, time
from datetime import datetime
import aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, LabeledPrice
from aiogram.exceptions import TelegramAPIError
from icons import premium_button
from operations import MSK, stamp

router = Router()
DAY = 86400
PRICE = 2000
PREM = {3: 1000, 6: 1500, 12: 2500}


def setup(db):
    db.executescript("""
 CREATE TABLE IF NOT EXISTS sol_people(uid INTEGER PRIMARY KEY,invite TEXT UNIQUE,watch INTEGER DEFAULT 0);
 CREATE TABLE IF NOT EXISTS sol_points(ref TEXT PRIMARY KEY,uid INTEGER,delta INTEGER,at INTEGER DEFAULT(unixepoch()));
 CREATE INDEX IF NOT EXISTS sol_bal ON sol_points(uid);
 CREATE TABLE IF NOT EXISTS sol_pool(id INTEGER PRIMARY KEY,slug TEXT UNIQUE COLLATE NOCASE,sale INTEGER);
 CREATE TABLE IF NOT EXISTS sol_jobs(id INTEGER PRIMARY KEY,uid INTEGER,item INTEGER,kind TEXT,cost INTEGER,state TEXT,until INTEGER);
 CREATE UNIQUE INDEX IF NOT EXISTS sol_lock ON sol_jobs(item) WHERE state IN ('pending','active','sold','verify');
 CREATE TABLE IF NOT EXISTS sol_alerts(job INTEGER,uid INTEGER,PRIMARY KEY(job,uid));
 CREATE TABLE IF NOT EXISTS sol_video(id INTEGER PRIMARY KEY,uid INTEGER,url TEXT UNIQUE,award INTEGER);
 CREATE TABLE IF NOT EXISTS sol_pay(ref TEXT PRIMARY KEY,uid INTEGER,months INTEGER,price INTEGER,state TEXT,charge TEXT UNIQUE);
 """)


def balance(db, u):
    return db.execute(
        "SELECT coalesce(sum(delta),0) FROM sol_points WHERE uid=?", (u,)
    ).fetchone()[0]


def register(db, u, ref="", fresh=False):
    with db:
        if (
            db.execute(
                "INSERT OR IGNORE INTO sol_people(uid,invite) VALUES(?,?)",
                (u, secrets.token_urlsafe(12)),
            ).rowcount
            and fresh
            and ref.startswith("friend_")
        ):
            db.execute(
                "INSERT OR IGNORE INTO sol_points(ref,uid,delta) SELECT ?,uid,1000 FROM sol_people WHERE invite=? AND uid!=?",
                (f"friend:{u}", ref[7:], u),
            )
    return db.execute("SELECT invite FROM sol_people WHERE uid=?", (u,)).fetchone()[0]


def book(db, u, item, kind, amount):
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT sale FROM sol_pool WHERE id=?", (item,)).fetchone()
        if (
            not row
            or row[0] < 0
            or kind not in ("rent", "buy")
            or amount <= 0
            or amount != (PRICE if kind == "rent" else row[0])
        ):
            raise ValueError("Цена изменилась. Открой каталог заново.")
        if balance(db, u) < amount:
            raise ValueError("Недостаточно S. Открой «Заработать S».")
        cur = db.execute(
            "INSERT OR IGNORE INTO sol_jobs(uid,item,kind,cost,state) VALUES(?,?,?,?,'pending')",
            (u, item, kind, amount),
        )
        if not cur.rowcount:
            raise ValueError("Этот подарок уже занят.")
        db.execute(
            "INSERT INTO sol_points(ref,uid,delta) VALUES(?,?,?)",
            (f"hold:{cur.lastrowid}", u, -amount),
        )
        return cur.lastrowid


def finish(db, job, action):
    with db:
        db.execute("BEGIN IMMEDIATE")
        r = db.execute(
            "SELECT uid,item,kind,cost,state FROM sol_jobs WHERE id=?", (job,)
        ).fetchone()
        if not r:
            raise ValueError("Нет заявки")
        u, item, k, cost, state = r
        if state == "pending" and action == "cancel":
            db.execute(
                "INSERT INTO sol_points(ref,uid,delta) VALUES(?,?,?)",
                (f"return:{job}", u, cost),
            )
            status = "cancelled"
        elif state == "pending" and action == "issued":
            status = "active" if k == "rent" else "sold"
        elif state == "verify" and action == "free":
            status = "ended"
        else:
            raise ValueError("Проверь статус заявки.")
        db.execute(
            "UPDATE sol_jobs SET state=?,until=? WHERE id=?",
            (status, int(time.time()) + DAY if status == "active" else None, job),
        )
        if status in ("ended", "cancelled"):
            db.execute(
                "INSERT OR IGNORE INTO sol_alerts SELECT ?,uid FROM sol_people WHERE watch=1 AND uid!=?",
                (job, u),
            )
        return u, status


def award(db, i, n):
    if not 0 <= n <= 100000:
        raise ValueError("Укажи от 0 до 100000 S.")
    with db:
        r = db.execute(
            "UPDATE sol_video SET award=? WHERE id=? AND award IS NULL RETURNING uid",
            (n, i),
        ).fetchone()
        if not r:
            raise ValueError("Видео уже проверено или не найдено.")
        db.execute(
            "INSERT INTO sol_points(ref,uid,delta) VALUES(?,?,?)",
            (f"video:{i}", r[0], n),
        )


def key(label, data):
    return premium_button(text=label, callback_data="club:" + data)


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def catalog(db, u, offset=0):
    watch = db.execute("SELECT watch FROM sol_people WHERE uid=?", (u,)).fetchone()[0]
    text = f"Коллекция Солика · {balance(db, u)} S\n\n24 часа за 2 000 S. Без оплаты деньгами. Время идёт с подтверждения выдачи."
    rows = []
    gifts = db.execute(
        """SELECT p.id,slug,sale,state,until FROM sol_pool p LEFT JOIN sol_jobs j ON j.item=p.id AND state IN ('pending','active','verify','sold') WHERE sale>=0 AND (state IS NULL OR state!='sold') ORDER BY state IS NOT NULL,p.id LIMIT 6 OFFSET ?""",
        (offset,),
    ).fetchall()
    for i, slug, sale, state, end in gifts[:5]:
        text += f"\n\n{slug} · " + (
            "до " + stamp(end) + " МСК" if end else "занят" if state else "свободен"
        )
        if not state:
            rows.append([key(slug, f"lot:{i}")])
    if not gifts:
        text += "\n\nСвободных подарков пока нет."
    nav = []
    if offset:
        nav.append(key("Назад", f"list:{offset - 5}"))
    if len(gifts) > 5:
        nav.append(key("Ещё", f"list:{offset + 5}"))
    if nav:
        rows.append(nav)
    rows += [
        [
            key(
                "Отключить уведомления" if watch else "Сообщить, когда освободится",
                f"watch:{1 - watch}",
            )
        ],
        [key("Заработать S", "earn"), key("Мои NFT", "mine")],
        [key("Marketapp", "market")],
    ]
    return text, rows


@router.message(
    F.chat.type == "private",
    Command(
        "nftadd",
        "nftjob",
        "tiktok",
        "videoaward",
        "nftadmin",
        "nftremove",
        "pair",
        "unpair",
    ),
)
async def commands(message, command, net, manager, username, bot):
    db = net.db
    u = message.from_user.id
    args = (command.args or "").strip()
    cmd = command.command
    try:
        if cmd in ("pair", "unpair"):
            from storefront.bridge import bot_link

            return await message.answer(bot_link(u, cmd))
        if cmd == "tiktok":
            if not re.fullmatch(
                r"https://(?:www\.)?tiktok\.com/@[\w.]{1,40}/video/[0-9]{10,25}", args
            ):
                raise ValueError("Пришли /tiktok и полную ссылку без параметров.")
            args = "https://www.tiktok.com/@" + args.split("/@")[1].lower()
            with db:
                if db.execute(
                    "SELECT 1 FROM sol_video WHERE uid=? AND award IS NULL", (u,)
                ).fetchone():
                    raise ValueError("Дождись проверки предыдущего видео.")
                cur = db.execute(
                    "INSERT OR IGNORE INTO sol_video(uid,url) VALUES(?,?)", (u, args)
                )
                if not cur.rowcount:
                    raise ValueError("Уже отправлено.")
            return await message.answer(f"Видео №{cur.lastrowid} на проверке.")
        if u != manager:
            return
        if cmd == "nftadmin":
            lines = [
                f"Premium · сверить {ref} · {u}"
                for ref, u in db.execute(
                    "SELECT ref,uid FROM sol_pay WHERE state='review' LIMIT 5"
                )
            ]
            lines += [
                "/nftadd PlushPepe-123 30000 · 0 без продажи",
                "/nftremove ID · убрать свободный лот",
                "/nftjob номер issued после выдачи, cancel для возврата S, free после проверки отвязки",
                "/videoaward номер сумма · 0 отказ",
            ]
            lines += [
                f"№{i} · {s} · {k} · {state} · {uid}"
                for i, s, k, state, uid in db.execute(
                    "SELECT j.id,slug,kind,state,uid FROM sol_jobs j JOIN sol_pool p ON p.id=item WHERE state IN ('pending','verify') ORDER BY j.id LIMIT 20"
                )
            ]
            lines += [
                f"Видео №{i} · {uid} · {url}"
                for i, uid, url in db.execute(
                    "SELECT id,uid,url FROM sol_video WHERE award IS NULL LIMIT 10"
                )
            ]
            lines += [
                f"Лот {i} · {s}"
                for i, s in db.execute("SELECT id,slug FROM sol_pool LIMIT 20")
            ]
            return await message.answer("\n".join(lines)[:4000])
        if cmd == "nftremove":
            with db:
                if not db.execute(
                    "UPDATE sol_pool SET sale=-1 WHERE id=? AND NOT EXISTS(SELECT 1 FROM sol_jobs WHERE item=sol_pool.id AND state IN ('pending','verify','sold','active'))",
                    (int(args),),
                ).rowcount:
                    raise ValueError("Лот занят или отсутствует.")
        elif cmd == "nftadd":
            slug, price = args.split()
            if (
                not re.fullmatch("[A-Za-z]{2,45}-[1-9][0-9]{0,10}", slug)
                or not 0 <= int(price) <= 10**9
            ):
                raise ValueError("Проверь название и цену.")
            with db:
                db.execute(
                    "INSERT INTO sol_pool(slug,sale) VALUES(?,?) ON CONFLICT(slug) DO UPDATE SET sale=excluded.sale",
                    (slug, int(price)),
                )
        elif cmd == "videoaward":
            i, n = map(int, args.split())
            award(db, i, n)
        elif cmd == "nftjob":
            i, a = args.split()
            finish(db, int(i), a)
        else:
            return
        await message.answer("Сохранено · /nftadmin")
    except (ValueError, OverflowError) as e:
        await message.answer(str(e)[:160] + " · Проверь формат.")


async def daily(db, u, bot, username):
    profile = await bot.get_chat(u)
    if not re.search(
        r"(?<!\w)@" + re.escape(username) + r"(?!\w)", profile.bio or "", re.I
    ):
        raise ValueError("Добавь @" + username + " в описание профиля.")
    gifts = await bot.get_user_gifts(
        user_id=u,
        exclude_unlimited=True,
        exclude_limited_upgradable=True,
        exclude_limited_non_upgradable=True,
        limit=5,
    )
    n = sum(g.type == "unique" for g in gifts.gifts)
    bonus = 50 if n >= 5 else 25 if n else 10
    with db:
        if not db.execute(
            "INSERT OR IGNORE INTO sol_points(ref,uid,delta) VALUES(?,?,?)",
            (f"bio:{u}:{datetime.now(MSK).date()}", u, bonus),
        ).rowcount:
            raise ValueError("Сегодня бонус уже получен.")
    return bonus


async def market():
    token = os.getenv("MARKETAPP_TOKEN")
    if not token:
        return "Каталог Marketapp пока не подключён.", []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=7)) as s:
        async with s.get(
            "https://api.marketapp.org/v1/rent/gifts/",
            params={"sort_by": "price_per_day", "limit": 40},
            headers={"Authorization": token},
            allow_redirects=False,
        ) as r:
            if r.status != 200:
                raise ValueError("Каталог временно недоступен.")
            items = (await r.json())["items"]
    rows = []
    for it in items:
        if int(it["min_duration"]) <= DAY <= int(it["max_duration"]) and re.fullmatch(
            r"[a-zA-Z0-9_-]{48}", it["nft_address"]
        ):
            rows.append(
                [
                    premium_button(
                        text=f"{it['nft_name']} · {int(it['price_per_day']) / 1e9:g} TON",
                        url=f"https://marketapp.org/nft/{it['nft_address']}/",
                    )
                ]
            )
            if len(rows) == 6:
                break
    return (
        "Marketapp · предложения на сутки\nОформление на стороне площадки."
        if rows
        else "Нет доступных лотов на сутки.",
        rows,
    )


@router.callback_query(F.data.startswith("club:"), F.message.chat.type == "private")
async def click(call, net, bot, username, manager):
    db = net.db
    u = call.from_user.id
    invite = register(db, u)
    _, a, *v = call.data.split(":")
    rows = []
    try:
        if a == "watch":
            with db:
                db.execute(
                    "UPDATE sol_people SET watch=? WHERE uid=?", (int(v[0]) == 1, u)
                )
        if a in ("watch", "list"):
            text, rows = catalog(db, u, int(v[0]) if a == "list" and v else 0)
        elif a == "market":
            text, rows = await market()
        elif a == "mine":
            text = "Мои заявки · МСК"
            states = dict(
                pending="на проверке",
                active="аренда",
                sold="куплен",
                verify="сверка возврата",
                cancelled="возврат S",
                ended="завершено",
            )
            for i, s, k, state, end in db.execute(
                "SELECT j.id,slug,kind,state,until FROM sol_jobs j JOIN sol_pool p ON p.id=item WHERE uid=? ORDER BY j.id DESC LIMIT 10",
                (u,),
            ):
                text += f"\n№{i} · {s} · {states[state]}" + (
                    " до " + stamp(end) if end else ""
                )
        elif a in ("earn", "daily"):
            text = (
                (
                    f"Получено {await daily(db, u, bot, username)} S\n"
                    if a == "daily"
                    else ""
                )
                + f"Баланс · {balance(db, u)} S\n\nНовый друг · 1 000 S за первый запуск по ссылке\nhttps://t.me/{username}?start=friend_{invite}\n\nДобавь @{username} в био и забирай бонус раз в день по Москве. Без NFT · 10 S, с 1–4 видимыми NFT · 25 S, с 5 и больше · 50 S.\n\nВидео о Солике · /tiktok ссылка\nСумму определяет владелец после проверки.\n\nПривязка профиля сайта · /pair"
            )
            rows = [[key("Проверить профиль", "daily")]]
        elif a == "lot":
            item = int(v[0])
            r = db.execute(
                "SELECT slug,sale FROM sol_pool WHERE id=? AND sale>=0", (item,)
            ).fetchone()
            if not r:
                raise ValueError("Лот недоступен.")
            text = f"{r[0]} · {balance(db, u)} S\n\nПодтверди резерв. S замораживаются до ручной выдачи. При отказе они вернутся. Для связи используй /help и номер заявки."
            rows = [
                [premium_button(text="Посмотреть NFT", url="https://t.me/nft/" + r[0])],
                [key("Аренда · 2 000 S / сутки", f"rent:{item}:{PRICE}")],
            ]
            if r[1]:
                rows.append([key(f"Купить навсегда · {r[1]} S", f"buy:{item}:{r[1]}")])
        elif a in ("rent", "buy"):
            job = book(db, u, int(v[0]), a, int(v[1]))
            text = f"Заявка №{job} · ожидает выдачи. Свяжись с командой через /help. Не передавай ключи кошелька."
            try:
                await bot.send_message(manager, f"Новая заявка NFT №{job} · /nftadmin")
            except TelegramAPIError:
                pass
        elif a == "premium":
            text = "Telegram Premium для себя · оплата в Stars"
            if os.getenv("PREMIUM_SALES") == "1":
                rows = [
                    [key(f"{m} мес. · {p} ⭐", f"invoice:{m}")] for m, p in PREM.items()
                ]
            else:
                text += "\nПродажи ещё не открыты."
        elif a == "invoice" and os.getenv("PREMIUM_SALES") == "1":
            m = int(v[0])
            cost = PREM[m]
            ref = "premium_" + secrets.token_hex(12)
            with db:
                db.execute(
                    "INSERT INTO sol_pay VALUES(?,?,?,?,'new',NULL)", (ref, u, m, cost)
                )
            await bot.send_invoice(
                chat_id=u,
                title="Telegram Premium",
                description=f"Подписка на {m} мес. для вашего аккаунта. Поддержка /paysupport",
                payload=ref,
                currency="XTR",
                prices=[LabeledPrice(label="Premium", amount=cost)],
                provider_token="",
            )
            return await call.answer()
        else:
            raise ValueError("Открой меню заново.")
        if a not in ("list", "watch"):
            rows.append([key("Коллекция", "list")])
        rows.append([premium_button(text="В меню", callback_data="menu:home")])
        await call.answer()
        await call.message.answer(
            text, reply_markup=kb(rows), disable_web_page_preview=True
        )
    except (TelegramAPIError, aiohttp.ClientError, TimeoutError, KeyError):
        await call.answer("Сервис временно недоступен", show_alert=True)
    except ValueError as exc:
        await call.answer(str(exc)[:160], show_alert=True)


@router.pre_checkout_query(F.invoice_payload.startswith("premium_"))
async def verify(pre_checkout_query, net, bot):
    q = pre_checkout_query
    ok = False
    if (
        os.getenv("PREMIUM_SALES") == "1"
        and q.currency == "XTR"
        and (await bot.get_my_star_balance()).amount >= q.total_amount
    ):
        with net.db:
            ok = bool(
                net.db.execute(
                    "UPDATE sol_pay SET state='checkout' WHERE ref=? AND uid=? AND price=? AND state='new'",
                    (q.invoice_payload, q.from_user.id, q.total_amount),
                ).rowcount
            )
    await q.answer(
        ok=ok, error_message=None if ok else "Счёт недоступен. Попробуй позже."
    )


@router.message(F.successful_payment.invoice_payload.startswith("premium_"))
async def paid(message, net, bot, manager):
    p = message.successful_payment
    u = message.from_user.id
    if p.currency != "XTR":
        return
    with net.db:
        row = net.db.execute(
            "UPDATE OR IGNORE sol_pay SET state='review',charge=? WHERE ref=? AND uid=? AND price=? AND state='checkout' RETURNING months",
            (p.telegram_payment_charge_id, p.invoice_payload, u, p.total_amount),
        ).fetchone()
    if not row:
        return
    try:
        ok = await bot.gift_premium_subscription(
            user_id=u, month_count=row[0], star_count=p.total_amount
        )
    except TelegramAPIError:
        ok = False
    if ok:
        with net.db:
            net.db.execute(
                "UPDATE sol_pay SET state='done' WHERE ref=?", (p.invoice_payload,)
            )
        await message.answer("Premium отправлен.")
    else:
        await message.answer("Оплата получена, нужна сверка. Поддержка /paysupport")
        await bot.send_message(manager, f"Сверить Premium · {u} · {p.invoice_payload}")


async def worker(bot, db, owner=None):
    while True:
        with db:
            expired = db.execute(
                "UPDATE sol_jobs SET state='verify' WHERE state='active' AND until<=unixepoch() RETURNING id"
            ).fetchall()
            db.execute(
                "DELETE FROM sol_alerts WHERE uid NOT IN (SELECT uid FROM sol_people WHERE watch=1) OR job IN (SELECT id FROM sol_jobs WHERE item IN (SELECT item FROM sol_jobs WHERE state IN ('pending','active','verify','sold') UNION SELECT id FROM sol_pool WHERE sale<0))"
            )
            row = db.execute(
                "SELECT a.job,a.uid,p.id,slug FROM sol_alerts a JOIN sol_jobs j ON j.id=a.job JOIN sol_pool p ON p.id=j.item LIMIT 1"
            ).fetchone()
            if row:
                db.execute(
                    "DELETE FROM sol_alerts WHERE job=? AND uid=?", tuple(row[:2])
                )
        if owner and expired:
            try:
                await bot.send_message(
                    owner,
                    "Срок аренды истёк. Проверь отвязку в /nftadmin · заявки "
                    + ", ".join(str(job[0]) for job in expired),
                )
            except TelegramAPIError:
                pass
        if row:
            _, uid, i, slug = row
            try:
                await bot.send_message(
                    uid,
                    f"Снова доступен · {slug}\n2 000 S за 24 часа",
                    reply_markup=kb(
                        [
                            [key("Арендовать", f"lot:{i}")],
                            [key("Отключить уведомления", "watch:0")],
                        ]
                    ),
                )
            except TelegramAPIError:
                pass
        await asyncio.sleep(0.2 if row else 15)
