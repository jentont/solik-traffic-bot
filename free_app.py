from aiohttp import web
import club, pricing, leased, captcha


def catalog(db, uid: int):
    items = []
    cfg = pricing.config(db)
    for item, slug, _, state, end in club.inventory(db):
        model, floor = pricing.metadata(db, item)
        items.append(
            dict(
                id=item,
                slug=slug,
                title=club.title(slug),
                model=model,
                cost=pricing.evaluate(cfg, slug, model, floor),
                state=state,
                end=end,
            )
        )
    mine = [
        dict(title=club.title(slug), state=state, end=end, cost=cost)
        for slug, state, end, cost in db.execute(
            """SELECT slug,state,until,cost FROM sol_jobs j JOIN sol_pool p ON p.id=j.item WHERE uid=? AND state IN ('pending','active','verify') ORDER BY j.id DESC""",
            (uid,),
        )
    ]
    return dict(items=items, mine=mine, balance=club.balance(db, uid), term=leased.TERM, duration=club.duration())


async def handle(req, net, bot, owner):
    import rent_app

    if (
        req.headers.get("Origin") != rent_app.origin()
        or req.content_type != "application/json"
    ):
        raise web.HTTPForbidden()
    db = net.db
    try:
        body = await req.json()
        import mirrors

        client = mirrors.client(bot, int(body.get("bot") or bot.id))
        uid, _ = rent_app.identity(req, body, False, db, client)
        if not captcha.allowed(db, uid, owner):
            raise ValueError()
    except Exception:
        raise web.HTTPForbidden() from None
    import sponsors
    if uid!=owner and (await sponsors.check(db,bot,uid))[0]:
        return web.json_response({"error":"Подпишись на спонсоров и нажми «Проверить» в чате бота."},status=403)
    if req.match_info["action"] == "catalog":
        return web.json_response(catalog(db, uid))
    action = req.match_info["action"]
    if action not in ("quote", "book", "cancel"):
        raise web.HTTPNotFound()
    try:
        if action == "cancel":
            club.consume(db, uid, body["token"], cancel=True)
            return web.json_response(dict(cancelled=True))
        item = int(body["id"])
        cost = pricing.rate(db, item)
        if body.get("term") != leased.TERM:
            return web.json_response(dict(error="Срок аренды изменился. Открой каталог заново."))
        if body.get("expected") != cost:
            return web.json_response(dict(error="Цена изменилась. Обнови каталог."))
        if action == "quote":
            token, cost = club.confirmation(db, uid, item, "web")
            return web.json_response(dict(token=token, cost=cost, duration=club.duration()))
        selected, slug, price, term, origin, address = club.consume(db, uid, body["token"])
        if selected != item or origin != "web" or cost != price:
            raise ValueError()
        offer = (slug, price, term, address)
        text, rows = club.lot(db, uid, item, owner=owner)
        slug = db.execute("SELECT slug FROM sol_pool WHERE id=?", (item,)).fetchone()[0]
        if slug.startswith("@") or leased.lease(db, item) and not await linked(db, uid):
            await client.send_message(
                uid, text, parse_mode="HTML", reply_markup=club.with_home(rows)
            )
            return web.json_response(
                dict(
                    result="Продолжи в чате бота. До подтверждения подключения S не списываются.",
                    chat=True,
                )
            )
        if leased.lease(db, item):
            if uid in club._issuing or len(club._issuing) >= 12:
                raise ValueError()
            import asyncio

            task = asyncio.create_task(
                club.reserve_lease(db, client, owner, uid, item, "rent", cost, offer=offer)
            )
            club._issuing[uid] = task
            task.add_done_callback(lambda _: club._issuing.pop(uid, None))
            result = await asyncio.shield(task)
        else:
            job = club.book(db, uid, item, "rent", cost, offer=offer)
            result = f"Заявка №{job} · ожидает выдачи. S в резерве."
            await club.notify(bot, owner, f"Заявка №{job} · /nftadmin")
        return web.json_response(dict(result=result))
    except Exception:
        return web.json_response(
            dict(
                error="Не удалось подтвердить аренду. Проверь «Мои NFT», баланс и доступность лота."
            )
        )


async def linked(db, uid):
    try:
        await leased.require_account(db, uid)
    except ValueError:
        return False
    return True
