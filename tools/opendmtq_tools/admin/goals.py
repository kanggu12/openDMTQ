"""What the locks (locks.py), the quests (quests.py) and the mails (mails.py) of the admin pages share, as server/game/src/goals.php
is it for the game server: the songs, charts, items and achievements there are, with their names, what is known of every player,
and the words for what cannot be kept. The rules and their sentences are conditions.py's and quest_rules.py's, which both sides
are tested with.

Everything is worked out as it is asked for, from the tables the game server reads. One thing is kept from page to page: what the rules
make of each player's best plays (_KEPT), which is worked out again once the sums of their plays are others."""

import collections
import functools
import hashlib
import json
import threading
import time

from .. import conditions, quest_rules
from . import core, game, song_pages
from .core import Refused, db, t, tp

# The most things one change takes: every song, chart and item of a full server goes in one.
TARGETS_MOST = 5000
# The most players a quest or a mail names.
PLAYERS_MOST = 500
# The most a best play counts for a player's total, as the game server's and the rankings' sums have it (util.php OPENDMTQ_INT_MAX).
SCORE_MOST = 2**31 - 1
# What the rules make of each player's bests, {player: ((the songs', the sums of their plays), {rule: how far they are, "gist": _gist()})}: reading a
# whole server's bests takes seconds where they are hundreds of thousands, and from one page to the next hardly anybody has played.
_KEPT = {}
# So many rules of a player are kept; with more than that (an owner who tries many out) all are worked out anew.
KEPT_RULES = 200
# So many players' bests are read by name, those of more with everybody's.
BY_NAME = 100
# So many best plays are read while a page is being made. What takes more of them comes after it (Everyone.open_to()).
AT_ONCE = 20000
# One at a time works out what takes long: whoever asks for the same meanwhile finds it kept.
_LONG = threading.Lock()
# One at a time changes what is kept, or reads it: pages are made beside each other, and one that stands at once waits for nothing long.
_KEEPING = threading.Lock()
# What tells that a player's bests are others: every save of a play adds to one of these, and so does a record taken away.
SUMS = """SELECT user_id, COUNT(*), SUM(plays), SUM(clears), SUM(score), SUM(judgement), SUM(pattern_id), SUM(LENGTH(counted)),
          SUM(CASE WHEN isAllCombo = 'Y' THEN 1 ELSE 0 END), SUM(CASE WHEN isPerfectPlay = 'Y' THEN 1 ELSE 0 END), SUM(CASE WHEN grade = 'F' THEN 1 ELSE 0 END)
          FROM Play GROUP BY user_id"""


@functools.lru_cache(maxsize=2)
def _fits(charts, hidden):
    """quest_rules.chart_fits() of the songs, kept for as long as they are the same: a page asks for it several times."""
    return quest_rules.chart_fits(dict(charts), hidden)


def named_players(con):
    """Every player, {number: the name the pages give them}."""
    rows = con.execute(f"SELECT guid, nickname FROM ({core.PLAYER_ROWS}) AS p WHERE guid > 0", (core.CHECK_UDID,)).fetchall()
    return {r[0]: (r[1] or "").strip() or tp("player.fallback", id=r[0]) for r in rows}


