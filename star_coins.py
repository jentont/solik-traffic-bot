"""One-time Solik coin purchases via Telegram Stars."""
import secrets
from aiogram import F, Router
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice

router = Router()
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
    if stars not in PACKS:
        raise ValueError("Invalid Stars pack")
    ref = PREFIX + secrets.token_urlsafe(18)
    with db:
        db.execute("INSERT INTO sol_star_orders(ref,bot,uid,stars,coins) VALUES(?,?,?,?,?)",
                   (ref, bot, uid, stars, stars * RATE))
    return ref


@router.callback_query(F.data.startswith("solstars:"))
async def choose(call, bot, net, sponsor_bot=None):
    if sponsor_bot or not call.message or call.message.chat.id != call.from_user.id:
        return await call.answer("Пополнение в @SolikStarsBot", show_alert=True)
    value = call.data.split(":", 1)[1]
    if value == "open":
        await call.answer()
        buttons = [InlineKeyboardButton(text=f"{n} ⭐ · {n*RATE:,} S".replace(",", " "),
                                        callback_data=f"solstars:{n}") for n in PACKS]
        rows = [buttons[i:i+2] for i in range(0,len(buttons),2)]
        rows.append([InlineKeyboardButton(text="В меню", callback_data="menu:home")])
        return await call.message.answer(
            "Пополнить баланс S\n\n1 ⭐ = 250 S. Выбери пакет и подтверди разовый платёж в Telegram. "
            "S можно тратить в Solutions. Поддержка /paysupport",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    if value not in {str(n) for n in PACKS}:
        return await call.answer("Открой пополнение заново.", show_alert=True)
    await call.answer()
    amount = int(value)
    uid = call.from_user.id
    ref = order(net.db, bot.id, uid, amount)
    await bot.send_invoice(chat_id=uid, title=f"Solutions · {amount*RATE} S",
        description=f"Пополнение на {amount*RATE} S. 1 ⭐ = 250 S. Поддержка /paysupport",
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
