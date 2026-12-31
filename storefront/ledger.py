"""Single-process ledger. All amounts are integer nanoTON."""

import sqlite3
import time
import secrets
from decimal import Decimal
import re

NANO = 10**9
CENT = NANO // 100
MIRROR_BPS = 500


def nano(value):
    s = str(value)
    if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,9})?", s):
        raise ValueError("Проверь сумму в TON")
    return int(Decimal(s) * NANO)


def fmt(n):
    return f"{Decimal(n) / NANO:.9f}".rstrip("0").rstrip(".")


def price(cost, bps):
    if not 0 <= bps <= 10000 or cost <= 0:
        raise ValueError("Проверь цену и наценку")
    return ((cost * (10000 + bps) + 10000 * CENT - 1) // (10000 * CENT)) * CENT


def now():
    return int(time.time())


def open_db(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
    PRAGMA journal_mode=WAL;
    PRAGMA synchronous=FULL;
    CREATE TABLE IF NOT EXISTS buyers(uid TEXT PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0 CHECK(balance>=0));
    CREATE TABLE IF NOT EXISTS deposits(id TEXT PRIMARY KEY, uid TEXT,kind TEXT, amount INTEGER,created INTEGER,invoice TEXT UNIQUE,url TEXT,proof TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,uid TEXT,recipient TEXT,name TEXT,qty INTEGER,cost INTEGER,charge INTEGER,expires INTEGER,state TEXT,tx TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS mirror_rates(bot INTEGER PRIMARY KEY,owner INTEGER,username TEXT,markup INTEGER,updated INTEGER);
    CREATE TABLE IF NOT EXISTS mirror_sales(ref TEXT PRIMARY KEY,bot INTEGER,owner INTEGER,markup INTEGER,base INTEGER,margin INTEGER);
    CREATE INDEX IF NOT EXISTS mirror_owner ON mirror_sales(bot,owner);
    CREATE TABLE IF NOT EXISTS order_dates(ref TEXT PRIMARY KEY,submitted INTEGER);
    CREATE TRIGGER IF NOT EXISTS track_submit AFTER UPDATE OF state ON orders WHEN NEW.state='submitted' BEGIN
        INSERT OR IGNORE INTO order_dates VALUES(NEW.id,unixepoch());
    END;
    CREATE INDEX IF NOT EXISTS orders_uid ON orders(uid);
    CREATE INDEX IF NOT EXISTS deposits_uid ON deposits(uid);
    UPDATE orders SET state='review' WHERE state='sending';
    """)
    return db


def credit(db, ref, amount, proof):
    with db:
        row = db.execute(
            "UPDATE OR IGNORE deposits SET proof=? WHERE id=? AND amount=? AND proof IS NULL RETURNING uid",
            (proof, ref, amount),
        ).fetchone()
        if not row:
            return False
        if not db.execute(
            "UPDATE buyers SET balance=balance+? WHERE uid=?", (amount, row[0])
        ).rowcount:
            raise RuntimeError()
        return True


def quote(db, uid, target, name, qty, cost, bps, mirror=""):
    ref = secrets.token_hex(12)
    total = price(cost, MIRROR_BPS if mirror else bps)
    with db:
        db.execute(
            "UPDATE orders SET state='expired' WHERE uid=? AND state='quote'", (uid,)
        )
        if mirror:
            if not isinstance(mirror, str) or not re.fullmatch(
                "[1-9][0-9]{0,15}", mirror
            ):
                raise ValueError("Проверь ссылку витрины.")
            row = db.execute(
                "SELECT owner,markup FROM mirror_rates WHERE bot=? AND updated>unixepoch()-300",
                (mirror,),
            ).fetchone()
            if not row:
                raise ValueError("Витрина временно недоступна.")
            owner, markup = row
            base = total
            total = price(base, markup * 100)
            db.execute(
                "INSERT INTO mirror_sales VALUES(?,?,?,?,?,?)",
                (ref, int(mirror), owner, markup, base, total - base),
            )
        db.execute(
            "INSERT INTO orders VALUES(?,?,?,?,?,?,?,?, 'quote',NULL)",
            (ref, uid, target, name, qty, cost, total, now() + 120),
        )
    return ref


def reserve(db, uid, ref):
    with db:
        o = db.execute(
            "UPDATE orders SET state='queued' WHERE id=? AND uid=? AND state='quote' AND expires>? RETURNING *",
            (ref, uid, now()),
        ).fetchone()
        if not o:
            raise ValueError("Цена устарела или заказ уже принят. Обнови расчёт.")
        if db.execute(
            """SELECT 1 FROM mirror_sales s WHERE s.ref=? AND NOT EXISTS
                (SELECT 1 FROM mirror_rates m WHERE m.bot=s.bot AND m.owner=s.owner
                AND m.updated>unixepoch()-300)""",
            (ref,),
        ).fetchone():
            raise ValueError("Витрина временно недоступна.")
        if not db.execute(
            "UPDATE buyers SET balance=balance-? WHERE uid=? AND balance>=?",
            (o["charge"], uid, o["charge"]),
        ).rowcount:
            raise ValueError("Недостаточно TON. Пополни баланс.")
        return o


def refund(db, ref):
    with db:
        row = db.execute(
            "UPDATE orders SET state='refunded' WHERE id=? AND state='queued' RETURNING uid,charge",
            (ref,),
        ).fetchone()
        if row:
            db.execute(
                "UPDATE buyers SET balance=balance+? WHERE uid=?", (row[1], row[0])
            )


async def fulfill(db, provider, order):
    ref = order["id"]
    try:
        if order["expires"] <= now():
            raise ValueError()
        messages = await provider.prepare(order)
        if order["expires"] <= now():
            raise ValueError()
    except Exception:
        refund(db, ref)
        return
    with db:
        if not db.execute(
            "UPDATE orders SET state='sending' WHERE id=? AND state='queued'", (ref,)
        ).rowcount:
            return
    try:
        tx = await provider.send(messages)
        if not tx:
            raise ValueError()
        with db:
            db.execute("UPDATE orders SET state='submitted',tx=? WHERE id=?", (tx, ref))
    except Exception:
        with db:
            db.execute("UPDATE orders SET state='review' WHERE id=?", (ref,))