class Known:
    """What the server has, read once for a request: songs {id: title} and charts {id: (song, line, difficulty, stars)} of every song,
    hidden (the ids of the hidden ones), playable (both without those: what a rule or a goal can ask for), items {id: {en, ko}}
    (what a player equips), achievements {en: {id: name}, ko: {id: name}} of those this server gives, and names, all of it as the
    sentences take it."""

    def __init__(self, con=None):
        listed = song_pages.served_song_list()
        self.songs = {s["song_id"]: (s.get("full_name") or s.get("name") or "").strip() for s in listed}
        self.charts = {p["pattern_id"]: (s["song_id"], p["line"], p["signature"], p["difficulty"])
                       for s in listed for p in s.get("song_patterns", [])}
        self.hidden = {s["song_id"] for s in listed if s.get("hidden_yn") == "Y"}
        self.playable = {"songs": {i: title for i, title in self.songs.items() if i not in self.hidden},
                         "charts": {i: c for i, c in self.charts.items() if c[0] not in self.hidden}}
        self.fits = _fits(tuple(self.charts.items()), frozenset(self.hidden))
        cat = game.catalog()
        own = {int(i): name for items in cat["gear"].values() for i, name in items}
        self.items = {i: {lang: cat["names"].get(lang, {}).get(str(i)) or cat["names"].get("en", {}).get(str(i)) or name or f"Item {i}"
                          for lang in ("ko", "en")} for i, name in own.items()}
        # Those the server can tell of, whether the client's tables name them or not.
        given = conditions.book()["achievements"]
        self.achievements = {lang: {int(i): name for i, name in (cat.get("achievements") or {}).get(lang, {}).items() if i in given}
                             for lang in ("ko", "en")}
        self.achievement_ids = {int(i) for i in given}
        self.names = {"charts": self.charts, "songs": self.songs, "quests": {}, "achievements": self.achievements}
        self.quests, self.named = {}, None
        if con is not None:
            # A quest's name, for a lock that asks for one: of those that are off as well, as one done still opens what it opens.
            from . import quests
            self.quests = {q["id"]: q for q in quests.read(con)}
            self.names["quests"] = {i: quest_rules.quest_words(q, self.names)["name"] for i, q in self.quests.items()}

    def members(self, con):
        """Every player by number, with the name the pages give them, read once."""
        if self.named is None:
            self.named = named_players(con)
        return self.named

    def rules(self):
        """What a lock's rules may name, as conditions.clean_lock() takes it."""
        return {**self.playable, "quests": set(self.quests), "achievements": self.achievement_ids}

    def gifts(self):
        """What a quest or a mail may give, as quest_rules.clean_gifts() takes it."""
        return {**self.playable, "items": set(self.items)}

    def target(self, kind, number):
        """What something that can be locked or given is called, in both languages: a song's title, with a chart its LINE and
        difficulty, an item's name. None for one the server does not have."""
        if kind == "item":
            return self.items.get(number)
        chart = self.charts.get(number) if kind == "chart" else (number, None, None)
        if chart is None or chart[0] not in self.songs:
            return None
        data = conditions.book()
        of = " ".join(x for x in (data["lines"].get(str(chart[1])), data["signatures"].get(str(chart[2]))) if x)
        return {lang: f"{title} {of}".strip() for lang, title in conditions.name_of("song", chart[0], self.names).items()}

    def gift(self, gift):
        """A gift as the pages and the API show it: {type, value, name}, the name in both languages (an amount with its currency, an
        item's or a song's own)."""
        if gift["type"] in ("song", "chart", "item"):
            gone = {"ko": f"{gift['value']}", "en": f"{gift['value']}"}
            return {**gift, "name": self.target(gift["type"], gift["value"]) or gone}
        of = {"max": "MAX POINT", "q": "Q POINT", "exp": "EXP"}.get(gift["type"])
        if of is None:
            # A kind only a later version knows, in a database that came back from one.
            return {**gift, "name": {"ko": str(gift["type"]), "en": str(gift["type"])}}
        return {**gift, "name": {"ko": f"{of} {gift['value']:,}", "en": f"{gift['value']:,} {of}"}}


