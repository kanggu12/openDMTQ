"""The quests of the game's QUEST screen, as the admin pages and the API keep them (Quest): the three places, each with its line and
its rule of when the next one comes (GameSetting), the ready-made lines, a quest of the owner's own, and who has done what
(PlayerQuest). The game server goes by the same rows as a player's game asks and as a play is saved (server/game/src/quests.php)."""

import json
import time

from .. import conditions, quest_rules
from . import game, goals, locks
from .core import Refused, changed, db, lang, t

# The longest name (a row of the game's list) and text (the room of its detail) of a quest.
NAME_MOST = 40
TEXT_MOST = 300
# The most quests a place's line has.
LINE_MOST = 200

COLUMNS = "id, place, pos, set_key, is_on, words, goals, gifts, who, since_guid, players, level, from_at, until_at, changed_at"


def read(con):
    """Every quest, in its place's order, as the rules take them (quest_rules.py), with set (a ready-made line's key) and on."""
    return [{"id": r[0], "place": r[1], "pos": r[2], "set": r[3], "on": bool(r[4]), "words": goals.load(r[5], {}), "goals": goals.load(r[6], []),
             "gifts": goals.load(r[7], []), "who": r[8], "since_guid": r[9], "players": goals.load(r[10], []), "level": r[11], "from_at": r[12], "until_at": r[13],
             "changed_at": r[14]} for r in con.execute(f"SELECT {COLUMNS} FROM Quest ORDER BY place, pos, id").fetchall()]


def place_or_refuse(place):
    if place not in conditions.book()["places"]:
        raise Refused(404, "place_not_found", t("goals.no_place"))
    return conditions.book()["places"][place]


def rule_of(con, place):
    """A place's rule ({each, day, hour}) and where its line stands ({number, quest, pos}, or None), as the game server reads them."""
    about = conditions.book()["places"][place]
    kept = {r[0]: goals.load(r[1], {}) for r in con.execute("SELECT name, value FROM GameSetting WHERE name IN (?, ?)", (f"quest_rule_{place}", f"quest_turn_{place}")).fetchall()}
    rule = kept.get(f"quest_rule_{place}") or {}
    turn = kept.get(f"quest_turn_{place}") or None
    return {"each": about["each"], "day": about["day"], "hour": about["hour"], **(rule if rule.get("each") in ("day", "week", "done") else {})}, turn


def shut(con, known, rows=None, done=()):
    """The songs with something that is closed for good as it stands now (quest_rules.shut_songs()), by every lock and every quest (rows, or as
    they are kept). done: the ids of quests taken as done."""
    return quest_rules.shut_songs(goals.closed(con, known, locks.read(con), {q["id"]: q for q in (read(con) if rows is None else rows)}, done), known.charts)


def lines(con, known, rows=None):
    """Each place as it stands now: {place: {rule, round (quest_rules.round_of()), turn (the id of the round's quest), line (its quests
    that are on and can be done), all (every quest of it), shut (shut(), the same for all)}}."""
    rows, now, out = read(con) if rows is None else rows, int(time.time()), {}
    closed = shut(con, known, rows)
    for place in conditions.book()["places"]:
        rule, last = rule_of(con, place)
        every = [q for q in rows if q["place"] == place]
        line = [q for q in every if q["on"] and quest_rules.sound(q, known.charts, known.fits, closed)]
        around = quest_rules.round_of(rule, now)
        turn = quest_rules.turn_of(last, [q for q in line if q["who"] == "all" and quest_rules.is_time(q, now)], around["number"]) if around else None
        out[place] = {"rule": rule, "round": around, "turn": turn, "line": line, "all": every, "shut": closed}
    return out


def version_of(quest):
    """What tells a quest from what it was before a change (goals.version())."""
    return goals.version(*(quest[part] for part in ("place", "on", "words", "goals", "gifts", "who", "players", "level", "from_at", "until_at")))


