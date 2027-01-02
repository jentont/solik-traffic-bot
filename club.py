"""Solik reward inventory. Only confirmed handovers start the rental timer."""

import asyncio, os, re, secrets, time
from datetime import datetime
import aiohttp
import availability
import leased, market_vault, stock, fragment_link
from aiogram.types import ForceReply
from cards import show_card
from rentals import key, market, normalize, rental, CATEGORIES
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, LabeledPrice
from aiogram.exceptions import TelegramAPIError
from icons import premium_button, coin, rich
from operations import MSK, stamp

router = Router()
import pricing
PREM = {3: 1000, 6: 1500, 12: 2500}


def setup(db):
    import star_coins
    star_coins.setup(db)
    pricing.setup(db)
    leased.setup(db)
    stock.setup(db)
    fragment_link.setup(db)
    market_vault.setup(db)
    db.executescript("""
 CREATE TABLE IF NOT EXISTS sol_rental_terms(
    job INTEGER PRIMARY KEY, seconds INTEGER NOT NULL);
 CREATE TABLE IF NOT EXISTS sol_confirmations(
    token TEXT PRIMARY KEY, uid INTEGER, item INTEGER, slug TEXT, cost INTEGER,
    term INTEGER, deadline INTEGER, origin TEXT, address TEXT);
 CREATE INDEX IF NOT EXISTS sol_confirm_until ON sol_confirmations(deadline);
 CREATE INDEX IF NOT EXISTS sol_confirm_user ON sol_confirmations(uid,origin);
 CREATE TABLE IF NOT EXISTS sol_connection_started(
    job INTEGER PRIMARY KEY, started INTEGER NOT NULL);
 CREATE TABLE IF NOT EXISTS sol_people(uid INTEGER PRIMARY KEY,invite TEXT UNIQUE,watch INTEGER DEFAULT 0);
 CREATE TABLE IF NOT EXISTS sol_points(ref TEXT PRIMARY KEY,uid INTEGER,delta INTEGER,at INTEGER DEFAULT(unixepoch()));
 CREATE INDEX IF NOT EXISTS sol_bal ON sol_points(uid);
 CREATE TABLE IF NOT EXISTS sol_pool(id INTEGER PRIMARY KEY,slug TEXT UNIQUE COLLATE NOCASE,sale INTEGER);
 CREATE TABLE IF NOT EXISTS sol_jobs(id INTEGER PRIMARY KEY,uid INTEGER,item INTEGER,kind TEXT,cost INTEGER,state TEXT,until INTEGER);
 CREATE UNIQUE INDEX IF NOT EXISTS sol_lock ON sol_jobs(item) WHERE state IN ('pending','active','sold','verify');
 CREATE TABLE IF NOT EXISTS sol_alerts(job INTEGER,uid INTEGER,PRIMARY KEY(job,uid));
 CREATE INDEX IF NOT EXISTS sol_jobs_due ON sol_jobs(state,until);
 CREATE INDEX IF NOT EXISTS sol_jobs_item ON sol_jobs(item);
 CREATE INDEX IF NOT EXISTS sol_jobs_person ON sol_jobs(uid,id);
 CREATE TABLE IF NOT EXISTS sol_video(id INTEGER PRIMARY KEY,uid INTEGER,url TEXT UNIQUE,award INTEGER);
 CREATE TABLE IF NOT EXISTS sol_pay(ref TEXT PRIMARY KEY,uid INTEGER,months INTEGER,price INTEGER,state TEXT,charge TEXT UNIQUE);
 """)


def premium():
    text = "Telegram Premium для себя · оплата в Stars"
    rows = []
    if os.getenv("PREMIUM_SALES") == "1":
        rows = [[key(f"{m} мес. · {p} ⭐", f"invoice:{m}")] for m, p in PREM.items()]
    else:
        text += "\nПродажи ещё не открыты."
    return text, rows


def balance(db, u):
    return db.execute(
        "SELECT coalesce(sum(delta),0) FROM sol_points WHERE uid=?", (u,)
    ).fetchone()[0]


def register(db, u):
    with db:
        db.execute("INSERT OR IGNORE INTO sol_people(uid) VALUES(?)", (u,))


def confirmation(db, uid, item, origin):
    row = next((r for r in inventory(db) if r[0] == item and not r[3]), None)
    if not row:
        raise ValueError("Подарок уже недоступен. Обнови каталог.")
    token = secrets.token_urlsafe(16)
    cost = pricing.rate(db, item)
    source = leased.lease(db, item)
    with db:
        db.execute("DELETE FROM sol_confirmations WHERE deadline<=unixepoch()")
        db.execute(
            """INSERT INTO sol_confirmations VALUES(?,?,?,?,?,?,unixepoch()+600,?,?)""",
            (token, uid, item, row[1], cost, leased.TERM, origin, source[0] if source else None),
        )
    return token, cost


