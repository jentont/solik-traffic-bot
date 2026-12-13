from unittest import TestCase
from unittest.mock import patch
import checkout as c
from network import Network


class Checkout(TestCase):
    def setUp(self):
        env = patch.dict("os.environ", SOLIK_DEMO="0")
        env.start()
        self.addCleanup(env.stop)
        self.db = Network(":memory:").db
        self.addCleanup(self.db.close)

    def click(self, action):
        return c.choose(
            self.db,
            1,
            "buyer_demo",
            "st:" + c.current(self.db, 1)["token"] + ":" + action,
        )

    def test_change_recipient(self):
        c.choose(self.db, 1, "buyer_demo", "st:me")
        self.click("50")
        old = c.current(self.db, 1)["token"]
        c.choose(self.db, 1, "buyer_demo", "st:other")
        c.screen(self.db, 1, "amount", c.recipient("@Test_friend"))
        self.click("250")
        self.assertRaises(
            ValueError, c.choose, self.db, 1, "buyer_demo", "st:" + old + ":submit"
        )
        text, note = self.click("submit")
        self.assertIn("@buyer_demo", note)
        self.assertIn("@test_friend", text)
        self.assertEqual(
            tuple(self.db.execute("SELECT uid,recipient FROM requests").fetchone()),
            (1, "@test_friend"),
        )

    def test_duplicate(self):
        for _ in range(2):
            c.choose(self.db, 1, "buyer_demo", "st:me")
            self.click("500")
            self.click("submit")
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM requests").fetchone()[0], 1
        )

    def test_reject(self):
        for v in ("@name x", "garbage", "@a", "@тест"):
            self.assertRaises(ValueError, c.recipient, v)
        for v in ("49", "100001", "9.0", "-51"):
            self.assertRaises(ValueError, c.quantity, v)
        self.assertRaises(ValueError, c.choose, self.db, 1, None, "st:me")

    def test_simulation(self):
        page = "sim:0123456789abcdef:ton"
        self.assertRaises(ValueError, c.deposit, self.db, 1, page)
        with patch.dict("os.environ", SOLIK_DEMO="1"):
            c.choose(self.db, 1, "buyer_demo", "st:me")
            self.click("250")
            self.assertRaises(ValueError, self.click, "simulate")
            self.assertRaises(ValueError, self.click, "submit")
            for _ in range(2):
                c.deposit(self.db, 1, page)
            self.assertEqual(c.balance(self.db, 1), 500)
            self.assertEqual(c.balance(self.db, 2), 0)
            _, rows = c.wallet(self.db, 1, lambda title, action: action)
            c.choose(self.db, 1, "buyer_demo", rows[1][0])
            draft = c.current(self.db, 1)
            text, _ = self.click("simulate")
            self.assertIn("@buyer_demo", text)
            self.assertRaises(ValueError, c.spend, self.db, 1, draft)
            self.assertEqual(c.balance(self.db, 1), 250)
            self.assertEqual(
                self.db.execute("SELECT count(*) FROM requests").fetchone()[0], 0
            )
