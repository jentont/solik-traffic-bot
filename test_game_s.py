import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import club, contests, games, menu, rewards
from network import Network


class GamesS(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.net = Network(":memory:")
        self.db = self.net.db
        self.addCleanup(self.db.close)
        self.net.connect(-1, "active_chat")

    def test_all_games(self):
        db = self.db
        for index, kind in enumerate(contests.NAMES, 1):
            with self.subTest(kind=kind):
                word = (
                    "бюро"
                    if kind in ("word", "rebus")
                    else "5"
                    if kind == "number"
                    else ""
                )
                gid = games.points_game(db, -1, word, "-", "подсказка", kind)
                self.assertIn("500 S", games.reserve_game(db, -1, gid))
                with db:
                    nonce = db.execute(
                        "UPDATE games SET prompt=?,reveal=NULL WHERE id=? RETURNING nonce",
                        (index, gid),
                    ).fetchone()[0]
                if kind in ("word", "rebus", "number"):
                    self.assertTrue(games.guess(db, -1, index, 3, 200, word))
                    self.assertFalse(games.guess(db, -1, index, 3, 201, word))
                elif kind == "top":
                    contests.note(db, -1, 3, int(time.time() // 60) - 1)
                else:
                    contests.click(db, gid, -1, index, 3, nonce)
                    self.assertFalse(contests.click(db, gid, -1, index, 3, nonce)[1])
                contests.end(db, gid, 1, time.time() + 300)
                self.assertIsNone(contests.end(db, gid, 1, time.time() + 300))
                self.assertEqual(club.balance(db, 3), index * 500)
        self.assertEqual(rewards.reserved(db), 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM rewards").fetchone()[0], 0)
        self.assertIn("+500 S", menu.menu("prizes", self.net, 3, "demo_bot")[0])
        with db:
            db.execute("INSERT INTO sol_pool(slug,sale) VALUES('MoodPack-42',0)")
        db.execute("INSERT INTO quotes_s VALUES(1,\'Standard\',5000000000,unixepoch())")
        db.commit()
        club.book(db, 3, 1, "rent", 2000)
        self.assertEqual(club.balance(db, 3), 1500)

    async def test_prize_change(self):
        db = self.db
        first = games.points_game(db, -1, "бюро", "-", "тест")
        cmd = NS(command="gameprize", args="700")
        msg = NS(from_user=NS(id=4), answer=AsyncMock())
        await rewards.manage(msg, cmd, None, self.net, 1)
        self.assertEqual(games.default_prize(db), 500)
        await rewards.manage(msg, cmd, None, self.net, 4)
        self.assertEqual(games.default_prize(db), 700)
        self.assertEqual(games.prize_text(db, first), "500 S")
        for value in ("gift:12", "CODE", "0", "-1", "1.5", "1000001"):
            with self.assertRaises(ValueError):
                games.amount(db, value)
        with self.assertRaises(ValueError):
            games.amount(db, "701", owner=False)
        self.assertEqual(games.amount(db, "-", owner=False), 700)

    async def test_conversion(self):
        db = self.db
        live = games.prepare(db, -1, "бюро", "old", "тест")
        games.reserve_game(db, -1, live)
        with db:
            db.execute("UPDATE games SET prompt=7 WHERE id=?", (live,))
        queued = games.prepare(db, -1, "бюро", None, "тест")
        with db:
            db.execute(
                "INSERT INTO rewards(game,gift,price) VALUES(?, 'test',15)", (queued,)
            )
        games.setup_points(db)
        games.setup_points(db)
        games.guess(db, -1, 7, 3, 100, "бюро")
        self.assertEqual(games.prizes(db, 3), ["OLD"])
        self.assertEqual(club.balance(db, 3), 0)
        self.assertIn("500 S", games.reserve_game(db, -1, queued))
        with db:
            db.execute("UPDATE games SET prompt=8 WHERE id=?", (queued,))
        games.guess(db, -1, 8, 3, 101, "бюро")
        self.assertEqual(club.balance(db, 3), 500)
        bot = AsyncMock()
        await rewards.deliver(bot, db, queued)
        self.assertFalse(bot.mock_calls)
