from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch, AsyncMock
from network import Network
import games, contests as c, contest_bot, scouts, headquarters as hq, time
from operations import staff


class Games(IsolatedAsyncioTestCase):
    def setUp(self):
        net = Network(":memory:")
        self.db = net.db
        self.addCleanup(self.db.close)
        net.connect(-1, "active_chat")

    def start(self, k, w="", hint="x"):
        gid = games.prepare(self.db, -1, w, "code", hint, k)
        games.reserve_game(self.db, -1, gid)
        self.db.execute("UPDATE games SET prompt=23")
        self.nonce = self.db.execute("SELECT nonce FROM games").fetchone()[0]
        self.gid = gid
        return gid

    def press(self, u):
        return c.click(self.db, self.gid, -1, 23, u, self.nonce)[1]

    def test_quick(self):
        self.start("quick")
        self.assertFalse(games.guess(self.db, -1, 23, 4, 8, ""))
        self.assertTrue(self.press(2))
        self.assertFalse(self.press(3))
        self.assertEqual(games.prizes(self.db, 2), ["CODE"])

    async def test_cat(self):
        gid = self.start("cat")
        self.assertFalse(self.press(2))
        self.db.execute("UPDATE games SET reveal=1")
        bot = AsyncMock()
        await contest_bot.tick(bot, self.db, 1)
        bot.edit_message_reply_markup.assert_awaited_once()
        self.assertFalse(c.click(self.db, gid, -1, 22, 2, self.nonce)[1])
        self.assertTrue(self.press(2))

    def test_dice(self):
        gid = self.start("dice")
        with patch("contests.secrets.randbelow", return_value=3):
            self.press(2)
            self.press(2)
            self.press(4)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM attempts").fetchone()[0], 2
        )
        self.assertIsNone(c.end(self.db, gid, 1, time.time()))
        c.end(self.db, gid, 1, time.time() + 200)
        self.assertEqual(games.prizes(self.db, 2), ["CODE"])
        self.assertIsNone(c.end(self.db, gid, 1, time.time() + 200))

    def test_top(self):
        gid = self.start("top")
        minute = int(time.time() // 60)
        for delta in [1, 1, 1, 10081]:
            c.note(self.db, -1, 2, minute - delta)
        for delta in [2, 3]:
            c.note(self.db, -1, 3, minute - delta)
        c.end(self.db, gid, 1, time.time() + 5)
        self.assertEqual(games.prizes(self.db, 3), ["CODE"])

    def test_number(self):
        self.start("number", "23")
        for i in [1, 1, 2, 3, 4, 5, 23]:
            self.assertFalse(games.guess(self.db, -1, 23, 2, 42, str(i)))
        self.assertTrue(games.guess(self.db, -1, 23, 3, 45, "23"))

    def test_rebus(self):
        self.start("rebus", "ёж", "🦔")
        self.assertTrue(games.guess(self.db, -1, 23, 3, 45, "ЕЖ"))

    def test_scout(self):
        scouts.assign(self.db, 1, 1, "23", True)
        self.assertFalse(staff(self.db, 23, 1))
        self.assertFalse(hq.allowed(self.db, 23, 1, "leads"))
        ref = scouts.submit(self.db, 23, "@testchat @owner")
        self.assertRaises(
            ValueError, scouts.submit, self.db, 23, "https://t.me/TestChat @owner"
        )
        self.assertRaises(ValueError, scouts.submit, self.db, 23, "@active_chat @owner")
        self.assertRaises(ValueError, scouts.review, self.db, 1, 23, ref, True)
        scouts.review(self.db, 1, 1, ref, True)
        self.assertRaises(ValueError, scouts.review, self.db, 1, 1, ref, False)
        scouts.assign(self.db, 1, 1, "23", False)
        self.assertRaises(ValueError, scouts.submit, self.db, 23, "@otherchat @owner")
