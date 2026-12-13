"""Покупатель идентифицируется по Telegram ID, получатель — по проверенному формату имени."""

import os
import re
import secrets
import time
from pathlib import Path
from aiogram import Router, F
from aiogram.types import InlineKeyboardMarkup, FSInputFile
from icons import premium_button

router = Router()
choices = (50, 100, 250, 500, 1000, 2500)


def recipient(value):
    value = value.strip()
    if not re.fullmatch(r"@[a-zA-Z][a-zA-Z0-9_]{3,30}[a-zA-Z0-9]", value):
        raise ValueError("Пришли один @username, например @solik_demo.")
    return value.lower()


def quantity(value):
    if not re.fullmatch("[0-9]{2,6}", value.strip()) or not 50 <= int(value) <= 100000:
        raise ValueError("Введи целое число от 50 до 100 000.")
    return int(value)


def clear(db, uid):
    with db:
        db.execute("DELETE FROM checkout WHERE uid=?", (uid,))


def current(db, uid):
    return db.execute(
        "SELECT * FROM checkout WHERE uid=? AND expires>?", (uid, time.time())
    ).fetchone()


def screen(db, uid, stage, dest="", amount=0):
    token = secrets.token_hex(6)

    def key(label, action):
        return premium_button(
            text=label, callback_data="menu:st:" + token + ":" + action
        )

    rows = []
    if stage == "friend":
        text = "Кому отправить звёзды?\n\nПришли @username получателя одним сообщением."
    elif stage == "amount":
        text = f"Получатель · {dest}\n\nСколько звёзд отправить? Выбери пакет или напиши своё число от 50 до 100 000."
        rows = [[key(str(n), str(n)) for n in choices[i : i + 3]] for i in (0, 3)]
    else:
        text = f"Проверь заявку\n\nПолучатель · {dest}\nЗвёзды · {amount:,}\n\nПроверь ник вручную. Менеджер получит твой ID и свяжется для согласования цены. Деньги сейчас не списываются.".replace(
            ",", " "
        )
        rows = [
            [key("Отправить заявку", "submit")],
            [key("Изменить количество", "amount")],
        ]
    if sandbox():
        if stage == "confirm":
            text = f"Демо · {dest}\nЗвёзды · {amount}\nК списанию · {amount} тестовых единиц\nБаланс · {balance(db, uid)}\nРеальных списаний и выдачи нет."
            rows[0] = (
                [key("Тестовая покупка", "simulate")]
                if balance(db, uid) >= amount
                else [
                    premium_button(
                        text="Пополнить тестовый баланс", callback_data="menu:balance"
                    )
                ]
            )
        else:
            text = "Демо · без оплаты и выдачи\n" + text
    rows.extend(
        [
            [
                premium_button(
                    text="Сменить получателя" if dest else "Назад",
                    callback_data="menu:stars",
                )
            ],
            [premium_button(text="Отмена", callback_data="menu:home")],
        ]
    )
    with db:
        db.execute(
            "INSERT OR REPLACE INTO checkout VALUES(?,?,?,?,?,?)",
            (uid, token, stage, dest, amount, time.time() + 900),
        )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def choose(db, uid, username, page):
    if page == "st:me":
        if not username:
            raise ValueError(
                "Добавь @username в настройках Telegram или выбери другого получателя."
            )
        return screen(db, uid, "amount", recipient("@" + username))
    if page == "st:other":
        return screen(db, uid, "friend")
    r = current(db, uid)
    _, token, action = page.split(":")
    if not r or token != r["token"]:
        raise ValueError("Заявка устарела. Открой «Купить звёзды» заново.")
    dest = r["dest"]
    if r["stage"] == "amount":
        return screen(db, uid, "confirm", dest, quantity(action))
    if r["stage"] == "confirm" and action == "amount":
        return screen(db, uid, "amount", dest)
    if sandbox() and action == "resume" and r["stage"] == "confirm":
        return screen(db, uid, "confirm", dest, r["amount"])
    if sandbox() and action == "simulate" and r["stage"] == "confirm":
        return spend(db, uid, r)
    if sandbox() or r["stage"] != "confirm" or action != "submit":
        raise ValueError("Открой покупку заново.")
    label = f"{r['amount']} ⭐ Telegram Stars"
    with db:
        db.execute("DELETE FROM checkout WHERE uid=?", (uid,))
        existing = db.execute(
            "SELECT id FROM requests WHERE uid=? AND item=? AND recipient=? COLLATE NOCASE AND state='ожидает'",
            (uid, label, dest),
        ).fetchone()
        if existing:
            return f"Заявка №{existing[0]} уже ожидает ответа.", None
        oid = db.execute(
            "INSERT INTO requests(uid,item,recipient) VALUES(?,?,?)", (uid, label, dest)
        ).lastrowid
    return (
        f"Заявка №{oid} сохранена.\n{label} → {dest}",
        f"Заявка №{oid} · {label}\nПокупатель · {('@' + username) if username else 'без username'} · ID {uid}\nПолучатель · {dest}",
    )


