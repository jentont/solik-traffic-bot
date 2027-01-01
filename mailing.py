"""Immutable campaign snapshots, Moscow schedules and keyboard editor."""

import json, time, re, datetime as dt
from urllib.parse import urlsplit
from aiogram import Router, F
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import (
    InlineKeyboardButton as B,
    InlineKeyboardMarkup,
    ForceReply,
    BufferedInputFile,
    MessageEntity,
)
from aiogram.exceptions import TelegramBadRequest
from admin import owner_only, key, render
import mirrors

router = Router()
MSK = dt.timezone(dt.timedelta(hours=3))


def setup(db):
    db.executescript("""
 CREATE TABLE IF NOT EXISTS mail_config(owner INTEGER PRIMARY KEY,buttons TEXT DEFAULT '[]',schedule TEXT DEFAULT '12:00',template INTEGER,next INTEGER);
 CREATE TABLE IF NOT EXISTS mail_input(owner INTEGER PRIMARY KEY,prompt INTEGER,action TEXT,expires INTEGER);
 CREATE TABLE IF NOT EXISTS mail_snapshot(job INTEGER PRIMARY KEY,buttons TEXT,targets TEXT,payload TEXT,auto TEXT);
 CREATE TABLE IF NOT EXISTS mail_children(job INTEGER,bot INTEGER,uid INTEGER,state TEXT,PRIMARY KEY(job,bot,uid));
 CREATE INDEX IF NOT EXISTS child_queue ON mail_children(job,state);
 CREATE TABLE IF NOT EXISTS mail_selection(owner INTEGER,bot INTEGER,PRIMARY KEY(owner,bot));
 """)


def config(db, owner):
    with db:
        db.execute("INSERT OR IGNORE INTO mail_config(owner) VALUES(?)", (owner,))
    return db.execute(
        "SELECT buttons,schedule,template,next FROM mail_config WHERE owner=?", (owner,)
    ).fetchone()


def next_time(rule: str, now: int) -> int:
    if rule.isdecimal() and 5 <= int(rule) <= 525600:
        return now + int(rule) * 60
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", rule):
        raise ValueError()
    hour, minute = map(int, rule.split(":"))
    at = dt.datetime.fromtimestamp(now, MSK).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    return int(at.timestamp()) + (86400 if at.timestamp() <= now else 0)


def parse_button(message):
    parts = message.text.strip().split()
    color = (
        parts.pop()
        if parts and parts[-1] in ("primary", "success", "danger", "default")
        else "default"
    )
    url = parts.pop()
    name = " ".join(parts)
    u = urlsplit(url)
    if (
        not name
        or len(name) > 48
        or u.scheme not in ("https", "http")
        or not u.hostname
        or len(url) > 512
    ):
        raise ValueError()
    icon = next(
        (x.custom_emoji_id for x in message.entities or [] if x.custom_emoji_id), None
    )
    if icon:
        entity = next(x for x in message.entities if x.custom_emoji_id)
        name = name.replace(entity.extract_from(message.text), "", 1).strip()
    if not name:
        raise ValueError()
    return dict(
        text=name,
        url=url,
        style=None if color == "default" else color,
        icon_custom_emoji_id=icon,
    )


def markup(buttons, icons=True):
    rows = [
        [B(**(b if icons else {**b, "icon_custom_emoji_id": None})) for b in row]
        for row in buttons
    ]
    return InlineKeyboardMarkup(
        inline_keyboard=rows + [[B(text="Отключить рассылку", callback_data="aud:off")]]
    )


def move(rows, i, j, op):
    if op == "left" and j > 0:
        rows[i].insert(j - 1, rows[i].pop(j))
    elif op == "right" and j + 1 < len(rows[i]):
        rows[i].insert(j + 1, rows[i].pop(j))
    elif op == "delete":
        rows[i].pop(j)
    elif op in ("up", "down"):
        target = i + (-1 if op == "up" else 1)
        if 0 <= target < len(rows) and len(rows[target]) < 8:
            rows[target].append(rows[i].pop(j))
    return [r for r in rows if r]


