import contests, secrets
import re
import time

DEFAULT_S = 500


def setup_points(db):
    # Both the winning update and the balance entry commit or roll back together.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS game_settings(id INTEGER PRIMARY KEY CHECK(id=1), prize INTEGER NOT NULL CHECK(prize BETWEEN 1 AND 1000000));
        CREATE TRIGGER IF NOT EXISTS game_win_s AFTER UPDATE OF winner ON games
        WHEN OLD.winner IS NULL AND NEW.winner IS NOT NULL AND NEW.prize_s>0
        BEGIN
            INSERT INTO sol_points(ref,uid,delta) VALUES('game:'||NEW.id,NEW.winner,NEW.prize_s);
        END;
    """)
    # Keep prizes already announced in chats. Unpublished rounds use S.
    with db:
        db.execute(
            """UPDATE games SET prize_s=? WHERE prize_s IS NULL AND deadline IS NULL
                     AND winner IS NULL AND prompt IS NULL""",
            (default_prize(db),),
        )
        db.execute("""UPDATE rewards SET state='converted' WHERE state='ready'
            AND game IN (SELECT id FROM games WHERE prize_s>0 AND deadline IS NULL)""")


def default_prize(db):
    row = db.execute("SELECT prize FROM game_settings WHERE id=1").fetchone()
    return row[0] if row else DEFAULT_S


def amount(db, value, owner=True):
    standard = default_prize(db)
    if value in ("", "-", "S", "s"):
        return standard
    if not re.fullmatch(r"[1-9][0-9]{0,6}", value) or int(value) > 1000000:
        raise ValueError("Укажи приз от 1 до 1 000 000 S или «-» для обычной суммы.")
    n = int(value)
    if not owner and n != standard:
        raise ValueError(
            f"Помощник может назначить только обычный приз · {standard} S. Укажи «-»."
        )
    return n


def points_game(db, chat, word, prize, hint, kind="word", *, owner=True):
    with db:
        return insert_points(db, chat, word, prize, hint, kind, owner=owner)


def insert_points(db, chat, word, prize, hint, kind="word", *, owner=True):
    n = amount(db, prize, owner)
    gid = insert(db, chat, word, None, hint, kind)
    db.execute("UPDATE games SET prize_s=? WHERE id=?", (n, gid))
    return gid


def prize_text(db, gid):
    row = db.execute("SELECT prize_s FROM games WHERE id=?", (gid,)).fetchone()
    if row and row[0]:
        return f"{row[0]:,} S".replace(",", " ")
    gift = db.execute("SELECT price FROM rewards WHERE game=?", (gid,)).fetchone()
    return f"подарок Telegram за {gift[0]} ⭐" if gift else "промокод на эмодзи"


def fund(db):
    won, waiting = (
        db.execute("""SELECT coalesce(sum(CASE WHEN winner IS NOT NULL THEN prize_s END),0),
        coalesce(sum(CASE WHEN winner IS NULL AND (deadline IS NULL OR deadline>unixepoch()
        OR (kind IN ('dice','top') AND prompt IS NOT NULL AND closed=0)) THEN prize_s END),0)
        FROM games WHERE prize_s IS NOT NULL""").fetchone()
    )
    return f"Обычный приз · {default_prize(db):,} S\nНачислено · {won:,} S\nВ очереди и в игре · {waiting:,} S".replace(
        ",", " "
    )


def setup(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS rewards(game INTEGER PRIMARY KEY,gift TEXT,price INTEGER,state TEXT DEFAULT 'ready')"""
    )
    db.execute("""CREATE TABLE IF NOT EXISTS players(
        game INTEGER, player INTEGER, PRIMARY KEY(game, player))""")
    db.execute("""CREATE TABLE IF NOT EXISTS games(
        id INTEGER PRIMARY KEY, chat INTEGER, word TEXT, hint TEXT, code TEXT UNIQUE,
        prompt INTEGER, deadline REAL, winner INTEGER, answer INTEGER)""")

    contests.setup(db)
    db.execute("CREATE INDEX IF NOT EXISTS game_queue ON games(chat,deadline)")
    db.execute("CREATE INDEX IF NOT EXISTS game_prompt ON games(chat,prompt)")