class Everyone:
    """What is known of every player (or of one, only), each part read when a rule first asks for it and for all of them at once: what
    conditions.Facts has of one player. A list of locks is judged for a whole server this way in a few reads."""

    def __init__(self, con, known, only=None):
        self.con, self.known, self.only, self.parts, self.now = con, known, only, {}, int(time.time())
        # Every player by number, with the name the pages give them.
        self.players = {guid: name for guid, name in named_players(con).items() if only is None or guid == only}
        self.facts = {guid: conditions.Facts({"now": self.now}, lambda part, guid=guid: self.part(part, guid)[guid]) for guid in self.players}
        # The players whose bests are read, None for all of them, the sums of everybody's plays, once they were asked for (recall()), and how many
        # bests each answer that is not kept takes (takes()).
        self.among, self.sums, self.cost = None, None, {}

    def rows(self, sql, column):
        """Rows of a table of the players', of all of them or of the one: sql up to its WHERE's end."""
        if self.only is None:
            return self.con.execute(sql).fetchall()
        return self.con.execute(sql + (" AND " if " WHERE " in sql else " WHERE ") + f"{column} = ?", (self.only,)).fetchall()

    def part(self, part, guid=None):
        """One part of what is known, of everyone: {player: it}, empty for a player without any. guid: whose it is asked for."""
        if self.among is not None and guid is not None and guid not in self.among and part in ("bests", "records", "plays"):
            # Of somebody whose bests are as they were: a rule nobody asked before. Everybody's are read for it.
            self.among = None
            for one in ("bests", "records", "plays"):
                self.parts.pop(one, None)
        if part not in self.parts:
            self.parts[part] = getattr(self, "_" + part)()
        return self.parts[part]

    def recall(self):
        """Gives everyone what an earlier page worked out of their bests, where these are the same still, and has only the others' read."""
        if self.sums is not None or self.only is not None:
            return
        songs = hash(tuple(self.known.charts.items()))
        sums = {r[0]: tuple(r[1:]) for r in self.con.execute(SUMS).fetchall()}
        self.sums = {guid: (songs, sums.get(guid)) for guid in self.players}
        others = set()
        with _KEEPING:
            kept = {guid: _KEPT.get(guid, (None, {})) for guid in self.facts}
        for guid, facts in self.facts.items():
            of, have = kept[guid]
            if of == self.sums[guid]:
                facts.have.update(have)
            else:
                others.add(guid)
        self.among = others if len(others) <= BY_NAME else None

    def keep(self):
        """Keeps what was worked out of their bests for the next page, and forgets who is no player any more."""
        if self.sums is None:
            return
        mine = {guid: {key: answer for key, answer in facts.have.items() if key == "gist" or _of_bests(key)} for guid, facts in self.facts.items()}
        with _KEEPING:
            for guid, have in mine.items():
                # Nothing was asked of one who has played: that stays to be seen, as only theirs are read for it then.
                if have or guid not in _KEPT:
                    _KEPT[guid] = (self.sums[guid], have if len(have) <= KEPT_RULES else {})
            for guid in [guid for guid in _KEPT if guid not in self.players]:
                del _KEPT[guid]

    def _player(self):
        """The level and the currencies, as game.state() has them."""
        settings = game.settings(self.con)
        start = (settings["start_mpoint"], settings["start_qpoint"], game.level_exp(settings["start_level"]), 0)
        kept = {r[0]: tuple(r[1:]) for r in self.rows("SELECT guid, mpoint, qpoint, exp, unlimited FROM PlayerState", "guid")}
        out = {}
        for guid in self.players:
            mpoint, qpoint, exp, own = kept.get(guid, start)
            out[guid] = {"level": game.level_of(game.within(exp, 0, game.EXP_MAX)), "mpoint": game.within(mpoint, 0, game.POINTS_MAX),
                         "qpoint": game.within(qpoint, 0, game.POINTS_MAX), "unlimited": bool(own) or settings["unlimited"]}
        return out

    def _bests(self):
        """Every best play, by player: as the judge's records have them, then how often each chart was played, the best that counts for a
        lock where that is another (game.php's odq_best_counted(): [] for none), and how often it was cleared."""
        out = collections.defaultdict(list)
        sql = """SELECT user_id, pattern_id, grade, score, judgement, CASE WHEN isAllCombo = 'Y' THEN 1 ELSE 0 END, CASE WHEN isPerfectPlay = 'Y' THEN 1 ELSE 0 END,
                 plays, counted, clears FROM Play"""
        if self.among is None:
            rows = self.rows(sql, "user_id")
        else:
            rows = self.con.execute(sql + f" WHERE user_id IN ({', '.join(str(int(guid)) for guid in sorted(self.among))})").fetchall() if self.among else []
        for r in rows:
            out[r[0]].append([r[1], str(r[2]), int(r[3] or 0), int(r[4] or 0), bool(r[5]), bool(r[6]), int(r[7] or 0), None if r[8] is None else load(r[8], []), int(r[9] or 0)])
        return out

    def _records(self):
        return collections.defaultdict(list, {guid: [row[:6] if row[7] is None else [row[0], *row[7]] for row in rows if row[7] != []] for guid, rows in self.part("bests").items()})

    def _plays(self):
        return collections.defaultdict(dict, {guid: {row[0]: row[6] for row in rows} for guid, rows in self.part("bests").items()})

    def _gist(self, guid):
        """What the achievements ask of a player's bests: (clears by difficulty, the LINEs with a clear, ALL COMBO, PERFECT PLAY, the total score)."""
        rows, clears = self.part("records", guid)[guid], collections.Counter()
        for row in self.part("bests", guid)[guid]:
            clears[self.known.charts.get(row[0], (0, 0, -1))[2]] += row[8]
        lines = {self.known.charts[row[0]][1] for row in rows if row[1] != "F" and row[0] in self.known.charts}
        # A chart's best counts as the rankings cap it.
        return clears, lines, int(any(row[4] for row in rows)), int(any(row[5] for row in rows)), sum(min(max(row[2], 0), SCORE_MOST) for row in rows)

    def _achievements(self):
        """Those that open a lock: by the plays a START began, the stored ones they earned and those that their level, currency, bests and clears
        give now, as server/game/src/achievement.php works them out (odq_achievements_counted()). MY PAGE has those of every save."""
        held = collections.defaultdict(set)
        for guid, one in self.rows("SELECT user_id, achievement_id FROM AchievementDate WHERE counted = 1", "user_id"):
            held[guid].add(one)
        for guid in self.players:
            player, have = self.part("player")[guid], self.facts[guid].have
            if "gist" not in have:
                have["gist"] = self._gist(guid)
            clears, lines, combo, perfect, total = have["gist"]
            has = {"QUEST": player["level"], "TOTAL_MPOINT": game.POINTS_UNLIMITED if player["unlimited"] else player["mpoint"],
                   "ALL_COMBO": combo, "PERFECT": perfect, "TOTAL_SCORE": total}
            for i, (what, value, count) in conditions.book()["achievements"].items():
                if (value in lines if what == "LINE" else clears[value] >= count if what == "SIGNATURE" else has.get(what, -1) >= value):
                    held[guid].add(int(i))
        return held

    def _quests(self):
        out = collections.defaultdict(set)
        for guid, quest in self.rows("SELECT DISTINCT guid, quest_id FROM PlayerQuest WHERE done_at IS NOT NULL", "guid"):
            out[guid].add(quest)
        return out

    def _open(self):
        """What is settled by name: an item of their own, then what PlayerOpen says over it ("told" settles nothing)."""
        out = collections.defaultdict(dict)
        for guid, item, how in self.rows("SELECT guid, item_id, how FROM PlayerItem WHERE owned = 1", "guid"):
            out[guid][f"item:{item}"] = ("open", how)
        for guid, kind, target, how, hand in self.rows("SELECT guid, kind, target, how, hand FROM PlayerOpen WHERE (state = 'open' OR hand <> '')", "guid"):
            # An admin's hand goes before a payment and a gift.
            out[guid][f"{kind}:{target}"] = (hand, "hand") if hand else ("open", how)
        return out

    def open_for(self, locks, wait=True):
        """For how many players each of these locks is open: [(lock, kind, target)] in, [number] out; None for one whose number is to come (open_to())."""
        return [None if players is None else len(players) for players in self.open_to(locks, wait)]

    def open_for_all(self, locks, wait=True):
        """For how many players all of these locks are open: the one number of things that are locked together, wherever it is said; None where it is
        to come (open_to()). One of them may be open for more (who has played it, whom it was given)."""
        of = self.open_to(locks, wait)
        return None if None in of else len(set.intersection(*of)) if of else len(self.players)

    def open_to(self, locks, wait=True):
        """The players each of these locks is open for: [(lock, kind, target)] in, [{player}] out. The rules of the judge, with
        what hangs on the rules alone worked out once for all locks that ask the same (a hundred songs locked together). wait False: for a page
        that is to stand at once, None for a lock that takes more best plays than AT_ONCE to judge, which the page asks for when it is there."""
        if not wait:
            return self._open_to(locks, False)
        # After somebody who is working it out already: what they kept is found here.
        with _LONG:
            return self._open_to(locks, True)

    def takes(self, rules):
        """How many best plays are read to judge these rules for everybody: those of the players of whom an answer is not kept."""
        if self.sums is None:
            return 0
        most = 0
        for key in {"gist" if rule.get("type") == "achievement" else rule.key for rule in rules if rule.get("type") in ("record", "plays", "achievement")}:
            if key not in self.cost:
                # (The sums have the number of somebody's bests first; one without any has none.)
                self.cost[key] = sum((self.sums[guid][1] or (0,))[0] for guid, facts in self.facts.items() if key not in facts.have)
            most = max(most, self.cost[key])
        return most

    def _open_to(self, locks, wait):
        self.recall()
        groups, out = {}, []
        for lock, kind, target in locks:
            # A lock of this kind on nothing in particular: open by its time or its rules, whoever played what.
            bare = {**lock, "rules": [conditions.Rule(rule) for rule in lock.get("rules") or []], "keep_played": 0}
            key = json.dumps([bare.get("mode"), bare.get("rules"), bare.get("from_at"), bare.get("until_at")], sort_keys=True)
            if key not in groups:
                groups[key] = None if not wait and self.takes(bare["rules"]) > AT_ONCE else \
                    {guid for guid, facts in self.facts.items() if conditions.judge(bare, "any", 0, facts, self.known.charts) is None}
            if groups[key] is None:
                out.append(None)
                continue
            by_rule, name = groups[key], f"{kind}:{target}"
            named = self.part("named").get(name, {})
            kept = self.played(kind, target) if lock.get("keep_played") else set()
            out.append((by_rule | kept | {g for g, s in named.items() if s == "open"}) - {g for g, s in named.items() if s == "closed"})
        self.keep()
        return out

    def _named(self):
        """The same as "open", by the thing: {"song:1": {player: open or closed}}."""
        out = collections.defaultdict(dict)
        for guid, of in self.part("open").items():
            if guid in self.players:
                for name, (state, _) in of.items():
                    out[name][guid] = state
        return out

    def played(self, kind, target):
        """Who has a record that counts on a song or a chart: asked of its charts alone, as few locks are on what somebody played."""
        charts = [target] if kind == "chart" else self.of_song().get(target, []) if kind == "song" else []
        rows = self.con.execute(f"SELECT user_id, counted FROM Play WHERE pattern_id IN ({', '.join(str(int(chart)) for chart in charts)})").fetchall() if charts else []
        return {guid for guid, counted in rows if guid in self.players and (counted is None or load(counted, []) != [])}

    def of_song(self):
        """Each song's charts, {song: [chart]}."""
        if "of_song" not in self.parts:
            self.parts["of_song"] = out = collections.defaultdict(list)
            for chart, of in self.known.charts.items():
                out[of[0]].append(chart)
        return self.parts["of_song"]


