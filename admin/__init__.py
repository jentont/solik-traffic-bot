from types import SimpleNamespace
import mirrors
from html import escape
import logging
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import ForceReply, InlineKeyboardMarkup, Message
from aiogram.exceptions import TelegramBadRequest
from icons import premium_button
from . import data

router = Router()


def owner_only(event, manager: int) -> bool:
    msg = getattr(event, "message", event)
    return bool(
        msg
        and msg.chat.type == "private"
        and event.from_user.id == manager == msg.chat.id
    )


def key(label: str, target: str):
    return premium_button(text=label, callback_data=target)


def home():
    return "<b>Solutions · Панель владельца</b>", [
        [key("Статистика", "adm:stats"), key("Маржа", "adm:margin")],
        [key("Аренда", "adm:rent"), key("Подключения", "menu:connections")],
        [key("Рассылка", "aud:mail"), key("Спонсоры", "sp:admin")],
        [key("Тикеты", "tk:admin"), key("Выдать S", "adm:credit")],
        [key("Цены", "adm:prices"), key("Капча", "adm:captcha")],
        [key("Игры и чаты", "menu:panel"),key("База данных","db:home")],
        [key("Рефералы", "adm:friends")],
        [key("В меню", "menu:home")],
    ]


async def render(msg: Message, text: str, rows, back="adm:home", edit=True):
    from icons import limit_buttons

    if back:
        rows = rows + [[key("Назад", back), key("В админку", "adm:home")]]
    kw = dict(
        reply_markup=InlineKeyboardMarkup(inline_keyboard=limit_buttons(rows, text)),
        parse_mode="HTML",
    )
    if edit:
        try:
            if not (msg.photo or getattr(msg,"animation",None)):
                return await msg.edit_text(text, **kw)
            if len(text.encode("utf-16-le")) <= 2000:
                return await msg.edit_caption(caption=text, **kw)
            await msg.delete()
        except TelegramBadRequest as exc:
            if "not modified" in exc.message:
                return
    return await msg.answer(text, **kw)


@router.message(Command("admin"))
async def start(message, manager):
    if owner_only(message, manager):
        await render(message, *home(), None, False)


examples = {
    "credit": "Введи Telegram ID и сумму S через пробел. Например, 123456789 500.",
    "tariff": "Введи параметр и значение. low 2000 · high 3000 · threshold 10 · missing 3000. Коллекция c:PlushPepe 50000, модель m:PlushPepe:Rare 60000. Экземпляр n:SwissWatch-21652 10000. Цена 0 убирает исключение.",
    "nftadd": "Ссылка на NFT и цена за сутки в S · https://t.me/nft/ResistanceDog-14214 35000. Без цены действует текущий тариф.",
    "nftprice": "Ссылка или ID лота и новая цена за сутки в S · 12 35000",
    "nftremove": "Номер лота · 12",
    "nftopen": "Номера лотов · 2 3 или all",
    "nftjob": "Номер и действие · 14 issued (выдан), 14 cancel (вернуть S) или 14 free (отвязка проверена)",
    "videoaward": "Номер видео и награда · 5 100 или 5 0 для отказа",
    "nftunlink": "Для отключения профиля введи ДА",
}


def credit_args(db, text):
    fields = text.split()
    if len(fields) != 2 or not all(v.isdecimal() and len(v) <= 16 for v in fields):
        raise ValueError("Введи ID и сумму целыми числами.")
    uid, amount = map(int, fields)
    if not 0 < uid < 2**52 or not 1 <= amount <= 1_000_000:
        raise ValueError("Проверь ID и сумму от 1 до 1 000 000 S.")
    if not db.execute(
        "SELECT 1 FROM audience WHERE uid=? UNION SELECT 1 FROM sol_people WHERE uid=?",
        (uid, uid),
    ).fetchone():
        raise ValueError(
            "Пользователь не найден. Попроси его открыть бота и нажать /start."
        )
    return uid, amount


async def ask(message, manager, db, action):
    prompt = await message.answer(
        examples[action] + "\nОтветь на это сообщение.", reply_markup=ForceReply()
    )
    with db:
        db.execute(
            "INSERT INTO admin_inputs(bot,owner,prompt,action,expires) VALUES(?,?,?,?,unixepoch()+600)",
            (mirrors.current.get(), manager, prompt.message_id, action),
        )


@router.message(F.reply_to_message, F.text)
async def receive(message, manager, net):
    if not owner_only(message, manager):
        raise SkipHandler()
    with net.db:
        row = net.db.execute(
            "UPDATE admin_inputs SET args=? WHERE bot=? AND owner=? AND prompt=? AND expires>unixepoch() AND args IS NULL RETURNING id,action",
            (
                message.text,
                mirrors.current.get(),
                manager,
                message.reply_to_message.message_id,
            ),
        ).fetchone()
    if not row:
        raise SkipHandler()
    if len(message.text) > 160:
        return await render(
            message,
            "Слишком длинный ответ. Запусти действие заново и введи до 160 символов.",
            [],
            "adm:home",
            False,
        )
    if row[1] == "credit":
        try:
            uid, amount = credit_args(net.db, message.text)
        except ValueError as exc:
            return await render(
                message, str(exc), [[key("Повторить", "adm:credit")]], "adm:home", False
            )
        return await render(
            message,
            f"Начислить <b>{amount} S</b> пользователю <code>{uid}</code>?",
            [
                [
                    key("Подтвердить", f"adm:apply:{row[0]}"),
                    key("Отмена", f"adm:cancel:{row[0]}"),
                ]
            ],
            "adm:home",
            False,
        )
    await render(
        message,
        f"Подтверди /{row[1]} · {escape(message.text)}",
        [
            [
                key("Подтвердить", f"adm:apply:{row[0]}"),
                key("Отмена", f"adm:cancel:{row[0]}"),
            ]
        ],
        "adm:rent",
        False,
    )


