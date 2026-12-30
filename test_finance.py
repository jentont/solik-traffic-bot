import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path
import finance as f, payroll, scouts, menu
from network import Network
from storefront import ledger


class Report(unittest.TestCase):
    def setUp(self):
        self.n = Network(":memory:")
        self.db = self.n.db
        self.addCleanup(self.db.close)
        self.n.connect(-1, "club1")
        self.n.connect(-2, "club2")

    def test_split(self):
        f.record(self.db, 1, 1, "finincome", "100,01 реклама @club1,-2 пост", "a")
        self.assertIn("50,01 ₽", f.summary(self.db, "month", -1))
        self.assertIn("50 ₽", f.summary(self.db, "month", -2))
        self.assertRaises(
            ValueError, f.record, self.db, 1, 1, "finincome", "1 доход 0", "a"
        )
        f.record(self.db, 1, 1, "finexpense", "10 хостинг 0")
        self.assertIn("90,01 ₽", f.summary(self.db, "month"))
        f.void(self.db, 1, 1, 1)
        self.assertIn("−10 ₽", f.summary(self.db, "month"))
        self.assertRaises(ValueError, f.void, self.db, 1, 1, 1)

    def test_automatic(self):
        payroll.configure(self.db, 1, 1, "10 3 20 5 30")
        scouts.assign(self.db, 1, 1, "7", True)
        ref = scouts.submit(self.db, 7, "@other @admin")
        self.n.connect(-3, "other")
        scouts.review(self.db, 1, 1, ref, True, 10)
        payroll.settle(self.db, 1, 1, 7, 1, 10)
        self.assertIn("−10 ₽", f.summary(self.db, "month", -3))
        with self.db:
            self.db.execute("INSERT INTO games(id,chat) VALUES(1,-3)")
            self.db.execute("INSERT INTO rewards VALUES(1,'bear',15,'check')")
        self.assertNotIn("15 ⭐", f.summary(self.db, "all"))
        with self.db:
            self.db.execute("UPDATE rewards SET state='sent'")
        self.assertIn("Подарки · −12 ₽", f.summary(self.db, "month"))
        for unit in ["1.45", "2"]:
            f.record(self.db, 1, 1, "finprice", unit)
        f.setup(self.db)
        self.assertIn("−22 ₽", f.summary(self.db, "month", -3))

    def test_private(self):
        with self.db:
            self.db.execute("INSERT INTO staff VALUES(2)")
        for page in f.PAGES:
            self.assertEqual(menu.menu(page, self.n, 2, "bot", 1)[0], "Нет доступа")
        self.assertRaises(ValueError, f.record, self.db, 2, 1, "finincome", "1 доход 0")
        self.assertRaises(ValueError, f.void, self.db, 2, 1, 1)
        for raw in [
            "1 доход -1,@club1",
            "2 доход @bad",
            "-1 доход 0",
            "1.111 доход 0",
            "1 расход 0",
        ]:
            self.assertRaises(ValueError, f.record, self.db, 1, 1, "finincome", raw)

    def test_period(self):
        f.record(self.db, 1, 1, "finincome", "1500 реклама *")
        with self.db:
            self.db.execute(
                "UPDATE fin_entries SET created=?", (f.period("month")[1] - 1,)
            )
        self.assertNotIn("750 ₽", f.summary(self.db, "month", -1))
        self.assertIn("750 ₽", f.summary(self.db, "prev", -1))
        self.assertIn("1 500 ₽", f.summary(self.db, "all"))

    def test_shop(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "shop.sqlite"
            db = ledger.open_db(path)
            try:
                for status in ("submitted", "review", "refunded"):
                    ref = ledger.quote(db, "user", "test", "test", 100, 10**9, 1500)
                    with db:
                        db.execute(
                            "UPDATE orders SET state=? WHERE id=?", (status, ref)
                        )
                with patch.dict("os.environ", SOLIK_SHOP_DB=str(path)):
                    self.assertIn("0.15 TON", f.shop("month"))
            finally:
                db.close()
