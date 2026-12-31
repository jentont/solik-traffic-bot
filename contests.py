"""Contest rules and persistent scoring shared by manual and scheduled games."""

import secrets
import time
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

NAMES = {
    "word": "🧩 Угадай слово",
    "dice": "🎲 Кубики",
    "quick": "⚡ Реакция",
    "rebus": "🧠 Ребус",
    "number": "🎯 Угадай число",
    "cat": "🐱 Поймай Солика",
    "top": "🏆 Топ активности",
}
RULES = {
    "word": "Ответь на сообщение словом по подсказке и открытым буквам.",
    "dice": "Нажми кнопку один раз. Солик бросит два кубика. Выиграет наибольшая сумма. При равенстве — первый, кто её набрал.",
    "quick": "Первым нажми «Успеть».",
    "rebus": "Разгадай эмодзи. Ответь на сообщение одним словом.",
    "number": "Ответь числом от 1 до 100. У каждого 5 разных попыток.",
    "cat": "Через 5–30 секунд появится кнопка. Первым поймай Солика.",
    "top": "За 7 дней до старта побеждает участник с наибольшим числом активных минут. При равенстве — кто раньше набрал баллы.",
}
GUIDE = """Игра за S

/contest ID_чата тип сумма_S

🎲 dice · Кубики
⚡ quick · Реакция
🎯 number · Число
🐱 cat · Поймай Солика
🏆 top · Топ за 7 дней

Обычный приз можно оставить без суммы
/contest -1001234567890 dice

Для ребуса и слова добавь ответ и подсказку
/contest -1001234567890 rebus - снеговик ❄️🥕⛄
/contest -1001234567890 word - бюро Здесь выдают справки

«-» означает обычный приз. Владелец может указать свою сумму
/contest -1001234567890 quick 1000

Для запуска в группе отправь /play с номером игры. S начислятся автоматически."""


def result(db, gid):
    r = db.execute(
        "SELECT prize_s FROM games WHERE id=? AND winner IS NOT NULL", (gid,)
    ).fetchone()
    return (
        f"Начислено {r[0]:,} S на аренду NFT.".replace(",", " ")
        if r and r[0]
        else "Приз в разделе «Мои призы»."
    )


