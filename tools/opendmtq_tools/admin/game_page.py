"""The Game page: the quests of the game's QUEST screen, the mails of its MESSAGE, and the songs, charts and items that are locked
until something is so. This module turns what is kept (quests.py, mails.py, locks.py) into what the page and its sheets show, each
thing said as the game says it (conditions.py and quest_rules.py have the judge and the words, the same as the game server's), and a
form as it is being filled into what a player will see of it (quest_look(), lock_look()).

The condition's sheet is the Songs page's and a player's page's too (lock_sheet.html)."""

import datetime
import functools
import json
import time
import zlib

from flask import Response, abort, flash, redirect, render_template, request, send_file, url_for
from markupsafe import escape

from .. import conditions, quest_rules
from . import core, game, goals, locks, mails, quests, signin_forms, site
from .core import Refused, app, BASE, db, t, tp
from .song_pages import served_song_list

# The three places of the game's QUEST screen, in its order.
PLACES = ("weekly", "game", "level")
# How many of the mails sent their sheet lists, the newest first.
MAILS_SHOWN = 100


def picture(song):
    """The address of a song's picture on these pages: through the server the one the site has, on the admin pages' own port one of theirs."""
    return site.jacket(song) if not core.public_url() else url_for("song_jacket", song=song["song_id"])


@app.route(BASE + "/songs/<int:song>/jacket")
def song_jacket(song):
    one = next((s for s in served_song_list() if s["song_id"] == song), None)
    path = site.jacket_file(one) if one else None
    return send_file(path, max_age=3600) if path else abort(404)


class Now:
    """What every part of the page is worked out from, read once for a page while its handle on the database is open: the songs,
    items and names (goals.Known), what each player has (goals.Everyone), the quests with their lines, the mails and the locks. What
    only some parts need is read as the first of them asks (a sheet's preview asks for little of it, several times a minute).
    wait: for how many players each lock is open is worked out however long it takes. Without it the page stands at once, and where one
    takes long its number comes after it (lock_numbers())."""

    def __init__(self, con, wait=False):
        self.con, self.time, self.wait = con, int(time.time()), wait
        self.known = goals.Known(con)
        self.everyone = goals.Everyone(con, self.known)
        self.listed = {s["song_id"]: s for s in served_song_list()}
        self.charts, self.titles, self.names = self.known.charts, self.known.songs, self.known.names
        self.players = [{"id": guid, "name": name} for guid, name in sorted(self.everyone.players.items(), key=lambda one: one[1].lower())]
        self.called = self.everyone.players
        self.quests = list(self.known.quests.values())
        self.lines = quests.lines(con, self.known, self.quests)
        self.sets = quests.sets_view(con, self.lines)
        self.locks = locks.read(con)

    @functools.cached_property
    def once_ready(self):
        return quests.once_ready(self.con)

    @functools.cached_property
    def mails(self):
        return mails.read(self.con)

    @functools.cached_property
    def pictures(self):
        return mails.pictures(self.con)

    @functools.cached_property
    def open(self):
        """For how many players each of the locks is open: {(kind, number): that, None while it is to come}."""
        return dict(zip(self.locks, self.everyone.open_for([(lock, *target) for target, lock in self.locks.items()], self.wait))) if self.locks else {}

    @functools.cached_property
    def lost(self):
        """What nobody can open any more, but for what is locked so on purpose: {(kind, number)}."""
        found = locks.without_way(self.con, self.known, self.locks, locks.going_on(self.known.quests)) if self.locks else ()
        return {one for one in found if not locks.meant(self.locks[one])}

    def versions(self, all_of=True):
        """What each thing of the page is now, for a change of it that is sent from here: {"song:4": its lock's version, "quest:3", "mail:2",
        "place:weekly"}, and "locks" of everything that is locked. all_of: the locks alone without it."""
        out = {f"{kind}:{target}": locks.version_of(lock) for (kind, target), lock in self.locks.items()}
        out["locks"] = locks.version_of_all(self.locks)
        if all_of:
            out.update({f"quest:{q['id']}": quests.version_of(q) for q in self.quests})
            out.update({f"mail:{m['id']}": mails.version_of(m, self.pictures.get(m["id"])) for m in self.mails})
            out.update({f"place:{place}": quests.version_of_place(stand["rule"], stand["all"]) for place, stand in self.lines.items()})
        return out

    @functools.cached_property
    def did(self):
        """Who has done what of the quests: {(quest, round): {player: when, None while under way}}."""
        out = {}
        for guid, quest, of, at in self.con.execute("SELECT guid, quest_id, round, done_at FROM PlayerQuest").fetchall():
            if guid in self.called:
                out.setdefault((quest, of), {})[guid] = at
        return out

    @functools.cached_property
    def opened(self):
        """Who opened which mail: {mail: {player: when}}."""
        out = {}
        for mail, guid, at in self.con.execute("SELECT mail_id, guid, opened_at FROM PlayerMail").fetchall():
            out.setdefault(mail, {})[guid] = at
        return out

    def is_open(self, kind, target):
        """Whether something is open to everybody, now and later: a gift of it gives nothing."""
        lock = self.locks.get((kind, target))
        return lock is None or (lock["until_at"] is not None and lock["until_at"] <= self.time)

    def pic(self, song):
        return picture(self.listed[song])

    def level(self, guid):
        return self.everyone.part("player")[guid]["level"]


def own(words):
    """The page's language of words said in both; without the game's marks for a smaller line."""
    return (words.get(core.lang()) or words.get("en") or "") if isinstance(words, dict) else str(words)


def plain(short):
    """A jacket's short words without the game's mark for smaller ones: (the words, whether they are small)."""
    text = own(short)
    return text.replace("[sub]", "").replace("[/sub]", ""), "[sub]" in text


# ------------------------------------------------------------------------------------------------------- quests

def gift_words(k, gift, short=False, game=False):
    """A gift as it is said. short: in the few words of the violet box, where a title longer than that is the word for a song; game: as the
    game itself draws it there, which parts no thousands."""
    kind, n = gift["type"], gift["value"]
    if kind in ("max", "q", "exp"):
        return f"{n if game else format(n, ',')} {kind.upper()}" if short else own(k.known.gift(gift)["name"])
    name = k.known.target(kind, n)
    title = own(name) if name else ""
    if short and (not title or len(title) > 12):
        return {"song": tp("goals.box_song"), "chart": tp("goals.box_chart"), "item": tp("goals.box_item")}[kind]
    return title


def chart_words(k, chart, title=True):
    """A chart as the pages write it: "First Light 3 LINE HARD"."""
    song, line, signature, _ = k.charts[chart]
    words = f"{line - 1} LINE {conditions.book()['signatures'][str(signature)]}"
    return f"{k.titles.get(song, '')} {words}" if title else words


def days_of(round_, q=None):
    """A quest's days as the game writes them, "26. 11. 30 ~ 26. 12. 06": its round's first and the last that is whole (the day before
    the next round's), or the quest's own where they are fewer."""
    last = datetime.datetime.combine(datetime.date.fromtimestamp(round_["until"]) - datetime.timedelta(1), datetime.time(12)).timestamp()
    if q:
        round_, last = {"from": max(round_["from"], q["from_at"] or 0)}, min(last, (q["until_at"] or last + 1) - 1)
    one = [time.strftime("%y. %m. %d", time.localtime(x)) for x in (round_["from"], last)]
    return tp("goals.game_days", days=" ~ ".join(one))


def day_words(at, hour=True, years=True):
    """A moment said short: 12월 7일 05:00, 7 Dec 05:00 (its year only when it is another one, and never in a line of days)."""
    d = time.localtime(at)
    months = conditions.book()["months"]
    year = "" if d.tm_year == time.localtime().tm_year or not years else tp("goals.year", n=d.tm_year)
    words = tp("goals.day", month=d.tm_mon if core.lang() == "ko" else months[d.tm_mon - 1][:3], day=d.tm_mday, year=year).strip()
    return f"{words} {time.strftime('%H:%M', d)}" if hour else words


def round_after(k, place, n):
    """The round of a place that is n after the one that is on, by the calendar; None for a place whose quests are done once."""
    rule, now = k.lines[place]["rule"], k.lines[place]["round"]
    start = now and datetime.datetime.fromtimestamp(now["from"]) + datetime.timedelta((7 if rule["each"] == "week" else 1) * n)
    # (An hour into it: a clock that was put forward meanwhile does not bring the round before.)
    return now and quest_rules.round_of(rule, int(start.timestamp()) + 3600)


def form_days(form, k, q, place):
    """The days the game will write at a quest, from the turn its form has it at: the next one, the last of its line, where it is, or its own days."""
    if not k.lines[place]["round"] or q["who"] != "all":
        return ""
    if q["from_at"] or q["until_at"]:
        at = max(q["from_at"] or k.time, k.time)
        round_ = quest_rules.round_of(k.lines[place]["rule"], at)
        return days_of(round_, q) if not q["until_at"] or q["until_at"] > at else ""
    mine = int(form["quest"]) if form.get("quest", "").isdigit() else 0
    line = [one["id"] for one in shown_line(k, place)]
    others = [n for n in line if n != mine]
    turn = form.get("turn", "next")
    n = line.index(mine) if turn == "stay" and mine in line else len(others) if turn == "last" else min(1, len(others))
    return days_of(round_after(k, place, n))


def quest_shown(k, q, place, days=""):
    """A quest as its place on the game's screen shows it to somebody who has not begun it (goals_macros.html: quest_open)."""
    words = quest_rules.quest_words(q, k.names)
    # Over many goals the game's page has no room for the text, or for the days.
    room = quest_rules.detail(len(q["goals"]), bool(days), words["text"])
    return {"place": place, "level": q.get("level") or 10, "heading": heading(place), "name": own(words["name"]), "text": own(words["text"]) if room["text"] else "",
            "gift": gift_words(k, q["gifts"][0], True, True) if q["gifts"] else "", "days": days if room["dates"] else "",
            "goals": [{"line": own(quest_rules.goal_line(g, k.names)), "have": 0, "need": max(1, g.get("count", 1))} for g in q["goals"]]}


