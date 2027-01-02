"""Retry rejected menu presentation only, never replay an order or other action."""

import logging
import re
from pathlib import Path
from html import unescape
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, InputMediaAnimation, InputMediaPhoto, Message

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
    editable = edit and (message.photo or getattr(message, "animation", None))
    if gift and re.fullmatch(r"[a-zA-Z]+-[0-9]+", gift):
        key = (mirrors.current.get(), gift.lower())
        url = f"https://nft.fragment.com/gift/{gift.lower()}.medium.jpg"
        try:
            media = cache.get(key, url)
            if editable:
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
    # Telegram displays silent H.264 as a looping GIF via sendAnimation.
    motion = path.with_name("solutions-home.mp4" if art == "blue-home" else "solutions-topup.mp4")
    animated = art in ("blue-home", "solutions-topup") and motion.is_file()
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
    if animated and photo:
        animation_key = (mirrors.current.get(), motion)
        for caption, buttons in variants:
            media = cache.get(animation_key) or FSInputFile(motion)
            try:
                opts = dict(caption=caption, parse_mode=mode)
                if editable:
                    current = getattr(message, "animation", None)
                    if current and current.file_id == media:
                        return await message.edit_caption(**opts, reply_markup=buttons)
                    sent = await message.edit_media(
                        media=InputMediaAnimation(media=media, **opts), reply_markup=buttons)
                else:
                    sent = await message.answer_animation(media, **opts, reply_markup=buttons)
                if isinstance(sent, Message) and sent.animation:
                    cache[animation_key] = sent.animation.file_id
                return sent
            except TelegramBadRequest as exc:
                if "not modified" in exc.message.lower():
                    return
                cache.pop(animation_key, None)
                if not any(k in exc.message.lower() for k in ("emoji", "entities", "button")):
                    break
        log.warning("Menu animation rejected, using still banner")
    for attempt, (text, keyboard) in enumerate(variants):
        try:
            if not photo:
                return await message.answer(
                    text, parse_mode=mode, reply_markup=keyboard
                )
            media = cache.get(cache_key) or FSInputFile(path)
            if editable:
                if message.photo and isinstance(media, str) and message.photo[-1].file_id == media:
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
