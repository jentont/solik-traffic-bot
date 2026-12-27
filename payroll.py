"""Scout compensation in whole rubles. Payment records acknowledge external transfers."""

import re
from html import escape

PAGES = {"payroll", "rates", "earnings", "settle", "receipts", "confirmlead"}


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS scout_rates(
        id INTEGER PRIMARY KEY, base INTEGER, second INTEGER, middle INTEGER,
        third INTEGER, high INTEGER, created INTEGER DEFAULT(unixepoch()));
    CREATE TABLE IF NOT EXISTS scout_payments(
        id INTEGER PRIMARY KEY, uid INTEGER, amount INTEGER CHECK(amount>0),
        created INTEGER DEFAULT(unixepoch()));
    CREATE TABLE IF NOT EXISTS scout_credits(
        id INTEGER PRIMARY KEY, lead INTEGER UNIQUE NOT NULL, chat INTEGER UNIQUE NOT NULL, uid INTEGER,
        month TEXT, rate INTEGER, amount INTEGER CHECK(amount>=0), payment INTEGER,
        created INTEGER DEFAULT(unixepoch()));
    CREATE INDEX IF NOT EXISTS credit_worker ON scout_credits(uid,month);
    CREATE INDEX IF NOT EXISTS payment_worker ON scout_payments(uid,id);
    """)


def configure(db, owner, actor, args):
    if actor != owner:
        raise ValueError("Нет доступа")
    fields = args.split()
    if len(fields) != 5 or not all(re.fullmatch("[1-9][0-9]{0,5}", v) for v in fields):
        raise ValueError("Пример команды /rates 100 5 150 10 200")
    a, b, c, d, e = map(int, fields)
    if not (1 < b < d and a <= c <= e):
        raise ValueError("Пороги должны расти от 2, а ставки не должны снижаться.")
    with db:
        db.execute(
            "INSERT INTO scout_rates(base,second,middle,third,high) VALUES(?,?,?,?,?)",
            (a, b, c, d, e),
        )
    return terms(db)


def rates(db):
    return db.execute(
        "SELECT id,base,second,middle,third,high FROM scout_rates ORDER BY id DESC LIMIT 1"
    ).fetchone()


def terms(db):
    r = rates(db)
    if not r:
        return "Ставки ещё не заданы. Начисления выключены."
    _, a, b, c, d, e = r
    return f"С 1-го чата · {a} ₽\nС {b}-го · {c} ₽\nС {d}-го · {e} ₽\nЗа каждый одобренный чат. Новый отсчёт 1-го числа в 00:00 МСК."


def quote(db, uid):
    month = db.execute("SELECT strftime('%Y-%m','now','+3 hours')").fetchone()[0]
    n = (
        db.execute(
            "SELECT count(*) FROM scout_credits WHERE uid=? AND month=?", (uid, month)
        ).fetchone()[0]
        + 1
    )
    r = rates(db)
    if not r:
        return month, n, 0, 0
    version, a, b, c, d, e = r
    return month, n, version, e if n >= d else c if n >= b else a


def credit(db, uid, lead, expected):
    month, n, version, amount = quote(db, uid)
    if expected is not None and (not version or expected != amount):
        raise ValueError("Ставка изменилась. Открой заявку заново.")
    if version:
        chat = db.execute(
            """SELECT c.id FROM chats c JOIN leads l ON c.name=l.handle COLLATE NOCASE
            WHERE l.id=? AND c.active AND c.id<0 LIMIT 2""",
            (lead,),
        ).fetchall()
        if len(chat) != 1:
            raise ValueError("Сначала подключи чат через /connect и проверь его имя.")
        if not db.execute(
            "INSERT OR IGNORE INTO scout_credits(lead,chat,uid,month,rate,amount) VALUES(?,?,?,?,?,?)",
            (lead, chat[0][0], uid, month, version, amount),
        ).rowcount:
            raise ValueError("За этот чат уже начислена оплата.")
    return amount


def totals(db, uid):
    return tuple(
        db.execute(
            """SELECT coalesce(sum(amount),0),coalesce(sum(amount) FILTER(WHERE payment IS NULL),0),
        coalesce(max(id),0) FROM scout_credits WHERE uid=?""",
            (uid,),
        ).fetchone()
    )


def balance(db, uid):
    total, due, _ = totals(db, uid)
    _, n, _, price = quote(db, uid)
    return f"За месяц · {n - 1} оплачиваемых чатов\nСледующий чат · {price} ₽\n\nЗа всё время · {total} ₽\nВыплачено · {total - due} ₽\nК выплате · {due} ₽"


def settle(db, owner, actor, uid, last, amount):
    if actor != owner:
        raise ValueError("Нет доступа")
    with db:
        db.execute("BEGIN IMMEDIATE")
        _, due, current = totals(db, uid)
        if due <= 0 or (last, amount) != (current, due):
            raise ValueError(
                "Баланс изменился или выплата уже отмечена. Обнови карточку."
            )
        pid = db.execute(
            "INSERT INTO scout_payments(uid,amount) VALUES(?,?)", (uid, due)
        ).lastrowid
        db.execute(
            "UPDATE scout_credits SET payment=? WHERE uid=? AND payment IS NULL",
            (pid, uid),
        )


def screen(db, section, param, key):
    back = [key("К сотрудникам", "payroll")]
    if section == "rates":
        return (
            "<b>Ставки за чаты</b>\n\n"
            + terms(db)
            + "\n\nЗадай ставку в рублях, затем два порога и цены с этих порогов. Отправь команду с нужными числами.\n<code>/rates 100 5 150 10 200</code>\n\nВ примере 5 чатов принесут 550 ₽. Изменения действуют только на будущие одобрения.",
            [back],
        )
    if section == "payroll":
        offset = int(param or 0)
        data = db.execute(
            """SELECT s.uid,d.handle,count(c.id) AS qty,coalesce(sum(c.amount),0),
        coalesce(sum(c.amount) FILTER(WHERE c.payment IS NULL),0) AS due
        FROM scouts s LEFT JOIN directory d ON d.uid=s.uid LEFT JOIN scout_credits c ON c.uid=s.uid
        GROUP BY s.uid HAVING s.status='работает' OR qty>0 ORDER BY qty DESC,due DESC,s.uid LIMIT 6 OFFSET ?""",
            (offset,),
        ).fetchall()
        total, due = db.execute(
            "SELECT coalesce(sum(amount),0),coalesce(sum(amount) FILTER(WHERE payment IS NULL),0) FROM scout_credits"
        ).fetchone()
        text = (
            f"<b>Заработок команды</b>\nНачислено {total} ₽ · выплачено {total - due} ₽\nК выплате <b>{due} ₽</b>\n\n"
            + terms(db)
            + "\n\nРейтинг за всё время"
        )
        rows = [[key("Настроить ставки", "rates")]]
        for rank, (uid, name, qty, earned, owed) in enumerate(data[:5], offset + 1):
            label = "@" + name if name else str(uid)
            text += f"\n{rank}. {escape(label)} · чатов {qty}\n{earned} ₽ заработано · {owed} ₽ к выплате"
            rows.append([key(label + " · " + str(owed) + " ₽", f"earnings:{uid}")])
        if not data:
            text += "\nСотрудников пока нет."
        nav = []
        if offset:
            nav.append(key("Назад", f"payroll:{max(0, offset - 5)}"))
        if len(data) > 5:
            nav.append(key("Далее", f"payroll:{offset + 5}"))
        if nav:
            rows.append(nav)
        return text, rows + [[key("Поиск партнёров", "recruit")]]
    if section == "confirmlead":
        row = db.execute(
            "SELECT uid,handle FROM leads WHERE id=? AND status='ожидает'",
            (int(param or 0),),
        ).fetchone()
        if not row:
            return "Заявка закрыта.", [[key("Заявки", "leads")]]
        uid, handle = row
        _, n, version, amount = quote(db, uid)
        if not version:
            return terms(db), [
                [key("Настроить ставки", "rates")],
                [key("Заявки", "leads")],
            ]
        return (
            f"<b>Подтвердить привлечение @{handle}?</b>\nСотрудник {uid} · чат №{n} за месяц\nУбедись, что чат подключён и ещё не оплачен под другим именем.",
            [
                [key(f"Начислить {amount} ₽", f"credit:{param}:{amount}")],
                [key("Отмена", "leads")],
            ],
        )
    person, _, cursor = param.partition(":")
    uid = int(person or 0)
    name = db.execute("SELECT handle FROM directory WHERE uid=?", (uid,)).fetchone()
    title = f"<b>{escape('@' + name[0]) if name and name[0] else 'Сотрудник'}</b> · <code>{uid}</code>\n"
    _, due, last = totals(db, uid)
    card = [key("К начислениям", f"earnings:{uid}")]
    if section == "settle" and due:
        return (
            title
            + f"\nПодтвердить выплату {due} ₽?\nСначала переведи деньги самостоятельно. Кнопка только записывает выплату.",
            [[key(f"Уже перевёл {due} ₽", f"paid:{uid}:{last}:{due}")], card],
        )
    if section == "receipts":
        offset = int(cursor or 0)
        data = db.execute(
            """SELECT p.id,p.amount,strftime('%d.%m.%Y %H:%M',p.created,'unixepoch','+3 hours')
        FROM scout_payments p WHERE uid=? ORDER BY id DESC LIMIT 9 OFFSET ?""",
            (uid, offset),
        ).fetchall()
        text = (
            title
            + "\nВыплаты · МСК\n"
            + (
                "\n".join(f"№{i} · {day} · {amount} ₽" for i, amount, day in data[:8])
                or "Выплат ещё нет."
            )
        )
        rows = []
        if offset:
            rows.append([key("Назад", f"receipts:{uid}:{offset - 8}")])
        if len(data) > 8:
            rows.append([key("Далее", f"receipts:{uid}:{offset + 8}")])
        return text, rows + [card]
    text = title + balance(db, uid) + "\n\nПоследние начисления"
    for handle, amount, pid in db.execute(
        "SELECT l.handle,c.amount,c.payment FROM scout_credits c JOIN leads l ON l.id=c.lead WHERE c.uid=? ORDER BY c.id DESC LIMIT 8",
        (uid,),
    ):
        text += f"\n@{handle} · {amount} ₽" + (f" · выплата №{pid}" if pid else "")
    rows = [[key("Отметить выплату", f"settle:{uid}")]] if due else []
    return text, rows + [[key("История выплат", f"receipts:{uid}")], back]
