import unittest
from network import Network


class Pilot(unittest.TestCase):
    def setUp(self):
        self.n = Network(":memory:")
        self.addCleanup(self.n.db.close)
        for i in range(3):
            self.n.connect(i, f"chat{i}")
        self.e = self.n.create(0, 1, "Анонс")
        self.a = self.n.reserve(self.e, 1)
        self.n.sent(self.a)

    def test_first_source(self):
        b = self.n.reserve(self.e, 2)
        self.n.sent(b)
        for token in (self.a, self.a, b):
            self.n.visit(token, 10)
        self.n.visit(b, 11)
        self.assertEqual(
            [tuple(r) for r in self.n.report(self.e)], [(1, 1, 1), (2, 1, 1)]
        )

    def test_duplicate_and_invalid(self):
        for cid in (0, 1, 99):
            self.assertRaises(ValueError, self.n.reserve, self.e, cid)
        self.assertRaises(ValueError, self.n.visit, self.n.reserve(self.e, 2), 10)
        self.assertRaises(ValueError, self.n.visit, "fake", 10)

    def test_pause(self):
        self.n.pause(1)
        self.n.connect(1, "chat1")
        self.assertRaises(ValueError, self.n.visit, self.a, 10)
        self.n.pause(0)
        self.assertRaises(ValueError, self.n.event, self.e)

    def test_expiry(self):
        self.assertRaises(ValueError, self.n.event, self.n.create(0, -1, "old"))

    def test_private_target(self):
        self.n.connect(5, None)
        self.assertRaises(ValueError, self.n.create, 5, 1, "private")

    def test_daily(self):
        self.assertRaises(ValueError, self.n.reserve, self.n.create(0, 1, "second"), 1)

    def test_game(self):
        import games

        db = self.n.db
        gid = games.prepare(db, 1, "Бюро", "demo", "Учреждение")
        self.assertRaises(ValueError, games.reserve_game, db, 2, gid)
        self.assertIn("Б ▪ Р ▪", games.reserve_game(db, 1, gid))
        db.execute("UPDATE games SET prompt=44")
        self.assertFalse(games.guess(db, 1, 43, 3, 45, "бюро"))
        self.assertFalse(games.guess(db, 1, 44, 3, 46, "борщ"))
        self.assertTrue(games.guess(db, 1, 44, 4, 47, "БЮРО"))
        self.assertFalse(games.guess(db, 1, 44, 3, 48, "бюро"))
        self.assertEqual(games.prizes(db, 4), ["DEMO"])
        self.assertEqual(games.prizes(db, 3), [])
        self.assertRaises(ValueError, games.prepare, db, 1, "Бюро", "DEMO", "тест")

    def test_retention(self):
        import time

        stamp = int(time.time())
        self.n.visit(self.a, 10)
        self.n.member(0, 11, True, stamp + 1)
        self.n.member(0, 10, True, stamp + 1)
        self.assertEqual(self.n.stats(0), (1, 1))
        self.n.member(0, 10, False, stamp + 2)
        self.assertEqual(self.n.stats(0), (1, 0))
        self.n.member(0, 10, True, stamp + 3)
        self.assertEqual(self.n.stats(0), (1, 1))

    def test_pilot(self):
        import games

        db = self.n.db
        for i, users in enumerate(((10, 10, 11), (10, 12, 13)), 1):
            gid = games.prepare(db, 1, "бюро", str(i), "тест")
            games.reserve_game(db, 1, gid)
            db.execute("UPDATE games SET prompt=? WHERE id=?", (i, gid))
            for uid in users:
                games.guess(db, 1, i, uid, 42, "мимо")
            games.guess(db, 1, i, users[-1], 43, "бюро")
            games.guess(db, 1, i, 99, 44, "бюро")
        self.assertEqual(games.participation(db, 1, 1, 2), (2, 3, 1))
        self.assertRaises(ValueError, games.participation, db, 2, 1, 2)

    def test_week(self):
        import operations, time

        db = self.n.db
        slot = operations.add_slot(db, 1, int(time.time() + 100), "Игра")
        self.assertFalse(operations.claim(db, slot, 42))
        db.execute("INSERT INTO alerts VALUES(42,0)")
        self.assertTrue(operations.claim(db, slot, 42))
        self.assertFalse(operations.claim(db, slot, 42))
        self.n.pause(1)
        self.assertFalse(operations.schedule(db))

    def test_roles(self):
        from menu import menu

        db = self.n.db
        db.execute("INSERT INTO staff VALUES(2)")

        def keys(uid, page):
            return [
                k.callback_data
                for row in menu(page, self.n, uid, "demo", 1)[1].inline_keyboard
                for k in row
            ]

        self.assertNotIn("menu:panel", keys(3, "home"))
        self.assertIn("menu:panel", keys(2, "home"))
        self.assertNotIn("menu:queue", keys(2, "panel"))
        self.assertIn("menu:queue", keys(1, "panel"))

    def test_greeting(self):
        from menu import menu

        text, kb = menu("home", self.n, 3, "demo", 1, "Иван <&>")
        self.assertIn("Иван &lt;&amp;&gt;", text)
        self.assertIn("<tg-emoji", text)
        self.assertTrue(
            all(k.icon_custom_emoji_id for row in kb.inline_keyboard for k in row)
        )

    def test_pack_build(self):
        import asyncio, icons
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.methods import GetStickerSet
        from unittest.mock import AsyncMock

        bot = AsyncMock()
        bot.get_sticker_set.side_effect = [
            TelegramBadRequest(
                method=GetStickerSet(name="x"), message="STICKERSET_INVALID"
            ),
            RuntimeError("stop"),
        ]
        with self.assertRaises(RuntimeError):
            asyncio.run(icons.publish(bot, 1, "demo_bot"))
        kwargs = bot.create_new_sticker_set.await_args.kwargs
        self.assertTrue(kwargs["needs_repainting"])
        self.assertEqual(len(kwargs["stickers"]), 22)
        for sticker in kwargs["stickers"]:
            self.assertTrue(sticker.sticker.path.is_file())

    def test_headquarters(self):
        import headquarters as h
        from forms import submit

        db = self.n.db
        submit(self.n, 1, 1, "newstaff", "25")
        self.assertFalse(h.allowed(db, 25, 1, "queue"))
        self.assertRaises(ValueError, submit, self.n, 25, 1, "newstaff", "26")
        submit(self.n, 25, 1, "newcampaign", "0 12 Игра")
        db.execute("INSERT INTO requests(uid,item,recipient) VALUES(5,'Тест','@demo')")
        self.assertRaises(ValueError, h.apply, db, 25, 1, "close", 1)
        self.assertEqual(h.apply(db, 1, 1, "close", 1), "queue")
        self.assertRaises(ValueError, h.apply, db, 1, 1, "close", 1)
        h.apply(db, 1, 1, "remove", 25)
        self.assertRaises(ValueError, h.apply, db, 25, 1, "stop", 1)
        self.assertRaises(ValueError, submit, self.n, 25, 1, "newcampaign", "0 6 Тест")

    def test_terms_public(self):
        from menu import menu

        for uid in (1, 5):
            for page in ("home", "stars"):
                kb = menu(page, self.n, uid, "demo", 1)[1]
                self.assertIn("menu:terms", [b.callback_data for row in kb.inline_keyboard for b in row])
            text, kb = menu("terms", self.n, uid, "demo", 1)
            for part in ("Fragment", "Telegram Premium", "/paysupport", "вернётся на баланс"):
                self.assertIn(part, text)
            self.assertLessEqual(len(text.encode("utf-16-le")), 1900)

    def test_panel_screens(self):
        import headquarters as h
        from menu import menu

        for page in h.PAGES:
            text, kb = menu(page, self.n, 1, "bot", 1)
            self.assertNotEqual(text, "Нет доступа")
            self.assertTrue(
                all(
                    len(k.callback_data.encode()) <= 64
                    for row in kb.inline_keyboard
                    for k in row
                )
            )
            self.assertEqual(menu(page, self.n, 5, "bot", 1)[0], "Нет доступа")

    def test_partners_access(self):
        import partners
        from menu import menu

        db = self.n.db
        partners.remember(db, 20, "Test_User")
        self.assertEqual(partners.resolve(db, "@test_user"), (20, 0))
        self.assertEqual(partners.resolve(db, "30"), (30, 0))
        self.assertRaises(ValueError, partners.grant, db, 3, 1, 20)
        partners.grant(db, 1, 1, 20, 1)
        self.assertIn("Личный кабинет", str(menu("home", self.n, 20, "demo", 1)))
        self.assertNotIn("chat2", menu("mytraffic", self.n, 20, "demo", 1)[0])
        partners.remember(db, 20, "changed")
        self.assertRaises(ValueError, partners.resolve, db, "@test_user")
        partners.revoke(db, 1, 1, 20)
        self.assertNotIn("Личный кабинет", str(menu("home", self.n, 20, "demo", 1)))
        self.assertIn("закрыт", menu("myslots", self.n, 20, "demo", 1)[0])

    def test_rotation_300(self):
        import rotation, partners, time, operations, games
        from collections import Counter

        db = self.n.db
        for i in range(1, 301):
            self.n.connect(-i, "group" + str(i))
            partners.grant(db, 1, 1, i + 1, -i)
            gid = db.execute(
                "INSERT INTO games(chat,deadline) VALUES(?,?)",
                (-i, int(time.time()) - 500),
            ).lastrowid
            db.executemany(
                "INSERT INTO players VALUES(?,?)", [(gid, j) for j in range(i)]
            )
        current = rotation.plan(db)
        start, rows, n = current
        self.assertEqual((len(rows), n), (360, 300))
        self.assertEqual(len({at for chat, at, t in rows}), 360)
        self.assertEqual(
            len({(chat, (at - start) // 86400) for chat, at, t in rows}), 360
        )
        counts = Counter(row[0] for row in rows)
        self.assertEqual(len(counts), 300)
        self.assertEqual((counts[-300], counts[-1]), (2, 1))
        self.assertRaises(
            ValueError, rotation.commit, db, 2, 1, rotation.digest(current)
        )
        rotation.commit(db, 1, 1, rotation.digest(current))
        self.assertRaises(
            ValueError, rotation.commit, db, 1, 1, rotation.digest(current)
        )
        self.assertFalse(operations.schedule(db))
        chat = rows[0][0]
        db.execute("UPDATE slots SET start=unixepoch() WHERE id=1")
        games.prepare(db, chat, "Бюро", "demo", "тест")
        self.assertFalse(rotation.due(db))
        db.execute("INSERT INTO autochat VALUES(?)", (chat,))
        self.assertEqual(len(rotation.due(db)), 1)
        self.n.pause(chat)
        self.assertFalse(rotation.due(db))
