"""Conditions: what closes a song, a chart or an item until it is so, how far a player is with it, and the sentences about it
in both languages. The same rules as the game server's (server/game/src/conditions.php, whose head has the shapes of a lock
and a rule), worked out from what they are handed alone; tests/game/conditions.json has the cases both are tested with. The
kinds of rule, their limits and every word of a sentence are in server/schema/goals.json.

Beside the judge, what the admin pages need and the game server does not: a rule as a form or the API sends it, checked and
put in its one shape (clean_rule(), clean_lock()). No Flask here."""

import functools
import json
import os
import time

from .data import schema


@functools.lru_cache(maxsize=1)
def book():
    """server/schema/goals.json: read once, the same for as long as the program runs."""
    with open(os.path.join(schema.schema_folder(), "goals.json"), encoding="utf-8") as f:
        return json.load(f)


# ------------------------------------------------------------------------------------------------------- the judge

class Facts:
    """What is known of one player, each part read when a rule first asks for it and kept for the rules after it: player
    ({level, mpoint, qpoint, unlimited}), records ([[chart, grade, score, accuracy in tenths of a percent, all combo, perfect
    play]], their best of each chart), plays ({chart: how often}), achievements and quests (sets of ids), open
    ({"song:187": ("open" or "closed", how)}) and now. read(part) gives a part that is not in known."""

    def __init__(self, known, read=None):
        self.known, self.read = dict(known), read
        # How far the player is with rules asked about before: the same rule on two hundred songs is worked out once.
        self.have = {}

    def get(self, part):
        if part not in self.known:
            self.known[part] = self.read(part) if self.read else {}
        return self.known[part]


def play_meets(asked, play, chart):
    """Whether a best play or a play of now is one a rule or a goal asks for: play as a row of "records", chart as
    (song, line, signature, stars)."""
    _, grade, score, accuracy, combo, perfect = play[:6]
    # The chart: its song, LINE, difficulty and at least so many stars, each only when asked.
    if ("song" in asked and chart[0] != asked["song"]) or ("line" in asked and chart[1] != asked["line"]) \
            or ("signature" in asked and chart[2] != asked["signature"]) or ("stars" in asked and chart[3] < asked["stars"]):
        return False
    # One thing is asked, and one looked at: of a whole server's bests this runs a million times a page.
    what, value = asked.get("what", "clear"), asked.get("value", 0)
    if what == "clear":
        return grade != "F"
    if what == "grade":
        grades = book()["grades"]
        return grade in grades and value in grades and grades.index(grade) >= grades.index(value)
    if what == "score":
        return score >= value
    if what == "accuracy":
        return accuracy >= value * 10
    if what == "all_combo":
        return bool(combo)
    if what == "perfect":
        return bool(perfect)
    if what == "combo":
        # A play's alone: a best keeps no combo.
        return len(play) > 6 and play[6] >= value
    # A part a later version knows is not met here.
    return what == "play"


class Rule(dict):
    """A rule that is asked of many players, with its name in Facts.have worked out once for all of them."""

    @functools.cached_property
    def key(self):
        return json.dumps(self, sort_keys=True)


def rule_have(rule, facts, charts):
    """How far the player is with a rule: (what they have, what it asks, whether it holds). A price never holds by itself:
    having the money is not having paid, which is kept by name."""
    key = rule.key if isinstance(rule, Rule) else json.dumps(rule, sort_keys=True)
    if key not in facts.have:
        facts.have[key] = _rule_worked(rule, facts, charts)
    return facts.have[key]


def _rule_worked(rule, facts, charts):
    kind, value = rule.get("type"), rule.get("value", 0)
    if kind == "level":
        have = facts.get("player")["level"]
        return have, value, have >= value
    if kind in ("max", "q"):
        player = facts.get("player")
        return value if player["unlimited"] else min(value, player["mpoint" if kind == "max" else "qpoint"]), value, False
    if kind in ("quest", "achievement"):
        done = value in facts.get("quests" if kind == "quest" else "achievements")
        return int(done), 1, done
    if kind == "plays":
        have = sum(n for chart, n in facts.get("plays").items() if "song" not in rule or charts.get(chart, (0,))[0] == rule["song"])
        return have, value, have >= value
    if kind == "record":
        # Each song once, however many of its charts it was done on. On one song there is nothing to count.
        rows = facts.get("records")
        songs = {charts[row[0]][0] for row in rows if row[0] in charts and play_meets(rule, row, charts[row[0]])}
        need = 1 if "song" in rule else max(1, rule.get("count", 1))
        return min(need, len(songs)), need, len(songs) >= need
    if kind == "date":
        come = facts.get("now") >= value
        return int(come), 1, come
    # Given, nobody, and a kind a later version knows: only what is settled for the player by name opens it.
    return 0, 1, False


