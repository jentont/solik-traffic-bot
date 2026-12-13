import asyncio
import time
from datetime import datetime, timezone, timedelta
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramAPIError

router = Router()
MSK = timezone(timedelta(hours=3))


def setup(db):
    db.executescript("""
 CREATE TABLE IF NOT EXISTS connections(id INTEGER PRIMARY KEY CHECK(id=1), slot TEXT DEFAULT 'off',address TEXT DEFAULT '');
 INSERT OR IGNORE INTO connections(id) VALUES(1);
 CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY, uid INTEGER, question TEXT, created INTEGER DEFAULT(unixepoch()),reply TEXT);
 CREATE TABLE IF NOT EXISTS simulation(uid INTEGER, ref TEXT PRIMARY KEY, delta INTEGER, detail TEXT, created INTEGER DEFAULT(unixepoch()));
 CREATE TABLE IF NOT EXISTS checkout(uid INTEGER PRIMARY KEY,token TEXT,stage TEXT,dest TEXT,amount INTEGER,expires REAL);
 CREATE TABLE IF NOT EXISTS staff(uid INTEGER PRIMARY KEY);
 CREATE TABLE IF NOT EXISTS alerts(uid INTEGER PRIMARY KEY, since REAL);
 CREATE TABLE IF NOT EXISTS slots(id INTEGER PRIMARY KEY AUTOINCREMENT, chat INTEGER, start INTEGER, title TEXT, UNIQUE(chat,start));
 CREATE TABLE IF NOT EXISTS notices(slot INTEGER, uid INTEGER, PRIMARY KEY(slot,uid));
 CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, uid INTEGER, item TEXT, recipient TEXT, state TEXT DEFAULT 'ожидает');
 CREATE UNIQUE INDEX IF NOT EXISTS one_request ON requests(uid,item,recipient) WHERE state='ожидает';
 """)


def staff(db, uid, owner):
    return uid == owner or bool(
        db.execute("SELECT 1 FROM staff WHERE uid=?", (uid,)).fetchone()
    )


def schedule(db):
    return db.execute(
        """SELECT slots.id,chat,start,title,name FROM slots JOIN chats ON chat=chats.id
 WHERE active AND name IS NOT NULL AND
 (NOT EXISTS(SELECT 1 FROM planned WHERE slot=slots.id) OR
 (chat IN (SELECT chat FROM autochat) AND chat IN (SELECT chat FROM managed)
 AND (SELECT count(*) FROM games WHERE games.chat=slots.chat AND deadline IS NULL)>=(SELECT count(*) FROM slots s JOIN planned p ON p.slot=s.id WHERE s.chat=slots.chat AND s.start BETWEEN unixepoch() AND slots.start)))
 AND start BETWEEN ? AND ? ORDER BY start LIMIT 8""",
        (time.time(), time.time() + 604800),
    ).fetchall()


def stamp(t):
    return datetime.fromtimestamp(t, MSK).strftime("%d.%m · %H:%M")


def add_slot(db, chat, start, title):
    if not time.time() < start <= time.time() + 604800 or not 1 <= len(title) <= 48:
        raise ValueError("Выберите время в ближайшие 7 дней и название до 48 знаков.")
    with db:
        row = db.execute(
            """INSERT OR IGNORE INTO slots(chat,start,title) SELECT id,?,? FROM chats
  WHERE id=? AND active AND name IS NOT NULL""",
            (start, title, chat),
        )
        if not row.rowcount:
            raise ValueError("Проверьте публичный чат и свободное время.")
        return row.lastrowid


def claim(db, sid, uid):
    with db:
        return db.execute(
            """INSERT OR IGNORE INTO notices SELECT slots.id,alerts.uid FROM slots,alerts,chats
  WHERE slots.chat=chats.id AND chats.active AND slots.id=? AND alerts.uid=? AND start BETWEEN ? AND ?""",
            (sid, uid, time.time(), time.time() + 600),
        ).rowcount


