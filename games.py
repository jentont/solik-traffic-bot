import re
import time


def setup(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS rewards(game INTEGER PRIMARY KEY,gift TEXT,price INTEGER,state TEXT DEFAULT 'ready')"""
    )
    db.execute("""CREATE TABLE IF NOT EXISTS players(
        game INTEGER, player INTEGER, PRIMARY KEY(game, player))""")
    db.execute("""CREATE TABLE IF NOT EXISTS games(
        id INTEGER PRIMARY KEY, chat INTEGER, word TEXT, hint TEXT, code TEXT UNIQUE,
        prompt INTEGER, deadline REAL, winner INTEGER, answer INTEGER)""")

    db.execute("CREATE INDEX IF NOT EXISTS game_queue ON games(chat,deadline)")
    db.execute("CREATE INDEX IF NOT EXISTS game_prompt ON games(chat,prompt)")


def prepare(db, chat, word, code, hint):
    with db:
        return insert(db, chat, word, code, hint)


def insert(db, chat, word, code, hint):
    if (
        not re.fullmatch("[а-яёА-ЯЁ]{4,18}", word)
        or not 1 <= len(hint) <= 200
        or (code is not None and not 1 <= len(code.upper()) <= 64)
    ):
        raise ValueError("Нужно русское слово из 4–18 букв, код и короткая подсказка.")
    row = db.execute(
        """INSERT OR IGNORE INTO games(chat,word,hint,code)
            SELECT id,?,?,? FROM chats WHERE id=? AND active""",
        (word.lower(), hint, code.upper() if code else None, chat),
    )
    if not row.rowcount:
        raise ValueError("Проверьте подключение группы и уникальность кода.")
    return row.lastrowid


def reserve_game(db, chat, gid):
    with db:
        if not db.execute(
            """UPDATE games SET deadline=? WHERE id=? AND chat=? AND deadline IS NULL
            AND chat IN (SELECT id FROM chats WHERE active)
            AND NOT EXISTS (SELECT 1 FROM games WHERE chat=? AND deadline>? AND winner IS NULL)""",
            (time.time() + 180, gid, chat, chat, time.time()),
        ).rowcount:
            raise ValueError("Раунд недоступен или уже идёт игра.")
        word, hint = db.execute(
            "SELECT word,hint FROM games WHERE id=?", (gid,)
        ).fetchone()
        gift = db.execute("SELECT price FROM rewards WHERE game=?", (gid,)).fetchone()
        prize = f"подарок Telegram за {gift[0]} ⭐" if gift else "промокод на эмодзи"
        mask = " ".join(c.upper() if i in (0, 2) else "▪" for i, c in enumerate(word))
        return (
            f"🧩 Угадай слово · раунд №{gid}\n\n{mask}\n{hint}\n\n"
            "Ответьте на это сообщение одним словом за 3 минуты. Первый правильный ответ, "
            f"который обработает бот, получит {prize}. Правки не учитываются."
        )


def guess(db, chat, prompt, uid, mid, text):
    with db:
        now = time.time()
        db.execute(
            """INSERT OR IGNORE INTO players(game,player)
            SELECT id,? FROM games WHERE chat=? AND prompt=? AND winner IS NULL
            AND deadline>? AND chat IN (SELECT id FROM chats WHERE active)""",
            (uid, chat, prompt, now),
        )
        return db.execute(
            """UPDATE games SET winner=?,answer=? WHERE chat=? AND prompt=?
            AND winner IS NULL AND deadline>? AND replace(word,'ё','е')=?
            AND chat IN (SELECT id FROM chats WHERE active)""",
            (uid, mid, chat, prompt, now, text.strip().lower().replace("ё", "е")),
        ).rowcount


def prizes(db, uid):
    return [
        r[0]
        for r in db.execute(
            "SELECT code FROM games WHERE winner=? AND code IS NOT NULL ORDER BY id DESC LIMIT 10",
            (uid,),
        )
    ]


def participation(db, chat, first, last):
    if not 0 < first < last:
        raise ValueError("Укажите номера двух раундов в порядке запуска.")
    rows = db.execute(
        """SELECT id,deadline FROM games WHERE chat=? AND id IN (?,?)
        AND prompt IS NOT NULL ORDER BY deadline""",
        (chat, first, last),
    ).fetchall()
    if len(rows) != 2 or rows[0][0] != first:
        raise ValueError("Проверьте чат, номера и порядок запуска раундов.")
    return tuple(
        db.execute(
            """SELECT count(*),coalesce(sum(game=?),0),coalesce(sum(game=?),0),
            count(*)-count(DISTINCT player) FROM players WHERE game IN (?,?)""",
            (first, last, first, last),
        ).fetchone()[1:]
    )