def played(facts, charts):
    """The songs and charts a player has a record on, as {"song:1", "chart:101"}, worked out once."""
    if "played" not in facts.have:
        records = facts.get("records")
        facts.have["played"] = {f"chart:{row[0]}" for row in records} | {f"song:{charts.get(row[0], (0,))[0]}" for row in records}
    return facts.have["played"]


def judge(lock, kind, target, facts, charts):
    """A lock judged for a player: None when it is open to them, else {left: [(rule, have, need)], the rules that do not hold,
    the nearest first; mode; price: (currency, amount) they can open it for now, or None}. What is settled for the player by
    name comes first, then the lock's own time, then a record of theirs on it, then the rules."""
    mode = "all" if lock.get("mode") == "all" else "any"
    named = facts.get("open").get(f"{kind}:{target}", (None,))[0]
    if named == "open":
        return None
    if named == "closed":
        return {"left": [({"type": "nobody"}, 0, 1)], "mode": mode, "price": None}
    now = facts.get("now")
    if (lock.get("from_at") is not None and now < lock["from_at"]) or (lock.get("until_at") is not None and now >= lock["until_at"]):
        return None
    if lock.get("keep_played") and f"{kind}:{target}" in played(facts, charts):
        return None
    # A lock without a rule opens for nobody.
    rules = lock.get("rules") or [{"type": "nobody"}]
    judged = [(rule, *rule_have(rule, facts, charts)) for rule in rules]
    left = [(rule, have, need) for rule, have, need, holds in judged if not holds]
    if not left if mode == "all" else len(left) < len(rules):
        return None
    # What a song can be opened for now: a price the player has, MAX POINT before Q POINT, with nothing else asked beside it.
    price = None
    if kind == "song" and (mode == "any" or len(left) == 1):
        price = next(((currency, need) for currency in ("max", "q") for rule, have, need in left
                      if rule.get("type") == currency and have >= need > 0), None)

    def near(one):
        """How near a rule is: what can be paid now before all, and a price last while other rules have to hold as well, since it
        is paid when they do."""
        if (one[0].get("type"), one[2]) == price:
            return 2
        return -1 if mode == "all" and one[0].get("type") in ("max", "q") else one[1] / max(1, one[2])

    # The nearest first, in their own order where two are as near.
    left.sort(key=lambda one: -near(one))
    return {"left": left, "mode": mode, "price": price}


# ------------------------------------------------------------------------------------------------------- the words

def fill(words, marks):
    """A sentence of goals.json with its marks filled in, in both languages. A mark can have words of its own in each."""
    out = {}
    for lang, text in words.items():
        for mark, value in marks.items():
            text = text.replace("{" + mark + "}", str(value[lang] if isinstance(value, dict) else value))
        out[lang] = text
    return out


def number_ro(n):
    """The ending a number takes in Korean for "with": 으로 after a closing sound (3, 6, and what ends in 0), 로 after the
    others and after ㄹ."""
    return "으로" if n % 10 in (0, 3, 6) else "로"


def name_of(of, key, names):
    """A name of the server's, in both languages: a song's title, a quest's or an achievement's name, or that it is gone."""
    gone = fill(book()["unnamed"][of], {"n": key})
    if of == "song":
        title = str(names.get("songs", {}).get(key, "")).strip()
        return {"ko": title, "en": title} if title else gone
    if of == "quest":
        return {**gone, **names.get("quests", {}).get(key, {})}
    # An achievement's: the game's own in the language, the English one where that has none.
    by = names.get("achievements", {})
    en, ko = by.get("en", {}).get(key, ""), by.get("ko", {}).get(key, "")
    return {"ko": ko or en or gone["ko"], "en": en or gone["en"]}


def record_kind(what):
    """Which sentences a result of a play is said with: a clear and a play have their own, any other is named in those of a
    record."""
    return f"{what}_" if what in ("clear", "play") else "record_"


