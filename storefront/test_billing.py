from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from .ledger import open_db, credit, price, quote, reserve, fulfill, nano, now
from .providers import Provider, check_tx


class Billing(IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = open_db(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO buyers VALUES('a',0)")
        self.db.execute(
            "INSERT INTO deposits VALUES('x','a','send',?,?, '42',NULL,NULL)",
            (nano(2), now()),
        )
        self.p = Provider.__new__(Provider)

    async def test_credit(self):
        inv = dict(status="paid", asset="TON", amount="2", payload="x", invoice_id=42)
        for updates in [
            {"status": "active"},
            {"amount": "3"},
            {"asset": "USDT"},
            {"payload": "z"},
            {},
            {},
        ]:
            self.p.crypto = AsyncMock(return_value={"items": [{**inv, **updates}]})
            await self.p.check_invoices(self.db)
            self.assertEqual(self.balance(), 0 if updates else nano(2))

    def balance(self):
        return self.db.execute("SELECT balance FROM buyers").fetchone()[0]

    def order(self):
        credit(self.db, "x", nano(2), "proof")
        self.assertEqual(price(nano("1.01"), 1500), nano("1.17"))
        ref = quote(self.db, "a", "alice", "Alice", 100, nano("1.01"), 1500)
        self.assertRaises(ValueError, reserve, self.db, "b", ref)
        o = reserve(self.db, "a", ref)
        self.assertRaises(ValueError, reserve, self.db, "a", ref)
        return o

    async def test_once(self):
        o = self.order()
        provider = AsyncMock()
        provider.send.return_value = "tx"
        for _ in range(2):
            await fulfill(self.db, provider, o)
        provider.send.assert_awaited_once()
        self.assertEqual(self.balance(), nano("0.83"))

    async def test_unknown(self):
        o = self.order()
        provider = AsyncMock()
        provider.send.side_effect = TimeoutError()
        await fulfill(self.db, provider, o)
        self.assertEqual(
            self.db.execute("SELECT state FROM orders").fetchone()[0], "review"
        )
        self.assertEqual(self.balance(), nano("0.83"))

    async def test_refund(self):
        o = self.order()
        provider = AsyncMock()
        provider.prepare.side_effect = TimeoutError()
        await fulfill(self.db, provider, o)
        self.assertEqual(self.balance(), nano(2))
        provider.send.assert_not_awaited()

    def test_transfer(self):
        t = dict(
            finality="finalized",
            emulated=False,
            description={"aborted": False},
            account="x",
            hash="h",
            in_msg=dict(
                source="u",
                destination="x",
                bounced=False,
                value="45",
                message_content={
                    "decoded": {"type": "text_comment", "comment": "solik-id"}
                },
            ),
        )
        self.assertEqual(check_tx(t, "x"), ("solik-id", 45, "ton:h"))
        self.assertIsNone(check_tx(t, "y"))
        self.assertIsNone(check_tx({**t, "emulated": True}, "x"))
        self.assertIsNone(check_tx({**t, "finality": "pending"}, "x"))

    async def test_destination_and_price(self):
        import base64
        from pytoniq_core import Cell
        from unittest.mock import Mock

        p = self.p
        p.address = "0:" + "1" * 64
        p.reserve = nano("0.5")
        p.fee = nano("0.05")
        p.allowed = {"0:" + "2" * 64}
        p.client = AsyncMock()
        p.client.get_account_balance.return_value = nano("3")
        p.wallet = Mock()
        o = self.order()
        msg = {
            "address": "0:" + "2" * 64,
            "amount": "960000000",
            "payload": base64.b64encode(Cell.empty().to_boc()).decode(),
        }
        for updates in (
            {"address": "0:" + "3" * 64},
            {"amount": "960000001"},
            {"stateInit": "malformed"},
            {},
        ):
            p.market = AsyncMock(
                side_effect=[
                    {"name": "Alice"},
                    {
                        "transaction": {
                            "validUntil": now() + 60,
                            "messages": [{**msg, **updates}],
                        }
                    },
                ]
            )
            if updates:
                with self.assertRaises(ValueError):
                    await p.prepare(o)
            else:
                self.assertEqual(len(await p.prepare(o)), 1)
        p.wallet.create_wallet_internal_message.assert_called_once()
        p.wallet.raw_transfer.assert_not_called()
