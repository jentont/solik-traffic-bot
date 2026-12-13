from unittest import TestCase
import checkout as c
from network import Network


class Checkout(TestCase):
    def setUp(self):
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