def heading(place):
    """A place's heading in the game."""
    return {"weekly": tp("goals.place_weekly"), "game": tp("goals.place_game"), "level": tp("goals.place_level")}[place]


def rule_said(rule):
    """When a place's next quest comes."""
    hour = f"{rule['hour']:02d}:00"
    if rule["each"] == "week":
        return tp("goals.rule_week", day=week_days()[rule["day"] - 1], hour=hour)
    return tp("goals.rule_daily", hour=hour) if rule["each"] == "day" else tp("goals.rule_done")


def week_days():
    return [tp("goals.mon"), tp("goals.tue"), tp("goals.wed"), tp("goals.thu"), tp("goals.fri"), tp("goals.sat"), tp("goals.sun")]


def trouble_of(k, q):
    """Why nobody can do a quest now: a song it names that nobody can play (hidden, removed, closed for everybody), or too few of the kind."""
    name, shut = own(k.names["quests"][q["id"]]), k.lines[q["place"]]["shut"]
    of_song = any("song" in g and not quest_rules.goal_possible(g, k.known.charts, k.known.fits, shut) for g in q["goals"])
    return tp("goals.no_song", name=name) if of_song else tp("goals.no_charts", name=name)


def offer(ready, rule):
    """What a press on an empty place's switch puts there: the ready-made line and when its quests come."""
    n = len(conditions.book()["sets"][ready["key"]]["quests"])
    when = rule_said(rule) if rule["each"] != "done" else ""
    return " · ".join(x for x in ((ready["name"], tp("goals.n_quests", n=n)) if n > 1 else ()) + (when,) if x)


def quest_values(k, q):
    """A quest as its form has it: each field's name with its value, for the sheet to be filled with."""
    out = {"quest": q["id"], "own": not q["set"], "place": q["place"], "gift": [g["type"] for g in q["gifts"]], "who": q["who"], "player": q["players"], "level": q["level"] or 20, "turn": "stay",
           "only": only_by(k, [q["id"]], "goals.only_by_quest") if q["id"] in k.known.quests else {}}
    for i, g in enumerate(q["goals"]):
        out.update({f"what_{i}": g["what"], f"count_{i}": g.get("count", 1), f"line_{i}": g.get("line", ""), f"signature_{i}": g.get("signature", ""), f"song_{i}": g.get("song", ""),
                    f"different_{i}": "1" if g.get("different") else "", f"stars_{i}": g.get("stars", "")})
        if g["what"] in ("grade", "combo", "accuracy", "score"):
            out[f"{g['what']}_{i}"] = g["value"]
    out.update({f"gift_{g['type']}": g["value"] for g in q["gifts"]})
    # A chart is given through the API: its row in the form has the one there is.
    chart = next((g["value"] for g in q["gifts"] if g["type"] == "chart"), None)
    if chart is not None:
        out["chart_name"] = chart_words(k, chart) if chart in k.charts else str(chart)
    for part in ("name", "text"):
        out.update({f"{part}_{code}": ((q["words"] or {}).get(part) or {}).get(code, "") for code in ("ko", "en")})
    if q["from_at"] or q["until_at"]:
        # Its last day is the one before the moment it ends at.
        out.update({name: time.strftime("%Y-%m-%d", time.localtime(q[at] - less)) if q[at] else "" for name, at, less in (("from", "from_at", 0), ("until", "until_at", 1))})
    return out


def after(day):
    """The first moment after a day a form names: "to the 12th" is the whole of the 12th."""
    try:
        return int((datetime.datetime.strptime(day, "%Y-%m-%d") + datetime.timedelta(1)).timestamp())
    except (ValueError, OverflowError):
        return goals.moment(day)


def set_rows(key):
    """A ready-made line's quests as rows of their own, numbered below zero: they are in no table yet."""
    s = conditions.book()["sets"][key]
    return [{"id": -(i + 1), "pos": i, "set": key, "on": True, "place": s["place"], "words": {"name": q["name"]}, "goals": q["goals"], "gifts": q["gifts"], "who": "all",
             "since_guid": 0, "players": [], "level": q.get("level"), "from_at": None, "until_at": None} for i, q in enumerate(s["quests"])]


def who_said(k, row):
    """For whom a quest or a mail is, in a few words."""
    if row["who"] != "some":
        return tp("goals.to_all") if row["who"] == "all" else tp("goals.to_new")
    there = [guid for guid in row["players"] if guid in k.called]
    return tp("goals.to_gone") if not there else k.called[there[0]] if len(there) == 1 else tp("goals.to_some", n=len(there))


def shown_line(k, place):
    """The quests of a place's line that are for everybody now, in the order they come: from the one that is on where each has its round."""
    stand = k.lines[place]
    line = [q for q in stand["line"] if q["who"] == "all" and quest_rules.is_time(q, k.time)]
    at = next((i for i, q in enumerate(line) if q["id"] == stand["turn"]), 0) if stand["round"] else 0
    return line[at:] + line[:at]


def only_by(k, mine, words):
    """What nobody could open without these quests (their numbers): for the question before they go, its names and the choice to unlock
    it ({more, tick}, {} for nothing). words: the line's key."""
    found = [(one["kind"], one["id"]) for one in locks.opens(k.con, k.known, k.locks, k.known.quests, set(mine)) if one["only"]] if k.locks and mine else []
    if not found:
        return {}
    names = [" ".join(x for x in (one["name"], one["chart"]) if x) for one in (thing(k, *target) for target in found[:3])]
    said = ", ".join(names) if len(found) <= 3 else tp("goals.names_more", names=", ".join(names), n=len(found) - 3)
    songs = all(kind == "song" for kind, _ in found)
    return {"more": tp(words, names=said), "tick": tp("goals.free_song" if songs and len(found) == 1 else "goals.free_songs" if songs else "goals.free_those")}


def freed(mine):
    """The same things as a change takes them: [(kind, number)], asked before the quests are gone."""
    with db() as con:
        known, there = goals.Known(con), locks.read(con)
        return [(one["kind"], one["id"]) for one in locks.opens(con, known, there, known.quests, set(mine)) if one["only"]]


def free(targets):
    """Their locks off with the quests that opened them, and the words that say it. (They are not locked again: nothing would open them.)"""
    if not targets:
        return ""
    with db() as con:
        what = said_things(Now(con), targets)
    locks.remove([{"kind": kind, "id": target} for kind, target in targets])
    return " " + t("goals.did_free", what=what)


def place_view(k, place):
    """One of the three places: the quest that is on and how far the players are with it, or the ready-made one that a press on its
    switch puts there; and its line for the sheet."""
    stand, about = k.lines[place], conditions.book()["places"][place]
    rule, round_ = stand["rule"], stand["round"]
    # What is on and what of it can be shown: one the game cannot show or nobody can do stands aside, and its line goes on without it.
    on = [q for q in stand["all"] if q["on"]]
    bad = [q for q in on if q not in stand["line"]]
    line = [q for q in stand["line"] if q["who"] == "all" and quest_rules.is_time(q, k.time)]
    sets = [{"key": one["key"], "name": own(one["name"]), "fact": set_fact(one["key"]), "on": one["on"], "why": one["why"],
             # (Another line that is put in takes the one that is in out.)
             "only": only_by(k, [q["id"] for q in on if (q["set"] == one["key"] if one["on"] else q["set"] not in ("", one["key"]))], "goals.only_by_place")} for one in k.sets if one["place"] == place]
    # Without a line: the ready-made one, as it would stand there.
    shown = line or set_rows(sets[0]["key"])
    out = {"key": place, "heading": heading(place), "short": own(about["name"]), "on": bool(on), "rule": rule_said(rule), "each": rule["each"], "day": rule["day"],
           "hour": f"{rule['hour']:02d}:00", "sets": sets, "offer": offer(sets[0], rule), "trouble": "", "bad_values": {}, "id": 0, "done": 0, "of": len(k.players), "said": "", "next": "",
           # Nobody can be below a level that everybody begins at: no licence is left to get, and what decides it is the level new players begin with.
           "start_level": game.settings(k.con)["start_level"] if not on and sets[0]["why"] == "level" and not stand["all"] else None,
           # What turning it off would close, or a ready-made line that is taken out of it.
           "only": only_by(k, [one["id"] for one in on], "goals.only_by_place") if on else {}}
    at = next((i for i, q in enumerate(shown) if q["id"] == stand["turn"]), 0)
    # One after the other: where each player is, and the quest most of them are at.
    where = {}
    if line and not round_:
        done = {guid: {f"{quest}:{of}" for (quest, of), by in k.did.items() if by.get(guid)} for guid in k.called}
        for guid in k.called:
            got = quest_rules.quest_now(line, None, None, guid, k.level(guid), done[guid], k.time)
            where.setdefault(got[2] if got else None, []).append(guid)
        at = max((i for i in where if i is not None), key=lambda i: len(where[i]), default=0)
    q = shown[at]
    if bad:
        out.update(trouble=trouble_of(k, bad[0]), bad_values=quest_values(k, bad[0]))
    out["open"] = quest_shown(k, q, place, days_of(round_, q) if round_ else "")
    out.update({"level": q["level"] or 10, "name": out["open"]["name"], "gift": gift_words(k, q["gifts"][0], True) if q["gifts"] else "", "values": quest_values(k, q)})
    if line:
        out["id"] = q["id"]
    if line and round_:
        out["done"] = sum(1 for done_at in k.did.get((q["id"], round_["id"]), {}).values() if done_at)
        out["said"] = tp("goals.done_by", n=out["done"], all=out["of"])
        out["next"] = tp("goals.next", when=day_words(round_["until"]))
    elif line:
        out["done"] = len(where.get(at, []))
        out["said"] = tp("goals.now_at", n=out["done"], all=out["of"])
    # The one that is on keeps its round: the others move behind it.
    fixed = 1 if round_ else 0
    out["line"] = [{**line_row(k, one, when, first, here), "moves": len(line) - fixed > 1, "up": i > fixed, "down": fixed <= i < len(line) - 1}
                   for i, (one, when, first, here) in enumerate(turns(k, place, line, at, where))]
    # Beside the line: those for some players alone, those whose days are not now, and those that stand aside.
    out["line"] += [line_row(k, one, who_said(k, one) if one["who"] != "all" else days_said(one) if one not in bad else "", False, 0, one in bad) for one in on if one not in line]
    return out


