"""What the game asks of its players and gives them, from a terminal, as the admin pages have it, on every install kind (docs/goals.md):

    game                                    what is locked, the quest each place has now, the mails
    game songs [WORDS], items, achievements what there is to lock, ask for and give, by number
    game locks                              what is locked, what opens it and for how many players it is open
    game lock WHAT... [what opens it]       songs, charts or items locked, or what opens them changed (--look: nothing kept)
    game unlock WHAT... | --all             locks taken off
    game open|close|rule PLAYER WHAT...     settled for one player by hand, or left to the locks again
    game prices, price CHART... N|own       what a play of a chart costs
    game quests                             the three places, their quests and the ready-made lines
    game quest on|off NUMBER|LINE           a quest, or a ready-made line
    game quest add|change|remove|done ..., quest place PLACE, quest order PLACE NUMBER...
    game mails                              every mail, and the ready-made ones
    game mail send|change|back|remove|opened ..., mail on|off NAME
    game player NUMBER                      one player: what is locked for them, their quests, their mails

WHAT is song:12 (song:12,15 for two), chart:120, item:90001, songs or items for all of them, or a song's title.

The work is the admin pages' own (tools/opendmtq_tools/admin/command.py, through db.py's runner), in the API's words; the server need
not run. Standard library only, Python 3.9 and later, as db.py."""

import argparse
import base64
import datetime

from . import db, look

PLACES = ("weekly", "game", "level")
# The LINEs as they are named, with the number the game's tables have for each; the difficulties likewise.
LINES = {"2": 3, "3": 4, "4": 5}
DIFFICULTIES = {"easy": 0, "normal": 1, "hard": 2, "expert": 3}
LINE_WORDS = {v: f"{k} LINE" for k, v in LINES.items()}
DIFFICULTY_WORDS = {v: k.upper() for k, v in DIFFICULTIES.items()}
# What a play can be asked to be, as it is typed, and which of them take a value.
RESULTS = {"play": "play", "clear": "clear", "grade": "grade", "all-combo": "all_combo", "perfect": "perfect", "score": "score", "accuracy": "accuracy", "combo": "combo"}
WITH_VALUE = ("grade", "score", "accuracy", "combo")
GIFTS = ("max", "q", "exp", "song", "chart", "item")
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def whole(text, what):
    """A whole number as it is typed, or the parser's own words."""
    digits = text.replace(",", "")
    if not digits.isdigit():
        raise argparse.ArgumentTypeError(f"{what} is a whole number, not {text}")
    return int(digits)


def asked(text):
    """--record and --goal: grade=A,line=4,difficulty=hard,stars=7,count=5,different,song=12, in the API's fields."""
    out = {}
    for part in filter(None, (p.strip() for p in text.split(","))):
        name, _, value = part.partition("=")
        if name in RESULTS:
            out["what"] = RESULTS[name]
            if (name in WITH_VALUE) != bool(value):
                raise argparse.ArgumentTypeError(f"{name} {'needs a value (' + name + '=...)' if name in WITH_VALUE else 'takes no value'}")
            if value:
                out["value"] = value.upper() if name == "grade" else whole(value, name)
        elif name == "line" and value in LINES:
            out["line"] = LINES[value]
        elif name == "difficulty" and value.lower() in DIFFICULTIES:
            out["signature"] = DIFFICULTIES[value.lower()]
        elif name in ("stars", "count", "song") and value:
            out[name] = whole(value, name)
        elif part == "different":
            out["different"] = True
        else:
            raise argparse.ArgumentTypeError(f"{part} is none of {', '.join(RESULTS)}, line=2|3|4, difficulty=easy|normal|hard|expert, stars=N, count=N, different, song=N")
    return out


def record(text):
    """--record: the same without what a quest alone can count."""
    out = asked(text)
    if out.get("what") in ("play", "combo") or "different" in out:
        raise argparse.ArgumentTypeError("a record is a best play: clear, grade, all-combo, perfect, score or accuracy, and each song counts once")
    return out


def gift(text):
    """--gift: max=5000, q=20, exp=300, song=12, chart=120, item=90001."""
    name, _, value = text.partition("=")
    if name not in GIFTS or not value:
        raise argparse.ArgumentTypeError(f"a gift is {', '.join(n + '=N' for n in GIFTS)}, not {text}")
    return {"type": name, "value": whole(value, name)}