def version_of_place(rule, rows):
    """The same of a place: when its next quest comes, and whether any of its quests (rows) is on."""
    return goals.version(rule["each"], rule["day"], rule["hour"], any(q["on"] for q in rows))


def view(con, quest, known, done=None, rule=None, closed=None, locked=None):
    """One quest as the pages and the API show it. done: how many players have finished it in the round that is on (or once, where it is
    for good). shown: whether its place's dates and its text fit the game's own detail, with its goals (rule: its place's, read where it is not handed). can: whether it can be shown and done with this server's songs, but for those closed for good (closed: shut(), likewise); a quest that cannot stands aside. opens: what
    it opens by the locks there are (locked: locks.read(), likewise)."""
    words = quest_rules.quest_words(quest, known.names)
    dates = (rule or rule_of(con, quest["place"])[0])["each"] != "done"
    return {"id": quest["id"], "place": quest["place"], "pos": quest["pos"], "set": quest["set"] or None, "on": quest["on"],
            "name": words["name"], "text": words["text"], "words": quest["words"],
            "goals": [{**goal, **({"different": True} if goal.get("different") else {}), "says": quest_rules.goal_line(goal, known.names)} for goal in quest["goals"] if isinstance(goal, dict)],
            "gifts": [known.gift(gift) for gift in quest["gifts"]], **goals.who_view(con, quest, known), "level": quest["level"],
            "from": quest["from_at"], "until": quest["until_at"], "shown": quest_rules.detail(len(quest["goals"]), dates, words["text"]),
            "can": quest_rules.sound(quest, known.charts, known.fits, shut(con, known) if closed is None else closed), "done": done,
            "opens": locks.opens(con, known, locks.read(con) if locked is None else locked, {**known.quests, quest["id"]: quest}, {quest["id"]}), "version": version_of(quest)}


def listed():
    """The three places with their lines and the ready-made ones: {places: [{place, name, each, day, hour, round: {from, until} or None,
    now: the id of the quest everybody has now or None, quests: [...], opens: what all of them open, version}], sets: [{key, place, name, quests, on, why: None or why it is
    not offered, n}], players}."""
    with db() as con:
        known, locked = goals.Known(con), locks.read(con)
        stand = lines(con, known)
        players = len(goals.Everyone(con, known).players)
        done = {(r[0], r[1]): r[2] for r in con.execute("SELECT quest_id, round, COUNT(*) FROM PlayerQuest WHERE done_at IS NOT NULL GROUP BY quest_id, round").fetchall()}
        places = []
        for place, is_now in stand.items():
            around = is_now["round"]
            here = [view(con, q, known, done.get((q["id"], around["id"] if around and q["who"] == "all" else 0), 0), is_now["rule"], is_now["shut"], locked) for q in is_now["all"]]
            places.append({"place": place, "name": conditions.book()["places"][place]["name"], **is_now["rule"],
                           "round": {"from": around["from"], "until": around["until"]} if around else None, "now": is_now["turn"], "quests": here,
                           "opens": locks.opens(con, known, locked, known.quests, {q["id"] for q in is_now["all"]}), "version": version_of_place(is_now["rule"], is_now["all"])})
        sets = sets_view(con, stand)
    return {"places": places, "sets": sets, "players": players}


def one(con, number, if_version=None):
    """The quest of this number, as read() has it, or Refused. if_version: the version whoever changes it saw, None where they do not say."""
    found = next((q for q in read(con) if q["id"] == number), None)
    goals.meanwhile(if_version, version_of(found) if found else None)
    if found is None:
        raise Refused(404, "quest_not_found", t("goals.no_quest"))
    return found


