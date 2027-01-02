import finance
import club
import market_vault
import leased
from icons import coin
import contests
import checkout
import availability
import connections
import rewards
import headquarters as hq
from cards import show_card


def banner(page):
    if page in ("home", "profile", "helpdesk"):
        return "blue-help" if page == "helpdesk" else "blue-" + page
    if (
        page in ("stars", "balance", "topup", "topup_help")
        or page.startswith("st:")
    ):
        return "stars"
    if page in ("gifts", "pick_bear", "pick_heart", "buy_bear", "buy_heart"):
        return "gifts"
    if hq.is_panel(page):
        return "panel"
    if page in ("helpdesk", "terms"):
        return "services"
    if page in ("prizes", "orders", "services"):
        return page
    if page in ("events", "rules") or page.startswith("event_"):
        return "events"
    return "solik"


from html import escape
from icons import rich
from icons import premium_button
from operations import staff, schedule, stamp

ITEMS = {
    "s50": "50 звёзд",
    "s100": "100 звёзд",
    "s500": "500 звёзд",
    "bear": "Мишка",
    "heart": "Сердце",
}
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
import time
from aiogram import F, Router
from aiogram.types import (
    InlineKeyboardMarkup,
    CallbackQuery,
    Message,
)
from games import guess, prizes

router = Router()


def link(label, name):
    return premium_button(text=label, url="https://t.me/" + name)


