"""Applications and public group leads. Never contacts a proposed chat."""

import re
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramAPIError
import partners
import payroll

router = Router()


def setup(db):
    payroll.setup(db)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS scouts(uid INTEGER PRIMARY KEY,status TEXT);
    CREATE TABLE IF NOT EXISTS leads(id INTEGER PRIMARY KEY,uid INTEGER,handle TEXT UNIQUE COLLATE NOCASE,contact TEXT,status TEXT DEFAULT 'ожидает',created INTEGER DEFAULT(unixepoch()));
    CREATE INDEX IF NOT EXISTS scout_leads ON leads(uid);
    """)


def active(db, uid):
    return bool(
        db.execute(
            "SELECT 1 FROM scouts WHERE uid=? AND status='работает'", (uid,)
        ).fetchone()
    )


def assign(db, owner, actor, ref, enable):
    if owner != actor:
        raise ValueError("Нет доступа")
    uid, chat = partners.resolve(db, ref)
    if chat or uid == owner:
        raise ValueError("Укажи сотрудника без ID чата.")
    with db:
        db.execute(
            "INSERT OR REPLACE INTO scouts VALUES(?,?)",
            (uid, "работает" if enable else "закрыт"),
        )
    return uid


def submit(db, uid, args):
    if not active(db, uid):
        raise ValueError("Нет доступа")
    match = re.fullmatch(
        r"(?:@|https://t\.me/)([a-z][a-z0-9_]{3,30}[a-z0-9])/?\s+@([a-z][a-z0-9_]{3,30}[a-z0-9])",
        args,
        re.I | re.ASCII,
    )
    if not match:
        raise ValueError("Формат /lead @чат @администратор")
    handle, contact = match.groups()
    with db:
        if db.execute(
            "SELECT 1 FROM chats WHERE active AND name=? COLLATE NOCASE", (handle,)
        ).fetchone():
            raise ValueError("Чат уже подключён.")
        row = db.execute(
            "INSERT OR IGNORE INTO leads(uid,handle,contact) VALUES(?,?,?)",
            (uid, handle, contact),
        )
        if not row.rowcount:
            raise ValueError("Этот чат уже предложен.")
        return row.lastrowid


def review(db, owner, actor, ref, accept, expected=None):
    if owner != actor:
        raise ValueError("Нет доступа")
    state = "одобрено" if accept else "отклонено"
    with db:
        row = db.execute(
            "UPDATE leads SET status=? WHERE id=? AND status='ожидает' RETURNING uid,handle",
            (state, ref),
        ).fetchone()
        if not row:
            raise ValueError("Заявка уже рассмотрена.")
        if accept:
            payroll.credit(db, row[0], ref, expected)
    return f"Чат @{row[1]} · {state}. Сотрудник {row[0]}"


def desk(db, uid, key):
    if not active(db, uid):
        row = db.execute("SELECT status FROM scouts WHERE uid=?", (uid,)).fetchone()
        return (
            "Ищем партнёрские чаты\n\nНаходи живые сообщества про Telegram, подарки и NFT. Уточни у администратора, интересны ли ему игры с призами. Условия работы согласуй с владельцем до начала. Массовые рассылки запрещены.\n\n"
            + (
                payroll.balance(db, uid) + "\n"
                if row and row[0] == "закрыт"
                else payroll.terms(db) + "\n"
            )
            + ("Статус · " + row[0] if row else "Подай заявку командой /scout"),
            [[key("Поддержка", "helpdesk")]],
        )
    total, ok = db.execute(
        "SELECT count(*),coalesce(sum(status='одобрено'),0) FROM leads WHERE uid=?",
        (uid,),
    ).fetchone()
    text = f"Поиск партнёров · {ok} одобрено из {total}\n\nПредложить публичный чат после согласия администратора\n/lead @чат @администратор\n"
    text += "\n" + payroll.balance(db, uid) + "\n\n" + payroll.terms(db) + "\n"
    for i, name, status, amount in db.execute(
        "SELECT l.id,l.handle,l.status,c.amount FROM leads l LEFT JOIN scout_credits c ON c.lead=l.id WHERE l.uid=? ORDER BY l.id DESC LIMIT 7",
        (uid,),
    ):
        text += f"\n№{i} · @{name} · {status}" + (f" · {amount} ₽" if amount else "")
    return text, [[key("Обновить список", "scout")]]


@router.message(
    F.chat.type == "private", Command("rates", "scout", "hire", "fire", "lead")
)
async def manage(message, net, command, manager, bot):
    db = net.db
    uid = message.from_user.id
    cmd = command.command
    args = (command.args or "").strip()
    partners.remember(db, uid, message.from_user.username)
    try:
        if cmd == "rates":
            terms = payroll.configure(db, manager, uid, args)
            return await message.answer("Ставки сохранены.\n" + terms)
        if cmd in ("hire", "fire"):
            target = assign(db, manager, uid, args, cmd == "hire")
            return await message.answer(
                f"Доступ к поиску чатов для {target} "
                + ("открыт" if cmd == "hire" else "закрыт")
            )
        if cmd == "scout":
            with db:
                changed = db.execute(
                    "INSERT OR IGNORE INTO scouts VALUES(?,'на рассмотрении')", (uid,)
                ).rowcount
            if not changed:
                return await message.answer(desk(db, uid, lambda *args: None)[0])
            note = f"Заявка в команду · {uid}\n/hire {uid} или /fire {uid}"
        else:
            ref = submit(db, uid, args)
            note = f"Новый чат №{ref} · {args}\nПроверка в разделе «Команда → Поиск партнёров»."
        try:
            await bot.send_message(manager, note)
        except TelegramAPIError:
            pass
        await message.answer(
            "Заявка сохранена. Статус доступен в разделе «Поиск партнёров»."
        )
    except ValueError as exc:
        await message.answer(str(exc))
