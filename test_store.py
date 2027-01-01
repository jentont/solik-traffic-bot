import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch, AsyncMock
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageMedia
from network import Network
from menu import menu, navigate
import games


@patch.dict("os.environ", SOLIK_DEMO="0")
class StoreTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.net = Network(":memory:")
        self.addCleanup(self.net.db.close)

    async def test_profile_once(self):
        import solik_profile

        bot = AsyncMock()
        profile = SimpleNamespace(id=42, username="mirror_bot")
        await solik_profile.apply(bot, profile, self.net.db)
        bot.set_my_name.assert_not_awaited()
        profile.username = "SolikStarsBot"
        for _ in range(2):
            await solik_profile.apply(bot, profile, self.net.db)
        self.assertEqual(bot.set_my_name.await_count, 2)
        bot.set_my_profile_photo.assert_awaited_once()

    def test_free_only(self):
        for page in ("home", "services", "stars", "topup", "gifts", "profile"):
            _, kb = menu(page, self.net, 1, "demo_bot")
            for row in kb.inline_keyboard:
                for b in row:
                    self.assertNotIn(
                        b.callback_data,
                        (
                            "club:rental",
                            "club:premium",
                            "menu:stars",
                            "menu:gifts",
                            "menu:topup",
                        ),
                    )

    @patch("availability.FREE_ONLY", False)
    def test_self(self):
        _, kb = menu("stars", self.net, 1, "demo_bot")
        self.assertEqual(kb.inline_keyboard[0][0].callback_data, "menu:topup")
        self.assertEqual(kb.inline_keyboard[0][1].callback_data, "menu:st:other")
        _, kb = menu("topup", self.net, 1, "demo_bot")
        self.assertEqual(kb.inline_keyboard[0][1].url, "tg://stars_topup?balance=100")

    @patch("availability.FREE_ONLY", False)
    async def test_invalid_url(self):
        msg = AsyncMock()
        msg.photo = True
        msg.edit_media.side_effect = [
            TelegramBadRequest(
                method=EditMessageMedia.model_construct(), message="BUTTON_URL_INVALID"
            ),
            True,
        ]
        call = SimpleNamespace(
            data="menu:topup",
            from_user=SimpleNamespace(id=1, username=None, first_name="A"),
            message=msg,
            answer=AsyncMock(),
        )
        await navigate(call, self.net, "demo_bot", AsyncMock(), 2)
        self.assertIn("Мои звёзды", msg.edit_media.await_args.kwargs["media"].caption)
        self.assertEqual(
            self.net.db.execute("SELECT count(*) FROM requests").fetchone()[0], 0
        )

    def test_live(self):
        self.net.connect(-1, "test_chat")
        db = self.net.db
        gid = games.prepare(db, -1, "бюро", "TEST", "Пример")
        games.reserve_game(db, -1, gid)
        db.execute("UPDATE games SET prompt=12 WHERE id=?", (gid,))
        _, kb = menu("events", self.net, 1, "demo_bot")
        self.assertEqual(kb.inline_keyboard[0][0].url, "https://t.me/test_chat/12")
        db.execute("UPDATE games SET deadline=?", (time.time() - 1,))
        self.assertIn("нет открытых", menu("events", self.net, 1, "demo_bot")[0])
