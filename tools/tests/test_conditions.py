"""Locks judged for a player and said in words (opendmtq_tools/conditions.py), against the cases the game server's judge is
tested with as well (tests/game/conditions.json, tests/game/conditions.php); and a rule or a lock as it is sent, checked."""

import json
import os
import time
import unittest

from opendmtq_tools import conditions

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def numbered(d):
    """A JSON object whose keys are ids, with the ids as numbers."""
    return {int(k): v for k, v in d.items()}


class Judge(unittest.TestCase):
    """Every case, in the time zone the cases are written for."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "tests", "game", "conditions.json"), encoding="utf-8") as f:
            cls.book = json.load(f)
        names = cls.book["names"]
        cls.names = {**{k: numbered(names[k]) for k in ("charts", "songs", "quests")},
                     "achievements": {lang: numbered(by) for lang, by in names["achievements"].items()}}
        # The sentences of a day are in the server's time zone: the cases' own for these tests.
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

    def facts(self, who):
        """A player of the cases as the admin pages know one: what is held as sets, plays by the chart's number."""
        known = self.book["players"][who]
        return conditions.Facts({**known, "plays": numbered(known["plays"]), "achievements": set(known["achievements"]), "quests": set(known["quests"])})

    def test_cases(self):
        """The same lock and the same player give the same answer, the same order and the same sentences as in the game."""
        self.assertGreater(len(self.book["cases"]), 50)
        for case in self.book["cases"]:
            # Windows has no tzset: a day's hour there is the PC's own.
            if not hasattr(time, "tzset") and "date" in json.dumps(case["lock"]):
                continue
            with self.subTest(case["about"]):
                facts, rules = self.facts(case["who"]), case["lock"]["rules"]
                judged = conditions.judge(case["lock"], case["kind"], case["target"], facts, self.names["charts"])
                says = None
                if judged is not None:
                    says = {"left": [[rules.index(rule) if rule in rules else -1, have, need] for rule, have, need in judged["left"]],
                            "price": list(judged["price"]) if judged["price"] else None,
                            **conditions.lock_words(judged, self.names, facts.get("now"))}
                self.assertEqual(says, case["says"])
                self.assertEqual(conditions.lock_sentence(case["lock"], self.names, facts.get("now")), case["owner"])

    def test_words_are_whole(self):
        """No sentence is left with a mark not filled in, or with a line the game's popup would cut in an odd place."""
        for case in self.book["cases"]:
            for lang in ("ko", "en"):
                texts = [case["owner"][lang]] + ([case["says"]["short"][lang], case["says"]["long"][lang]] if case["says"] else [])
                for text in texts:
                    self.assertNotIn("{", text, case["about"])
                    self.assertEqual(text, text.strip(), case["about"])
                    self.assertNotIn("  ", text, case["about"])

    def test_read_once(self):
        """Each part of what is known of a player is read when a rule asks for it, once: a level asks for no records."""
        read = []

        def reader(part):
            read.append(part)
            return {"level": 3, "mpoint": 0, "qpoint": 0, "unlimited": False} if part == "player" else []

        facts = conditions.Facts({"now": 1000, "open": {}}, reader)
        level = {"mode": "any", "rules": [{"type": "level", "value": 5}]}
        for song in (1, 2):
            self.assertIsNotNone(conditions.judge(level, "song", song, facts, {}))
        self.assertEqual(read, ["player"])
        conditions.judge({"mode": "any", "rules": [{"type": "record", "what": "clear"}]}, "song", 1, facts, {})
        self.assertEqual(read, ["player", "records"])