def turns(k, place, line, at, where):
    """A line in its order, from the quest that is on: (quest, the day it comes or the level it begins at or its number, whether it is
    on, how many are at it)."""
    round_, each = k.lines[place]["round"], k.lines[place]["rule"]["each"]
    for i in range(len(line)):
        n = (at + i) % len(line) if round_ else i
        if round_:
            # By the calendar: a day with a clock change has 23 or 25 hours.
            start = datetime.datetime.fromtimestamp(round_["from"]) + datetime.timedelta((7 if each == "week" else 1) * i)
            when = tp("goals.this_week") if not i and each == "week" else tp("goals.today") if not i else day_words(start.timestamp(), False, False)
        else:
            when = f"LV.{line[n]['level'] or 1}" if place == "level" else str(n + 1)
        yield line[n], when, i == 0 if round_ else bool(where.get(n)), 0 if round_ else len(where.get(n, []))


def line_row(k, q, when, now, here, bad=False):
    """A quest's row in its place's line."""
    return {"id": q["id"], "when": when, "name": own(k.names["quests"][q["id"]]), "goals": goals_said(k, q), "gift": gift_words(k, q["gifts"][0], True) if q["gifts"] else "",
            "mark": "" if q["set"] else tp("goals.ready_changed") if q["id"] in k.once_ready else tp("goals.own"), "now": now, "here": here, "bad": bad, "values": quest_values(k, q)}


def days_said(q):
    """The days a quest takes its turn in, where it has its own."""
    return " ~ ".join(day_words(at, False) for at in (q["from_at"], q["until_at"] and q["until_at"] - 1) if at)


def goals_said(k, q):
    """A quest's goals on one line."""
    return " · ".join(own(quest_rules.goal_line(g, k.names)) for g in q["goals"])


def set_fact(key):
    """What a ready-made line is, in a line: how many quests, and what they give."""
    ready, most = conditions.book()["sets"][key], {}
    for q in ready["quests"]:
        for g in q["gifts"]:
            most.setdefault(g["type"], []).append(g["value"])
    gifts = " + ".join(f"{min(v):,}{f'~{max(v):,}' if max(v) != min(v) else ''} {kind.upper()}" for kind, v in most.items() if kind in ("max", "q", "exp"))
    n = len(ready["quests"])
    return (tp("goals.set_fact", n=n, gifts=gifts) if gifts else tp("goals.n_quests", n=n)) if n > 1 else gifts


def quest_form(form, k):
    """A quest from its form as it is now: unfinished parts by what the form starts with (the save is strict)."""
    def n(name, low, high, start):
        text = "".join(c for c in form.get(name, "") if c.isdigit())
        return min(high, max(low, int(text))) if text else start
    asked = []
    for i in sorted({int(key[5:]) for key in form if key.startswith("what_") and key[5:].isdigit()})[:5]:
        g = {"what": form.get(f"what_{i}", "clear")}
        if g["what"] == "grade":
            g["value"] = form.get(f"grade_{i}", "A")
        elif g["what"] in ("combo", "accuracy", "score"):
            g["value"] = n(f"{g['what']}_{i}", 1, 2000000, {"combo": 200, "accuracy": 95, "score": 500000}[g["what"]])
        for part in ("line", "signature", "stars"):
            if form.get(f"{part}_{i}", "").isdigit():
                g[part] = int(form[f"{part}_{i}"])
        if form.get(f"song_{i}", "").isdigit():
            g["song"] = int(form[f"song_{i}"])
        count = n(f"count_{i}", 1, 1000, 1)
        if count > 1:
            g["count"] = count
            if form.get(f"different_{i}") and "song" not in g:
                g["different"] = 1
        asked.append(g)
    gifts = []
    for kind in form.getlist("gift")[:3]:
        if kind in ("max", "q", "exp"):
            gifts.append({"type": kind, "value": n(f"gift_{kind}", 1, 99999999, 1)})
        elif form.get(f"gift_{kind}", "").isdigit():
            gifts.append({"type": kind, "value": int(form[f"gift_{kind}"])})
    # The game's list shows the first one: a song or an item before an amount.
    gifts.sort(key=lambda g: g["type"] in ("max", "q", "exp"))
    words = {part: {code: form.get(f"{part}_{code}", "").strip() for code in ("ko", "en")} for part in ("name", "text")}
    own = form.get("turn") == "days"
    days = {"from_at": goals.moment(form.get("from")) if own else None, "until_at": after(form.get("until", "")) if own else None}
    return {"id": 0, "pos": 0, "set": "", "on": True, "words": words, "goals": asked or [{"what": "clear"}], "gifts": gifts, "who": form.get("who") or "all", "since_guid": 0,
            "players": [int(x) for x in form.getlist("player") if x.isdigit()], "level": n("level", 1, 99, 10), **days}


# A new quest before anything is chosen: three songs, for the MAX POINT a weekly one gives.
DRAFT = {"what_0": "clear", "count_0": "3", "gift": "max", "gift_max": "3000", "place": "weekly"}


def quest_look(form, k):
    """The quest of a form as the game will show it, with each goal's line for the form itself and the name that stands where none
    is written, in both languages; and what of its goals and rewards the server would not keep (wrong). The form's own language
    (tongue) is the game's here: an owner writes the other one too."""
    q, place = quest_form(form, k), form.get("place") if form.get("place") in PLACES else "weekly"
    tongue = form.get("tongue") if form.get("tongue") in ("ko", "en") else core.lang()
    with core.acting_as(tongue, None):
        days = form_days(form, k, q, place)
        shown = quest_shown(k, q, place, days)
    words = quest_rules.quest_words({**q, "words": {}}, k.names)["name"]
    # Whether its page in the game has the room for the text over its goals: for the one written, or for a line of it.
    room = quest_rules.detail(len(q["goals"]), bool(days), quest_rules.quest_words(q, k.names)["text"] if any(q["words"]["text"].values()) else {"ko": "."})["text"]
    return {**shown, "lang": tongue, "lines": [own(quest_rules.goal_line(g, k.names)) for g in q["goals"]], "names": words, "wrong": quest_wrong(form, k, q),
            "room": "" if room else tp("goals.text_no_room", n=len(q["goals"]))}


def quest_wrong(form, k, q):
    """What of a quest's goals and rewards the server would not keep: {field, words} for its form, or None. One by one, so that the field
    is the goal's or the reward's own."""
    numbers = sorted({int(key[5:]) for key in form if key.startswith("what_") and key[5:].isdigit()})
    for i, goal in zip(numbers, q["goals"]):
        try:
            goals.clean(quest_rules.clean_goals, [goal], k.known.playable)
        except Refused as e:
            of = e.code[4:].removesuffix("_gone")
            return {"field": f"{of if of in ('song', 'score', 'accuracy', 'combo', 'line', 'signature') else 'count'}_{i}", "words": core.plain(e.words)}
    for gift in q["gifts"]:
        try:
            goals.clean(quest_rules.clean_gifts, [gift], k.known.gifts())
        except Refused as e:
            return {"field": f"gift_{gift['type']}", "words": core.plain(e.words)}
    # A goal that only the quest itself would open: of them all, then which one it is.
    asked = {**q, "id": int(form["quest"]) if form.get("quest", "").isdigit() else 0, "place": form.get("place", "weekly")}
    for i, some in [(None, q["goals"]), *((i, [goal]) for i, goal in zip(numbers, q["goals"]))] if k.locks else ():
        try:
            quests.own_way(k.con, {**asked, "goals": some}, k.known)
        except Refused as e:
            if i is not None:
                return {"field": f"song_{i}" if form.get(f"song_{i}") else f"count_{i}", "words": core.plain(e.words)}
            continue
        if i is None:
            break
    return None


# ------------------------------------------------------------------------------------------------------- mails

def mail_text(k, m):
    """What the game's window says of a mail: its text, or its line and what it gives where it has none."""
    text = own(m["words"].get("text", {})).replace("{server}", core.server_name())
    return text or "\n".join([own(m["words"].get("line", {})).replace("{server}", core.server_name())] + ([gift_words(k, m["gift"])] if m["gift"] else []))


def mail_view(k, m):
    """A mail: its line and words, to whom, what it gives, how many of them opened it and when each did."""
    words, opened = m["words"], k.opened.get(m["id"], {})
    people = [p for p in k.players if quest_rules.for_player(m, p["id"])]
    state = mails.state_of(m, k.time)
    return {"id": m["id"], "line": own(words.get("line", {})).replace("{server}", core.server_name()), "text": mail_text(k, m), "picture": k.pictures.get(m["id"]), "who": who_said(k, m),
            "gift": gift_words(k, m["gift"]) if m["gift"] else "", "waits": day_words(m["show_at"]) if state == "later" else "", "when": day_words(m["show_at"]),
            # Taken back, or not sent at all: it stays in the list, dim, until it is taken out of it.
            "back": state in ("taken_back", "not_sent"), "state": {"over": tp("goals.mail_over"), "taken_back": tp("goals.mail_taken"), "not_sent": tp("goals.mail_unsent")}.get(state, ""), "over": state == "over",
            "values": mail_values(k, m) if state == "later" else None, "opened": sum(p["id"] in opened for p in people), "of": len(people)}


