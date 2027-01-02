import time, sqlite3, unittest, asyncio
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
import club, leased, stock, fragment_link


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        club.setup(db)
        db.execute("INSERT INTO quotes_s VALUES(1,\'Standard\',5000000000,unixepoch())")
        self.addr = "A" * 48
        self.slug = "SnowMittens-29746"
        self.now = int(time.time())
        for uid in (11, 22):
            club.register(db, uid)
            with db:
                db.execute(
                    "INSERT INTO sol_points(ref,uid,delta) VALUES(?,?,4000)",
                    (str(uid), uid),
                )
        self.offer = dict(
            nft_name="Snow Mittens #29746",
            nft_address=self.addr,
            price_per_day="10000000",
            min_duration=86400,
            max_duration=180 * 86400,
            is_sellable_during_rent=False,
            discount_per_day=2,
        )

    async def test_fragment_daily_handover(self):
        from urllib.parse import urlencode
        import json

        db = self.db
        leased.apply_snapshot(db, [(self.slug, self.addr, self.now + 30 * 86400, True)])
        leased.enable(db, [1])
        offer = (self.slug, 2000, 86400, self.addr)
        bot = AsyncMock()
        bot.id = 42
        msg = SimpleNamespace(
            bot=bot, from_user=SimpleNamespace(id=11),
            reply_to_message=SimpleNamespace(message_id=7), answer=AsyncMock(),
        )

        def link(char):
            request = {"manifestUrl": "https://fragment.com/tonconnect-manifest.json",
                       "items": [{"name": "ton_addr"}]}
            return "tc://?" + urlencode({"v": "2", "id": char * 64, "r": json.dumps(request)})

        with patch("leased.sync", AsyncMock()), patch("leased.api", AsyncMock(return_value={"status":"ok"})) as api:
            fragment_link.remember(db, 11, 1, offer, bot.id, 7)
            msg.text = link("a")
            await fragment_link.submit(db, msg, 77)
            self.assertEqual(api.await_args.args[0], self.addr + "/tonconnect/")
            job, state, until = db.execute("SELECT id,state,until FROM sol_jobs").fetchone()
            self.assertEqual(state, "active")
            self.assertTrue(until)
            bot.get_user_gifts.assert_not_awaited()
            self.assertAlmostEqual(db.execute("SELECT until FROM sol_jobs").fetchone()[0],
                                   time.time() + 86400, delta=2)
            club.setup(db)
            with db:
                db.execute("UPDATE sol_jobs SET until=unixepoch()")
            await club.expire_jobs(bot, db, 77)
            await club.expire_jobs(bot, db, 77)
            self.assertIsNone(club.inventory(db)[0][3])
            api.assert_awaited_once()
            msg.from_user.id = 22
            fragment_link.remember(db, 22, 1, offer, bot.id, 7)
            with self.assertRaises(ValueError):
                await fragment_link.submit(db, msg, 77)
            self.assertEqual(club.balance(db, 22), 4000)
            fragment_link.remember(db, 22, 1, offer, bot.id, 7)
            msg.text = link("b")
            await fragment_link.submit(db, msg, 77)
            second = db.execute("SELECT id FROM sol_jobs WHERE uid=22").fetchone()[0]
            with self.assertRaises(ValueError):
                await fragment_link.verify(db, bot, 11, second)
            self.assertNotEqual(second, job)
            self.assertEqual(db.execute("SELECT uid FROM sol_jobs WHERE state='active'").fetchall(), [(22,)])
            bot.get_user_gifts.assert_not_awaited()

    async def test_launch_contention(self):
        db = self.db
        leased.apply_snapshot(db, [(self.slug, self.addr, self.now + 30 * 86400, True)])
        leased.enable(db, [1])
        users = range(1000, 2200)
        with db:
            db.executemany("INSERT INTO sol_points(ref,uid,delta) VALUES(?,?,4000)",
                           [(str(uid),uid) for uid in users])
        ready = asyncio.Event()

        async def submit(uid):
            token, cost = club.confirmation(db, uid, 1, "web")
            await ready.wait()
            item, slug, cost, seconds, origin, addr = club.consume(db, uid, token)
            with self.assertRaises(ValueError):
                club.consume(db, uid, token)
            try:
                return club.book(db, uid, item, "rent", cost, offer=(slug,cost,seconds,addr),
                                 pairing=str(uid).encode())
            except ValueError as exc:
                self.assertIn("занят", str(exc))
                return None

        tasks = [asyncio.create_task(submit(uid)) for uid in users]
        await asyncio.sleep(0)
        ready.set()
        jobs = [job for job in await asyncio.gather(*tasks) if job]
        self.assertEqual(len(jobs), 1)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM sol_pairings").fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT SUM(delta) FROM sol_points WHERE ref LIKE 'hold:%'").fetchone()[0], -2000)
        started = db.execute("SELECT started FROM sol_connection_started").fetchone()[0]
        club.finish(db, jobs[0], "issued")
        self.assertEqual(db.execute("SELECT until FROM sol_jobs").fetchone()[0], started + 86400)
        with self.assertRaises(ValueError):
            club.finish(db, jobs[0], "issued")

    async def test_daily_rotation(self):
        db = self.db
        leased.apply_snapshot(
            db, [(self.slug, self.addr, self.now + 108 * 86400, True)]
        )
        bot = AsyncMock()
        with (
            patch("leased.sync", AsyncMock()),
            patch("leased.require_account", AsyncMock()),
            patch("leased.display", AsyncMock()) as display,
        ):
            await stock.panel(db, 77, "stock:open")
            with db:
                db.execute("UPDATE sol_people SET watch=1 WHERE uid=22")

            async def rent(uid):
                return await club.reserve_lease(db, bot, 77, uid, 1, "rent", 2000)

            results = await asyncio.gather(rent(11), rent(22), return_exceptions=True)
            self.assertIsInstance(results[1], ValueError)
            self.assertEqual(club.balance(db, 22), 4000)
            display.assert_awaited_once_with(db, self.addr, 11, self.slug)
            self.assertAlmostEqual(
                db.execute("SELECT until FROM sol_jobs").fetchone()[0],
                time.time() + 86400,
                delta=2,
            )
            with db:
                db.execute("UPDATE sol_jobs SET until=unixepoch()-1")
            await club.expire_jobs(bot, db, 77)
            display.assert_awaited_once_with(db, self.addr, 11, self.slug)
            self.assertEqual(db.execute("SELECT state FROM sol_jobs").fetchone()[0], "ended")
            self.assertTrue(
                db.execute("SELECT 1 FROM sol_alerts WHERE uid=22").fetchone()
            )
            self.assertIn("завершена", bot.send_message.await_args.args[1])
            await rent(22)
            display.assert_awaited_with(db, self.addr, 22, self.slug)
            self.assertFalse(db.execute("SELECT 1 FROM sol_alerts").fetchone())
            self.assertEqual(club.balance(db, 22), 2000)

    async def test_cap(self):
        for changes in (
            dict(price_per_day="10000001"),
            dict(discount_per_day=1),
            dict(is_sellable_during_rent=True),
            dict(max_duration=20 * 86400),
        ):
            self.assertIsNone(stock.candidate(self.offer | changes))
        self.assertEqual(stock.candidate(self.offer), (self.slug, self.addr, 10000000))
        msg = dict(amount="250000000", address=self.addr, payload="test")

        async def api(path, *args, **kw):
            if path == "gifts/":
                return dict(items=[self.offer])
            self.assertEqual(args[0]["duration"], 30 * 86400)
            return dict(transaction=dict(messages=[msg], validUntil=self.now + 180))

        with patch("leased.api", api):
            self.assertFalse((await stock.scan(self.db, 254999999))[0])
            self.assertEqual(len((await stock.scan(self.db, 255000000))[0]), 1)
            msg["amount"] = "250000001"
            self.assertFalse((await stock.scan(self.db, 300000000))[0])

    async def test_publication_requires_matching_confirmation(self):
        db = self.db
        batch = "abcdef123456"
        db.execute(
            "INSERT INTO sol_stock VALUES(?,?,?,?,?,?,?,?)",
            (
                batch + "0",
                77,
                self.slug,
                self.addr,
                10000000,
                self.now,
                "ready",
                stock.account(db),
            ),
        )
        with self.assertRaises(ValueError):
            stock.selection(db, 22, batch)
        rows = stock.selection(db, 77, batch)
        stock.activate(db, 77, rows)
        with self.assertRaises(ValueError):
            stock.activate(db, 77, rows)
        with (
            patch("leased.sync", AsyncMock()),
            patch("leased.require_account", AsyncMock()),
        ):
            self.assertFalse(await stock.publish(db, 77))
            leased.apply_snapshot(
                db, [(self.slug, self.addr, self.now + stock.TERM, True)]
            )
            with db:
                db.execute(
                    "INSERT INTO sol_paid_nft VALUES(?,?)",
                    (self.addr, self.now + stock.TERM),
                )
            self.assertFalse(await stock.publish(db, 77))
            with db:
                db.execute("DELETE FROM sol_paid_nft")
            self.assertEqual(await stock.publish(db, 77), [self.slug])
            self.assertFalse(await stock.publish(db, 77))
            self.assertEqual(len(club.inventory(db)), 1)

    async def test_fragment(self):
        guide, website = fragment_link.actions()
        self.assertIn("telegra.ph/Kak-privyazat", guide[0].url)
        self.assertEqual(website[0].url, "https://fragment.com/")
        db = self.db
        leased.apply_snapshot(
            db, [("@solik_test", self.addr, self.now + stock.TERM, True)]
        )
        with self.assertRaises(ValueError):
            leased.enable(db, [1])
        # A request created before username rentals were paused can still be resolved.
        with db:
            job = db.execute("INSERT INTO sol_jobs(uid,item,kind,cost,state) VALUES(11,1,'rent',3000,'pending')").lastrowid
        bot = AsyncMock()
        bot.get_chat.return_value = SimpleNamespace(
            username="other", active_usernames=[]
        )
        with self.assertRaises(ValueError):
            await fragment_link.verify(db, bot, 11, job)
        bot.get_chat.return_value.active_usernames = ["solik_test"]
        with patch("leased.sync", AsyncMock()):
            await fragment_link.verify(db, bot, 11, job)
            with self.assertRaises(ValueError):
                await fragment_link.verify(db, bot, 11, job)

    async def test_wallet_and_replay(self):
        from pytoniq_core import Address

        db = self.db
        wallet = "0:" + "11" * 32
        batch = "abcdef123456"
        db.execute("CREATE TABLE connections(id,slot,address)")
        db.execute("INSERT INTO connections VALUES(1,1,?)", (Address(wallet).to_str(),))
        db.execute(
            "INSERT INTO sol_stock VALUES(?,?,?,?,?,?,?,?)",
            (
                batch + "0",
                77,
                self.slug,
                self.addr,
                10000000,
                self.now,
                "ready",
                stock.account(db),
            ),
        )
        msg = dict(amount="250000000", address=self.addr, payload="test")
        with patch("stock.quote", AsyncMock(return_value=(msg, self.now + 180))) as get:
            with self.assertRaises(ValueError):
                await stock.transaction(db, 77, batch, "0:" + "22" * 32)
            get.assert_not_awaited()
            tx = await stock.transaction(db, 77, batch, wallet)
            self.assertEqual(tx["messages"], [msg])
            with self.assertRaises(ValueError):
                await stock.transaction(db, 77, batch, wallet)

    async def test_specific_emoji(self):
        import gift_art

        db = self.db
        leased.apply_snapshot(db, [(self.slug, self.addr, self.now + stock.TERM, True)])
        leased.enable(db, [1])
        bot = AsyncMock()
        bot.me.return_value.username = "demo_bot"
        bot.upload_sticker_file.return_value = SimpleNamespace(
            file_id="uploaded", file_unique_id="unique"
        )
        icon = SimpleNamespace(file_unique_id="unique", custom_emoji_id="999")
        bot.get_sticker_set.side_effect = [
            SimpleNamespace(stickers=[]),
            SimpleNamespace(stickers=[icon]),
        ]
        with patch("gift_art.thumbnail", AsyncMock(return_value=b"data")) as image:
            await gift_art.process(bot, db, 77)
            await gift_art.process(bot, db, 77)
            image.assert_awaited_once_with(self.slug)
            bot.add_sticker_to_set.assert_awaited_once()
        self.assertEqual(club.catalog(db, 11)[1][0][0].icon_custom_emoji_id, "999")

    async def test_publish_button_and_empty_command(self):
        msg = SimpleNamespace(from_user=SimpleNamespace(id=77), answer=AsyncMock())
        cmd = SimpleNamespace(command="nftopen", args=None)
        await club.commands(msg, cmd, SimpleNamespace(db=self.db), 77, "demo", None)
        buttons = msg.answer.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(buttons[0][0].callback_data, "menu:stock:open")
        msg.from_user.id = 22
        await club.commands(msg, cmd, SimpleNamespace(db=self.db), 77, "demo", None)
        msg.answer.assert_awaited_once()
