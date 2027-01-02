"""First-touch attribution and one sponsor-verified reward per Telegram user."""

import asyncio
import logging
from types import SimpleNamespace
import re
import secrets
from html import escape
from pathlib import Path
from urllib.parse import urlencode

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.types import (
    CopyTextButton, FSInputFile, InlineKeyboardButton, InlineQueryResultCachedPhoto,
    SwitchInlineQueryChosenChat,
)

import captcha
import club
import mirrors
from icons import premium_button, rich


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS friend_settings(
        id INTEGER PRIMARY KEY, enabled INTEGER, reward INTEGER);
    INSERT OR IGNORE INTO friend_settings VALUES(1,1,2000);
    CREATE TABLE IF NOT EXISTS friend_blocks(uid INTEGER PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS friends(
        uid INTEGER PRIMARY KEY, inviter INTEGER NOT NULL, bot INTEGER NOT NULL,
        created INTEGER DEFAULT(unixepoch()), confirmed INTEGER, amount INTEGER DEFAULT 0,
        CHECK(uid!=inviter));
    CREATE TABLE IF NOT EXISTS friend_review(
        uid INTEGER PRIMARY KEY,due INTEGER NOT NULL DEFAULT 0,
        reason TEXT NOT NULL DEFAULT 'в очереди');
    CREATE INDEX IF NOT EXISTS review_due ON friend_review(due,uid);
    INSERT OR IGNORE INTO friend_review(uid) SELECT uid FROM friends WHERE confirmed IS NULL;
    UPDATE friend_review SET due=0,reason='в очереди'
        WHERE reason='ожидает вступления';
    CREATE INDEX IF NOT EXISTS friend_list ON friends(inviter,created);
    CREATE INDEX IF NOT EXISTS friend_dates ON friends(created);
    CREATE TABLE IF NOT EXISTS friend_photos(
        bot INTEGER, art TEXT, file_id TEXT, PRIMARY KEY(bot,art));
    CREATE INDEX IF NOT EXISTS child_user_lookup ON child_users(uid);
    """)


def reward(db):
    enabled, value = db.execute("SELECT enabled,reward FROM friend_settings").fetchone()
    return value if enabled else 0


def link(db, uid, username):
    club.register(db, uid)
    with db:
        db.execute("UPDATE sol_people SET invite=? WHERE uid=? AND invite IS NULL",
                   (secrets.token_urlsafe(12), uid))
        token = db.execute("SELECT invite FROM sol_people WHERE uid=?", (uid,)).fetchone()[0]
    return f"https://t.me/{username}?start=ref_{token}"


def attribute(db, uid, token, bot_id):
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            INSERT OR IGNORE INTO friends(uid,inviter,bot)
            SELECT :uid,p.uid,:bot FROM sol_people p
            WHERE p.invite=:token AND p.uid!=:uid
              AND EXISTS(SELECT 1 FROM friend_settings WHERE enabled)
              AND NOT EXISTS(SELECT 1 FROM sol_people WHERE uid=:uid)
              AND NOT EXISTS(SELECT 1 FROM audience WHERE uid=:uid)
              AND NOT EXISTS(SELECT 1 FROM child_users WHERE uid=:uid)
              AND NOT EXISTS(SELECT 1 FROM gate WHERE uid=:uid)
              AND NOT EXISTS(SELECT 1 FROM friend_blocks WHERE uid IN (p.uid,:uid))
            """, {"uid":uid,"bot":bot_id,"token":token})


        db.execute("""INSERT OR IGNORE INTO friend_review(uid,due)
            SELECT uid,unixepoch()+10 FROM friends WHERE uid=? AND confirmed IS NULL""",(uid,))


async def capture(handler, event, data):
    user = event.from_user
    if user and not user.is_bot and event.chat.type == "private" and user.id == event.chat.id:
        match = re.fullmatch(r"/start(?:@\w+)?\s+ref_([\w-]{1,60})", (event.text or "").strip())
        if match and user.id != data["manager"]:
            attribute(data["net"].db, user.id, match[1], data["bot"].id)
    return await handler(event, data)


def credit(db, uid):
    with db:
        db.execute("BEGIN IMMEDIATE")
        amount = reward(db)
        if not amount:
            return
        row = db.execute("""
            UPDATE friends SET confirmed=unixepoch(), amount=?
            WHERE uid=? AND confirmed IS NULL
              AND NOT EXISTS(SELECT 1 FROM friend_blocks b WHERE b.uid IN (friends.uid,friends.inviter))
            RETURNING inviter,bot""", (amount,uid)).fetchone()
        if row:
            db.execute("INSERT INTO sol_points(ref,uid,delta) VALUES(?,?,?)",
                       (f"friend:{uid}",row[0],amount))
            db.execute("DELETE FROM friend_review WHERE uid=?", (uid,))
            return row[0],row[1],amount