def mail_values(k, m):
    """A mail that is planned as its form has it."""
    gift, pic = m["gift"], k.pictures.get(m["id"])
    out = {"mail": m["id"], "own": True, "who": m["who"], "player": m["players"], "gift": gift["type"] if gift else "", "toast": "1" if m["notice"] else "", "when": "at",
           "at": time.strftime("%Y-%m-%dT%H:%M", time.localtime(m["show_at"])), "days": (m["until_at"] - m["show_at"]) // 86400 if m["until_at"] else mails.DAYS,
           "picture_kept": "1" if pic else "", "picture_at": url_for("game_mail_picture", number=m["id"], v=pic["digest"]) if pic else "",
           **{f"{part}_{code}": (m["words"].get(part) or {}).get(code, "") for part in ("line", "text") for code in ("ko", "en")}}
    if gift:
        out[f"gift_{gift['type']}"] = gift["value"]
    return out


def who_when(people, at):
    """People in the order they did something, those who have not after them: [{id, name, at: when, or "" for not yet}]. at: {player: when}."""
    return [{"id": p["id"], "name": p["name"], "at": day_words(at[p["id"]]) if at.get(p["id"]) else ""}
            for p in sorted(people, key=lambda p: (not at.get(p["id"]), -(at.get(p["id"]) or 0), p["name"].lower()))]


def welcome_view(k):
    """The ready-made mail for new players."""
    m = conditions.book()["mails"]["welcome"]
    on = next((one for one in k.mails if one["set"] == "welcome" and mails.state_of(one, k.time) == "on"), None)
    people = [p for p in k.players if quest_rules.for_player(on, p["id"])] if on else []
    # As the form of a mail has it: one's own words in its place.
    values = {"welcome": "1", "who": "new", "gift": m["gift"]["type"], f"gift_{m['gift']['type']}": m["gift"]["value"], "toast": "",
              **{f"{part}_{code}": m["words"][part][code].replace("{server}", core.server_name()) for part in ("line", "text") for code in ("ko", "en")}}
    return {"on": bool(on), "line": own(m["words"]["line"]), "text": own(m["words"]["text"]).replace("{server}", core.server_name()), "gift": gift_words(k, m["gift"]),
            "opened": sum(p["id"] in k.opened.get(on["id"], {}) for p in people) if on else 0, "of": len(people), "id": on["id"] if on else 0, "values": values}


# ------------------------------------------------------------------------------------------------------- locks

def thing(k, kind, target):
    """A song, a chart or an item that is locked: its name, its picture, how a form names it. None for one the server does not have
    (gone_locks() has those)."""
    name = k.known.target(kind, target)
    if name is None:
        return None
    out = {"target": f"{kind}:{target}", "name": own(name), "pic": "", "chart": "", "sig": ""}
    if kind == "item":
        return out
    song = k.charts[target][0] if kind == "chart" else target
    if kind == "chart":
        out.update(chart=chart_words(k, target, False), sig=f"sig{k.charts[target][2]}")
    return {**out, "name": k.titles[song], "pic": k.pic(song)}


def lock_groups(k):
    """What is locked, by what opens it: the things with the same condition together, the ones with most of them first."""
    groups = {}
    for (kind, target), lock in k.locks.items():
        one = thing(k, kind, target)
        if one:
            key = (kind, json.dumps(lock["rules"]), lock["mode"], lock["from_at"], lock["until_at"])
            groups.setdefault(key, []).append((lock, kind, target, one))
    out = []
    # What nobody can open is the first to see.
    for (kind, *rest), rows in sorted(groups.items(), key=lambda g: (not any((kind, target) in k.lost for _, kind, target, _ in g[1]), locks.KINDS.index(g[0][0]), -len(g[1]))):
        lock, first = rows[0][0], rows[0][3]
        short, small = plain(shortest(k, lock))
        targets, things = [(kind, target) for _, kind, target, _ in rows], [one for *_, one in rows]
        # The one song they are all of, where they are of one.
        of = {song_of(k, *target) for target in targets}
        # Of them all, as the sheet says it before they are locked.
        open_for = k.everyone.open_for_all([(lock, *target) for lock, target in zip((row[0] for row in rows), targets)], k.wait)
        # Its number is its condition's own: what is open in a list stays open, and nothing else opens in the place of one that went.
        out.append({"id": zlib.crc32(repr((kind, *rest)).encode()), "ask": tp("goals.unlock_ask", what=n_things(targets)) if len(targets) > 1 else tp("goals.unlock_ask_one", name=things[0]["name"]),
                    "kind": kind, "pic": first["pic"], "word": short, "small": small, "many": len(rows), "line": line_of(k, lock),
                    "what": things_said(kind, [one["name"] for one in things]), "open": open_for, "of": len(k.players), "things": things,
                    # (said None: the number is to come; widest has the place it needs.)
                    "said": said_of(k, lock, targets, open_for), "widest": widest(k), "bar": said_of(k, lock, targets, None) is None, "values": lock_values(lock, of.pop() if len(of) == 1 else 0),
                    "lost": lost_said(k, lock) if any(target in k.lost for target in targets) else ""})
    return out


def lock_numbers(k, songs):
    """What the pages say for how many players each lock is open, for those whose number came after the page: {the element's data-coming:
    [the words, how much of the bar is filled, in percent]}. songs: of the Songs page's rows, else of the Game page's groups."""
    if songs:
        return {f"song-{target}": [said_of(k, lock, [(kind, target)], k.open[kind, target]), 0] for (kind, target), lock in k.locks.items() if kind == "song"}
    return {f"lock-{g['id']}": [g["said"], round(100 * g["open"] / g["of"], 1) if g["of"] else 0] for g in lock_groups(k)}


def lost_said(k, lock):
    """Why nobody can open what has this lock, for the page to say beside it."""
    if lock["rules"] and all(rule["type"] == "given" for rule in lock["rules"]):
        return tp("goals.lost_gift")
    if len(lock["rules"]) == 1 and lock["rules"][0]["type"] == "quest":
        return tp("goals.lost_quest" if lock["rules"][0]["value"] in k.known.quests else "goals.lost_quest_gone")
    return tp("goals.lost")


def gone_locks(k):
    """Locks on what the server does not have any more: each by its number, to be taken off as any other."""
    return [{"target": f"{kind}:{target}", "name": {"song": tp("goals.gone_song", n=target), "chart": tp("goals.gone_chart", n=target), "item": tp("goals.gone_item", n=target)}[kind]}
            for kind, target in k.locks if k.known.target(kind, target) is None]


def said_of(k, lock, targets, open_for):
    """How a lock stands, in words: for how many it is open; of songs with nothing but a price, how often one was bought; of a day
    alone, how long it is until then. open_for None: None where the count is what says it."""
    rules = lock["rules"] or [{"type": "nobody"}]
    if all(r["type"] in ("max", "q") for r in rules):
        keys = {f"{kind}:{target}" for kind, target in targets}
        n = sum(how == "paid" for of in k.everyone.part("open").values() for key, (_, how) in of.items() if key in keys)
        return tp("goals.bought", n=n) if n else tp("goals.bought_none")
    if len(rules) == 1 and rules[0]["type"] == "date" and rules[0]["value"] > k.time:
        return tp("goals.in_days", n=max(1, round((rules[0]["value"] - k.time) / 86400)))
    return None if open_for is None else tp("goals.open_for", n=open_for, all=len(k.players))


def widest(k):
    """How a lock's number is said at its widest: the place that is kept for one that is to come."""
    return tp("goals.open_for", n=len(k.players), all=len(k.players))


def lock_values(lock, song=0):
    """A lock as its form has it, for the sheet to be filled with. song: the one it is on, or whose chart (0: of several, or an item)."""
    field = lambda at: time.strftime("%Y-%m-%dT%H:%M", time.localtime(at)) if at else ""
    out = {"rule": [r["type"] for r in lock["rules"]] or ["nobody"], "mode": lock["mode"], "keep_played": "1" if lock["keep_played"] else "",
           "time": "set" if lock["until_at"] or lock["from_at"] else "always"}
    if out["time"] == "set":
        out.update(time_from=field(lock["from_at"]), time_until=field(lock["until_at"]))
    for r in lock["rules"]:
        if r["type"] == "date":
            out["date"] = field(r["value"])
            continue
        if r["type"] in ("record", "plays"):
            on = r.get("song")
            out[f"{r['type']}_on"] = "any" if on is None else "this" if on == song else "song"
            if on not in (None, song):
                out[f"{r['type']}_song"] = on
        if r["type"] == "record":
            out.update(record_what=r["what"], record_count=r.get("count", 1), record_line=r.get("line", ""), record_signature=r.get("signature", ""), record_stars=r.get("stars", ""))
            if "value" in r:
                out[f"record_{r['what']}"] = r["value"]
        elif "value" in r:
            out[r["type"]] = r["value"]
    return out


def shortest(k, lock):
    """The word or two on the jacket, for a player nobody in particular: the first rule's."""
    return conditions.rule_words((lock["rules"] or [{"type": "nobody"}])[0], None, k.names, k.time)["short"]


def line_of(k, lock):
    """A lock's condition on one line, as the owner reads it: "레벨 20", "레벨 30 또는 MAX POINT 20,000"."""
    # (That a deleted quest opens it no more is said beside the line, with everything else nobody can open.)
    lines = [tp("goals.quest_gone") if r["type"] == "quest" and r["value"] not in k.known.quests else own(conditions.rule_words(r, None, k.names, k.time)["line"])
             for r in lock["rules"] or [{"type": "nobody"}]]
    # Within a sentence the next one begins small, but for what is written in capitals (ALL COMBO).
    lines[1:] = [x[:1].lower() + x[1:] if x[1:2].islower() else x for x in lines[1:]]
    line = (tp("goals.and") if lock["mode"] == "all" else tp("goals.or")).join(lines)
    if lock.get("until_at"):
        return tp("goals.line_until", line=line, when=day_words(lock["until_at"]))
    return tp("goals.line_from", line=line, when=day_words(lock["from_at"])) if lock.get("from_at") and lock["from_at"] > k.time else line


