import asyncio
import json
import os
from pathlib import Path
from aiogram.types import InlineKeyboardButton

IDS = json.loads(Path(__file__).with_name("emoji_ids.json").read_text(encoding="utf8"))
TABS = dict(
    profile="users",
    aud="dashboard",
    marketcfg="shield",
    marketkey="shield",
    marketsync="history",
    budget="gift",
    approve="calendar_check",
    week="calendar",
    rounds="trophy",
    groups="users",
    reach="dashboard",
    campaigns="send",
    archive="history",
    newstaff="user_plus",
    newslot="calendar_check",
    newcampaign="send",
    newround="star",
    cancel="cross",
    remove="cross",
    stop="cross",
    close="clipboard",
    do="calendar_check",
    stars="star",
    rules="trophy",
    topup="star",
    gifts="gift",
    events="calendar",
    prizes="trophy",
    on="bell",
    off="bell_off",
    services="grid",
    balance="cart",
    helpdesk="headphones",
    terms="history",
    panel="dashboard",
    queue="clipboard",
    staff="shield",
    orders="history",
    pick_bear="gift",
    pick_heart="heart",
    home="arrow_left",
)
LABELS = {
    "Подключения": "dashboard",
    "Секретная фраза": "shield",
    "Tonkeeper": "cart",
    "@send": "send",
    "К подключениям": "arrow_left",
    "Создать эмодзи": "palette",
    "Stars и Premium": "star",
    "Подарки": "gift",
    "Создать розыгрыш": "trophy",
    "Поддержка": "headphones",
    "Перейти к покупке": "cart",
    "Добавить в группу": "user_plus",
    "Мои призы": "trophy",
    "Себе": "user_plus",
    "Другому": "users",
    "Изменить количество": "star",
    "Сменить получателя": "users",
    "Отправить заявку": "send",
    "Отмена": "cross",
    "К событиям": "arrow_left",
}


def premium_button(*, text, callback_data=None, url=None):
    tab = (callback_data or "").removeprefix("menu:")
    icon = LABELS.get(text) or TABS.get(tab.split(":")[0])
    if (url or "").startswith("tg://stars_topup?") or (
        tab.startswith("st:") and text.isdecimal()
    ):
        icon = "star"
    if not icon:
        icon = (
            "star"
            if tab.startswith("pick_s")
            else "send"
            if tab.startswith("buy_")
            else "chat"
        )
    if tab.startswith("club:"):
        action = tab.split(":")[1]
        icon = {
            "rental": "grid",
            "free": "gift",
            "list": "gift",
            "market": "gift",
            "names": "users",
            "handles": "users",
            "link": "shield",
            "linked": "calendar_check",
            "lot": "gift",
            "group": "gift",
            "sale": "cart",
            "mine": "history",
            "watch": "bell",
            "earn": "star",
            "premium": "star",
            "find": "grid",
            "flt": "calendar",
            "rent": "calendar_check",
            "buy": "cart",
        }.get(action, icon)
    symbol = {
        "rental": "nft",
        "free": "gift",
        "list": "gift",
        "sale": "wallet",
        "group": "gift",
        "names": "friends",
        "handles": "friends",
        "profile": "friends",
        "lot": "gift",
        "watch": "bell",
        "mine": "clock",
        "premium": "premium",
        "invoice": "premium",
        "earn": "coin",
        "daily": "coin",
        "rent": "coin",
        "buy": "wallet",
        "market": "nft",
        "finance": "wallet",
        "stars": "star",
        "gifts": "gift",
        "on": "bell",
        "prizes": "check",
    }.get(tab.removeprefix("club:").split(":")[0])
    symbol = {
        "club:choose:list":"nft","club:choose:handles":"handle",
        "menu:helpdesk":"support","menu:home":"home","menu:profile":"person",
        "adm:home":"settings","adm:captcha":"shield","adm:rent":"nft",
        "adm:prices":"wallet","adm:stats":"friends","adm:margin":"coin",
        "aud:mail":"bell","sp:admin":"sponsor","sp:list":"sponsor",
        "sp:check":"check","tk:admin":"ticket","tk:new":"ticket","tk:mine":"clock",
        "club:find:list":"search","club:daily":"check","club:free":"gift",
    }.get(callback_data,symbol)
    symbol = {
        "Пригласить друга": "friends",
        "Мои друзья": "person",
        "Мои рефералы": "person",
        "Подтвердить аренду": "gift",
        "Отмена": "reply",
        "Посмотреть NFT": "search",
        "Как отобразить подарок?": "support",
        "Подключить Fragment": "nft",
    }.get(text, symbol)
    if tab.startswith("solstars:"):
        symbol, icon = ("star", "star") if tab == "solstars:custom" else ("wallet", "star")
        if tab.startswith("solstars:pay:"):
            symbol = "coin"
        if text == "Назад":
            symbol, icon = "reply", "arrow_left"
    if tab=="club:choose:list":icon="gift"
    if tab=="club:choose:handles":icon="users"
    if text in ("Назад","В админку"):symbol="reply" if text=="Назад" else "settings"
    if enabled() and symbol in SILVER:
        return InlineKeyboardButton(
            text=text,
            callback_data=callback_data,
            url=url,
            icon_custom_emoji_id=SILVER[symbol],
        )
    return InlineKeyboardButton(
        text=text,
        callback_data=callback_data,
        url=url,
        icon_custom_emoji_id=IDS[icon]
        if enabled() and IDS[icon] not in unavailable
        else None,
    )


ROOT = Path(__file__).parent
unavailable = set()
source = "встроенные ID"
checked = False


def enabled():
    return os.getenv("SOLIK_PREMIUM", "1") != "0"