@functools.lru_cache(maxsize=2000)
def _of_bests(key):
    """Whether a rule (conditions.rule_have()'s key) is answered by a player's bests alone."""
    return key != "played" and load(key, {}).get("type") in ("record", "plays")


def closed(con, known, locks, quests, done=(), ever=False):
    """What is closed for good for players who begin here (quest_rules.closed_for_good()), {(kind, target): its lock}: with these locks
    ({(kind, target): lock}) and quests ({id: quest}) and what the mails give. done: the ids of quests taken as done. ever: not as it stands
    now, but as it goes on: a lock with an end closes nothing for good, one that is to begin has begun, and a mail to come is there."""
    now = int(time.time())
    if ever:
        locks = {one: {**lock, "from_at": None} for one, lock in locks.items() if lock["until_at"] is None}
    if not locks:
        return {}
    given = given_by_mails(con, ever)
    return quest_rules.closed_for_good(locks, quests, known.charts, known.fits, given, now, game.settings(con)["start_level"], done)


def given_by_mails(con, to_come=True):
    """What the mails give, {(kind, number)}: those that are there, and with to_come those that are to be."""
    now = int(time.time())
    rows = con.execute("SELECT gift FROM Mail WHERE withdrawn_at IS NULL AND show_at <= ? AND (until_at IS NULL OR until_at > ?)",
                       (conditions.book()["rules"]["date"]["max"] if to_come else now, now)).fetchall()
    return {(gift.get("type"), gift.get("value")) for gift in (load(r[0], {}) for r in rows)}


