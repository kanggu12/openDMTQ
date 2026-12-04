"""The Game page, the Songs page, a player's page and the site on made-up quests, mails and locks, for looking at them and for their
tests: the same app over the songs and the players of the database it is given, whose rows this puts in. Five moments, each put in
anew by GET <admin>/looks/<moment>: nothing (a server as it is after the update), top (the same where every player starts at the highest
level, as a new server has it), some, many (a full one: 151 locks, 40 quests in a place, 30 mails), and trouble (a quest whose song was
removed, players with an older app). What is changed on the pages after that is kept as on any server.

    gunicorn --pythonpath tests/goals stand:app
"""

import io
import json
import math
import time

from flask import redirect, request, url_for

from opendmtq_tools import admin, conditions, quest_rules
from opendmtq_tools.admin import core, goals, lifecycle, mails

# The Windows bundle, as most owners have it.
lifecycle.install_kind = lambda: "windows"
app = admin.app
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.jinja_env.auto_reload = True

DAY = 86400
AT_ONCE = goals.AT_ONCE


def day_at(days, hour=0, minute=0):
    """A time of a day from today on (back, below zero), in the server's time zone."""
    d = time.localtime(time.time() + days * DAY)
    return int(time.mktime((d.tm_year, d.tm_mon, d.tm_mday, hour, minute, 0, 0, 0, -1)))


def quests_of(key, start):
    """A ready-made line's quests, numbered from start."""
    ready = conditions.book()["sets"][key]
    return [{"id": start + i, "place": ready["place"], "pos": 10 * (i + 1), "set_key": key, "is_on": 1, "words": {"name": q["name"]}, "goals": q["goals"], "gifts": q["gifts"],
             "level": q.get("level")} for i, q in enumerate(ready["quests"])]


def kept_of(quest, counts):
    """How far somebody is with a quest, as it is kept: each goal's count by what the goal asks."""
    return {quest_rules.goal_key(goal): n for goal, n in zip(quest["goals"], counts)}


def lock(kind, target, *rules, **more):
    return {"kind": kind, "target": target, "mode": "any", "rules": list(rules), "keep_played": 0, "from_at": None, "until_at": None, "changed_at": day_at(-5), "changed_by": "admin", **more}


def mail(n, at, ko, en, text_ko, text_en, **more):
    return {"id": n, "set_key": "", "words": {"line": {"ko": ko, "en": en}, "text": {"ko": text_ko, "en": text_en}}, "gift": {}, "who": "all", "since_guid": 0, "players": [],
            "notice": 1, "show_at": at, "until_at": at + 14 * DAY, "made_at": min(at, day_at(0)), "made_by": "admin", "withdrawn_at": None, **more}


def dawn(w=1280, h=720):
    """A made-up picture for a mail, as a file is sent: the sun over a garden's hills."""
    from PIL import Image, ImageDraw, ImageFilter
    im = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(im)
    for y in range(h):
        part = y / h
        draw.line((0, y, w, y), fill=(int(38 + 210 * part), int(40 + 110 * part), int(92 + 30 * part)))
    glow = Image.new("L", (w, h), 0)
    ImageDraw.Draw(glow).ellipse((w * 0.5, h * 0.3, w * 0.8, h * 0.83), fill=230)
    im.paste((255, 214, 140), mask=glow.filter(ImageFilter.GaussianBlur(70)))
    draw.ellipse((w * 0.58, h * 0.42, w * 0.72, h * 0.67), fill=(255, 238, 200))
    for n, (tone, top) in enumerate((((74, 54, 92), 0.64), ((46, 42, 70), 0.74), ((22, 26, 42), 0.86))):
        points = [(x, h * top + 26 * math.sin(x / (170 - 30 * n) + 2 * n) + 14 * math.sin(x / 61 + n)) for x in range(0, w + 20, 20)]
        draw.polygon([(0, h), *points, (w, h)], fill=tone)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def nothing():
    return {}


