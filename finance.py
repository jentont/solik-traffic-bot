"""Owner financial reports. Integer kopecks, separate estimates for the TON shop."""

from datetime import datetime, timedelta
from html import escape
from pathlib import Path
import os
import re
import sqlite3

from icons import premium_button
from operations import MSK

PAGES = {"finance", "finchats", "finchat", "finlog", "finvoid", "finshop", "finadd"}
KINDS = {
    "реклама": "Реклама",
    "звёзды": "Продажи Stars",
    "доход": "Прочие доходы",
    "закупка": "Закупка проданных Stars",
    "хостинг": "Хостинг",
    "комиссия": "Комиссии",
    "расход": "Прочие расходы",
    "команда": "Привлечение",
    "призы": "Подарки",
}
FORMS = {
    "finincome": (
        "Доход в рублях",
        "Пример 1500 реклама @chat размещение\nКатегории · реклама, звёзды, доход",
    ),
    "finexpense": (
        "Расход в рублях",
        "Пример 500 хостинг 0 сервер\nКатегории · хостинг, закупка, комиссия, расход",
    ),
    "finprice": (
        "Себестоимость одной ⭐ в рублях",
        "Например 1,45. Применится ко всем подаркам без цены и будущим отправкам.",
    ),
}


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS fin_entries(id INTEGER PRIMARY KEY, created INTEGER DEFAULT(unixepoch()),
        kind TEXT, note TEXT, voided INTEGER, origin TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS fin_parts(entry INTEGER, chat INTEGER, amount INTEGER, PRIMARY KEY(entry,chat));
    CREATE TABLE IF NOT EXISTS fin_price(id INTEGER PRIMARY KEY, unit INTEGER);
    INSERT OR IGNORE INTO fin_price VALUES(1,80);
    CREATE TABLE IF NOT EXISTS fin_gifts(game INTEGER PRIMARY KEY,chat INTEGER,stars INTEGER,unit INTEGER,created INTEGER);
    CREATE TRIGGER IF NOT EXISTS fin_reward AFTER UPDATE OF state ON rewards
    WHEN NEW.state='sent' BEGIN
        INSERT OR IGNORE INTO fin_gifts SELECT NEW.game,chat,NEW.price,(SELECT unit FROM fin_price WHERE id=1),unixepoch() FROM games WHERE id=NEW.game;
    END;
    INSERT OR IGNORE INTO fin_gifts SELECT game,chat,price,(SELECT unit FROM fin_price WHERE id=1),NULL
        FROM rewards JOIN games ON game=id WHERE state='sent';
    CREATE VIEW IF NOT EXISTS fin_rows AS
        SELECT chat,created,kind,amount,0 AS unknown FROM fin_parts JOIN fin_entries ON entry=id WHERE voided IS NULL
        UNION ALL SELECT chat,created,'команда',-amount*100,0 FROM scout_credits
        UNION ALL SELECT chat,created,'призы',-stars*coalesce(unit,0),CASE WHEN unit IS NULL THEN stars ELSE 0 END FROM fin_gifts;
    """)


def rub(v):
    a, b = divmod(abs(v), 100)
    return (
        ("−" if v < 0 else "")
        + f"{a:,}".replace(",", " ")
        + (f",{b:02}" if b else "")
        + " ₽"
    )


def amount(s):
    if not re.fullmatch(r"[0-9]{1,8}([.,][0-9]{1,2})?", s):
        raise ValueError("Укажи рубли с точностью до копейки.")
    a, _, b = s.replace(",", ".").partition(".")
    n = int(a) * 100 + int(b.ljust(2, "0"))
    if n <= 0:
        raise ValueError("Сумма должна быть положительной.")
    return n


def resolve(db, ref):
    if ref == "0":
        return 0
    if ref.startswith("@"):
        rows = db.execute(
            "SELECT id FROM chats WHERE name=? COLLATE NOCASE", (ref[1:],)
        ).fetchall()
    elif re.fullmatch("-[1-9][0-9]{0,17}", ref):
        rows = db.execute("SELECT id FROM chats WHERE id=?", (int(ref),)).fetchall()
    else:
        rows = []
    if len(rows) != 1:
        raise ValueError(
            "Чат не найден или имя неоднозначно. Укажи ID подключённого чата."
        )
    return rows[0][0]


def record(db, actor, owner, page, text, origin=None):
    if actor != owner or page not in FORMS:
        raise ValueError("Нет доступа")
    if page == "finprice":
        unit = amount(text.strip())
        if unit > 100000:
            raise ValueError("Проверь цену одной звезды.")
        with db:
            db.execute("INSERT OR REPLACE INTO fin_price VALUES(1,?)", (unit,))
            db.execute("UPDATE fin_gifts SET unit=? WHERE unit IS NULL", (unit,))
        return "Цена одной ⭐ · " + rub(unit)
    fields = text.split(maxsplit=3)
    if len(fields) < 3:
        raise ValueError("Нужны сумма, категория и чат. Для всего проекта укажи 0.")
    value = amount(fields[0])
    kind = fields[1].lower().replace("звезды", "звёзды")
    income = page == "finincome"
    if kind not in (
        ("реклама", "звёзды", "доход")
        if income
        else ("закупка", "хостинг", "комиссия", "расход")
    ):
        raise ValueError(FORMS[page][1])
    refs = fields[2].split(",")
    if refs == ["*"]:
        chats = [
            r[0] for r in db.execute("SELECT id FROM chats WHERE active ORDER BY id")
        ]
    else:
        chats = [resolve(db, ref) for ref in refs]
    if (
        not chats
        or len(set(chats)) != len(chats)
        or (0 in chats and len(chats) > 1)
        or value < len(chats)
    ):
        raise ValueError("Проверь список чатов и сумму.")
    note = fields[3] if len(fields) == 4 else ""
    if len(note) > 120:
        raise ValueError("Описание до 120 символов.")
    each, extra = divmod(value, len(chats))
    with db:
        row = db.execute(
            "INSERT OR IGNORE INTO fin_entries(kind,note,origin) VALUES(?,?,?)",
            (kind, note, origin),
        )
        if not row.rowcount:
            raise ValueError("Сообщение уже учтено.")
        db.executemany(
            "INSERT INTO fin_parts VALUES(?,?,?)",
            [
                (row.lastrowid, c, (each + (i < extra)) * (1 if income else -1))
                for i, c in enumerate(chats)
            ],
        )
    return f"Запись №{row.lastrowid} · {KINDS[kind]} · {rub(value)}\n" + (
        "Общая операция" if chats == [0] else f"Чатов · {len(chats)}"
    )


def void(db, actor, owner, ref):
    if actor != owner:
        raise ValueError("Нет доступа")
    with db:
        if not db.execute(
            "UPDATE fin_entries SET voided=unixepoch() WHERE id=? AND voided IS NULL",
            (ref,),
        ).rowcount:
            raise ValueError("Уже отменено или запись не найдена.")


def period(code):
    now = datetime.now(MSK)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if code == "prev":
        return (
            "Прошлый месяц",
            int((start - timedelta(days=1)).replace(day=1).timestamp()),
            int(start.timestamp()),
        )
    if code == "all":
        return "Всё время", 0, 2**60
    return "Этот месяц", int(start.timestamp()), 2**60


def summary(db, code, chat=None):
    label, a, b = period(code)
    data = db.execute(
        """SELECT kind,sum(amount),sum(unknown) FROM fin_rows WHERE coalesce(created,0)>=? AND coalesce(created,0)<? AND (? IS NULL OR chat=?) GROUP BY kind ORDER BY sum(amount) DESC""",
        (a, b, chat, chat),
    ).fetchall()
    income = sum(max(0, r[1]) for r in data)
    cost = sum(max(0, -r[1]) for r in data)
    unknown = sum(r[2] for r in data)
    text = f"{label} · МСК\n\nДоходы   {rub(income)}\nРасходы   {rub(cost)}\n<b>Результат   {rub(income - cost)}</b>\n"
    for kind, value, _ in data:
        text += f"\n{KINDS[kind]} · {rub(value)}"
    if unknown:
        text += f"\n⚠️ Вне суммы · {unknown} ⭐ без цены"
    if (
        code != "all"
        and db.execute(
            "SELECT 1 FROM fin_gifts WHERE created IS NULL LIMIT 1"
        ).fetchone()
    ):
        text += "\nСтарые подарки без даты видны за всё время."
    return text


def shop(code):
    path = os.getenv("SOLIK_SHOP_DB")
    if not path:
        return "Касса не подключена. Укажи SOLIK_SHOP_DB на сервере бота."
    label, a, b = period(code)
    try:
        db = sqlite3.connect(
            Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=0.3
        )
        try:
            n, qty, charge, cost = db.execute(
                """SELECT count(*),coalesce(sum(qty),0),coalesce(sum(charge),0),coalesce(sum(cost),0)
            FROM orders LEFT JOIN order_dates ON orders.id=order_dates.ref WHERE state='submitted' AND coalesce(submitted,0)>=? AND coalesce(submitted,0)<?""",
                (a, b),
            ).fetchone()
        finally:
            db.close()
    except (sqlite3.Error, OSError, ValueError):
        return "Нет доступа к отчёту кассы. Проверь путь и обновление кассы."
    from storefront.ledger import fmt

    return f"{label} · {n} заказов · {qty} ⭐\nСписано у покупателей · {fmt(charge)} TON\nРасчётная закупка · {fmt(cost)} TON\nРазница · {fmt(charge - cost)} TON\n\nТолько отправленные заказы. Доставка не подтверждена. Старые без даты видны за всё время. Пополнения не считаются выручкой. Для рублёвого отчёта внеси подтверждённые продажи и закупку отдельно."


def screen(db, section, param, key):
    fields = (param + ":0:0").split(":")
    code = fields[0] if fields[0] in ("all", "prev") else "month"
    off = int(fields[1])
    label, a, b = period(code)
    back = [key("К финансам", f"finance:{code}")]
    rows = []
    if section == "finance":
        text = "<b>Финансы проекта</b>\n" + summary(db, code)
        debt = db.execute(
            "SELECT coalesce(sum(amount),0) FROM scout_credits WHERE payment IS NULL"
        ).fetchone()[0]
        text += f"\n\nДолг команде сейчас · {rub(debt * 100)}\nРасход учтён при начислении. Касса TON отдельно."
        rows = [
            [
                key("Месяц", "finance:month"),
                key("Прошлый", "finance:prev"),
                key("Всё время", "finance:all"),
            ],
            [
                key("По чатам", f"finchats:{code}:0"),
                key("Касса TON", f"finshop:{code}"),
            ],
            [key("Внести операцию", "finadd"), key("Журнал", f"finlog:{code}:0")],
            [key("Заработок команды", "payroll"), key("В штаб", "panel")],
        ]
        return text, rows
    if section == "finadd":
        unit = db.execute("SELECT unit FROM fin_price").fetchone()
        text = (
            "<b>Учёт в рублях</b>\nСумма, категория, ID или @имя чата, описание.\n\n<code>1500 реклама @club1,@club2 пост</code>\n<code>500 хостинг 0 сервер</code>\n\n0 · общая операция\n* · разделить на все активные чаты\nСписок через запятую · поровну между указанными\n\nСотрудники и выданные подарки учитываются автоматически. Цена одной ⭐ · "
            + (rub(unit[0]) if unit else "не задана")
        )
        rows = [
            [premium_button(text=title, callback_data="form:" + name)]
            for name, (title, _) in FORMS.items()
        ]
    elif section == "finshop":
        text = "<b>Веб-касса</b>\n" + shop(code)
    elif section == "finchat":
        chat = int(fields[2])
        name = db.execute("SELECT name FROM chats WHERE id=?", (chat,)).fetchone()
        title = (
            ("@" + name[0] if name and name[0] else str(chat))
            if chat
            else "Общие операции"
        )
        text = f"<b>{escape(title)}</b>\n<code>{chat}</code>\n" + summary(
            db, code, chat
        )
        if chat:
            visits = db.execute(
                "SELECT count(DISTINCT visitor) FROM visits JOIN posts USING(token) WHERE source=? AND started>=? AND started<?",
                (chat, a, b),
            ).fetchone()[0]
            text += f"\n\nУникальных переходов из чата · {visits}"
        rows = [[key("К списку", f"finchats:{code}:{off}")]]
    elif section == "finchats":
        text = f"<b>Результат по чатам</b> · {label}\nДоходы / расходы / итог\n"
        data = db.execute(
            """WITH sums AS (SELECT chat,sum(max(amount,0)) AS plus,sum(max(-amount,0)) AS minus,sum(unknown) AS stars FROM fin_rows WHERE coalesce(created,0)>=? AND coalesce(created,0)<? GROUP BY chat),
        ids AS (SELECT id FROM chats WHERE active UNION SELECT chat FROM sums)
        SELECT ids.id,name,coalesce(plus,0),coalesce(minus,0),coalesce(stars,0) FROM ids LEFT JOIN chats ON chats.id=ids.id LEFT JOIN sums ON sums.chat=ids.id ORDER BY ids.id=0 DESC,coalesce(plus-minus,0) DESC,ids.id LIMIT 7 OFFSET ?""",
            (a, b, off),
        ).fetchall()
        for chat, name, inc, cost, unknown in data[:6]:
            title = ("@" + name if name else str(chat)) if chat else "Общие операции"
            text += (
                f"\n{escape(title)}\n{rub(inc)} / {rub(cost)} / <b>{rub(inc - cost)}</b>"
                + (f" · ещё {unknown} ⭐ без цены" if unknown else "")
            )
            rows.append([key(title, f"finchat:{code}:{off}:{chat}")])
        if not data:
            text += "\nНет подключённых чатов или операций."
        text += "\n\nОбщие операции отдельно от чатов."
    else:
        text = f"<b>Ручные операции</b> · {label}\n"
        data = db.execute(
            """SELECT id,kind,note,sum(amount),count(*),min(chat),strftime('%d.%m',created,'unixepoch','+3 hours')
        FROM fin_entries JOIN fin_parts ON entry=id WHERE created>=? AND created<? AND voided IS NULL AND (?=0 OR id=?) GROUP BY id ORDER BY id DESC LIMIT 7 OFFSET ?""",
            (
                a,
                b,
                off if section == "finvoid" else 0,
                off,
                0 if section == "finvoid" else off,
            ),
        ).fetchall()
        for i, k, n, v, count, c, date in data[:6]:
            dest = f"{count} чатов" if count > 1 else (str(c) if c else "общая")
            text += (
                f"\n№{i} · {date} · {KINDS[k]} · {rub(v)}\n{dest} · {escape(n[:36])}"
            )
            if section == "finvoid":
                text += "\n\nИсключить всю запись из расчётов?"
                rows.append(
                    [
                        key("Да, отменить", f"voidentry:{i}"),
                        key("Назад", f"finlog:{code}:0"),
                    ]
                )
            else:
                rows.append([key(f"Отменить №{i}", f"finvoid:{code}:{i}")])
        if not data:
            text += "\nНет записей."
    if section in ("finchats", "finlog"):
        nav = []
        if off:
            nav.append(key("Назад", f"{section}:{code}:{max(0, off - 6)}"))
        if len(data) > 6:
            nav.append(key("Далее", f"{section}:{code}:{off + 6}"))
        if nav:
            rows.append(nav)
    return text, rows + [back]
