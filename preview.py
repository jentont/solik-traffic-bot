import club
import stock
import asyncio
import rentals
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


def demo_club(db,reverse):
    import leased
    club.register(db, 3)

    samples = [
        ("CookieHeart-847", 30000), ("IceCream-48", 0), ("LolPop-759", 45000),
        ("LushBouquet-35", 50000), ("PrettyPosy-201", 0), ("SwagBag-17", 0),
        ("TamaGadget-26", 0), ("WhipCupcake-91", 170000), ("LolPop-240", 0),
    ]
    db.executemany("INSERT INTO sol_pool(slug,sale) VALUES(?,?)",samples)
    leased.apply_snapshot(db,[(name,chr(i+65)*48,int(time.time())+30*86400,True) for i,name in enumerate(["@frost_demo","@solik_demo","@star_demo"])])
    ids=[row[0] for row in db.execute("SELECT item FROM sol_leases")]
    leased.enable(db,ids)
    views = {}
    def add(route, view):
        text, rows = view
        views["club:"+route] = [text, [
            [[k.text, k.callback_data or "club:external",reverse.get(k.icon_custom_emoji_id),k.style]
              for k in row] for row in rows
        ]]
    add("rental", rentals.rental())
    add("handles",club.gifts(db,3,"handles"))
    for i in ids:
        add(f"lot:{i}:group",club.lot(db,3,i))
    add("sale",club.gifts(db,3,"sale"))
    for watch in (0,1):
        db.execute("UPDATE sol_people SET watch=? WHERE uid=3",(watch,))
        add(f"list{watch}",club.catalog(db,3))
    for i,(_,price) in enumerate(samples,1):
        add(f"group:{i}",club.gifts(db,3,"group",str(i)))
        add(f"lot:{i}:group",club.lot(db,3,i))
        if price:
            add(f"lot:{i}:sale",club.lot(db,3,i,"sale"))
    for kind in rentals.CATEGORIES:
        names = ["@solstice","@polaris","@silver","@winter","@snowdrop","@frost","@northern","@comet"] if kind=="names" else [club.title(slug) for slug,_ in samples]
        batch=rentals.Batch(kind, items=[
            rentals.Offer(name,"x"*48, (i+1)*12000000, 1 if i%3 else 3, [7,14,30,90][i%4])
            for i,name in enumerate(names)
        ])
        for days in rentals.DURATIONS:
            for page in [0,1]:
                route=f"{kind}:{days}:{page}:{kind}:"
                add(route,rentals.listing(kind,batch,days,page))
                add("flt:"+route,rentals.durations(kind,route.split(":")[1:]))
    return views


def build():
    os.environ.pop("MARKETAPP_TOKEN",None)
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
    import games
    db.execute("INSERT INTO games(chat,word,hint,prompt,deadline,prize_s,kind) VALUES(-1,'','Пример',41,unixepoch()-180,2000,'quick')")
    db.execute("UPDATE games SET winner=3 WHERE prompt=41")
    db.execute("INSERT INTO games(chat,word,hint,prompt,deadline,prize_s) VALUES(-1,'бюро','Пример',42,unixepoch()+180,?)",(games.default_prize(db),))

    for uid in (1, 2, 3, 4):
        for enabled in (0, 1):
            if enabled:
                net.db.execute("INSERT INTO alerts VALUES (?,0)", (uid,))
            for page in (
                "home",
                "mirrors",
                "stars",
                "topup",
                "gifts",
                "prizes",
                "events",
                "rules",
                "services",
                "balance",
                "helpdesk",
                "terms",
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
                if page=="panel" and uid==1:
                    copy,buttons=asyncio.run(stock.panel(db,uid,"stock"))
                    pages[f"{uid}{enabled}stock"]=[copy,"panel",[[[b.text,"panel" if b.callback_data=="menu:panel" else "demo",None,b.style] for b in row] for row in buttons]]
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
                                k.style,
                            ]
                            for k in row
                        ]
                        for row in kb.inline_keyboard
                    ],
                ]
    html = (
        Path("preview.template")
        .read_text()
        .replace("CLUB_JSON", json.dumps(demo_club(db, reverse), ensure_ascii=False))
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
