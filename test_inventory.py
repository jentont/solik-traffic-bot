import os
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock
import club
import leased
import market_vault
from network import Network


class SolikTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(
            os.environ,
            SOLIK_VAULT_KEY="a" * 42,
            MARKETAPP_TOKEN="",
            SOLIK_SHOP_DB="",
            SOLIK_DEMO="0",
        )
        env.start()
        self.addCleanup(env.stop)
        self.db = Network(":memory:").db
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO quotes_s VALUES(1,\'Standard\',5000000000,unixepoch())")
        club.register(self.db, 23)
        with self.db:
            self.db.execute(
                "INSERT INTO sol_points(ref,uid,delta) VALUES('bonus',23,9000)"
            )
        self.items = [
            (name, chr(i + 65) * 48, int(time.time()) + 30 * 86400, True)
            for i, name in enumerate(
                ("MoodPack-1", "MoodPack-2", "MoodPack-3", "@demo_bot")
            )
        ]

    def stock(self):
        leased.apply_snapshot(self.db, self.items)
        self.assertFalse(club.inventory(self.db))
        leased.enable(self.db, [1, 2, 3, 4])

    def test_inventory(self):
        self.stock()
        self.assertIn(
            "Mood Pack · 3/3",
            [x.text for row in club.catalog(self.db, 23)[1] for x in row],
        )
        for kind, n in [("rent", 2000), ("buy", 3000)]:
            with self.assertRaises(ValueError):
                club.book(self.db, 23, 4, kind, n)
        job = club.book(self.db, 23, 4, "rent", 3000)
        self.assertEqual(club.balance(self.db, 23), 6000)
        with self.assertRaises(ValueError):
            club.book(self.db, 23, 4, "rent", 3000)
        club.finish(self.db, job, "cancel")
        self.assertEqual(club.balance(self.db, 23), 9000)
        with self.assertRaises(ValueError):
            club.finish(self.db, job, "cancel")
        leased.apply_snapshot(
            self.db, [("MoodPack-1", "A" * 48, int(time.time()) + 86400, True)]
        )
        self.assertFalse(club.inventory(self.db))
        with self.assertRaises(ValueError):
            club.book(self.db, 23, 1, "rent", 2000, return_owner=77)

    async def test_return_and_refusal(self):
        self.stock()
        bot = AsyncMock()
        with (
            patch("leased.sync", AsyncMock()),
            patch("leased.require_account", AsyncMock()),
            patch("leased.display", AsyncMock()) as display,
        ):
            display.side_effect = leased.Refusal()
            await club.reserve_lease(self.db, bot, 77, 23, 1, "rent", 2000)
            self.assertEqual(club.balance(self.db, 23), 9000)
            display.side_effect = None
            await club.reserve_lease(self.db, bot, 77, 23, 1, "rent", 2000)
            self.assertEqual(club.balance(self.db, 23), 7000)
            end = self.db.execute(
                "SELECT until FROM sol_jobs WHERE state='active'"
            ).fetchone()[0]
            self.assertAlmostEqual(end, time.time() + 86400, delta=2)
            with self.db:
                self.db.execute(
                    "UPDATE sol_jobs SET state='verify' WHERE state='active'"
                )
            display.side_effect = ValueError()
            await club.return_one(bot, self.db)
            with self.assertRaises(ValueError):
                club.lot(self.db, 23, 1)
            with self.db:
                self.db.execute("UPDATE sol_returns SET retry=0")
            display.side_effect = None
            await club.return_one(bot, self.db)
            display.assert_awaited_with(self.db, "A" * 48, 77, "MoodPack-1")
            self.assertIn("Mood Pack", club.lot(self.db, 23, 1)[0])

    async def test_market_key(self):
        key = "example-only-for-testing"
        with patch("leased.snapshot", AsyncMock(return_value=self.items)) as snap:
            with self.assertRaises(ValueError):
                await market_vault.store(self.db, 23, 77, key)
            snap.assert_not_awaited()
            await market_vault.store(self.db, 77, 77, key)
            self.assertNotIn(
                key.encode(),
                self.db.execute("SELECT value FROM sol_secret").fetchone()[0],
            )
            snap.side_effect = ValueError()
            with self.assertRaises(ValueError):
                await market_vault.store(self.db, 77, 77, key + "x")
            self.assertEqual(market_vault.token(self.db), key)
            with (
                patch.dict(os.environ, SOLIK_VAULT_KEY="b" * 42),
                self.assertRaises(ValueError),
            ):
                market_vault.token(self.db)
        with self.assertRaises(ValueError):
            leased.verified({"status": "confirmed", "telegram": {"id": 99}}, 23)

    async def test_prompt(self):
        msg = NS(
            chat=NS(id=77, type="private"),
            from_user=NS(id=77),
            reply_to_message=NS(message_id=7, text=market_vault.PROMPT),
            text="example-only-for-testing",
            forward_origin=None,
            delete=AsyncMock(return_value=True),
            answer=AsyncMock(),
        )
        with self.db:
            self.db.execute("INSERT INTO sol_prompt VALUES(77,7,unixepoch()+60)")
        other = AsyncMock()
        data = {"net": NS(db=self.db), "manager": 77}
        with patch("leased.snapshot", AsyncMock(return_value=[])) as snap:
            await market_vault.protect_input(other, msg, data)
            await market_vault.protect_input(other, msg, data)
            snap.assert_awaited_once()
        other.assert_not_awaited()
        self.assertEqual(msg.delete.await_count, 2)
        self.assertNotIn(msg.text, str(msg.answer.await_args_list))
