"""Run one instance behind HTTPS. No bot credentials, no Telegram WebApp."""

import asyncio
import hashlib
import logging
import os
from pathlib import Path
import re
import secrets
from urllib.parse import urlsplit
from aiohttp import web
from . import bridge, rocket
from .ledger import open_db, fmt, nano, now, quote, reserve, fulfill, credit

ROOT = Path(__file__).resolve().parent
log = logging.getLogger(__name__)


class Demo:
    bps = 500
    address = "Тест без переводов"

    async def info(self, target, qty):
        return target, qty * 1000000 + 50000000

    async def prepare(self, o):
        return []

    async def send(self, m):
        return "demo-" + secrets.token_hex(8)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def create(db, provider, origin, demo=False):
    bridge.setup(db)
    app = web.Application(client_max_size=2048)
    db.executescript("""CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,uid TEXT,expires INTEGER);
    CREATE TABLE IF NOT EXISTS limits(k TEXT PRIMARY KEY,minute INTEGER,n INTEGER);""")

    def throttle(k, limit):
        with db:
            period = now() // 60
            n = db.execute(
                """INSERT INTO limits VALUES(?,?,1) ON CONFLICT(k) DO UPDATE SET n=CASE WHEN minute=excluded.minute THEN n+1 ELSE 1 END,minute=excluded.minute RETURNING n""",
                (k, period),
            ).fetchone()[0]
        if n > limit:
            raise web.HTTPTooManyRequests()

    async def api(req):
        if (
            req.headers.get("Origin") != origin
            or req.content_type != "application/json"
        ):
            raise web.HTTPForbidden()
        action = req.match_info["action"]
        sid = digest(req.cookies.get("solik", ""))
        try:
            body = await req.json()
            if not isinstance(body, dict):
                raise web.HTTPBadRequest()
            if action in ("new", "login"):
                throttle("auth:" + req.remote, 30)
                code = (
                    secrets.token_urlsafe(32)
                    if action == "new"
                    else str(body.get("key", "")).strip()
                )
                uid = digest(code)
                with db:
                    if action == "new":
                        db.execute("INSERT INTO buyers(uid) VALUES(?)", (uid,))
                    if not db.execute(
                        "SELECT 1 FROM buyers WHERE uid=?", (uid,)
                    ).fetchone():
                        raise ValueError("Неверный ключ доступа")
                    cookie = secrets.token_urlsafe(32)
                    db.execute(
                        "DELETE FROM sessions WHERE token=? OR expires<=?", (sid, now())
                    )
                    db.execute(
                        "INSERT INTO sessions VALUES(?,?,?)",
                        (digest(cookie), uid, now() + 86400 * 7),
                    )
                res = web.json_response({"key": code if action == "new" else ""})
                res.set_cookie(
                    "solik",
                    cookie,
                    secure=not demo,
                    httponly=True,
                    samesite="Strict",
                    max_age=86400 * 7,
                )
                return res
            user = db.execute(
                "SELECT uid FROM sessions WHERE token=? AND expires>?", (sid, now())
            ).fetchone()
            if not user:
                return web.json_response({"auth": False, "demo": demo})
            uid = user[0]
            if action == "logout":
                with db:
                    db.execute("DELETE FROM sessions WHERE token=?", (sid,))
                return web.json_response({"auth": False})
            if action == "state":
                balance = db.execute(
                    "SELECT balance FROM buyers WHERE uid=?", (uid,)
                ).fetchone()[0]
                history = [
                    dict(r)
                    for r in db.execute(
                        """SELECT id,recipient,qty,charge,state,tx FROM orders WHERE uid=? AND state NOT IN ('quote','expired') ORDER BY rowid DESC LIMIT 10""",
                        (uid,),
                    )
                ]
                payments = [
                    dict(r)
                    for r in db.execute(
                        "SELECT id,amount,kind,proof,url,created FROM deposits WHERE uid=? ORDER BY rowid DESC LIMIT 8",
                        (uid,),
                    )
                ]
                return web.json_response(
                    dict(
                        auth=True,
                        demo=demo,
                        balance=fmt(balance),
                        rent=os.getenv("RENT_ORIGIN", "").rstrip("/") == origin,
                        rocket=demo or bool(os.getenv("XROCKET_TOKEN")),
                        linked=(
                            db.execute(
                                "SELECT cast(tg as text) FROM paired WHERE buyer=?",
                                (uid,),
                            ).fetchone()
                            or [None]
                        )[0],
                        history=history,
                        payments=payments,
                        address=provider.address,
                    )
                )
            throttle(uid, 15)
            if action == "pair":
                return web.json_response(
                    {"linked": bridge.link(db, uid, str(body.get("pin", "")))}
                )
            if action == "unpair":
                with db:
                    db.execute("DELETE FROM paired WHERE buyer=?", (uid,))
                return web.json_response({"ok": True})
            if action == "deposit":
                kind = body.get("kind")
                amount = nano(body.get("amount"))
                if kind not in ("ton", "send", "rocket") or not nano(
                    "0.1"
                ) <= amount <= nano("20"):
                    raise ValueError("Пополнение от 0,1 до 20 TON")
                ref = "solik-" + secrets.token_hex(12)
                invoice = url = None
                if kind == "rocket" and not demo:
                    invoice, url = await rocket.invoice(provider, ref, amount)
                if kind == "send" and not demo:
                    invoice, url = await provider.invoice(ref, amount)
                with db:
                    db.execute(
                        "INSERT INTO deposits VALUES(?,?,?,?,?,?,?,NULL)",
                        (ref, uid, kind, amount, now(), invoice, url),
                    )
                if demo:
                    credit(db, ref, amount, "demo:" + ref)
                return web.json_response({"id": ref})
            if action == "quote":
                target = str(body.get("target", "")).strip().removeprefix("@").lower()
                qty = str(body.get("qty", ""))
                if (
                    not re.fullmatch("[a-z][a-z0-9_]{3,30}[a-z0-9]", target)
                    or not re.fullmatch("[0-9]{2,6}", qty)
                    or not 50 <= int(qty) <= 100000
                ):
                    raise ValueError("Укажи @username и от 50 до 100 000 звёзд.")
                name, cost = await provider.info(target, int(qty))
                ref = quote(
                    db,
                    uid,
                    target,
                    name,
                    int(qty),
                    cost,
                    provider.bps,
                    body.get("mirror", ""),
                )
                return web.json_response(
                    dict(
                        db.execute(
                            "SELECT id,recipient,name,qty,charge,expires FROM orders WHERE id=?",
                            (ref,),
                        ).fetchone()
                    )
                )
            if action == "buy":
                reserve(db, uid, str(body.get("id", "")))
                return web.json_response({"ok": True})
            raise web.HTTPNotFound()
        except ValueError as exc:
            msg = str(exc)
            return web.json_response(
                {
                    "error": msg
                    if msg.startswith(
                        (
                            "Укажи",
                            "Неверный ключ",
                            "Недостаточно",
                            "Цена устарела",
                            "Пополнение от",
                            "Проверь код",
                            "Проверь сумму",
                            "Проверь получателя",
                            "Проверь ссылку витрины",
                            "Витрина временно недоступна",
                        )
                    )
                    else "Не удалось проверить данные заказа."
                },
                status=400,
            )
        except web.HTTPException:
            raise
        except Exception as exc:
            log.error("Checkout error %s", type(exc).__name__)
            return web.json_response(
                {"error": "Сервис недоступен. Сверь историю перед повтором."},
                status=503,
            )

    async def page(req):
        file = req.path.strip("/") or "index.html"
        if file == "index.html":
            import html

            tag = os.environ.get("ANTILOPAY_TAG", "").strip()
            meta = (
                f'<meta name="apay-tag" content="{html.escape(tag, quote=True)}"/>'
                if tag and not demo
                else ""
            )
            page_html = (
                (ROOT / file)
                .read_text(encoding="utf-8")
                .replace("<!-- project-verification -->", meta)
            )
            return web.Response(text=page_html, content_type="text/html")
        return web.FileResponse(
            ROOT / file if file != "solik.png" else ROOT.parent / file
        )

    async def headers(req, res):
        res.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            }
        )

    app.on_response_prepare.append(headers)
    app.router.add_post("/api/{action}", api)
    for route in ("/", "/shop.js", "/solik.png"):
        app.router.add_get(route, page)

    async def orders():
        while True:
            order = db.execute(
                "SELECT * FROM orders WHERE state='queued' ORDER BY rowid LIMIT 1"
            ).fetchone()
            if order:
                await fulfill(db, provider, order)
            await asyncio.sleep(8 if order and not demo else 0.5)

    async def poll(fn):
        while True:
            try:
                await fn(db)
            except Exception as exc:
                log.error("%s: %s", fn.__name__, type(exc).__name__)
            await asyncio.sleep(15)

    async def workers(app):
        if not demo:
            await provider.preflight()
        tasks = [asyncio.create_task(orders())]
        if not demo:
            tasks.extend(
                asyncio.create_task(poll(fn))
                for fn in (
                    provider.check_chain,
                    provider.check_invoices,
                    lambda db: rocket.check(provider, db),
                )
            )
        yield
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    app.cleanup_ctx.append(workers)
    return app


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    port = int(os.getenv("PORT", "8090"))
    demo = os.getenv("SHOP_LIVE", "0") != "1"
    if demo:
        provider = Demo()
        origin = f"http://127.0.0.1:{port}"
        db = open_db(":memory:")
    else:
        from .providers import Provider

        origin = os.environ["SHOP_ORIGIN"].rstrip("/")
        if (
            not origin.startswith("https://")
            or not urlsplit(origin).hostname
            or urlsplit(origin).path
        ):
            raise SystemExit("Укажи HTTPS-домен кассы")
        provider = Provider()
        folder = Path(os.getenv("SHOP_DATA", ROOT / "data"))
        folder.mkdir(parents=True, exist_ok=True)
        db = open_db(folder / "shop.sqlite")
    web.run_app(
        create(db, provider, origin, demo), port=port, host="127.0.0.1", access_log=None
    )
