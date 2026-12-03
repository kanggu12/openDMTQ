"""Quests, their rules: which one is on, what a play counts for, and what its goals are called. The same as the game server's
(server/game/src/quest_rules.php, whose head has the shapes of a quest, a goal, a gift and a place's rule), worked out from what
they are handed alone: tests/game/quests.json has the cases both are tested with. The places of the game's QUEST screen, what a
goal may ask and the ready-made lines are in server/schema/goals.json.

Beside them, what the admin pages need and the game server does not: goals and gifts as a form or the API sends them, checked
and put in their one shape. No Flask here."""

import calendar
import datetime
import time
import unicodedata

from .conditions import BadRule, book, clean_record, fill, play_meets, record_kind, record_marks, whole


def _start(day, hour):
    """When a day's hour begins in the server's time zone (Unix time): by the calendar, whatever the clocks do that day."""
    return int(time.mktime((day.year, day.month, day.day, hour, 0, 0, 0, 0, -1)))


def round_of(rule, now):
    """The round a place's line is in at now, in the server's time zone: {id: its first day as a number (20261204), number: one
    more each round, from: when it began, until: when the next one begins}. None for a line whose quests are done once, one
    after the other."""
    each = rule.get("each", "done")
    if each not in ("day", "week"):
        return None
    hour = int(rule.get("hour", 0))
    day = datetime.date(*time.localtime(now)[:3])
    # Today's round begins at its hour: before it, yesterday's goes on.
    if now < _start(day, hour):
        day -= datetime.timedelta(1)
    if each == "week":
        # Back to the line's day of the week, 1 is Monday.
        day -= datetime.timedelta((day.isoweekday() - int(rule.get("day", 1)) + 7) % 7)
    days = calendar.timegm(day.timetuple()) // 86400
    return {"id": int(day.strftime("%Y%m%d")), "number": (days + 3) // 7 if each == "week" else days,
            "from": _start(day, hour), "until": _start(day + datetime.timedelta(7 if each == "week" else 1), hour)}


def turn_of(last, quests, number):
    """Whose turn it is in a line that goes round: the id of one of quests (in their order), or None without any. last: the turn
    kept last, {number: its round's, quest: its id, pos: its place in the line}. The quest of a round stays for it whatever is
    added to the line meanwhile; one that is gone hands over to the next after its place."""
    if not quests:
        return None
    if last is None:
        return quests[0]["id"]
    on = max(0, number - last["number"])
    at = next((i for i, q in enumerate(quests) if q["id"] == last["quest"]), None)
    if at is None:
        # The first one after its place, which is already the next.
        at = next((i for i, q in enumerate(quests) if q["pos"] > last["pos"]), 0)
        on = max(0, on - 1)
    return quests[(at + on) % len(quests)]["id"]


def for_player(row, guid):
    """Whether a quest or a mail is for a player: everybody, the players numbered after its since_guid, or those it names."""
    who = row.get("who", "all")
    return who == "all" or (guid > row["since_guid"] if who == "new" else guid in row["players"])


def is_time(row, now):
    """Whether something with from_at and until_at is there at now."""
    return (row["from_at"] is None or now >= row["from_at"]) and (row["until_at"] is None or now < row["until_at"])


def quest_now(line, round_, turn, guid, level, done, now):
    """The quest a place has for a player now: (the quest, its round (0 for one done once), its place in the line from 0), or
    None. line: the place's quests that are on, in their order; round_: round_of(); turn: turn_of()'s id for the line's quests
    for everybody; done: {"<id>:<round>"}. One for new players or for this one by name comes first, until it is done."""
    line = [q for q in line if is_time(q, now)]
    for at, quest in enumerate(line):
        if quest["who"] != "all" and for_player(quest, guid) and f"{quest['id']}:0" not in done:
            return quest, 0, at
    for at, quest in enumerate(line):
        if quest["who"] != "all":
            continue
        if round_ is not None:
            if quest["id"] == turn:
                return quest, round_["id"], at
        elif f"{quest['id']}:0" not in done:
            # One after the other; the line waits for the level its next one begins at.
            return (quest, 0, at) if level >= (quest["level"] or 0) else None
    return None


def goal_count(kept):
    """How often a goal is reached: its count kept as a number, or as the songs it was reached on."""
    return len(kept) if isinstance(kept, list) else int(kept)


def chart_fits(charts, hidden=()):
    """How many songs the server has for each chart a goal can ask for: {"<line>:<difficulty>:<stars>": songs}, each part as a goal
    has it, "" for any line or difficulty and 0 for any stars, and "song:<id>" for each song. hidden: the songs the list hides,
    which nobody finds to play."""
    songs = {}
    for song, line, signature, stars in charts.values():
        if song in hidden:
            continue
        songs.setdefault(f"song:{song}", set()).add(song)
        # Every goal this chart fulfils: its own line or any, its own difficulty or any, its stars and all below.
        for l in (line, ""):
            for s in (signature, ""):
                for n in range(stars + 1):
                    songs.setdefault(f"{l}:{s}:{n}", set()).add(song)
    return {kind: len(of) for kind, of in songs.items()}


