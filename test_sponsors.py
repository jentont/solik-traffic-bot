import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace as NS
from network import Network
from aiogram import Bot
from aiogram.types import Update
from bot import dp
import sponsors, support, club, icons


class Sponsors(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.n = Network(":memory:")
        self.db = self.n.db
        self.addCleanup(self.db.close)
        self.api = AsyncMock()
        self.api.get_chat_member.return_value = NS(status="member")
        self.add(-1001, 2)

    def add(self, cid, limit, mode=0):
        self.db.execute(
            "INSERT INTO campaigns(channel,title,url,goal,requests) VALUES(?, 'A','https://t.me/+abcd',?,?)",
            (cid, limit, mode),
        )
        self.db.commit()

    async def test_once_and_cap(self):
        self.api.get_chat_member.return_value = NS(status="left")
        for uid in (5, 6, 7):
            await sponsors.check(self.db, self.api, uid)
        self.api.get_chat_member.return_value = NS(status="member")
        for uid, expected in [(5, 500), (5, 0), (6, 500), (7, 0)]:
            missing, value, _ = await sponsors.check(self.db, self.api, uid, True)
            self.assertEqual(value, expected)
            self.assertFalse(missing)
        self.assertEqual(club.balance(self.db, 5), 500)
        self.assertFalse(sponsors.active(self.db))
        self.add(-1001, 1)
        self.assertEqual((await sponsors.check(self.db, self.api, 5, True))[1], 0)
        self.assertEqual(sponsors.active(self.db)[0]["used"], 0)
        self.api.get_chat_member.return_value = NS(status="left")
        self.assertTrue((await sponsors.check(self.db, self.api, 5))[0])

    async def test_prior_member(self):
        self.assertEqual((await sponsors.check(self.db, self.api, 71, True))[1], 500)
        self.assertEqual(sponsors.active(self.db)[0]["used"], 0)

    async def test_request(self):
        self.add(-1002, 4, 1)
        self.api.get_chat_member.return_value = NS(status="left")
        e = NS(
            chat=NS(id=-1002),
            from_user=NS(id=55, is_bot=False),
            invite_link=NS(invite_link="https://t.me/+different"),
        )
        sponsors.record_request(self.db, e)
        self.assertEqual((await sponsors.check(self.db, self.api, 55, True))[1], 0)
        e.invite_link.invite_link = "https://t.me/+abcd"
        sponsors.record_request(self.db, e)
        missing, value, _ = await sponsors.check(self.db, self.api, 55, True)
        self.assertEqual((len(missing), value), (1, 500))
        sponsors.membership(self.db, -1002, 55, True)
        sponsors.membership(self.db, -1002, 55, False)
        self.assertEqual(len((await sponsors.check(self.db, self.api, 55))[0]), 2)

    async def test_ticket(self):
        msg = NS(from_user=NS(id=23, full_name="<demo>"), answer=AsyncMock())
        await support.submit(msg, self.db, 1, self.api, "<hello>")
        self.assertIn("&lt;hello&gt;", self.api.send_message.await_args.args[1])
        self.assertEqual(self.api.send_message.await_args.args[0], 1)
        await support.respond(msg, self.db, self.api, "1", "done")
        self.assertEqual(self.api.send_message.await_args.args[0], 23)
        await support.respond(msg, self.db, self.api, "1", "again")
        self.assertEqual(self.api.send_message.await_count, 2)

    async def test_dispatch(self):
        b = Bot("123456:fake")
        self.addAsyncCleanup(b.session.close)
        with (
            patch.object(Bot, "__call__", new_callable=AsyncMock) as send,
            patch.object(Bot, "get_chat_member", self.api.get_chat_member),
            patch.object(
                Bot,
                "get_chat",
                AsyncMock(
                    return_value=NS(
                        id=-123, type="channel", username="testchannel", photo=None
                    )
                ),
            ),
        ):
            for i, data in enumerate(
                [
                    "/start rent",
                    "pass",
                    "sp:check",
                    "club:free",
                    "/admin",
                    "sp:admin",
                    "sp:add",
                    "Канал",
                    "@testchannel",
                    "1000",
                    "sp:color:success:",
                    "sp:save:",
                ]
            ):
                uid = 2 if i < 4 else 1
                if data == "pass":
                    data = self.db.execute(
                        "SELECT code FROM gate WHERE uid=2"
                    ).fetchone()[0]
                if i >= 8:
                    self.api.get_chat_member.return_value = NS(
                        status="administrator", can_invite_users=True
                    )
                if data.endswith(":"):
                    data += self.db.execute(
                        "SELECT nonce FROM sponsor_draft"
                    ).fetchone()[0]
                sender = dict(id=uid, is_bot=False, first_name="Demo")
                msg = dict(
                    message_id=7,
                    date=1,
                    chat={"id": uid, "type": "private"},
                    text=data,
                    **{"from": sender},
                )
                body = (
                    dict(message=msg)
                    if ":" not in data
                    else dict(
                        callback_query=dict(
                            id=str(i),
                            chat_instance="1",
                            data=data,
                            **{"from": sender},
                            message=msg,
                        )
                    )
                )
                u = Update.model_validate(dict(update_id=i, **body), context={"bot": b})
                await dp.feed_update(b, u, net=self.n, manager=1, username="demo_bot")
                m = send.await_args.args[0]
                text = getattr(m, "text", None) or getattr(m, "caption", None) or ""
                self.assertIn(
                    [
                        "символов",
                        "Спонсоры Solutions",
                        "Бесплатные NFT",
                        "Бесплатные NFT",
                        "владельца",
                        "Спонсоры",
                        "1/4",
                        "2/4",
                        "3/4",
                        "4/4",
                        "Лимит",
                        "активен",
                    ][i],
                    text,
                )
                send.reset_mock()
        self.assertEqual(club.balance(self.db, 2), 500)

        c = sponsors.active(self.db)[-1]
        self.assertEqual((c["channel"], c["goal"], c["style"]), (-123, 1000, "success"))

    def test_gift_only(self):
        with self.db:
            item = self.db.execute("INSERT INTO sol_pool(slug,sale) VALUES('@oldname',0)").lastrowid
            self.db.execute("INSERT INTO sol_pool(slug,sale) VALUES('LolPop-123',0)")
        text, rows = club.catalog(self.db, 2)
        self.assertIn("Lol Pop", str(rows))
        self.assertNotIn("@oldname", str(rows))
        self.assertTrue(all(b.web_app is None for row in rows for b in row))
        self.assertEqual(club.gifts(self.db, 2, "handles")[0], text)
        with self.assertRaises(ValueError):
            club.book(self.db, 2, item, "rent", 3000)
        with self.assertRaises(ValueError):
            club.lot(self.db, 2, item)