def stats(db, uid):
    return db.execute("""
        SELECT count(*),count(confirmed),coalesce(sum(amount),0)
        FROM friends WHERE inviter=?""", (uid,)).fetchone()


async def photo(db, bot, uid, art, text, rows):
    cache_art = "chrome-v1:" + art
    cached = db.execute("SELECT file_id FROM friend_photos WHERE bot=? AND art=?",
                        (bot.id,cache_art)).fetchone()
    path = Path(__file__).with_name(f"blue-{art}.jpg")
    try:
        sent = await bot.send_photo(uid, cached[0] if cached else FSInputFile(path),
                                    caption=text, parse_mode="HTML", reply_markup=club.kb(rows))
    except TelegramBadRequest:
        from cards import simple_keyboard
        plain = re.sub(r"</?tg-emoji[^>]*>", "", text)
        sent = await bot.send_photo(uid, FSInputFile(path), caption=plain, parse_mode="HTML",
                                    reply_markup=simple_keyboard(club.kb(rows)))
    if sent.photo:
        with db:
            db.execute("INSERT OR REPLACE INTO friend_photos VALUES(?,?,?)",
                       (bot.id,cache_art,sent.photo[-1].file_id))


async def qualify(db, main, user, owner):
    if user.is_bot or user.id == owner or not captcha.allowed(db,user.id,owner):
        return
    result = credit(db, user.id)
    if not result:
        return
    inviter, bot_id, amount = result
    count = stats(db, inviter)[1]
    text = (
        f"{rich('friends','👥')} <b>Новый реферал!</b>\n\n"
        f"{escape(user.full_name[:80])} выполнил условия спонсоров.\n"
        f"{rich('coin','🪙')} Начислено <b>+{club.points(amount)} S</b>\n\n"
        f"Выполнили условия: <b>{count}</b>\n"
        f"Баланс: <b>{club.points(club.balance(db, inviter))} S</b>"
    )
    try:
        bot = mirrors.client(main, bot_id)
        rows = [[club.key("Пригласить друга","share")],[club.key("Бесплатные NFT","free")]]
        try:
            await photo(db, bot, inviter, "reward", text, rows)
        except TelegramRetryAfter as exc:
            if exc.retry_after <= 5:
                await asyncio.sleep(exc.retry_after)
                await photo(db, bot, inviter, "reward", text, rows)
    except (KeyError, TelegramAPIError, TimeoutError, OSError):
        # The balance is committed before any notification.
        logging.warning("Referral notification could not be delivered")


def panel(db, uid, username, offset=None):
    total, done, earned = stats(db,uid)
    url = link(db,uid,username)
    amount = reward(db)
    intro = (f"Получай <b>{club.points(amount)} S</b>, когда новый друг пройдёт капчу "
             "и выполнит задания всех спонсоров. Для задания «Заявка» достаточно запроса по ссылке бота." if amount else "Начисление наград приостановлено.")
    text = (f"{rich('friends','👥')} <b>Приглашай друзей</b>\n\n{intro}\n\n"
            f"Приглашено: {total}  ·  Выполнили: {done}\nВ ожидании: {total-done}\n"
            f"Заработано: <b>{club.points(earned)} S</b>\n\n<code>{url}</code>")
    rows = [[club.key("Пригласить друга","share",True)],
            [InlineKeyboardButton(text="Скопировать ссылку",copy_text=CopyTextButton(text=url))],
            [club.key("Мои друзья","friends:0")],[club.key("Назад","earn")]]
    if offset is not None:
        text = f"<b>Мои друзья · {total}</b>\n"
        for name, value, reason in db.execute("""
            SELECT p.name, f.amount,r.reason FROM friends f LEFT JOIN profiles p ON p.uid=f.uid LEFT JOIN friend_review r ON r.uid=f.uid
            WHERE f.inviter=? ORDER BY f.created DESC,f.uid DESC LIMIT 8 OFFSET ?""",(uid,offset)):
            status = f"+{club.points(value)} S" if value else (reason or "в очереди").split(" · ")[0]
            text += f"\n{escape((name or 'Друг')[:34])} · {status}"
        if not total:
            text += "\nЗдесь появятся друзья, которые перешли по твоей ссылке."
        rows = []
        club.pager(rows,total,offset,8,"friends")
        rows.append([club.key("Назад","refer")])
    return text, rows


def invitation(url, premium):
    gift = rich("gift","🎁") if premium else "🎁"
    arrow = rich("nft","💎") if premium else "💎"
    return (f"{gift} <b>ТУТ БЕСПЛАТНАЯ АРЕНДА NFT</b>\n\n"
            "Выполняй задания, собирай монеты S и бери NFT-подарок для профиля Telegram на 24 часа.\n\n"
            f"{arrow} <a href=\"{url}\">Выбрать подарок в Solutions</a>")