class Once(argparse.Action):
    """An option whose second use is refused, where the last one would win without a word."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"a mail has one {self.dest}: {option_string} is there twice")
        setattr(namespace, self.dest, values)


def wrapped(parts, indent, width=80):
    """Parts of a line with two spaces between them, as many lines as a terminal of that width needs, each after the indent."""
    lines = [parts[0]]
    for part in parts[1:]:
        if len(indent) + look.columns(lines[-1]) + 2 + look.columns(part) > width:
            lines.append(part)
        else:
            lines[-1] += "  " + part
    return [indent + line for line in lines]


def columns(rows):
    """Rows of words in columns, as wide as a terminal draws them (a Korean letter takes two places)."""
    rows = [[str(cell) for cell in row] for row in rows]
    most = [max(look.columns(row[i]) for row in rows) for i in range(len(rows[0]))] if rows else []
    return ["  ".join(cell + " " * (most[i] - look.columns(cell)) for i, cell in enumerate(row)).rstrip() for row in rows]


def flat(words):
    """A sentence of several lines in one, for a list: a whole line first, then what it is of."""
    first, *rest = words.split("\n")
    return first + (" " + ", ".join(rest) if rest and first.endswith(".") else "".join(" " + line for line in rest))


class Game:
    """The commands (the module's docstring), the same words on every install: place is the install's (db.Place), runner where the steps
    run."""

    def __init__(self, place, runner):
        self.place, self.runner = place, runner
        self._choices = None

    # -------------------------------------------------------------------------------------------- the routes

    def ask(self, *calls):
        """Routes called in turn, each (its name, its path's parts, its body): their answers, or the end with why not."""
        answer = self.runner.run("game", self.place.environ(), self.place.cli, [list(c) + [None] * (3 - len(c)) for c in calls])
        if answer.get("ok"):
            return answer["answers"]
        if answer.get("says"):
            self.place.die(answer["says"])
        why = answer.get("why")
        words = {"none": "the server has no database yet: start it once first",
                 "old_schema": db.old_schema_words(self.place.cli)}.get(why)
        return self.place.die(words or f"The database cannot be used: {db.why_words(why, answer.get('detail', ''), db.where_of(answer))}")

    def choices(self):
        """What there is, read once a command."""
        if self._choices is None:
            self._choices = self.ask(("game_choices",))[0]
        return self._choices

    def targets(self, typed):
        """WHAT as it is typed, as the routes take it."""
        out = []
        for text in typed:
            kind, _, numbers = text.partition(":")
            if text in ("songs", "items"):
                out += [{"kind": text[:-1], "id": one["id"]} for one in self.choices()[text]]
            elif kind in ("song", "chart", "item") and numbers and all(n.strip().isdigit() for n in numbers.split(",")):
                out += [{"kind": kind, "id": int(n)} for n in numbers.split(",")]
            else:
                # A song by its title: the one of that name, else the only one that has the words in it.
                songs = self.choices()["songs"]
                found = [s for s in songs if s["title"].casefold() == text.casefold()] or [s for s in songs if text.casefold() in s["title"].casefold()]
                if len(found) != 1:
                    self.place.die((f"{len(found)} songs are named like {text}: {', '.join(s['title'] for s in found[:5])}" if found else f"no song is named {text}")
                                   + f" ({self.place.cli} game songs lists them with their numbers)")
                out.append({"kind": "song", "id": found[0]["id"]})
        return out

    @staticmethod
    def when(at):
        """A moment in this PC's time."""
        return datetime.datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M")

    def until(self, start, end):
        """From when to when something is there, or nothing where it has no end."""
        now = datetime.datetime.now().timestamp()
        return ", ".join(([f"from {self.when(start)}"] if start and start > now else []) + ([f"until {self.when(end)}"] if end else []))

    def table(self, rows):
        for line in columns(rows):
            self.place.say("  " + line)

    # -------------------------------------------------------------------------------------------- what there is

    def overview(self):
        """game."""
        locks, quests, mails = self.ask(("locks_list",), ("quests_list",), ("mails_list",))
        n = locks["counts"]
        locked = [db.counted(n[kind], one, many) for kind, one, many in (("song", "song", "songs"), ("chart", "chart", "charts"), ("item", "item", "items")) if n[kind]]
        self.place.rows([("Locked", ", ".join(locked) or "nothing"),
                         *((place["name"]["en"] + " quest", self.now(place)) for place in quests["places"]),
                         ("Mails", db.counted(sum(m["state"] == "on" for m in mails["items"]), "there now", "there now") if mails["items"] else "none")])
        return 0

    @staticmethod
    def now(place):
        """The quest a place has now, in words."""
        on = [q for q in place["quests"] if q["on"]]
        if place["each"] == "done":
            return db.counted(len(on), "quest, each player at their own", "quests, each player at their own") if on else "none"
        return next((f"{q['name']['en']}, done by {q['done']}" for q in on if q["id"] == place["now"]), "none")

    def songs(self, words=""):
        """game songs: every song; with words, those that have them in their titles or are of that number, with their charts."""
        # 126 and song:126 are its number; a number can be in a title too.
        number = words[5:] if words.startswith("song:") else words
        found = [s for s in self.choices()["songs"] if words.casefold() in s["title"].casefold() or number == str(s["id"])]
        if not found:
            self.place.die(f"no song is named like {words}" if words else "the server has no songs yet")
        # What stands before the titles, as wide for each; a title goes on under itself where the terminal is too narrow for it.
        heads = ["  " + line[:-1] for line in columns([[f"song:{s['id']}", db.counted(len(s["charts"]), "chart", "charts"), "|"] for s in found])]
        for song, head in zip(found, heads):
            self.place.say(look.hang(song["title"] + (" (hidden)" if song["hidden"] else ""), head, len(head)))
            # From EASY to EXPERT, wherever an added chart stands in the song.
            charts = sorted(song["charts"], key=lambda c: (c["line"], c["signature"], c["stars"])) if words else []
            for at in dict.fromkeys(c["line"] for c in charts):
                head = f"    {LINE_WORDS.get(at, at)}  "
                rows = wrapped([f"chart:{c['id']} {DIFFICULTY_WORDS.get(c['signature'], c['signature'])} {c['stars']}" for c in charts if c["line"] == at], " " * len(head))
                self.place.say("\n".join([head + rows[0].strip(), *rows[1:]]))
        return 0

    def named(self, what):
        """game items, game achievements."""
        found = self.choices()[what]
        if not found:
            self.place.die("the server has no client data yet")
        self.table([[(f"item:{one['id']}" if what == "items" else one["id"]), one["name"]["en"]] for one in found])
        return 0

    # -------------------------------------------------------------------------------------------- locks

    def locks(self):
        """game locks."""
        found = self.ask(("locks_list",))[0]
        if not found["items"]:
            self.place.say("Nothing is locked.")
            return 0
        rows = []
        for lock in found["items"]:
            times = self.until(lock["from"], lock["until"])
            # What no player can open any more says so where the number stands.
            rows.append([f"{lock['kind']}:{lock['id']}", lock["name"]["en"] if lock["name"] else "(gone)",
                         f"open for {lock['open']} of {found['players']}" + (", nothing opens it" if lock["closed_for_good"] else ""),
                         flat(lock["line"]["en"]) + (f" ({times})" if times else "")])
        self.table(rows)
        return 0

    @staticmethod
    def rules(args):
        """What opens it, as the options say."""
        out = [{"type": kind, "value": value} for kind in ("level", "max", "q", "quest", "achievement", "plays", "date") for value in getattr(args, kind) or []]
        out += [{"type": "record", **one} for one in args.record or []]
        return out + ([{"type": "given"}] if args.given else []) + ([{"type": "nobody"}] if args.nobody else [])

    def lock(self, args):
        """game lock."""
        rules = self.rules(args)
        if not rules:
            self.place.die("say what opens it: --level N, --max N, --q N, --record ..., --quest N, --achievement N, --plays N, --date ..., --given, or --nobody to keep it locked")
        body = {"targets": self.targets(args.what), "rules": rules, "mode": "all" if args.every else "any", "keep_played": not args.played_too}
        body.update({name: getattr(args, name) for name in ("from", "until") if getattr(args, name)})
        answers = self.ask(("locks_preview", {}, body), *([] if args.look else [("locks_save", {}, body)]))
        seen = answers[0]
        self.place.say(seen["says"]["en"])
        self.place.say(f"Open for {seen['open']} of {db.counted(seen['players'], 'player', 'players')} now." + (" Nothing opens it yet." if seen["closed_for_good"] else ""))
        if not args.look:
            self.place.ok(f"{db.counted(answers[1]['changed'], 'lock', 'locks')} kept")
        return 0

    def unlock(self, what, everything):
        """game unlock."""
        if bool(what) == bool(everything):
            self.place.die("say what to unlock, or --all")
        n = self.ask(("locks_remove", {}, {"all": True} if everything else {"targets": self.targets(what)}))[0]["changed"]
        self.place.ok(f"{db.counted(n, 'lock', 'locks')} taken off" if n else "nothing of that was locked")
        return 0

    def settle(self, player, what, state):
        """game open, close, rule."""
        body = {"targets": self.targets(what), "state": state}
        answer = self.ask(("player_locks_set", {"player": player}, body))[0]
        self.place.ok(f"{answer['name']}: {db.counted(len(body['targets']), 'thing', 'things')} " + {"open": "unlocked", "closed": "locked", "rule": "left to the locks"}[state])
        return 0

    def prices(self):
        """game prices."""
        found = self.ask(("prices_list",))[0]["items"]
        if not found:
            self.place.say("No play costs anything.")
            return 0
        self.table([[f"chart:{p['chart']}", p["name"]["en"], f"{p['price']:,} {'MAX' if p['currency'] == 'max' else 'Q'} POINT" if p["price"] else "nothing", "set here" if p["own"] else "the game's own"]
                    for p in found])
        return 0

    def price(self, charts, price):
        """game price."""
        found = self.targets([f"chart:{c}" if c.replace(",", "").strip().isdigit() else c for c in charts])
        for one in found:
            if one["kind"] != "chart":
                # A song's own are what was meant.
                own = next((s["charts"] for s in self.choices()["songs"] if one["kind"] == "song" and s["id"] == one["id"]), [])
                self.place.die(f"a price is a chart's, and {one['kind']}:{one['id']} is none" + (f": the song's are chart:{','.join(str(c['id']) for c in own)}" if own else ""))
        wanted = [one["id"] for one in found]
        n = self.ask(("prices_set", {}, {"charts": wanted, "price": price}))[0]["changed"]
        self.place.ok(f"a play of {db.counted(n, 'chart', 'charts')} " + ("costs what the game's own table says" if price is None else f"costs {price:,} MAX POINT" if price else "costs nothing"))
        return 0

    # -------------------------------------------------------------------------------------------- quests

    def quests(self):
        """game quests."""
        found = self.ask(("quests_list",))[0]
        for place in found["places"]:
            each = {"day": f"a new one each day at {place['hour']}:00", "week": f"a new one each {DAYS[place['day'] - 1]} at {place['hour']}:00", "done": "the next one as one is done"}[place["each"]]
            self.place.say(f"{place['place']}: {each}")
            rows = []
            for quest in place["quests"]:
                state = ("now" if quest["on"] and quest["id"] == place["now"] else "on" if quest["on"] else "off") + self.deserted(quest)
                rows.append([quest["id"], state if quest["can"] else state + ", cannot be finished here", (f"LV.{quest['level']} " if quest["level"] else "") + quest["name"]["en"],
                             ", ".join(flat(goal["says"]["en"]) for goal in quest["goals"]), " + ".join(g["name"]["en"] for g in quest["gifts"]) or "no gift", f"done by {quest['done']}"])
            if rows:
                self.table(rows)
            else:
                self.place.say("  no quest")
        self.place.say("Ready-made:")
        self.table([[s["key"], s["place"], s["name"]["en"], db.counted(s["n"], "quest", "quests"),
                     "on" if s["on"] else f"none above level {s['start_level']}, where new players start" if s["why"] else "off"] for s in found["sets"]])
        return 0

    @staticmethod
    def deserted(one):
        """What is said of a quest or a mail for players by name who were all deleted since."""
        gone = one["who"] == "some" and all(p["gone"] for p in one["players"])
        return (", its player was deleted" if len(one["players"]) == 1 else ", its players were deleted") if gone else ""

    def switch_quest(self, what, on):
        """game quest on, off: a quest by its number, a ready-made line by its name."""
        if what.isdigit():
            quest = self.ask(("quests_change", {"quest": int(what)}, {"on": on}))[0]["quest"]
            self.place.ok(f"{quest['name']['en']} is {'on' if on else 'off'}")
            return 0
        found = self.ask(("quests_set", {"set": what}, {"on": on}))[0]
        self.place.ok(f"{next(s['name']['en'] for s in found['sets'] if s['key'] == what)} is {'on' if on else 'off'}")
        return 0

    @staticmethod
    def quest_body(args):
        """What the options say of a quest."""
        body = {name: getattr(args, name) for name in ("place", "goals", "gifts", "level", "from", "until") if getattr(args, name) is not None}
        words = {part: {lang: said for lang, said in (("en", getattr(args, part)), ("ko", getattr(args, part + "_ko"))) if said is not None} for part in ("name", "text")}
        if any(words.values()):
            body["words"] = {part: said for part, said in words.items() if said}
        if args.no_gift:
            body["gifts"] = []
        body.update(who_body(args))
        return body

    def quest_add(self, args):
        """game quest add."""
        if not args.goals:
            self.place.die("say what is to be done: --goal clear,count=3 (again for another goal)")
        quest = self.ask(("quests_add", {}, self.quest_body(args)))[0]["quest"]
        return self.quest_kept(quest)

    def quest_change(self, args):
        """game quest change."""
        body = self.quest_body(args)
        if "words" in body:
            # Its name and text are sent together: what is not named of them goes along as it is.
            there = next((q["words"] for place in self.ask(("quests_list",))[0]["places"] for q in place["quests"] if q["id"] == args.quest), {})
            body["words"] = {part: {**there.get(part, {}), **body["words"].get(part, {})} for part in ("name", "text")}
        return self.quest_kept(self.ask(("quests_change", {"quest": args.quest}, body))[0]["quest"])

    def quest_kept(self, quest):
        """A quest as it was kept."""
        self.place.rows([("Quest", f"{quest['id']}, {quest['name']['en']}"), ("Goals", "; ".join(flat(g["says"]["en"]) for g in quest["goals"])),
                         ("Gives", " + ".join(g["name"]["en"] for g in quest["gifts"]) or "nothing"), ("Place", quest["place"])])
        self.place.ok("kept")
        return 0

    def quest_remove(self, quest):
        """game quest remove."""
        self.ask(("quests_delete", {"quest": quest}))
        self.place.ok(f"quest {quest} is gone")
        return 0

    def quest_done(self, quest):
        """game quest done."""
        found = self.ask(("quests_done", {"quest": quest}))[0]["items"]
        if not found:
            self.place.say("Nobody has done it yet.")
            return 0
        self.table([[one["id"], one["name"], self.when(one["at"])] for one in found])
        return 0

    def quest_place(self, place, on, each, day, hour):
        """game quest place."""
        body = {name: value for name, value in (("on", on), ("each", each), ("day", None if day is None else [d.lower() for d in DAYS].index(day) + 1), ("hour", hour)) if value is not None}
        rule = self.ask(("quests_place", {"place": place}, body))[0]
        if on is False:
            self.place.ok(f"{place}: off")
            return 0
        self.place.ok(f"{place}: " + {"day": f"a new quest each day at {rule['hour']}:00", "week": f"a new quest each {DAYS[rule['day'] - 1]} at {rule['hour']}:00",
                                      "done": "the next quest as one is done"}[rule["each"]])
        return 0

    def quest_order(self, place, quests):
        """game quest order."""
        self.ask(("quests_order", {"place": place}, {"quests": quests}))
        self.place.ok("in that order now")
        return 0

    # -------------------------------------------------------------------------------------------- mails

    def mails(self):
        """game mails."""
        found = self.ask(("mails_list",))[0]
        if found["items"]:
            state = {"on": "there", "later": "not yet", "over": "over", "taken_back": "taken back", "not_sent": "not sent"}
            self.table([[m["id"], state[m["state"]] + self.deserted(m), m["line"]["en"], m["gift"]["name"]["en"] if m["gift"] else "no gift",
                         "" if self.deserted(m) else f"opened by {m['opened']} of {m['to']}",
                         {"all": "everybody", "new": "new players", "some": ", ".join(p["name"] + (" (deleted)" if p["gone"] else "") for p in m["players"][:3])}[m["who"]],
                         self.until(m["from"], m["until"])] for m in found["items"]])
        else:
            self.place.say("No mail yet.")
        self.place.say("Ready-made:")
        self.table([[s["key"], s["line"]["en"], s["gift"]["name"]["en"], "on" if s["on"] else "off"] for s in found["sets"]])
        return 0

    def mail_body(self, args, there=None):
        """What the options say of a mail. there: the words of the one that is changed, which stay where they are not named."""
        body = {name: value for name, value in (("gift", args.gift), ("from", getattr(args, "from"))) if value}
        for part in ("line", "text"):
            said = {lang: words.replace("\\n", "\n") if part == "text" else words for lang, words in (("en", getattr(args, part)), ("ko", getattr(args, part + "_ko"))) if words is not None}
            if said:
                body[part] = {**(there or {}).get(part, {}), **said}
        if args.picture:
            try:
                with open(args.picture, "rb") as f:
                    body["picture"] = base64.b64encode(f.read()).decode("ascii")
            except OSError as e:
                self.place.die(f"{args.picture} cannot be read: {e.strerror}")
        if args.stays or args.days is not None:
            body["days"] = None if args.stays else args.days
        if args.notice is not None:
            body["notice"] = args.notice
        return {**body, **who_body(args)}

    def mail_kept(self, mail):
        """A mail as it was written or changed."""
        self.place.rows([("Mail", f"{mail['id']}, {mail['line']['en']}"), ("Gives", mail["gift"]["name"]["en"] if mail["gift"] else "nothing"),
                         *([("Picture", f"{mail['picture']['width']} x {mail['picture']['height']}")] if mail["picture"] else []),
                         ("To", {"all": f"everybody, {db.counted(mail['to'], 'player', 'players')} now", "new": "everybody who comes from now on"}.get(
                             mail["who"], db.counted(mail["to"], "player", "players"))),
                         *([("From", self.when(mail["from"]))] if mail["state"] == "later" else []),
                         ("Until", self.when(mail["until"]) if mail["until"] else "it is taken back")])
        self.place.ok(f"goes out {self.when(mail['from'])}" if mail["state"] == "later" else "sent")
        return 0

    def mail_send(self, args):
        """game mail send."""
        return self.mail_kept(self.ask(("mails_send", {}, self.mail_body(args)))[0]["mail"])

    def mail_there(self, number):
        """One mail of the list, or the end."""
        return next((m for m in self.ask(("mails_list",))[0]["items"] if m["id"] == number), None) or self.place.die(f"there is no mail {number} ({self.place.cli} game mails lists them)")

    def mail_change(self, args):
        """game mail change."""
        body = self.mail_body(args, self.mail_there(args.mail)["words"])
        body.update({name: None for name, off in (("gift", args.no_gift), ("picture", args.no_picture), ("from", args.now)) if off})
        return self.mail_kept(self.ask(("mails_change", {"mail": args.mail}, body))[0]["mail"])

    def mail_back(self, number):
        """game mail back: never what it says twice, which would take the mail from the list."""
        mail = self.mail_there(number)
        if mail["state"] in ("taken_back", "not_sent"):
            self.place.die(f"{mail['line']['en']} is {'taken back' if mail['state'] == 'taken_back' else 'not sent'} already ({self.place.cli} game mail remove {number} takes it from the list)")
        found = self.ask(("mails_delete", {"mail": number}, {"if_version": mail["version"]}))[0]["mail"]
        self.place.ok(f"{found['line']['en']} is not sent" if found["state"] == "not_sent" else
                      f"{found['line']['en']} is taken back; {db.counted(found['opened'], 'player keeps', 'players keep')} what they opened")
        return 0

    def mail_remove(self, number):
        """game mail remove."""
        mail = self.mail_there(number)
        if mail["state"] not in ("taken_back", "not_sent"):
            self.place.die(f"{mail['line']['en']} is still there: {self.place.cli} game mail back {number} takes it back first")
        self.ask(("mails_delete", {"mail": number}, {"if_version": mail["version"]}))
        self.place.ok(f"{mail['line']['en']} is gone from the list")
        return 0

    def mail_opened(self, mail):
        """game mail opened."""
        found = self.ask(("mails_opened", {"mail": mail}))[0]["items"]
        if not found:
            self.place.say("Nobody has opened it yet.")
            return 0
        self.table([[one["id"], one["name"], self.when(one["at"]), "in the game" if one["how"] == "game" else "on the site"] for one in found])
        return 0

    def switch_mail(self, key, on):
        """game mail on, off."""
        self.ask(("mails_set", {"set": key}, {"on": on}))
        self.place.ok(f"{key} is {'on' if on else 'off'}")
        return 0

    # -------------------------------------------------------------------------------------------- one player

    def player(self, number):
        """game player."""
        locks, quests, mails = self.ask(("player_locks_get", {"player": number}), ("player_quests_get", {"player": number}), ("player_mails_get", {"player": number}))
        self.place.say(locks["name"])
        rows = []
        for lock in locks["items"]:
            how = {"hand": "by hand", "paid": "paid for", "quest": "by a quest", "mail": "by a mail", "bought": "bought", "given": "given"}.get(lock["how"], "")
            left = "; ".join(flat(one["says"]["en"]) for one in lock["left"])
            rows.append([f"{lock['kind']}:{lock['id']}", lock["name"]["en"] if lock["name"] else "(gone)", {"closed": "locked"}.get(lock["state"], lock["state"]) + (f", {how}" if how else ""), left])
        self.place.say("Locks:")
        self.table(rows or [["nothing is locked"]])
        self.place.say("Quests:")
        self.table([[q["place"], q["name"]["en"], "done" if q["done"] else ", ".join(f"{flat(c['says']['en'])} {c['have']} of {c['need']}" for c in q["counts"])] for q in quests["now"]]
                   or [["none now"]])
        if quests["finished"]:
            self.place.say(f"  {db.counted(len(quests['finished']), 'quest', 'quests')} done, the last {self.when(quests['finished'][0]['at'])}")
        self.place.say("Mails:")
        self.table([[m["line"]["en"], m["gift"]["name"]["en"] if m["gift"] else "no gift", f"opened {self.when(m['opened'])}" if m["opened"] else "waiting"] for m in mails["items"]] or [["none"]])
        return 0


# ------------------------------------------------------------------------------------------------ the command line

def who_body(args):
    """Who it is for, as --new, --player and --everybody say; nothing where none was given."""
    return {"who": "some", "players": args.players} if args.players else {"who": "new"} if args.new else {"who": "all"} if args.everybody else {}


def add_who(p):
    """Who a quest or a mail is for."""
    whom = p.add_mutually_exclusive_group()
    whom.add_argument("--everybody", action="store_true", help="for everybody")
    whom.add_argument("--new", action="store_true", help="for players who come from now on")
    whom.add_argument("--player", dest="players", action="append", type=int, metavar="NUMBER", help="for this player (again for another)")


def add_mail(p, new):
    """What a mail is, on send (new) and on change."""
    if new:
        p.add_argument("line", metavar="LINE", help="its line in the game's list")
    else:
        p.add_argument("--line", metavar="LINE", help="its line in the game's list")
    p.add_argument("--line-ko", metavar="LINE", help="the line in Korean")
    p.add_argument("--text", metavar="WORDS", help="what is in it (\\n for a new line)")
    p.add_argument("--text-ko", metavar="WORDS", help="the same in Korean")
    gives, shows, waits, begins, tells = (p.add_mutually_exclusive_group() for _ in range(5))
    gives.add_argument("--gift", type=gift, action=Once, metavar="GIFT", help="what it gives: max=N, q=N, exp=N, song=N, chart=N or item=N")
    shows.add_argument("--picture", metavar="FILE", help="a picture for the players' site (PNG, JPEG, WebP, GIF)")
    waits.add_argument("--days", type=int, metavar="N", help="how long it waits" + (" (7 unless said)" if new else ""))
    waits.add_argument("--stays", action="store_true", help="until it is taken back")
    begins.add_argument("--from", metavar="TIME", help="there from then (2026-12-24 18:00)" + ("; now unless said" if new else ""))
    tells.add_argument("--notice", action="store_true", default=None, help="a line over the game tells of it")
    if not new:
        gives.add_argument("--no-gift", action="store_true", help="it gives nothing")
        shows.add_argument("--no-picture", action="store_true", help="no picture")
        begins.add_argument("--now", action="store_true", help="it goes out now")
        tells.add_argument("--no-notice", dest="notice", action="store_false", help="nothing over the game")
    add_who(p)


def add_quest(p):
    """What a quest is, on add and on change."""
    p.add_argument("--goal", dest="goals", action="append", type=asked, metavar="GOAL",
                   help="what is to be done: clear, play, grade=A, all-combo, perfect, score=N, accuracy=N or combo=N, then line=2|3|4, difficulty=easy|normal|hard|expert, "
                        "stars=N, song=N, count=N and different, with commas between them (again for another goal)")
    p.add_argument("--gift", dest="gifts", action="append", type=gift, metavar="GIFT", help="what it gives: max=N, q=N, exp=N, song=N, chart=N or item=N (again for another, three at most)")
    p.add_argument("--no-gift", action="store_true", help="nothing")
    p.add_argument("--name", metavar="WORDS", help="its name; without one the game says its goal")
    p.add_argument("--name-ko", metavar="WORDS", help="its name in Korean")
    p.add_argument("--text", metavar="WORDS", help="its text")
    p.add_argument("--text-ko", metavar="WORDS", help="its text in Korean")
    p.add_argument("--level", type=int, metavar="N", help="the level place: the level it is the licence of")
    p.add_argument("--from", metavar="TIME", help="there from then (2026-12-24 18:00)")
    p.add_argument("--until", metavar="TIME", help="there until then")
    add_who(p)


def add_commands(sub, run):
    """game on an argparse sub-parser list; run(name, args) runs one (each command line gives its own, with its place and runner)."""
    p = sub.add_parser("game", help="what is locked in the game, its quests and its mails")
    gsub = p.add_subparsers(dest="game_cmd", metavar="<what>")
    p.set_defaults(fn=lambda a: run("overview", a))

    def command(on, name, words, as_name=None):
        one = on.add_parser(name, help=words)
        one.set_defaults(fn=lambda a, name=as_name or name: run(name, a))
        return one

    what = {"nargs": "+", "metavar": "WHAT", "help": "song:12 (song:12,15 for two), chart:120, item:90001, songs, items, or a song's title"}
    one = command(gsub, "songs", "every song with its number, and its charts' numbers")
    one.add_argument("words", nargs="*", metavar="WORDS", help="only those with these words in the title")
    command(gsub, "items", "the items that can be locked or given, by number")
    command(gsub, "achievements", "the achievements a lock can ask for, by number")
    command(gsub, "locks", "what is locked, what opens it and for how many players it is open")
    one = command(gsub, "lock", "lock songs, charts or items, or change what opens them")
    one.add_argument("what", **what)
    for name, meta, words in (("level", "N", "from this level"), ("max", "N", "for this many MAX POINT, paid once (songs)"), ("q", "N", "for this many Q POINT, paid once (songs)"),
                              ("quest", "NUMBER", "by a quest done"), ("achievement", "NUMBER", "by an achievement"), ("plays", "N", "after so many plays")):
        one.add_argument("--" + name, action="append", type=int, metavar=meta, help=words)
    one.add_argument("--record", action="append", type=record, metavar="RECORD",
                     help="by a best play: clear, grade=A, all-combo, perfect, score=N or accuracy=N, then line=2|3|4, difficulty=easy|normal|hard|expert, stars=N, song=N and count=N, "
                          "with commas between them")
    one.add_argument("--date", action="append", metavar="TIME", help="from then on (2026-12-24 18:00)")
    one.add_argument("--given", action="store_true", help="only by a quest's or a mail's gift, or by hand")
    one.add_argument("--nobody", action="store_true", help="by nothing: it stays locked")
    one.add_argument("--every", action="store_true", help="all of these together; without it any one of them opens it")
    one.add_argument("--played-too", action="store_true", help="locked for those who have a record on it too")
    one.add_argument("--from", metavar="TIME", help="the lock begins then")
    one.add_argument("--until", metavar="TIME", help="the lock ends then")
    one.add_argument("--look", action="store_true", help="only say what it would be")
    one = command(gsub, "unlock", "take locks off")
    one.add_argument("what", **{**what, "nargs": "*"})
    one.add_argument("--all", dest="everything", action="store_true", help="everything")
    for name, words in (("open", "unlock something for one player by hand"), ("close", "lock something for one player"), ("rule", "leave it to the locks again for one player")):
        one = command(gsub, name, words)
        one.add_argument("player", type=int, metavar="PLAYER", help="the player's number")
        one.add_argument("what", **what)
    command(gsub, "prices", "what a play of each chart costs, where it costs something")
    one = command(gsub, "price", "set what a play of charts costs")
    one.add_argument("charts", nargs="+", metavar="CHART", help="chart:120 (chart:120,121 for two)")
    one.add_argument("price", metavar="N|own", type=lambda text: None if text == "own" else whole(text, "a price"), help="in MAX POINT, 0 for nothing; own: what the game's own table has")
    command(gsub, "quests", "the three places, their quests and the ready-made lines")

    quest = gsub.add_parser("quest", help="a quest: on, off, add, change, remove, done, place, order")
    qsub = quest.add_subparsers(dest="quest_cmd", metavar="<what>", required=True)
    for name, words in (("on", "turn a quest or a ready-made line on"), ("off", "turn it off")):
        one = command(qsub, name, words, "quest-" + name)
        one.add_argument("quest", metavar="NUMBER|LINE", help="a quest's number, or a ready-made line's name (game quests lists both)")
    one = command(qsub, "add", "a quest of one's own, at the end of its place", "quest-add")
    one.add_argument("--place", choices=PLACES, help="where the QUEST screen has it (game unless said)")
    add_quest(one)
    one = command(qsub, "change", "change a quest; what is not named stays as it is", "quest-change")
    one.add_argument("quest", type=int, metavar="NUMBER")
    one.add_argument("--place", choices=PLACES, help="another place")
    add_quest(one)
    for name, words in (("remove", "delete a quest; what it gave stays"), ("done", "who did it")):
        one = command(qsub, name, words, "quest-" + name)
        one.add_argument("quest", type=int, metavar="NUMBER")
    one = command(qsub, "place", "a whole place on or off, and when its next quest comes", "quest-place")
    one.add_argument("place", choices=PLACES)
    turned = one.add_mutually_exclusive_group()
    turned.add_argument("--on", action="store_true", default=None, help="on, with the quests it had on")
    turned.add_argument("--off", dest="on", action="store_false", help="off: none of its quests; what players did stays")
    one.add_argument("--each", choices=("day", "week", "done"), help="each day, each week, or as the one before is done")
    one.add_argument("--day", choices=[d.lower() for d in DAYS], help="each week: from this day")
    one.add_argument("--hour", type=int, metavar="N", help="from this hour, 0 to 23")
    one = command(qsub, "order", "put a place's quests in another order", "quest-order")
    one.add_argument("place", choices=PLACES)
    one.add_argument("quests", nargs="+", type=int, metavar="NUMBER", help="all of its quests")

    command(gsub, "mails", "every mail, and the ready-made ones")
    mail = gsub.add_parser("mail", help="a mail of the game's MESSAGE: send, change, back, remove, opened, on, off")
    msub = mail.add_subparsers(dest="mail_cmd", metavar="<what>", required=True)
    one = command(msub, "send", "write a mail to everybody, to new players or to some", "mail-send")
    add_mail(one, True)
    one = command(msub, "change", "change a mail whose time is still to come; what is not named stays as it is", "mail-change")
    one.add_argument("mail", type=int, metavar="NUMBER")
    add_mail(one, False)
    for name, words in (("back", "take a mail back from those who have not opened it, or do not send one whose time is still to come"),
                        ("remove", "take one that was taken back or not sent from the list, with its picture"), ("opened", "who opened it")):
        one = command(msub, name, words, "mail-" + name)
        one.add_argument("mail", type=int, metavar="NUMBER")
    for name, words in (("on", "turn a ready-made mail on"), ("off", "turn it off")):
        one = command(msub, name, words, "mail-" + name)
        one.add_argument("key", metavar="NAME", help="its name (game mails lists them)")
    one = command(gsub, "player", "one player: what is locked for them, their quests and their mails")
    one.add_argument("player", type=int, metavar="NUMBER")


def dispatch(game, name, args):
    """Runs the command name (add_commands' names) on a Game; its exit status."""
    table = {
        "overview": game.overview,
        "songs": lambda: game.songs(" ".join(args.words)),
        "items": lambda: game.named("items"),
        "achievements": lambda: game.named("achievements"),
        "locks": game.locks,
        "lock": lambda: game.lock(args),
        "unlock": lambda: game.unlock(args.what, args.everything),
        "open": lambda: game.settle(args.player, args.what, "open"),
        "close": lambda: game.settle(args.player, args.what, "closed"),
        "rule": lambda: game.settle(args.player, args.what, "rule"),
        "prices": game.prices,
        "price": lambda: game.price(args.charts, args.price),
        "quests": game.quests,
        "quest-on": lambda: game.switch_quest(args.quest, True),
        "quest-off": lambda: game.switch_quest(args.quest, False),
        "quest-add": lambda: game.quest_add(args),
        "quest-change": lambda: game.quest_change(args),
        "quest-remove": lambda: game.quest_remove(args.quest),
        "quest-done": lambda: game.quest_done(args.quest),
        "quest-place": lambda: game.quest_place(args.place, args.on, args.each, args.day, args.hour),
        "quest-order": lambda: game.quest_order(args.place, args.quests),
        "mails": game.mails,
        "mail-send": lambda: game.mail_send(args),
        "mail-change": lambda: game.mail_change(args),
        "mail-back": lambda: game.mail_back(args.mail),
        "mail-remove": lambda: game.mail_remove(args.mail),
        "mail-opened": lambda: game.mail_opened(args.mail),
        "mail-on": lambda: game.switch_mail(args.key, True),
        "mail-off": lambda: game.switch_mail(args.key, False),
        "player": lambda: game.player(args.player),
    }
    return table[name]()
