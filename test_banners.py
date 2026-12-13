import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from pathlib import Path
from bot import handle
from network import Network


class BannerTests(unittest.IsolatedAsyncioTestCase):
    async def test_entry_points(self):
        net = Network(":memory:")
        self.addCleanup(net.db.close)
        for cmd, arg, art in [
            ("start", "", "solik"),
            ("start", "prizes", "prizes"),
            ("start", "services", "services"),
            ("services", "", "services"),
        ]:
            msg = SimpleNamespace(
                from_user=SimpleNamespace(
                    id=7, username="demo_user", first_name="Иван", is_bot=False
                ),
                chat=SimpleNamespace(type="private", id=7),
                sender_chat=None,
                answer_photo=AsyncMock(),
            )
            await handle(
                msg,
                SimpleNamespace(command=cmd, args=arg),
                AsyncMock(),
                net,
                1,
                "demo_bot",
            )
            photo = msg.answer_photo.await_args.args[0]
            self.assertEqual(Path(photo.path).name, art + ".png")
            self.assertTrue(Path(photo.path).is_file())