def consume(db, uid, token, *, cancel=False):
    with db:
        row = db.execute(
            """DELETE FROM sol_confirmations WHERE token=? AND uid=? AND deadline>unixepoch()
               RETURNING item,slug,cost,term,origin,address""", (token, uid)
        ).fetchone()
    if not row:
        raise ValueError("Карточка устарела. Открой подарок заново.")
    item, slug, cost, term, origin, address = row
    if not cancel:
        check_offer(db, item, slug, cost, term, address)
    return row


def check_offer(db, item, slug, cost, term, address):
    current = db.execute(
        """SELECT p.slug,l.address FROM sol_pool p LEFT JOIN sol_leases l ON l.item=p.id
           WHERE p.id=? AND p.sale>=0""", (item,)
    ).fetchone()
    if (not current or tuple(current) != (slug, address) or term != leased.TERM
            or cost != pricing.rate(db, item)):
        raise ValueError("Условия аренды изменились. Открой подарок заново.")


def book(db, u, item, kind, amount, *, offer=None, pairing=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT sale,slug FROM sol_pool WHERE id=?", (item,)
        ).fetchone()
        if offer:
            check_offer(db, item, *offer)
        if row and row[1].startswith("@"):
            raise ValueError("Доступны только NFT-подарки.")
        source = leased.lease(db, item)
        if source and (kind != "rent" or not leased.eligible(source)):
            raise ValueError("Недостаточно времени для аренды.")
        rate = pricing.rate(db,item)
        if (
            not row
            or row[0] < 0
            or kind != "rent"
            or amount <= 0
            or amount != rate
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
        if pairing is not None:
            if not db.execute(
                "INSERT OR IGNORE INTO sol_pairings VALUES(?,?)", (pairing, cur.lastrowid)
            ).rowcount:
                raise ValueError("Ссылка уже использована. Выбери подарок и создай новую ссылку.")
            db.execute(
                "INSERT INTO sol_connection_started VALUES(?,unixepoch())",
                (cur.lastrowid,),
            )
        db.execute("INSERT INTO sol_rental_terms VALUES(?,?)", (cur.lastrowid, leased.TERM))
        db.execute("DELETE FROM sol_alerts WHERE job=? OR job IN (SELECT id FROM sol_jobs WHERE item=?)",(-item,item))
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
        saved = db.execute("SELECT seconds FROM sol_rental_terms WHERE job=?", (job,)).fetchone()
        seconds = saved[0] if saved else 300  # Reservations created before daily rentals.
        start = db.execute("SELECT started FROM sol_connection_started WHERE job=?", (job,)).fetchone()
        if state == "pending" and action == "cancel":
            db.execute(
                "INSERT INTO sol_points(ref,uid,delta) VALUES(?,?,?)",
                (f"return:{job}", u, cost),
            )
            status = "cancelled"
        elif state == "pending" and action == "issued":
            source = leased.lease(db, item)
            if source and (k != "rent" or not leased.eligible(source, 0, term=seconds)):
                raise ValueError("Срок аренды недостаточен. Проверь выдачу и верни S.")
            status = "active" if k == "rent" else "sold"
        elif state == "verify" and action == "free":
            status = "ended"
        else:
            raise ValueError("Проверь статус заявки.")
        began = start[0] if start else int(time.time())
        db.execute(
            "UPDATE sol_jobs SET state=?,until=? WHERE id=?",
            (status, began + seconds if status == "active" else None, job),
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


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def points(n):
    return f"{n:,}".replace(",", " ")


def duration():
    if leased.TERM == 86400:
        return "24 часа"
    return f"{leased.TERM // 60} мин" if leased.TERM % 60 == 0 else f"{leased.TERM} с"


def title(slug):
    if slug.startswith("@"):
        return slug
    name, number = slug.split("-")
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name) + " #" + number


def manage_listing(db, args, *, add, seed=False):
    ref, *rest = args.split(maxsplit=1) or [""]
    match = re.fullmatch(r"(?:(?:https?://)?t\.me/nft/)?([a-z]{2,45}-[1-9][0-9]{0,10})/?", ref, re.I | re.ASCII)
    by_id = not add and re.fullmatch("[1-9][0-9]{0,17}", ref)
    if not match and not by_id:
        raise ValueError("Укажи ссылку вида https://t.me/nft/ResistanceDog-14214 или ResistanceDog-14214.")
    price = None
    if rest or not add:
        value = rest[0].strip().lower() if rest else ""
        if not re.fullmatch(r"(?:[0-9]{1,9}|[0-9]{1,3}(?:\s[0-9]{3}){1,2})[кk]?", value):
            raise ValueError("Укажи цену в S, например 35000 или 35к.")
        price = int(re.sub(r"\s", "", value.rstrip("кk"))) * (1000 if value.endswith(("к", "k")) else 1)
        if not 1 <= price <= 999999999:
            raise ValueError("Цена должна быть от 1 до 999 999 999 S.")
    with db:
        if add:
            slug = match[1]
            if seed and not db.execute("INSERT OR IGNORE INTO sol_catalog_seeds VALUES(?)", (slug,)).rowcount:
                return
            db.execute("INSERT OR IGNORE INTO sol_pool(slug,sale) VALUES(?,-1)", (slug,))
        if by_id:
            row = db.execute("SELECT id,slug,sale FROM sol_pool WHERE id=? AND slug NOT LIKE '@%'", (int(ref),)).fetchone()
        else:
            row = db.execute("SELECT id,slug,sale FROM sol_pool WHERE slug=?", (match[1],)).fetchone()
        if not row:
            raise ValueError("Лот не найден. Сначала добавь NFT.")
        item, slug, sale = row
        if price is not None:
            db.execute("INSERT OR REPLACE INTO tariffs(code,value) VALUES(?,?)", ("n:" + slug.lower(), price))
        if add and not leased.publish_ready(db, item):
            db.execute("INSERT OR IGNORE INTO sol_publish_queue VALUES(?)", (item,))
        status = "Цена обновлена."
        if add:
            status = "В каталоге." if leased.eligible(leased.lease(db, item)) else "Ожидает доступности на сутки. Обнови /nftsync."
        return f"Лот №{item} · {slug} · {points(pricing.rate(db, item))} S за сутки. {status}"


def seed_catalog(db):
    manage_listing(db, "ResistanceDog-14214 35000", add=True, seed=True)


def inventory(db):
    return db.execute("""
        SELECT p.id,slug,sale,state,until FROM sol_pool p
        LEFT JOIN sol_jobs j ON j.item=p.id AND state IN ('pending','active','verify','sold')
        LEFT JOIN sol_leases l ON l.item=p.id
        WHERE sale>=0 AND p.slug NOT LIKE '@%' AND NOT EXISTS(SELECT 1 FROM sol_paid_nft x WHERE x.address=l.address AND x.until>unixepoch()) AND (state IS NULL OR state!='sold')
        AND (l.item IS NULL OR (l.available=1 AND l.expires>=unixepoch()+? AND l.checked>=unixepoch()-1800))
        ORDER BY state IS NOT NULL, slug COLLATE NOCASE
    """, (leased.TERM + leased.BUFFER,)).fetchall()


def pager(rows, count, offset, size, route):
    nav = []
    if offset:
        nav.append(key("‹ Назад", f"{route}:{max(0, offset - size)}"))
    if offset + size < count:
        nav.append(key("Далее ›", f"{route}:{offset + size}"))
    if nav:
        rows.append(nav)


def gift_button(db, item, button):
    icon = db.execute("SELECT emoji FROM sol_art a JOIN sol_pool p ON p.slug=a.slug WHERE p.id=?", (item,)).fetchone()
    update = {"style": "success"}
    if icon and icon[0]:
        update["icon_custom_emoji_id"] = icon[0]
    return button.model_copy(update=update)


def catalog(db, u, offset=0):
    groups = {}
    free = 0
    for i, slug, _, state, _ in inventory(db):
        if slug.startswith("@"):
            continue
        name = title(slug).split(" #")[0]
        groups.setdefault(name.casefold(), [name, i, 0, 0])
        groups[name.casefold()][2] += not state
        groups[name.casefold()][3] += 1
        free += not state
    text = (
        f"<b>Бесплатные NFT</b>\nТвой баланс · {points(balance(db, u))} S\n"
        f"Цена за {duration()} указана у каждого лота\n\n"
    )
    if free:
        text += f"<b>Свободно · {free}</b>\n<blockquote>Выбери подарок. Через сутки после выдачи его снова смогут арендовать.</blockquote>"
    elif groups:
        text += "Все подарки заняты."
    else:
        text += "Подарков пока нет."
    rows = []
    for name,i,n,total in list(groups.values())[offset : offset + 10]:
        label = name + (f" · {n}/{total}" if total > 1 else "")
        button = key(label if n else label + " · занят", f"models:{i}")
        rows.append([gift_button(db,i,button) if n else button])
    pager(rows, len(groups), offset, 10, "list")
    rows.extend([[key("Поиск по названию", "find:list")], [key("Заработать S", "earn")]])
    return text, rows


def models(db,u,item,offset=0):
    slug=db.execute("SELECT slug FROM sol_pool WHERE id=?",(item,)).fetchone()[0]
    group=slug.split("-")[0].lower()
    choices={}
    for i,name,_,state,_ in inventory(db):
        if name.split("-")[0].lower()==group:
            choices.setdefault(pricing.metadata(db,i)[0],i)
    if not any(choices):return gifts(db,u,"group",str(item))
    rows=[[key(model or "Без модели",f"model:{i}")] for model,i in list(choices.items())[offset:offset+8]]
    pager(rows,len(choices),offset,8,f"models:{item}")
    return "Выбери модель",rows+[[key("Все коллекции","list")]]

def gifts(db, u, mode, term="", offset=0):
    if mode == "handles":
        return catalog(db, u)
    items = inventory(db)
    back = "list"
    route = mode + ":" + term
    if mode in ("group","model"):
        ref = db.execute(
            "SELECT slug FROM sol_pool WHERE id=?", (int(term),)
        ).fetchone()
        if not ref or ref[0].startswith("@"):
            raise ValueError("Открой каталог заново.")
        label = title(ref[0]).split(" #")[0]
        items = [
            r
            for r in items
            if r[1].split("-")[0].lower() == ref[0].split("-")[0].lower()
        ]
        if mode=="model":
            model=pricing.metadata(db,int(term))[0]
            items=[r for r in items if pricing.metadata(db,r[0])[0]==model]
            from html import escape
            label+=" · "+escape(model or "Без модели")
    else:
        if not re.fullmatch("[a-z0-9_]{0,32}", term):
            raise ValueError("Проверь название.")
        items = [r for r in items if term in normalize(r[1])]
        label = f"Поиск · {term}"
    text = f"<b>{label}</b>\nТвой баланс: {points(balance(db, u))} S\n"
    text += f"Цена за {duration()} указана на кнопке"
    rows = []
    for i, slug, sale, state, end in items[offset : offset + 6]:
        if state:
            text += (
                "\n"
                + title(slug)
                + " · "
                + ("до " + stamp(end) + " МСК" if end else "занят")
            )
        else:
            suffix = f" · {points(pricing.rate(db,i))} S"
            rows.append(
                [
                    gift_button(db,i,key(
                        title(slug) + suffix,
                        f"lot:{i}:{route}:{offset}",
                    ))
                ]
            )
    if not items:
        text += "\n\nНичего не нашлось. Попробуй другое название."
    pager(rows, len(items), offset, 6, route)
    rows.append(
        [key("Поиск по названию", "find:list")]
    )
    rows.append(
        [
            key("Все коллекции", back),
            key("Заработать S", "earn"),
        ]
    )
    return text, rows


def lot(db, u, item, source="group", *, owner=None):
    r = next((x for x in inventory(db) if x[0] == item), None)
    if not r or r[3]:
        raise ValueError("Подарок уже недоступен. Обнови каталог.")
    if source == "sale":
        raise ValueError("Выкуп отключён. Открой каталог аренды.")
    slug = r[1]
    rate=pricing.rate(db,item)
    text = (
        f"<b>{title(slug)}</b>\nТвой баланс: {points(balance(db, u))} S\nЦена: {points(rate)} S\n\n"
        "Сутки отсчитываются с начала аренды, даже если ты покажешь подарок позже."
    )
    rows = [[premium_button(text="Посмотреть NFT", url="https://t.me/nft/" + slug)]]
    rows.append([key(f"Арендовать · {points(rate)} S / {duration()}", f"rent:{item}:{rate}:{leased.TERM}", True)])
    rows.append(
        [
            key("К коллекции", f"group:{item}"),
            key("Заработать S", "earn"),
        ]
    )
    return text, rows


@router.message(
    F.chat.type == "private",
    Command(
        "import",
        "nftsync",
        "nftopen",
        "nftreturn",
        "nftunlink",
        "nftadd",
        "nftprice",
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
        if cmd == "nftunlink":
            await leased.api("tg/disconnect/", leased.customer(u), db=db)
            return await message.answer(
                "Привязка к сервису аренды отключена. Срок текущей аренды не изменился."
            )
        if u != manager:
            return
        from admin import ask,examples
        if not args and cmd in examples and cmd!='nftopen':
            return await ask(message,manager,db,cmd)
        if cmd in ("import", "nftsync"):
            n = await leased.sync(db)
            free = [row for row in inventory(db) if not row[3]]
            text = (f"Найдено аренд · {n}\n"
                    f"В каталоге свободно · подарков {len(free)}\n")
            if not n:
                text += "Проверь, что ключ сервиса аренды в «Подключениях» создан для кошелька с арендой.\n"
            entries = db.execute("SELECT COUNT(*) FROM sol_points WHERE uid=?", (u,)).fetchone()[0]
            text += f"Твой баланс · {points(balance(db,u))} S · операций {entries}\n\n"
            rows = [[premium_button(text="Подключения",callback_data="menu:connections")]]
            if n:
                rows.insert(1,[stock.button("Открыть все подходящие подарки",":open")])
            return await message.answer((text+leased.report(db))[:4050],reply_markup=with_home(rows))
        if cmd == "nftopen" and args.lower()=="all":
            await leased.sync(db)
            return await message.answer(await leased.open_all(db,u))
        if cmd == "nftopen":
            ids = list(map(int, args.split()))
            if not ids:
                return await message.answer(
                    "Открой все подходящие подарки кнопкой ниже. Для отдельных лотов отправь команду с номерами, например /nftopen 2 3.",
                    reply_markup=with_home(leased.publication_rows()),
                )
            await leased.sync(db)
            leased.enable(db, ids)
            return await message.answer("Лоты открыты для аренды за S.")
        if cmd == "nftreturn":
            return await message.answer("Профиль возврата не используется. После окончания проверь в Fragment «Не отображается в Telegram», затем /nftadmin.")
        if cmd == "nftadmin":
            lines = [
                f"Premium · сверить {ref} · {u}"
                for ref, u in db.execute(
                    "SELECT ref,uid FROM sol_pay WHERE state='review' LIMIT 5"
                )
            ]
            lines += [
                "/nftsync · мои аренды",
                "/nftadd PlushPepe-123 35000",
                "/nftprice ID 35000",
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
                db.execute("DELETE FROM sol_publish_queue WHERE item=?", (int(args),))
        elif cmd in ("nftadd", "nftprice"):
            try:
                result = manage_listing(db, args, add=cmd == "nftadd")
            except ValueError as exc:
                result = str(exc)
            return await message.answer(result)
        elif cmd == "videoaward":
            i, n = map(int, args.split())
            award(db, i, n)
        elif cmd == "nftjob":
            i, a = args.split()
            if (
                a == "issued"
                and db.execute(
                    "SELECT 1 FROM sol_jobs j JOIN sol_leases l ON j.item=l.item WHERE j.id=?",
                    (int(i),),
                ).fetchone()
            ):
                await leased.sync(db)
            if a in ("issued", "cancel") and db.execute(
                "SELECT 1 FROM sol_connection_started WHERE job=? AND started>unixepoch()-60",
                (int(i),),
            ).fetchone():
                raise ValueError("Подключение ещё обрабатывается.")
            finish(db, int(i), a)
        else:
            return
        await message.answer("Сохранено · /nftadmin")
    except (ValueError, OverflowError) as e:
        import logging
        logging.warning("NFT command failed %s",type(e).__name__)
        await message.answer("Не удалось выполнить действие. Проверь формат, статус лота и подключение.")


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


def silver_text(text):
    return re.sub(r"(?<=\d) S\b", " " + coin(), text, count=2)


def with_home(rows):
    return kb(rows + [[premium_button(text="В меню", callback_data="menu:home")]])


PROMPTS = {
    "list": "Пришли название или номер подарка в ответ на это сообщение.",
    "market": "Пришли название подарка из каталога в ответ на это сообщение.",
}
_searches = {}


@router.message(F.chat.type=="private",Command("cancel"))
async def cancel_search(message):
    _searches.pop(message.from_user.id,None)
    await message.answer("Поиск отменён.",reply_markup=with_home([]))

def search_reply(message):
    entry = _searches.get(message.from_user.id)
    return bool(
        entry
        and message.reply_to_message
        and entry[0] == message.reply_to_message.message_id
    )


@router.message(
    F.chat.type == "private",
    F.reply_to_message,
    F.text,
    ~F.text.startswith("/"),
    search_reply,
)
async def search(message, net):
    u = message.from_user.id
    _, args, until = _searches.pop(u)
    mode, *filters = args
    query = normalize(message.text)
    if time.monotonic() > until or not re.fullmatch("[a-z0-9_]{1,32}", query):
        text = "Начни поиск заново. Введи до 32 латинских букв, цифр или знаков подчёркивания."
        rows = [[key("Повторить поиск", "find:" + ":".join(args))]]
    elif mode in CATEGORIES:
        days, batch_id = filters
        text, rows = await market(mode, [days, "0", batch_id, query], db=net.db)
    else:
        text, rows = gifts(net.db, u, "results", query)
    await show_card(message, "solik", silver_text(text), with_home(rows), "HTML")


_issuing = {}


@router.message(F.chat.type == "private", F.reply_to_message, F.text.startswith("tc://"))
async def fragment_reply(message, net, manager):
    try:
        await message.delete()
    except TelegramAPIError:
        pass
    if message.forward_origin:
        return await message.answer("Используй только свою ссылку из Fragment.")
    uid = message.from_user.id
    if uid in _issuing:
        return await message.answer("Подключение уже проверяется.")
    task = asyncio.create_task(fragment_link.submit(net.db, message, manager))
    _issuing[uid] = task
    task.add_done_callback(lambda _: _issuing.pop(uid, None))
    try:
        await asyncio.shield(task)
    except ValueError as exc:
        await message.answer(str(exc)[:180], parse_mode=None)


@router.callback_query(F.data.startswith("club:"), F.message.chat.type == "private")
async def click(call, net, bot, username, manager):
    db = net.db
    u = call.from_user.id
    register(db, u)
    _searches.pop(u,None)
    _, a, *v = call.data.split(":")
    if availability.FREE_ONLY and (a in CATEGORIES or a in {"flt","premium","invoice","rental"} or (a=="find" and v and v[0]!="list")):
        a, v = "free", []
    rows = []
    preview_slug = None
    try:
        if a in ("confirm", "cancel", "lot", "rent") and not v:
            raise ValueError("Открой каталог заново.")
        if a in ("fragment", "rent") and (len(v) != (2 if a=="fragment" else 3) or v[-1] != str(leased.TERM)):
            raise ValueError("Срок аренды изменился. Открой карточку заново.")
        if a == "watch":
            with db:
                db.execute(
                    "UPDATE sol_people SET watch=? WHERE uid=?", (int(v[0]) == 1, u)
                )
                if v[0]=="0":
                    db.execute("DELETE FROM sol_alerts WHERE uid=?", (u,))
        if a in ("watch", "list"):
            text, rows = catalog(db, u, int(v[0]) if a == "list" and v else 0)
        elif a in ("free","choose","handles","offline"):
            text, rows = catalog(db, u)
        elif a == "rental":
            text, rows = rental()
        elif a == "find" and v and v[0] in PROMPTS:
            await call.answer()
            await call.message.edit_reply_markup(reply_markup=with_home([[key("Отмена","free")]]))
            prompt = await call.message.answer(
                PROMPTS[v[0]]+" Для отмены нажми /cancel.",
                reply_markup=ForceReply(
                    input_field_placeholder="Например, Lol Pop"
                ),
            )
            if len(_searches) >= 4096:
                _searches.pop(next(iter(_searches)))
            _searches[u] = (prompt.message_id, v, time.monotonic() + 300)
            return
        elif a in CATEGORIES or a == "flt":
            kind = v.pop(0) if a == "flt" else a
            if kind not in CATEGORIES:
                raise ValueError("Открой меню аренды заново.")
            text, rows = await market(kind, v, a == "flt", db=db)
        elif a=="models":
            text,rows=models(db,u,int(v[0]),int(v[1]) if len(v)>1 else 0)
        elif a in ("group", "results","model"):
            text, rows = gifts(
                db, u, a, v[0] if v else "", int(v[1]) if len(v) > 1 else 0
            )
        elif a in ("fragment", "link", "linked", "guide"):
            raise ValueError("Открой подарок заново в разделе «Бесплатные NFT».")
        elif a == "assigned":
            if not db.execute("SELECT 1 FROM fragment_checks WHERE job=?", (int(v[0]),)).fetchone():
                raise ValueError("Нет ожидающей проверки.")
            text = await fragment_link.verify(db,bot,u,int(v[0]))
            rows = [[key("Мои NFT","mine")]]
        elif a == "mine":
            text = rich("clock","🕘")+" <b>Мои NFT</b> · МСК"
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
                if state=="pending" and (s.startswith("@") or db.execute("SELECT 1 FROM fragment_checks WHERE job=?", (i,)).fetchone()):
                    rows.append([key(f"Проверить {s}",f"assigned:{i}")])
                text += f"\n№{i} · {s} · {states[state]}" + (
                    " до " + stamp(end) if end else ""
                )
        elif a in ("refer", "friends", "share"):
            import referrals
            if a == "share":
                await call.answer("Перешли другу карточку с подарком.")
                await referrals.share(db, bot, call.from_user, username)
                return
            offset = max(0, int(v[0])) if a == "friends" else None
            text, rows = referrals.panel(db, u, username, offset)
        elif a in ("earn", "daily"):
            import referrals
            amount = referrals.reward(db)
            friend_bonus = f"+{points(amount)} S за друга после подписок.\n" if amount else ""
            text = (
                (
                    f"Получено {await daily(db, u, bot, username)} S\n"
                    if a == "daily"
                    else ""
                )
                + f"<b>Баланс · {points(balance(db,u))} S</b>\n<blockquote>+500 S за канал спонсора.\n{friend_bonus}+10–50 S в день за @{username} в био.</blockquote>\nВидео о Solutions · /tiktok ссылка"
            )
            rows = [
                [premium_button(text="Спонсоры",callback_data="sp:list")],
                [key("Мои рефералы", "refer"), key("Пригласить друга", "share")],
                [key("Проверить профиль", "daily")],
            ]
        elif a in ("lot", "rent"):
            item = int(v[0])
            origin = "list"
            if a == "lot" and len(v) == 4 and v[1] in ("model", "group", "results"):
                origin = ":".join(v[1:])
            lot(db, u, item, owner=manager)
            token, cost = confirmation(db, u, item, origin)
            slug = db.execute("SELECT slug FROM sol_pool WHERE id=?", (item,)).fetchone()[0]
            preview_slug = slug
            text = (
                f"{rich('gift', '🎁')} <b>{title(slug)}</b>\n\n{rich('star', '✨')} Коллекционный NFT-подарок\n"
                f"{rich('clock', '⏳')} Срок аренды: {duration()}\n{rich('nft', '💎')} Стоимость: {points(cost)} S\n\n"
                "Подтвердить аренду подарка?"
            )
            rows = [
                [gift_button(db, item, key("Подтвердить аренду", f"confirm:{token}", True))],
                [key("Отмена", f"cancel:{token}")],
                [premium_button(text="Посмотреть NFT", url="https://t.me/nft/" + slug)],
            ]
        elif a == "cancel":
            origin = consume(db, u, v[0], cancel=True)[4].split(":")
            if origin[0] == "list":
                text, rows = catalog(db, u)
            else:
                try:
                    text, rows = gifts(db, u, origin[0], origin[1], int(origin[2]))
                except ValueError:
                    text, rows = catalog(db, u)
        elif a == "confirm":
            item, slug, cost, term, origin, address = consume(db, u, v[0])
            offer = (slug, cost, term, address)
            text = fragment_link.instructions(db, u, item, offer)
            await call.answer()
            sent = await show_card(call.message, "solik", silver_text(text),
                                   kb(fragment_link.actions()), "HTML", edit=True, gift=slug)
            fragment_link.remember(db, u, item, offer, bot.id, (sent or call.message).message_id)
            return
        elif a == "premium":
            text, rows = premium()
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
        if a in ("earn", "daily", "mine", "rent"):
            rows.append([key("Бесплатные NFT", "list")])
        await call.answer()
        art = {
            "earn":"blue-earn", "daily":"blue-earn", "mine":"blue-mine",
            "refer":"blue-friends", "friends":"blue-friends",
        }.get(a,"blue-catalog")
        await show_card(
            call.message, art, silver_text(text), with_home(rows), "HTML", edit=True, gift=preview_slug
        )
    except (TelegramAPIError, aiohttp.ClientError, TimeoutError, KeyError):
        await call.answer("Сервис временно недоступен", show_alert=True)
    except ValueError as exc:
        await call.answer(str(exc)[:160], show_alert=True)


@router.pre_checkout_query(F.invoice_payload.startswith("premium_"))
async def verify(pre_checkout_query, net, bot):
    q = pre_checkout_query
    if availability.FREE_ONLY:
        return await q.answer(ok=False,error_message=availability.NOTICE)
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


async def notify(bot, uid, text):
    try:
        await bot.send_message(uid, text)
    except (TelegramAPIError, TimeoutError):
        pass


async def reserve_lease(db, bot, owner, uid, item, kind, cost, *, offer=None):
    if balance(db, uid) < cost:
        raise ValueError("Недостаточно S.")
    lot(db, uid, item)
    await leased.refresh(db)
    row = db.execute("SELECT slug FROM sol_pool WHERE id=?", (item,)).fetchone()
    if not row:
        raise ValueError("Подарок недоступен.")
    slug = row[0]
    if slug.startswith("@") or not leased.lease(db, item):
        raise ValueError("Автоматическая выдача недоступна.")
    await leased.require_account(db, uid)
    job = book(db, uid, item, kind, cost, offer=offer)
    try:
        await leased.display(db, leased.lease(db, item)[0], uid, slug)
    except leased.Refusal:
        finish(db, job, "cancel")
        return "Площадка отклонила выдачу. S возвращены."
    except ValueError:
        await notify(
            bot, owner, f"Проверь выдачу {slug} · №{job} вручную через /nftadmin"
        )
        return f"Заявка №{job} на сверке. S в резерве, повторять не нужно."
    try:
        finish(db, job, "issued")
    except ValueError:
        await notify(
            bot,
            owner,
            f"Проверь срок и возврат {slug} · №{job} вручную через /nftadmin",
        )
        return f"Заявка №{job} на сверке. S в резерве."
    until = db.execute("SELECT until FROM sol_jobs WHERE id=?", (job,)).fetchone()[0]
    return (f"🎉 NFT успешно арендован!\n\n🎁 Подарок: {title(slug)}\n"
            f"⏳ Аренда действует до: {stamp(until)} МСК\n\nНастройки показа доступны в Fragment.")


async def expire_jobs(bot, db, owner):
    with db:
        daily = db.execute(
            """UPDATE sol_jobs SET state='ended'
               WHERE state='active' AND until<=unixepoch() AND kind='rent'
               AND id IN (SELECT job FROM sol_rental_terms)
               RETURNING id,item,uid"""
        ).fetchall()
        for job, item, uid in daily:
            db.execute(
                "INSERT OR IGNORE INTO sol_alerts SELECT ?,uid FROM sol_people WHERE watch=1 AND uid!=?",
                (job, uid),
            )
        expired = db.execute(
            "UPDATE sol_jobs SET state='verify' WHERE state='active' AND until<=unixepoch() RETURNING id,item,uid"
        ).fetchall()
    for job, item, uid in daily:
        row = db.execute("SELECT slug FROM sol_pool WHERE id=?", (item,)).fetchone()
        name = title(row[0]) if row else f"№{job}"
        await notify(bot, uid, f"Аренда {name} завершена. Подарок может оставаться в профиле до следующей выдачи.")
    for job, item, uid in expired:
        slug = db.execute("SELECT slug FROM sol_pool WHERE id=?", (item,)).fetchone()[0]
        if owner:
            step = "Проверь снятие имени." if slug.startswith("@") else (
                "В Fragment выбери «Не отображается в Telegram» и сохрани."
            )
            await notify(bot, owner, f"Срок истёк · {slug} · №{job}\n{step}\nТолько после проверки — /nftjob {job} free")
        await notify(bot, uid, f"Срок аренды {slug} закончился. Снятие проверяется.")


async def worker(bot, db, owner=None):
    refresh = 0
    while True:
        if (
            time.monotonic() >= refresh
            and db.execute("SELECT 1 FROM sol_leases LIMIT 1").fetchone()
        ):
            refresh = time.monotonic() + 600
            try:
                await leased.sync(db)
            except ValueError:
                refresh = time.monotonic() + 120
        await expire_jobs(bot, db, owner)
        await fragment_link.check_pending(db, bot, owner)
        with db:
            row = db.execute("""SELECT a.job,a.uid,p.id,slug FROM sol_alerts a
                LEFT JOIN sol_jobs j ON j.id=a.job JOIN sol_pool p ON p.id=coalesce(j.item,-a.job)
                ORDER BY a.rowid LIMIT 1""").fetchone()
            if row:
                db.execute("DELETE FROM sol_alerts WHERE job=? AND uid=?", tuple(row[:2]))
                if not db.execute("SELECT 1 FROM sol_people WHERE uid=? AND watch=1",(row[1],)).fetchone():
                    continue
                if not db.execute("SELECT 1 FROM sol_pool WHERE id=? AND sale>=0",(row[2],)).fetchone() or db.execute(
                    "SELECT 1 FROM sol_jobs WHERE item=? AND state IN ('pending','active','verify','sold')",(row[2],)).fetchone():
                    db.execute("DELETE FROM sol_alerts WHERE job=?",(row[0],))
                    continue
        if row:
            _, uid, i, slug = row
            if (source := leased.lease(db, i)) and not leased.eligible(source):
                with db:
                    db.execute("DELETE FROM sol_alerts WHERE job=?", (row[0],))
                continue
            rate = pricing.rate(db,i)
            try:
                await bot.send_message(
                    uid,
                    f"Свободен · {title(slug)}\n{points(rate)} S за {duration()}",
                    reply_markup=kb(
                        [
                            [gift_button(db,i,key("Арендовать", f"lot:{i}"))],
                            [key("Отключить уведомления", "watch:0")],
                        ]
                    ),
                )
            except TelegramAPIError:
                pass
        await asyncio.sleep(0.06 if row else 5)
