import json
import os
from pathlib import Path
from aiogram.types import InlineKeyboardButton

IDS = json.loads(Path(__file__).with_name("emoji_ids.json").read_text(encoding="utf8"))
TABS = dict(
    partners="users",
    newpartner="user_plus",
    cabinet="users",
    myslots="calendar",
    mytraffic="dashboard",
    rotation="calendar_check",
    budget="gift",
    unpartner="cross",
    revoke="cross",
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
    gifts="gift",
    events="calendar",
    prizes="trophy",
    on="bell",
    off="bell_off",
    services="grid",
    balance="cart",
    helpdesk="headphones",
    partner="users",
    panel="dashboard",
    queue="clipboard",
    staff="shield",
    orders="history",
    pick_week="calendar_check",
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
    if tab.startswith("st:") and text.isdecimal():
        icon = "star"
    if not icon:
        icon = (
            "star"
            if tab.startswith("pick_s")
            else "send"
            if tab.startswith("buy_")
            else "chat"
        )
    return InlineKeyboardButton(
        text=text,
        callback_data=callback_data,
        url=url,
        icon_custom_emoji_id=(
            {
                "Другому": "5397658518130043369",
                "Сменить получателя": "5397658518130043369",
            }.get(text)
            or IDS[icon]
        )
        if os.getenv("SOLIK_PREMIUM", "1") != "0"
        else None,
    )


PACK = Path(__file__).with_name("white_ids.json")
if PACK.exists():
    IDS.update(json.loads(PACK.read_text()))


def rich(name, fallback):
    if os.getenv("SOLIK_PREMIUM", "1") == "0":
        return fallback
    return f'<tg-emoji emoji-id="{IDS[name]}">{fallback}</tg-emoji>'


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
        ):
            raise
        stickers = [
            InputSticker(
                sticker=FSInputFile(PACK.parent / "icons" / (k + ".png")),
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
    if len(pack.stickers) != len(IDS) or not all(
        x.custom_emoji_id and x.needs_repainting for x in pack.stickers
    ):
        raise ValueError("Проверьте состав и адаптивность набора.")
    values = dict(zip(IDS, [x.custom_emoji_id for x in pack.stickers]))
    PACK.write_text(json.dumps(values, indent=2))
    IDS.update(values)
    return "https://t.me/addemoji/" + name
