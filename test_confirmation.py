import sqlite3
import unittest
from unittest.mock import patch

import club


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        club.setup(self.db)
        with self.db:
            self.db.execute("INSERT INTO sol_pool VALUES(1,'IceCream-123',0)")
            self.db.execute("INSERT INTO sol_points(ref,uid,delta) VALUES('test',7,5000)")
        rate = patch("club.pricing.rate", return_value=2000)
        self.rate = rate.start()
        self.addCleanup(rate.stop)
        self.token, self.cost = club.confirmation(self.db, 7, 1, "results:ice:6")

    def test_cancel_without_hold(self):
        self.assertEqual(club.consume(self.db, 7, self.token, cancel=True)[4], "results:ice:6")
        self.assertEqual(club.balance(self.db, 7), 5000)
        self.assertFalse(self.db.execute("SELECT 1 FROM sol_jobs").fetchone())
        with self.assertRaises(ValueError):
            club.consume(self.db, 7, self.token)

    def test_owner_restart_and_replay(self):
        club.setup(self.db)
        with self.assertRaises(ValueError):
            club.consume(self.db, 8, self.token)
        self.assertEqual(club.consume(self.db, 7, self.token)[0], 1)
        with self.assertRaises(ValueError):
            club.consume(self.db, 7, self.token)

    def test_expired(self):
        self.db.execute("UPDATE sol_confirmations SET deadline=0")
        with self.assertRaises(ValueError):
            club.consume(self.db, 7, self.token)

    def test_changed_price(self):
        self.rate.return_value = 3000
        with self.assertRaises(ValueError):
            club.consume(self.db, 7, self.token)

    def test_replaced_after_confirmation(self):
        item, slug, cost, term, _, address = club.consume(self.db, 7, self.token)
        with self.db:
            self.db.execute("UPDATE sol_pool SET slug='IceCream-124'")
        with self.assertRaises(ValueError):
            club.book(self.db, 7, item, "rent", cost, offer=(slug,cost,term,address))
        self.assertEqual(club.balance(self.db, 7), 5000)

    def test_removed_item(self):
        with self.db:
            self.db.execute("DELETE FROM sol_pool")
        with self.assertRaises(ValueError):
            club.consume(self.db, 7, self.token)


class CardTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_preview_and_return(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        club.setup(db)
        with db:
            db.execute("INSERT INTO sol_pool VALUES(1,'IceCream-123',0)")
        call = AsyncMock()
        call.from_user.id = 7
        call.data = "club:lot:1:results:ice:0"
        call.message.photo = [SimpleNamespace(file_id="previous")]
        net = SimpleNamespace(db=db)
        with patch("club.pricing.rate", return_value=2000):
            await club.click(call, net, call.bot, "bot", 99)
            args = call.message.edit_media.await_args.kwargs
            self.assertTrue(args["media"].media.endswith("/icecream-123.medium.jpg"))
            self.assertIn("Ice Cream #123", args["media"].caption)
            self.assertIn("24 часа", args["media"].caption)
            labels = [button.text for row in args["reply_markup"].inline_keyboard for button in row]
            self.assertEqual(labels[0], "Подтвердить аренду")
            self.assertNotIn("Подключить Telegram", labels)
            self.assertNotIn("Через Fragment · Connect TON", labels)
            self.assertFalse(db.execute("SELECT 1 FROM sol_jobs").fetchone())
            call.data = args["reply_markup"].inline_keyboard[1][0].callback_data
            with patch("club.show_card", AsyncMock()) as card:
                await club.click(call, net, call.bot, "bot", 99)
                self.assertIn("Поиск · ice", card.await_args.args[2])
            self.assertFalse(db.execute("SELECT 1 FROM sol_jobs").fetchone())