def things_said(kind, names):
    """Songs, charts or items in a few words: the first one's name, and how many more there are; of charts that are all one song's, its name
    and how many."""
    if len(names) == 1:
        return names[0]
    if kind == "chart" and len(set(names)) == 1:
        return tp("goals.charts_of_one", name=names[0], n=len(names))
    n = len(names) - 1
    return {"song": tp("goals.songs_more", name=names[0], n=n), "chart": tp("goals.charts_more", name=names[0], n=n), "item": tp("goals.items_more", name=names[0], n=n)}[kind]


def locks_said(k):
    """How much is locked: "곡 7개, 차트 3개, 아이템 2개"."""
    return n_things([(kind, target) for kind, target in k.locks if k.known.target(kind, target)])


def n_things(targets):
    """How many songs, charts and items: "곡 7개, 차트 3개, 아이템 2개"."""
    n = {of: sum(1 for kind, _ in targets if kind == of) for of in locks.KINDS}
    parts = [tp("goals.n_songs", n=n["song"])] * bool(n["song"]) + [tp("goals.n_charts", n=n["chart"])] * bool(n["chart"]) + [tp("goals.n_items", n=n["item"])] * bool(n["item"])
    return ", ".join(parts)


def moment(text, start):
    """A form's date and time as Unix time in the server's zone, else start."""
    try:
        return goals.moment(text) or start
    except Refused:
        return start


def lock_form(form, k, song=0):
    """A lock from its form as it is now, nothing refused: what is not filled in has what the form starts with. song: the one it is
    for, or whose chart, for a record asked on it."""
    def n(name, low, high, start):
        text = "".join(c for c in form.get(name, "") if c.isdigit())
        return min(high, max(low, int(text))) if text else start
    rules, tomorrow = [], k.time + 86400
    for kind in form.getlist("rule")[:5]:
        rule = {"type": kind}
        if kind in ("level", "max", "q", "plays"):
            rule["value"] = n(kind, 1, 99 if kind == "level" else 99999999, {"level": 20, "max": 5000, "q": 20, "plays": 50}[kind])
        elif kind in ("quest", "achievement"):
            rule["value"] = n(kind, 1, 10**9, 1)
        elif kind == "date":
            rule["value"] = moment(form.get("date", ""), tomorrow)
        elif kind == "record":
            rule["what"] = form.get("record_what") or "grade"
            if rule["what"] == "grade":
                rule["value"] = form.get("record_grade") or "S"
            elif rule["what"] in ("accuracy", "score"):
                rule["value"] = n(f"record_{rule['what']}", 1, 2000000, {"accuracy": 95, "score": 500000}[rule["what"]])
            for part in ("line", "signature", "stars"):
                if form.get(f"record_{part}", "").isdigit():
                    rule[part] = int(form[f"record_{part}"])
            if form.get("record_on", "any") == "any":
                rule["count"] = n("record_count", 1, 500, 3)
        # On the song itself, whichever of those ticked it is, or on another one.
        on = form.get(f"{kind}_on") if kind in ("record", "plays") else None
        if on == "this":
            rule["song"] = song
        elif on == "song" and form.get(f"{kind}_song", "").isdigit():
            rule["song"] = int(form[f"{kind}_song"])
        rules.append(rule)
    held = {f"{at}_at": goals.moment(form.get(f"time_{at}")) if form.get("time") == "set" else None for at in ("from", "until")}
    return {"rules": rules or [{"type": "nobody"}], "mode": "all" if form.get("mode") == "all" else "any", "keep_played": form.get("keep_played") == "1", **held}


def targets_of(form):
    """The songs, charts and items ticked, as a form names them ("song:3", or several in one box): [(kind, number)]."""
    named = [one.partition(":") for box in form.getlist("target") for one in box.split()]
    return [(kind, int(n)) for kind, _, n in named if kind in locks.KINDS and n.isdigit()]


def song_of(k, kind, target):
    """The song of something that is locked; 0 for an item."""
    return target if kind == "song" else k.charts.get(target, (0,))[0] if kind == "chart" else 0


def lock_sent(lock):
    """A lock from its form as locks.py takes it."""
    return {"mode": lock["mode"], "rules": lock["rules"], "keep_played": lock["keep_played"], "from": lock["from_at"], "until": lock["until_at"]}


def lock_look(form, k):
    """What a lock's form makes: the first of the things as the game shows it and says it, and for how many it is open now. What cannot
    be kept is refused as the save refuses it."""
    targets = [one for one in targets_of(form) if k.known.target(*one)]
    # Before anything is ticked: the server's first song.
    shown = targets or [("song", next(iter(k.titles), 0))]
    things = [thing(k, *one) for one in shown]
    lock = lock_form(form, k, song_of(k, *shown[0]))
    if targets:
        seen = locks.preview(lock_sent(lock), [{"kind": kind, "id": target} for kind, target in targets], k.wait)
        says, open_for, lock = own(seen["says"]), seen["open"], {**lock, "rules": seen["lock"]["rules"], "lost": seen["closed_for_good"]}
    else:
        says, open_for = own(conditions.lock_sentence(lock, k.names, k.time, "say")), 0
    short, small = plain(shortest(k, lock))
    return {"pic": things[0]["pic"] if things[0] else "", "word": short, "small": small, "many": len(targets), "says": says, "open": open_for, "of": len(k.players),
            "what": things_said(shown[0][0], [x["name"] for x in things if x]), "lost": lost_said(k, lock) if lock.get("lost") else "",
            # As wide as it will be, where the number is to come.
            "said": tp("goals.open_now", n=len(k.players) if open_for is None else open_for, all=len(k.players))}


def lock_view(k):
    """What the condition's sheet needs beside the look: the quests and achievements to name, a day to begin with, and what a lock names that
    is not there to choose any more (gone), so that its form still has it."""
    asked = [rule for lock in k.locks.values() for rule in lock["rules"]]
    songs = sorted({rule["song"] for rule in asked if rule.get("song")} - k.known.playable["songs"].keys())
    return {"quests": [{"id": n, "name": own(name)} for n, name in k.names["quests"].items()],
            "gone": {"quests": sorted({rule["value"] for rule in asked if rule["type"] == "quest"} - k.known.quests.keys()),
                     "songs": [{"id": n, "title": k.titles.get(n) or tp("goals.gone_song", n=n), "pic": k.pic(n) if n in k.listed else ""} for n in songs]},
            "achievements": [{"id": n, "name": name} for n, name in (k.names["achievements"].get(core.lang()) or k.names["achievements"]["en"]).items()],
            "date": time.strftime("%Y-%m-%dT18:00", time.localtime(k.time + 7 * 86400)),
            "songs": songs_to_pick(k)}


def songs_to_pick(k):
    """The songs to pick one from, by title: for a record or plays on one of them, a goal, a gift."""
    return sorted(({"id": n, "title": title, "artist": (k.listed[n].get("artist_name") or "").strip(), "pic": k.pic(n), "open": k.is_open("song", n)} for n, title in k.titles.items()
                   if n in k.known.playable["songs"]), key=lambda one: one["title"].lower())


# ------------------------------------------------------------------------------------------------------- the Songs page's part

def for_songs(listed):
    """Puts into each song of the Songs page's list its jacket, its genre, the words its row goes by (words), what opens it (lock, None
    for an open one) and how many of its charts are locked (closed). Returns what the condition's sheet needs, or None while the
    database is away: the songs are listed all the same."""
    served = {s["song_id"]: s for s in served_song_list()}
    genres = sorted({(s.get("genre") or "").strip() for s in served.values()} - {""})
    for s in listed:
        one = served.get(s["song_id"])
        genre = (one.get("genre") or "").strip() if one else ""
        s.update(genre=genre, pic=picture(one) if one else "", lock=None, closed=0, paid=0)
        s["words"] = " ".join(x for x in ("hidden" if s["hidden"] else "", "added" if s["added"] else "", f"g-{genres.index(genre) + 1}" if genre else "") if x)
    try:
        priced = [one["song"] for one in locks.prices() if one["price"]] if listed else []
        with db() as con:
            k = Now(con)
            for s in listed:
                s["paid"] = priced.count(s["song_id"])
                target = ("song", s["song_id"])
                lock = k.locks.get(target)
                s["closed"] = sum(1 for kind, chart in k.locks if kind == "chart" and k.charts.get(chart, (0,))[0] == s["song_id"])
                if lock:
                    s["words"] += " locked"
                    s["lock"] = {"line": line_of(k, lock), "said": said_of(k, lock, [target], k.open[target]), "widest": widest(k), "values": lock_values(lock, s["song_id"]), "lost": lost_said(k, lock) if target in k.lost else ""}
            return {"k": lock_view(k), "versions": k.versions(False), "look": lock_look(Form({"rule": "nobody"}), k)} if k.titles else None
    except core.DB_ERRORS:
        return None


def charts_view(k, songs):
    """The charts of one song, or of several, by LINE and difficulty: {title, many, lines: [{name, cells}], signatures, stars}."""
    names, prices = conditions.book()["signatures"], {p["chart"]: p for p in locks.prices()}
    charts = {chart: of for chart, of in k.charts.items() if of[0] in songs}
    signatures, rows = sorted({of[2] for of in charts.values()}), []
    many = len(songs) > 1
    for line in sorted({of[1] for of in charts.values()}):
        cells = []
        for signature in signatures:
            here = sorted((of[3], chart) for chart, of in charts.items() if of[1:3] == (line, signature))
            closed = [chart for _, chart in here if ("chart", chart) in k.locks]
            stars = [n for n, _ in here]
            if many:
                said = tp("songs.n_charts", n=len(here)) if not closed else tp("songs.n_closed", n=len(closed), all=len(here))
            else:
                price = prices.get(here[0][1]) if here else None
                said = plain(shortest(k, k.locks[("chart", closed[0])]))[0] if closed else f"{price['price']:,} {price['currency'].upper()}" if price and price["price"] else ""
            # One chart that is locked has its condition with it, for the sheet to open with.
            lock = k.locks[("chart", closed[0])] if len(here) == 1 and closed else None
            cells.append({"signature": signature, "kept": lock_values(lock, songs[0]) if lock else None, "name": names[str(signature)], "n": len(here), "closed": len(closed), "said": said,
                          "stars": "" if not stars else f"{stars[0]}" if stars[0] == stars[-1] else f"{stars[0]}~{stars[-1]}",
                          # Each chart's price as it is now, and whether it is one set here.
                          "prices": " ".join(f"{chart}:{p['price']}:{p['currency']}:{int(p['own'])}" if p else f"{chart}:0:max:0" for chart, p in ((chart, prices.get(chart)) for _, chart in here)),
                          "targets": " ".join(f"chart:{chart}" for _, chart in here), "charts": " ".join(f"{chart}:{n}" for n, chart in here)})
        rows.append({"name": f"{line - 1} LINE", "cells": cells})
    title = k.titles[songs[0]] if len(songs) == 1 else tp("songs.charts_of_n", n=len(songs))
    return {"title": title, "many": many, "lines": rows, "signatures": [{"n": n, "name": names[str(n)]} for n in signatures],
            "stars": [("0", tp("goals.every")), *((str(n), tp("songs.stars_from", n=n)) for n in (4, 6, 8, 10))]}