def record_marks(asked, what, many, names):
    """The marks of a sentence about a play: how many, the result it names, the song's title, the chart it has to be."""
    value, own = asked.get("value", ""), book()["what"][what]
    marks = {"n": f"{many:,}", "value": f"{value:,}" if what == "score" else value}
    for part in ("what", "if"):
        if part in own:
            # English has the same words in both places, so its "if" is not in the file.
            marks[part] = {"en": "", **fill(own[part], marks)}
    if "what" in marks:
        # At the beginning of an English line.
        marks["What"] = {"ko": marks["what"]["ko"], "en": marks["what"]["en"][:1].upper() + marks["what"]["en"][1:]}
    # The chart's LINE and difficulty: after a song's title, else before the number of songs in Korean, after it in English.
    chart = " ".join(x for x in (book()["lines"].get(str(asked.get("line", ""))), book()["signatures"].get(str(asked.get("signature", "")))) if x)
    if "song" in asked:
        return {**marks, "name": name_of("song", asked["song"], names), "chart": f" {chart}" if chart else ""}
    none = {"ko": "", "en": ""}
    of = fill(book()["chart"], {"chart": chart}) if chart else none
    # Every chart has one star: asked for no more than that, nothing is said of it.
    stars = fill(book()["stars"], {"n": asked["stars"]}) if asked.get("stars", 1) > 1 else none
    return {**marks, "chart": {lang: of[lang] + stars[lang] for lang in none}}


def rule_words(rule, have, names, now):
    """A rule in words, with how far a player is (have; None for the rule alone, as the admin pages say it): {short: a word or
    two for a jacket, line: its line among several, say: its sentence when it is the only one, ask: a price's question}, each
    {ko, en}."""
    words, what_words = book()["words"], book()["what"]
    kind, value = rule.get("type", ""), rule.get("value", 0)
    number = value if isinstance(value, int) else 0
    marks = {"n": f"{number:,}", "ro": number_ro(number), "have": f"{have or 0:,}"}
    short = None
    if kind == "quest" and value not in names["quests"]:
        # Whoever did it before it was deleted has what it opens; for everybody else it is no way any more, and that is said.
        kind = "quest_gone"
    elif have is not None and "song" in rule and rule["song"] not in names["songs"]:
        # The song a player is asked to play is gone from the server: nothing to say of it, the thing is closed.
        kind = "nobody"
    if kind in ("quest", "achievement"):
        marks["name"] = name_of(kind, value, names)
    elif kind == "plays" and "song" in rule:
        kind = "plays_song"
        marks["name"] = name_of("song", rule["song"], names)
    elif kind == "date":
        at = time.localtime(value)
        marks.update(year=at.tm_year, month=at.tm_mon, day=at.tm_mday, time=time.strftime("%H:%M", at), monthname=book()["months"][at.tm_mon - 1])
        # The year only when it is another one.
        kind = "date" if at.tm_year == time.localtime(now).tm_year else "date_year"
    elif kind == "record":
        many = 1 if "song" in rule else max(1, rule.get("count", 1))
        what = rule.get("what") if rule.get("what") in what_words else "clear"
        marks.update(record_marks(rule, what, many, names))
        kind = record_kind(what) + ("here" if "song" in rule else "many" if many > 1 else "any")
        short = fill(what_words[what]["many" if many > 1 else "short"], marks)
    own = words.get(kind, words["nobody"])
    out = {"short": short or fill(own["short"], marks)}
    for part, beside, between in (("line", "now", ""), ("say", "say_now", "\n")):
        out[part] = fill(own[part], marks)
        # How far the player is, where the rule counts something.
        if have is not None and beside in own:
            out[part] = {lang: text + between + fill(own[beside], marks)[lang] for lang, text in out[part].items()}
    if "ask" in own:
        out["ask"] = fill(own["ask"], marks)
    return out


