import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.types import Update
from bot import dp
from network import Network
import club
import referrals


class Referrals(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.net = Network(":memory:")
        self.db = self.net.db
        self.addCleanup(self.db.close)
        self.token = referrals.link(self.db, 11, "demo_bot").split("ref_")[1]
        self.bot = Bot("123456:fake")
        self.addAsyncCleanup(self.bot.session.close)

    async def dispatch(self, text):
        sender = dict(id=22, is_bot=False, first_name="Тест")
        msg = dict(message_id=7, date=1, chat={"id":22,"type":"private"},
                   text=text, **{"from":sender})
        body = dict(message=msg)
        if ":" in text:
            body = dict(callback_query=dict(id="6",chat_instance="1",data=text,
                                            message=msg,**{"from":sender}))
        update = Update.model_validate(dict(update_id=1,**body),context={"bot":self.bot})
        await dp.feed_update(self.bot,update,net=self.net,manager=1,username="demo_bot")

    async def test_real_start_and_sponsor_gate(self):
        with self.db:
            self.db.executemany("""INSERT INTO campaigns(channel,title,url,goal,requests)
                VALUES(?,'Канал','https://t.me/demo',100,0)""",[(-1001,),(-1002,)])
        with (patch.object(Bot,"__call__",AsyncMock(return_value=NS(photo=[]))),
              patch.object(Bot,"get_chat_member",AsyncMock()) as api,
              patch.object(referrals,"photo",AsyncMock()) as notify):
            api.return_value = NS(status="left")
            await self.dispatch("/start ref_"+self.token)
            self.assertEqual(tuple(referrals.stats(self.db,11)), (1,0,0))
            code = self.db.execute("SELECT code FROM gate WHERE uid=22").fetchone()[0]
            await self.dispatch(code)
            api.side_effect = [NS(status="member"), NS(status="left")]
            await self.dispatch("sp:check")
            self.assertEqual(club.balance(self.db,11),0)
            api.side_effect = None
            api.return_value = NS(status="member")
            await self.dispatch("sp:check")
            await self.dispatch("sp:check")
            await self.dispatch("/start ref_"+self.token)
            self.assertEqual(club.balance(self.db,11),2000)
            self.assertEqual(club.balance(self.db,22),1000)
            notify.assert_awaited_once()
            self.assertIn("Тест",referrals.panel(self.db,11,"demo_bot",0)[0])
            self.assertIn("2 000",referrals.admin_panel(self.db,[],club.key)[0])

    async def test_replays_and_mirrors(self):
        other = referrals.link(self.db, 33, "mirror").split("ref_")[1]
        for uid in (11,33,22):
            referrals.attribute(self.db,uid,self.token,1)
            referrals.attribute(self.db,uid,other,2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM friends").fetchone()[0],1)
        referrals.setup(self.db)
        async def hit():
            await asyncio.sleep(0)
            return referrals.credit(self.db,22)
        results = await asyncio.gather(*(hit() for _ in range(1200)))
        self.assertEqual([x for x in results if x],[(11,1,2000)])
        self.assertEqual(club.balance(self.db,11),2000)

    async def test_block_pause_and_amount(self):
        referrals.attribute(self.db,22,self.token,1)
        for action in (["enabled","0"],["block","11"],["enabled","1"]):
            referrals.admin_panel(self.db,action,club.key)
            self.assertIsNone(referrals.credit(self.db,22))
        referrals.admin_panel(self.db,["allow","11"],club.key)
        referrals.admin_panel(self.db,["amount","3000"],club.key)
        self.assertEqual(referrals.credit(self.db,22)[2],3000)

    async def test_share(self):
        bot = AsyncMock()
        bot.id = 1
        bot.me.return_value = NS(supports_inline_queries=False)
        bot.send_photo.return_value = NS(photo=[NS(file_id="file")])
        user = NS(id=11,is_premium=False)
        await referrals.share(self.db,bot,user,"demo_bot")
        args = bot.send_photo.await_args.kwargs
        self.assertIn("ref_"+self.token,args["caption"])
        self.assertNotIn("tg-emoji",args["caption"])
        user.is_premium = True
        bot.me.return_value.supports_inline_queries = True
        with patch("icons.enabled",return_value=True), patch.dict("icons.SILVER",{"gift":"123"}):
            await referrals.share(self.db,bot,user,"demo_bot")
        self.assertIn("tg-emoji",bot.send_photo.await_args.kwargs["caption"])
        self.assertEqual(bot.send_photo.await_args.args[1],"file")

    async def test_confirmed_request_counts_before_approval(self):
        import sponsors
        with self.db:
            self.db.execute("""INSERT INTO campaigns(channel,title,url,goal,requests)
                VALUES(-1001,'Group','https://t.me/+example',100,1)""")
        with (patch.object(Bot,"__call__",AsyncMock(return_value=NS(photo=[]))),
              patch.object(Bot,"get_chat_member",AsyncMock()) as api,
              patch.object(referrals,"photo",AsyncMock()) as notify):
            api.return_value = NS(status="left")
            await self.dispatch("/start ref_"+self.token)
            await self.dispatch(self.db.execute("SELECT code FROM gate WHERE uid=22").fetchone()[0])
            with self.db:
                self.db.execute("INSERT INTO sponsor_requests VALUES(1,22)")
            await self.dispatch("sp:check")
            self.assertEqual(club.balance(self.db,11),2000)
            self.assertEqual(club.balance(self.db,22),500)
            self.assertIn((id(self.db),22),sponsors.recent)
            api.return_value = NS(status="member")
            await self.dispatch("menu:home")
            await self.dispatch("menu:home")
            self.assertEqual(club.balance(self.db,11),2000)
            notify.assert_awaited_once()

    def pending(self):
        referrals.attribute(self.db,22,self.token,self.bot.id)
        with self.db:
            self.db.execute("INSERT INTO gate(uid,passed) VALUES(22,1)")
            self.db.execute("""INSERT INTO campaigns(channel,title,url,goal,requests)
                VALUES(-1001,'Group','https://t.me/+example',100,1)""")

    async def test_recover_after_approval_without_user_action(self):
        self.pending()
        with self.db:
            self.db.execute("DELETE FROM friend_review")
            self.db.execute("UPDATE campaigns SET requests=0")
        referrals.setup(self.db)
        self.assertIn("22 ·", referrals.report(self.db,11))
        with patch.object(Bot,"__call__",AsyncMock(return_value=NS(photo=[]))), patch.object(Bot,"get_chat_member",AsyncMock()) as api, patch.object(referrals,"photo",AsyncMock()) as notify:
            api.return_value=NS(status="left")
            await referrals.recheck(self.db,self.bot,22,1)
            self.assertIn("ожидает вступления",referrals.panel(self.db,11,"demo_bot",0)[0])
            self.assertEqual(club.balance(self.db,11),0)
            from bot import track
            from datetime import datetime
            user=NS(id=22,is_bot=False)
            await track(NS(chat=NS(id=-1001),date=datetime.now(),old_chat_member=NS(status="left"),
                           new_chat_member=NS(status="member",user=user)),self.net)
            self.assertLessEqual(self.db.execute("SELECT due-unixepoch() FROM friend_review").fetchone()[0],2)
            api.return_value=NS(status="member")
            with self.db:
                self.db.execute("UPDATE friend_review SET due=0")
            task=asyncio.create_task(referrals.worker(self.db,self.bot,1))
            try:
                await asyncio.sleep(.05)
                self.assertEqual(club.balance(self.db,11),2000)
                self.assertEqual(club.balance(self.db,22),0)
                self.assertFalse(self.db.execute("SELECT * FROM friend_review").fetchone())
                await self.dispatch("sp:check")
                self.assertEqual(club.balance(self.db,11),2000)
                self.assertEqual(club.balance(self.db,22),500)
                notify.assert_awaited_once()
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

    async def test_no_payout_if_verification_incomplete(self):
        self.pending()
        async def run():
            await referrals.recheck(self.db,self.bot,22,1)
            self.assertEqual(club.balance(self.db,11),0)
        with patch.object(Bot,"get_chat_member",AsyncMock()) as api:
            with self.db:
                self.db.execute("UPDATE gate SET passed=0")
            await run()
            with self.db:
                self.db.execute("UPDATE gate SET passed=1")
                self.db.execute("UPDATE campaigns SET active=0")
            await run()
            api.assert_not_awaited()
            with self.db:
                self.db.execute("UPDATE campaigns SET active=1")
            api.side_effect=TimeoutError()
            await run()
            self.assertIn("ошибка проверки",referrals.report(self.db,11))
            api.side_effect=None
            api.return_value=NS(status="member")
            referrals.admin_panel(self.db,["block","11"],club.key)
            await run()

    async def test_no_check_button_needed(self):
        self.pending()
        with patch.object(Bot,"__call__",AsyncMock(return_value=NS(photo=[]))), patch.object(Bot,"get_chat_member",AsyncMock(return_value=NS(status="member"))), patch.object(referrals,"photo",AsyncMock()) as notify:
            await self.dispatch("/start")
            self.assertEqual(club.balance(self.db,11),2000)
            self.assertEqual(club.balance(self.db,22),0)
            await self.dispatch("sp:check")
            self.assertEqual(club.balance(self.db,22),500)
            notify.assert_awaited_once()

    async def test_live_and_worker_race(self):
        self.pending()
        ready=asyncio.Event()
        async def delayed(*args):
            ready.set()
            await asyncio.sleep(.05)
            return NS(status="member")
        with patch.object(Bot,"get_chat_member",side_effect=delayed),patch.object(referrals,"photo",AsyncMock()) as notify:
            job=asyncio.create_task(referrals.recheck(self.db,self.bot,22,1))
            await asyncio.wait_for(ready.wait(),1)
            await referrals.qualify(self.db,self.bot,NS(id=22,is_bot=False,full_name="Test"),1)
            await job
            self.assertEqual(club.balance(self.db,11),2000)
            notify.assert_awaited_once()


    async def test_last_request_uses_final_sponsor_slot(self):
        import sponsors
        self.pending()
        with self.db:
            self.db.execute("UPDATE campaigns SET goal=1")
            self.db.execute("INSERT INTO sponsor_requests VALUES(1,22)")
        with patch.object(Bot,"__call__",AsyncMock(return_value=NS(photo=[]))), patch.object(Bot,"get_chat_member",AsyncMock()) as api, patch.object(referrals,"photo",AsyncMock()) as notify:
            api.return_value=NS(status="left")
            await self.dispatch("sp:check")
            self.assertFalse(sponsors.active(self.db))
            self.assertEqual(club.balance(self.db,11),2000)
            self.assertEqual([r["channel"] for r in referrals.review_campaigns(self.db,22)],[-1001])
            api.return_value=NS(status="member")
            await referrals.recheck(self.db,self.bot,22,1)
            self.assertEqual(club.balance(self.db,11),2000)
            notify.assert_awaited_once()

    async def test_three_waiting_requests_after_upgrade(self):
        import sponsors
        self.pending()
        for uid in (23,24):
            referrals.attribute(self.db,uid,self.token,self.bot.id)
            with self.db:
                self.db.execute("INSERT INTO gate(uid,passed) VALUES(?,1)",(uid,))
        for uid in (22,23,24):
            sponsors.record_request(self.db,NS(from_user=NS(id=uid,is_bot=False),
                chat=NS(id=-1001),invite_link=NS(invite_link="https://t.me/+example")))
        with self.db:
            self.db.execute("UPDATE friend_review SET due=unixepoch()+21600,reason='ожидает вступления'")
        referrals.setup(self.db)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM friend_review WHERE due=0").fetchone()[0],3)
        with patch.object(Bot,"get_chat_member",AsyncMock()) as api, patch.object(referrals,"photo",AsyncMock()) as notify:
            for uid in (22,23,24,22,23,24):
                await referrals.recheck(self.db,self.bot,uid,1)
            api.assert_not_awaited()
            self.assertEqual(tuple(referrals.stats(self.db,11)),(3,3,6000))
            self.assertEqual(club.balance(self.db,11),6000)
            self.assertEqual(notify.await_count,3)

    async def test_request_mixed_and_wrong_link(self):
        import sponsors
        self.pending()
        with self.db:
            self.db.execute("""INSERT INTO campaigns(channel,title,url,goal,requests)
                VALUES(-1002,'News','https://t.me/news',100,0)""")
        event=NS(from_user=NS(id=22,is_bot=False),chat=NS(id=-1001),
                 invite_link=NS(invite_link="https://t.me/+other"))
        with patch.object(Bot,"get_chat_member",AsyncMock(return_value=NS(status="left"))) as api, patch.object(referrals,"photo",AsyncMock()) as notify:
            sponsors.record_request(self.db,event)
            await referrals.recheck(self.db,self.bot,22,1)
            self.assertIn("нет заявки по ссылке · Group",referrals.report(self.db,11))
            self.assertEqual(club.balance(self.db,11),0)
            event.invite_link.invite_link="https://t.me/+example"
            sponsors.record_request(self.db,event)
            await referrals.recheck(self.db,self.bot,22,1)
            self.assertIn("ожидает вступления · News",referrals.report(self.db,11))
            self.assertEqual(club.balance(self.db,11),0)
            api.return_value=NS(status="member")
            await referrals.recheck(self.db,self.bot,22,1)
            self.assertEqual(club.balance(self.db,11),2000)
            notify.assert_awaited_once()

    async def test_previous_campaign_request_cannot_qualify_new_campaign(self):
        self.pending()
        with self.db:
            self.db.execute("INSERT INTO sponsor_requests VALUES(1,22)")
            self.db.execute("UPDATE campaigns SET goal=1,used=1,active=0")
            self.db.execute("INSERT INTO sponsor_hits(channel,uid,campaign,joined) VALUES(-1001,22,1,0)")
            self.db.execute("""INSERT INTO campaigns(channel,title,url,goal,requests)
                VALUES(-1001,'New','https://t.me/+new',100,1)""")
        with patch.object(Bot,"get_chat_member",AsyncMock(return_value=NS(status="left"))):
            await referrals.recheck(self.db,self.bot,22,1)
            self.assertIn("нет заявки по ссылке · New",referrals.report(self.db,11))
            self.assertEqual(club.balance(self.db,11),0)
