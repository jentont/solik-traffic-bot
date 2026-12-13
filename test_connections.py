import base64
import binascii
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
import connections as c
import headquarters as hq
from network import Network


class Connections(IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Network(":memory:").db
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO staff(uid) VALUES(2)")

    async def test_access(self):
        for page in c.PAGES:
            self.assertFalse(hq.allowed(self.db, 2, 1, page))
        with self.assertRaises(ValueError):
            await c.select_slot(self.db, 2, 1, "off")
        self.assertRaises(ValueError, c.set_address, self.db, 2, 1, "")

    @patch.dict("os.environ", SEND_TOKEN="fake-secret", SEND_TOKEN_BACKUP="bad")
    async def test_probe(self):
        with patch.object(c, "probe", return_value=True) as mock:
            await c.select_slot(self.db, 1, 1, "main")
            mock.assert_awaited_once_with("fake-secret")
            mock.return_value = False
            with self.assertRaises(ValueError):
                await c.select_slot(self.db, 1, 1, "backup")
        self.assertEqual(c.settings(self.db)[0], "main")
        self.assertNotIn("fake-secret", str(c.screen("sendcfg", self.db, lambda *a: a)))
        self.assertNotIn("fake-secret", "".join(self.db.iterdump()))
        await c.select_slot(self.db, 1, 1, "off")
        self.assertEqual(c.settings(self.db)[0], "off")

    async def test_ton(self):
        data = bytes([0x51, 0]) + bytes(range(32))
        address = base64.urlsafe_b64encode(
            data + binascii.crc_hqx(data, 0).to_bytes(2, "big")
        ).decode()
        c.set_address(self.db, 1, 1, address)
        self.assertRaises(ValueError, c.set_address, self.db, 1, 1, "EQ" + address[2:])
        self.assertEqual(c.settings(self.db)[1], address)
        c.set_address(self.db, 1, 1, "")
        self.assertFalse(c.settings(self.db)[1])
