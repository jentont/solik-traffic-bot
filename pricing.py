"""Daily prices in S. Model floor is in nanoton."""

import re, asyncio, aiohttp, logging
from decimal import Decimal
import market_vault

NANO = 10**9


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def setup(db):
    db.executescript("""
 CREATE TABLE IF NOT EXISTS tariffs(code TEXT PRIMARY KEY,value INTEGER);
 INSERT OR IGNORE INTO tariffs VALUES('low',2000),('high',3000),('missing',3000),('threshold',10000000000),('name',3000),('c:plushpepe',50000);
 INSERT OR IGNORE INTO tariffs(code,value) VALUES
    ('n:swisswatch-21652',10000),
    ('n:mightyarm-1994',15000),
    ('n:mightyarm-656',15000),
    ('n:vintagecigar-12164',15000),
    ('n:durovscap-4281',20000),
    ('n:witchhat-64844',7500),
    ('n:icecream-230172',7500),
    ('n:victorymedal-89347',7500),
    ('c:stellarrocket',3000);
 CREATE TABLE IF NOT EXISTS quotes_s(item INTEGER PRIMARY KEY,model TEXT,floor INTEGER,checked INTEGER);
 CREATE TABLE IF NOT EXISTS fragment_rates(uid INTEGER PRIMARY KEY,cost INTEGER);
 """)


def config(db):
    return dict(db.execute("SELECT code,value FROM tariffs WHERE value>0"))


def evaluate(cfg, slug, model="", floor=None):
    if slug.startswith("@"):
        return cfg["name"]
    c = norm(slug.split("-")[0])
    for key in ("n:" + slug.lower(), "m:" + c + ":" + norm(model), "c:" + c):
        if key in cfg:
            return cfg[key]
    if not floor:
        return cfg["missing"]
    return cfg["low" if floor < cfg["threshold"] else "high"]


def metadata(db, item):
    r = db.execute(
        "SELECT model,CASE WHEN checked>unixepoch()-86400 THEN floor END FROM quotes_s WHERE item=?",
        (item,),
    ).fetchone()
    return tuple(r) if r else ("", None)


def rate(db, item: int) -> int:
    row = db.execute("SELECT slug FROM sol_pool WHERE id=?", (item,)).fetchone()
    if not row:
        raise ValueError("Лот недоступен.")
    return evaluate(config(db), row[0], *metadata(db, item))


def set_price(db, raw: str):
    key, value = raw.strip().rsplit(maxsplit=1)
    if key.startswith("n:"):
        if not re.fullmatch(r"n:[A-Za-z]+-[1-9][0-9]{0,10}", key):
            raise ValueError()
        key = key.lower()
    elif key.startswith(("m:", "c:")):
        parts = key.split(":")
        if len(parts) != (3 if parts[0] == "m" else 2) or not all(
            norm(x) for x in parts[1:]
        ):
            raise ValueError()
        key = parts[0] + ":" + ":".join(map(norm, parts[1:]))
    elif key not in ("low", "high", "name", "missing", "threshold"):
        raise ValueError()
    if not re.fullmatch(
        r"\d{1,9}(\.\d{1,9})?" if key == "threshold" else r"\d{1,9}", value
    ):
        raise ValueError()
    price = int(Decimal(value) * NANO) if key == "threshold" else int(value)
    with db:
        if not price and ":" in key:
            db.execute("UPDATE tariffs SET value=0 WHERE code=?", (key,))
        elif price > 0:
            db.execute("INSERT OR REPLACE INTO tariffs VALUES(?,?)", (key, price))
        else:
            raise ValueError()


def screen(db):
    cfg = config(db)
    return (
        f"<b>Аренда за 24 часа · S</b>\nДо {Decimal(cfg['threshold']) / NANO} TON · {cfg['low']}\nОт порога · {cfg['high']}\nБез оценки · {cfg['missing']}\n\nИсключения\n"
        + "\n".join(f"{k} · {v}" for k, v in cfg.items() if ":" in k)
    )[:3800]


async def fetch(session, path):
    async with session.get(
        "https://api.marketapp.org/v1/" + path, allow_redirects=False
    ) as response:
        if response.status != 200:
            raise ValueError()
        return await response.json()


async def update(db):
    token = market_vault.token(db)
    if not token:
        return
    cache = {}
    async with aiohttp.ClientSession(
        headers={"Authorization": token}, timeout=aiohttp.ClientTimeout(total=10)
    ) as session:
        for item, address in db.execute(
            """SELECT l.item,address FROM sol_leases l JOIN sol_pool p ON p.id=l.item LEFT JOIN quotes_s q ON q.item=l.item WHERE l.available AND slug NOT LIKE '@%' AND coalesce(q.checked,0)<unixepoch()-3600 ORDER BY coalesce(q.checked,0) LIMIT 80"""
        ).fetchall():
            if not re.fullmatch("[a-zA-Z0-9_-]{48}", address):
                continue
            try:
                nft = await fetch(session, f"nfts/{address}/")
                if nft["address"] != address:
                    continue
                model = next(
                    (
                        x["value"]
                        for x in nft["attributes"]
                        if x["trait_type"].lower() == "model"
                    ),
                    "",
                )
                c = nft["collection_address"]
                if not re.fullmatch("[a-zA-Z0-9_-]{48}", c):
                    continue
                if c not in cache:
                    await asyncio.sleep(0.6)
                    attrs = await fetch(session, f"collections/{c}/attributes/")
                    cache[c] = {
                        x["value"]: x.get("floor")
                        for group in attrs["attributes"]
                        if group["trait_type"].lower() == "model"
                        for x in group["values"]
                    }
                floor = int(cache[c].get(model) or 0)
                with db:
                    db.execute(
                        "INSERT OR REPLACE INTO quotes_s VALUES(?,?,?,unixepoch())",
                        (item, model, floor if 0 < floor < 2**63 else None),
                    )
                await asyncio.sleep(0.6)
            except (
                aiohttp.ClientError,
                TimeoutError,
                ValueError,
                KeyError,
                TypeError,
            ) as exc:
                logging.warning("No quote for item %s (%s)", item, type(exc).__name__)
                await asyncio.sleep(0.6)


async def worker(db):
    while True:
        try:
            await update(db)
        except Exception as e:
            logging.warning("Model pricing unavailable %s", type(e).__name__)
        await asyncio.sleep(120)