# ------------------------------------------------------------------------------------------------------- the page

def old_apps(k):
    """The players whose app shows none of it, by name: of those who signed in within the last 30 days, the ones whose last sign-in
    was with an app of before."""
    latest = {}
    for guid, shows in k.con.execute("SELECT CAST(m.guid AS INTEGER), d.app FROM PlayerDevice d JOIN Member m ON m.puid = d.puid WHERE m.guid IS NOT NULL AND d.at > ? ORDER BY d.at",
                                     (k.time - 30 * 86400,)).fetchall():
        latest[guid] = shows
    return [k.called[guid] for guid, shows in latest.items() if not shows and guid in k.called]


def mail_needs(k):
    """What the sheet a mail is written in picks from: the songs (those locked first for a gift), the items by kind, the players, a day."""
    songs = songs_to_pick(k)
    return {"songs": songs, "locked_songs": [s for s in songs if ("song", s["id"]) in k.locks], "gear": gear_view(k), "players": k.players,
            "soon": time.strftime("%Y-%m-%d", time.localtime(k.time + 86400)), "to": None}


def gear_view(k):
    """The items a player equips, by kind, each with what opens it where it is locked."""
    out = []
    for kind, items in game.catalog()["gear"].items():
        if kind in game.GEAR_SLOTS and items:
            rows = [(int(i), k.locks.get(("item", int(i)))) for i, _ in items]
            out.append({"name": t(game.KIND_WORDS[kind]), "items": [{"id": i, "name": own(k.known.items[i]), "open": k.is_open("item", i), "lock": line_of(k, lock) if lock else "",
                                                                     "kept": lock_values(lock) if lock else None} for i, lock in rows]})
    return out


def view(k):
    """Everything the Game page and its sheets show."""
    written = sorted((m for m in k.mails if not m["set"]), key=lambda m: -m["show_at"])
    sent = [m for m in written if not m["withdrawn_at"]]
    places, welcome = [place_view(k, p) for p in PLACES], welcome_view(k)
    old = old_apps(k) if any(p["on"] for p in places) or sent or k.locks or welcome["on"] else []
    three = {"what": "clear", "count": 3}
    draft = {"goals": [{**three, "says": own(quest_rules.goal_line(three, k.names))}], "name": quest_rules.quest_words({"goals": [three], "words": {}}, k.names)["name"],
             "one": own(quest_rules.goal_line({"what": "clear"}, k.names))}
    needs = mail_needs(k)
    return {**needs, "places": places, "mails": [mail_view(k, m) for m in written[:MAILS_SHOWN]], "mails_out": sum(m["show_at"] <= k.time for m in sent), "mails_wait": sum(m["show_at"] > k.time for m in sent), "welcome": welcome, "locks": lock_groups(k), "gone": gone_locks(k),
            "locks_said": locks_said(k), "old": old, "pics": [s["pic"] for s in needs["songs"]], "days": week_days(), "draft": draft,
            "later": time.strftime("%Y-%m-%d", time.localtime(k.time + 8 * 86400)), "versions": k.versions()}


# ------------------------------------------------------------------------------------------------------- a player's page

def two_columns(v, p):
    """The cards of a player's page in two columns that end together: [[key], [key]]. What each takes is known by what is in it (as the
    page draws it at a laptop's width); what is closed for the player is first, and each column keeps the cards' order."""
    tall = {"locks": 90 + 60 * min(5, len(v["closed"])) + (48 if v["closed"] else 0),
            "quests": 132 + sum(92 + 28 * len(q["goals"]) + (28 if q["done"] else 0) for q in v["now"]) + (44 if v["finished"] else 0) if v["now"] or v["finished"] else 0,
            "mails": 90 + (74 + 84 * min(4, len(v["mails"])) if v["mails"] else 0),
            "currency": 464 + (48 if p["state"]["unlimited"] else 0), "level": 362, "name": 267, "items": 112 + 47 * sum(bool(kind["items"]) for kind in p["gear"]), "ban": 260 if p["ban"] else 359}
    keys = [key for key, height in tall.items() if height]
    gap, whole = 14, sum(tall[key] + 14 for key in keys)
    best = min((n for n in range(1, 1 << len(keys), 2)), key=lambda n: abs(2 * sum(tall[key] + gap for i, key in enumerate(keys) if n >> i & 1) - whole))
    return [[key for i, key in enumerate(keys) if (best >> i & 1) == side] for side in (1, 0)]


# Why something is open for a player, or closed for them alone.
HOW = {"paid": "goals.how_paid", "bought": "goals.how_paid", "quest": "goals.how_quest", "mail": "goals.how_mail", "given": "goals.how_given", "hand": "goals.how_hand"}


def for_player(pid, name):
    """A player's part: what is locked and how it stands for them, with how far they are; the songs open to everybody, to lock one for
    them; their quests and their mails; and what a mail to them needs."""
    their, quests_of, mails_of = locks.player_locks(pid)["items"], quests.player_quests(pid), mails.player_mails(pid)["items"]
    with db() as con:
        k = Now(con)
        rows = []
        for one in their:
            what = thing(k, one["kind"], one["id"])
            if what:
                left = one["left"][0] if one["left"] else None
                rows.append({**what, "closed": one["state"] == "closed", "locked": one["locked"], "hand": one["hand"],
                             "lost": one["state"] == "closed" and not one["hand"] and (one["kind"], one["id"]) in k.lost,
                             "says": (tp("goals.how_closed") if one["hand"] else own(left["says"])) if left else tp(HOW.get(one["how"], "goals.open")),
                             # A bar where something is counted (a level, plays) and not there yet: a day or a quest is there or not,
                             # and who has what a price asks has no way to go.
                             "have": left["have"] if left and left["need"] > 1 and left["have"] < left["need"] else None, "need": left["need"] if left else 0,
                             "more": len(one["left"]) - 1 if left else 0})
        there = {(one["kind"], one["id"]) for one in their}
        free = [{"target": f"song:{s['id']}", "name": s["title"], "pic": s["pic"], "chart": "", "sig": "", "free": True, "says": s["artist"]} for s in songs_to_pick(k) if ("song", s["id"]) not in there]
        now = []
        for one in quests_of["now"]:
            q = k.known.quests[one["quest"]]
            now.append({**quest_shown(k, q, one["place"]), "gift": gift_words(k, q["gifts"][0], True) if q["gifts"] else "", "goals": [{"line": own(c["says"]), "have": c["have"], "need": c["need"]} for c in one["counts"]],
                        "done": day_words(one["done"]) if one["done"] else ""})
        finished = [{"name": own(one["name"]) if one["name"] else tp("goals.quest_gone"), "at": day_words(one["at"])} for one in quests_of["finished"]]
        got = [{"line": own(m["line"]), "gift": gift_words(k, m["gift"]) if m["gift"] else "", "opened": day_words(m["opened"]) if m["opened"] else ""} for m in mails_of]
        closed = [row for row in rows if row["closed"]]
        return {**mail_needs(k), "to": {"id": pid, "name": name}, "closed": closed, "opened": [row for row in rows if not row["closed"]], "free": free,
                "now": now, "finished": finished, "mails": got}


@app.route(BASE + "/players/<int:pid>/locks", methods=["POST"])
def player_locks_action(pid):
    """Something opened or closed for one player by hand, or left to its condition again: the action is the button's, what it is about
    in its address."""
    action, targets = request.form.get("action", ""), [{"kind": kind, "id": target} for kind, target in targets_of(request.form) + targets_of(request.args)]
    try:
        after = locks.settle(pid, targets, action, request.args.get("seen") or request.form.get("seen", ""))
        with db() as con:
            known = goals.Known(con)
        what = things_said(targets[0]["kind"], [own(known.target(one["kind"], one["id"]) or {"en": str(one["id"])}) for one in targets])
        flash(t({"open": "goals.settled_open", "closed": "goals.settled_closed", "rule": "goals.settled_rule"}[action], who=after["who"], what=what), "ok")
    except Refused as e:
        flash(e.words, e.tone)
        if e.code == "player_not_found":
            return redirect(url_for("players_page"))
    return redirect(url_for("player_page", pid=pid))


# ------------------------------------------------------------------------------------------------------- forms without a page

class Form(dict):
    """A form's values for a look worked out without one being sent: each name's one value, or a list of its several."""

    def get(self, name, start=None):
        value = super().get(name)
        return (value[0] if value else start) if isinstance(value, list) else start if value is None else value

    def __getitem__(self, name):
        return self.get(name)

    def getlist(self, name):
        value = super().get(name, [])
        return value if isinstance(value, list) else [value]


@app.route(BASE + "/game")
def game_page():
    with db() as con:
        k = Now(con)
        shown = {"v": view(k), "k": lock_view(k), "look": quest_look(Form(DRAFT), k), "lock": lock_look(Form({"rule": "nobody"}), k)}
    return render_template("game.html", **shown, wrong=taken_wrong(), undo=taken_undo())


