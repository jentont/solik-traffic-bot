import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import club
import menu
import rentals
from network import Network


def flat(rows):
    return [button for row in rows for button in row]


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.net = Network(":memory:")
        self.db = self.net.db
        self.addCleanup(self.db.close)
        club.register(self.db, 23)
        with self.db:
            self.db.executemany(
                "INSERT INTO sol_pool(slug,sale) VALUES(?,?)",
                [
                    ("IceCream-123", 30000),
                    ("IceCream-9", 0),
                    ("Cat-8", 170000),
                    ("Hidden-111", -1),
                    ("Sold-4", 100),
                    ("Booked-78", 9000),
                ],
            )
            self.db.execute(
                "INSERT INTO sol_jobs(item, state) VALUES(5,'sold'),(6,'pending')"
            )

    def test_menu(self):
        for mode in ("1", "0"):
            with patch.dict(os.environ, SOLIK_PREMIUM=mode):
                for page in ("home", "services"):
                    _, markup = menu.menu(page, self.net, 23, "solik_demo", 1, "Ваня")
                    rows = markup.inline_keyboard
                    if page=="home":
                        self.assertEqual([len(r) for r in rows],[1,2,2,2])
                        self.assertEqual(rows[-1][0].callback_data,"club:share")
                        self.assertEqual(rows[0][0].callback_data,"club:free")
                        self.assertEqual([b.style for r in rows for b in r if b.style],["success"])
                        self.assertEqual(bool(rows[0][0].icon_custom_emoji_id),mode=="1")
                    else:
                        self.assertEqual(rows[0][0].callback_data,"club:free")
        _, rows = rentals.rental()
        self.assertEqual(
            [b.callback_data for b in rows[0]], ["club:market", "club:names"]
        )

    def test_catalog(self):
        text, rows = club.catalog(self.db, 23)
        labels = [b.text for b in flat(rows)]
        self.assertIn("Цена за 24 часа", text)
        self.assertEqual(labels.count("Ice Cream · 2/2"), 1)
        self.assertNotIn("Hidden", labels)
        self.assertNotIn("Sold", labels)
        _, rows = club.gifts(self.db, 23, "group", "1")
        self.assertCountEqual(
            [row[0].text for row in rows[:-2]], ["Ice Cream #123 · 3 000 S", "Ice Cream #9 · 3 000 S"]
        )
        self.assertEqual(labels[-2:], ["Поиск по названию", "Заработать S"])
        self.assertTrue(all(b.callback_data.startswith(("club:models:", "club:list:", "club:find:list","club:earn")) for b in flat(club.catalog(self.db,23)[1])))
        self.assertFalse(any("buy:" in (b.callback_data or "") for b in flat(club.lot(self.db,23,1)[1])))
        for i in [4, 5, 6]:
            with self.assertRaises(ValueError):
                club.lot(self.db, 23, i)
        with self.assertRaises(ValueError):
            club.lot(self.db, 23, 2, "sale")

    async def test_reply_only_to_matching_search(self):
        user = NS(id=23)
        source = NS(edit_reply_markup=AsyncMock(), answer=AsyncMock(return_value=NS(message_id=7)))
        call = NS(
            data="club:find:list", from_user=user, answer=AsyncMock(), message=source
        )
        await club.click(call, self.net, AsyncMock(), "demo_bot", 1)
        msg = NS(
            from_user=user, reply_to_message=NS(message_id=9), text="Ice Cream #123"
        )
        self.assertFalse(club.search_reply(msg))
        msg.reply_to_message.message_id = 7
        self.assertTrue(club.search_reply(msg))
        with patch.object(club, "show_card", new_callable=AsyncMock) as show:
            await club.search(msg, self.net)
            self.assertEqual(
                show.await_args.args[3].inline_keyboard[0][0].text, "Ice Cream #123 · 3 000 S"
            )
        self.assertFalse(club.search_reply(msg))

    async def test_market_unconfigured(self):
        with patch.dict(os.environ, MARKETAPP_TOKEN=""):
            text, rows = await rentals.market("names", [])
            self.assertIn("не подключён", text)
            self.assertTrue(all(not b.url for b in flat(rows)))

    def test_market_duration_and_price(self):
        data = dict(
            nft_address="A" * 48,
            nft_name="demo",
            price_per_day="12000000",
            min_duration=86401,
            max_duration=86400 * 30 + 10,
        )
        items = list(
            rentals.offers(
                "names",
                [
                    data,
                    {},
                    dict(data, nft_address="bad"),
                    dict(data, is_sellable_during_rent=True),
                ],
            )
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].name, "@demo")
        self.assertEqual(items[0].terms, "0.012 · 2–30 дн.")
        batch = rentals.Batch("names", items=items)
        for days, term, shown in [
            (1, "", False),
            (7, "demo", True),
            (30, "other", False),
        ]:
            _, rows = rentals.listing("names", batch, days, query=term)
            self.assertEqual(rows[0][0].callback_data=="club:offline", shown)
            if shown:
                self.assertFalse(any(b.url for b in flat(rows)))

    def test_callbacks_and_paging(self):
        for kind in rentals.CATEGORIES:
            term = "x" * 32
            items = [rentals.Offer(term, "A" * 48, 10**9, 1, 100) for _ in range(100)]
            batch = rentals.Batch(
                kind, previous="abc12345", following="ffeeddcc", items=items
            )
            _, rows = rentals.listing(kind, batch, 30, 16, "aabbccdd", term)
            self.assertTrue(
                any("ffeeddcc" in (b.callback_data or "") for b in flat(rows))
            )
            for b in flat(rows):
                if b.callback_data:
                    self.assertLessEqual(len(b.callback_data.encode()), 64)
