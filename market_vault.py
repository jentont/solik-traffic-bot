"""Encrypted API credential for the Solik rental service."""

import base64
import os
import secrets
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ForceReply

PROMPT = "Ключ аренды · только для владельца"


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS send_keys(slot TEXT PRIMARY KEY,salt BLOB,value BLOB);
    CREATE TABLE IF NOT EXISTS secret_target(uid INTEGER PRIMARY KEY,msg INTEGER,slot TEXT);
    CREATE TABLE IF NOT EXISTS sol_secret(id INTEGER PRIMARY KEY CHECK(id=1),salt BLOB NOT NULL,value BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS sol_prompt(uid INTEGER PRIMARY KEY,msg INTEGER,deadline INTEGER);
    """)


def cipher(salt, purpose=b"solik/marketapp/v1"):
    master = os.getenv("SOLIK_VAULT_KEY") or os.getenv("TRAFFIC_TOKEN", "")
    if len(master) < 32:
        raise ValueError("Ключ шифрования недоступен. Проверь SOLIK_VAULT_KEY.")
    derived = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=salt, info=purpose
    ).derive(master.encode())
    return Fernet(base64.urlsafe_b64encode(derived))


def token(db):
    row = (
        db.execute("SELECT salt,value FROM sol_secret WHERE id=1").fetchone()
        if db is not None
        else None
    )
    if row:
        try:
            return cipher(row[0]).decrypt(row[1]).decode("ascii")
        except (InvalidToken, ValueError, TypeError):
            raise ValueError(
                "Не удалось расшифровать ключ аренды. Введи его заново."
            ) from None
    return os.getenv("MARKETAPP_TOKEN", "").strip()


def status(db):
    if db.execute("SELECT 1 FROM sol_secret").fetchone():
        try:
            token(db)
            return "ключ зашифрован"
        except ValueError:
            return "требуется повторный ввод"
    return "ключ из окружения" if token(db) else "нет ключа"


async def store(db, uid, owner, value):
    from leased import snapshot, apply_snapshot
    from rentals import _batches

    if uid != owner:
        raise ValueError("Нет доступа.")
    if (
        not value.isascii()
        or not value.isprintable()
        or " " in value
        or not 12 <= len(value) <= 2048
    ):
        raise ValueError("Пришли только API-токен сервиса аренды.")
    salt = secrets.token_bytes(16)
    sealed = cipher(salt).encrypt(value.encode("ascii"))
    records = await snapshot(value)
    try:
        same = secrets.compare_digest(token(db), value)
    except ValueError:
        same = False
    if (
        not same
        and db.execute("""SELECT 1 FROM sol_jobs j JOIN sol_leases l ON l.item=j.item
                                  WHERE state IN ('pending','active','verify')""").fetchone()
    ):
        raise ValueError("Сначала заверши действующие аренды NFT.")
    with db:
        db.execute("INSERT OR REPLACE INTO sol_secret VALUES(1,?,?)", (salt, sealed))
        if not same:
            db.execute(
                "UPDATE sol_pool SET sale=-1 WHERE id IN (SELECT item FROM sol_leases)"
            )
        apply_snapshot(db, records)
    _batches.clear()
    return len(records)


async def prompt(message, db, uid, owner, slot="market"):
    if message.chat.type != "private" or uid != owner or message.chat.id != uid:
        raise ValueError("Нет доступа.")
    label={"main":"@send · основной","backup":"@send · резервный","market":"аренды"}[slot]
    source="из кабинета сервиса аренды" if slot=="market" else "из Crypto Pay"
    sent = await message.answer(
        f"Ключ {label} · только для владельца\n\nОтветь на это сообщение API-токеном {source} в течение 3 минут. "
        "Бот удалит ответ перед проверкой. Telegram получит текст сообщения. Если не хочешь передавать ключ в чат, используй переменные окружения на сервере. "
        "Не отправляй сид-фразу или коды. Отмена — /cancel.",
        reply_markup=ForceReply(input_field_placeholder="API-токен"),
        protect_content=True,
        disable_web_page_preview=True,
    )
    with db:
        db.execute(
            "INSERT OR REPLACE INTO sol_prompt VALUES(?,?,unixepoch()+180)",
            (uid, sent.message_id),
        )
        db.execute("INSERT OR REPLACE INTO secret_target VALUES(?,?,?)",(uid,sent.message_id,slot))


async def protect_input(handler, event, data):
    if (
        event.chat.type != "private"
        or not event.from_user
        or event.from_user.id != data["manager"]
        or event.chat.id != data["manager"]
        or not event.text
    ):
        return await handler(event, data)
    db = data["net"].db
    uid = event.from_user.id
    row = db.execute(
        "SELECT msg,deadline>=unixepoch(),slot FROM sol_prompt LEFT JOIN secret_target USING(uid,msg) WHERE uid=?", (uid,)
    ).fetchone()
    reply = event.reply_to_message
    matches = bool(row and reply and reply.message_id == row[0])
    # Protect replies to expired prompts, including those from previous versions.
    first_line = (reply.text or "").partition("\n")[0] if reply else ""
    old = first_line.startswith("Ключ ") and first_line.endswith(" · только для владельца")
    if event.text.startswith("/") and not matches and not old:
        if row:
            with db:
                db.execute("DELETE FROM sol_prompt WHERE uid=?", (uid,))
            if event.text == "/cancel":
                return await event.answer("Ввод ключа отменён.")
        return await handler(event, data)
    if (
        not matches
        and not old
        and not (
            row
            and not reply
            and (row[1] or (len(event.text) >= 12 and " " not in event.text))
        )
    ):
        return await handler(event, data)
    with db:
        db.execute("DELETE FROM sol_prompt WHERE uid=?", (uid,))
    try:
        if not await event.delete():
            return await event.answer(
                "Не удалось удалить ответ. Удали его вручную и замени ключ у провайдера."
            )
    except TelegramAPIError:
        return await event.answer(
            "Не удалось удалить ответ. Удали его вручную и замени ключ у провайдера."
        )
    if event.text == "/cancel":
        return await event.answer("Ввод ключа отменён.")
    if not matches or not row[1] or event.forward_origin:
        return await event.answer(
            "Ключ не сохранён. Начни заново и отправь прямой ответ на запрос бота."
        )
    if row[2] in ("main","backup"):
        import connections
        try:
            await connections.save_key(db,uid,data["manager"],row[2],event.text.strip())
        except Exception:
            return await event.answer("Ключ не изменён. Проверь API-токен Crypto Pay и настройки шифрования.")
        return await event.answer("Ключ @send проверен и зашифрован. Выбери его в разделе «Подключения → @send».")
    try:
        count = await store(db, uid, data["manager"], event.text.strip())
    except Exception:
        # Never pass provider errors, input, or request metadata into logs or replies.
        return await event.answer(
            "Ключ не изменён. Проверь токен, доступ к арендам и наличие незавершённых выдач."
        )
    return await event.answer(
        f"Ключ аренды проверен и зашифрован. Найдено аренд · {count}. Управление — /nftsync."
    )