def lock_words(judged, names, now):
    """A judged lock in words: {short: the nearest rule's, long: the popup's whole text}, each {ko, en}."""
    left = judged["left"]
    words = [rule_words(rule, have, names, now) for rule, have, _ in left]
    ask = next((words[i]["ask"] for i, (rule, _, need) in enumerate(left) if judged["price"] and (rule.get("type"), need) == tuple(judged["price"])), None)
    long = {}
    for lang in ("ko", "en"):
        # One rule as its sentence; several under a line that says whether one is enough.
        lines = [words[0]["say"][lang]] if len(left) == 1 else [book()["heads"][judged["mode"]][lang], *(w["line"][lang] for w in words)]
        if ask:
            # The popup's OK buys it, so its text ends with the question; alone, the question says it all.
            lines = [ask[lang]] if len(left) == 1 else [*lines, ask[lang]]
        long[lang] = "\n".join(lines)
    # The nearest one's, past those that can never be so (a quest that is gone beside a level).
    ways = [w["short"] for w in words if w["short"] != book()["words"]["nobody"]["short"]]
    return {"short": ways[0] if ways else words[0]["short"], "long": long}


def plain_short(short):
    """The word or two of a jacket without the marks of its size, for a page."""
    return short.replace("[sub]", "").replace("[/sub]", "")


def lock_sentence(lock, names, now, alone="line"):
    """A lock as its owner reads it, for nobody in particular: its one rule's line, or all of them under the head. alone: "say" for the
    one rule's whole sentence, as the game says it to a player."""
    rules = lock.get("rules") or [{"type": "nobody"}]
    lines = [rule_words(rule, None, names, now)[alone if len(rules) == 1 else "line"] for rule in rules]
    head = book()["heads"]["all" if lock.get("mode") == "all" else "any"]
    return {lang: lines[0][lang] if len(lines) == 1 else "\n".join([head[lang], *(line[lang] for line in lines)]) for lang in ("ko", "en")}


# ------------------------------------------------------------------------------------- a rule as it is sent, checked

class BadRule(ValueError):
    """A rule or a lock that cannot be kept: code says what is wrong (the words are the pages'), values its figures."""

    def __init__(self, code, **values):
        super().__init__(code)
        self.code, self.values = code, values


def whole(value, low, high, code, **values):
    """value as a whole number from low to high ("5,000" and " 25 " too), else BadRule."""
    if isinstance(value, str):
        text = value.replace(",", "").strip()
        value = int(text) if text.isascii() and text.lstrip("-").isdigit() and text.count("-") <= 1 else None
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise BadRule(code, low=low, high=high, **values)
    return value


def asked_charts(asked, charts):
    """The charts (of charts) a record, a plays rule or a goal can be done on: {song: {its charts that fit}}."""
    out = {}
    for number, (song, line, signature, stars) in charts.items():
        if (asked.get("song", song) == song and asked.get("line", line) == line and asked.get("signature", signature) == signature
                and stars >= asked.get("stars", stars)):
            out.setdefault(song, set()).add(number)
    return out


def own_condition(rules, targets, charts):
    """The first of the things to be locked (targets: [(kind, number)]) that its own lock asks to be played, as too little else fits:
    (kind, number, how many other songs fit). None when each can be opened by playing something else. A chart's song has others."""
    for rule in rules:
        fits = asked_charts(rule, charts) if rule["type"] in ("record", "plays") else {}
        for kind, target in targets if fits else ():
            song = target if kind == "song" else charts.get(target, (None,))[0] if kind == "chart" else None
            others = len(fits) - (song in fits and (kind == "song" or fits[song] == {target}))
            if others < rule.get("count", 1):
                return kind, target, others
    return None