@app.route(BASE + "/game/quests/look", methods=["POST"])
def game_quest_look():
    """What a quest's form makes, as the game shows it."""
    try:
        with db() as con:
            look = quest_look(request.form, Now(con))
    except Refused as e:
        return render_template("look_wrong.html", wrong=wrong_of(e, QUEST_FIELDS, request.form))
    return render_template("quest_look.html", look=look)


@app.route(BASE + "/game/locks/open")
def game_locks_open():
    """For how many players each lock is open, for a page that stood before they were worked out (goals.js: data-coming). of: songs, for the
    Songs page's rows."""
    with db() as con:
        return lock_numbers(Now(con, wait=True), request.args.get("of") == "songs")


@app.route(BASE + "/game/locks/look", methods=["POST"])
def game_lock_look():
    """What a lock's form makes, as the game shows and says it. With wait, its number of players is in it however long that takes: asked for
    once the rest is there."""
    try:
        with db() as con:
            lock = lock_look(request.form, Now(con, wait="wait" in request.args))
    except Refused as e:
        return render_template("look_wrong.html", wrong=wrong_of(e, LOCK_FIELDS, request.form))
    return render_template("lock_look.html", lock=lock)


@app.route(BASE + "/game/mails/<int:number>/people")
def game_mail_people(number):
    """Who opened a mail and when, and who has not."""
    with db() as con:
        k = Now(con)
        mail = next((m for m in k.mails if m["id"] == number), None)
        people = who_when([p for p in k.players if quest_rules.for_player(mail, p["id"])], k.opened.get(number, {})) if mail else []
    return render_template("people.html", people=people, waits=tp("goals.mail_not"))


