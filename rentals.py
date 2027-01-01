"""Rental offers and search for the Solik catalogue."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from decimal import Decimal
import market_vault
import re
import secrets
import time

import aiohttp
from aiogram.types import InlineKeyboardButton

from icons import premium_button

DAY = 86400
CATEGORIES = {"names": "usernames", "market": "gifts"}
DURATIONS = {0: "Любой срок", 1: "1 день", 7: "7 дней", 30: "30 дней"}
SIZE = 6


def key(label, data, primary=False):
    if label.startswith(
        ("‹", "Далее", "К типу", "К выкупу", "К списку", "К коллекции", "Ещё лоты")
    ):
        return InlineKeyboardButton(text=label, callback_data="club:" + data)
    button = premium_button(text=label, callback_data="club:" + data)
    return button.model_copy(update={"style": "primary"}) if primary else button


def rental():
    import rent_app
    return (
        "<b>Аренда NFT</b>\n\nВыбери подарок или юзернейм для профиля. Аренда за Stars от 5 дней. Итоговая цена с комиссиями появится до оплаты.\n\nДля аренды за S открой «Бесплатные NFT».",
        [
            *([[rent_app.button()]] if rent_app.origin() else []),
            [key("NFT-подарки", "market"), key("Юзернеймы", "names")],
            [key("Бесплатные NFT", "list")],
        ],
    )


def normalize(value):
    return re.sub(r"[\s@#-]", "", value).lower()


@dataclass(frozen=True)
class Offer:
    name: str
    address: str
    price: int
    start: int
    end: int

    @property
    def terms(self):
        cost = (
            format(Decimal(self.price) / 10**9, "f").rstrip("0").rstrip(".")
            if self.price % 10**9
            else str(self.price // 10**9)
        )
        days = str(self.start) if self.start == self.end else f"{self.start}–{self.end}"
        return f"{cost} · {days} дн."


def offers(kind, items):
    for it in items:
        try:
            address = it["nft_address"]
            name = it["nft_name"].strip()
            if kind == "names":
                name = "@" + name.lstrip("@")
                if not re.fullmatch(r"@[a-zA-Z0-9_]{1,32}", name):
                    continue
            price = int(it["price_per_day"])
            start = max(1, (int(it["min_duration"]) + DAY - 1) // DAY)
            end = int(it["max_duration"]) // DAY
            if (
                name
                and name.isprintable()
                and 0 < price
                and start <= end
                and re.fullmatch(r"[a-zA-Z0-9_-]{48}", address)
                and not it.get("is_sellable_during_rent")
            ):
                yield Offer(name, address, price, start, end)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue


@dataclass
class Batch:
    kind: str
    cursor: str | None = None
    previous: str = ""
    following: str = ""
    items: list[Offer] | None = None
    expires: float = 0


# Keep opaque provider cursors out of Telegram's 64-byte callbacks.
_batches = OrderedDict()
_locks = {kind: asyncio.Lock() for kind in CATEGORIES}


async def fetch(kind, token, batch_id):
    async with _locks[kind]:
        batch = _batches.get(batch_id)
        if batch_id == kind:
            if not batch or time.monotonic() >= batch.expires:
                batch = Batch(kind)
        elif not batch or batch.kind != kind or time.monotonic() >= batch.expires:
            raise ValueError("Список обновился. Открой аренду заново.")
        if batch.items is not None:
            return batch
        params = {"sort_by": "price_per_day", "limit": 100, "include_sellable": "false"}
        if batch.cursor:
            params["cursor"] = batch.cursor
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=6)
        ) as session:
            async with session.get(
                f"https://api.marketapp.org/v1/rent/{CATEGORIES[kind]}/",
                params=params,
                headers={"Authorization": token},
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise ValueError("Marketapp временно недоступен.")
                data = await response.json()
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise ValueError("Не удалось загрузить каталог.")
        batch.items = list(offers(kind, data["items"]))
        batch.expires = time.monotonic() + 180
        _batches[batch_id] = batch
        _batches.move_to_end(batch_id)
        cursor = data.get("cursor")
        if cursor and isinstance(cursor, str) and cursor != batch.cursor:
            batch.following = secrets.token_hex(4)
            _batches[batch.following] = Batch(
                kind, cursor, batch_id, expires=batch.expires
            )
        while len(_batches) > 100:
            _batches.popitem(last=False)
        return batch


def listing(kind, batch, days=0, page=0, batch_id="", query=""):
    import rent_app
    batch_id = batch_id or kind
    selected = [
        o
        for o in batch.items
        if (not days or o.start <= days <= o.end) and query in normalize(o.name)
    ]
    page = max(0, min(page, (len(selected) - 1) // SIZE))
    title = "NFT-юзернеймы" if kind == "names" else "NFT-подарки"
    text = f"<b>{title}</b> · Marketapp\nЦена за сутки в TON · срок в днях\n\n{DURATIONS[days]}"
    if query:
        text += f" · поиск «{query}»"
    text += f" · {len(selected)} из {len(batch.items)}"
    if not selected:
        text += "\nВ этой подборке нет подходящих лотов."
    else:
        text += "\nСтавки площадки без комиссий. Итог и оплата — в веб-каталоге от 5 дней."
    rows = []
    for o in selected[page * SIZE : (page + 1) * SIZE]:
        import mirrors
        url = rent_app.origin()+"/rent/?lot="+o.address+("&bot="+str(mirrors.current.get()) if mirrors.current.get() else "")
        labels = [o.name, o.terms] if len(o.name) <= 14 else [o.name + " · " + o.terms]
        if rent_app.origin():
            from aiogram.types import WebAppInfo
            rows.append([InlineKeyboardButton(text=label,web_app=WebAppInfo(url=url)) for label in labels])
        else:
            rows.append([key(label,"offline") for label in labels])

    def target(n, source=batch_id, duration=days):
        return f"{kind}:{duration}:{n}:{source}:{query}"

    nav = []
    if page:
        nav.append(key("‹ Назад", target(page - 1)))
    elif batch.previous:
        nav.append(key("‹ Ранее", target(99, batch.previous)))
    if (page + 1) * SIZE < len(selected):
        nav.append(key("Далее ›", target(page + 1)))
    elif batch.following:
        nav.append(key("Ещё лоты ›", target(0, batch.following)))
    if nav:
        rows.append(nav)
    rows.append(
        [
            key("Поиск", f"find:{kind}:{days}:{batch_id}"),
            key("Срок аренды", "flt:" + target(page)),
        ]
    )
    if days or query:
        rows.append([key("Сбросить фильтры", kind)])
    rows.append([key("К типу аренды", "rental")])
    return text, rows


async def market(kind, args, filters=False, *, db=None):
    token = market_vault.token(db)
    if not token:
        title = "NFT-юзернеймы" if kind == "names" else "NFT-подарки"
        return f"<b>{title}</b>\n\nКаталог Marketapp пока не подключён.", [
            [key("К типу аренды", "rental")]
        ]
    d, page, batch_id, query = args or ("0", "0", kind, "")
    days = int(d)
    if days not in DURATIONS or not re.fullmatch("[a-z0-9_]{0,32}", query):
        raise ValueError("Проверь параметры поиска.")
    if filters:
        return durations(kind, args)
    try:
        batch = await fetch(kind, token, batch_id)
    except (TimeoutError, aiohttp.ClientError, ValueError):
        return "Не удалось обновить список Marketapp. Попробуй открыть его заново.", [
            [key("Обновить", kind)],
            [key("К типу аренды", "rental")],
        ]
    return listing(kind, batch, days, int(page), batch_id, query)


def durations(kind, args):
    d, _, batch_id, query = args
    days = int(d)
    buttons = [
        key(label, f"{kind}:{n}:0:{batch_id}:{query}", n == days)
        for n, label in DURATIONS.items()
    ]
    return "<b>Срок аренды</b>\nПокажу лоты, доступные на выбранный срок.", [
        buttons[:2],
        buttons[2:],
        [key("К списку", ":".join([kind, *args]))],
    ]
