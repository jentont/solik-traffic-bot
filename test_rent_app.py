import sqlite3, os, unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import rent_app as app, rent_delivery as delivery, leased, market_vault, connections


class RentalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        self.net = SimpleNamespace(db=db)
        self.db = db
        self.addCleanup(db.close)
        app.setup(db)
        leased.setup(db)
        market_vault.setup(db)
        db.executescript(
            "CREATE TABLE buyers(uid TEXT PRIMARY KEY,balance INTEGER);INSERT INTO buyers VALUES('test',1000000000);"
        )
        self.enterContext(
            patch.dict(
                os.environ,
                RENT_MAX_TON="2",
                RENT_DAILY_TON="3",
                RENT_FEE_TON="0.05",
                RENT_FEES_BPS="300",
                SOLIK_VAULT_KEY="a" * 40,
            )
        )
        self.addr = "A" * 48
        db.execute(
            "INSERT INTO rental_orders VALUES('ref',123,'test',?,'Mood Pack #1',1,100,100,100000000,unixepoch()+90,'quote',NULL,unixepoch())",
            (self.addr,),
        )
        db.commit()
        self.bot = AsyncMock()

    def row(self):
        return app.read(self.db, "ref")

    async def step(self):
        await delivery.process(self.net, self.bot, 1, self.row())

    async def test_host_port(self):
        import aiohttp
        with patch.dict(os.environ, {"PORT":"0","RENT_ORIGIN":"https://example.org"}, clear=True), patch.object(delivery,"run",new_callable=AsyncMock):
            self.assertEqual(app.listen_address(), ("0.0.0.0",0))
            runner = await app.start(self.net, AsyncMock(), 1)
            try:
                host, port = runner.addresses[0]
                self.assertEqual(host,"0.0.0.0")
                async with aiohttp.ClientSession() as session:
                    for path in ("/free/","/rent/"):
                        async with session.get(f"http://127.0.0.1:{port}{path}") as response:
                            self.assertEqual(response.status,200)
                            self.assertIn("html",response.content_type)
            finally:
                await runner.cleanup()
            os.environ.update(RENT_PORT="8091", RENT_BIND="127.0.0.1")
            self.assertEqual(app.listen_address(), ("127.0.0.1",8091))

    def test_price(self):
        self.assertEqual(app.price(950000000, False, 80), 114)
        self.assertEqual(app.price(950000000, True), 1134020619)
        with self.assertRaises(ValueError):
            app.validate_days(app.offer(self.row()), 1, False)
        app.validate_days(app.offer(self.row()), 1, True)
        with self.assertRaises(ValueError):
            delivery.budget(self.db, 2000000001)

    async def test_send_keys(self):
        secret = "test_" + "x" * 30
        with patch.object(connections, "probe", return_value=True):
            with self.assertRaises(ValueError):
                await connections.save_key(self.db, 2, 1, "main", secret)
            await connections.save_key(self.db, 1, 1, "main", secret)
            self.assertNotIn(
                secret.encode(),
                self.db.execute("SELECT value FROM send_keys").fetchone()[0],
            )
            self.assertEqual(connections.send_token(self.db, "main"), secret)

    async def test_no_double_send(self):
        app.take(self.db, "ref", 123, "test")
        wallet = AsyncMock()
        wallet.raw_transfer.side_effect = TimeoutError()
        records = [("MoodPack-1", self.addr, app.now() + 86400, True)]
        with (
            patch.object(market_vault, "token", return_value="test"),
            patch.object(leased, "require_account"),
            patch.object(leased, "snapshot", side_effect=[[], records]),
            patch.object(
                app, "transaction", return_value=(100, dict(validUntil=app.now() + 90))
            ),
            patch.object(delivery, "prepare", return_value=(wallet, [])),
            patch.object(leased, "display") as display,
        ):
            with self.assertRaises(TimeoutError):
                await self.step()
            self.assertEqual(self.row()["state"], "sign")
            self.db.execute(
                "INSERT INTO sol_leases VALUES(1,?,unixepoch()+90000,1,unixepoch())",
                (self.addr,),
            )
            self.assertFalse(leased.eligible(leased.lease(self.db, 1)))
            await self.step()
            self.assertEqual(self.row()["state"], "active")
            display.assert_awaited_once()
            wallet.raw_transfer.assert_awaited_once()

    async def test_refund(self):
        app.take(self.db, "ref", 123, "test")
        with self.assertRaises(ValueError):
            app.take(self.db, "ref", 123, "test")
        with patch.object(leased, "require_account", side_effect=ValueError()):
            await self.step()
        r = self.row()
        self.assertEqual(r["state"], "refund")
        await self.step()
        await delivery.refund(self.db, r, self.bot)
        self.assertEqual(
            self.db.execute("SELECT balance FROM buyers").fetchone()[0], 1000000000
        )
        self.assertEqual(self.row()["state"], "refunded")

    async def test_storefront_tag(self):
        from aiohttp.test_utils import TestClient, TestServer
        from storefront.server import create

        with patch.dict(os.environ, ANTILOPAY_TAG="project-public"):
            site = create(self.db, None, "https://shop.example")
            site.cleanup_ctx.clear()
            async with TestClient(TestServer(site)) as client:
                html = await (await client.get("/")).text()
                self.assertIn(
                    '<meta name="apay-tag" content="project-public"/>',
                    html.split("</head>")[0],
                )
                self.assertIn('id="contacts"', html)

    async def test_stars(self):
        with self.db:
            self.db.execute(
                "UPDATE rental_orders SET buyer=NULL,days=5,amount=42 WHERE ref='ref'"
            )
        app.take(self.db, "ref", 123, None)
        q = SimpleNamespace(
            currency="XTR",
            invoice_payload="rent_ref",
            from_user=SimpleNamespace(id=123),
            total_amount=42,
            answer=AsyncMock(),
            telegram_payment_charge_id="charge",
        )
        with patch.dict(os.environ, RENT_LIVE="1"):
            await app.verify(q, self.net)
            self.assertFalse(q.answer.await_args.kwargs["ok"])
            with patch.object(app.availability, "FREE_ONLY", False):
                await app.verify(q, self.net)
        self.assertEqual(self.row()["state"], "checkout")
        msg = SimpleNamespace(
            successful_payment=q, from_user=q.from_user, answer=AsyncMock()
        )
        await app.paid(msg, self.net)
        await app.paid(msg, self.net)
        msg.answer.assert_awaited_once()
        with patch.object(leased, "require_account", side_effect=ValueError()):
            await self.step()
        await self.step()
        self.bot.refund_star_payment.assert_awaited_once_with(
            user_id=123, telegram_payment_charge_id="charge"
        )
        self.assertEqual(self.row()["state"], "refunded")