async def share(db, bot, user, username):
    url = link(db,user.id,username)
    profile = await bot.me()
    rows = [[InlineKeyboardButton(text="Выбрать NFT",url=url)]]
    if profile.supports_inline_queries:
        picker = SwitchInlineQueryChosenChat(query="solik", allow_user_chats=True, allow_group_chats=True)
        rows.append([InlineKeyboardButton(text="Отправить другу",switch_inline_query_chosen_chat=picker)])
    else:
        query = urlencode({"url":url,"text":"🎁 Тут бесплатная аренда NFT на 24 часа за монеты S!"})
        rows.append([InlineKeyboardButton(text="Поделиться ссылкой",url="https://t.me/share/url?"+query)])
    await photo(db,bot,user.id,"invite",invitation(url,user.is_premium),rows)


async def inline(query, net, bot, username):
    db = net.db
    row = db.execute("SELECT file_id FROM friend_photos WHERE bot=? AND art='chrome-v1:invite'",(bot.id,)).fetchone()
    results = []
    if row and query.query.strip()=="solik" and not query.from_user.is_bot:
        url = link(db,query.from_user.id,username)
        results.append(InlineQueryResultCachedPhoto(
            id="solik", photo_file_id=row[0], parse_mode="HTML",
            caption=invitation(url,query.from_user.is_premium),
            reply_markup=club.kb([[InlineKeyboardButton(text="Выбрать NFT",url=url)]])
        ))
    await query.answer(results,is_personal=True,cache_time=0)


def admin_panel(db, params, key):
    with db:
        if len(params)==2:
            action, number = params[0], int(params[1])
            if action == "enabled" and number in (0,1):
                db.execute("UPDATE friend_settings SET enabled=?",(number,))
            elif action == "amount" and 100 <= number <= 100000:
                db.execute("UPDATE friend_settings SET reward=?",(number,))
            elif action == "block":
                db.execute("INSERT OR IGNORE INTO friend_blocks VALUES(?)",(number,))
            elif action == "allow":
                db.execute("DELETE FROM friend_blocks WHERE uid=?",(number,))
    on, amount = db.execute("SELECT enabled,reward FROM friend_settings").fetchone()
    total, done, paid, today, week = db.execute("""
        SELECT count(*),count(confirmed),coalesce(sum(amount),0),
        count(*) FILTER(WHERE created>=unixepoch('now','+3 hours','start of day','-3 hours')),
        count(*) FILTER(WHERE created>=unixepoch()-604800) FROM friends""").fetchone()
    text = (f"<b>Рефералы</b> · {club.points(amount)} S\nВсего {total} · выполнили {done} · ожидают {total-done}"
            f"\nСегодня {today} · за 7 дней {week}\nНачислено {club.points(paid)} S\n\n"
            "<b>Лидеры</b> · выполнили / приглашено")
    rows = [[key("Выключить" if on else "Включить",f"adm:friends:enabled:{1-on}")],
            [key(f"{v} S",f"adm:friends:amount:{v}") for v in (1000,2000,3000)]]
    for uid, count, hits, burst, blocked in db.execute("""
        SELECT inviter,count(*),count(confirmed),sum(created>=unixepoch()-600),
        EXISTS(SELECT 1 FROM friend_blocks WHERE uid=inviter)
        FROM friends GROUP BY inviter ORDER BY 5 DESC,(sum(created>=unixepoch()-600)>=10) DESC,3 DESC,2 DESC LIMIT 5"""):
        flag = " · проверить всплеск" if burst >= 10 else ""
        text += f"\n{uid} · {hits}/{count}{flag}"
        action = "allow" if blocked else "block"
        label = "Разрешить" if blocked else "Остановить"
        rows.append([key(f"{label} выплаты · {uid}", f"adm:friends:{action}:{uid}")])
    text += "\n\nПроверка по ID пригласившего · /refcheck ID\n<b>Последние начисления</b>"
    for uid, value in db.execute("SELECT inviter,amount FROM friends WHERE confirmed IS NOT NULL ORDER BY confirmed DESC LIMIT 6"):
        text += f"\n{uid} · +{club.points(value)} S"
    return text, rows


def enqueue(db, uid):
    """Prioritize a saved referral after captcha or a sponsor membership event."""
    with db:
        db.execute("""INSERT INTO friend_review(uid,due)
            SELECT uid,unixepoch()+2 FROM friends WHERE uid=? AND confirmed IS NULL
            ON CONFLICT(uid) DO UPDATE SET due=min(due,excluded.due)""",(uid,))