def goal_possible(goal, charts, fits, shut=None):
    """Whether the server has the songs a goal asks for: none of a kind it names, and nobody could ever reach it. shut: the songs with
    something nobody can open (shut_songs())."""
    asked, best, shut = {**goal, "what": "play"}, (0, "S", 0, 0, True, True), shut or {}

    def some(of):
        # Any of those charts that is of the kind asked.
        return any(play_meets(asked, best, chart) for chart in of)
    if goal.get("song") is not None:
        return f"song:{goal['song']}" in fits and some(shut[goal["song"]]["left"] if goal["song"] in shut else charts.values())
    part = [goal.get("line"), goal.get("signature"), goal.get("stars") or 0]
    songs = fits.get(":".join("" if one is None else str(one) for one in part), 0)
    # Without the songs whose charts of that kind are all among what nobody can open.
    songs -= sum(f"song:{song}" in fits and some(of["all"]) and not some(of["left"]) for song, of in shut.items())
    return songs >= (max(1, goal.get("count", 1)) if goal.get("different") else 1)


def shut_songs(locks, quests, charts, fits, given, now):
    """The songs with something nobody can open now, {song: {all: its charts, left: those that are not so}}: closed by a lock none of whose
    rules can ever hold, and given by nothing. A rule or a gift of a quest is a way only where the quest can be done, so one that asks for
    the very song it alone opens shuts it. locks: {(kind, target): lock}; quests: every quest, {id: quest}; given: the {(kind, target)} a
    mail that is there gives. Worked out from nothing that can be done: each quest found to be so may open the song of another."""
    tight = {}
    for one, lock in locks.items():
        rules = lock["rules"] or [{"type": "nobody"}]
        # The kinds of rule that can be no way; any other may hold some day.
        hard = [rule.get("type") in ("nobody", "given", "quest") for rule in rules]
        if one[0] != "item" and (any(hard) if lock["mode"] == "all" else all(hard)) and one not in given and is_time(lock, now):
            tight[one] = {**lock, "rules": rules}
    gives = {}
    for number, quest in quests.items() if tight else ():
        for gift in quest["gifts"]:
            gives.setdefault((gift.get("type"), gift.get("value")), set()).add(number)

    def way(rule, by):
        # With no quest that gives it, the owner does, by name or with a mail to come.
        kind = rule.get("type")
        return not by if kind == "given" else rule.get("value") in can if kind == "quest" else kind != "nobody"
    # One that is off was on for some, and its turn may come again.
    can = {number for number, quest in quests.items() if not quest["on"]}
    while True:
        closed = set()
        for one, lock in tight.items():
            by = gives.get(one, set())
            if not by & can and not (all if lock["mode"] == "all" else any)(way(rule, by) for rule in lock["rules"]):
                closed.add(one)
        if not closed:
            return {}
        songs = {target if kind == "song" else charts.get(target, (0,))[0]: {"all": [], "left": []} for kind, target in closed}
        for number, chart in charts.items():
            if chart[0] in songs:
                songs[chart[0]]["all"].append(chart)
                if ("song", chart[0]) not in closed and ("chart", number) not in closed:
                    songs[chart[0]]["left"].append(chart)
        more = {number for number, quest in quests.items() if number not in can and sound(quest, charts, fits, songs)}
        can |= more
        if not more:
            return songs


def sound(quest, charts, fits, shut=None):
    """Whether a quest can be shown and done: one to five goals, each of a kind this version knows and possible with the server's
    songs, but for those nobody can open (shut). Any other stands aside in its line, which goes on without it: the game ends at a quest
    of more goals or of none, and a line whose next quest nobody can do would end there for everyone."""
    asks, goals = book()["goal"], quest["goals"]
    return (isinstance(goals, list) and 1 <= len(goals) <= asks["most"]
            and all(isinstance(goal, dict) and goal.get("what") in asks["what"] and goal_possible(goal, charts, fits, shut) for goal in goals))


def goal_key(goal):
    """Which goal it is, whatever its target and its place in the list: what it asks of a play, as "clear, line 4, signature 2"."""
    return goal.get("what", "clear") + "".join(f", {part} {goal[part]}" for part in ("value", "song", "line", "signature", "stars") if goal.get(part) is not None)


def counts_of(goals, kept):
    """How far each goal of a quest is, in their order, from what is kept of them by what they ask (as the game server keeps it with a
    play). So a goal goes on from its count when its target changes or it moves in the list, and one that was not there before begins at 0.
    Where each song counts once its songs are kept, under a name of their own: without that from now on, the goal goes on from their
    number."""
    each, out = {goal_key(goal) for goal in goals if goal.get("different")}, []
    for goal in goals:
        key = goal_key(goal)
        songs = kept.get("songs: " + key)
        songs = songs if isinstance(songs, list) else []
        # Beside a goal of the same that still counts each song once, the songs are that one's.
        many = kept.get(key, 0 if key in each else len(songs))
        out.append(songs if goal.get("different") else many if isinstance(many, int) else 0)
    return out


