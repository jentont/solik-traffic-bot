import audience
import club
import finance
import games, operations
import secrets
import sqlite3
import time


class Network:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        games.setup(self.db)
        operations.setup(self.db)
        # Keep historical expenses and exclude old automatic slots after upgrades.
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS planned(slot INTEGER PRIMARY KEY,state TEXT);
        CREATE INDEX IF NOT EXISTS by_start ON slots(start);
        CREATE TABLE IF NOT EXISTS scout_credits(
            id INTEGER PRIMARY KEY, lead INTEGER UNIQUE NOT NULL, chat INTEGER UNIQUE NOT NULL,
            uid INTEGER, month TEXT, rate INTEGER, amount INTEGER CHECK(amount>=0),
            payment INTEGER, created INTEGER DEFAULT(unixepoch()));
        """)
        club.setup(self.db)
        games.setup_points(self.db)
        audience.setup(self.db)
        import captcha
        captcha.setup(self.db)
        import referrals
        referrals.setup(self.db)
        import sponsors, support
        sponsors.setup(self.db)
        support.setup(self.db)
        from admin.data import setup
        setup(self.db)
        finance.setup(self.db)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS chats(id INTEGER PRIMARY KEY, name TEXT, active INTEGER);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, target INTEGER, body TEXT, until INTEGER);
        CREATE TABLE IF NOT EXISTS posts(token TEXT PRIMARY KEY, event INTEGER, source INTEGER,
          sent INTEGER DEFAULT 0, day INTEGER, UNIQUE(source,day), UNIQUE(event,source));
        CREATE TABLE IF NOT EXISTS joins(chat INTEGER,visitor INTEGER,event INTEGER,joined INTEGER,present INTEGER,PRIMARY KEY(chat,visitor));
        CREATE TABLE IF NOT EXISTS visits(event INTEGER, visitor INTEGER, token TEXT, started INTEGER DEFAULT (unixepoch()),
          PRIMARY KEY(event,visitor));
        """)

    def connect(self, chat, name):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO chats VALUES(?,?,1)", (chat, name))

    def pause(self, chat):
        with self.db:
            self.db.execute("DELETE FROM slots WHERE chat=?", (chat,))
            self.db.execute(
                "UPDATE games SET deadline=0 WHERE chat=? AND winner IS NULL", (chat,)
            )
            self.db.execute("UPDATE chats SET active=0 WHERE id=?", (chat,))
            self.db.execute("UPDATE events SET until=0 WHERE target=?", (chat,))
            self.db.execute("UPDATE posts SET sent=-1 WHERE source=?", (chat,))

    def create(self, target, hours, body):
        with self.db:
            if not self.db.execute(
                "SELECT 1 FROM chats WHERE id=? AND active AND name IS NOT NULL",
                (target,),
            ).fetchone():
                raise ValueError("Подключите публичный целевой чат.")
            return self.db.execute(
                "INSERT INTO events(target,body,until) VALUES(?,?,?)",
                (target, body, time.time() + hours * 3600),
            ).lastrowid

    def event(self, eid):
        row = self.db.execute(
            """SELECT events.*, chats.name FROM events
            JOIN chats ON target=chats.id WHERE events.id=? AND active AND until>?""",
            (eid, time.time()),
        ).fetchone()
        if not row:
            raise ValueError("Кампания завершена или не найдена.")
        return row

    def reserve(self, eid, chat):
        event = self.event(eid)
        if (
            chat == event["target"]
            or not self.db.execute(
                "SELECT 1 FROM chats WHERE id=? AND active", (chat,)
            ).fetchone()
        ):
            raise ValueError("Нужен другой подключённый чат.")
        token = secrets.token_urlsafe(12)
        with self.db:
            if not self.db.execute(
                "INSERT OR IGNORE INTO posts(token,event,source,day) VALUES(?,?,?,?)",
                (token, eid, chat, int((time.time() + 10800) // 86400)),
            ).rowcount:
                raise ValueError(
                    "Анонс уже создан или исчерпан лимит на сегодня (МСК)."
                )
        return token

    def sent(self, token):
        with self.db:
            self.db.execute(
                "UPDATE posts SET sent=1 WHERE token=? AND sent=0", (token,)
            )

    def visit(self, token, user):
        row = self.db.execute(
            "SELECT event FROM posts WHERE token=? AND sent=1", (token,)
        ).fetchone()
        if not row:
            raise ValueError("Ссылка недоступна.")
        event = self.event(row[0])
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO visits(event,visitor,token) VALUES(?,?,?)",
                (row[0], user, token),
            )
        return event

    def report(self, eid):
        return self.db.execute(
            """SELECT source,sent,count(visitor) AS total FROM posts
            LEFT JOIN visits USING(token) WHERE posts.event=? GROUP BY source""",
            (eid,),
        ).fetchall()

    def member(self, chat, uid, present, stamp):
        with self.db:
            if present:
                self.db.execute(
                    """INSERT OR IGNORE INTO joins(chat,visitor,event,joined,present)
                    SELECT target,visitor,e.id,?,1 FROM visits v JOIN events e ON e.id=v.event
                    JOIN posts p ON p.token=v.token WHERE target=? AND visitor=? AND until>=?
                    AND started<=? AND sent=1 ORDER BY started DESC LIMIT 1""",
                    (stamp, chat, uid, stamp, stamp),
                )
            self.db.execute(
                "UPDATE joins SET present=? WHERE chat=? AND visitor=?",
                (present, chat, uid),
            )

    def stats(self, chat):
        return tuple(
            self.db.execute(
                "SELECT count(*),coalesce(sum(present),0) FROM joins WHERE chat=?",
                (chat,),
            ).fetchone()
        )
