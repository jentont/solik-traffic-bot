import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetStickerSet

import bot
import club
import icons
from menu import menu
from network import Network


class SilverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, SOLIK_PREMIUM="1"))
        self.enterContext(patch.object(icons, "SILVER", {}))
        self.api = AsyncMock()
        self.missing = TelegramBadRequest(
            method=GetStickerSet(name="pack"), message="Bad Request: STICKERSET_INVALID"
        )
        self.pack = NS(
            stickers=[
                NS(emoji=e, custom_emoji_id=str(i + 1000))
                for i, e in enumerate(icons.SYMBOLS.values())
            ][::-1]
        )

    async def test_publish_then_load_menu(self):
        self.api.get_sticker_set.side_effect = [self.missing, self.pack, self.pack]
        self.api.upload_sticker_file.side_effect = [
            NS(file_id=f"file-{i}") for i in range(10)
        ]
        with patch.object(bot, "manager_id", return_value=9):
            await bot.startup_silver(self.api, "SolikStarsBot")
            await bot.startup_silver(self.api, "SolikStarsBot")
        self.api.create_new_sticker_set.assert_awaited_once()
        call = self.api.create_new_sticker_set.await_args.kwargs
        self.assertEqual(call["user_id"], 9)
        self.assertEqual(call["name"], "SolikSilver_by_SolikStarsBot")
        self.assertEqual(call["sticker_type"], "custom_emoji")
        self.assertEqual(len(call["stickers"]), 10)
        self.assertEqual(self.api.upload_sticker_file.await_count, 10)
        for i, upload in enumerate(self.api.upload_sticker_file.await_args_list):
            self.assertEqual(upload.kwargs["sticker_format"], "video")
            path = upload.kwargs["sticker"].path
            self.assertLessEqual(path.stat().st_size, 30000)
            self.assertEqual(call["stickers"][i].sticker, f"file-{i}")
            self.assertEqual(icons.SILVER[path.stem], str(i + 1000))
        net = Network(":memory:")
        self.addCleanup(net.db.close)
        text, markup = menu("home", net, 7, "SolikStarsBot", 9, "User")
        self.assertIn(icons.coin(), text)
        self.assertIn('emoji-id="1000"', club.silver_text("2 000 S"))
        for row, col, name in [
            (0, 0, "nft"),
            (1, 0, "gift"),
            (2, 0, "coin"),
            (3, 0, "premium"),
            (3, 1, "star"),
        ]:
            self.assertEqual(
                markup.inline_keyboard[row][col].icon_custom_emoji_id,
                icons.SILVER[name],
            )

    async def test_only_target_can_autopublish(self):
        self.api.get_sticker_set.side_effect = self.missing
        await bot.startup_silver(self.api, "otherbot")
        with patch.dict(os.environ, SOLIK_PREMIUM="0"):
            await bot.startup_silver(self.api, "SolikStarsBot")
        self.api.get_sticker_set.assert_awaited_once()
        self.api.upload_sticker_file.assert_not_awaited()
        self.assertEqual(icons.coin(), "S")

    async def test_failure_does_not_create_partial_pack(self):
        self.api.get_sticker_set.side_effect = self.missing
        self.api.upload_sticker_file.side_effect = TelegramBadRequest(
            method=GetStickerSet(name="pack"), message="file is too big"
        )
        await bot.startup_silver(self.api, "SolikStarsBot")
        self.api.create_new_sticker_set.assert_not_awaited()
        self.assertEqual(icons.SILVER, {})
