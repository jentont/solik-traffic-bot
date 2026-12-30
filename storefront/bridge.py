"""Shared database, read-only balance in Telegram, no access to the site session."""

import os, sqlite3, secrets, hashlib
from pathlib import Path
from .ledger import fmt


def setup(db):
    db.executescript("""
 CREATE TABLE IF NOT EXISTS paired(tg INTEGER PRIMARY KEY, buyer TEXT UNIQUE);
 CREATE TABLE IF NOT EXISTS pairing(pin TEXT PRIMARY KEY,tg INTEGER UNIQUE,expires INTEGER);
 """)


def digest(pin):
    return hashlib.sha256(pin.encode()).hexdigest()


def link(db, uid, pin):
    with db:
        row = db.execute(
            "DELETE FROM pairing WHERE pin=? AND expires>unixepoch() RETURNING tg",
            (digest(pin),),
        ).fetchone()
        if (
            not row
            or not db.execute(
                "INSERT OR IGNORE INTO paired VALUES(?,?)", (row[0], uid)
            ).rowcount
        ):
            raise ValueError("Проверь код привязки и срок действия.")
        return str(row[0])


def bot_link(u, cmd):
    path = os.getenv("SOLIK_SHOP_DB")
    if not path:
        return "Связь с сайтом ещё не настроена."
    try:
        db = sqlite3.connect(
            Path(path).resolve().as_uri() + "?mode=rw", uri=True, timeout=1
        )
        try:
            with db:
                if cmd == "unpair":
                    db.execute("DELETE FROM paired WHERE tg=?", (u,))
                    db.execute("DELETE FROM pairing WHERE tg=?", (u,))
                    return "Связь отключена."
                r = db.execute(
                    "SELECT balance FROM buyers JOIN paired ON uid=buyer WHERE tg=?",
                    (u,),
                ).fetchone()
                if r:
                    return f"Баланс сайта · {fmt(r[0])} TON. Отвязать /unpair"
                pin = secrets.token_urlsafe(16)
                db.execute(
                    "INSERT OR REPLACE INTO pairing VALUES(?,?,unixepoch()+300)",
                    (digest(pin), u),
                )
                return f"Введи в своём профиле на сайте в течение 5 минут. Не пересылай код.\n{pin}"
        finally:
            db.close()
    except sqlite3.Error:
        return "Связь с сайтом недоступна."
