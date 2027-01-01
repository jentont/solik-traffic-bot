"""Read-only public catalogue, server-side quotes, automated delivery."""

import asyncio, hashlib, os, secrets, sqlite3, time
from pathlib import Path
from decimal import Decimal, ROUND_CEILING
from aiohttp import web
from aiogram import Router, F
import rent_delivery
from aiogram.types import (
    InlineKeyboardButton,
    WebAppInfo,
    LabeledPrice,
)
from aiogram.utils.web_app import safe_parse_webapp_init_data
from storefront.ledger import nano, fmt
import availability
import leased, rentals, market_vault, connections

router = Router()
ROOT = Path(__file__).parent
D = Decimal
STATES = {
    "paid": "Оформляем аренду",
    "sign": "Проверка сделки",
    "active": "Выдано",
    "refunded": "Возврат",
    "review": "Нужна сверка",
    "refund": "Возврат обрабатывается",
}


def now():
    return int(time.time())


def origin():
    return os.getenv("RENT_ORIGIN", "").rstrip("/")


def button():
    import mirrors
    return InlineKeyboardButton(
        text="Веб-каталог NFT",
        web_app=WebAppInfo(url=origin() + "/rent/"+("?bot="+str(mirrors.current.get()) if mirrors.current.get() else "")),
        style="primary",
    )


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS rent_spend(ref TEXT PRIMARY KEY, ts INTEGER, amount INTEGER);
    CREATE TABLE IF NOT EXISTS rental_orders(
    ref TEXT PRIMARY KEY,uid INTEGER,buyer TEXT,nft TEXT,name TEXT,days INTEGER,rate INTEGER,
    cost INTEGER,amount INTEGER,expires INTEGER,state TEXT,charge TEXT UNIQUE,created INTEGER);
    CREATE UNIQUE INDEX IF NOT EXISTS rent_lock ON rental_orders(nft) WHERE state IN ('invoice','checkout','paid','sign','review','refund');
    CREATE INDEX IF NOT EXISTS rent_user ON rental_orders(uid,created);
    """)


def settings():
    # A missing cost bound must never silently become zero.
    fee = nano(os.environ["RENT_FEE_TON"])
    bps = int(os.environ["RENT_FEES_BPS"])
    if fee <= 0 or not 0 <= bps < 10000:
        raise ValueError()
    return fee, bps


def price(cost, site, rub=None):
    fee, bps = settings()
    total = D(cost + fee) * 11000 / (10000 - bps)
    if not site:
        if not rub or not D("0") < rub < D("1000000"):
            raise ValueError()
        total = total * rub / 10**9 / D("0.8")
    return int(total.to_integral_value(rounding=ROUND_CEILING))


async def rate():
    import aiohttp

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as s:
        async with s.get(
            "https://tonapi.io/v2/rates?tokens=ton&currencies=rub",
            allow_redirects=False,
        ) as r:
            if r.status != 200:
                raise ValueError()
            return D(str((await r.json())["rates"]["TON"]["prices"]["RUB"]))


def orderdb(net):
    return getattr(net, "rentdb", net.db)


def validate_days(o, d, site):
    if type(d) != int or not max(o.start, 1 if site else 5) <= d <= o.end:
        raise ValueError()


async def transaction(db, o, d):
    result = await leased.api(
        o.address + "/pay/",
        {
            "duration": d * 86400,
            "price_per_day": str(o.price),
            "sale_during_rent": False,
        },
        db=db,
    )
    tx = result["transaction"]
    if str(tx.get("network", "-239")) != "-239":
        raise ValueError()
    if tx["validUntil"] <= now() + 15 or not 1 <= len(tx["messages"]) <= 4:
        raise ValueError()
    messages = []
    for m in tx["messages"]:
        if int(m["amount"]) <= 0 or m.get("extraCurrency"):
            raise ValueError()
        messages.append(
            {k: m[k] for k in ("address", "amount", "payload", "stateInit") if m.get(k)}
        )
    cost = sum(int(m["amount"]) for m in messages)
    if cost > nano(os.environ["RENT_MAX_TON"]):
        raise ValueError()
    return cost, dict(validUntil=tx["validUntil"], messages=messages, network="-239")


def offer(row):
    return rentals.Offer(row["name"], row["nft"], row["rate"], 1, row["days"])


def read(db, ref):
    row = db.execute("SELECT * FROM rental_orders WHERE ref=?", (ref,)).fetchone()
    if not row:
        raise ValueError()
    return row


def take(db, ref, uid, buyer):
    with db:
        row = db.execute(
            """UPDATE rental_orders SET state=CASE WHEN buyer IS NULL THEN 'invoice' ELSE 'paid' END
            WHERE ref=? AND uid=? AND buyer IS ? AND state='quote' AND expires>unixepoch() RETURNING *""",
            (ref, uid, buyer),
        ).fetchone()
        if not row:
            raise ValueError()
        if (
            buyer
            and not db.execute(
                "UPDATE buyers SET balance=balance-? WHERE uid=? AND balance>=?",
                (row["amount"], buyer, row["amount"]),
            ).rowcount
        ):
            raise ValueError("Недостаточно TON на балансе.")
        return row


@router.pre_checkout_query(F.invoice_payload.startswith("rent_"))
async def verify(pre_checkout_query, net):
    q = pre_checkout_query
    if availability.FREE_ONLY:
        return await q.answer(ok=False,error_message=availability.NOTICE)
    db = orderdb(net)
    with db:
        ok = (
            os.getenv("RENT_LIVE") == "1"
            and q.currency == "XTR"
            and bool(
                db.execute(
                    """UPDATE rental_orders SET state='checkout' WHERE ref=? AND uid=? AND buyer IS NULL
          AND amount=? AND state='invoice' AND expires>unixepoch()""",
                    (q.invoice_payload[5:], q.from_user.id, q.total_amount),
                ).rowcount
            )
        )
    await q.answer(ok=ok, error_message=None if ok else "Обнови цену в каталоге.")


@router.message(F.successful_payment.invoice_payload.startswith("rent_"))
async def paid(message, net):
    payment = message.successful_payment
    if payment.currency != "XTR":
        return
    db = orderdb(net)
    with db:
        row = db.execute(
            """UPDATE rental_orders SET state='paid',charge=? WHERE ref=? AND uid=? AND amount=? AND state='checkout' RETURNING *""",
            (
                payment.telegram_payment_charge_id,
                payment.invoice_payload[5:],
                message.from_user.id,
                payment.total_amount,
            ),
        ).fetchone()
    if row:
        await message.answer(
            f"Оплата получена. Подключаю подарок автоматически. Заказ {row['ref']}."
        )


def identity(req, body, site, db, bot):
    if site:
        sid = hashlib.sha256(req.cookies.get("solik", "").encode()).hexdigest()
        r = db.execute(
            "SELECT tg,uid FROM sessions JOIN paired ON buyer=uid WHERE token=? AND expires>unixepoch()",
            (sid,),
        ).fetchone()
        if not r:
            raise ValueError("Сначала войди на сайте и привяжи Telegram через /pair.")
        return tuple(r)
    data = safe_parse_webapp_init_data(bot.token, body["auth"])
    if not 0 <= now() - data.auth_date.timestamp() < 3600:
        raise ValueError()
    return data.user.id, None


def create(net, bot, owner, demo=False):
    app = web.Application(client_max_size=16384)
    db = orderdb(net)
    setup(db)
    cache = {}
    until = 0
    lock = asyncio.Lock()

    async def load(body_lot=None):
        nonlocal until
        async with lock:
            if until > now() and (not body_lot or body_lot in cache):
                return
            items = {}
            for kind in rentals.CATEGORIES:
                if demo:
                    names = (
                        [
                            "Mood Pack #30568",
                            "Cookie Heart #54722",
                            "Ice Cream #261146",
                            "Snow Mittens #28716",
                            "Hanging Star #17541",
                            "Chill Flame #111061",
                            "Mood Pack #94658",
                            "Sakura Flower #36854",
                        ]
                        if kind == "market"
                        else ["@solik_demo", "@winter_demo"]
                    )
                    offers = [
                        rentals.Offer(n, kind + str(i), (i + 1) * 5000000, 1, 90)
                        for i, n in enumerate(names)
                    ]
                else:
                    batch = await rentals.fetch(kind, market_vault.token(net.db), kind)
                    offers = batch.items
                    # Include the cached pages reached through the bot's pagination.
                    while (
                        batch.following
                        and body_lot
                        and not any(o.address == body_lot for o in offers)
                    ):
                        nxt = rentals._batches.get(batch.following)
                        if not nxt or not nxt.items or nxt.expires <= time.monotonic():
                            break
                        batch = nxt
                        offers = offers + batch.items
                for o in offers:
                    items[o.address] = (kind, o)
            cache.clear()
            cache.update(items)
            until = now() + 120

    async def api(req):
        site = req.path.startswith("/web-rent/")
        if not demo and (
            req.headers.get("Origin") != origin()
            or req.content_type != "application/json"
        ):
            raise web.HTTPForbidden()
        action = req.match_info["action"]
        if availability.FREE_ONLY and not demo and action != "orders":
            return web.json_response({"error":availability.NOTICE},status=403)
        try:
            body = await req.json()
            if not demo and not site:
                import captcha
                import mirrors
                auth_bot=mirrors.client(bot,int(body.get("bot") or bot.id))
                visitor,_=identity(req,body,False,db,auth_bot)
                if not captcha.allowed(net.db,visitor,owner):
                    raise web.HTTPForbidden()
            if action == "catalog":
                await load(body.get("lot"))
                try:
                    rub = D(120) if demo else None if site else await rate()
                except Exception:
                    rub = None
                items = []
                for kind, o in cache.values():
                    start = max(o.start, 1 if site else 5)
                    if start > o.end:
                        continue
                    rec = (
                        leased.parse_item(
                            dict(nft_name=o.name, nft_address="A" * 48, end_time=1)
                        )
                        if kind == "market"
                        else None
                    )
                    try:
                        daily = price(o.price * start, site, rub)
                        daily = float(fmt(daily)) / start if site else daily / start
                    except Exception:
                        daily = None
                    items.append(
                        dict(
                            id=o.address,
                            type=kind,
                            name=o.name,
                            collection=o.name.replace("-", "#").split("#")[0].strip()
                            if rec
                            else "",
                            slug=rec[0].lower() if rec else "",
                            min=start,
                            max=o.end,
                            daily=daily,
                        )
                    )
                return web.json_response(dict(items=items, demo=demo))
            if demo:
                if action == "orders":
                    return web.json_response(dict(orders=[]))
                validate_days(cache[body["id"]][1], body["days"], site)
                return web.json_response(
                    dict(
                        total=price(
                            cache[body["id"]][1].price * body["days"], False, D(120)
                        )
                    )
                )
            uid, buyer = identity(req, body, site, db, bot if site else auth_bot)
            if not site and auth_bot is not bot and action!="orders":raise ValueError("Открой оплату в основном боте.")
            if action == "stock":
                import stock
                if site or uid != owner:
                    raise ValueError()
                return web.json_response(await stock.transaction(net.db, uid, body["ref"], body["wallet"]))
            if action == "orders":
                rows = db.execute(
                    "SELECT name,days,state,amount FROM rental_orders WHERE uid=? AND buyer IS ? ORDER BY created DESC LIMIT 50",
                    (uid, buyer),
                )
                return web.json_response(
                    dict(
                        orders=[
                            f"{n} · {d} дн.\n{STATES[s]} · "
                            + (fmt(a) + " TON" if site else str(a) + " ⭐")
                            for n, d, s, a in rows
                            if s in STATES
                        ]
                    )
                )
            if os.getenv("RENT_LIVE") != "1" or not connections.settings(net.db)[1]:
                raise ValueError("Оплата ещё не подключена.")
            if action == "quote":
                await load()
                kind, o = cache[body["id"]]
                days = body["days"]
                validate_days(o, days, site)
                if kind != "market" or not rent_delivery.slug(o):
                    raise ValueError(
                        "Для этого NFT автоматическая выдача пока недоступна."
                    )
                try:
                    await leased.require_account(net.db, uid)
                except ValueError:
                    _, rows = await leased.connect(net.db, uid, 0)
                    if rows:
                        if not rows[0][0].url:
                            raise ValueError()
                        return web.json_response(dict(link=rows[0][0].url))
                cost, tx = await transaction(net.db, o, days)
                await rent_delivery.prepare(net.db, db, cost, tx, settings()[0])
                total = price(cost, site, None if site else await rate())
                ref = secrets.token_hex(10)
                with db:
                    db.execute(
                        "DELETE FROM rental_orders WHERE state IN ('quote','invoice') AND expires<=unixepoch()"
                    )
                    db.execute(
                        "INSERT INTO rental_orders VALUES(?,?,?,?,?,?,?,?,?,?,'quote',NULL,?)",
                        (
                            ref,
                            uid,
                            buyer,
                            o.address,
                            o.name,
                            days,
                            o.price,
                            cost,
                            total,
                            now() + 90,
                            now(),
                        ),
                    )
                return web.json_response(
                    dict(ref=ref, total=float(fmt(total)) if site else total)
                )
            ref = body["ref"]
            row = read(db, ref)
            if action != "buy":
                raise ValueError()
            if row["uid"] != uid or row["buyer"] != buyer:
                raise ValueError()
            await leased.require_account(net.db, uid)
            row = take(db, ref, uid, buyer)
            if site:
                return web.json_response(dict(ok=True))
            invoice = await bot.create_invoice_link(
                title="Аренда NFT",
                description=f"{row['name']} · {row['days']} дн. · автоматическая выдача в профиль Telegram.",
                payload="rent_" + ref,
                currency="XTR",
                prices=[LabeledPrice(label="Аренда", amount=row["amount"])],
                provider_token="",
            )
            return web.json_response(dict(invoice=invoice))
        except Exception as e:
            allowed = [
                "Недостаточно TON на балансе.",
                "Оплата ещё не подключена.",
                "Сначала войди на сайте и привяжи Telegram через /pair.",
                "Для этого NFT автоматическая выдача пока недоступна.",
            ]
            return web.json_response(
                dict(
                    error=str(e)
                    if str(e) in allowed
                    else "Не удалось подтвердить цену или доступ. Обнови каталог и проверь заказы."
                )
            )

    async def static(req):
        f = req.match_info.get("file") or "index.html"
        if availability.FREE_ONLY and not demo and f=="index.html":
            if req.path.startswith("/web-rent/"):
                return web.Response(text=availability.NOTICE)
            raise web.HTTPFound(str(req.rel_url.with_path("/free/").with_query(req.query)))
        if f == "manifest.json":
            return web.json_response(dict(url=origin(), name="Солик", iconUrl=origin()+"/rent/solik-portrait.png"), headers={"Access-Control-Allow-Origin":"*"})
        if f not in (
            "stock.html",
            "index.html",
            "app.css",
            "app.js",
            "solik-portrait.png",
            "Manrope.ttf",
            "Unbounded-Black.ttf",
            "Unbounded-Bold.ttf",
            "OFL.txt",
        ):
            raise web.HTTPNotFound()
        if f == "index.html" and req.path.startswith("/web-rent/"):
            html = (ROOT / "miniapp" / f).read_text(encoding="utf-8")
            return web.Response(
                text=html.replace(
                    '<script src="https://telegram.org/js/telegram-web-app.js?59"></script>',
                    "",
                ),
                content_type="text/html",
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
        return web.FileResponse(
            ROOT / "miniapp" / f,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    async def free_page(req):
        return web.FileResponse(ROOT/"miniapp"/"free.html",headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})
    async def free_api(req):
        import free_app
        return await free_app.handle(req,net,bot,owner)
    app.router.add_get("/free/",free_page)
    if not demo:app.router.add_post("/free/api/{action}",free_api)
    for root in ("/rent/", "/web-rent/"):
        app.router.add_post(root + "api/{action}", api)
        app.router.add_get(root, static)
        app.router.add_get(root + "{file}", static)
    if not demo:

        async def service(app):
            task = asyncio.create_task(rent_delivery.run(net, bot, owner))
            yield
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        app.cleanup_ctx.append(service)
    return app


def listen_address() -> tuple[str, int]:
    port = os.getenv("PORT")
    host = os.getenv("RENT_BIND") or ("0.0.0.0" if port else "127.0.0.1")
    return host, int(os.getenv("RENT_PORT") or port or "8091")


async def start(net, bot, owner):
    setup(net.db)
    if not origin():
        return
    if os.getenv("SOLIK_SHOP_DB"):
        net.rentdb = sqlite3.connect(
            Path(os.environ["SOLIK_SHOP_DB"]).resolve().as_uri() + "?mode=rw", uri=True
        )
        net.rentdb.row_factory = sqlite3.Row
    runner = web.AppRunner(create(net, bot, owner), access_log=None)
    await runner.setup()
    host, port = listen_address()
    await web.TCPSite(runner, host, port).start()
    print(f"Mini App · {host}:{port} · /free/ /rent/", flush=True)
    return runner


if __name__ == "__main__":
    from types import SimpleNamespace

    os.environ.update(RENT_FEE_TON="0.05", RENT_FEES_BPS="300")
    web.run_app(
        create(SimpleNamespace(db=sqlite3.connect(":memory:")), None, None, True),
        host="127.0.0.1",
        port=18922,
    )
