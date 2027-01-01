"""User confirms the Fragment session. Never store the connection URL."""

import json, re
from urllib.parse import urlsplit, parse_qs
from aiogram.types import InlineKeyboardButton, ForceReply
import leased
import pricing


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sol_fragment(
    uid INTEGER PRIMARY KEY, prompt INTEGER, item INTEGER, deadline INTEGER, job INTEGER)""")


def validate(url):
    try:
        parts = urlsplit(url)
        params = parse_qs(parts.query, strict_parsing=True)
        (session,) = params["id"]
        (request,) = params["r"]
        payload = json.loads(request)
        manifest = urlsplit(payload["manifestUrl"])
        if (
            len(url) <= 4096
            and not parts.fragment
            and parts.scheme in ("tc", "https")
            and parts.netloc
            in ("", "app.tonkeeper.com", "tonkeeper.com", "connect.tonhub.com")
            and params["v"] == ["2"]
            and re.fullmatch("[a-fA-F0-9]{64}", session)
            and manifest.scheme == "https"
            and manifest.netloc == "fragment.com"
            and not manifest.query
            and not manifest.fragment
            and manifest.path.endswith(".json")
            and all(i["name"] in ("ton_addr", "ton_proof") for i in payload["items"])
            and any(i["name"] == "ton_addr" for i in payload["items"])
        ):
            return url
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    raise ValueError("Скопируй свежую ссылку Connect TON с fragment.com.")


async def prompt(db, message, uid, item):
    import club

    club.lot(db, uid, item)
    cost=pricing.rate(db,item)
    if club.balance(db, uid) < cost:
        raise ValueError("Недостаточно S.")
    if not db.execute(
        "SELECT 1 FROM sol_pool WHERE id=? AND slug LIKE '@%'", (item,)
    ).fetchone():
        raise ValueError()
    sent = await message.answer(
        f"Открой fragment.com со своим Telegram → Connect TON → копировать ссылку. Ответь на это сообщение ссылкой TonConnect. После отправки зарезервирую {club.points(cost)} S. Пароли и коды не нужны.",
        reply_markup=ForceReply(),
    )
    with db:
        db.execute("INSERT OR REPLACE INTO fragment_rates VALUES(?,?)",(uid,cost))
        db.execute(
            "INSERT OR REPLACE INTO sol_fragment VALUES(?,?,?,unixepoch()+600,NULL)",
            (uid, sent.message_id, item),
        )


async def submit(db, message, owner):
    import club

    uid = message.from_user.id
    row = db.execute(
        "SELECT item FROM sol_fragment WHERE uid=? AND prompt=? AND job IS NULL AND deadline>=unixepoch()",
        (uid, message.reply_to_message.message_id),
    ).fetchone()
    if not row:
        return
    item = row[0]
    url = validate(message.text.strip())
    await leased.sync(db)
    if not leased.eligible(leased.lease(db, item)):
        raise ValueError("Имя недоступно.")
    saved=db.execute("SELECT cost FROM fragment_rates WHERE uid=?",(uid,)).fetchone()
    if not saved:raise ValueError("Открой карточку заново.")
    job = club.book(db, uid, item, "rent", saved[0])
    with db:
        db.execute("UPDATE sol_fragment SET job=? WHERE uid=?", (job, uid))
    try:
        result = await leased.api(
            leased.lease(db, item)[0] + "/tonconnect/", {"tonconnect_url": url}, db=db
        )
        if result.get("status") in ("error", "failed") or result.get("error"):
            raise leased.Refusal()
    except leased.Refusal:
        club.finish(db, job, "cancel")
        raise ValueError("Fragment отклонил подключение. S возвращены.") from None
    except ValueError:
        await club.notify(
            message.bot, owner, f"Сверь подключение Fragment №{job} · /nftadmin"
        )
        raise ValueError(
            "Проверяю подключение. Не отправляй ссылку повторно."
        ) from None
    await message.answer(
        "В Fragment назначь имя своему профилю и включи его в Telegram. Подтверди назначение ниже. Сутки начнутся после проверки.",
        reply_markup=club.with_home(
            [
                [
                    InlineKeyboardButton(
                        text="Открыть Fragment", url="https://fragment.com"
                    )
                ],
                [club.key("Проверить назначение", f"assigned:{job}")],
            ]
        ),
    )


async def verify(db, bot, uid, job):
    import club

    row = db.execute(
        """SELECT p.slug FROM sol_jobs j JOIN sol_pool p ON p.id=j.item
    WHERE j.uid=? AND j.id=? AND j.state='pending' AND p.slug LIKE '@%'""",
        (uid, job),
    ).fetchone()
    if not row:
        raise ValueError("Нет ожидающей аренды.")
    chat = await bot.get_chat(uid)
    names = [chat.username or "", *(chat.active_usernames or [])]
    if row[0][1:].lower() not in {n.lower() for n in names}:
        raise ValueError("Имя пока не видно на твоём профиле.")
    await leased.sync(db)
    club.finish(db, job, "issued")
    return f"{row[0]} · аренда на 24 часа подтверждена."