def menu(page, net, uid, username, owner=0, name="друг"):
    def key(label, tab):
        return premium_button(text=label, callback_data="menu:" + tab)

    if availability.FREE_ONLY and page in {"stars","balance","topup","topup_help","gifts"}:
        page="services"
    rows = []
    db = net.db
    enabled = bool(db.execute("SELECT 1 FROM alerts WHERE uid=?", (uid,)).fetchone())
    if page == "home":
        greeting = escape(name.rstrip())
        if not greeting.endswith(("!", "?", ".", "…")):
            greeting += "!"
        text = (
            f"{rich('star', '⭐')} <b>Привет, {greeting}</b>\n\n"
            f"Твой баланс: <b>{club.points(club.balance(db, uid))} {coin()}</b>\n"
            "<blockquote>Выбери NFT-подарок на 24 часа.\nПодписка на канал спонсора · +500 S</blockquote>"
        )
        rows = [
            [club.key("БЕСПЛАТНО НФТ","free").model_copy(update={"style":"success"})],
            [club.key("Мои NFT","mine"),club.key("Заработать S","earn")],
            [premium_button(text="Спонсоры",callback_data="sp:list"),key("Профиль","profile")],
            [club.key("Пригласить друга","share"),key("Помощь","helpdesk")],
        ]
        if staff(db, uid, owner):
            rows.append(
                [premium_button(text="Панель владельца",callback_data="adm:home") if uid==owner else key("Команда","panel")]
            )
    elif page == "profile":
        text = f"{rich('person','👤')} <b>{escape(name)}</b>\n<blockquote>Баланс · {club.points(club.balance(db, uid))} S</blockquote>"
        rows = [
            [key("Мои призы","prizes"), key("Мои заявки","orders")],
            [premium_button(text="Мои обращения",callback_data="tk:mine")],
            [key("Правила и возвраты","terms")],
        ]
    elif hq.is_panel(page):
        text, rows = hq.screen(page, db, uid, owner, key)
    elif page == "terms":
        text = (
            "Правила и возвраты · Solutions\n\n"
            "Аренда NFT-подарков действует 24 часа. Стоимость в S указана перед подтверждением. При отмене заявки резерв вернётся на баланс.\n\n"
            "По прошлым заказам через Fragment или Telegram Premium напиши /paysupport и номер заказа.\n"
            "Если номера нет, укажи дату, сумму и товар. Поддержка сверит оплату и выдачу "
            "и сообщит о решении и сроках возврата в этом чате. Не отправляй пароли, коды и данные карты."
        )
        rows = [[key("Мои заявки", "orders"), key("Поддержка", "helpdesk")]]
    elif page == "stars":
        text = "Кому отправить звёзды?\n\nВыбери свой аккаунт или укажи @username другого человека."
        rows = [
            [key("Себе", "st:me"), key("Другому", "st:other")],
            [key("Мои заявки", "orders")],
            [key("Правила и возвраты", "terms")],
        ]
        if checkout.sandbox():
            text += "\n\nДемо · реальные платежи и выдача отключены."
            rows.insert(0, [key("Тестовый баланс", "balance")])
        else:
            text = "Звёзды Telegram\n\nСебе — открой пополнение личного баланса в Telegram. Пакеты и цену покажет Telegram.\n\nДругому — оставь заявку по @username. Менеджер согласует цену до оплаты."
            rows[0][0] = key("Себе", "topup")
            rows.insert(1, [key("Заявка на свой аккаунт", "st:me")])
    elif page in ("topup", "topup_help") and not checkout.sandbox():
        text = (
            "Пополнить свой баланс\n\nВыбери, сколько звёзд должно быть на балансе. Telegram учтёт остаток и предложит пакеты. Проверь количество и цену перед оплатой.\n\n"
            "Если окно не открылось, перейди в Настройки → Мои звёзды → Пополнить баланс.\n\nПокупку обрабатывает Telegram. В заявках Solutions она не появится."
        )
        if page == "topup":
            rows = [
                [
                    premium_button(text=str(n), url=f"tg://stars_topup?balance={n}")
                    for n in checkout.choices[i : i + 3]
                ]
                for i in (0, 3)
            ]
        else:
            text = "Пополнение через настройки Telegram\n\nОткрой свой профиль → Настройки → Мои звёзды → Пополнить баланс. Выбери пакет и проверь сумму перед оплатой.\n\nЕсли нужного пакета нет, можно оставить заявку менеджеру."
        rows.extend(
            [
                [key("Заявка на свой аккаунт", "st:me")],
                [key("К выбору получателя", "stars")],
            ]
        )
    elif page == "balance" and checkout.sandbox():
        text, rows = checkout.wallet(db, uid, key)
    elif page == "gifts":
        text = "Подарки Telegram\n\nЗаявка на свой @username. Цену согласуем отдельно."
        rows = [[key(ITEMS[sku], "pick_" + sku)] for sku in ("bear", "heart")]
        rows.append([key("Мои заявки", "orders")])
    elif page == "helpdesk":
        text = rich("support","🎧")+" <b>Поддержка Solutions</b>\n<blockquote>Создай тикет. Ответ придёт сюда. Не отправляй пароли и коды.</blockquote>"
        rows = [[premium_button(text="Создать тикет",callback_data="tk:new"),premium_button(text="Мои обращения",callback_data="tk:mine")],[key("Инфо","terms"),key("Мои заявки","orders")]]
    elif page == "orders":
        text = "Последние заявки\n" + "\n".join(
            f"№{i} · {item} → {dest} · {state}"
            for i, item, dest, state in db.execute(
                "SELECT id,item,recipient,state FROM requests WHERE uid=? ORDER BY id DESC LIMIT 8",
                (uid,),
            )
        )
    elif page == "rules":
        text = (
            "Конкурсы Solutions\n\n"
            + "\n\n".join(
                f"{name} · {contests.RULES[k]}" for k, name in contests.NAMES.items()
            )
            + "\n\nУчастие бесплатное. Приз в S указан в каждом раунде. Он сразу попадёт на баланс победителя. Раунд длится 3 минуты, кроме итогов недели. Правки не учитываются."
        )
        rows = [[key("К раздачам", "events"), key("Мои призы", "prizes")]]
    elif page == "events":
        text = "Конкурсы Solutions\n\nУгадай слово, Кубики, Реакция, Ребус, Угадай число, Поймай Solutions и Топ активности.\n\nПобедитель получает S на баланс автоматически. Цены за 24 часа смотри в каталоге NFT."
        rows = []
        for gid, name, prompt, price, kind, amount in db.execute(
            """
            SELECT g.id,c.name,g.prompt,r.price,g.kind,g.prize_s FROM games g JOIN chats c ON c.id=g.chat
            LEFT JOIN rewards r ON r.game=g.id WHERE c.active AND c.name IS NOT NULL
            AND g.prompt>0 AND g.winner IS NULL AND g.deadline>? ORDER BY g.deadline LIMIT 6
        """,
            (time.time(),),
        ):
            prize = (
                f"{club.points(amount)} S"
                if amount
                else f"подарок за {price} ⭐"
                if price
                else "промокод"
            )
            rows.append(
                [link(f"{contests.NAMES[kind]} №{gid} · {prize}", f"{name}/{prompt}")]
            )
        text += "\n\nОткрытые раунды ↓" if rows else "\n\nСейчас нет открытых раундов."
        slots = schedule(db)
        if slots:
            text += "\nБлижайшие раздачи на 7 дней · МСК"
        rows += [
            [link(f"№{i} · {stamp(at)} · {title}", name)]
            for i, c, at, title, name in slots
        ]
        rows += [
            [key(f"№{i} · {body[:40]}", f"event_{i}")]
            for i, body in db.execute(
                "SELECT DISTINCT e.id,e.body FROM events e JOIN posts p ON p.event=e.id WHERE e.until>? AND p.sent=1 ORDER BY e.until LIMIT 8",
                (time.time(),),
            )
        ]
        if not rows:
            text += "\nРасписание появится здесь."
        rows.append([key("Как играть?", "rules"), key("Обновить", "events")])
        rows.append(
            [
                key(
                    "Отключить напоминания" if enabled else "Напомнить за 10 минут",
                    "off" if enabled else "on",
                )
            ]
        )
    elif page == "prizes":
        text = f"Мои призы\nБаланс · {club.points(club.balance(db, uid))} S"
        wins = db.execute(
            """SELECT g.id,g.kind,p.delta FROM games g JOIN sol_points p
            ON p.ref='game:'||g.id WHERE g.winner=? AND p.uid=? ORDER BY p.at DESC,g.id DESC LIMIT 8""",
            (uid, uid),
        ).fetchall()
        if wins:
            text += "\n\nПоследние победы\n" + "\n".join(
                f"{contests.NAMES[kind]} №{gid} · +{club.points(delta)} S"
                for gid, kind, delta in wins
            )
        else:
            text += "\n\nВыигрывай в играх и копи S на аренду NFT."
        text += "\n\nАренда за S действует 24 часа."
        gifts = [
            f"№{gid} · {price} ⭐ · {rewards.labels[state]}"
            for gid, price, state in db.execute(
                "SELECT game,price,state FROM rewards JOIN games ON game=id WHERE winner=? AND prize_s IS NULL ORDER BY game DESC LIMIT 5",
                (uid,),
            )
        ]
        if gifts:
            text += "\n\nПодарки Telegram\n" + "\n".join(gifts)
        codes = prizes(net.db, uid)
        if codes:
            text += "\n\nПромокоды на эмодзи\n" + "\n".join(codes)
        rows = [
            [club.key("Арендовать за S", "list", primary=True)],
            [key("Профиль","profile")],
        ]
    else:
        text = "Бесплатная аренда · 24 часа за S"
        rows = [
            [club.key("Бесплатные NFT", "free")],
            [club.key("Заработать S", "earn"), club.key("Мои NFT", "mine")],
            [key("Правила и возвраты", "terms"), key("Поддержка", "helpdesk")],
        ]
    if page in ("home", "profile") and (username or "").lower() == "solikstarsbot":
        rows.insert(2 if page == "home" else 0, [premium_button(text="Пополнить S за ⭐", callback_data="solstars:open")])
    if uid==owner and page=="connections":rows.append([premium_button(text="Зеркала",callback_data="child:list")])
    if uid==owner and hq.is_panel(page):
        rows.append([premium_button(text="Назад",callback_data="menu:panel" if page!="panel" else "adm:home"),premium_button(text="В админку",callback_data="adm:home")])
    if page != "home":
        rows.append([key("В меню", "home")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("menu:"), F.message.chat.type == "private")
async def navigate(call: CallbackQuery, net, username, bot, manager):
    club._searches.pop(call.from_user.id,None)
    page = call.data[5:]
    if page in ("rules","events","on"):page="home"
    if availability.FREE_ONLY and (page.startswith(("st:", "pick_", "buy_")) or page in {"stars","balance","topup","topup_help","gifts"}):
        return await call.answer(availability.NOTICE, show_alert=True)
    uid = call.from_user.id
    if page == "stock" or page.startswith("stock:"):
        if uid != manager or call.message.chat.type != "private":
            return await call.answer("Доступ закрыт.", show_alert=True)
        import stock
        await call.answer("Ищу лоты на 30 дней…" if page.startswith("stock:scan:") else None)
        return stock.launch(net.db, uid, page, call.message)
    # Retired buttons from messages sent before the menu change.
    if page.split(":")[0] in {
        "partner", "partners", "newpartner", "unpartner", "cabinet", "myslots", "mytraffic",
        "mirrors", "mirror", "rate", "grant", "revoke", "rotation", "approve", "recruit",
        "leads", "scout", "leadok", "leadno", "credit", "paid", "pick_week", "buy_week",
        "rates", "payroll", "earnings", "settle", "receipts", "confirmlead",
    }:
        page = "home"
    if not page.startswith("st:") and not (
        checkout.sandbox() and (page == "balance" or page.startswith("sim:"))
    ):
        checkout.clear(net.db, uid)
    if page.startswith("voidentry:"):
        try:
            finance.void(net.db, uid, manager, int(page.partition(":")[2]))
        except (ValueError, OverflowError) as exc:
            return await call.answer(str(exc)[:160], show_alert=True)
        page = "finance"
    if page in ("sendkey:main","sendkey:backup","marketopen","marketkey","marketsync"):
        if uid != manager or call.message.chat.id != uid:
            return await call.answer("Нет доступа", show_alert=True)
        await call.answer()
        if page.startswith("sendkey:"):
            return await market_vault.prompt(call.message,net.db,uid,manager,page.split(":")[1])
        if page == "marketkey":
            return await market_vault.prompt(call.message, net.db, uid, manager)
        try:
            await leased.sync(net.db)
            if page=="marketopen":
                return await call.message.answer(await leased.open_all(net.db,uid))
        except ValueError:
            return await call.message.answer(
                "Не удалось обновить аренды. Проверь подключение сервиса аренды."
            )
        return await call.message.answer(leased.report(net.db))
    if page.startswith("connect:"):
        try:
            await connections.select_slot(net.db, uid, manager, page.partition(":")[2])
        except ValueError as exc:
            return await call.answer(str(exc), show_alert=True)
        page = "sendcfg"
    if page.startswith("sim:"):
        try:
            checkout.deposit(net.db, uid, page)
        except ValueError:
            return await call.answer("Демонстрация недоступна", show_alert=True)
        page = "balance"
    if page.startswith("do:"):
        try:
            _, action, num = page.split(":")
            page = hq.apply(net.db, uid, manager, action, int(num))
        except (ValueError, OverflowError):
            return await call.answer(
                "Действие недоступно или уже выполнено", show_alert=True
            )
    if page in ("on", "off"):
        with net.db:
            if page == "on":
                net.db.execute(
                    "INSERT OR IGNORE INTO alerts VALUES(?,?)", (uid, time.time())
                )
            else:
                net.db.execute("DELETE FROM alerts WHERE uid=?", (uid,))
        page = "profile"
    if page.startswith("st:"):
        try:
            text, result = checkout.choose(net.db, uid, call.from_user.username, page)
        except ValueError as exc:
            return await call.answer(str(exc), show_alert=True)
        if isinstance(result, InlineKeyboardMarkup):
            keyboard = result
        else:
            if result:
                try:
                    await bot.send_message(manager, result)
                except TelegramAPIError:
                    pass
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [premium_button(text="Мои заявки", callback_data="menu:orders")],
                    [premium_button(text="В меню", callback_data="menu:home")],
                ]
            )
    elif page.startswith(("pick_", "buy_")):
        sku = page.split("_", 1)[1]
        if sku.startswith("s"):
            return await call.answer("Открой покупку заново", show_alert=True)
        label = ITEMS.get(sku)
        if not label or not call.from_user.username:
            return await call.answer(
                "Укажите username в настройках Telegram.", show_alert=True
            )
        dest = "@" + call.from_user.username
        if page.startswith("pick_"):
            text = f"{label} · {dest}\n\nОтправить заявку владельцу Solutions? Он получит ваш ID и имя пользователя. Оплаты сейчас нет."
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        premium_button(
                            text="Отправить заявку", callback_data="menu:buy_" + sku
                        )
                    ],
                    [premium_button(text="Отмена", callback_data="menu:home")],
                ]
            )
        else:
            with net.db:
                row = net.db.execute(
                    "INSERT OR IGNORE INTO requests(uid,item,recipient) VALUES(?,?,?)",
                    (uid, label, dest),
                )
            if row.rowcount:
                try:
                    await bot.send_message(
                        manager,
                        f"Новая заявка №{row.lastrowid} · {label}\n{dest} · ID {uid}\n/start → Панель владельца → Заявки",
                    )
                except TelegramAPIError:
                    pass
            text = "Заявка сохранена" if row.rowcount else "Такая заявка уже есть"
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [premium_button(text="Мои заявки", callback_data="menu:orders")],
                    [premium_button(text="В меню", callback_data="menu:home")],
                ]
            )
    elif page.startswith("event_"):
        try:
            event = net.event(int(page[6:]))
            url = await destination(bot, event)
        except (ValueError, TelegramAPIError):
            await call.answer("Событие недоступно")
            return
        text = event["body"]
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [premium_button(text="Открыть чат", url=url)],
                [premium_button(text="К событиям", callback_data="menu:events")],
            ]
        )
    else:
        text, keyboard = menu(
            page, net, call.from_user.id, username, manager, call.from_user.first_name
        )
    mode = (
        "HTML"
        if page in ("home","profile","helpdesk")
        or hq.is_panel(page)
        else None
    )
    if call.data.startswith("menu:connect:"):
        await call.answer(
            "Отключено" if call.data.endswith(":off") else "Токен проверен и выбран"
        )
    else:
        await call.answer()
    if hq.is_panel(page) and not (call.message.photo or call.message.animation):
        from admin import render
        return await render(call.message,text,keyboard.inline_keyboard,None)
    try:
        return await show_card(
            call.message, banner(page), text, keyboard, mode, edit=True
        )
    except TelegramBadRequest:
        if page != "topup":
            raise
        text, keyboard = menu("topup_help", net, uid, username, manager)
        return await show_card(call.message, "stars", text, keyboard, edit=True)


@router.message(F.chat.type.in_({"group", "supergroup"}), F.reply_to_message, F.text)
async def answer(message: Message, net, username, manager):
    user = message.from_user
    if (
        not user
        or user.is_bot
        or staff(net.db, user.id, manager)
        or message.sender_chat
        or message.forward_origin
    ):
        return
    if guess(
        net.db,
        message.chat.id,
        message.reply_to_message.message_id,
        user.id,
        message.message_id,
        message.text,
    ):
        gid = net.db.execute(
            "SELECT id FROM games WHERE chat=? AND prompt=? AND winner=?",
            (message.chat.id, message.reply_to_message.message_id, user.id),
        ).fetchone()[0]
        await message.reply(
            "🏆 Верно! " + contests.result(net.db, gid),
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[link("Мои призы", username + "?start=prizes")]]
            ),
        )


async def destination(bot, event):
    chat = await bot.get_chat(event["target"])
    if not chat.username or chat.username != event["name"]:
        raise ValueError("Адрес чата изменился. Менеджеру нужно проверить кампанию.")
    return "https://t.me/" + chat.username