@router.callback_query(F.data.startswith("adm:"))
async def navigate(call, net, manager, bot, username):
    if not owner_only(call, manager):
        return await call.answer("Нет доступа", show_alert=True)
    await call.answer()
    db = net.db
    msg = call.message
    _, action, *params = call.data.split(":")
    back = "adm:home"
    rows = []
    try:
        if action == "home":
            return await render(msg, *home(), None)
        if action == "stats":
            text = data.stats(net, manager)
        elif action == "friends":
            import referrals
            text, rows = referrals.admin_panel(db, params, key)
        elif action == "margin":
            text = data.margin(db)
            rows = [[key("Операции", "menu:finance")]]
        elif action == "prices":
            import pricing

            text = pricing.screen(db)
            rows = [[key("Изменить цену", "adm:tariff")]]
        elif action == "captcha":
            import captcha

            if params:
                with db:
                    db.execute(
                        "UPDATE gate_config SET enabled=?", (int(params[0]) == 1,)
                    )
            on = captcha.enabled(db)
            text = "Проверка новых пользователей · " + (
                "включена" if on else "выключена"
            )
            rows = [
                [key("Выключить" if on else "Включить", f"adm:captcha:{int(not on)}")]
            ]
        elif action == "rent":
            page = int(params[0]) if params else 0
            text, more = data.lots(db, page)
            nav = ([key("‹", f"adm:rent:{page - 1}")] if page else []) + (
                [key("›", f"adm:rent:{page + 1}")] if more else []
            )
            if nav:
                rows.append(nav)
            rows += [
                [
                    key("Синхронизировать", "adm:nftsync"),
                    key("Подбор лотов", "menu:stock"),
                ],
                [
                    key("Добавить NFT", "adm:nftadd"),
                    key("Изменить цену", "adm:nftprice"),
                ],
                [
                    key("Скрыть", "adm:nftremove"),
                    key("Открыть", "adm:nftopen"),
                ],
                [key("Заявки и видео", "adm:nftadmin")],
                [
                    key("Обработать заявку", "adm:nftjob"),
                    key("Наградить видео", "adm:videoaward"),
                ],
                [
                    key("Отключить", "adm:nftunlink"),
                ],
            ]
        elif action in examples:
            return await ask(msg, manager, db, action)
        elif action in ("apply", "cancel", "nftadmin", "nftsync", "nftreturn"):
            import club

            args = ""
            if params:
                with db:
                    row = db.execute(
                        "DELETE FROM admin_inputs WHERE id=? AND bot=? AND owner=? AND expires>unixepoch() RETURNING action,args",
                        (int(params[0]), mirrors.current.get(), manager),
                    ).fetchone()
                    if row and action == "apply" and row[0] == "credit":
                        uid, amount = credit_args(db, row[1] or "")
                        db.execute(
                            "INSERT INTO sol_points(ref,uid,delta) VALUES(?,?,?)",
                            (f"admin-credit:{int(params[0])}", uid, amount),
                        )
                if row and action == "apply" and row[0] == "credit":
                    return await render(
                        msg,
                        f"<b>Начислено {amount} S</b>\nID · <code>{uid}</code>\nБаланс · {club.balance(db, uid)} S",
                        [],
                        "adm:home",
                    )
                if action == "cancel" or not row:
                    return await render(msg, "Отменено или срок истёк.", [], "adm:rent")
                action, args = row
                if not args or action == "nftunlink" and args != "ДА":
                    raise ValueError()
                if action == "tariff":
                    import pricing

                    pricing.set_price(db, args)
                    return await render(msg, pricing.screen(db), [], "adm:prices")
                await render(
                    msg, "Подтверждение принято. Проверяю данные…", [], "adm:rent"
                )

            async def show_result(text, reply_markup=None):
                rows = reply_markup.inline_keyboard if reply_markup else []
                return await render(msg, escape(text), rows, "adm:rent")

            proxy = SimpleNamespace(
                from_user=call.from_user, answer=show_result, chat=msg.chat
            )
            return await club.commands(
                proxy,
                SimpleNamespace(command=action, args=args),
                net,
                manager,
                username,
                bot,
            )
        else:
            text = "Раздел пока недоступен."
        await render(msg, text, rows, back)
    except Exception as exc:
        logging.warning("Admin action failed %s", type(exc).__name__)
        await render(msg, "Не удалось выполнить действие. Проверь данные и статус.", [])