def clean_record(asked, known, whats=(), most=0):
    """What a record rule or a quest's goal asks of a play, in its one shape: {what, value?, song?, line?, signature?, stars?,
    count?}. known: {charts, songs (titles by id)}, or None for the shape alone; whats: the results that can be asked for (a record's own
    without it); most: the highest count, for a goal that counts plays and not songs. Parts left out or empty are left out."""
    limits, data = {**book()["record"], "combo": book()["goal"]["combo"]}, book()
    whats = whats or data["record_what"]
    out = {"what": asked.get("what") or "clear"}
    if out["what"] not in whats:
        raise BadRule("what")
    if out["what"] == "grade":
        out["value"] = str(asked.get("value", "")).upper()
        if out["value"] not in limits["grade"]:
            raise BadRule("grade")
    elif out["what"] in ("score", "accuracy", "combo"):
        out["value"] = whole(asked.get("value"), *limits[out["what"]], out["what"])
    given = {k: v for k, v in asked.items() if v not in (None, "", [])}
    if "song" in given:
        out["song"] = whole(given["song"], 1, 2**31 - 1, "song", id=given["song"])
        if known and out["song"] not in known["songs"]:
            raise BadRule("song_gone", id=out["song"])
    for part, names in (("line", "lines"), ("signature", "signatures")):
        if part in given:
            if str(given[part]) not in data[names]:
                raise BadRule(part)
            out[part] = int(given[part])
    # On one song the stars have nothing to say, and a record no number of songs.
    if "song" not in out and "stars" in given:
        out["stars"] = whole(given["stars"], *limits["stars"], "stars")
    if "count" in given and ("song" not in out or most):
        n = whole(given["count"], 1, most or limits["count"][1], "count")
        out.update({"count": n} if n > 1 else {})
    if not known:
        return out
    # Something no chart of this server is: it would never open.
    fits = asked_charts(out, known["charts"])
    if len(fits) < (1 if most else out.get("count", 1)):
        raise BadRule("no_chart", have=len(fits))
    return out


def clean_rule(rule, kind, known):
    """A rule as it is sent, for a lock on a song, a chart or an item (kind), in its one shape. known: {charts, songs, quests
    (ids), achievements (ids this server gives)}, or None for the shape alone, whether there is what it names or not."""
    if not isinstance(rule, dict) or rule.get("type") not in book()["rules"]:
        raise BadRule("type")
    limits = book()["rules"][rule["type"]]
    if kind not in limits["for"]:
        raise BadRule("not_for", type=rule["type"], kind=kind)
    out = {"type": rule["type"]}
    if rule["type"] == "record":
        return {**out, **clean_record(rule, known)}
    if "min" in limits:
        out["value"] = whole(rule.get("value"), limits["min"], limits["max"], rule["type"], id=rule.get("value"))
        if known and rule["type"] == "quest" and out["value"] not in known["quests"]:
            raise BadRule("quest_gone", id=out["value"])
        if known and rule["type"] == "achievement" and out["value"] not in known["achievements"]:
            raise BadRule("achievement_gone", id=out["value"])
        if rule["type"] == "plays" and rule.get("song") not in (None, ""):
            out["song"] = clean_record({"song": rule["song"]}, known)["song"]
    return out


def clean_lock(lock, kind, known, kept=()):
    """A lock as it is sent, in its one shape: {mode, rules, keep_played, from_at, until_at}. What is given is open whatever the rules
    say, so where one rule is enough "given" and "nobody" are left out beside another; where all of them are needed, they would be no
    part of them, and neither would a second price, as the game asks for one. kept: the rules it has already, which may stay though the
    quest or the song they name is gone."""
    if not isinstance(lock, dict) or not isinstance(lock.get("rules"), list):
        raise BadRule("rules")
    rules = []
    for rule in lock["rules"]:
        clean = clean_rule(rule, kind, None)
        if clean not in kept:
            clean = clean_rule(rule, kind, known)
        # The same rule twice is one.
        if clean not in rules:
            rules.append(clean)
    real = [r for r in rules if r["type"] not in ("nobody", "given")]
    every = lock.get("mode") == "all" and len(rules) > 1
    if every and len(real) < len(rules):
        raise BadRule("alone")
    rules = real or rules[:1]
    if not 1 <= len(rules) <= book()["most_rules"]:
        raise BadRule("many", high=book()["most_rules"])
    if every and sum(r["type"] in ("max", "q") for r in rules) > 1:
        raise BadRule("two_prices")
    top = book()["rules"]["date"]["max"]
    times = {k: None if lock.get(k) in (None, "") else whole(lock[k], 1, top, "time") for k in ("from_at", "until_at")}
    if None not in times.values() and times["until_at"] <= times["from_at"]:
        raise BadRule("until")
    # A day a song opens from that the lock never sees: it ends before it, or begins when it has come.
    for value in (r["value"] for r in rules if r["type"] == "date"):
        if times["until_at"] is not None and times["until_at"] < value:
            raise BadRule("until_date")
        if times["from_at"] is not None and value <= times["from_at"]:
            raise BadRule("date_from")
    return {"mode": "all" if lock.get("mode") == "all" else "any", "rules": rules, "keep_played": int(bool(lock.get("keep_played", True))), **times}
