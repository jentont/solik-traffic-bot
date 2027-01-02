"""Authenticated backups of the main Solik SQLite database."""

import asyncio
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import logging
import os
import secrets
import sqlite3
from tempfile import TemporaryDirectory
import time
import zlib

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, ForceReply, InlineKeyboardMarkup
from aiogram.dispatcher.event.bases import SkipHandler
from admin import key, owner_only, render
import market_vault
import mirrors

router = Router()
MAX_FILE = 19_900_000
MAX_RAW = 128 * 1024 * 1024
MAGIC = b"SolikDB1"


def check(db):
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("integrity")
    for query in (
        "SELECT uid FROM audience",
        "SELECT ref,uid,delta FROM sol_points",
        "SELECT state,until,item FROM sol_jobs",
        "SELECT id FROM chats",
        "SELECT id,channel FROM campaigns",
    ):
        db.execute(query + " LIMIT 0")
    return db.execute("SELECT COUNT(*) FROM audience").fetchone()[0]


def save_snapshot(db, path):
    if db.in_transaction:
        raise RuntimeError("unfinished transaction")
    with TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / "copy.db"
        with closing(sqlite3.connect(stage)) as dest:
            db.backup(dest)
            if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("snapshot")
        stage.chmod(0o600)
        os.replace(stage, path)


def before_start(path):
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src:
            if not src.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chats'"
            ).fetchone():
                raise RuntimeError("Неизвестный формат базы Солика")
            save_snapshot(src, path.with_name(path.name + ".startup.sqlite"))


def scope(db, bid):
    name = Path(db.execute("PRAGMA database_list").fetchone()[2]).name
    return f"solik/backup/v1/{bid}/{name}".encode()


def export(db, bid):
    check(db)
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "snapshot.sqlite"
        save_snapshot(db, path)
        if path.stat().st_size > MAX_RAW:
            raise OverflowError()
        salt = secrets.token_bytes(16)
        data = (
            MAGIC
            + salt
            + market_vault.cipher(salt, scope(db, bid)).encrypt(
                zlib.compress(path.read_bytes(), 3)
            )
        )
        if len(data) > MAX_FILE:
            raise OverflowError()
        return data


def prepare(db, bid, data, path):
    if len(data) > MAX_FILE or not data.startswith(MAGIC):
        raise ValueError("format")
    cipher = market_vault.cipher(data[8:24], scope(db, bid))
    packed = cipher.decrypt(data[24:])
    stream = zlib.decompressobj()
    raw = stream.decompress(packed, MAX_RAW + 1)
    if (
        not stream.eof
        or stream.unused_data
        or len(raw) > MAX_RAW
        or not raw.startswith(b"SQLite format 3\0")
    ):
        raise ValueError("invalid backup")
    path.write_bytes(raw)
    from network import Network
    from storage import setup_team
    import rent_app

    with closing(sqlite3.connect(path)) as candidate:
        check(candidate)
    with closing(Network(path).db) as candidate:
        setup_team(candidate)
        rent_app.setup(candidate)
        with candidate:
            for table in (
                "admin_inputs",
                "sol_prompt",
                "secret_target",
                "mail_input",
                "sponsor_draft",
                "ticket_prompts",
            ):
                candidate.execute(f"DELETE FROM {table}")
            candidate.execute(
                "UPDATE broadcasts SET state='cancelled' WHERE state IN ('running','waiting','draft')"
            )
            candidate.execute("UPDATE mail_config SET template=NULL,next=NULL")

        return check(candidate), datetime.fromtimestamp(
            cipher.extract_timestamp(data[24:]), timezone.utc
        ).strftime("%d.%m.%Y %H:%M UTC")


def replace(db, bid, data):
    target = Path(db.execute("PRAGMA database_list").fetchone()[2])
    if not target.is_file() or db.in_transaction:
        raise RuntimeError("database unavailable")
    rollback = target.with_name(target.name + ".before-restore.sqlite")
    with TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "checked.sqlite"
        prepare(db, bid, data, stage)
        save_snapshot(db, rollback)
        try:
            with closing(sqlite3.connect(stage)) as src:
                src.backup(db)
            check(db)
        except Exception:
            with closing(sqlite3.connect(rollback)) as src:
                src.backup(db)
            raise
    return rollback