@app.route(BASE + "/game/mails/<int:number>/picture")
def game_mail_picture(number):
    """A mail's picture, as the players' site shows it. The pages ask for it with its digest behind its address, which the browser keeps it by:
    its number can be another mail's once a backup was restored."""
    try:
        kind, data = mails.picture(number)
    except Refused as e:
        return "", e.status
    return Response(data, mimetype=kind, headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@app.route(BASE + "/game/quests/<int:number>/people")
def game_quest_people(number):
    """Who has done a quest in the round that is on (or for good) and when, and who is under way with it: how far, the nearest first."""
    with db() as con:
        k = Now(con)
        quest, people = k.known.quests.get(number), []
        if quest:
            round_ = k.lines[quest["place"]]["round"]
            rows = con.execute("SELECT guid, counts, done_at FROM PlayerQuest WHERE quest_id = ? AND round = ?",
                               (number, round_["id"] if round_ and quest["who"] == "all" else 0)).fetchall()
            at = {guid: done_at for guid, _, done_at in rows}
            far = {guid: far_with(quest, goals.load(counts, {})) for guid, counts, done_at in rows if not done_at}
            people = [{**one, "far": far.get(one["id"])} for one in who_when([p for p in k.players if p["id"] in at], at)]
            # Those who are done stay in their order, before the others.
            people.sort(key=lambda one: -one["far"]["have"] if one["far"] else -2)
    return render_template("people.html", people=people)


def far_with(quest, kept):
    """How far a player is with a quest: the share of it (have, below 1 while any goal is left) and its words, the count of its one goal, or
    the share where it has several."""
    need = [max(1, goal.get("count", 1)) for goal in quest["goals"]]
    have = [min(most, quest_rules.goal_count(n)) for most, n in zip(need, quest_rules.counts_of(quest["goals"], kept))]
    share = min(0.99, sum(a / b for a, b in zip(have, need)) / len(need))
    return {"have": share, "words": f"{have[0]} / {need[0]}" if len(need) == 1 else f"{int(100 * share)}%"}


# ------------------------------------------------------------------------------------------------------- what a press changes

# The field of its form that each refusal is about (its code): where it is not here, the words stand over the sheet's buttons. One that
# asks for a language's own text has the one being written ({tongue}).
QUEST_FIELDS = {"bad_name": "name_{tongue}", "bad_text": "text_{tongue}", "bad_players": "find", "player_not_found": "find", "bad_time": "from", "bad_until": "until", "bad_level": "level"}
MAIL_FIELDS = {"bad_line": "line_{tongue}", "bad_text": "text_{tongue}", "bad_players": "find", "player_not_found": "find", "bad_time": "at", "bad_from": "at", "bad_days": "days",
               "bad_picture": "picture",                "bad_gift_max": "gift_max", "bad_gift_q": "gift_q", "bad_gift_exp": "gift_exp",
               "bad_gift_gone": "gift_{gift}"}
LOCK_FIELDS = {"bad_level": "level", "bad_max": "max", "bad_q": "q", "bad_plays": "plays", "bad_quest": "quest", "bad_quest_gone": "quest", "bad_achievement": "achievement",
               "bad_achievement_gone": "achievement", "bad_no_chart": "record_count", "bad_count": "record_count", "bad_date": "date", "bad_time": "date",
               "bad_until": "time_until", "bad_song": "record_song", "bad_song_gone": "record_song", "bad_alone": "mode", "bad_two_prices": "mode", "bad_accuracy": "record_accuracy", "bad_score": "record_score"}
PRICE_FIELDS = {"bad_amount": "price"}


def own_asked(form):
    """The field of a lock's form that asks for what nobody could do: the song picked, which songs, or how many; the quest or the level where no
    play is asked for."""
    kinds = [kind for kind in ("record", "plays") if kind in form.getlist("rule")]
    wanted = targets_of(form)
    for kind in kinds:
        on, song = form.get(f"{kind}_on"), form.get(f"{kind}_song", "")
        if on == "this":
            return f"{kind}_on"
        if on == "song" and (("song", int(song) if song.isdigit() else 0) in wanted or any(of == "chart" for of, _ in wanted)):
            return f"{kind}_song"
    # Another song that is picked, which this lock would close for good or that asks for this one.
    for kind in kinds:
        if form.get(f"{kind}_on") == "song":
            return f"{kind}_song"
    rules = form.getlist("rule")
    return {"record": "record_count", "plays": "plays"}[kinds[0]] if kinds else next((kind for kind in ("quest", "level") if kind in rules), "")


def wrong_of(e, fields, form):
    """A refusal for the form it is about: the field's name ("" for none of them) and the words."""
    field = e.extra.get("field") or fields.get(e.code, "").format(tongue=form.get("tongue") or core.lang(), gift=form.get("gift") or "max")
    # A lock has two times: the day a song opens, and how long the lock holds.
    if e.code == "bad_time" and field == "date" and "date" not in form.getlist("rule"):
        field = "time_until"
    # A lock that only a play of what it closes would open, or that leaves something without a way: at what it asks for.
    if e.code == "bad_own_condition":
        field = own_asked(form)
    words = core.plain(e.words)
    # The form has what was written in it: the same press again keeps it all the same.
    return {"field": field, "words": f"{words} {tp('goals.again_keeps')}" if e.code == "changed_meanwhile" and (form.get("quest") or form.get("mail") or form.get("target")) else words}


def taken_wrong():
    """What the last form sent from a sheet was refused for, for its field; None for nothing."""
    return signin_forms.taken("game_wrong")


def seen_of(form, what):
    """The version the page had of what a form changes (Now.versions(): its names), "" for what was not there; None for a form that does not
    say, which changes it whatever it is now."""
    said = dict(one.partition(" ")[::2] for one in form.getlist("seen"))
    return said.get(what, "") if said else None


def as_targets(form, targets):
    """Songs, charts and items as locks.py takes them: each with the version of its lock that the page had."""
    return [{"kind": kind, "id": target, "if_version": seen_of(form, f"{kind}:{target}")} for kind, target in targets]


def done(work, form_id="", fields=None):
    """A change made, and back to the page it was asked from, which says what work() did (its words; None for what the page says in another
    way): the Game page, the Songs page or a player's. form_id, fields: the sheet's form that asked, and the field each refusal is about;
    what any other button is refused is the page's own message."""
    try:
        words = work(request.form)
        if words:
            flash(words, "ok")
    except Refused as e:
        if form_id and signin_forms.in_place():
            signin_forms.keep("game_wrong", {"form": form_id, **wrong_of(e, fields, request.form)})
        elif e.words is not None:
            flash(e.words, e.tone)
    page = request.form.get("page", "")
    if page.startswith("player:") and page[7:].isdigit():
        return redirect(url_for("player_page", pid=int(page[7:])))
    return redirect(url_for("songs_page" if page == "songs" else "game_page"))


@app.route(BASE + "/game/places/<place>", methods=["POST"])
def game_place(place):
    def work(form):
        seen = seen_of(form, f"place:{place}")
        if form.get("on"):
            with db() as con:
                mine = [q["id"] for q in quests.read(con) if q["place"] == place and q["on"]] if form.get("free") else []
            alone = freed(mine)
            quests.switch_place(place, form["on"] == "on", seen)
            return t("goals.did_place_on" if form["on"] == "on" else "goals.did_place_off", place=heading(place)) + free(alone)
        quests.set_place(place, each=form.get("each") or None, day=form.get("day") or None, hour=form.get("hour", "")[:2] or None, if_version=seen)
        return t("goals.did_rule")
    return done(work, f"rule-{place}", {})


@app.route(BASE + "/game/places/<place>/order", methods=["POST"])
def game_order(place):
    """A quest moved along its place's line: move is its number and by how many, as 12:-1 for one earlier."""
    def work(form):
        number, _, by = form.get("move", "").partition(":")
        quests.place_or_refuse(place)
        with db() as con:
            k = Now(con)
            ids, every, first = [q["id"] for q in shown_line(k, place)], [q["id"] for q in k.lines[place]["all"]], 1 if k.lines[place]["round"] else 0
        at = ids.index(int(number)) if number.isdigit() and int(number) in ids else None
        if at is None or not by.lstrip("-").isdigit():
            raise Refused(404, "quest_not_found", t("goals.no_quest"))
        # The quest of the round that is on stays before the others.
        to = min(len(ids) - 1, max(first, at + int(by)))
        if at < first or to == at:
            return None
        ids.insert(to, ids.pop(at))
        # The line goes round: it is kept from the same quest on as before. What takes no turn keeps its place among them.
        start = ids.index(next(n for n in every if n in ids))
        line = iter(ids[start:] + ids[:start])
        quests.order(place, [next(line) if n in ids else n for n in every])
        return t("goals.did_order")
    return done(work)


@app.route(BASE + "/game/sets/<key>", methods=["POST"])
def game_set(key):
    def work(form):
        on, alone = form.get("on") == "on", []
        if form.get("free") and key in conditions.book()["sets"]:
            with db() as con:
                place = conditions.book()["sets"][key]["place"]
                # The line that goes out: this one, or the one whose place it takes.
                alone = freed([q["id"] for q in quests.read(con) if q["place"] == place and q["on"] and (q["set"] not in ("", key) if on else q["set"] == key)])
        quests.switch_set(key, on)
        return t("goals.did_set_in" if on else "goals.did_set_out", name=own(conditions.book()["sets"][key]["name"])) + free(alone)
    return done(work)


def save_quest(form):
    """A quest made or changed from its form, and where in its place's line it stands."""
    number = int(form["quest"]) if form.get("quest", "").isdigit() else None
    seen = {} if number is None else {"if_version": seen_of(form, f"quest:{number}")}
    if form.get("action") in ("off", "delete"):
        alone = freed([number]) if form.get("free") else []
        if form["action"] == "off":
            quests.save(number, {"on": False, **seen})
        else:
            quests.delete(number, **seen)
        return t("goals.did_quest_out" if form["action"] == "off" else "goals.did_quest_gone") + free(alone)
    place, turn = form.get("place", "weekly"), form.get("turn")
    with db() as con:
        k = Now(con)
        q = quest_form(form, k)
        wrong = quest_wrong(form, k, q)
    if wrong:
        raise Refused(400, "bad_part", escape(wrong["words"]), field=wrong["field"])
    stand = k.lines[place] if place in k.lines else None
    sent = {"on": True, "place": place, "words": q["words"], "goals": q["goals"], "gifts": q["gifts"], "who": q["who"], "players": q["players"], **seen}
    # Left where it is, it keeps the days it has.
    if turn != "stay":
        sent.update({"from": q["from_at"], "until": q["until_at"]})
    kept = quests.save(number, {**sent, "level": q["level"]} if place == "level" else sent)
    if turn == "next":
        # After the one that is on: where each goes on by itself, after the one the fewest have left behind.
        line = [one["id"] for one in stand["all"] if one["id"] != kept["id"]]
        now = stand["turn"] if stand["turn"] in line else next((one["id"] for one in stand["line"] if one["id"] in line), None)
        at = line.index(now) + 1 if now is not None else 0
        quests.order(place, line[:at] + [kept["id"]] + line[at:])
    return t("goals.did_quest_new" if number is None else "goals.did_quest", name=own(kept["name"]))


@app.route(BASE + "/game/quests", methods=["POST"])
def game_quests():
    return done(save_quest, "quest-form", QUEST_FIELDS)


def send_mail(form):
    """A mail written from its form; one that is planned changed, or not sent; one taken back, or out of the list."""
    number = int(form["mail"]) if form.get("mail", "").isdigit() else 0
    seen = seen_of(form, f"mail:{number}")
    if form.get("action") in ("back", "stop"):
        mails.withdraw(number, seen)
        return t("goals.did_mail_back" if form["action"] == "back" else "goals.did_mail_stop")
    if form.get("action") == "remove":
        mails.remove(number, seen)
        return t("goals.did_mail_gone")
    kind, much = form.get("gift", ""), "".join(c for c in form.get("gift_" + form.get("gift", ""), "") if c.isdigit())
    chosen = request.files.get("picture")
    written = {"line": {code: form.get(f"line_{code}", "") for code in ("ko", "en")}, "text": {code: form.get(f"text_{code}", "") for code in ("ko", "en")},
                "gift": {"type": kind, "value": much} if kind else None, "who": form.get("who") or "all", "players": form.getlist("player"),
                # One for new players waits for whoever comes: it stays until it is taken back.
                "days": None if form.get("who") == "new" else "".join(c for c in form.get("days", "") if c.isdigit()),
                "from": form.get("at") if form.get("when") == "at" else None, "notice": form.get("toast") == "1"}
    # The picture of one that is changed stays, unless it was taken out or another is chosen.
    if not (number and form.get("picture_kept")) or (chosen and chosen.filename):
        written["picture"] = chosen.read() if chosen and chosen.filename else None
    sent = mails.change(number, {**written, "if_version": seen}) if number else mails.send(written)
    # One's own words in the place of the ready-made welcome: new players get one of them.
    if form.get("welcome"):
        mails.switch_set("welcome", False)
    if form.get("who") == "new":
        return t("goals.did_mail_new")
    if form.get("when") == "at":
        return t("goals.did_mail_later", when=day_words(goals.moment(form.get("at"))))
    return t("goals.did_mail", n=sent["to"])


@app.route(BASE + "/game/mails", methods=["POST"])
def game_mails():
    return done(send_mail, "mail-form", MAIL_FIELDS)


@app.route(BASE + "/game/welcome", methods=["POST"])
def game_welcome():
    def work(form):
        mails.switch_set("welcome", form.get("on") == "on")
        return t("goals.did_welcome_on" if form.get("on") == "on" else "goals.did_welcome_off")
    return done(work)


def said_things(k, targets):
    """Songs, charts and items as a sentence names them: the one by its name, several by how many."""
    one = thing(k, *targets[0]) if len(targets) == 1 else None
    return " ".join(x for x in (one["name"], one["chart"]) if x) if one else n_things(targets)


def unlock(targets, form):
    """The locks off these things, or off everything (None), as the form's page had them. What they had is kept for the page's next look,
    whose key puts it back."""
    with db() as con:
        k = Now(con)
    there = [target for target in k.locks if targets is None or target in targets]
    if not there:
        return t("goals.did_nothing_locked")
    locks.remove(*((None, seen_of(form, "locks")) if targets is None else (as_targets(form, targets),)))
    had, known = {}, [target for target in there if k.known.target(*target)]
    for target in known:
        had.setdefault(json.dumps(lock_sent({part: k.locks[target][part] for part in ("rules", "mode", "keep_played", "from_at", "until_at")})), []).append(target)
    if known:
        words = t("goals.did_unlock_one" if len(known) == 1 else "goals.did_unlock", what=said_things(k, known))
        signin_forms.keep("game_undo", {"words": core.plain(words), "locks": json.dumps([[targets, json.loads(lock)] for lock, targets in had.items()], separators=(",", ":"))})
        return None
    return t("goals.did_gone")


def lock_again(form):
    """What was unlocked, locked as it was: the locks come back as undone() gave them to the page, and are kept as any sent one is."""
    had, now, again = goals.load(form.get("locks"), []), time.time(), []
    for targets, lock in had if isinstance(had, list) else []:
        # One whose time is over meanwhile would lock nothing.
        if lock.get("until") and lock["until"] <= now:
            continue
        # (What somebody else locked meanwhile stays as they have it.)
        locks.save([{"kind": kind, "id": target, "if_version": ""} for kind, target in targets], lock)
        again += [tuple(target) for target in targets]
    if not again:
        return t("goals.did_nothing_again")
    with db() as con:
        return t("goals.did_lock_again_one" if len(again) == 1 else "goals.did_lock_again", what=said_things(Now(con), again))


def taken_undo():
    """What the last unlock took off, for its key that puts it back; None for nothing."""
    return signin_forms.taken("game_undo")


def save_locks(form):
    """What is ticked locked by the form's condition, or unlocked; everything unlocked; or what was unlocked locked again."""
    if form.get("action") == "open-all":
        return unlock(None, form)
    if form.get("action") == "again":
        return lock_again(form)
    targets = as_targets(form, targets_of(form))
    if form.get("action") == "open":
        return unlock(targets_of(form), form)
    with db() as con:
        k = Now(con)
    was = any(target in k.locks for target in targets_of(form))
    # A record or plays asked on the thing's own song are another rule for each song.
    here, groups = any(form.get(f"{kind}_on") == "this" for kind in ("record", "plays") if kind in form.getlist("rule")), {}
    for one in targets:
        groups.setdefault(song_of(k, one["kind"], one["id"]) if here else 0, []).append(one)
    for song, some in groups.items() or [(0, [])]:
        lock = lock_form(form, k, song)
        locks.save(some, lock_sent(lock))
    all_of = targets_of(form)
    return t("goals.did_lock_changed" if was else "goals.did_lock_one" if len(all_of) == 1 else "goals.did_lock", what=said_things(k, all_of))


@app.route(BASE + "/game/charts/look", methods=["POST"])
def game_charts_look():
    """The charts of the songs a form names, to be ticked."""
    with db() as con:
        k = Now(con)
        wanted = [n for kind, n in targets_of(request.form) if kind == "song" and n in k.titles]
        view = charts_view(k, wanted) if wanted else None
    return render_template("charts_look.html", c=view) if view else ("", 404)


@app.route(BASE + "/game/prices", methods=["POST"])
def game_prices():
    """What a play of the charts ticked costs, or the client's own price again."""
    def work(form):
        own_price = form.get("action") == "own"
        n = locks.set_price([n for kind, n in targets_of(form) if kind == "chart"], None if own_price else "".join(c for c in form.get("price", "") if c.isdigit()))
        return t("goals.did_price_own" if own_price else "goals.did_price", n=n)
    return done(work, "price-panel", PRICE_FIELDS)


@app.route(BASE + "/game/locks", methods=["POST"])
def game_locks():
    return done(save_locks, "lock-form", LOCK_FIELDS)
