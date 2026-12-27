import partners
import finance
import payroll
import scouts
from icons import IDS
import json
import os
import time
from pathlib import Path
from network import Network
from menu import menu, ITEMS, banner
import headquarters as hq
from operations import add_slot


def build():
    net = Network(":memory:")
    for k in list(os.environ):
        if k.startswith("TRAFFIC_"):
            del os.environ[k]
    net.connect(-1, "solutions_demo")
    add_slot(net.db, -1, int(time.time() + 3600), "Угадай слово")
    net.db.execute("INSERT INTO staff VALUES (2)")
    net.connect(-2, "silver_chat")
    net.connect(-3, "solik_club")
    add_slot(net.db, -2, int(time.time() + 87000), "Угадай слово · Зима")
    db = net.db
    for i in range(1, 4):
        partners.grant(db, 1, 1, i + 3, -i)
        partners.remember(db, i + 3, "demo" + str(i))
    os.environ["SOLIK_DEMO"]="1"
    for i in range(3):
        db.execute(
            "INSERT INTO requests(uid,item,recipient) VALUES (?,?,?)",
            (
                10 + i,
                ["Партнёрство на неделю", "100 звёзд", "Мишка"][i],
                ["@winter_demo", "@star_demo", "@cat_demo"][i],
            ),
        )
    eid = net.create(-1, 24, "Вечерняя игра с Соликом")
    token = net.reserve(eid, -2)
    net.sent(token)
    for n in range(89):
        net.visit(token, 100 + n)
        if n < 42:
            net.member(-1, 100 + n, True, int(time.time()))
            if n < 11:
                net.member(-1, 100 + n, False, int(time.time()))
    db.executemany("INSERT INTO alerts VALUES(?,0)", [(u,) for u in range(100, 224)])
    payroll.configure(db,1,1,"100 5 150 10 200")
    for worker, qty in [(21,6),(22,3)]:
        partners.remember(db,worker,f"scout{worker}")
        scouts.assign(db,1,1,str(worker),True)
        for j in range(qty):
            name=f"club_{worker}_{j}"
            ref=scouts.submit(db,worker,f"@{name} @demo_admin")
            net.connect(-1000-ref,name)
            scouts.review(db,1,1,ref,True)
            net.pause(-1000-ref)
    _, due, last = payroll.totals(db,22)
    payroll.settle(db,1,1,22,last,due)
    os.environ.pop("SOLIK_SHOP_DB",None)
    finance.record(db,1,1,"finincome","1500 реклама -1,-2 пост")
    finance.record(db,1,1,"finexpense","500 хостинг 0 сервер")
    finance.record(db,1,1,"finexpense","250 комиссия -2 размещение")
    IDS.update({key: str(i) for i, key in enumerate(IDS, 1)})
    reverse = {v: k for k, v in IDS.items()}
    pages = {}
    db.execute("INSERT INTO games(chat,word,hint,prompt,deadline) VALUES(-1,'бюро','Пример',42,unixepoch()+180)")

    for uid in (1, 2, 3, 4):
        for enabled in (0, 1):
            if enabled:
                net.db.execute("INSERT INTO alerts VALUES (?,0)", (uid,))
            for page in (
                "home",
                "stars",
                "topup",
                "gifts",
                "prizes",
                "events",
                "rules",
                "services",
                "balance",
                "helpdesk",
                "partner",
                "scout",
                "cabinet",
                "myslots",
                "mytraffic",
                "unpartner:4",
                "unpartner:5",
                "unpartner:6",
                "orders",
                *hq.PAGES,
                "finance:month","finance:prev","finance:all",
                *(f"{section}:{period}{suffix}" for period in ("month","all","prev") for section,suffix in [("finchats",":0"),("finchats",":6"),("finshop",""),("finlog",":0"),("finvoid",":1"),("finvoid",":2"),("finvoid",":3")]),
                *(f"finchat:{period}:{offset}:{cid}" for period in ("month","all","prev") for offset in (0,6) for cid, in db.execute("SELECT id FROM chats UNION SELECT 0")),
                "earnings:21","earnings:22","receipts:21","receipts:22","settle:21",
                "cancel:1",
                "cancel:2",
                "remove:2",
                "close:1",
                "close:2",
                "close:3",
                "stop:1",
                "budget",
                "panel",
                "staff",
                "queue",
            ):
                os.environ["SOLIK_DEMO"]="0" if page=="topup" else "1"
                text, kb = menu(page, net, uid, "solik_demo", 1, "Ваня")
                pages[f"{uid}{enabled}{page}"] = [
                    text,
                    banner(page),
                    [
                        [
                            [
                                k.text,
                                (k.callback_data or "menu:demo").removeprefix("menu:"),
                                "username"
                                if k.text == "Другому"
                                else reverse.get(k.icon_custom_emoji_id),
                            ]
                            for k in row
                        ]
                        for row in kb.inline_keyboard
                    ],
                ]
    html = (
        Path("preview.template")
        .read_text()
        .replace("PAGES_JSON", json.dumps(pages, ensure_ascii=False))
        .replace("ITEMS_JSON", json.dumps(ITEMS, ensure_ascii=False))
    )
    Path("preview.html").write_text(html, encoding="utf8")
    Path("partner.html").write_text(
        html.replace("else selectRole(3)", "else {selectRole(4);show('cabinet')}"),
        encoding="utf8",
    )
    Path("owner.html").write_text(
        html.replace("if(location.hash==='#owner')", "if(true)"), encoding="utf8"
    )


if __name__ == "__main__":
    build()