def version(*parts):
    """What tells one state of a lock, a quest or a mail from another: a few letters worked out from everything of it that can be changed."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def meanwhile(seen, now):
    """Refuses a change by somebody who saw another state of it (seen, a version(); None: they do not say) than there is now (None: it is gone)."""
    if seen is not None and seen != now:
        raise Refused(409, "changed_meanwhile", t("goals.deleted_meanwhile" if now is None else "goals.changed_meanwhile"))


# The words for each thing that can be wrong with a rule, a goal or a gift (conditions.BadRule's code).
BAD = {"type": "goals.bad_type", "not_for": "goals.bad_not_for", "rules": "goals.bad_rules", "many": "goals.bad_many", "level": "goals.bad_level_value",
       "max": "goals.bad_price", "q": "goals.bad_price", "plays": "goals.bad_plays", "quest": "goals.bad_quest_gone", "quest_gone": "goals.bad_quest_gone",
       "achievement": "goals.bad_achievement_gone", "achievement_gone": "goals.bad_achievement_gone", "song": "goals.bad_song_gone", "song_gone": "goals.bad_song_gone",
       "what": "goals.bad_what", "grade": "goals.bad_grade", "score": "goals.bad_score", "accuracy": "goals.bad_accuracy", "combo": "goals.bad_combo",
       "line": "goals.bad_line", "signature": "goals.bad_signature", "stars": "goals.bad_stars", "count": "goals.bad_count", "no_chart": "goals.bad_no_chart",
       "date": "goals.bad_time", "time": "goals.bad_time", "until": "goals.bad_time_order", "until_date": "goals.bad_until_date", "date_from": "goals.bad_date_from", "goals": "goals.bad_goals", "gifts": "goals.bad_gifts", "gift": "goals.bad_gift",
       "gift_max": "goals.bad_gift_amount", "gift_q": "goals.bad_gift_amount", "gift_exp": "goals.bad_gift_amount", "gift_gone": "goals.bad_gift_gone",
       "gift_twice": "goals.bad_gift_twice", "alone": "goals.bad_alone", "two_prices": "goals.bad_two_prices"}

# The refusal's code where one field can be wrong in several ways.
BAD_CODE = {"until_date": "until", "date_from": "date"}


def bad_words(e):
    """What is wrong with a rule, a goal or a gift (conditions.BadRule), in the page's language, with its figures as the page writes them."""
    values = {name: f"{value:,}" if name in ("low", "high", "have") else value for name, value in e.values.items()}
    if "id" in values and BAD[e.code].endswith("_gone"):
        # A number that was typed as anything else is said as it was typed, as far as it fits; without one, that it is missing.
        values["id"] = str("" if values["id"] is None else values["id"]).strip()[:20].strip()
        if not values["id"]:
            return Refused(400, "bad_" + e.code, t("goals.bad_no_number"))
    return Refused(400, "bad_" + BAD_CODE.get(e.code, e.code), t(BAD[e.code], **values))


