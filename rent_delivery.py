"""Single consumer. Commit the spending intent before broadcasting, never retry a send."""

import asyncio, os, logging, time
from contextlib import suppress
from storefront.ledger import nano
import connections, leased, market_vault


def slug(o):
    record = leased.parse_item(dict(nft_name=o.name, nft_address=o.address, end_time=1))
    return record[0] if record and not record[0].startswith("@") else None


def budget(db, amount):
    spent = db.execute(
        "SELECT coalesce(sum(amount),0) FROM rent_spend WHERE ts>=unixepoch()-86400"
    ).fetchone()[0]
    if amount > nano(os.environ["RENT_MAX_TON"]) or amount + spent > nano(
        os.environ["RENT_DAILY_TON"]
    ):
        raise ValueError()


async def prepare(main, db, cost, tx, fee):
    from storefront.providers import (
        raw,
        Address,
        Cell,
        ToncenterV3Client,
        WalletV4R2,
        WalletV5R1,
    )

    if os.getenv("RENT_LIVE") != "1" or len(tx["messages"]) != 1:
        raise ValueError()
    budget(db, cost + fee)
    m = tx["messages"][0]
    if (
        m.get("stateInit")
        or not m.get("payload")
        or int(m["amount"]) != cost
        or cost <= 0
    ):
        raise ValueError()
    if raw(m["address"]) not in {
        raw(a.strip()) for a in os.environ["RENT_CONTRACTS"].split(",")
    }:
        raise ValueError()
    client = ToncenterV3Client(api_key=os.environ["TONCENTER_KEY"], rps=5)
    cls = {"v4r2": WalletV4R2, "v5r1": WalletV5R1}[
        os.environ["RENT_WALLET_VERSION"].lower()
    ]
    wallet = cls.from_mnemonic(client, os.environ["RENT_WALLET_MNEMONIC"].split())[0]
    addr = wallet.address.to_str(is_bounceable=False)
    if raw(addr) != raw(os.environ["RENT_WALLET_ADDRESS"]) or raw(addr) != raw(
        connections.settings(main)[1]
    ):
        raise ValueError()
    reserve = nano(os.environ["RENT_RESERVE_TON"])
    if (
        reserve <= 0
        or int(await client.get_account_balance(addr)) < cost + fee + reserve
    ):
        raise ValueError()
    return wallet, [
        wallet.create_wallet_internal_message(
            destination=Address(m["address"]),
            value=cost,
            body=Cell.one_from_boc(m["payload"]),
        )
    ]


def change(db, r, state):
    with db:
        return db.execute(
            "UPDATE rental_orders SET state=? WHERE ref=? AND state=?",
            (state, r["ref"], r["state"]),
        ).rowcount


async def refund(db, r, bot):
    with db:
        if r["buyer"] is not None:
            if not db.execute(
                "UPDATE rental_orders SET state='refunded' WHERE ref=? AND state='refund'",
                (r["ref"],),
            ).rowcount:
                return
            if not db.execute(
                "UPDATE buyers SET balance=balance+? WHERE uid=?",
                (r["amount"], r["buyer"]),
            ).rowcount:
                raise ValueError()
        else:
            from aiogram.exceptions import TelegramBadRequest

            try:
                if not await bot.refund_star_payment(
                    user_id=r["uid"], telegram_payment_charge_id=r["charge"]
                ):
                    raise ValueError()
            except TelegramBadRequest as exc:
                if "CHARGE_ALREADY_REFUNDED" not in str(exc):
                    raise
            change(db, r, "refunded")
    with suppress(Exception):
        await bot.send_message(
            r["uid"], r["name"] + " · Не удалось выдать подарок. Оплата возвращена."
        )


async def process(net, bot, owner, r):
    import rent_app as app

    db = app.orderdb(net)
    if r["state"] == "refund":
        return await refund(db, r, bot)
    o = app.offer(r)
    uid = r["uid"]
    ref = r["ref"]
    if r["state"] == "paid":
        try:
            token = market_vault.token(net.db)
            if not slug(o) or app.now() > r["expires"] + 120:
                raise ValueError()
            await leased.require_account(net.db, uid)
            if any(
                a == o.address and end > app.now()
                for _, a, end, _ in await leased.snapshot(token)
            ):
                raise ValueError()
            cost, tx = await app.transaction(net.db, o, r["days"])
            site = r["buyer"] is not None
            if (
                cost > r["cost"]
                or app.price(cost, site, None if site else await app.rate())
                > r["amount"]
            ):
                raise ValueError()
            amount = cost + app.settings()[0]
            wallet, msg = await prepare(net.db, db, cost, tx, app.settings()[0])
            if tx["validUntil"] <= app.now() + 10 or token != market_vault.token(
                net.db
            ):
                raise ValueError()
        except Exception:
            change(db, r, "refund")
            return
        with net.db:
            net.db.execute(
                "INSERT OR REPLACE INTO sol_paid_nft VALUES(?,?)",
                (o.address, app.now() + 86400 * r["days"] + 3600),
            )
        with db:
            if not db.execute(
                "UPDATE rental_orders SET state='sign' WHERE ref=? AND state='paid'",
                (ref,),
            ).rowcount:
                return
            budget(db, amount)
            db.execute("INSERT INTO rent_spend VALUES(?,unixepoch(),?)", (ref, amount))
        await wallet.raw_transfer(messages=msg)
        return
    sent = db.execute("SELECT ts FROM rent_spend WHERE ref=?", (ref,)).fetchone()[0]
    if time.time() > sent + 600:
        if change(db, r, "refund"):
            await bot.send_message(
                owner,
                f"Заказ {ref} · нет подтверждения выдачи за 10 минут. Запущен возврат, проверь списание TON.",
            )
        return
    records = await leased.snapshot(market_vault.token(net.db))
    for name, address, end, safe in records:
        if (
            safe
            and address == o.address
            and name.lower() == slug(o).lower()
            and end >= sent + r["days"] * 86400 - 60
        ):
            with net.db:
                net.db.execute(
                    "UPDATE sol_paid_nft SET until=max(until,?) WHERE address=?",
                    (end, address),
                )
            await leased.require_account(net.db, uid)
            await leased.display(net.db, address, uid, name)
            if change(db, r, "active"):
                await bot.send_message(uid, f"{o.name} · Подарок подключён к профилю.")
            return


async def run(net, bot, owner):
    from rent_app import orderdb

    db = orderdb(net)
    while True:
        try:
            rows = db.execute(
                "SELECT * FROM rental_orders WHERE state IN ('paid','sign','refund') ORDER BY created"
            ).fetchall()
            sending = False
            for r in rows:
                if r["state"] == "paid":
                    if sending or any(x["state"] == "sign" for x in rows):
                        continue
                    sending = True
                try:
                    await asyncio.wait_for(process(net, bot, owner, r), 45)
                except Exception as exc:
                    logging.warning("Rent %s %s", r["ref"], type(exc).__name__)
        except Exception as exc:
            logging.error("Rent worker %s", type(exc).__name__)
        await asyncio.sleep(4)
