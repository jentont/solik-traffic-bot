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
            ("start", "", "solutions-home.mp4"),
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
                answer_photo=AsyncMock(), answer_animation=AsyncMock(),
            )
            await handle(
                msg,
                SimpleNamespace(command=cmd, args=arg),
                AsyncMock(),
                net,
                1,
                "demo_bot",
            )
            send = msg.answer_animation if art.endswith(".mp4") else msg.answer_photo
            photo = send.await_args.args[0]
            self.assertEqual(Path(photo.path).name, art if art.endswith(".mp4") else art + ".png")
            self.assertTrue(Path(photo.path).is_file())

    async def test_rejected_emoji_and_photo(self):
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.methods import SendPhoto
        from unittest.mock import patch
        from cards import show_card
        from menu import menu

        net = Network(":memory:")
        self.addCleanup(net.db.close)
        with patch.dict("os.environ", SOLIK_PREMIUM="1"):
            text, kb = menu("home", net, 7, "demo_bot", 7, "A&B")
        bad = TelegramBadRequest(
            method=SendPhoto(chat_id=7, photo="x"),
            message="Bad Request: CUSTOM_EMOJI_INVALID",
        )
        msg = SimpleNamespace(
            answer_photo=AsyncMock(side_effect=[bad] * 4), answer=AsyncMock()
        )
        with self.assertLogs("cards"):
            await show_card(msg, "solik", text, kb, "HTML")
        attempts = msg.answer_photo.await_args_list
        self.assertIn("tg-emoji", attempts[0].kwargs["caption"])
        self.assertNotIn("tg-emoji", attempts[1].kwargs["caption"])
        from icons import limit_buttons
        limited = kb.model_copy(update={"inline_keyboard": limit_buttons(kb.inline_keyboard, text)})
        self.assertEqual(attempts[0].kwargs["reply_markup"], limited)
        self.assertEqual(attempts[1].kwargs["reply_markup"], limited)
        self.assertIn("tg-emoji", attempts[2].kwargs["caption"])
        self.assertIsNone(
            attempts[2]
            .kwargs["reply_markup"]
            .inline_keyboard[0][0]
            .icon_custom_emoji_id
        )
        second = msg.answer_photo.await_args.kwargs
        self.assertNotIn("tg-emoji", second["caption"])
        self.assertIn("<b>", second["caption"])
        self.assertIn("A&B", msg.answer.await_args.args[0])
        for before, after in zip(
            kb.inline_keyboard, second["reply_markup"].inline_keyboard, strict=True
        ):
            for a, b in zip(before, after, strict=True):
                self.assertEqual(a.callback_data, b.callback_data)
                self.assertIsNone(b.icon_custom_emoji_id)
        msg.photo = True
        msg.edit_media = AsyncMock(side_effect=[bad, True])
        with self.assertLogs("cards"):
            await show_card(msg, "solik", text, kb, "HTML", edit=True)
        self.assertEqual(msg.edit_media.await_count, 2)

    async def test_missing_emoji_only_affects_one_icon(self):
        import icons
        from unittest.mock import patch
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.methods import GetStickerSet

        bot = AsyncMock()
        bot.get_sticker_set.side_effect = TelegramBadRequest(
            method=GetStickerSet(name="demo"), message="STICKERSET_INVALID"
        )
        bot.get_custom_emoji_stickers.return_value = [
            SimpleNamespace(custom_emoji_id=v)
            for v in icons.IDS.values()
            if v != icons.IDS["gift"]
        ]
        with (
            patch.object(icons, "unavailable", set()),
            patch.object(icons, "checked", False),
            patch.dict("os.environ", SOLIK_PREMIUM="1"),
        ):
            await icons.refresh(bot, "demo_bot")
            self.assertIsNone(icons.premium_button(text="Подарки").icon_custom_emoji_id)
            self.assertEqual(
                icons.premium_button(
                    text="Купить звёзды", callback_data="menu:stars"
                ).icon_custom_emoji_id,
                icons.IDS["star"],
            )

    async def test_restore_white_pack(self):
        import icons
        from unittest.mock import patch

        bot = AsyncMock()
        bot.get_sticker_set.return_value = SimpleNamespace(
            stickers=[
                SimpleNamespace(custom_emoji_id=str(i + 1), needs_repainting=True)
                for i in range(len(icons.IDS))
            ]
        )
        with (
            patch.dict(icons.IDS),
            patch.object(icons, "source", ""),
            patch.object(icons, "checked", False),
            patch.object(icons, "unavailable", set()),
        ):
            await icons.refresh(bot, "demo_bot")
            self.assertEqual(icons.IDS["star"], "1")
            bot.create_new_sticker_set.assert_not_awaited()

    async def test_switch_animation_photo_and_back(self):
        from cards import show_card
        from aiogram.types import InlineKeyboardMarkup, InputMediaAnimation, InputMediaPhoto
        kb = InlineKeyboardMarkup(inline_keyboard=[])
        m = SimpleNamespace(photo=None, animation=SimpleNamespace(file_id="animation"), edit_media=AsyncMock())
        await show_card(m,"blue-profile","Profile",kb,edit=True)
        self.assertIsInstance(m.edit_media.await_args.kwargs["media"],InputMediaPhoto)
        m.photo, m.animation = [SimpleNamespace(file_id="photo")], None
        await show_card(m,"blue-home","Home",kb,edit=True)
        self.assertIsInstance(m.edit_media.await_args.kwargs["media"],InputMediaAnimation)
        self.assertEqual(m.edit_media.await_args.kwargs["reply_markup"],kb)

    async def test_static_menu_fallback(self):
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.methods import SendAnimation
        from aiogram.types import InlineKeyboardMarkup
        from cards import show_card
        m=AsyncMock()
        m.answer_animation.side_effect=TelegramBadRequest(method=SendAnimation(chat_id=7,animation="x"),message="invalid media")
        await show_card(m,"blue-home","Home",InlineKeyboardMarkup(inline_keyboard=[]))
        self.assertEqual(Path(m.answer_photo.await_args.args[0].path).name,"blue-home.jpg")

    async def test_chrome_profile_once(self):
        import solik_profile
        net=Network(":memory:")
        self.addCleanup(net.db.close)
        bot=AsyncMock()
        for username in ("unused_bot","SolikStarsBot","SolikStarsBot"):
            await solik_profile.apply(bot,SimpleNamespace(id=1,username=username),net.db)
        bot.set_my_profile_photo.assert_awaited_once()
        self.assertEqual(bot.set_my_name.await_count,2)
        self.assertEqual(bot.set_my_name.await_args.kwargs["name"],"Solutions | Free NFT Rent")