def status(db, uid, reason, delay):
    with db:
        db.execute("""UPDATE friend_review SET reason=?,due=unixepoch()+?
            WHERE uid=?""",(reason,delay,uid))


def review_campaigns(db,uid):
    # Keep the original campaign ID for requests that filled the final slot.
    return db.execute("""
        SELECT id,channel,title,requests FROM campaigns WHERE active=1
        UNION
        SELECT c.id,c.channel,c.title,c.requests FROM sponsor_hits h
        JOIN campaigns c ON c.id=h.campaign JOIN friends f ON f.uid=h.uid
        WHERE h.uid=? AND h.at>=f.created AND c.used>=c.goal
        AND NOT EXISTS(SELECT 1 FROM campaigns a WHERE a.active=1 AND a.channel=c.channel)
        AND (h.joined=0 OR NOT EXISTS(SELECT 1 FROM campaigns WHERE active=1))
        ORDER BY id
        """,(uid,)).fetchall()


async def recheck(db, main, uid, owner):
    import sponsors
    row = db.execute("""SELECT f.inviter,p.name,unixepoch()-f.created FROM friends f
        LEFT JOIN profiles p ON p.uid=f.uid WHERE f.uid=? AND f.confirmed IS NULL""",(uid,)).fetchone()
    if not row:
        with db:
            db.execute("DELETE FROM friend_review WHERE uid=?", (uid,))
        return
    if uid == owner or not reward(db) or db.execute(
        "SELECT 1 FROM friend_blocks WHERE uid IN (?,?)",(uid,row[0])).fetchone():
        return status(db,uid,"выплаты приостановлены",600)
    if not captcha.allowed(db,uid,owner):
        return status(db,uid,"ожидает капчу",3600)
    # Include completed campaigns that closed while a join request was pending.
    channels = review_campaigns(db,uid)
    if not channels:
        return status(db,uid,"нет активных спонсоров",300)
    delay = 60 if row[2] < 900 else 900 if row[2] < 86400 else 21600
    verified = set()
    for c in channels:
        if sponsors.valid_request(db,c,uid):
            continue
        channel = c["channel"]
        title = " ".join((c["title"] or str(channel)).split())[:45]

        try:
            member = await main.get_chat_member(channel,uid)
        except TelegramRetryAfter as exc:
            status(db,uid,"повтор после лимита Telegram",exc.retry_after+2)
            raise
        except (TelegramAPIError,TimeoutError,OSError):
            return status(db,uid,f"ошибка проверки Telegram · {title}",120)
        if not sponsors.is_member(member):
            if sponsors.valid_request(db,c,uid):
                continue
            reason = "нет заявки по ссылке" if c["requests"] else "ожидает вступления"
            return status(db,uid,f"{reason} · {title}",delay)
        verified.add(c["id"])
        if len(channels)>1:
            await asyncio.sleep(.2)
    if channels != review_campaigns(db,uid) or any(
        c["id"] not in verified and not sponsors.valid_request(db,c,uid) for c in channels
    ):
        return status(db,uid,"список изменился",5)
    user = SimpleNamespace(id=uid,full_name=row[1] or "Друг",is_bot=False)
    await qualify(db,main,user,owner)


async def worker(db, main, owner):
    while True:
        try:
            row = db.execute("""SELECT uid FROM friend_review
                WHERE due<=unixepoch() ORDER BY due,uid LIMIT 1""").fetchone()
            if not row:
                await asyncio.sleep(2)
                continue
            status(db,row[0],"идёт проверка",120)
            await recheck(db,main,row[0],owner)
            await asyncio.sleep(.35)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after+1)
        except Exception:
            logging.exception("Referral review failed")
            await asyncio.sleep(5)


def report(db, inviter):
    total, done, earned = stats(db,inviter)
    lines = [f"Пригласил {inviter} · зачтено {done} из {total} · {earned} S"]
    if not total:
        lines.append("Нет сохранённых приглашений. Нужен первый запуск по личной ссылке.")
    if not reward(db):
        lines.append("Начисления отключены.")
    for uid,amount,confirmed,reason in db.execute("""
        SELECT f.uid,f.amount,f.confirmed,r.reason FROM friends f
        LEFT JOIN friend_review r ON r.uid=f.uid WHERE f.inviter=?
        ORDER BY f.confirmed IS NOT NULL,f.created DESC LIMIT 25""",(inviter,)):
        if confirmed is None:
            enqueue(db,uid)
        label = f"+{amount} S" if confirmed is not None else reason or "в очереди"
        lines.append(f"{uid} · {label}")
    if done < total:
        lines.append("Ожидающие из списка отправлены на повторную проверку.")
    return "\n".join(lines)

