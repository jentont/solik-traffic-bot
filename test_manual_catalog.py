import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import club
import leased
import pricing
from network import Network


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.net = Network(":memory:")
        self.db = self.net.db
        self.addCleanup(self.db.close)
        self.slug = "ResistanceDog-14214"

    def sync(self, seconds=100000):
        leased.apply_snapshot(self.db, [(self.slug, "address", int(time.time()) + seconds, True)])

    async def command(self, name, args, uid=1):
        message = SimpleNamespace(from_user=SimpleNamespace(id=uid), answer=AsyncMock())
        cmd = SimpleNamespace(command=name, args=args)
        await club.commands(message, cmd, self.net, 1, None, None)
        return message.answer

    def test_seed_before_sync(self):
        club.seed_catalog(self.db)
        self.sync(100)
        self.assertFalse(club.inventory(self.db))
        self.sync()
        (row,) = club.inventory(self.db)
        self.assertEqual(row[1], self.slug)
        self.assertEqual(pricing.rate(self.db, row[0]), 35000)
        club.manage_listing(self.db, f"{row[0]} 42 000", add=False)
        club.seed_catalog(self.db)
        self.assertEqual(pricing.rate(self.db, row[0]), 42000)

    async def test_commands(self):
        self.sync()
        url = "https://t.me/nft/" + self.slug
        await self.command("nftadd", url + " 35к", 2)
        self.assertFalse(club.inventory(self.db))
        reply = await self.command("nftadd", url + " 35к")
        self.assertIn("35 000", reply.call_args.args[0])
        await self.command("nftadd", self.slug.lower())
        (row,) = club.inventory(self.db)
        self.assertEqual(pricing.rate(self.db, row[0]), 35000)
        await self.command("nftprice", url + " 12345")
        self.assertEqual(pricing.rate(self.db, row[0]), 12345)
        await self.command("nftremove", str(row[0]))
        await self.command("nftprice", "1 5k")
        self.assertFalse(club.inventory(self.db))
        self.assertEqual(pricing.rate(self.db, row[0]), 5000)

    async def test_cancel_pending(self):
        club.seed_catalog(self.db)
        await self.command("nftremove", "1")
        club.seed_catalog(self.db)
        self.sync()
        self.assertFalse(club.inventory(self.db))

    def test_bad_input(self):
        for raw in ["https://bad.tld/nft/Test-1 35", "Test-1 -1", "Test-1 0", "Test-1 9999999k", "Test-1 3.5"]:
            with self.assertRaises(ValueError):
                club.manage_listing(self.db, raw, add=True)
        with self.assertRaises(ValueError):
            club.manage_listing(self.db, "1 35", add=False)
        self.assertFalse(self.db.execute("SELECT * FROM sol_pool").fetchall())
