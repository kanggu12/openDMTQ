"""The quests' rules (opendmtq_tools/quest_rules.py) against the cases the game server's are tested with as well
(tests/game/quests.json, tests/game/quests.php); the ready-made quests and mails of server/schema/goals.json; and goals and
gifts as they are sent, checked."""

import json
import os
import time
import unittest

from opendmtq_tools import conditions, quest_rules
from tests import made_servers

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The charts of a server with a usual set of songs, by LINE and difficulty: how many songs have one, by its stars from 1 to 10.
USUAL = {(3, 0): (4, 5, 3), (3, 1): (21, 45, 74, 35, 13, 2, 1), (3, 2): (0, 8, 14, 40, 65, 43, 19, 2), (3, 3): (0, 0, 1, 6, 18, 44, 61, 38, 17, 6),
         (4, 0): (4, 5, 3), (4, 1): (10, 29, 62, 50, 26, 13, 1), (4, 2): (0, 0, 8, 23, 52, 61, 31, 14, 2), (4, 3): (0, 0, 0, 0, 8, 21, 55, 54, 35, 18),
         (5, 1): (6, 8, 12, 13, 7, 2, 0, 1), (5, 2): (0, 0, 4, 9, 11, 11, 9, 3, 1, 1), (5, 3): (0, 0, 0, 1, 4, 8, 10, 11, 8, 7)}


def numbered(d):
    """A JSON object whose keys are ids, with the ids as numbers."""
    return {int(k): v for k, v in d.items()}


def usual_charts():
    """Those charts as the rules take them: {chart: (song, line, signature, stars)}, each LINE and difficulty from song 1 on, so
    that no more songs fit a goal than must."""
    charts = {}
    for (line, signature), stars in USUAL.items():
        song = 0
        for star, many in enumerate(stars, 1):
            for _ in range(many):
                song += 1
                charts[line * 10000 + signature * 1000 + song] = (song, line, signature, star)
    return charts