def clean(work, *args, **values):
    """work(*args), one of the checks of conditions.py and quest_rules.py, with what it refuses in the page's words."""
    try:
        return work(*args, **values)
    except conditions.BadRule as e:
        raise bad_words(e) from None


def both_words(words, most, code):
    """An owner's text in both languages as it is kept: {ko, en} of those given, or {} without any. most: the longest one."""
    words = words if isinstance(words, dict) else {}
    out = {}
    for lang in ("ko", "en"):
        text = words.get(lang)
        if text is None:
            continue
        if not isinstance(text, str):
            raise Refused(400, "bad_" + code, t("goals.bad_words"))
        # Line ends as the game draws them; what splits the two languages in a reply, and any other control, is no text.
        text = "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()
        text = "".join(c for c in text if c == "\n" or c >= " " and c != "\x7f")
        if len(text) > most:
            raise Refused(400, "bad_" + code, t("goals.bad_words_long", n=most))
        if text:
            out[lang] = text
    return out


def next_number(tx, table):
    """The number of a new quest or mail (table Quest or Mail), in the caller's transaction, whose guard is theirs alone: after the highest
    there ever was, which is kept (GameSetting), as a number stands in locks, in what players did and opened and in an owner's own notes.
    So a deleted one's goes to no other, on any database and after a move to another."""
    name = {"Quest": "last_quest", "Mail": "last_mail"}[table]
    there = tx.execute("SELECT MAX(id) FROM Quest" if table == "Quest" else "SELECT MAX(id) FROM Mail").fetchone()[0]
    kept = tx.execute("SELECT value FROM GameSetting WHERE name = ?", (name,)).fetchone()
    number = max(int(there or 0), game.whole(kept[0]) or 0 if kept else 0) + 1
    tx.execute("INSERT INTO GameSetting (name, value) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value", (name, str(number)))
    return number