def prepare(db, chat, word, code, hint, kind="word"):
    with db:
        return insert(db, chat, word, code, hint, kind)


def insert(db, chat, word, code, hint, kind="word"):
    if (
        kind not in contests.NAMES
        or (kind == "word" and not re.fullmatch("[а-яёА-ЯЁ]{4,18}", word))
        or (kind == "rebus" and not re.fullmatch("[а-яёА-ЯЁ]{2,30}", word))
        or (kind == "number" and not re.fullmatch(r"[1-9][0-9]?|100", word))
        or not 1 <= len(hint) <= 200
        or (code is not None and not 1 <= len(code.upper()) <= 64)
    ):
        raise ValueError(
            "Проверь ответ и подсказку. Для игры в слова нужно 4–18 русских букв."
        )
    row = db.execute(
        """INSERT OR IGNORE INTO games(chat,word,hint,code,kind)
            SELECT id,?,?,?,? FROM chats WHERE id=? AND active""",
        (word.lower(), hint, code.upper() if code else None, kind, chat),
    )
    if not row.rowcount:
        raise ValueError("Проверьте подключение группы и уникальность кода.")
    return row.lastrowid


def reserve_game(db, chat, gid):
    with db:
        now = time.time()
        if not db.execute(
            """UPDATE games SET deadline=?+CASE WHEN kind='top' THEN 1 ELSE 180 END,
            nonce=?,reveal=CASE WHEN kind='cat' THEN ? END WHERE id=? AND chat=? AND deadline IS NULL
            AND chat IN (SELECT id FROM chats WHERE active)
            AND NOT EXISTS (SELECT 1 FROM games WHERE chat=? AND deadline>? AND winner IS NULL)""",
            (
                now,
                secrets.token_hex(8),
                now + 5 + secrets.randbelow(26),
                gid,
                chat,
                chat,
                now,
            ),
        ).rowcount:
            raise ValueError("Раунд недоступен или уже идёт игра.")
        word, hint, kind = db.execute(
            "SELECT word,hint,kind FROM games WHERE id=?", (gid,)
        ).fetchone()
        prize = prize_text(db, gid)
        if kind != "word":
            clue = hint + "\n" if kind == "rebus" else ""
            timer = "Итоги за неделю" if kind == "top" else "3 минуты"
            return f"{contests.NAMES[kind]} · №{gid} · {timer}\n\n{clue}{contests.RULES[kind]}\n\nПриз · {prize}"
        mask = " ".join(c.upper() if i in (0, 2) else "▪" for i, c in enumerate(word))
        return (
            f"🧩 Угадай слово · раунд №{gid}\n\n{mask}\n{hint}\n\n"
            "Ответьте на это сообщение одним словом за 3 минуты. Первый правильный ответ, "
            f"который обработает бот, получит {prize}. Правки не учитываются."
        )


def guess(db, chat, prompt, uid, mid, text):
    with db:
        now = time.time()
        row = db.execute(
            """SELECT id,kind FROM games WHERE chat=? AND prompt=? AND winner IS NULL AND deadline>? AND chat IN (SELECT id FROM chats WHERE active)""",
            (chat, prompt, now),
        ).fetchone()
        if not row or row[1] not in ("word", "rebus", "number"):
            return 0
        if row[1] == "number":
            if not re.fullmatch("[1-9][0-9]?|100", text.strip()):
                return 0
            if not db.execute(
                """INSERT OR IGNORE INTO attempts SELECT ?,?,?,? WHERE (SELECT count(*) FROM attempts WHERE game=? AND uid=?)<5""",
                (row[0], uid, int(text), mid, row[0], uid),
            ).rowcount:
                return 0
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
            "SELECT code FROM games WHERE winner=? AND prize_s IS NULL AND code IS NOT NULL ORDER BY id DESC LIMIT 10",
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
