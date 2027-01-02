"""One-time Solik coin purchases via Telegram Stars."""
import secrets
from aiogram import F, Router
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice

import time
import re
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.dispatcher.event.bases import SkipHandler
from cards import show_card
from icons import coin, premium_button, rich


router = Router()
MAX_STARS = 10000
RATE = 250
PACKS = (1, 4, 8, 12, 30, 40, 60, 80)
PREFIX = "sols1_"


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sol_star_orders(
        ref TEXT PRIMARY KEY, bot INTEGER NOT NULL, uid INTEGER NOT NULL,
        stars INTEGER NOT NULL, coins INTEGER NOT NULL,
        created INTEGER NOT NULL DEFAULT(unixepoch()), checkout TEXT UNIQUE,
        charge TEXT UNIQUE, paid INTEGER, refunded INTEGER)""")


def order(db, bot, uid, stars):
    if type(stars) is not int or not 1 <= stars <= MAX_STARS:
        raise ValueError("Invalid Stars pack")
    ref = PREFIX + secrets.token_urlsafe(18)
    with db:
        db.execute("INSERT INTO sol_star_orders(ref,bot,uid,stars,coins) VALUES(?,?,?,?,?)",
                   (ref, bot, uid, stars, stars * RATE))
    return ref


class TopUp(StatesGroup):
    amount = State()


async def leave_amount(handler, event, data):
    state = data.get("state")
    if state and data.get("raw_state") == TopUp.amount.state:
        await state.clear()
    return await handler(event, data)


def fmt(n):
    return f"{n:,}".replace(",", " ")


def button(text, target, style=None):
    return premium_button(text=text, callback_data=target).model_copy(update={"style": style})


async def screen(message, text, rows, edit=True):
    return await show_card(message, "solutions-topup", text,
        InlineKeyboardMarkup(inline_keyboard=rows), "HTML", edit=edit)


async def preview(message, stars, edit):
    total = fmt(stars * RATE)
    text = (f"<b>Пополнить {coin()}</b>\n\n"
            f"К оплате  <b>{fmt(stars)}</b> {rich('star','⭐')}\n"
            f"На баланс  <b>+{total} S</b>\n\n"
            "Разовый платёж. Подтверди его в Telegram.\nПоддержка /paysupport")
    return await screen(message, text, [
        [button(f"Пополнить · {total} S", f"solstars:pay:{stars}", "success")],
        [button("Изменить количество", "solstars:custom", "primary")],
        [button("Назад", "solstars:open"), button("В меню", "menu:home")],
    ], edit=edit)


@router.message(TopUp.amount, F.chat.type == "private", F.text)
async def custom(message, state: FSMContext):
    raw = message.text.strip()
    if raw.startswith("/") or time.time() > (await state.get_data()).get("deadline", 0):
        await state.clear()
        if raw == "/cancel":
            return await message.answer("Ввод отменён.")
        raise SkipHandler()
    if not valid(raw):
        return await message.answer("Введи целое число звёзд от 1 до 10 000. Например, 12.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Отмена", callback_data="solstars:open")]]))
    await state.clear()
    return await preview(message, int(raw), False)


def valid(raw):
    return bool(re.fullmatch(r"[1-9][0-9]{0,4}", raw)) and int(raw) <= MAX_STARS


@router.callback_query(F.data.startswith("solstars:"))
async def choose(call, bot, net, sponsor_bot=None, state: FSMContext = None):
    if sponsor_bot or not call.message or call.message.chat.id != call.from_user.id:
        return await call.answer("Пополнение в @SolikStarsBot", show_alert=True)
    value = call.data.split(":", 1)[1]
    uid = call.from_user.id
    if value == "open":
        import club
        await call.answer()
        buttons = [InlineKeyboardButton(text=f"{n} ⭐  ·  {fmt(n*RATE)} S",
                                        callback_data=f"solstars:{n}") for n in PACKS]
        rows = [buttons[i:i+2] for i in range(0,len(buttons),2)]
        rows += [[button("Своё количество", "solstars:custom", "primary")],
                 [button("В меню", "menu:home")]]
        text = (f"<b>Пополнить {coin()}</b>\n\n"
                f"Баланс  <b>{fmt(club.balance(net.db,uid))} S</b>\n"
                f"Курс  <b>1</b> {rich('star','⭐')} = <b>{RATE} S</b>\n\n"
                "Выбери пакет или введи своё количество звёзд.")
        return await screen(call.message, text, rows)
    if value == "custom":
        await call.answer()
        await screen(call.message,
            f"<b>Своё количество</b> {rich('star','⭐')}\n\n"
            "Отправь число звёзд от 1 до 10 000.\n"
            f"Например, <b>12</b> ⭐ = <b>3 000</b> {coin()}\n\n"
            "Перед оплатой покажем итоговую сумму.",
            [[button("Назад", "solstars:open"), button("В меню", "menu:home")]])
        await state.set_data({"deadline":time.time()+600})
        await state.set_state(TopUp.amount)
        return
    if value in {str(n) for n in PACKS}:
        await call.answer()
        return await preview(call.message, int(value), True)
    if not value.startswith("pay:") or not valid(value[4:]):
        return await call.answer("Открой пополнение заново.", show_alert=True)
    await call.answer()
    amount = int(value[4:])
    ref = order(net.db, bot.id, uid, amount)
    await bot.send_invoice(chat_id=uid, title=f"Solutions · {fmt(amount*RATE)} S",
        description=f"Пополнение на {fmt(amount*RATE)} S. 1 ⭐ = {RATE} S. Поддержка /paysupport",
        payload=ref, provider_token="", currency="XTR", start_parameter="solikcoins",
        prices=[LabeledPrice(label="Монеты S", amount=amount)])


@router.pre_checkout_query(F.invoice_payload.startswith(PREFIX))
async def verify(pre_checkout_query, net, bot):
    q = pre_checkout_query
    ok = False
    if q.currency == "XTR":
        with net.db as db:
            ok = bool(db.execute("""UPDATE sol_star_orders SET checkout=?
                WHERE ref=? AND bot=? AND uid=? AND stars=? AND coins=stars*?
                AND created>unixepoch()-900 AND (checkout IS NULL OR checkout=?)
                AND charge IS NULL""", (q.id,q.invoice_payload,bot.id,q.from_user.id,
                                        q.total_amount,RATE,q.id)).rowcount)
    await q.answer(ok=ok, error_message=None if ok else "Счёт недоступен. Создай новый в меню.")


def settle(db, bot, uid, payment, refund=False):
    charge = payment.telegram_payment_charge_id
    if payment.currency != "XTR" or not charge:
        return None
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT coins,charge,refunded FROM sol_star_orders
            WHERE ref=? AND bot=? AND uid=? AND stars=? AND checkout IS NOT NULL""",
            (payment.invoice_payload,bot,uid,payment.total_amount)).fetchone()
        if not row:
            return None
        coins, previous, refunded = row
        if previous and previous != charge:
            return None
        if refunded is not None or (previous and not refund):
            return 0
        if refund:
            db.execute("UPDATE sol_star_orders SET refunded=unixepoch(),charge=? WHERE ref=?",
                       (charge,payment.invoice_payload))
            if not previous:
                return 0
            coins = -coins
        else:
            if not db.execute("""UPDATE OR IGNORE sol_star_orders SET charge=?,paid=unixepoch()
                              WHERE ref=?""",(charge,payment.invoice_payload)).rowcount:
                return None
        key = ("stars-refund:" if refund else "stars:") + payment.invoice_payload
        db.execute("INSERT INTO sol_points(ref,uid,delta) VALUES(?,?,?)",(key,uid,coins))
        return coins


async def receipts(handler, event, data):
    # Process Telegram service messages before captcha and subscription gates.
    refund = getattr(event, "refunded_payment", None)
    p = event.successful_payment or refund
    if not p or not p.invoice_payload.startswith(PREFIX) or event.chat.type != "private":
        return await handler(event, data)
    import club
    db = data["net"].db
    uid = event.chat.id
    delta = settle(db, data["bot"].id, uid, p, bool(refund))
    if delta is None:
        await data["bot"].send_message(data["manager"], f"Сверить платёж S · {uid} · {p.invoice_payload}")
        return await event.answer("Нужна сверка платежа. Напиши /paysupport")
    if delta:
        label = "Возврат" if refund else "Пополнение"
        await event.answer(f"{label} · {delta:+} S\nБаланс · {club.points(club.balance(db,uid))} S")
