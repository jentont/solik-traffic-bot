"""Solik reward inventory. Only confirmed handovers start the 24h timer."""

import asyncio, os, re, secrets, time
from datetime import datetime
import aiohttp
import leased, market_vault
from aiogram.types import ForceReply
from cards import show_card
from rentals import key, market, normalize, rental, CATEGORIES, DAY
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, LabeledPrice
from aiogram.exceptions import TelegramAPIError
from icons import premium_button, coin
from operations import MSK, stamp

router = Router()
PRICE = leased.GIFT_PRICE
PREM = {3: 1000, 6: 1500, 12: 2500}


def setup(db):
    leased.setup(db)
    market_vault.setup(db)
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


def book(db, u, item, kind, amount, *, return_owner=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT sale,slug FROM sol_pool WHERE id=?", (item,)
        ).fetchone()
        source = leased.lease(db, item)
        handle = bool(row and row[1].startswith("@"))
        if source and (
            kind != "rent"
            or not leased.eligible(source)
            or (not handle and not return_owner)
        ):
            raise ValueError("Лот недоступен на полные сутки или профиль не привязан.")
        rate = leased.NAME_PRICE if handle else PRICE
        if (
            not row
            or row[0] < 0
            or kind not in ("rent", "buy")
            or amount <= 0
            or amount != (rate if kind == "rent" else row[0])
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
        if source and not handle:
            db.execute(
                "INSERT INTO sol_returns(job,owner) VALUES(?,?)",
                (cur.lastrowid, return_owner),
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
            source = leased.lease(db, item)
            if source and (k != "rent" or not leased.eligible(source, 0)):
                raise ValueError("Срок аренды недостаточен. Проверь выдачу и верни S.")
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


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def points(n):
    return f"{n:,}".replace(",", " ")


def title(slug):
    if slug.startswith("@"):
        return slug
    name, number = slug.split("-")
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name) + " #" + number


def inventory(db):
    return db.execute("""
        SELECT p.id,slug,sale,state,until FROM sol_pool p
        LEFT JOIN sol_jobs j ON j.item=p.id AND state IN ('pending','active','verify','sold')
        LEFT JOIN sol_leases l ON l.item=p.id
        WHERE sale>=0 AND NOT EXISTS(SELECT 1 FROM sol_paid_nft x WHERE x.address=l.address AND x.until>unixepoch()) AND (state IS NULL OR state!='sold')
        AND (l.item IS NULL OR (l.available=1 AND l.expires>=unixepoch()+86520 AND l.checked>=unixepoch()-1800))
        ORDER BY state IS NOT NULL, slug COLLATE NOCASE
    """).fetchall()


def pager(rows, count, offset, size, route):
    nav = []
    if offset:
        nav.append(key("‹ Назад", f"{route}:{max(0, offset - size)}"))
    if offset + size < count:
        nav.append(key("Далее ›", f"{route}:{offset + size}"))
    if nav:
        rows.append(nav)


def catalog(db, u, offset=0):
    watch = db.execute("SELECT watch FROM sol_people WHERE uid=?", (u,)).fetchone()[0]
    groups = {}
    free = 0
    handles = 0
    for i, slug, _, state, _ in inventory(db):
        if slug.startswith("@"):
            handles += not state
            continue
        name = title(slug).split(" #")[0]
        groups.setdefault(name.casefold(), [name, i, 0, 0])
        groups[name.casefold()][2] += not state
        groups[name.casefold()][3] += 1
        free += not state
    text = (
        f"<b>Бесплатные NFT</b> · {points(balance(db, u))} S\n"
        f"24 часа за {points(PRICE)} S · без оплаты деньгами\n\n"
    )
    text += (
        f"Выбери коллекцию. Свободно подарков — {free}."
        if groups
        else "Подарков пока нет. Включи уведомления об освобождении."
    )
    rows = [[key("Заработать S", "earn"), key("Купить навсегда", "sale")]]
    rows.append([key(f"Юзернеймы · {handles} свободно · 3 000 S", "handles")])
    buttons = [
        key(name + (f" · {n}/{total}" if total > 1 else ""), f"group:{i}")
        for name, i, n, total in list(groups.values())[offset : offset + 10]
    ]
    pair = []
    for button in buttons:
        if len(button.text) > 14:
            if pair:
                rows.append(pair)
                pair = []
            rows.append([button])
        else:
            pair.append(button)
            if len(pair) == 2:
                rows.append(pair)
                pair = []
    if pair:
        rows.append(pair)
    pager(rows, len(groups), offset, 10, "list")
    rows += [
        [key("Поиск по названию", "find:list")],
        [
            key(
                "Отключить уведомления" if watch else "Сообщить, когда освободится",
                f"watch:{1 - watch}",
            )
        ],
        [key("Мои NFT", "mine"), key("Аренда NFT", "rental")],
    ]
    return text, rows


def gifts(db, u, mode, term="", offset=0):
    items = [r for r in inventory(db) if r[1].startswith("@") == (mode == "handles")]
    back = "list"
    route = mode + ":" + term
    if mode == "handles":
        label = "Юзернеймы"
    elif mode == "group":
        ref = db.execute(
            "SELECT slug FROM sol_pool WHERE id=?", (int(term),)
        ).fetchone()
        if not ref:
            raise ValueError("Открой каталог заново.")
        label = title(ref[0]).split(" #")[0]
        items = [
            r
            for r in items
            if r[1].split("-")[0].lower() == ref[0].split("-")[0].lower()
        ]
    else:
        if not re.fullmatch("[a-z0-9_]{0,32}", term):
            raise ValueError("Проверь название.")
        items = [r for r in items if term in normalize(r[1])]
        label = f"Поиск · {term}"
        if mode == "sale":
            items = sorted(
                (r for r in items if r[2] > 0 and not r[3]), key=lambda r: r[2]
            )
            label = "Купить навсегда"
            if term:
                back = "sale"
    text = f"<b>{label}</b> · {points(balance(db, u))} S\n"
    text += (
        "Цена выкупа указана у каждого подарка."
        if mode == "sale"
        else f"Аренда на 24 часа · {points(leased.NAME_PRICE if mode == 'handles' else PRICE)} S"
    )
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
            suffix = f" · {points(sale)} S" if mode == "sale" else ""
            rows.append(
                [
                    key(
                        title(slug) + suffix,
                        f"lot:{i}:" + ("sale" if mode == "sale" else "group"),
                    )
                ]
            )
    if not items and mode == "handles":
        text += "\n\nСвободных юзернеймов пока нет."
    elif not items:
        text += (
            "\n\nПодарков для выкупа пока нет."
            if mode == "sale" and not term
            else "\n\nНичего не нашлось. Попробуй другое название."
        )
    pager(rows, len(items), offset, 6, route)
    if mode == "handles":
        rows.append([key("Все коллекции", "list"), key("Заработать S", "earn")])
        return text, rows
    rows.append(
        [key("Поиск по названию", "find:" + ("sale" if mode == "sale" else "list"))]
    )
    rows.append(
        [
            key("К выкупу" if back == "sale" else "Все коллекции", back),
            key("Заработать S", "earn"),
        ]
    )
    return text, rows


def lot(db, u, item, source="group"):
    r = next((x for x in inventory(db) if x[0] == item), None)
    if not r or r[3]:
        raise ValueError("Подарок уже недоступен. Обнови каталог.")
    _, slug, sale, _, _ = r
    if leased.lease(db, item):
        if source == "sale":
            raise ValueError("Арендованный NFT нельзя купить.")
        handle = slug.startswith("@")
        rate = leased.NAME_PRICE if handle else PRICE
        details = (
            "Владелец вручную подтверждает выдачу и снятие юзернейма. До выдачи S в резерве."
            if handle
            else "Подключи свой Telegram к Marketapp. Через сутки бот запросит перенос подарка обратно владельцу."
        )
        rows = [] if handle else [[key("Подключить Telegram", f"link:{item}")]]
        rows.append(
            [key(f"Арендовать · {points(rate)} S / 24 ч", f"rent:{item}:{rate}", True)]
        )
        rows.append(
            [
                key("К списку", "handles" if handle else f"group:{item}"),
                key("Заработать S", "earn"),
            ]
        )
        return (
            f"<b>{title(slug)}</b> · баланс {points(balance(db, u))} S\n\n" + details,
            rows,
        )
    text = (
        f"<b>{title(slug)}</b> · баланс {points(balance(db, u))} S\n\n"
        "Срок аренды начнётся после ручной выдачи. До этого S в резерве. При отказе они вернутся на баланс."
    )
    rows = [[premium_button(text="Посмотреть NFT", url="https://t.me/nft/" + slug)]]
    if source != "sale":
        rows.append(
            [
                key(
                    f"Арендовать · {points(PRICE)} S / 24 ч",
                    f"rent:{item}:{PRICE}",
                    True,
                )
            ]
        )
    if sale:
        rows.append(
            [
                key(
                    f"Купить навсегда · {points(sale)} S",
                    f"buy:{item}:{sale}",
                    source == "sale",
                )
            ]
        )
    elif source == "sale":
        raise ValueError("Выкуп больше недоступен.")
    rows.append(
        [
            key("К выкупу", "sale")
            if source == "sale"
            else key("К коллекции", f"group:{item}"),
            key("Заработать S", "earn"),
        ]
    )
    return text, rows


@router.message(
    F.chat.type == "private",
    Command(
        "nftsync",
        "nftopen",
        "nftreturn",
        "nftunlink",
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
        if cmd == "nftunlink":
            if db.execute(
                """SELECT 1 FROM sol_returns r JOIN sol_jobs j ON j.id=r.job
                    WHERE r.owner=? AND j.state IN ('pending','active','verify')""",
                (u,),
            ).fetchone():
                raise ValueError("Сначала заверши возвраты подарков.")
            await leased.api("tg/disconnect/", leased.customer(u), db=db)
            return await message.answer(
                "Вход в Marketapp отключён. Срок текущей аренды не изменился."
            )
        if u != manager:
            return
        if cmd == "nftsync":
            n = await leased.sync(db)
            return await message.answer(f"Найдено аренд · {n}\n" + leased.report(db))
        if cmd == "nftopen" and args.lower()=="all":
            await leased.sync(db)
            return await message.answer(await leased.open_all(db,u))
        if cmd == "nftopen":
            ids = list(map(int, args.split()))
            if not ids:
                raise ValueError("Укажи номера из /nftsync.")
            await leased.sync(db)
            if any(
                db.execute(
                    "SELECT 1 FROM sol_pool WHERE id=? AND slug NOT LIKE '@%'", (i,)
                ).fetchone()
                for i in ids
            ):
                await leased.require_account(db, u)
            leased.enable(db, ids)
            return await message.answer("Лоты открыты для аренды за S.")
        if cmd == "nftreturn":
            text, rows = await leased.connect(db, u, 0)
            return await message.answer(text, reply_markup=with_home(rows))
        if cmd == "nftadmin":
            lines = [
                f"Premium · сверить {ref} · {u}"
                for ref, u in db.execute(
                    "SELECT ref,uid FROM sol_pay WHERE state='review' LIMIT 5"
                )
            ]
            lines += [
                "/nftsync · мои аренды Marketapp",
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
            if db.execute(
                "SELECT 1 FROM sol_pool p JOIN sol_leases l ON l.item=p.id WHERE p.slug=?",
                (slug,),
            ).fetchone():
                raise ValueError("Для арендованных NFT используй /nftopen.")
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
            if int(i) in _returning:
                raise ValueError("Дождись завершения автоматического возврата.")
            if (
                a == "issued"
                and db.execute(
                    "SELECT 1 FROM sol_jobs j JOIN sol_leases l ON j.item=l.item WHERE j.id=?",
                    (int(i),),
                ).fetchone()
            ):
                await leased.sync(db)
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


def silver_text(text):
    return re.sub(r"(?<=\d) S\b", " " + coin(), text)


def with_home(rows):
    return kb(rows + [[premium_button(text="В меню", callback_data="menu:home")]])


PROMPTS = {
    "list": "Пришли название или номер подарка в ответ на это сообщение.",
    "sale": "Пришли название или номер подарка для выкупа в ответ на это сообщение.",
    "market": "Пришли название подарка из подборки Marketapp в ответ на это сообщение.",
    "names": "Пришли юзернейм или его часть из подборки Marketapp в ответ на это сообщение.",
}
_searches = {}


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
        text, rows = gifts(net.db, u, "sale" if mode == "sale" else "results", query)
    await show_card(message, "solik", silver_text(text), with_home(rows), "HTML")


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
        elif a=="offline":
            raise ValueError("Веб-каталог ещё не подключён.")
        elif a == "rental":
            text, rows = rental()
        elif a == "find":
            await call.answer()
            prompt = await call.message.answer(
                PROMPTS[v[0]],
                reply_markup=ForceReply(
                    input_field_placeholder="@username"
                    if v[0] == "names"
                    else "Например, Lol Pop"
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
        elif a in ("group", "sale", "results", "handles"):
            text, rows = gifts(
                db, u, a, v[0] if v else "", int(v[1]) if len(v) > 1 else 0
            )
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
                + f"Баланс · {points(balance(db, u))} S\n\nПобеждай в играх · сумма S указана в каждом раунде.\n\nНовый друг · 1 000 S за первый запуск по ссылке\nhttps://t.me/{username}?start=friend_{invite}\n\nДобавь @{username} в био и забирай бонус раз в день по Москве. Без NFT · 10 S, с 1–4 видимыми NFT · 25 S, с 5 и больше · 50 S.\n\nВидео о Солике · /tiktok ссылка\nСумму определяет владелец после проверки.\n\nПривязка профиля сайта · /pair"
            )
            rows = [
                [premium_button(text="Игры за S", callback_data="menu:events")],
                [key("Проверить профиль", "daily")],
            ]
        elif a in ("link", "linked"):
            item = int(v[0])
            if not item and u != manager:
                raise ValueError("Нет доступа.")
            if item:
                if (
                    not leased.eligible(leased.lease(db, item))
                    or balance(db, u) < PRICE
                ):
                    raise ValueError(
                        "Для подключения нужен доступный подарок и 2 000 S."
                    )
                lot(db, u, item)
            text, rows = await leased.connect(db, u, item, a == "linked")
        elif a == "lot":
            text, rows = lot(db, u, int(v[0]), v[1] if len(v) > 1 else "group")
        elif a in ("rent", "buy"):
            item = int(v[0])
            if leased.lease(db, item):
                await call.answer()
                try:
                    text = await reserve_lease(db, bot, manager, u, item, a, int(v[1]))
                except ValueError as exc:
                    text = str(exc)
                return await call.message.answer(
                    text,
                    reply_markup=with_home(
                        [[key("Мои NFT", "mine"), key("К списку", "list")]]
                    ),
                )
            job = book(db, u, item, a, int(v[1]))
            text = f"Заявка №{job} · ожидает выдачи. Свяжись с командой через /help. Не передавай ключи кошелька."
            try:
                await bot.send_message(manager, f"Новая заявка NFT №{job} · /nftadmin")
            except TelegramAPIError:
                pass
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
        if a in ("earn", "daily", "mine", "buy", "rent"):
            rows.append([key("Бесплатные NFT", "list")])
        await call.answer()
        await show_card(
            call.message, "solik", silver_text(text), with_home(rows), "HTML", edit=True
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


async def notify(bot, uid, text):
    try:
        await bot.send_message(uid, text)
    except TelegramAPIError:
        pass


async def reserve_lease(db, bot, owner, uid, item, kind, cost):
    if balance(db, uid) < cost:
        raise ValueError("Недостаточно S.")
    lot(db, uid, item)
    await leased.sync(db)
    slug = db.execute("SELECT slug FROM sol_pool WHERE id=?", (item,)).fetchone()[0]
    handle = slug.startswith("@")
    if not handle:
        if uid == owner:
            raise ValueError("Выбери профиль, отличный от профиля возврата.")
        await leased.require_account(db, uid)
        try:
            await leased.require_account(db, owner)
        except ValueError:
            raise ValueError("Профиль возврата не готов. S не списаны.") from None
    job = book(db, uid, item, kind, cost, return_owner=owner)
    if handle:
        await notify(bot, owner, f"Заявка №{job} · {slug} · выдача вручную /nftadmin")
        return f"Заявка №{job} · {slug}. В резерве 3 000 S. Свяжись с командой через /help. Сутки начнутся после выдачи."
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
    return f"{title(slug)} в профиле на 24 часа. Срок указан в «Мои NFT»."


_returning = set()


async def return_one(bot, db):
    due = leased.returns_due(db)
    if not due:
        return
    job, address, slug, owner = due
    _returning.add(job)
    with db:
        db.execute("UPDATE sol_returns SET retry=unixepoch()+900 WHERE job=?", (job,))
    try:
        await leased.require_account(db, owner)
        await leased.display(db, address, owner, slug)
        finish(db, job, "free")
    except ValueError:
        await notify(
            bot,
            owner,
            f"Возврат {slug} не подтверждён. Лот №{job} закрыт до сверки. Проверь /nftreturn и /nftadmin.",
        )
    finally:
        _returning.discard(job)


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
        await return_one(bot, db)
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
        expired = [
            j
            for j in expired
            if not db.execute(
                "SELECT 1 FROM sol_returns WHERE job=?", (j[0],)
            ).fetchone()
        ]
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
            if (source := leased.lease(db, i)) and not leased.eligible(source):
                continue
            rate = leased.NAME_PRICE if slug.startswith("@") else PRICE
            try:
                await bot.send_message(
                    uid,
                    f"Снова доступен · {slug}\n{points(rate)} S за 24 часа",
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
