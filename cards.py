"""Retry rejected menu presentation only, never replay an order or other action."""

import logging
import re
from pathlib import Path
from html import unescape
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, InputMediaPhoto, Message

cache = {}
log = logging.getLogger(__name__)


def simple_keyboard(kb):
    return kb.model_copy(
        update={
            "inline_keyboard": [
                [
                    button.model_copy(update={"icon_custom_emoji_id": None})
                    for button in row
                ]
                for row in kb.inline_keyboard
            ]
        }
    )


async def show_card(message, art, text, keyboard, mode=None, *, edit=False):
    path = Path(__file__).with_name(art + ".png")
    photo = path.is_file() and len(text.encode("utf-16-le")) <= 1900
    for plain in (False, True):
        if plain:
            keyboard = simple_keyboard(keyboard)
            if mode == "HTML":
                text = re.sub(r"</?tg-emoji\b[^>]*>", "", text)
        try:
            if not photo:
                return await message.answer(
                    text, parse_mode=mode, reply_markup=keyboard
                )
            media = cache.get(path) or FSInputFile(path)
            if edit and message.photo:
                sent = await message.edit_media(
                    media=InputMediaPhoto(media=media, caption=text, parse_mode=mode),
                    reply_markup=keyboard,
                )
            else:
                sent = await message.answer_photo(
                    media, caption=text, parse_mode=mode, reply_markup=keyboard
                )
            if isinstance(sent, Message) and sent.photo:
                cache[path] = sent.photo[-1].file_id
            return sent
        except TelegramBadRequest as exc:
            if "message is not modified" in exc.message.lower():
                return
            cache.pop(path, None)
            reason = exc.message.lower()
            category = next(
                (
                    s
                    for s in (
                        "custom emoji",
                        "emoji",
                        "button",
                        "parse entities",
                        "file identifier",
                        "photo",
                        "caption",
                        "message to edit",
                        "media",
                    )
                    if s in reason
                ),
                "other",
            )
            log.warning(
                "Menu rejected: art=%s plain=%s category=%s", art, plain, category
            )
    if mode == "HTML":
        text = unescape(re.sub(r"<[^>]+>", "", text))
    return await message.answer(text, parse_mode=None, reply_markup=keyboard)
