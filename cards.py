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


async def show_card(message, art, text, keyboard, mode=None, *, edit=False, gift=None):
    path = Path(__file__).with_name(art + ".png")
    if art.startswith("blue-"):
        path = path.with_suffix(".jpg")
    import mirrors
    if gift and re.fullmatch(r"[a-zA-Z]+-[0-9]+", gift):
        key = (mirrors.current.get(), gift.lower())
        url = f"https://nft.fragment.com/gift/{gift.lower()}.medium.jpg"
        try:
            media = cache.get(key, url)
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
                if len(cache) >= 1024:
                    cache.pop(next(iter(cache)))
                cache[key] = sent.photo[-1].file_id
            return sent
        except TelegramBadRequest as exc:
            if "message is not modified" in exc.message.lower():
                return
            cache.pop(key, None)
    cache_key=(mirrors.current.get(),path)
    photo = path.is_file() and len(text.encode("utf-16-le")) <= 1900
    basic_text = re.sub(r"</?tg-emoji\b[^>]*>", "", text) if mode == "HTML" else text
    if keyboard:
        from icons import limit_buttons
        keyboard = keyboard.model_copy(update={"inline_keyboard": limit_buttons(keyboard.inline_keyboard, text)})
    basic_kb = simple_keyboard(keyboard)
    variants = [(text, keyboard)]
    if text != basic_text and basic_kb != keyboard:
        variants.extend([(basic_text, keyboard), (text, basic_kb)])
    if text != basic_text or basic_kb != keyboard:
        variants.append((basic_text, basic_kb))
    for attempt, (text, keyboard) in enumerate(variants):
        try:
            if not photo:
                return await message.answer(
                    text, parse_mode=mode, reply_markup=keyboard
                )
            media = cache.get(cache_key) or FSInputFile(path)
            if edit and message.photo:
                if isinstance(media, str) and message.photo[-1].file_id == media:
                    return await message.edit_caption(caption=text, parse_mode=mode, reply_markup=keyboard)
                sent = await message.edit_media(
                    media=InputMediaPhoto(media=media, caption=text, parse_mode=mode),
                    reply_markup=keyboard,
                )
            else:
                sent = await message.answer_photo(
                    media, caption=text, parse_mode=mode, reply_markup=keyboard
                )
            if isinstance(sent, Message) and sent.photo:
                cache[cache_key] = sent.photo[-1].file_id
            return sent
        except TelegramBadRequest as exc:
            if "message is not modified" in exc.message.lower():
                return
            if (
                any(
                    b.url and b.url.startswith("tg://stars_topup")
                    for row in keyboard.inline_keyboard
                    for b in row
                )
                and "emoji" not in exc.message.lower()
            ):
                raise
            cache.pop(cache_key, None)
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
                "Menu rejected: art=%s attempt=%s category=%s", art, attempt, category
            )
    if mode == "HTML":
        text = unescape(re.sub(r"<[^>]+>", "", text))
    return await message.answer(text, parse_mode=None, reply_markup=keyboard)