def top():
    """The level new players of a new server start at."""
    return {"GameSetting": [{"name": "start_level", "value": "99"}]}


def some():
    """A server with a bit of everything: a weekly line with a quest of the owner's own in it, a daily one, four mails, and songs,
    charts and items behind conditions of every sort. {table: rows}."""
    weekly = quests_of("weekly", 1)
    own = {**weekly[0], "id": 60, "pos": 25, "set_key": "", "gifts": [{"type": "song", "value": 11}, {"type": "max", "value": 5000}],
           "words": {"name": {"ko": "12월의 밤", "en": "A night in December"}, "text": {"ko": "올해의 마지막 도전입니다.", "en": "The last challenge of the year."}},
           "goals": [{"what": "grade", "value": "S", "signature": 2, "count": 3}, {"what": "combo", "value": 300}, {"what": "all_combo"}]}
    places = conditions.book()["places"]
    rules = {place: {name: places[place][name] for name in ("each", "day", "hour")} for place in ("weekly", "game")}
    rules["game"]["each"] = conditions.book()["sets"]["daily"]["each"]
    week, today = (quest_rules.round_of(rules[place], int(time.time())) for place in ("weekly", "game"))
    need = [max(1, g.get("count", 1)) for g in weekly[1]["goals"]]
    most = [max(0, n - 1) for n in need]
    daily_need = [max(1, g.get("count", 1)) for g in quests_of("daily", 30)[0]["goals"]]
    level, price = lambda n: {"type": "level", "value": n}, lambda n: {"type": "max", "value": n}
    record = lambda **more: {"type": "record", "what": "grade", "value": "S", **more}
    eve = {"type": "date", "value": day_at(20, 18)}
    opened = {1: {g: day_at(-8, 9 + g % 12, 7 * g % 60) for g in range(1, 15)}, 2: {1: day_at(-3, 21, 2), 2: day_at(-4, 22, 47), 4: day_at(-4, 20, 15), 8: day_at(-2, 8, 33)},
              3: {g: day_at(-1, 18 + g % 5, 11 * g % 60) for g in (1, 2, 3, 5, 8, 11, 13)}}
    welcome = conditions.book()["mails"]["welcome"]
    return {
        "Quest": [{"who": "all", "since_guid": 0, "players": [], "level": None, "from_at": None, "until_at": None, "made_at": day_at(-20), "changed_at": day_at(-20), **q}
                  for q in weekly + [own] + quests_of("daily", 30)],
        # The second of the weekly line is on this week, the owner's own comes next.
        "GameSetting": [{"name": f"quest_rule_{place}", "value": rule} for place, rule in rules.items()]
        + [{"name": "quest_turn_weekly", "value": {"number": week["number"], "quest": 2, "pos": 20}}, {"name": "quest_turn_game", "value": {"number": today["number"], "quest": 30, "pos": 10}}],
        "PlayerQuest": [{"guid": g, "quest_id": q, "round": r["id"], "counts": kept_of(weekly[1] if q == 2 else quests_of("daily", 30)[0], c), "done_at": at, "changed_at": at or day_at(0, 0, 5)} for g, q, r, c, at in (
            (1, 2, week, need, day_at(-1, 21, 14)), (2, 2, week, need, day_at(-1, 22, 40)), (3, 2, week, most, None), (4, 2, week, need, day_at(-2, 19, 5)),
            (5, 2, week, [1, *[0] * (len(need) - 1)], None), (8, 2, week, need, day_at(-1, 18, 31)), (1, 30, today, daily_need, day_at(0, 0, 10)),
            (3, 30, today, [2, *[0] * (len(daily_need) - 1)], None), (2, 30, today, daily_need, day_at(0, 0, 22)), (7, 30, today, [1, *[0] * (len(daily_need) - 1)], None))],
        "Mail": [
            mail(1, day_at(-9, 20), "환영 이벤트 안내", "The welcome event", "이번 달에는 매주 새 퀘스트가 나옵니다.\nQUEST에서 확인하세요.", "A new quest comes every week this month.\nSee QUEST.",
                 gift={"type": "q", "value": 20}),
            mail(2, day_at(-4, 19, 30), "주말 대회 참가 감사합니다", "Thank you for the weekend cup", "주말 대회에 참가해 주셔서 감사합니다.\n작은 선물을 드립니다.", "Thank you for playing in the weekend cup.\nHere is a small gift.",
                 who="some", players=[1, 2, 4, 8, 10], gift={"type": "max", "value": 10000}),
            mail(3, day_at(-1, 18), "새벽의 정원이 열렸습니다", "Garden at Dawn is open", "새벽의 정원이 모두에게 열렸습니다.\n즐겁게 플레이하세요!", "Garden at Dawn is open to everybody.\nHave fun!"),
            mail(4, day_at(20, 18), "크리스마스 이브 선물", "A gift for Christmas Eve", "즐거운 크리스마스 되세요.\nMAX POINT 5,000을 선물로 드립니다.", "Merry Christmas!\nHere are 5,000 MAX POINT as a gift.",
                 gift={"type": "max", "value": 5000}),
            {**mail(5, day_at(-12), "", "", "", ""), "set_key": "welcome", "words": welcome["words"], "gift": welcome["gift"], "who": "new", "since_guid": 14, "until_at": None}],
        "MailPicture": [dict(zip(("mail_id", "type", "width", "height", "digest", "data"), (3, *mails.clean_picture(dawn()))))],
        "PlayerMail": [{"mail_id": n, "guid": g, "opened_at": at, "how": "game"} for n, by in opened.items() for g, at in by.items()],
        "PlayLock": [*(lock("song", s, level(20)) for s in (3, 7, 12)), *(lock("song", s, price(5000)) for s in (2, 9, 14, 15, 21)), lock("song", 18, eve),
                     lock("song", 5, record(count=3), level(50)), lock("song", 11, {"type": "quest", "value": 60}),
                     *(lock("chart", c, record(signature=2, song=1 + (c - 1) // 9), keep_played=1) for c in (3, 6)), lock("chart", 12, level(50), keep_played=1),
                     lock("item", 30007, level(50)), lock("item", 100005, {"type": "achievement", "value": 13})],
        # What was settled for a player by name: songs paid for, one given by hand, one closed by hand.
        "PlayerOpen": [{"guid": g, "kind": kind, "target": n, "state": state, "how": how, "hand": hand, "at": day_at(-2, 20)} for g, kind, n, state, how, hand in (
            (1, "song", 2, "open", "paid", ""), (3, "song", 3, "", "", "open"), (3, "song", 16, "", "", "closed"), (8, "song", 9, "open", "paid", ""), (1, "song", 14, "open", "paid", ""))],
        # Whose app shows it all: everybody's.
        "old": []}


def trouble():
    """The same server after a song was removed that this week's quest asks for and a quest deleted that opens a song, with some
    players' phones on an older app."""
    out = some()
    week = next(q for q in out["Quest"] if q["id"] == 2)
    week["goals"] = [{"what": "clear", "line": 3, "count": 10}, {"what": "grade", "value": "A", "song": 99}]
    out["old"] = [5, 9, 12, 13, 16]
    # A song that asks for a quest that was deleted, and one that was removed with its lock left.
    out["PlayLock"] += [lock("song", 20, {"type": "quest", "value": 99}), lock("song", 99, {"type": "level", "value": 20})]
    return out


def many():
    """A full server: a lock on every song, on 120 charts and on 7 items, 40 quests in the weekly line (some for some players, with days
    of their own, with long names), 30 mails."""
    out = some()
    level = lambda n: {"type": "level", "value": n}
    price = lambda n: {"type": "max", "value": n}
    items = [30007, 100005]
    with core.db() as con:
        from opendmtq_tools.admin import goals
        known = goals.Known(con)
    items = [*items, *[i for i in sorted(known.items) if i not in items]][:7]
    rules = [[level(10 * n)] for n in range(1, 7)] + [[price(1000 * n)] for n in (2, 3, 5, 8, 12)] + [[level(40), price(30000)], [{"type": "record", "what": "grade", "value": "S", "count": 5, "line": 5, "signature": 3}]]
    out["PlayLock"] = [*(lock("song", s, *rules[i % len(rules)]) for i, s in enumerate(known.songs)),
                       *(lock("chart", c, *[r for r in rules[i % 6]], keep_played=1) for i, c in enumerate(list(known.charts)[:120])),
                       *(lock("item", i, level(50)) for i in items)]
    names = [("아주 긴 이름을 가진 겨울밤의 특별 퀘스트", "A special quest for a long winter night with a long name"), ("새벽 연습", "Early practice"), ("", "")]
    extra = []
    for n in range(40 - sum(q["place"] == "weekly" for q in out["Quest"])):
        ko, en = names[n % 3]
        extra.append({**out["Quest"][0], "id": 100 + n, "pos": 200 + n, "set_key": "", "words": {"name": {"ko": f"{ko} {n + 1}", "en": f"{en} {n + 1}"}} if ko else {},
                      "goals": [{"what": "clear", "count": 2 + n % 5, "signature": 1 + n % 3}], "who": "some" if n in (3, 4) else "all", "players": [1, 2, 3][:3 if n == 3 else 1] if n in (3, 4) else [],
                      "from_at": day_at(9) if n == 7 else None, "until_at": day_at(16) if n == 7 else None})
    out["Quest"] += extra
    out["Mail"] += [mail(100 + n, day_at(-30 - n, 12), f"지난 소식 {30 - n}", f"News from before {30 - n}", "새 곡이 나왔습니다.", "There is a new song.") for n in range(25)]
    return out


MOMENTS = {"nothing": nothing, "top": top, "some": some, "many": many, "trouble": trouble}


def put(rows):
    """The rows in place of what is there of it all."""
    def work(tx):
        for table in ("Quest", "PlayerQuest", "Mail", "MailPicture", "PlayerMail", "PlayLock", "PlayerOpen", "ChartPrice"):
            tx.execute(f"DELETE FROM {table}")
        tx.execute("DELETE FROM GameSetting WHERE name LIKE 'quest%' OR name = 'start_level'")
        # New players start at level 1 here, so that the levels have something to say.
        if not any(row["name"] == "start_level" for row in rows.get("GameSetting", [])):
            tx.execute("INSERT INTO GameSetting (name, value) VALUES ('start_level', '1')")
        # Every player's phone of the last days: with this version's app, but for those who have an older one.
        tx.execute("DELETE FROM PlayerDevice")
        for guid, puid in tx.execute("SELECT CAST(guid AS INTEGER), puid FROM Member WHERE guid IS NOT NULL AND puid IS NOT NULL").fetchall():
            tx.execute("INSERT INTO PlayerDevice (puid, kind, at, app) VALUES (?, 'phone', ?, ?) ON CONFLICT (puid) DO NOTHING", (puid, day_at(-1, 20), int(guid not in rows.get("old", []))))
        for table, some_rows in rows.items():
            for row in some_rows if table != "old" else []:
                values = [json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for v in row.values()]
                tx.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", values)

    with core.db() as con:
        con.write("goals", work)


# The server has a name, as most do.
core.server_name = lambda: "Starlight"


@app.route(core.BASE + "/looks/<name>")
def looks(name):
    """A moment put in for the pages after this one. late: for how many players a lock is open comes after the pages, as on a server with so many
    plays that working it out takes seconds."""
    put(MOMENTS[name]())
    goals.AT_ONCE = -1 if "late" in request.args else AT_ONCE
    return redirect(url_for("game_page"))