def rich(name, fallback):
    if enabled() and name in SILVER:
        return f'<tg-emoji emoji-id="{SILVER[name]}">{fallback}</tg-emoji>'
    if not enabled() or name not in IDS or IDS[name] in unavailable:
        return fallback
    return f'<tg-emoji emoji-id="{IDS[name]}">{fallback}</tg-emoji>'


def install(pack):
    global source, checked
    if len(pack.stickers) != len(IDS) or not all(
        x.custom_emoji_id and x.needs_repainting for x in pack.stickers
    ):
        raise ValueError("Проверьте состав и адаптивность набора.")
    IDS.update(dict(zip(IDS, [x.custom_emoji_id for x in pack.stickers])))
    unavailable.clear()
    source = "белый набор Солика"
    checked = True


async def refresh(bot, username):
    from aiogram.exceptions import TelegramAPIError

    global checked
    checked = False
    try:
        pack = await bot.get_sticker_set("SolikWhite_by_" + username)
        install(pack)
        return
    except (TelegramAPIError, ValueError):
        pass
    try:
        ids = set(IDS.values())
        items = await bot.get_custom_emoji_stickers(custom_emoji_ids=sorted(ids))
        missing = ids - {x.custom_emoji_id for x in items}
        unavailable.clear()
        unavailable.update(missing)
        checked = True
    except TelegramAPIError:
        pass


async def publish(bot, owner, username):
    from aiogram.types import InputSticker, FSInputFile
    from aiogram.exceptions import TelegramBadRequest

    name = "SolikWhite_by_" + username
    try:
        pack = await bot.get_sticker_set(name)
    except TelegramBadRequest as exc:
        if (
            "stickerset_invalid" not in str(exc).lower()
            and "sticker set not found" not in str(exc).lower()
            and "stickerset not found" not in str(exc).lower()
        ):
            raise
        stickers = [
            InputSticker(
                sticker=FSInputFile(ROOT / "icons" / (k + ".png")),
                format="static",
                emoji_list=[e],
            )
            for k, e in zip(
                IDS, "⭐🎁📅🏆🔔🔕🔲👥📊📋🛡🕘✅❤⬅🎨🎧🛒👤❌✈💬", strict=True
            )
        ]
        await bot.create_new_sticker_set(
            user_id=owner,
            name=name,
            title="Солик · Белые иконки",
            stickers=stickers,
            sticker_type="custom_emoji",
            needs_repainting=True,
        )
        pack = await bot.get_sticker_set(name)
    install(pack)
    return "https://t.me/addemoji/" + name


SILVER = {}
SYMBOLS = dict(
    coin="🪙",
    nft="💎",
    gift="🎁",
    bell="🔔",
    premium="👑",
    clock="🕘",
    wallet="💳",
    friends="👥",
    star="⭐",
    check="✅",
    handle="📧", support="🎧", sponsor="📣",ticket="🎫",search="🔎",
    person="👤",home="🏠",reply="↩",shield="🛡",settings="⚙",
)


def coin():
    return (
        f'<tg-emoji emoji-id="{SILVER["coin"]}">🪙</tg-emoji>'
        if enabled() and "coin" in SILVER
        else "S"
    )


_silver_lock = asyncio.Lock()


async def silver(bot, username, owner=None):
    async with _silver_lock:
        return await _load_silver(bot, username, owner)


async def _load_silver(bot, username, owner):
    from aiogram.types import InputSticker, FSInputFile
    from aiogram.exceptions import TelegramBadRequest

    name = "SolikOrbit_by_" + username
    try:
        pack = await bot.get_sticker_set(name)
    except TelegramBadRequest as exc:
        if not owner or not any(
            x in str(exc).lower()
            for x in (
                "stickerset_invalid",
                "sticker set not found",
                "stickerset not found",
            )
        ):
            raise
        # Upload individually so the create request only contains Telegram file IDs.
        stickers = []
        for symbol, emoji in SYMBOLS.items():
            path = ROOT / "silver" / (symbol + ".webm")
            if not 0 < path.stat().st_size <= 30_000:
                raise ValueError(f"Пересобери {path.name} через build_silver.py.")
            upload = await bot.upload_sticker_file(
                user_id=owner, sticker=FSInputFile(path), sticker_format="video"
            )
            stickers.append(
                InputSticker(sticker=upload.file_id, format="video", emoji_list=[emoji])
            )
        await bot.create_new_sticker_set(
            user_id=owner,
            name=name,
            title="Солик · Серебро",
            sticker_type="custom_emoji",
            stickers=stickers,
        )
        pack = await bot.get_sticker_set(name)
    if len(pack.stickers) != len(SYMBOLS) or not all(
        i.custom_emoji_id for i in pack.stickers
    ):
        raise ValueError("Проверь состав набора.")
    # Telegram may omit the optional emoji field on custom stickers.
    by_emoji = {
        (i.emoji or "").replace("\ufe0f", ""): i.custom_emoji_id for i in pack.stickers
    }
    if set(by_emoji) == set(SYMBOLS.values()):
        SILVER.update({symbol: by_emoji[emoji] for symbol, emoji in SYMBOLS.items()})
    elif "" in by_emoji:
        SILVER.update(zip(SYMBOLS, (i.custom_emoji_id for i in pack.stickers)))
    else:
        raise ValueError("Эмодзи набора Silver не совпадают с меню.")
    return "https://t.me/addemoji/" + name


def limit_buttons(rows, text=""):
    from collections import Counter
    import re
    counts = Counter(re.findall(r'emoji-id="(\d+)"', text))

    def limited(button):
        icon = button.icon_custom_emoji_id
        if icon:
            counts[icon] += 1
            if counts[icon] > 2:
                return button.model_copy(update={"icon_custom_emoji_id": None})
        return button

    return [[limited(button) for button in row] for row in rows]
