import os
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock
from pathlib import Path
import club
import leased
import market_vault
import mirrors
from network import Network
from storefront import ledger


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

    async def test_creation(self):
        from aiogram.types import ManagedBotUpdated

        event = ManagedBotUpdated.model_validate(
            {
                "user": {"id": 77, "is_bot": False, "first_name": "Ivan"},
                "bot": {
                    "id": 12,
                    "is_bot": True,
                    "first_name": "Demo",
                    "username": "testBot",
                },
            }
        )
        bot = NS(id=55, send_message=AsyncMock())
        await mirrors.created(event, NS(db=self.db), bot)
        self.assertEqual(
            self.db.execute("SELECT owner FROM sol_mirrors WHERE bot=12").fetchone()[0],
            77,
        )
        bot.send_message.assert_awaited_once()
        key = lambda label, tab: mirrors.btn(label, tab)
        self.assertFalse(
            mirrors.panel(self.db, 23, "solik_demo", "mirrors", key, available=False)[1]
        )
        self.assertTrue(
            mirrors.panel(self.db, 23, "solik_demo", "mirrors", key)[1][0][
                0
            ].url.startswith("https://t.me/newbot/solik_demo/")
        )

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

    async def test_child(self):
        mirrors.register(self.db, 12, 77, "testBot")
        main = AsyncMock()
        states = {}

        async def open_page(action):
            return await mirrors.screen(
                self.db,
                12,
                NS(id=23, username="demo_user"),
                main,
                77,
                "mainBot",
                action,
                states,
            )

        for action in ("club:list", "club:earn", "club:rent:1:2000", "club:handles"):
            with self.assertRaises(ValueError):
                await open_page(action)
        self.assertEqual(len((await open_page("club:rental"))[1][0]), 2)
        await open_page("me")
        _, rows = await open_page("qty:100:@demo_user")
        send = rows[0][0].callback_data
        await open_page(send)
        with self.assertRaises(ValueError):
            await open_page(send)
        self.assertIn("100 ⭐", (await open_page("orders"))[0])
        main.send_message.assert_awaited_once()
        with self.assertRaises(ValueError):
            mirrors.change(self.db, 23, "rate:12:1:+5")
        mirrors.change(self.db, 77, "rate:12:1:+5")
        with self.assertRaises(ValueError):
            mirrors.request(self.db, 12, 23, "@demo_user", 200, 1)
        mirrors.register(self.db, 12, 90, "testBot")
        self.assertEqual(
            tuple(self.db.execute("SELECT owner,markup FROM sol_mirrors").fetchone()),
            (90, 0),
        )

    async def test_mirror_price(self):
        with (
            patch.dict(os.environ, MARKETAPP_TOKEN="example", NETWORK_TON="0.05"),
            patch.dict(
                mirrors._prices, {100: (time.monotonic() + 10, ledger.nano("1.95"))}
            ),
        ):
            self.assertEqual(
                await mirrors.estimate(self.db, 100, 5),
                (ledger.nano("2.10"), ledger.nano("2.21")),
            )

    def test_commission(self):
        with tempfile.TemporaryDirectory() as folder:
            os.environ["SOLIK_SHOP_DB"] = str(Path(folder) / "shop.sqlite")
            db = ledger.open_db(os.environ["SOLIK_SHOP_DB"])
            try:
                mirrors.register(self.db, 12, 77, "testBot")
                mirrors.change(self.db, 77, "rate:12:1:+5")

                def offer():
                    return ledger.quote(
                        db, "a", "testuser", "A", 100, ledger.nano(2), 1500, "12"
                    )

                ref = offer()
                self.assertEqual(
                    db.execute(
                        "SELECT charge FROM orders WHERE id=?", (ref,)
                    ).fetchone()[0],
                    ledger.nano("2.21"),
                )
                mirrors.change(self.db, 77, "rate:12:2:toggle")
                with self.assertRaisesRegex(ValueError, "Витрина"):
                    ledger.reserve(db, "a", ref)
                with self.assertRaises(ValueError):
                    offer()
                self.assertEqual(
                    tuple(
                        db.execute(
                            "SELECT owner,markup,margin FROM mirror_sales WHERE ref=?",
                            (ref,),
                        ).fetchone()
                    ),
                    (77, 5, ledger.nano("0.11")),
                )
            finally:
                db.close()
