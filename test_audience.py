import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from aiogram.exceptions import TelegramRetryAfter, TelegramForbiddenError
import audience as a
import club
import menu
from network import Network


class Audience(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.net = Network(":memory:")
        self.db = self.net.db
        self.addCleanup(self.db.close)
        for u in (1, 2, 3):
            club.register(self.db, u)
        a.setup(self.db)
        self.api = AsyncMock()
        self.api.copy_message.return_value = NS(message_id=80)

    def call(self, data, u=1):
        msg = NS(
            photo=None,
            edit_text=AsyncMock(),
            chat=NS(id=u, type="private"),
            answer=AsyncMock(return_value=NS(message_id=42)),
        )
        return NS(
            message=msg,
            from_user=NS(id=u, is_bot=False),
            answer=AsyncMock(),
            data="aud:" + data,
        )

    async def preview(self):
        c = self.call("new")
        await a.action(c, self.net, 1)
        m = c.message
        m.from_user = c.from_user
        m.reply_to_message = NS(message_id=42)
        m.message_id = 77
        m.text = "test"
        m.media_group_id = None
        await a.draft(m, self.net, 1, self.api)
        self.assertEqual(self.api.copy_message.await_args.kwargs["chat_id"], 1)
        self.api.reset_mock()
        await a.deliver(self.api, self.db, 1)
        self.api.copy_message.assert_not_awaited()

    async def test_confirmation(self):
        await self.preview()
        self.assertFalse(a.confirm(self.db, 2, 1))
        self.assertTrue(a.confirm(self.db, 1, 1))
        self.assertFalse(a.confirm(self.db, 1, 1))
        await a.action(self.call("off", 3), self.net, 1)
        a.setup(self.db)
        for _ in range(3):
            await a.deliver(self.api, self.db, 1)
        self.api.copy_message.assert_awaited_once()
        self.assertEqual(
            self.api.copy_message.await_args.kwargs,
            dict(chat_id=2, from_chat_id=1, message_id=80, reply_markup=a.unsubscribe),
        )
        self.assertEqual(
            self.db.execute("SELECT state FROM broadcasts").fetchone()[0], "done"
        )

    async def test_icon_rejection(self):
        import json

        await self.preview()
        buttons = [
            [dict(text="Go", url="https://example.org", icon_custom_emoji_id="123")]
        ]
        with self.db:
            self.db.execute(
                "UPDATE mail_snapshot SET buttons=? WHERE job=1", (json.dumps(buttons),)
            )
        self.assertTrue(a.confirm(self.db, 1, 1))
        self.api.copy_message.side_effect = [
            a.TelegramBadRequest(method=None, message="invalid custom emoji"),
            NS(message_id=81),
        ]
        await a.deliver(self.api, self.db, 1)
        self.assertEqual(self.api.copy_message.await_count, 2)
        kb = self.api.copy_message.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertIsNone(kb[0][0].icon_custom_emoji_id)
        self.assertEqual(kb[-1][0].callback_data, "aud:off")
        self.api.send_message.assert_awaited_once()

    async def test_stop(self):
        await self.preview()
        await a.action(self.call("send:1"), self.net, 1)
        await a.action(self.call("cancel:1"), self.net, 1)
        await a.deliver(self.api, self.db, 1)
        self.api.copy_message.assert_not_awaited()
        self.assertFalse(a.confirm(self.db, 1, 1))

    async def test_retry(self):
        await self.preview()
        a.confirm(self.db, 1, 1)
        self.api.copy_message.side_effect = [
            TelegramRetryAfter(method=None, message="retry", retry_after=5),
            TelegramForbiddenError(method=None, message="blocked"),
            None,
        ]
        self.assertEqual(await a.deliver(self.api, self.db, 1), 6)
        for _ in range(2):
            await a.deliver(self.api, self.db, 1)
        self.assertIn("Заблокировали бота · 1", a.stats(self.db, 1))

    async def test_privacy(self):
        await a.action(self.call("new", 2), self.net, 1)
        self.assertFalse(self.db.execute("SELECT 1 FROM broadcasts").fetchone())
        c = self.call("stats", 4)
        c.message.chat.type = "group"
        await a.observe(AsyncMock(), c, {"net": self.net})
        self.assertIn("Всего · 3", a.stats(self.db, 1))
        c.message.chat.type = "private"
        for _ in range(2):
            await a.observe(AsyncMock(), c, {"net": self.net})
        self.assertIn("1 дн. · 1 / 1", a.stats(self.db, 1))
        for u in (1, 2):
            home = str(menu.menu("home", self.net, u, "bot", 1))
            self.assertNotIn("Создать своего бота", home)
            self.assertNotIn("cabinet", home)
            panel = str(menu.menu("panel", self.net, u, "bot", 1))
            self.assertEqual("aud:mail" in panel, u == 1)
            self.assertEqual("aud:stats" in panel, u == 1)