def setup(db):
    columns = {r[1] for r in db.execute("PRAGMA table_info(games)")}
    for name, typ in (
        ("kind", "TEXT NOT NULL DEFAULT 'word'"),
        ("prize_s", "INTEGER CHECK(prize_s BETWEEN 1 AND 1000000)"),
        ("reveal", "REAL"),
        ("nonce", "TEXT"),
        ("closed", "INTEGER DEFAULT 0"),
    ):
        if name not in columns:
            db.execute(f"ALTER TABLE games ADD COLUMN {name} {typ}")
    if "closed" not in columns:
        db.execute("UPDATE games SET closed=1 WHERE deadline<=unixepoch()")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS attempts(game INTEGER,uid INTEGER,value INTEGER, mid INTEGER,UNIQUE(game,uid,value));
    CREATE TABLE IF NOT EXISTS activity(chat INTEGER,minute INTEGER,uid INTEGER,PRIMARY KEY(chat,minute,uid));
    CREATE INDEX IF NOT EXISTS activity_time ON activity(minute);
    CREATE INDEX IF NOT EXISTS unfinished ON games(closed,deadline);
    """)


def details(kind, extra):
    if kind not in NAMES:
        raise ValueError("Неизвестный тип. Отправь /contest")
    if kind in ("word", "rebus"):
        parts = extra.split(maxsplit=1)
        if len(parts) != 2:
            raise ValueError("Добавь ответ и подсказку.")
        return parts
    if extra:
        raise ValueError("Лишние параметры. Отправь /contest")
    return str(1 + secrets.randbelow(100)) if kind == "number" else "", NAMES[kind]


def keyboard(gid, kind, nonce):
    label = {
        "quick": "⚡ Успеть",
        "cat": "🐱 Поймать Солика",
        "dice": "🎲 Бросить кубики",
    }.get(kind)
    if label:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=label, callback_data=f"round:{gid}:{nonce}")]
            ]
        )


def buttons(db, gid):
    kind, nonce = db.execute(
        "SELECT kind,nonce FROM games WHERE id=?", (gid,)
    ).fetchone()
    if kind != "cat":
        return keyboard(gid, kind, nonce)


def note(db, chat, uid, minute):
    with db:
        db.execute(
            """INSERT OR IGNORE INTO activity SELECT id,?,? FROM chats WHERE active AND id=?""",
            (minute, uid, chat),
        )


def score_top(db, gid, chat, owner, now):
    minute = int(now // 60)
    with db:
        ranking = db.execute(
            """SELECT uid,count(*) FROM activity WHERE chat=? AND minute>=? AND minute<?
        AND uid!=? AND uid NOT IN (SELECT uid FROM staff) GROUP BY uid ORDER BY count(*) DESC,max(minute),max(rowid)""",
            (chat, minute - 10080, minute, owner),
        ).fetchall()
        db.executemany(
            "INSERT OR IGNORE INTO players VALUES(?,?)", [(gid, u) for u, n in ranking]
        )
        if ranking:
            u, n = ranking[0]
            db.execute(
                "UPDATE games SET winner=? WHERE id=? AND winner IS NULL", (u, gid)
            )
            return f"🏆 Победитель · {u} · {n} активных минут. {result(db, gid)}"
        return "Пока нет участников за последние 7 дней."


def click(db, gid, chat, prompt, uid, nonce):
    with db:
        row = db.execute(
            """SELECT kind FROM games JOIN chats ON chats.id=games.chat
        WHERE games.id=? AND chat=? AND prompt=? AND active AND winner IS NULL AND deadline>? AND nonce=? AND reveal IS NULL""",
            (gid, chat, prompt, time.time(), nonce),
        ).fetchone()
        if not row or row[0] not in ("quick", "cat", "dice"):
            return "Раунд закрыт или ещё не начался.", False
        if not db.execute(
            "INSERT OR IGNORE INTO players VALUES(?,?)", (gid, uid)
        ).rowcount:
            return "Бросок уже засчитан.", False
        if row[0] == "dice":
            a, b = 1 + secrets.randbelow(6), 1 + secrets.randbelow(6)
            db.execute(
                "INSERT INTO attempts VALUES(?,?,?,?)", (gid, uid, a + b, prompt)
            )
            return (
                f"🎲 {a} + {b} = {a + b}. Итоги через три минуты после старта.",
                False,
            )
        if db.execute(
            "UPDATE games SET winner=? WHERE id=? AND winner IS NULL", (uid, gid)
        ).rowcount:
            return "Победа!", True
        return "Раунд завершён.", False


def end(db, gid, owner, now):
    with db:
        row = db.execute(
            """UPDATE games SET closed=1 WHERE id=? AND closed=0 AND deadline<=? AND winner IS NULL AND prompt IS NOT NULL AND chat IN (SELECT id FROM chats WHERE active) RETURNING kind,chat,word,deadline""",
            (gid, now),
        ).fetchone()
        if not row:
            return
        kind, chat, word, deadline = row
        if kind == "top":
            return score_top(db, gid, chat, owner, deadline - 1)
        if kind == "dice":
            best = db.execute(
                "SELECT uid,value FROM attempts WHERE game=? ORDER BY value DESC,rowid LIMIT 1",
                (gid,),
            ).fetchone()
            if best:
                db.execute("UPDATE games SET winner=? WHERE id=?", (best[0], gid))
                return f"🎲 Победитель · {best[0]} · {best[1]} очков. {result(db, gid)}"
        return "Время вышло. Победителя нет." + (f" Ответ — {word}." if word else "")
