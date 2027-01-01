"""NFT leases. Keep temporary inventory separate from outright ownership."""

import asyncio
import market_vault
import re
import time
from urllib.parse import urlsplit
import aiohttp
from aiogram.types import InlineKeyboardButton, CopyTextButton
from rentals import DAY, key
from operations import stamp


BUFFER = 120
_sync_lock = asyncio.Lock()
_connect_after = {}
_next_connect = 0


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sol_paid_nft(address TEXT PRIMARY KEY,until INTEGER);
    CREATE TABLE IF NOT EXISTS sol_leases(
      item INTEGER PRIMARY KEY, address TEXT UNIQUE NOT NULL, expires INTEGER NOT NULL,
      available INTEGER NOT NULL, checked INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS sol_returns(
      job INTEGER PRIMARY KEY, owner INTEGER NOT NULL, retry INTEGER DEFAULT 0);
    """)


class Refusal(ValueError):
    """Provider explicitly rejected the request."""


async def api(path, body=None, params=None, *, db=None, token=None):
    global _next_connect
    token = token or market_vault.token(db)
    if not token:
        raise ValueError("Для подключения нужен ключ сервиса аренды на сервере.")
    connect = path == "tg/connect/"
    if connect and time.monotonic() < max(
        _next_connect, _connect_after.get(body["customer_id"], 0)
    ):
        raise ValueError("Сервис аренды ограничил новые входы. Попробуй позже.")
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=12)
        ) as session:
            async with session.request(
                "POST" if body is not None else "GET",
                "https://api.marketapp.org/v1/rent/" + path,
                headers={"Authorization": token},
                params=params,
                json=body,
                allow_redirects=False,
            ) as response:
                if connect and response.status in (429, 503):
                    delay = response.headers.get("Retry-After", "120")
                    until = time.monotonic() + (
                        int(delay) if delay.isdecimal() else 120
                    )
                    if response.status == 503:
                        _next_connect = until
                    else:
                        _connect_after[body["customer_id"]] = until
                if response.status in (401, 403):
                    raise Refusal("Проверь токен сервиса аренды и доступ к API аренды.")
                if response.status in (400, 429):
                    raise Refusal(
                        "Сервис аренды отклонил запрос. Проверь подключение или повтори позже."
                    )
                if response.status != 200:
                    raise ValueError("Сервис аренды не подтвердил операцию.")
                result = await response.json()
                if not isinstance(result, dict):
                    raise ValueError("Неожиданный ответ сервиса аренды.")
                return result
    except (TimeoutError, aiohttp.ClientError) as exc:
        raise ValueError("Сервис аренды не ответил. Попробуй позже.") from exc


def parse_item(obj):
    name = str(obj["nft_name"]).strip()
    address = obj["nft_address"]
    if not isinstance(address, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{48}", address):
        raise ValueError("Сервис аренды вернул некорректный адрес.")
    gift = re.fullmatch(r"([a-zA-Z '’]+)\s*[#-]([1-9]\d{0,10})", name)
    if gift:
        slug = re.sub("[^A-Za-z]", "", gift[1]) + "-" + gift[2]
    elif re.fullmatch(r"@?[A-Za-z][A-Za-z0-9_]{0,31}", name):
        slug = "@" + name.lstrip("@")
    else:
        return None
    return (
        slug,
        address,
        int(obj["end_time"]),
        obj.get("is_sellable_during_rent") is False,
    )


_recent = {}


async def refresh(db):
    # Coalesce simultaneous reservations against the same wallet snapshot.
    return await sync(db, recent=True)


async def sync(db, recent=False):
    async with _sync_lock:
        token = market_vault.token(db)
        if recent and time.monotonic() - _recent.get((db,token), -60) < 3:
            return
        records = await snapshot(token)
        if token != market_vault.token(db):
            raise ValueError("Ключ изменён. Обнови каталог.")
        apply_snapshot(db, records)
        _recent.clear()
        _recent[db,token] = time.monotonic()
        return len(records)


async def snapshot(token):
    params = {"limit": 100}
    records = []
    for _ in range(50):
        data = await api("my-rented/", params=params, token=token)
        if not isinstance(data.get("items"), list):
            raise ValueError("Не удалось проверить аренды.")
        for obj in data["items"]:
            try:
                record = parse_item(obj)
            except (KeyError, TypeError, OverflowError) as exc:
                raise ValueError("Не удалось проверить аренды.") from exc
            if record:
                records.append(record)
        if not data.get("cursor"):
            break
        params["cursor"] = data["cursor"]
    else:
        raise ValueError("Слишком много страниц. Каталог не изменён.")
    return records


def apply_snapshot(db, records):
    now = int(time.time())
    with db:
        db.execute("UPDATE sol_leases SET available=0")
        for slug, address, expires, safe in records:
            db.execute(
                "INSERT OR IGNORE INTO sol_pool(slug,sale) VALUES(?,-1)", (slug,)
            )
            item = db.execute(
                "SELECT id FROM sol_pool WHERE slug=?", (slug,)
            ).fetchone()[0]
            prev = lease(db, item)
            if prev and prev[0] != address:
                raise ValueError("Адрес NFT изменился. Проверь подключение вручную.")
            # A newly imported or renewed lease must be explicitly released by the owner.
            if not prev or prev[1] <= now:
                db.execute("UPDATE sol_pool SET sale=-1 WHERE id=?", (item,))
            db.execute(
                """INSERT INTO sol_leases VALUES(?,?,?,?,?)
                ON CONFLICT(item) DO UPDATE SET expires=excluded.expires,
                available=excluded.available,checked=excluded.checked""",
                (item, address, expires, int(safe and expires > now), now),
            )


def lease(db, item):
    return db.execute(
        "SELECT address,expires,available AND NOT EXISTS(SELECT 1 FROM sol_paid_nft p WHERE p.address=sol_leases.address AND p.until>unixepoch()),checked FROM sol_leases WHERE item=?", (item,)
    ).fetchone()


def eligible(row, buffer=BUFFER):
    now = int(time.time())
    return bool(
        row and row[2] and row[1] >= now + DAY + buffer and row[3] >= now - 1800
    )


def enable(db, ids):
    with db:
        for i in ids:
            if not eligible(lease(db, i)):
                raise ValueError(f"Лот {i} недоступен на сутки. Обнови /nftsync.")
            db.execute("UPDATE sol_pool SET sale=0 WHERE id=?", (i,))


async def open_all(db,uid):
    items=db.execute("""SELECT p.id,p.slug FROM sol_leases l JOIN sol_pool p ON p.id=l.item
        WHERE sale<0 AND NOT EXISTS(SELECT 1 FROM sol_jobs WHERE item=p.id AND state IN ('pending','active','verify','sold'))""").fetchall()
    ids=[i for i,name in items if name.startswith("@") and eligible(lease(db,i))]
    gifts=[i for i,name in items if not name.startswith("@") and eligible(lease(db,i))]
    note=""
    if gifts:
        try:
            await require_account(db,uid)
            ids.extend(gifts)
        except ValueError:
            note="\nДля подарков подтверди /nftreturn и повтори /nftopen all."
    enable(db,ids)
    return f"Добавлено в «Бесплатные NFT» · {len(ids)}. Публикация не снимает NFT с профиля."+note


def report(db, *, handles_only=False):
    lines = [
        "Сервис аренды · время МСК",
        "/nftreturn — подключить профиль для возврата подарков",
        "/nftopen all — открыть доступные за S",
        "/nftopen 1 2 3 — открыть выбранные",
        "/nftremove ID — скрыть лот",
        "",
    ]
    if handles_only:
        lines = []
    for (
        i,
        slug,
        sale,
        end,
        available,
    ) in db.execute("""SELECT p.id,p.slug,p.sale,l.expires,l.available
        FROM sol_leases l JOIN sol_pool p ON p.id=l.item WHERE expires>unixepoch() ORDER BY p.id"""):
        if handles_only and not slug.startswith("@"):
            continue
        left = max(0, (end - int(time.time()) - BUFFER) // DAY)
        row = lease(db, i)
        job = db.execute("SELECT state FROM sol_jobs WHERE item=? AND state IN ('pending','active','verify','sold')",(i,)).fetchone()
        if job:
            state = {"pending":"в резерве","active":"занят","verify":"проверка возврата","sold":"продан"}[job[0]]
        elif not available:
            state = "нет в ответе или разрешена продажа"
        elif not row[2]:
            state = "платный заказ"
        elif not left:
            state = "осталось меньше суток с запасом"
        elif not eligible(row):
            state = "нужна синхронизация"
        elif sale < 0:
            state = "скрыт · /nftopen " + str(i)
        else:
            state = "в каталоге"
        lines.append(f"{i} · {slug} · {stamp(end)} · до {left} сут. · {state}")
    return "\n".join(lines)[:4000]


def customer(uid):
    return {"customer_id": f"solik:{uid}"}


def verified(response, uid):
    if response.get("status") not in ("ready", "confirmed"):
        return False
    account = response.get("telegram")
    if not isinstance(account, dict) or account.get("id") != uid:
        raise ValueError(
            "Подключён другой Telegram. Отключи его через /nftunlink и войди со своего аккаунта."
        )
    return True


class Unlinked(ValueError):
    pass


async def require_account(db, uid):
    result = await api("tg/status/", params=customer(uid), db=db)
    if not verified(result, uid):
        raise Unlinked("Сначала подтверди привязку Telegram.")


def publication_rows():
    return [
        [InlineKeyboardButton(text="Открыть все подходящие подарки", callback_data="menu:stock:open", style="success")],
        [InlineKeyboardButton(text="Проверить мои аренды", callback_data="menu:stock:sync")],
    ]


async def connect(db, uid, item, check=False):
    data = (
        await api("tg/status/", params=customer(uid), db=db)
        if check
        else await api("tg/connect/", customer(uid), db=db)
    )
    if verified(data, uid):
        if not item:
            return (
                "Профиль для возврата подтверждён. Нажми кнопку ниже, чтобы добавить подарки в «Бесплатные NFT».",
                publication_rows(),
            )
        return "Профиль подтверждён. Открой карточку и подтверди аренду.", [
            [key("К подарку", f"lot:{item}")]
        ]
    rows = []
    url = data.get("link")
    if url:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc != "t.me"
            or not parsed.path.startswith("/oauth")
        ):
            raise ValueError("Сервис аренды вернул неизвестную ссылку.")
        rows.append([InlineKeyboardButton(text="Подтвердить в Telegram", url=url)])
        if len(url) <= 256:
            rows.append(
                [
                    InlineKeyboardButton(
                        text="Скопировать ссылку", copy_text=CopyTextButton(text=url)
                    )
                ]
            )
    rows.append([key("Проверить привязку", f"linked:{item}")])
    return (
        "Подтверди вход в сервис аренды через Telegram и нажми «Проверить привязку». "
        "Ссылку никому не пересылай. Боту не нужны пароли и коды. Отключить вход — /nftunlink."
    ), rows


async def display(db, address, uid, slug):
    result = await api(f"tg/{address}/display/", customer(uid), db=db)
    if (
        result.get("status") != "ok"
        or str(result.get("slug", "")).lower() != slug.lower()
        or not result.get("displayed")
    ):
        raise ValueError("Требуется сверка отображения подарка.")


def returns_due(db):
    return db.execute("""SELECT j.id,l.address,p.slug,r.owner FROM sol_returns r
        JOIN sol_jobs j ON j.id=r.job JOIN sol_pool p ON p.id=j.item
        JOIN sol_leases l ON l.item=p.id
        WHERE j.state='verify' AND r.retry<=unixepoch() ORDER BY r.retry LIMIT 1""").fetchone()
