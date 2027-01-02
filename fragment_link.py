"""User confirms the Fragment session. Never store the connection URL."""

import json, re
from urllib.parse import urlsplit, parse_qs
from aiogram.types import InlineKeyboardButton, ForceReply
import leased
import pricing


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS fragment_checks(
        job INTEGER PRIMARY KEY, due INTEGER, deadline INTEGER)""")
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
    cost = pricing.rate(db, item)
    if club.balance(db, uid) < cost:
        raise ValueError("Недостаточно S.")
    if not leased.eligible(leased.lease(db, item)):
        raise ValueError("Лот недоступен.")
    sent = await message.answer(
        f"Открой fragment.com со своим Telegram → Connect TON → QR → Copy Link. Ответь на это сообщение ссылкой TonConnect. После отправки зарезервирую {club.points(cost)} S. Пароли и коды не нужны.",
        reply_markup=ForceReply(),
    )
    with db:
        db.execute("INSERT OR REPLACE INTO fragment_rates VALUES(?,?)", (uid, cost))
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
        raise ValueError("Ссылка больше не ожидается. Открой карточку заново.")
    item = row[0]
    url = validate(message.text.strip())
    await leased.sync(db)
    if not leased.eligible(leased.lease(db, item)):
        raise ValueError("Лот недоступен.")
    saved = db.execute("SELECT cost FROM fragment_rates WHERE uid=?", (uid,)).fetchone()
    if not saved:
        raise ValueError("Открой карточку заново.")
    job = club.book(db, uid, item, "rent", saved[0])
    with db:
        db.execute("UPDATE sol_fragment SET job=? WHERE uid=?", (job, uid))
        db.execute(
            "INSERT INTO fragment_checks VALUES(?,unixepoch()+20,unixepoch()+300)",
            (job,),
        )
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
    slug = db.execute("SELECT slug FROM sol_pool WHERE id=?", (item,)).fetchone()[0]
    if not slug.startswith("@"):
        return await message.answer(
            f"{slug} · заявка №{job}\nFragment → My Assets → Gifts → Display on Telegram. Выбери свой профиль. Не нажимай Transfer to Telegram или Link Wallet to Account.\nПодтверди показ. Если подарок не виден, обратись в поддержку.",
            reply_markup=club.with_home(
                [
                    [
                        InlineKeyboardButton(
                            text="Открыть Fragment", url="https://fragment.com"
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="Инструкция",
                            url="https://telegra.ph/Kak-privyazat-arendovannuyu-NFT-k-Telegram-11-01",
                        )
                    ],
                    [club.key("Проверить показ", f"assigned:{job}")],
                ]
            ),
        )
    await message.answer(
        "В Fragment назначь имя своему профилю и включи его в Telegram. Подтверди назначение ниже. 5 минут начнутся после проверки.",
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
    WHERE j.uid=? AND j.id=? AND j.state='pending'""",
        (uid, job),
    ).fetchone()
    if not row:
        raise ValueError("Нет ожидающей аренды.")
    if row[0].startswith("@"):
        chat = await bot.get_chat(uid)
        names = [chat.username or "", *(chat.active_usernames or [])]
        if row[0][1:].lower() not in {n.lower() for n in names}:
            raise ValueError("Имя пока не видно на твоём профиле.")
    else:
        offset = ""
        for _ in range(10):
            page = await bot.get_user_gifts(user_id=uid, offset=offset, limit=100)
            if any(
                (getattr(g.gift, "name", "") or "").lower() == row[0].lower()
                for g in page.gifts
            ):
                break
            if not page.next_offset or offset == page.next_offset:
                raise ValueError(
                    "Подарок пока не виден. Проверь Display on Telegram или напиши в поддержку."
                )
            offset = page.next_offset
        else:
            raise ValueError("Нужна проверка подарка через поддержку.")
    await leased.sync(db)
    club.finish(db, job, "issued")
    return f"{row[0]} · аренда на 5 минут подтверждена."


async def check_pending(db, bot, owner):
    import club
    from aiogram.exceptions import TelegramAPIError

    with db:
        db.execute(
            "DELETE FROM fragment_checks WHERE job IN (SELECT id FROM sol_jobs WHERE state!='pending')"
        )
        row = db.execute("""SELECT job,uid,deadline<=unixepoch() FROM fragment_checks
            JOIN sol_jobs ON id=job WHERE due<=unixepoch() AND state='pending' ORDER BY due LIMIT 1""").fetchone()
        if not row:
            return
        job, uid, last = row
        db.execute("UPDATE fragment_checks SET due=unixepoch()+20 WHERE job=?", (job,))
    try:
        result = await verify(db, bot, uid, job)
    except (ValueError, TelegramAPIError, TimeoutError):
        if (
            last
            and owner
            and db.execute(
                "SELECT 1 FROM sol_jobs WHERE id=? AND state='pending'", (job,)
            ).fetchone()
        ):
            await club.notify(
                bot,
                owner,
                f"№{job} · Fragment. За 5 минут показ не подтверждён. Проверь вручную через /nftadmin. До проверки лот занят.",
            )
            with db:
                db.execute(
                    "UPDATE fragment_checks SET due=unixepoch()+120, deadline=unixepoch()+3600 WHERE job=?",
                    (job,),
                )
        return
    await club.notify(bot, uid, result)
