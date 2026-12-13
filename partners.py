from operations import readiness
import re, os
from html import escape
from operations import stamp
from icons import premium_button


def setup(db):
    db.executescript("""
 CREATE TABLE IF NOT EXISTS directory(uid INTEGER PRIMARY KEY,handle TEXT UNIQUE COLLATE NOCASE);
 CREATE TABLE IF NOT EXISTS partners(uid INTEGER PRIMARY KEY);
 CREATE TABLE IF NOT EXISTS managed(uid INTEGER,chat INTEGER,PRIMARY KEY(uid,chat));
 CREATE INDEX IF NOT EXISTS managed_chat ON managed(chat);
 CREATE TABLE IF NOT EXISTS planned(slot INTEGER PRIMARY KEY, state TEXT DEFAULT 'waiting');
 CREATE TABLE IF NOT EXISTS autochat(chat INTEGER PRIMARY KEY);
 CREATE TABLE IF NOT EXISTS daily(day INTEGER,uid INTEGER,PRIMARY KEY(day,uid));
 CREATE TABLE IF NOT EXISTS rotations(start INTEGER PRIMARY KEY,finish INTEGER);
 CREATE INDEX IF NOT EXISTS by_start ON slots(start);
 """)


def remember(db, uid, handle):
    with db:
        db.execute(
            "INSERT OR REPLACE INTO directory VALUES(?,?)", (uid, handle or None)
        )


def resolve(db, raw):
    parts = raw.split()
    if not 1 <= len(parts) <= 2:
        raise ValueError("Укажите @username или ID, затем при необходимости ID группы.")
    ref = parts[0]
    if ref.startswith("@"):
        row = db.execute(
            "SELECT uid FROM directory WHERE handle=?", (ref[1:],)
        ).fetchone()
        if not row:
            raise ValueError(
                "Имя не найдено. Попросите человека открыть /start или укажите числовой ID."
            )
        uid = row[0]
    elif re.fullmatch("[1-9][0-9]{0,15}", ref) and int(ref) < 2**52:
        uid = int(ref)
    else:
        raise ValueError("Нужен @username или положительный ID.")
    chat = 0
    if len(parts) > 1:
        if not re.fullmatch("-[1-9][0-9]{0,17}", parts[1]):
            raise ValueError("Проверьте ID группы.")
        chat = int(parts[1])
        if not db.execute(
            "SELECT 1 FROM chats WHERE id=? AND active", (chat,)
        ).fetchone():
            raise ValueError("Сначала подключите группу через /connect.")
    return uid, chat


def grant(db, actor, owner, uid, chat=0):
    if actor != owner or uid <= 0:
        raise ValueError("Нет доступа")
    with db:
        db.execute("INSERT OR IGNORE INTO partners VALUES(?)", (uid,))
        if chat:
            if not db.execute(
                "SELECT 1 FROM chats WHERE id=? AND active", (chat,)
            ).fetchone():
                raise ValueError("Чат отключён")
            db.execute("INSERT OR IGNORE INTO managed VALUES(?,?)", (uid, chat))


def revoke(db, actor, owner, uid):
    if actor != owner:
        raise ValueError("Нет доступа")
    with db:
        db.execute("DELETE FROM managed WHERE uid=?", (uid,))
        db.execute("DELETE FROM partners WHERE uid=?", (uid,))


def active(db, uid):
    return bool(db.execute("SELECT 1 FROM partners WHERE uid=?", (uid,)).fetchone())


def cabinet(db, uid, page, key):
    if not active(db, uid):
        return "Доступ к кабинету закрыт.", []
    tab, _, offset = page.partition(":")
    offset = int(offset or 0)
    rows = []
    if tab == "cabinet":
        n = db.execute(
            "SELECT count(*) FROM managed JOIN chats ON chat=id WHERE uid=? AND active",
            (uid,),
        ).fetchone()[0]
        text = f"<b>Блок партнёра</b>\n\nПодключено чатов · {n}\n"
        text += (
            "Здесь видны только ваши игры и результаты."
            if n
            else "Добавьте бота администратором группы и отправьте /connect от своего имени."
        )
        rows = [
            [key("Ваше расписание", "myslots")],
            [key("Статистика переходов", "mytraffic")],
        ]
        for var, label in [("SUPPORT", "Поддержка"), ("BLOG", "Блог для партнёров")]:
            handle = os.getenv("TRAFFIC_" + var, "").lstrip("@")
            if re.fullmatch(r"[\w]{5,32}", handle, re.ASCII):
                rows.append([premium_button(text=label, url="https://t.me/" + handle)])
        if not rows[-1][0].url:
            rows.append([key("Как подключить чат", "partner")])
        return text, rows
    if tab == "myslots":
        text = "<b>Ваше расписание · МСК</b>"
        data = db.execute(
            """SELECT s.id,start,title,name FROM managed m JOIN chats c ON c.id=m.chat JOIN slots s ON s.chat=c.id
     WHERE m.uid=? AND c.active AND start>=unixepoch() ORDER BY start LIMIT 6 OFFSET ?""",
            (uid, offset),
        ).fetchall()
        for sid, at, title, name in data[:5]:
            text += f"\n\n<b>{stamp(at)}</b> · @{escape(name or '—')}\n{escape(title)} · {readiness(db, sid)}"
    else:
        text = "<b>Ваши чаты · последние 7 дней</b>"
        data = db.execute(
            """SELECT c.id,c.name FROM managed m JOIN chats c ON c.id=m.chat WHERE m.uid=? AND active ORDER BY c.id LIMIT 6 OFFSET ?""",
            (uid, offset),
        ).fetchall()
        for chat, name in data[:5]:
            views = db.execute(
                "SELECT count(distinct visitor) FROM visits JOIN events ON event=id WHERE target=? AND started>=unixepoch()-604800",
                (chat,),
            ).fetchone()[0]
            total, left = db.execute(
                "SELECT count(*),coalesce(sum(present),0) FROM joins WHERE chat=? AND joined>=unixepoch()-604800",
                (chat,),
            ).fetchone()
            rate = f"{left / total:.0%}" if total else "—"
            text += f"\n\n<b>{escape(name or str(chat))}</b>\nЗапуски {views} · Вступили {total} · Остались {left} ({rate})"
    if not data:
        text += "\n\nПока нет данных."
    if offset:
        rows.append([key("Назад", f"{tab}:{offset - 5}")])
    if len(data) > 5:
        rows.append([key("Далее", f"{tab}:{offset + 5}")])
    rows.append([key("В кабинет", "cabinet")])
    return text, rows
