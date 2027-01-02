import asyncio, os, tempfile, unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from pathlib import Path
import club
from network import Network
from storefront import ledger, bridge, rocket


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.n = Network(":memory:")
        self.d = self.n.db
        self.addCleanup(self.d.close)
        self.d.execute("INSERT INTO quotes_s VALUES(1,\'Standard\',5000000000,unixepoch())")
        for i in [1,2,3]:
            club.register(self.d, i)
        self.d.execute("INSERT INTO sol_points(ref,uid,delta) VALUES('game:test',1,2000)")
        with self.d:
            self.d.execute("INSERT INTO sol_pool VALUES(1,'Cat-1',30000)")
            self.d.execute("UPDATE sol_people SET watch=1 WHERE uid=3")

    def test_hold(self):
        d = self.d
        self.assertEqual(club.balance(d, 1), 2000)
        i = club.book(d, 1, 1, "rent", 2000)
        with d:
            d.execute("INSERT INTO sol_points(ref,uid,delta) VALUES('award',2,30000)")
        self.assertRaises(ValueError, club.book, d, 2, 1, "buy", 30000)
        club.finish(d, i, "cancel")
        self.assertRaises(ValueError, club.finish, d, i, "cancel")
        self.assertEqual(club.balance(d, 1), 2000)
        self.assertRaises(ValueError, club.book, d, 2, 1, "buy", 1)
        self.assertRaises(ValueError, club.book, d, 2, 1, "buy", 30000)
        club.finish(d, club.book(d, 2, 1, "rent", 2000), "issued")
        self.assertRaises(ValueError, club.book, d, 1, 1, "rent", 2000)

    async def test_daily_release(self):
        d = self.d
        b = AsyncMock()
        job = club.book(d, 1, 1, "rent", 2000)
        club.finish(d, job, "issued")
        with d:
            d.execute("UPDATE sol_jobs SET until=0")
        for _ in range(2):
            await club.expire_jobs(b, d, None)
        self.assertEqual(d.execute("SELECT state FROM sol_jobs").fetchone()[0], "ended")
        b.send_message.assert_awaited_once()
        self.assertEqual(b.send_message.call_args.args[0], 1)
        self.assertEqual([tuple(r) for r in d.execute("SELECT job,uid FROM sol_alerts")], [(job,3)])

    async def test_release(self):
        d = self.d
        b = AsyncMock()
        i = club.book(d, 1, 1, "rent", 2000)
        # Only legacy rentals without a saved term require manual release.
        with d:
            d.execute("DELETE FROM sol_rental_terms WHERE job=?", (i,))
        club.finish(d, i, "issued")
        self.assertRaises(ValueError, club.finish, d, i, "free")
        with d:
            d.execute("UPDATE sol_jobs SET until=0")
        for step in range(3):
            task = asyncio.create_task(club.worker(b, d))
            await asyncio.sleep(0.02)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if not step:
                b.send_message.assert_awaited_once()
                self.assertEqual(b.send_message.call_args.args[0],1)
                b.send_message.reset_mock()
                club.finish(d, i, "free")
        b.send_message.assert_awaited_once()
        self.assertEqual(b.send_message.call_args.args[0], 3)

    async def test_daily(self):
        b = AsyncMock()
        b.get_chat.return_value.bio = "Hi @SolikBot"
        b.get_user_gifts.return_value.gifts = [NS(type="unique")]
        self.assertEqual(await club.daily(self.d, 1, b, "solikbot"), 25)
        with self.assertRaises(ValueError):
            await club.daily(self.d, 1, b, "solikbot")

    async def test_premium(self):
        b = AsyncMock()
        with self.d:
            self.d.execute(
                "INSERT INTO sol_pay VALUES('premium_abc',1,3,1000,'checkout',NULL)"
            )
        m = NS(
            from_user=NS(id=1),
            successful_payment=NS(
                invoice_payload="premium_abc",
                currency="XTR",
                total_amount=1000,
                telegram_payment_charge_id="c",
            ),
            answer=AsyncMock(),
        )
        for _ in range(2):
            await club.paid(m, self.n, b, 9)
        b.gift_premium_subscription.assert_awaited_once()

    async def test_shop(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "test.sqlite"
            db = ledger.open_db(path)
            try:
                bridge.setup(db)
                with db:
                    db.execute("INSERT INTO buyers VALUES('a',0)")
                    db.execute(
                        "INSERT INTO deposits VALUES('x','a','rocket',1000000000,unixepoch(),'xr:42',NULL,NULL)"
                    )
                with patch.dict(
                    os.environ, SOLIK_SHOP_DB=str(path), XROCKET_TOKEN="test"
                ):
                    code = bridge.bot_link(1, "pair").splitlines()[-1]
                    bridge.link(db, "a", code)
                    self.assertRaises(ValueError, bridge.link, db, "b", code)
                    provider = AsyncMock()
                    provider.request.return_value = dict(
                        status="paid",
                        id=42,
                        priceAmount="2",
                        priceCurrency="TON",
                        clientInvoiceId="x",
                    )
                    await rocket.check(provider, db)
                    self.assertIn("0 TON", bridge.bot_link(1, "pair"))
                    provider.request.return_value["priceAmount"] = "1"
                    await rocket.check(provider, db)
                    await rocket.check(provider, db)
                    self.assertIn("1 TON", bridge.bot_link(1, "pair"))
            finally:
                db.close()