def waiting(message, net):
    r = current(net.db, message.from_user.id)
    return bool(r and r["stage"] in ("amount", "friend"))


@router.message(F.chat.type == "private", F.text, ~F.text.startswith("/"), waiting)
async def receive(message, net):
    uid = message.from_user.id
    r = current(net.db, uid)
    if not r:
        return
    try:
        if r["stage"] == "friend":
            text, kb = screen(net.db, uid, "amount", recipient(message.text))
        else:
            text, kb = screen(net.db, uid, "confirm", r["dest"], quantity(message.text))
    except ValueError as exc:
        return await message.answer(str(exc))
    await message.answer_photo(
        FSInputFile(Path(__file__).with_name("stars.png")),
        caption=text,
        reply_markup=kb,
    )


def sandbox():
    return os.getenv("SOLIK_DEMO") == "1"


def balance(db, uid):
    return db.execute(
        "SELECT coalesce(sum(delta),0) FROM simulation WHERE uid=?", (uid,)
    ).fetchone()[0]


def wallet(db, uid, key):
    text = f"Демо · {balance(db, uid)} тестовых единиц\n\nВыбери имитацию пополнения на 500 единиц. Настоящие деньги и звёзды не используются."
    for delta, detail in db.execute(
        "SELECT delta,detail FROM simulation WHERE uid=? ORDER BY rowid DESC LIMIT 6",
        (uid,),
    ):
        text += f"\n{delta:+} · {detail}"
    draft = current(db, uid)
    resume = draft and draft["stage"] == "confirm"
    token = secrets.token_hex(8)
    return text, [
        [key(name, f"sim:{token}:{source}") for source, name in SOURCES.items()],
        [
            key("Вернуться к заказу", f"st:{draft['token']}:resume")
            if resume
            else key("Купить звёзды", "stars")
        ],
    ]


SOURCES = {"ton": "TON", "send": "@send", "rub": "Рубли"}


def deposit(db, uid, page):
    _, ref, source = page.split(":")
    if not sandbox() or source not in SOURCES or not re.fullmatch("[a-f0-9]{16}", ref):
        raise ValueError("Тестовый режим отключён.")
    with db:
        db.execute(
            "INSERT OR IGNORE INTO simulation(uid,ref,delta,detail) VALUES(?,?,500,?)",
            (uid, f"in:{uid}:{ref}", SOURCES[source]),
        )


def spend(db, uid, r):
    if not sandbox():
        raise ValueError("Демо отключено.")
    amount = r["amount"]
    detail = f"{amount} тестовых ⭐ → {r['dest']}"
    with db:
        row = db.execute(
            """INSERT OR IGNORE INTO simulation(uid,ref,delta,detail)
        SELECT uid,'out:'||token,-amount,? FROM checkout
        WHERE uid=? AND token=? AND stage='confirm' AND expires>unixepoch() AND amount>0
        AND amount<=(SELECT coalesce(sum(delta),0) FROM simulation WHERE uid=?)""",
            (detail, uid, r["token"], uid),
        )
        if not row.rowcount:
            raise ValueError(
                "Недостаточно средств или заказ устарел. Открой тестовый баланс."
            )
        db.execute("DELETE FROM checkout WHERE uid=?", (uid,))
    return (
        f"Демо · {detail}\nОстаток · {balance(db, uid)}\nРеальные звёзды не отправлялись.",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [premium_button(text="Тестовый баланс", callback_data="menu:balance")],
                [premium_button(text="В меню", callback_data="menu:home")],
            ]
        ),
    )
