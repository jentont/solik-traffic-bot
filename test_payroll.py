import unittest
from network import Network
import forms
import menu
import payroll as p
import scouts


class Payroll(unittest.TestCase):
    def setUp(self):
        self.net = Network(":memory:")
        self.db = self.net.db
        self.addCleanup(self.db.close)
        scouts.assign(self.db, 1, 1, "7", True)
        forms.submit(self.net, 1, 1, "rates", "100 5 150 10 200")

    def credit(self, i, price):
        lead = scouts.submit(self.db, 7, f"@club{i} @admin")
        self.net.connect(-i, f"Club{i}")
        scouts.review(self.db, 1, 1, lead, True, price)
        return lead

    def test_tiers_and_month(self):
        for i in range(1, 11):
            self.credit(i, 100 if i < 5 else 150 if i < 10 else 200)
        self.assertEqual(p.totals(self.db, 7)[:2], (1350, 1350))
        self.assertEqual(p.quote(self.db, 8)[1], 1)
        with self.db:
            self.db.execute("UPDATE scout_credits SET month='2000-01'")
        self.credit(11, 100)
        self.assertEqual(p.totals(self.db, 7)[0], 1450)

    def test_rate_change_and_replay(self):
        first = self.credit(1, 100)
        self.assertRaises(ValueError, scouts.review, self.db, 1, 1, first, True, 100)
        p.configure(self.db, 1, 1, "50 3 80 7 110")
        lead = scouts.submit(self.db, 7, "@other @admin")
        self.net.connect(-2, "other")
        self.assertRaises(ValueError, scouts.review, self.db, 1, 1, lead, True, 100)
        scouts.review(self.db, 1, 1, lead, True, 50)
        self.assertEqual(p.totals(self.db, 7)[0], 150)

    def test_duplicate_and_disconnected(self):
        self.credit(1, 100)
        other = scouts.submit(self.db, 7, "@newname @admin")
        self.assertRaises(ValueError, scouts.review, self.db, 1, 1, other, True, 100)
        self.net.connect(-1, "newname")
        self.assertRaises(ValueError, scouts.review, self.db, 1, 1, other, True, 100)
        scouts.review(self.db, 1, 1, other, False)
        self.assertEqual(p.totals(self.db, 7)[0], 100)

    def test_payout(self):
        self.credit(1, 100)
        self.credit(2, 100)
        self.assertRaises(ValueError, p.settle, self.db, 1, 1, 7, 1, 100)
        self.assertRaises(ValueError, p.settle, self.db, 1, 7, 7, 2, 200)
        p.settle(self.db, 1, 1, 7, 2, 200)
        self.assertRaises(ValueError, p.settle, self.db, 1, 1, 7, 2, 200)
        self.credit(3, 100)
        scouts.assign(self.db, 1, 1, "7", False)
        self.assertEqual(p.totals(self.db, 7), (300, 100, 3))
        self.assertIn("100 ₽", scouts.desk(self.db, 7, lambda *a: None)[0])
        self.assertIn("200 ₽", menu.menu("receipts:7", self.net, 1, "test", 1)[0])
        p.settle(self.db, 1, 1, 7, 3, 100)
        self.assertEqual(p.totals(self.db, 7), (300, 0, 3))

    def test_access(self):
        with self.db:
            self.db.execute("INSERT INTO staff VALUES(7)")
        for page in p.PAGES:
            self.assertIn("Нет доступа", menu.menu(page, self.net, 7, "test", 1)[0])
        self.assertRaises(
            ValueError, forms.submit, self.net, 7, 1, "rates", "1 2 3 4 5"
        )
        for args in ["0 2 3 4 5", "100 3 20 4 30", "1 3 2 3 4", "5", "-1 2 3 4 5"]:
            self.assertRaises(ValueError, p.configure, self.db, 1, 1, args)

    def test_owner_buttons(self):
        self.credit(1, 100)
        for page, callback in [
            ("payroll", "menu:earnings:7"),
            ("earnings:7", "menu:settle:7"),
            ("settle:7", "menu:paid:7:1:100"),
            ("rates", "form:rates"),
        ]:
            text, kb = menu.menu(page, self.net, 1, "test", 1)
            self.assertIn(
                callback, [k.callback_data for row in kb.inline_keyboard for k in row]
            )
            self.assertLess(len(text), 1024)
