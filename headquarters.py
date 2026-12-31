import games
import contests
import payroll
import finance
from operations import readiness
import rewards
import connections
import rotation
import time
from html import escape
from operations import staff, stamp, schedule
from icons import rich, premium_button

PAGES = (
    connections.PAGES
    | payroll.PAGES
    | finance.PAGES
    | {
        "panel",
        "contesthelp",
        "leads",
        "recruit",
        "partners",
        "newpartner",
        "unpartner",
        "rotation",
        "budget",
        "queue",
        "staff",
        "week",
        "reach",
        "groups",
        "campaigns",
        "rounds",
        "newstaff",
        "newslot",
        "newcampaign",
        "newround",
        "archive",
    }
)
OWNER = set(finance.FORMS) | (
    connections.PAGES
    | payroll.PAGES
    | finance.PAGES
    | {
        "leads",
        "recruit",
        "partners",
        "newpartner",
        "unpartner",
        "rotation",
        "budget",
        "queue",
        "staff",
        "newstaff",
        "archive",
        "close",
        "remove",
    }
)
ACTIONS = {
    "close": (
        "Закрыть заявку",
        "queue",
        "UPDATE requests SET state='закрыта' WHERE id=? AND state='ожидает'",
    ),
    "remove": ("Снять права", "staff", "DELETE FROM staff WHERE uid=?"),
    "cancel": ("Отменить событие", "week", "DELETE FROM slots WHERE id=?"),
    "stop": (
        "Остановить кампанию",
        "campaigns",
        "UPDATE events SET until=0 WHERE id=? AND until>unixepoch()",
    ),
}
HELP = {
    **{
        k: (title, "/entry " + example, "")
        for k, (title, example) in finance.FORMS.items()
    },
    "rates": (
        "Ставки за чаты",
        "/rates 100 5 150 10 200",
        "Начальная ставка, второй порог и ставка, третий порог и ставка",
    ),
    "newpartner": (
        "Добавить партнёра",
        "/partner @username или ID [ID_чата]",
        "Например, @winter_demo -1001234567890. Группа необязательна. Повторное добавление привяжет ещё один чат.",
    ),
    "newstaff": (
        "Добавить помощника",
        "/team ID",
        "Укажите числовой ID пользователя. Помощник сможет планировать игры и управлять анонсами. Заявки и назначение прав останутся у владельца.",
    ),
    "newslot": (
        "Запланировать раздачу",
        "/slot ID_чата ГГГГ-ММ-ДД ЧЧ:ММ название",
        "На ближайшие семь дней по Москве. Согласуйте время с партнёром. Подписчики получат напоминание за 10 минут. Саму игру запускает администратор группы.",
    ),
    "newcampaign": (
        "Создать анонс",
        "/draft ID_чата часы текст",
        "Срок от 1 до 168 часов с момента создания. Администратор смотрит /show номер и публикует через /post номер.",
    ),
    "newround": (
        "Угадай слово",
        "/word ID_чата слово сумма_S подсказка",
        "Вместо суммы поставьте «-» для обычного приза. Свою сумму задаёт владелец. Отправьте команду только в личке. В группу передайте лишь /play и номер раунда.",
    ),
}


def allowed(db, uid, owner, section):
    return uid == owner or (section not in OWNER and staff(db, uid, owner))


def apply(db, uid, owner, action, num):
    if action not in ACTIONS or not allowed(db, uid, owner, action):
        raise ValueError("Нет доступа")
    with db:
        _, page, sql = ACTIONS[action]
        if not db.execute(sql, (num,)).rowcount:
            raise ValueError("Уже обработано")
    return page


def is_panel(page):
    return page.split(":")[0] in PAGES | set(ACTIONS)