async def reminders(bot, net):
    db = net.db
    while True:
        for sid, chat, start, title, name in schedule(db):
            if start > time.time() + 600:
                break
            try:
                if (await bot.get_chat(chat)).username != name:
                    continue
            except TelegramAPIError:
                continue
            bulk = db.execute("SELECT 1 FROM planned WHERE slot=?", (sid,)).fetchone()
            if bulk:
                day = (start + 10800) // 86400
                eligible = db.execute(
                    """SELECT id FROM slots JOIN planned ON slot=id JOIN autochat USING(chat)
                    WHERE (start+10800)/86400=? AND chat IN (SELECT chat FROM managed)
                    AND EXISTS(SELECT 1 FROM games WHERE games.chat=slots.chat AND (deadline IS NULL OR deadline>slots.start))
                    ORDER BY start""",
                    (day,),
                ).fetchall()
                ids = [r[0] for r in eligible]
                if sid not in ids:
                    continue
                users = db.execute(
                    "SELECT uid FROM alerts WHERE (uid+?)%?=?",
                    (day, len(ids), ids.index(sid)),
                ).fetchall()
            else:
                users = db.execute("SELECT uid FROM alerts").fetchall()
            for (uid,) in users:
                if bulk:
                    with db:
                        if not db.execute(
                            "INSERT OR IGNORE INTO daily VALUES(?,?)", (day, uid)
                        ).rowcount:
                            continue
                if claim(db, sid, uid):
                    try:
                        await bot.send_message(
                            uid,
                            f"Солик · {stamp(start)} МСК\n{title}\nhttps://t.me/{name}\nОтключить напоминания — /start",
                        )
                    except TelegramAPIError:
                        pass
                    await asyncio.sleep(0.1)
        await asyncio.sleep(20)


@router.message(
    F.chat.type == "private", Command("team", "remove", "slot", "cancel_slot", "close")
)
async def control(message, command, net, manager):
    db = net.db
    uid = message.from_user.id
    if not staff(db, uid, manager):
        return
    cmd = command.command
    args = (command.args or "").strip()
    try:
        with db:
            if cmd == "slot":
                chat, day, hour, title = args.split(maxsplit=3)
                at = datetime.strptime(day + " " + hour, "%Y-%m-%d %H:%M").replace(
                    tzinfo=MSK
                )
                sid = add_slot(db, int(chat), int(at.timestamp()), title)
                result = f"В расписании №{sid} · {stamp(at.timestamp())} МСК"
            elif cmd == "cancel_slot":
                result = (
                    "Событие снято"
                    if db.execute("DELETE FROM slots WHERE id=?", (int(args),)).rowcount
                    else "Нет события"
                )
            elif uid != manager:
                return
            elif cmd == "close":
                result = (
                    "Заявка закрыта"
                    if db.execute(
                        "UPDATE requests SET state='закрыта' WHERE id=?", (int(args),)
                    ).rowcount
                    else "Нет заявки"
                )
            else:
                target = int(args)
                if target <= 0 or target == manager:
                    raise ValueError()
                db.execute(
                    "INSERT OR IGNORE INTO staff VALUES(?)"
                    if cmd == "team"
                    else "DELETE FROM staff WHERE uid=?",
                    (target,),
                )
                result = "Состав команды обновлён"
    except (ValueError, OverflowError):
        result = "Проверьте ID, дату и формат команды в панели."
    await message.answer(result)


def readiness(db, sid):
    row = db.execute(
        """SELECT chat,start FROM slots JOIN planned ON slot=id WHERE id=?""", (sid,)
    ).fetchone()
    if not row:
        return "Ручной запуск"
    chat, at = row
    if not db.execute("SELECT 1 FROM managed WHERE chat=?", (chat,)).fetchone():
        return "Нет партнёра"
    if not db.execute("SELECT 1 FROM autochat WHERE chat=?", (chat,)).fetchone():
        return "Нужен /autoplay on"
    needed = db.execute(
        "SELECT count(*) FROM slots JOIN planned ON slot=id WHERE chat=? AND start BETWEEN unixepoch() AND ?",
        (chat, at),
    ).fetchone()[0]
    available = db.execute(
        "SELECT count(*) FROM games WHERE chat=? AND deadline IS NULL", (chat,)
    ).fetchone()[0]
    return "Автозапуск готов" if available >= needed else "Нужен раунд с призом"
