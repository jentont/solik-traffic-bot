from html import escape
import finance, leased, time, pricing


def setup(db):
    db.executescript("""
 CREATE TABLE IF NOT EXISTS profiles(uid INTEGER PRIMARY KEY,name TEXT);
 CREATE TABLE IF NOT EXISTS admin_inputs(id INTEGER PRIMARY KEY AUTOINCREMENT,bot INTEGER DEFAULT 0,owner INTEGER,prompt INTEGER,action TEXT,args TEXT,expires INTEGER);
 CREATE TABLE IF NOT EXISTS completed(ref TEXT PRIMARY KEY,ts INTEGER);
 CREATE TRIGGER IF NOT EXISTS paid_premium AFTER UPDATE OF state ON sol_pay WHEN new.state='done' BEGIN
 INSERT OR IGNORE INTO completed VALUES('p'||new.ref,unixepoch()); END;
 CREATE TRIGGER IF NOT EXISTS paid_nft AFTER UPDATE OF state ON sol_jobs WHEN new.state IN ('active','sold') BEGIN
 INSERT OR IGNORE INTO completed VALUES('s'||new.id,unixepoch()); END;
 """)


def stats(net, owner: int) -> str:
    db = net.db
    import audience

    text = audience.stats(db, owner)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='managed_shops'").fetchone():
        total, active = db.execute(
            "SELECT count(*),count(*) FILTER(WHERE seen>unixepoch()-120 AND enabled) FROM managed_shops WHERE owner=?",
            (owner,),
        ).fetchone()
        text += f"\nЗеркала · {total}, активных · {active}"
    sales = list(
        db.execute("""SELECT uid,cost,'S',ts FROM sol_jobs LEFT JOIN completed ON ref='s'||id WHERE state IN ('active','sold','verify','ended')
 UNION ALL SELECT uid,price,'⭐',ts FROM sol_pay p LEFT JOIN completed c ON c.ref='p'||p.ref WHERE state='done'""")
    )
    rd = getattr(net, "rentdb", db)
    if rd.execute("SELECT 1 FROM sqlite_master WHERE name='rental_orders'").fetchone():
        sales += list(
            rd.execute(
                "SELECT uid,rental_orders.amount,'⭐',ts FROM rental_orders LEFT JOIN rent_spend USING(ref) WHERE buyer IS NULL AND state='active'"
            )
        )
    text += "\n\nВыручка · только выдачи"
    for days in (7, 30, 0):
        amounts = [
            sum(
                v
                for _, v, k, t in sales
                if k == unit and (not days or t and t >= time.time() - days * 86400)
            )
            for unit in ("⭐", "S")
        ]
        text += f"\n{str(days) + ' дн.' if days else 'Всего'} · {amounts[0]} ⭐ / {amounts[1]} S"
    if any(t is None for *_, t in sales):
        text += "\nСтарые выдачи без даты учтены только в итоге."
    for unit in ("⭐", "S"):
        top = {}
        for uid, v, k, _ in sales:
            if k == unit:
                a, n = top.get(uid, (0, 0))
                top[uid] = (a + v, n + 1)
        text += f"\n\nТоп-10 · {unit} · сумма / покупок"
        for uid, (v, n) in sorted(top.items(), key=lambda x: -x[1][0])[:10]:
            user = db.execute(
                "SELECT name FROM profiles WHERE uid=?", (uid,)
            ).fetchone()
            text += f"\n{uid} {escape(user[0][:20]) if user else '—'} · {v} / {n}"
    return text


def margin(db) -> str:
    parts = []
    for code in ("month", "prev", "all"):
        _, a, b = finance.period(code)
        parts.append(finance.summary(db, code))
        if not db.execute(
            "SELECT 1 FROM fin_rows WHERE coalesce(created,0)>=? AND coalesce(created,0)<?",
            (a, b),
        ).fetchone():
            parts.append("Нет операций за период.")
    return "\n\n".join(parts) + "\n\nБез внесённых доходов и расходов маржа неполная."


def lots(db, page):
    rows = db.execute(
        """SELECT p.id,slug,sale,j.state FROM sol_pool p LEFT JOIN sol_jobs j ON j.item=p.id AND j.state IN ('active','sold','verify','pending') WHERE p.slug NOT LIKE '@%' ORDER BY p.id LIMIT 9 OFFSET ?""",
        (page * 8,),
    ).fetchall()
    lines = []
    for i, slug, sale, state in rows[:8]:
        lease = leased.lease(db, i)
        status = dict(
            active="занят", sold="продан", verify="на проверке", pending="в резерве"
        ).get(state)
        if not status:
            if lease and lease[1] < time.time() + leased.TERM + leased.BUFFER:
                status = "осталось меньше 5 минут с запасом"
            elif lease and not leased.eligible(lease):
                status = "нужна синхронизация или лот недоступен"
            elif sale < 0:
                status = "скрыт"
            else:
                status = "в каталоге"
        model, floor = pricing.metadata(db, i)
        note = (
            ""
            if slug.startswith("@")
            else f" · {escape(model)} · "
            + (f"{floor / 1e9:g} TON" if floor else "проверить цену")
        )
        lines.append(f"{i} · {escape(slug)} · {status} · {pricing.rate(db, i)} S{note}")
    art = db.execute("SELECT count(*) FROM sol_art WHERE emoji IS NOT NULL").fetchone()[
        0
    ]
    return f"Эмодзи подарков · {art}\n" + "\n".join(lines), len(rows) > 8