def checked(con, sent, known, was=None):
    """A quest as it is sent, in the shape its row has; what is left out stays as it was (was), or is a new one's."""
    was = was or {"place": "game", "words": {}, "goals": None, "gifts": [], "who": "all", "since_guid": 0, "players": [], "level": None, "from_at": None, "until_at": None, "on": True}
    out = {**was, "place": sent.get("place", was["place"]), "on": bool(sent.get("on", was["on"]))}
    place_or_refuse(out["place"])
    if "words" in sent:
        words = sent["words"] if isinstance(sent["words"], dict) else {}
        # The name is a row of the game's list, its text a window with room for more.
        if any("\n" in text for text in goals.both_words(words.get("name"), NAME_MOST, "name").values()):
            raise Refused(400, "bad_name", t("goals.one_line"))
        out["words"] = {part: said for part, said in (("name", goals.both_words(words.get("name"), NAME_MOST, "name")), ("text", goals.both_words(words.get("text"), TEXT_MOST, "text"))) if said}
    if "goals" in sent or was["goals"] is None:
        out["goals"] = goals.clean(quest_rules.clean_goals, sent.get("goals"), known.playable)
    if "gifts" in sent:
        out["gifts"] = goals.clean(quest_rules.clean_gifts, sent["gifts"], known.gifts())
    if "who" in sent or "players" in sent:
        who = sent.get("who", was["who"])
        # New players stay those since it was first for them.
        if who != "new" or was["who"] != "new":
            out["who"], out["since_guid"], out["players"] = goals.for_whom(con, who, sent.get("players", was["players"]))
    for part, name in (("from_at", "from"), ("until_at", "until")):
        if name in sent:
            out[part] = goals.moment(sent[name])
    if None not in (out["from_at"], out["until_at"]) and out["until_at"] <= out["from_at"]:
        raise Refused(400, "bad_until", t("goals.bad_time_order"))
    # One that is over keeps its end while something else of it is changed.
    if out["until_at"] != was["until_at"]:
        goals.not_over(out["until_at"])
    if out["place"] != "level" and sent.get("level") is not None:
        raise Refused(400, "bad_level", t("goals.no_level_here"))
    if out["place"] == "level":
        level = game.whole(sent.get("level", was["level"] or 1))
        if level is None or not 1 <= level <= game.LEVEL_TOP:
            raise Refused(400, "bad_level", t("game.bad_level"))
        out["level"] = level
    else:
        out["level"] = None
    if was["goals"] is None or "goals" in sent or "gifts" in sent:
        own_way(con, out, known)
    return out


def own_way(con, quest, known):
    """Refuses a quest with a goal nobody could do because the quest itself is the only way to its song: done, it would open what it asks
    to be played."""
    others = [q for q in read(con) if q["id"] != quest.get("id")]
    mine = {**quest, "id": quest.get("id", 0)}
    closed = shut(con, known, [*others, mine])
    # The same as if it had been done by someone: what is open then, only this quest opens.
    done = shut(con, known, [*others, mine], {mine["id"]}) if closed else {}
    for goal in quest["goals"]:
        if not quest_rules.goal_possible(goal, known.charts, known.fits, closed) and quest_rules.goal_possible(goal, known.charts, known.fits, done):
            raise Refused(400, "bad_own_way", t("goals.bad_own_way", goal=quest_rules.goal_line(goal, known.names)[lang()]))