def for_whom(con, who, named):
    """Who a quest or a mail is for, as it is kept: (who, since_guid, players). who: all, new (whoever comes after now) or some
    (named, their numbers)."""
    if who not in ("all", "new", "some"):
        raise Refused(400, "bad_who", t("goals.bad_who"))
    if who == "new":
        # The highest number handed out so far (a deleted player's is never given again), or the highest there is, where a server of
        # before the count has had no new player yet.
        there = con.execute(f"SELECT MAX(guid) FROM ({core.PLAYER_ROWS}) AS p", (core.CHECK_UDID,)).fetchone()[0]
        return who, max(int(con.execute("SELECT MAX(last) FROM MemberNumber").fetchone()[0] or 0), int(there or 0)), []
    if who == "all":
        return who, 0, []
    wanted = list(dict.fromkeys(n for n in map(game.whole, named or []) if n is not None))
    if not wanted or len(wanted) > PLAYERS_MOST:
        raise Refused(400, "bad_players", t("goals.bad_players", n=PLAYERS_MOST))
    there = {r[0] for r in con.execute(f"SELECT guid FROM ({core.PLAYER_ROWS}) AS p", (core.CHECK_UDID,)).fetchall()}
    gone = [n for n in wanted if n not in there]
    if gone:
        raise Refused(404, "player_not_found", t("players.gone", id=gone[0]))
    return who, 0, wanted


def who_view(con, row, known):
    """Who a quest or a mail is for, as the pages show it: {who, players: [{id, name, gone}]}. gone: the player was deleted, and their
    number is never given again."""
    there = known.members(con) if row["who"] == "some" else {}
    return {"who": row["who"], "players": [{"id": n, "name": there.get(n) or tp("player.fallback", id=n), "gone": n not in there} for n in row["players"]]
                                          if row["who"] == "some" else []}


def moment(value, code="bad_time"):
    """A time as a form or the API sends it, in Unix seconds: None for none, a whole number, or "2026-12-24T18:00" and
    "2026-12-24 18:00" in the server's time zone (a day alone: its first moment)."""
    if value in (None, ""):
        return None
    n = game.whole(value)
    if n is None:
        typed = str(value).strip().replace("T", " ")
        try:
            n = int(time.mktime(time.strptime(typed[:16] if " " in typed else typed + " 00:00", "%Y-%m-%d %H:%M")))
        except (ValueError, OverflowError):
            n = -1
    if not 0 < n <= conditions.book()["rules"]["date"]["max"]:
        raise Refused(400, code, t("goals.bad_time"))
    return n


def not_over(until):
    """Refuses an end (Unix seconds, None for none) that is already past: what it ends would never be there."""
    if until is not None and until <= time.time():
        raise Refused(400, "bad_until", t("goals.bad_time_over"))


def load(text, default):
    """A JSON column as it is kept; default for anything else in it."""
    try:
        value = json.loads(text or "null")
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


def apps():
    """How many of the players seen in the last 30 days have an app that shows locks, quests and mails: {players, new}."""
    with db() as con:
        rows = con.execute("SELECT app > 0, COUNT(*) FROM PlayerDevice WHERE at > ? GROUP BY app > 0", (int(time.time()) - 30 * 86400,)).fetchall()
    counts = {bool(r[0]): r[1] for r in rows}
    return {"players": sum(counts.values()), "new": counts.get(True, 0)}