class Rules(unittest.TestCase):
    """Every case, in the time zone the cases are written for."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "tests", "game", "quests.json"), encoding="utf-8") as f:
            cls.book = json.load(f)
        names = cls.book["names"]
        cls.names = {"charts": numbered(names["charts"]), "songs": numbered(names["songs"]), "quests": {}, "achievements": {}}
        # The rounds are in the server's time zone: the cases' own for these tests.
        cls.zone = os.environ.get("TZ")
        os.environ["TZ"] = cls.book["zone"]
        if hasattr(time, "tzset"):
            time.tzset()

    @classmethod
    def tearDownClass(cls):
        if cls.zone is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = cls.zone
        if hasattr(time, "tzset"):
            time.tzset()

    @unittest.skipUnless(hasattr(time, "tzset"), "a time zone of its own for a test needs tzset")
    def test_rounds(self):
        """The rounds of a day and a week over every edge of the calendar, the clock changes among them."""
        for case in self.book["rounds"]:
            with self.subTest(case["about"]):
                self.assertEqual(quest_rules.round_of(case["rule"], case["now"]), case["round"])

    def test_turns(self):
        """Whose turn it is: each in its turn, and the quest of a round stays for it."""
        for case in self.book["turns"]:
            with self.subTest(case["about"]):
                self.assertEqual(quest_rules.turn_of(case["last"], case["quests"], case["number"]), case["turn"])

    def test_what_can_be_done(self):
        """A quest of a form the game takes and that the server's songs allow, and every other, which its line goes on without."""
        fits = quest_rules.chart_fits(self.names["charts"], set(self.book["hidden"]))
        for case in self.book["sound"]:
            with self.subTest(case["about"]):
                self.assertIs(quest_rules.sound({"goals": case["goals"]}, self.names["charts"], fits), case["sound"])

    def test_what_is_closed_for_good(self):
        """What a player who begins anew can never open, and the quests that stand aside for it."""
        charts = self.names["charts"]
        fits = quest_rules.chart_fits(charts, set(self.book["hidden"]))
        for case in self.book["shut"]:
            with self.subTest(case["about"]):
                given = {(kind, int(number)) for kind, number in (name.split(":") for name in case["given"])}
                closed = quest_rules.closed_for_good({(lock["kind"], lock["target"]): lock for lock in case["locks"]}, {q["id"]: q for q in case["quests"]},
                                                     charts, fits, given, self.book["now"], case.get("level", 1), case.get("done", ()))
                if "closed" in case:
                    self.assertEqual(sorted(f"{kind}:{number}" for kind, number in closed), case["closed"])
                shut = quest_rules.shut_songs(closed, charts)
                self.assertEqual([q["id"] for q in case["quests"] if q["on"] and quest_rules.sound(q, charts, fits, shut)], case["can"])

    def test_what_a_player_who_does_everything_never_opens(self):
        """On made-up servers, small ones of rings and whole ones: what is closed for good is what such a player has not open in the end."""
        some = 0
        for n, server in enumerate(made_servers.servers(500, 1)):
            closed, never = made_servers.rules_say(server)[0], made_servers.played(server)
            self.assertEqual(closed, never, f"server {n}")
            some += 0 < len(closed) < len(server["locks"])
        # Of every kind: not all open, not all closed.
        self.assertGreater(some, 100)

    def test_lines(self):
        """The quest a player has in a place."""
        for case in self.book["lines"]:
            with self.subTest(case["about"]):
                now = quest_rules.quest_now(case["line"], case["round"], case["turn"], case["guid"], case["level"], set(case["done"]), self.book["now"])
                self.assertEqual(now and [now[0]["id"], now[1], now[2]], case["now"])

    def test_kept(self):
        """A goal goes on from its count when its target or its place in the list changes; another one begins at 0."""
        for case in self.book["kept"]:
            with self.subTest(case["about"]):
                counts = quest_rules.counts_of(case["goals"], case["kept"])
                self.assertEqual(counts, case["counts"])
                self.assertEqual(quest_rules.kept_of(case["goals"], counts), case["again"])

    def test_counted(self):
        """What a play counts for."""
        for case in self.book["counted"]:
            with self.subTest(case["about"]):
                got = quest_rules.counted(case["goals"], case["counts"], case["play"], self.names["charts"][case["play"][0]])
                self.assertEqual(list(got), [case["after"], case["moved"], case["reached"]])

    def test_detail(self):
        """What fits the game's detail of a quest beside its goals."""
        for case in self.book["detail"]:
            with self.subTest(case["about"]):
                self.assertEqual(quest_rules.detail(case["goals"], case["dates"], case["text"]), case["shown"])

    def test_words(self):
        """The goals' lines and a quest's words, whole, in both languages."""
        for case in self.book["words"]:
            with self.subTest(case["says"]["name"]["en"]):
                self.assertEqual(quest_rules.quest_words(case["quest"], self.names), case["says"])
                self.assertEqual([quest_rules.goal_line(goal, self.names) for goal in case["quest"]["goals"]], case["goals"])
                for line in case["goals"]:
                    for text in line.values():
                        self.assertNotIn("{", text)
                        self.assertEqual(text, " ".join(text.split()))


class ReadyMade(unittest.TestCase):
    """The ready-made lines of server/schema/goals.json: every number of them is data, and each quest can be done."""

    @classmethod
    def setUpClass(cls):
        cls.book = conditions.book()
        charts = usual_charts()
        cls.known = {"charts": charts, "songs": {c[0]: f"Song {c[0]}" for c in charts.values()}, "items": set()}

    def test_can_be_done(self):
        """Each goal passes the check of an owner's own (so a chart of its kind exists), and asks for no more different songs than
        a server has; each gift too; and the goals of a quest fit the game's detail, whose box takes five."""
        for key, ready in self.book["sets"].items():
            self.assertIn(ready["place"], self.book["places"], key)
            self.assertIn(ready["each"], ("day", "week", "done"), key)
            for quest in ready["quests"]:
                with self.subTest(f"{key}: {quest['name']['en']}"):
                    self.assertEqual(quest_rules.clean_goals(quest["goals"], self.known), quest["goals"])
                    self.assertEqual(quest_rules.clean_gifts(quest["gifts"], self.known), quest["gifts"])
                    # More plays of one kind than there are songs of it would be the same songs again and again.
                    for goal in quest["goals"]:
                        fits = {c[0] for c in self.known["charts"].values() if goal.get("line", c[1]) == c[1]
                                and goal.get("signature", c[2]) == c[2] and goal.get("stars", 0) <= c[3]}
                        self.assertGreaterEqual(len(fits), 3 * goal.get("count", 1) if not goal.get("different") else goal["count"])

    def test_words(self):
        """Both languages, short enough for a row of the game's list, each name once in its line."""
        for key, ready in self.book["sets"].items():
            for lang, most in (("ko", 16), ("en", 26)):
                names = [q["name"][lang] for q in ready["quests"]]
                self.assertEqual(len(set(names)), len(names), key)
                self.assertLessEqual(max(map(len, names)), most, key)

    def test_licences(self):
        """One for each level of the game's table of licences, in its order, each giving more than the one before."""
        quests = self.book["sets"]["licences"]["quests"]
        self.assertEqual([q["level"] for q in quests], [10, 20, 30, 40, 50, 60, 70, 80, 90, 99])
        amounts = [q["gifts"][0]["value"] for q in quests]
        self.assertEqual(amounts, sorted(set(amounts)))
        # The other lines ask for no level.
        self.assertFalse(any("level" in q for key, s in self.book["sets"].items() if key != "licences" for q in s["quests"]))

    def test_mails(self):
        """The ready-made mail: its words in both languages, its gift as a mail takes one."""
        for mail in self.book["mails"].values():
            self.assertEqual(quest_rules.clean_gifts([mail["gift"]], self.known, 1), [mail["gift"]])
            for words in mail["words"].values():
                self.assertTrue(words["ko"] and words["en"])