def insert(tx, quest, pos, set_key, now):
    """A quest's row, in the caller's transaction: its number."""
    number = goals.next_number(tx, "Quest")
    tx.execute("""INSERT INTO Quest (id, place, pos, set_key, is_on, words, goals, gifts, who, since_guid, players, level, from_at, until_at, made_at, changed_at)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (number, quest["place"], pos, set_key, int(quest["on"]), *texts(quest), now, now))
    return number


def texts(quest):
    """The columns of a quest from its words to its times, as they are kept."""
    return (json.dumps(quest["words"], ensure_ascii=False), json.dumps(quest["goals"], ensure_ascii=False), json.dumps(quest["gifts"], ensure_ascii=False),
            quest["who"], quest["since_guid"], json.dumps(quest["players"]), quest["level"], quest["from_at"], quest["until_at"])


def save(number, sent):
    """Makes a quest (number None: at the end of its place's line, on unless it says otherwise) or changes one. What players have done
    of it stays: a goal whose target changed goes on from its count, another goal in its place begins at 0. if_version, in what is sent: the
    version of it that was seen. Returns the quest (view())."""
    sent = sent if isinstance(sent, dict) else {}
    with db() as con:
        known = goals.Known(con)

        def work(tx):
            was = None if number is None else one(tx, number, sent.get("if_version"))
            quest, now = checked(tx, sent, known, was), int(time.time())
            line = [q for q in read(tx) if q["place"] == quest["place"] and q["id"] != number]
            if len(line) >= LINE_MOST:
                raise Refused(400, "line_full", t("goals.line_full", n=LINE_MOST))
            last = max([q["pos"] for q in line], default=-1) + 1
            if was is None:
                return insert(tx, quest, last, "", now)
            # Moved to another place it stands at the end there; a ready-made one that was changed is the owner's own from then on.
            pos, own = (was["pos"] if quest["place"] == was["place"] else last), any(quest[k] != was[k] for k in ("words", "goals", "gifts", "place", "level"))
            tx.execute("""UPDATE Quest SET place = ?, pos = ?, set_key = ?, is_on = ?, words = ?, goals = ?, gifts = ?, who = ?, since_guid = ?, players = ?, level = ?,
                          from_at = ?, until_at = ?, changed_at = ? WHERE id = ?""", (quest["place"], pos, "" if own else was["set"], int(quest["on"]), *texts(quest), now, number))
            if own and was["set"]:
                # That it was a ready-made one: the pages call it changed, and not made.
                notes = line_notes(tx, was["place"])
                notes.setdefault(was["set"], {}).setdefault("own", []).append(number)
                tx.execute("INSERT INTO GameSetting (name, value) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value", (f"quest_sets_{was['place']}", json.dumps(notes)))
            return number

        kept = con.write("quests", work)
        quest = one(con, kept)
        out = view(con, quest, known)
    changed("quests:add" if number is None else "quests:on" if set(sent) - {"if_version"} == {"on"} and quest["on"] else "quests:off" if set(sent) - {"if_version"} == {"on"} else "quests:change", out["name"]["en"])
    return out


def delete(number, if_version=None):
    """A quest gone, with how far players were with it. Who has done it keeps what it gave and what a lock opens for it; for the others
    such a lock says that it can no longer be opened that way. if_version: the version of it that was seen."""
    with db() as con:
        known = goals.Known(con)

        def work(tx):
            quest = one(tx, number, if_version)
            tx.execute("DELETE FROM PlayerQuest WHERE quest_id = ? AND done_at IS NULL", (number,))
            tx.execute("DELETE FROM Quest WHERE id = ?", (number,))
            return quest

        quest = con.write("quests", work)
    changed("quests:delete", quest_rules.quest_words(quest, known.names)["name"]["en"])


def order(place, ids):
    """Puts a place's line in this order: every quest of it, each once. The quest of the round that is on stays the round's."""
    place_or_refuse(place)
    wanted = [game.whole(i) for i in ids] if isinstance(ids, list) else []
    known = goals.Known()

    def work(tx):
        there = [q["id"] for q in read(tx) if q["place"] == place]
        # What is wrong with the order, by its numbers.
        for words, wrong in (("goals.order_gone", [n for n in wanted if n not in there]), ("goals.order_twice", [n for n in there if wanted.count(n) > 1]),
                             ("goals.order_missing", [n for n in there if n not in wanted])):
            if wrong:
                raise Refused(409, "stale", t(words, ids=", ".join("?" if n is None else str(n) for n in dict.fromkeys(wrong))))
        if wanted != there:
            stand = lines(tx, known)[place]
            for pos, number in enumerate(wanted):
                tx.execute("UPDATE Quest SET pos = ? WHERE id = ?", (pos, number))
            if stand["turn"]:
                # As the game server keeps it once somebody plays in the round (quests.php).
                turn = {"number": stand["round"]["number"], "quest": stand["turn"], "pos": wanted.index(stand["turn"])}
                tx.execute("INSERT INTO GameSetting (name, value) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value", (f"quest_turn_{place}", json.dumps(turn)))
        return wanted != there

    with db() as con:
        if con.write("quests", work):
            changed("quests:order", conditions.book()["places"][place]["name"]["en"])


def keep_rule(tx, place, rule):
    """A place's rule, in the caller's transaction. Where its line stood is of the rule before: it begins anew."""
    if rule != rule_of(tx, place)[0]:
        tx.execute("INSERT INTO GameSetting (name, value) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value", (f"quest_rule_{place}", json.dumps(rule)))
        tx.execute("DELETE FROM GameSetting WHERE name = ?", (f"quest_turn_{place}",))
        return True
    return False


def place_unchanged(tx, place, if_version):
    """Refuses a change of a place that is not what whoever sends it saw (version_of_place(); None: they do not say)."""
    goals.meanwhile(if_version, version_of_place(rule_of(tx, place)[0], [q for q in read(tx) if q["place"] == place]) if if_version is not None else None)


def set_place(place, each=None, day=None, hour=None, if_version=None):
    """When a place's next quest comes: each day or each week (from this weekday, 1 is Monday, and this hour), or as the one before is
    done. What is left out stays. if_version: the version of the place that was seen. Returns the rule after."""
    place_or_refuse(place)
    if each not in (None, "day", "week", "done"):
        raise Refused(400, "bad_each", t("goals.bad_each"))

    def work(tx):
        place_unchanged(tx, place, if_version)
        rule = dict(rule_of(tx, place)[0])
        if each is not None:
            rule["each"] = each
        for name, value, low, high, words in (("day", day, 1, 7, "goals.bad_day"), ("hour", hour, 0, 23, "goals.bad_hour")):
            if value is not None:
                n = game.whole(value)
                if n is None or not low <= n <= high:
                    raise Refused(400, "bad_" + name, t(words))
                rule[name] = n
        return rule, keep_rule(tx, place, rule)

    with db() as con:
        rule, new = con.write("quests", work)
    if new:
        changed("quests:place", f"{conditions.book()['places'][place]['name']['en']}: {rule['each']}")
    return rule


# ------------------------------------------------------------------------------------------------------- the ready-made lines

def set_quests(con, key):
    """A ready-made line's quests for this server, as [(its number in the line, its row)]: a licence only above the level its new players
    start at."""
    ready = conditions.book()["sets"][key]
    start = game.settings(con)["start_level"]
    return [(number, {"place": ready["place"], "words": {"name": q["name"]}, "goals": q["goals"], "gifts": q["gifts"], "who": "all", "since_guid": 0, "players": [],
                      "level": q.get("level"), "from_at": None, "until_at": None, "on": True}) for number, q in enumerate(ready["quests"]) if q.get("level") is None or q["level"] > start]


def line_notes(con, place):
    """What is kept of a place's ready-made lines: last (the line that was turned on last), and by line (its key) put (which of its quests
    were made here), was (which were on as it was turned off) and each (the place's rule as another line took its turn)."""
    kept = con.execute("SELECT value FROM GameSetting WHERE name = ?", (f"quest_sets_{place}",)).fetchone()
    return goals.load(kept[0] if kept else "", {})


def once_ready(con):
    """The ready-made quests that the owner changed, by their numbers: they are of no line any more."""
    return {number for place in conditions.book()["places"] for note in line_notes(con, place).values() if isinstance(note, dict) for number in note.get("own", [])}


def sets_view(con, stand):
    """The ready-made lines, each with whether it is on and how many quests it has here. why: a line without any quest for this server's
    players (level: every player starts at the highest level a licence has)."""
    out = []
    for key, ready in conditions.book()["sets"].items():
        n = len(set_quests(con, key))
        out.append({"key": key, "place": ready["place"], "name": ready["name"], "each": ready["each"], "n": n,
                    "on": any(q["set"] == key and q["on"] for q in stand[ready["place"]]["all"]), "why": None if n else "level", "start_level": game.settings(con)["start_level"],
                    "first": quest_rules.quest_words(set_quests(con, key)[0][1], {})["name"] if n else None})
    return out


def switch_set(key, on):
    """A ready-made line on or off. On for the first time: its quests put into its place's line, and its next quest coming as the line has
    it. Off: its quests off; what players did stays. On again: as it was, those that were on and how the next one comes, without what
    the owner deleted or made their own meanwhile. One line of a place is on at a time; the day and the hour are the place's own."""
    if key not in conditions.book()["sets"]:
        raise Refused(404, "set_not_found", t("goals.no_set"))
    ready = conditions.book()["sets"][key]

    def work(tx):
        place, now = ready["place"], int(time.time())
        here = [q for q in read(tx) if q["place"] == place]
        mine = [q for q in here if q["set"] == key]
        notes, rule = line_notes(tx, place), dict(rule_of(tx, place)[0])
        note = notes.setdefault(key, {})

        def off(line):
            # Its quests off, with a note of those that were on.
            was = [q["id"] for q in here if q["set"] == line and q["on"]]
            if was:
                notes.setdefault(line, {})["was"] = sorted({*was, *notes[line].get("was", [])})
                tx.execute("UPDATE Quest SET is_on = 0, changed_at = ? WHERE place = ? AND set_key = ? AND is_on = 1", (now, place, line))
            return bool(was)

        def keep():
            tx.execute("INSERT INTO GameSetting (name, value) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value", (f"quest_sets_{place}", json.dumps(notes)))

        if not on:
            new = off(key)
            keep()
            return new
        wanted = set_quests(tx, key)
        if not wanted:
            raise Refused(409, "set_not_for_here", t("goals.set_level", level=game.settings(tx)["start_level"]))
        # The owner's own quests of the place (no line's) stay in it as they are.
        others = [off(line) for line in sorted({q["set"] for q in here} - {"", key})]
        # Those that were on as it was turned off; all of them where nothing is known of that and none is on.
        there = {q["id"] for q in mine}
        again = there & set(note.pop("was", [])) or ({} if any(q["on"] for q in mine) else there)
        for number in sorted(again):
            tx.execute("UPDATE Quest SET is_on = 1, changed_at = ? WHERE id = ?", (now, number))
        # Without any of it here it is a new one. Else a quest of it that was never here comes to the end (a licence, as new players begin lower).
        last, put = max([q["pos"] for q in here], default=-1) + 1, set(note.get("put", [])) if mine else set()
        fresh = [(number, quest) for number, quest in wanted if number not in put]
        for number, quest in fresh:
            insert(tx, quest, last, key, now)
            last += 1
        note["put"] = sorted(put | {number for number, _ in fresh})
        if notes.get("last") != key:
            if notes.get("last"):
                notes.setdefault(notes["last"], {})["each"] = rule["each"]
            rule["each"] = note.pop("each", ready["each"]) if mine else ready["each"]
            notes["last"] = key
        keep()
        return any([keep_rule(tx, place, rule), *others, again, fresh])

    with db() as con:
        new = con.write("quests", work)
    if new:
        changed("quests:set-on" if on else "quests:set-off", ready["name"]["en"])


def switch_place(place, on, if_version=None):
    """A place of the QUEST screen off, or on again with the quests it had on; with none yet, its first ready-made line. What players
    did stays. if_version: the version of the place that was seen."""
    place_or_refuse(place)

    def work(tx):
        place_unchanged(tx, place, if_version)
        every = [q for q in read(tx) if q["place"] == place]
        was = [q["id"] for q in every if q["on"]]
        # As it is already.
        if on and was:
            return None
        if not on:
            # Which ones were on, for when it is switched on again.
            if was:
                tx.execute("INSERT INTO GameSetting (name, value) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value", (f"quest_was_{place}", json.dumps(was)))
                tx.execute("UPDATE Quest SET is_on = 0, changed_at = ? WHERE place = ? AND is_on = 1", (int(time.time()), place))
            return bool(was) or None
        kept = tx.execute("SELECT value FROM GameSetting WHERE name = ?", (f"quest_was_{place}",)).fetchone()
        was = set(goals.load(kept[0] if kept else "", []))
        again = [q for q in every if q["id"] in was] or [q for q in every if not q["set"]]
        for q in again:
            tx.execute("UPDATE Quest SET is_on = 1, changed_at = ? WHERE id = ?", (int(time.time()), q["id"]))
        return bool(again)

    with db() as con:
        there = con.write("quests", work)
    if there:
        changed("quests:place-on" if on else "quests:place-off", conditions.book()["places"][place]["name"]["en"])
    elif there is False:
        switch_set(next(key for key, ready in conditions.book()["sets"].items() if ready["place"] == place), True)


# ------------------------------------------------------------------------------------------------------- who did what

def player_quests(pid):
    """What each place has for a player now, with how far they are, and what they have done: {who, now: [{place, quest, round, counts:
    [{says, have, need}], done}], finished: [{quest, name, round, at}], the newest first}."""
    with db() as con:
        who = game.player_or_refuse(con, pid, None)
        known = goals.Known(con)
        stand, level = lines(con, known), game.state(con, pid)["level"]
        rows = {(r[0], r[1]): {"counts": goals.load(r[2], {}), "at": r[3]} for r in con.execute("SELECT quest_id, round, counts, done_at FROM PlayerQuest WHERE guid = ?", (pid,)).fetchall()}
        done = {f"{quest}:{of}" for (quest, of), row in rows.items() if row["at"] is not None}
        now = []
        for place, is_now in stand.items():
            found = quest_rules.quest_now(is_now["line"], is_now["round"], is_now["turn"], pid, level, done, int(time.time()))
            if found:
                quest, around, _ = found
                row = rows.get((quest["id"], around), {"counts": {}, "at": None})
                kept = quest_rules.counts_of(quest["goals"], row["counts"])
                counts = [{"says": quest_rules.goal_line(goal, known.names), "need": max(1, goal.get("count", 1)),
                           "have": max(1, goal.get("count", 1)) if row["at"] else min(max(1, goal.get("count", 1)), quest_rules.goal_count(count))}
                          for goal, count in zip(quest["goals"], kept)]
                now.append({"place": place, "quest": quest["id"], "name": quest_rules.quest_words(quest, known.names)["name"], "round": around or None, "counts": counts, "done": row["at"]})
        # Without a name: one that was deleted since.
        finished = [{"quest": quest, "name": known.names["quests"].get(quest), "round": of or None, "at": row["at"]} for (quest, of), row in rows.items() if row["at"] is not None]
    return {"who": who, "now": now, "finished": sorted(finished, key=lambda one: -one["at"])[:200]}


def who_did(number, most=500):
    """Who has done a quest, the newest first: [{id, name, round, at}]."""
    with db() as con:
        one(con, number)
        rows = con.execute("SELECT guid, round, done_at FROM PlayerQuest WHERE quest_id = ? AND done_at IS NOT NULL ORDER BY done_at DESC LIMIT ?", (number, most)).fetchall()
        names = goals.Everyone(con, None).players if rows else {}
    return [{"id": r[0], "name": names[r[0]], "round": r[1] or None, "at": r[2]} for r in rows if r[0] in names]
