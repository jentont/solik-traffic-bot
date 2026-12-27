import time, hashlib
from datetime import datetime, timedelta
from operations import MSK


def plan(db, now=None):
    now = int(time.time() if now is None else now)
    start = int(
        (datetime.fromtimestamp(now, MSK) + timedelta(days=1))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )
    end = start + 604800
    if db.execute(
        "SELECT 1 FROM rotations WHERE finish>? AND start<?", (start, end)
    ).fetchone():
        return start, [], 0
    ranked = db.execute(
        """WITH scores AS (
 SELECT g.chat,count(distinct p.player) score FROM games g JOIN players p ON g.id=p.game WHERE g.deadline BETWEEN ? AND ? GROUP BY g.chat)
 SELECT id,coalesce(score,0) FROM chats LEFT JOIN scores ON id=scores.chat WHERE active AND name IS NOT NULL AND id IN (SELECT chat FROM managed)
 ORDER BY 2 DESC, id""",
        (now - 604800, now),
    ).fetchall()
    taken = set()
    days = {}
    for chat, at in db.execute(
        "SELECT chat,start FROM slots WHERE start>=? AND start<?", (start, end)
    ):
        taken.add(at // 300)
        days.setdefault(chat, set()).add((at - start) // 86400)
    result = []
    # Круг 1 даёт место каждому. В круг 2 проходят активные лидеры.
    for round_id in (0, 1):
        for i, (chat, score) in enumerate(ranked):
            if round_id and (not score or i >= (len(ranked) + 4) // 5):
                continue
            used = days.setdefault(chat, set())
            if len(used) > round_id:
                continue
            for j in range(7 * 120):
                day = (i + round_id * 3 + j // 120) % 7
                at = (
                    start
                    + day * 86400
                    + 11 * 3600
                    + ((i // 7 + round_id * 60 + j) % 120) * 300
                )
                if day not in used and at // 300 not in taken:
                    result.append((chat, at, "Игра с Соликом"))
                    used.add(day)
                    taken.add(at // 300)
                    break
            else:
                raise ValueError(
                    "Не хватает свободных интервалов. Проверьте календарь."
                )
    return start, sorted(result, key=lambda row: row[1]), len(ranked)


def digest(plan):
    return hashlib.sha256(repr(plan).encode()).hexdigest()[:16]


def commit(db, actor, owner, token):
    if actor != owner:
        raise ValueError("Нет доступа")
    with db:
        current = plan(db)
        start, rows, n = current
        if not rows or token != digest(current):
            raise ValueError("План изменился. Откройте ротацию заново.")
        db.execute("INSERT INTO rotations VALUES(?,?)", (start, start + 604800))
        for row in rows:
            sid = db.execute(
                "INSERT INTO slots(chat,start,title) VALUES(?,?,?)", row
            ).lastrowid
            db.execute("INSERT INTO planned(slot) VALUES(?)", (sid,))
    return len(rows)


def due(db):
    return db.execute("""SELECT slot,s.chat,(SELECT id FROM games g WHERE g.chat=s.chat AND deadline IS NULL ORDER BY id LIMIT 1) gid
 FROM slots s JOIN planned ON slot=s.id JOIN autochat a ON a.chat=s.chat JOIN chats c ON c.id=s.chat
 WHERE state='waiting' AND c.active AND s.chat IN (SELECT chat FROM managed)
 AND start BETWEEN unixepoch()-60 AND unixepoch() AND gid IS NOT NULL ORDER BY start""").fetchall()


async def launch(bot, net):
    import asyncio, games, contests
    from aiogram.exceptions import TelegramAPIError

    db = net.db
    while True:
        for sid, chat, gid in due(db):
            if (sid, chat, gid) not in map(tuple, due(db)):
                continue
            try:
                text = games.reserve_game(db, chat, gid)
            except ValueError:
                continue
            with db:
                db.execute("UPDATE planned SET state='sending' WHERE slot=?", (sid,))
            try:
                message = await bot.send_message(
                    chat, text, reply_markup=contests.buttons(db, gid)
                )
            except TelegramAPIError:
                with db:
                    db.execute("UPDATE planned SET state='check' WHERE slot=?", (sid,))
            else:
                with db:
                    db.execute(
                        "UPDATE games SET prompt=? WHERE id=?",
                        (message.message_id, gid),
                    )
                    db.execute("UPDATE planned SET state='sent' WHERE slot=?", (sid,))
        await asyncio.sleep(3)
