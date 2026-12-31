import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace as Obj
import games, rewards, rotation, partners
from menu import menu
from network import Network


class Prizes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.n = Network(":memory:")
        self.db = self.n.db
        self.addCleanup(self.db.close)
        self.n.connect(-1, "demo")
        env = patch.dict("os.environ", TRAFFIC_GIFT_CAP="15")
        env.start()
        self.addCleanup(env.stop)
        self.bot = AsyncMock()
        self.bot.get_available_gifts.return_value = Obj(
            gifts=[Obj(id="123", star_count=15)]
        )
        self.bot.get_my_star_balance.return_value = Obj(amount=15)
        self.bot.send_gift.return_value = True

    def win(self):
        gid = rewards.create(self.db, -1, "Бюро", "Учреждение", "123", 15, 15)
        self.assertIn("подарок Telegram", games.reserve_game(self.db, -1, gid))
        self.db.execute("UPDATE games SET prompt=5")
        self.assertTrue(games.guess(self.db, -1, 5, 8, 10, "бюро"))
        self.assertFalse(games.guess(self.db, -1, 5, 9, 11, "бюро"))
        self.assertEqual(games.prizes(self.db, 8), [])
        return gid

    async def test_award_once(self):
        gid = self.win()
        await asyncio.gather(
            *(rewards.deliver(self.bot, self.db, gid) for _ in range(3))
        )
        self.bot.send_gift.assert_awaited_once()
        self.assertEqual(self.bot.send_gift.await_args.kwargs["user_id"], 8)
        self.assertIn("Отправлен", menu("prizes", self.n, 8, "test", 1)[0])
        self.assertNotIn("Отправлен", menu("prizes", self.n, 9, "test", 1)[0])
        self.assertIn("Отправлен", menu("budget", self.n, 1, "test", 1)[0])
        self.assertNotIn("Отправлен", menu("budget", self.n, 2, "test", 1)[0])
        self.assertRaises(
            ValueError, rewards.create, self.db, -1, "Бюро", "x", "123", 15, 99
        )

    async def test_uncertain(self):
        gid = self.win()
        self.bot.send_gift.side_effect = TimeoutError()
        for i in range(2):
            await rewards.deliver(self.bot, self.db, gid)
        self.bot.send_gift.assert_awaited_once()
        self.assertIn("сверка", menu("budget", self.n, 1, "test", 1)[0])

    async def test_cost(self):
        self.assertRaises(
            ValueError, rewards.create, self.db, -1, "Бюро", "x", "123", 15, 14
        )
        gid = self.win()
        self.bot.get_available_gifts.return_value.gifts[0].star_count = 20
        await rewards.deliver(self.bot, self.db, gid)
        self.bot.send_gift.assert_not_awaited()
        self.assertIn("Приостановлен", menu("budget", self.n, 1, "test", 1)[0])

    def test_file(self):
        for i in range(1, 301):
            self.n.connect(-i, f"example{i}")
            partners.grant(self.db, 1, 1, 40, -i)
        rotation.commit(self.db, 1, 1, rotation.digest(rotation.plan(self.db)))
        data = rewards.template(self.db).decode("utf-8-sig").splitlines()
        self.assertEqual(len(data), 301)
        lines = [data[0]] + [
            r.replace(";;;", f";бюро;{i+1};подсказка") for i, r in enumerate(data[1:])
        ]
        pack = lambda rows: "\n".join(rows).encode()
        self.assertRaises(ValueError, rewards.batch, self.db, pack(lines + [lines[-1].replace(";300;", ";0;")]))
        self.assertEqual(self.db.execute("SELECT count(*) FROM games").fetchone()[0], 0)
        self.assertEqual(rewards.batch(self.db, pack(lines)), 300)
        self.assertEqual(len(rewards.template(self.db).splitlines()), 1)
