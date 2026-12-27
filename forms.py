from aiogram.filters import Command
import partners
import payroll
import finance
from aiogram.exceptions import TelegramAPIError
from aiogram import Router, F
from aiogram.types import ForceReply, InlineKeyboardMarkup
from datetime import datetime
import os
from operations import MSK, add_slot
from headquarters import HELP, allowed
from icons import premium_button
import games

router = Router()
pending = {}


def submit(net, uid, owner, page, text):
    db = net.db
    if page not in HELP or not allowed(db, uid, owner, page):
        raise ValueError("Доступ закрыт")
    if page == "rates":
        return "Ставки сохранены.\n" + payroll.configure(db, owner, uid, text)
    if page == "newstaff":
        if not text.isdecimal() or len(text) > 16 or int(text) in (0, owner):
            raise ValueError("Проверьте ID")
        with db:
            db.execute("INSERT OR IGNORE INTO staff VALUES(?)", (int(text),))
        return "Помощник добавлен"
    parts = text.split(maxsplit=2 if page == "newcampaign" else 3)
    if (
        len(parts) != (3 if page == "newcampaign" else 4)
        or not parts[0].removeprefix("-").isdecimal()
        or len(parts[0]) > 18
    ):
        raise ValueError("Проверьте формат данных")
    chat = int(parts[0])
    if page == "newslot":
        try:
            at = datetime.strptime(parts[1] + " " + parts[2], "%Y-%m-%d %H:%M").replace(
                tzinfo=MSK
            )
        except ValueError:
            raise ValueError("Проверьте дату и время")
        sid = add_slot(db, chat, int(at.timestamp()), parts[3])
        return f"Добавлено событие №{sid}"
    if page == "newcampaign":
        if (
            not parts[1].isdecimal()
            or not 1 <= int(parts[1]) <= 168
            or len(parts[2]) > 3000
        ):
            raise ValueError("Укажите от 1 до 168 часов и до 3000 знаков.")
        eid = net.create(chat, int(parts[1]), parts[2])
        return f"Анонс №{eid} готов. Проверьте через /show {eid}"
    if not os.getenv("TRAFFIC_EMOJI"):
        raise ValueError("Сначала подключите генератор эмодзи.")
    gid = games.prepare(db, chat, *parts[1:])
    return f"Раунд готов. Передайте администратору только /play {gid}"


@router.callback_query(F.data.startswith("form:"), F.message.chat.type == "private")
async def ask(call, net, manager):
    page = call.data[5:]
    uid = call.from_user.id
    if page not in HELP or not allowed(net.db, uid, manager, page):
        return await call.answer("Нет доступа")
    await call.answer()
    prompt = await call.message.answer(
        (
            HELP[page][0] + "\n" + finance.FORMS[page][1]
            if page in finance.FORMS
            else HELP[page][0]
            + "\nОтветьте на это сообщение в формате\n"
            + HELP[page][1].split(" ", 1)[1]
        ),
        reply_markup=ForceReply(selective=True),
    )
    pending[uid] = (prompt.message_id, page)


@router.message(F.chat.type == "private", Command("partner"))
async def partner_command(message, command, net, manager, bot):
    if message.from_user.id == manager:
        await process(message, net, manager, bot, "newpartner", command.args or "")


@router.message(F.chat.type == "private", F.reply_to_message, F.text)
async def receive(message, net, manager, bot):
    uid = message.from_user.id
    mid, page = pending.get(uid, (None, None))
    if mid != message.reply_to_message.message_id:
        return
    pending.pop(uid)
    await process(message, net, manager, bot, page, message.text)


async def process(message, net, manager, bot, page, raw):
    uid = message.from_user.id
    try:
        if page == "newpartner":
            if uid != manager:
                return
            raw = raw.strip()
            target, group = partners.resolve(net.db, raw)
            label = str(target)
            if raw.startswith("@"):
                try:
                    user = await bot.get_chat(target)
                except TelegramAPIError:
                    raise ValueError(
                        "Не удалось проверить имя. Используйте числовой ID."
                    )
                if (user.username or "").lower() != raw.split()[0][1:].lower():
                    raise ValueError("Имя сменилось. Уточните ID.")
                label = f"@{user.username} · {target}"
            return await message.answer(
                f"Открыть кабинет для {label}?\nГруппа · {group or 'без привязки'}",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            premium_button(
                                text="Добавить",
                                callback_data=f"menu:grant:{target}:{group}",
                            ),
                            premium_button(
                                text="Отмена", callback_data="menu:partners"
                            ),
                        ]
                    ]
                ),
            )
        if page in finance.FORMS:
            result = finance.record(
                net.db, uid, manager, page, raw.strip(), f"{uid}:{message.message_id}"
            )
        else:
            result = submit(net, uid, manager, page, message.text.strip())
    except (ValueError, OverflowError) as exc:
        result = str(exc)
    await message.answer(
        result,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    premium_button(text="Финансы", callback_data="menu:finance")
                    if page in finance.FORMS
                    else premium_button(text="В штаб", callback_data="menu:panel")
                ]
            ]
        ),
    )
