import os
from urllib.parse import urlsplit
from .ledger import nano, fmt, credit, now


async def request(provider, path, body=None, params=None):
    token = os.getenv("XROCKET_TOKEN")
    if not token:
        raise ValueError("Укажи другой способ оплаты.")
    return await provider.request(
        "https://pay.api.xrocket.exchange/api/v1/" + path,
        {"Authorization": "Bearer " + token},
        body,
        params,
    )


async def invoice(provider, ref, amount):
    r = await request(
        provider,
        "invoices",
        dict(
            priceCurrency="TON",
            priceAmount=fmt(amount),
            payCurrencies=["TON"],
            clientInvoiceId=ref,
            expiresIn=1800000,
            numPayments=1,
        ),
    )
    url = r["links"]["telegramBotLink"]
    if (
        not url.startswith("https://t.me/")
        or urlsplit(url).hostname != "t.me"
        or not r["id"]
    ):
        raise ValueError("Проверь счёт.")
    return "xr:" + str(r["id"]), url


async def check(provider, db):
    if not os.getenv("XROCKET_TOKEN"):
        return
    for d in db.execute(
        "SELECT * FROM deposits WHERE kind='rocket' AND proof IS NULL AND created>?",
        (now() - 86400,),
    ).fetchall():
        r = await request(provider, "invoice", params={"invoiceId": d["invoice"][3:]})
        if (
            r.get("status") == "paid"
            and r.get("clientInvoiceId") == d["id"]
            and "xr:" + str(r["id"]) == d["invoice"]
            and r.get("priceCurrency") == "TON"
        ):
            credit(db, d["id"], nano(r["priceAmount"]), d["invoice"])