def kept_of(goals, counts):
    """The counts of a quest's goals as they are kept: by what each asks, and two that ask the same of a play as one, the further."""
    out = {}
    for goal, count in zip(goals, counts):
        key = ("songs: " if goal.get("different") else "") + goal_key(goal)
        if key not in out or goal_count(count) > goal_count(out[key]):
            out[key] = count
    return out


def counted(goals, counts, play, chart):
    """A play counted into a quest: (the counts after it, whether any goal went on, whether all are reached). play: as a best's
    row, with the longest combo at its end; chart: (song, line, signature, stars)."""
    out, moved, reached = [], False, True
    for i, goal in enumerate(goals):
        need = max(1, goal.get("count", 1))
        kept = counts[i] if i < len(counts) else ([] if goal.get("different") else 0)
        counts_now = goal_count(kept) < need and play_meets(goal, play, chart)
        if counts_now and isinstance(kept, list):
            # Each song once.
            counts_now = chart[0] not in kept
            kept = [*kept, chart[0]] if counts_now else kept
        elif counts_now:
            kept += 1
        moved, reached = moved or counts_now, reached and goal_count(kept) >= need
        out.append(kept)
    return out, moved, reached and bool(out)


def goal_line(goal, names):
    """A goal's line: {ko: "HARD 3곡 클리어", en: "Clear 3 songs in HARD"}."""
    what = goal.get("what") if goal.get("what") in book()["what"] else "clear"
    many = max(1, goal.get("count", 1))
    of = ("times" if many > 1 else "here") if "song" in goal else ("different" if goal.get("different") else "many") if many > 1 else "any"
    return fill(book()["words"][record_kind(what) + of]["line"], record_marks(goal, what, many, names))


def both(words):
    """An owner's words in both languages, one language alone going to both; None where there are none."""
    ko, en = (str((words or {}).get(lang) or "").strip() for lang in ("ko", "en"))
    return {"ko": ko or en, "en": en or ko} if ko or en else None


def detail(goals, dates, text):
    """What the game's detail of a quest shows over its goals: {"dates": its round's days, "text": its text}, each where it fits with an
    empty line after it. What does not fit stays on the site."""
    sizes = book()["detail"]
    room = sizes["lines"] - goals
    dates = dates and room >= 2
    room -= 2 if dates else 0

    def lines(said):
        # A wide letter takes two places.
        wide = [sum(2 if unicodedata.east_asian_width(letter) in "WF" else 1 for letter in line) for line in said.split("\n")]
        return sum(max(1, -(-n // sizes["wide"])) for n in wide) if said else 0
    return {"dates": dates, "text": 0 < max(map(lines, text.values())) < room}


def quest_words(quest, names):
    """What a quest is called and says: {name, text}, the owner's words, else its one goal's line or how many goals it has."""
    goals, words = quest["goals"], quest["words"]
    return {"name": both(words.get("name")) or (goal_line(goals[0], names) if len(goals) == 1 else fill(book()["goals"], {"n": len(goals)})),
            "text": both(words.get("text")) or {"ko": "", "en": ""}}


# ------------------------------------------------------------------------------------- goals and gifts as they are sent

def clean_goals(goals, known):
    """A quest's goals as they are sent, in their one shape. known: {charts, songs}, as clean_record() takes it."""
    limits = book()["goal"]
    if not isinstance(goals, list) or not 1 <= len(goals) <= limits["most"]:
        raise BadRule("goals", high=limits["most"])
    out = []
    for goal in goals:
        if not isinstance(goal, dict):
            raise BadRule("goals", high=limits["most"])
        clean = clean_record(goal, known, limits["what"], limits["count"][1])
        # Each song once: only of several, and not of one song.
        if goal.get("different") and "song" not in clean and clean.get("count", 1) > 1:
            fits = {c[0] for c in known["charts"].values() if ("line" not in clean or c[1] == clean["line"])
                    and ("signature" not in clean or c[2] == clean["signature"]) and ("stars" not in clean or c[3] >= clean["stars"])}
            if len(fits) < clean["count"]:
                raise BadRule("no_chart", have=len(fits))
            clean["different"] = 1
        out.append(clean)
    return out


def clean_gifts(gifts, known, most=None):
    """What a quest or a mail gives as it is sent, in its one shape. known: {songs, charts, items (ids)}. None of it: []."""
    limits = book()["gift"]
    most = most or limits["most"]
    if not isinstance(gifts, list) or len(gifts) > most:
        raise BadRule("gifts", high=most)
    out = []
    for gift in gifts:
        kind = gift.get("type") if isinstance(gift, dict) else None
        if kind in ("song", "chart", "item"):
            n = whole(gift.get("value"), 1, 2**31 - 1, "gift_gone", type=kind)
            if n not in known[kind + "s"]:
                raise BadRule("gift_gone", type=kind, id=n)
        elif kind in ("max", "q", "exp"):
            n = whole(gift.get("value"), *limits[kind], "gift_" + kind)
        else:
            raise BadRule("gift")
        # One gift of a kind: two amounts of a currency are one, two of the same thing too.
        if any(g["type"] == kind and (kind in limits or g["value"] == n) for g in out):
            raise BadRule("gift_twice", type=kind)
        out.append({"type": kind, "value": n})
    return out