class Sent(unittest.TestCase):
    """A rule or a lock as a form or the API sends it."""

    KNOWN = {"charts": {101: (1, 3, 1, 3), 102: (1, 5, 3, 9), 201: (2, 4, 2, 7)}, "songs": {1: "Made Up One", 2: "Second"}, "quests": {7}, "achievements": {13}}

    def lock(self, *rules, kind="song", **more):
        return conditions.clean_lock({"rules": list(rules), **more}, kind, self.KNOWN)

    def refused(self, code, *rules, kind="song", **more):
        with self.assertRaises(conditions.BadRule) as caught:
            self.lock(*rules, kind=kind, **more)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.values

    def test_shapes(self):
        """Numbers come as text from a form, with commas; what is left empty is left out; the rest has its usual value."""
        self.assertEqual(self.lock({"type": "max", "value": " 5,000 ", "note": "x"}),
                         {"mode": "any", "rules": [{"type": "max", "value": 5000}], "keep_played": 1, "from_at": None, "until_at": None})
        self.assertEqual(self.lock({"type": "record", "what": "grade", "value": "s", "song": "1", "line": "5", "signature": "", "stars": "3", "count": "4"})["rules"],
                         [{"type": "record", "what": "grade", "value": "S", "song": 1, "line": 5}])
        self.assertEqual(self.lock({"type": "record", "count": 1, "signature": 0 + 2})["rules"], [{"type": "record", "what": "clear", "signature": 2}])
        self.assertEqual(self.lock({"type": "plays", "value": 10, "song": 2}, keep_played=False, mode="all")["keep_played"], 0)

    def test_alone(self):
        """What opens for nobody or as a gift alone says nothing beside a rule that is enough; the same rule twice is one."""
        level = {"type": "level", "value": 5}
        self.assertEqual(self.lock({"type": "nobody"}, level, {"type": "given"}, level)["rules"], [level])
        self.assertEqual(self.lock({"type": "given"}, {"type": "nobody"})["rules"], [{"type": "given"}])
        self.assertEqual(self.lock({"type": "given"}, {"type": "given"}, mode="all")["rules"], [{"type": "given"}])

    def test_all_of_them(self):
        """Where all are needed, none is left out in silence, and the game asks for one price."""
        level, money, q = {"type": "level", "value": 5}, {"type": "max", "value": 10}, {"type": "q", "value": 5}
        for alone in ("given", "nobody"):
            self.refused("alone", level, {"type": alone}, mode="all")
        self.refused("two_prices", money, level, q, mode="all")
        self.refused("two_prices", money, {"type": "max", "value": 11}, mode="all")
        self.assertEqual(self.lock(money, level, money, mode="all")["rules"], [money, level])
        self.assertEqual(self.lock(money, q)["rules"], [money, q])

    def test_refused(self):
        """Every wrong one is named by what is wrong with it."""
        self.refused("type", {"type": "weather"})
        self.refused("type", "level")
        self.refused("many")
        self.refused("many", *({"type": "level", "value": n} for n in range(1, 7)))
        self.refused("not_for", {"type": "max", "value": 5}, kind="chart")
        for value in ("", None, "-5", "0", "1e3", "٣", 5.5, True, 100):
            self.assertEqual(self.refused("level", {"type": "level", "value": value})["high"], 99)
        self.refused("grade", {"type": "record", "what": "grade", "value": "F"})
        self.refused("what", {"type": "record", "what": "style"})
        self.refused("score", {"type": "record", "what": "score", "value": "many"})
        self.refused("song_gone", {"type": "record", "song": 9})
        self.refused("song_gone", {"type": "plays", "value": 3, "song": 9})
        self.refused("line", {"type": "record", "line": 6})
        self.refused("signature", {"type": "record", "signature": "HARD"})
        self.assertEqual(self.refused("quest_gone", {"type": "quest", "value": 8})["id"], 8)
        # Out of every range it is still said which one.
        self.assertEqual(self.refused("quest", {"type": "quest", "value": -4})["id"], -4)
        self.assertEqual(self.refused("song", {"type": "record", "song": "x"})["id"], "x")
        self.refused("achievement_gone", {"type": "achievement", "value": 1})
        self.refused("until", {"type": "nobody"}, from_at=20, until_at=20)
        # A day the lock never sees: it ends before it, or begins when it has come. On its last moment it is as if it ended then.
        self.refused("until_date", {"type": "date", "value": 30}, until_at=29)
        self.refused("date_from", {"type": "date", "value": 30}, from_at=30)
        self.assertEqual(conditions.clean_lock({"rules": [{"type": "date", "value": 30}], "from_at": 29, "until_at": 30}, "song", self.KNOWN)["until_at"], 30)
        # Asked of more songs than there are, or of a chart no song has.
        self.assertEqual(self.refused("no_chart", {"type": "record", "count": 3})["have"], 2)
        self.refused("no_chart", {"type": "record", "song": 1, "line": 4})


if __name__ == "__main__":
    unittest.main()
