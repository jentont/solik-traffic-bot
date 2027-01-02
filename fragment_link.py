"""MarketApp rental contract pairing and per-edition Telegram display verification."""

import hashlib
import json
import re
from urllib.parse import parse_qs, urlsplit

import leased
from icons import premium_button, rich


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS fragment_checks(
        job INTEGER PRIMARY KEY, due INTEGER, deadline INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS sol_fragment(
    uid INTEGER PRIMARY KEY, prompt INTEGER, item INTEGER, deadline INTEGER, job INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS sol_pairings(
        fingerprint BLOB PRIMARY KEY, job INTEGER UNIQUE NOT NULL)""")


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
            and url.startswith("tc://")
            and not parts.netloc and parts.path in ("", "/")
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
            return hashlib.sha256(bytes.fromhex(session)).digest()
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    raise ValueError("Скопируй свежую ссылку Connect TON с fragment.com.")


def actions():
    return [
        [premium_button(text="Как отобразить подарок?", url="https://telegra.ph/Kak-privyazat-arendovannuyu-NFT-k-Telegram-11-01")],
        [premium_button(text="Подключить Fragment", url="https://fragment.com/")],
    ]


def instructions(db, uid, item, offer):
    import club

    slug, cost, term, address = offer
    club.check_offer(db, item, *offer)
    if not address or not leased.eligible(leased.lease(db, item)):
        raise ValueError("Для этого подарка подключение недоступно.")
    if club.balance(db, uid) < cost:
        raise ValueError("Недостаточно S.")
    return (
        f"{rich('nft', '🔗')} <b>Привязка Fragment к NFT</b>\n\n"
        f"{rich('gift', '🎁')} {club.title(slug)} · {club.duration()} · {club.points(cost)} S\n\n"
        "Открой Fragment со своего аккаунта. Выбери Connect TON → QR → Copy Link. "
        "Ответь на это сообщение своей ссылкой TON Connect в течение 10 минут.\n\n"
        f"{rich('ticket', '📝')} Формат: <code>tc://...</code>\n\n"
        "Бот передаст ссылку <a href=\"https://api.marketapp.org/docs/\">сервису аренды</a> для подключения контракта и зарезервирует S. "
        "24 часа отсчитываются с начала аренды, даже если ты не отобразишь подарок в профиле."
    )


def remember(db, uid, item, offer, bot_id, message_id):
    import club

    origin = f"fragment:{bot_id}:{message_id}"
    with db:
        db.execute("DELETE FROM sol_confirmations WHERE uid=? AND origin=?", (uid, origin))
    club.check_offer(db, item, *offer)
    club.confirmation(db, uid, item, origin)


async def submit(db, message, owner):
    import club

    uid = message.from_user.id
    origin = f"fragment:{message.bot.id}:{message.reply_to_message.message_id}"
    row = db.execute(
        """SELECT token FROM sol_confirmations
           WHERE uid=? AND origin=? AND deadline>unixepoch()""", (uid, origin)
    ).fetchone()
    if not row:
        raise ValueError("Карточка устарела. Выбери подарок заново.")
    url = message.text.strip()
    fingerprint = validate(url)
    await leased.refresh(db)
    item, slug, cost, term, _, address = club.consume(db, uid, row[0])
    job = club.book(db, uid, item, "rent", cost, offer=(slug, cost, term, address),
                    pairing=fingerprint)
    try:
        result = await leased.api(address + "/tonconnect/", {"tonconnect_url": url}, db=db)
        status = str(result.get("status", "")).lower()
        if status in ("error", "failed", "rejected") or result.get("error") or result.get("success") is False:
            raise leased.Refusal()
        if status not in ("ok", "success", "connected", "confirmed", "ready") and result.get("success") is not True:
            raise ValueError("Статус подключения требует сверки.")
        club.finish(db, job, "issued")
    except leased.Refusal:
        club.finish(db, job, "cancel")
        raise ValueError("Подключение отклонено. S возвращены. Открой подарок заново.") from None
    except ValueError:
        await club.notify(message.bot, owner, f"Проверь статус заявки №{job} · /nftadmin")
        raise ValueError(f"Заявка №{job} на проверке. S в резерве. Повторять не нужно.") from None
    until = db.execute("SELECT until FROM sol_jobs WHERE id=?", (job,)).fetchone()[0]
    await message.answer(
        f"{club.title(slug)} · аренда №{job} до {club.stamp(until)} МСК\n\n"
        "Открой Fragment → My Assets → Gifts. Сверь номер подарка и выбери "
        "Display on Telegram для своего профиля.",
        reply_markup=club.with_home([[club.key("Мои NFT", "mine")]]),
    )


async def verify(db, bot, uid, job):
    import club

    row = db.execute(
        """SELECT p.slug FROM sol_jobs j JOIN sol_pool p ON p.id=j.item
    WHERE j.uid=? AND j.id=? AND j.state='pending'
    AND NOT EXISTS(SELECT 1 FROM sol_connection_started WHERE job=j.id)""",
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
    if db.execute("SELECT 1 FROM sol_jobs j JOIN sol_leases l ON l.item=j.item WHERE j.id=?", (job,)).fetchone():
        await leased.sync(db)
    club.finish(db, job, "issued")
    until = db.execute("SELECT until FROM sol_jobs WHERE id=?", (job,)).fetchone()[0]
    return f"{club.title(row[0])} · аренда подтверждена до {club.stamp(until)} МСК."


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