def save(db, uid, buttons):
    if len(buttons) > 10 or any(len(r) > 8 for r in buttons):
        raise ValueError()
    with db:
        db.execute(
            "UPDATE mail_config SET buttons=? WHERE owner=?", (json.dumps(buttons), uid)
        )


@router.callback_query(F.data.startswith("mail:"))
async def settings(call, manager, net):
    if not owner_only(call, manager) or mirrors.current.get():
        return await call.answer("Нет доступа")
    await call.answer()
    db = net.db
    msg = call.message
    _, op, *args = call.data.split(":")
    raw, rule, template, at = config(db, manager)
    buttons = json.loads(raw)
    rows = []
    if op in ("add", "edit", "schedule"):
        text = (
            "Пришли интервал в минутах от 5 или время МСК, например 16:30. Смена времени отключит автозапуск до подтверждения."
            if op == "schedule"
            else "Ответь текстом кнопки, URL и цветом. Например, Каталог https://t.me/SolikStarsBot success. Цвета · default, primary, success, danger. В начало можно добавить премиум-эмодзи."
        )
        prompt = await msg.answer(text, reply_markup=ForceReply())
        with db:
            db.execute(
                "INSERT OR REPLACE INTO mail_input VALUES(?,?,?,unixepoch()+600)",
                (manager, prompt.message_id, call.data),
            )
        return
    if op in ("auto", "off"):
        if op == "off":
            with db:
                db.execute("UPDATE mail_config SET next=NULL WHERE owner=?", (manager,))
            at = None
        label = (
            dt.datetime.fromtimestamp(at, MSK).strftime("%d.%m %H:%M МСК")
            if at
            else "выключена"
        )
        text = (
            f"Авторассылка · {label}\nПериод · {rule}"
            + (" МСК" if ":" in rule else " мин.")
            + "\nНовое сообщение заменит прежнее после подтверждения."
        )
        rows = [
            [key("Настроить время", "mail:schedule")],
            [key("Сообщение и предпросмотр", "aud:new:auto")],
        ]
        if at:
            rows.append([key("Выключить", "mail:off")])
    elif op in ("mirrors", "select"):
        if op == "select":
            bid = int(args[0])
            with db:
                if not db.execute(
                    "DELETE FROM mail_selection WHERE owner=? AND bot=?", (manager, bid)
                ).rowcount:
                    db.execute("INSERT INTO mail_selection VALUES(?,?)", (manager, bid))
        text = "Выбери зеркала. Каждое отправит сообщение только своей аудитории."
        shops = db.execute(
            "SELECT bot,username,bot IN (SELECT bot FROM mail_selection WHERE owner=?) FROM managed_shops WHERE enabled AND owner=? ORDER BY bot",
            (manager, manager),
        ).fetchall()
        rows = [
            [key(("✓ " if selected else "") + "@" + name, f"mail:select:{bid}")]
            for bid, name, selected in shops[:85]
        ]
        if shops:
            rows.append(
                [
                    key("Все зеркала", "aud:new:all"),
                    key("Выбранные", "aud:new:selected"),
                ]
            )
        rows.append([key("Управление зеркалами", "child:list")])
    elif op == "item":
        i, j = map(int, args)
        text = "Выбери действие"
        rows = [
            [key(label, f"mail:{action}:{i}:{j}") for action, label in group]
            for group in [
                [("edit", "Изменить"), ("delete", "Удалить")],
                [("left", "←"), ("right", "→"), ("up", "↑"), ("down", "↓")],
            ]
        ]
        return await render(msg, text, rows, "mail:buttons")
    else:
        if op in ("left", "right", "up", "down", "delete"):
            try:
                buttons = move(buttons, int(args[0]), int(args[1]), op)
                save(db, manager, buttons)
            except IndexError:
                pass
        if op == "preview":
            await preview_copy(msg.bot, manager, None, buttons)
            return
        text = "Кнопки для новых рассылок · нажми на кнопку для изменения."
        for i, row in enumerate(buttons):
            rows.append(
                [key(b["text"], f"mail:item:{i}:{j}") for j, b in enumerate(row)]
            )
            rows.append([key("+ В этот ряд", f"mail:add:{i}")])
        rows.extend(
            [
                [key("+ В новый ряд", "mail:add:new")],
                [key("Предпросмотр", "mail:preview")],
            ]
        )
    await render(msg, text, rows, "aud:mail")


