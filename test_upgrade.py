import unittest
from types import SimpleNamespace as NS
from network import Network
import admin, captcha, club


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.net = Network(":memory:")
        self.db = self.net.db
        self.addCleanup(self.db.close)

    def test_permissions(self):
        m = NS(from_user=NS(id=3), chat=NS(id=3, type="private"))
        self.assertTrue(admin.owner_only(m, 3))
        self.assertFalse(admin.owner_only(m, 4))
        m.chat.type = "group"
        self.assertFalse(admin.owner_only(m, 3))
        admin.data.stats(self.net, 3)
        admin.data.margin(self.db)

    def test_rental_revenue(self):
        import rent_app

        rent_app.setup(self.db)
        with self.db:
            self.db.execute(
                "INSERT INTO rental_orders(ref,uid,state,amount) VALUES('a',2,'active',123),('b',2,'refunded',321)"
            )
            self.db.execute("INSERT INTO rent_spend VALUES('a',unixepoch(),999)")
        report = admin.data.stats(self.net, 1)
        self.assertIn("7 дн. · 123 ⭐", report)
        self.assertNotIn("999 ⭐", report)

    def test_gate(self):
        d = self.db
        self.assertTrue(captcha.allowed(d, 1, 1))
        self.assertFalse(captcha.allowed(d, 2, 1))
        _, code = captcha.challenge(d, 2, link="rent")
        self.assertEqual(len(code), 5)
        self.assertGreater(len(captcha.picture(code)), 5000)
        self.assertEqual(captcha.challenge(d, 2, code.lower()), ("ok", "rent"))
        self.assertTrue(captcha.allowed(d, 2, 1))
        captcha.challenge(d, 3)
        for _ in range(3):
            captcha.challenge(d, 3, "wrong!")
        self.assertEqual(captcha.challenge(d, 3, refresh=True)[0], "pause")

    def test_remove_default_override(self):
        import pricing

        pricing.set_price(self.db, "c:PlushPepe 0")
        pricing.setup(self.db)
        self.assertEqual(pricing.evaluate(pricing.config(self.db), "PlushPepe-1"), 3000)

    def test_daily_editions(self):
        import pricing
        import free_app

        rates = {
            "SwissWatch-21652": 10000, "MightyArm-1994": 15000,
            "MightyArm-656": 15000, "VintageCigar-12164": 15000,
            "DurovsCap-4281": 20000, "WitchHat-64844": 7500,
            "IceCream-230172": 7500, "VictoryMedal-89347": 7500,
            "StellarRocket-1": 3000, "IceCream-230173": 2000,
        }
        with self.db:
            for i, slug in enumerate(rates, 1):
                self.db.execute("INSERT INTO sol_pool VALUES(?,?,0)", (i,slug))
                self.db.execute("INSERT INTO quotes_s VALUES(?,'A',1,unixepoch())", (i,))
        pricing.set_price(self.db, "m:SwissWatch:A 9999")
        catalog = free_app.catalog(self.db, 1)["items"]
        self.assertEqual({x["slug"]:x["cost"] for x in catalog}, rates)
        for x in catalog:
            self.assertEqual(pricing.rate(self.db,x["id"]), rates[x["slug"]])
        pricing.set_price(self.db,"n:SwissWatch-21652 0")
        pricing.setup(self.db)
        self.assertEqual(pricing.rate(self.db,1),9999)

    def test_rates(self):
        import pricing as p, free_app

        d = self.db
        cfg = p.config(d)
        self.assertEqual(p.evaluate(cfg, "Cat-1"), 3000)
        self.assertEqual(p.evaluate(cfg, "Cat-1", "A", 10**10 - 1), 2000)
        self.assertEqual(p.evaluate(cfg, "Cat-1", "A", 10**10), 3000)
        self.assertEqual(p.evaluate(cfg, "PlushPepe-1"), 50000)
        p.set_price(d, "m:Plush Pepe:Rare 55000")
        self.assertEqual(p.evaluate(p.config(d), "PlushPepe-1", "Rare"), 55000)
        with d:
            d.execute("INSERT INTO sol_pool VALUES(1,'Cat-1',0)")
            d.execute("INSERT INTO sol_points(ref,uid,delta) VALUES('seed',1,4000)")
        self.assertEqual(free_app.catalog(d, 1)["items"][0]["cost"], 3000)
        job = club.book(d, 1, 1, "rent", 3000)
        p.set_price(d, "missing 4000")
        club.finish(d, job, "cancel")
        self.assertEqual(club.balance(d, 1), 4000)


class Distribution(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Network(":memory:").db
        self.addCleanup(self.db.close)

    def test_buttons(self):
        import mailing

        button = mailing.parse_button(
            NS(text="Open https://example.com success", entities=[])
        )
        with self.assertRaises(ValueError):
            mailing.parse_button(NS(text="Bad javascript:secret", entities=[]))
        kb = mailing.markup([[button]])
        self.assertEqual(kb.inline_keyboard[0][0].style, "success")
        self.assertEqual(kb.inline_keyboard[-1][0].callback_data, "aud:off")
        self.assertEqual(mailing.move([[button]], 0, 0, "delete"), [])

    def test_auto(self):
        import mailing, time

        db = self.db
        now = int(time.time())
        self.assertLessEqual(mailing.next_time("12:00", now), now + 86400)
        with db:
            db.execute(
                "INSERT INTO broadcasts(id,owner,state,preview) VALUES(1,1,'draft',4)"
            )
        mailing.snapshot(db, 1, 1, "auto")
        self.assertTrue(mailing.schedule(db, 1, 1))
        self.assertFalse(mailing.schedule(db, 1, 1))
        mailing.tick(db, 1, now + 600000)
        mailing.tick(db, 1, now + 600001)
        self.assertEqual(
            db.execute(
                "SELECT COUNT(*) FROM broadcasts WHERE state='running'"
            ).fetchone()[0],
            1,
        )
        self.assertGreater(mailing.config(db, 1)[3], now + 600001)

    async def test_isolation(self):
        import audience, mailing, mirrors
        from unittest.mock import AsyncMock, patch

        db = self.db
        with db:
            db.execute("INSERT INTO managed_shops VALUES(7,1,'shop',1,0)")
            db.execute("INSERT INTO child_users VALUES(7,31,0,0)")
            db.execute("INSERT INTO child_users VALUES(8,32,0,0)")
            db.execute(
                "INSERT INTO broadcasts(id,owner,state,preview) VALUES(1,1,'draft',77)"
            )
        self.assertTrue(mailing.snapshot(db, 1, 1, "all"))
        with db:
            db.execute(
                "UPDATE mail_snapshot SET payload=?",
                (mailing.payload(NS(text="demo")),),
            )
            self.assertEqual(mailing.enqueue(db, 1, 1, [7]), 1)
        self.assertTrue(audience.confirm(db, 1, 1))
        bot = AsyncMock()
        child = AsyncMock()
        with patch.dict(mirrors.clients, {7: child}):
            await audience.deliver(bot, db, 1)
        bot.copy_message.assert_not_awaited()
        self.assertEqual(child.send_message.await_args.args, (31, "demo"))
