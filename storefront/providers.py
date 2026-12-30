import os
import asyncio
from decimal import Decimal
from urllib.parse import urlsplit
import aiohttp
from pytoniq_core import Address, Cell
from tonutils.client import ToncenterV3Client
from tonutils.wallet import WalletV3R2, WalletV4R2, WalletV5R1
from .ledger import nano, fmt, now, credit


def raw(value):
    a = Address(value)
    if a.wc != 0 or a.is_test_only:
        raise ValueError("Требуется адрес основной сети")
    return a.to_str(is_user_friendly=False).lower()


def check_tx(t, address):
    m = t.get("in_msg") or {}
    desc = t.get("description") or {}
    if not (
        t.get("finality") == "finalized"
        and t.get("emulated") is False
        and desc.get("aborted") is False
        and m.get("source")
        and m.get("bounced") is False
        and t.get("hash")
        and str(t.get("account")).lower() == address
        and str(m.get("destination")).lower() == address
    ):
        return
    decoded = (m.get("message_content") or {}).get("decoded") or {}
    if decoded.get("type") == "text_comment" and str(
        decoded.get("comment", "")
    ).startswith("solik-"):
        return decoded["comment"], int(m["value"]), "ton:" + t["hash"]


class Provider:
    def __init__(self):
        self.bps = int(os.getenv("STARS_MARKUP_BPS", "1500"))
        self.fee = nano(os.getenv("NETWORK_TON", "0.05"))
        self.reserve = nano(os.getenv("WALLET_RESERVE", "0.5"))
        self.limit = nano(os.getenv("MAX_ORDER_TON", "5"))
        if not 0 <= self.bps <= 10000 or self.limit <= 0:
            raise ValueError("Проверь лимит и наценку")
        self.key = os.environ["TONCENTER_KEY"]
        self.marketkey = os.environ["MARKETAPP_TOKEN"]
        self.sendkey = os.environ["SEND_TOKEN"]
        self.client = ToncenterV3Client(api_key=self.key, rps=5)
        cls = {"v4r2": WalletV4R2, "v5r1": WalletV5R1, "v3r2": WalletV3R2}[
            os.environ["TON_WALLET_VERSION"].lower()
        ]
        self.wallet = cls.from_mnemonic(
            self.client, os.environ["TON_MNEMONIC"].split()
        )[0]
        self.address = self.wallet.address.to_str(is_bounceable=False)
        self.raw = raw(self.address)
        if self.raw != raw(os.environ["TON_ADDRESS"]):
            raise ValueError("Адрес кошелька кассы не совпадает")
        self.allowed = {
            raw(a.strip()) for a in os.environ["FRAGMENT_ADDRESSES"].split(",")
        }
        if not all((self.key, self.marketkey, self.sendkey, self.allowed)):
            raise ValueError("Нет ключей кассы")

    async def request(self, url, headers, body=None, params=None):
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=12)
        ) as session:
            async with session.request(
                "POST" if body is not None else "GET",
                url,
                headers=headers,
                json=body,
                params=params,
                allow_redirects=False,
            ) as r:
                if r.status not in (200,201):
                    raise RuntimeError("API unavailable")
                import json

                return json.loads(await r.text(), parse_float=Decimal)

    async def market(self, method, **body):
        return await self.request(
            "https://api.marketapp.org/v1/fragment/stars/" + method + "/",
            {"Authorization": self.marketkey},
            body,
        )

    async def info(self, target, qty):
        who = await self.market("recipient", username=target)
        data = await self.market("price", quantity=qty)
        amount = Decimal(str(data.get("gram", data.get("ton"))))
        cost = nano(format(amount, "f"))
        if not who.get("name") or cost <= 0 or cost + self.fee > self.limit:
            raise ValueError("Проверь получателя или уменьши пакет.")
        return who["name"], cost + self.fee

    async def crypto(self, method, **body):
        response = await self.request(
            "https://pay.crypt.bot/api/" + method,
            {"Crypto-Pay-API-Token": self.sendkey},
            body,
        )
        if response.get("ok") is not True:
            raise RuntimeError()
        return response["result"]

    async def invoice(self, ref, amount):
        r = await self.crypto(
            "createInvoice",
            asset="TON",
            amount=fmt(amount),
            payload=ref,
            expires_in=1800,
            allow_comments=False,
        )
        url = r["bot_invoice_url"]
        if urlsplit(url).hostname != "t.me" or not url.startswith("https://t.me/"):
            raise RuntimeError()
        return str(r["invoice_id"]), url

    async def check_invoices(self, db):
        pending = {
            r["invoice"]: r
            for r in db.execute(
                "SELECT * FROM deposits WHERE proof IS NULL AND kind='send' AND invoice IS NOT NULL AND created>? ORDER BY created DESC",
                (now() - 86400,),
            )
        }
        ids = list(pending)
        for i in range(0, len(ids), 80):
            data = await self.crypto(
                "getInvoices", invoice_ids=",".join(ids[i : i + 80])
            )
            for inv in data["items"]:
                key = str(inv["invoice_id"])
                d = pending.get(key)
                if (
                    d
                    and inv.get("status") == "paid"
                    and inv.get("asset") == "TON"
                    and inv.get("payload") == d["id"]
                ):
                    credit(db, d["id"], nano(inv["amount"]), "send:" + key)

    async def check_chain(self, db):
        since = db.execute(
            "SELECT min(created) FROM deposits WHERE kind='ton' AND proof IS NULL AND created>?",
            (now() - 7 * 86400,),
        ).fetchone()[0]
        if not since:
            return
        offset = 0
        while True:
            result = await self.request(
                "https://toncenter.com/api/v3/transactions",
                {"X-API-Key": self.key},
                params={
                    "account": self.address,
                    "limit": 100,
                    "offset": offset,
                    "start_utime": since - 120,
                    "sort": "desc",
                },
            )
            for t in result["transactions"]:
                event = check_tx(t, self.raw)
                if (
                    event
                    and db.execute(
                        "SELECT 1 FROM deposits WHERE id=? AND kind='ton'", (event[0],)
                    ).fetchone()
                ):
                    credit(db, *event)
            if len(result["transactions"]) < 100:
                break
            offset += 100
            await asyncio.sleep(0.35)

    async def preflight(self):
        await self.crypto("getMe")
        await self.market("price", quantity=50)
        balance = await self.client.get_account_balance(self.address)
        if int(balance) <= self.reserve:
            raise RuntimeError("Пополните отдельный кошелёк кассы сверх резерва")

    async def prepare(self, o):
        target = o["recipient"]
        if (await self.market("recipient", username=target))["name"] != o["name"]:
            raise ValueError()
        if (
            int(await self.client.get_account_balance(self.address))
            < o["cost"] + self.reserve
        ):
            raise ValueError()
        tx = (
            await self.market(
                "buy", username=target, quantity=o["qty"], currency="GRAM"
            )
        )["transaction"]
        if tx["validUntil"] <= now() + 5 or len(tx["messages"]) != 1:
            raise ValueError()
        m = tx["messages"][0]
        amount = int(m["amount"])
        if (
            m.get("stateInit")
            or not m.get("payload")
            or raw(m["address"]) not in self.allowed
            or not 0 < amount <= o["cost"] - self.fee
        ):
            raise ValueError()
        return [
            self.wallet.create_wallet_internal_message(
                destination=Address(m["address"]),
                value=amount,
                body=Cell.one_from_boc(m["payload"]),
            )
        ]

    async def send(self, messages):
        return await self.wallet.raw_transfer(messages=messages)