@router.message(F.reply_to_message, F.text)
async def input_reply(message, manager, net):
    if not owner_only(message, manager):
        raise SkipHandler()
    db = net.db
    with db:
        row = db.execute(
            "DELETE FROM mail_input WHERE owner=? AND prompt=? AND expires>unixepoch() RETURNING action",
            (manager, message.reply_to_message.message_id),
        ).fetchone()
    if not row:
        raise SkipHandler()
    _, op, *args = row[0].split(":")
    result = "Сохранено."
    try:
        if op == "schedule":
            rule = message.text.strip()
            next_time(rule, int(time.time()))
            with db:
                db.execute(
                    "UPDATE mail_config SET schedule=?,next=NULL WHERE owner=?",
                    (rule, manager),
                )
        else:
            buttons = json.loads(config(db, manager)[0])
            button = parse_button(message)
            if op == "edit":
                buttons[int(args[0])][int(args[1])] = button
            elif args[0] == "new":
                buttons.append([button])
            else:
                buttons[int(args[0])].append(button)
            save(db, manager, buttons)
    except (IndexError, ValueError):
        result = "Проверь формат и повтори ввод."
    await render(
        message, result, [], "mail:auto" if op == "schedule" else "mail:buttons", False
    )


async def preview_copy(bot, owner, mid, buttons):
    for icons in (True, False):
        try:
            kb = markup(buttons, icons)
            if mid:
                return await bot.copy_message(
                    chat_id=owner, from_chat_id=owner, message_id=mid, reply_markup=kb
                )
            return await bot.send_message(owner, "Предпросмотр", reply_markup=kb)
        except TelegramBadRequest:
            if not icons or not any(
                b.get("icon_custom_emoji_id") for r in buttons for b in r
            ):
                raise
            for r in buttons:
                for b in r:
                    b["icon_custom_emoji_id"] = None
            await bot.send_message(
                owner, "Telegram отклонил оформление. Повторяю без иконок."
            )


def snapshot(db, job, owner, mode):
    buttons, rule, *_ = config(db, owner)
    targets = (
        [
            r[0]
            for r in db.execute(
                "SELECT bot FROM managed_shops WHERE enabled AND owner=? AND (?='all' OR bot IN (SELECT bot FROM mail_selection WHERE owner=?))",
                (owner, mode, owner),
            )
        ]
        if mode in ("all", "selected")
        else [0]
    )
    if not targets:
        return False
    with db:
        db.execute(
            "INSERT INTO mail_snapshot VALUES(?,?,?,NULL,?)",
            (job, buttons, json.dumps(targets), rule if mode == "auto" else None),
        )
    return True


def enqueue(db, job, owner, targets):
    count = 0
    for bid in targets:
        if bid:
            count += db.execute(
                "INSERT INTO mail_children SELECT ?,bot,uid,'pending' FROM child_users WHERE bot=? AND NOT blocked AND NOT muted AND uid!=?",
                (job, bid, owner),
            ).rowcount
        else:
            count += db.execute(
                "INSERT INTO recipients SELECT ?,uid,'pending' FROM audience WHERE NOT blocked AND NOT muted AND uid!=?",
                (job, owner),
            ).rowcount
    return count


def schedule(db, owner, job):
    with db:
        row = db.execute(
            """UPDATE broadcasts SET state='scheduled' WHERE id=? AND owner=? AND state='draft' AND created>unixepoch()-1800 AND EXISTS(SELECT 1 FROM mail_snapshot WHERE job=? AND auto IS NOT NULL) RETURNING id""",
            (job, owner, job),
        ).fetchone()
        if not row:
            return False
        rule = db.execute(
            "SELECT auto FROM mail_snapshot WHERE job=?", (job,)
        ).fetchone()[0]
        db.execute(
            "UPDATE mail_config SET template=?,schedule=?,next=? WHERE owner=?",
            (job, rule, next_time(rule, int(time.time())), owner),
        )
        db.execute("DELETE FROM recipients WHERE job=?", (job,))
        return True