class Sent(unittest.TestCase):
    """Goals and gifts as a form or the API sends them."""

    KNOWN = {"charts": {101: (1, 3, 1, 3), 102: (1, 5, 3, 9), 201: (2, 4, 2, 7)}, "songs": {1: "Made Up One", 2: "Second"}, "items": {30001}}

    def refused(self, code, call, *args):
        with self.assertRaises(conditions.BadRule) as caught:
            call(*args)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.values

    def test_goals(self):
        """One shape, whatever the form sends with it."""
        self.assertEqual(quest_rules.clean_goals([{"what": "combo", "value": "1,200", "count": "1", "different": "1"}, {"what": "", "song": "1", "count": "5", "stars": 9}], self.KNOWN),
                         [{"what": "combo", "value": 1200}, {"what": "clear", "song": 1, "count": 5}])
        self.assertEqual(quest_rules.clean_goals([{"what": "play", "count": 2, "different": True}, {"count": 900, "line": 3}], self.KNOWN),
                         [{"what": "play", "count": 2, "different": 1}, {"what": "clear", "line": 3, "count": 900}])

    def test_goals_refused(self):
        """What the game cannot show, and what nobody could reach."""
        clean = quest_rules.clean_goals
        for goals in ([], None, [{"what": "clear"}] * 6, ["clear"]):
            self.refused("goals", clean, goals, self.KNOWN)
        self.refused("what", clean, [{"what": "fever"}], self.KNOWN)
        self.refused("combo", clean, [{"what": "combo"}], self.KNOWN)
        self.refused("count", clean, [{"count": 1001}], self.KNOWN)
        self.assertEqual(self.refused("no_chart", clean, [{"count": 3, "different": 1}], self.KNOWN)["have"], 2)
        self.refused("no_chart", clean, [{"line": 3, "signature": 3}], self.KNOWN)

    def test_gifts(self):
        """An amount in its range, a thing the server has, each kind once."""
        clean = quest_rules.clean_gifts
        self.assertEqual(clean([{"type": "max", "value": "3,000"}, {"type": "song", "value": 1}, {"type": "song", "value": 2}], self.KNOWN),
                         [{"type": "max", "value": 3000}, {"type": "song", "value": 1}, {"type": "song", "value": 2}])
        self.assertEqual(clean([], self.KNOWN), [])
        self.refused("gifts", clean, [{"type": "max", "value": 1}] * 4, self.KNOWN)
        self.refused("gifts", clean, [{"type": "max", "value": 1}, {"type": "q", "value": 1}], self.KNOWN, 1)
        self.refused("gift", clean, [{"type": "coins", "value": 1}], self.KNOWN)
        self.refused("gift_exp", clean, [{"type": "exp", "value": 0}], self.KNOWN)
        self.refused("gift_gone", clean, [{"type": "item", "value": 40001}], self.KNOWN)
        self.refused("gift_twice", clean, [{"type": "max", "value": 1}, {"type": "max", "value": 2}], self.KNOWN)
        self.refused("gift_twice", clean, [{"type": "song", "value": 1}, {"type": "song", "value": 1}], self.KNOWN)


if __name__ == "__main__":
    unittest.main()
