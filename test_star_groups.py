import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from aiogram import Bot
from aiogram.types import Update
from bot import dp, membership
from admin import sponsors as admin
import club, star_coins as sc, menu
from network import Network

class Flow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.net = Network(":memory:")
        self.db = self.net.db
        self.addCleanup(self.db.close)
        self.bot = Bot("123456:fake")
        self.addAsyncCleanup(self.bot.session.close)
        self.uid = 22

    async def dispatch(self, **kw):
        update = Update.model_validate(dict(update_id=1, **kw), context={"bot": self.bot})
        await dp.feed_update(self.bot,update,net=self.net,manager=1,username="SolikStarsBot")

    async def test_purchase(self):
        user = dict(id=22,is_bot=False,first_name="User")
        msg = dict(message_id=7,date=1,chat={"id":22,"type":"private"},**{"from":user})
        with patch.object(Bot,"__call__",AsyncMock()) as api:
            ref = sc.order(self.db,self.bot.id,22,12)
            pay = dict(currency="XTR",total_amount=12,invoice_payload=ref)
            q = dict(id="query",**pay,**{"from":user})
            await self.dispatch(pre_checkout_query=q)
            self.assertTrue(api.await_args.args[0].ok)
            self.assertEqual(club.balance(self.db,22),0)
            await self.dispatch(pre_checkout_query=dict(q,id="other"))
            self.assertFalse(api.await_args.args[0].ok)
            pay.update(telegram_payment_charge_id="charge",provider_payment_charge_id="")
            for kind,expected in [("successful_payment",3000),("refunded_payment",0)]:
                for _ in range(2):
                    await self.dispatch(message=dict(msg,**{kind:pay}))
                    self.assertEqual(club.balance(self.db,22),expected)

    async def test_validation(self):
        for i in [1,2]:
            ref = sc.order(self.db,self.bot.id,22,1)
            p = NS(invoice_payload=ref,currency="XTR",total_amount=1,telegram_payment_charge_id="same")
            self.assertIsNone(sc.settle(self.db,self.bot.id,22,p))
            with self.db:
                self.db.execute("UPDATE sol_star_orders SET checkout=? WHERE ref=?",(str(i),ref))
            self.assertIsNone(sc.settle(self.db,9,22,p))
            self.assertIsNone(sc.settle(self.db,self.bot.id,23,p))
            p.total_amount=8
            self.assertIsNone(sc.settle(self.db,self.bot.id,22,p))
            p.total_amount=1
            sc.settle(self.db,self.bot.id,22,p)
        self.assertEqual(club.balance(self.db,22),250)

    async def test_invoice(self):
        bot=AsyncMock()
        bot.id=99
        call=AsyncMock()
        call.message.chat.id=call.from_user.id=22
        call.data="solstars:open"
        await sc.choose(call,bot,self.net)
        rows = call.message.edit_media.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(len(rows),6)
        self.assertEqual(rows[-2][0].style,"primary")
        self.assertEqual(rows[-2][0].callback_data,"solstars:custom")
        call.data="solstars:1"
        await sc.choose(call,bot,self.net)
        bot.send_invoice.assert_not_awaited()
        call.data=call.message.edit_media.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
        await sc.choose(call,bot,self.net)
        self.assertEqual(bot.send_invoice.await_args.kwargs["prices"][0].amount,1)
        for page in ("home","profile"):
            self.assertIn("solstars:open",str(menu.menu(page,self.net,22,"SolikStarsBot",1)))

    async def test_groups(self):
        bot=AsyncMock()
        bot.id=123
        for kind in ("group","supergroup","channel"):
            chat=NS(type=kind,id=-100123,title="Group")
            bot.get_chat.return_value=chat
            me=NS(status="administrator",can_invite_users=False)
            bot.get_chat_member.return_value=me
            self.assertEqual(await admin.channel(bot,chat.id),chat)
            with self.assertRaises(admin.SponsorError):
                await admin.channel(bot,chat.id,"request")
            ev=NS(chat=chat,new_chat_member=me)
            await membership(ev,self.net)
            self.assertTrue(self.db.execute("SELECT * FROM sponsor_channels").fetchone())
            me.status="member"
            with self.assertRaises(admin.SponsorError):
                await admin.channel(bot,chat.id)
            await membership(ev,self.net)
            self.assertFalse(self.db.execute("SELECT * FROM sponsor_channels").fetchone())

    async def test_private_group(self):
        with self.db:
            self.db.execute("INSERT INTO sponsor_draft(owner,step,expires,nonce) VALUES(1,'url',unixepoch()+900,'a')")
        msg=NS(text="https://t.me/+ExampleLink",reply_to_message=None,from_user=NS(id=1),chat=NS(type="private",id=1))
        bot=AsyncMock()
        bot.id=123
        bot.get_chat.return_value=NS(type="supergroup",id=-100123)
        bot.get_chat_member.return_value=NS(status="administrator")
        with patch.object(admin,"render",AsyncMock()):
            await admin.reply(msg,self.net,bot,1)
            msg.text="-100123"
            await admin.reply(msg,self.net,bot,1)
        d=admin.draft(self.db,1)
        self.assertEqual((d["channel"],d["step"],d["url"]),(-100123,"goal","https://t.me/+ExampleLink"))

    async def test_custom_dispatch(self):
        import icons
        user = dict(id=1,is_bot=False,first_name="Owner")
        msg = dict(message_id=7,date=1,chat={"id":1,"type":"private"},**{"from":user})
        async def click(data):
            await self.dispatch(callback_query=dict(id="q",chat_instance="t",data=data,message=msg,**{"from":user}))
        with patch.object(Bot,"__call__",AsyncMock(return_value=True)) as api, patch.dict(icons.SILVER,{"coin":"123","star":"456"}):
            await click("solstars:open")
            card=api.await_args.args[0]
            self.assertIn('emoji-id="123"',card.caption)
            self.assertEqual(card.reply_markup.inline_keyboard[-2][0].icon_custom_emoji_id,"456")
            await click("solstars:custom")
            await self.dispatch(message=dict(msg,text="0"))
            self.assertIn("целое",api.await_args.args[0].text)
            await self.dispatch(message=dict(msg,text="17"))
            card=api.await_args.args[0]
            self.assertIn("4 250 S",card.caption)
            self.assertEqual(card.reply_markup.inline_keyboard[0][0].icon_custom_emoji_id,"123")
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sol_star_orders").fetchone()[0],0)
            await click(card.reply_markup.inline_keyboard[0][0].callback_data)
            self.assertEqual(api.await_args.args[0].prices[0].amount,17)
            self.assertEqual(club.balance(self.db,1),0)
            await click("solstars:custom")
            await click("solstars:open")
            ctx=dp.fsm.get_context(bot=self.bot,chat_id=1,user_id=1)
            self.assertIsNone(await ctx.get_state())

    def test_bad_amount(self):
        for value in ("-1","1.5","", "0", "10001","9"*5000,"+5"," 2"):
            self.assertFalse(sc.valid(value))
        for value in (1,17,10000):
            self.assertTrue(sc.valid(str(value)))
        for value in (True, 1.5, 0, -4, 10001):
            with self.assertRaises(ValueError):
                sc.order(self.db,1,1,value)