def screen(page, db, uid, owner, key):
    section, _, param = page.partition(":")
    if not allowed(db, uid, owner, section):
        return "Нет доступа", []
    if section in finance.PAGES:
        return finance.screen(db, section, param, key)
    if section in payroll.PAGES:
        text, rows = payroll.screen(db, section, param, key)
        if section == "rates":
            rows.insert(
                0, [premium_button(text="Изменить ставки", callback_data="form:rates")]
            )
        return text, rows
    offset = int(param or "0")
    rows = []

    def count(q):
        return db.execute(q).fetchone()[0]

    def items(q):
        found = db.execute(q + " LIMIT 7 OFFSET ?", (offset,)).fetchall()
        return found[:6], len(found) > 6

    more = False
    title = lambda t: f"<b>{escape(t)}</b>"
    if section == "contesthelp":
        text = (
            escape(contests.GUIDE) + f"\n\nОбычный приз · {games.default_prize(db)} S"
        )
        rows = [[key("К играм", "rounds")]]
    elif section in connections.PAGES:
        text, rows = connections.screen(section, db, key)
    elif section == "partners":
        text = title("Партнёры") + " · " + str(count("SELECT count(*) FROM partners"))
        data, more = items(
            "SELECT p.uid,d.handle FROM partners p LEFT JOIN directory d ON d.uid=p.uid ORDER BY p.uid"
        )
        rows = [[key("Добавить партнёра", "newpartner")]]
        for i, n in data:
            label = "@" + n if n else str(i)
            text += f"\n{escape(label)} · <code>{i}</code>"
            rows.append([key("Снять доступ · " + label, f"unpartner:{i}")])
    elif section == "unpartner":
        text = f"Закрыть кабинет партнёра {offset} и отвязать его чаты?"
        rows = [[key("Снять доступ", f"revoke:{offset}"), key("Назад", "partners")]]
    elif section == "budget":
        text = (
            title("Призовой фонд")
            + "\n\n"
            + games.fund(db)
            + "\n\n<code>/gameprize 500</code> — сменить обычный приз для новых игр"
            + "\n/contest — создать игру\n/cancelgame номер — отменить до старта\n/template — шаблон раундов за S"
        )
        rows = [[key("К играм", "rounds")]]
        data, more = items(
            """SELECT game,winner,price,state FROM rewards JOIN games ON game=id WHERE winner IS NOT NULL AND prize_s IS NULL ORDER BY state IN ('sending','check','hold') DESC,game DESC"""
        )
        for gid, user, price, state in data:
            text += f"\n\n№{gid} · {price} ⭐ · {rewards.labels[state]}\nПолучатель <code>{user}</code>"
    elif section == "rotation":
        try:
            current = rotation.plan(db)
            start, slots, n = current
            text = (
                title("Ротация на неделю")
                + "\n/audit — отчёт по всем чатам · /template — шаблон игр"
                + f"\n{stamp(start)[:5]} — {stamp(start + 518400)[:5]} · МСК\n\nПубличных чатов · {n}\nНовых мест · {len(slots)}\nПо одному каждому, ещё одно — лидерам по числу игроков за 7 дней (до 20% чатов)."
            )
            if slots:
                text += "\n\nПервые места"
                for chat, at, t in slots[:4]:
                    handle = db.execute(
                        "SELECT name FROM chats WHERE id=?", (chat,)
                    ).fetchone()[0]
                    text += f"\n{stamp(at)} · @{escape(handle)}"
                text += "\n\nПосле утверждения заполните /template. Для автозапуска администратор чата должен включить /autoplay on."
                rows = [
                    [key("Утвердить расписание", "approve:" + rotation.digest(current))]
                ]
            else:
                text += "\n\nСвободных назначений нет или неделя уже распланирована."
        except ValueError as exc:
            text = str(exc)
    elif section == "panel":
        slots = schedule(db)
        next_game = (
            f"{stamp(slots[0]['start'])} МСК · {escape(slots[0]['title'])}"
            if slots
            else "Нет запланированных игр"
        )
        text = f"{rich('dashboard', '📊')} " + title(
            "Штаб Солика" if uid == owner else "Команда Солика"
        )
        text += f"\n\nЧатов  <b>{count('SELECT count(*) FROM chats WHERE active')}</b>   ·   Подписчиков  <b>{count('SELECT count(*) FROM alerts')}</b>\n"
        if uid == owner:
            pending = count("SELECT count(*) FROM requests WHERE state='ожидает'")
            text += f"Ждут ответа  <b>{pending}</b>   ·   Помощников  <b>{count('SELECT count(*) FROM staff')}</b>\n"
            rows.append([key("Аренда NFT", "stock")])
            rows.append([key("Финансы", "finance")])
            rows.append([key("Заявки", "queue"), key("Команда", "staff")])
            rows.append(
                [key("Призовой фонд", "budget"), key("Подключения", "connections")]
            )
            rows.append([key("Партнёры", "partners"), key("Ротация", "rotation")])
        text += f"\n<blockquote><b>Ближайшая игра</b>\n{next_game}</blockquote>"
        rows.extend(
            [
                [key("Календарь", "week"), key("Игры", "rounds")],
                [key("Чаты", "groups"), key("Анонсы", "campaigns")],
                [key("Аудитория за неделю", "reach")],
            ]
        )
    elif section in HELP:
        name, cmd, desc = HELP[section]
        text = f"{title(name)}\n\n{desc}\n\n<code>{cmd}</code>"
        rows.append(
            [premium_button(text="Ввести данные", callback_data="form:" + section)]
        )
        if section != "newstaff":
            rows.append([key("Посмотреть ID чатов", "groups")])
    elif section in ACTIONS:
        text = f"{title(ACTIONS[section][0])} · №{offset}\n\nПодтвердите действие."
        rows = [
            [
                key("Подтвердить", f"do:{section}:{offset}"),
                key("Назад", ACTIONS[section][1]),
            ]
        ]
    elif section in ("queue", "archive"):
        opened = section == "queue"
        data, more = items(
            "SELECT id,item,recipient,uid FROM requests WHERE state="
            + ("'ожидает' ORDER BY id" if opened else "'закрыта' ORDER BY id DESC")
        )
        text = title("Ждут ответа" if opened else "Архив заявок")
        if not data:
            text += "\n\nЗдесь пока пусто."
        for i, item, recipient, buyer in data:
            text += f"\n\n№{i} · {escape(item)} → {escape(recipient)}\nПокупатель · <code>{buyer}</code>"
            if opened:
                rows.append([key(f"Закрыть №{i}", f"close:{i}")])
        rows.append(
            [
                key(
                    "В архив" if opened else "К заявкам",
                    "archive" if opened else "queue",
                )
            ]
        )
    elif section == "recruit":
        text = (
            title("Поиск партнёров")
            + "\n/hire ID или @username — дать доступ\n/fire ID или @username — снять доступ\n\nСотрудники предлагают чаты через /lead. У них нет прав помощника."
        )
        rows = [
            [key("Предложенные чаты", "leads")],
            [key("Заработок и выплаты", "payroll")],
        ]
        data, more = items(
            "SELECT s.uid,d.handle,s.status FROM scouts s LEFT JOIN directory d ON d.uid=s.uid WHERE s.status!='закрыт' ORDER BY s.status='на рассмотрении' DESC,s.uid"
        )
        for i, name, state in data:
            text += f"\n\n{escape('@' + name if name else str(i))} · {state}\n<code>{'/hire' if state == 'на рассмотрении' else '/fire'} {i}</code>"
    elif section == "leads":
        text = (
            title("Чаты на проверке")
            + "\nСначала подключи чат через /partner. После подтверждения сотрудник получит начисление."
        )
        data, more = items(
            "SELECT id,uid,handle,contact FROM leads WHERE status='ожидает' ORDER BY id"
        )
        for i, u, h, contact in data:
            text += f"\n\n№{i} · @{h} · контакт @{contact}\nСотрудник {u}"
            rows.append(
                [
                    key(f"Принять №{i}", f"confirmlead:{i}"),
                    key(f"Отклонить №{i}", f"leadno:{i}"),
                ]
            )
        if not data:
            text += "\nНет новых чатов."
        rows.append([key("Сотрудники", "recruit")])
    elif section == "staff":
        text = (
            title("Команда") + "\n\nПомощники управляют играми, расписанием и анонсами."
        )
        data, more = items("SELECT uid FROM staff ORDER BY uid")
        rows = [
            [key("Поиск партнёров", "recruit")],
            [key("Добавить помощника", "newstaff")],
        ] + [[key(f"Снять права · {i}", f"remove:{i}")] for (i,) in data]
    elif section == "week":
        text = title("Расписание · МСК")
        data, more = items(
            "SELECT slots.id,start,title,name FROM slots JOIN chats ON chat=chats.id WHERE active AND start>unixepoch() ORDER BY start"
        )
        rows = [[key("Добавить событие", "newslot")]]
        for i, at, t, n in data:
            text += f"\n\n№{i} · <b>{stamp(at)}</b> · @{escape(n or '—')}\n{escape(t)}"
            text += " · " + readiness(db, i)
            rows.append([key(f"Отменить №{i}", f"cancel:{i}")])
        if not data:
            text += "\n\nНеделя свободна."
    elif section == "groups":
        text = title("Подключённые чаты") + "\n\nВступили / остались за всё время"
        data, more = items(
            """SELECT c.id,c.name,count(j.visitor),coalesce(sum(j.present),0) FROM chats c LEFT JOIN joins j ON c.id=j.chat WHERE c.active GROUP BY c.id ORDER BY 3 DESC"""
        )
        for i, n, total, left in data:
            text += f"\n\n<b>{escape(n or 'Закрытая группа')}</b> · {total} / {left}\n<code>{i}</code>"
        if not data:
            text += "\n\nДля подключения отправьте /connect в группе."
    elif section == "reach":
        text = title("Аудитория · последние 7 дней")
        views = count(
            "SELECT count(distinct visitor) FROM visits WHERE started>=unixepoch()-604800"
        )
        joined, left = db.execute(
            "SELECT count(*),coalesce(sum(present),0) FROM joins WHERE joined>=unixepoch()-604800"
        ).fetchone()
        rate = f"{left / joined:.0%}" if joined else "—"
        text += f"\n\nЗапустили по ссылкам · <b>{views}</b>\nВступлений · <b>{joined}</b>\nОстались · <b>{left}</b>  ({rate})\n\n<i>Запуски считаются по людям, вступления — по парам человек и чат. Статус по последним обновлениям Telegram.</i>"
        rows = [[key("По чатам за всё время", "groups")]]
    elif section == "campaigns":
        text = title("Активные анонсы")
        rows = [[key("Новый анонс", "newcampaign")]]
        data, more = items(
            "SELECT e.id,e.body,count(v.visitor) FROM events e LEFT JOIN visits v ON e.id=v.event WHERE until>unixepoch() GROUP BY e.id ORDER BY e.id DESC"
        )
        for i, t, n in data:
            text += f"\n\n№{i} · {escape(t[:50])}\nЗапусков · {n}   /report {i}"
            rows.append([key(f"Остановить №{i}", f"stop:{i}")])
    else:
        text = title("Конкурсы") + "\n\nНовые раунды и результаты"
        rows = [
            [key("Создать конкурс", "contesthelp")],
            [key("Подготовить раунд", "newround")],
        ]
        data, more = items(
            "SELECT g.id,g.chat,g.deadline,g.winner,count(p.player),g.kind,g.prize_s FROM games g LEFT JOIN players p ON g.id=p.game GROUP BY g.id ORDER BY g.id DESC"
        )
        for i, chat, end, winner, n, kind, prize in data:
            state = (
                "Есть победитель"
                if winner
                else f"/play {i}"
                if end is None
                else "В игре"
                if end > time.time()
                else "Завершён"
            )
            if prize:
                state += f" · {prize} S"
            text += f"\n\n{contests.NAMES[kind]} №{i} · {state} · Игроков {n}\n<code>{chat}</code>"
    nav = []
    if section not in ACTIONS and section != "unpartner" and offset:
        nav.append(key("Предыдущие", f"{section}:{max(0, offset - 6)}"))
    if more:
        nav.append(key("Далее", f"{section}:{offset + 6}"))
    if nav:
        rows.append(nav)
    if section != "panel":
        rows.append([key("В штаб", "panel")])
    return text, rows