def tick(db, owner, now):
    row = db.execute(
        "SELECT template,schedule FROM mail_config WHERE owner=? AND next<=?",
        (owner, now),
    ).fetchone()
    if not row:
        return
    template, rule = row
    with db:
        if not db.execute(
            "UPDATE mail_config SET next=? WHERE owner=? AND next<=?",
            (next_time(rule, now), owner, now),
        ).rowcount:
            return
        if db.execute("SELECT 1 FROM broadcasts WHERE state='running'").fetchone():
            return
        job = db.execute(
            "INSERT INTO broadcasts(owner,preview,state) SELECT owner,preview,'running' FROM broadcasts WHERE id=? AND owner=? RETURNING id",
            (template, owner),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO mail_snapshot SELECT ?,buttons,targets,payload,NULL FROM mail_snapshot WHERE job=?",
            (job, template),
        )
        enqueue(db, job, owner, [0])


def payload(msg):
    media = None
    kind = "text"
    if not msg.text:
        kind = "photo" if msg.photo else "video"
        media = (msg.photo[-1] if msg.photo else msg.video).file_id
    entities = getattr(msg, "entities" if msg.text else "caption_entities", None) or []
    return json.dumps(
        dict(
            kind=kind,
            media=media,
            text=msg.text or msg.caption or "",
            entities=[e.model_dump(mode="json", exclude_none=True) for e in entities],
        )
    )


uploaded = {}


async def send_child(main, child, job, uid, content, kb):
    data = json.loads(content)
    entities = [MessageEntity(**e) for e in data["entities"]]
    if data["kind"] == "text":
        return await child.send_message(
            uid, data["text"], entities=entities, reply_markup=kb
        )
    k = job, child.id
    media = uploaded.get(k)
    if not media:
        stream = await main.download(data["media"])
        media = BufferedInputFile(
            stream.read(),
            filename="solik." + ("jpg" if data["kind"] == "photo" else "mp4"),
        )
    kw = dict(caption=data["text"], caption_entities=entities, reply_markup=kb)
    if data["kind"] == "photo":
        sent = await child.send_photo(uid, media, **kw)
        uploaded[k] = sent.photo[-1].file_id
    else:
        sent = await child.send_video(uid, media, **kw)
        uploaded[k] = sent.video.file_id
    if len(uploaded) > 256:
        uploaded.pop(next(iter(uploaded)))


async def child_delivery(bot, db, owner, row):
    from aiogram.exceptions import (
        TelegramForbiddenError,
        TelegramRetryAfter,
    )

    job, bid, uid, skip, buttons, content = row
    with db:
        if not db.execute(
            "UPDATE mail_children SET state='sending' WHERE job=? AND bot=? AND uid=? AND state='pending'",
            (job, bid, uid),
        ).rowcount:
            return 0.1
    state = "skipped"
    delay = 0.08
    child = mirrors.clients.get(bid)
    if not skip and child:
        try:
            buttons = json.loads(buttons)
            try:
                await send_child(bot, child, job, uid, content, markup(buttons))
            except TelegramBadRequest as exc:
                if "emoji" not in exc.message.lower():
                    raise
                await send_child(bot, child, job, uid, content, markup(buttons, False))
                await disable_icons(bot, db, job, owner, buttons)
            state = "sent"
        except TelegramRetryAfter as e:
            state = "pending"
            delay = e.retry_after + 1
        except TelegramForbiddenError:
            state = "failed"
            with db:
                db.execute(
                    "UPDATE child_users SET blocked=1 WHERE uid=? AND bot=?", (uid, bid)
                )
        except Exception:
            state = "failed"
    with db:
        db.execute(
            "UPDATE mail_children SET state=? WHERE job=? AND uid=? AND bot=?",
            (state, job, uid, bid),
        )
    return delay


async def disable_icons(bot, db, job, owner, buttons):
    from aiogram.exceptions import TelegramAPIError
    for group in buttons:
        for b in group:
            b["icon_custom_emoji_id"] = None
    with db:
        db.execute(
            "UPDATE mail_snapshot SET buttons=? WHERE job=?", (json.dumps(buttons), job)
        )
    try:
        await bot.send_message(
            owner, "Telegram отклонил иконку кнопки. Продолжаю без иконок."
        )
    except TelegramAPIError:
        pass