def allowed(event, manager):
    return not mirrors.current.get() and owner_only(event, manager)


async def download(msg, net, bot):
    try:
        data = export(net.db, bot.id)
    except OverflowError:
        return await msg.answer(
            "База превышает лимит файла. Используй резервную копию на сервере."
        )
    except Exception as exc:
        logging.warning("Backup failed: %s", type(exc).__name__)
        return await msg.answer(
            "Не удалось создать копию. Проверь хранилище и ключ шифрования."
        )
    name = datetime.now(timezone.utc).strftime("Solik-%Y%m%d-%H%M%S.solik")
    await msg.answer_document(
        BufferedInputFile(data, filename=name),
        caption="Зашифрованная копия базы. Для восстановления нужен тот же ключ. Никому не пересылай файл.",
    )


async def request(msg, net):
    net.db_restore = None
    sent = await msg.answer(
        "Ответь на это сообщение файлом .solik из /backup в течение 10 минут. Замена только после подтверждения.",
        reply_markup=ForceReply(),
    )
    net.db_prompt = (sent.message_id, time.monotonic() + 600)


@router.message(Command("backup", "restore"))
async def command(message, command, manager, net, bot):
    if allowed(message, manager):
        if command.command == "backup":
            return await download(message, net, bot)
        return await request(message, net)


@router.message(F.document, F.reply_to_message)
async def document(message, manager, net, bot):
    if not allowed(message, manager):
        raise SkipHandler()
    mid, expiry = getattr(net, "db_prompt", (None, 0))
    if message.reply_to_message.message_id != mid or time.monotonic() > expiry:
        raise SkipHandler()
    if not 0 < (message.document.file_size or 0) <= MAX_FILE:
        return await message.answer("Нужен файл из /backup до 19,9 МБ.")
    try:
        data = (await bot.download(message.document)).getvalue()
        with TemporaryDirectory() as tmp:
            count, stamp = prepare(net.db, bot.id, data, Path(tmp) / "test.sqlite")
    except Exception as exc:
        logging.warning("Rejected restore: %s", type(exc).__name__)
        return await message.answer(
            "Не удалось проверить файл, ключ или версию. База не изменена."
        )
    net.db_prompt = (None, 0)
    nonce = secrets.token_hex(10)
    net.db_restore = (nonce, time.monotonic() + 300, data)
    await message.answer(
        f"<b>Восстановить базу?</b>\n{stamp} · пользователей {count}\nТекущая база будет заменена. Поздние изменения останутся только в копии для отката. Рассылки остановятся. Бот перезапустится. Проверь аренды после восстановления.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    key("Заменить базу", "db:apply:" + nonce),
                    key("Отмена", "db:cancel:" + nonce),
                ]
            ]
        ),
    )


@router.callback_query(F.data.startswith("db:"))
async def click(call, manager, net, bot, dispatcher):
    if not allowed(call, manager):
        return await call.answer("Только владельцу в основном боте.")
    await call.answer()
    msg = call.message
    op = call.data
    if op == "db:home":
        net.db_restore = None
        net.db_prompt = (None, 0)
        return await render(
            msg,
            f"<b>База данных</b>\nПользователей · {check(net.db)}\nКопия включает балансы, аренды, спонсоров и тикеты.",
            [[key("Скачать базу", "db:download"), key("Загрузить базу", "db:upload")]],
        )
    if op == "db:download":
        return await download(msg, net, bot)
    if op == "db:upload":
        return await request(msg, net)
    pending = getattr(net, "db_restore", None)
    if (
        not pending
        or pending[1] < time.monotonic()
        or op not in ("db:apply:" + pending[0], "db:cancel:" + pending[0])
    ):
        return await msg.answer("Подтверждение устарело.")
    net.db_restore = None
    if op.startswith("db:cancel:"):
        return await msg.edit_text("Восстановление отменено.")
    await msg.edit_text("Останавливаю запись и сохраняю копию для отката…")
    net.restore_payload = pending[2]
    net.restore_task = asyncio.create_task(dispatcher.stop_polling())
