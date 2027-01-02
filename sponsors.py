"""Sponsor campaigns shared by the main bot and managed mirrors."""

import time
from aiogram.types import InlineKeyboardMarkup, CallbackQuery
from aiogram.exceptions import TelegramAPIError
from icons import premium_button, rich
from cards import show_card

BONUS = 500
checking = set()
recent = {}


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS campaigns(id INTEGER PRIMARY KEY,channel INTEGER,title TEXT,url TEXT,goal INTEGER,style TEXT,icon TEXT,requests INTEGER,active INTEGER DEFAULT 1,used INTEGER DEFAULT 0);
    CREATE UNIQUE INDEX IF NOT EXISTS active_sponsor ON campaigns(channel) WHERE active=1;
    CREATE TABLE IF NOT EXISTS sponsor_hits(channel INTEGER,uid INTEGER,campaign INTEGER,joined INTEGER,at INTEGER DEFAULT(unixepoch()),PRIMARY KEY(channel,uid));
    CREATE INDEX IF NOT EXISTS hits_by_user ON sponsor_hits(uid, campaign);
    CREATE INDEX IF NOT EXISTS campaign_hits ON sponsor_hits(campaign,joined);
    CREATE TABLE IF NOT EXISTS sponsor_seen(campaign INTEGER,uid INTEGER,already INTEGER,PRIMARY KEY(campaign,uid));
    CREATE TABLE IF NOT EXISTS sponsor_requests(campaign INTEGER,uid INTEGER,PRIMARY KEY(campaign,uid));
    CREATE TABLE IF NOT EXISTS sponsor_start(uid INTEGER,bot INTEGER,arg TEXT,PRIMARY KEY(uid,bot));
    CREATE TABLE IF NOT EXISTS sponsor_draft(owner INTEGER PRIMARY KEY,step TEXT,title TEXT,url TEXT,channel INTEGER,goal INTEGER,style TEXT,mode TEXT,expires INTEGER,nonce TEXT);
    CREATE TABLE IF NOT EXISTS sponsor_channels(channel INTEGER PRIMARY KEY,title TEXT);
    """)
    with db:
        db.execute("UPDATE sponsor_draft SET step='confirm' WHERE step='saving'")


def active(db):
    return db.execute("SELECT * FROM campaigns WHERE active=1 ORDER BY id").fetchall()


def record_request(db, event):
    invite = event.invite_link
    if not invite or event.from_user.is_bot:
        return
    with db:
        saved = db.execute(
            """INSERT OR IGNORE INTO sponsor_requests SELECT id,? FROM campaigns WHERE active AND requests AND channel=? AND url=?""",
            (event.from_user.id, event.chat.id, invite.invite_link),
        ).rowcount
    if saved:
        import referrals
        referrals.enqueue(db,event.from_user.id)


def valid_request(db, campaign, uid):
    """Only Telegram join requests recorded for this exact campaign count."""
    return bool(campaign["requests"] and db.execute("""
        SELECT 1 FROM sponsor_requests r WHERE r.campaign=? AND r.uid=?
        AND NOT EXISTS (SELECT 1 FROM sponsor_hits h
            WHERE h.channel=? AND h.uid=r.uid AND h.joined=1)
        """,(campaign["id"],uid,campaign["channel"])).fetchone())


def membership(db, channel, uid, joined):
    recent.pop((id(db), uid), None)
    with db:
        if joined:
            db.execute(
                "UPDATE sponsor_hits SET joined=1 WHERE uid=? AND channel=?",
                (uid, channel),
            )
        else:
            db.execute(
                "DELETE FROM sponsor_requests WHERE uid=? AND campaign IN (SELECT id FROM campaigns WHERE channel=?)",
                (uid, channel),
            )


def credit(db, c, uid, joined, counted):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            "SELECT 1 FROM campaigns WHERE id=? AND active AND used<goal", (c["id"],)
        ).fetchone():
            return 0
        if not db.execute(
            "INSERT OR IGNORE INTO sponsor_hits(channel,uid,campaign,joined) VALUES(?,?,?,?)",
            (c["channel"], uid, c["id"], int(joined)),
        ).rowcount:
            if joined:
                db.execute(
                    "UPDATE sponsor_hits SET joined=1 WHERE channel=? AND uid=?",
                    (c["channel"], uid),
                )
            return 0
        db.execute(
            "INSERT INTO sol_points(ref,uid,delta) VALUES(?,?,?)",
            (f"sp:{c['channel']}:{uid}", uid, BONUS),
        )
        if not counted:
            return BONUS
        db.execute(
            "UPDATE campaigns SET used=used+1,active=(used+1<goal) WHERE id=?",
            (c["id"],),
        )
        return BONUS


def is_member(member):
    return member.status in {"member", "creator", "administrator"} or (
        member.status == "restricted" and member.is_member
    )


async def check(db, bot, uid, award=False, *, cached=False, verified=None):
    channels = active(db)
    if not channels:
        return [], 0, False
    cache_key = (id(db), uid)
    signature = tuple(c["id"] for c in channels)
    if cached and not award and cache_key in recent:
        stamp, previous = recent[cache_key]
        if previous == signature and time.monotonic() - stamp < 45:
            return [], 0, False
    recent.pop(cache_key, None)
    if uid in checking:
        return channels, 0, True
    checking.add(uid)
    try:
        ok = set()
        total = 0
        failed = False
        for c in channels:
            try:
                joined = is_member(await bot.get_chat_member(c["channel"], uid))
            except (TelegramAPIError, TimeoutError):
                failed = True
                continue
            if joined and verified is not None:
                verified.add(c["id"])
            request = valid_request(db,c,uid)
            hit = db.execute(
                "SELECT joined FROM sponsor_hits WHERE channel=? AND uid=?",
                (c["channel"], uid),
            ).fetchone()
            with db:
                db.execute(
                    "INSERT OR IGNORE INTO sponsor_seen VALUES(?,?,?)",
                    (c["id"], uid, int(joined and not request)),
                )
            already = db.execute(
                "SELECT already FROM sponsor_seen WHERE campaign=? AND uid=?",
                (c["id"], uid),
            ).fetchone()[0]
            if c["requests"] and not request and not hit and not already:
                continue
            if not joined and not request:
                continue
            if award:
                total += credit(db, c, uid, joined, not already)
            if hit or award:
                ok.add(c["id"])
        missing = [c for c in active(db) if c["id"] not in ok]
        if not missing:
            if len(recent) >= 10000:
                recent.pop(next(iter(recent)))
            recent[cache_key] = (time.monotonic(), signature)
        return missing, total, failed
    finally:
        checking.discard(uid)


def card(channels, bonus=0, failed=False, *, preview=False):
    rows = []
    text = rich("sponsor", "📣") + " <b>Спонсоры Solutions</b>\n"
    if bonus:
        text += f"Начислено <b>+{bonus:,} S</b>\n".replace(",", " ")
    if channels:
        text += "<blockquote>Подпишись на каналы, вступи в группы и нажми «Проверить». За каждое задание — 500 S один раз.</blockquote>"
        if any(c["requests"] for c in channels):
            text += (
                "\nДля задания «Заявка» достаточно отправить заявку. Подтверждённая ботом заявка учитывается и для бонуса за друга."
            )
        if len(channels) > 10:
            text += (
                f"\nПоказано 10 из {len(channels)}. Остальные откроются после проверки."
            )
        for c in channels[:10]:
            rows.append(
                [
                    premium_button(
                        text=("Заявка · " if c["requests"] else "") + c["title"],
                        url=c["url"],
                    ).model_copy(
                        update={"style": c["style"], "icon_custom_emoji_id": c["icon"]}
                    )
                ]
            )
        if failed:
            text += "\nПроверка временно недоступна. Повтори позже."
        if preview:
            text += "\nПредпросмотр владельца · без начислений"
            rows.append([premium_button(text="В меню", callback_data="menu:home")])
        else:
            rows.append([premium_button(text="Проверить", callback_data="sp:check")])
    else:
        text += "Все задания выполнены." if bonus else "Сейчас нет новых заданий."
        rows.append([premium_button(text="В меню", callback_data="menu:home")])
    rows.append([premium_button(text="Поддержка", callback_data="menu:helpdesk")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def guard(handler, event, data):
    cb = isinstance(event, CallbackQuery)
    msg = event.message if cb else event
    user = event.from_user
    if not msg or not user or msg.chat.type != "private" or msg.successful_payment:
        return await handler(event, data)
    uid = user.id
    action = event.data or "" if cb else ""
    text = msg.text or "" if not cb else ""
    cmd = text.partition(" ")[0].partition("@")[0]
    db = data["net"].db
    owner = data["manager"]
    client = data["bot"]
    if (
        action in ("menu:helpdesk", "aud:off", "menu:terms")
        or action.startswith("tk:")
        or cmd in ("/help", "/paysupport", "/terms", "/nftunlink")
        or (
            not cb
            and msg.reply_to_message
            and (msg.reply_to_message.text or "").startswith("Опиши вопрос")
        )
    ):
        return await handler(event, data)
    explicit = action in ("sp:check", "sp:list")
    if not explicit and (uid == owner or not active(db)):
        return await handler(event, data)
    if explicit:
        await event.answer()
    if cmd == "/start":
        with db:
            db.execute(
                "INSERT OR REPLACE INTO sponsor_start VALUES(?,?,?)",
                (uid, client.id, text.partition(" ")[2][:64]),
            )
    initial = active(db)
    pending_friend = db.execute("SELECT 1 FROM friends WHERE uid=? AND confirmed IS NULL", (uid,)).fetchone()
    verified = set()
    missing, bonus, failed = await check(
        db,
        data.get("sponsor_bot") or client,
        uid,
        action == "sp:check" and uid != owner,
        verified=verified,
        cached=cb and not pending_friend
        and not explicit
        and not action.startswith(("club:rent:", "club:fragment:", "club:daily")),
    )
    if pending_friend and cmd == "/start":
        import referrals
        referrals.enqueue(db,uid)
    # Apply the same campaign-specific request rule as the background reviewer.
    if pending_friend and initial and uid != owner:
        import referrals
        current = referrals.review_campaigns(db,uid)
        targets = {c["id"]:c for c in current}
        targets.update({c["id"]:c for c in initial})
        if all(c["id"] in verified or valid_request(db,c,uid) for c in targets.values()):
            await referrals.qualify(db, data.get("sponsor_bot") or client, user, owner)
    if missing or action == "sp:list":
        if cb and not explicit:
            await event.answer("Сначала выполни задания спонсоров.")
        caption, kb = card(missing, bonus, failed, preview=uid == owner)
        return await show_card(msg, "blue-quests", caption, kb, "HTML", edit=cb)
    with db:
        saved = db.execute(
            "DELETE FROM sponsor_start WHERE uid=? AND bot=? RETURNING arg",
            (uid, client.id),
        ).fetchone()
    if action == "sp:check":
        import club
        from aiogram.filters import CommandObject

        club.register(db, uid)
        if bonus:
            await msg.answer(f"Начислено +{bonus} S · баланс {club.balance(db, uid)} S")
        if msg.photo or getattr(msg,"animation",None):
            try:
                await msg.edit_reply_markup(reply_markup=None)
            except TelegramAPIError:
                pass
        incoming = msg.model_copy(
            update={"from_user": user, "text": "/start", "photo": None, "caption": None}
        )
        return await data["resume_start"](
            incoming,
            CommandObject(command="start", args=saved[0] if saved else ""),
            client,
            data["net"],
            owner,
            data["username"],
        )
    return await handler(event, data)
