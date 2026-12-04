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


def goal_kind(goal):
    """The kind of chart a goal or a rule asks for, (song, line, difficulty, stars and more): None for any song, line or difficulty."""
    return goal.get("song"), goal.get("line"), goal.get("signature"), goal.get("stars") or 0


def fits_of(kind, fits):
    """How many songs the server has for a kind that names none, by chart_fits()."""
    return fits.get(":".join("" if part is None else str(part) for part in kind[1:]), 0)


def kind_in(kind, charts):
    """Whether one of these charts is of a kind."""
    song, line, signature, stars = kind
    return any((song is None or c[0] == song) and (line is None or c[1] == line) and (signature is None or c[2] == signature) and c[3] >= stars for c in charts.values())


def kind_songs(kind, charts, fits, shut):
    """How many songs the server has with a chart of a kind that is not shut. shut: the songs with something closed (shut_songs())."""
    song = kind[0]
    if song is not None:
        return int(f"song:{song}" in fits and kind_in(kind, shut[song]["left"] if song in shut else charts))
    # Without the songs whose charts of that kind are all among what is closed.
    return fits_of(kind, fits) - sum(f"song:{one}" in fits and kind_in(kind, of["all"]) and not kind_in(kind, of["left"]) for one, of in shut.items())


def goal_needs(goal):
    """How many songs of its kind a goal needs: one, however often it is to be played, or as many as it counts once each."""
    return max(1, goal.get("count", 1)) if goal.get("different") and goal.get("song") is None else 1


def goal_possible(goal, charts, fits, shut=None):
    """Whether the server has the songs a goal asks for: none of a kind it names, and nobody could ever reach it. shut: the songs with
    something that is closed for good (shut_songs())."""
    kind, need, shut = goal_kind(goal), goal_needs(goal), shut or {}
    songs = fits_of(kind, fits)
    # Enough whatever is shut, or too few without it: no chart is looked at.
    if kind[0] is None and (songs < need or songs - len(shut) >= need):
        return songs >= need
    return kind_songs(kind, charts, fits, shut) >= need


def closed_for_good(locks, quests, charts, fits, given, now, level=1, done=()):
    """What is closed for good: no player who begins anew ever opens it by playing, {(kind, target): its lock}. Worked out from what is open
    to them at first, one thing after the other, until nothing more comes in. A thing comes in when a mail or a quest that can be done gives
    it, or when as many of its rules as its lock asks for can hold: a price, a day and an achievement as they are; a level once there is a
    song to play, or at once where players begin at it (level); a number of plays and a record once what is in has the songs for it; a quest
    once its goals can be reached with what is in; "given" where no quest gives it, as the owner does then, by name or with a mail to come.
    A lock that is over or has not begun closes nothing. locks: {(kind, target): lock}; quests: every quest, {id: quest}, one that is off as
    well, as its turn may come again; given: the {(kind, target)} a mail that is there gives; done: the ids of quests taken as done."""
    closed = {one: lock for one, lock in locks.items() if one not in given and is_time(lock, now)}
    if not closed:
        return {}
    shut = shut_songs(closed, charts)
    # Each song's charts: what names a song looks at no other.
    of = {}
    for number, chart in charts.items():
        of.setdefault(chart[0], {})[number] = chart
    # Of each thing (kind, target) and each quest (its id) that is not in yet, how much is missing for it. Who waits for a quest; who waits for
    # so many songs of a kind, and how many songs of each kind that is waited for are in. What is to come in next.
    missing, after, wait, have, following = {}, {}, {}, {}, []

    def asks(who, goal):
        """Whether what a goal asks for is in; where it can come in later, whoever asks waits for it."""
        kind, need = goal_kind(goal), goal_needs(goal)
        there = fits_of(kind, fits) if kind[0] is None else kind_songs(kind, of.get(kind[0], {}), fits, {})
        # So many that the closed ones are not needed: nothing is counted.
        if kind[0] is None and there - len(shut) >= need:
            return True
        now_in = have[kind] if kind in have else kind_songs(kind, charts if kind[0] is None else of.get(kind[0], {}), fits, shut)
        if now_in < need <= there:
            have[kind] = now_in
            wait.setdefault((kind, need), []).append(who)
        return now_in >= need
    # The quests that are a way to something of it: what each gives, and what waits for it.
    gives = {number: {one for one in ((gift.get("type"), gift.get("value")) for gift in quest["gifts"]) if one in closed} for number, quest in quests.items()}
    given_by_one = set().union(*gives.values())
    for one, lock in closed.items():
        held = 0
        for rule in lock["rules"]:
            kind, value = rule.get("type"), rule.get("value", 0)
            if kind == "quest":
                held += value in done
                after.setdefault(value, []).append(one)
            elif kind == "level":
                held += value <= level or asks(one, {})
            elif kind == "plays":
                held += asks(one, {"song": rule.get("song")})
            elif kind == "record":
                held += asks(one, {**rule, "different": 1})
            else:
                held += one not in given_by_one if kind == "given" else kind != "nobody"
        # All of its rules, or any one; a lock without a rule opens for nobody.
        missing[one] = max(1, len(lock["rules"])) - held if lock["mode"] == "all" or not lock["rules"] else int(not held)
        if not missing[one]:
            following.append(one)
    for number in {number for number, things in gives.items() if things} | (after.keys() & quests.keys()):
        if number not in done and not sound(quests[number], charts, fits):
            continue
        missing[number] = 0 if number in done else sum(not asks(number, goal) for goal in quests[number]["goals"])
        if not missing[number]:
            following.append(number)
    while following:
        who, less = following.pop(), []
        if not isinstance(who, tuple):
            # A quest can be done: what it gives is in, and those that ask for it have one rule less to go; of those taken as done that is counted.
            following += gives.get(who, ())
            less = after.get(who, []) if who not in done else []
        elif who in closed:
            kind, target = who
            del closed[who]
            song = target if kind == "song" else charts.get(target, (0,))[0]
            if kind != "item" and ("song", song) not in closed and f"song:{song}" in fits:
                # The charts that can be played now, and the kinds this song had none of before them.
                new = {n: charts[n] for n in (of[song] if kind == "song" else (target,)) if ("chart", n) not in closed}
                for asked in have:
                    if asked[0] in (None, song) and kind_in(asked, new) and not kind_in(asked, shut[song]["left"]):
                        have[asked] += 1
                        less += wait.get((asked, have[asked]), ())
                shut[song]["left"].update(new)
        for one in less:
            missing[one] -= 1
            if not missing[one]:
                following.append(one)
    return closed


def shut_songs(closed, charts):
    """The songs with something closed, {song: {all: its charts, left: those that are not so}}, by what is closed, (kind, target)."""
    songs = {target if kind == "song" else charts.get(target, (0,))[0]: {"all": {}, "left": {}} for kind, target in closed if kind != "item"}
    for number, chart in charts.items() if songs else ():
        if chart[0] in songs:
            songs[chart[0]]["all"][number] = chart
            if ("song", chart[0]) not in closed and ("chart", number) not in closed:
                songs[chart[0]]["left"][number] = chart
    return songs


def sound(quest, charts, fits, shut=None):
    """Whether a quest can be shown and done: one to five goals, each of a kind this version knows and possible with the server's
    songs, but for those closed for good (shut). Any other stands aside in its line, which goes on without it: the game ends at a quest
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
