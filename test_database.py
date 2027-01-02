from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch, AsyncMock
import os
import sqlite3

from cryptography.fernet import InvalidToken
from admin import database as backups
import club, mirrors
from storage import database_path
from network import Network


class BackupTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(
            os.environ, DATA_DIR=str(self.root / "volume"), SOLIK_VAULT_KEY="a" * 42
        )
        env.start()
        self.addCleanup(env.stop)
        self.path = database_path(root=self.root / "release1")
        self.net = Network(self.path)
        self.db = self.net.db
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA journal_mode=WAL")
        with self.db:
            self.db.execute("INSERT INTO audience(uid) VALUES(5)")
            self.db.execute(
                "INSERT INTO sol_points(ref,uid,delta) VALUES('reward',5,500)"
            )

    def test_roundtrip(self):
        data = backups.export(self.db, 12)
        self.assertNotIn(b"SQLite format", data)
        with self.db:
            self.db.execute("UPDATE sol_points SET delta=700")
        backups.before_start(self.path)
        rollback = backups.replace(self.db, 12, data)
        self.assertEqual(club.balance(self.db, 5), 500)
        with closing(sqlite3.connect(rollback)) as old:
            self.assertEqual(club.balance(old, 5), 700)
        self.db.close()
        new = database_path(root=self.root / "release2")
        self.assertEqual(new, self.path)
        with closing(Network(new).db) as db:
            self.assertEqual(club.balance(db, 5), 500)
            self.assertEqual(backups.check(db), 1)

    def test_bad_files(self):
        data = backups.export(self.db, 12)
        for bid, blob in [(13, data), (12, data[:-10]), (12, b"DROP TABLE chats")]:
            with self.assertRaises((InvalidToken, ValueError)):
                backups.replace(self.db, bid, blob)
            self.assertEqual(club.balance(self.db, 5), 500)

    def test_failure_after_copy(self):
        data = backups.export(self.db, 12)
        with self.db:
            self.db.execute("UPDATE sol_points SET delta=700")
        real = backups.check

        def fail(db):
            if db is self.db:
                raise ValueError()
            return real(db)

        with patch.object(backups, "check", fail), self.assertRaises(ValueError):
            backups.replace(self.db, 12, data)
        self.assertEqual(club.balance(self.db, 5), 700)

    async def test_access(self):
        msg = NS(
            chat=NS(id=3, type="private"),
            from_user=NS(id=3),
            answer_document=AsyncMock(),
            answer=AsyncMock(),
        )
        cmd = NS(command="backup")
        bot = NS(id=12)
        await backups.command(msg, cmd, 4, self.net, bot)
        msg.chat.type = "group"
        await backups.command(msg, cmd, 3, self.net, bot)
        msg.chat.type = "private"
        token = mirrors.current.set(15)
        try:
            await backups.command(msg, cmd, 3, self.net, bot)
        finally:
            mirrors.current.reset(token)
        msg.answer_document.assert_not_awaited()
        await backups.command(msg, cmd, 3, self.net, bot)
        msg.answer_document.assert_awaited_once()

    def test_missing(self):
        self.path.with_name("demo.sqlite.initialized").touch()
        with self.assertRaises(RuntimeError):
            database_path(True, self.root / "release2")

    async def test_confirmation(self):
        import io
        import time

        msg = NS(
            chat=NS(id=3, type="private"),
            from_user=NS(id=3),
            reply_to_message=NS(message_id=55),
            answer=AsyncMock(),
            edit_text=AsyncMock(),
        )
        data = backups.export(self.db, 12)
        msg.document = NS(file_size=len(data))
        bot = NS(id=12, download=AsyncMock(return_value=io.BytesIO(data)))
        dp = NS(stop_polling=AsyncMock())
        self.net.db_prompt = (55, time.monotonic() + 300)
        await backups.document(msg, 3, self.net, bot)
        op = (
            msg.answer.await_args.kwargs["reply_markup"]
            .inline_keyboard[0][0]
            .callback_data
        )
        call = NS(message=msg, from_user=NS(id=8), answer=AsyncMock(), data=op)
        await backups.click(call, 3, self.net, bot, dp)
        self.assertFalse(hasattr(self.net, "restore_payload"))
        call.from_user = msg.from_user
        call.data = op.replace("apply", "cancel")
        await backups.click(call, 3, self.net, bot, dp)
        call.data = op
        await backups.click(call, 3, self.net, bot, dp)
        self.assertFalse(hasattr(self.net, "restore_payload"))
        self.net.db_prompt = (55, time.monotonic() + 300)
        await backups.document(msg, 3, self.net, bot)
        call.data = (
            msg.answer.await_args.kwargs["reply_markup"]
            .inline_keyboard[0][0]
            .callback_data
        )
        await backups.click(call, 3, self.net, bot, dp)
        await self.net.restore_task
        dp.stop_polling.assert_awaited_once()
        self.assertEqual(self.net.restore_payload, data)
